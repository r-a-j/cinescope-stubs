import io
import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from recommender_clustering.catalog_store import CatalogStore
from recommender_clustering.tmdb_ingest import (
    TmdbApiError,
    TmdbClient,
    ingestion_status_for_http_error,
    iter_movie_ids,
    iter_movie_records,
)
from recommender_clustering.tmdb_exports import compare_movie_exports, download_daily_export
from datetime import date


def movie_payload() -> dict[str, object]:
    return {
        "id": 101,
        "title": "Synthetic Film",
        "original_title": "Synthetic Film",
        "overview": "A test-only synopsis.",
        "release_date": "2020-05-04",
        "runtime": 100,
        "original_language": "en",
        "popularity": 3.2,
        "vote_average": 7.4,
        "vote_count": 25,
        "adult": False,
        "status": "Released",
        "tagline": "Test tagline",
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
        "external_ids": {"imdb_id": "tt0000001"},
    }


class CatalogStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        self.store = CatalogStore(self.database_path)
        self.addCleanup(self.store.close)

    def test_normalizes_movie_metadata_and_appended_relationships(self) -> None:
        self.store.store_movie(movie_payload())
        connection = self.store.connection

        self.assertEqual(
            connection.execute(
                "SELECT title, release_date, imdb_id FROM media_catalog WHERE tmdb_id = 101"
            ).fetchone(),
            ("Synthetic Film", "2020-05-04", "tt0000001"),
        )
        self.assertEqual(
            connection.execute(
                """
                SELECT p.name, c.character, c.job
                FROM media_credits c JOIN people p ON p.id = c.person_id
                ORDER BY c.credit_type
                """
            ).fetchall(),
            [("Test Actor", "Alex", None), ("Test Director", None, "Director")],
        )
        self.assertEqual(
            connection.execute(
                "SELECT g.name FROM genres g JOIN media_genres mg ON mg.genre_id = g.id"
            ).fetchone(),
            ("Drama",),
        )
        self.assertEqual(
            connection.execute(
                "SELECT certification, region FROM movie_release_dates"
            ).fetchone(),
            ("PG", "US"),
        )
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
        self.assertEqual(
            self.store.connection.execute(
                "SELECT COUNT(*) FROM media_catalog WHERE tmdb_id = 101"
            ).fetchone(),
            (1,),
        )
        self.assertEqual(
            self.store.connection.execute(
                "SELECT COUNT(*) FROM media_genres WHERE tmdb_id = 101"
            ).fetchone(),
            (1,),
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
        invalid = movie_payload()
        invalid["credits"] = {
            "cast": [
                {
                    "id": 701,
                    "name": "Duplicate Credit",
                    "credit_id": "same-credit",
                },
                {
                    "id": 702,
                    "name": "Duplicate Credit",
                    "credit_id": "same-credit",
                },
            ]
        }
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.store_movie(invalid)
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM media_catalog").fetchone(),
            (0,),
        )

    def test_catalog_schema_has_no_expiry_column(self) -> None:
        columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(media_catalog)")
        }

        self.assertNotIn("expires_at", columns)

    def test_schema_migration_preserves_legacy_catalog_data(self) -> None:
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
            INSERT INTO media_catalog
            VALUES ('movie', 202, 'Legacy Synthetic Movie', '2025-01-01T00:00:00+00:00',
                    '2025-06-30T00:00:00+00:00', '{}')
            """
        )
        legacy_connection.commit()
        legacy_connection.close()

        migrated = CatalogStore(legacy_path)
        self.addCleanup(migrated.close)

        self.assertEqual(
            migrated.connection.execute(
                "SELECT title, tmdb_active, inactive_since FROM media_catalog WHERE tmdb_id = 202"
            ).fetchone(),
            ("Legacy Synthetic Movie", 1, None),
        )
        columns = {
            row[1]
            for row in migrated.connection.execute("PRAGMA table_info(media_catalog)")
        }
        self.assertNotIn("expires_at", columns)

    def test_inventory_metadata_migration_preserves_existing_ids(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy-inventory.sqlite3"
        legacy_connection = sqlite3.connect(legacy_path)
        legacy_connection.execute(
            "CREATE TABLE movie_id_inventory (tmdb_id INTEGER PRIMARY KEY)"
        )
        legacy_connection.executemany(
            "INSERT INTO movie_id_inventory (tmdb_id) VALUES (?)", ((101,), (102,))
        )
        legacy_connection.commit()
        legacy_connection.close()

        migrated = CatalogStore(legacy_path)
        self.addCleanup(migrated.close)

        self.assertEqual(
            migrated.connection.execute(
                "SELECT tmdb_id, original_title FROM movie_id_inventory ORDER BY tmdb_id"
            ).fetchall(),
            [(101, None), (102, None)],
        )


class TmdbClientTests(unittest.TestCase):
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
        self.assertIn("append_to_response=credits%2Ckeywords%2Crelease_dates%2Cexternal_ids", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer not-a-real-test-token")

    def test_retries_429_using_retry_after(self) -> None:
        attempts = 0
        delays: list[float] = []

        def opener(request: object, timeout: float) -> io.BytesIO:
            self.assertEqual(timeout, 30)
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
            response = io.BytesIO(json.dumps(movie_payload()).encode("utf-8"))
            response.__enter__ = lambda: response
            response.__exit__ = lambda *_: None
            return response

        client = TmdbClient(
            "not-a-real-test-token",
            request_interval=0,
            max_retries=1,
            opener=opener,
            sleep=delays.append,
        )

        self.assertEqual(client.fetch_movie(101)["id"], 101)
        self.assertEqual(attempts, 2)
        self.assertEqual(delays, [3.0])

    def test_returns_none_for_unknown_movie_id(self) -> None:
        def opener(request: object, timeout: float) -> None:
            self.assertEqual(timeout, 30)
            raise HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO())

        client = TmdbClient("not-a-real-test-token", opener=opener)

        self.assertIsNone(client.fetch_movie(999999999))

    def test_surfaces_authentication_errors(self) -> None:
        def opener(request: object, timeout: float) -> None:
            self.assertEqual(timeout, 30)
            raise HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO())

        client = TmdbClient("not-a-real-test-token", opener=opener)

        with self.assertRaises(TmdbApiError) as context:
            client.fetch_movie(101)
        self.assertEqual(context.exception.status, 401)


class IngestionStatusTests(unittest.TestCase):
    def test_authentication_and_server_errors_remain_retryable(self) -> None:
        for status_code in (401, 403, 429, 500, 503):
            with self.subTest(status_code=status_code):
                self.assertEqual(ingestion_status_for_http_error(status_code), "failed")

    def test_non_authentication_client_errors_are_rejected(self) -> None:
        for status_code in (400, 404, 422):
            with self.subTest(status_code=status_code):
                self.assertEqual(ingestion_status_for_http_error(status_code), "rejected")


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
            self.assertEqual(
                list(iter_movie_records(path)),
                [
                    {
                        "id": 101,
                        "original_title": "Synthetic",
                        "popularity": None,
                        "adult": None,
                        "video": None,
                    },
                    {
                        "id": 102,
                        "original_title": "Synthetic Two",
                        "popularity": None,
                        "adult": None,
                        "video": None,
                    },
                ],
            )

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
            self.assertEqual(added[0]["popularity"], 4.5)
            self.assertEqual(removed[0]["original_title"], "Removed Movie")


if __name__ == "__main__":
    unittest.main()
