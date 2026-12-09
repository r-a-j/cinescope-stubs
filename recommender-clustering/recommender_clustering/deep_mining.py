"""Resumable deep-mining & external enrichment pipelines for CineScope Recommender Lab.

Every worker in this module honors `stop_event`, uses `CatalogStore` with an optional
`db_write_lock`, reports live progress via `progress_callback(processed, stored, not_found, current_id, label)`,
and persists checkpoint state in SQLite so jobs can be stopped and resumed at any time:

1. `mine_deep_pages`: Fetches pages 2..N of TMDB `lists`, `reviews`, and `recommendations`.
2. `sync_imdb_datasets`: Downloads IMDb public `title.ratings.tsv.gz`, joins on `imdb_id`, and updates ratings/eligibility.
3. `mine_wikidata_metadata`: Batches 50 Q-IDs/call to Wikidata `wbgetentities` for awards, movements, adaptations & external IDs.
4. `mine_collection_details`: Fetches full `/collection/{id}` overviews & parts lists.
5. `mine_person_details`: Fetches `/person/{id}` biographies, dates, birthplaces & IMDb IDs (favorites + DS credits first).
6. `mine_tv_seasons`: Fetches `/tv/{id}/season/{n}` episode ratings, air dates, runtimes & guest stars.
7. `compute_popularity_momentum`: Computes 1d/7d popularity deltas & velocity ratios from `data/exports/*.json.gz`.
8. `reindex_local_raw_payloads`: Locally re-extracts lists/translations/images/aggregate_credits/smarter ds_eligible from `media_raw_payloads`.
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import gzip
from http.client import HTTPException
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog_store import CatalogStore, decompress_payload
from .models import compute_blended_rating, evaluate_ds_eligibility
from .tmdb_ingest import (
    MAX_CONSECUTIVE_TRANSPORT_FAILURES,
    USER_AGENT,
    IngestionStopped,
    TmdbApiError,
    TmdbClient,
    ingestion_status_for_http_error,
    is_non_retryable_payload_error,
    recommend_worker_count,
)

IMDB_RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"
WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
EXPORT_DATE_RE = re.compile(r"_(?P<mm>\d{2})_(?P<dd>\d{2})_(?P<yyyy>\d{4})\.json\.gz$")

ProgressCallback = Callable[[int, int, int, int, str], None]


def _extract_wikidata_claims(entity: dict[str, Any]) -> dict[str, Any]:
    claims = entity.get("claims")
    if not isinstance(claims, dict):
        return {
            "awards": [],
            "nominations": [],
            "movements": [],
            "based_on": [],
            "rotten_tomatoes_id": None,
            "metacritic_id": None,
            "letterboxd_id": None,
        }

    def _entity_ids(prop: str, cap: int = 30) -> list[str]:
        out: list[str] = []
        for stmt in (claims.get(prop) or [])[:cap]:
            if not isinstance(stmt, dict):
                continue
            dv = ((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(dv, dict) and isinstance(dv.get("id"), str):
                out.append(dv["id"])
        return out

    def _first_string(prop: str) -> str | None:
        for stmt in claims.get(prop) or []:
            if not isinstance(stmt, dict):
                continue
            dv = ((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(dv, str) and dv.strip():
                return dv.strip()
        return None

    return {
        "awards": _entity_ids("P166", cap=40),
        "nominations": _entity_ids("P1411", cap=40),
        "movements": _entity_ids("P135", cap=15),
        "based_on": _entity_ids("P144", cap=15),
        "rotten_tomatoes_id": _first_string("P1258"),
        "metacritic_id": _first_string("P1712"),
        "letterboxd_id": _first_string("P6127"),
    }


def mine_deep_pages(
    database_path: Path,
    access_token: str,
    *,
    max_pages: int = 5,
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 25.0,
    stop_on_error: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Fetch pages 2..max_pages of TMDB lists, reviews, and recommendations for titles with page 1 stored."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")
    max_pages = max(2, min(int(max_pages), 10))

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, mtype: store.record_ingestion_error(
            "deep_pages", msg, tid, mtype if mtype in {"movie", "tv"} else None
        ),
    )
    processed = stored = not_found = failed = skipped = 0
    consecutive_transport_failures = 0
    workers = recommend_worker_count(requests_per_second, stop_on_error=stop_on_error)

    try:
        limit_sql = "LIMIT ?" if limit is not None else ""
        params: list[Any] = [int(limit)] if limit is not None else []
        candidates = [
            (str(r[0]), int(r[1]))
            for r in store.connection.execute(
                f"""
                SELECT m.media_type, m.tmdb_id
                FROM media_catalog m
                JOIN media_raw_payloads p
                  ON p.media_type = m.media_type AND p.tmdb_id = m.tmdb_id
                LEFT JOIN enrichment_progress_state eps
                  ON eps.stage = 'deep_pages'
                 AND eps.entity_type = m.media_type
                 AND eps.entity_id = CAST(m.tmdb_id AS TEXT)
                WHERE m.adult = 0
                  AND m.tmdb_active = 1
                  AND COALESCE(eps.status, '') != 'fetched'
                ORDER BY m.ds_eligible DESC, m.popularity DESC, m.tmdb_id ASC
                {limit_sql}
                """,
                params,
            ).fetchall()
        ]

        def inspect_and_fetch(pair: tuple[str, int]) -> tuple[str, Any]:
            mtype, tid = pair
            if stop_event is not None and stop_event.is_set():
                return ("stopped", None)
            # Determine page counts from page-1 raw payload on a dedicated read connection
            # (or passed-in plan); here we fetch safely using a lightweight read-only check.
            try:
                ro_conn = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=10.0)
                try:
                    raw_row = ro_conn.execute(
                        "SELECT compression, payload_blob FROM media_raw_payloads WHERE media_type = ? AND tmdb_id = ?",
                        (mtype, tid),
                    ).fetchone()
                finally:
                    ro_conn.close()
                if not raw_row:
                    return ("skip", (1, 1))
                payload = decompress_payload(raw_row[0], raw_row[1])
                lists_tp = int(((payload.get("lists") or {}).get("total_pages")) or 1)
                reviews_tp = int(((payload.get("reviews") or {}).get("total_pages")) or 1)
                recs_tp = int(((payload.get("recommendations") or {}).get("total_pages")) or 1)

                max_tp = max(lists_tp, reviews_tp, recs_tp)
                if max_tp <= 1:
                    return ("no_extra", (1, 1))

                lists_resps: list[dict[str, Any]] = []
                reviews_resps: list[dict[str, Any]] = []
                recs_resps: list[dict[str, Any]] = []
                fetched_pages = 1

                for sub, tp, bucket in (
                    ("lists", lists_tp, lists_resps),
                    ("reviews", reviews_tp, reviews_resps),
                    ("recommendations", recs_tp, recs_resps),
                ):
                    target_pages = min(tp, max_pages)
                    for pg in range(2, target_pages + 1):
                        if stop_event is not None and stop_event.is_set():
                            return ("stopped", None)
                        resp = client.fetch_subresource_page(mtype, tid, sub, pg, language=language)
                        if resp is not None:
                            bucket.append(resp)
                            fetched_pages = max(fetched_pages, pg)
                return ("ok", (lists_resps, reviews_resps, recs_resps, fetched_pages, min(max_tp, max_pages)))
            except IngestionStopped:
                return ("stopped", None)
            except TmdbApiError as err:
                return ("api_error", err)
            except (RuntimeError, ValueError, OSError, HTTPException, sqlite3.Error) as err:
                return ("transport_error", err)

        def handle_outcome(pair: tuple[str, int], outcome: tuple[str, Any]) -> None:
            nonlocal processed, stored, not_found, failed, skipped, consecutive_transport_failures
            mtype, tid = pair
            kind, value = outcome
            if kind == "stopped":
                return
            processed += 1
            if kind == "no_extra":
                skipped += 1
                store.mark_enrichment_progress("deep_pages", mtype, tid, "fetched", pages_fetched=1, total_pages=1)
                if progress_callback is not None:
                    progress_callback(processed, stored, not_found, tid, mtype)
                return
            if kind == "skip":
                skipped += 1
                return
            if kind == "api_error":
                err: TmdbApiError = value
                consecutive_transport_failures = 0
                st = ingestion_status_for_http_error(err.status)
                store.mark_enrichment_progress("deep_pages", mtype, tid, st, error=str(err))
                if st == "not_found":
                    not_found += 1
                else:
                    failed += 1
                    if err.status in {401, 403}:
                        raise RuntimeError("TMDB rejected credentials during deep-page mining.") from err
                if stop_on_error and st == "failed":
                    raise RuntimeError(f"deep_pages {mtype}:{tid} failed ({err})") from err
                return
            if kind == "transport_error":
                consecutive_transport_failures += 1
                failed += 1
                store.mark_enrichment_progress("deep_pages", mtype, tid, "failed", error=str(value))
                if stop_on_error:
                    raise RuntimeError(f"deep_pages {mtype}:{tid} failed ({value})") from value
                if consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(
                        f"Connection lost during deep-page mining ({consecutive_transport_failures} consecutive failures)."
                    ) from value
                return

            consecutive_transport_failures = 0
            lists_resps, reviews_resps, recs_resps, f_pages, t_pages = value
            store.append_deep_pages_data(
                pair,
                lists_responses=lists_resps,
                reviews_responses=reviews_resps,
                recommendations_responses=recs_resps,
            )
            store.mark_enrichment_progress(
                "deep_pages", mtype, tid, "fetched", pages_fetched=f_pages, total_pages=t_pages
            )
            stored += 1
            if stored % 500 == 0:
                store.checkpoint_wal_passive()
            if progress_callback is not None:
                progress_callback(processed, stored, not_found, tid, mtype)

        _run_concurrent_pairs(
            candidates,
            workers=workers,
            stop_event=stop_event,
            fetch_fn=inspect_and_fetch,
            handle_fn=handle_outcome,
            thread_prefix="tmdb-deep-pages",
        )
        store.checkpoint_wal_passive()
        return {
            "processed": processed,
            "stored": stored,
            "skippedSinglePage": skipped,
            "notFound": not_found,
            "failed": failed,
        }
    finally:
        store.close()


def sync_imdb_datasets(
    database_path: Path,
    exports_dir: Path,
    *,
    ratings_url: str = IMDB_RATINGS_URL,
    force_download: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Download IMDb public `title.ratings.tsv.gz`, join on `imdb_id`, and refresh ratings & ds_eligible."""
    exports_dir.mkdir(parents=True, exist_ok=True)
    ratings_path = exports_dir / "title.ratings.tsv.gz"

    need_download = force_download or not ratings_path.is_file()
    if not need_download and ratings_path.is_file():
        age_hours = (time.time() - ratings_path.stat().st_mtime) / 3600.0
        if age_hours > 24.0:
            need_download = True

    if need_download:
        req = Request(ratings_url, headers={"User-Agent": USER_AGENT})
        tmp_path = exports_dir / "title.ratings.tsv.gz.tmp"
        with urlopen(req, timeout=60) as resp, tmp_path.open("wb") as out:
            while True:
                if stop_event is not None and stop_event.is_set():
                    tmp_path.unlink(missing_ok=True)
                    return {"processed": 0, "stored": 0, "matchedCatalog": 0, "notFound": 0, "failed": 0}
                chunk = resp.read(131072)
                if not chunk:
                    break
                out.write(chunk)
        tmp_path.replace(ratings_path)

    store = CatalogStore(database_path, write_lock=db_write_lock)
    processed = stored = matched = 0
    now = datetime.now(timezone.utc).isoformat()
    try:
        # Load known imdb_ids from media_catalog so we only persist & update relevant ratings (fast!)
        catalog_imdb_ids = {
            str(r[0])
            for r in store.connection.execute(
                "SELECT imdb_id FROM media_catalog WHERE imdb_id IS NOT NULL"
            ).fetchall()
            if r[0]
        }
        batch: list[tuple[str, float, int, str]] = []
        with gzip.open(ratings_path, mode="rt", encoding="utf-8", errors="replace") as fh:
            header = fh.readline()
            if not header:
                raise ValueError("IMDb ratings TSV file is empty")
            for line in fh:
                if stop_event is not None and stop_event.is_set():
                    break
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3:
                    continue
                processed += 1
                iid = parts[0].strip()
                if catalog_imdb_ids and iid not in catalog_imdb_ids:
                    continue
                try:
                    avg = float(parts[1])
                    votes = int(parts[2])
                except ValueError:
                    continue
                batch.append((iid, avg, votes, now))
                if len(batch) >= 5000:
                    stored += store.upsert_imdb_ratings_batch(batch)
                    batch.clear()
                    if progress_callback is not None:
                        progress_callback(processed, stored, 0, stored, "imdb")
        if batch:
            stored += store.upsert_imdb_ratings_batch(batch)
            batch.clear()

        # Recompute blended weighted_rating and smarter ds_eligible for matched catalog rows
        if not (stop_event is not None and stop_event.is_set()):
            matched = _apply_imdb_ratings_to_catalog(store, stop_event=stop_event)
        store.checkpoint_wal_passive()
        if progress_callback is not None:
            progress_callback(processed, stored, 0, matched, "imdb")
        return {
            "processed": processed,
            "stored": stored,
            "matchedCatalog": matched,
            "notFound": 0,
            "failed": 0,
        }
    finally:
        store.close()


