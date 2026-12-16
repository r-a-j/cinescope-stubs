import gzip
import json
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
from recommender_clustering.cinescope_import import parse_cinescope_backup
from recommender_clustering.clustering import get_cluster_map_snapshot, run_catalog_clustering
from recommender_clustering.dashboard import ALL_SEVEN_EXPORT_KINDS, DashboardServer
from recommender_clustering.models import ExportKind
from recommender_clustering.recommender import (
    recommend_by_vibe_or_cluster,
    recommend_for_user,
    recommend_similar_items,
)
from recommender_clustering.tmdb_exports import daily_export_path
from recommender_clustering.tmdb_ingest import hydrate_user_library, iter_export_records


def sample_tv_payload(
    tmdb_id: int = 95396,
    name: str = "Severance",
    overview: str = "Employees undergo a surgical procedure separating work and personal memories in a dystopian mystery.",
    genres: list[dict[str, object]] | None = None,
    keywords: list[dict[str, object]] | None = None,
    lang: str = "en",
) -> dict[str, object]:
    return {
        "id": tmdb_id,
        "name": name,
        "original_name": name,
        "overview": overview,
        "first_air_date": "2022-02-17",
        "episode_run_time": [],
        "last_episode_to_air": {"runtime": 52},
        "original_language": lang,
        "origin_country": ["US"],
        "popularity": 64.5,
        "vote_average": 8.4,
        "vote_count": 1800,
        "adult": False,
        "status": "Returning Series",
        "type": "Scripted",
        "in_production": True,
        "number_of_seasons": 2,
        "number_of_episodes": 19,
        "poster_path": "/severance.jpg",
        "genres": genres or [{"id": 10765, "name": "Sci-Fi & Fantasy"}, {"id": 9648, "name": "Mystery"}],
        "keywords": {
            "results": keywords
            or [{"id": 456, "name": "dystopia"}, {"id": 457, "name": "corporate conspiracy"}]
        },
        "created_by": [{"id": 5001, "name": "Dan Erickson", "credit_id": "creator-1"}],
        "aggregate_credits": {
            "cast": [
                {
                    "id": 36801,
                    "name": "Adam Scott",
                    "order": 0,
                    "popularity": 25.4,
                    "roles": [{"credit_id": "role-1", "character": "Mark Scout", "episode_count": 19}],
                }
            ],
            "crew": [
                {
                    "id": 7399,
                    "name": "Ben Stiller",
                    "department": "Directing",
                    "jobs": [{"credit_id": "job-1", "job": "Director", "episode_count": 11}],
                }
            ],
        },
        "networks": [{"id": 2552, "name": "Apple TV+", "origin_country": "US"}],
        "content_ratings": {"results": [{"iso_3166_1": "DE", "rating": "16"}, {"iso_3166_1": "US", "rating": "TV-MA"}]},
        "watch/providers": {
            "results": {
                "DE": {
                    "flatrate": [{"provider_id": 350, "provider_name": "Apple TV Plus", "display_priority": 1}]
                }
            }
        },
        "recommendations": {
            "results": [{"id": 70523, "media_type": "tv", "name": "Dark", "vote_average": 8.4}]
        },
    }


def sample_movie_payload(
    tmdb_id: int,
    title: str,
    overview: str,
    genres: list[dict[str, object]],
    keywords: list[dict[str, object]],
    *,
    lang: str = "en",
    director_id: int = 9001,
    director_name: str = "Test Auteur",
    actor_id: int = 8001,
    actor_name: str = "Lead Star",
    collection: dict[str, object] | None = None,
    adult: bool = False,
) -> dict[str, object]:
    return {
        "id": tmdb_id,
        "title": title,
        "original_title": title,
        "overview": overview,
        "release_date": "2023-06-10",
        "runtime": 128,
        "original_language": lang,
        "origin_country": ["IN" if lang in {"hi", "ta", "ml"} else "US"],
        "popularity": 38.0,
        "vote_average": 8.1,
        "vote_count": 900,
        "adult": adult,
        "video": False,
        "status": "Released",
        "belongs_to_collection": collection,
        "genres": genres,
        "keywords": {"keywords": keywords},
        "credits": {
            "cast": [
                {
                    "id": actor_id,
                    "name": actor_name,
                    "credit_id": f"cast-{tmdb_id}-{actor_id}",
                    "character": "Protagonist",
                    "order": 0,
                }
            ],
            "crew": [
                {
                    "id": director_id,
                    "name": director_name,
                    "credit_id": f"dir-{tmdb_id}-{director_id}",
                    "department": "Directing",
                    "job": "Director",
                }
            ],
        },
    }


