import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog_store import CatalogStore
from .cinescope_import import is_explicit_adult_payload
from .models import ExportKind


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE = PROJECT_ROOT / "data" / "catalog.sqlite3"
DEFAULT_EXPORT = PROJECT_ROOT / "movie_ids_11_26_2026.json" / "movie_ids_11_26_2026.json"
DEFAULT_ENV_FILE = PROJECT_ROOT.parents[1] / "cinescope" / "cinescope-api" / ".env.local"
APPEND_TO_RESPONSE = (
    "credits,keywords,release_dates,external_ids,"
    "recommendations,similar,alternative_titles,watch/providers,videos,reviews"
)
TV_APPEND_TO_RESPONSE = (
    "aggregate_credits,credits,keywords,content_ratings,external_ids,"
    "recommendations,similar,alternative_titles,watch/providers,videos,reviews"
)
RETRYABLE_HTTP_STATUSES = frozenset({408, 425, 429})
MAX_CONSECUTIVE_TRANSPORT_FAILURES = 5
USER_AGENT = "CineScopeRecommenderResearch/0.2"


class TmdbApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"TMDB returned HTTP {status}: {message}")


class IngestionStopped(RuntimeError):
    pass


def ingestion_status_for_http_error(status_code: int) -> str:
    if status_code == 404:
        return "not_found"
    if status_code in {401, 403, 408, 425, 429} or status_code >= 500:
        return "failed"
    if 400 <= status_code < 500:
        return "rejected"
    return "failed"


def load_access_token(env_file: Path | None) -> str:
    token = os.environ.get("TMDB_ACCESS_TOKEN", "").strip()
    if token:
        return token
    if env_file is None:
        raise RuntimeError(
            "TMDB_ACCESS_TOKEN is not set; set it in the environment or pass --env-file."
        )
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise RuntimeError(
            "TMDB_ACCESS_TOKEN is not set and the configured env file could not be read."
        ) from error
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?TMDB_ACCESS_TOKEN\s*=\s*(.*?)\s*$", line)
        if match:
            token = match.group(1).strip()
            if len(token) >= 2 and token[0] == token[-1] and token[0] in {"'", '"'}:
                token = token[1:-1]
            if token:
                return token
    raise RuntimeError("TMDB_ACCESS_TOKEN was not found in the configured env file.")


def iter_export_records(
    path: Path, export_kind: str = ExportKind.MOVIE.value
) -> Iterator[dict[str, Any]]:
    """Stream JSON-lines records from any of the 7 TMDB daily export files."""
    opener: Callable[..., Any] = gzip.open if path.suffix.lower() == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on export line {line_number}") from error
            tmdb_id = row.get("id") if isinstance(row, dict) else None
            if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
                raise ValueError(f"Invalid TMDB {export_kind} ID on export line {line_number}")

            pop = row.get("popularity")
            popularity = (
                pop if isinstance(pop, (int, float)) and not isinstance(pop, bool) else None
            )
            adult = row.get("adult") if isinstance(row.get("adult"), bool) else None

            if export_kind == ExportKind.MOVIE.value:
                yield {
                    "id": tmdb_id,
                    "original_title": (
                        row.get("original_title")
                        if isinstance(row.get("original_title"), str)
                        else None
                    ),
                    "popularity": popularity,
                    "adult": adult,
                    "video": row.get("video") if isinstance(row.get("video"), bool) else None,
                }
            elif export_kind == ExportKind.TV_SERIES.value:
                yield {
                    "id": tmdb_id,
                    "original_name": (
                        row.get("original_name")
                        if isinstance(row.get("original_name"), str)
                        else (row.get("name") if isinstance(row.get("name"), str) else None)
                    ),
                    "popularity": popularity,
                    "adult": adult,
                }
            else:
                name_val = row.get("name") or row.get("original_name") or row.get("original_title")
                yield {
                    "id": tmdb_id,
                    "name": name_val if isinstance(name_val, str) else None,
                    "popularity": popularity,
                    "adult": adult,
                }