def _apply_imdb_ratings_to_catalog(
    store: CatalogStore, *, stop_event: threading.Event | None = None
) -> int:
    rows = store.connection.execute(
        """
        SELECT m.media_type, m.tmdb_id, m.adult, m.video, m.status, m.overview,
               m.vote_average, m.vote_count, m.popularity, m.tv_type,
               m.number_of_episodes, m.poster_path, m.imdb_id,
               ir.average_rating, ir.num_votes
        FROM media_catalog m
        JOIN imdb_ratings ir ON ir.imdb_id = m.imdb_id
        WHERE m.adult = 0
        """
    ).fetchall()
    updates: list[tuple[float | None, int, str, int]] = []
    updated = 0
    for r in rows:
        if stop_event is not None and stop_event.is_set():
            break
        mtype, tid = r[0], int(r[1])
        blended = compute_blended_rating(r[6], r[7], r[13], r[14])
        eligible = int(
            evaluate_ds_eligibility(
                adult=r[2],
                video=r[3],
                status=r[4],
                overview=r[5],
                vote_count=r[7],
                tv_type=r[9],
                media_type=mtype,
                number_of_episodes=r[10],
                imdb_votes=int(r[14]),
                popularity=r[8],
                has_imdb=bool(r[12]),
                has_poster=bool(r[11]),
            )
        )
        updates.append((blended, eligible, mtype, tid))
        if len(updates) >= 5000:
            with store._write_tx():
                store.connection.executemany(
                    "UPDATE media_catalog SET weighted_rating = COALESCE(?, weighted_rating), ds_eligible = ? WHERE media_type = ? AND tmdb_id = ?",
                    updates,
                )
            updated += len(updates)
            updates.clear()
    if updates:
        with store._write_tx():
            store.connection.executemany(
                "UPDATE media_catalog SET weighted_rating = COALESCE(?, weighted_rating), ds_eligible = ? WHERE media_type = ? AND tmdb_id = ?",
                updates,
            )
        updated += len(updates)
    return updated


