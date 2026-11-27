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


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE = PROJECT_ROOT / "data" / "catalog.sqlite3"
DEFAULT_EXPORT = PROJECT_ROOT / "movie_ids_11_26_2026.json" / "movie_ids_11_26_2026.json"
DEFAULT_ENV_FILE = PROJECT_ROOT.parents[1] / "cinescope" / "cinescope-api" / ".env.local"
APPEND_TO_RESPONSE = (
    "credits,keywords,release_dates,external_ids,"
    "recommendations,similar,alternative_titles,watch/providers,videos,reviews"
)
RETRYABLE_HTTP_STATUSES = frozenset({408, 425, 429})
USER_AGENT = "CineScopeRecommenderResearch/0.2"


class TmdbApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"TMDB returned HTTP {status}: {message}")


class IngestionStopped(RuntimeError):
    pass


def ingestion_status_for_http_error(status_code: int) -> str:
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


def iter_movie_records(path: Path) -> Iterator[dict[str, Any]]:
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
                raise ValueError(f"Invalid TMDB movie ID on export line {line_number}")
            yield {
                "id": tmdb_id,
                "original_title": (
                    row.get("original_title")
                    if isinstance(row.get("original_title"), str)
                    else None
                ),
                "popularity": (
                    row.get("popularity")
                    if isinstance(row.get("popularity"), (int, float))
                    and not isinstance(row.get("popularity"), bool)
                    else None
                ),
                "adult": row.get("adult") if isinstance(row.get("adult"), bool) else None,
                "video": row.get("video") if isinstance(row.get("video"), bool) else None,
            }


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
        retry_callback: Callable[[int, str], None] | None = None,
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
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("tmdb_id must be a positive integer")
        query = urlencode(
            {"language": language, "append_to_response": APPEND_TO_RESPONSE}
        )
        request = Request(
            f"https://api.themoviedb.org/3/movie/{tmdb_id}?{query}",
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
                    raise ValueError(f"TMDB movie {tmdb_id} response was not a JSON object")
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
                        self._report_retry(tmdb_id, str(error), attempt, delay)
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
                        f"TMDB request for movie {tmdb_id} failed after "
                        f"{self.max_retries + 1} attempts: {error}"
                    ) from error
                delay = min(2**attempt, 60)
                self._report_retry(tmdb_id, str(error), attempt, delay)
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

    def _report_retry(self, tmdb_id: int, message: str, attempt: int, delay: float) -> None:
        if self.retry_callback is not None:
            self.retry_callback(
                tmdb_id,
                f"{message}; retry {attempt + 1}/{self.max_retries} in {delay:g}s",
            )


def _ensure_inventory_synced(store: CatalogStore, export_path: Path) -> None:
    resolved = str(export_path.resolve())
    saved_path = store.get_dashboard_state("active_export_path")
    inv_count = store.connection.execute("SELECT COUNT(*) FROM movie_id_inventory").fetchone()[0]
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
) -> tuple[int, int, int]:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests-per-second must be greater than 0 and no more than 40")
    if strategy not in {"sequential", "popularity"}:
        raise ValueError("strategy must be 'sequential' or 'popularity'")

    store = CatalogStore(database_path)

    def record_retry(tmdb_id: int, message: str) -> None:
        store.record_ingestion_error("retry", message, tmdb_id)

    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=record_retry,
    )
    processed = succeeded = not_found = 0

    def report_progress(tmdb_id: int) -> None:
        if succeeded + not_found > processed:
            raise RuntimeError("Ingestion progress exceeds the number of attempted records")
        if progress_callback is not None:
            progress_callback(processed, succeeded, not_found, tmdb_id)

    try:
        store.reset_interrupted_fetches("movie")

        use_inventory_queue = (
            strategy == "popularity" or min_popularity is not None or exclude_video
        )
        if use_inventory_queue:
            _ensure_inventory_synced(store, export_path)
            candidate_ids: Iterable[int] = store.select_candidate_movie_ids(
                min_popularity=min_popularity,
                exclude_video=exclude_video,
                retry_failed=retry_failed,
                limit=limit if strategy == "popularity" else None,
            )
        else:
            candidate_ids = iter_movie_ids(export_path)

        skipped_statuses = (
            {"fetched", "not_found", "rejected"}
            if retry_failed
            else {"fetched", "not_found", "rejected", "failed"}
        )

        for tmdb_id in candidate_ids:
            if stop_event is not None and stop_event.is_set():
                break
            prev_status, prev_attempts, prev_error = store.get_status_detail(tmdb_id)
            if prev_status in skipped_statuses:
                continue
            if limit is not None and processed >= limit:
                break

            store.mark_status(tmdb_id, "fetching")
            processed += 1
            report_progress(tmdb_id)
            try:
                payload = client.fetch_movie(tmdb_id, language)
            except IngestionStopped:
                store.revert_unstarted_fetch(
                    tmdb_id, prev_status, prev_attempts, prev_error
                )
                processed = max(succeeded + not_found, processed - 1)
                break
            except TmdbApiError as error:
                status = ingestion_status_for_http_error(error.status)
                store.mark_status(tmdb_id, status, str(error))
                print(f"{tmdb_id}: {status} ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if error.status in {401, 403}:
                    raise RuntimeError(
                        "TMDB rejected the credentials or access; verify the token and permissions."
                    ) from error
                if stop_on_error:
                    raise RuntimeError(f"Movie {tmdb_id}: {status} ({error})") from error
                continue
            except (RuntimeError, ValueError, OSError, HTTPException) as error:
                store.mark_status(tmdb_id, "failed", str(error))
                print(f"{tmdb_id}: failed ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(f"Movie {tmdb_id}: failed ({error})") from error
                continue

            if payload is None:
                store.mark_status(tmdb_id, "not_found")
                not_found += 1
                report_progress(tmdb_id)
                continue
            if payload.get("id") != tmdb_id:
                error = f"TMDB response ID did not match requested ID {tmdb_id}"
                store.mark_status(tmdb_id, "failed", error)
                print(f"{tmdb_id}: failed ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(error)
                continue
            try:
                store.store_movie(payload)
            except (sqlite3.Error, ValueError, TypeError) as error:
                store.mark_status(tmdb_id, "failed", str(error))
                print(f"{tmdb_id}: failed to store response ({error})", file=sys.stderr)
                report_progress(tmdb_id)
                if stop_on_error:
                    raise RuntimeError(
                        f"Movie {tmdb_id}: failed to store response ({error})"
                    ) from error
                continue
            succeeded += 1
            report_progress(tmdb_id)
    finally:
        store.close()
    return processed, succeeded, not_found


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch and normalize TMDB movie metadata.")
    parser.add_argument(
        "--export",
        type=Path,
        default=None,
        help="Path to TMDB movie_ids export (.json.gz or .json). Auto-discovered if omitted.",
    )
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
    from .tmdb_exports import discover_default_export

    args = build_parser().parse_args(argv)
    if args.all and args.limit is not None:
        raise SystemExit("--all and --limit cannot be combined")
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
