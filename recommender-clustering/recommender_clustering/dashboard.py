"""Local HTTP dashboard server, asset router, and POST handlers for CineScope Recommender Lab."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .catalog_store import CatalogStore
from .dashboard_jobs import ALLOWED_INGESTION_MODES, DEEP_MINING_MODES, DashboardJobsMixin
from .dashboard_queries import (
    ALL_SEVEN_EXPORT_KINDS,
    CREW_ROLE_PRIORITY,
    SORT_COLUMNS,
    TABLES,
    DashboardReadHandlersMixin,
    _batch_user_signals_multi,
    _build_fts5_query,
    _catalog_summary,
    _matching_signal_keys,
    _read_row_counts,
    _readonly_connection,
    _serialize_row,
)
from .models import ExportKind, MediaType, SignalType
from .run_logger import RunLogger
from .tmdb_exports import (
    EXPORT_PREFIXES,
    compare_movie_exports,
    daily_export_path,
    discover_default_export,
    discover_export_for_kind,
    parse_export_date,
    validate_export_file,
)
from .tmdb_ingest import (
    DEFAULT_DATABASE,
    DEFAULT_ENV_FILE,
    DEFAULT_EXPORT,
    PROJECT_ROOT,
    iter_export_records,
    iter_movie_records,
    load_access_token,
)


WEB_ROOT = PROJECT_ROOT / "web"
MAX_BATCH_SIZE = 10_000
MAX_BACKUP_UPLOAD_BYTES = 32 * 1024 * 1024
BRAND_ASSETS = {
    "/assets/brand/logo-header.svg": ("assets/brand/logo-header.svg", "image/svg+xml"),
    "/assets/brand/favicon.png": ("assets/brand/favicon.png", "image/png"),
    "/assets/brand/BebasNeue-Regular.ttf": ("assets/brand/BebasNeue-Regular.ttf", "font/ttf"),
    "/assets/brand/Inter-Variable-Font-opsz-wght.ttf": (
        "assets/brand/Inter-Variable-Font-opsz-wght.ttf",
        "font/ttf",
    ),
}
JS_MODULES = {
    "/js/core.js": "js/core.js",
    "/js/catalog.js": "js/catalog.js",
    "/js/user-profile.js": "js/user-profile.js",
    "/js/galaxy.js": "js/galaxy.js",
    "/js/recommender.js": "js/recommender.js",
    "/js/pipeline.js": "js/pipeline.js",
}


class DashboardServer(DashboardJobsMixin, ThreadingHTTPServer):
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
        self.export_directory = export_directory
        self.env_file = env_file
        self.ingestion_lock = threading.Lock()
        self.operation_lock = threading.Lock()
        self.clustering_lock = threading.Lock()
        self.cluster_refresh_thread_lock = threading.Lock()
        self.cluster_refresh_thread: threading.Thread | None = None
        self.cluster_refresh_retry_after = 0.0
        self.db_write_lock = threading.Lock()

        # Session-scoped backup state: no personal backup is active by default
        self.active_backup_user_id: str | None = None
        self.active_backup_filename: str | None = None

        # Short-TTL response & metadata caches to keep 2M+ row queries sub-second
        self._cache_lock = threading.Lock()
        self._overview_cache: dict[str, Any] | None = None
        self._overview_cache_ts: float = 0.0
        self._comparison_cache: dict[str, Any] | None = None
        self._comparison_cache_key: str | None = None
        self._status_counts_cache: dict[str, int] | None = None
        self._status_counts_ts: float = 0.0
        self._mining_overview_cache: dict[str, Any] | None = None
        self._mining_overview_ts: float = 0.0
        self._genres_cache: dict[str, Any] = {}
        self._tables_cache: list[dict[str, Any]] | None = None
        self._tables_cache_ts: float = 0.0

        # Fast startup recovery: only reset stranded 'fetching' rows; full reconciliation is manual via Verify & heal DB.
        store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
        try:
            store.reset_interrupted_fetches("movie")
            store.reset_interrupted_fetches("tv")
        finally:
            store.close()
        self.run_logger = RunLogger(self.database_path, db_write_lock=self.db_write_lock)

        custom_exp_dir = (
            export_directory
            if export_directory != PROJECT_ROOT / "data" / "exports"
            else None
        )
        if export_path is None or export_path == DEFAULT_EXPORT:
            self.export_path = discover_default_export(
                PROJECT_ROOT, self.database_path, custom_exp_dir
            )
        else:
            self.export_path = export_path

        self.ingestion_stop_event: threading.Event | None = None
        self.inventory_lock = threading.Lock()
        self.snapshot_lock = threading.Lock()
        self.inventory_fingerprint: tuple[str, int, int] | None = None
        self.ingestion: dict[str, Any] = {
            "status": "idle",
            "mode": "export",
            "mediaType": "movie",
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
            "failed": 0,
            "error": None,
            "runId": None,
        }
        self.heal_status: dict[str, Any] = {
            "status": "idle",
            "step": 0,
            "totalSteps": 6,
            "percent": 0,
            "label": None,
            "result": None,
            "error": None,
            "runId": None,
        }
        self.export_refresh: dict[str, Any] = {
            "status": "idle",
            "exportKind": "movie",
            "currentKind": None,
            "currentLabel": None,
            "completedCount": 0,
            "completedKinds": [],
            "totalCount": 0,
            "startedAt": None,
            "finishedAt": None,
            "error": None,
            "comparison": None,
            "runId": None,
        }
        self.heal_status: dict[str, Any] = {
            "status": "idle",
            "step": 0,
            "totalSteps": 6,
            "percent": 0,
            "label": None,
            "result": None,
            "error": None,
            "runId": None,
        }
        super().__init__(server_address, DashboardHandler)

    def invalidate_caches(self, *, include_comparison: bool = False) -> None:
        with self._cache_lock:
            self._overview_cache = None
            self._overview_cache_ts = 0.0
            self._status_counts_cache = None
            self._status_counts_ts = 0.0
            self._mining_overview_cache = None
            self._mining_overview_ts = 0.0
            self._genres_cache.clear()
            self._tables_cache = None
            self._tables_cache_ts = 0.0
            if include_comparison:
                self._comparison_cache = None
                self._comparison_cache_key = None

    def cached_overview_payload(self, *, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force:
            with self._cache_lock:
                if self._overview_cache is not None and (now - self._overview_cache_ts) < 15.0:
                    return {
                        **self._overview_cache,
                        "ingestion": self.ingestion_snapshot(),
                    }

        connection = _readonly_connection(self.database_path)
        try:
            completeness_row = connection.execute(
                "SELECT value FROM dashboard_state WHERE key = 'inventory_completeness_v1'"
            ).fetchone()
            if completeness_row:
                try:
                    inventory_completeness = json.loads(str(completeness_row["value"]))
                except json.JSONDecodeError:
                    inventory_completeness = {}
            summary = _catalog_summary(
                connection, active_user_id=self.active_backup_user_id
            )
            statuses = {
                row["status"]: row["count"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS count FROM ingestion_state GROUP BY status"
                )
            }
        finally:
            connection.close()
        progress = self.progress_snapshot()
        base = {
            "database": self.database_path.name,
            "catalog": summary,
            "progress": progress,
            "ingestionStatuses": statuses,
        }
        with self._cache_lock:
            self._overview_cache = base
            self._overview_cache_ts = time.monotonic()
            self._status_counts_cache = statuses
            self._status_counts_ts = self._overview_cache_ts
        return {**base, "ingestion": self.ingestion_snapshot()}

    def cached_ingestion_status_counts(
        self, connection: sqlite3.Connection, *, active: bool
    ) -> dict[str, int]:
        now = time.monotonic()
        ttl = 10.0 if active else 3.0
        with self._cache_lock:
            if self._status_counts_cache is not None and (now - self._status_counts_ts) < ttl:
                return dict(self._status_counts_cache)
        counts = {
            row["status"]: row["count"]
            for row in connection.execute(
                "SELECT status, COUNT(*) AS count FROM ingestion_state GROUP BY status"
            )
        }
        with self._cache_lock:
            self._status_counts_cache = counts
            self._status_counts_ts = time.monotonic()
        return dict(counts)

    def _refresh_inventory(self, export_path: Path) -> None:
        if not export_path.is_file():
            raise FileNotFoundError(f"TMDB movie export file is unavailable: {export_path.name}")
        file_stat = export_path.stat()
        fingerprint = (str(export_path.resolve()), file_stat.st_size, file_stat.st_mtime_ns)
        if self.inventory_fingerprint == fingerprint:
            return
        # If SQLite already has movie_id_inventory populated, do not automatically re-stream
        # 1.28M rows on a passive GET /api/overview; user triggers export refresh manually.
        if self.database_path.is_file():
            conn = _readonly_connection(self.database_path)
            try:
                has_rows = conn.execute("SELECT 1 FROM movie_id_inventory LIMIT 1").fetchone()
            except sqlite3.Error:
                has_rows = None
            finally:
                conn.close()
            if has_rows is not None:
                self.inventory_fingerprint = fingerprint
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
            movie_file_available = export_path.is_file()
            if movie_file_available:
                self._refresh_inventory(export_path)

        tv_export_path = self._resolve_tv_export_path()
        tv_source = tv_export_path.name if tv_export_path and tv_export_path.is_file() else None

        movie_total = movie_enriched = 0
        tv_total = tv_enriched = 0
        lib_total = lib_enriched = 0
        inventory_completeness: dict[str, Any] = {}

        if self.database_path.is_file():
            connection = _readonly_connection(self.database_path)
            try:
                movie_total = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM movie_id_inventory
                    WHERE COALESCE(adult, 0) = 0
                    """
                ).fetchone()[0]
                movie_enriched = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM movie_id_inventory inv
                    JOIN media_catalog m
                      ON m.media_type = 'movie' AND m.tmdb_id = inv.tmdb_id
                    WHERE COALESCE(inv.adult, 0) = 0
                      AND m.tmdb_active = 1
                      AND COALESCE(m.adult, 0) = 0
                    """
                ).fetchone()[0]
                tv_total = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM tv_id_inventory
                    WHERE COALESCE(adult, 0) = 0
                    """
                ).fetchone()[0]
                if tv_total > 0:
                    tv_enriched = connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM tv_id_inventory inv
                        JOIN media_catalog m
                          ON m.media_type = 'tv' AND m.tmdb_id = inv.tmdb_id
                        WHERE COALESCE(inv.adult, 0) = 0
                          AND m.tmdb_active = 1
                          AND COALESCE(m.adult, 0) = 0
                        """
                    ).fetchone()[0]
                if tv_source is None:
                    tv_snap = connection.execute(
                        "SELECT source_path FROM export_snapshots WHERE export_kind = ?",
                        (ExportKind.TV_SERIES.value,),
                    ).fetchone()
                    if tv_snap and tv_snap["source_path"]:
                        tv_source = Path(str(tv_snap["source_path"])).name

                active_uid = self.active_backup_user_id
                if active_uid:
                    lib_total = connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM user_media_library
                        WHERE user_id = ? AND media_type IN ('movie', 'tv')
                        """,
                        (active_uid,),
                    ).fetchone()[0]
                    if lib_total > 0:
                        lib_enriched = connection.execute(
                            """
                            SELECT COUNT(*)
                            FROM user_media_library uml
                            JOIN media_catalog m
                              ON m.media_type = uml.media_type AND m.tmdb_id = uml.tmdb_id
                            WHERE uml.user_id = ? AND uml.media_type IN ('movie', 'tv')
                            """,
                            (active_uid,),
                        ).fetchone()[0]
            finally:
                connection.close()

        movie_source = export_path.name if movie_file_available else None
        movie_available = movie_total > 0 or movie_source is not None
        if not movie_source and self.database_path.is_file():
            connection = _readonly_connection(self.database_path)
            try:
                movie_snap = connection.execute(
                    "SELECT source_path FROM export_snapshots WHERE export_kind = ?",
                    (ExportKind.MOVIE.value,),
                ).fetchone()
                if movie_snap and movie_snap["source_path"]:
                    movie_source = Path(str(movie_snap["source_path"])).name
                    movie_available = True
            finally:
                connection.close()

        movie_remaining = max(0, movie_total - movie_enriched)
        movie_percent = round(movie_enriched * 100 / movie_total, 2) if movie_total else 0

        tv_available = tv_total > 0 or tv_source is not None
        tv_remaining = max(0, tv_total - tv_enriched)
        tv_percent = round(tv_enriched * 100 / tv_total, 2) if tv_total else 0

        combined_total = movie_total + tv_total
        combined_enriched = movie_enriched + tv_enriched
        combined_remaining = max(0, combined_total - combined_enriched)
        combined_percent = (
            round(combined_enriched * 100 / combined_total, 2) if combined_total else 0
        )

        lib_remaining = max(0, lib_total - lib_enriched)
        lib_percent = round(lib_enriched * 100 / lib_total, 2) if lib_total else 0

        return {
            "available": movie_available,
            "source": movie_source,
            "total": movie_total,
            "enriched": movie_enriched,
            "remaining": movie_remaining,
            "percent": movie_percent,
            "movies": {
                "available": movie_available,
                "source": movie_source,
                "total": movie_total,
                "enriched": movie_enriched,
                "remaining": movie_remaining,
                "percent": movie_percent,
            },
            "tv": {
                "available": tv_available,
                "source": tv_source,
                "total": tv_total,
                "enriched": tv_enriched,
                "remaining": tv_remaining,
                "percent": tv_percent,
            },
            "combined": {
                "available": movie_available or tv_available,
                "total": combined_total,
                "enriched": combined_enriched,
                "remaining": combined_remaining,
                "percent": combined_percent,
            },
            "inventoryCompleteness": inventory_completeness,
            "library": {
                "available": lib_total > 0,
                "total": lib_total,
                "enriched": lib_enriched,
                "remaining": lib_remaining,
                "percent": lib_percent,
            },
        }

    def _resolve_tv_export_path(self) -> Path | None:
        custom_exp_dir = (
            self.export_directory
            if self.export_directory != PROJECT_ROOT / "data" / "exports"
            else None
        )
        return discover_export_for_kind(
            PROJECT_ROOT,
            ExportKind.TV_SERIES.value,
            self.database_path,
            custom_exp_dir,
        )

    def snapshot_comparison(self) -> dict[str, Any] | None:
        cache_key = str(self.export_path)
        with self._cache_lock:
            if self._comparison_cache_key == cache_key and self._comparison_cache is not None:
                return dict(self._comparison_cache)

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
                        with self._cache_lock:
                            self._comparison_cache_key = cache_key
                            self._comparison_cache = dict(saved)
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
            with self._cache_lock:
                self._comparison_cache_key = cache_key
                self._comparison_cache = dict(comparison)
            return comparison

    @staticmethod
    def _export_date(path: Path) -> str | None:
        parsed = parse_export_date(path.name, ExportKind.MOVIE.value)
        return parsed.isoformat() if parsed else None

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

    def _load_access_token(self) -> str:
        return load_access_token(self.env_file)


