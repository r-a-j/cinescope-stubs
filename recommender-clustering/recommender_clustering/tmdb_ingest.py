import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog_store import CatalogStore


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXPORT = PROJECT_ROOT / "movie_ids_11_26_2026.json" / "movie_ids_11_26_2026.json"
DEFAULT_ENV_FILE = PROJECT_ROOT.parents[1] / "cinescope" / "cinescope-api" / ".env.local"
APPEND_TO_RESPONSE = "credits,keywords,release_dates,external_ids"
USER_AGENT = "CineScopeRecommenderResearch/0.1"


class TmdbApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"TMDB returned HTTP {status}: {message}")


def ingestion_status_for_http_error(status_code: int) -> str:
    if status_code in {401, 403, 429} or status_code >= 500:
        return "failed"
    if 400 <= status_code < 500:
        return "rejected"
    return "failed"


def load_access_token(env_file: Path | None) -> str:
    token = os.environ.get("TMDB_ACCESS_TOKEN", "").strip()
    if token:
        return token
    if env_file is None:
        raise RuntimeError(
            "TMDB_ACCESS_TOKEN is not set; set it in the environment or pass --env-file."
        )
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise RuntimeError(
            "TMDB_ACCESS_TOKEN is not set and the configured env file could not be read."
        ) from error
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?TMDB_ACCESS_TOKEN\s*=\s*(.*?)\s*$", line)
        if match:
            token = match.group(1).strip()
            if len(token) >= 2 and token[0] == token[-1] and token[0] in {"'", '"'}:
                token = token[1:-1]
            if token:
                return token
    raise RuntimeError("TMDB_ACCESS_TOKEN was not found in the configured env file.")


def iter_movie_records(path: Path) -> Iterator[dict[str, Any]]:
    opener: Callable[..., Any] = gzip.open if path.suffix.lower() == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on export line {line_number}") from error
            tmdb_id = row.get("id") if isinstance(row, dict) else None
            if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
                raise ValueError(f"Invalid TMDB movie ID on export line {line_number}")
            yield {
                "id": tmdb_id,
                "original_title": (
                    row.get("original_title")
                    if isinstance(row.get("original_title"), str)
                    else None
                ),
                "popularity": (
                    row.get("popularity")
                    if isinstance(row.get("popularity"), (int, float))
                    and not isinstance(row.get("popularity"), bool)
                    else None
                ),
                "adult": row.get("adult") if isinstance(row.get("adult"), bool) else None,
                "video": row.get("video") if isinstance(row.get("video"), bool) else None,
            }


def iter_movie_ids(path: Path) -> Iterator[int]:
    for record in iter_movie_records(path):
        yield record["id"]


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())