def mine_wikidata_metadata(
    database_path: Path,
    *,
    limit: int | None = None,
    batch_size: int = 50,
    requests_per_second: float = 4.0,
    stop_on_error: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, int]:
    """Batch-fetch Wikidata claims (50 Q-IDs/call) for awards, nominations, movements, adaptations & external IDs."""
    batch_size = max(1, min(int(batch_size), 50))
    interval = 1.0 / max(0.5, min(float(requests_per_second), 10.0))

    store = CatalogStore(database_path, write_lock=db_write_lock)
    processed = stored = not_found = failed = 0
    consecutive_errors = 0
    try:
        limit_sql = "LIMIT ?" if limit is not None else ""
        params: list[Any] = [int(limit)] if limit is not None else []
        qids = [
            str(r[0]).strip()
            for r in store.connection.execute(
                f"""
                SELECT DISTINCT m.wikidata_id
                FROM media_catalog m
                LEFT JOIN wikidata_metadata wm ON wm.wikidata_id = m.wikidata_id
                WHERE m.wikidata_id IS NOT NULL
                  AND m.wikidata_id LIKE 'Q%'
                  AND m.adult = 0
                  AND wm.wikidata_id IS NULL
                ORDER BY m.ds_eligible DESC, m.popularity DESC
                {limit_sql}
                """,
                params,
            ).fetchall()
        ]

        for start in range(0, len(qids), batch_size):
            if stop_event is not None and stop_event.is_set():
                break
            chunk = qids[start : start + batch_size]
            query = urlencode(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(chunk),
                    "props": "claims",
                    "format": "json",
                }
            )
            url = f"{WIKIDATA_API_URL}?{query}"
            req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            t0 = time.monotonic()
            try:
                with opener(req, timeout=30) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                consecutive_errors = 0
            except (HTTPError, URLError, TimeoutError, OSError, HTTPException, json.JSONDecodeError) as err:
                failed += len(chunk)
                processed += len(chunk)
                consecutive_errors += 1
                if stop_on_error or consecutive_errors >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(f"Wikidata batch failed: {err}") from err
                time.sleep(min(2.0 * consecutive_errors, 15.0))
                continue

            entities = body.get("entities") if isinstance(body, dict) else {}
            if not isinstance(entities, dict):
                entities = {}
            now = datetime.now(timezone.utc).isoformat()
            db_rows: list[tuple[Any, ...]] = []
            for qid in chunk:
                processed += 1
                ent = entities.get(qid)
                if not isinstance(ent, dict) or "missing" in ent:
                    not_found += 1
                    db_rows.append((qid, "[]", "[]", "[]", "[]", None, None, None, 0, now, "not_found"))
                    continue
                extracted = _extract_wikidata_claims(ent)
                db_rows.append(
                    (
                        qid,
                        json.dumps(extracted["awards"], separators=(",", ":")),
                        json.dumps(extracted["nominations"], separators=(",", ":")),
                        json.dumps(extracted["movements"], separators=(",", ":")),
                        json.dumps(extracted["based_on"], separators=(",", ":")),
                        extracted["rotten_tomatoes_id"],
                        extracted["metacritic_id"],
                        extracted["letterboxd_id"],
                        len(extracted["awards"]),
                        now,
                        "fetched",
                    )
                )
                stored += 1
            store.upsert_wikidata_metadata_batch(db_rows)
            if progress_callback is not None:
                numeric_qid = int(chunk[-1][1:]) if chunk[-1][1:].isdigit() else processed
                progress_callback(processed, stored, not_found, numeric_qid, "wikidata")
            elapsed = time.monotonic() - t0
            if elapsed < interval:
                if stop_event is not None:
                    stop_event.wait(interval - elapsed)
                else:
                    time.sleep(interval - elapsed)

        store.checkpoint_wal_passive()
        return {
            "processed": processed,
            "stored": stored,
            "notFound": not_found,
            "failed": failed,
        }
    finally:
        store.close()