def sample_cinescope_backup() -> dict[str, object]:
    return {
        "version": 1,
        "app": "CineScope",
        "appVersion": "2.0.1",
        "exportedAt": "2026-11-06T08:49:08.589Z",
        "settings": {
            "id": "user_preferences",
            "allowAdultContent": False,
            "theme": "dark",
            "region": "DE",
            "isManualRegion": False,
            "appTourCompleted": True,
        },
        "discoverPreferences": {
            "preferredLanguages": ["hi", "ta", "en"],
            "favoriteGenres": ["thriller", "scifi"],
            "favoriteVibes": ["mind-benders"],
            "hideWatchedInDiscover": True,
        },
        "content": [
            {
                "id": "movie_1118224",
                "tmdbId": 1118224,
                "mediaType": "movie",
                "lists": ["watched"],
                "addedAt": "2026-10-20T10:00:00.000Z",
                "watchedAt": "2026-10-22T20:00:00.000Z",
                "userRating": 9.0,
                "reaction": "loved",
                "payload": {
                    "id": 1118224,
                    "title": "Maharaja",
                    "original_language": "ta",
                    "release_date": "2024-06-14",
                    "vote_average": 8.2,
                    "genre_ids": [80, 53],
                    "isWatchlist": True,
                    "character": "Maharaja",
                    "credit_id": "credit_vs_1",
                },
            },
            {
                "id": "movie_27205",
                "tmdbId": 27205,
                "mediaType": "movie",
                "lists": ["watchlist"],
                "addedAt": "2026-11-01T12:00:00.000Z",
                "payload": {
                    "id": 27205,
                    "title": "Inception",
                    "original_language": "en",
                    "release_date": "2010-07-15",
                    "vote_average": 8.4,
                    "genre_ids": [878, 53],
                    "matchPercent": 92,
                    "matchReason": "Mind-bending sci-fi architecture",
                },
            },
            {
                "id": "tv_249765",
                "tmdbId": 249765,
                "mediaType": "tv",
                "lists": ["watchlist"],
                "addedAt": "2026-10-15T09:00:00.000Z",
                "payload": {
                    "id": 249765,
                    "name": "Matka King",
                    "original_language": "hi",
                    "first_air_date": "2026-05-01",
                    "vote_average": 7.9,
                    "genre_ids": [80, 18],
                },
            },
            {
                "id": "tv_58474",
                "tmdbId": 58474,
                "mediaType": "tv",
                "lists": ["watchlist"],
                "addedAt": "2026-08-01T09:00:00.000Z",
                "payload": {
                    "id": 58474,
                    "name": "Stalled Show",
                    "original_language": "en",
                    "first_air_date": "2014-03-09",
                    "genre_ids": [99],
                },
            },
            {
                "id": "person_1123766",
                "tmdbId": 1123766,
                "mediaType": "person",
                "lists": ["favorite"],
                "addedAt": "2026-10-18T11:00:00.000Z",
                "payload": {
                    "id": 1123766,
                    "name": "Vijay Sethupathi",
                    "known_for_department": "Acting",
                    "credit_ids": ["movie_1118224"],
                },
            },
            {
                "id": "universe_mcu",
                "tmdbId": 1551266981,
                "mediaType": "movie",
                "lists": ["franchise", "universe"],
                "addedAt": "2026-10-10T08:00:00.000Z",
                "payload": {
                    "id": "universe_mcu",
                    "name": "Marvel Cinematic Universe",
                    "isUniverse": True,
                    "parts": [
                        {"id": 1726, "mediaType": "movie", "title": "Iron Man", "importance": "essential"}
                    ],
                },
            },
            {
                "id": "franchise_1061726",
                "tmdbId": 1061726,
                "mediaType": "movie",
                "lists": ["franchise"],
                "addedAt": "2026-10-11T08:00:00.000Z",
                "payload": {
                    "id": 1061726,
                    "name": "Blacked Raw Collection",
                    "parts": [{"id": 999991, "title": "Explicit Adult Entry", "adult": True}],
                },
            },
        ],
        "tvProgress": [
            {
                "id": "tv_249765",
                "tmdbId": 249765,
                "seriesTitle": "Matka King",
                "totalSeasons": 1,
                "totalEpisodes": 8,
                "totalReleasedEpisodes": 8,
                "watchedEpisodesCount": 8,
                "watchedEpisodes": [f"s1e{i}" for i in range(1, 9)],
                "lastWatchedAt": 1793000000000,
                "updatedAt": 1793000000000,
            },
            {
                "id": "tv_58474",
                "tmdbId": 58474,
                "seriesTitle": "Stalled Show",
                "totalSeasons": 1,
                "totalEpisodes": 26,
                "totalReleasedEpisodes": 26,
                "watchedEpisodesCount": 1,
                "watchedEpisodes": ["s1e1"],
                "lastWatchedAt": 1785000000000,
                "updatedAt": 1785000000000,
            },
        ],
        "dismissedRecommendations": [
            {"key": "movie_666", "tmdbId": 666, "mediaType": "movie", "title": "Dismissed Movie", "dismissedAt": 1793500000000}
        ],
        "searchHistory": [
            {"query": "time loop mystery", "timestamp": 1793714748689},
        ],
    }


class CinescopeBackupImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        self.store = CatalogStore(self.db_path)
        self.addCleanup(self.store.close)

    def test_separates_universes_excludes_adult_franchises_and_imports_idempotently(self) -> None:
        parsed = parse_cinescope_backup(sample_cinescope_backup())

        # Synthetic universe_mcu (tmdbId=1551266981) and adult franchise_1061726 must NOT enter library_items!
        self.assertEqual(parsed.summary["moviesCount"], 2)
        self.assertEqual(parsed.summary["tvCount"], 2)
        self.assertEqual(parsed.summary["favoritePeopleCount"], 1)
        self.assertEqual(parsed.summary["savedUniversesCount"], 1)
        self.assertEqual(parsed.summary["savedFranchisesCount"], 0)
        self.assertEqual(parsed.summary["dismissedCount"], 1)
        self.assertGreaterEqual(parsed.summary["adultFilteredCount"], 1)

        # tv_249765 had lists=['watchlist'] in content, but 8/8 episodes watched in tvProgress -> upgraded to watched!
        lib_states = {
            (item["media_type"], item["tmdb_id"]): item["list_state"]
            for item in parsed.library_items
        }
        self.assertEqual(lib_states[("tv", 249765)], "watched")
        self.assertEqual(lib_states[("movie", 27205)], "watchlist")

        first_import = self.store.import_cinescope_backup(parsed)
        second_import = self.store.import_cinescope_backup(parsed)
        self.assertEqual(first_import["totalLibraryTitles"], 4)
        self.assertEqual(second_import["totalLibraryTitles"], 4)

        event_count = self.store.connection.execute(
            "SELECT COUNT(*) FROM interaction_events"
        ).fetchone()[0]
        # Re-importing the exact same backup must NOT duplicate interaction_events
        self.assertEqual(event_count, len(parsed.events))

        # Verify universe_mcu has NULL collection_id while explicit adult Blacked Raw is strictly excluded
        uni_rows = {
            row[0]: (row[1], row[2], row[3])
            for row in self.store.connection.execute(
                "SELECT entry_id, entry_kind, collection_id, is_adult FROM user_saved_universes"
            )
        }
        self.assertEqual(uni_rows["universe_mcu"], ("universe", None, 0))
        self.assertNotIn("franchise_1061726", uni_rows)

    def test_strictly_excludes_adult_items_even_when_backup_allows_adult(self) -> None:
        backup = sample_cinescope_backup()
        backup["settings"] = {**backup["settings"], "allowAdultContent": True}  # type: ignore[dict-item]
        content = list(backup["content"])  # type: ignore[arg-type]
        content.extend(
            [
                {
                    "id": "movie_990001",
                    "tmdbId": 990001,
                    "mediaType": "movie",
                    "lists": ["watched"],
                    "adult": True,
                    "reaction": "superliked",
                    "addedAt": "2026-11-02T10:00:00.000Z",
                    "payload": {"id": 990001, "title": "Explicit Film", "adult": True, "reaction": "superliked"},
                },
                {
                    "id": "movie_7451",
                    "tmdbId": 7451,
                    "mediaType": "movie",
                    "lists": ["watched"],
                    "reaction": "liked",
                    "addedAt": "2026-11-02T10:30:00.000Z",
                    "payload": {"id": 7451, "title": "xXx", "adult": False, "reaction": "liked"},
                },
                {
                    "id": "tv_990002",
                    "tmdbId": 990002,
                    "mediaType": "tv",
                    "lists": ["watched"],
                    "addedAt": "2026-11-02T11:00:00.000Z",
                    "payload": {"id": 990002, "name": "Mastram Uncensored", "adult": False},
                },
                {
                    "id": "person_990003",
                    "tmdbId": 990003,
                    "mediaType": "person",
                    "lists": ["favorite"],
                    "adult": True,
                    "addedAt": "2026-11-02T12:00:00.000Z",
                    "payload": {"id": 990003, "name": "Adult Performer", "adult": True},
                },
            ]
        )
        backup["content"] = content
        tv_prog = list(backup["tvProgress"])  # type: ignore[arg-type]
        tv_prog.append(
            {
                "id": "tv_990002",
                "tmdbId": 990002,
                "seriesTitle": "Mastram Uncensored",
                "totalSeasons": 1,
                "totalEpisodes": 8,
                "watchedEpisodesCount": 8,
                "watchedEpisodes": ["s1e1"],
                "updatedAt": 1793000000000,
            }
        )
        backup["tvProgress"] = tv_prog
        backup["searchHistory"] = [
            {"query": "Inception", "timestamp": 1793000001000},
            {"query": "Blacked Raw explicit", "timestamp": 1793000002000},
        ]

        parsed = parse_cinescope_backup(backup)
        self.assertFalse(parsed.allow_adult)
        self.assertFalse(parsed.summary["allowAdultContent"])
        self.assertTrue(parsed.summary["backupAllowAdultContent"])
        self.assertGreaterEqual(parsed.summary["adultFilteredCount"], 5)
        self.assertEqual([h["query"] for h in parsed.search_history], ["Inception"])

        self.store.import_cinescope_backup(parsed)
        lib_ids = {
            row[0]
            for row in self.store.connection.execute("SELECT tmdb_id FROM user_media_library")
        }
        self.assertIn(7451, lib_ids)
        self.assertNotIn(990001, lib_ids)
        self.assertNotIn(990002, lib_ids)
        prog_ids = {
            row[0]
            for row in self.store.connection.execute("SELECT tmdb_id FROM user_tv_progress")
        }
        self.assertNotIn(990002, prog_ids)
        person_ids = {
            row[0]
            for row in self.store.connection.execute("SELECT person_id FROM user_favorite_people")
        }
        self.assertNotIn(990003, person_ids)

    def test_supports_legacy_v1_backup_format(self) -> None:
        legacy = {
            "version": 1,
            "createdAt": "2025-05-01T00:00:00Z",
            "data": {
                "settings": {"allowAdultContent": False, "theme": "dark"},
                "watchlist_contents": [{"contentId": 550, "title": "Fight Club", "isMovie": True}],
                "watched_contents": [{"id": 1396, "name": "Breaking Bad", "isTv": True}],
            },
        }
        parsed = parse_cinescope_backup(legacy)
        self.assertEqual(parsed.format_kind, "legacy")
        self.assertEqual(parsed.summary["moviesCount"], 1)
        self.assertEqual(parsed.summary["tvCount"], 1)


class MultiEntityAndTvIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        self.store = CatalogStore(self.db_path)
        self.addCleanup(self.store.close)

    def test_syncs_all_seven_tmdb_daily_export_kinds(self) -> None:
        samples = {
            ExportKind.MOVIE.value: '{"id":10,"original_title":"Film","popularity":5.1,"video":false}\n',
            ExportKind.TV_SERIES.value: '{"id":20,"original_name":"Series","popularity":12.4}\n',
            ExportKind.PERSON.value: '{"id":30,"name":"Auteur","popularity":9.2}\n',
            ExportKind.COLLECTION.value: '{"id":40,"name":"Trilogy Collection"}\n',
            ExportKind.TV_NETWORK.value: '{"id":50,"name":"HBO"}\n',
            ExportKind.KEYWORD.value: '{"id":60,"name":"time loop"}\n',
            ExportKind.PRODUCTION_COMPANY.value: '{"id":70,"name":"A24"}\n',
        }
        for kind, content in samples.items():
            path = Path(self.temp_dir.name) / f"{kind}.json"
            path.write_text(content, encoding="utf-8")
            count = self.store.sync_export_snapshot(
                kind, iter_export_records(path, kind), path, "2026-11-27"
            )
            self.assertEqual(count, 1)

        snap_count = self.store.connection.execute(
            "SELECT COUNT(*) FROM export_snapshots"
        ).fetchone()[0]
        self.assertEqual(snap_count, 7)

    def test_stores_tv_series_with_aggregate_credits_networks_and_hydrates_user_library(self) -> None:
        self.store.store_tv(sample_tv_payload())
        row = self.store.connection.execute(
            """
            SELECT title, runtime_minutes, number_of_seasons, number_of_episodes, tv_type, ds_eligible
            FROM media_catalog
            WHERE media_type = 'tv' AND tmdb_id = 95396
            """
        ).fetchone()
        self.assertEqual(row, ("Severance", 52, 2, 19, "Scripted", 1))

        # Test user library hydration for both missing Movies and TV Series
        parsed = parse_cinescope_backup(sample_cinescope_backup())
        self.store.import_cinescope_backup(parsed)

        def fake_fetch_movie(_self: object, tid: int, _lang: str = "en-US") -> dict[str, object]:
            return sample_movie_payload(
                tid,
                f"Hydrated Movie {tid}",
                "Suspenseful thriller synopsis.",
                [{"id": 80, "name": "Crime"}, {"id": 53, "name": "Thriller"}],
                [{"id": 1, "name": "investigation"}],
                lang="ta" if tid == 1118224 else "en",
            )

        def fake_fetch_tv(_self: object, tid: int, _lang: str = "en-US") -> dict[str, object]:
            return sample_tv_payload(tmdb_id=tid, name=f"Hydrated TV {tid}")

        with (
            patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie", new=fake_fetch_movie),
            patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_tv", new=fake_fetch_tv),
        ):
            stats = hydrate_user_library(self.db_path, "test-token", requests_per_second=40)

        self.assertEqual(stats["storedMovies"], 2)
        self.assertEqual(stats["storedTv"], 2)
        self.assertEqual(self.store.user_library_hydration_status()["totalMissing"], 0)


class ClusteringAndRecommenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        self.store = CatalogStore(self.db_path)
        self.addCleanup(self.store.close)

        # Cluster A: Sci-Fi Time/Mind Thrillers (Movies + TV)
        for idx, (tid, title) in enumerate(
            [(27205, "Inception"), (157336, "Interstellar"), (577922, "Tenet"), (329865, "Arrival")]
        ):
            self.store.store_movie(
                sample_movie_payload(
                    tid,
                    title,
                    "Mind-bending time paradox, dream layers, quantum dystopia and sci-fi mystery.",
                    [{"id": 878, "name": "Sci-Fi"}, {"id": 53, "name": "Thriller"}],
                    [{"id": 60, "name": "time loop"}, {"id": 61, "name": "paradox"}],
                    director_id=525,
                    director_name="Christopher Nolan",
                    collection={"id": 999, "name": "Inception Saga"} if tid in (27205, 577922) else None,
                )
            )
        self.store.store_tv(sample_tv_payload(95396, "Severance"))
        self.store.store_tv(
            sample_tv_payload(
                70523,
                "Dark",
                "A missing child sets four families on a frantic hunt for answers across a three-generation time loop.",
                keywords=[{"id": 60, "name": "time loop"}, {"id": 61, "name": "paradox"}],
                lang="de",
            )
        )

        # Cluster B: Indian Crime & Suspense Thrillers
        for tid, title, lang in [
            (1118224, "Maharaja", "ta"),
            (244786, "Drishyam", "ml"),
            (781001, "Andhadhun", "hi"),
            (666, "Dismissed Crime Stub", "hi"),
        ]:
            self.store.store_movie(
                sample_movie_payload(
                    tid,
                    title,
                    "A relentless police investigation, revenge plot twist, and dark crime mystery.",
                    [{"id": 80, "name": "Crime"}, {"id": 9648, "name": "Mystery"}, {"id": 53, "name": "Thriller"}],
                    [{"id": 71, "name": "investigation"}, {"id": 72, "name": "plot twist"}],
                    lang=lang,
                    actor_id=1123766,
                    actor_name="Vijay Sethupathi",
                )
            )
        self.store.store_tv(
            sample_tv_payload(
                249765,
                "Matka King",
                "Underworld crime syndicate and high-stakes gambling empire in Mumbai.",
                genres=[{"id": 80, "name": "Crime"}, {"id": 18, "name": "Drama"}],
                keywords=[{"id": 71, "name": "investigation"}, {"id": 73, "name": "underworld"}],
                lang="hi",
            )
        )

        # Explicit 18+ adult movie that must NEVER leak when allowAdultContent=False
        self.store.store_movie(
            sample_movie_payload(
                999991,
                "Explicit Adult Film",
                "Adult content.",
                [{"id": 80, "name": "Crime"}],
                [{"id": 71, "name": "investigation"}],
                adult=True,
            )
        )

    def test_runs_clustering_and_serves_all_three_recommendation_scenarios(self) -> None:
        parsed = parse_cinescope_backup(sample_cinescope_backup())
        self.store.import_cinescope_backup(parsed)

        cluster_res = run_catalog_clustering(
            self.store, media_filter="all", algorithm="hdbscan", min_cluster_size=3
        )
        self.assertGreaterEqual(cluster_res["clusterCount"], 2)
        snap = get_cluster_map_snapshot(self.store.connection)
        self.assertTrue(snap["available"])
        self.assertGreaterEqual(snap["columns"]["count"], 8)
        expected_count = self.store.connection.execute(
            """
            SELECT COUNT(*) FROM media_catalog
            WHERE tmdb_active = 1 AND COALESCE(adult, 0) = 0
            """
        ).fetchone()[0]
        self.assertEqual(snap["columns"]["count"], expected_count)
        self.assertEqual(len(snap["columns"]["z"]), expected_count)
        self.assertNotIn(999991, set(snap["columns"]["tmdbId"]))
        projection_dirty = self.store.connection.execute(
            "SELECT value FROM dashboard_state WHERE key = 'cluster_projection_dirty'"
        ).fetchone()[0]
        self.assertEqual(projection_dirty, "0")

        # Scenario 1: Hybrid Similar Items (excluding same collection by default)
        sim_no_col = recommend_similar_items(
            self.store.connection,
            media_type="movie",
            tmdb_id=27205,
            include_same_collection=False,
        )
        returned_ids = [r["tmdbId"] for r in sim_no_col["results"]]
        self.assertNotIn(577922, returned_ids)  # Same collection excluded!
        self.assertIn(157336, returned_ids)  # Interstellar included!

        # Scenario 2: Personal Recommendations (Discover, Watchlist CineMatch, & Swimlanes)
        rec_discover = recommend_for_user(
            self.store.connection, user_id="local", mode="discover"
        )
        rec_ids = {(r["mediaType"], r["tmdbId"]) for r in rec_discover["results"]}
        self.assertNotIn(("movie", 1118224), rec_ids)  # Already watched
        self.assertNotIn(("movie", 27205), rec_ids)  # Already in watchlist
        self.assertNotIn(("movie", 666), rec_ids)  # Explicitly dismissed!
        self.assertNotIn(("movie", 999991), rec_ids)  # Adult locked!
        self.assertGreater(len(rec_discover["results"]), 0)

        rec_watchlist = recommend_for_user(
            self.store.connection, user_id="local", mode="watchlist"
        )
        self.assertEqual([r["tmdbId"] for r in rec_watchlist["results"]], [27205])

        rec_lanes = recommend_for_user(
            self.store.connection, user_id="local", mode="lanes"
        )
        self.assertGreaterEqual(len(rec_lanes["lanes"]), 1)

        # Scenario 3: Natural-language Vibe Search
        vibe = recommend_by_vibe_or_cluster(
            self.store.connection, query="time loop paradox dystopia"
        )
        self.assertGreater(len(vibe["results"]), 0)
        self.assertIn(vibe["results"][0]["tmdbId"], {27205, 157336, 577922, 329865, 95396, 70523})

    def test_recommendations_exclude_high_vote_ds_ineligible_tv(self) -> None:
        parsed = parse_cinescope_backup(sample_cinescope_backup())
        self.store.import_cinescope_backup(parsed)
        video_series = sample_tv_payload(918273, "High Vote TV Video")
        video_series["type"] = "Video"
        self.store.store_tv(video_series)

        eligible = self.store.connection.execute(
            "SELECT ds_eligible FROM media_catalog WHERE media_type = 'tv' AND tmdb_id = ?",
            (918273,),
        ).fetchone()[0]
        self.assertEqual(eligible, 0)

        personal = recommend_for_user(
            self.store.connection, user_id="local", mode="discover", limit=100
        )
        self.assertNotIn(918273, {item["tmdbId"] for item in personal["results"]})

        similar = recommend_similar_items(
            self.store.connection, media_type="movie", tmdb_id=27205, limit=100
        )
        self.assertNotIn(918273, {item["tmdbId"] for item in similar["results"]})

    def test_failed_projection_preserves_dirty_state_for_retry(self) -> None:
        with self.store.connection:
            self.store.connection.execute(
                "UPDATE dashboard_state SET value = '1' WHERE key = 'cluster_projection_dirty'"
            )

        with patch(
            "recommender_clustering.clustering._project_3d",
            side_effect=RuntimeError("projection failed"),
        ):
            with self.assertRaisesRegex(RuntimeError, "projection failed"):
                run_catalog_clustering(self.store, media_filter="all", algorithm="kmeans")

        dirty = self.store.connection.execute(
            "SELECT value FROM dashboard_state WHERE key = 'cluster_projection_dirty'"
        ).fetchone()[0]
        self.assertEqual(dirty, "1")

    def test_cluster_snapshot_has_no_legacy_point_limit(self) -> None:
        run_id = "uncapped-fixture-run"
        count = 2_601
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connection:
            self.store.connection.execute(
                """
                INSERT INTO cluster_runs (
                    run_id, media_filter, algorithm, item_count, cluster_count,
                    noise_count, parameters_json, clusters_summary_json, created_at
                ) VALUES (?, 'all', 'fixture', ?, 1, 0, '{}', '[]', ?)
                """,
                (run_id, count, now),
            )
            self.store.connection.executemany(
                """
                INSERT INTO media_catalog (media_type, tmdb_id, title, fetched_at)
                VALUES ('movie', ?, ?, ?)
                """,
                [
                    (300_000 + i, f"Uncapped title {i}", now)
                    for i in range(count)
                ],
            )
            self.store.connection.executemany(
                """
                INSERT INTO media_clusters (
                    run_id, media_type, tmdb_id, cluster_id, cluster_label,
                    membership_prob, coord_x, coord_y, coord_z
                ) VALUES (?, 'movie', ?, 0, 'Fixture cluster', 1.0, 0.1, 0.2, 0.3)
                """,
                [(run_id, 300_000 + i) for i in range(count)],
            )

        snapshot = get_cluster_map_snapshot(self.store.connection, max_points=None)
        self.assertEqual(snapshot["columns"]["count"], count)
        self.assertTrue(all(z == 0.3 for z in snapshot["columns"]["z"]))

    def test_shared_composer_and_writer_boost_similarity_and_personal_explanations(self) -> None:
        # Three otherwise identical Tamil dramas: seed + composer match + writer match + neutral control
        def make_drama(
            tid: int,
            title: str,
            crew: list[dict[str, object]],
        ) -> dict[str, object]:
            payload = sample_movie_payload(
                tid,
                title,
                "A coastal town musician confronts family secrets during monsoon season.",
                [{"id": 18, "name": "Drama"}, {"id": 10402, "name": "Music"}],
                [{"id": 801, "name": "coastal town"}, {"id": 802, "name": "family secret"}],
                lang="ta",
            )
            payload["vote_average"] = 8.0
            payload["vote_count"] = 600
            payload["credits"] = {
                "cast": [
                    {
                        "id": 40_000 + tid,
                        "name": f"Actor {tid}",
                        "credit_id": f"cast-{tid}",
                        "order": 0,
                    }
                ],
                "crew": crew,
            }
            return payload

        self.store.store_movie(
            make_drama(
                88101,
                "Seed Symphony",
                [
                    {"id": 50001, "name": "Dir Alpha", "department": "Directing", "job": "Director", "credit_id": "c-d1"},
                    {"id": 51001, "name": "A. R. Rahman", "department": "Sound", "job": "Original Music Composer", "credit_id": "c-m1"},
                    {"id": 52001, "name": "Sujatha Rangarajan", "department": "Writing", "job": "Screenplay", "credit_id": "c-w1"},
                ],
            )
        )
        self.store.store_movie(
            make_drama(
                88102,
                "Composer Twin",
                [
                    {"id": 50002, "name": "Dir Beta", "department": "Directing", "job": "Director", "credit_id": "c-d2"},
                    {"id": 51001, "name": "A. R. Rahman", "department": "Sound", "job": "Original Music Composer", "credit_id": "c-m2"},
                    {"id": 52002, "name": "Writer Beta", "department": "Writing", "job": "Writer", "credit_id": "c-w2"},
                ],
            )
        )
        self.store.store_movie(
            make_drama(
                88103,
                "Writer Twin",
                [
                    {"id": 50003, "name": "Dir Gamma", "department": "Directing", "job": "Director", "credit_id": "c-d3"},
                    {"id": 51003, "name": "Composer Gamma", "department": "Sound", "job": "Original Music Composer", "credit_id": "c-m3"},
                    {"id": 52001, "name": "Sujatha Rangarajan", "department": "Writing", "job": "Writer", "credit_id": "c-w3"},
                ],
            )
        )
        self.store.store_movie(
            make_drama(
                88104,
                "Control Film",
                [
                    {"id": 50004, "name": "Dir Delta", "department": "Directing", "job": "Director", "credit_id": "c-d4"},
                    {"id": 51004, "name": "Composer Delta", "department": "Sound", "job": "Original Music Composer", "credit_id": "c-m4"},
                    {"id": 52004, "name": "Writer Delta", "department": "Writing", "job": "Screenplay", "credit_id": "c-w4"},
                ],
            )
        )

        sim = recommend_similar_items(
            self.store.connection, media_type="movie", tmdb_id=88101, limit=10
        )
        self.assertEqual(sim["seed"]["composers"], ["A. R. Rahman"])
        self.assertEqual(sim["seed"]["writers"], ["Sujatha Rangarajan"])
        by_id = {item["tmdbId"]: item for item in sim["results"]}
        self.assertGreater(by_id[88102]["score"], by_id[88104]["score"])
        self.assertGreater(by_id[88103]["score"], by_id[88104]["score"])
        self.assertIn("Music by A. R. Rahman", by_id[88102]["matchReason"])
        self.assertIn("Written by Sujatha Rangarajan", by_id[88103]["matchReason"])

        # Favorite composer should boost personal ranking and emit composer explanation
        backup = sample_cinescope_backup()
        content = list(backup["content"])  # type: ignore[arg-type]
        content.append(
            {
                "id": "person_51001",
                "tmdbId": 51001,
                "mediaType": "person",
                "lists": ["favorite"],
                "addedAt": "2026-11-01T10:00:00.000Z",
                "reaction": "superliked",
                "payload": {
                    "id": 51001,
                    "name": "A. R. Rahman",
                    "known_for_department": "Sound",
                },
            }
        )
        backup["content"] = content
        self.store.import_cinescope_backup(parse_cinescope_backup(backup))
        personal = recommend_for_user(
            self.store.connection, user_id="local", mode="discover", limit=20
        )
        p_by_id = {item["tmdbId"]: item for item in personal["results"]}
        self.assertIn(88102, p_by_id)
        self.assertIn(88104, p_by_id)
        self.assertGreater(p_by_id[88102]["score"], p_by_id[88104]["score"])
        self.assertIn("Music by favorite composer A. R. Rahman", p_by_id[88102]["matchReason"])


