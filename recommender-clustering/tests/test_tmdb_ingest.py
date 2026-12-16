import gzip
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from typing import Callable
from unittest.mock import patch
from urllib.error import HTTPError

from recommender_clustering.catalog_store import (
    CatalogStore,
    inspect_catalog_integrity,
)
from recommender_clustering.tmdb_exports import (
    compare_movie_exports,
    download_daily_export,
    resolve_and_download_latest_pair,
)
from recommender_clustering.tmdb_ingest import (
    IngestionStopped,
    TmdbApiError,
    TmdbClient,
    backfill_missing_raw_payloads,
    ingest_export,
    ingestion_status_for_http_error,
    is_non_retryable_payload_error,
    iter_movie_ids,
    iter_movie_records,
    hydrate_user_library,
    retry_failed_records,
)


def movie_payload() -> dict[str, object]:
    return {
        "id": 101,
        "title": "Synthetic Film",
        "original_title": "Synthetic Film",
        "overview": "A test-only synopsis.",
        "release_date": "2020-05-04",
        "runtime": 100,
        "original_language": "en",
        "origin_country": ["US"],
        "popularity": 3.2,
        "vote_average": 7.4,
        "vote_count": 25,
        "budget": 5_000_000,
        "revenue": 18_000_000,
        "adult": False,
        "video": False,
        "status": "Released",
        "tagline": "Test tagline",
        "homepage": "https://example.test/film",
        "poster_path": "/poster.jpg",
        "backdrop_path": "/backdrop.jpg",
        "imdb_id": "tt0000001",
        "genres": [{"id": 18, "name": "Drama"}],
        "keywords": {"keywords": [{"id": 501, "name": "friendship"}]},
        "credits": {
            "cast": [
                {
                    "id": 701,
                    "name": "Test Actor",
                    "credit_id": "cast-credit-1",
                    "character": "Alex",
                    "order": 0,
                    "popularity": 12.5,
                    "known_for_department": "Acting",
                }
            ],
            "crew": [
                {
                    "id": 702,
                    "name": "Test Director",
                    "credit_id": "crew-credit-1",
                    "department": "Directing",
                    "job": "Director",
                    "popularity": 9.1,
                }
            ],
        },
        "belongs_to_collection": {
            "id": 801,
            "name": "Test Collection",
            "poster_path": "/collection.jpg",
        },
        "production_companies": [
            {"id": 901, "name": "Test Studio", "origin_country": "US"}
        ],
        "production_countries": [{"iso_3166_1": "US", "name": "United States"}],
        "spoken_languages": [
            {"iso_639_1": "en", "english_name": "English", "name": "English"}
        ],
        "release_dates": {
            "results": [
                {
                    "iso_3166_1": "US",
                    "release_dates": [
                        {
                            "certification": "PG",
                            "release_date": "2020-05-04T00:00:00.000Z",
                            "type": 3,
                            "note": "",
                        }
                    ],
                }
            ]
        },
        "external_ids": {"imdb_id": "tt0000001", "wikidata_id": "Q12345"},
        "recommendations": {
            "results": [
                {"id": 205, "title": "Neighbor Film", "popularity": 8.2, "vote_average": 7.9}
            ]
        },
        "watch/providers": {
            "results": {
                "US": {
                    "flatrate": [
                        {"provider_id": 8, "provider_name": "Netflix", "display_priority": 1}
                    ]
                }
            }
        },
        "videos": {
            "results": [
                {
                    "id": "vid-1",
                    "site": "YouTube",
                    "key": "abc123xyz",
                    "name": "Official Trailer",
                    "type": "Trailer",
                    "official": True,
                }
            ]
        },
        "reviews": {
            "results": [
                {
                    "id": "rev-1",
                    "author": "Critic",
                    "author_details": {"rating": 8.0},
                    "content": "Thoughtful pacing and strong direction.",
                }
            ]
        },
        "alternative_titles": {
            "titles": [{"iso_3166_1": "FR", "title": "Film Synthétique", "type": ""}]
        },
    }


class CatalogStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        self.store = CatalogStore(self.database_path)
        self.addCleanup(self.store.close)

    def test_normalizes_movie_metadata_compressed_payload_and_appended_signals(self) -> None:
        self.store.store_movie(movie_payload())
        connection = self.store.connection

        self.assertEqual(
            connection.execute(
                """
                SELECT title, release_date, imdb_id, wikidata_id, budget, revenue, video, ds_eligible
                FROM media_catalog WHERE tmdb_id = 101
                """
            ).fetchone(),
            ("Synthetic Film", "2020-05-04", "tt0000001", "Q12345", 5_000_000, 18_000_000, 0, 1),
        )
        self.assertEqual(
            connection.execute(
                """
                SELECT p.name, c.character, c.job, p.popularity
                FROM media_credits c JOIN people p ON p.id = c.person_id
                ORDER BY c.credit_type
                """
            ).fetchall(),
            [("Test Actor", "Alex", None, 12.5), ("Test Director", None, "Director", 9.1)],
        )
        self.assertEqual(
            connection.execute(
                "SELECT target_id, target_title FROM media_edges WHERE source_id = 101"
            ).fetchone(),
            (205, "Neighbor Film"),
        )
        self.assertEqual(
            connection.execute(
                "SELECT provider_name FROM media_watch_providers WHERE tmdb_id = 101"
            ).fetchone(),
            ("Netflix",),
        )
        self.assertEqual(self.store.get_raw_payload(101)["id"], 101)
        self.assertEqual(self.store.get_status(101), "fetched")

    def test_upsert_replaces_relationships_instead_of_duplicating_them(self) -> None:
        self.store.store_movie(movie_payload())
        updated = movie_payload()
        updated["genres"] = [{"id": 35, "name": "Comedy"}]
        self.store.store_movie(updated)

        self.assertEqual(
            self.store.connection.execute(
                "SELECT g.name FROM genres g JOIN media_genres mg ON mg.genre_id = g.id"
            ).fetchall(),
            [("Comedy",)],
        )
        self.assertEqual(
            self.store.connection.execute(
                "SELECT COUNT(*) FROM media_credits WHERE tmdb_id = 101"
            ).fetchone(),
            (2,),
        )

    def test_tv_activity_tracks_the_current_tv_inventory(self) -> None:
        tv_payload = {
            "id": 202,
            "name": "Inventory TV",
            "original_name": "Inventory TV",
            "overview": "A complete test series.",
            "first_air_date": "2024-01-01",
            "original_language": "en",
            "origin_country": ["US"],
            "popularity": 12.0,
            "vote_average": 8.0,
            "vote_count": 100,
            "adult": False,
            "status": "Ended",
            "type": "Scripted",
            "number_of_seasons": 1,
            "number_of_episodes": 8,
            "genres": [{"id": 18, "name": "Drama"}],
            "credits": {"cast": [], "crew": []},
        }
        self.store.store_tv(tv_payload)
        source = Path(self.temp_dir.name) / "tv_ids.json"

        self.store.sync_export_snapshot(
            "tv_series",
            [{"id": 202, "original_name": "Inventory TV", "adult": False}],
            source,
            "2026-12-01",
        )
        self.assertEqual(
            self.store.connection.execute(
                "SELECT tmdb_active FROM media_catalog WHERE media_type = 'tv' AND tmdb_id = 202"
            ).fetchone()[0],
            1,
        )

        self.store.sync_export_snapshot(
            "tv_series",
            [{"id": 303, "original_name": "Other TV", "adult": False}],
            source,
            "2026-12-02",
        )
        self.assertEqual(
            self.store.connection.execute(
                "SELECT tmdb_active FROM media_catalog WHERE media_type = 'tv' AND tmdb_id = 202"
            ).fetchone()[0],
            0,
        )

    def test_integrity_reports_missing_inventory_ids_for_both_media_types(self) -> None:
        self.store.sync_export_snapshot(
            "movie",
            [{"id": 101, "original_title": "Missing Movie", "adult": False}],
            Path(self.temp_dir.name) / "movie_ids.json",
            "2026-12-01",
        )
        self.store.sync_export_snapshot(
            "tv_series",
            [{"id": 202, "original_name": "Missing TV", "adult": False}],
            Path(self.temp_dir.name) / "tv_ids.json",
            "2026-12-01",
        )
        shallow = inspect_catalog_integrity(self.store.connection)
        self.assertEqual(shallow["missingMovieInventoryCatalog"], 0)
        self.assertEqual(shallow["missingTvInventoryCatalog"], 0)
        self.assertTrue(shallow["healthy"])

        diagnostics = inspect_catalog_integrity(self.store.connection, deep_check=True)

        self.assertEqual(diagnostics["missingMovieInventoryCatalog"], 1)
        self.assertEqual(diagnostics["missingTvInventoryCatalog"], 1)
        self.assertFalse(diagnostics["healthy"])

    def test_ingestion_error_records_media_type(self) -> None:
        self.store.mark_status(101, "failed", "same ID failed", media_type="tv")
        row = self.store.connection.execute(
            "SELECT media_type, tmdb_id, phase FROM ingestion_errors LIMIT 1"
        ).fetchone()
        self.assertEqual(row, ("tv", 101, "failed"))

    def test_retry_callbacks_record_media_type_for_library_flows(self) -> None:
        class RetryClient:
            def __init__(
                self,
                *args: object,
                retry_callback: Callable[[int, str, str], None] | None = None,
                **kwargs: object,
            ):
                self.retry_callback = retry_callback

            def _report_retry(self, tmdb_id: int, media_type: str) -> None:
                if self.retry_callback is not None:
                    self.retry_callback(tmdb_id, "temporary network error", media_type)

            def fetch_tv(self, tmdb_id: int, language: str) -> None:
                self._report_retry(tmdb_id, "tv")
                raise RuntimeError("request failed")

            def fetch_movie(self, tmdb_id: int, language: str) -> None:
                self._report_retry(tmdb_id, "movie")
                raise RuntimeError("request failed")

        with self.subTest(flow="library"):
            with (
                patch("recommender_clustering.tmdb_ingest.TmdbClient", RetryClient),
                patch.object(
                    CatalogStore,
                    "select_missing_user_library_items",
                    return_value=[("tv", 202)],
                ),
            ):
                hydrate_user_library(self.database_path, "test-token")

            row = self.store.connection.execute(
                "SELECT media_type, phase FROM ingestion_errors "
                "WHERE phase = 'library_retry' ORDER BY error_id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(row, ("tv", "library_retry"))

        with self.subTest(flow="failed retry"):
            with (
                patch("recommender_clustering.tmdb_ingest.TmdbClient", RetryClient),
                patch.object(
                    CatalogStore,
                    "select_failed_items",
                    return_value=[("tv", 203)],
                ),
            ):
                retry_failed_records(self.database_path, "test-token")

            row = self.store.connection.execute(
                "SELECT media_type, phase FROM ingestion_errors "
                "WHERE phase = 'failed_retry' ORDER BY error_id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(row, ("tv", "failed_retry"))

    def test_inventory_completeness_is_persisted_by_media_type(self) -> None:
        source = Path(self.temp_dir.name) / "tv_ids.json"
        self.store.sync_export_snapshot(
            "tv_series",
            [{"id": 202, "original_name": "Missing TV", "adult": False}],
            source,
            "2026-12-01",
        )
        completeness = self.store.persist_inventory_completeness()
        self.assertEqual(completeness["tv"].get("pending"), 1)
        persisted = json.loads(self.store.get_dashboard_state("inventory_completeness_v1"))
        self.assertEqual(persisted["tv"]["pending"], 1)

        self.store.sync_export_snapshot(
            "tv_series",
            [{"id": 303, "original_name": "Other TV", "adult": False}],
            source,
            "2026-12-02",
        )
        change = self.store.connection.execute(
            "SELECT change_type, tmdb_id FROM tv_id_snapshot_changes "
            "WHERE comparison_date = '2026-12-02' ORDER BY change_type"
        ).fetchall()
        self.assertEqual(change, [("added", 303), ("removed", 202)])

    def test_inventory_preserves_export_metadata(self) -> None:
        source = Path(self.temp_dir.name) / "ids.json"
        count = self.store.replace_movie_id_inventory(
            [
                {
                    "id": 101,
                    "original_title": "Inventory Title",
                    "popularity": 2.5,
                    "adult": False,
                    "video": True,
                }
            ],
            source,
        )

        self.assertEqual(count, 1)
        self.assertEqual(
            self.store.connection.execute(
                """
                SELECT tmdb_id, original_title, popularity, adult, video
                FROM movie_id_inventory
                """
            ).fetchone(),
            (101, "Inventory Title", 2.5, 0, 1),
        )

    def test_removed_movie_is_soft_marked_inactive_and_can_be_reactivated(self) -> None:
        self.store.store_movie(movie_payload())
        source = Path(self.temp_dir.name) / "movie_ids_11_26_2026.json.gz"

        self.store.replace_daily_movie_id_inventory(
            [{"id": 102, "original_title": "Another Film"}],
            source,
            "2026-11-26",
            {"currentDate": "2026-11-26"},
            [],
            [],
            "snapshot-2026-11-26",
        )

        self.assertEqual(
            self.store.connection.execute(
                """
                SELECT tmdb_active, inactive_since, status
                FROM media_catalog WHERE tmdb_id = 101
                """
            ).fetchone(),
            (0, "2026-11-26", "Released"),
        )

        self.store.replace_daily_movie_id_inventory(
            [{"id": 101}, {"id": 102}],
            source,
            "2026-11-27",
            {"currentDate": "2026-11-27"},
            [],
            [],
            "snapshot-2026-11-27",
        )

        self.assertEqual(
            self.store.connection.execute(
                "SELECT tmdb_active, inactive_since FROM media_catalog WHERE tmdb_id = 101"
            ).fetchone(),
            (1, None),
        )

    def test_invalid_payload_rolls_back_without_catalog_row(self) -> None:
        # Missing title must be rejected strictly before writing any row
        no_title = movie_payload()
        no_title["title"] = "   "
        with self.assertRaises(ValueError):
            self.store.store_movie(no_title)
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM media_catalog").fetchone(),
            (0,),
        )

        # A mid-transaction IntegrityError while storing child relations must roll back atomically
        valid = movie_payload()
        with patch.object(
            self.store,
            "_store_credits",
            side_effect=sqlite3.IntegrityError("simulated child credit failure"),
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.store_movie(valid)
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM media_catalog").fetchone(),
            (0,),
        )
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM media_raw_payloads").fetchone(),
            (0,),
        )

        # Duplicate TMDB credit_ids in a real payload are deduplicated cleanly via INSERT OR IGNORE
        dup_credits = movie_payload()
        dup_credits["credits"] = {
            "cast": [
                {"id": 701, "name": "Duplicate Credit", "credit_id": "same-credit"},
                {"id": 702, "name": "Duplicate Credit", "credit_id": "same-credit"},
            ]
        }
        self.store.store_movie(dup_credits)
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM media_credits").fetchone(),
            (1,),
        )

    def test_catalog_schema_has_no_inline_raw_json_or_expiry_column(self) -> None:
        columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(media_catalog)")
        }

        self.assertNotIn("expires_at", columns)
        self.assertNotIn("raw_payload_json", columns)

    def test_schema_migration_compresses_legacy_payload_and_backfills_columns(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        legacy_connection = sqlite3.connect(legacy_path)
        legacy_connection.execute(
            """
            CREATE TABLE media_catalog (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                raw_payload_json TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
            )
            """
        )
        legacy_connection.execute(
            "CREATE INDEX media_catalog_expiry_idx ON media_catalog(expires_at)"
        )
        legacy_connection.execute(
            """
            CREATE TABLE ingestion_state (
                media_type TEXT NOT NULL CHECK (media_type = 'movie'),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
            )
            """
        )
        legacy_payload = {
            "id": 202,
            "title": "Legacy Synthetic Movie",
            "overview": "Backfilled synopsis",
            "status": "Released",
            "vote_average": 8.0,
            "vote_count": 100,
            "budget": 2_000_000,
            "revenue": 9_000_000,
            "video": False,
            "adult": False,
            "external_ids": {"wikidata_id": "Q202"},
        }
        legacy_connection.execute(
            """
            INSERT INTO media_catalog
            VALUES ('movie', 202, 'Legacy Synthetic Movie', '2025-01-01T00:00:00+00:00',
                    '2025-06-30T00:00:00+00:00', ?)
            """,
            (json.dumps(legacy_payload),),
        )
        legacy_connection.commit()
        legacy_connection.close()

        migrated = CatalogStore(legacy_path)
        self.addCleanup(migrated.close)

        self.assertEqual(
            migrated.connection.execute(
                """
                SELECT title, tmdb_active, inactive_since, budget, revenue, wikidata_id, status, ds_eligible
                FROM media_catalog WHERE tmdb_id = 202
                """
            ).fetchone(),
            ("Legacy Synthetic Movie", 1, None, 2_000_000, 9_000_000, "Q202", "Released", 1),
        )
        self.assertEqual(migrated.get_raw_payload(202)["budget"], 2_000_000)
        columns = {
            row[1]
            for row in migrated.connection.execute("PRAGMA table_info(media_catalog)")
        }
        self.assertNotIn("expires_at", columns)
        self.assertNotIn("raw_payload_json", columns)

        # Verify TV media_type is now allowed in migrated ingestion_state
        migrated.mark_status(555, "fetched", media_type="tv")
        self.assertEqual(migrated.get_status(555, media_type="tv"), "fetched")


class TmdbClientTests(unittest.TestCase):
    def test_stops_before_request_when_stop_is_requested(self) -> None:
        stop_event = threading.Event()
        stop_event.set()
        client = TmdbClient("not-a-real-test-token", stop_event=stop_event)

        with self.assertRaises(IngestionStopped):
            client.fetch_movie(101)

    def test_fetches_appended_movie_data_with_bearer_auth(self) -> None:
        captured: list[object] = []

        def opener(request: object, timeout: float) -> io.BytesIO:
            captured.append(request)
            self.assertEqual(timeout, 12)
            response = io.BytesIO(json.dumps(movie_payload()).encode("utf-8"))
            response.__enter__ = lambda: response
            response.__exit__ = lambda *_: None
            return response

        client = TmdbClient("not-a-real-test-token", timeout_seconds=12, opener=opener)
        payload = client.fetch_movie(101)

        self.assertEqual(payload["id"], 101)
        request = captured[0]
        self.assertIn("/3/movie/101?", request.full_url)
        self.assertIn(
            "append_to_response=credits%2Ckeywords%2Crelease_dates%2Cexternal_ids",
            request.full_url,
        )
        self.assertIn("recommendations", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer not-a-real-test-token")

    def test_retries_429_and_midstream_socket_errors(self) -> None:
        attempts = 0
        delays: list[float] = []
        retries: list[tuple[int, str, str]] = []

        def opener(request: object, timeout: float) -> io.BytesIO:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise HTTPError(
                    request.full_url,
                    429,
                    "Rate limited",
                    {"Retry-After": "3"},
                    io.BytesIO(),
                )
            if attempts == 2:
                raise IncompleteRead(b'{"id":', 50)
            if attempts == 3:
                raise ConnectionResetError("Connection reset by peer")
            response = io.BytesIO(json.dumps(movie_payload()).encode("utf-8"))
            response.__enter__ = lambda: response
            response.__exit__ = lambda *_: None
            return response

        client = TmdbClient(
            "not-a-real-test-token",
            request_interval=0,
            max_retries=4,
            opener=opener,
            sleep=delays.append,
            retry_callback=lambda tmdb_id, message, media_type: retries.append(
                (tmdb_id, message, media_type)
            ),
        )

        self.assertEqual(client.fetch_movie(101)["id"], 101)
        self.assertEqual(attempts, 4)
        self.assertEqual(delays[0], 3.0)
        self.assertEqual(len(retries), 3)

    def test_returns_none_for_unknown_movie_id(self) -> None:
        def opener(request: object, timeout: float) -> None:
            raise HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO())

        client = TmdbClient("not-a-real-test-token", opener=opener)

        self.assertIsNone(client.fetch_movie(999999999))

    def test_surfaces_authentication_errors(self) -> None:
        def opener(request: object, timeout: float) -> None:
            raise HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO())

        client = TmdbClient("not-a-real-test-token", opener=opener)

        with self.assertRaises(TmdbApiError) as context:
            client.fetch_movie(101)
        self.assertEqual(context.exception.status, 401)


