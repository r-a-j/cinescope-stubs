import argparse
import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .catalog_store import CatalogStore, decompress_payload, summarize_signal_stream
from .models import InteractionEvent, MediaKey, MediaType, SignalType
from .tmdb_exports import (
    compare_movie_exports,
    daily_export_path,
    discover_default_export,
    resolve_and_download_latest_pair,
)
from .tmdb_ingest import (
    DEFAULT_DATABASE,
    DEFAULT_ENV_FILE,
    DEFAULT_EXPORT,
    PROJECT_ROOT,
    ingest_export,
    iter_movie_records,
    load_access_token,
)


WEB_ROOT = PROJECT_ROOT / "web"
MAX_BATCH_SIZE = 10_000
BRAND_ASSETS = {
    "/assets/brand/logo-header.svg": ("assets/brand/logo-header.svg", "image/svg+xml"),
    "/assets/brand/favicon.png": ("assets/brand/favicon.png", "image/png"),
    "/assets/brand/BebasNeue-Regular.ttf": ("assets/brand/BebasNeue-Regular.ttf", "font/ttf"),
    "/assets/brand/Inter-Variable-Font-opsz-wght.ttf": (
        "assets/brand/Inter-Variable-Font-opsz-wght.ttf",
        "font/ttf",
    ),
}
TABLES = (
    "media_catalog",
    "media_raw_payloads",
    "genres",
    "media_genres",
    "keywords",
    "media_keywords",
    "people",
    "media_credits",
    "collections",
    "production_companies",
    "media_companies",
    "production_countries",
    "media_countries",
    "spoken_languages",
    "media_languages",
    "movie_release_dates",
    "media_edges",
    "media_watch_providers",
    "media_videos",
    "media_reviews",
    "media_alternative_titles",
    "interaction_events",
    "ingestion_state",
    "ingestion_errors",
    "movie_id_inventory",
    "movie_id_snapshot_changes",
)
SORT_COLUMNS = {
    "title": "title",
    "year": "release_date",
    "rating": "vote_average",
    "weighted": "weighted_rating",
    "votes": "vote_count",
    "popularity": "popularity",
    "fetched": "fetched_at",
}
CREW_ROLE_PRIORITY = {
    "Director": 1,
    "Co-Director": 2,
    "Screenplay": 3,
    "Writer": 4,
    "Story": 5,
    "Characters": 6,
    "Original Music Composer": 7,
    "Music": 8,
    "Director of Photography": 9,
    "Cinematography": 10,
    "Editor": 11,
    "Producer": 12,
    "Executive Producer": 13,
}


