import unittest
from datetime import date, datetime, timezone

from recommender_clustering import CatalogItem, InteractionEvent, MediaKey, MediaType, SignalType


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
        )

    def test_accepts_valid_metadata_without_retention_deadline(self) -> None:
        item = self.make_item()

        self.assertEqual(item.key, MediaKey(MediaType.MOVIE, 456))
        self.assertEqual(item.genre_ids, (18, 53))
        self.assertEqual(item.retrieved_at, self.retrieved_at)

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


class InteractionEventTests(unittest.TestCase):
    def test_distinct_signals_remain_distinct_for_the_same_title(self) -> None:
        key = MediaKey(MediaType.MOVIE, 789)
        happened_at = datetime(2026, 11, 26, tzinfo=timezone.utc)

        liked = InteractionEvent(key, SignalType.LIKED, happened_at)
        dismissed = InteractionEvent(key, SignalType.DISMISSED, happened_at)

        self.assertNotEqual(liked.signal_type, dismissed.signal_type)
        self.assertNotEqual(liked.event_id, dismissed.event_id)

    def test_rejects_naive_event_timestamp(self) -> None:
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            InteractionEvent(
                MediaKey(MediaType.TV, 789),
                SignalType.MARKED_WATCHED,
                datetime(2026, 11, 26),
            )


if __name__ == "__main__":
    unittest.main()