class Phase2DashboardEndpointsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        store = CatalogStore(self.db_path)
        for tid in (101, 102, 103):
            store.store_movie(
                sample_movie_payload(
                    tid,
                    f"Sci-Fi Film {tid}",
                    "Time travel paradox in deep space.",
                    [{"id": 878, "name": "Sci-Fi"}],
                    [{"id": 60, "name": "time loop"}],
                )
            )
        store.store_tv(sample_tv_payload(95396, "Severance"))
        run_catalog_clustering(store, media_filter="all", algorithm="kmeans", n_clusters=2)
        store.close()

        self.export_path = Path(self.temp_dir.name) / "movie_ids.json"
        self.export_path.write_text('{"id":101,"popularity":10.0}\n', encoding="utf-8")
        self.server = DashboardServer(
            ("127.0.0.1", 0), self.db_path, export_path=self.export_path
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def post_json(self, path: str, body: dict[str, object]) -> tuple[int, dict[str, object]]:
        req = Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": self.base_url},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())

    def get_json(self, path: str) -> dict[str, object]:
        with urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            return json.loads(resp.read())

    def wait_for_projection(self, previous_run_id: object = None) -> dict[str, object]:
        deadline = time.monotonic() + 15
        status: dict[str, object] = {}
        while time.monotonic() < deadline:
            status = self.get_json("/api/clusters/status")
            if (
                not status["projectionDirty"]
                and not status["projectionRunning"]
                and (previous_run_id is None or status["runId"] != previous_run_id)
            ):
                return status
            time.sleep(0.05)
        self.fail(f"3D projection did not finish in time: {status}")
        return status

    def test_backup_upload_clustering_tv_detail_and_recommender_endpoints(self) -> None:
        status, imported = self.post_json("/api/cinescope/import", sample_cinescope_backup())
        self.assertEqual(status, 201)
        self.assertEqual(imported["moviesCount"], 2)

        profile = self.get_json("/api/cinescope/profile")
        self.assertTrue(profile["hasImportedBackup"])
        self.assertEqual(profile["region"], "DE")

        c_status, c_run = self.post_json(
            "/api/clusters/run", {"algorithm": "kmeans", "nClusters": 2, "mediaFilter": "all"}
        )
        self.assertEqual(c_status, 200)
        self.assertEqual(c_run["clusterCount"], 2)

        all_media = self.get_json("/api/movies?mediaType=all")
        self.assertEqual(all_media["total"], 4)

        tv_detail = self.get_json("/api/media/tv/95396")
        self.assertEqual(tv_detail["title"], "Severance")
        self.assertEqual(tv_detail["key_crew"][0]["name"], "Dan Erickson")
        self.assertEqual(tv_detail["networks"][0]["name"], "Apple TV+")

        exports_hub = self.get_json("/api/exports")
        self.assertEqual(len(exports_hub["exports"]), 7)

        recs = self.get_json("/api/recommendations/personal?mode=discover")
        self.assertGreater(len(recs["results"]), 0)

        sim = self.get_json(
            "/api/recommendations/similar?" + urlencode({"mediaType": "tv", "tmdbId": 95396})
        )
        self.assertEqual(sim["seed"]["title"], "Severance")

    def test_new_catalog_item_triggers_full_projection_refresh(self) -> None:
        before = self.get_json("/api/clusters/status")
        store = CatalogStore(self.db_path, write_lock=self.server.db_write_lock)
        try:
            store.store_movie(
                sample_movie_payload(
                    104,
                    "New Catalog Title",
                    "Newly added animated sci-fi mystery.",
                    [{"id": 878, "name": "Sci-Fi"}],
                    [{"id": 60, "name": "space mystery"}],
                )
            )
        finally:
            store.close()

        self.server._schedule_auto_cluster_refresh()
        after = self.wait_for_projection(before["runId"])
        self.assertNotEqual(after["runId"], before["runId"])
        self.assertFalse(after["projectionDirty"])
        self.assertEqual(after["itemCount"], before["itemCount"] + 1)

    def test_superliked_and_disliked_reactions_for_media_and_people(self) -> None:
        backup = sample_cinescope_backup()
        content = list(backup["content"])  # type: ignore[arg-type]
        content[0] = {**content[0], "reaction": "superliked", "userRating": None}  # type: ignore[index]
        content.append(
            {
                "id": "person_99001",
                "tmdbId": 99001,
                "mediaType": "person",
                "lists": ["favorite"],
                "addedAt": "2026-11-01T10:00:00.000Z",
                "reaction": "disliked",
                "payload": {
                    "id": 99001,
                    "name": "Disliked Director",
                    "known_for_department": "Directing",
                },
            }
        )
        content.append(
            {
                "id": "person_7399",
                "tmdbId": 7399,
                "mediaType": "person",
                "lists": ["favorite"],
                "addedAt": "2026-11-01T11:00:00.000Z",
                "reaction": "superliked",
                "payload": {
                    "id": 7399,
                    "name": "Ben Stiller",
                    "known_for_department": "Directing",
                },
            }
        )
        backup["content"] = content

        status, _ = self.post_json("/api/cinescope/import", backup)
        self.assertEqual(status, 201)

        profile = self.get_json("/api/cinescope/profile")
        fav_ids = [p["personId"] for p in profile["favoritePeople"]]  # type: ignore[index]
        self.assertIn(7399, fav_ids)
        self.assertNotIn(99001, fav_ids)
        self.assertGreaterEqual(profile["counts"]["liked"], 1)  # type: ignore[index]

    def test_adult_catalog_items_never_expose_in_movies_or_detail_endpoints(self) -> None:
        store = CatalogStore(self.db_path)
        try:
            store.store_movie(
                sample_movie_payload(
                    999888,
                    "Explicit Adult Catalog Item",
                    "Adult content.",
                    [{"id": 878, "name": "Sci-Fi"}],
                    [{"id": 60, "name": "time loop"}],
                    adult=True,
                )
            )
        finally:
            store.close()

        movies = self.get_json("/api/movies?mediaType=all")
        returned_ids = {r["tmdb_id"] for r in movies["results"]}  # type: ignore[index]
        self.assertNotIn(999888, returned_ids)

        with self.assertRaises(HTTPError) as err:
            urlopen(f"{self.base_url}/api/media/movie/999888", timeout=3)
        self.assertEqual(err.exception.code, 404)

    def test_all_seven_exports_sync_updates_movies_top_banner_and_writes_run_logs(self) -> None:
        exports_dir = Path(self.temp_dir.name) / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date()
        yesterday = today - timedelta(days=1)

        # Write previous + current movie exports so daily diff & top banner update
        prev_movie = daily_export_path(exports_dir, yesterday, ExportKind.MOVIE.value)
        curr_movie = daily_export_path(exports_dir, today, ExportKind.MOVIE.value)
        with gzip.open(prev_movie, "wt", encoding="utf-8") as fh:
            fh.write('{"id":101,"original_title":"Sci-Fi Film 101","popularity":10.0}\n')
        with gzip.open(curr_movie, "wt", encoding="utf-8") as fh:
            fh.write('{"id":101,"original_title":"Sci-Fi Film 101","popularity":10.0}\n')
            fh.write('{"id":102,"original_title":"Sci-Fi Film 102","popularity":15.0}\n')

        sample_rows = {
            ExportKind.TV_SERIES.value: '{"id":95396,"original_name":"Severance","popularity":64.5}\n',
            ExportKind.PERSON.value: '{"id":7399,"name":"Ben Stiller","popularity":20.1}\n',
            ExportKind.COLLECTION.value: '{"id":999,"name":"Saga Collection"}\n',
            ExportKind.TV_NETWORK.value: '{"id":2552,"name":"Apple TV+"}\n',
            ExportKind.KEYWORD.value: '{"id":60,"name":"time loop"}\n',
            ExportKind.PRODUCTION_COMPANY.value: '{"id":41077,"name":"A24"}\n',
        }
        for kind, line in sample_rows.items():
            gz_path = daily_export_path(exports_dir, today, kind)
            with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
                fh.write(line)

        self.server.export_directory = exports_dir
        previous_run = self.get_json("/api/clusters/status")["runId"]
        self.server._run_multi_export_sync("all_entities")

        # Export sync intentionally leaves cluster recomputation manual (no automatic heavy job)
        cluster_status = self.get_json("/api/clusters/status")
        self.assertEqual(cluster_status["runId"], previous_run)
        self.assertFalse(cluster_status["projectionRunning"])
        self.assertTrue(cluster_status["projectionDirty"])

        # Movies export path, top overview progress, /api/export, and all 7 cards in /api/exports must match today!
        self.assertEqual(self.server.export_path, curr_movie)
        overview = self.get_json("/api/overview")
        self.assertEqual(overview["progress"]["source"], curr_movie.name)  # type: ignore[index]
        self.assertEqual(overview["progress"]["total"], 2)  # type: ignore[index]

        export_state = self.get_json("/api/export")
        self.assertEqual(export_state["activeExport"], curr_movie.name)
        self.assertEqual(export_state["refresh"]["comparison"]["added"], 1)  # type: ignore[index]

        hub = self.get_json("/api/exports")
        by_kind = {item["exportKind"]: item for item in hub["exports"]}  # type: ignore[index]
        self.assertEqual(set(by_kind.keys()), set(ALL_SEVEN_EXPORT_KINDS))
        self.assertEqual(by_kind["movie"]["localFile"], curr_movie.name)
        self.assertEqual(by_kind["movie"]["snapshotDate"], today.isoformat())

        # Verify persistent Run Logs API and on-disk .log file
        runs_payload = self.get_json("/api/runs?type=export_sync")
        self.assertGreaterEqual(runs_payload["counts"]["completed"], 1)  # type: ignore[index]
        latest_run = runs_payload["runs"][0]  # type: ignore[index]
        self.assertEqual(latest_run["status"], "completed")

        detail = self.get_json(f"/api/runs/{latest_run['runId']}")
        self.assertIn("CINESCOPE RECOMMENDER LAB", detail["logContent"])  # type: ignore[arg-type]
        self.assertIn(curr_movie.name, detail["logContent"])  # type: ignore[arg-type]
        log_on_disk = self.db_path.parent / "logs" / str(detail["logFile"])
        self.assertTrue(log_on_disk.is_file())

    def test_diagnostics_heals_stranded_and_phantom_states_and_retries_failed_records(self) -> None:
        # Inject stranded 'fetching' + phantom 'fetched' + retryable 'failed' records into SQLite
        store = CatalogStore(self.db_path)
        try:
            store.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES
                    ('movie', 77001, 'fetching', 1, NULL, '2026-11-28T10:00:00+00:00'),
                    ('tv', 77002, 'fetching', 3, 'Timeout', '2026-11-28T10:01:00+00:00'),
                    ('movie', 77003, 'fetched', 1, NULL, '2026-11-28T10:02:00+00:00'),
                    ('movie', 77004, 'failed', 2, 'Connection reset by peer', '2026-11-28T10:03:00+00:00')
                """
            )
            store.connection.commit()
        finally:
            store.close()

        diag_shallow = self.get_json("/api/diagnostics")
        self.assertFalse(diag_shallow["healthy"])
        self.assertEqual(diag_shallow["strandedFetching"], 2)
        self.assertEqual(diag_shallow["phantomFetched"], 0)
        self.assertEqual(diag_shallow["failedRetryable"], 1)

        diag_before = self.get_json("/api/diagnostics?deep=1")
        self.assertFalse(diag_before["healthy"])
        self.assertEqual(diag_before["strandedFetching"], 2)
        self.assertEqual(diag_before["phantomFetched"], 1)
        self.assertEqual(diag_before["failedRetryable"], 1)

        heal_status, healed = self.post_json("/api/diagnostics/heal", {})
        self.assertEqual(heal_status, 200)
        self.assertTrue(healed["diagnostics"]["healthy"])  # type: ignore[index]
        self.assertEqual(healed["diagnostics"]["strandedFetching"], 0)  # type: ignore[index]
        self.assertEqual(healed["diagnostics"]["phantomFetched"], 0)  # type: ignore[index]
        # 77002 (fetching w/ attempts=3) became retryable 'failed' alongside 77004!
        self.assertEqual(healed["diagnostics"]["failedRetryable"], 2)  # type: ignore[index]

        # Inspect failed records via /api/changes?scope=recovery&kind=failed_records
        recovery_view = self.get_json("/api/changes?scope=recovery&kind=failed_records")
        failed_ids = {r["tmdb_id"] for r in recovery_view["results"]}  # type: ignore[index]
        self.assertEqual(failed_ids, {77002, 77004})

        # Also inspect rejected records via /api/changes?scope=recovery&kind=rejected_records
        store = CatalogStore(self.db_path)
        try:
            store.mark_status(77005, "rejected", "Filtered 18+ adult content", media_type="movie")
        finally:
            store.close()
        rejected_view = self.get_json("/api/changes?scope=recovery&kind=rejected_records")
        rejected_ids = {r["tmdb_id"] for r in rejected_view["results"]}  # type: ignore[index]
        self.assertEqual(rejected_ids, {77005})
        self.assertIn("Excluded by content policy", rejected_view["results"][0]["title"])  # type: ignore[index]

        # Now recover both failed records using retry_failed_records
        from recommender_clustering.tmdb_ingest import retry_failed_records

        def fake_movie(_self: object, tid: int, _lang: str = "en-US") -> dict[str, object]:
            return sample_movie_payload(
                tid,
                f"Recovered Movie {tid}",
                "Recovered after connection drop.",
                [{"id": 878, "name": "Sci-Fi"}],
                [{"id": 60, "name": "time loop"}],
            )

        def fake_tv(_self: object, tid: int, _lang: str = "en-US") -> dict[str, object]:
            return sample_tv_payload(tmdb_id=tid, name=f"Recovered Series {tid}")

        with (
            patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie", new=fake_movie),
            patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_tv", new=fake_tv),
        ):
            stats = retry_failed_records(
                self.db_path,
                "test-token",
                requests_per_second=40,
                db_write_lock=self.server.db_write_lock,
            )

        self.assertEqual(stats["stored"], 2)
        self.assertEqual(stats["failed"], 0)
        diag_after = self.get_json("/api/diagnostics")
        self.assertEqual(diag_after["failedRetryable"], 0)

        # Async heal endpoint returns 202 and completes with healStatus in /api/diagnostics
        code, async_start = self.post_json("/api/diagnostics/heal", {"async": True})
        self.assertEqual(code, 202)
        self.assertIn(async_start["status"], {"running", "completed"})  # type: ignore[index]
        for _ in range(40):
            polled = self.get_json("/api/diagnostics")
            hs = polled.get("healStatus", {})  # type: ignore[union-attr]
            if hs.get("status") == "completed":
                break
            import time
            time.sleep(0.05)
        self.assertEqual(polled["healStatus"]["status"], "completed")  # type: ignore[index]
        self.assertEqual(polled["healStatus"]["percent"], 100)  # type: ignore[index]

    def test_network_outage_circuit_breaker_and_concurrent_cluster_recompute(self) -> None:
        from recommender_clustering.tmdb_ingest import ingest_export

        many_export = Path(self.temp_dir.name) / "many_ids.json"
        many_export.write_text(
            "".join(f'{{"id":{8000 + i},"popularity":10.0}}\n' for i in range(12)),
            encoding="utf-8",
        )
        attempts = 0

        def offline_fetch(_self: object, _tid: int, _lang: str = "en-US") -> dict[str, object]:
            nonlocal attempts
            attempts += 1
            raise ConnectionResetError("Simulated Wi-Fi drop")

        # Single-worker deterministic circuit breaker: stops after exactly 5 consecutive failures
        ing_stats: dict[str, int] = {}
        with patch("recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie", new=offline_fetch):
            with self.assertRaisesRegex(RuntimeError, "Network connection appears offline"):
                ingest_export(
                    many_export,
                    self.db_path,
                    "test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    stop_on_error=False,
                    db_write_lock=self.server.db_write_lock,
                    stats_out=ing_stats,
                    max_workers=1,
                )

        self.assertEqual(attempts, 5)
        self.assertEqual(ing_stats["failed"], 5)

        # Multi-worker bounded early-abort: cancels remaining queued items once breaker trips
        larger_export = Path(self.temp_dir.name) / "many_ids_concurrent.json"
        larger_export.write_text(
            "".join(f'{{"id":{9000 + i},"popularity":10.0}}\n' for i in range(30)),
            encoding="utf-8",
        )
        concurrent_attempts = 0

        def offline_fetch_slow(_self: object, _tid: int, _lang: str = "en-US") -> dict[str, object]:
            nonlocal concurrent_attempts
            concurrent_attempts += 1
            time.sleep(0.01)
            raise ConnectionResetError("Simulated Wi-Fi drop")

        concurrent_stats: dict[str, int] = {}
        with patch(
            "recommender_clustering.tmdb_ingest.TmdbClient.fetch_movie",
            new=offline_fetch_slow,
        ):
            with self.assertRaisesRegex(RuntimeError, "Network connection appears offline"):
                ingest_export(
                    larger_export,
                    self.db_path,
                    "test-token",
                    None,
                    "en-US",
                    requests_per_second=40,
                    stop_on_error=False,
                    db_write_lock=self.server.db_write_lock,
                    stats_out=concurrent_stats,
                    max_workers=2,
                )

        self.assertEqual(concurrent_stats["failed"], 5)
        self.assertGreaterEqual(concurrent_attempts, 5)
        self.assertLess(concurrent_attempts, 30)

        # Verify recomputing clusters while an ingestion run is marked 'running' succeeds without blocking
        with self.server.ingestion_lock:
            self.server.ingestion["status"] = "running"
        try:
            c_status, c_res = self.post_json(
                "/api/clusters/run", {"algorithm": "kmeans", "nClusters": 2, "mediaFilter": "all"}
            )
            self.assertEqual(c_status, 200)
            self.assertEqual(c_res["clusterCount"], 2)

            # And a second simultaneous clustering request while clustering_lock is held returns 409 Conflict
            self.server.clustering_lock.acquire()
            try:
                req = Request(
                    f"{self.base_url}/api/clusters/run",
                    data=b'{"algorithm":"kmeans","nClusters":2}',
                    headers={"Content-Type": "application/json", "Origin": self.base_url},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as conflict_err:
                    urlopen(req, timeout=3)
                self.assertEqual(conflict_err.exception.code, 409)
            finally:
                self.server.clustering_lock.release()
        finally:
            with self.server.ingestion_lock:
                self.server.ingestion["status"] = "idle"


if __name__ == "__main__":
    unittest.main()