class DashboardHandler(DashboardReadHandlersMixin, BaseHTTPRequestHandler):
    server: DashboardServer

    def do_GET(self) -> None:
        if not self._has_local_host():
            self._send_json(403, {"error": "Localhost access only"})
            return

        request = urlsplit(self.path)
        query = parse_qs(request.query)
        if request.path == "/":
            self._send_asset("index.html", "text/html; charset=utf-8")
        elif request.path == "/styles.css":
            self._send_asset("styles.css", "text/css; charset=utf-8")
        elif request.path == "/app.js":
            self._send_asset("app.js", "text/javascript; charset=utf-8")
        elif request.path in JS_MODULES:
            self._send_asset(JS_MODULES[request.path], "text/javascript; charset=utf-8")
        elif request.path in BRAND_ASSETS:
            asset_path, content_type = BRAND_ASSETS[request.path]
            self._send_asset(asset_path, content_type)
        elif request.path == "/api/overview":
            self._serve_overview(query)
        elif request.path == "/api/movies":
            self._serve_movies(query)
        elif request.path == "/api/genres":
            self._serve_genres(query)
        elif request.path == "/api/tables":
            self._serve_tables()
        elif request.path == "/api/ingestion":
            self._serve_ingestion()
        elif request.path == "/api/export":
            self._serve_export()
        elif request.path == "/api/exports":
            self._serve_exports_hub()
        elif request.path == "/api/mining/overview":
            self._serve_mining_overview(query)
        elif request.path == "/api/runs":
            self._serve_runs(query)
        elif request.path.startswith("/api/runs/"):
            self._serve_run_detail(request.path.removeprefix("/api/runs/"))
        elif request.path == "/api/diagnostics":
            self._serve_diagnostics(query)
        elif request.path == "/api/changes":
            self._serve_changes(query)
        elif request.path == "/api/interactions":
            self._serve_interactions(query)
        elif request.path == "/api/cinescope/profile":
            self._serve_cinescope_profile(query)
        elif request.path == "/api/clusters/status":
            self._serve_cluster_status()
        elif request.path == "/api/clusters":
            self._serve_clusters(query)
        elif request.path == "/api/recommendations/personal":
            self._serve_personal_recommendations(query)
        elif request.path == "/api/recommendations/similar":
            self._serve_similar_recommendations(query)
        elif request.path == "/api/recommendations/vibe":
            self._serve_vibe_recommendations(query)
        elif request.path.startswith("/api/media/"):
            parts = request.path.removeprefix("/api/media/").split("/", 1)
            if len(parts) == 2 and parts[0] in {"movie", "tv"}:
                self._serve_media_detail(parts[0], parts[1])
            else:
                self._send_json(400, {"error": "Expected /api/media/{movie|tv}/{id}"})
        elif request.path.startswith("/api/movies/"):
            self._serve_media_detail("movie", request.path.removeprefix("/api/movies/"))
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._has_local_host() or not self._has_local_origin():
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                if 0 < content_length <= 4096:
                    self.rfile.read(content_length)
            except (ValueError, OSError):
                pass
            self._send_json(403, {"error": "Localhost access only"})
            return
        request_path = urlsplit(self.path).path
        if request_path == "/api/export/refresh":
            if self.server.start_export_refresh(ExportKind.MOVIE.value):
                self._send_json(202, {"status": "running"})
            else:
                self._send_json(409, {"error": "An ingestion or export refresh is already running"})
            return
        if request_path == "/api/exports/sync":
            self._handle_post_export_sync()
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
        if request_path == "/api/cinescope/import":
            self._handle_post_cinescope_import()
            return
        if request_path == "/api/cinescope/clear":
            self.server.clear_active_backup()
            self._send_json(200, {"cleared": True, "requiresBackup": True})
            return
        if request_path == "/api/clusters/run":
            self._handle_post_cluster_run()
            return
        if request_path == "/api/diagnostics/heal":
            self._handle_post_diagnostics_heal()
            return
        if request_path == "/api/diagnostics/clean-spam":
            try:
                result = self.server.clean_spam_records()
            except (sqlite3.Error, OSError) as error:
                self._send_json(500, {"error": f"Spam cleanup failed: {error}"})
                return
            self._send_json(200, result)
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

        mode = payload.get("mode", "export")
        if mode not in ALLOWED_INGESTION_MODES:
            self._send_json(
                400,
                {"error": f"Unsupported mode '{mode}'"},
            )
            return

        if mode == "hydrate_library" and not self.server.active_backup_user_id:
            self._send_json(
                400,
                {"error": "Upload a CineScope backup JSON before hydrating the user library."},
            )
            return

        media_type = payload.get("mediaType", "movie")
        if media_type not in {"movie", "tv", "all"}:
            self._send_json(400, {"error": "mediaType must be 'movie', 'tv', or 'all'"})
            return

        all_records = payload.get("all", False)
        limit = payload.get("limit")
        if (mode in {"hydrate_library", "retry_failed"} or mode in DEEP_MINING_MODES) and limit is None:
            all_records = True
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
        include_existing = payload.get("includeExisting", False)
        if not isinstance(include_existing, bool):
            self._send_json(400, {"error": "includeExisting must be a boolean"})
            return

        if mode == "export":
            if media_type in {"movie", "all"} and not self.server.export_path.is_file():
                self._send_json(503, {"error": "TMDB movie export file is unavailable"})
                return
            if media_type in {"tv", "all"}:
                tv_exp = self.server._resolve_tv_export_path()
                if tv_exp is None or not tv_exp.is_file():
                    self._send_json(
                        503,
                        {
                            "error": "TMDB TV series export is not downloaded yet. Click Sync all 7 daily exports first."
                        },
                    )
                    return

        if self.server.start_ingestion(
            limit,
            strategy=strategy,
            min_popularity=min_pop,
            exclude_video=exclude_video,
            requests_per_second=float(rps),
            stop_on_error=stop_on_error,
            retry_failed=retry_failed,
            media_type=media_type,
            mode=mode,
            include_existing=include_existing,
        ):
            self._send_json(
                202,
                {
                    "status": "running",
                    "target": limit,
                    "mode": (
                        mode
                        if (mode in {"hydrate_library", "retry_failed"} or mode in DEEP_MINING_MODES)
                        else ("all" if limit is None else "batch")
                    ),
                    "mediaType": media_type,
                    "strategy": strategy,
                },
            )
        else:
            self._send_json(409, {"error": "An ingestion batch is already running"})

    def _read_json_body(self, max_bytes: int = 4096) -> Any | None:
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Expected application/json"})
            return None
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length < 1 or content_length > max_bytes:
            self._send_json(400, {"error": "Invalid request size"})
            return None
        try:
            return json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON body"})
            return None

    def _handle_post_export_sync(self) -> None:
        payload = self._read_json_body(max_bytes=2048)
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return
        kind = str(payload.get("exportKind") or "all_entities")
        valid_kinds = set(EXPORT_PREFIXES.keys()) | {"all_entities"}
        if kind not in valid_kinds:
            self._send_json(400, {"error": f"Unsupported exportKind: {kind}"})
            return
        if self.server.start_export_refresh(kind):
            self._send_json(202, {"status": "running", "exportKind": kind})
        else:
            self._send_json(409, {"error": "An ingestion or export sync is already running"})

    def _handle_post_cinescope_import(self) -> None:
        payload = self._read_json_body(max_bytes=MAX_BACKUP_UPLOAD_BYTES)
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "Backup JSON root must be an object"})
            return
        backup_doc = payload.get("backup") if isinstance(payload.get("backup"), dict) else payload
        user_id = str(payload.get("userId") or "local").strip() or "local"
        display_name = (
            str(payload.get("displayName")).strip() if payload.get("displayName") else None
        )
        filename = (
            str(payload.get("filename")).strip()[:180]
            if payload.get("filename")
            else None
        )
        try:
            result = self.server.import_cinescope_json(
                backup_doc,
                user_id=user_id,
                display_name=display_name,
                filename=filename,
            )
        except (ValueError, sqlite3.Error, OSError) as error:
            self._send_json(400, {"error": f"Unable to import CineScope backup: {error}"})
            return
        self._send_json(201, result)

    def _handle_post_cluster_run(self) -> None:
        payload = self._read_json_body(max_bytes=4096)
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return
        try:
            summary = self.server.execute_clustering(payload)
        except BlockingIOError as error:
            self._send_json(409, {"error": str(error)})
            return
        except (ValueError, sqlite3.Error, RuntimeError) as error:
            self._send_json(400, {"error": f"Clustering failed: {error}"})
            return
        self._send_json(200, summary)

    def _handle_post_diagnostics_heal(self) -> None:
        raw_len = int(self.headers.get("Content-Length") or "0")
        async_mode = False
        if raw_len > 0:
            payload = self._read_json_body()
            if payload is None:
                return
            async_mode = isinstance(payload, dict) and payload.get("async") is True
        if async_mode:
            if not self.server.start_async_heal():
                self._send_json(409, {"error": "Database verification is already running"})
                return
            self._send_json(202, self.server.heal_status_snapshot())
            return
        try:
            result = self.server.heal_catalog_integrity()
        except (OSError, sqlite3.Error, RuntimeError) as error:
            self._send_json(500, {"error": f"Unable to heal catalog integrity: {error}"})
            return
        self._send_json(200, result)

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
        raw_rating = payload.get("rating")
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            self._send_json(400, {"error": "tmdbId must be a positive integer"})
            return
        rating_val: float | None = None
        if raw_rating is not None:
            if isinstance(raw_rating, bool) or not isinstance(raw_rating, (int, float)):
                self._send_json(400, {"error": "rating must be a number between 0 and 10"})
                return
            rating_val = float(raw_rating)
        try:
            signal_type = SignalType(raw_signal)
            media_type = MediaType(raw_media_type)
        except ValueError:
            self._send_json(400, {"error": "Unsupported signalType or mediaType"})
            return
        try:
            result = self.server.record_user_interaction(
                tmdb_id, signal_type, media_type, rating=rating_val
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            self._send_json(500, {"error": f"Unable to record interaction: {error}"})
            return
        self._send_json(201, result)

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

    def _send_asset(self, name: str, content_type: str) -> None:
        try:
            content = (WEB_ROOT / name).read_bytes()
        except OSError:
            self._send_json(500, {"error": "Dashboard asset is unavailable"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        # Always revalidate so UI updates show up after a server restart without stale caches
        self.send_header("Cache-Control", "no-cache")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        compressed = False
        if len(body) >= 128 * 1024 and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, compresslevel=1)
            compressed = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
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
