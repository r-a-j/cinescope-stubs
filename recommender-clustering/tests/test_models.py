import unittest
from datetime import date, datetime, timezone

from recommender_clustering import (
    CatalogItem,
    ExportKind,
    InteractionEvent,
    MediaKey,
    MediaType,
    SignalType,
    compute_weighted_rating,
    evaluate_ds_eligibility,
)
from recommender_clustering.models import is_spam_title


class MediaKeyTests(unittest.TestCase):
    def test_media_type_disambiguates_identical_tmdb_ids(self) -> None:
        movie_key = MediaKey(MediaType.MOVIE, 123)
        tv_key = MediaKey(MediaType.TV, 123)

        self.assertNotEqual(movie_key, tv_key)

    def test_rejects_non_positive_or_non_integer_tmdb_ids(self) -> None:
        for invalid_id in (0, -1, True, 1.5):
            with self.subTest(invalid_id=invalid_id):
                with self.assertRaises(ValueError):
                    MediaKey(MediaType.MOVIE, invalid_id)

    def test_declares_all_seven_tmdb_daily_export_kinds(self) -> None:
        self.assertEqual(
            {kind.value for kind in ExportKind},
            {
                "movie",
                "tv_series",
                "person",
                "collection",
                "tv_network",
                "keyword",
                "production_company",
            },
        )


class CatalogItemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.retrieved_at = datetime(2026, 11, 26, tzinfo=timezone.utc)

    def make_item(
        self,
        *,
        retrieved_at: datetime | None = None,
        popularity: float = 2.4,
        vote_average: float = 7.5,
        genre_ids: tuple[int, ...] = (18, 53),
    ) -> CatalogItem:
        return CatalogItem(
            key=MediaKey(MediaType.MOVIE, 456),
            title="Synthetic Example",
            retrieved_at=retrieved_at or self.retrieved_at,
            release_date=date(2020, 1, 2),
            original_language="en",
            runtime_minutes=100,
            popularity=popularity,
            vote_average=vote_average,
            vote_count=250,
            genre_ids=genre_ids,
            keyword_ids=(12, 34),
            budget=10_000_000,
            revenue=45_000_000,
        )

    def test_accepts_valid_metadata_without_retention_deadline(self) -> None:
        item = self.make_item()

        self.assertEqual(item.key, MediaKey(MediaType.MOVIE, 456))
        self.assertEqual(item.genre_ids, (18, 53))
        self.assertEqual(item.retrieved_at, self.retrieved_at)
        self.assertEqual(item.budget, 10_000_000)

    def test_rejects_naive_timestamps(self) -> None:
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.make_item(retrieved_at=datetime(2026, 11, 26))

    def test_rejects_vote_average_above_tmdb_scale(self) -> None:
        with self.assertRaisesRegex(ValueError, "vote_average"):
            self.make_item(vote_average=10.1)

    def test_rejects_negative_popularity(self) -> None:
        with self.assertRaisesRegex(ValueError, "popularity"):
            self.make_item(popularity=-1)

    def test_rejects_duplicate_genres(self) -> None:
        with self.assertRaisesRegex(ValueError, "genre_ids"):
            self.make_item(genre_ids=(18, 18))


