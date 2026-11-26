import os
import shutil
import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

from .tmdb_ingest import USER_AGENT, iter_movie_ids, iter_movie_records


EXPORT_URL = "https://files.tmdb.org/p/exports/movie_ids_{date}.json.gz"


def daily_export_path(directory: Path, export_date: date) -> Path:
    return directory / f"movie_ids_{export_date:%m_%d_%Y}.json.gz"


def validate_movie_export(path: Path) -> int:
    count = sum(1 for _ in iter_movie_ids(path))
    if count == 0:
        raise ValueError(f"TMDB movie export is empty: {path.name}")
    return count


def download_daily_export(
    export_date: date,
    destination: Path,
    opener: Callable[..., Any] = urlopen,
) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    url = EXPORT_URL.format(date=export_date.strftime("%m_%d_%Y"))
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
