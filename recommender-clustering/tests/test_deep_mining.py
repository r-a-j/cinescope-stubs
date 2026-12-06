"""Comprehensive tests for deep mining, external joins, smarter DS eligibility, and full-catalog recommender upgrades."""

from __future__ import annotations

import gzip
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from recommender_clustering.catalog_store import CatalogStore
from recommender_clustering.clustering import build_catalog_feature_space
from recommender_clustering.dashboard import DashboardServer
from recommender_clustering.deep_mining import (
    compute_popularity_momentum,
    mine_collection_details,
    mine_deep_pages,
    mine_person_details,
    mine_tv_seasons,
    mine_wikidata_metadata,
    reindex_local_raw_payloads,
    sync_imdb_datasets,
)
from recommender_clustering.models import compute_blended_rating, evaluate_ds_eligibility
from recommender_clustering.recommender import (
    recommend_by_vibe_or_cluster,
    recommend_similar_items,
)
from recommender_clustering.tmdb_ingest import TmdbClient


class SmartEligibilityAndBlendingTests(unittest.TestCase):
    def test_imdb_votes_and_rich_metadata_rescue_low_tmdb_vote_titles(self) -> None:
        # 0 TMDB votes but 500 IMDb votes -> eligible
        self.assertTrue(
            evaluate_ds_eligibility(
                adult=0,
                video=0,
                status="Released",
                overview="A celebrated classic regional film with deep thematic resonance.",
                vote_count=0,
                media_type="movie",
                imdb_votes=500,
            )
        )
        # 1 TMDB vote + rich synopsis + IMDb + genres -> eligible
        self.assertTrue(
            evaluate_ds_eligibility(
                adult=0,
                video=0,
                status="Released",
                overview="An acclaimed indie drama exploring memory and family across generations.",
                vote_count=1,
                media_type="movie",
                has_imdb=True,
                genre_count=2,
            )
        )
        # 0 votes, short stub overview -> still excluded
        self.assertFalse(
            evaluate_ds_eligibility(
                adult=0,
                video=0,
                status="Released",
                overview="Short.",
                vote_count=0,
                media_type="movie",
            )
        )
        # Adult always excluded regardless of IMDb votes
        self.assertFalse(
            evaluate_ds_eligibility(
                adult=1,
                video=0,
                status="Released",
                overview="A very long overview with plenty of text for testing exclusion.",
                vote_count=100,
                media_type="movie",
                imdb_votes=50000,
            )
        )

    def test_blended_rating_combines_tmdb_and_imdb(self) -> None:
        blended = compute_blended_rating(7.0, 50, 8.2, 10000)
        self.assertIsNotNone(blended)
        assert blended is not None
        self.assertGreater(blended, 7.4)
        self.assertLess(blended, 8.2)