def mine_collection_details(
    database_path: Path,
    access_token: str,
    *,
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 25.0,
    stop_on_error: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Fetch full `/collection/{id}` metadata for all collections lacking details."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, _mt: store.record_ingestion_error("collection_details", msg, tid, None),
    )
    processed = stored = not_found = failed = 0
    consecutive_transport_failures = 0
    workers = recommend_worker_count(requests_per_second, stop_on_error=stop_on_error)

    try:
        limit_sql = "LIMIT ?" if limit is not None else ""
        params: list[Any] = [int(limit)] if limit is not None else []
        candidates = [
            ("collection", int(r[0]))
            for r in store.connection.execute(
                f"""
                SELECT c.id
                FROM collections c
                LEFT JOIN enrichment_progress_state eps
                  ON eps.stage = 'collection_details'
                 AND eps.entity_type = 'collection'
                 AND eps.entity_id = CAST(c.id AS TEXT)
                WHERE c.details_fetched_at IS NULL
                  AND COALESCE(eps.status, '') NOT IN ('fetched', 'not_found', 'rejected')
                ORDER BY c.id ASC
                {limit_sql}
                """,
                params,
            ).fetchall()
        ]

        def fetch_one(pair: tuple[str, int]) -> tuple[str, Any]:
            _, cid = pair
            if stop_event is not None and stop_event.is_set():
                return ("stopped", None)
            try:
                return ("ok", client.fetch_collection(cid, language=language))
            except IngestionStopped:
                return ("stopped", None)
            except TmdbApiError as err:
                return ("api_error", err)
            except (RuntimeError, ValueError, OSError, HTTPException) as err:
                return ("transport_error", err)

        def handle_one(pair: tuple[str, int], outcome: tuple[str, Any]) -> None:
            nonlocal processed, stored, not_found, failed, consecutive_transport_failures
            _, cid = pair
            kind, value = outcome
            if kind == "stopped":
                return
            processed += 1
            if kind == "api_error":
                err: TmdbApiError = value
                consecutive_transport_failures = 0
                st = ingestion_status_for_http_error(err.status)
                store.mark_enrichment_progress("collection_details", "collection", cid, st, error=str(err))
                if st == "not_found":
                    not_found += 1
                else:
                    failed += 1
                    if err.status in {401, 403}:
                        raise RuntimeError("TMDB rejected credentials during collection mining.") from err
                return
            if kind == "transport_error":
                consecutive_transport_failures += 1
                failed += 1
                store.mark_enrichment_progress("collection_details", "collection", cid, "failed", error=str(value))
                if stop_on_error or consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(f"Collection mining stopped: {value}") from value
                return
            consecutive_transport_failures = 0
            if value is None:
                not_found += 1
                store.mark_enrichment_progress("collection_details", "collection", cid, "not_found")
                return
            try:
                store.store_collection_details(value)
                store.mark_enrichment_progress("collection_details", "collection", cid, "fetched")
                stored += 1
            except (sqlite3.Error, ValueError, TypeError) as err:
                st = "rejected" if is_non_retryable_payload_error(err) else "failed"
                store.mark_enrichment_progress("collection_details", "collection", cid, st, error=str(err))
                if st == "failed":
                    failed += 1
            if stored % 500 == 0:
                store.checkpoint_wal_passive()
            if progress_callback is not None:
                progress_callback(processed, stored, not_found, cid, "collection")

        _run_concurrent_pairs(
            candidates,
            workers=workers,
            stop_event=stop_event,
            fetch_fn=fetch_one,
            handle_fn=handle_one,
            thread_prefix="tmdb-collections",
        )
        store.checkpoint_wal_passive()
        return {"processed": processed, "stored": stored, "notFound": not_found, "failed": failed}
    finally:
        store.close()


