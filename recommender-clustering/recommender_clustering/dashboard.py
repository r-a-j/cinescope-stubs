import argparse
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .catalog_store import CatalogStore
from .tmdb_ingest import (
    DEFAULT_ENV_FILE,
    DEFAULT_EXPORT,
    PROJECT_ROOT,
    ingest_export,
    iter_movie_records,
    load_access_token,
)
from .tmdb_exports import (
    compare_movie_exports,
    daily_export_path,
    download_daily_export,
)


WEB_ROOT = PROJECT_ROOT / "web"
MAX_BATCH_SIZE = 100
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
    "ingestion_state",
    "movie_id_inventory",
    "movie_id_snapshot_changes",
)
SORT_COLUMNS = {
    "title": "title",
    "year": "release_date",
    "rating": "vote_average",
    "popularity": "popularity",
    "fetched": "fetched_at",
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
            ROUND(AVG(vote_average), 2) AS average_rating,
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
        "averageRating": row["average_rating"],
        "overviewCoverage": row["movies_with_overview"] or 0,
        "releaseDateCoverage": row["movies_with_release_date"] or 0,
        "genreLinks": connection.execute("SELECT COUNT(*) FROM media_genres").fetchone()[0],
        "keywordLinks": connection.execute("SELECT COUNT(*) FROM media_keywords").fetchone()[0],
        "creditLinks": connection.execute("SELECT COUNT(*) FROM media_credits").fetchone()[0],
        "people": connection.execute("SELECT COUNT(*) FROM people").fetchone()[0],
    }


