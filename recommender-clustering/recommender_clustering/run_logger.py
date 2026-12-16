"""Persistent run logger for Recommender Lab pipelines, exports, backups, and clustering.

Every tracked operation creates:
1. A dedicated human-readable timestamped `.log` file under `<db_dir>/logs/`
   (e.g. `data/logs/20261128_132000_export_sync_a1b2c3d4.log`) with live-flushed
   step-by-step progress lines and full error tracebacks.
2. An append-only JSONL audit record in `<db_dir>/logs/runs_history.jsonl`.
3. A structured row in SQLite's `pipeline_runs` table for fast UI filtering & inspection.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


RUN_TYPES = (
    "export_sync",
    "tmdb_enrichment",
    "library_hydration",
    "retry_failed",
    "cinescope_import",
    "clustering",
    "diagnostics",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RunContext:
    """Thread-safe active run handle that writes both to disk `.log` and SQLite `pipeline_runs`."""

    def __init__(
        self,
        logger: "RunLogger",
        *,
        run_id: str,
        run_type: str,
        title: str,
        started_at: datetime,
        params: dict[str, Any],
        log_path: Path,
    ) -> None:
        self._logger = logger
        self.run_id = run_id
        self.run_type = run_type
        self.title = title
        self.started_at = started_at
        self.params = params
        self.log_path = log_path
        self._lock = threading.Lock()
        self._finished = False
        self._metrics: dict[str, Any] = {}

    def _write_line(self, level: str, message: str) -> None:
        ts = _utc_now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "Z"
        line = f"[{ts}] [{level:<8}] {message}\n"
        with self._lock:
            try:
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
            except OSError:
                pass

    def info(self, message: str) -> None:
        self._write_line("INFO", message)

    def progress(
        self,
        message: str,
        metrics: dict[str, Any] | None = None,
        *,
        persist_db: bool = True,
    ) -> None:
        self._write_line("PROGRESS", message)
        if metrics:
            with self._lock:
                self._metrics.update(metrics)
                merged = dict(self._metrics)
            if persist_db:
                self._logger._update_run_metrics(self.run_id, merged)

    def warn(self, message: str) -> None:
        self._write_line("WARN", message)

    def error(self, message: str, exc: BaseException | None = None) -> None:
        detail = message
        if exc is not None:
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            detail = f"{message}\n{tb}"
        self._write_line("ERROR", detail)

    def finish(
        self,
        status: str = "completed",
        *,
        metrics: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._finished:
                return dict(self._metrics)
            self._finished = True
            if metrics:
                self._metrics.update(metrics)
            final_metrics = dict(self._metrics)

        if status not in {"completed", "stopped", "warning", "failed"}:
            status = "completed"

        finished_at = _utc_now()
        duration_ms = max(0, int((finished_at - self.started_at).total_seconds() * 1000))
        if error_message:
            self._write_line("ERROR", f"Run finished with status={status.upper()}: {error_message}")
        else:
            self._write_line(
                "INFO",
                f"Run finished with status={status.upper()} in {duration_ms}ms · metrics={json.dumps(final_metrics, ensure_ascii=False)}",
            )

        footer = (
            f"{'-' * 76}\n"
            f"FINAL STATUS : {status.upper()}\n"
            f"FINISHED AT  : {finished_at.isoformat()}\n"
            f"DURATION     : {duration_ms} ms\n"
            f"SUMMARY      : {json.dumps(final_metrics, ensure_ascii=False)}\n"
            + (f"ERROR        : {error_message}\n" if error_message else "")
            + f"{'=' * 76}\n"
        )
        try:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(footer)
                fh.flush()
        except OSError:
            pass

        self._logger._finalize_run(
            run_id=self.run_id,
            run_type=self.run_type,
            title=self.title,
            status=status,
            started_at=self.started_at.isoformat(),
            finished_at=finished_at.isoformat(),
            duration_ms=duration_ms,
            params=self.params,
            metrics=final_metrics,
            error_message=error_message,
            log_file=self.log_path.name,
        )
        return final_metrics


class RunLogger:
    """Manages persistent per-run log files on disk and the SQLite `pipeline_runs` index."""

    def __init__(
        self,
        database_path: Path,
        *,
        logs_directory: Path | None = None,
        db_write_lock: threading.Lock | None = None,
    ) -> None:
        self.database_path = database_path
        self.logs_directory = logs_directory or (database_path.parent / "logs")
        self.logs_directory.mkdir(parents=True, exist_ok=True)
        self._db_lock = db_write_lock or threading.Lock()
        self._jsonl_lock = threading.Lock()
        self.ensure_table_and_recover()

    def _open_rw(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database_path, timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def ensure_table_and_recover(self) -> None:
        if not self.database_path.parent.exists():
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db_lock:
            conn = self._open_rw()
            try:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS pipeline_runs (
                            run_id TEXT PRIMARY KEY,
                            run_type TEXT NOT NULL,
                            title TEXT NOT NULL,
                            status TEXT NOT NULL CHECK (
                                status IN ('running', 'completed', 'stopped', 'warning', 'failed')
                            ),
                            started_at TEXT NOT NULL,
                            finished_at TEXT,
                            duration_ms INTEGER,
                            params_json TEXT NOT NULL DEFAULT '{}',
                            metrics_json TEXT NOT NULL DEFAULT '{}',
                            error_message TEXT,
                            log_file TEXT NOT NULL
                        );
                        CREATE INDEX IF NOT EXISTS pipeline_runs_started_idx
                            ON pipeline_runs (started_at DESC);
                        CREATE INDEX IF NOT EXISTS pipeline_runs_type_status_idx
                            ON pipeline_runs (run_type, status, started_at DESC);
                        """
                    )
                    now_iso = _utc_now().isoformat()
                    conn.execute(
                        """
                        UPDATE pipeline_runs
                        SET status = 'stopped',
                            finished_at = COALESCE(finished_at, ?),
                            error_message = COALESCE(error_message, 'Interrupted by server restart')
                        WHERE status = 'running'
                        """,
                        (now_iso,),
                    )
            finally:
                conn.close()

    def start_run(
        self,
        run_type: str,
        title: str,
        params: dict[str, Any] | None = None,
    ) -> RunContext:
        self.logs_directory.mkdir(parents=True, exist_ok=True)
        started = _utc_now()
        short_id = uuid4().hex[:10]
        safe_type = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in run_type)[:32]
        stamp = started.strftime("%Y%m%d_%H%M%S")
        log_filename = f"{stamp}_{safe_type}_{short_id}.log"
        log_path = self.logs_directory / log_filename
        clean_params = params or {}

        header = (
            f"{'=' * 76}\n"
            f"CINESCOPE RECOMMENDER LAB · PIPELINE RUN LOG\n"
            f"{'=' * 76}\n"
            f"RUN ID       : {short_id}\n"
            f"RUN TYPE     : {run_type}\n"
            f"TITLE        : {title}\n"
            f"STARTED AT   : {started.isoformat()}\n"
            f"LOG FILE     : {log_path}\n"
            f"PARAMETERS   : {json.dumps(clean_params, ensure_ascii=False)}\n"
            f"{'-' * 76}\n"
        )
        try:
            log_path.write_text(header, encoding="utf-8")
        except OSError:
            pass

        self._append_jsonl(
            {
                "event": "started",
                "runId": short_id,
                "runType": run_type,
                "title": title,
                "startedAt": started.isoformat(),
                "params": clean_params,
                "logFile": log_filename,
            }
        )

        with self._db_lock:
            conn = self._open_rw()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO pipeline_runs (
                            run_id, run_type, title, status, started_at,
                            params_json, metrics_json, log_file
                        ) VALUES (?, ?, ?, 'running', ?, ?, '{}', ?)
                        """,
                        (
                            short_id,
                            run_type,
                            title,
                            started.isoformat(),
                            json.dumps(clean_params, ensure_ascii=False, separators=(",", ":")),
                            log_filename,
                        ),
                    )
            except sqlite3.Error:
                pass
            finally:
                conn.close()

        ctx = RunContext(
            self,
            run_id=short_id,
            run_type=run_type,
            title=title,
            started_at=started,
            params=clean_params,
            log_path=log_path,
        )
        ctx.info(f"Started {title}")
        return ctx

    def _update_run_metrics(self, run_id: str, metrics: dict[str, Any]) -> None:
        with self._db_lock:
            conn = self._open_rw()
            try:
                with conn:
                    conn.execute(
                        "UPDATE pipeline_runs SET metrics_json = ? WHERE run_id = ?",
                        (json.dumps(metrics, ensure_ascii=False, separators=(",", ":")), run_id),
                    )
            except sqlite3.Error:
                pass
            finally:
                conn.close()

    def _finalize_run(
        self,
        *,
        run_id: str,
        run_type: str,
        title: str,
        status: str,
        started_at: str,
        finished_at: str,
        duration_ms: int,
        params: dict[str, Any],
        metrics: dict[str, Any],
        error_message: str | None,
        log_file: str,
    ) -> None:
        self._append_jsonl(
            {
                "event": "finished",
                "runId": run_id,
                "runType": run_type,
                "title": title,
                "status": status,
                "startedAt": started_at,
                "finishedAt": finished_at,
                "durationMs": duration_ms,
                "params": params,
                "metrics": metrics,
                "errorMessage": error_message,
                "logFile": log_file,
            }
        )
        with self._db_lock:
            conn = self._open_rw()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE pipeline_runs
                        SET status = ?,
                            finished_at = ?,
                            duration_ms = ?,
                            metrics_json = ?,
                            error_message = ?
                        WHERE run_id = ?
                        """,
                        (
                            status,
                            finished_at,
                            duration_ms,
                            json.dumps(metrics, ensure_ascii=False, separators=(",", ":")),
                            error_message,
                            run_id,
                        ),
                    )
            except sqlite3.Error:
                pass
            finally:
                conn.close()

    def _append_jsonl(self, record: dict[str, Any]) -> None:
        history_path = self.logs_directory / "runs_history.jsonl"
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._jsonl_lock:
            try:
                with history_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
            except OSError:
                pass

    def list_runs(
        self,
        connection: sqlite3.Connection,
        *,
        run_type: str | None = None,
        status_filter: str | None = None,
        limit: int = 40,
    ) -> dict[str, Any]:
        has_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_runs'"
        ).fetchone()
        if not has_table:
            return {
                "logsDir": str(self.logs_directory.name),
                "counts": {"total": 0, "running": 0, "completed": 0, "failed": 0},
                "runs": [],
            }

        counts_row = connection.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status IN ('failed', 'warning') THEN 1 ELSE 0 END) AS failed
            FROM pipeline_runs
            """
        ).fetchone()

        conditions = ["1=1"]
        params: list[Any] = []
        if run_type and run_type != "all":
            conditions.append("run_type = ?")
            params.append(run_type)
        if status_filter == "errors":
            conditions.append("status IN ('failed', 'warning')")
        elif status_filter and status_filter != "all":
            conditions.append("status = ?")
            params.append(status_filter)

        params.append(min(100, max(1, int(limit))))
        rows = connection.execute(
            f"""
            SELECT run_id, run_type, title, status, started_at, finished_at,
                   duration_ms, params_json, metrics_json, error_message, log_file
            FROM pipeline_runs
            WHERE {' AND '.join(conditions)}
            ORDER BY started_at DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

        runs = []
        for r in rows:
            try:
                p_obj = json.loads(r[7]) if r[7] else {}
            except json.JSONDecodeError:
                p_obj = {}
            try:
                m_obj = json.loads(r[8]) if r[8] else {}
            except json.JSONDecodeError:
                m_obj = {}
            runs.append(
                {
                    "runId": r[0],
                    "runType": r[1],
                    "title": r[2],
                    "status": r[3],
                    "startedAt": r[4],
                    "finishedAt": r[5],
                    "durationMs": r[6],
                    "params": p_obj,
                    "metrics": m_obj,
                    "errorMessage": r[9],
                    "logFile": r[10],
                }
            )

        return {
            "logsDir": f"{self.database_path.parent.name}/{self.logs_directory.name}",
            "counts": {
                "total": counts_row[0] or 0,
                "running": counts_row[1] or 0,
                "completed": counts_row[2] or 0,
                "failed": counts_row[3] or 0,
            },
            "runs": runs,
        }

    def get_run_detail(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        *,
        max_bytes: int = 160_000,
    ) -> dict[str, Any] | None:
        has_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_runs'"
        ).fetchone()
        if not has_table:
            return None
        row = connection.execute(
            """
            SELECT run_id, run_type, title, status, started_at, finished_at,
                   duration_ms, params_json, metrics_json, error_message, log_file
            FROM pipeline_runs
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            return None

        log_name = Path(str(row[10])).name
        log_path = self.logs_directory / log_name
        log_text = ""
        truncated = False
        if log_path.is_file():
            try:
                raw_bytes = log_path.read_bytes()
                if len(raw_bytes) > max_bytes:
                    truncated = True
                    raw_bytes = raw_bytes[-max_bytes:]
                log_text = raw_bytes.decode("utf-8", errors="replace")
            except OSError as err:
                log_text = f"Unable to read log file {log_name}: {err}"
        else:
            log_text = f"Log file not found on disk: {log_name}"

        try:
            params_obj = json.loads(row[7]) if row[7] else {}
        except json.JSONDecodeError:
            params_obj = {}
        try:
            metrics_obj = json.loads(row[8]) if row[8] else {}
        except json.JSONDecodeError:
            metrics_obj = {}

        return {
            "runId": row[0],
            "runType": row[1],
            "title": row[2],
            "status": row[3],
            "startedAt": row[4],
            "finishedAt": row[5],
            "durationMs": row[6],
            "params": params_obj,
            "metrics": metrics_obj,
            "errorMessage": row[9],
            "logFile": log_name,
            "logPath": f"{self.database_path.parent.name}/{self.logs_directory.name}/{log_name}",
            "truncated": truncated,
            "logContent": log_text,
        }
