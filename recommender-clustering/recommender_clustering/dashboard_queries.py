"""Read-only SQLite query helpers and GET endpoint handlers for the Dashboard."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
from urllib.parse import urlsplit

from .catalog_store import (
    CatalogStore,
    decompress_payload,
    inspect_catalog_integrity,
    summarize_signal_stream,
)
from .cinescope_import import is_explicit_adult_payload
from .clustering import get_cluster_map_snapshot
from .models import ExportKind
from .recommender import (
    build_user_taste_profile,
    recommend_by_vibe_or_cluster,
    recommend_for_user,
    recommend_similar_items,
)
from .tmdb_exports import (
    EXPORT_LABELS,
    EXPORT_PREFIXES,
    discover_export_for_kind,
    parse_export_date,
)
from .tmdb_ingest import PROJECT_ROOT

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


class DashboardReadHandlersMixin:
    """GET /api/* read handlers mixed into DashboardHandler."""

    def _serve_diagnostics(self, query: dict[str, list[str]]) -> None:
        default_uid = self.server.active_backup_user_id or "__none__"
        user_id = query.get("userId", [default_uid])[0].strip() or default_uid
        deep_check = query.get("deep", ["0"])[0].strip().lower() in {"1", "true"}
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
                deep_check=deep_check,
            )
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to inspect diagnostics: {error}"})
            return
        finally:
            connection.close()
        diagnostics["healStatus"] = self.server.heal_status_snapshot()
        self._send_json(200, diagnostics)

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

    def _serve_mining_overview(self, query: dict[str, list[str]] | None = None) -> None:
        force = bool(query and query.get("force", ["0"])[0] in {"1", "true"})
        now = time.monotonic()
        with self.server._cache_lock:
            cached = self.server._mining_overview_cache
            if not force and cached is not None and (now - self.server._mining_overview_ts) < 60.0:
                self._send_json(200, cached)
                return
        store = CatalogStore(self.server.database_path, write_lock=self.server.db_write_lock)
        try:
            overview = store.get_mining_overview()
        except sqlite3.Error as error:
            self._send_json(500, {"error": f"Unable to read mining overview: {error}"})
            return
        finally:
            store.close()
        with self.server._cache_lock:
            self.server._mining_overview_cache = overview
            self.server._mining_overview_ts = time.monotonic()
        self._send_json(200, overview)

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
        cache_key = media_type if media_type in {"movie", "tv"} else "all"
        with self.server._cache_lock:
            cached = self.server._genres_cache.get(cache_key)
        if cached is not None:
            self._send_json(200, {"results": cached})
            return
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
        serialized = [_serialize_row(row) for row in rows]
        with self.server._cache_lock:
            self.server._genres_cache[cache_key] = serialized
        self._send_json(200, {"results": serialized})

    def _serve_tables(self) -> None:
        now = time.monotonic()
        with self.server._cache_lock:
            if self.server._tables_cache is not None and (now - self.server._tables_cache_ts) < 60.0:
                self._send_json(200, {"results": self.server._tables_cache})
                return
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
        with self.server._cache_lock:
            self.server._tables_cache = results
            self.server._tables_cache_ts = time.monotonic()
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