def _serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        database_path: Path,
        export_path: Path = DEFAULT_EXPORT,
        env_file: Path = DEFAULT_ENV_FILE,
        export_directory: Path = PROJECT_ROOT / "data" / "exports",
    ):
        self.database_path = database_path
        self.export_path = (
            self._saved_export_path(export_path)
            if export_path == DEFAULT_EXPORT
            else export_path
        )
        self.export_directory = export_directory
        self.env_file = env_file
        self.ingestion_lock = threading.Lock()
        self.operation_lock = threading.Lock()
        self.inventory_lock = threading.Lock()
        self.snapshot_lock = threading.Lock()
        self.inventory_fingerprint: tuple[str, int, int] | None = None
        self.ingestion: dict[str, Any] = {
            "status": "idle",
            "target": None,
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
        if self.database_path.is_file():
            store = CatalogStore(self.database_path)
            store.close()
        super().__init__(server_address, DashboardHandler)

    def _saved_export_path(self, fallback: Path) -> Path:
        if not self.database_path.is_file():
            return fallback
        connection = sqlite3.connect(self.database_path)
        try:
            has_state = connection.execute(
                """
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'dashboard_state'
                """
            ).fetchone()
            if has_state:
                row = connection.execute(
                    "SELECT value FROM dashboard_state WHERE key = 'active_export_path'"
                ).fetchone()
                if row and Path(row[0]).is_file():
                    return Path(row[0])
        except sqlite3.Error:
            return fallback
        finally:
            connection.close()
        return fallback

    def _refresh_inventory(self, export_path: Path) -> None:
        if not export_path.is_file():
            raise FileNotFoundError(f"TMDB movie export file is unavailable: {export_path.name}")
        file_stat = export_path.stat()
        fingerprint = (str(export_path.resolve()), file_stat.st_size, file_stat.st_mtime_ns)
        if self.inventory_fingerprint == fingerprint:
            return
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
                total, enriched = connection.execute(
                    """
                    SELECT COUNT(*), COUNT(media_catalog.tmdb_id)
                    FROM movie_id_inventory
                    LEFT JOIN media_catalog
                      ON media_catalog.media_type = 'movie'
                     AND media_catalog.tmdb_id = movie_id_inventory.tmdb_id
                    """
                ).fetchone()
            finally:
                connection.close()
        return {
            "available": True,
            "source": export_path.name,
            "total": total,
            "enriched": enriched,
            "remaining": total - enriched,
            "percent": round(enriched * 100 / total, 2) if total else 0,
        }

    def start_ingestion(self, limit: int) -> bool:
        if not self.export_path.is_file():
            return False
        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] == "running"
                or self.export_refresh_snapshot()["status"] == "running"
            ):
                return False
            export_path = self.export_path
            with self.ingestion_lock:
                self.ingestion = {
                    "status": "running",
                    "target": limit,
                    "startedAt": datetime.now(timezone.utc).isoformat(),
                    "finishedAt": None,
                    "processed": 0,
                    "stored": 0,
                    "notFound": 0,
                    "error": None,
                }
        worker = threading.Thread(
            target=self._run_ingestion,
            args=(limit, export_path),
            name="tmdb-ingestion",
            daemon=True,
        )
        worker.start()
        return True

    def _run_ingestion(self, limit: int, export_path: Path) -> None:
        try:
            token = load_access_token(self.env_file)
            processed, stored, not_found = ingest_export(
                export_path,
                self.database_path,
                token,
                limit,
                "en-US",
                requests_per_second=5,
            )
            status = "completed"
            error = None
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exception:
            processed = stored = not_found = 0
            status = "failed"
            error = str(exception)
        with self.ingestion_lock:
            self.ingestion.update(
                {
                    "status": status,
                    "processed": processed,
                    "stored": stored,
                    "notFound": not_found,
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )

    def start_export_refresh(self) -> bool:
        with self.operation_lock:
            if (
                self.ingestion_snapshot()["status"] == "running"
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
            today = datetime.now(timezone.utc).date()
            yesterday = today - timedelta(days=1)
            current_path = daily_export_path(self.export_directory, today)
            previous_path = daily_export_path(self.export_directory, yesterday)
            if not previous_path.is_file():
                download_daily_export(yesterday, previous_path)
            if not current_path.is_file():
                download_daily_export(today, current_path)
            with self.snapshot_lock:
                comparison, added_records, removed_records = compare_movie_exports(
                    current_path, previous_path
                )
                comparison.update(
                    {
                        "currentDate": today.isoformat(),
                        "previousDate": yesterday.isoformat(),
                    }
                )
                with self.inventory_lock:
                    file_stat = current_path.stat()
                    store = CatalogStore(self.database_path)
                    try:
                        store.replace_daily_movie_id_inventory(
                            iter_movie_records(current_path),
                            current_path,
                            today.isoformat(),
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
            with self.inventory_lock:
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
        if request_path != "/api/ingestion/start":
            self._send_json(404, {"error": "Not found"})
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Expected application/json"})
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length < 1 or content_length > 1024:
            self._send_json(400, {"error": "Invalid request size"})
            return
        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON body"})
            return
        limit = payload.get("limit") if isinstance(payload, dict) else None
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_BATCH_SIZE:
            self._send_json(
                400,
                {"error": f"limit must be an integer from 1 to {MAX_BATCH_SIZE}"},
            )
            return
        if not self.server.export_path.is_file():
            self._send_json(503, {"error": "TMDB movie export file is unavailable"})
            return
        if self.server.start_ingestion(limit):
            self._send_json(202, {"status": "running", "target": limit})
        else:
            self._send_json(409, {"error": "An ingestion batch is already running"})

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
        except ValueError:
            self._send_json(400, {"error": "Invalid page, pageSize, or genre filter"})
            return
        if sort not in SORT_COLUMNS or direction not in {"asc", "desc"}:
            self._send_json(400, {"error": "Invalid sort selection"})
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
        where = " AND ".join(conditions)
        sort_column = SORT_COLUMNS[sort]
        order_by = "DESC" if direction == "desc" else "ASC"
        offset = (page - 1) * page_size

        connection = self._connect()
        if connection is None:
            return
        try:
            total = connection.execute(
                f"SELECT COUNT(*) FROM media_catalog m WHERE {where}", params
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT
                    m.tmdb_id, m.title, m.original_title, m.release_date,
                    m.original_language, m.popularity, m.vote_average, m.vote_count,
                    m.tmdb_active, m.inactive_since, m.fetched_at,
                    (SELECT GROUP_CONCAT(g.name, ', ')
                     FROM media_genres mg JOIN genres g ON g.id = mg.genre_id
                     WHERE mg.media_type = m.media_type AND mg.tmdb_id = m.tmdb_id) AS genres,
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
                "results": [_serialize_row(row) for row in rows],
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
            results = [
                {"name": name, "rows": connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]}
                for name in TABLES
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
                NULL AS video, 'missing_from_snapshot' AS change_type,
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
                ORDER BY 1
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
            result["raw_payload"] = json.loads(result.pop("raw_payload_json"))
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
            result["credits"] = [
                _serialize_row(item)
                for item in connection.execute(
                    """
                    SELECT c.credit_type, c.department, c.job, c.character,
                           c.billing_order, p.id AS person_id, p.name, p.profile_path
                    FROM media_credits c JOIN people p ON p.id = c.person_id
                    WHERE c.media_type = 'movie' AND c.tmdb_id = ?
                    ORDER BY c.credit_type, c.billing_order, p.name
                    """,
                    (tmdb_id,),
                )
            ]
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
                SELECT tmdb_id, status, updated_at
                FROM ingestion_state
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ).fetchone()
            status_counts = {
                row["status"]: row["count"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS count FROM ingestion_state GROUP BY status"
                )
            }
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
            "style-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
        )

    def log_message(self, format_string: str, *args: Any) -> None:
        print(f"[dashboard] {self.address_string()} - {format_string % args}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Open the local recommender research dashboard.")
    parser.add_argument(
        "--database",
        type=Path,
        default=PROJECT_ROOT / "data" / "pilot.sqlite3",
        help="SQLite catalog to inspect (default: data/pilot.sqlite3).",
    )
    parser.add_argument("--export", type=Path, default=DEFAULT_EXPORT)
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
