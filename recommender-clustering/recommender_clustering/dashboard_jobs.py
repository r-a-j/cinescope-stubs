"""Background pipeline, ingestion, export-sync, clustering, and healing jobs for DashboardServer."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from .catalog_store import CatalogStore, inspect_catalog_integrity
from .cinescope_import import parse_cinescope_backup
from .clustering import run_catalog_clustering
from .dashboard_queries import ALL_SEVEN_EXPORT_KINDS, _read_row_counts, _readonly_connection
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
from .run_logger import RunContext
from .tmdb_exports import (
    EXPORT_LABELS,
    compare_movie_exports,
    daily_export_path,
    parse_export_date,
    resolve_and_download_latest_pair,
    resolve_and_download_latest_single,
    validate_export_file,
)
from .tmdb_ingest import (
    backfill_missing_raw_payloads,
    hydrate_user_library,
    ingest_export,
    iter_export_records,
    iter_movie_records,
    retry_failed_records,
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


class DashboardJobsMixin:
    """Background worker orchestration mixed into DashboardServer."""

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
                    "includeExisting": include_existing,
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
            token = self._load_access_token()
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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
            token = self._load_access_token()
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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
            token = self._load_access_token()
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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
                token = self._load_access_token()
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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
            token = self._load_access_token()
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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
                    "completedKinds": [],
                    "totalCount": total_count,
                    "itemProgress": 0.0,
                    "itemDetail": "Preparing download…",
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
        row_progress: Callable[[int], None] | None = None,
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
                        row_progress=row_progress,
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
            persist_db=store is None,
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
        completed_kinds: list[str] = []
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
                                "completedKinds": list(completed_kinds),
                                "itemProgress": 0.2,
                                "itemDetail": f"Checking / downloading {label}…",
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
                        with self.ingestion_lock:
                            self.export_refresh.update(
                                {
                                    "itemProgress": 0.65,
                                    "itemDetail": f"Validating {movie_current_path.name}…",
                                }
                            )
                        validated_movies = validate_export_file(
                            movie_current_path, ExportKind.MOVIE.value
                        )
                        preflight[ExportKind.MOVIE.value] = (
                            movie_current,
                            movie_current_path,
                            validated_movies,
                        )
                    else:
                        snap_date, snap_path, validated_count = resolve_and_download_latest_single(
                            self.export_directory, export_kind=kind
                        )
                        preflight[kind] = (snap_date, snap_path, validated_count)
                    completed_kinds.append(kind)
                    with self.ingestion_lock:
                        self.export_refresh.update(
                            {
                                "completedCount": pre_idx + 1,
                                "completedKinds": list(completed_kinds),
                                "itemProgress": 1.0,
                            }
                        )
                run_ctx.info("All 7 exports preflighted successfully; starting atomic database sync…")
                batch_store = CatalogStore(self.database_path)
                batch_store.connection.execute("BEGIN")

            completed_kinds = []
            for idx, kind in enumerate(kinds):
                label = EXPORT_LABELS.get(kind, kind)
                validated_total = preflight[kind][2] if is_all and kind in preflight else 0
                with self.ingestion_lock:
                    self.export_refresh.update(
                        {
                            "phase": "importing",
                            "currentKind": kind,
                            "currentLabel": label,
                            "completedCount": idx,
                            "completedKinds": list(completed_kinds),
                            "itemProgress": 0.05,
                            "itemDetail": (
                                f"Preparing {validated_total:,} {label} rows…"
                                if validated_total
                                else f"Checking {label}…"
                            ),
                        }
                    )

                def _on_export_rows(rows_done: int, _total: int = validated_total) -> None:
                    pct_frac = min(0.95, rows_done / max(1, _total)) if _total else 0.5
                    detail = (
                        f"{rows_done:,} / {_total:,} rows"
                        if _total
                        else f"{rows_done:,} rows"
                    )
                    with self.ingestion_lock:
                        self.export_refresh.update(
                            {
                                "itemProgress": pct_frac,
                                "itemDetail": detail,
                            }
                        )

                if kind == ExportKind.MOVIE.value:
                    comparison = self._sync_movie_export_pair(
                        run_ctx,
                        smart_skip=is_all,
                        store=batch_store,
                        transactional=not is_all,
                        preflight_pair=movie_preflight_pair,
                        row_progress=_on_export_rows,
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
                        with self.ingestion_lock:
                            self.export_refresh.update(
                                {
                                    "itemProgress": 1.0,
                                    "itemDetail": f"Already synced ({existing_rows:,} rows)",
                                }
                            )
                        run_ctx.progress(
                            f"[{idx + 1}/{len(kinds)}] {label} already synced ({snap_path.name}, {existing_rows:,} rows)",
                            metrics={"completedExports": idx + 1, "totalExports": len(kinds)},
                            persist_db=batch_store is None,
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
                                    row_progress=_on_export_rows,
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
                            persist_db=batch_store is None,
                        )
                completed_kinds.append(kind)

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
                    "itemProgress": 1.0 if status == "completed" else 0.0,
                    "itemDetail": None,
                    "comparison": comparison if comparison is not None else self.export_refresh.get("comparison"),
                    "error": error,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
        self.invalidate_caches(include_comparison=True)
        if status == "completed":
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
            pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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
                pass  # Clustering is manual via 'Recompute clusters' to avoid automatic heavy background jobs.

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

    def clean_spam_records(self) -> dict[str, Any]:
        run_ctx = self.run_logger.start_run(
            "diagnostics",
            "Clean TMDB Spam & Junk Catalog Records",
            params={"action": "purge_spam_content"},
        )
        try:
            store = CatalogStore(self.database_path, write_lock=self.db_write_lock)
            try:
                removed = store.purge_spam_content()
            finally:
                store.close()
            self.invalidate_caches()
            run_ctx.finish("completed", metrics={"spamPurged": removed})
            return {"removed": removed, "runId": run_ctx.run_id}
        except Exception as err:
            run_ctx.error("Spam cleanup failed", exc=err)
            run_ctx.finish("failed", error_message=str(err))
            raise