class ScoringAndEligibilityTests(unittest.TestCase):
    def test_bayesian_weighted_rating_shrinks_single_vote_outliers(self) -> None:
        self.assertIsNone(compute_weighted_rating(0.0, 0))
        one_vote_ten = compute_weighted_rating(10.0, 1, prior_mean=6.7, min_votes=50)
        widely_voted_classic = compute_weighted_rating(8.5, 5000, prior_mean=6.7, min_votes=50)
        self.assertIsNotNone(one_vote_ten)
        self.assertIsNotNone(widely_voted_classic)
        self.assertLess(one_vote_ten, 7.0)
        self.assertGreater(widely_voted_classic, 8.4)

    def test_ds_eligibility_filters_video_compilations_and_stubs(self) -> None:
        self.assertTrue(
            evaluate_ds_eligibility(
                adult=False,
                video=False,
                status="Released",
                overview="Valid overview.",
                vote_count=10,
            )
        )
        self.assertFalse(
            evaluate_ds_eligibility(
                adult=False,
                video=True,
                status="Released",
                overview="Concert DVD.",
                vote_count=100,
            )
        )
        self.assertFalse(
            evaluate_ds_eligibility(
                adult=False,
                video=False,
                status="Rumored",
                overview="Future rumor.",
                vote_count=20,
            )
        )
        self.assertFalse(
            evaluate_ds_eligibility(
                adult=False,
                video=False,
                status="Released",
                overview="   ",
                vote_count=20,
            )
        )

    def test_ds_eligibility_uses_media_specific_status_and_tv_metadata(self) -> None:
        valid = {
            "adult": False,
            "video": False,
            "overview": "Valid overview.",
            "vote_count": 10,
        }
        self.assertFalse(
            evaluate_ds_eligibility(**valid, status="Canceled", media_type="movie")
        )
        self.assertTrue(
            evaluate_ds_eligibility(
                **valid,
                status="Canceled",
                media_type="tv",
                tv_type="Scripted",
                number_of_episodes=8,
            )
        )
        for tv_type, episodes in (("Video", 12), ("Scripted", 0)):
            with self.subTest(tv_type=tv_type, episodes=episodes):
                self.assertFalse(
                    evaluate_ds_eligibility(
                        **valid,
                        status="Ended",
                        media_type="tv",
                        tv_type=tv_type,
                        number_of_episodes=episodes,
                    )
                )
        self.assertFalse(
            evaluate_ds_eligibility(
                **valid, status="Released", media_type="tv", number_of_episodes=10
            )
        )


class InteractionEventTests(unittest.TestCase):
    def test_distinct_signals_remain_distinct_for_the_same_title(self) -> None:
        key = MediaKey(MediaType.MOVIE, 789)
        happened_at = datetime(2026, 11, 26, tzinfo=timezone.utc)

        liked = InteractionEvent(key, SignalType.LIKED, happened_at)
        dismissed = InteractionEvent(key, SignalType.DISMISSED, happened_at)

        self.assertNotEqual(liked.signal_type, dismissed.signal_type)
        self.assertNotEqual(liked.event_id, dismissed.event_id)
        self.assertEqual(liked.user_id, "local")

    def test_rejects_naive_event_timestamp(self) -> None:
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            InteractionEvent(
                MediaKey(MediaType.TV, 789),
                SignalType.MARKED_WATCHED,
                datetime(2026, 11, 26),
            )


class SpamTitleFilterTests(unittest.TestCase):
    def test_detects_tmdb_seo_spam_without_false_positives(self) -> None:
        self.assertTrue(is_spam_title("[[~#Quick@Guide]]©Does Priceline Work 24/7?", vote_count=0))
        self.assertTrue(is_spam_title("+𝟏.(800).228.2760 WestJet Airlines YKA Terminal", vote_count=0))
        self.assertTrue(is_spam_title("✈ FAQ'S~GuiDe™]] 🐾*How to Speak Directly with At Aegean Airlines Representative", vote_count=0))
        self.assertFalse(is_spam_title("1-800-Hot-Nite", vote_count=12))
        self.assertFalse(is_spam_title("Customer Service From Hell", vote_count=0))
        self.assertFalse(is_spam_title("王立群读《史记》", vote_count=0))

    def test_purge_spam_content_removes_and_marks_rejected(self) -> None:
        import tempfile
        from pathlib import Path
        from recommender_clustering.catalog_store import CatalogStore

        with tempfile.TemporaryDirectory() as tmp:
            store = CatalogStore(Path(tmp) / "test.sqlite3")
            try:
                store.store_movie({"id": 100, "title": "Real Film", "vote_count": 5, "adult": False})
                with store._write_tx():
                    store.connection.execute(
                        "INSERT INTO media_catalog (media_type, tmdb_id, title, vote_count, adult, fetched_at) VALUES ('movie', 1871634, '[[~#Quick@Guide]]©Does Priceline Work 24/7?', 0, 0, '2026-12-09T00:00:00+00:00')"
                    )
                removed = store.purge_spam_content()
                self.assertEqual(removed, 1)
                self.assertIsNone(
                    store.connection.execute(
                        "SELECT 1 FROM media_catalog WHERE media_type='movie' AND tmdb_id=1871634"
                    ).fetchone()
                )
                st = store.connection.execute(
                    "SELECT status FROM ingestion_state WHERE media_type='movie' AND tmdb_id=1871634"
                ).fetchone()
                self.assertEqual(st[0], "rejected")
                self.assertIsNotNone(
                    store.connection.execute(
                        "SELECT 1 FROM media_catalog WHERE media_type='movie' AND tmdb_id=100"
                    ).fetchone()
                )
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
