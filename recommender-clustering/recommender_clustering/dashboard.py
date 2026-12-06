import argparse
import gzip
import json
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .catalog_store import (
    CatalogStore,
    decompress_payload,
    inspect_catalog_integrity,
    summarize_signal_stream,
)
from .cinescope_import import is_explicit_adult_payload, parse_cinescope_backup
from .clustering import get_cluster_map_snapshot, run_catalog_clustering
from .deep_mining import (
    compute_popularity_momentum,
    mine_collection_details,
    mine_deep_pages,
    mine_person_details,
    mine_tv_seasons,
    mine_wikidata_metadata,
    reindex_local_raw_payloads,
    sync_imdb_datasets,
)
from .models import ExportKind, InteractionEvent, MediaKey, MediaType, SignalType
from .recommender import (
    build_user_taste_profile,
    recommend_by_vibe_or_cluster,
    recommend_for_user,
    recommend_similar_items,
)
from .run_logger import RunContext, RunLogger
from .tmdb_exports import (
    EXPORT_LABELS,
    EXPORT_PREFIXES,
    compare_movie_exports,
    daily_export_path,
    discover_default_export,
    discover_export_for_kind,
    parse_export_date,
    resolve_and_download_latest_pair,
    resolve_and_download_latest_single,
    validate_export_file,
)
from .tmdb_ingest import (
    DEFAULT_DATABASE,
    DEFAULT_ENV_FILE,
    DEFAULT_EXPORT,
    PROJECT_ROOT,
    backfill_missing_raw_payloads,
    hydrate_user_library,
    ingest_export,
    iter_export_records,
    iter_movie_records,
    load_access_token,
    retry_failed_records,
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
    "tv_networks",
    "media_networks",
    "production_countries",
    "media_countries",
    "spoken_languages",
    "media_languages",
    "movie_release_dates",
    "tv_content_ratings",
    "media_edges",
    "media_watch_providers",
    "media_videos",
    "media_reviews",
    "media_alternative_titles",
    "tmdb_lists",
    "media_lists",
    "media_translations",
    "media_images",
    "imdb_ratings",
    "wikidata_metadata",
    "tv_seasons",
    "tv_episodes",
    "media_popularity_momentum",
    "enrichment_progress_state",
    "user_profiles",
    "user_media_library",
    "user_favorite_people",
    "user_saved_universes",
    "user_tv_progress",
    "user_search_history",
    "interaction_events",
    "cluster_runs",
    "media_clusters",
    "ingestion_state",
    "ingestion_errors",
    "movie_id_inventory",
    "tv_id_inventory",
    "export_snapshots",
    "movie_id_snapshot_changes",
    "pipeline_runs",
)
ALL_SEVEN_EXPORT_KINDS = (
    ExportKind.MOVIE.value,
    ExportKind.TV_SERIES.value,
    ExportKind.KEYWORD.value,
    ExportKind.COLLECTION.value,
    ExportKind.TV_NETWORK.value,
    ExportKind.PRODUCTION_COMPANY.value,
    ExportKind.PERSON.value,
)
DEEP_MINING_MODES = frozenset(
    {
        "backfill_raw_payloads",
        "reindex_raw_payloads",
        "deep_pages",
        "sync_imdb",
        "mine_wikidata",
        "mine_collections",
        "mine_people",
        "mine_tv_seasons",
        "compute_momentum",
    }
)
ALLOWED_INGESTION_MODES = frozenset({"export", "hydrate_library", "retry_failed"}) | DEEP_MINING_MODES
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
    "Creator": 0,
    "Director": 1,
    "Co-Director": 2,
    "Series Director": 3,
    "Screenplay": 4,
    "Writer": 5,
    "Story": 6,
    "Characters": 7,
    "Original Music Composer": 8,
    "Music": 9,
    "Director of Photography": 10,
    "Cinematography": 11,
    "Editor": 12,
    "Producer": 13,
    "Executive Producer": 14,
}


def _readonly_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"Catalog database does not exist: {path.name}")
    uri = f"{path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA cache_size = -32768")
    connection.execute("PRAGMA temp_store = MEMORY")
    connection.execute("PRAGMA mmap_size = 536870912")
    return connection


def _read_row_counts(connection: sqlite3.Connection) -> dict[str, int]:
    has_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'table_row_counts'"
    ).fetchone()
    if not has_table:
        return {}
    return {
        row["table_name"]: int(row["row_count"])
        for row in connection.execute("SELECT table_name, row_count FROM table_row_counts")
    }


def _build_fts5_query(search: str) -> str | None:
    tokens = re.findall(r"[^\W_]+", search, flags=re.UNICODE)
    if not tokens:
        return None
    return " AND ".join(f'"{tok}"*' for tok in tokens[:8])


