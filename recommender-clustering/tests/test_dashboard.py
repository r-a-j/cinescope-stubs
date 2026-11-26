import json
import gzip
import http.client
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from unittest.mock import patch

from recommender_clustering.catalog_store import CatalogStore
from recommender_clustering.dashboard import DashboardServer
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
                        }
                    ]
                },
            }
        )
        store.close()
        self.export_path = Path(self.temp_dir.name) / "movie_ids.json"
        self.export_path.write_text(
            '{"id":101,"original_title":"Synthetic Film"}\n'
            '{"id":102,"original_title":"Not Yet Enriched"}\n',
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

    def test_dashboard_and_assets_are_local_and_self_hosted(self) -> None:
        with urlopen(self.base_url, timeout=3) as response:
            html = response.read().decode("utf-8")
            self.assertIn("Content-Security-Policy", response.headers)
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

    def test_overview_exposes_catalog_counts_and_run_state(self) -> None:
        payload = self.get_json("/api/overview")

        self.assertEqual(payload["catalog"]["movies"], 1)
        self.assertEqual(payload["catalog"]["keywordLinks"], 1)
        self.assertEqual(payload["catalog"]["creditLinks"], 1)
        self.assertEqual(payload["ingestion"]["status"], "idle")
        self.assertEqual(
            payload["progress"],
            {
                "available": True,
                "source": "movie_ids.json",
                "total": 2,
                "enriched": 1,
                "remaining": 1,
                "percent": 50.0,
            },
        )

    def test_movie_search_genre_filter_and_detail(self) -> None:
        query = urlencode({"q": "Synthetic", "genre": 18})
        results = self.get_json(f"/api/movies?{query}")
        self.assertEqual(results["total"], 1)
        self.assertEqual(results["results"][0]["title"], "Synthetic Film")
        self.assertEqual(results["results"][0]["tmdb_active"], 1)

        detail = self.get_json("/api/movies/101")
        self.assertEqual(detail["genres"], [{"id": 18, "name": "Drama"}])
        self.assertEqual(detail["keywords"], [{"id": 501, "name": "friendship"}])
        self.assertEqual(detail["credits"][0]["name"], "Test Actor")
        self.assertEqual(detail["raw_payload"]["id"], 101)
        self.assertEqual(detail["inactive_since"], None)

    def test_tables_endpoint_lists_actual_tables(self) -> None:
        payload = self.get_json("/api/tables")
        table_names = {table["name"] for table in payload["results"]}

        self.assertIn("media_catalog", table_names)
        self.assertIn("media_credits", table_names)
        self.assertIn("ingestion_state", table_names)
        self.assertIn("movie_id_inventory", table_names)
        self.assertIn("movie_id_snapshot_changes", table_names)

    def test_export_status_reports_active_local_snapshot(self) -> None:
        payload = self.get_json("/api/export")

        self.assertEqual(payload["activeExport"], "movie_ids.json")
        self.assertEqual(payload["refresh"]["status"], "idle")

    def test_progress_total_updates_when_current_export_gains_ids(self) -> None:
        self.export_path.write_text(
            '{"id":101}\n{"id":102}\n{"id":103}\n',
            encoding="utf-8",
        )

        progress = self.get_json("/api/overview")["progress"]

        self.assertEqual(progress["total"], 3)
        self.assertEqual(progress["enriched"], 1)
        self.assertEqual(progress["remaining"], 2)

    def test_change_view_paginates_and_searches_local_enrichment_gaps(self) -> None:
        self.export_path.write_text(
            '{"id":101,"original_title":"Synthetic Film"}\n'
            '{"id":102,"original_title":"Not Yet Enriched"}\n'
            '{"id":104,"original_title":"Also Not Yet Enriched"}\n',
            encoding="utf-8",
        )
        store = CatalogStore(self.database_path)
        try:
            store.store_movie(
                {
                    "id": 999,
                    "title": "Absent From Export",
                    "genres": [],
                    "keywords": {"keywords": []},
                    "credits": {"cast": [], "crew": []},
                }
            )
        finally:
            store.close()

        missing_enrichment = self.get_json(
            "/api/changes?" + urlencode(
                {
                    "scope": "enrichment",
                    "kind": "not_enriched",
                    "q": "102",
                    "pageSize": 1,
                }
            )
        )
        self.assertEqual(missing_enrichment["total"], 1)
        self.assertEqual(missing_enrichment["results"][0]["tmdb_id"], 102)
        self.assertEqual(missing_enrichment["results"][0]["title"], "Not Yet Enriched")
        self.assertEqual(missing_enrichment["pageSize"], 1)

        second_page = self.get_json(
            "/api/changes?"
            + urlencode(
                {
                    "scope": "enrichment",
                    "kind": "not_enriched",
                    "page": 2,
                    "pageSize": 1,
                }
            )
        )
        self.assertEqual(second_page["total"], 2)
        self.assertEqual(second_page["results"][0]["tmdb_id"], 104)

        missing_snapshot = self.get_json(
            "/api/changes?" + urlencode(
                {"scope": "enrichment", "kind": "missing_from_snapshot"}
            )
        )
        self.assertEqual(missing_snapshot["total"], 1)
        self.assertEqual(missing_snapshot["results"][0]["tmdb_id"], 999)

    def test_change_view_rejects_unknown_scope_or_category(self) -> None:
        with self.assertRaises(HTTPError) as response:
            urlopen(
                f"{self.base_url}/api/changes?scope=unknown&kind=added",
                timeout=3,
            )
        self.assertEqual(response.exception.code, 400)

    def test_invalid_export_is_reported_by_progress_endpoint(self) -> None:
        self.export_path.write_text('{"id":true}\n', encoding="utf-8")

        with self.assertRaises(HTTPError) as response:
            urlopen(f"{self.base_url}/api/overview", timeout=3)

        self.assertEqual(response.exception.code, 500)
        self.assertIn("Unable to calculate ingestion progress", response.exception.read().decode())

    def test_daily_export_refresh_endpoint_starts_without_browser_credentials(self) -> None:
        finished = threading.Event()

        def finish_refresh(server: DashboardServer) -> None:
            with server.ingestion_lock:
                server.export_refresh["status"] = "completed"
            finished.set()

        with patch.object(
            DashboardServer, "_run_export_refresh", autospec=True, side_effect=finish_refresh
        ):
            request = Request(
                f"{self.base_url}/api/export/refresh",
                data=b"",
                headers={"Origin": self.base_url},
                method="POST",
            )
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 202)
            self.assertTrue(finished.wait(2))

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
        self.assertEqual(self.server.progress_snapshot()["remaining"], 2)

        added = self.get_json(
            "/api/changes?"
            + urlencode({"scope": "snapshot", "kind": "added", "q": "New Daily"})
        )
        self.assertEqual(added["total"], 1)
        self.assertEqual(added["results"][0]["tmdb_id"], 103)
        self.assertEqual(added["results"][0]["title"], "New Daily Movie")

        removed = self.get_json(
            "/api/changes?" + urlencode({"scope": "snapshot", "kind": "removed"})
        )
        self.assertEqual(removed["total"], 1)
        self.assertEqual(removed["results"][0]["tmdb_id"], 104)
        self.assertEqual(removed["results"][0]["title"], "Removed Daily Movie")

        restarted = DashboardServer(
            ("127.0.0.1", 0),
            self.database_path,
            export_directory=export_directory,
        )
        try:
            self.assertEqual(restarted.export_path, current_path)
            saved_comparison = restarted.snapshot_comparison()
            self.assertIsNotNone(saved_comparison)
            self.assertEqual(saved_comparison["removed"], 1)
        finally:
            restarted.server_close()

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

    def test_rejects_batches_larger_than_one_hundred(self) -> None:
        request = Request(
            f"{self.base_url}/api/ingestion/start",
            data=b'{"limit":101}',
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


if __name__ == "__main__":
    unittest.main()
