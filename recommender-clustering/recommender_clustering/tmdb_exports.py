import os
import shutil
import sqlite3
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .models import ExportKind
from .tmdb_ingest import USER_AGENT, iter_movie_ids, iter_movie_records


EXPORT_PREFIXES: dict[str, str] = {
    ExportKind.MOVIE.value: "movie_ids",
    ExportKind.TV_SERIES.value: "tv_series_ids",
    ExportKind.PERSON.value: "person_ids",
    ExportKind.COLLECTION.value: "collection_ids",
    ExportKind.TV_NETWORK.value: "tv_network_ids",
    ExportKind.KEYWORD.value: "keyword_ids",
    ExportKind.PRODUCTION_COMPANY.value: "production_company_ids",
}

EXPORT_URL = "https://files.tmdb.org/p/exports/{prefix}_{date}.json.gz"


def daily_export_path(
    directory: Path, export_date: date, export_kind: str = ExportKind.MOVIE.value
) -> Path:
    prefix = EXPORT_PREFIXES.get(export_kind)
    if not prefix:
        raise ValueError(f"Unsupported TMDB export kind: {export_kind}")
    return directory / f"{prefix}_{export_date:%m_%d_%Y}.json.gz"


def validate_movie_export(path: Path) -> int:
    count = sum(1 for _ in iter_movie_ids(path))
    if count == 0:
        raise ValueError(f"TMDB movie export is empty: {path.name}")
    return count


def download_daily_export(
    export_date: date,
    destination: Path,
    opener: Callable[..., Any] = urlopen,
    export_kind: str = ExportKind.MOVIE.value,
) -> int:
    prefix = EXPORT_PREFIXES.get(export_kind)
    if not prefix:
        raise ValueError(f"Unsupported TMDB export kind: {export_kind}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    url = EXPORT_URL.format(prefix=prefix, date=export_date.strftime("%m_%d_%Y"))
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/gzip"})
    temporary_path: Path | None = None
    try:
        with opener(request, timeout=120) as response:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=f"{destination.name}.",
                suffix=".part.gz",
                delete=False,
            ) as output:
                temporary_path = Path(output.name)
                shutil.copyfileobj(response, output, length=1024 * 1024)
        count = validate_movie_export(temporary_path)
        os.replace(temporary_path, destination)
        return count
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def resolve_and_download_latest_pair(
    directory: Path,
    reference_date: date | None = None,
    opener: Callable[..., Any] = urlopen,
    max_lookback_days: int = 3,
    export_kind: str = ExportKind.MOVIE.value,
) -> tuple[date, Path, date, Path]:
    """Download the latest available daily export and its predecessor.

    TMDB publishes daily export files around 07:00-08:00 UTC. Between 00:00 UTC and
    publication time, today's export returns HTTP 403/404; this helper gracefully steps
    back to the most recent published snapshot pair instead of failing.
    """
    anchor = reference_date or datetime.now(timezone.utc).date()
    last_error: Exception | None = None

    for offset in range(max(1, max_lookback_days + 1)):
        current_date = anchor - timedelta(days=offset)
        previous_date = current_date - timedelta(days=1)
        current_path = daily_export_path(directory, current_date, export_kind)
        previous_path = daily_export_path(directory, previous_date, export_kind)

        try:
            if not current_path.is_file():
                download_daily_export(current_date, current_path, opener, export_kind)
            if not previous_path.is_file():
                download_daily_export(previous_date, previous_path, opener, export_kind)
            return current_date, current_path, previous_date, previous_path
        except HTTPError as error:
            last_error = error
            if error.code in {403, 404} and offset < max_lookback_days:
                continue
            raise

    if last_error is not None:
        raise last_error
    raise RuntimeError("Unable to resolve a published TMDB daily export pair")