def iter_movie_records(path: Path) -> Iterator[dict[str, Any]]:
    yield from iter_export_records(path, ExportKind.MOVIE.value)


def iter_movie_ids(path: Path) -> Iterator[int]:
    for record in iter_movie_records(path):
        yield record["id"]


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())


class TmdbClient:
    def __init__(
        self,
        access_token: str,
        request_interval: float = 0.2,
        timeout_seconds: float = 30,
        max_retries: int = 5,
        opener: Callable[..., Any] = urlopen,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        stop_event: threading.Event | None = None,
        retry_callback: Callable[[int, str, str], None] | None = None,
    ):
        if not access_token.strip():
            raise ValueError("TMDB access token cannot be empty")
        if request_interval < 0 or timeout_seconds <= 0 or max_retries < 0:
            raise ValueError("Invalid request pacing or retry configuration")
        self.access_token = access_token
        self.request_interval = request_interval
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.opener = opener
        self.sleep = sleep
        self.clock = clock
        self.stop_event = stop_event
        self.retry_callback = retry_callback
        self.last_request_started: float | None = None

    def fetch_movie(self, tmdb_id: int, language: str = "en-US") -> dict[str, Any] | None:
        return self._fetch_entity(
            "movie", tmdb_id, language=language, append_to_response=APPEND_TO_RESPONSE
        )

    def fetch_tv(self, tmdb_id: int, language: str = "en-US") -> dict[str, Any] | None:
        return self._fetch_entity(
            "tv", tmdb_id, language=language, append_to_response=TV_APPEND_TO_RESPONSE
        )

    def fetch_collection(self, collection_id: int, language: str = "en-US") -> dict[str, Any] | None:
        return self._fetch_entity("collection", collection_id, language=language)

    def _fetch_entity(
        self,
        entity_path: str,
        tmdb_id: int,
        *,
        language: str = "en-US",
        append_to_response: str | None = None,
    ) -> dict[str, Any] | None:
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("tmdb_id must be a positive integer")
        params: dict[str, str] = {"language": language}
        if append_to_response:
            params["append_to_response"] = append_to_response
        query = urlencode(params)
        request = Request(
            f"https://api.themoviedb.org/3/{entity_path}/{tmdb_id}?{query}",
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )

        for attempt in range(self.max_retries + 1):
            self._raise_if_stopped()
            self._wait_for_request_slot()
            try:
                with self.opener(request, timeout=self.timeout_seconds) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError(
                        f"TMDB {entity_path} {tmdb_id} response was not a JSON object"
                    )
                return payload
            except HTTPError as error:
                if error.code == 404:
                    return None
                if error.code in RETRYABLE_HTTP_STATUSES or 500 <= error.code < 600:
                    if attempt < self.max_retries:
                        header_retry = (
                            _retry_after_seconds(error.headers.get("Retry-After"))
                            if error.headers and error.code in {429, 503}
                            else None
                        )
                        delay = header_retry if header_retry is not None else min(2**attempt, 60)
                        self._report_retry(tmdb_id, str(error), attempt, delay, entity_path)
                        self._wait(delay)
                        continue
                raise TmdbApiError(error.code, error.reason) from error
            except (
                URLError,
                TimeoutError,
                HTTPException,
                OSError,
                json.JSONDecodeError,
                UnicodeDecodeError,
            ) as error:
                if attempt >= self.max_retries:
                    raise RuntimeError(
                        f"TMDB request for {entity_path} {tmdb_id} failed after "
                        f"{self.max_retries + 1} attempts: {error}"
                    ) from error
                delay = min(2**attempt, 60)
                self._report_retry(tmdb_id, str(error), attempt, delay, entity_path)
                self._wait(delay)
        raise RuntimeError("TMDB retry loop exited unexpectedly")

    def _wait_for_request_slot(self) -> None:
        now = self.clock()
        if self.last_request_started is not None:
            wait = self.request_interval - (now - self.last_request_started)
            if wait > 0:
                self._wait(wait)
        self.last_request_started = self.clock()

    def _raise_if_stopped(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise IngestionStopped("Ingestion stopped by user")

    def _wait(self, seconds: float) -> None:
        if self.stop_event is not None:
            if self.stop_event.wait(seconds):
                raise IngestionStopped("Ingestion stopped by user")
        else:
            self.sleep(seconds)

    def _report_retry(
        self, tmdb_id: int, message: str, attempt: int, delay: float, media_type: str
    ) -> None:
        if self.retry_callback is not None:
            self.retry_callback(
                tmdb_id,
                f"{message}; retry {attempt + 1}/{self.max_retries} in {delay:g}s",
                media_type,
            )


def _ensure_inventory_synced(
    store: CatalogStore, export_path: Path, media_type: str = "movie"
) -> None:
    resolved = str(export_path.resolve())
    if media_type == "tv":
        row = store.connection.execute(
            "SELECT source_path FROM export_snapshots WHERE export_kind = 'tv_series'"
        ).fetchone()
        inv_count = store.connection.execute("SELECT COUNT(*) FROM tv_id_inventory").fetchone()[0]
        if inv_count == 0 or (row and row[0] != resolved):
            store.sync_export_snapshot(
                ExportKind.TV_SERIES.value,
                iter_export_records(export_path, ExportKind.TV_SERIES.value),
                export_path,
            )
    else:
        saved_path = store.get_dashboard_state("active_export_path")
        inv_count = store.connection.execute(
            "SELECT COUNT(*) FROM movie_id_inventory"
        ).fetchone()[0]
        if inv_count == 0 or saved_path != resolved:
            store.replace_movie_id_inventory(iter_movie_records(export_path), export_path)


def ingest_export(
    export_path: Path,
    database_path: Path,
    access_token: str,
    limit: int | None,
    language: str,
    requests_per_second: float,
    stop_event: threading.Event | None = None,
    stop_on_error: bool = False,
    progress_callback: Callable[[int, int, int, int], None] | None = None,
    *,
    strategy: str = "sequential",
    min_popularity: float | None = None,
    exclude_video: bool = False,
    retry_failed: bool = True,
    media_type: str = "movie",
    db_write_lock: threading.Lock | None = None,
    stats_out: dict[str, int] | None = None,
) -> tuple[int, int, int]:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests-per-second must be greater than 0 and no more than 40")
    if strategy not in {"sequential", "popularity"}:
        raise ValueError("strategy must be 'sequential' or 'popularity'")
    if media_type not in {"movie", "tv"}:
        raise ValueError("media_type must be 'movie' or 'tv'")

    store = CatalogStore(database_path, write_lock=db_write_lock)

    def record_retry(tmdb_id: int, message: str, request_media_type: str) -> None:
        store.record_ingestion_error(
            "retry",
            message,
            tmdb_id,
            request_media_type if request_media_type in {"movie", "tv"} else None,
        )

    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=record_retry,
    )
    processed = succeeded = not_found = failed_count = rejected_count = 0
    consecutive_transport_failures = 0
    entity_label = "TV series" if media_type == "tv" else "Movie"

    def report_progress(tmdb_id: int) -> None:
        if succeeded + not_found > processed:
            raise RuntimeError("Ingestion progress exceeds the number of attempted records")
        if progress_callback is not None:
            progress_callback(processed, succeeded, not_found, tmdb_id)

    try:
        store.reset_interrupted_fetches(media_type)

        use_inventory_queue = (
            strategy == "popularity" or min_popularity is not None or exclude_video
        )
        if use_inventory_queue:
            _ensure_inventory_synced(store, export_path, media_type)
            if media_type == "tv":
                candidate_ids: Iterable[int] = store.select_candidate_tv_ids(
                    min_popularity=min_popularity,
                    retry_failed=retry_failed,
                    limit=limit if strategy == "popularity" else None,
                )
            else:
                candidate_ids = store.select_candidate_movie_ids(
                    min_popularity=min_popularity,
                    exclude_video=exclude_video,
                    retry_failed=retry_failed,
                    limit=limit if strategy == "popularity" else None,
                )
        else:
            export_kind = (
                ExportKind.TV_SERIES.value if media_type == "tv" else ExportKind.MOVIE.value
            )
            candidate_ids = (
                rec["id"]
                for rec in iter_export_records(export_path, export_kind)
                if not rec.get("adult")
            )

        skipped_statuses = (
            {"fetched", "rejected"}
            if retry_failed
            else {"fetched", "not_found", "rejected", "failed"}
        )

        for tmdb_id in candidate_ids:
            if stop_event is not None and stop_event.is_set():
                break
            prev_status = store.get_status(tmdb_id, media_type=media_type)
            if prev_status in skipped_statuses:
                has_cat = store.connection.execute(
                    "SELECT 1 FROM media_catalog WHERE media_type = ? AND tmdb_id = ?",
                    (media_type, tmdb_id),
                ).fetchone()
                if prev_status != "fetched" or has_cat is not None:
                    continue
            elif prev_status is None:
                # Heal unindexed row already present in media_catalog without re-requesting TMDB
                has_cat = store.connection.execute(
                    "SELECT 1 FROM media_catalog WHERE media_type = ? AND tmdb_id = ? AND adult = 0",
                    (media_type, tmdb_id),
                ).fetchone()
                if has_cat is not None:
                    store.mark_status(tmdb_id, "fetched", media_type=media_type)
                    continue
            if limit is not None and processed >= limit:
                break

            prev_status, prev_attempts, prev_error = store.get_status_detail(
                tmdb_id, media_type=media_type
            )
            store.mark_status(tmdb_id, "fetching", media_type=media_type)
            processed += 1
            report_progress(tmdb_id)
            try:
                payload = (
                    client.fetch_tv(tmdb_id, language)
                    if media_type == "tv"
                    else client.fetch_movie(tmdb_id, language)
                )
                consecutive_transport_failures = 0
            except IngestionStopped:
                processed = max(succeeded + not_found + failed_count + rejected_count, processed - 1)
                store.revert_unstarted_fetch(
                    tmdb_id,
                    prev_status,
                    prev_attempts,
                    prev_error,
                    media_type=media_type,
                )
                break
            except TmdbApiError as error:
                consecutive_transport_failures = 0
                status = ingestion_status_for_http_error(error.status)
                store.mark_status(tmdb_id, status, str(error), media_type=media_type)
                if status == "rejected":
                    rejected_count += 1
                elif status == "not_found":
                    not_found += 1
                else:
                    failed_count += 1
                print(f"{media_type}:{tmdb_id}: {status} ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if error.status in {401, 403}:
                    raise RuntimeError(
                        "TMDB rejected the credentials or access; verify the token and permissions."
                    ) from error
                if stop_on_error:
                    raise RuntimeError(f"{entity_label} {tmdb_id}: {status} ({error})") from error
                continue
            except (RuntimeError, ValueError, OSError, HTTPException) as error:
                failed_count += 1
                consecutive_transport_failures += 1
                store.mark_status(tmdb_id, "failed", str(error), media_type=media_type)
                print(f"{media_type}:{tmdb_id}: failed ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(f"{entity_label} {tmdb_id}: failed ({error})") from error
                if consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(
                        f"Network connection appears offline ({consecutive_transport_failures} consecutive "
                        f"unreachable TMDB requests). Saved {succeeded} records safely; reconnect and run 'Retry failed' to resume."
                    ) from error
                continue

            if payload is None:
                store.mark_status(tmdb_id, "not_found", media_type=media_type)
                not_found += 1
                report_progress(tmdb_id)
                continue
            if payload.get("id") != tmdb_id:
                error = f"TMDB response ID did not match requested ID {tmdb_id}"
                failed_count += 1
                store.mark_status(tmdb_id, "failed", error, media_type=media_type)
                print(f"{media_type}:{tmdb_id}: failed ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(error)
                continue
            if bool(payload.get("adult")) or is_explicit_adult_payload(
                str(payload.get("title") or payload.get("name") or ""),
                payload,
                media_type=media_type,
            ):
                rejected_count += 1
                store.mark_status(
                    tmdb_id,
                    "rejected",
                    "Filtered 18+ adult content",
                    media_type=media_type,
                )
                report_progress(tmdb_id)
                continue
            try:
                if media_type == "tv":
                    store.store_tv(payload)
                else:
                    store.store_movie(payload)
            except (sqlite3.Error, ValueError, TypeError) as error:
                failed_count += 1
                store.mark_status(tmdb_id, "failed", str(error), media_type=media_type)
                print(
                    f"{media_type}:{tmdb_id}: failed to store response ({error})",
                    file=sys.stderr,
                )
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(
                        f"{entity_label} {tmdb_id}: failed to store response ({error})"
                    ) from error
                continue
            succeeded += 1
            if succeeded % 1000 == 0:
                store.checkpoint_wal_passive()
            report_progress(tmdb_id)
    finally:
        if stats_out is not None:
            stats_out.update(
                {
                    "processed": processed,
                    "stored": succeeded,
                    "notFound": not_found,
                    "failed": failed_count,
                    "rejected": rejected_count,
                }
            )
        store.close()
    return processed, succeeded, not_found


def _enrich_candidate_pairs(
    store: CatalogStore,
    client: TmdbClient,
    candidates: list[tuple[str, int]],
    *,
    language: str = "en-US",
    stop_event: threading.Event | None = None,
    progress_callback: Callable[[int, int, int, int, str], None] | None = None,
) -> dict[str, int]:
    processed = stored_movies = stored_tv = not_found = failed = rejected = 0
    consecutive_transport_failures = 0

    for media_type, tmdb_id in candidates:
        if stop_event is not None and stop_event.is_set():
            break
        prev_status, prev_attempts, prev_error = store.get_status_detail(
            tmdb_id, media_type=media_type
        )
        store.mark_status(tmdb_id, "fetching", media_type=media_type)
        processed += 1
        if progress_callback is not None:
            progress_callback(processed, stored_movies + stored_tv, not_found, tmdb_id, media_type)

        try:
            payload = (
                client.fetch_tv(tmdb_id, language)
                if media_type == "tv"
                else client.fetch_movie(tmdb_id, language)
            )
            consecutive_transport_failures = 0
        except IngestionStopped:
            processed = max(0, processed - 1)
            store.revert_unstarted_fetch(
                tmdb_id,
                prev_status,
                prev_attempts,
                prev_error,
                media_type=media_type,
            )
            break
        except TmdbApiError as error:
            consecutive_transport_failures = 0
            status = ingestion_status_for_http_error(error.status)
            store.mark_status(tmdb_id, status, str(error), media_type=media_type)
            if status == "rejected":
                rejected += 1
            elif status == "not_found":
                not_found += 1
            else:
                failed += 1
            if error.status in {401, 403}:
                raise RuntimeError(
                    "TMDB rejected the credentials or access; verify the token and permissions."
                ) from error
            continue
        except (RuntimeError, ValueError, OSError, HTTPException) as error:
            store.mark_status(tmdb_id, "failed", str(error), media_type=media_type)
            failed += 1
            consecutive_transport_failures += 1
            if consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                raise RuntimeError(
                    f"Network connection appears offline ({consecutive_transport_failures} consecutive "
                    f"unreachable TMDB requests). Saved {stored_movies + stored_tv} titles safely; "
                    f"reconnect and click 'Retry failed' or 'Hydrate missing titles' to resume."
                ) from error
            continue

        if payload is None:
            store.mark_status(tmdb_id, "not_found", media_type=media_type)
            not_found += 1
            continue

        if bool(payload.get("adult")) or is_explicit_adult_payload(
            str(payload.get("title") or payload.get("name") or ""),
            payload,
            media_type=media_type,
        ):
            rejected += 1
            store.mark_status(
                tmdb_id,
                "rejected",
                "Filtered 18+ adult content",
                media_type=media_type,
            )
            continue

        try:
            if media_type == "tv":
                store.store_tv(payload)
                stored_tv += 1
            else:
                store.store_movie(payload)
                stored_movies += 1
        except (sqlite3.Error, ValueError, TypeError) as error:
            store.mark_status(tmdb_id, "failed", str(error), media_type=media_type)
            failed += 1
            continue

        if (stored_movies + stored_tv) % 1000 == 0:
            store.checkpoint_wal_passive()
        if progress_callback is not None:
            progress_callback(processed, stored_movies + stored_tv, not_found, tmdb_id, media_type)

    return {
        "processed": processed,
        "stored": stored_movies + stored_tv,
        "storedMovies": stored_movies,
        "storedTv": stored_tv,
        "notFound": not_found,
        "failed": failed,
        "rejected": rejected,
    }


def hydrate_user_library(
    database_path: Path,
    access_token: str,
    *,
    user_id: str = "local",
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 15.0,
    stop_event: threading.Event | None = None,
    progress_callback: Callable[[int, int, int, int, str], None] | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Enrich missing Movies and TV Series from an imported CineScope user library via TMDB API."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, item_media_type: store.record_ingestion_error(
            "library_retry",
            msg,
            tid,
            item_media_type if item_media_type in {"movie", "tv"} else None,
        ),
    )

    try:
        store.reset_interrupted_fetches("movie")
        store.reset_interrupted_fetches("tv")
        candidates = store.select_missing_user_library_items(user_id=user_id, limit=limit)
        return _enrich_candidate_pairs(
            store,
            client,
            candidates,
            language=language,
            stop_event=stop_event,
            progress_callback=progress_callback,
        )
    finally:
        store.close()


def retry_failed_records(
    database_path: Path,
    access_token: str,
    *,
    user_id: str = "local",
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 10.0,
    stop_event: threading.Event | None = None,
    progress_callback: Callable[[int, int, int, int, str], None] | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Retry all retryable `status='failed'` Movie and TV records across library and catalog."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, item_media_type: store.record_ingestion_error(
            "failed_retry",
            msg,
            tid,
            item_media_type if item_media_type in {"movie", "tv"} else None,
        ),
    )
    try:
        store.reset_interrupted_fetches("movie")
        store.reset_interrupted_fetches("tv")
        candidates = store.select_failed_items(user_id=user_id, limit=limit)
        return _enrich_candidate_pairs(
            store,
            client,
            candidates,
            language=language,
            stop_event=stop_event,
            progress_callback=progress_callback,
        )
    finally:
        store.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch and normalize TMDB movie/TV metadata or import CineScope backups."
    )
    parser.add_argument(
        "--media-type",
        choices=("movie", "tv"),
        default="movie",
        help="Entity type to enrich from TMDB export (default: movie).",
    )
    parser.add_argument(
        "--export",
        type=Path,
        default=None,
        help="Path to TMDB movie_ids or tv_series_ids export (.json.gz or .json).",
    )
    parser.add_argument(
        "--import-cinescope",
        type=Path,
        default=None,
        help="Optional path to a CineScope backup JSON file to import before/instead of extraction.",
    )
    parser.add_argument(
        "--hydrate-user-library",
        action="store_true",
        help="Enrich all missing Movie & TV titles from the imported CineScope user library.",
    )
    parser.add_argument("--user-id", default="local")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--limit", type=int, help="Maximum new records to request (default: 10).")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all eligible IDs in the export (default limit is 10 without --all).",
    )
    parser.add_argument(
        "--strategy",
        choices=("popularity", "sequential"),
        default="popularity",
        help="Order candidate IDs by popularity DESC (default) or raw export line order.",
    )
    parser.add_argument(
        "--min-popularity",
        type=float,
        default=None,
        help="Minimum TMDB export popularity threshold (e.g. 2.0 for Core Gold, 1.0 for Extended).",
    )
    parser.add_argument(
        "--exclude-video",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Skip direct-to-video compilation entries marked video=true (default: true).",
    )
    parser.add_argument("--language", default="en-US")
    parser.add_argument(
        "--requests-per-second",
        type=float,
        default=5,
        help="Client-side pacing; maximum accepted value is 40.",
    )
    parser.add_argument(
        "--stop-on-error",
        action="store_true",
        help="Abort immediately on the first record-level failure.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    from .cinescope_import import load_cinescope_backup_file
    from .tmdb_exports import discover_default_export, discover_export_for_kind

    args = build_parser().parse_args(argv)
    if args.all and args.limit is not None:
        raise SystemExit("--all and --limit cannot be combined")

    if args.import_cinescope is not None:
        if not args.import_cinescope.is_file():
            raise SystemExit(f"CineScope backup file not found: {args.import_cinescope}")
        parsed = load_cinescope_backup_file(args.import_cinescope, user_id=args.user_id)
        store = CatalogStore(args.database)
        try:
            summary = store.import_cinescope_backup(parsed)
        finally:
            store.close()
        print(
            f"Imported CineScope backup: titles={summary['totalLibraryTitles']} "
            f"(movies={summary['moviesCount']}, tv={summary['tvCount']}), "
            f"events={summary['eventsGenerated']}, missing_hydration={summary['hydration']['totalMissing']}"
        )
        if not args.hydrate_user_library:
            return 0

    if args.hydrate_user_library:
        try:
            token = load_access_token(args.env_file)
            stats = hydrate_user_library(
                args.database,
                token,
                user_id=args.user_id,
                limit=args.limit,
                language=args.language,
                requests_per_second=args.requests_per_second,
            )
        except (OSError, RuntimeError, ValueError) as error:
            print(f"Hydration stopped: {error}", file=sys.stderr)
            return 1
        print(
            f"Library hydration complete: attempted={stats['processed']}, "
            f"stored={stats['stored']} (movies={stats['storedMovies']}, tv={stats['storedTv']}), "
            f"not_found={stats['notFound']}"
        )
        return 0

    if args.media_type == "tv":
        export_path = args.export or discover_export_for_kind(
            PROJECT_ROOT, ExportKind.TV_SERIES.value, args.database
        )
        if export_path is None or not export_path.is_file():
            raise SystemExit("TMDB TV series export not found; pass --export or sync daily exports.")
    else:
        export_path = args.export or discover_default_export(PROJECT_ROOT, args.database)
        if not export_path.is_file():
            raise SystemExit(f"TMDB movie export not found: {export_path}")
    try:
        token = load_access_token(args.env_file)
        limit = None if args.all else args.limit if args.limit is not None else 10
        processed, succeeded, not_found = ingest_export(
            export_path,
            args.database,
            token,
            limit,
            args.language,
            args.requests_per_second,
            stop_on_error=args.stop_on_error,
            strategy=args.strategy,
            min_popularity=args.min_popularity,
            exclude_video=args.exclude_video,
            media_type=args.media_type,
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Ingestion stopped: {error}", file=sys.stderr)
        return 1
    print(
        f"Run complete: attempted={processed}, stored={succeeded}, "
        f"not_found={not_found}, database={args.database}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())