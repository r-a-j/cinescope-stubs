import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

import numpy as np

from recommender_clustering.catalog_store import CatalogStore
from recommender_clustering.cinescope_import import parse_cinescope_backup
from recommender_clustering.eval_offline import (
    compute_ranking_metrics,
    open_readonly_sqlite,
    render_markdown_report,
    run_offline_evaluation,
)


def _make_movie(
    tmdb_id: int,
    title: str,
    *,
    overview: str,
    genres: list[dict[str, object]],
    keywords: list[dict[str, object]],
    language: str = "en",
    director: tuple[int, str] | None = None,
    composer: tuple[int, str] | None = None,
    vote_average: float = 7.8,
    vote_count: int = 500,
    popularity: float = 20.0,
    rec_ids: list[int] | None = None,
    list_ids: list[str] | None = None,
) -> dict[str, object]:
    crew: list[dict[str, object]] = []
    if director is not None:
        crew.append(
            {
                "id": director[0],
                "name": director[1],
                "department": "Directing",
                "job": "Director",
                "credit_id": f"dir-{tmdb_id}-{director[0]}",
            }
        )
    if composer is not None:
        crew.append(
            {
                "id": composer[0],
                "name": composer[1],
                "department": "Sound",
                "job": "Original Music Composer",
                "credit_id": f"comp-{tmdb_id}-{composer[0]}",
            }
        )
    return {
        "id": tmdb_id,
        "title": title,
        "original_title": title,
        "overview": overview,
        "tagline": f"{title} tagline",
        "release_date": "2022-05-10",
        "runtime": 124,
        "original_language": language,
        "popularity": popularity,
        "vote_average": vote_average,
        "vote_count": vote_count,
        "adult": False,
        "video": False,
        "status": "Released",
        "poster_path": f"/{tmdb_id}.jpg",
        "genres": genres,
        "keywords": {"keywords": keywords},
        "credits": {
            "cast": [
                {
                    "id": 20_000 + (tmdb_id % 10),
                    "name": f"Lead Actor {tmdb_id % 10}",
                    "credit_id": f"cast-{tmdb_id}",
                    "order": 0,
                }
            ],
            "crew": crew,
        },
        "recommendations": {
            "results": [
                {"id": rid, "title": f"Rec {rid}", "popularity": 15.0, "vote_average": 7.5}
                for rid in (rec_ids or [])
            ]
        },
        "lists": {
            "results": [
                {"id": lid, "name": f"Curated {lid}", "favorite_count": 5, "item_count": 10}
                for lid in (list_ids or [])
            ]
        },
    }


class OfflineEvalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "eval_fixture.sqlite3"
        self._build_fixture_db()

    def _build_fixture_db(self) -> None:
        store = CatalogStore(self.db_path)
        try:
            # Cluster 1: 12 Tamil thriller/music films (ids 1001..1012) sharing composer & themes
            ta_ids = list(range(1001, 1013))
            for tid in ta_ids:
                recs = [x for x in ta_ids if x != tid][:6]
                store.store_movie(
                    _make_movie(
                        tid,
                        f"Chennai Noir {tid}",
                        overview=f"A gripping Tamil neo-noir mystery case {tid} with haunting orchestral score in Chennai.",
                        genres=[{"id": 53, "name": "Thriller"}, {"id": 80, "name": "Crime"}],
                        keywords=[{"id": 501, "name": "neo noir"}, {"id": 502, "name": "detective"}],
                        language="ta",
                        director=(9001, "Vetrimaaran"),
                        composer=(9101, "A. R. Rahman"),
                        vote_average=8.2,
                        vote_count=600,
                        popularity=18.0,
                        rec_ids=recs,
                        list_ids=["L_INDIAN_NOIR"],
                    )
                )

            # Cluster 2: 12 English sci-fi time-loop films (ids 2001..2012)
            en_ids = list(range(2001, 2013))
            for tid in en_ids:
                recs = [x for x in en_ids if x != tid][:6]
                store.store_movie(
                    _make_movie(
                        tid,
                        f"Temporal Drift {tid}",
                        overview=f"A physicist investigates recursive quantum time loop paradox {tid} across parallel orbits.",
                        genres=[{"id": 878, "name": "Sci-Fi"}, {"id": 9648, "name": "Mystery"}],
                        keywords=[{"id": 601, "name": "time loop"}, {"id": 602, "name": "quantum"}],
                        language="en",
                        director=(9002, "Christopher Nolan"),
                        composer=(9102, "Hans Zimmer"),
                        vote_average=8.0,
                        vote_count=700,
                        popularity=22.0,
                        rec_ids=recs,
                        list_ids=["L_SCIFI_LOOP"],
                    )
                )

            # Cluster 3: 24 unrelated high-popularity comedy/romance distractors (ids 3001..3024)
            for idx, tid in enumerate(range(3001, 3025)):
                store.store_movie(
                    _make_movie(
                        tid,
                        f"Sunny Wedding {tid}",
                        overview="Two rival bakers compete in a lighthearted holiday pastry festival.",
                        genres=[{"id": 35, "name": "Comedy"}, {"id": 10749, "name": "Romance"}],
                        keywords=[{"id": 701, "name": "baking"}, {"id": 702, "name": "wedding"}],
                        language="fr" if idx % 2 == 0 else "es",
                        director=(9200 + idx, f"ComDir {idx}"),
                        vote_average=8.6,
                        vote_count=2000,
                        popularity=90.0 + idx,
                        rec_ids=[],
                        list_ids=["L_ROMCOM"],
                    )
                )

            # Build a realistic user watch history of 22 timestamped watched titles
            # spanning both Cluster 1 (11 Tamil noirs) and Cluster 2 (11 Sci-Fi films)
            content = []
            watched_ids = ta_ids[:11] + en_ids[:11]
            for pos, tid in enumerate(watched_ids):
                day = 1 + pos
                content.append(
                    {
                        "id": f"movie_{tid}",
                        "tmdbId": tid,
                        "mediaType": "movie",
                        "lists": ["watched"],
                        "addedAt": f"2026-10-{day:02d}T10:00:00.000Z",
                        "watchedAt": f"2026-10-{day:02d}T20:00:00.000Z",
                        "payload": {
                            "id": tid,
                            "title": f"Title {tid}",
                            "original_language": "ta" if tid < 2000 else "en",
                            "genre_ids": [53, 80] if tid < 2000 else [878, 9648],
                            "vote_average": 8.0,
                        },
                    }
                )
            backup = {
                "version": 1,
                "exportedAt": "2026-11-01T12:00:00.000Z",
                "settings": {"region": "IN", "allowAdultContent": False},
                "discoverPreferences": {"preferredLanguages": ["ta", "en"]},
                "content": content,
            }
            store.import_cinescope_backup(parse_cinescope_backup(backup))
        finally:
            store.close()

    def test_ranking_metrics_exact_hand_calculations(self) -> None:
        # 4 orthonormal embeddings => pairwise cosine similarity = 0 => ILD = 1.0
        emb = np.eye(4, dtype=np.float32)
        ranked = [0, 1, 2, 3]
        relevant = {1, 3}  # hits at rank 1 (pos 2) and rank 3 (pos 4)

        m = compute_ranking_metrics(ranked, relevant, emb)
        expected_dcg = 1.0 / math.log2(3.0) + 1.0 / math.log2(5.0)
        expected_idcg = 1.0 / math.log2(2.0) + 1.0 / math.log2(3.0)
        self.assertAlmostEqual(m["recall_10"], 1.0, places=6)
        self.assertAlmostEqual(m["recall_20"], 1.0, places=6)
        self.assertAlmostEqual(m["ndcg_10"], expected_dcg / expected_idcg, places=6)
        self.assertAlmostEqual(m["hit_rate_10"], 1.0, places=6)
        self.assertAlmostEqual(m["mrr_10"], 0.5, places=6)
        self.assertAlmostEqual(m["ild_10"], 1.0, places=6)

    def test_readonly_connection_blocks_writes(self) -> None:
        conn = open_readonly_sqlite(self.db_path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM media_catalog")
        finally:
            conn.close()

    def test_end_to_end_protocols_zero_leakage_and_reproducible_reports(self) -> None:
        out_dir = Path(self.temp_dir.name) / "eval_out"
        mtime_before = self.db_path.stat().st_mtime_ns
        size_before = self.db_path.stat().st_size

        report1 = run_offline_evaluation(
            self.db_path,
            out_dir=out_dir,
            n_folds=5,
            neg_sample_size=200,
            n_seeds=12,
            min_indian_seeds=6,
            min_targets=5,
            seed=42,
        )
        report2 = run_offline_evaluation(
            self.db_path,
            out_dir=None,
            n_folds=5,
            neg_sample_size=200,
            n_seeds=12,
            min_indian_seeds=6,
            min_targets=5,
            seed=42,
        )

        # Database file was never mutated
        self.assertEqual(self.db_path.stat().st_mtime_ns, mtime_before)
        self.assertEqual(self.db_path.stat().st_size, size_before)

        # Protocol A: both 5-fold CV and temporal 80/20 ran, deterministic across runs
        pa = report1["protocol_a"]
        self.assertTrue(pa["available"])
        self.assertEqual(pa["watched_eligible_count"], 22)
        self.assertIsNotNone(pa["temporal_80_20"])
        self.assertIn("hybrid_no_lists", pa["cv_5fold"]["variants"])
        self.assertEqual(
            pa["cv_5fold"]["variants"]["hybrid_full_mmr"]["ndcg_10"],
            report2["protocol_a"]["cv_5fold"]["variants"]["hybrid_full_mmr"]["ndcg_10"],
        )
        # Personalized multi-view should strictly beat high-popularity romcom distractors
        self.assertGreater(
            pa["cv_5fold"]["variants"]["hybrid_no_mmr"]["ndcg_10"],
            pa["cv_5fold"]["variants"]["popularity_quality"]["ndcg_10"],
        )

        # Protocol B: zero-leakage retrieval over overall + Indian cinema slice
        pb = report1["protocol_b"]
        self.assertTrue(pb["available"])
        self.assertTrue(pb["graph_score_disabled"])
        self.assertEqual(pb["n_seeds"], 12)
        self.assertEqual(pb["n_indian_seeds"], 6)
        self.assertGreater(
            pb["overall"]["multi_view_content_hybrid"]["ndcg_10"],
            pb["overall"]["popularity_quality"]["ndcg_10"],
        )
        self.assertGreater(
            pb["indian_slice"]["multi_view_content_hybrid"]["ndcg_10"],
            pb["indian_slice"]["popularity_quality"]["ndcg_10"],
        )

        # JSON and Markdown reports written and valid
        json_path = out_dir / "offline_eval_report.json"
        md_path = out_dir / "offline_eval_report.md"
        self.assertTrue(json_path.is_file())
        self.assertTrue(md_path.is_file())
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["seed"], 42)
        md_text = render_markdown_report(loaded)
        self.assertIn("Protocol A", md_text)
        self.assertIn("Protocol B", md_text)
        self.assertIn("Indian Cinema Slice", md_text)


if __name__ == "__main__":
    unittest.main()