class DeepMiningPipelinesTests(unittest.TestCase):
    def _seed_sample_db(self, db_path: Path) -> None:
        store = CatalogStore(db_path)
        try:
            store.store_movie(
                {
                    "id": 1001,
                    "title": "Chrono Drift",
                    "overview": "A physicist discovers a recursive loop in a quiet coastal observatory.",
                    "release_date": "2024-05-10",
                    "runtime": 118,
                    "original_language": "en",
                    "popularity": 45.0,
                    "vote_average": 7.8,
                    "vote_count": 200,
                    "status": "Released",
                    "adult": False,
                    "video": False,
                    "poster_path": "/chrono.jpg",
                    "external_ids": {"imdb_id": "tt1001001", "wikidata_id": "Q1001"},
                    "belongs_to_collection": {"id": 500, "name": "Chrono Saga"},
                    "genres": [{"id": 878, "name": "Science Fiction"}, {"id": 9648, "name": "Mystery"}],
                    "keywords": {"keywords": [{"id": 1, "name": "time loop"}]},
                    "credits": {
                        "cast": [{"id": 701, "name": "Elena Vance", "credit_id": "c1", "order": 0}],
                        "crew": [{"id": 702, "name": "Marcus Cole", "credit_id": "d1", "job": "Director", "department": "Directing"}],
                    },
                    "watch/providers": {
                        "results": {
                            "DE": {
                                "flatrate": [{"provider_id": 8, "provider_name": "Netflix", "display_priority": 1}]
                            }
                        }
                    },
                    "videos": {"results": [{"id": "v1", "key": "abc", "name": "Trailer", "site": "YouTube", "type": "Trailer"}]},
                    "lists": {
                        "page": 1,
                        "total_pages": 2,
                        "results": [{"id": "L1", "name": "Mind Bending Sci-Fi", "item_count": 40}],
                    },
                    "translations": {
                        "translations": [
                            {"iso_639_1": "de", "iso_3166_1": "DE", "english_name": "German", "data": {"title": "Chrono Drift DE", "overview": "Ein Physiker entdeckt eine Zeitschleife."}}
                        ]
                    },
                    "images": {
                        "posters": [{"file_path": "/p1.jpg", "iso_639_1": "en", "width": 1000, "height": 1500}],
                        "backdrops": [{"file_path": "/b1.jpg", "iso_639_1": None, "width": 1920, "height": 1080}],
                        "logos": [],
                    },
                    "recommendations": {"page": 1, "total_pages": 2, "results": []},
                    "reviews": {"page": 1, "total_pages": 1, "results": []},
                }
            )
            store.store_movie(
                {
                    "id": 1002,
                    "title": "Echoes of Tomorrow",
                    "overview": "A detective investigates temporal anomalies in a sleepy mountain town.",
                    "release_date": "2023-11-01",
                    "runtime": 110,
                    "original_language": "en",
                    "popularity": 12.0,
                    "vote_average": 7.4,
                    "vote_count": 0,  # Low TMDB votes, rescued by IMDb sync!
                    "status": "Released",
                    "adult": False,
                    "video": False,
                    "external_ids": {"imdb_id": "tt1001002", "wikidata_id": "Q1002"},
                    "genres": [{"id": 878, "name": "Science Fiction"}, {"id": 9648, "name": "Mystery"}],
                    "keywords": {"keywords": [{"id": 1, "name": "time loop"}]},
                    "lists": {
                        "page": 1,
                        "total_pages": 1,
                        "results": [{"id": "L1", "name": "Mind Bending Sci-Fi", "item_count": 40}],
                    },
                }
            )
            store.store_tv(
                {
                    "id": 2001,
                    "name": "Orbital Watch",
                    "overview": "Crew aboard a deep space beacon track strange signals.",
                    "first_air_date": "2022-02-02",
                    "original_language": "en",
                    "popularity": 30.0,
                    "vote_average": 8.1,
                    "vote_count": 120,
                    "status": "Returning Series",
                    "adult": False,
                    "number_of_seasons": 2,
                    "number_of_episodes": 16,
                    "external_ids": {"imdb_id": "tt2001001", "wikidata_id": "Q2001"},
                    "genres": [{"id": 10765, "name": "Sci-Fi & Fantasy"}],
                    "aggregate_credits": {
                        "cast": [
                            {"id": 800 + i, "name": f"Actor {i}", "order": i, "roles": [{"credit_id": f"tc{i}", "character": f"Role {i}"}]}
                            for i in range(75)
                        ],
                        "crew": [],
                    },
                }
            )
        finally:
            store.close()

    def test_normalization_and_all_resumable_miners(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "catalog.sqlite3"
            exports_dir = root / "exports"
            exports_dir.mkdir()
            self._seed_sample_db(db_path)

            # 1. Verify initial normalized lists/translations/images + deep TV aggregate_credits (>60)
            store = CatalogStore(db_path)
            try:
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM media_lists").fetchone()[0], 2)
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM media_translations").fetchone()[0], 1)
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM media_images").fetchone()[0], 2)
                tv_credits = store.connection.execute(
                    "SELECT COUNT(*) FROM media_credits WHERE media_type = 'tv' AND tmdb_id = 2001"
                ).fetchone()[0]
                self.assertEqual(tv_credits, 75)
            finally:
                store.close()

            # 2. Test IMDb TSV offline sync & ds_eligible upgrade for movie 1002
            tsv_path = exports_dir / "title.ratings.tsv.gz"
            with gzip.open(tsv_path, "wt", encoding="utf-8") as fh:
                fh.write("tconst\taverageRating\tnumVotes\n")
                fh.write("tt1001001\t8.0\t12000\n")
                fh.write("tt1001002\t7.9\t850\n")
                fh.write("tt9999999\t5.0\t10\n")

            imdb_stats = sync_imdb_datasets(db_path, exports_dir, force_download=False)
            self.assertEqual(imdb_stats["stored"], 2)
            self.assertEqual(imdb_stats["matchedCatalog"], 2)

            conn = sqlite3.connect(db_path)
            try:
                ds_1002 = conn.execute(
                    "SELECT ds_eligible FROM media_catalog WHERE media_type='movie' AND tmdb_id=1002"
                ).fetchone()[0]
                self.assertEqual(ds_1002, 1)
            finally:
                conn.close()

            # 3. Test Wikidata batch mining + resumability
            class _FakeResp:
                def __init__(self, payload: dict) -> None:
                    self._raw = json.dumps(payload).encode("utf-8")

                def read(self) -> bytes:
                    return self._raw

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def fake_wd_opener(_req, timeout=30):
                return _FakeResp(
                    {
                        "entities": {
                            "Q1001": {
                                "claims": {
                                    "P166": [{"mainsnak": {"datavalue": {"value": {"id": "Q102427"}}}}],
                                    "P1258": [{"mainsnak": {"datavalue": {"value": "m/chrono_drift"}}}],
                                    "P6127": [{"mainsnak": {"datavalue": {"value": "chrono-drift"}}}],
                                }
                            },
                            "Q1002": {"claims": {}},
                            "Q2001": {"missing": ""},
                        }
                    }
                )

            wd1 = mine_wikidata_metadata(db_path, opener=fake_wd_opener, requests_per_second=10.0)
            self.assertEqual(wd1["stored"], 2)
            self.assertEqual(wd1["notFound"], 1)
            # Second run should process 0 (resumable!)
            wd2 = mine_wikidata_metadata(db_path, opener=fake_wd_opener, requests_per_second=10.0)
            self.assertEqual(wd2["processed"], 0)

            # 4. Test Deep Pages 2-5 mining + resumability
            def fake_subresource(_self, media_type, tmdb_id, subresource, page, language="en-US"):
                if subresource == "lists" and page == 2:
                    return {"results": [{"id": "L2", "name": "Time Loop Classics", "item_count": 15}]}
                if subresource == "recommendations" and page == 2:
                    return {"results": [{"id": 1002, "media_type": "movie", "title": "Echoes of Tomorrow", "popularity": 12.0, "vote_average": 7.4}]}
                return {"results": []}

            with patch.object(TmdbClient, "fetch_subresource_page", fake_subresource):
                dp1 = mine_deep_pages(db_path, "test-token", max_pages=3, requests_per_second=20)
                self.assertEqual(dp1["stored"], 1)
                dp2 = mine_deep_pages(db_path, "test-token", max_pages=3, requests_per_second=20)
                self.assertEqual(dp2["processed"], 0)

            # 5. Test Collections, People, and TV Seasons mining + resumability
            with patch.object(
                TmdbClient,
                "fetch_collection",
                lambda _s, cid, language="en-US": {"id": cid, "name": "Chrono Saga", "overview": "All Chrono films", "parts": [{"id": 1001, "title": "Chrono Drift"}]},
            ):
                col1 = mine_collection_details(db_path, "test-token", requests_per_second=20)
                self.assertEqual(col1["stored"], 1)
                col2 = mine_collection_details(db_path, "test-token", requests_per_second=20)
                self.assertEqual(col2["processed"], 0)

            with patch.object(
                TmdbClient,
                "fetch_person",
                lambda _s, pid, language="en-US": {"id": pid, "name": f"Person {pid}", "biography": "Award-winning artist.", "birthday": "1980-01-01"},
            ):
                ppl1 = mine_person_details(db_path, "test-token", limit=2, requests_per_second=20)
                self.assertEqual(ppl1["stored"], 2)

            with patch.object(
                TmdbClient,
                "fetch_tv_season",
                lambda _s, tid, snum, language="en-US": {
                    "season_number": snum,
                    "name": f"Season {snum}",
                    "episodes": [
                        {"episode_number": 1, "name": "Pilot", "vote_average": 8.4, "vote_count": 50, "runtime": 48},
                        {"episode_number": 2, "name": "Signal", "vote_average": 8.6, "vote_count": 45, "runtime": 46},
                    ],
                },
            ):
                tv1 = mine_tv_seasons(db_path, "test-token", requests_per_second=20)
                self.assertEqual(tv1["stored"], 2)
                self.assertEqual(tv1["episodesStored"], 4)
                tv2 = mine_tv_seasons(db_path, "test-token", requests_per_second=20)
                self.assertEqual(tv2["processed"], 0)

            # 6. Test Popularity Momentum from consecutive daily export snapshots
            for fname, pop_1001 in (("movie_ids_12_04_2026.json.gz", 10.0), ("movie_ids_12_05_2026.json.gz", 45.0)):
                with gzip.open(exports_dir / fname, "wt", encoding="utf-8") as fh:
                    fh.write(json.dumps({"id": 1001, "original_title": "Chrono Drift", "popularity": pop_1001, "adult": False}) + "\n")
                    fh.write(json.dumps({"id": 1002, "original_title": "Echoes of Tomorrow", "popularity": 12.0, "adult": False}) + "\n")

            mom = compute_popularity_momentum(db_path, exports_dir)
            self.assertEqual(mom["stored"], 2)
            self.assertEqual(mom["latestDate"], "2026-12-05")

            # 7. Test Local Raw JSON Re-Index
            reidx = reindex_local_raw_payloads(db_path)
            self.assertEqual(reidx["stored"], 3)

            # 8. Test upgraded Feature Space + Region Streaming Filter + List Co-occurrence
            conn = sqlite3.connect(db_path)
            try:
                fspace = build_catalog_feature_space(conn, ds_only=True, include_user_id=None)
                self.assertEqual(len(fspace.items), 3)
                idx_1001 = fspace.key_to_index[("movie", 1001)]
                self.assertEqual(fspace.items[idx_1001].award_count, 1)
                self.assertGreater(fspace.items[idx_1001].popularity_velocity, 4.0)
                self.assertIn("L1", fspace.items[idx_1001].lists)
                self.assertEqual(fspace.items[idx_1001].imdb_rating, 8.0)

                # Region flatrate filter: only 1001 has Netflix in DE, so vibe search with region_flatrate returns only 1001
                vibe_de = recommend_by_vibe_or_cluster(
                    conn, query="time loop", region="DE", availability="region_flatrate"
                )
                self.assertEqual([r["tmdbId"] for r in vibe_de["results"]], [1001])
                self.assertEqual(vibe_de["results"][0]["watchProviders"], ["Netflix"])
                self.assertEqual(vibe_de["results"][0]["awardCount"], 1)

                # Similar items from 1002 should find 1001 (with region_flatrate)
                sim = recommend_similar_items(
                    conn,
                    media_type="movie",
                    tmdb_id=1002,
                    region="DE",
                    availability="region_flatrate",
                )
                self.assertEqual([r["tmdbId"] for r in sim["results"]], [1001])
            finally:
                conn.close()

            # 9. Test Dashboard API endpoints (/api/mining/overview & POST /api/ingestion/start compute_momentum)
            export_file = exports_dir / "movie_ids_12_05_2026.json.gz"
            server = DashboardServer(
                ("127.0.0.1", 0),
                database_path=db_path,
                export_path=export_file,
                env_file=None,
            )
            import threading
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            base_url = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urlopen(f"{base_url}/api/mining/overview", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    ov = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ov["imdbRatings"]["stored"], 2)
                self.assertEqual(ov["collections"]["enriched"], 1)
                self.assertEqual(ov["tvSeasons"]["episodes"], 4)
                self.assertEqual(ov["popularityMomentum"]["tracked"], 2)

                req = Request(
                    f"{base_url}/api/ingestion/start",
                    data=json.dumps({"mode": "compute_momentum", "all": True, "requestsPerSecond": 20}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 202)
                    started = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(started["mode"], "compute_momentum")

                deadline = time.time() + 5.0
                while time.time() < deadline:
                    snap = server.ingestion_snapshot()
                    if snap["status"] not in {"running", "stopping"}:
                        break
                    time.sleep(0.05)
                self.assertEqual(server.ingestion_snapshot()["status"], "completed")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