def mine_person_details(
    database_path: Path,
    access_token: str,
    *,
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 25.0,
    stop_on_error: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Fetch `/person/{id}` biographies & metadata, prioritizing user favorites then popular credited people."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, _mt: store.record_ingestion_error("person_details", msg, tid, None),
    )
    processed = stored = not_found = failed = 0
    consecutive_transport_failures = 0
    workers = recommend_worker_count(requests_per_second, stop_on_error=stop_on_error)

    try:
        # 1. User favorite people first, 2. Most popular people in people table
        fav_ids = [
            int(r[0])
            for r in store.connection.execute(
                """
                SELECT DISTINCT ufp.person_id
                FROM user_favorite_people ufp
                LEFT JOIN people p ON p.id = ufp.person_id
                LEFT JOIN enrichment_progress_state eps
                  ON eps.stage = 'person_details'
                 AND eps.entity_type = 'person'
                 AND eps.entity_id = CAST(ufp.person_id AS TEXT)
                WHERE COALESCE(p.details_fetched_at, '') = ''
                  AND COALESCE(eps.status, '') NOT IN ('fetched', 'not_found', 'rejected')
                """
            ).fetchall()
        ]
        seen = set(fav_ids)
        remaining_limit = None if limit is None else max(0, int(limit) - len(fav_ids))
        other_ids: list[int] = []
        if remaining_limit is None or remaining_limit > 0:
            lim_sql = "LIMIT ?" if remaining_limit is not None else ""
            lim_params: list[Any] = [remaining_limit] if remaining_limit is not None else []
            for r in store.connection.execute(
                f"""
                SELECT p.id
                FROM people p
                LEFT JOIN enrichment_progress_state eps
                  ON eps.stage = 'person_details'
                 AND eps.entity_type = 'person'
                 AND eps.entity_id = CAST(p.id AS TEXT)
                WHERE p.details_fetched_at IS NULL
                  AND COALESCE(eps.status, '') NOT IN ('fetched', 'not_found', 'rejected')
                ORDER BY COALESCE(p.popularity, 0.0) DESC, p.id ASC
                {lim_sql}
                """,
                lim_params,
            ).fetchall():
                pid = int(r[0])
                if pid not in seen:
                    seen.add(pid)
                    other_ids.append(pid)

        candidates = [("person", pid) for pid in (*fav_ids, *other_ids)]
        if limit is not None:
            candidates = candidates[: int(limit)]

        def fetch_one(pair: tuple[str, int]) -> tuple[str, Any]:
            _, pid = pair
            if stop_event is not None and stop_event.is_set():
                return ("stopped", None)
            try:
                return ("ok", client.fetch_person(pid, language=language))
            except IngestionStopped:
                return ("stopped", None)
            except TmdbApiError as err:
                return ("api_error", err)
            except (RuntimeError, ValueError, OSError, HTTPException) as err:
                return ("transport_error", err)

        def handle_one(pair: tuple[str, int], outcome: tuple[str, Any]) -> None:
            nonlocal processed, stored, not_found, failed, consecutive_transport_failures
            _, pid = pair
            kind, value = outcome
            if kind == "stopped":
                return
            processed += 1
            if kind == "api_error":
                err: TmdbApiError = value
                consecutive_transport_failures = 0
                st = ingestion_status_for_http_error(err.status)
                store.mark_enrichment_progress("person_details", "person", pid, st, error=str(err))
                if st == "not_found":
                    not_found += 1
                else:
                    failed += 1
                    if err.status in {401, 403}:
                        raise RuntimeError("TMDB rejected credentials during people mining.") from err
                return
            if kind == "transport_error":
                consecutive_transport_failures += 1
                failed += 1
                store.mark_enrichment_progress("person_details", "person", pid, "failed", error=str(value))
                if stop_on_error or consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(f"People mining stopped: {value}") from value
                return
            consecutive_transport_failures = 0
            if value is None:
                not_found += 1
                store.mark_enrichment_progress("person_details", "person", pid, "not_found")
                return
            if bool(value.get("adult")):
                store.mark_enrichment_progress("person_details", "person", pid, "rejected", error="adult")
                return
            try:
                store.store_person_details(value)
                store.mark_enrichment_progress("person_details", "person", pid, "fetched")
                stored += 1
            except (sqlite3.Error, ValueError, TypeError) as err:
                st = "rejected" if is_non_retryable_payload_error(err) else "failed"
                store.mark_enrichment_progress("person_details", "person", pid, st, error=str(err))
                if st == "failed":
                    failed += 1
            if stored % 500 == 0:
                store.checkpoint_wal_passive()
            if progress_callback is not None:
                progress_callback(processed, stored, not_found, pid, "person")

        _run_concurrent_pairs(
            candidates,
            workers=workers,
            stop_event=stop_event,
            fetch_fn=fetch_one,
            handle_fn=handle_one,
            thread_prefix="tmdb-people",
        )
        store.checkpoint_wal_passive()
        return {"processed": processed, "stored": stored, "notFound": not_found, "failed": failed}
    finally:
        store.close()