class TmdbClient:
    def __init__(
        self,
        access_token: str,
        request_interval: float = 0.2,
        timeout_seconds: float = 30,
        max_retries: int = 5,
        opener: Callable[..., Any] = urlopen,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not access_token.strip():
            raise ValueError("TMDB access token cannot be empty")
        if request_interval < 0 or timeout_seconds <= 0 or max_retries < 0:
            raise ValueError("Invalid request pacing or retry configuration")
        self.access_token = access_token
        self.request_interval = request_interval
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.opener = opener
        self.sleep = sleep
        self.clock = clock
        self.last_request_started: float | None = None

    def fetch_movie(self, tmdb_id: int, language: str = "en-US") -> dict[str, Any] | None:
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("tmdb_id must be a positive integer")
        query = urlencode(
            {"language": language, "append_to_response": APPEND_TO_RESPONSE}
        )
        request = Request(
            f"https://api.themoviedb.org/3/movie/{tmdb_id}?{query}",
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )

        for attempt in range(self.max_retries + 1):
            self._wait_for_request_slot()
            try:
                with self.opener(request, timeout=self.timeout_seconds) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError(f"TMDB movie {tmdb_id} response was not a JSON object")
                return payload
            except HTTPError as error:
                if error.code == 404:
                    return None
                if error.code == 429 or 500 <= error.code < 600:
                    if attempt < self.max_retries:
                        delay = (
                            _retry_after_seconds(error.headers.get("Retry-After"))
                            if error.code == 429
                            else None
                        )
                        self.sleep(delay if delay is not None else min(2**attempt, 60))
                        continue
                raise TmdbApiError(error.code, error.reason) from error
            except (URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as error:
                if attempt >= self.max_retries:
                    raise RuntimeError(
                        f"TMDB request for movie {tmdb_id} failed after "
                        f"{self.max_retries + 1} attempts: {error}"
                    ) from error
                self.sleep(min(2**attempt, 60))
        raise RuntimeError("TMDB retry loop exited unexpectedly")

    def _wait_for_request_slot(self) -> None:
        now = self.clock()
        if self.last_request_started is not None:
            wait = self.request_interval - (now - self.last_request_started)
            if wait > 0:
                self.sleep(wait)
        self.last_request_started = self.clock()


def ingest_export(
    export_path: Path,
    database_path: Path,
    access_token: str,
    limit: int | None,
    language: str,
    requests_per_second: float,
) -> tuple[int, int, int]:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    if requests_per_second <= 0 or requests_per_second > 40:
        raise ValueError("requests-per-second must be greater than 0 and no more than 40")

    store = CatalogStore(database_path)
    client = TmdbClient(access_token, request_interval=1 / requests_per_second)
    processed = succeeded = not_found = 0
    try:
        for tmdb_id in iter_movie_ids(export_path):
            if store.get_status(tmdb_id) in {"fetched", "not_found", "rejected"}:
                continue
            if limit is not None and processed >= limit:
                break

            store.mark_status(tmdb_id, "fetching")
            processed += 1
            try:
                payload = client.fetch_movie(tmdb_id, language)
            except TmdbApiError as error:
                status = ingestion_status_for_http_error(error.status)
                store.mark_status(tmdb_id, status, str(error))
                print(f"{tmdb_id}: {status} ({error})", file=sys.stderr)
                if error.status in {401, 403}:
                    raise RuntimeError(
                        "TMDB rejected the credentials or access; verify the token and permissions."
                    ) from error
                continue
            except (RuntimeError, ValueError) as error:
                store.mark_status(tmdb_id, "failed", str(error))
                print(f"{tmdb_id}: failed ({error})", file=sys.stderr)
                continue

            if payload is None:
                store.mark_status(tmdb_id, "not_found")
                not_found += 1
                print(f"{tmdb_id}: not found")
                continue
            if payload.get("id") != tmdb_id:
                error = f"TMDB response ID did not match requested ID {tmdb_id}"
                store.mark_status(tmdb_id, "failed", error)
                print(f"{tmdb_id}: failed ({error})", file=sys.stderr)
                continue
            try:
                store.store_movie(payload)
            except (sqlite3.Error, ValueError, TypeError) as error:
                store.mark_status(tmdb_id, "failed", str(error))
                print(f"{tmdb_id}: failed to store response ({error})", file=sys.stderr)
                continue
            succeeded += 1
            print(f"{tmdb_id}: stored {payload.get('title', '(untitled)')}")
    finally:
        store.close()
    return processed, succeeded, not_found


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch and normalize TMDB movie metadata.")
    parser.add_argument("--export", type=Path, default=DEFAULT_EXPORT)
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "data" / "catalog.sqlite3")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--limit", type=int, help="Maximum new records to request (default: 10).")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process the whole export. Without this flag, the default limit is 10.",
    )
    parser.add_argument("--language", default="en-US")
    parser.add_argument(
        "--requests-per-second",
        type=float,
        default=5,
        help="Conservative client-side pacing; maximum accepted value is 40.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.all and args.limit is not None:
        raise SystemExit("--all and --limit cannot be combined")
    if not args.export.is_file():
        raise SystemExit(f"TMDB movie export not found: {args.export}")
    try:
        token = load_access_token(args.env_file)
        limit = None if args.all else args.limit if args.limit is not None else 10
        processed, succeeded, not_found = ingest_export(
            args.export,
            args.database,
            token,
            limit,
            args.language,
            args.requests_per_second,
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Ingestion stopped: {error}", file=sys.stderr)
        return 1
    print(
        f"Run complete: attempted={processed}, stored={succeeded}, "
        f"not_found={not_found}, database={args.database}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