class IngestionStatusTests(unittest.TestCase):
    def test_authentication_timeout_and_server_errors_remain_retryable(self) -> None:
        for status_code in (401, 403, 408, 425, 429, 500, 503):
            with self.subTest(status_code=status_code):
                self.assertEqual(ingestion_status_for_http_error(status_code), "failed")

    def test_non_authentication_client_errors_are_rejected(self) -> None:
        for status_code in (400, 422):
            with self.subTest(status_code=status_code):
                self.assertEqual(ingestion_status_for_http_error(status_code), "rejected")
        self.assertEqual(ingestion_status_for_http_error(404), "not_found")

    def test_missing_title_or_name_payload_error_is_non_retryable(self) -> None:
        self.assertTrue(is_non_retryable_payload_error(ValueError("TMDB movie 269317 has no title")))
        self.assertTrue(is_non_retryable_payload_error(ValueError("TMDB TV series 42 has no name")))
        self.assertFalse(is_non_retryable_payload_error(ValueError("Some other value error")))
        self.assertFalse(is_non_retryable_payload_error(RuntimeError("TMDB movie 269317 has no title")))

    def test_not_found_is_rechecked_on_a_later_full_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "ids.json"
            database_path = Path(temp_dir) / "catalog.sqlite3"
            export_path.write_text('{"id":101}\n', encoding="utf-8")

            with patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                side_effect=[None, {**movie_payload(), "id": 101}],
            ):
                first = ingest_export(
                    export_path,
                    database_path,
                    "not-a-real-test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    retry_failed=True,
                )
                second = ingest_export(
                    export_path,
                    database_path,
                    "not-a-real-test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    retry_failed=True,
                )

            self.assertEqual(first, (1, 0, 1))
            self.assertEqual(second, (1, 1, 0))

    def test_stopping_during_client_wait_does_not_strand_fetching_status(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "ids.json"
            database_path = Path(temp_dir) / "catalog.sqlite3"
            export_path.write_text('{"id":101}\n', encoding="utf-8")
            stop_event = threading.Event()

            def stop_on_fetch(*_args: object, **_kwargs: object) -> None:
                stop_event.set()
                raise IngestionStopped("Ingestion stopped by user")

            with patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                side_effect=stop_on_fetch,
            ):
                result = ingest_export(
                    export_path,
                    database_path,
                    "not-a-real-test-token",
                    None,
                    "en-US",
                    requests_per_second=5,
                    stop_event=stop_event,
                )

            self.assertEqual(result, (0, 0, 0))
            store = CatalogStore(database_path)
            try:
                self.assertIsNone(store.get_status(101))
            finally:
                store.close()

    def test_popularity_strategy_orders_by_popularity_and_skips_videos(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "ids.json"
            database_path = Path(temp_dir) / "catalog.sqlite3"
            export_path.write_text(
                '{"id":10,"original_title":"Low Pop","popularity":0.4,"video":false}\n'
                '{"id":20,"original_title":"Video Compilation","popularity":99.0,"video":true}\n'
                '{"id":30,"original_title":"Blockbuster","popularity":55.0,"video":false}\n'
                '{"id":40,"original_title":"Indie Hit","popularity":8.5,"video":false}\n',
                encoding="utf-8",
            )
            requested_ids: list[int] = []

            def fake_fetch( _self: object, tmdb_id: int, _lang: str = "en-US") -> dict[str, object]:
                requested_ids.append(tmdb_id)
                return {**movie_payload(), "id": tmdb_id, "title": f"Film {tmdb_id}"}

            with patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                new=fake_fetch,
            ):
                result = ingest_export(
                    export_path,
                    database_path,
                    "not-a-real-test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    strategy="popularity",
                    min_popularity=1.0,
                    exclude_video=True,
                    max_workers=1,
                )

            self.assertEqual(result, (2, 2, 0))
            self.assertEqual(requested_ids, [30, 40])

    def test_full_export_stops_and_persists_first_record_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "ids.json"
            database_path = Path(temp_dir) / "catalog.sqlite3"
            export_path.write_text('{"id":101}\n{"id":102}\n', encoding="utf-8")

            with patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                side_effect=RuntimeError("synthetic network failure"),
            ) as fetch_movie:
                with self.assertRaisesRegex(RuntimeError, "Movie 101"):
                    ingest_export(
                        export_path,
                        database_path,
                        "not-a-real-test-token",
                        None,
                        "en-US",
                        requests_per_second=5,
                        stop_on_error=True,
                    )

            self.assertEqual(fetch_movie.call_count, 1)
            store = CatalogStore(database_path)
            try:
                self.assertEqual(store.get_status(101), "failed")
                self.assertIsNone(store.get_status(102))
            finally:
                store.close()

    def test_parallel_ingest_enriches_concurrently_without_stranding_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "ids.json"
            database_path = Path(temp_dir) / "catalog.sqlite3"
            ids = list(range(100, 124))
            export_path.write_text(
                "".join(json.dumps({"id": tid, "popularity": 1000 - tid}) + "\n" for tid in ids),
                encoding="utf-8",
            )
            active = 0
            max_active = 0
            lock = threading.Lock()

            def fake_fetch(_self: object, tmdb_id: int, _lang: str = "en-US") -> dict[str, object]:
                nonlocal active, max_active
                with lock:
                    active += 1
                    if active > max_active:
                        max_active = active
                try:
                    threading.Event().wait(0.03)
                    return {**movie_payload(), "id": tmdb_id, "title": f"Parallel {tmdb_id}"}
                finally:
                    with lock:
                        active -= 1

            with patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                new=fake_fetch,
            ):
                processed, stored, not_found = ingest_export(
                    export_path,
                    database_path,
                    "not-a-real-test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    stop_on_error=False,
                    max_workers=8,
                )

            self.assertEqual((processed, stored, not_found), (24, 24, 0))
            self.assertGreater(max_active, 1)

            store = CatalogStore(database_path)
            try:
                cnt = store.connection.execute(
                    "SELECT COUNT(*) FROM media_catalog WHERE media_type = 'movie'"
                ).fetchone()[0]
                fetching_cnt = store.connection.execute(
                    "SELECT COUNT(*) FROM ingestion_state WHERE status = 'fetching'"
                ).fetchone()[0]
            finally:
                store.close()
            self.assertEqual(cnt, 24)
            self.assertEqual(fetching_cnt, 0)

    def test_raw_payload_stored_for_non_ds_and_backfilled_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "catalog.sqlite3"
            store = CatalogStore(database_path)
            try:
                # Non-DS-eligible movie (vote_count=0, no overview) should still store raw JSON
                store.store_movie(
                    {
                        "id": 501,
                        "title": "Obscure Short",
                        "overview": "",
                        "vote_count": 0,
                        "vote_average": 0.0,
                        "popularity": 0.4,
                        "status": "Released",
                        "adult": False,
                        "video": False,
                    }
                )
                # Non-DS-eligible TV series should also store raw JSON
                store.store_tv(
                    {
                        "id": 601,
                        "name": "Obscure Series",
                        "overview": "",
                        "vote_count": 0,
                        "vote_average": 0.0,
                        "popularity": 0.3,
                        "status": "Ended",
                        "adult": False,
                        "number_of_episodes": 2,
                    }
                )
                raw_cnt = store.connection.execute(
                    "SELECT COUNT(*) FROM media_raw_payloads"
                ).fetchone()[0]
                self.assertEqual(raw_cnt, 2)

                # Simulate legacy DB state where raw payload was omitted for movie 501
                store.connection.execute(
                    "DELETE FROM media_raw_payloads WHERE media_type = 'movie' AND tmdb_id = 501"
                )
                store.connection.commit()
                missing = store.select_missing_raw_payload_items()
                self.assertEqual(missing, [("movie", 501)])
            finally:
                store.close()

            def fake_fetch_movie(
                _self: TmdbClient, tmdb_id: int, _language: str = "en-US"
            ) -> dict[str, object]:
                return {
                    "id": tmdb_id,
                    "title": "Obscure Short",
                    "overview": "",
                    "vote_count": 0,
                    "vote_average": 0.0,
                    "popularity": 0.4,
                    "status": "Released",
                    "adult": False,
                    "video": False,
                }

            with patch.object(TmdbClient, "fetch_movie", fake_fetch_movie):
                stats = backfill_missing_raw_payloads(
                    database_path,
                    "not-a-real-test-token",
                    requests_per_second=20,
                )

            self.assertEqual(stats["processed"], 1)
            self.assertEqual(stats["storedMovies"], 1)
            self.assertEqual(stats["failed"], 0)

            store = CatalogStore(database_path)
            try:
                self.assertEqual(store.select_missing_raw_payload_items(), [])
            finally:
                store.close()