def _readonly_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"Catalog database does not exist: {path.name}")
    uri = f"{path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def _catalog_summary(connection: sqlite3.Connection) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT
            COUNT(*) AS movies,
            SUM(CASE WHEN tmdb_active = 1 THEN 1 ELSE 0 END) AS active_movies,
            SUM(CASE WHEN tmdb_active = 0 THEN 1 ELSE 0 END) AS inactive_movies,
            SUM(CASE WHEN ds_eligible = 1 THEN 1 ELSE 0 END) AS ds_eligible_movies,
            ROUND(AVG(CASE WHEN vote_count > 0 THEN vote_average END), 2) AS average_rating,
            SUM(CASE WHEN overview IS NOT NULL AND TRIM(overview) <> '' THEN 1 ELSE 0 END)
                AS movies_with_overview,
            SUM(CASE WHEN release_date IS NOT NULL AND release_date <> '' THEN 1 ELSE 0 END)
                AS movies_with_release_date
        FROM media_catalog
        WHERE media_type = 'movie'
        """
    ).fetchone()
    media_count = row["movies"] or 0
    return {
        "movies": media_count,
        "activeMovies": row["active_movies"] or 0,
        "inactiveMovies": row["inactive_movies"] or 0,
        "dsEligibleMovies": row["ds_eligible_movies"] or 0,
        "averageRating": row["average_rating"],
        "overviewCoverage": row["movies_with_overview"] or 0,
        "releaseDateCoverage": row["movies_with_release_date"] or 0,
        "genreLinks": connection.execute("SELECT COUNT(*) FROM media_genres").fetchone()[0],
        "keywordLinks": connection.execute("SELECT COUNT(*) FROM media_keywords").fetchone()[0],
        "creditLinks": connection.execute("SELECT COUNT(*) FROM media_credits").fetchone()[0],
        "people": connection.execute("SELECT COUNT(*) FROM people").fetchone()[0],
        "recommendationEdges": connection.execute(
            "SELECT COUNT(*) FROM media_edges"
        ).fetchone()[0],
        "interactionEvents": connection.execute(
            "SELECT COUNT(*) FROM interaction_events"
        ).fetchone()[0],
    }


def _serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _batch_user_signals(
    connection: sqlite3.Connection,
    tmdb_ids: list[int],
    media_type: str = "movie",
    user_id: str = "local",
) -> dict[int, dict[str, bool]]:
    if not tmdb_ids:
        return {}
    placeholders = ",".join("?" for _ in tmdb_ids)
    rows = connection.execute(
        f"""
        SELECT tmdb_id, signal_type
        FROM interaction_events
        WHERE user_id = ? AND media_type = ? AND tmdb_id IN ({placeholders})
        ORDER BY occurred_at ASC, rowid ASC
        """,
        (user_id, media_type, *tmdb_ids),
    ).fetchall()
    grouped: dict[int, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["tmdb_id"], []).append(row["signal_type"])
    return {tid: summarize_signal_stream(sigs) for tid, sigs in grouped.items()}


def _matching_signal_ids(
    connection: sqlite3.Connection,
    signal_filter: str,
    media_type: str = "movie",
    user_id: str = "local",
) -> list[int]:
    rows = connection.execute(
        """
        SELECT tmdb_id, signal_type
        FROM interaction_events
        WHERE user_id = ? AND media_type = ?
        ORDER BY occurred_at ASC, rowid ASC
        """,
        (user_id, media_type),
    ).fetchall()
    grouped: dict[int, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["tmdb_id"], []).append(row["signal_type"])
    return [
        tid
        for tid, sigs in grouped.items()
        if summarize_signal_stream(sigs).get(signal_filter, False)
    ]


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        database_path: Path,
        export_path: Path | None = None,
        env_file: Path = DEFAULT_ENV_FILE,
        export_directory: Path = PROJECT_ROOT / "data" / "exports",
    ):
        self.database_path = database_path
        # Always ensure database and schema exist so cold starts never return 503.
        store = CatalogStore(self.database_path)
        store.close()

        if export_path is None or export_path == DEFAULT_EXPORT:
            self.export_path = discover_default_export(PROJECT_ROOT, self.database_path)
        else:
            self.export_path = export_path

        self.export_directory = export_directory
        self.env_file = env_file
        self.ingestion_lock = threading.Lock()
        self.operation_lock = threading.Lock()
        self.db_write_lock = threading.Lock()
        self.ingestion_stop_event: threading.Event | None = None
        self.inventory_lock = threading.Lock()
        self.snapshot_lock = threading.Lock()
        self.inventory_fingerprint: tuple[str, int, int] | None = None
        self.ingestion: dict[str, Any] = {
            "status": "idle",
            "target": None,
            "strategy": "popularity",
            "minPopularity": None,
            "excludeVideo": True,
            "requestsPerSecond": 5,
            "stopOnError": False,
            "startedAt": None,
            "finishedAt": None,
            "processed": 0,
            "stored": 0,
            "notFound": 0,
            "error": None,
        }
        self.export_refresh: dict[str, Any] = {
            "status": "idle",
            "startedAt": None,
            "finishedAt": None,
            "error": None,
            "comparison": None,
        }
        super().__init__(server_address, DashboardHandler)

    def _refresh_inventory(self, export_path: Path) -> None:
        if not export_path.is_file():
            raise FileNotFoundError(f"TMDB movie export file is unavailable: {export_path.name}")
        file_stat = export_path.stat()
        fingerprint = (str(export_path.resolve()), file_stat.st_size, file_stat.st_mtime_ns)
        if self.inventory_fingerprint == fingerprint:
            return
        with self.db_write_lock:
            store = CatalogStore(self.database_path)
            try:
                store.replace_movie_id_inventory(
                    iter_movie_records(export_path),
                    export_path,
                    self._export_date(export_path),
                    self._snapshot_token(export_path, file_stat.st_size, file_stat.st_mtime_ns),
                )
            finally:
                store.close()
        self.inventory_fingerprint = fingerprint

    def progress_snapshot(self) -> dict[str, Any]:
        with self.inventory_lock:
            export_path = self.export_path
            if not export_path.is_file():
                return {
                    "available": False,
                    "source": None,
                    "total": 0,
                    "enriched": 0,
                    "remaining": 0,
                    "percent": 0,
                }
            self._refresh_inventory(export_path)
            connection = _readonly_connection(self.database_path)
            try:
                cached = connection.execute(
                    "SELECT value FROM dashboard_state WHERE key = 'movie_inventory_count'"
                ).fetchone()
                if cached and str(cached["value"]).isdigit():
                    total = int(cached["value"])
                else:
                    total = connection.execute(
                        "SELECT COUNT(*) FROM movie_id_inventory"
                    ).fetchone()[0]
                enriched = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM media_catalog m
                    JOIN movie_id_inventory i ON i.tmdb_id = m.tmdb_id
                    WHERE m.media_type = 'movie'
                    """
                ).fetchone()[0]
            finally:
                connection.close()
        return {
            "available": True,
            "source": export_path.name,
            "total": total,
            "enriched": enriched,
            "remaining": max(0, total - enriched),
            "percent": round(enriched * 100 / total, 2) if total else 0,
        }

    def start_ingestion(
        self,
        limit: int | None,
        *,
        strategy: str = "sequential",
        min_popularity: float | None = None,
        exclude_video: bool = False,
        requests_per_second: float = 5.0,
        stop_on_error: bool = True,
        retry_failed: bool = True,
    ) -> bool:
        if not self.export_path.is_file():
            return False
        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] in {"running", "stopping"}
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                return False
            export_path = self.export_path
            with self.ingestion_lock:
                self.ingestion = {
                    "status": "running",
                    "target": limit,
                    "strategy": strategy,
                    "minPopularity": min_popularity,
                    "excludeVideo": exclude_video,
                    "requestsPerSecond": requests_per_second,
                    "stopOnError": stop_on_error,
                    "startedAt": datetime.now(timezone.utc).isoformat(),
                    "finishedAt": None,
                    "processed": 0,
                    "stored": 0,
                    "notFound": 0,
                    "error": None,
                }
                stop_event = threading.Event()
                self.ingestion_stop_event = stop_event
        worker = threading.Thread(
            target=self._run_ingestion,
            args=(limit, export_path, stop_event),
            kwargs={
                "strategy": strategy,
                "min_popularity": min_popularity,
                "exclude_video": exclude_video,
                "requests_per_second": requests_per_second,
                "stop_on_error": stop_on_error,
                "retry_failed": retry_failed,
            },
            name="tmdb-ingestion",
            daemon=True,
        )
        worker.start()
        return True

    def stop_ingestion(self) -> bool:
        with self.ingestion_lock:
            if self.ingestion["status"] != "running" or self.ingestion_stop_event is None:
                return False
            self.ingestion["status"] = "stopping"
            self.ingestion_stop_event.set()
            return True

    def _run_ingestion(
        self,
        limit: int | None,
        export_path: Path,
        stop_event: threading.Event,
        *,
        strategy: str = "sequential",
        min_popularity: float | None = None,
        exclude_video: bool = False,
        requests_per_second: float = 5.0,
        stop_on_error: bool = True,
        retry_failed: bool = True,
    ) -> None:
        def update_progress(processed: int, stored: int, not_found: int, tmdb_id: int) -> None:
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                    }
                )

        try:
            token = load_access_token(self.env_file)
            processed, stored, not_found = ingest_export(
                export_path,
                self.database_path,
                token,
                limit,
                "en-US",
                requests_per_second=requests_per_second,
                stop_event=stop_event,
                stop_on_error=stop_on_error,
                progress_callback=update_progress,
                strategy=strategy,
                min_popularity=min_popularity,
                exclude_video=exclude_video,
                retry_failed=retry_failed,
            )
            status = "stopped" if stop_event.is_set() else "completed"
            error = None
        except Exception as exception:
            status = "failed"
            error = str(exception)
            logging.getLogger(__name__).exception("TMDB ingestion failed")
            try:
                with self.db_write_lock:
                    store = CatalogStore(self.database_path)
                    try:
                        store.record_ingestion_error("run", error)
                    finally:
                        store.close()
            except (OSError, sqlite3.Error):
                logging.getLogger(__name__).exception("Unable to persist TMDB ingestion error")
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
            if status in {"completed", "stopped"}:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                    }
                )
            self.ingestion_stop_event = None

    def start_export_refresh(self) -> bool:
        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] in {"running", "stopping"}
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                return False
            with self.ingestion_lock:
                self.export_refresh = {
                    "status": "running",
                    "startedAt": datetime.now(timezone.utc).isoformat(),
                    "finishedAt": None,
                    "error": None,
                    "comparison": None,
                }
        worker = threading.Thread(
            target=self._run_export_refresh,
            name="tmdb-export-refresh",
            daemon=True,
        )
        worker.start()
        return True

    def _run_export_refresh(self) -> None:
        try:
            current_date, current_path, previous_date, previous_path = (
                resolve_and_download_latest_pair(self.export_directory)
            )
            with self.snapshot_lock:
                comparison, added_records, removed_records = compare_movie_exports(
                    current_path, previous_path
                )
                comparison.update(
                    {
                        "currentDate": current_date.isoformat(),
                        "previousDate": previous_date.isoformat(),
                    }
                )
                with self.inventory_lock, self.db_write_lock:
                    file_stat = current_path.stat()
                    store = CatalogStore(self.database_path)
                    try:
                        store.replace_daily_movie_id_inventory(
                            iter_movie_records(current_path),
                            current_path,
                            current_date.isoformat(),
                            comparison,
                            added_records,
                            removed_records,
                            self._snapshot_token(
                                current_path, file_stat.st_size, file_stat.st_mtime_ns
                            ),
                        )
                    finally:
                        store.close()
                    self.inventory_fingerprint = (
                        str(current_path.resolve()),
                        file_stat.st_size,
                        file_stat.st_mtime_ns,
                    )
                    self.export_path = current_path
            status = "completed"
            error = None
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exception:
            comparison = None
            status = "failed"
            error = str(exception)
        with self.ingestion_lock:
            self.export_refresh.update(
                {
                    "status": status,
                    "comparison": comparison,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )

    def snapshot_comparison(self) -> dict[str, Any] | None:
        with self.snapshot_lock:
            if self.export_path.is_file():
                with self.inventory_lock:
                    self._refresh_inventory(self.export_path)
            if self.database_path.is_file():
                connection = _readonly_connection(self.database_path)
                try:
                    row = connection.execute(
                        """
                        SELECT value FROM dashboard_state
                        WHERE key = 'last_snapshot_comparison'
                        """
                    ).fetchone()
                finally:
                    connection.close()
                if row:
                    saved = json.loads(row["value"])
                    if saved.get("currentDate") == self._export_date(self.export_path):
                        return saved

            current_date = self._export_date(self.export_path)
            if current_date is None:
                return None
            parsed_date = datetime.strptime(current_date, "%Y-%m-%d").date()
            previous_date = parsed_date - timedelta(days=1)
            previous_path = daily_export_path(self.export_path.parent, previous_date)
            if not self.export_path.is_file() or not previous_path.is_file():
                return None

            comparison, added_records, removed_records = compare_movie_exports(
                self.export_path, previous_path
            )
            comparison.update(
                {
                    "currentDate": current_date,
                    "previousDate": previous_date.isoformat(),
                }
            )
            with self.inventory_lock, self.db_write_lock:
                store = CatalogStore(self.database_path)
                try:
                    store.store_snapshot_comparison(
                        current_date,
                        comparison,
                        added_records,
                        removed_records,
                        self._snapshot_token(self.export_path),
                    )
                finally:
                    store.close()
            return comparison

    def record_user_interaction(
        self, tmdb_id: int, signal_type: SignalType, media_type: MediaType = MediaType.MOVIE
    ) -> dict[str, Any]:
        event = InteractionEvent(
            key=MediaKey(media_type, tmdb_id),
            signal_type=signal_type,
            occurred_at=datetime.now(timezone.utc),
        )
        with self.db_write_lock:
            store = CatalogStore(self.database_path)
            try:
                signals = store.record_interaction(event)
            finally:
                store.close()
        return {"eventId": str(event.event_id), "tmdbId": tmdb_id, "signals": signals}

    @staticmethod
    def _export_date(path: Path) -> str | None:
        try:
            return datetime.strptime(path.name, "movie_ids_%m_%d_%Y.json.gz").date().isoformat()
        except ValueError:
            return None

    @staticmethod
    def _snapshot_token(
        path: Path, size: int | None = None, modified_ns: int | None = None
    ) -> str:
        if size is not None and modified_ns is not None:
            return f"{path.resolve()}:{size}:{modified_ns}"
        file_stat = path.stat()
        return f"{path.resolve()}:{file_stat.st_size}:{file_stat.st_mtime_ns}"

    def ingestion_snapshot(self) -> dict[str, Any]:
        with self.ingestion_lock:
            return dict(self.ingestion)

    def export_refresh_snapshot(self) -> dict[str, Any]:
        with self.ingestion_lock:
            return dict(self.export_refresh)


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardServer

    def do_GET(self) -> None:
        if not self._has_local_host():
            self._send_json(403, {"error": "Localhost access only"})
            return

        request = urlsplit(self.path)
        if request.path == "/":
            self._send_asset("index.html", "text/html; charset=utf-8")
        elif request.path == "/styles.css":
            self._send_asset("styles.css", "text/css; charset=utf-8")
        elif request.path == "/app.js":
            self._send_asset("app.js", "text/javascript; charset=utf-8")
        elif request.path in BRAND_ASSETS:
            asset_path, content_type = BRAND_ASSETS[request.path]
            self._send_asset(asset_path, content_type)
        elif request.path == "/api/overview":
            self._serve_overview()
        elif request.path == "/api/movies":
            self._serve_movies(parse_qs(request.query))
        elif request.path == "/api/genres":
            self._serve_genres()
        elif request.path == "/api/tables":
            self._serve_tables()
        elif request.path == "/api/ingestion":
            self._serve_ingestion()
        elif request.path == "/api/export":
            self._serve_export()
        elif request.path == "/api/changes":
            self._serve_changes(parse_qs(request.query))
        elif request.path == "/api/interactions":
            self._serve_interactions()
        elif request.path.startswith("/api/movies/"):
            self._serve_movie_detail(request.path.removeprefix("/api/movies/"))
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._has_local_host() or not self._has_local_origin():
            self._send_json(403, {"error": "Localhost access only"})
            return
        request_path = urlsplit(self.path).path
        if request_path == "/api/export/refresh":
            if self.server.start_export_refresh():
                self._send_json(202, {"status": "running"})
            else:
                self._send_json(409, {"error": "An ingestion or export refresh is already running"})
            return
        if request_path == "/api/ingestion/stop":
            if self.server.stop_ingestion():
                self._send_json(202, {"status": "stopping"})
            else:
                self._send_json(409, {"error": "No ingestion run is currently running"})
            return
        if request_path == "/api/interactions":
            self._handle_post_interaction()
            return
        if request_path != "/api/ingestion/start":
            self._send_json(404, {"error": "Not found"})
            return

        payload = self._read_json_body()
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return

        all_records = payload.get("all", False)
        limit = payload.get("limit")
        if all_records is True and "limit" not in payload:
            limit = None
        elif (
            all_records is not False
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_BATCH_SIZE
        ):
            self._send_json(
                400,
                {
                    "error": (
                        f"Provide all=true or an integer limit from 1 to {MAX_BATCH_SIZE}"
                    )
                },
            )
            return

        strategy = payload.get("strategy", "sequential")
        if strategy not in {"sequential", "popularity"}:
            self._send_json(400, {"error": "strategy must be 'popularity' or 'sequential'"})
            return

        min_pop = payload.get("minPopularity")
        if min_pop is not None:
            if isinstance(min_pop, bool) or not isinstance(min_pop, (int, float)) or min_pop < 0:
                self._send_json(400, {"error": "minPopularity must be a non-negative number"})
                return
            min_pop = float(min_pop)

        exclude_video = payload.get("excludeVideo", False)
        if not isinstance(exclude_video, bool):
            self._send_json(400, {"error": "excludeVideo must be a boolean"})
            return

        rps = payload.get("requestsPerSecond", 5)
        if isinstance(rps, bool) or not isinstance(rps, (int, float)) or not 0 < rps <= 40:
            self._send_json(400, {"error": "requestsPerSecond must be between 0.5 and 40"})
            return

        stop_on_error = payload.get("stopOnError", True)
        if not isinstance(stop_on_error, bool):
            self._send_json(400, {"error": "stopOnError must be a boolean"})
            return

        retry_failed = payload.get("retryFailed", True)
        if not isinstance(retry_failed, bool):
            self._send_json(400, {"error": "retryFailed must be a boolean"})
            return

        if not self.server.export_path.is_file():
            self._send_json(503, {"error": "TMDB movie export file is unavailable"})
            return
        if self.server.start_ingestion(
            limit,
            strategy=strategy,
            min_popularity=min_pop,
            exclude_video=exclude_video,
            requests_per_second=float(rps),
            stop_on_error=stop_on_error,
            retry_failed=retry_failed,
        ):
            self._send_json(
                202,
                {
                    "status": "running",
                    "target": limit,
                    "mode": "all" if limit is None else "batch",
                    "strategy": strategy,
                },
            )
        else:
            self._send_json(409, {"error": "An ingestion batch is already running"})

    def _read_json_body(self) -> Any | None:
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Expected application/json"})
            return None
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length < 1 or content_length > 4096:
            self._send_json(400, {"error": "Invalid request size"})
            return None
        try:
            return json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON body"})
            return None

    def _handle_post_interaction(self) -> None:
        payload = self._read_json_body()
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return
        tmdb_id = payload.get("tmdbId")
        raw_signal = payload.get("signalType")
        raw_media_type = payload.get("mediaType", "movie")
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            self._send_json(400, {"error": "tmdbId must be a positive integer"})
            return
        try:
            signal_type = SignalType(raw_signal)
            media_type = MediaType(raw_media_type)
        except ValueError:
            self._send_json(400, {"error": "Unsupported signalType or mediaType"})
            return
        try:
            result = self.server.record_user_interaction(tmdb_id, signal_type, media_type)
        except (OSError, sqlite3.Error, ValueError) as error:
            self._send_json(500, {"error": f"Unable to record interaction: {error}"})
            return
        self._send_json(201, result)

    def _serve_interactions(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            rows = connection.execute(
                """
                SELECT e.event_id, e.media_type, e.tmdb_id, e.signal_type, e.occurred_at,
                       c.title
                FROM interaction_events e
                LEFT JOIN media_catalog c
                  ON c.media_type = e.media_type AND c.tmdb_id = e.tmdb_id
                WHERE e.user_id = 'local'
                ORDER BY e.occurred_at DESC, e.rowid DESC
                LIMIT 30
                """
            ).fetchall()
            counts = {
                key: len(_matching_signal_ids(connection, key))
                for key in ("liked", "disliked", "watched", "watchlist", "dismissed")
            }
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read interactions: {error}"})
            return
        finally:
            connection.close()
        self._send_json(
            200,
            {
                "counts": counts,
                "recent": [_serialize_row(r) for r in rows],
            },
        )

    def _has_local_host(self) -> bool:
        host = self.headers.get("Host", "")
        hostname = urlsplit(f"//{host}").hostname
        return hostname in {"127.0.0.1", "localhost"}

    def _has_local_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        parsed = urlsplit(origin)
        try:
            origin_port = parsed.port
        except ValueError:
            return False
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and origin_port == self.server.server_port
        )

    def _connect(self) -> sqlite3.Connection | None:
        try:
            return _readonly_connection(self.server.database_path)
        except (OSError, sqlite3.Error) as error:
            self._send_json(503, {"error": str(error)})
            return None

    def _serve_overview(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            summary = _catalog_summary(connection)
            statuses = {
                row["status"]: row["count"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS count FROM ingestion_state GROUP BY status"
                )
            }
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read catalog summary: {error}"})
            return
        finally:
            connection.close()
        try:
            progress = self.server.progress_snapshot()
        except (OSError, ValueError, sqlite3.Error) as error:
            self._send_json(500, {"error": f"Unable to calculate ingestion progress: {error}"})
            return
        self._send_json(
            200,
            {
                "database": self.server.database_path.name,
                "catalog": summary,
                "progress": progress,
                "ingestionStatuses": statuses,
                "ingestion": self.server.ingestion_snapshot(),
            },
        )

    def _serve_movies(self, query: dict[str, list[str]]) -> None:
        try:
            page = max(1, int(query.get("page", ["1"])[0]))
            page_size = min(50, max(1, int(query.get("pageSize", ["20"])[0])))
            sort = query.get("sort", ["title"])[0]
            direction = query.get("direction", ["asc"])[0].lower()
            genre_id = int(query["genre"][0]) if query.get("genre") else None
            min_votes = int(query["minVotes"][0]) if query.get("minVotes") else 0
        except ValueError:
            self._send_json(400, {"error": "Invalid page, pageSize, minVotes, or genre filter"})
            return
        if sort not in SORT_COLUMNS or direction not in {"asc", "desc"}:
            self._send_json(400, {"error": "Invalid sort selection"})
            return

        ds_only = query.get("dsOnly", ["0"])[0] in {"1", "true"}
        hide_video = query.get("hideVideo", ["0"])[0] in {"1", "true"}
        signal_filter = query.get("signal", [""])[0].strip()
        if signal_filter and signal_filter not in {
            "liked",
            "disliked",
            "watched",
            "watchlist",
            "dismissed",
        }:
            self._send_json(400, {"error": "Invalid signal filter"})
            return

        search = query.get("q", [""])[0].strip()[:100]
        search_pattern = "%" + (
            search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ) + "%"
        conditions = ["m.media_type = 'movie'"]
        params: list[Any] = []
        if search:
            conditions.append(
                "(m.title LIKE ? ESCAPE '\\' OR m.original_title LIKE ? ESCAPE '\\')"
            )
            params.extend((search_pattern, search_pattern))
        if genre_id is not None:
            conditions.append(
                """
                EXISTS (
                    SELECT 1 FROM media_genres filter_genre
                    WHERE filter_genre.media_type = m.media_type
                      AND filter_genre.tmdb_id = m.tmdb_id
                      AND filter_genre.genre_id = ?
                )
                """
            )
            params.append(genre_id)
        if min_votes > 0:
            conditions.append("COALESCE(m.vote_count, 0) >= ?")
            params.append(min_votes)
        if ds_only:
            conditions.append("m.ds_eligible = 1")
        if hide_video:
            conditions.append("COALESCE(m.video, 0) = 0")

        connection = self._connect()
        if connection is None:
            return
        try:
            if signal_filter:
                matched_ids = _matching_signal_ids(connection, signal_filter)
                if not matched_ids:
                    self._send_json(
                        200,
                        {"page": page, "pageSize": page_size, "total": 0, "results": []},
                    )
                    return
                placeholders = ",".join("?" for _ in matched_ids)
                conditions.append(f"m.tmdb_id IN ({placeholders})")
                params.extend(matched_ids)

            where = " AND ".join(conditions)
            sort_column = SORT_COLUMNS[sort]
            order_by = "DESC" if direction == "desc" else "ASC"
            offset = (page - 1) * page_size

            total = connection.execute(
                f"SELECT COUNT(*) FROM media_catalog m WHERE {where}", params
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT
                    m.tmdb_id, m.title, m.original_title, m.release_date,
                    m.runtime_minutes, m.original_language, m.popularity,
                    m.vote_average, m.vote_count, m.weighted_rating,
                    m.ds_eligible, m.video, m.poster_path,
                    m.tmdb_active, m.inactive_since, m.fetched_at,
                    (SELECT GROUP_CONCAT(name, ', ')
                     FROM (
                         SELECT g.name
                         FROM media_genres mg JOIN genres g ON g.id = mg.genre_id
                         WHERE mg.media_type = m.media_type AND mg.tmdb_id = m.tmdb_id
                         ORDER BY g.name
                     )) AS genres,
                    (SELECT COUNT(*) FROM media_keywords mk
                     WHERE mk.media_type = m.media_type AND mk.tmdb_id = m.tmdb_id) AS keyword_count,
                    (SELECT COUNT(*) FROM media_credits mc
                     WHERE mc.media_type = m.media_type AND mc.tmdb_id = m.tmdb_id
                       AND mc.credit_type = 'cast') AS cast_count
                FROM media_catalog m
                WHERE {where}
                ORDER BY m.{sort_column} {order_by} NULLS LAST, m.tmdb_id
                LIMIT ? OFFSET ?
                """,
                (*params, page_size, offset),
            ).fetchall()

            serialized = [_serialize_row(row) for row in rows]
            signals_map = _batch_user_signals(
                connection, [item["tmdb_id"] for item in serialized]
            )
            for item in serialized:
                item["user_signals"] = signals_map.get(
                    item["tmdb_id"],
                    {
                        "liked": False,
                        "disliked": False,
                        "watched": False,
                        "watchlist": False,
                        "dismissed": False,
                    },
                )
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to search catalog: {error}"})
            return
        finally:
            connection.close()
        self._send_json(
            200,
            {
                "page": page,
                "pageSize": page_size,
                "total": total,
                "results": serialized,
            },
        )

    def _serve_genres(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            rows = connection.execute(
                """
                SELECT g.id, g.name, COUNT(mg.tmdb_id) AS movie_count
                FROM genres g
                JOIN media_genres mg ON mg.genre_id = g.id
                WHERE mg.media_type = 'movie'
                GROUP BY g.id, g.name
                ORDER BY g.name
                """
            ).fetchall()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read genres: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, {"results": [_serialize_row(row) for row in rows]})

    def _serve_tables(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            existing = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            results = [
                {
                    "name": name,
                    "rows": connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0],
                }
                for name in TABLES
                if name in existing
            ]
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to inspect catalog tables: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, {"results": results})

    def _serve_export(self) -> None:
        refresh = self.server.export_refresh_snapshot()
        if refresh["comparison"] is None:
            try:
                refresh["comparison"] = self.server.snapshot_comparison()
            except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
                self._send_json(500, {"error": f"Unable to read snapshot comparison: {error}"})
                return
        self._send_json(
            200,
            {
                "refresh": refresh,
                "activeExport": self.server.export_path.name,
            },
        )

    def _serve_changes(self, query: dict[str, list[str]]) -> None:
        scope = query.get("scope", ["snapshot"])[0]
        kind = query.get("kind", ["added"])[0]
        try:
            page = min(1_000_000, max(1, int(query.get("page", ["1"])[0])))
            page_size = min(100, max(1, int(query.get("pageSize", ["50"])[0])))
        except ValueError:
            self._send_json(400, {"error": "Invalid page or pageSize"})
            return
        valid_kinds = {
            "snapshot": {"added", "removed"},
            "enrichment": {"not_enriched", "missing_from_snapshot"},
        }
        if scope not in valid_kinds or kind not in valid_kinds[scope]:
            self._send_json(400, {"error": "Invalid change scope or category"})
            return

        try:
            self.server.progress_snapshot()
            comparison = self.server.snapshot_comparison()
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            self._send_json(500, {"error": f"Unable to prepare change view: {error}"})
            return

        search = query.get("q", [""])[0].strip()[:100]
        search_pattern = "%" + (
            search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ) + "%"
        if scope == "snapshot":
            select = """
                tmdb_id, original_title AS title, popularity, adult, video,
                change_type, comparison_date
            """
            from_clause = "movie_id_snapshot_changes"
            conditions = ["comparison_date = ?", "change_type = ?"]
            params: list[Any] = [
                (comparison or {}).get("currentDate", ""),
                kind,
            ]
            search_fields = "(CAST(tmdb_id AS TEXT) LIKE ? ESCAPE '\\' OR original_title LIKE ? ESCAPE '\\')"
        elif kind == "not_enriched":
            select = """
                inventory.tmdb_id, inventory.original_title AS title,
                inventory.popularity, inventory.adult, inventory.video,
                'not_enriched' AS change_type, NULL AS comparison_date
            """
            from_clause = """
                movie_id_inventory inventory
                LEFT JOIN media_catalog catalog
                  ON catalog.media_type = 'movie'
                 AND catalog.tmdb_id = inventory.tmdb_id
            """
            conditions = ["catalog.tmdb_id IS NULL"]
            params = []
            search_fields = "(CAST(inventory.tmdb_id AS TEXT) LIKE ? ESCAPE '\\' OR inventory.original_title LIKE ? ESCAPE '\\')"
        else:
            select = """
                catalog.tmdb_id, catalog.title, catalog.popularity, catalog.adult,
                catalog.video AS video, 'missing_from_snapshot' AS change_type,
                NULL AS comparison_date
            """
            from_clause = """
                media_catalog catalog
                LEFT JOIN movie_id_inventory inventory
                  ON inventory.tmdb_id = catalog.tmdb_id
            """
            conditions = ["catalog.media_type = 'movie'", "inventory.tmdb_id IS NULL"]
            params = []
            search_fields = "(CAST(catalog.tmdb_id AS TEXT) LIKE ? ESCAPE '\\' OR catalog.title LIKE ? ESCAPE '\\')"
        if search:
            conditions.append(search_fields)
            params.extend((search_pattern, search_pattern))
        where = " AND ".join(conditions)
        offset = (page - 1) * page_size
        order_clause = (
            "ORDER BY inventory.popularity DESC NULLS LAST, inventory.tmdb_id ASC"
            if scope == "enrichment" and kind == "not_enriched"
            else "ORDER BY 1"
        )

        connection = self._connect()
        if connection is None:
            return
        try:
            total = connection.execute(
                f"SELECT COUNT(*) FROM {from_clause} WHERE {where}", params
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT {select}
                FROM {from_clause}
                WHERE {where}
                {order_clause}
                LIMIT ? OFFSET ?
                """,
                (*params, page_size, offset),
            ).fetchall()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read catalog changes: {error}"})
            return
        finally:
            connection.close()
        self._send_json(
            200,
            {
                "scope": scope,
                "kind": kind,
                "comparison": comparison,
                "page": page,
                "pageSize": page_size,
                "total": total,
                "results": [_serialize_row(row) for row in rows],
            },
        )

    def _serve_movie_detail(self, raw_id: str) -> None:
        try:
            tmdb_id = int(raw_id)
        except ValueError:
            self._send_json(400, {"error": "Movie ID must be an integer"})
            return
        if tmdb_id <= 0:
            self._send_json(400, {"error": "Movie ID must be positive"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            row = connection.execute(
                "SELECT * FROM media_catalog WHERE media_type = 'movie' AND tmdb_id = ?",
                (tmdb_id,),
            ).fetchone()
            if row is None:
                self._send_json(404, {"error": "Movie not found in the local catalog"})
                return
            result = _serialize_row(row)

            if "raw_payload_json" in result:
                raw_inline = result.pop("raw_payload_json")
                result["raw_payload"] = json.loads(raw_inline) if raw_inline else {}
            else:
                payload_row = connection.execute(
                    """
                    SELECT compression, payload_blob
                    FROM media_raw_payloads
                    WHERE media_type = 'movie' AND tmdb_id = ?
                    """,
                    (tmdb_id,),
                ).fetchone()
                result["raw_payload"] = (
                    decompress_payload(payload_row["compression"], payload_row["payload_blob"])
                    if payload_row
                    else {}
                )

            result["genres"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT g.id, g.name FROM media_genres mg
                    JOIN genres g ON g.id = mg.genre_id
                    WHERE mg.media_type = 'movie' AND mg.tmdb_id = ?
                    ORDER BY g.name
                    """,
                    (tmdb_id,),
                )
            ]
            result["keywords"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT k.id, k.name FROM media_keywords mk
                    JOIN keywords k ON k.id = mk.keyword_id
                    WHERE mk.media_type = 'movie' AND mk.tmdb_id = ?
                    ORDER BY k.name
                    """,
                    (tmdb_id,),
                )
            ]

            credit_rows = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT c.credit_type, c.department, c.job, c.character,
                           c.billing_order, p.id AS person_id, p.name, p.profile_path
                    FROM media_credits c JOIN people p ON p.id = c.person_id
                    WHERE c.media_type = 'movie' AND c.tmdb_id = ?
                    """,
                    (tmdb_id,),
                )
            ]
            cast = sorted(
                (c for c in credit_rows if c["credit_type"] == "cast"),
                key=lambda c: (
                    c["billing_order"] if c["billing_order"] is not None else 9999,
                    c["name"],
                ),
            )
            crew_raw = [c for c in credit_rows if c["credit_type"] == "crew"]
            crew_sorted = sorted(
                crew_raw,
                key=lambda c: (
                    CREW_ROLE_PRIORITY.get(c["job"] or "", 99),
                    c["name"],
                ),
            )
            key_crew_by_person: dict[int, dict[str, Any]] = {}
            for member in crew_sorted:
                prio = CREW_ROLE_PRIORITY.get(member["job"] or "", 99)
                if prio >= 99:
                    continue
                pid = member["person_id"]
                if pid not in key_crew_by_person:
                    key_crew_by_person[pid] = {
                        "person_id": pid,
                        "name": member["name"],
                        "profile_path": member["profile_path"],
                        "jobs": [member["job"]],
                    }
                elif member["job"] not in key_crew_by_person[pid]["jobs"]:
                    key_crew_by_person[pid]["jobs"].append(member["job"])

            result["cast"] = cast
            result["key_crew"] = [
                {**entry, "job": ", ".join(entry.pop("jobs"))}
                for entry in key_crew_by_person.values()
            ]
            result["credits"] = cast + crew_sorted

            result["release_dates"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT region, certification, release_date, release_type, note
                    FROM movie_release_dates
                    WHERE media_type = 'movie' AND tmdb_id = ?
                    ORDER BY region, release_date
                    """,
                    (tmdb_id,),
                )
            ]
            result["companies"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT p.id, p.name, p.origin_country
                    FROM media_companies mc
                    JOIN production_companies p ON p.id = mc.company_id
                    WHERE mc.media_type = 'movie' AND mc.tmdb_id = ?
                    ORDER BY p.name
                    """,
                    (tmdb_id,),
                )
            ]
            result["recommendations"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT e.target_id AS tmdb_id,
                           COALESCE(c.title, e.target_title) AS title,
                           e.edge_kind,
                           e.target_vote_average AS vote_average,
                           CASE WHEN c.tmdb_id IS NOT NULL THEN 1 ELSE 0 END AS in_catalog
                    FROM media_edges e
                    LEFT JOIN media_catalog c
                      ON c.media_type = e.target_type AND c.tmdb_id = e.target_id
                    WHERE e.source_type = 'movie' AND e.source_id = ?
                    ORDER BY CASE WHEN e.edge_kind = 'recommendation' THEN 0 ELSE 1 END,
                             e.rank_order ASC
                    LIMIT 12
                    """,
                    (tmdb_id,),
                )
            ]
            result["watch_providers"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT region, monetization_type, provider_name
                    FROM media_watch_providers
                    WHERE media_type = 'movie' AND tmdb_id = ? AND region IN ('US', 'GB', 'DE', 'FR')
                    ORDER BY CASE region WHEN 'US' THEN 0 WHEN 'GB' THEN 1 ELSE 2 END,
                             COALESCE(display_priority, 999), provider_name
                    LIMIT 12
                    """,
                    (tmdb_id,),
                )
            ]
            result["user_signals"] = _batch_user_signals(connection, [tmdb_id]).get(
                tmdb_id,
                {
                    "liked": False,
                    "disliked": False,
                    "watched": False,
                    "watchlist": False,
                    "dismissed": False,
                },
            )
        except (sqlite3.Error, json.JSONDecodeError) as error:
            self._send_json(500, {"error": f"Unable to read movie details: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, result)

    def _serve_ingestion(self) -> None:
        state = self.server.ingestion_snapshot()
        connection = self._connect()
        if connection is None:
            return
        try:
            current = connection.execute(
                """
                SELECT i.tmdb_id, i.status, i.updated_at,
                       COALESCE(c.title, inventory.original_title) AS title
                FROM ingestion_state i
                LEFT JOIN media_catalog c
                  ON c.media_type = i.media_type AND c.tmdb_id = i.tmdb_id
                LEFT JOIN movie_id_inventory inventory ON inventory.tmdb_id = i.tmdb_id
                ORDER BY i.updated_at DESC
                LIMIT 1
                """
            ).fetchone()
            status_counts = {
                row["status"]: row["count"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS count FROM ingestion_state GROUP BY status"
                )
            }
            recent_errors = [
                _serialize_row(row)
                for row in connection.execute(
                    """
                    SELECT error_id, tmdb_id, phase, message, occurred_at
                    FROM ingestion_errors
                    ORDER BY error_id DESC
                    LIMIT 20
                    """
                )
            ]
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read ingestion status: {error}"})
            return
        finally:
            connection.close()
        self._send_json(
            200,
            {
                "run": state,
                "currentRecord": _serialize_row(current) if current else None,
                "recordStatuses": status_counts,
                "recentErrors": recent_errors,
            },
        )

    def _send_asset(self, name: str, content_type: str) -> None:
        try:
            content = (WEB_ROOT / name).read_bytes()
        except OSError:
            self._send_json(500, {"error": "Dashboard asset is unavailable"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; script-src 'self'; "
            "style-src 'self'; font-src 'self'; img-src 'self' data: https://image.tmdb.org; "
            "base-uri 'none'; frame-ancestors 'none'",
        )

    def log_message(self, format_string: str, *args: Any) -> None:
        print(f"[dashboard] {self.address_string()} - {format_string % args}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Open the local recommender research dashboard.")
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help="SQLite catalog to inspect (default: data/catalog.sqlite3).",
    )
    parser.add_argument("--export", type=Path, default=None)
    parser.add_argument(
        "--export-directory",
        type=Path,
        default=PROJECT_ROOT / "data" / "exports",
    )
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--host", choices=("127.0.0.1", "localhost"), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0 < args.port < 65536:
        raise SystemExit("--port must be between 1 and 65535")
    server = DashboardServer(
        (args.host, args.port),
        args.database,
        export_path=args.export,
        env_file=args.env_file,
        export_directory=args.export_directory,
    )
    print(f"Local recommender dashboard: http://{args.host}:{args.port}")
    print(f"Database: {args.database}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping dashboard.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
