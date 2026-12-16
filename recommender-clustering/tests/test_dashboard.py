import gzip
import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from recommender_clustering.catalog_store import CatalogStore
from recommender_clustering.dashboard import MAX_BATCH_SIZE, DashboardServer
from recommender_clustering.tmdb_exports import daily_export_path


class DashboardServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        store = CatalogStore(self.database_path)
        store.store_movie(
            {
                "id": 101,
                "title": "Synthetic Film",
                "original_title": "Synthetic Film",
                "overview": "A test-only synopsis.",
                "release_date": "2020-05-04",
                "original_language": "en",
                "popularity": 3.2,
                "vote_average": 7.4,
                "vote_count": 25,
                "status": "Released",
                "adult": False,
                "video": False,
                "genres": [{"id": 18, "name": "Drama"}],
                "keywords": {"keywords": [{"id": 501, "name": "friendship"}]},
                "credits": {
                    "cast": [
                        {
                            "id": 700 + idx,
                            "name": f"Test Actor {idx}",
                            "credit_id": f"cast-credit-{idx}",
                            "character": f"Role {idx}",
                            "order": idx,
                        }
                        for idx in range(15)
                    ],
                    "crew": [
                        {
                            "id": 900,
                            "name": "Jane Auteur",
                            "credit_id": "crew-dir-1",
                            "department": "Directing",
                            "job": "Director",
                        }
                    ],
                },
            }
        )
        store.close()
        self.export_path = Path(self.temp_dir.name) / "movie_ids.json"
        self.export_path.write_text(
            '{"id":101,"original_title":"Synthetic Film","popularity":3.2}\n'
            '{"id":102,"original_title":"Not Yet Enriched","popularity":9.5}\n',
            encoding="utf-8",
        )
        self.server = DashboardServer(
            ("127.0.0.1", 0),
            self.database_path,
            export_path=self.export_path,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get_json(self, path: str) -> dict[str, object]:
        with urlopen(f"{self.base_url}{path}", timeout=3) as response:
            return json.loads(response.read())

    def test_cold_start_initializes_missing_database_without_503(self) -> None:
        fresh_db = Path(self.temp_dir.name) / "brand_new" / "catalog.sqlite3"
        cold_server = DashboardServer(
            ("127.0.0.1", 0),
            fresh_db,
            export_path=self.export_path,
        )
        cold_thread = threading.Thread(target=cold_server.serve_forever, daemon=True)
        cold_thread.start()
        try:
            with urlopen(
                f"http://127.0.0.1:{cold_server.server_port}/api/overview", timeout=3
            ) as response:
                self.assertEqual(response.status, 200)
                payload = json.loads(response.read())
                self.assertEqual(payload["catalog"]["movies"], 0)
                self.assertEqual(payload["progress"]["total"], 2)
        finally:
            cold_server.shutdown()
            cold_server.server_close()
            cold_thread.join(timeout=2)

    def test_dashboard_and_assets_are_local_and_allow_tmdb_posters_in_csp(self) -> None:
        with urlopen(self.base_url, timeout=3) as response:
            html = response.read().decode("utf-8")
            csp = response.headers.get("Content-Security-Policy", "")
            self.assertIn("https://image.tmdb.org", csp)
        self.assertIn("Movie records", html)
        self.assertIn("Snapshot &amp; enrichment changes", html)
        self.assertNotIn("https://", html)

        with urlopen(f"{self.base_url}/styles.css", timeout=3) as response:
            stylesheet = response.read().decode("utf-8")
        self.assertNotIn("@import url('https://", stylesheet)

        with urlopen(f"{self.base_url}/app.js", timeout=3) as response:
            script = response.read().decode("utf-8")
        self.assertNotIn("TMDB_ACCESS_TOKEN", script)

    def test_dashboard_serves_original_cinescope_brand_assets(self) -> None:
        for path, content_type in (
            ("/assets/brand/logo-header.svg", "image/svg+xml"),
            ("/assets/brand/favicon.png", "image/png"),
            ("/assets/brand/BebasNeue-Regular.ttf", "font/ttf"),
            ("/assets/brand/Inter-Variable-Font-opsz-wght.ttf", "font/ttf"),
        ):
            with self.subTest(path=path):
                with urlopen(f"{self.base_url}{path}", timeout=3) as response:
                    self.assertEqual(response.headers.get_content_type(), content_type)
                    self.assertGreater(int(response.headers["Content-Length"]), 0)

    def test_overview_ignores_zero_vote_zeros_in_average_rating(self) -> None:
        store = CatalogStore(self.database_path)
        try:
            store.store_movie(
                {
                    "id": 202,
                    "title": "Unvoted Stub",
                    "vote_average": 0.0,
                    "vote_count": 0,
                    "status": "Released",
                }
            )
        finally:
            store.close()

        payload = self.get_json("/api/overview")
        self.assertEqual(payload["catalog"]["movies"], 2)
        self.assertEqual(payload["catalog"]["dsEligibleMovies"], 1)
        self.assertEqual(payload["catalog"]["averageRating"], 7.4)

    def test_movie_detail_surfaces_key_crew_even_when_cast_exceeds_twelve(self) -> None:
        detail = self.get_json("/api/movies/101")
        self.assertEqual(detail["genres"], [{"id": 18, "name": "Drama"}])
        self.assertEqual(detail["keywords"], [{"id": 501, "name": "friendship"}])
        self.assertEqual(detail["credits"][0]["name"], "Test Actor 0")
        self.assertEqual(detail["key_crew"][0]["name"], "Jane Auteur")
        self.assertEqual(detail["key_crew"][0]["job"], "Director")
        self.assertEqual(detail["raw_payload"]["id"], 101)

    def test_user_taste_interactions_persist_and_filter_movies(self) -> None:
        post_req = Request(
            f"{self.base_url}/api/interactions",
            data=json.dumps(
                {"tmdbId": 101, "mediaType": "movie", "signalType": "liked"}
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": self.base_url,
            },
            method="POST",
        )
        with urlopen(post_req, timeout=3) as response:
            self.assertEqual(response.status, 201)
            body = json.loads(response.read())
            self.assertTrue(body["signals"]["liked"])

        liked_movies = self.get_json("/api/movies?signal=liked")
        self.assertEqual(liked_movies["total"], 1)
        self.assertEqual(liked_movies["results"][0]["tmdb_id"], 101)
        self.assertTrue(liked_movies["results"][0]["user_signals"]["liked"])

        interactions_summary = self.get_json("/api/interactions")
        self.assertEqual(interactions_summary["counts"]["liked"], 1)

    def test_tables_endpoint_lists_actual_tables(self) -> None:
        payload = self.get_json("/api/tables")
        table_names = {table["name"] for table in payload["results"]}

        self.assertIn("media_catalog", table_names)
        self.assertIn("media_raw_payloads", table_names)
        self.assertIn("interaction_events", table_names)
        self.assertIn("media_edges", table_names)

    def test_change_view_paginates_and_orders_not_enriched_by_popularity(self) -> None:
        self.export_path.write_text(
            '{"id":101,"original_title":"Synthetic Film","popularity":3.2}\n'
            '{"id":102,"original_title":"Low Pop Gap","popularity":1.1}\n'
            '{"id":104,"original_title":"High Pop Gap","popularity":25.0}\n',
            encoding="utf-8",
        )
        first_page = self.get_json(
            "/api/changes?"
            + urlencode({"scope": "enrichment", "kind": "not_enriched", "pageSize": 1})
        )
        self.assertEqual(first_page["total"], 2)
        self.assertEqual(first_page["results"][0]["tmdb_id"], 104)

    def test_invalid_export_is_reported_by_progress_endpoint(self) -> None:
        self.export_path.write_text('{"id":true}\n', encoding="utf-8")

        with self.assertRaises(HTTPError) as response:
            urlopen(f"{self.base_url}/api/overview", timeout=3)

        self.assertEqual(response.exception.code, 500)
        body = response.exception.read().decode()
        self.assertIn("Unable to read catalog summary", body)
        self.assertIn("Invalid TMDB movie ID on export line 1", body)

    def test_daily_refresh_updates_inventory_and_persists_active_snapshot(self) -> None:
        export_directory = Path(self.temp_dir.name) / "exports"
        today = datetime.now(timezone.utc).date()
        current_path = daily_export_path(export_directory, today)
        previous_path = daily_export_path(export_directory, today - timedelta(days=1))
        snapshots = (
            (
                current_path,
                (
                    {"id": 101, "original_title": "Synthetic Film"},
                    {"id": 102, "original_title": "Stable Movie"},
                    {"id": 103, "original_title": "New Daily Movie"},
                ),
            ),
            (
                previous_path,
                (
                    {"id": 101, "original_title": "Synthetic Film"},
                    {"id": 102, "original_title": "Stable Movie"},
                    {"id": 104, "original_title": "Removed Daily Movie"},
                ),
            ),
        )
        for path, rows in snapshots:
            path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(path, "wt", encoding="utf-8") as output:
                for row in rows:
                    output.write(json.dumps(row) + "\n")
        self.server.export_directory = export_directory

        self.server._run_export_refresh()

        self.assertEqual(self.server.export_path, current_path)
        self.assertEqual(self.server.export_refresh_snapshot()["comparison"]["added"], 1)
        self.assertEqual(self.server.export_refresh_snapshot()["comparison"]["removed"], 1)

    def test_rejects_non_local_hosts_and_cross_origin_ingestion(self) -> None:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=3
        )
        connection.request("GET", "/api/overview", headers={"Host": "example.com"})
        response = connection.getresponse()
        self.assertEqual(response.status, 403)
        response.read()
        connection.close()

        request = Request(
            f"{self.base_url}/api/ingestion/start",
            data=b'{"limit":10}',
            headers={
                "Content-Type": "application/json",
                "Origin": "http://example.com",
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as origin_error:
            urlopen(request, timeout=3)
        self.assertEqual(origin_error.exception.code, 403)

    def test_rejects_batches_larger_than_max_batch_size(self) -> None:
        request = Request(
            f"{self.base_url}/api/ingestion/start",
            data=json.dumps({"limit": MAX_BATCH_SIZE + 1}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": self.base_url,
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as response:
            urlopen(request, timeout=3)
        self.assertEqual(response.exception.code, 400)
        self.assertEqual(self.server.ingestion_snapshot()["status"], "idle")

    def test_continuous_ingestion_can_be_started_and_stopped_with_popularity_strategy(self) -> None:
        worker_started = threading.Event()
        observed_stop = threading.Event()

        def wait_for_stop(
            server: DashboardServer,
            limit: int | None,
            export_path: Path,
            stop_event: threading.Event,
            **kwargs: object,
        ) -> None:
            self.assertIsNone(limit)
            self.assertEqual(kwargs.get("strategy"), "popularity")
            self.assertEqual(kwargs.get("min_popularity"), 2.0)
            worker_started.set()
            if stop_event.wait(2):
                observed_stop.set()
            with server.ingestion_lock:
                server.ingestion.update(
                    {
                        "status": "stopped" if stop_event.is_set() else "failed",
                        "finishedAt": datetime.now(timezone.utc).isoformat(),
                    }
                )

        with patch.object(
            DashboardServer, "_run_ingestion", autospec=True, side_effect=wait_for_stop
        ):
            start = Request(
                f"{self.base_url}/api/ingestion/start",
                data=json.dumps(
                    {"all": True, "strategy": "popularity", "minPopularity": 2.0}
                ).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Origin": self.base_url,
                },
                method="POST",
            )
            with urlopen(start, timeout=3) as response:
                self.assertEqual(response.status, 202)
            self.assertTrue(worker_started.wait(2))

            stop = Request(
                f"{self.base_url}/api/ingestion/stop",
                data=b"",
                headers={"Origin": self.base_url},
                method="POST",
            )
            with urlopen(stop, timeout=3) as response:
                self.assertEqual(response.status, 202)
            self.assertTrue(observed_stop.wait(2))

        self.assertEqual(self.server.ingestion_snapshot()["status"], "stopped")

    def test_rejects_invalid_media_type(self) -> None:
        request = Request(
            f"{self.base_url}/api/ingestion/start",
            data=json.dumps({"mediaType": "person", "all": True}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": self.base_url,
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as response:
            urlopen(request, timeout=3)
        self.assertEqual(response.exception.code, 400)

    def test_all_media_ingestion_enriches_tv_and_movies_without_limits(self) -> None:
        export_dir = Path(self.temp_dir.name) / "all_exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        movie_export = export_dir / "movie_ids_04_21_2026.json.gz"
        tv_export = export_dir / "tv_series_ids_04_21_2026.json.gz"

        with gzip.open(movie_export, "wt", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "id": 901,
                        "original_title": "Indie Low Pop Film",
                        "adult": False,
                        "video": True,
                        "popularity": 0.12,
                    }
                )
                + "\n"
            )
        with gzip.open(tv_export, "wt", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "id": 902,
                        "original_name": "Quiet Mini Series",
                        "popularity": 0.05,
                    }
                )
                + "\n"
            )

        self.server.export_directory = export_dir
        self.server.export_path = movie_export
        self.server.inventory_fingerprint = None

        def fake_fetch(tmdb_id: int, language: str = "en-US") -> dict[str, object]:
            if tmdb_id == 901:
                return {
                    "id": 901,
                    "title": "Indie Low Pop Film",
                    "original_title": "Indie Low Pop Film",
                    "adult": False,
                    "popularity": 0.12,
                    "vote_average": 7.4,
                    "vote_count": 20,
                    "genres": [{"id": 18, "name": "Drama"}],
                }
            return {
                "id": 902,
                "name": "Quiet Mini Series",
                "original_name": "Quiet Mini Series",
                "adult": False,
                "popularity": 0.05,
                "vote_average": 8.1,
                "vote_count": 15,
                "genres": [{"id": 18, "name": "Drama"}],
            }

        with (
            patch(
                "recommender_clustering.dashboard.load_access_token",
                return_value="fake-token",
            ),
            patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
                side_effect=fake_fetch,
            ),
            patch(
                "recommender_clustering.tmdb_ingest.TmdbClient.fetch_tv",
                side_effect=fake_fetch,
            ),
        ):
            start = Request(
                f"{self.base_url}/api/ingestion/start",
                data=json.dumps(
                    {
                        "mediaType": "all",
                        "all": True,
                        "strategy": "popularity",
                        "excludeVideo": False,
                        "requestsPerSecond": 40,
                        "stopOnError": False,
                    }
                ).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Origin": self.base_url,
                },
                method="POST",
            )
            with urlopen(start, timeout=3) as response:
                self.assertEqual(response.status, 202)
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(body["mediaType"], "all")
                self.assertEqual(body["mode"], "all")
                self.assertIsNone(body["target"])

            deadline = time.time() + 5.0
            while time.time() < deadline:
                snap = self.server.ingestion_snapshot()
                if snap["status"] not in {"running", "stopping"}:
                    break
                time.sleep(0.05)

        snap = self.server.ingestion_snapshot()
        self.assertEqual(snap["status"], "completed")
        self.assertEqual(snap["targetMediaType"], "all")
        self.assertEqual(snap["processed"], 2)
        self.assertEqual(snap["stored"], 2)

        conn = sqlite3.connect(self.database_path)
        try:
            stored_keys = {
                (row[0], row[1])
                for row in conn.execute(
                    "SELECT media_type, tmdb_id FROM media_catalog WHERE tmdb_id IN (901, 902)"
                ).fetchall()
            }
        finally:
            conn.close()
        self.assertEqual(stored_keys, {("movie", 901), ("tv", 902)})

        with urlopen(f"{self.base_url}/api/overview", timeout=3) as response:
            overview = json.loads(response.read().decode("utf-8"))
        prog = overview["progress"]
        self.assertEqual(prog["movies"]["total"], 1)
        self.assertEqual(prog["movies"]["enriched"], 1)
        self.assertEqual(prog["movies"]["percent"], 100.0)
        self.assertEqual(prog["tv"]["total"], 1)
        self.assertEqual(prog["tv"]["enriched"], 1)
        self.assertEqual(prog["tv"]["percent"], 100.0)
        self.assertEqual(prog["combined"]["total"], 2)
        self.assertEqual(prog["combined"]["enriched"], 2)
        self.assertEqual(prog["combined"]["percent"], 100.0)

    def test_backfill_raw_payloads_endpoint_accepts_mode(self) -> None:
        from unittest.mock import patch

        store = CatalogStore(self.database_path)
        try:
            store.store_movie(
                {
                    "id": 950,
                    "title": "Legacy Movie",
                    "overview": "",
                    "vote_count": 0,
                    "vote_average": 0.0,
                    "popularity": 1.0,
                    "status": "Released",
                    "adult": False,
                    "video": False,
                }
            )
            store.connection.execute(
                "DELETE FROM media_raw_payloads WHERE media_type = 'movie' AND tmdb_id = 950"
            )
            store.connection.commit()
        finally:
            store.close()

        def fake_fetch_movie(_self, tmdb_id: int, _language: str = "en-US") -> dict:
            return {
                "id": tmdb_id,
                "title": "Legacy Movie",
                "overview": "",
                "vote_count": 0,
                "vote_average": 0.0,
                "popularity": 1.0,
                "status": "Released",
                "adult": False,
                "video": False,
            }

        with (
            patch.dict("os.environ", {"TMDB_ACCESS_TOKEN": "test-token"}),
            patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie", fake_fetch_movie),
        ):
            req = Request(
                f"{self.base_url}/api/ingestion/start",
                data=json.dumps(
                    {
                        "mode": "backfill_raw_payloads",
                        "mediaType": "all",
                        "all": True,
                        "includeExisting": False,
                        "requestsPerSecond": 20,
                        "stopOnError": False,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=3) as response:
                self.assertEqual(response.status, 202)
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(body["mode"], "backfill_raw_payloads")

            deadline = time.time() + 5.0
            while time.time() < deadline:
                snap = self.server.ingestion_snapshot()
                if snap["status"] not in {"running", "stopping"}:
                    break
                time.sleep(0.05)

        snap = self.server.ingestion_snapshot()
        self.assertEqual(snap["status"], "completed")
        self.assertEqual(snap["stored"], 1)

    def test_modular_js_assets_are_served_via_allowlist(self) -> None:
        for path in (
            "/js/core.js",
            "/js/catalog.js",
            "/js/user-profile.js",
            "/js/galaxy.js",
            "/js/recommender.js",
            "/js/pipeline.js",
            "/app.js",
        ):
            with urlopen(f"{self.base_url}{path}", timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("javascript", response.headers.get("Content-Type", ""))
                self.assertGreater(len(response.read()), 50)
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/js/not_allowed.js", timeout=3)
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