class ExportReaderTests(unittest.TestCase):
    def test_streams_json_lines_and_rejects_bad_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "ids.json"
            path.write_text(
                '{"id":101,"original_title":"Synthetic"}\n'
                '{"id":102,"original_title":"Synthetic Two"}\n',
                encoding="utf-8",
            )
            self.assertEqual(list(iter_movie_ids(path)), [101, 102])
            path.write_text('{"id":true}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 1"):
                list(iter_movie_ids(path))

    def test_daily_export_download_validates_and_replaces_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "movie_ids_11_26_2026.json.gz"
            body = io.BytesIO()
            with gzip.GzipFile(fileobj=body, mode="wb") as compressed:
                compressed.write(b'{"id":101}\n{"id":102}\n')
            response = io.BytesIO(body.getvalue())
            response.__enter__ = lambda: response
            response.__exit__ = lambda *_: None
            captured: list[object] = []

            def opener(request: object, timeout: float) -> io.BytesIO:
                captured.append(request)
                self.assertEqual(timeout, 120)
                return response

            count = download_daily_export(date(2026, 11, 26), destination, opener)

            self.assertEqual(count, 2)
            self.assertEqual(list(iter_movie_ids(destination)), [101, 102])
            self.assertIn("movie_ids_11_26_2026.json.gz", captured[0].full_url)

    def test_resolve_latest_pair_falls_back_before_utc_publication_hour(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_dir = Path(temp_dir)
            gz_bytes_io = io.BytesIO()
            with gzip.GzipFile(fileobj=gz_bytes_io, mode="wb") as gz:
                gz.write(b'{"id":101}\n')
            gz_payload = gz_bytes_io.getvalue()

            def opener(request: object, timeout: float) -> io.BytesIO:
                if "11_27_2026" in request.full_url:
                    raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO())
                resp = io.BytesIO(gz_payload)
                resp.__enter__ = lambda: resp
                resp.__exit__ = lambda *_: None
                return resp

            cur_date, cur_path, prev_date, prev_path = resolve_and_download_latest_pair(
                export_dir, reference_date=date(2026, 11, 27), opener=opener
            )
            self.assertEqual(cur_date, date(2026, 11, 26))
            self.assertEqual(prev_date, date(2026, 11, 25))
            self.assertTrue(cur_path.is_file())
            self.assertTrue(prev_path.is_file())

    def test_daily_snapshot_comparison_reports_added_and_removed_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            current = Path(temp_dir) / "current.json"
            previous = Path(temp_dir) / "previous.json"
            current.write_text(
                '{"id":101}\n{"id":103,"original_title":"New Movie","popularity":4.5}\n',
                encoding="utf-8",
            )
            previous.write_text(
                '{"id":101}\n{"id":102,"original_title":"Removed Movie"}\n',
                encoding="utf-8",
            )

            comparison, added, removed = compare_movie_exports(current, previous)

            self.assertEqual(
                comparison,
                {"currentCount": 2, "previousCount": 2, "added": 1, "removed": 1},
            )
            self.assertEqual(added[0]["original_title"], "New Movie")
            self.assertEqual(removed[0]["original_title"], "Removed Movie")


if __name__ == "__main__":
    unittest.main()