def mine_tv_seasons(
    database_path: Path,
    access_token: str,
    *,
    limit: int | None = None,
    language: str = "en-US",
    requests_per_second: float = 25.0,
    stop_on_error: bool = False,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Fetch `/tv/{id}/season/{n}` episode ratings, air dates & guest stars for DS-eligible TV series."""
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests_per_second must be between 0.5 and 40")

    store = CatalogStore(database_path, write_lock=db_write_lock)
    client = TmdbClient(
        access_token,
        request_interval=1 / requests_per_second,
        stop_event=stop_event,
        retry_callback=lambda tid, msg, _mt: store.record_ingestion_error("tv_seasons", msg, tid, "tv"),
    )
    processed = stored = episodes_stored = not_found = failed = 0
    consecutive_transport_failures = 0
    workers = recommend_worker_count(requests_per_second, stop_on_error=stop_on_error)

    try:
        series_rows = store.connection.execute(
            """
            SELECT m.tmdb_id, COALESCE(m.number_of_seasons, 1)
            FROM media_catalog m
            WHERE m.media_type = 'tv'
              AND m.adult = 0
              AND m.tmdb_active = 1
              AND COALESCE(m.number_of_seasons, 0) > 0
            ORDER BY m.ds_eligible DESC, m.popularity DESC, m.tmdb_id ASC
            """
        ).fetchall()
        existing_seasons = {
            (int(r[0]), int(r[1]))
            for r in store.connection.execute("SELECT tmdb_id, season_number FROM tv_seasons").fetchall()
        }
        done_or_missing = {
            str(r[0])
            for r in store.connection.execute(
                "SELECT entity_id FROM enrichment_progress_state WHERE stage = 'tv_seasons' AND status IN ('fetched', 'not_found', 'rejected')"
            ).fetchall()
        }

        candidates: list[tuple[str, int]] = []
        season_lookup: dict[int, tuple[int, int]] = {}
        seq_id = 0
        for tid, n_seasons in series_rows:
            cap_seasons = min(int(n_seasons), 40)
            for snum in range(1, cap_seasons + 1):
                if (int(tid), snum) in existing_seasons:
                    continue
                key_str = f"{int(tid)}:{snum}"
                if key_str in done_or_missing:
                    continue
                seq_id += 1
                season_lookup[seq_id] = (int(tid), snum)
                candidates.append(("tv_season", seq_id))
                if limit is not None and len(candidates) >= int(limit):
                    break
            if limit is not None and len(candidates) >= int(limit):
                break

        def fetch_one(pair: tuple[str, int]) -> tuple[str, Any]:
            _, sid = pair
            tid, snum = season_lookup[sid]
            if stop_event is not None and stop_event.is_set():
                return ("stopped", None)
            try:
                return ("ok", client.fetch_tv_season(tid, snum, language=language))
            except IngestionStopped:
                return ("stopped", None)
            except TmdbApiError as err:
                return ("api_error", err)
            except (RuntimeError, ValueError, OSError, HTTPException) as err:
                return ("transport_error", err)

        def handle_one(pair: tuple[str, int], outcome: tuple[str, Any]) -> None:
            nonlocal processed, stored, episodes_stored, not_found, failed, consecutive_transport_failures
            _, sid = pair
            tid, snum = season_lookup[sid]
            key_str = f"{tid}:{snum}"
            kind, value = outcome
            if kind == "stopped":
                return
            processed += 1
            if kind == "api_error":
                err: TmdbApiError = value
                consecutive_transport_failures = 0
                st = ingestion_status_for_http_error(err.status)
                store.mark_enrichment_progress("tv_seasons", "tv", key_str, st, error=str(err))
                if st == "not_found":
                    not_found += 1
                else:
                    failed += 1
                    if err.status in {401, 403}:
                        raise RuntimeError("TMDB rejected credentials during TV season mining.") from err
                return
            if kind == "transport_error":
                consecutive_transport_failures += 1
                failed += 1
                store.mark_enrichment_progress("tv_seasons", "tv", key_str, "failed", error=str(value))
                if stop_on_error or consecutive_transport_failures >= MAX_CONSECUTIVE_TRANSPORT_FAILURES:
                    raise RuntimeError(f"TV season mining stopped: {value}") from value
                return
            consecutive_transport_failures = 0
            if value is None:
                not_found += 1
                store.mark_enrichment_progress("tv_seasons", "tv", key_str, "not_found")
                return
            try:
                with store._write_tx():
                    ep_cnt = store.store_tv_season_details(tid, value, in_tx=True)
                    store.mark_enrichment_progress("tv_seasons", "tv", key_str, "fetched", in_tx=True)
                stored += 1
                episodes_stored += ep_cnt
            except (sqlite3.Error, ValueError, TypeError) as err:
                store.mark_enrichment_progress("tv_seasons", "tv", key_str, "failed", error=str(err))
                failed += 1
            if stored % 300 == 0:
                store.checkpoint_wal_passive()
            if progress_callback is not None:
                progress_callback(processed, stored, not_found, tid, "tv")

        _run_concurrent_pairs(
            candidates,
            workers=workers,
            stop_event=stop_event,
            fetch_fn=fetch_one,
            handle_fn=handle_one,
            thread_prefix="tmdb-tv-seasons",
        )
        store.checkpoint_wal_passive()
        return {
            "processed": processed,
            "stored": stored,
            "episodesStored": episodes_stored,
            "notFound": not_found,
            "failed": failed,
        }
    finally:
        store.close()


def compute_popularity_momentum(
    database_path: Path,
    exports_dir: Path,
    *,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """Diff consecutive daily TMDB export snapshots in `exports_dir` to compute 1d/7d popularity velocity."""
    store = CatalogStore(database_path, write_lock=db_write_lock)
    now = datetime.now(timezone.utc).isoformat()
    total_stored = 0
    latest_date_overall: str | None = None

    try:
        for media_type, prefix in (("movie", "movie_ids_"), ("tv", "tv_series_ids_")):
            if stop_event is not None and stop_event.is_set():
                break
            dated_files: list[tuple[str, Path]] = []
            for fp in exports_dir.glob(f"{prefix}*.json.gz"):
                m = EXPORT_DATE_RE.search(fp.name)
                if m:
                    iso_d = f"{m.group('yyyy')}-{m.group('mm')}-{m.group('dd')}"
                    dated_files.append((iso_d, fp))
            dated_files.sort(key=lambda x: x[0])
            if not dated_files:
                continue

            latest_date, latest_path = dated_files[-1]
            latest_date_overall = max(latest_date_overall or latest_date, latest_date)
            prev_path = dated_files[-2][1] if len(dated_files) >= 2 else None
            week_path = dated_files[max(0, len(dated_files) - 8)][1] if len(dated_files) >= 2 else None

            def _read_pop_map(path: Path) -> dict[int, float]:
                out: dict[int, float] = {}
                with gzip.open(path, mode="rt", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if obj.get("adult"):
                            continue
                        tid = obj.get("id")
                        pop = obj.get("popularity")
                        if isinstance(tid, int) and tid > 0 and isinstance(pop, (int, float)):
                            out[tid] = float(pop)
                return out

            latest_map = _read_pop_map(latest_path)
            prev_map = _read_pop_map(prev_path) if prev_path else {}
            week_map = _read_pop_map(week_path) if week_path else prev_map

            batch: list[tuple[Any, ...]] = []
            for tid, latest_pop in latest_map.items():
                if stop_event is not None and stop_event.is_set():
                    break
                prev_pop = prev_map.get(tid)
                week_pop = week_map.get(tid)
                d1 = round(latest_pop - prev_pop, 4) if prev_pop is not None else 0.0
                d7 = round(latest_pop - week_pop, 4) if week_pop is not None else d1
                base_pop = max(0.5, week_pop if week_pop is not None else (prev_pop if prev_pop is not None else latest_pop))
                velocity = round(latest_pop / base_pop, 4)
                batch.append((media_type, tid, latest_date, latest_pop, prev_pop, d1, d7, velocity, now))
                if len(batch) >= 10_000:
                    total_stored += store.upsert_popularity_momentum_batch(batch)
                    batch.clear()
                    if progress_callback is not None:
                        progress_callback(total_stored, total_stored, 0, tid, media_type)
            if batch:
                total_stored += store.upsert_popularity_momentum_batch(batch)
                batch.clear()
                if progress_callback is not None:
                    progress_callback(total_stored, total_stored, 0, total_stored, media_type)

        store.checkpoint_wal_passive()
        return {
            "processed": total_stored,
            "stored": total_stored,
            "notFound": 0,
            "failed": 0,
            "latestDate": latest_date_overall,
        }
    finally:
        store.close()


def reindex_local_raw_payloads(
    database_path: Path,
    *,
    limit: int | None = None,
    stop_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
    db_write_lock: threading.Lock | None = None,
) -> dict[str, int]:
    """Locally re-extract lists, translations, images, TV aggregate_credits & smarter ds_eligible from media_raw_payloads."""
    store = CatalogStore(database_path, write_lock=db_write_lock)
    processed = stored = failed = 0
    try:
        # Load IMDb lookup map if available
        imdb_map = {
            str(r[0]): (float(r[1]), int(r[2]))
            for r in store.connection.execute(
                "SELECT imdb_id, average_rating, num_votes FROM imdb_ratings"
            ).fetchall()
        }
        limit_sql = "LIMIT ?" if limit is not None else ""
        params: list[Any] = [int(limit)] if limit is not None else []
        keys = [
            (str(r[0]), int(r[1]))
            for r in store.connection.execute(
                f"""
                SELECT p.media_type, p.tmdb_id
                FROM media_raw_payloads p
                JOIN media_catalog m
                  ON m.media_type = p.media_type AND m.tmdb_id = p.tmdb_id
                LEFT JOIN enrichment_progress_state eps
                  ON eps.stage = 'local_reindex'
                 AND eps.entity_type = p.media_type
                 AND eps.entity_id = CAST(p.tmdb_id AS TEXT)
                WHERE m.adult = 0
                  AND eps.entity_id IS NULL
                ORDER BY m.popularity DESC, m.tmdb_id ASC
                {limit_sql}
                """,
                params,
            ).fetchall()
        ]

        chunk_size = 200
        for start in range(0, len(keys), chunk_size):
            if stop_event is not None and stop_event.is_set():
                break
            chunk = keys[start : start + chunk_size]
            with store._write_tx():
                for mtype, tid in chunk:
                    if stop_event is not None and stop_event.is_set():
                        break
                    processed += 1
                    row = store.connection.execute(
                        "SELECT compression, payload_blob FROM media_raw_payloads WHERE media_type = ? AND tmdb_id = ?",
                        (mtype, tid),
                    ).fetchone()
                    if not row:
                        continue
                    try:
                        payload = decompress_payload(row[0], row[1])
                        key = (mtype, tid)
                        store._store_lists(payload.get("lists"), key)
                        store._store_translations(payload.get("translations"), key)
                        store._store_images(payload.get("images"), key)
                        store._store_videos(payload.get("videos"), key)
                        store._store_reviews(payload.get("reviews"), key)
                        if mtype == "tv":
                            store._store_tv_credits(
                                payload.get("created_by"),
                                payload.get("aggregate_credits"),
                                payload.get("credits"),
                                key,
                                compact=False,
                            )
                        ext_ids = payload.get("external_ids") if isinstance(payload.get("external_ids"), dict) else {}
                        iid = ext_ids.get("imdb_id") or payload.get("imdb_id")
                        imdb_avg, imdb_votes = imdb_map.get(str(iid), (None, None)) if iid else (None, None)
                        vavg = payload.get("vote_average")
                        vcnt = payload.get("vote_count")
                        blended = compute_blended_rating(vavg, vcnt, imdb_avg, imdb_votes)
                        genres_list = payload.get("genres")
                        ds_elig = int(
                            evaluate_ds_eligibility(
                                adult=bool(payload.get("adult")),
                                video=bool(payload.get("video")) if mtype == "movie" else False,
                                status=payload.get("status") if isinstance(payload.get("status"), str) else None,
                                overview=payload.get("overview") if isinstance(payload.get("overview"), str) else None,
                                vote_count=vcnt if isinstance(vcnt, int) else None,
                                tv_type=payload.get("type") if mtype == "tv" and isinstance(payload.get("type"), str) else None,
                                media_type=mtype,
                                number_of_episodes=payload.get("number_of_episodes") if mtype == "tv" and isinstance(payload.get("number_of_episodes"), int) else None,
                                imdb_votes=imdb_votes,
                                popularity=payload.get("popularity") if isinstance(payload.get("popularity"), (int, float)) else None,
                                has_imdb=bool(iid),
                                has_poster=bool(payload.get("poster_path")),
                                genre_count=len(genres_list) if isinstance(genres_list, list) else 0,
                            )
                        )
                        store.connection.execute(
                            "UPDATE media_catalog SET weighted_rating = COALESCE(?, weighted_rating), ds_eligible = ? WHERE media_type = ? AND tmdb_id = ?",
                            (blended, ds_elig, mtype, tid),
                        )
                        store.connection.execute(
                            """
                            INSERT INTO enrichment_progress_state (
                                stage, entity_type, entity_id, status, pages_fetched, total_pages, error, updated_at
                            ) VALUES ('local_reindex', ?, ?, 'fetched', 1, 1, NULL, ?)
                            ON CONFLICT(stage, entity_type, entity_id) DO UPDATE SET
                                status = 'fetched',
                                updated_at = excluded.updated_at
                            """,
                            (mtype, str(tid), datetime.now(timezone.utc).isoformat()),
                        )
                        stored += 1
                    except Exception:
                        failed += 1
            if progress_callback is not None and chunk:
                last_mt, last_tid = chunk[-1]
                progress_callback(processed, stored, 0, last_tid, last_mt)
            if stored % 2000 == 0:
                store.checkpoint_wal_passive()

        store.checkpoint_wal_passive()
        return {"processed": processed, "stored": stored, "notFound": 0, "failed": failed}
    finally:
        store.close()


def _run_concurrent_pairs(
    candidates: list[tuple[str, int]],
    *,
    workers: int,
    stop_event: threading.Event | None,
    fetch_fn: Callable[[tuple[str, int]], tuple[str, Any]],
    handle_fn: Callable[[tuple[str, int], tuple[str, Any]], None],
    thread_prefix: str,
) -> None:
    if workers <= 1:
        for pair in candidates:
            if stop_event is not None and stop_event.is_set():
                break
            outcome = fetch_fn(pair)
            if outcome[0] == "stopped":
                break
            handle_fn(pair, outcome)
        return

    in_flight_cap = workers * 2
    pair_iter = iter(candidates)
    in_flight: dict[Future[tuple[str, Any]], tuple[str, int]] = {}
    exhausted = False
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=thread_prefix)
    try:
        while not exhausted or in_flight:
            while (
                not exhausted
                and len(in_flight) < in_flight_cap
                and (stop_event is None or not stop_event.is_set())
            ):
                try:
                    nxt = next(pair_iter)
                except StopIteration:
                    exhausted = True
                    break
                in_flight[pool.submit(fetch_fn, nxt)] = nxt
            if stop_event is not None and stop_event.is_set():
                for fut in list(in_flight):
                    if fut.cancel():
                        in_flight.pop(fut, None)
                    elif fut.done():
                        pair = in_flight.pop(fut)
                        handle_fn(pair, fut.result())
                break
            if not in_flight:
                break
            done_futs, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
            for fut in done_futs:
                pair = in_flight.pop(fut)
                handle_fn(pair, fut.result())
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