def _catalog_summary(
    connection: sqlite3.Connection, *, active_user_id: str | None = None
) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT
            SUM(CASE WHEN media_type = 'movie' THEN 1 ELSE 0 END) AS movies,
            SUM(CASE WHEN media_type = 'tv' THEN 1 ELSE 0 END) AS tv_series,
            COUNT(*) AS total_titles,
            SUM(CASE WHEN media_type = 'movie' AND tmdb_active = 1 THEN 1 ELSE 0 END) AS active_movies,
            SUM(CASE WHEN media_type = 'movie' AND tmdb_active = 0 THEN 1 ELSE 0 END) AS inactive_movies,
            SUM(CASE WHEN media_type = 'movie' AND ds_eligible = 1 THEN 1 ELSE 0 END) AS ds_eligible_movies,
            SUM(CASE WHEN ds_eligible = 1 THEN 1 ELSE 0 END) AS ds_eligible_titles,
            ROUND(AVG(CASE WHEN vote_count > 0 THEN vote_average END), 2) AS average_rating,
            SUM(CASE WHEN overview IS NOT NULL AND TRIM(overview) <> '' THEN 1 ELSE 0 END)
                AS titles_with_overview,
            SUM(CASE WHEN release_date IS NOT NULL AND release_date <> '' THEN 1 ELSE 0 END)
                AS titles_with_release_date
        FROM media_catalog
        WHERE adult = 0
        """
    ).fetchone()
    cluster_count_row = connection.execute(
        "SELECT cluster_count FROM cluster_runs ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    user_lib_count = (
        connection.execute(
            "SELECT COUNT(*) FROM user_media_library WHERE user_id = ? AND COALESCE(is_adult, 0) = 0",
            (active_user_id,),
        ).fetchone()[0]
        if active_user_id
        else 0
    )

    row_counts = _read_row_counts(connection)

    def fast_count(table_name: str) -> int:
        if table_name in row_counts:
            return row_counts[table_name]
        return connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]

    return {
        "movies": row["movies"] or 0,
        "tvSeries": row["tv_series"] or 0,
        "totalTitles": row["total_titles"] or 0,
        "activeMovies": row["active_movies"] or 0,
        "inactiveMovies": row["inactive_movies"] or 0,
        "dsEligibleMovies": row["ds_eligible_movies"] or 0,
        "dsEligibleTitles": row["ds_eligible_titles"] or 0,
        "averageRating": row["average_rating"],
        "overviewCoverage": row["titles_with_overview"] or 0,
        "releaseDateCoverage": row["titles_with_release_date"] or 0,
        "genreLinks": fast_count("media_genres"),
        "keywordLinks": fast_count("media_keywords"),
        "creditLinks": fast_count("media_credits"),
        "people": fast_count("people"),
        "recommendationEdges": fast_count("media_edges"),
        "interactionEvents": connection.execute(
            "SELECT COUNT(*) FROM interaction_events"
        ).fetchone()[0],
        "userLibraryTitles": user_lib_count,
        "activeClusters": cluster_count_row[0] if cluster_count_row else 0,
    }


def _serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _batch_user_signals_multi(
    connection: sqlite3.Connection,
    keys: list[tuple[str, int]],
    user_id: str = "local",
) -> dict[tuple[str, int], dict[str, bool]]:
    if not keys:
        return {}
    by_type: dict[str, list[int]] = {}
    for mtype, tid in keys:
        by_type.setdefault(mtype, []).append(int(tid))

    grouped: dict[tuple[str, int], list[str]] = {}
    for mtype, tids in by_type.items():
        placeholders = ",".join("?" for _ in tids)
        rows = connection.execute(
            f"""
            SELECT tmdb_id, signal_type
            FROM interaction_events
            WHERE user_id = ? AND media_type = ? AND tmdb_id IN ({placeholders})
            ORDER BY occurred_at ASC, rowid ASC
            """,
            (user_id, mtype, *tids),
        ).fetchall()
        for row in rows:
            grouped.setdefault((mtype, int(row["tmdb_id"])), []).append(row["signal_type"])
    return {k: summarize_signal_stream(sigs) for k, sigs in grouped.items()}


def _matching_signal_keys(
    connection: sqlite3.Connection,
    signal_filter: str,
    media_type_filter: str = "movie",
    user_id: str = "local",
) -> list[tuple[str, int]]:
    if media_type_filter in {"movie", "tv"}:
        rows = connection.execute(
            """
            SELECT media_type, tmdb_id, signal_type
            FROM interaction_events
            WHERE user_id = ? AND media_type = ?
            ORDER BY occurred_at ASC, rowid ASC
            """,
            (user_id, media_type_filter),
        ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT media_type, tmdb_id, signal_type
            FROM interaction_events
            WHERE user_id = ?
            ORDER BY occurred_at ASC, rowid ASC
            """,
            (user_id,),
        ).fetchall()
    grouped: dict[tuple[str, int], list[str]] = {}
    for row in rows:
        grouped.setdefault((row["media_type"], int(row["tmdb_id"])), []).append(row["signal_type"])
    return [
        key
        for key, sigs in grouped.items()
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

        # Always ensure database, schema, and crash-recovery reconciliation run cleanly on startup.
        store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
        try:
            store.reconcile_catalog_integrity(reset_fetching=True)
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
        self._schedule_auto_cluster_refresh()

    def invalidate_caches(self, *, include_comparison: bool = False) -> None:
        with self._cache_lock:
            self._overview_cache = None
            self._overview_cache_ts = 0.0
            self._status_counts_cache = None
            self._status_counts_ts = 0.0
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

    def _cluster_projection_state(self) -> tuple[bool, bool, int]:
        connection = sqlite3.connect(self.database_path, timeout=30)
        try:
            row = connection.execute(
                "SELECT value FROM dashboard_state WHERE key = 'cluster_projection_dirty'"
            ).fetchone()
            has_run = connection.execute("SELECT 1 FROM cluster_runs LIMIT 1").fetchone()
            active_count = connection.execute(
                """
                SELECT COUNT(*) FROM media_catalog
                WHERE tmdb_active = 1 AND adult = 0
                """
            ).fetchone()[0]
            return bool(row and row[0] == "1"), has_run is not None, int(active_count)
        finally:
            connection.close()

    def _set_cluster_projection_dirty(self) -> None:
        connection = sqlite3.connect(self.database_path, timeout=30)
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO dashboard_state (key, value)
                    VALUES ('cluster_projection_dirty', '1')
                    ON CONFLICT (key) DO UPDATE SET value = '1'
                    """
                )
        finally:
            connection.close()

    def _schedule_auto_cluster_refresh(self) -> None:
        dirty, _has_run, active_count = self._cluster_projection_state()
        if not dirty or active_count < 3 or active_count > 50_000:
            return
        if time.monotonic() < self.cluster_refresh_retry_after:
            return
        with self.cluster_refresh_thread_lock:
            if self.cluster_refresh_thread and self.cluster_refresh_thread.is_alive():
                return
            self.cluster_refresh_thread = threading.Thread(
                target=self._auto_cluster_refresh,
                name="cluster-projection-refresh",
                daemon=True,
            )
            self.cluster_refresh_thread.start()

    def _auto_cluster_refresh(self) -> None:
        while True:
            dirty, _has_run, active_count = self._cluster_projection_state()
            if not dirty or active_count < 3 or active_count > 50_000:
                return
            if time.monotonic() < self.cluster_refresh_retry_after:
                return
            if (
                self.ingestion_snapshot()["status"] in {"running", "stopping"}
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                threading.Event().wait(3)
                continue
            try:
                self.execute_clustering(
                    {
                        "mediaFilter": "all",
                        "algorithm": "hdbscan",
                        "nClusters": 14,
                        "minClusterSize": 22,
                        "assignOutliers": True,
                        "dsOnly": True,
                        "autoRefresh": True,
                    }
                )
            except BlockingIOError:
                threading.Event().wait(3)
            except Exception:
                self._set_cluster_projection_dirty()
                self.cluster_refresh_retry_after = time.monotonic() + 60
                logging.getLogger(__name__).exception(
                    "Automatic 3D cluster projection refresh failed"
                )
                return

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
        media_type: str = "movie",
        mode: str = "export",
        user_id: str | None = None,
        include_existing: bool = False,
    ) -> bool:
        effective_user_id = user_id or self.active_backup_user_id or "local"
        target_export_path: Path | None = None
        tv_export_path: Path | None = None
        if mode == "export":
            if media_type == "tv":
                tv_export = self._resolve_tv_export_path()
                if tv_export is None or not tv_export.is_file():
                    return False
                target_export_path = tv_export
            elif media_type == "all":
                tv_export = self._resolve_tv_export_path()
                if not self.export_path.is_file() or tv_export is None or not tv_export.is_file():
                    return False
                target_export_path = self.export_path
                tv_export_path = tv_export
            else:
                if not self.export_path.is_file():
                    return False
                target_export_path = self.export_path

        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] in {"running", "stopping"}
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                return False
            with self.ingestion_lock:
                self.ingestion = {
                    "status": "running",
                    "mode": mode,
                    "mediaType": media_type,
                    "targetMediaType": media_type,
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
                    "failed": 0,
                    "error": None,
                    "runId": None,
                }
                stop_event = threading.Event()
                self.ingestion_stop_event = stop_event

        if mode == "hydrate_library":
            worker = threading.Thread(
                target=self._run_library_hydration,
                args=(limit, stop_event),
                kwargs={
                    "user_id": effective_user_id,
                    "requests_per_second": requests_per_second,
                },
                name="tmdb-library-hydration",
                daemon=True,
            )
        elif mode == "retry_failed":
            worker = threading.Thread(
                target=self._run_retry_failed,
                args=(limit, stop_event),
                kwargs={
                    "user_id": effective_user_id,
                    "requests_per_second": requests_per_second,
                },
                name="tmdb-retry-failed",
                daemon=True,
            )
        elif mode == "backfill_raw_payloads":
            worker = threading.Thread(
                target=self._run_backfill_raw_payloads,
                args=(limit, stop_event),
                kwargs={
                    "media_type": media_type,
                    "include_existing": include_existing,
                    "requests_per_second": requests_per_second,
                    "stop_on_error": stop_on_error,
                },
                name="tmdb-raw-payload-backfill",
                daemon=True,
            )
        elif mode in DEEP_MINING_MODES:
            worker = threading.Thread(
                target=self._run_deep_mining_job,
                args=(mode, limit, stop_event),
                kwargs={
                    "requests_per_second": requests_per_second,
                    "stop_on_error": stop_on_error,
                },
                name=f"mining-{mode}",
                daemon=True,
            )
        else:
            assert target_export_path is not None
            run_kwargs: dict[str, Any] = {
                "strategy": strategy,
                "min_popularity": min_popularity,
                "exclude_video": exclude_video,
                "requests_per_second": requests_per_second,
                "stop_on_error": stop_on_error,
                "retry_failed": retry_failed,
                "media_type": media_type,
            }
            if tv_export_path is not None:
                run_kwargs["tv_export_path"] = tv_export_path
            worker = threading.Thread(
                target=self._run_ingestion,
                args=(limit, target_export_path, stop_event),
                kwargs=run_kwargs,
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

    @staticmethod
    def _resolve_run_outcome(
        stopped: bool, processed: int, stored: int, failed: int
    ) -> tuple[str, str | None]:
        if stopped:
            return "stopped", None
        if failed > 0 and stored == 0 and processed > 0:
            return (
                "failed",
                f"All {failed} attempted request(s) failed — check connection and click 'Retry failed'",
            )
        if failed > 0:
            return (
                "warning",
                f"Completed with {failed} failed record(s) — click 'Retry failed' to recover",
            )
        return "completed", None

    def _run_library_hydration(
        self,
        limit: int | None,
        stop_event: threading.Event,
        *,
        user_id: str = "local",
        requests_per_second: float = 15.0,
    ) -> None:
        run_ctx = self.run_logger.start_run(
            "library_hydration",
            f"CineScope Library Hydration ({user_id})",
            params={
                "userId": user_id,
                "limit": limit,
                "requestsPerSecond": requests_per_second,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged_processed = 0

        def update_progress(
            processed: int, stored: int, not_found: int, tmdb_id: int, mtype: str
        ) -> None:
            nonlocal last_logged_processed
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                        "mediaType": mtype,
                    }
                )
            if processed - last_logged_processed >= 15 or processed == 1:
                last_logged_processed = processed
                run_ctx.progress(
                    f"Hydrating {mtype.upper()} #{tmdb_id} · attempted={processed}, stored={stored}, not_found={not_found}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, int] = {}
        try:
            token = load_access_token(self.env_file)
            stats = hydrate_user_library(
                self.database_path,
                token,
                user_id=user_id,
                limit=limit,
                requests_per_second=requests_per_second,
                stop_event=stop_event,
                progress_callback=update_progress,
                db_write_lock=self.db_write_lock,
            )
            processed = stats["processed"]
            stored = stats["stored"]
            not_found = stats["notFound"]
            failed_cnt = stats.get("failed", 0)
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error("Library hydration failed", exc=exception)
            logging.getLogger(__name__).exception("User library hydration failed")

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )

        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
            if status in {"completed", "warning", "stopped"}:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "failed": failed_cnt,
                    }
                )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_backfill_raw_payloads(
        self,
        limit: int | None,
        stop_event: threading.Event,
        *,
        media_type: str = "all",
        include_existing: bool = False,
        requests_per_second: float = 25.0,
        stop_on_error: bool = False,
    ) -> None:
        title = (
            "Full Catalog Raw JSON + Extended Metadata Refresh (Movies & TV)"
            if include_existing
            else "Backfill Missing Raw JSON Payloads (Movies & TV)"
        )
        run_ctx = self.run_logger.start_run(
            "raw_payload_backfill",
            title,
            params={
                "mediaType": media_type,
                "limit": limit,
                "includeExisting": include_existing,
                "requestsPerSecond": requests_per_second,
                "stopOnError": stop_on_error,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged = 0

        def update_progress(
            processed: int, stored: int, not_found: int, tmdb_id: int, mtype: str
        ) -> None:
            nonlocal last_logged
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                        "mediaType": mtype,
                    }
                )
            if processed - last_logged >= 25 or processed == 1:
                last_logged = processed
                run_ctx.progress(
                    f"Backfilling {mtype.upper()} #{tmdb_id} · attempted={processed}, stored={stored}, not_found={not_found}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, int] = {}
        try:
            token = load_access_token(self.env_file)
            stats = backfill_missing_raw_payloads(
                self.database_path,
                token,
                media_type=media_type,
                limit=limit,
                include_existing=include_existing,
                requests_per_second=requests_per_second,
                stop_on_error=stop_on_error,
                stop_event=stop_event,
                progress_callback=update_progress,
                db_write_lock=self.db_write_lock,
            )
            processed = stats["processed"]
            stored = stats["stored"]
            not_found = stats["notFound"]
            failed_cnt = stats.get("failed", 0)
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error("Raw payload backfill aborted", exc=exception)
            logging.getLogger(__name__).exception("Raw payload backfill aborted")

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_retry_failed(
        self,
        limit: int | None,
        stop_event: threading.Event,
        *,
        user_id: str = "local",
        requests_per_second: float = 10.0,
    ) -> None:
        run_ctx = self.run_logger.start_run(
            "retry_failed",
            "Retry Failed TMDB Records (Movies & TV)",
            params={"userId": user_id, "limit": limit, "requestsPerSecond": requests_per_second},
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged = 0

        def update_progress(
            processed: int, stored: int, not_found: int, tmdb_id: int, mtype: str
        ) -> None:
            nonlocal last_logged
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                        "mediaType": mtype,
                    }
                )
            if processed - last_logged >= 10 or processed == 1:
                last_logged = processed
                run_ctx.progress(
                    f"Retrying {mtype.upper()} #{tmdb_id} · attempted={processed}, recovered={stored}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, int] = {}
        try:
            token = load_access_token(self.env_file)
            stats = retry_failed_records(
                self.database_path,
                token,
                user_id=user_id,
                limit=limit,
                requests_per_second=requests_per_second,
                stop_event=stop_event,
                progress_callback=update_progress,
                db_write_lock=self.db_write_lock,
            )
            processed = stats["processed"]
            stored = stats["stored"]
            not_found = stats["notFound"]
            failed_cnt = stats.get("failed", 0)
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error("Retry-failed run aborted", exc=exception)
            logging.getLogger(__name__).exception("Retry failed records aborted")

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_backfill_raw_payloads(
        self,
        limit: int | None,
        stop_event: threading.Event,
        *,
        media_type: str = "all",
        include_existing: bool = False,
        requests_per_second: float = 25.0,
        stop_on_error: bool = False,
    ) -> None:
        title = (
            "Full Catalog Raw JSON + Extended Metadata Refresh (Movies & TV)"
            if include_existing
            else "Backfill Missing Raw JSON Payloads (Movies & TV)"
        )
        run_ctx = self.run_logger.start_run(
            "raw_payload_backfill",
            title,
            params={
                "mediaType": media_type,
                "limit": limit,
                "includeExisting": include_existing,
                "requestsPerSecond": requests_per_second,
                "stopOnError": stop_on_error,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged = 0

        def update_progress(
            processed: int, stored: int, not_found: int, tmdb_id: int, mtype: str
        ) -> None:
            nonlocal last_logged
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                        "mediaType": mtype,
                    }
                )
            if processed - last_logged >= 25 or processed == 1:
                last_logged = processed
                run_ctx.progress(
                    f"Backfilling {mtype.upper()} #{tmdb_id} · attempted={processed}, stored={stored}, not_found={not_found}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, int] = {}
        try:
            token = load_access_token(self.env_file)
            stats = backfill_missing_raw_payloads(
                self.database_path,
                token,
                media_type=media_type,
                limit=limit,
                include_existing=include_existing,
                requests_per_second=requests_per_second,
                stop_on_error=stop_on_error,
                stop_event=stop_event,
                progress_callback=update_progress,
                db_write_lock=self.db_write_lock,
            )
            processed = stats["processed"]
            stored = stats["stored"]
            not_found = stats["notFound"]
            failed_cnt = stats.get("failed", 0)
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error("Raw payload backfill aborted", exc=exception)
            logging.getLogger(__name__).exception("Raw payload backfill aborted")

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_deep_mining_job(
        self,
        mode: str,
        limit: int | None,
        stop_event: threading.Event,
        *,
        requests_per_second: float = 25.0,
        stop_on_error: bool = False,
    ) -> None:
        job_meta = {
            "reindex_raw_payloads": ("local_reindex", "Local Re-Index from Raw JSON (Lists, Translations, Images, Smart DS)"),
            "deep_pages": ("deep_pages", "TMDB Deep Pages 2-5 (Lists, Reviews & Recommendations)"),
            "sync_imdb": ("imdb_sync", "Sync IMDb Public Ratings TSV & Blended Eligibility"),
            "mine_wikidata": ("wikidata_mining", "Mine Wikidata Awards, Movements & External IDs"),
            "mine_collections": ("collection_mining", "Mine TMDB Collection Details & Overviews"),
            "mine_people": ("people_mining", "Mine TMDB People Biographies & Credits Metadata"),
            "mine_tv_seasons": ("tv_seasons_mining", "Mine TMDB TV Seasons & Episode Ratings"),
            "compute_momentum": ("momentum_compute", "Compute Daily Export Popularity Momentum"),
        }
        run_type, title = job_meta.get(mode, (mode, f"Deep Mining ({mode})"))
        run_ctx = self.run_logger.start_run(
            run_type,
            title,
            params={
                "mode": mode,
                "limit": limit,
                "requestsPerSecond": requests_per_second,
                "stopOnError": stop_on_error,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged = 0

        def update_progress(
            processed: int, stored: int, not_found: int, current_id: int, label: str
        ) -> None:
            nonlocal last_logged
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": current_id,
                        "mediaType": label,
                    }
                )
            if processed - last_logged >= 25 or processed == 1:
                last_logged = processed
                run_ctx.progress(
                    f"[{label.upper()}] #{current_id} · attempted={processed}, stored={stored}, not_found={not_found}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, Any] = {}
        try:
            exports_dir = self.database_path.parent / "exports"
            if mode == "reindex_raw_payloads":
                stats = reindex_local_raw_payloads(
                    self.database_path,
                    limit=limit,
                    stop_event=stop_event,
                    progress_callback=update_progress,
                    db_write_lock=self.db_write_lock,
                )
            elif mode == "sync_imdb":
                stats = sync_imdb_datasets(
                    self.database_path,
                    exports_dir,
                    stop_event=stop_event,
                    progress_callback=update_progress,
                    db_write_lock=self.db_write_lock,
                )
            elif mode == "mine_wikidata":
                stats = mine_wikidata_metadata(
                    self.database_path,
                    limit=limit,
                    requests_per_second=min(5.0, max(1.0, requests_per_second / 5.0)),
                    stop_on_error=stop_on_error,
                    stop_event=stop_event,
                    progress_callback=update_progress,
                    db_write_lock=self.db_write_lock,
                )
            elif mode == "compute_momentum":
                stats = compute_popularity_momentum(
                    self.database_path,
                    exports_dir,
                    stop_event=stop_event,
                    progress_callback=update_progress,
                    db_write_lock=self.db_write_lock,
                )
            else:
                token = load_access_token(self.env_file)
                if mode == "deep_pages":
                    stats = mine_deep_pages(
                        self.database_path,
                        token,
                        limit=limit,
                        requests_per_second=requests_per_second,
                        stop_on_error=stop_on_error,
                        stop_event=stop_event,
                        progress_callback=update_progress,
                        db_write_lock=self.db_write_lock,
                    )
                elif mode == "mine_collections":
                    stats = mine_collection_details(
                        self.database_path,
                        token,
                        limit=limit,
                        requests_per_second=requests_per_second,
                        stop_on_error=stop_on_error,
                        stop_event=stop_event,
                        progress_callback=update_progress,
                        db_write_lock=self.db_write_lock,
                    )
                elif mode == "mine_people":
                    stats = mine_person_details(
                        self.database_path,
                        token,
                        limit=limit,
                        requests_per_second=requests_per_second,
                        stop_on_error=stop_on_error,
                        stop_event=stop_event,
                        progress_callback=update_progress,
                        db_write_lock=self.db_write_lock,
                    )
                elif mode == "mine_tv_seasons":
                    stats = mine_tv_seasons(
                        self.database_path,
                        token,
                        limit=limit,
                        requests_per_second=requests_per_second,
                        stop_on_error=stop_on_error,
                        stop_event=stop_event,
                        progress_callback=update_progress,
                        db_write_lock=self.db_write_lock,
                    )
                else:
                    raise ValueError(f"Unsupported mining mode: {mode}")

            processed = int(stats.get("processed", 0))
            stored = int(stats.get("stored", 0))
            not_found = int(stats.get("notFound", 0))
            failed_cnt = int(stats.get("failed", 0))
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error(f"Deep mining job '{mode}' aborted", exc=exception)
            logging.getLogger(__name__).exception("Deep mining job %s aborted", mode)

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed" and mode in {"sync_imdb", "reindex_raw_payloads"}:
            self._schedule_auto_cluster_refresh()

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
        media_type: str = "movie",
        tv_export_path: Path | None = None,
    ) -> None:
        if media_type == "all":
            resolved_tv = tv_export_path or self._resolve_tv_export_path()
            phases: list[tuple[str, Path]] = []
            if resolved_tv is not None and resolved_tv.is_file():
                phases.append(("tv", resolved_tv))
            if export_path.is_file():
                phases.append(("movie", export_path))
            export_label = ", ".join(p.name for _, p in phases) or export_path.name
            title_media = "ALL TV & MOVIES"
        else:
            phases = [(media_type, export_path)]
            export_label = export_path.name
            title_media = media_type.upper()

        scope_desc = "Full Export" if limit is None else f"Batch {limit}"
        run_ctx = self.run_logger.start_run(
            "tmdb_enrichment",
            f"TMDB {title_media} Enrichment · {scope_desc}",
            params={
                "mediaType": media_type,
                "exportFile": export_label,
                "limit": limit,
                "strategy": strategy,
                "minPopularity": min_popularity,
                "excludeVideo": exclude_video,
                "requestsPerSecond": requests_per_second,
                "stopOnError": stop_on_error,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        processed = stored = not_found = failed_cnt = rejected_cnt = 0
        last_logged = 0
        base_processed = base_stored = base_not_found = 0
        phase_stats: dict[str, int] = {}

        try:
            token = load_access_token(self.env_file)
            for phase_idx, (phase_media_type, phase_export_path) in enumerate(phases, start=1):
                if stop_event.is_set():
                    break
                phase_limit = None if limit is None else max(0, limit - processed)
                if phase_limit == 0:
                    break

                base_processed, base_stored, base_not_found = processed, stored, not_found
                phase_stats = {}
                with self.ingestion_lock:
                    self.ingestion["mediaType"] = phase_media_type
                    if len(phases) > 1:
                        self.ingestion["phase"] = f"{phase_idx}/{len(phases)}"

                if len(phases) > 1:
                    phase_name = "TV Series" if phase_media_type == "tv" else "Movies"
                    run_ctx.info(
                        f"Phase {phase_idx}/{len(phases)}: Enriching all {phase_name} from {phase_export_path.name}"
                    )

                def update_progress(
                    p_cnt: int,
                    s_cnt: int,
                    nf_cnt: int,
                    tmdb_id: int,
                    *,
                    _mtype: str = phase_media_type,
                    _bp: int = base_processed,
                    _bs: int = base_stored,
                    _bnf: int = base_not_found,
                ) -> None:
                    nonlocal processed, stored, not_found, last_logged
                    total_p = _bp + p_cnt
                    total_s = _bs + s_cnt
                    total_nf = _bnf + nf_cnt
                    processed, stored, not_found = total_p, total_s, total_nf
                    with self.ingestion_lock:
                        self.ingestion.update(
                            {
                                "mediaType": _mtype,
                                "processed": total_p,
                                "stored": total_s,
                                "notFound": total_nf,
                                "currentId": tmdb_id,
                            }
                        )
                    if total_p - last_logged >= 25 or (total_p == 1 and total_s == 0):
                        last_logged = total_p
                        run_ctx.progress(
                            f"{_mtype.upper()} #{tmdb_id} · attempted={total_p}, stored={total_s}, not_found={total_nf}",
                            metrics={
                                "processed": total_p,
                                "stored": total_s,
                                "notFound": total_nf,
                            },
                        )

                p_done, s_done, nf_done = ingest_export(
                    phase_export_path,
                    self.database_path,
                    token,
                    phase_limit,
                    "en-US",
                    requests_per_second=requests_per_second,
                    stop_event=stop_event,
                    stop_on_error=stop_on_error,
                    progress_callback=update_progress,
                    strategy=strategy,
                    min_popularity=min_popularity,
                    exclude_video=exclude_video if phase_media_type == "movie" else False,
                    retry_failed=retry_failed,
                    media_type=phase_media_type,
                    db_write_lock=self.db_write_lock,
                    stats_out=phase_stats,
                )
                processed = base_processed + p_done
                stored = base_stored + s_done
                not_found = base_not_found + nf_done
                failed_cnt += phase_stats.get("failed", 0)
                rejected_cnt += phase_stats.get("rejected", 0)
                phase_stats = {}

            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            failed_cnt += phase_stats.get("failed", 0)
            rejected_cnt += phase_stats.get("rejected", 0)
            if "processed" in phase_stats:
                processed = base_processed + phase_stats["processed"]
            if "stored" in phase_stats:
                stored = base_stored + phase_stats["stored"]
            if "notFound" in phase_stats:
                not_found = base_not_found + phase_stats["notFound"]
            status = "failed"
            error = str(exception)
            run_ctx.error("TMDB extraction failed", exc=exception)
            logging.getLogger(__name__).exception("TMDB ingestion failed")
            try:
                store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
                try:
                    store.record_ingestion_error("run", error)
                finally:
                    store.close()
            except (OSError, sqlite3.Error):
                logging.getLogger(__name__).exception("Unable to persist TMDB ingestion error")

        run_ctx.finish(
            status,
            metrics={
                "mediaType": media_type,
                "exportFile": export_label,
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
                "rejected": rejected_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_backfill_raw_payloads(
        self,
        limit: int | None,
        stop_event: threading.Event,
        *,
        media_type: str = "all",
        include_existing: bool = False,
        requests_per_second: float = 25.0,
        stop_on_error: bool = False,
    ) -> None:
        title = (
            "Full Catalog Raw JSON + Extended Metadata Refresh (Movies & TV)"
            if include_existing
            else "Backfill Missing Raw JSON Payloads (Movies & TV)"
        )
        run_ctx = self.run_logger.start_run(
            "raw_payload_backfill",
            title,
            params={
                "mediaType": media_type,
                "limit": limit,
                "includeExisting": include_existing,
                "requestsPerSecond": requests_per_second,
                "stopOnError": stop_on_error,
            },
        )
        with self.ingestion_lock:
            self.ingestion["runId"] = run_ctx.run_id

        last_logged = 0

        def update_progress(
            processed: int, stored: int, not_found: int, tmdb_id: int, mtype: str
        ) -> None:
            nonlocal last_logged
            with self.ingestion_lock:
                self.ingestion.update(
                    {
                        "processed": processed,
                        "stored": stored,
                        "notFound": not_found,
                        "currentId": tmdb_id,
                        "mediaType": mtype,
                    }
                )
            if processed - last_logged >= 25 or processed == 1:
                last_logged = processed
                run_ctx.progress(
                    f"Backfilling {mtype.upper()} #{tmdb_id} · attempted={processed}, stored={stored}, not_found={not_found}",
                    metrics={"processed": processed, "stored": stored, "notFound": not_found},
                )

        stats: dict[str, int] = {}
        try:
            token = load_access_token(self.env_file)
            stats = backfill_missing_raw_payloads(
                self.database_path,
                token,
                media_type=media_type,
                limit=limit,
                include_existing=include_existing,
                requests_per_second=requests_per_second,
                stop_on_error=stop_on_error,
                stop_event=stop_event,
                progress_callback=update_progress,
                db_write_lock=self.db_write_lock,
            )
            processed = stats["processed"]
            stored = stats["stored"]
            not_found = stats["notFound"]
            failed_cnt = stats.get("failed", 0)
            status, error = self._resolve_run_outcome(
                stop_event.is_set(), processed, stored, failed_cnt
            )
        except Exception as exception:
            processed = stored = not_found = failed_cnt = 0
            status = "failed"
            error = str(exception)
            run_ctx.error("Raw payload backfill aborted", exc=exception)
            logging.getLogger(__name__).exception("Raw payload backfill aborted")

        run_ctx.finish(
            status,
            metrics=stats
            or {
                "processed": processed,
                "stored": stored,
                "notFound": not_found,
                "failed": failed_cnt,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "failed": failed_cnt,
                }
            )
            self.ingestion_stop_event = None
        self.invalidate_caches()
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def start_export_refresh(self, export_kind: str = ExportKind.MOVIE.value) -> bool:
        total_count = 7 if export_kind == "all_entities" else 1
        first_kind = ExportKind.MOVIE.value if export_kind == "all_entities" else export_kind
        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] in {"running", "stopping"}
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                return False
            with self.ingestion_lock:
                self.export_refresh = {
                    "status": "running",
                    "exportKind": export_kind,
                    "phase": "preflight" if export_kind == "all_entities" else "importing",
                    "currentKind": first_kind,
                    "currentLabel": EXPORT_LABELS.get(first_kind, first_kind),
                    "completedCount": 0,
                    "totalCount": total_count,
                    "startedAt": datetime.now(timezone.utc).isoformat(),
                    "finishedAt": None,
                    "error": None,
                    "comparison": None,
                    "runId": None,
                }
        target_fn = (
            self._run_export_refresh
            if export_kind == ExportKind.MOVIE.value
            else lambda: self._run_multi_export_sync(export_kind)
        )
        worker = threading.Thread(
            target=target_fn,
            name=f"tmdb-export-{export_kind}",
            daemon=True,
        )
        worker.start()
        return True

    def _is_export_already_synced(
        self, kind: str, snap_date_iso: str, snap_path: Path
    ) -> tuple[bool, int]:
        table_map = {
            ExportKind.MOVIE.value: "movie_id_inventory",
            ExportKind.TV_SERIES.value: "tv_id_inventory",
            ExportKind.PERSON.value: "people",
            ExportKind.COLLECTION.value: "collections",
            ExportKind.TV_NETWORK.value: "tv_networks",
            ExportKind.KEYWORD.value: "keywords",
            ExportKind.PRODUCTION_COMPANY.value: "production_companies",
        }
        target_table = table_map.get(kind)
        if not target_table or not self.database_path.is_file():
            return False, 0
        conn = _readonly_connection(self.database_path)
        try:
            row = conn.execute(
                "SELECT source_path, snapshot_date, record_count FROM export_snapshots WHERE export_kind = ?",
                (kind,),
            ).fetchone()
            if not row:
                return False, 0
            row_counts = _read_row_counts(conn)
            table_rows = (
                row_counts[target_table]
                if target_table in row_counts
                else conn.execute(f"SELECT COUNT(*) FROM {target_table}").fetchone()[0]
            )
            if (
                table_rows > 0
                and row["snapshot_date"] == snap_date_iso
                and Path(row["source_path"]).resolve() == snap_path.resolve()
            ):
                return True, int(table_rows)
            return False, int(table_rows)
        except sqlite3.Error:
            return False, 0
        finally:
            conn.close()

    def _sync_movie_export_pair(
        self,
        run_ctx: RunContext,
        *,
        smart_skip: bool = False,
        store: CatalogStore | None = None,
        transactional: bool = True,
        preflight_pair: tuple[Any, Path, Any, Path] | None = None,
    ) -> dict[str, Any]:
        run_ctx.info(
            f"Resolving latest published Movie daily export pair in {self.export_directory}…"
        )
        if preflight_pair is None:
            current_date, current_path, previous_date, previous_path = (
                resolve_and_download_latest_pair(self.export_directory)
            )
        else:
            current_date, current_path, previous_date, previous_path = preflight_pair
        run_ctx.info(
            f"Resolved Movie snapshots: current={current_path.name} ({current_date.isoformat()}), previous={previous_path.name} ({previous_date.isoformat()})"
        )

        if smart_skip:
            already_synced, existing_rows = self._is_export_already_synced(
                ExportKind.MOVIE.value, current_date.isoformat(), current_path
            )
            if already_synced:
                file_stat = current_path.stat()
                with self.inventory_lock, self.db_write_lock:
                    local_store = store
                    owns_store = local_store is None
                    if local_store is None:
                        local_store = CatalogStore(self.database_path)
                    try:
                        local_store._set_dashboard_state(
                            "active_export_path", str(current_path.resolve())
                        )
                        if owns_store:
                            local_store.connection.commit()
                    finally:
                        if owns_store:
                            local_store.close()
                    self.export_path = current_path
                    self.inventory_fingerprint = (
                        str(current_path.resolve()),
                        file_stat.st_size,
                        file_stat.st_mtime_ns,
                    )
                existing_comp = self.snapshot_comparison()
                run_ctx.info(
                    f"Movies already synced to latest snapshot {current_path.name} ({existing_rows:,} rows) — active export verified."
                )
                return existing_comp or {
                    "currentDate": current_date.isoformat(),
                    "previousDate": previous_date.isoformat(),
                    "currentCount": existing_rows,
                    "added": 0,
                    "removed": 0,
                }

        with self.snapshot_lock:
            run_ctx.info(
                f"Computing added/removed ID diff between {current_path.name} and {previous_path.name}…"
            )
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
                local_store = store
                owns_store = local_store is None
                if local_store is None:
                    local_store = CatalogStore(self.database_path)
                try:
                    count = local_store.replace_daily_movie_id_inventory(
                        iter_movie_records(current_path),
                        current_path,
                        current_date.isoformat(),
                        comparison,
                        added_records,
                        removed_records,
                        self._snapshot_token(
                            current_path, file_stat.st_size, file_stat.st_mtime_ns
                        ),
                        transactional=transactional,
                    )
                finally:
                    if owns_store:
                        local_store.close()
                self.inventory_fingerprint = (
                    str(current_path.resolve()),
                    file_stat.st_size,
                    file_stat.st_mtime_ns,
                )
                self.export_path = current_path

        run_ctx.progress(
            f"Synced Movies ({current_path.name}): {count:,} IDs · +{comparison['added']:,} added / -{comparison['removed']:,} removed",
            metrics={
                "movieSnapshot": current_path.name,
                "movieRows": count,
                "movieAdded": comparison["added"],
                "movieRemoved": comparison["removed"],
            },
        )
        return comparison

    def _run_multi_export_sync(self, export_kind: str) -> None:
        is_all = export_kind == "all_entities"
        kinds = list(ALL_SEVEN_EXPORT_KINDS) if is_all else [export_kind]
        title = (
            "Sync All 7 TMDB Daily Exports (/p/exports)"
            if is_all
            else f"Sync TMDB {EXPORT_LABELS.get(export_kind, export_kind)} Export"
        )
        run_ctx = self.run_logger.start_run(
            "export_sync",
            title,
            params={"exportKind": export_kind, "targets": kinds},
        )
        with self.ingestion_lock:
            self.export_refresh["runId"] = run_ctx.run_id
            self.export_refresh["totalCount"] = len(kinds)

        comparison: dict[str, Any] | None = None
        synced_summary: dict[str, Any] = {}
        preflight: dict[str, tuple[Any, Path, int]] = {}
        movie_preflight_pair: tuple[Any, Path, Any, Path] | None = None
        batch_store: CatalogStore | None = None
        try:
            if is_all:
                run_ctx.info("Preflighting all 7 exports before database changes…")
                for pre_idx, kind in enumerate(kinds):
                    label = EXPORT_LABELS.get(kind, kind)
                    with self.ingestion_lock:
                        self.export_refresh.update(
                            {
                                "phase": "preflight",
                                "currentKind": kind,
                                "currentLabel": label,
                                "completedCount": pre_idx,
                            }
                        )
                    if kind == ExportKind.MOVIE.value:
                        (
                            movie_current,
                            movie_current_path,
                            movie_previous,
                            movie_previous_path,
                        ) = resolve_and_download_latest_pair(self.export_directory)
                        movie_preflight_pair = (
                            movie_current,
                            movie_current_path,
                            movie_previous,
                            movie_previous_path,
                        )
                        preflight[ExportKind.MOVIE.value] = (
                            movie_current,
                            movie_current_path,
                            validate_export_file(movie_current_path, ExportKind.MOVIE.value),
                        )
                    else:
                        snap_date, snap_path, validated_count = resolve_and_download_latest_single(
                            self.export_directory, export_kind=kind
                        )
                        preflight[kind] = (snap_date, snap_path, validated_count)
                run_ctx.info("All 7 exports preflighted successfully; starting atomic database sync…")
                batch_store = CatalogStore(self.database_path)
                batch_store.connection.execute("BEGIN")

            for idx, kind in enumerate(kinds):
                label = EXPORT_LABELS.get(kind, kind)
                with self.ingestion_lock:
                    self.export_refresh.update(
                        {
                            "phase": "importing",
                            "currentKind": kind,
                            "currentLabel": label,
                            "completedCount": idx,
                        }
                    )

                if kind == ExportKind.MOVIE.value:
                    comparison = self._sync_movie_export_pair(
                        run_ctx,
                        smart_skip=is_all,
                        store=batch_store,
                        transactional=not is_all,
                        preflight_pair=movie_preflight_pair,
                    )
                    synced_summary[kind] = {
                        "snapshot": self.export_path.name,
                        "rows": comparison.get("currentCount", 0),
                    }
                    with self.ingestion_lock:
                        self.export_refresh["comparison"] = comparison
                else:
                    run_ctx.info(f"[{idx + 1}/{len(kinds)}] Resolving latest {label} export…")
                    if is_all and kind in preflight:
                        snap_date, snap_path, validated_count = preflight[kind]
                    else:
                        snap_date, snap_path, validated_count = resolve_and_download_latest_single(
                            self.export_directory, export_kind=kind
                        )
                    already_synced, existing_rows = (
                        self._is_export_already_synced(kind, snap_date.isoformat(), snap_path)
                        if is_all
                        else (False, 0)
                    )
                    if already_synced:
                        synced_summary[kind] = {
                            "snapshot": snap_path.name,
                            "rows": existing_rows,
                            "skipped": True,
                        }
                        run_ctx.progress(
                            f"[{idx + 1}/{len(kinds)}] {label} already synced ({snap_path.name}, {existing_rows:,} rows)",
                            metrics={"completedExports": idx + 1, "totalExports": len(kinds)},
                        )
                    else:
                        run_ctx.info(
                            f"[{idx + 1}/{len(kinds)}] Bulk-syncing {label} from {snap_path.name} ({validated_count:,} records)…"
                        )
                        with self.db_write_lock:
                            store = batch_store or CatalogStore(self.database_path)
                            owns_store = batch_store is None
                            try:
                                count = store.sync_export_snapshot(
                                    kind,
                                    iter_export_records(snap_path, kind),
                                    snap_path,
                                    snap_date.isoformat(),
                                    transactional=not is_all,
                                )
                            finally:
                                if owns_store:
                                    store.close()
                        synced_summary[kind] = {
                            "snapshot": snap_path.name,
                            "rows": count,
                        }
                        run_ctx.progress(
                            f"[{idx + 1}/{len(kinds)}] Synced {label}: {count:,} rows ({snap_path.name})",
                            metrics={"completedExports": idx + 1, "totalExports": len(kinds)},
                        )

            if batch_store is not None:
                batch_store.connection.commit()
                batch_store.close()
                batch_store = None
            status = "completed"
            error = None
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exception:
            if batch_store is not None:
                batch_store.connection.rollback()
                batch_store.close()
                batch_store = None
            status = "failed"
            error = str(exception)
            run_ctx.error(f"Export sync failed ({export_kind})", exc=exception)

        run_ctx.finish(
            status,
            metrics={
                "exportKind": export_kind,
                "activeMovieExport": self.export_path.name,
                "exports": synced_summary,
            },
            error_message=error,
        )

        with self.ingestion_lock:
            self.export_refresh.update(
                {
                    "status": status,
                    "phase": "done" if status == "completed" else status,
                    "currentKind": None,
                    "currentLabel": None,
                    "completedCount": len(kinds) if status == "completed" else self.export_refresh.get("completedCount", 0),
                    "comparison": comparison if comparison is not None else self.export_refresh.get("comparison"),
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
        self.invalidate_caches(include_comparison=True)
        if status == "completed":
            self._schedule_auto_cluster_refresh()

    def _run_export_refresh(self) -> None:
        run_ctx = self.run_logger.start_run(
            "export_sync",
            "Refresh Daily Movie ID Snapshot & Diff",
            params={"exportKind": ExportKind.MOVIE.value},
        )
        with self.ingestion_lock:
            self.export_refresh["runId"] = run_ctx.run_id
            self.export_refresh["currentKind"] = ExportKind.MOVIE.value
            self.export_refresh["currentLabel"] = "Movies"
            self.export_refresh["totalCount"] = 1

        try:
            comparison = self._sync_movie_export_pair(run_ctx, smart_skip=False)
            status = "completed"
            error = None
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exception:
            comparison = None
            status = "failed"
            error = str(exception)
            run_ctx.error("Movie daily export refresh failed", exc=exception)

        run_ctx.finish(
            status,
            metrics={
                "exportKind": ExportKind.MOVIE.value,
                "activeMovieExport": self.export_path.name,
                "comparison": comparison,
            },
            error_message=error,
        )
        with self.ingestion_lock:
            self.export_refresh.update(
                {
                    "status": status,
                    "phase": "done" if status == "completed" else status,
                    "currentKind": None,
                    "currentLabel": None,
                    "completedCount": 1 if status == "completed" else 0,
                    "comparison": comparison,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
        self.invalidate_caches(include_comparison=True)
        if status == "completed":
            self._schedule_auto_cluster_refresh()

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

    def record_user_interaction(
        self,
        tmdb_id: int,
        signal_type: SignalType,
        media_type: MediaType = MediaType.MOVIE,
        user_id: str | None = None,
        rating: float | None = None,
    ) -> dict[str, Any]:
        eff_uid = user_id or self.active_backup_user_id or "local"
        event = InteractionEvent(
            key=MediaKey(media_type, tmdb_id),
            signal_type=signal_type,
            occurred_at=datetime.now(timezone.utc),
            user_id=eff_uid,
            rating=rating,
            acquisition_source="dashboard",
        )
        with self.db_write_lock:
            store = CatalogStore(self.database_path)
            try:
                signals = store.record_interaction(event)
            finally:
                store.close()
        self.invalidate_caches()
        return {
            "eventId": str(event.event_id),
            "tmdbId": tmdb_id,
            "mediaType": media_type.value,
            "signals": signals,
        }

    def import_cinescope_json(
        self,
        payload: dict[str, Any],
        user_id: str | None = None,
        display_name: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        run_ctx = self.run_logger.start_run(
            "cinescope_import",
            f"CineScope Backup Import ({user_id or 'local'})",
            params={"userId": user_id or "local", "displayName": display_name, "filename": filename},
        )
        try:
            parsed = parse_cinescope_backup(
                payload, user_id=user_id, display_name=display_name
            )
            run_ctx.info(
                f"Parsed CineScope {parsed.format_kind} backup v{parsed.version} · "
                f"movies={parsed.summary['moviesCount']}, tv={parsed.summary['tvCount']}, "
                f"people={parsed.summary['favoritePeopleCount']}, "
                f"universes={parsed.summary['savedUniversesCount'] + parsed.summary['savedFranchisesCount']}, "
                f"adultFiltered={parsed.summary['adultFilteredCount']}"
            )
            with self.db_write_lock:
                store = CatalogStore(self.database_path)
                try:
                    result = store.import_cinescope_backup(parsed)
                finally:
                    store.close()
            self.active_backup_user_id = parsed.user_id
            self.active_backup_filename = filename or "cinescope-backup.json"
            self.invalidate_caches()
            run_ctx.finish(
                "completed",
                metrics={
                    "totalLibraryTitles": result["totalLibraryTitles"],
                    "moviesCount": result["moviesCount"],
                    "tvCount": result["tvCount"],
                    "favoritePeopleCount": result["favoritePeopleCount"],
                    "adultFilteredCount": result.get("adultFilteredCount", 0),
                    "missingHydration": result["hydration"]["totalMissing"],
                },
            )
            return {
                **result,
                "runId": run_ctx.run_id,
                "filename": self.active_backup_filename,
            }
        except Exception as err:
            run_ctx.error("Failed to import CineScope backup", exc=err)
            run_ctx.finish("failed", error_message=str(err))
            raise

    def clear_active_backup(self) -> None:
        self.active_backup_user_id = None
        self.active_backup_filename = None
        self.invalidate_caches()

    def execute_clustering(self, options: dict[str, Any]) -> dict[str, Any]:
        if not self.clustering_lock.acquire(blocking=False):
            raise BlockingIOError("A clustering computation is already in progress")
        succeeded = False
        try:
            media_filter = str(options.get("mediaFilter", "all"))
            algorithm = str(options.get("algorithm", "hdbscan"))
            n_clusters = int(options.get("nClusters", 14))
            min_cluster_size = int(options.get("minClusterSize", 18))
            assign_outliers = bool(options.get("assignOutliers", True))
            ds_only = bool(options.get("dsOnly", True))
            raw_max_items = options.get("maxItems")
            max_items = int(raw_max_items) if raw_max_items is not None else None
            auto_refresh = bool(options.get("autoRefresh", False))
            run_ctx = self.run_logger.start_run(
                "clustering",
                f"{'Automatic ' if auto_refresh else ''}"
                f"3D Projection + {algorithm.upper()} Clustering ({media_filter})",
                params={
                    "mediaFilter": media_filter,
                    "algorithm": algorithm,
                    "nClusters": n_clusters,
                    "minClusterSize": min_cluster_size,
                    "assignOutliers": assign_outliers,
                    "dsOnly": ds_only,
                    "maxItems": max_items,
                },
            )
            try:
                store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
                try:
                    summary = run_catalog_clustering(
                        store,
                        media_filter=media_filter,
                        algorithm=algorithm,
                        n_clusters=n_clusters,
                        min_cluster_size=min_cluster_size,
                        assign_outliers=assign_outliers,
                        ds_only=ds_only,
                        max_items=max_items,
                        include_user_id=self.active_backup_user_id,
                        write_lock=self.db_write_lock,
                    )
                finally:
                    store.close()
                top_labels = [c["label"] for c in summary.get("clusters", [])[:5]]
                run_ctx.info(
                    f"Discovered {summary['clusterCount']} clusters over {summary['itemCount']} items "
                    f"(silhouette={summary.get('silhouetteScore')}) · top={top_labels}"
                )
                run_ctx.finish(
                    "completed",
                    metrics={
                        "algorithm": algorithm,
                        "mediaFilter": media_filter,
                        "itemCount": summary["itemCount"],
                        "clusterCount": summary["clusterCount"],
                        "silhouetteScore": summary.get("silhouetteScore"),
                    },
                )
                self.invalidate_caches()
                succeeded = True
                return {**summary, "pipelineRunId": run_ctx.run_id}
            except Exception as err:
                self._set_cluster_projection_dirty()
                run_ctx.error("Catalog clustering failed", exc=err)
                run_ctx.finish("failed", error_message=str(err))
                raise
        finally:
            self.clustering_lock.release()
            if succeeded:
                self._schedule_auto_cluster_refresh()

    def heal_status_snapshot(self) -> dict[str, Any]:
        with self.ingestion_lock:
            return dict(self.heal_status)

    def start_async_heal(self) -> bool:
        with self.ingestion_lock:
            if self.heal_status.get("status") == "running":
                return False
            self.heal_status = {
                "status": "running",
                "step": 0,
                "totalSteps": 6,
                "percent": 5,
                "label": "Starting SQLite catalog verification…",
                "result": None,
                "error": None,
                "runId": None,
            }

        def _worker() -> None:
            try:
                result = self.heal_catalog_integrity()
                with self.ingestion_lock:
                    self.heal_status.update(
                        {
                            "status": "completed",
                            "step": 6,
                            "totalSteps": 6,
                            "percent": 100,
                            "label": "Verification complete",
                            "result": result,
                            "error": None,
                            "runId": result.get("runId"),
                        }
                    )
            except Exception as exc:
                with self.ingestion_lock:
                    self.heal_status.update(
                        {
                            "status": "failed",
                            "label": f"Verification failed: {exc}",
                            "error": str(exc),
                        }
                    )

        threading.Thread(target=_worker, name="tmdb-db-heal", daemon=True).start()
        return True

    def heal_catalog_integrity(self) -> dict[str, Any]:
        ingestion_active = self.ingestion_snapshot()["status"] in {"running", "stopping"}
        run_ctx = self.run_logger.start_run(
            "diagnostics",
            "Verify & Heal SQLite Catalog Integrity",
            params={"resetFetching": not ingestion_active, "recountTables": True, "deepCheck": True},
        )
        with self.ingestion_lock:
            self.heal_status["runId"] = run_ctx.run_id

        def on_step(step: int, total: int, label: str) -> None:
            pct = min(98, max(5, int(round((step - 0.3) * 100 / total))))
            with self.ingestion_lock:
                self.heal_status.update(
                    {
                        "step": step,
                        "totalSteps": total,
                        "percent": pct,
                        "label": label,
                    }
                )
            run_ctx.progress(f"Step {step}/{total}: {label}")

        try:
            store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
            try:
                healed = store.reconcile_catalog_integrity(
                    reset_fetching=not ingestion_active,
                    recount_tables=True,
                    progress_cb=on_step,
                )
                diagnostics = inspect_catalog_integrity(
                    store.connection,
                    user_id=self.active_backup_user_id or "local",
                    ingestion_running=ingestion_active,
                    deep_check=True,
                    progress_cb=on_step,
                )
            finally:
                store.close()
            self.invalidate_caches()
            run_ctx.info(f"Reconciled catalog integrity: healed={healed}, diagnostics={diagnostics}")
            run_ctx.finish(
                "completed" if diagnostics["healthy"] else "warning",
                metrics={
                    **healed,
                    "healthy": diagnostics["healthy"],
                    "failedRetryable": diagnostics["failedRetryable"],
                },
            )
            return {
                "healed": healed,
                "diagnostics": diagnostics,
                "runId": run_ctx.run_id,
            }
        except Exception as err:
            run_ctx.error("Catalog integrity heal failed", exc=err)
            run_ctx.finish("failed", error_message=str(err))
            raise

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
        
        
class DashboardHandler(BaseHTTPRequestHandler):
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
            self._serve_mining_overview()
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

    def _serve_diagnostics(self, query: dict[str, list[str]]) -> None:
        default_uid = self.server.active_backup_user_id or "__none__"
        user_id = query.get("userId", [default_uid])[0].strip() or default_uid
        connection = self._connect()
        if connection is None:
            return
        try:
            ingestion_running = self.server.ingestion_snapshot()["status"] in {
                "running",
                "stopping",
            }
            diagnostics = inspect_catalog_integrity(
                connection,
                user_id=user_id,
                ingestion_running=ingestion_running,
                deep_check=False,
            )
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to inspect diagnostics: {error}"})
            return
        finally:
            connection.close()
        diagnostics["healStatus"] = self.server.heal_status_snapshot()
        self._send_json(200, diagnostics)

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

    def _serve_interactions(self, query: dict[str, list[str]]) -> None:
        default_uid = self.server.active_backup_user_id or "local"
        user_id = query.get("userId", [default_uid])[0].strip() or default_uid
        connection = self._connect()
        if connection is None:
            return
        try:
            rows = connection.execute(
                """
                SELECT e.event_id, e.media_type, e.tmdb_id, e.signal_type, e.rating,
                       e.acquisition_source, e.occurred_at,
                       COALESCE(c.title, uml.stub_title) AS title
                FROM interaction_events e
                LEFT JOIN media_catalog c
                  ON c.media_type = e.media_type AND c.tmdb_id = e.tmdb_id
                LEFT JOIN user_media_library uml
                  ON uml.user_id = e.user_id
                 AND uml.media_type = e.media_type
                 AND uml.tmdb_id = e.tmdb_id
                WHERE e.user_id = ?
                ORDER BY e.occurred_at DESC, e.rowid DESC
                LIMIT 30
                """,
                (user_id,),
            ).fetchall()
            counts = {
                key: len(_matching_signal_keys(connection, key, "all", user_id))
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

    def _serve_exports_hub(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            snaps = {
                row["export_kind"]: _serialize_row(row)
                for row in connection.execute("SELECT * FROM export_snapshots")
            }
            row_counts = _read_row_counts(connection)

            def fast_count(table_name: str) -> int:
                if table_name in row_counts:
                    return row_counts[table_name]
                return connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]

            table_counts = {
                ExportKind.MOVIE.value: fast_count("movie_id_inventory"),
                ExportKind.TV_SERIES.value: fast_count("tv_id_inventory"),
                ExportKind.PERSON.value: fast_count("people"),
                ExportKind.COLLECTION.value: fast_count("collections"),
                ExportKind.TV_NETWORK.value: fast_count("tv_networks"),
                ExportKind.KEYWORD.value: fast_count("keywords"),
                ExportKind.PRODUCTION_COMPANY.value: fast_count("production_companies"),
            }
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to inspect exports: {error}"})
            return
        finally:
            connection.close()

        items = []
        custom_exp_dir = (
            self.server.export_directory
            if self.server.export_directory != PROJECT_ROOT / "data" / "exports"
            else None
        )
        for kind, prefix in EXPORT_PREFIXES.items():
            snap = snaps.get(kind)
            local_file = discover_export_for_kind(
                PROJECT_ROOT, kind, self.server.database_path, custom_exp_dir
            )
            if (
                kind == ExportKind.MOVIE.value
                and local_file is None
                and self.server.export_path.is_file()
            ):
                local_file = self.server.export_path
            items.append(
                {
                    "exportKind": kind,
                    "label": EXPORT_LABELS.get(kind, kind),
                    "prefix": prefix,
                    "localFile": local_file.name if local_file else None,
                    "snapshotDate": snap["snapshot_date"] if snap else None,
                    "syncedCount": snap["record_count"] if snap else 0,
                    "dbRows": table_counts.get(kind, 0),
                    "syncedAt": snap["synced_at"] if snap else None,
                }
            )
        self._send_json(
            200,
            {
                "refresh": self.server.export_refresh_snapshot(),
                "exports": items,
            },
        )

    def _serve_runs(self, query: dict[str, list[str]]) -> None:
        run_type = query.get("type", ["all"])[0].strip() or "all"
        status_filter = query.get("status", ["all"])[0].strip() or "all"
        try:
            limit = min(100, max(1, int(query.get("limit", ["40"])[0])))
        except ValueError:
            self._send_json(400, {"error": "limit must be an integer"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            payload = self.server.run_logger.list_runs(
                connection,
                run_type=run_type,
                status_filter=status_filter,
                limit=limit,
            )
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read pipeline runs: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, payload)

    def _serve_run_detail(self, raw_run_id: str) -> None:
        run_id = raw_run_id.strip()
        if not run_id or "/" in run_id or ".." in run_id:
            self._send_json(400, {"error": "Invalid run ID"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            detail = self.server.run_logger.get_run_detail(connection, run_id)
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read run detail: {error}"})
            return
        finally:
            connection.close()
        if detail is None:
            self._send_json(404, {"error": "Run log not found"})
            return
        self._send_json(200, detail)

    def _serve_cinescope_profile(self, query: dict[str, list[str]]) -> None:
        active_uid = self.server.active_backup_user_id
        if not active_uid:
            self._send_json(
                200,
                {
                    "requiresBackup": True,
                    "hasImportedBackup": False,
                    "filename": None,
                    "counts": {},
                    "tasteIslands": [],
                },
            )
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            profile = build_user_taste_profile(connection, user_id=active_uid)
            profile.pop("_internal", None)
            profile["requiresBackup"] = False
            profile["filename"] = self.server.active_backup_filename
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to build user taste profile: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, profile)

    def _serve_clusters(self, query: dict[str, list[str]]) -> None:
        media_filter = query.get("mediaType", ["all"])[0].strip()
        if media_filter not in {"all", "movie", "tv"}:
            self._send_json(400, {"error": "mediaType must be 'all', 'movie', or 'tv'"})
            return
        cluster_id: int | None = None
        if query.get("clusterId") and query["clusterId"][0] != "":
            try:
                cluster_id = int(query["clusterId"][0])
            except ValueError:
                self._send_json(400, {"error": "clusterId must be an integer"})
                return
        connection = self._connect()
        if connection is None:
            return
        try:
            snapshot = get_cluster_map_snapshot(
                connection,
                media_filter=media_filter,
                cluster_id=cluster_id,
                user_id=self.server.active_backup_user_id,
            )
            snapshot["projectionRunning"] = self.server.clustering_lock.locked()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to load clusters: {error}"})
            return
        finally:
            connection.close()
        if snapshot.get("projectionDirty"):
            self.server._schedule_auto_cluster_refresh()
        self._send_json(200, snapshot)

    def _serve_cluster_status(self) -> None:
        connection = self._connect()
        if connection is None:
            return
        try:
            run_row = connection.execute(
                "SELECT run_id, item_count FROM cluster_runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            dirty_row = connection.execute(
                "SELECT value FROM dashboard_state WHERE key = 'cluster_projection_dirty'"
            ).fetchone()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read cluster status: {error}"})
            return
        finally:
            connection.close()
        dirty = bool(dirty_row and dirty_row[0] == "1")
        if dirty:
            self.server._schedule_auto_cluster_refresh()
        self._send_json(
            200,
            {
                "available": run_row is not None,
                "runId": run_row[0] if run_row else None,
                "itemCount": run_row[1] if run_row else 0,
                "projectionDirty": dirty,
                "projectionRunning": self.server.clustering_lock.locked(),
            },
        )

    def _serve_personal_recommendations(self, query: dict[str, list[str]]) -> None:
        mode = query.get("mode", ["discover"])[0].strip()
        active_uid = self.server.active_backup_user_id
        if not active_uid:
            self._send_json(
                200,
                {
                    "requiresBackup": True,
                    "mode": mode,
                    "profile": None,
                    "results": [],
                    "lanes": [],
                },
            )
            return

        media_filter = query.get("mediaType", ["all"])[0].strip()
        availability = query.get("availability", ["any"])[0].strip()
        if availability not in {"any", "region_any", "region_flatrate"}:
            self._send_json(400, {"error": "availability must be 'any', 'region_any', or 'region_flatrate'"})
            return
        try:
            limit = min(40, max(1, int(query.get("limit", ["16"])[0])))
        except ValueError:
            self._send_json(400, {"error": "limit must be an integer"})
            return
        if mode not in {"discover", "watchlist", "lanes"}:
            self._send_json(400, {"error": "mode must be 'discover', 'watchlist', or 'lanes'"})
            return
        if media_filter not in {"all", "movie", "tv"}:
            self._send_json(400, {"error": "mediaType must be 'all', 'movie', or 'tv'"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            payload = recommend_for_user(
                connection,
                user_id=active_uid,
                mode=mode,
                media_filter=media_filter,
                limit=limit,
                availability=availability,
            )
            payload["requiresBackup"] = False
        except (sqlite3.Error, ValueError) as error:
            self._send_json(500, {"error": f"Unable to compute recommendations: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, payload)

    def _active_user_region(self, connection: sqlite3.Connection) -> str:
        uid = self.server.active_backup_user_id or "local"
        row = connection.execute(
            "SELECT region FROM user_profiles WHERE user_id = ?", (uid,)
        ).fetchone()
        return str(row[0]).upper() if row and row[0] else "US"

    def _serve_similar_recommendations(self, query: dict[str, list[str]]) -> None:
        media_type = query.get("mediaType", ["movie"])[0].strip()
        media_filter = query.get("mediaFilter", ["all"])[0].strip()
        include_col = query.get("includeCollection", ["0"])[0] in {"1", "true"}
        availability = query.get("availability", ["any"])[0].strip()
        if availability not in {"any", "region_any", "region_flatrate"}:
            availability = "any"
        try:
            tmdb_id = int(query.get("tmdbId", ["0"])[0])
            limit = min(30, max(1, int(query.get("limit", ["12"])[0])))
        except ValueError:
            self._send_json(400, {"error": "tmdbId and limit must be integers"})
            return
        if media_type not in {"movie", "tv"} or tmdb_id <= 0:
            self._send_json(400, {"error": "Valid mediaType ('movie'|'tv') and tmdbId required"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            region = self._active_user_region(connection)
            payload = recommend_similar_items(
                connection,
                media_type=media_type,
                tmdb_id=tmdb_id,
                limit=limit,
                media_filter=media_filter,
                include_same_collection=include_col,
                region=region,
                availability=availability,
            )
        except ValueError as error:
            self._send_json(404, {"error": str(error)})
            return
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to compute similar items: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, payload)

    def _serve_vibe_recommendations(self, query: dict[str, list[str]]) -> None:
        vibe_q = query.get("q", [""])[0].strip()[:160]
        media_filter = query.get("mediaFilter", ["all"])[0].strip()
        availability = query.get("availability", ["any"])[0].strip()
        if availability not in {"any", "region_any", "region_flatrate"}:
            availability = "any"
        cluster_id: int | None = None
        if query.get("clusterId") and query["clusterId"][0] != "":
            try:
                cluster_id = int(query["clusterId"][0])
            except ValueError:
                self._send_json(400, {"error": "clusterId must be an integer"})
                return
        try:
            limit = min(30, max(1, int(query.get("limit", ["16"])[0])))
        except ValueError:
            self._send_json(400, {"error": "limit must be an integer"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            region = self._active_user_region(connection)
            payload = recommend_by_vibe_or_cluster(
                connection,
                query=vibe_q,
                cluster_id=cluster_id,
                media_filter=media_filter,
                limit=limit,
                region=region,
                availability=availability,
            )
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to run vibe search: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, payload)

    def _serve_mining_overview(self) -> None:
        store = CatalogStore(self.server.database_path, write_lock=self.server.db_write_lock)
        try:
            overview = store.get_mining_overview()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read mining overview: {error}"})
            return
        finally:
            store.close()
        self._send_json(200, overview)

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

    def _serve_overview(self, query: dict[str, list[str]] | None = None) -> None:
        force = bool(query and query.get("force", ["0"])[0] in {"1", "true"})
        try:
            payload = self.server.cached_overview_payload(force=force)
        except (OSError, ValueError, sqlite3.Error) as error:
            self._send_json(500, {"error": f"Unable to read catalog summary: {error}"})
            return
        self._send_json(200, payload)

    def _serve_movies(self, query: dict[str, list[str]]) -> None:
        try:
            page = max(1, int(query.get("page", ["1"])[0]))
            page_size = min(50, max(1, int(query.get("pageSize", ["20"])[0])))
            sort = query.get("sort", ["title"])[0]
            direction = query.get("direction", ["asc"])[0].lower()
            genre_id = int(query["genre"][0]) if query.get("genre") else None
            min_votes = int(query["minVotes"][0]) if query.get("minVotes") else 0
            cluster_id = (
                int(query["cluster"][0])
                if query.get("cluster") and query["cluster"][0] != ""
                else None
            )
        except ValueError:
            self._send_json(
                400, {"error": "Invalid page, pageSize, minVotes, cluster, or genre filter"}
            )
            return
        if sort not in SORT_COLUMNS or direction not in {"asc", "desc"}:
            self._send_json(400, {"error": "Invalid sort selection"})
            return

        media_type_filter = query.get("mediaType", ["movie"])[0].strip().lower()
        if media_type_filter not in {"movie", "tv", "all"}:
            self._send_json(400, {"error": "mediaType must be 'movie', 'tv', or 'all'"})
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
        conditions: list[str] = ["m.adult = 0"]
        params: list[Any] = []
        if media_type_filter in {"movie", "tv"}:
            conditions.append("m.media_type = ?")
            params.append(media_type_filter)
        else:
            conditions.append("m.media_type IN ('movie', 'tv')")

        if search:
            fts_query = _build_fts5_query(search)
            if fts_query:
                conditions.append(
                    """
                    m.rowid IN (
                        SELECT rowid FROM media_catalog_fts
                        WHERE media_catalog_fts MATCH ?
                    )
                    """
                )
                params.append(fts_query)
            else:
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
        if cluster_id is not None:
            conditions.append(
                """
                EXISTS (
                    SELECT 1 FROM media_clusters mc_f
                    WHERE mc_f.media_type = m.media_type
                      AND mc_f.tmdb_id = m.tmdb_id
                      AND mc_f.cluster_id = ?
                )
                """
            )
            params.append(cluster_id)
        if min_votes > 0:
            conditions.append("COALESCE(m.vote_count, 0) >= ?")
            params.append(min_votes)
        if ds_only:
            conditions.append("m.ds_eligible = 1")
        if hide_video:
            conditions.append("COALESCE(m.video, 0) = 0")

        active_uid = self.server.active_backup_user_id or "local"
        connection = self._connect()
        if connection is None:
            return
        try:
            if signal_filter:
                matched_keys = _matching_signal_keys(
                    connection, signal_filter, media_type_filter, user_id=active_uid
                )
                if not matched_keys:
                    self._send_json(
                        200,
                        {"page": page, "pageSize": page_size, "total": 0, "results": []},
                    )
                    return
                key_clauses = " OR ".join(
                    "(m.media_type = ? AND m.tmdb_id = ?)" for _ in matched_keys
                )
                conditions.append(f"({key_clauses})")
                for km, kid in matched_keys:
                    params.extend((km, kid))

            where = " AND ".join(conditions)
            sort_column = SORT_COLUMNS[sort]
            order_by = "DESC" if direction == "desc" else "ASC"
            offset = (page - 1) * page_size

            # Use O(1) total when browsing unfiltered All Titles at 2M+ scale
            unfiltered_all = (
                media_type_filter == "all"
                and not search
                and genre_id is None
                and cluster_id is None
                and min_votes <= 0
                and not ds_only
                and not hide_video
                and not signal_filter
            )
            row_counts = _read_row_counts(connection) if unfiltered_all else {}
            if unfiltered_all and "media_catalog" in row_counts:
                total = row_counts["media_catalog"]
            else:
                total = connection.execute(
                    f"SELECT COUNT(*) FROM media_catalog m WHERE {where}", params
                ).fetchone()[0]

            # Avoid NULLS LAST on non-null indexed columns so SQLite uses B-tree indexes directly
            order_expr = (
                f"m.{sort_column} {order_by}"
                if sort in {"title", "popularity"}
                else f"m.{sort_column} {order_by} NULLS LAST"
            )

            rows = connection.execute(
                f"""
                SELECT
                    m.media_type, m.tmdb_id, m.title, m.original_title, m.release_date,
                    m.runtime_minutes, m.original_language, m.popularity,
                    m.vote_average, m.vote_count, m.weighted_rating,
                    m.ds_eligible, m.video, m.poster_path,
                    m.number_of_seasons, m.number_of_episodes, m.tv_type,
                    m.tmdb_active, m.inactive_since, m.fetched_at,
                    mc_cl.cluster_id, mc_cl.cluster_label,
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
                LEFT JOIN media_clusters mc_cl
                  ON mc_cl.media_type = m.media_type AND mc_cl.tmdb_id = m.tmdb_id
                WHERE {where}
                ORDER BY {order_expr}, m.tmdb_id
                LIMIT ? OFFSET ?
                """,
                (*params, page_size, offset),
            ).fetchall()

            serialized = [_serialize_row(row) for row in rows]
            signals_map = _batch_user_signals_multi(
                connection,
                [(item["media_type"], item["tmdb_id"]) for item in serialized],
                user_id=active_uid,
            )
            for item in serialized:
                item["user_signals"] = signals_map.get(
                    (item["media_type"], item["tmdb_id"]),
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

    def _serve_genres(self, query: dict[str, list[str]]) -> None:
        media_type = query.get("mediaType", ["all"])[0].strip().lower()
        connection = self._connect()
        if connection is None:
            return
        try:
            if media_type in {"movie", "tv"}:
                rows = connection.execute(
                    """
                    SELECT g.id, g.name, COUNT(mg.tmdb_id) AS movie_count
                    FROM genres g
                    JOIN media_genres mg ON mg.genre_id = g.id
                    JOIN media_catalog mc
                      ON mc.media_type = mg.media_type AND mc.tmdb_id = mg.tmdb_id
                    WHERE mg.media_type = ? AND mc.adult = 0
                    GROUP BY g.id, g.name
                    ORDER BY g.name
                    """,
                    (media_type,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT g.id, g.name, COUNT(mg.tmdb_id) AS movie_count
                    FROM genres g
                    JOIN media_genres mg ON mg.genre_id = g.id
                    JOIN media_catalog mc
                      ON mc.media_type = mg.media_type AND mc.tmdb_id = mg.tmdb_id
                    WHERE mc.adult = 0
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
            row_counts = _read_row_counts(connection)
            results = [
                {
                    "name": name,
                    "rows": (
                        row_counts[name]
                        if name in row_counts
                        else connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    ),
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
            "recovery": {"failed_records", "missing_library", "rejected_records"},
        }
        if scope not in valid_kinds or kind not in valid_kinds[scope]:
            self._send_json(400, {"error": "Invalid change scope or category"})
            return

        comparison: dict[str, Any] | None = None
        if scope != "recovery":
            try:
                self.server.progress_snapshot()
                comparison = self.server.snapshot_comparison()
            except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
                self._send_json(500, {"error": f"Unable to prepare change view: {error}"})
                return

        active_uid = self.server.active_backup_user_id or "__none__"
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
            conditions = [
                "comparison_date = ?",
                "change_type = ?",
                "COALESCE(adult, 0) = 0",
            ]
            params: list[Any] = [
                (comparison or {}).get("currentDate", ""),
                kind,
            ]
            search_fields = "(CAST(tmdb_id AS TEXT) LIKE ? ESCAPE '\\' OR original_title LIKE ? ESCAPE '\\')"
        elif scope == "recovery" and kind in {"failed_records", "rejected_records"}:
            is_rejected = kind == "rejected_records"
            status_target = "rejected" if is_rejected else "failed"
            reason_expr = (
                "CASE WHEN LOWER(COALESCE(st.error, '')) LIKE '%adult%' OR LOWER(COALESCE(st.error, '')) LIKE '%18+%' "
                "THEN 'Excluded by content policy' ELSE COALESCE(st.error, 'Excluded by content policy') END"
                if is_rejected
                else "COALESCE(st.error, 'Request failed')"
            )
            adult_expr = (
                "COALESCE(m_inv.adult, tv_inv.adult, uml.is_adult, 1)"
                if is_rejected
                else "0"
            )
            select = f"""
                st.tmdb_id,
                UPPER(st.media_type) || ' · ' ||
                COALESCE(uml.stub_title, m_inv.original_title, tv_inv.original_name, '#' || st.tmdb_id) ||
                ' — ' || {reason_expr} ||
                ' (attempts: ' || st.attempts || ')' AS title,
                COALESCE(m_inv.popularity, tv_inv.popularity) AS popularity,
                {adult_expr} AS adult,
                0 AS video,
                '{kind}' AS change_type,
                st.updated_at AS comparison_date
            """
            from_clause = """
                ingestion_state st
                LEFT JOIN user_media_library uml
                  ON uml.user_id = ?
                 AND uml.media_type = st.media_type
                 AND uml.tmdb_id = st.tmdb_id
                LEFT JOIN movie_id_inventory m_inv
                  ON st.media_type = 'movie' AND m_inv.tmdb_id = st.tmdb_id
                LEFT JOIN tv_id_inventory tv_inv
                  ON st.media_type = 'tv' AND tv_inv.tmdb_id = st.tmdb_id
            """
            conditions = [f"st.status = '{status_target}'"]
            if not is_rejected:
                conditions.append("COALESCE(m_inv.adult, tv_inv.adult, uml.is_adult, 0) = 0")
            params = [active_uid]
            search_fields = (
                "(CAST(st.tmdb_id AS TEXT) LIKE ? ESCAPE '\\' "
                "OR COALESCE(uml.stub_title, m_inv.original_title, tv_inv.original_name, '') LIKE ? ESCAPE '\\')"
            )
        elif scope == "recovery" and kind == "missing_library":
            select = """
                uml.tmdb_id,
                UPPER(uml.media_type) || ' · ' || uml.stub_title ||
                ' [' || COALESCE(st.status, 'pending') ||
                CASE WHEN st.error IS NOT NULL THEN ': ' || st.error ELSE '' END || ']' AS title,
                uml.stub_vote_average AS popularity,
                0 AS adult,
                0 AS video,
                'missing_library' AS change_type,
                uml.updated_at AS comparison_date
            """
            from_clause = """
                user_media_library uml
                LEFT JOIN media_catalog mc
                  ON mc.media_type = uml.media_type AND mc.tmdb_id = uml.tmdb_id
                LEFT JOIN ingestion_state st
                  ON st.media_type = uml.media_type AND st.tmdb_id = uml.tmdb_id
            """
            conditions = [
                "uml.user_id = ?",
                "COALESCE(uml.is_adult, 0) = 0",
                "mc.tmdb_id IS NULL",
            ]
            params = [active_uid]
            search_fields = "(CAST(uml.tmdb_id AS TEXT) LIKE ? ESCAPE '\\' OR uml.stub_title LIKE ? ESCAPE '\\')"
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
            conditions = ["catalog.tmdb_id IS NULL", "COALESCE(inventory.adult, 0) = 0"]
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
            conditions = [
                "catalog.media_type = 'movie'",
                "inventory.tmdb_id IS NULL",
                "catalog.adult = 0",
            ]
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

    def _serve_media_detail(self, media_type: str, raw_id: str) -> None:
        try:
            tmdb_id = int(raw_id)
        except ValueError:
            self._send_json(400, {"error": "Media ID must be an integer"})
            return
        if tmdb_id <= 0:
            self._send_json(400, {"error": "Media ID must be positive"})
            return
        connection = self._connect()
        if connection is None:
            return
        try:
            row = connection.execute(
                "SELECT * FROM media_catalog WHERE media_type = ? AND tmdb_id = ?",
                (media_type, tmdb_id),
            ).fetchone()
            if row is None:
                self._send_json(404, {"error": f"{media_type.title()} not found in the local catalog"})
                return
            result = _serialize_row(row)
            if bool(result.get("adult")) or is_explicit_adult_payload(
                result.get("title"),
                {"overview": result.get("overview")},
                media_type=media_type,
            ):
                self._send_json(404, {"error": f"{media_type.title()} not found in the local catalog"})
                return

            if "raw_payload_json" in result:
                raw_inline = result.pop("raw_payload_json")
                result["raw_payload"] = json.loads(raw_inline) if raw_inline else {}
            else:
                payload_row = connection.execute(
                    """
                    SELECT compression, payload_blob
                    FROM media_raw_payloads
                    WHERE media_type = ? AND tmdb_id = ?
                    """,
                    (media_type, tmdb_id),
                ).fetchone()
                result["raw_payload"] = (
                    decompress_payload(payload_row["compression"], payload_row["payload_blob"])
                    if payload_row
                    else {}
                )

            cluster_row = connection.execute(
                """
                SELECT cluster_id, cluster_label, membership_prob, coord_x, coord_y
                FROM media_clusters
                WHERE media_type = ? AND tmdb_id = ?
                """,
                (media_type, tmdb_id),
            ).fetchone()
            result["cluster"] = _serialize_row(cluster_row) if cluster_row else None

            result["genres"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT g.id, g.name FROM media_genres mg
                    JOIN genres g ON g.id = mg.genre_id
                    WHERE mg.media_type = ? AND mg.tmdb_id = ?
                    ORDER BY g.name
                    """,
                    (media_type, tmdb_id),
                )
            ]
            result["keywords"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT k.id, k.name FROM media_keywords mk
                    JOIN keywords k ON k.id = mk.keyword_id
                    WHERE mk.media_type = ? AND mk.tmdb_id = ?
                    ORDER BY k.name
                    """,
                    (media_type, tmdb_id),
                )
            ]

            credit_rows = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT c.credit_type, c.department, c.job, c.character,
                           c.billing_order, p.id AS person_id, p.name, p.profile_path
                    FROM media_credits c JOIN people p ON p.id = c.person_id
                    WHERE c.media_type = ? AND c.tmdb_id = ?
                    """,
                    (media_type, tmdb_id),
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

            if media_type == "movie":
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
                result["networks"] = []
            else:
                result["release_dates"] = [
                    {
                        "region": item["region"],
                        "certification": item["rating"],
                        "release_date": "",
                    }
                    for item in connection.execute(
                        """
                        SELECT region, rating
                        FROM tv_content_ratings
                        WHERE media_type = 'tv' AND tmdb_id = ?
                        ORDER BY region
                        """,
                        (tmdb_id,),
                    )
                ]
                result["networks"] = [
                    _serialize_row(item)
                    for item in connection.execute(
                        """
                        SELECT tn.id, tn.name, tn.origin_country
                        FROM media_networks mn
                        JOIN tv_networks tn ON tn.id = mn.network_id
                        WHERE mn.media_type = 'tv' AND mn.tmdb_id = ?
                        ORDER BY tn.name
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
                    WHERE mc.media_type = ? AND mc.tmdb_id = ?
                    ORDER BY p.name
                    """,
                    (media_type, tmdb_id),
                )
            ]
            result["recommendations"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT e.target_type AS media_type,
                           e.target_id AS tmdb_id,
                           COALESCE(c.title, e.target_title) AS title,
                           e.edge_kind,
                           e.target_vote_average AS vote_average,
                           CASE WHEN c.tmdb_id IS NOT NULL THEN 1 ELSE 0 END AS in_catalog
                    FROM media_edges e
                    LEFT JOIN media_catalog c
                      ON c.media_type = e.target_type AND c.tmdb_id = e.target_id
                    WHERE e.source_type = ? AND e.source_id = ?
                    ORDER BY CASE WHEN e.edge_kind = 'recommendation' THEN 0 ELSE 1 END,
                             e.rank_order ASC
                    LIMIT 12
                    """,
                    (media_type, tmdb_id),
                )
            ]
            result["watch_providers"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT region, monetization_type, provider_name
                    FROM media_watch_providers
                    WHERE media_type = ? AND tmdb_id = ? AND region IN ('DE', 'US', 'GB', 'IN', 'FR')
                    ORDER BY CASE region WHEN 'DE' THEN 0 WHEN 'US' THEN 1 WHEN 'IN' THEN 2 ELSE 3 END,
                             COALESCE(display_priority, 999), provider_name
                    LIMIT 12
                    """,
                    (media_type, tmdb_id),
                )
            ]
            active_uid = self.server.active_backup_user_id or "local"
            result["user_signals"] = _batch_user_signals_multi(
                connection, [(media_type, tmdb_id)], user_id=active_uid
            ).get(
                (media_type, tmdb_id),
                {
                    "liked": False,
                    "disliked": False,
                    "watched": False,
                    "watchlist": False,
                    "dismissed": False,
                },
            )
        except (sqlite3.Error, json.JSONDecodeError) as error:
            self._send_json(500, {"error": f"Unable to read media details: {error}"})
            return
        finally:
            connection.close()
        self._send_json(200, result)

    def _serve_ingestion(self) -> None:
        state = self.server.ingestion_snapshot()
        active_uid = self.server.active_backup_user_id or "local"
        connection = self._connect()
        if connection is None:
            return
        try:
            current = connection.execute(
                """
                SELECT i.media_type, i.tmdb_id, i.status, i.updated_at,
                       COALESCE(c.title, inventory.original_title, tv_inv.original_name, uml.stub_title) AS title
                FROM ingestion_state i
                LEFT JOIN media_catalog c
                  ON c.media_type = i.media_type AND c.tmdb_id = i.tmdb_id
                LEFT JOIN movie_id_inventory inventory
                  ON i.media_type = 'movie' AND inventory.tmdb_id = i.tmdb_id
                LEFT JOIN tv_id_inventory tv_inv
                  ON i.media_type = 'tv' AND tv_inv.tmdb_id = i.tmdb_id
                LEFT JOIN user_media_library uml
                  ON uml.user_id = ? AND uml.media_type = i.media_type AND uml.tmdb_id = i.tmdb_id
                ORDER BY i.updated_at DESC
                LIMIT 1
                """,
                (active_uid,),
            ).fetchone()
            status_counts = self.server.cached_ingestion_status_counts(
                connection,
                active=state.get("status") in {"running", "stopping"},
            )
            recent_errors = [
                _serialize_row(row)
                for row in connection.execute(
                    """
                    SELECT error_id, tmdb_id, phase, message, occurred_at
                    FROM ingestion_errors
                    WHERE phase != 'rejected'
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