def discover_default_export(project_root: Path, database_path: Path | None = None) -> Path:
    """Resolve the active or newest local TMDB movie export without hardcoded dates."""
    if database_path is not None and database_path.is_file():
        conn = sqlite3.connect(database_path)
        try:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dashboard_state'"
            ).fetchone()
            if has_table:
                row = conn.execute(
                    "SELECT value FROM dashboard_state WHERE key = 'active_export_path'"
                ).fetchone()
                if row and Path(row[0]).is_file():
                    return Path(row[0])
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    exports_dir = project_root / "data" / "exports"
    candidates: list[tuple[date, Path]] = []
    for search_dir in (exports_dir, project_root):
        if not search_dir.is_dir():
            continue
        for candidate in search_dir.glob("movie_ids_*.json.gz"):
            parsed = _parse_movie_export_date(candidate.name)
            if parsed is not None and candidate.is_file():
                candidates.append((parsed, candidate))
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    for unpacked_dir in sorted(project_root.glob("movie_ids_*.json"), reverse=True):
        if unpacked_dir.is_dir():
            inner = unpacked_dir / unpacked_dir.name
            if inner.is_file():
                return inner
        elif unpacked_dir.is_file():
            return unpacked_dir

    return project_root / "data" / "exports" / f"movie_ids_{datetime.now(timezone.utc).date():%m_%d_%Y}.json.gz"


def _parse_movie_export_date(filename: str) -> date | None:
    try:
        return datetime.strptime(filename, "movie_ids_%m_%d_%Y.json.gz").date()
    except ValueError:
        return None


def compare_movie_exports(
    current_path: Path, previous_path: Path
) -> tuple[dict[str, int], list[dict[str, Any]], list[dict[str, Any]]]:
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(
            """
            CREATE TABLE current_ids (tmdb_id INTEGER PRIMARY KEY) WITHOUT ROWID;
            CREATE TABLE previous_ids (tmdb_id INTEGER PRIMARY KEY) WITHOUT ROWID;
            """
        )
        _load_ids(connection, "current_ids", current_path)
        _load_ids(connection, "previous_ids", previous_path)
        current_count = connection.execute("SELECT COUNT(*) FROM current_ids").fetchone()[0]
        previous_count = connection.execute("SELECT COUNT(*) FROM previous_ids").fetchone()[0]
        if current_count == 0 or previous_count == 0:
            raise ValueError("TMDB movie ID snapshots must not be empty")
        added_ids = [
            row[0]
            for row in connection.execute(
                """
                SELECT current.tmdb_id FROM current_ids current
                WHERE NOT EXISTS (
                    SELECT 1 FROM previous_ids previous WHERE previous.tmdb_id = current.tmdb_id
                )
                ORDER BY current.tmdb_id
                """
            )
        ]
        removed_ids = [
            row[0]
            for row in connection.execute(
                """
                SELECT previous.tmdb_id FROM previous_ids previous
                WHERE NOT EXISTS (
                    SELECT 1 FROM current_ids current WHERE current.tmdb_id = previous.tmdb_id
                )
                ORDER BY previous.tmdb_id
                """
            )
        ]
        comparison = {
            "currentCount": current_count,
            "previousCount": previous_count,
            "added": len(added_ids),
            "removed": len(removed_ids),
        }
    finally:
        connection.close()

    return (
        comparison,
        _records_for_ids(current_path, added_ids),
        _records_for_ids(previous_path, removed_ids),
    )


def _load_ids(connection: sqlite3.Connection, table: str, path: Path) -> None:
    insert = f"INSERT OR IGNORE INTO {table} (tmdb_id) VALUES (?)"
    batch: list[tuple[int]] = []
    with connection:
        for tmdb_id in iter_movie_ids(path):
            batch.append((tmdb_id,))
            if len(batch) == 10_000:
                connection.executemany(insert, batch)
                batch.clear()
        if batch:
            connection.executemany(insert, batch)


def _records_for_ids(path: Path, ids: list[int]) -> list[dict[str, Any]]:
    remaining = set(ids)
    records: list[dict[str, Any]] = []
    if not remaining:
        return records
    for record in iter_movie_records(path):
        tmdb_id = record["id"]
        if tmdb_id in remaining:
            records.append(record)
            remaining.remove(tmdb_id)
            if not remaining:
                break
    if remaining:
        raise ValueError(f"Unable to recover changed IDs from TMDB export: {path.name}")
    return records
