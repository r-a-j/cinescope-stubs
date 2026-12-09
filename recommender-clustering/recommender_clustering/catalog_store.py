import json
import sqlite3
import threading
import zlib
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator

from .models import (
    ExportKind,
    InteractionEvent,
    SignalType,
    compute_blended_rating,
    compute_weighted_rating,
    evaluate_ds_eligibility,
    is_spam_title,
)

if TYPE_CHECKING:
    from .cinescope_import import ParsedCinescopeBackup


def compress_payload(payload: dict[str, Any]) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return zlib.compress(raw, level=6)


def decompress_payload(compression: str, payload_blob: bytes | memoryview | str) -> dict[str, Any]:
    if compression == "zlib":
        blob_bytes = (
            payload_blob.encode("utf-8")
            if isinstance(payload_blob, str)
            else bytes(payload_blob)
        )
        raw_text = zlib.decompress(blob_bytes).decode("utf-8")
    else:
        raw_text = (
            bytes(payload_blob).decode("utf-8")
            if isinstance(payload_blob, (bytes, memoryview))
            else str(payload_blob)
        )
    parsed = json.loads(raw_text)
    return parsed if isinstance(parsed, dict) else {}


def _extract_origin_country(payload: dict[str, Any]) -> str | None:
    origin_countries = payload.get("origin_country")
    if isinstance(origin_countries, list):
        return (
            ", ".join(
                code.strip()
                for code in origin_countries
                if isinstance(code, str) and code.strip()
            )
            or None
        )
    if isinstance(origin_countries, str) and origin_countries.strip():
        return origin_countries.strip()
    return None


def _extract_movie_fields(payload: dict[str, Any]) -> dict[str, Any]:
    collection = payload.get("belongs_to_collection")
    if not isinstance(collection, dict):
        collection = None
    external_ids = payload.get("external_ids")
    if not isinstance(external_ids, dict):
        external_ids = {}

    origin_country_str = _extract_origin_country(payload)

    adult_val = payload.get("adult")
    adult_int = (
        int(adult_val)
        if isinstance(adult_val, bool)
        else (adult_val if adult_val in (0, 1) else 0)
    )
    video_val = payload.get("video")
    video_int = (
        int(video_val)
        if isinstance(video_val, bool)
        else (video_val if video_val in (0, 1) else None)
    )

    budget = payload.get("budget")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
        budget = None
    revenue = payload.get("revenue")
    if isinstance(revenue, bool) or not isinstance(revenue, int) or revenue < 0:
        revenue = None

    runtime = payload.get("runtime")
    if isinstance(runtime, bool) or not isinstance(runtime, int) or runtime < 0:
        runtime = None

    vote_average = payload.get("vote_average")
    if isinstance(vote_average, bool) or not isinstance(vote_average, (int, float)):
        vote_average = None
    vote_count = payload.get("vote_count")
    if isinstance(vote_count, bool) or not isinstance(vote_count, int) or vote_count < 0:
        vote_count = None

    popularity = payload.get("popularity")
    if isinstance(popularity, bool) or not isinstance(popularity, (int, float)):
        popularity = 0.0
    else:
        popularity = float(popularity)

    overview = payload.get("overview") if isinstance(payload.get("overview"), str) else None
    status = payload.get("status") if isinstance(payload.get("status"), str) else None
    homepage = (
        payload.get("homepage").strip()
        if isinstance(payload.get("homepage"), str) and payload.get("homepage").strip()
        else None
    )
    wikidata_id = (
        external_ids.get("wikidata_id").strip()
        if isinstance(external_ids.get("wikidata_id"), str)
        and external_ids.get("wikidata_id").strip()
        else None
    )
    imdb_id = external_ids.get("imdb_id") or payload.get("imdb_id")
    if not isinstance(imdb_id, str) or not imdb_id.strip():
        imdb_id = None

    weighted_rating = compute_weighted_rating(vote_average, vote_count)
    genres_list = payload.get("genres")
    genre_count = len(genres_list) if isinstance(genres_list, list) else 0
    ds_eligible = int(
        evaluate_ds_eligibility(
            adult=adult_int,
            video=video_int,
            status=status,
            overview=overview,
            vote_count=vote_count,
            media_type="movie",
            popularity=popularity,
            has_imdb=bool(imdb_id),
            has_poster=bool(payload.get("poster_path")),
            genre_count=genre_count,
        )
    )

    return {
        "original_title": payload.get("original_title")
        if isinstance(payload.get("original_title"), str)
        else None,
        "overview": overview,
        "release_date": payload.get("release_date") or None,
        "runtime_minutes": runtime,
        "original_language": payload.get("original_language")
        if isinstance(payload.get("original_language"), str)
        else None,
        "origin_country": origin_country_str,
        "popularity": popularity,
        "vote_average": vote_average,
        "vote_count": vote_count,
        "weighted_rating": weighted_rating,
        "budget": budget,
        "revenue": revenue,
        "adult": adult_int,
        "video": video_int,
        "ds_eligible": ds_eligible,
        "status": status,
        "tagline": payload.get("tagline") if isinstance(payload.get("tagline"), str) else None,
        "homepage": homepage,
        "poster_path": payload.get("poster_path")
        if isinstance(payload.get("poster_path"), str)
        else None,
        "backdrop_path": payload.get("backdrop_path")
        if isinstance(payload.get("backdrop_path"), str)
        else None,
        "imdb_id": imdb_id,
        "wikidata_id": wikidata_id,
        "collection_id": collection.get("id") if collection else None,
        "collection_name": collection.get("name") if collection else None,
        "number_of_seasons": None,
        "number_of_episodes": None,
        "tv_type": None,
        "in_production": None,
        "_collection": collection,
    }


def _extract_tv_fields(payload: dict[str, Any]) -> dict[str, Any]:
    external_ids = payload.get("external_ids")
    if not isinstance(external_ids, dict):
        external_ids = {}

    origin_country_str = _extract_origin_country(payload)
    adult_val = payload.get("adult")
    adult_int = (
        int(adult_val)
        if isinstance(adult_val, bool)
        else (adult_val if adult_val in (0, 1) else 0)
    )

    runtime: int | None = None
    ep_runtimes = payload.get("episode_run_time")
    if isinstance(ep_runtimes, list):
        valid_rt = [
            r for r in ep_runtimes if isinstance(r, int) and not isinstance(r, bool) and r > 0
        ]
        if valid_rt:
            runtime = round(sum(valid_rt) / len(valid_rt))
    if runtime is None:
        for ep_key in ("last_episode_to_air", "next_episode_to_air"):
            ep_obj = payload.get(ep_key)
            if isinstance(ep_obj, dict):
                ep_rt = ep_obj.get("runtime")
                if isinstance(ep_rt, int) and not isinstance(ep_rt, bool) and ep_rt > 0:
                    runtime = ep_rt
                    break

    vote_average = payload.get("vote_average")
    if isinstance(vote_average, bool) or not isinstance(vote_average, (int, float)):
        vote_average = None
    vote_count = payload.get("vote_count")
    if isinstance(vote_count, bool) or not isinstance(vote_count, int) or vote_count < 0:
        vote_count = None
    popularity = payload.get("popularity")
    if isinstance(popularity, bool) or not isinstance(popularity, (int, float)):
        popularity = 0.0
    else:
        popularity = float(popularity)

    overview = payload.get("overview") if isinstance(payload.get("overview"), str) else None
    status = payload.get("status") if isinstance(payload.get("status"), str) else None
    tv_type = payload.get("type") if isinstance(payload.get("type"), str) else None
    in_prod_val = payload.get("in_production")
    in_production = int(in_prod_val) if isinstance(in_prod_val, bool) else None

    num_seasons = payload.get("number_of_seasons")
    if isinstance(num_seasons, bool) or not isinstance(num_seasons, int) or num_seasons < 0:
        num_seasons = None
    num_episodes = payload.get("number_of_episodes")
    if isinstance(num_episodes, bool) or not isinstance(num_episodes, int) or num_episodes < 0:
        num_episodes = None

    homepage = (
        payload.get("homepage").strip()
        if isinstance(payload.get("homepage"), str) and payload.get("homepage").strip()
        else None
    )
    wikidata_id = (
        external_ids.get("wikidata_id").strip()
        if isinstance(external_ids.get("wikidata_id"), str)
        and external_ids.get("wikidata_id").strip()
        else None
    )
    imdb_id = external_ids.get("imdb_id") or payload.get("imdb_id")
    if not isinstance(imdb_id, str) or not imdb_id.strip():
        imdb_id = None

    weighted_rating = compute_weighted_rating(vote_average, vote_count)
    genres_list = payload.get("genres")
    genre_count = len(genres_list) if isinstance(genres_list, list) else 0
    ds_eligible = int(
        evaluate_ds_eligibility(
            adult=adult_int,
            video=0,
            status=status,
            overview=overview,
            vote_count=vote_count,
            tv_type=tv_type,
            media_type="tv",
            number_of_episodes=num_episodes,
            popularity=popularity,
            has_imdb=bool(imdb_id),
            has_poster=bool(payload.get("poster_path")),
            genre_count=genre_count,
        )
    )

    return {
        "original_title": payload.get("original_name")
        if isinstance(payload.get("original_name"), str)
        else None,
        "overview": overview,
        "release_date": payload.get("first_air_date") or None,
        "runtime_minutes": runtime,
        "original_language": payload.get("original_language")
        if isinstance(payload.get("original_language"), str)
        else None,
        "origin_country": origin_country_str,
        "popularity": popularity,
        "vote_average": vote_average,
        "vote_count": vote_count,
        "weighted_rating": weighted_rating,
        "budget": None,
        "revenue": None,
        "adult": adult_int,
        "video": 0,
        "ds_eligible": ds_eligible,
        "status": status,
        "tagline": payload.get("tagline") if isinstance(payload.get("tagline"), str) else None,
        "homepage": homepage,
        "poster_path": payload.get("poster_path")
        if isinstance(payload.get("poster_path"), str)
        else None,
        "backdrop_path": payload.get("backdrop_path")
        if isinstance(payload.get("backdrop_path"), str)
        else None,
        "imdb_id": imdb_id,
        "wikidata_id": wikidata_id,
        "collection_id": None,
        "collection_name": None,
        "number_of_seasons": num_seasons,
        "number_of_episodes": num_episodes,
        "tv_type": tv_type,
        "in_production": in_production,
    }


_SCHEMA_READY_PATHS: set[str] = set()
_SCHEMA_INIT_LOCK = threading.Lock()


class CatalogStore:
    def __init__(self, path: Path, *, write_lock: threading.Lock | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._write_lock = write_lock
        self.connection = sqlite3.connect(path, timeout=30)
        journal_mode = self.connection.execute("PRAGMA journal_mode").fetchone()[0]
        if journal_mode.lower() != "wal":
            self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA busy_timeout = 30000")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self.connection.execute("PRAGMA cache_size = -131072")      # 128 MB page cache
        self.connection.execute("PRAGMA temp_store = MEMORY")
        self.connection.execute("PRAGMA mmap_size = 1073741824")    # 1 GB memory-mapped I/O

        resolved_key = str(path.resolve())
        has_latest_schema = (
            resolved_key in _SCHEMA_READY_PATHS
            and self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'table_row_counts'"
            ).fetchone()
            is not None
        )
        if not has_latest_schema:
            with _SCHEMA_INIT_LOCK:
                with self._write_tx():
                    self._create_tables()
                    self._migrate_movie_id_inventory()
                    self._migrate_tmdb_activity()
                    self._migrate_catalog_columns()
                    self._migrate_people_columns()
                    self._migrate_ingestion_state_media_types()
                    self._migrate_ingestion_errors_media_types()
                    self._migrate_tv_snapshot_changes()
                    self._migrate_interaction_events()
                    self._migrate_cluster_projection()
                    self._remove_legacy_expiry_column()
                    self._migrate_raw_payloads_and_backfill()
                    self._ensure_indexes()
                    self._migrate_2m_scale_schema()
                self.purge_adult_content()
                _SCHEMA_READY_PATHS.add(resolved_key)

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        if self._write_lock is not None:
            with self._write_lock:
                with self.connection:
                    yield self.connection
        else:
            with self.connection:
                yield self.connection

    def _create_tables(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS media_catalog (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                title TEXT NOT NULL,
                original_title TEXT,
                overview TEXT,
                release_date TEXT,
                runtime_minutes INTEGER,
                original_language TEXT,
                origin_country TEXT,
                popularity REAL NOT NULL DEFAULT 0.0,
                vote_average REAL,
                vote_count INTEGER,
                weighted_rating REAL,
                budget INTEGER,
                revenue INTEGER,
                adult INTEGER NOT NULL DEFAULT 0,
                video INTEGER,
                ds_eligible INTEGER NOT NULL DEFAULT 0 CHECK (ds_eligible IN (0, 1)),
                tmdb_active INTEGER NOT NULL DEFAULT 1 CHECK (tmdb_active IN (0, 1)),
                inactive_since TEXT,
                status TEXT,
                tagline TEXT,
                homepage TEXT,
                poster_path TEXT,
                backdrop_path TEXT,
                imdb_id TEXT,
                wikidata_id TEXT,
                collection_id INTEGER,
                collection_name TEXT,
                number_of_seasons INTEGER,
                number_of_episodes INTEGER,
                tv_type TEXT,
                in_production INTEGER,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS media_raw_payloads (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                compression TEXT NOT NULL DEFAULT 'zlib' CHECK (compression IN ('zlib', 'none')),
                payload_blob BLOB NOT NULL,
                PRIMARY KEY (media_type, tmdb_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS genres (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_genres (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                genre_id INTEGER NOT NULL REFERENCES genres(id),
                PRIMARY KEY (media_type, tmdb_id, genre_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS keywords (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_keywords (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                keyword_id INTEGER NOT NULL REFERENCES keywords(id),
                PRIMARY KEY (media_type, tmdb_id, keyword_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS people (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                original_name TEXT,
                known_for_department TEXT,
                gender INTEGER,
                popularity REAL,
                profile_path TEXT
            );
            CREATE TABLE IF NOT EXISTS media_credits (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                credit_type TEXT NOT NULL CHECK (credit_type IN ('cast', 'crew')),
                credit_id TEXT NOT NULL,
                person_id INTEGER NOT NULL REFERENCES people(id),
                department TEXT,
                job TEXT,
                character TEXT,
                billing_order INTEGER,
                PRIMARY KEY (media_type, tmdb_id, credit_type, credit_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS collections (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                poster_path TEXT,
                backdrop_path TEXT
            );
            CREATE TABLE IF NOT EXISTS production_companies (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                origin_country TEXT,
                logo_path TEXT
            );
            CREATE TABLE IF NOT EXISTS media_companies (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                company_id INTEGER NOT NULL REFERENCES production_companies(id),
                PRIMARY KEY (media_type, tmdb_id, company_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS tv_networks (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                origin_country TEXT,
                logo_path TEXT
            );
            CREATE TABLE IF NOT EXISTS media_networks (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                network_id INTEGER NOT NULL REFERENCES tv_networks(id),
                PRIMARY KEY (media_type, tmdb_id, network_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS production_countries (
                iso_3166_1 TEXT PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_countries (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                iso_3166_1 TEXT NOT NULL REFERENCES production_countries(iso_3166_1),
                PRIMARY KEY (media_type, tmdb_id, iso_3166_1),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS spoken_languages (
                iso_639_1 TEXT PRIMARY KEY,
                english_name TEXT NOT NULL,
                name TEXT
            );
            CREATE TABLE IF NOT EXISTS media_languages (
                media_type TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                iso_639_1 TEXT NOT NULL REFERENCES spoken_languages(iso_639_1),
                PRIMARY KEY (media_type, tmdb_id, iso_639_1),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS movie_release_dates (
                media_type TEXT NOT NULL DEFAULT 'movie' CHECK (media_type = 'movie'),
                tmdb_id INTEGER NOT NULL,
                region TEXT NOT NULL,
                certification TEXT NOT NULL,
                release_date TEXT NOT NULL,
                release_type INTEGER NOT NULL,
                note TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id, region, certification, release_date, release_type, note),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS tv_content_ratings (
                media_type TEXT NOT NULL DEFAULT 'tv' CHECK (media_type = 'tv'),
                tmdb_id INTEGER NOT NULL,
                region TEXT NOT NULL,
                rating TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id, region, rating),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_edges (
                source_type TEXT NOT NULL CHECK (source_type IN ('movie', 'tv')),
                source_id INTEGER NOT NULL CHECK (source_id > 0),
                edge_kind TEXT NOT NULL CHECK (edge_kind IN ('recommendation', 'similar')),
                target_type TEXT NOT NULL CHECK (target_type IN ('movie', 'tv')),
                target_id INTEGER NOT NULL CHECK (target_id > 0),
                rank_order INTEGER NOT NULL DEFAULT 0,
                target_title TEXT,
                target_popularity REAL,
                target_vote_average REAL,
                PRIMARY KEY (source_type, source_id, edge_kind, target_type, target_id),
                FOREIGN KEY (source_type, source_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_watch_providers (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                region TEXT NOT NULL,
                monetization_type TEXT NOT NULL,
                provider_id INTEGER NOT NULL,
                provider_name TEXT NOT NULL,
                display_priority INTEGER,
                PRIMARY KEY (media_type, tmdb_id, region, monetization_type, provider_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_videos (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                video_id TEXT NOT NULL,
                site TEXT NOT NULL,
                key TEXT NOT NULL,
                name TEXT NOT NULL,
                video_type TEXT,
                official INTEGER NOT NULL DEFAULT 0,
                published_at TEXT,
                PRIMARY KEY (media_type, tmdb_id, video_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_reviews (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                review_id TEXT NOT NULL,
                author TEXT,
                rating REAL,
                content TEXT NOT NULL,
                created_at TEXT,
                PRIMARY KEY (media_type, tmdb_id, review_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_alternative_titles (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                region TEXT NOT NULL,
                title TEXT NOT NULL,
                title_type TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (media_type, tmdb_id, region, title, title_type),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS tmdb_lists (
                list_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                favorite_count INTEGER,
                item_count INTEGER,
                iso_639_1 TEXT
            );
            CREATE TABLE IF NOT EXISTS media_lists (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                list_id TEXT NOT NULL REFERENCES tmdb_lists(list_id),
                PRIMARY KEY (media_type, tmdb_id, list_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_translations (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                iso_639_1 TEXT NOT NULL,
                iso_3166_1 TEXT NOT NULL DEFAULT '',
                english_name TEXT,
                title TEXT,
                overview TEXT,
                tagline TEXT,
                PRIMARY KEY (media_type, tmdb_id, iso_639_1, iso_3166_1),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media_images (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                image_type TEXT NOT NULL CHECK (image_type IN ('poster', 'backdrop', 'logo')),
                file_path TEXT NOT NULL,
                iso_639_1 TEXT,
                width INTEGER,
                height INTEGER,
                vote_average REAL,
                vote_count INTEGER,
                PRIMARY KEY (media_type, tmdb_id, image_type, file_path),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS imdb_ratings (
                imdb_id TEXT PRIMARY KEY,
                average_rating REAL NOT NULL,
                num_votes INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS wikidata_metadata (
                wikidata_id TEXT PRIMARY KEY,
                awards_json TEXT,
                nominations_json TEXT,
                movements_json TEXT,
                based_on_json TEXT,
                rotten_tomatoes_id TEXT,
                metacritic_id TEXT,
                letterboxd_id TEXT,
                award_count INTEGER NOT NULL DEFAULT 0,
                fetched_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'fetched'
            );
            CREATE TABLE IF NOT EXISTS tv_seasons (
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                season_number INTEGER NOT NULL,
                name TEXT,
                overview TEXT,
                air_date TEXT,
                episode_count INTEGER,
                vote_average REAL,
                poster_path TEXT,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (tmdb_id, season_number)
            );
            CREATE TABLE IF NOT EXISTS tv_episodes (
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                season_number INTEGER NOT NULL,
                episode_number INTEGER NOT NULL,
                name TEXT,
                overview TEXT,
                air_date TEXT,
                runtime INTEGER,
                vote_average REAL,
                vote_count INTEGER,
                still_path TEXT,
                guest_stars_json TEXT,
                PRIMARY KEY (tmdb_id, season_number, episode_number)
            );
            CREATE TABLE IF NOT EXISTS media_popularity_momentum (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                latest_date TEXT NOT NULL,
                latest_popularity REAL NOT NULL DEFAULT 0.0,
                prev_popularity REAL,
                delta_1d REAL NOT NULL DEFAULT 0.0,
                delta_7d REAL NOT NULL DEFAULT 0.0,
                velocity_ratio REAL NOT NULL DEFAULT 1.0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS enrichment_progress_state (
                stage TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                status TEXT NOT NULL,
                pages_fetched INTEGER NOT NULL DEFAULT 1,
                total_pages INTEGER NOT NULL DEFAULT 1,
                error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (stage, entity_type, entity_id)
            );
            CREATE TABLE IF NOT EXISTS ingestion_state (
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                status TEXT NOT NULL CHECK (
                    status IN ('fetching', 'fetched', 'not_found', 'rejected', 'failed')
                ),
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS ingestion_errors (
                error_id INTEGER PRIMARY KEY,
                media_type TEXT CHECK (media_type IS NULL OR media_type IN ('movie', 'tv')),
                tmdb_id INTEGER CHECK (tmdb_id IS NULL OR tmdb_id > 0),
                phase TEXT NOT NULL,
                message TEXT NOT NULL,
                occurred_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS movie_id_inventory (
                tmdb_id INTEGER PRIMARY KEY CHECK (tmdb_id > 0),
                original_title TEXT,
                popularity REAL,
                adult INTEGER,
                video INTEGER
            );
            CREATE TABLE IF NOT EXISTS tv_id_inventory (
                tmdb_id INTEGER PRIMARY KEY CHECK (tmdb_id > 0),
                original_name TEXT,
                popularity REAL,
                adult INTEGER
            );
            CREATE TABLE IF NOT EXISTS export_snapshots (
                export_kind TEXT PRIMARY KEY,
                source_path TEXT NOT NULL,
                snapshot_date TEXT,
                record_count INTEGER NOT NULL,
                synced_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS movie_id_snapshot_changes (
                comparison_date TEXT NOT NULL,
                change_type TEXT NOT NULL CHECK (change_type IN ('added', 'removed')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                original_title TEXT,
                popularity REAL,
                adult INTEGER,
                video INTEGER,
                PRIMARY KEY (comparison_date, change_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS tv_id_snapshot_changes (
                comparison_date TEXT NOT NULL,
                change_type TEXT NOT NULL CHECK (change_type IN ('added', 'removed')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                original_name TEXT,
                popularity REAL,
                adult INTEGER,
                PRIMARY KEY (comparison_date, change_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT 'CineScope User',
                region TEXT NOT NULL DEFAULT 'US',
                allow_adult INTEGER NOT NULL DEFAULT 0 CHECK (allow_adult IN (0, 1)),
                preferred_languages_json TEXT,
                favorite_genres_json TEXT,
                favorite_vibes_json TEXT,
                hide_watched INTEGER NOT NULL DEFAULT 1,
                app_version TEXT,
                exported_at TEXT,
                imported_at TEXT NOT NULL,
                raw_settings_json TEXT
            );
            CREATE TABLE IF NOT EXISTS user_media_library (
                user_id TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                list_state TEXT NOT NULL CHECK (
                    list_state IN ('watched', 'watchlist', 'inbox', 'dropped')
                ),
                added_at TEXT NOT NULL,
                watched_at TEXT,
                user_rating REAL,
                reaction TEXT,
                rewatch_count INTEGER,
                is_adult INTEGER NOT NULL DEFAULT 0 CHECK (is_adult IN (0, 1)),
                stub_title TEXT NOT NULL,
                stub_year TEXT,
                stub_poster_path TEXT,
                stub_genres_json TEXT,
                stub_language TEXT,
                stub_vote_average REAL,
                stub_overview TEXT,
                provenance_json TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, media_type, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS user_favorite_people (
                user_id TEXT NOT NULL,
                person_id INTEGER NOT NULL CHECK (person_id > 0),
                name TEXT NOT NULL,
                department TEXT,
                profile_path TEXT,
                is_adult INTEGER NOT NULL DEFAULT 0 CHECK (is_adult IN (0, 1)),
                reaction TEXT,
                known_for_titles TEXT,
                credit_ids_json TEXT,
                top_credits_json TEXT,
                added_at TEXT NOT NULL,
                PRIMARY KEY (user_id, person_id)
            );
            CREATE TABLE IF NOT EXISTS user_saved_universes (
                user_id TEXT NOT NULL,
                entry_id TEXT NOT NULL,
                entry_kind TEXT NOT NULL CHECK (entry_kind IN ('universe', 'franchise')),
                collection_id INTEGER,
                name TEXT NOT NULL,
                overview TEXT,
                poster_path TEXT,
                is_adult INTEGER NOT NULL DEFAULT 0 CHECK (is_adult IN (0, 1)),
                total_parts INTEGER NOT NULL DEFAULT 0,
                parts_json TEXT NOT NULL DEFAULT '[]',
                sibling_franchises_json TEXT NOT NULL DEFAULT '[]',
                added_at TEXT NOT NULL,
                PRIMARY KEY (user_id, entry_id)
            );
            CREATE TABLE IF NOT EXISTS user_tv_progress (
                user_id TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                series_title TEXT NOT NULL,
                total_seasons INTEGER NOT NULL DEFAULT 1,
                total_episodes INTEGER NOT NULL DEFAULT 0,
                total_released_episodes INTEGER NOT NULL DEFAULT 0,
                watched_episodes_count INTEGER NOT NULL DEFAULT 0,
                completion_ratio REAL NOT NULL DEFAULT 0.0,
                is_marked_complete INTEGER NOT NULL DEFAULT 0 CHECK (is_marked_complete IN (0, 1)),
                engagement_state TEXT NOT NULL DEFAULT 'unstarted',
                last_watched_season INTEGER,
                last_watched_episode INTEGER,
                last_watched_at TEXT,
                updated_at TEXT NOT NULL,
                watched_episodes_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (user_id, tmdb_id)
            );
            CREATE TABLE IF NOT EXISTS user_search_history (
                user_id TEXT NOT NULL,
                query TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                PRIMARY KEY (user_id, query, timestamp_ms)
            );
            CREATE TABLE IF NOT EXISTS interaction_events (
                event_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'local',
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                signal_type TEXT NOT NULL CHECK (
                    signal_type IN (
                        'watchlist_added',
                        'watchlist_removed',
                        'marked_watched',
                        'marked_unwatched',
                        'liked',
                        'disliked',
                        'dismissed',
                        'dropped'
                    )
                ),
                note TEXT,
                rating REAL,
                rewatch_count INTEGER,
                acquisition_source TEXT,
                source_context_json TEXT,
                source_key TEXT,
                occurred_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cluster_runs (
                run_id TEXT PRIMARY KEY,
                media_filter TEXT NOT NULL,
                algorithm TEXT NOT NULL,
                item_count INTEGER NOT NULL,
                cluster_count INTEGER NOT NULL,
                noise_count INTEGER NOT NULL DEFAULT 0,
                silhouette_score REAL,
                parameters_json TEXT NOT NULL,
                clusters_summary_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_clusters (
                run_id TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                cluster_id INTEGER NOT NULL,
                cluster_label TEXT NOT NULL,
                membership_prob REAL NOT NULL DEFAULT 1.0,
                coord_x REAL NOT NULL,
                coord_y REAL NOT NULL,
                coord_z REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (media_type, tmdb_id),
                FOREIGN KEY (media_type, tmdb_id)
                    REFERENCES media_catalog(media_type, tmdb_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS dashboard_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pipeline_runs (
                run_id TEXT PRIMARY KEY,
                run_type TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('running', 'completed', 'stopped', 'warning', 'failed')
                ),
                started_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms INTEGER,
                params_json TEXT NOT NULL DEFAULT '{}',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT,
                log_file TEXT NOT NULL
            );
            """
        )

    def _migrate_cluster_projection(self) -> None:
        cluster_columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(media_clusters)")
        }
        if "coord_z" not in cluster_columns:
            self.connection.execute(
                "ALTER TABLE media_clusters ADD COLUMN coord_z REAL NOT NULL DEFAULT 0.0"
            )

        self.connection.execute(
            """
            INSERT OR IGNORE INTO dashboard_state (key, value)
            VALUES ('cluster_projection_dirty', '1')
            """
        )
        self.connection.execute(
            """
            INSERT OR IGNORE INTO dashboard_state (key, value)
            VALUES ('cluster_catalog_revision', '0')
            """
        )
        self.connection.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS media_catalog_cluster_dirty_insert
            AFTER INSERT ON media_catalog
            BEGIN
                UPDATE dashboard_state
                SET value = '1'
                WHERE key = 'cluster_projection_dirty' AND value <> '1';
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_cluster_dirty_update
            AFTER UPDATE ON media_catalog
            BEGIN
                UPDATE dashboard_state
                SET value = '1'
                WHERE key = 'cluster_projection_dirty' AND value <> '1';
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_cluster_dirty_delete
            AFTER DELETE ON media_catalog
            BEGIN
                UPDATE dashboard_state
                SET value = '1'
                WHERE key = 'cluster_projection_dirty' AND value <> '1';
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_revision_insert
            AFTER INSERT ON media_catalog
            BEGIN
                UPDATE dashboard_state SET value = CAST(value AS INTEGER) + 1
                WHERE key = 'cluster_catalog_revision';
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_revision_update
            AFTER UPDATE ON media_catalog
            BEGIN
                UPDATE dashboard_state SET value = CAST(value AS INTEGER) + 1
                WHERE key = 'cluster_catalog_revision';
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_revision_delete
            AFTER DELETE ON media_catalog
            BEGIN
                UPDATE dashboard_state SET value = CAST(value AS INTEGER) + 1
                WHERE key = 'cluster_catalog_revision';
            END;
            """
        )

    def _ensure_indexes(self) -> None:
        self.connection.executescript(
            """
            CREATE INDEX IF NOT EXISTS pipeline_runs_started_idx
                ON pipeline_runs (started_at DESC);
            CREATE INDEX IF NOT EXISTS pipeline_runs_type_status_idx
                ON pipeline_runs (run_type, status, started_at DESC);
            CREATE INDEX IF NOT EXISTS ingestion_errors_occurred_idx
                ON ingestion_errors (occurred_at DESC);
            CREATE INDEX IF NOT EXISTS media_genres_genre_idx
                ON media_genres (genre_id, media_type, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_keywords_keyword_idx
                ON media_keywords (keyword_id, media_type, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_credits_person_idx
                ON media_credits (person_id, credit_type);
            CREATE INDEX IF NOT EXISTS media_companies_company_idx
                ON media_companies (company_id, media_type, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_networks_network_idx
                ON media_networks (network_id, media_type, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_countries_country_idx
                ON media_countries (iso_3166_1);
            CREATE INDEX IF NOT EXISTS media_languages_lang_idx
                ON media_languages (iso_639_1);
            CREATE INDEX IF NOT EXISTS media_edges_target_idx
                ON media_edges (target_type, target_id, edge_kind);
            CREATE INDEX IF NOT EXISTS media_catalog_pop_idx
                ON media_catalog (media_type, popularity DESC);
            CREATE INDEX IF NOT EXISTS media_catalog_wr_idx
                ON media_catalog (media_type, weighted_rating DESC);
            CREATE INDEX IF NOT EXISTS media_catalog_release_idx
                ON media_catalog (media_type, release_date DESC);
            CREATE INDEX IF NOT EXISTS media_catalog_fetched_idx
                ON media_catalog (media_type, fetched_at DESC);
            CREATE INDEX IF NOT EXISTS media_catalog_ds_idx
                ON media_catalog (media_type, ds_eligible, popularity DESC);
            CREATE INDEX IF NOT EXISTS media_catalog_title_idx
                ON media_catalog (title, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_catalog_type_title_idx
                ON media_catalog (media_type, title, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_catalog_active_pop_idx
                ON media_catalog (tmdb_active, adult, popularity DESC, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_catalog_active_ds_pop_idx
                ON media_catalog (tmdb_active, adult, ds_eligible, popularity DESC, tmdb_id);
            CREATE INDEX IF NOT EXISTS movie_inventory_pop_idx
                ON movie_id_inventory (video, popularity DESC, tmdb_id);
            CREATE INDEX IF NOT EXISTS tv_inventory_pop_idx
                ON tv_id_inventory (popularity DESC, tmdb_id);
            CREATE INDEX IF NOT EXISTS ingestion_state_updated_idx
                ON ingestion_state (updated_at DESC);
            CREATE INDEX IF NOT EXISTS ingestion_state_status_idx
                ON ingestion_state (status, media_type);
            CREATE INDEX IF NOT EXISTS interaction_events_media_idx
                ON interaction_events (user_id, media_type, tmdb_id, occurred_at DESC);
            CREATE INDEX IF NOT EXISTS interaction_events_signal_idx
                ON interaction_events (user_id, signal_type, occurred_at DESC);
            CREATE UNIQUE INDEX IF NOT EXISTS interaction_events_source_key_idx
                ON interaction_events (user_id, source_key)
                WHERE source_key IS NOT NULL;
            CREATE INDEX IF NOT EXISTS user_media_library_state_idx
                ON user_media_library (user_id, list_state, media_type);
            CREATE INDEX IF NOT EXISTS media_clusters_cluster_idx
                ON media_clusters (cluster_id, media_type);
            CREATE INDEX IF NOT EXISTS media_lists_list_idx
                ON media_lists (list_id, media_type, tmdb_id);
            CREATE INDEX IF NOT EXISTS media_translations_lang_idx
                ON media_translations (iso_639_1);
            CREATE INDEX IF NOT EXISTS media_images_type_idx
                ON media_images (media_type, tmdb_id, image_type);
            CREATE INDEX IF NOT EXISTS media_catalog_imdb_idx
                ON media_catalog (imdb_id)
                WHERE imdb_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS media_catalog_wikidata_idx
                ON media_catalog (wikidata_id)
                WHERE wikidata_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS tv_episodes_series_idx
                ON tv_episodes (tmdb_id, season_number);
            CREATE INDEX IF NOT EXISTS enrichment_progress_stage_idx
                ON enrichment_progress_state (stage, status, entity_type);
            """
        )

    def _migrate_2m_scale_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS table_row_counts (
                table_name TEXT PRIMARY KEY,
                row_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS media_catalog_fts USING fts5(
                title,
                original_title,
                content='media_catalog',
                content_rowid='rowid',
                tokenize='unicode61 remove_diacritics 2'
            );
            CREATE TRIGGER IF NOT EXISTS media_catalog_fts_ai
            AFTER INSERT ON media_catalog BEGIN
                INSERT INTO media_catalog_fts(rowid, title, original_title)
                VALUES (new.rowid, new.title, COALESCE(new.original_title, ''));
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_fts_ad
            AFTER DELETE ON media_catalog BEGIN
                INSERT INTO media_catalog_fts(media_catalog_fts, rowid, title, original_title)
                VALUES ('delete', old.rowid, old.title, COALESCE(old.original_title, ''));
            END;
            CREATE TRIGGER IF NOT EXISTS media_catalog_fts_au
            AFTER UPDATE OF title, original_title ON media_catalog BEGIN
                INSERT INTO media_catalog_fts(media_catalog_fts, rowid, title, original_title)
                VALUES ('delete', old.rowid, old.title, COALESCE(old.original_title, ''));
                INSERT INTO media_catalog_fts(rowid, title, original_title)
                VALUES (new.rowid, new.title, COALESCE(new.original_title, ''));
            END;
            """
        )

        if self.get_dashboard_state("norm_adult_pop_v1") != "1":
            self.connection.execute(
                "UPDATE media_catalog SET adult = 0 WHERE adult IS NULL"
            )
            self.connection.execute(
                "UPDATE media_catalog SET popularity = 0.0 WHERE popularity IS NULL"
            )
            self._set_dashboard_state("norm_adult_pop_v1", "1")

        if self.get_dashboard_state("fts5_backfilled_v1") != "1":
            self.connection.execute(
                "INSERT INTO media_catalog_fts(media_catalog_fts) VALUES('rebuild')"
            )
            self._set_dashboard_state("fts5_backfilled_v1", "1")

        if self.get_dashboard_state("row_counts_v1") != "1":
            self._recount_all_tables_in_tx()
            self._set_dashboard_state("row_counts_v1", "1")

        if self.get_dashboard_state("ds_eligibility_v2") != "1":
            self.connection.execute(
                """
                UPDATE media_catalog
                SET ds_eligible = 0
                WHERE ds_eligible = 1
                  AND (
                      (media_type = 'movie' AND status IS NOT NULL AND status <> 'Released')
                      OR (media_type = 'tv' AND (
                          (status IS NOT NULL AND status NOT IN ('Ended', 'Returning Series', 'Canceled'))
                          OR tv_type IN ('Talk Show', 'News', 'Reality', 'Video')
                          OR (number_of_episodes IS NOT NULL AND number_of_episodes <= 0)
                      ))
                  )
                """
            )
            self._set_dashboard_state("ds_eligibility_v2", "1")

    def _recount_all_tables_in_tx(self) -> None:
        table_names = [
            row[0]
            for row in self.connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table'
                  AND name NOT LIKE 'sqlite_%'
                  AND name NOT LIKE 'media_catalog_fts%'
                  AND name != 'table_row_counts'
                """
            ).fetchall()
        ]
        counts: list[tuple[str, int]] = []
        for name in table_names:
            cnt = self.connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            counts.append((name, int(cnt)))
        self.connection.executemany(
            """
            INSERT INTO table_row_counts (table_name, row_count) VALUES (?, ?)
            ON CONFLICT (table_name) DO UPDATE SET row_count = excluded.row_count
            """,
            counts,
        )

    def _bump_table_counts(self, deltas: dict[str, int]) -> None:
        rows = [(name, max(0, delta), delta) for name, delta in deltas.items() if delta != 0]
        if not rows:
            return
        self.connection.executemany(
            """
            INSERT INTO table_row_counts (table_name, row_count) VALUES (?, ?)
            ON CONFLICT (table_name) DO UPDATE SET
                row_count = MAX(0, table_row_counts.row_count + ?)
            """,
            rows,
        )

    def _set_table_count(self, table_name: str, count: int) -> None:
        self.connection.execute(
            """
            INSERT INTO table_row_counts (table_name, row_count) VALUES (?, ?)
            ON CONFLICT (table_name) DO UPDATE SET row_count = excluded.row_count
            """,
            (table_name, max(0, int(count))),
        )

    def _migrate_movie_id_inventory(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(movie_id_inventory)")
        }
        for name, column_type in (
            ("original_title", "TEXT"),
            ("popularity", "REAL"),
            ("adult", "INTEGER"),
            ("video", "INTEGER"),
        ):
            if name not in columns:
                self.connection.execute(
                    f"ALTER TABLE movie_id_inventory ADD COLUMN {name} {column_type}"
                )

    def _migrate_tmdb_activity(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(media_catalog)")
        }
        if "tmdb_active" not in columns:
            self.connection.execute(
                """
                ALTER TABLE media_catalog
                ADD COLUMN tmdb_active INTEGER NOT NULL DEFAULT 1 CHECK (tmdb_active IN (0, 1))
                """
            )
        if "inactive_since" not in columns:
            self.connection.execute(
                "ALTER TABLE media_catalog ADD COLUMN inactive_since TEXT"
            )

    def _migrate_catalog_columns(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(media_catalog)")
        }
        new_columns = (
            ("original_title", "TEXT"),
            ("overview", "TEXT"),
            ("release_date", "TEXT"),
            ("runtime_minutes", "INTEGER"),
            ("original_language", "TEXT"),
            ("origin_country", "TEXT"),
            ("popularity", "REAL"),
            ("vote_average", "REAL"),
            ("vote_count", "INTEGER"),
            ("weighted_rating", "REAL"),
            ("budget", "INTEGER"),
            ("revenue", "INTEGER"),
            ("adult", "INTEGER"),
            ("video", "INTEGER"),
            ("ds_eligible", "INTEGER NOT NULL DEFAULT 0 CHECK (ds_eligible IN (0, 1))"),
            ("status", "TEXT"),
            ("tagline", "TEXT"),
            ("homepage", "TEXT"),
            ("poster_path", "TEXT"),
            ("backdrop_path", "TEXT"),
            ("imdb_id", "TEXT"),
            ("wikidata_id", "TEXT"),
            ("collection_id", "INTEGER"),
            ("collection_name", "TEXT"),
            ("number_of_seasons", "INTEGER"),
            ("number_of_episodes", "INTEGER"),
            ("tv_type", "TEXT"),
            ("in_production", "INTEGER"),
        )
        with self.connection:
            for name, col_spec in new_columns:
                if name not in columns:
                    self.connection.execute(
                        f"ALTER TABLE media_catalog ADD COLUMN {name} {col_spec}"
                    )

    def _migrate_people_columns(self) -> None:
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(people)")
        }
        people_additions = (
            ("popularity", "REAL"),
            ("biography", "TEXT"),
            ("birthday", "TEXT"),
            ("deathday", "TEXT"),
            ("place_of_birth", "TEXT"),
            ("imdb_id", "TEXT"),
            ("homepage", "TEXT"),
            ("details_fetched_at", "TEXT"),
        )
        with self.connection:
            for col_name, col_type in people_additions:
                if col_name not in columns:
                    self.connection.execute(f"ALTER TABLE people ADD COLUMN {col_name} {col_type}")

        col_cols = {
            row[1] for row in self.connection.execute("PRAGMA table_info(collections)")
        }
        collection_additions = (
            ("overview", "TEXT"),
            ("parts_json", "TEXT"),
            ("details_fetched_at", "TEXT"),
        )
        with self.connection:
            for col_name, col_type in collection_additions:
                if col_name not in col_cols:
                    self.connection.execute(
                        f"ALTER TABLE collections ADD COLUMN {col_name} {col_type}"
                    )

        fav_cols = {
            row[1] for row in self.connection.execute("PRAGMA table_info(user_favorite_people)")
        }
        if fav_cols and "reaction" not in fav_cols:
            with self.connection:
                self.connection.execute("ALTER TABLE user_favorite_people ADD COLUMN reaction TEXT")

    def _migrate_tv_snapshot_changes(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tv_id_snapshot_changes (
                comparison_date TEXT NOT NULL,
                change_type TEXT NOT NULL CHECK (change_type IN ('added', 'removed')),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                original_name TEXT,
                popularity REAL,
                adult INTEGER,
                PRIMARY KEY (comparison_date, change_type, tmdb_id)
            )
            """
        )

    def _migrate_ingestion_errors_media_types(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(ingestion_errors)")
        }
        if "media_type" not in columns:
            self.connection.execute(
                "ALTER TABLE ingestion_errors ADD COLUMN media_type TEXT "
                "CHECK (media_type IS NULL OR media_type IN ('movie', 'tv'))"
            )

    def _migrate_ingestion_state_media_types(self) -> None:
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'ingestion_state'"
        ).fetchone()
        if row is None or not row[0]:
            return
        if "media_type = 'movie'" not in row[0]:
            return
        with self.connection:
            self.connection.executescript(
                """
                CREATE TABLE ingestion_state_v2 (
                    media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                    tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                    status TEXT NOT NULL CHECK (
                        status IN ('fetching', 'fetched', 'not_found', 'rejected', 'failed')
                    ),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (media_type, tmdb_id)
                );
                INSERT INTO ingestion_state_v2 (media_type, tmdb_id, status, attempts, error, updated_at)
                SELECT media_type, tmdb_id, status, attempts, error, updated_at FROM ingestion_state;
                DROP TABLE ingestion_state;
                ALTER TABLE ingestion_state_v2 RENAME TO ingestion_state;
                """
            )

    def _migrate_interaction_events(self) -> None:
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'interaction_events'"
        ).fetchone()
        if row is None or not row[0]:
            return
        table_sql = row[0]
        columns = {
            col[1] for col in self.connection.execute("PRAGMA table_info(interaction_events)")
        }
        if "'dropped'" not in table_sql:
            with self.connection:
                self.connection.executescript(
                    """
                    CREATE TABLE interaction_events_v2 (
                        event_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL DEFAULT 'local',
                        media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
                        tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                        signal_type TEXT NOT NULL CHECK (
                            signal_type IN (
                                'watchlist_added',
                                'watchlist_removed',
                                'marked_watched',
                                'marked_unwatched',
                                'liked',
                                'disliked',
                                'dismissed',
                                'dropped'
                            )
                        ),
                        note TEXT,
                        rating REAL,
                        rewatch_count INTEGER,
                        acquisition_source TEXT,
                        source_context_json TEXT,
                        source_key TEXT,
                        occurred_at TEXT NOT NULL
                    );
                    INSERT INTO interaction_events_v2 (
                        event_id, user_id, media_type, tmdb_id, signal_type, note, occurred_at
                    )
                    SELECT event_id, user_id, media_type, tmdb_id, signal_type, note, occurred_at
                    FROM interaction_events;
                    DROP TABLE interaction_events;
                    ALTER TABLE interaction_events_v2 RENAME TO interaction_events;
                    """
                )
                return

        with self.connection:
            for col_name, col_type in (
                ("rating", "REAL"),
                ("rewatch_count", "INTEGER"),
                ("acquisition_source", "TEXT"),
                ("source_context_json", "TEXT"),
                ("source_key", "TEXT"),
            ):
                if col_name not in columns:
                    self.connection.execute(
                        f"ALTER TABLE interaction_events ADD COLUMN {col_name} {col_type}"
                    )

    def _remove_legacy_expiry_column(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(media_catalog)").fetchall()
        }
        if "expires_at" not in columns:
            return
        with self.connection:
            self.connection.execute("DROP INDEX IF EXISTS media_catalog_expiry_idx")
            self.connection.execute("ALTER TABLE media_catalog DROP COLUMN expires_at")

    def _migrate_raw_payloads_and_backfill(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(media_catalog)").fetchall()
        }
        if "raw_payload_json" not in columns:
            return

        rows = self.connection.execute(
            "SELECT media_type, tmdb_id, raw_payload_json FROM media_catalog"
        ).fetchall()
        with self.connection:
            for media_type, tmdb_id, raw_json in rows:
                raw_str = raw_json if isinstance(raw_json, str) else "{}"
                try:
                    parsed = json.loads(raw_str)
                except json.JSONDecodeError:
                    parsed = {}
                if not isinstance(parsed, dict):
                    parsed = {}

                compressed = zlib.compress(raw_str.encode("utf-8"), level=6)
                self.connection.execute(
                    """
                    INSERT INTO media_raw_payloads (media_type, tmdb_id, compression, payload_blob)
                    VALUES (?, ?, 'zlib', ?)
                    ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                        compression = 'zlib',
                        payload_blob = excluded.payload_blob
                    """,
                    (media_type, tmdb_id, compressed),
                )

                if media_type == "movie" and parsed.get("id") == tmdb_id:
                    fields = _extract_movie_fields(parsed)
                    self.connection.execute(
                        """
                        UPDATE media_catalog SET
                            origin_country = COALESCE(?, origin_country),
                            weighted_rating = ?,
                            budget = ?,
                            revenue = ?,
                            adult = COALESCE(?, adult),
                            video = ?,
                            ds_eligible = ?,
                            status = COALESCE(?, status),
                            homepage = COALESCE(?, homepage),
                            wikidata_id = COALESCE(?, wikidata_id)
                        WHERE media_type = ? AND tmdb_id = ?
                        """,
                        (
                            fields["origin_country"],
                            fields["weighted_rating"],
                            fields["budget"],
                            fields["revenue"],
                            fields["adult"],
                            fields["video"],
                            fields["ds_eligible"],
                            fields["status"],
                            fields["homepage"],
                            fields["wikidata_id"],
                            media_type,
                            tmdb_id,
                        ),
                    )
                    self._backfill_people_popularity(parsed.get("credits"))
                    self._store_appended_enrichments(parsed, (media_type, tmdb_id))

            self.connection.execute("ALTER TABLE media_catalog DROP COLUMN raw_payload_json")

    def _backfill_people_popularity(self, credits: object) -> None:
        if not isinstance(credits, dict):
            return
        updates: list[tuple[float, int]] = []
        seen: set[int] = set()
        for credit_type in ("cast", "crew"):
            items = credits.get(credit_type)
            if not isinstance(items, list):
                continue
            for person in items:
                if not isinstance(person, dict):
                    continue
                person_id = person.get("id")
                pop = person.get("popularity")
                if (
                    isinstance(person_id, int)
                    and not isinstance(person_id, bool)
                    and person_id not in seen
                    and isinstance(pop, (int, float))
                    and not isinstance(pop, bool)
                ):
                    seen.add(person_id)
                    updates.append((float(pop), person_id))
        if updates:
            self.connection.executemany(
                "UPDATE people SET popularity = ? WHERE id = ? AND popularity IS NULL",
                updates,
            )

    def sync_export_snapshot(
        self,
        export_kind: str,
        records: Iterable[dict[str, Any]],
        source_path: Path,
        snapshot_date: str | None = None,
        *,
        transactional: bool = True,
        row_progress: Callable[[int], None] | None = None,
    ) -> int:
        """Bulk-load any of the 7 TMDB daily export streams into SQLite reference/inventory tables."""
        now_iso = datetime.now(timezone.utc).isoformat()
        resolved_source = str(source_path.resolve())
        count = 0

        transaction_context = self.connection if transactional else nullcontext(self.connection)
        with transaction_context:
            if export_kind == ExportKind.MOVIE.value:
                count = self._replace_inventory_records(records, row_progress=row_progress)
                self._set_dashboard_state("active_export_path", resolved_source)
                self._set_dashboard_state("movie_inventory_count", str(count))
                self._set_table_count("movie_id_inventory", count)
                self._reconcile_tmdb_activity(
                    snapshot_date or datetime.now(timezone.utc).date().isoformat(),
                    f"movie_inventory:{resolved_source}:{snapshot_date or ''}:{count}",
                )
                self.persist_inventory_completeness()
            elif export_kind == ExportKind.TV_SERIES.value:
                old_rows = {
                    int(row[0]): (row[1], row[2], row[3])
                    for row in self.connection.execute(
                        "SELECT tmdb_id, original_name, popularity, adult FROM tv_id_inventory"
                    ).fetchall()
                }
                self.connection.execute("DELETE FROM tv_id_inventory")
                insert = """
                    INSERT OR IGNORE INTO tv_id_inventory
                        (tmdb_id, original_name, popularity, adult)
                    VALUES (?, ?, ?, ?)
                """
                batch_tv: list[tuple[int, str | None, float | None, int | None]] = []
                new_rows: dict[int, tuple[str | None, float | None, int | None]] = {}
                for rec in records:
                    tid = rec.get("id")
                    if isinstance(tid, bool) or not isinstance(tid, int) or tid <= 0:
                        continue
                    name = rec.get("original_name") or rec.get("name")
                    pop = rec.get("popularity")
                    adult = rec.get("adult")
                    adult_value = int(adult) if isinstance(adult, bool) else None
                    pop_value = (
                        float(pop)
                        if isinstance(pop, (int, float)) and not isinstance(pop, bool)
                        else None
                    )
                    new_rows[tid] = (
                        name if isinstance(name, str) else None,
                        pop_value,
                        adult_value,
                    )
                    batch_tv.append(
                        (
                            tid,
                            name if isinstance(name, str) else None,
                            pop_value,
                            adult_value,
                        )
                    )
                    if len(batch_tv) == 10_000:
                        self.connection.executemany(insert, batch_tv)
                        batch_tv.clear()
                        if row_progress is not None and len(new_rows) % 50_000 == 0:
                            row_progress(len(new_rows))
                if batch_tv:
                    self.connection.executemany(insert, batch_tv)
                count = self.connection.execute(
                    "SELECT COUNT(*) FROM tv_id_inventory"
                ).fetchone()[0]
                self._set_dashboard_state("tv_inventory_count", str(count))
                self._set_table_count("tv_id_inventory", count)
                self._reconcile_tv_activity(
                    snapshot_date or datetime.now(timezone.utc).date().isoformat(),
                    f"tv_inventory:{resolved_source}:{snapshot_date or ''}:{count}",
                )
                if snapshot_date and (old_rows or new_rows):
                    comparison_date = snapshot_date
                    self.connection.execute(
                        "DELETE FROM tv_id_snapshot_changes WHERE comparison_date = ?",
                        (comparison_date,),
                    )
                    added = [
                        (
                            comparison_date,
                            "added",
                            tid,
                            new_rows[tid][0],
                            new_rows[tid][1],
                            new_rows[tid][2],
                        )
                        for tid in sorted(set(new_rows) - set(old_rows))
                    ]
                    removed = [
                        (
                            comparison_date,
                            "removed",
                            tid,
                            old_rows[tid][0],
                            old_rows[tid][1],
                            old_rows[tid][2],
                        )
                        for tid in sorted(set(old_rows) - set(new_rows))
                    ]
                    self.connection.executemany(
                        """
                        INSERT INTO tv_id_snapshot_changes (
                            comparison_date, change_type, tmdb_id,
                            original_name, popularity, adult
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        added + removed,
                    )
                self.persist_inventory_completeness()
            elif export_kind == ExportKind.KEYWORD.value:
                sql = """
                    INSERT INTO keywords (id, name) VALUES (?, ?)
                    ON CONFLICT (id) DO UPDATE SET name = excluded.name
                """
                count = self._bulk_upsert_named_export(sql, records, row_progress=row_progress)
                self._set_table_count(
                    "keywords",
                    self.connection.execute("SELECT COUNT(*) FROM keywords").fetchone()[0],
                )
            elif export_kind == ExportKind.COLLECTION.value:
                sql = """
                    INSERT INTO collections (id, name) VALUES (?, ?)
                    ON CONFLICT (id) DO UPDATE SET name = excluded.name
                """
                count = self._bulk_upsert_named_export(sql, records, row_progress=row_progress)
                self._set_table_count(
                    "collections",
                    self.connection.execute("SELECT COUNT(*) FROM collections").fetchone()[0],
                )
            elif export_kind == ExportKind.TV_NETWORK.value:
                sql = """
                    INSERT INTO tv_networks (id, name) VALUES (?, ?)
                    ON CONFLICT (id) DO UPDATE SET name = excluded.name
                """
                count = self._bulk_upsert_named_export(sql, records, row_progress=row_progress)
                self._set_table_count(
                    "tv_networks",
                    self.connection.execute("SELECT COUNT(*) FROM tv_networks").fetchone()[0],
                )
            elif export_kind == ExportKind.PRODUCTION_COMPANY.value:
                sql = """
                    INSERT INTO production_companies (id, name) VALUES (?, ?)
                    ON CONFLICT (id) DO UPDATE SET name = excluded.name
                """
                count = self._bulk_upsert_named_export(sql, records, row_progress=row_progress)
                self._set_table_count(
                    "production_companies",
                    self.connection.execute(
                        "SELECT COUNT(*) FROM production_companies"
                    ).fetchone()[0],
                )
            elif export_kind == ExportKind.PERSON.value:
                sql = """
                    INSERT INTO people (id, name, popularity) VALUES (?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        name = COALESCE(people.name, excluded.name),
                        popularity = COALESCE(excluded.popularity, people.popularity)
                """
                batch_p: list[tuple[int, str, float | None]] = []
                for rec in records:
                    pid = rec.get("id")
                    pname = rec.get("name")
                    if (
                        isinstance(pid, bool)
                        or not isinstance(pid, int)
                        or pid <= 0
                        or not isinstance(pname, str)
                        or not pname.strip()
                    ):
                        continue
                    pop = rec.get("popularity")
                    batch_p.append(
                        (
                            pid,
                            pname.strip(),
                            float(pop)
                            if isinstance(pop, (int, float)) and not isinstance(pop, bool)
                            else None,
                        )
                    )
                    count += 1
                    if len(batch_p) == 10_000:
                        self.connection.executemany(sql, batch_p)
                        batch_p.clear()
                        if row_progress is not None and count % 50_000 == 0:
                            row_progress(count)
                if batch_p:
                    self.connection.executemany(sql, batch_p)
                self._set_table_count(
                    "people",
                    self.connection.execute("SELECT COUNT(*) FROM people").fetchone()[0],
                )
            else:
                raise ValueError(f"Unsupported export_kind: {export_kind}")

            self.connection.execute(
                """
                INSERT INTO export_snapshots (
                    export_kind, source_path, snapshot_date, record_count, synced_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (export_kind) DO UPDATE SET
                    source_path = excluded.source_path,
                    snapshot_date = excluded.snapshot_date,
                    record_count = excluded.record_count,
                    synced_at = excluded.synced_at
                """,
                (export_kind, resolved_source, snapshot_date, count, now_iso),
            )
        return count

    def _bulk_upsert_named_export(
        self,
        sql: str,
        records: Iterable[dict[str, Any]],
        *,
        row_progress: Callable[[int], None] | None = None,
    ) -> int:
        count = 0
        batch: list[tuple[int, str]] = []
        for rec in records:
            eid = rec.get("id")
            ename = rec.get("name")
            if (
                isinstance(eid, bool)
                or not isinstance(eid, int)
                or eid <= 0
                or not isinstance(ename, str)
                or not ename.strip()
            ):
                continue
            batch.append((eid, ename.strip()))
            count += 1
            if len(batch) == 10_000:
                self.connection.executemany(sql, batch)
                batch.clear()
                if row_progress is not None and count % 50_000 == 0:
                    row_progress(count)
        if batch:
            self.connection.executemany(sql, batch)
        return count

    def replace_movie_id_inventory(
        self,
        movie_records: Iterable[int | dict[str, Any]],
        source_path: Path,
        snapshot_date: str | None = None,
        snapshot_token: str | None = None,
    ) -> int:
        with self.connection:
            count = self._replace_inventory_records(movie_records)
            resolved = str(source_path.resolve())
            self._set_dashboard_state("active_export_path", resolved)
            self._set_dashboard_state("movie_inventory_count", str(count))
            self._set_table_count("movie_id_inventory", count)
            self.connection.execute(
                """
                INSERT INTO export_snapshots (
                    export_kind, source_path, snapshot_date, record_count, synced_at
                ) VALUES ('movie', ?, ?, ?, ?)
                ON CONFLICT (export_kind) DO UPDATE SET
                    source_path = excluded.source_path,
                    snapshot_date = COALESCE(excluded.snapshot_date, export_snapshots.snapshot_date),
                    record_count = excluded.record_count,
                    synced_at = excluded.synced_at
                """,
                (resolved, snapshot_date, count, datetime.now(timezone.utc).isoformat()),
            )
            if snapshot_date and snapshot_token:
                self._reconcile_tmdb_activity(snapshot_date, snapshot_token)
            return count

    def replace_daily_movie_id_inventory(
        self,
        movie_records: Iterable[dict[str, Any]],
        source_path: Path,
        comparison_date: str,
        summary: dict[str, Any],
        added_records: Iterable[dict[str, Any]],
        removed_records: Iterable[dict[str, Any]],
        snapshot_token: str,
        *,
        transactional: bool = True,
        row_progress: Callable[[int], None] | None = None,
    ) -> int:
        transaction_context = self.connection if transactional else nullcontext(self.connection)
        with transaction_context:
            count = self._replace_inventory_records(movie_records, row_progress=row_progress)
            self._replace_snapshot_changes(comparison_date, added_records, removed_records)
            resolved = str(source_path.resolve())
            self._set_dashboard_state("active_export_path", resolved)
            self._set_dashboard_state("movie_inventory_count", str(count))
            self._set_table_count("movie_id_inventory", count)
            self._set_dashboard_state(
                "last_snapshot_comparison", json.dumps(summary, separators=(",", ":"))
            )
            self.connection.execute(
                """
                INSERT INTO export_snapshots (
                    export_kind, source_path, snapshot_date, record_count, synced_at
                ) VALUES ('movie', ?, ?, ?, ?)
                ON CONFLICT (export_kind) DO UPDATE SET
                    source_path = excluded.source_path,
                    snapshot_date = excluded.snapshot_date,
                    record_count = excluded.record_count,
                    synced_at = excluded.synced_at
                """,
                (resolved, comparison_date, count, datetime.now(timezone.utc).isoformat()),
            )
            self._reconcile_tmdb_activity(comparison_date, snapshot_token)
            return count

    def store_snapshot_comparison(
        self,
        comparison_date: str,
        summary: dict[str, Any],
        added_records: Iterable[dict[str, Any]],
        removed_records: Iterable[dict[str, Any]],
        snapshot_token: str,
    ) -> None:
        with self.connection:
            self._replace_snapshot_changes(comparison_date, added_records, removed_records)
            self._set_dashboard_state(
                "last_snapshot_comparison", json.dumps(summary, separators=(",", ":"))
            )
            self._reconcile_tmdb_activity(comparison_date, snapshot_token)

    def _reconcile_tv_activity(self, snapshot_date: str, snapshot_token: str) -> None:
        if self.get_dashboard_state("last_tv_activity_snapshot") == snapshot_token:
            return
        self.connection.execute(
            """
            UPDATE media_catalog
            SET tmdb_active = 0, inactive_since = COALESCE(inactive_since, ?)
            WHERE media_type = 'tv' AND tmdb_active = 1
              AND NOT EXISTS (
                  SELECT 1 FROM tv_id_inventory
                  WHERE tv_id_inventory.tmdb_id = media_catalog.tmdb_id
              )
            """,
            (snapshot_date,),
        )
        self.connection.execute(
            """
            UPDATE media_catalog
            SET tmdb_active = 1, inactive_since = NULL
            WHERE media_type = 'tv' AND tmdb_active = 0
              AND EXISTS (
                  SELECT 1 FROM tv_id_inventory
                  WHERE tv_id_inventory.tmdb_id = media_catalog.tmdb_id
              )
            """
        )
        self.connection.execute(
            """
            DELETE FROM ingestion_state
            WHERE media_type = 'tv'
              AND status = 'not_found'
              AND EXISTS (
                  SELECT 1 FROM tv_id_inventory
                  WHERE tv_id_inventory.tmdb_id = ingestion_state.tmdb_id
                    AND COALESCE(tv_id_inventory.adult, 0) = 0
              )
            """
        )
        self._set_dashboard_state("last_tv_activity_snapshot", snapshot_token)

    def _reconcile_tmdb_activity(self, snapshot_date: str, snapshot_token: str) -> None:
        if self.get_dashboard_state("last_tmdb_activity_snapshot") == snapshot_token:
            return
        self.connection.execute(
            """
            UPDATE media_catalog
            SET tmdb_active = 0, inactive_since = COALESCE(inactive_since, ?)
            WHERE media_type = 'movie' AND tmdb_active = 1
              AND NOT EXISTS (
                  SELECT 1 FROM movie_id_inventory
                  WHERE movie_id_inventory.tmdb_id = media_catalog.tmdb_id
              )
            """,
            (snapshot_date,),
        )
        self.connection.execute(
            """
            UPDATE media_catalog
            SET tmdb_active = 1, inactive_since = NULL
            WHERE media_type = 'movie' AND tmdb_active = 0
              AND EXISTS (
                  SELECT 1 FROM movie_id_inventory
                  WHERE movie_id_inventory.tmdb_id = media_catalog.tmdb_id
              )
            """
        )
        self.connection.execute(
            """
            DELETE FROM ingestion_state
            WHERE media_type = 'movie'
              AND status = 'not_found'
              AND EXISTS (
                  SELECT 1 FROM movie_id_inventory
                  WHERE movie_id_inventory.tmdb_id = ingestion_state.tmdb_id
                    AND COALESCE(movie_id_inventory.adult, 0) = 0
              )
            """
        )
        self._set_dashboard_state("last_tmdb_activity_snapshot", snapshot_token)

    def _replace_inventory_records(
        self,
        movie_records: Iterable[int | dict[str, Any]],
        *,
        row_progress: Callable[[int], None] | None = None,
    ) -> int:
        self.connection.execute("DELETE FROM movie_id_inventory")
        insert = """
            INSERT OR IGNORE INTO movie_id_inventory
                (tmdb_id, original_title, popularity, adult, video)
            VALUES (?, ?, ?, ?, ?)
        """
        batch: list[tuple[int, str | None, float | None, int | None, int | None]] = []
        seen = 0
        for record in movie_records:
            if isinstance(record, dict):
                tmdb_id = record.get("id")
                original_title = record.get("original_title")
                popularity = record.get("popularity")
                adult = record.get("adult")
                video = record.get("video")
            else:
                tmdb_id = record
                original_title = popularity = adult = video = None
            if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
                raise ValueError("Movie ID inventory records must have positive integer IDs")
            batch.append(
                (
                    tmdb_id,
                    original_title if isinstance(original_title, str) else None,
                    popularity
                    if isinstance(popularity, (int, float)) and not isinstance(popularity, bool)
                    else None,
                    int(adult) if isinstance(adult, bool) else None,
                    int(video) if isinstance(video, bool) else None,
                )
            )
            seen += 1
            if len(batch) == 10_000:
                self.connection.executemany(insert, batch)
                batch.clear()
                if row_progress is not None and seen % 50_000 == 0:
                    row_progress(seen)
        if batch:
            self.connection.executemany(insert, batch)
        return self.connection.execute(
            "SELECT COUNT(*) FROM movie_id_inventory"
        ).fetchone()[0]

    def _replace_snapshot_changes(
        self,
        comparison_date: str,
        added_records: Iterable[dict[str, Any]],
        removed_records: Iterable[dict[str, Any]],
    ) -> None:
        self.connection.execute(
            "DELETE FROM movie_id_snapshot_changes WHERE comparison_date = ?",
            (comparison_date,),
        )
        insert = """
            INSERT INTO movie_id_snapshot_changes (
                comparison_date, change_type, tmdb_id, original_title, popularity, adult, video
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        batch: list[tuple[str, str, int, str | None, float | None, int | None, int | None]] = []
        for change_type, records in (("added", added_records), ("removed", removed_records)):
            for record in records:
                batch.append(
                    (
                        comparison_date,
                        change_type,
                        record["id"],
                        record.get("original_title"),
                        record.get("popularity"),
                        int(record["adult"]) if isinstance(record.get("adult"), bool) else None,
                        int(record["video"]) if isinstance(record.get("video"), bool) else None,
                    )
                )
                if len(batch) == 10_000:
                    self.connection.executemany(insert, batch)
                    batch.clear()
        if batch:
            self.connection.executemany(insert, batch)

    def _set_dashboard_state(self, key: str, value: str) -> None:
        self.connection.execute(
            """
            INSERT INTO dashboard_state (key, value) VALUES (?, ?)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def movie_id_progress(self) -> tuple[int, int]:
        total = self.connection.execute(
            "SELECT COUNT(*) FROM movie_id_inventory WHERE COALESCE(adult, 0) = 0"
        ).fetchone()[0]
        enriched = self.connection.execute(
            """
            SELECT COUNT(*)
            FROM media_catalog m
            JOIN movie_id_inventory i ON i.tmdb_id = m.tmdb_id
            WHERE m.media_type = 'movie'
              AND COALESCE(i.adult, 0) = 0
              AND COALESCE(m.adult, 0) = 0
            """
        ).fetchone()[0]
        return total, enriched

    def get_dashboard_state(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM dashboard_state WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    def get_status_detail(
        self, tmdb_id: int, media_type: str = "movie"
    ) -> tuple[str | None, int, str | None]:
        row = self.connection.execute(
            """
            SELECT status, attempts, error
            FROM ingestion_state
            WHERE media_type = ? AND tmdb_id = ?
            """,
            (media_type, tmdb_id),
        ).fetchone()
        return (row[0], row[1], row[2]) if row else (None, 0, None)

    def get_status(self, tmdb_id: int, media_type: str = "movie") -> str | None:
        row = self.connection.execute(
            "SELECT status FROM ingestion_state WHERE media_type = ? AND tmdb_id = ?",
            (media_type, tmdb_id),
        ).fetchone()
        return row[0] if row else None

    def get_inventory_completeness(self) -> dict[str, dict[str, int]]:
        result: dict[str, dict[str, int]] = {}
        for media_type, inventory_table in (
            ("movie", "movie_id_inventory"),
            ("tv", "tv_id_inventory"),
        ):
            rows = self.connection.execute(
                f"""
                SELECT
                    CASE
                        WHEN COALESCE(inv.adult, 0) = 1 THEN 'adult_excluded'
                        WHEN mc.tmdb_id IS NULL THEN
                            CASE
                                WHEN st.status = 'failed' THEN 'failed'
                                WHEN st.status = 'not_found' THEN 'not_found'
                                WHEN st.status = 'rejected' THEN 'rejected'
                                WHEN st.status = 'fetching' THEN 'pending'
                                ELSE 'pending'
                            END
                        WHEN mc.adult = 1 THEN 'adult_excluded'
                        WHEN TRIM(COALESCE(mc.title, '')) = ''
                          OR TRIM(COALESCE(mc.overview, '')) = ''
                          OR TRIM(COALESCE(mc.original_language, '')) = ''
                          OR TRIM(COALESCE(mc.status, '')) = ''
                          OR mc.vote_count IS NULL
                          OR TRIM(COALESCE(mc.release_date, '')) = ''
                          OR (? = 'tv' AND mc.number_of_episodes IS NULL)
                            THEN 'incomplete'
                        ELSE 'enriched'
                    END AS bucket,
                    COUNT(*) AS count
                FROM {inventory_table} inv
                LEFT JOIN media_catalog mc
                  ON mc.media_type = ? AND mc.tmdb_id = inv.tmdb_id
                LEFT JOIN ingestion_state st
                  ON st.media_type = ? AND st.tmdb_id = inv.tmdb_id
                WHERE COALESCE(inv.adult, 0) = 0
                GROUP BY bucket
                """,
                (media_type, media_type, media_type),
            ).fetchall()
            result[media_type] = {
                str(bucket): int(count) for bucket, count in rows
            }
        return result

    def persist_inventory_completeness(self) -> dict[str, dict[str, int]]:
        completeness = self.get_inventory_completeness()
        self._set_dashboard_state(
            "inventory_completeness_v1",
            json.dumps(completeness, separators=(",", ":")),
        )
        return completeness

    def mark_status(
        self,
        tmdb_id: int,
        status: str,
        error: str | None = None,
        media_type: str = "movie",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._write_tx():
            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = excluded.status,
                    attempts = ingestion_state.attempts +
                        CASE WHEN excluded.status != 'fetching' THEN 1 ELSE 0 END,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (media_type, tmdb_id, status, error, now),
            )
            if error is not None and status != "rejected":
                self.connection.execute(
                    """
                    INSERT INTO ingestion_errors (media_type, tmdb_id, phase, message, occurred_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (media_type, tmdb_id, status, error, now),
                )

    def revert_unstarted_fetch(
        self,
        tmdb_id: int,
        previous_status: str | None,
        previous_attempts: int,
        previous_error: str | None,
        media_type: str = "movie",
    ) -> None:
        """Restore ingestion_state when a fetch was aborted before completing."""
        now = datetime.now(timezone.utc).isoformat()
        with self._write_tx():
            if previous_status is None:
                self.connection.execute(
                    """
                    DELETE FROM ingestion_state
                    WHERE media_type = ? AND tmdb_id = ? AND status = 'fetching'
                    """,
                    (media_type, tmdb_id),
                )
            else:
                self.connection.execute(
                    """
                    UPDATE ingestion_state
                    SET status = ?, attempts = ?, error = ?, updated_at = ?
                    WHERE media_type = ? AND tmdb_id = ?
                    """,
                    (
                        previous_status,
                        previous_attempts,
                        previous_error,
                        now,
                        media_type,
                        tmdb_id,
                    ),
                )

    def reset_interrupted_fetches(self, media_type: str = "movie") -> int:
        """Clean up any leftover 'fetching' statuses from an interrupted process."""
        now = datetime.now(timezone.utc).isoformat()
        with self._write_tx():
            healed = self.connection.execute(
                """
                UPDATE ingestion_state
                SET status = 'fetched', error = NULL, updated_at = ?
                WHERE media_type = ? AND status = 'fetching'
                  AND EXISTS (
                      SELECT 1 FROM media_catalog mc
                      WHERE mc.media_type = ingestion_state.media_type
                        AND mc.tmdb_id = ingestion_state.tmdb_id
                        AND TRIM(COALESCE(mc.title, '')) != ''
                        AND TRIM(COALESCE(mc.overview, '')) != ''
                        AND TRIM(COALESCE(mc.original_language, '')) != ''
                        AND TRIM(COALESCE(mc.status, '')) != ''
                        AND mc.vote_count IS NOT NULL
                        AND TRIM(COALESCE(mc.release_date, '')) != ''
                        AND (mc.media_type != 'tv' OR mc.number_of_episodes IS NOT NULL)
                        AND (
                            (mc.media_type = 'movie' AND EXISTS (
                                SELECT 1 FROM movie_id_inventory inv
                                WHERE inv.tmdb_id = mc.tmdb_id AND COALESCE(inv.adult, 0) = 0
                            ))
                            OR
                            (mc.media_type = 'tv' AND EXISTS (
                                SELECT 1 FROM tv_id_inventory inv
                                WHERE inv.tmdb_id = mc.tmdb_id AND COALESCE(inv.adult, 0) = 0
                            ))
                        )
                  )
                """,
                (now, media_type),
            ).rowcount
            deleted = self.connection.execute(
                """
                DELETE FROM ingestion_state
                WHERE media_type = ? AND status = 'fetching' AND attempts <= 1 AND error IS NULL
                """,
                (media_type,),
            ).rowcount
            updated = self.connection.execute(
                """
                UPDATE ingestion_state
                SET status = 'failed',
                    error = COALESCE(error, 'Interrupted during previous run'),
                    updated_at = ?
                WHERE media_type = ? AND status = 'fetching'
                """,
                (now, media_type),
            ).rowcount
            return healed + deleted + updated

    def purge_adult_content(self) -> int:
        """Strictly purge any 18+ adult records from user tables and catalog."""
        from .cinescope_import import is_explicit_adult_payload

        now_iso = datetime.now(timezone.utc).isoformat()
        removed = 0
        with self._write_tx():
            self.connection.execute(
                "UPDATE user_profiles SET allow_adult = 0 WHERE allow_adult != 0"
            )
            self.connection.execute(
                """
                DELETE FROM interaction_events
                WHERE EXISTS (
                    SELECT 1 FROM user_media_library uml
                    WHERE uml.user_id = interaction_events.user_id
                      AND uml.media_type = interaction_events.media_type
                      AND uml.tmdb_id = interaction_events.tmdb_id
                      AND uml.is_adult = 1
                )
                """
            )
            self.connection.execute(
                """
                DELETE FROM user_tv_progress
                WHERE EXISTS (
                    SELECT 1 FROM user_media_library uml
                    WHERE uml.user_id = user_tv_progress.user_id
                      AND uml.media_type = 'tv'
                      AND uml.tmdb_id = user_tv_progress.tmdb_id
                      AND uml.is_adult = 1
                )
                """
            )
            removed += self.connection.execute(
                "DELETE FROM user_media_library WHERE is_adult = 1"
            ).rowcount
            removed += self.connection.execute(
                "DELETE FROM user_favorite_people WHERE is_adult = 1"
            ).rowcount
            removed += self.connection.execute(
                "DELETE FROM user_saved_universes WHERE is_adult = 1"
            ).rowcount

            adult_cat_rows = self.connection.execute(
                "SELECT media_type, tmdb_id FROM media_catalog WHERE adult = 1"
            ).fetchall()
            for mtype, tid in adult_cat_rows:
                self.connection.execute(
                    """
                    INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                    VALUES (?, ?, 'rejected', 1, 'Filtered 18+ adult content', ?)
                    ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                        status = 'rejected',
                        error = 'Filtered 18+ adult content',
                        updated_at = excluded.updated_at
                    """,
                    (mtype, tid, now_iso),
                )
                self.connection.execute(
                    "DELETE FROM interaction_events WHERE media_type = ? AND tmdb_id = ?",
                    (mtype, tid),
                )
            if adult_cat_rows:
                removed += self.connection.execute(
                    "DELETE FROM media_catalog WHERE adult = 1"
                ).rowcount

            if self.get_dashboard_state("adult_hygiene_v1") != "1":
                unbadged_cat: list[tuple[str, int]] = []
                for mtype, tid, title, overview in self.connection.execute(
                    "SELECT media_type, tmdb_id, title, overview FROM media_catalog"
                ):
                    if is_explicit_adult_payload(
                        title, {"overview": overview}, media_type=mtype
                    ):
                        unbadged_cat.append((mtype, int(tid)))
                for mtype, tid in unbadged_cat:
                    self.connection.execute(
                        """
                        INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                        VALUES (?, ?, 'rejected', 1, 'Filtered 18+ adult content', ?)
                        ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                            status = 'rejected',
                            error = 'Filtered 18+ adult content',
                            updated_at = excluded.updated_at
                        """,
                        (mtype, tid, now_iso),
                    )
                    self.connection.execute(
                        "DELETE FROM media_catalog WHERE media_type = ? AND tmdb_id = ?",
                        (mtype, tid),
                    )
                    self.connection.execute(
                        "DELETE FROM interaction_events WHERE media_type = ? AND tmdb_id = ?",
                        (mtype, tid),
                    )
                    removed += 1
                self._set_dashboard_state("adult_hygiene_v1", "1")
        return removed

    def purge_spam_content(self) -> int:
        """Delete zero-vote TMDB SEO/support-scam spam titles and mark them rejected."""
        now_iso = datetime.now(timezone.utc).isoformat()
        candidates = self.connection.execute(
            """
            SELECT media_type, tmdb_id, title, vote_count
            FROM media_catalog
            WHERE COALESCE(vote_count, 0) = 0
              AND (
                  title LIKE '%[[%' OR title LIKE '%]]%' OR title LIKE '%©%'
                  OR title LIKE '%✈%' OR title LIKE '%📞%' OR title LIKE '%☎%'
                  OR title LIKE '%【%' OR title LIKE '%800%' OR title LIKE '%833%'
                  OR title LIKE '%844%' OR title LIKE '%855%' OR title LIKE '%866%'
                  OR title LIKE '%877%' OR title LIKE '%888%' OR title LIKE '%+%'
                  OR LOWER(title) LIKE '%helpline%' OR LOWER(title) LIKE '%guide%'
              )
            """
        ).fetchall()
        spam_keys = [
            (str(mtype), int(tid))
            for mtype, tid, title, vcnt in candidates
            if is_spam_title(title, vote_count=vcnt if isinstance(vcnt, int) else 0)
        ]
        if not spam_keys:
            return 0
        with self._write_tx():
            self.connection.executemany(
                """
                INSERT INTO ingestion_state (
                    media_type, tmdb_id, status, attempts, error, updated_at
                ) VALUES (?, ?, 'rejected', 1, 'Spam/junk title filtered', ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'rejected',
                    error = 'Spam/junk title filtered',
                    updated_at = excluded.updated_at
                """,
                [(mtype, tid, now_iso) for mtype, tid in spam_keys],
            )
            self.connection.executemany(
                "DELETE FROM media_raw_payloads WHERE media_type = ? AND tmdb_id = ?",
                spam_keys,
            )
            self.connection.executemany(
                "DELETE FROM media_catalog WHERE media_type = ? AND tmdb_id = ?",
                spam_keys,
            )
            self._bump_table_counts({"media_catalog": -len(spam_keys)})
        return len(spam_keys)

    def select_candidate_movie_ids(
        self,
        *,
        min_popularity: float | None = None,
        exclude_video: bool = False,
        retry_failed: bool = True,
        limit: int | None = None,
    ) -> list[int]:
        conditions = [
            "COALESCE(inv.adult, 0) = 0",
            "("
            "st.status IS NULL "
            "OR st.status = 'fetching' "
            + ("OR st.status = 'failed'" if retry_failed else "")
            + ")",
        ]
        params: list[Any] = []
        if exclude_video:
            conditions.append("COALESCE(inv.video, 0) = 0")
        if min_popularity is not None:
            conditions.append("COALESCE(inv.popularity, 0) >= ?")
            params.append(float(min_popularity))

        where_clause = " AND ".join(conditions)
        limit_clause = "LIMIT ?" if limit is not None else ""
        if limit is not None:
            params.append(int(limit))

        rows = self.connection.execute(
            f"""
            SELECT inv.tmdb_id
            FROM movie_id_inventory inv
            LEFT JOIN ingestion_state st
              ON st.media_type = 'movie' AND st.tmdb_id = inv.tmdb_id
            WHERE {where_clause}
            ORDER BY inv.popularity DESC NULLS LAST, inv.tmdb_id ASC
            {limit_clause}
            """,
            params,
        ).fetchall()
        return [row[0] for row in rows]

    def select_candidate_tv_ids(
        self,
        *,
        min_popularity: float | None = None,
        retry_failed: bool = True,
        limit: int | None = None,
    ) -> list[int]:
        conditions = [
            "COALESCE(inv.adult, 0) = 0",
            "("
            "st.status IS NULL "
            "OR st.status = 'fetching' "
            + ("OR st.status = 'failed'" if retry_failed else "")
            + ")",
        ]
        params: list[Any] = []
        if min_popularity is not None:
            conditions.append("COALESCE(inv.popularity, 0) >= ?")
            params.append(float(min_popularity))

        where_clause = " AND ".join(conditions)
        limit_clause = "LIMIT ?" if limit is not None else ""
        if limit is not None:
            params.append(int(limit))

        rows = self.connection.execute(
            f"""
            SELECT inv.tmdb_id
            FROM tv_id_inventory inv
            LEFT JOIN ingestion_state st
              ON st.media_type = 'tv' AND st.tmdb_id = inv.tmdb_id
            WHERE {where_clause}
            ORDER BY inv.popularity DESC NULLS LAST, inv.tmdb_id ASC
            {limit_clause}
            """,
            params,
        ).fetchall()
        return [row[0] for row in rows]

    def record_ingestion_error(
        self,
        phase: str,
        message: str,
        tmdb_id: int | None = None,
        media_type: str | None = None,
    ) -> None:
        with self._write_tx():
            self.connection.execute(
                """
                INSERT INTO ingestion_errors (media_type, tmdb_id, phase, message, occurred_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    media_type,
                    tmdb_id,
                    phase,
                    message,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def select_failed_items(
        self,
        *,
        media_type: str | None = None,
        user_id: str = "local",
        limit: int | None = None,
    ) -> list[tuple[str, int]]:
        """Select retryable failed (media_type, tmdb_id) records, prioritizing user library items."""
        conditions = ["st.status = 'failed'"]
        params: list[Any] = []
        if media_type in {"movie", "tv"}:
            conditions.append("st.media_type = ?")
            params.append(media_type)
        conditions.append("COALESCE(m_inv.adult, tv_inv.adult, uml.is_adult, 0) = 0")

        limit_clause = "LIMIT ?" if limit is not None else ""
        query_params: list[Any] = [user_id, *params]
        if limit is not None:
            query_params.append(int(limit))

        rows = self.connection.execute(
            f"""
            SELECT st.media_type, st.tmdb_id
            FROM ingestion_state st
            LEFT JOIN user_media_library uml
              ON uml.user_id = ?
             AND uml.media_type = st.media_type
             AND uml.tmdb_id = st.tmdb_id
            LEFT JOIN movie_id_inventory m_inv
              ON st.media_type = 'movie' AND m_inv.tmdb_id = st.tmdb_id
            LEFT JOIN tv_id_inventory tv_inv
              ON st.media_type = 'tv' AND tv_inv.tmdb_id = st.tmdb_id
            WHERE {' AND '.join(conditions)}
            ORDER BY
                CASE WHEN uml.tmdb_id IS NOT NULL THEN 0 ELSE 1 END ASC,
                COALESCE(m_inv.popularity, tv_inv.popularity, 0) DESC,
                st.updated_at ASC
            {limit_clause}
            """,
            query_params,
        ).fetchall()
        return [(row[0], int(row[1])) for row in rows]

    def select_missing_raw_payload_items(
        self,
        *,
        media_type: str | None = None,
        limit: int | None = None,
        include_existing: bool = False,
    ) -> list[tuple[str, int]]:
        """Select non-adult catalog (media_type, tmdb_id) rows missing compressed raw JSON (or all when include_existing=True)."""
        conditions = ["m.adult = 0"]
        if not include_existing:
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM media_raw_payloads p WHERE p.media_type = m.media_type AND p.tmdb_id = m.tmdb_id)"
            )
        params: list[Any] = []
        if media_type in {"movie", "tv"}:
            conditions.append("m.media_type = ?")
            params.append(media_type)

        limit_clause = "LIMIT ?" if limit is not None else ""
        if limit is not None:
            params.append(int(limit))

        rows = self.connection.execute(
            f"""
            SELECT m.media_type, m.tmdb_id
            FROM media_catalog m
            WHERE {' AND '.join(conditions)}
            ORDER BY m.popularity DESC, m.tmdb_id ASC
            {limit_clause}
            """,
            params,
        ).fetchall()
        return [(row[0], int(row[1])) for row in rows]

    def reconcile_catalog_integrity(
        self,
        *,
        reset_fetching: bool = True,
        recount_tables: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Heal phantom/missing ingestion_state rows, stranded fetches, adult leaks, and cached counts."""
        total_steps = 6
        if progress_cb:
            progress_cb(1, total_steps, "Resetting stranded fetches & checking content policy…")
        now_iso = datetime.now(timezone.utc).isoformat()
        stranded_reset = 0
        if reset_fetching:
            stranded_reset += self.reset_interrupted_fetches("movie")
            stranded_reset += self.reset_interrupted_fetches("tv")
        adult_purged = self.purge_adult_content()
        spam_purged = self.purge_spam_content()

        if progress_cb:
            progress_cb(2, total_steps, "Reconciling media_catalog ↔ ingestion_state index…")
        with self._write_tx():
            backfilled = self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                SELECT mc.media_type, mc.tmdb_id, 'fetched', 1, NULL, ?
                FROM media_catalog mc
                LEFT JOIN ingestion_state st
                  ON st.media_type = mc.media_type AND st.tmdb_id = mc.tmdb_id
                WHERE mc.adult = 0
                  AND TRIM(COALESCE(mc.title, '')) != ''
                  AND TRIM(COALESCE(mc.overview, '')) != ''
                  AND TRIM(COALESCE(mc.original_language, '')) != ''
                  AND TRIM(COALESCE(mc.status, '')) != ''
                  AND mc.vote_count IS NOT NULL
                  AND TRIM(COALESCE(mc.release_date, '')) != ''
                  AND (mc.media_type != 'tv' OR mc.number_of_episodes IS NOT NULL)
                  AND (st.status IS NULL OR st.status != 'fetched')
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'fetched',
                    error = NULL,
                    updated_at = excluded.updated_at
                """,
                (now_iso,),
            ).rowcount

            phantom_cleared = self.connection.execute(
                """
                DELETE FROM ingestion_state
                WHERE status = 'fetched'
                  AND NOT EXISTS (
                      SELECT 1 FROM media_catalog mc
                      WHERE mc.media_type = ingestion_state.media_type
                        AND mc.tmdb_id = ingestion_state.tmdb_id
                  )
                """
            ).rowcount

            movie_inv = self.connection.execute(
                "SELECT COUNT(*) FROM movie_id_inventory"
            ).fetchone()[0]
            if movie_inv > 0:
                self._set_dashboard_state("movie_inventory_count", str(movie_inv))
            tv_inv = self.connection.execute(
                "SELECT COUNT(*) FROM tv_id_inventory"
            ).fetchone()[0]
            if tv_inv > 0:
                self._set_dashboard_state("tv_inventory_count", str(tv_inv))

            if recount_tables:
                if progress_cb:
                    progress_cb(3, total_steps, "Recounting SQLite catalog & link tables…")
                self._recount_all_tables_in_tx()

        if progress_cb:
            progress_cb(4, total_steps, "Persisting inventory completeness metrics…")
        completeness = self.persist_inventory_completeness()
        return {
            "strandedReset": stranded_reset,
            "backfilledFetchedState": backfilled,
            "phantomFetchedCleared": phantom_cleared,
            "adultPurged": adult_purged,
            "spamPurged": spam_purged,
            "inventoryCompleteness": completeness,
        }

    def get_raw_payload(self, tmdb_id: int, media_type: str = "movie") -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT compression, payload_blob
            FROM media_raw_payloads
            WHERE media_type = ? AND tmdb_id = ?
            """,
            (media_type, tmdb_id),
        ).fetchone()
        if row is None:
            return None
        return decompress_payload(row[0], row[1])

    def store_movie(self, payload: dict[str, Any]) -> None:
        tmdb_id = payload.get("id")
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("TMDB movie response must contain a positive integer id")

        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"TMDB movie {tmdb_id} has no title")
        vcnt = payload.get("vote_count")
        if is_spam_title(title, vote_count=vcnt if isinstance(vcnt, int) else 0):
            raise ValueError(f"TMDB movie {tmdb_id} rejected by spam/junk policy")

        retrieved_at = datetime.now(timezone.utc)
        fields = _extract_movie_fields(payload)
        collection = fields.pop("_collection")
        compact = fields["ds_eligible"] == 0
        compressed_blob = compress_payload(payload)

        with self._write_tx():
            already_exists = (
                self.connection.execute(
                    "SELECT 1 FROM media_catalog WHERE media_type = 'movie' AND tmdb_id = ?",
                    (tmdb_id,),
                ).fetchone()
                is not None
            )
            self._upsert_media_catalog_row(
                "movie", tmdb_id, title.strip(), retrieved_at.isoformat(), fields
            )
            deltas: dict[str, int] = {}
            if not already_exists:
                deltas["media_catalog"] = 1
            if compressed_blob is not None:
                had_blob = (
                    already_exists
                    and self.connection.execute(
                        "SELECT 1 FROM media_raw_payloads WHERE media_type = 'movie' AND tmdb_id = ?",
                        (tmdb_id,),
                    ).fetchone()
                    is not None
                )
                self._upsert_raw_payload("movie", tmdb_id, compressed_blob)
                if not had_blob:
                    deltas["media_raw_payloads"] = 1

            key = ("movie", tmdb_id)
            if already_exists:
                for tbl, d in self._clear_media_relations(key).items():
                    deltas[tbl] = deltas.get(tbl, 0) + d
                self.connection.execute(
                    "DELETE FROM movie_release_dates WHERE tmdb_id = ?", (tmdb_id,)
                )

            if collection and isinstance(collection.get("id"), int) and collection.get("name"):
                self.connection.execute(
                    """
                    INSERT INTO collections (id, name, poster_path, backdrop_path)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        name = excluded.name,
                        poster_path = excluded.poster_path,
                        backdrop_path = excluded.backdrop_path
                    """,
                    (
                        collection["id"],
                        collection["name"],
                        collection.get("poster_path"),
                        collection.get("backdrop_path"),
                    ),
                )

            deltas["media_genres"] = deltas.get("media_genres", 0) + self._store_named_links(
                payload.get("genres"), "genres", "media_genres", "genre_id", key
            )
            keywords = payload.get("keywords")
            keyword_items = (
                (keywords.get("keywords") or keywords.get("results") or [])
                if isinstance(keywords, dict)
                else []
            )
            deltas["media_keywords"] = deltas.get("media_keywords", 0) + self._store_named_links(
                keyword_items, "keywords", "media_keywords", "keyword_id", key
            )
            deltas["media_credits"] = deltas.get("media_credits", 0) + self._store_credits(
                payload.get("credits"), key, compact=compact
            )
            self._store_companies(payload.get("production_companies"), key)
            self._store_countries(payload.get("production_countries"), key)
            self._store_languages(payload.get("spoken_languages"), key)
            self._store_release_dates(payload.get("release_dates"), tmdb_id)
            for tbl, d in self._store_appended_enrichments(
                payload, key, compact=compact
            ).items():
                deltas[tbl] = deltas.get(tbl, 0) + d

            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES ('movie', ?, 'fetched', 1, NULL, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'fetched', error = NULL, updated_at = excluded.updated_at
                """,
                (tmdb_id, retrieved_at.isoformat()),
            )
            self._bump_table_counts(deltas)

    def store_tv(self, payload: dict[str, Any]) -> None:
        tmdb_id = payload.get("id")
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("TMDB TV response must contain a positive integer id")

        title = payload.get("name") or payload.get("original_name")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"TMDB TV series {tmdb_id} has no name")
        vcnt = payload.get("vote_count")
        if is_spam_title(title, vote_count=vcnt if isinstance(vcnt, int) else 0):
            raise ValueError(f"TMDB TV series {tmdb_id} rejected by spam/junk policy")

        retrieved_at = datetime.now(timezone.utc)
        fields = _extract_tv_fields(payload)
        compact = fields["ds_eligible"] == 0
        compressed_blob = compress_payload(payload)

        with self._write_tx():
            already_exists = (
                self.connection.execute(
                    "SELECT 1 FROM media_catalog WHERE media_type = 'tv' AND tmdb_id = ?",
                    (tmdb_id,),
                ).fetchone()
                is not None
            )
            self._upsert_media_catalog_row(
                "tv", tmdb_id, title.strip(), retrieved_at.isoformat(), fields
            )
            deltas: dict[str, int] = {}
            if not already_exists:
                deltas["media_catalog"] = 1
            if compressed_blob is not None:
                had_blob = (
                    already_exists
                    and self.connection.execute(
                        "SELECT 1 FROM media_raw_payloads WHERE media_type = 'tv' AND tmdb_id = ?",
                        (tmdb_id,),
                    ).fetchone()
                    is not None
                )
                self._upsert_raw_payload("tv", tmdb_id, compressed_blob)
                if not had_blob:
                    deltas["media_raw_payloads"] = 1

            key = ("tv", tmdb_id)
            if already_exists:
                for tbl, d in self._clear_media_relations(key).items():
                    deltas[tbl] = deltas.get(tbl, 0) + d
                self.connection.execute(
                    "DELETE FROM tv_content_ratings WHERE tmdb_id = ?", (tmdb_id,)
                )

            deltas["media_genres"] = deltas.get("media_genres", 0) + self._store_named_links(
                payload.get("genres"), "genres", "media_genres", "genre_id", key
            )
            keywords = payload.get("keywords")
            keyword_items = (
                (keywords.get("results") or keywords.get("keywords") or [])
                if isinstance(keywords, dict)
                else []
            )
            deltas["media_keywords"] = deltas.get("media_keywords", 0) + self._store_named_links(
                keyword_items, "keywords", "media_keywords", "keyword_id", key
            )
            deltas["media_credits"] = deltas.get("media_credits", 0) + self._store_tv_credits(
                payload.get("created_by"),
                payload.get("aggregate_credits"),
                payload.get("credits"),
                key,
                compact=compact,
            )
            self._store_companies(payload.get("production_companies"), key)
            self._store_networks(payload.get("networks"), key)
            self._store_countries(payload.get("production_countries"), key)
            self._store_languages(payload.get("spoken_languages"), key)
            self._store_tv_content_ratings(payload.get("content_ratings"), tmdb_id)
            for tbl, d in self._store_appended_enrichments(
                payload, key, compact=compact
            ).items():
                deltas[tbl] = deltas.get(tbl, 0) + d

            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES ('tv', ?, 'fetched', 1, NULL, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'fetched', error = NULL, updated_at = excluded.updated_at
                """,
                (tmdb_id, retrieved_at.isoformat()),
            )
            self._bump_table_counts(deltas)

    def _upsert_media_catalog_row(
        self,
        media_type: str,
        tmdb_id: int,
        title: str,
        fetched_at_iso: str,
        fields: dict[str, Any],
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO media_catalog (
                media_type, tmdb_id, title, original_title, overview, release_date,
                runtime_minutes, original_language, origin_country, popularity,
                vote_average, vote_count, weighted_rating, budget, revenue,
                adult, video, ds_eligible, status, tagline, homepage,
                poster_path, backdrop_path, imdb_id, wikidata_id,
                collection_id, collection_name, number_of_seasons, number_of_episodes,
                tv_type, in_production, fetched_at
            ) VALUES (
                :media_type, :tmdb_id, :title, :original_title, :overview, :release_date,
                :runtime_minutes, :original_language, :origin_country, :popularity,
                :vote_average, :vote_count, :weighted_rating, :budget, :revenue,
                :adult, :video, :ds_eligible, :status, :tagline, :homepage,
                :poster_path, :backdrop_path, :imdb_id, :wikidata_id,
                :collection_id, :collection_name, :number_of_seasons, :number_of_episodes,
                :tv_type, :in_production, :fetched_at
            )
            ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                title = excluded.title,
                original_title = excluded.original_title,
                overview = excluded.overview,
                release_date = excluded.release_date,
                runtime_minutes = excluded.runtime_minutes,
                original_language = excluded.original_language,
                origin_country = excluded.origin_country,
                popularity = excluded.popularity,
                vote_average = excluded.vote_average,
                vote_count = excluded.vote_count,
                weighted_rating = excluded.weighted_rating,
                budget = excluded.budget,
                revenue = excluded.revenue,
                adult = excluded.adult,
                video = excluded.video,
                ds_eligible = excluded.ds_eligible,
                status = excluded.status,
                tagline = excluded.tagline,
                homepage = excluded.homepage,
                poster_path = excluded.poster_path,
                backdrop_path = excluded.backdrop_path,
                imdb_id = excluded.imdb_id,
                wikidata_id = excluded.wikidata_id,
                collection_id = excluded.collection_id,
                collection_name = excluded.collection_name,
                number_of_seasons = excluded.number_of_seasons,
                number_of_episodes = excluded.number_of_episodes,
                tv_type = excluded.tv_type,
                in_production = excluded.in_production,
                fetched_at = excluded.fetched_at
            """,
            {
                "media_type": media_type,
                "tmdb_id": tmdb_id,
                "title": title,
                "fetched_at": fetched_at_iso,
                **fields,
            },
        )

    def _upsert_raw_payload(self, media_type: str, tmdb_id: int, compressed_blob: bytes) -> None:
        self.connection.execute(
            """
            INSERT INTO media_raw_payloads (media_type, tmdb_id, compression, payload_blob)
            VALUES (?, ?, 'zlib', ?)
            ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                compression = 'zlib',
                payload_blob = excluded.payload_blob
            """,
            (media_type, tmdb_id, compressed_blob),
        )

    def _clear_media_relations(self, key: tuple[str, int]) -> dict[str, int]:
        deltas: dict[str, int] = {}
        for table in (
            "media_genres",
            "media_keywords",
            "media_credits",
            "media_companies",
            "media_networks",
            "media_countries",
            "media_languages",
            "media_watch_providers",
            "media_videos",
            "media_reviews",
            "media_alternative_titles",
            "media_lists",
            "media_translations",
            "media_images",
        ):
            rc = self.connection.execute(
                f"DELETE FROM {table} WHERE media_type = ? AND tmdb_id = ?", key
            ).rowcount
            if rc:
                deltas[table] = deltas.get(table, 0) - rc
        rc_edges = self.connection.execute(
            "DELETE FROM media_edges WHERE source_type = ? AND source_id = ?", key
        ).rowcount
        if rc_edges:
            deltas["media_edges"] = deltas.get("media_edges", 0) - rc_edges
        return deltas

    def _store_appended_enrichments(
        self, payload: dict[str, Any], key: tuple[str, int], *, compact: bool = False
    ) -> dict[str, int]:
        edge_cap = 10 if compact else 40
        edges_added = 0
        edges_added += self._store_edges(
            payload.get("recommendations"), "recommendation", key, max_items=edge_cap
        )
        edges_added += self._store_edges(
            payload.get("similar"), "similar", key, max_items=edge_cap
        )
        self._store_watch_providers(payload.get("watch/providers"), key)
        self._store_videos(payload.get("videos"), key)
        self._store_reviews(payload.get("reviews"), key)
        self._store_alternative_titles(payload.get("alternative_titles"), key)
        lists_added = self._store_lists(payload.get("lists"), key)
        translations_added = self._store_translations(payload.get("translations"), key)
        images_added = self._store_images(payload.get("images"), key)
        deltas: dict[str, int] = {}
        if edges_added:
            deltas["media_edges"] = edges_added
        if lists_added:
            deltas["media_lists"] = lists_added
        if translations_added:
            deltas["media_translations"] = translations_added
        if images_added:
            deltas["media_images"] = images_added
        return deltas

    def _store_edges(
        self,
        response: object,
        edge_kind: str,
        key: tuple[str, int],
        *,
        max_items: int = 40,
    ) -> int:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return 0
        source_type, source_id = key
        added = 0
        for rank_order, item in enumerate(response["results"][:max_items]):
            if not isinstance(item, dict):
                continue
            target_id = item.get("id")
            if isinstance(target_id, bool) or not isinstance(target_id, int) or target_id <= 0:
                continue
            raw_media_type = item.get("media_type")
            target_type = raw_media_type if raw_media_type in ("movie", "tv") else source_type
            target_title = item.get("title") or item.get("name")
            pop = item.get("popularity")
            vote_avg = item.get("vote_average")
            added += self.connection.execute(
                """
                INSERT OR IGNORE INTO media_edges (
                    source_type, source_id, edge_kind, target_type, target_id,
                    rank_order, target_title, target_popularity, target_vote_average
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_type,
                    source_id,
                    edge_kind,
                    target_type,
                    target_id,
                    rank_order,
                    target_title if isinstance(target_title, str) else None,
                    pop if isinstance(pop, (int, float)) and not isinstance(pop, bool) else None,
                    vote_avg
                    if isinstance(vote_avg, (int, float)) and not isinstance(vote_avg, bool)
                    else None,
                ),
            ).rowcount
        return added

    def _store_watch_providers(self, response: object, key: tuple[str, int]) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), dict):
            return
        for region, region_data in response["results"].items():
            if not isinstance(region, str) or not region or not isinstance(region_data, dict):
                continue
            for monetization_type in ("flatrate", "free", "ads", "rent", "buy"):
                providers = region_data.get(monetization_type)
                if not isinstance(providers, list):
                    continue
                for provider in providers:
                    if not isinstance(provider, dict):
                        continue
                    pid = provider.get("provider_id")
                    pname = provider.get("provider_name")
                    if (
                        isinstance(pid, bool)
                        or not isinstance(pid, int)
                        or not isinstance(pname, str)
                        or not pname.strip()
                    ):
                        continue
                    prio = provider.get("display_priority")
                    self.connection.execute(
                        """
                        INSERT OR IGNORE INTO media_watch_providers (
                            media_type, tmdb_id, region, monetization_type,
                            provider_id, provider_name, display_priority
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            *key,
                            region,
                            monetization_type,
                            pid,
                            pname.strip(),
                            prio if isinstance(prio, int) and not isinstance(prio, bool) else None,
                        ),
                    )

    def _store_videos(self, response: object, key: tuple[str, int]) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return
        for video in response["results"][:25]:
            if not isinstance(video, dict):
                continue
            vid = video.get("id")
            site = video.get("site")
            vkey = video.get("key")
            name = video.get("name")
            if not (
                isinstance(vid, str)
                and vid
                and isinstance(site, str)
                and site
                and isinstance(vkey, str)
                and vkey
                and isinstance(name, str)
                and name
            ):
                continue
            self.connection.execute(
                """
                INSERT OR IGNORE INTO media_videos (
                    media_type, tmdb_id, video_id, site, key, name,
                    video_type, official, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *key,
                    vid,
                    site,
                    vkey,
                    name,
                    video.get("type") if isinstance(video.get("type"), str) else None,
                    int(bool(video.get("official"))),
                    video.get("published_at")
                    if isinstance(video.get("published_at"), str)
                    else None,
                ),
            )

    def _store_reviews(self, response: object, key: tuple[str, int]) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return
        for review in response["results"][:15]:
            if not isinstance(review, dict):
                continue
            rid = review.get("id")
            content = review.get("content")
            if not (isinstance(rid, str) and rid and isinstance(content, str) and content.strip()):
                continue
            details = review.get("author_details")
            rating = details.get("rating") if isinstance(details, dict) else None
            if isinstance(rating, bool) or not isinstance(rating, (int, float)):
                rating = None
            self.connection.execute(
                """
                INSERT OR IGNORE INTO media_reviews (
                    media_type, tmdb_id, review_id, author, rating, content, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *key,
                    rid,
                    review.get("author") if isinstance(review.get("author"), str) else None,
                    rating,
                    content.strip()[:8000],
                    review.get("created_at")
                    if isinstance(review.get("created_at"), str)
                    else None,
                ),
            )

    def _store_alternative_titles(self, response: object, key: tuple[str, int]) -> None:
        if not isinstance(response, dict):
            return
        titles = response.get("titles") or response.get("results")
        if not isinstance(titles, list):
            return
        for entry in titles[:60]:
            if not isinstance(entry, dict):
                continue
            region = entry.get("iso_3166_1")
            title = entry.get("title")
            if not (isinstance(region, str) and region and isinstance(title, str) and title.strip()):
                continue
            title_type = entry.get("type") if isinstance(entry.get("type"), str) else ""
            self.connection.execute(
                """
                INSERT OR IGNORE INTO media_alternative_titles (
                    media_type, tmdb_id, region, title, title_type
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (*key, region, title.strip(), title_type),
            )

    def _store_lists(self, response: object, key: tuple[str, int]) -> int:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return 0
        added = 0
        for item in response["results"]:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if raw_id is None or isinstance(raw_id, bool):
                continue
            list_id = str(raw_id).strip()
            name = item.get("name")
            if not list_id or not isinstance(name, str) or not name.strip():
                continue
            desc = item.get("description") if isinstance(item.get("description"), str) else None
            fav_cnt = item.get("favorite_count")
            fav_cnt = int(fav_cnt) if isinstance(fav_cnt, int) and not isinstance(fav_cnt, bool) else None
            item_cnt = item.get("item_count")
            item_cnt = int(item_cnt) if isinstance(item_cnt, int) and not isinstance(item_cnt, bool) else None
            lang = item.get("iso_639_1") if isinstance(item.get("iso_639_1"), str) else None
            self.connection.execute(
                """
                INSERT INTO tmdb_lists (list_id, name, description, favorite_count, item_count, iso_639_1)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(list_id) DO UPDATE SET
                    name = excluded.name,
                    description = COALESCE(excluded.description, tmdb_lists.description),
                    favorite_count = COALESCE(excluded.favorite_count, tmdb_lists.favorite_count),
                    item_count = COALESCE(excluded.item_count, tmdb_lists.item_count),
                    iso_639_1 = COALESCE(excluded.iso_639_1, tmdb_lists.iso_639_1)
                """,
                (list_id, name.strip()[:300], desc[:1000] if desc else None, fav_cnt, item_cnt, lang),
            )
            added += self.connection.execute(
                """
                INSERT OR IGNORE INTO media_lists (media_type, tmdb_id, list_id)
                VALUES (?, ?, ?)
                """,
                (*key, list_id),
            ).rowcount
        return added

    def _store_translations(self, response: object, key: tuple[str, int]) -> int:
        if not isinstance(response, dict) or not isinstance(response.get("translations"), list):
            return 0
        added = 0
        for entry in response["translations"][:80]:
            if not isinstance(entry, dict):
                continue
            iso_639 = entry.get("iso_639_1")
            if not isinstance(iso_639, str) or not iso_639.strip():
                continue
            iso_3166 = entry.get("iso_3166_1") if isinstance(entry.get("iso_3166_1"), str) else ""
            eng_name = entry.get("english_name") if isinstance(entry.get("english_name"), str) else None
            data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
            t_title = data.get("title") or data.get("name")
            t_title = t_title.strip()[:400] if isinstance(t_title, str) and t_title.strip() else None
            t_overview = data.get("overview")
            t_overview = t_overview.strip()[:4000] if isinstance(t_overview, str) and t_overview.strip() else None
            t_tagline = data.get("tagline")
            t_tagline = t_tagline.strip()[:500] if isinstance(t_tagline, str) and t_tagline.strip() else None
            if not t_title and not t_overview:
                continue
            added += self.connection.execute(
                """
                INSERT OR REPLACE INTO media_translations (
                    media_type, tmdb_id, iso_639_1, iso_3166_1, english_name,
                    title, overview, tagline
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (*key, iso_639.strip().lower(), iso_3166.strip().upper(), eng_name, t_title, t_overview, t_tagline),
            ).rowcount
        return added

    def _store_images(self, response: object, key: tuple[str, int]) -> int:
        if not isinstance(response, dict):
            return 0
        added = 0
        for bucket, img_type, cap in (("posters", "poster", 25), ("backdrops", "backdrop", 20), ("logos", "logo", 15)):
            entries = response.get(bucket)
            if not isinstance(entries, list):
                continue
            for img in entries[:cap]:
                if not isinstance(img, dict):
                    continue
                fpath = img.get("file_path")
                if not isinstance(fpath, str) or not fpath.strip():
                    continue
                lang = img.get("iso_639_1") if isinstance(img.get("iso_639_1"), str) else None
                width = img.get("width") if isinstance(img.get("width"), int) and not isinstance(img.get("width"), bool) else None
                height = img.get("height") if isinstance(img.get("height"), int) and not isinstance(img.get("height"), bool) else None
                vavg = img.get("vote_average") if isinstance(img.get("vote_average"), (int, float)) and not isinstance(img.get("vote_average"), bool) else None
                vcnt = img.get("vote_count") if isinstance(img.get("vote_count"), int) and not isinstance(img.get("vote_count"), bool) else None
                added += self.connection.execute(
                    """
                    INSERT OR IGNORE INTO media_images (
                        media_type, tmdb_id, image_type, file_path,
                        iso_639_1, width, height, vote_average, vote_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*key, img_type, fpath.strip(), lang, width, height, vavg, vcnt),
                ).rowcount
        return added

    def append_deep_pages_data(
        self,
        key: tuple[str, int],
        *,
        lists_responses: list[dict[str, Any]] | None = None,
        reviews_responses: list[dict[str, Any]] | None = None,
        recommendations_responses: list[dict[str, Any]] | None = None,
    ) -> dict[str, int]:
        """Append page 2+ lists, reviews, and recommendations without overwriting page 1."""
        deltas: dict[str, int] = {}
        with self._write_tx():
            if lists_responses:
                added_lists = 0
                for resp in lists_responses:
                    added_lists += self._store_lists(resp, key)
                if added_lists:
                    deltas["media_lists"] = added_lists
            if reviews_responses:
                for resp in reviews_responses:
                    self._store_reviews(resp, key)
            if recommendations_responses:
                # Offset rank_order by existing recommendations count
                base_rank = int(
                    self.connection.execute(
                        "SELECT COALESCE(MAX(rank_order), -1) + 1 FROM media_edges WHERE source_type = ? AND source_id = ? AND edge_kind = 'recommendation'",
                        key,
                    ).fetchone()[0]
                )
                added_edges = 0
                for resp in recommendations_responses:
                    if not isinstance(resp, dict) or not isinstance(resp.get("results"), list):
                        continue
                    source_type, source_id = key
                    for item in resp["results"]:
                        if not isinstance(item, dict):
                            continue
                        target_id = item.get("id")
                        if isinstance(target_id, bool) or not isinstance(target_id, int) or target_id <= 0:
                            continue
                        raw_mt = item.get("media_type")
                        target_type = raw_mt if raw_mt in ("movie", "tv") else source_type
                        target_title = item.get("title") or item.get("name")
                        pop = item.get("popularity")
                        vavg = item.get("vote_average")
                        rc = self.connection.execute(
                            """
                            INSERT OR IGNORE INTO media_edges (
                                source_type, source_id, edge_kind, target_type, target_id,
                                rank_order, target_title, target_popularity, target_vote_average
                            ) VALUES (?, ?, 'recommendation', ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                source_type,
                                source_id,
                                target_type,
                                target_id,
                                base_rank,
                                target_title if isinstance(target_title, str) else None,
                                pop if isinstance(pop, (int, float)) and not isinstance(pop, bool) else None,
                                vavg if isinstance(vavg, (int, float)) and not isinstance(vavg, bool) else None,
                            ),
                        ).rowcount
                        if rc:
                            base_rank += 1
                            added_edges += rc
                if added_edges:
                    deltas["media_edges"] = added_edges
            self._bump_table_counts(deltas)
        return deltas

    def mark_enrichment_progress(
        self,
        stage: str,
        entity_type: str,
        entity_id: str | int,
        status: str,
        *,
        pages_fetched: int = 1,
        total_pages: int = 1,
        error: str | None = None,
        in_tx: bool = False,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        ctx = nullcontext(self.connection) if in_tx else self._write_tx()
        with ctx:
            self.connection.execute(
                """
                INSERT INTO enrichment_progress_state (
                    stage, entity_type, entity_id, status, pages_fetched, total_pages, error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(stage, entity_type, entity_id) DO UPDATE SET
                    status = excluded.status,
                    pages_fetched = excluded.pages_fetched,
                    total_pages = excluded.total_pages,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (stage, entity_type, str(entity_id), status, int(pages_fetched), int(total_pages), error, now),
            )

    def store_person_details(self, payload: dict[str, Any]) -> None:
        pid = payload.get("id")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            raise ValueError("TMDB person payload missing valid integer id")
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"TMDB person {pid} has no name")
        now = datetime.now(timezone.utc).isoformat()
        pop = payload.get("popularity")
        pop_val = float(pop) if isinstance(pop, (int, float)) and not isinstance(pop, bool) else None
        gender = payload.get("gender")
        gender_val = int(gender) if isinstance(gender, int) and not isinstance(gender, bool) else None
        with self._write_tx():
            self.connection.execute(
                """
                INSERT INTO people (
                    id, name, known_for_department, gender, popularity, profile_path,
                    biography, birthday, deathday, place_of_birth, imdb_id, homepage, details_fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    known_for_department = COALESCE(excluded.known_for_department, people.known_for_department),
                    gender = COALESCE(excluded.gender, people.gender),
                    popularity = COALESCE(excluded.popularity, people.popularity),
                    profile_path = COALESCE(excluded.profile_path, people.profile_path),
                    biography = excluded.biography,
                    birthday = excluded.birthday,
                    deathday = excluded.deathday,
                    place_of_birth = excluded.place_of_birth,
                    imdb_id = excluded.imdb_id,
                    homepage = excluded.homepage,
                    details_fetched_at = excluded.details_fetched_at
                """,
                (
                    pid,
                    name.strip(),
                    payload.get("known_for_department") if isinstance(payload.get("known_for_department"), str) else None,
                    gender_val,
                    pop_val,
                    payload.get("profile_path") if isinstance(payload.get("profile_path"), str) else None,
                    payload.get("biography").strip()[:8000] if isinstance(payload.get("biography"), str) and payload.get("biography").strip() else None,
                    payload.get("birthday") if isinstance(payload.get("birthday"), str) and payload.get("birthday") else None,
                    payload.get("deathday") if isinstance(payload.get("deathday"), str) and payload.get("deathday") else None,
                    payload.get("place_of_birth") if isinstance(payload.get("place_of_birth"), str) and payload.get("place_of_birth") else None,
                    payload.get("imdb_id") if isinstance(payload.get("imdb_id"), str) and payload.get("imdb_id") else None,
                    payload.get("homepage") if isinstance(payload.get("homepage"), str) and payload.get("homepage") else None,
                    now,
                ),
            )

    def store_collection_details(self, payload: dict[str, Any]) -> None:
        cid = payload.get("id")
        if isinstance(cid, bool) or not isinstance(cid, int) or cid <= 0:
            raise ValueError("TMDB collection payload missing valid integer id")
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"TMDB collection {cid} has no name")
        now = datetime.now(timezone.utc).isoformat()
        parts = payload.get("parts") if isinstance(payload.get("parts"), list) else []
        compact_parts = [
            {
                "id": p.get("id"),
                "title": p.get("title") or p.get("name"),
                "release_date": p.get("release_date"),
                "vote_average": p.get("vote_average"),
            }
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("id"), int)
        ]
        with self._write_tx():
            self.connection.execute(
                """
                INSERT INTO collections (
                    id, name, poster_path, backdrop_path, overview, parts_json, details_fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    poster_path = COALESCE(excluded.poster_path, collections.poster_path),
                    backdrop_path = COALESCE(excluded.backdrop_path, collections.backdrop_path),
                    overview = excluded.overview,
                    parts_json = excluded.parts_json,
                    details_fetched_at = excluded.details_fetched_at
                """,
                (
                    cid,
                    name.strip(),
                    payload.get("poster_path") if isinstance(payload.get("poster_path"), str) else None,
                    payload.get("backdrop_path") if isinstance(payload.get("backdrop_path"), str) else None,
                    payload.get("overview").strip()[:4000] if isinstance(payload.get("overview"), str) and payload.get("overview").strip() else None,
                    json.dumps(compact_parts, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )

    def store_tv_season_details(
        self,
        tmdb_id: int,
        payload: dict[str, Any],
        *,
        in_tx: bool = False,
    ) -> int:
        snum = payload.get("season_number")
        if isinstance(snum, bool) or not isinstance(snum, int) or snum < 0:
            raise ValueError(f"TV {tmdb_id} season payload missing valid season_number")
        episodes = payload.get("episodes") if isinstance(payload.get("episodes"), list) else []
        now = datetime.now(timezone.utc).isoformat()
        vavg = payload.get("vote_average")
        vavg_val = float(vavg) if isinstance(vavg, (int, float)) and not isinstance(vavg, bool) else None
        ep_count = len(episodes)
        ep_rows: list[tuple[Any, ...]] = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            enum = ep.get("episode_number")
            if isinstance(enum, bool) or not isinstance(enum, int) or enum < 0:
                continue
            rt = ep.get("runtime")
            rt_val = int(rt) if isinstance(rt, int) and not isinstance(rt, bool) and rt >= 0 else None
            eva = ep.get("vote_average")
            eva_val = float(eva) if isinstance(eva, (int, float)) and not isinstance(eva, bool) else None
            evc = ep.get("vote_count")
            evc_val = int(evc) if isinstance(evc, int) and not isinstance(evc, bool) and evc >= 0 else None
            guests = ep.get("guest_stars") if isinstance(ep.get("guest_stars"), list) else []
            guest_slim = [
                {"id": g.get("id"), "name": g.get("name"), "character": g.get("character")}
                for g in guests[:12]
                if isinstance(g, dict) and isinstance(g.get("id"), int)
            ]
            ep_rows.append(
                (
                    tmdb_id,
                    snum,
                    enum,
                    ep.get("name") if isinstance(ep.get("name"), str) else None,
                    ep.get("overview").strip()[:2000] if isinstance(ep.get("overview"), str) and ep.get("overview").strip() else None,
                    ep.get("air_date") if isinstance(ep.get("air_date"), str) else None,
                    rt_val,
                    eva_val,
                    evc_val,
                    ep.get("still_path") if isinstance(ep.get("still_path"), str) else None,
                    json.dumps(guest_slim, ensure_ascii=False, separators=(",", ":")) if guest_slim else None,
                )
            )
        ctx = nullcontext(self.connection) if in_tx else self._write_tx()
        with ctx:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO tv_seasons (
                    tmdb_id, season_number, name, overview, air_date,
                    episode_count, vote_average, poster_path, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tmdb_id,
                    snum,
                    payload.get("name") if isinstance(payload.get("name"), str) else None,
                    payload.get("overview").strip()[:3000] if isinstance(payload.get("overview"), str) and payload.get("overview").strip() else None,
                    payload.get("air_date") if isinstance(payload.get("air_date"), str) else None,
                    ep_count,
                    vavg_val,
                    payload.get("poster_path") if isinstance(payload.get("poster_path"), str) else None,
                    now,
                ),
            )
            if ep_rows:
                self.connection.executemany(
                    """
                    INSERT OR REPLACE INTO tv_episodes (
                        tmdb_id, season_number, episode_number, name, overview,
                        air_date, runtime, vote_average, vote_count, still_path, guest_stars_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ep_rows,
                )
        return len(ep_rows)

    def upsert_imdb_ratings_batch(self, rows: list[tuple[str, float, int, str]]) -> int:
        if not rows:
            return 0
        with self._write_tx():
            self.connection.executemany(
                """
                INSERT INTO imdb_ratings (imdb_id, average_rating, num_votes, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(imdb_id) DO UPDATE SET
                    average_rating = excluded.average_rating,
                    num_votes = excluded.num_votes,
                    updated_at = excluded.updated_at
                """,
                rows,
            )
        return len(rows)

    def upsert_wikidata_metadata_batch(self, rows: list[tuple[Any, ...]]) -> int:
        if not rows:
            return 0
        with self._write_tx():
            self.connection.executemany(
                """
                INSERT INTO wikidata_metadata (
                    wikidata_id, awards_json, nominations_json, movements_json,
                    based_on_json, rotten_tomatoes_id, metacritic_id, letterboxd_id,
                    award_count, fetched_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(wikidata_id) DO UPDATE SET
                    awards_json = excluded.awards_json,
                    nominations_json = excluded.nominations_json,
                    movements_json = excluded.movements_json,
                    based_on_json = excluded.based_on_json,
                    rotten_tomatoes_id = excluded.rotten_tomatoes_id,
                    metacritic_id = excluded.metacritic_id,
                    letterboxd_id = excluded.letterboxd_id,
                    award_count = excluded.award_count,
                    fetched_at = excluded.fetched_at,
                    status = excluded.status
                """,
                rows,
            )
        return len(rows)

    def upsert_popularity_momentum_batch(self, rows: list[tuple[Any, ...]]) -> int:
        if not rows:
            return 0
        with self._write_tx():
            self.connection.executemany(
                """
                INSERT INTO media_popularity_momentum (
                    media_type, tmdb_id, latest_date, latest_popularity,
                    prev_popularity, delta_1d, delta_7d, velocity_ratio, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_type, tmdb_id) DO UPDATE SET
                    latest_date = excluded.latest_date,
                    latest_popularity = excluded.latest_popularity,
                    prev_popularity = excluded.prev_popularity,
                    delta_1d = excluded.delta_1d,
                    delta_7d = excluded.delta_7d,
                    velocity_ratio = excluded.velocity_ratio,
                    updated_at = excluded.updated_at
                """,
                rows,
            )
        return len(rows)

    def get_mining_overview(self) -> dict[str, Any]:
        """Return fast coverage counts for every deep-mining & enrichment stage."""
        cached_counts = {
            row[0]: int(row[1])
            for row in self.connection.execute(
                "SELECT table_name, row_count FROM table_row_counts"
            ).fetchall()
        }
        catalog_total = cached_counts.get("media_catalog") or int(
            self.connection.execute("SELECT COUNT(*) FROM media_catalog").fetchone()[0]
        )
        raw_total = int(
            self.connection.execute("SELECT COUNT(*) FROM media_raw_payloads").fetchone()[0]
        )
        lists_links = int(
            self.connection.execute("SELECT COUNT(*) FROM media_lists").fetchone()[0]
        )
        unique_lists = int(
            self.connection.execute("SELECT COUNT(*) FROM tmdb_lists").fetchone()[0]
        )
        translations_total = int(
            self.connection.execute("SELECT COUNT(*) FROM media_translations").fetchone()[0]
        )
        images_total = int(
            self.connection.execute("SELECT COUNT(*) FROM media_images").fetchone()[0]
        )
        imdb_total = int(
            self.connection.execute("SELECT COUNT(*) FROM imdb_ratings").fetchone()[0]
        )
        wikidata_total = int(
            self.connection.execute("SELECT COUNT(*) FROM wikidata_metadata").fetchone()[0]
        )
        collections_total = int(
            self.connection.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
        )
        collections_enriched = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM collections WHERE details_fetched_at IS NOT NULL"
            ).fetchone()[0]
        )
        collections_not_found = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM enrichment_progress_state WHERE stage = 'collection_details' AND status = 'not_found'"
            ).fetchone()[0]
        )
        collections_checked = min(collections_total, collections_enriched + collections_not_found)
        people_total = cached_counts.get("people") or int(
            self.connection.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        )
        people_enriched = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM enrichment_progress_state WHERE stage = 'person_details' AND status = 'fetched'"
            ).fetchone()[0]
        )
        tv_seasons_total = int(
            self.connection.execute("SELECT COUNT(*) FROM tv_seasons").fetchone()[0]
        )
        tv_episodes_total = int(
            self.connection.execute("SELECT COUNT(*) FROM tv_episodes").fetchone()[0]
        )
        tv_series_enriched = int(
            self.connection.execute("SELECT COUNT(DISTINCT tmdb_id) FROM tv_seasons").fetchone()[0]
        )
        tv_series_not_found = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM enrichment_progress_state WHERE stage = 'tv_seasons' AND status = 'not_found'"
            ).fetchone()[0]
        )
        tv_series_total = cached_counts.get("tv_id_inventory") or int(
            self.connection.execute(
                "SELECT COUNT(*) FROM media_catalog WHERE media_type = 'tv' AND adult = 0"
            ).fetchone()[0]
        )
        deep_pages_done = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM enrichment_progress_state WHERE stage = 'deep_pages' AND status = 'fetched'"
            ).fetchone()[0]
        )
        imdb_eligible = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM media_catalog WHERE imdb_id IS NOT NULL"
            ).fetchone()[0]
        )
        wikidata_eligible = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM media_catalog WHERE wikidata_id IS NOT NULL"
            ).fetchone()[0]
        )
        if raw_total <= 50_000:
            indexed_archive_titles = int(
                self.connection.execute(
                    "SELECT COUNT(*) FROM (SELECT DISTINCT media_type, tmdb_id FROM media_translations UNION SELECT DISTINCT media_type, tmdb_id FROM media_lists UNION SELECT DISTINCT media_type, tmdb_id FROM media_images)"
                ).fetchone()[0]
            )
        else:
            # Fast indexed count of titles processed by Local Raw JSON Re-Index
            indexed_archive_titles = int(
                self.connection.execute(
                    "SELECT COUNT(*) FROM enrichment_progress_state WHERE stage = 'local_reindex' AND status = 'fetched'"
                ).fetchone()[0]
            )
        momentum_total = int(
            self.connection.execute("SELECT COUNT(*) FROM media_popularity_momentum").fetchone()[0]
        )
        latest_momentum_row = self.connection.execute(
            "SELECT MAX(latest_date) FROM media_popularity_momentum"
        ).fetchone()

        def _pct(done: int, total: int) -> float:
            if total <= 0:
                return 0.0
            if done >= total:
                return 100.0
            raw_pct = (done / total) * 100.0
            return round(min(99.99, raw_pct), 2)

        return {
            "catalogTotal": catalog_total,
            "rawPayloads": {
                "stored": raw_total,
                "missing": max(0, catalog_total - raw_total),
                "percent": _pct(raw_total, catalog_total),
            },
            "normalizedArchives": {
                "mediaLists": lists_links,
                "uniqueLists": unique_lists,
                "translations": translations_total,
                "images": images_total,
                "indexedTitles": indexed_archive_titles,
                "total": raw_total,
                "percent": _pct(indexed_archive_titles, raw_total),
            },
            "deepPages": {
                "completedTitles": deep_pages_done,
                "total": raw_total,
                "percent": _pct(deep_pages_done, raw_total),
            },
            "imdbRatings": {
                "stored": imdb_total,
                "total": imdb_eligible,
                "percent": _pct(imdb_total, imdb_eligible),
            },
            "wikidata": {
                "stored": wikidata_total,
                "total": wikidata_eligible,
                "percent": _pct(wikidata_total, wikidata_eligible),
            },
            "collections": {
                "enriched": collections_enriched,
                "notFound": collections_not_found,
                "checked": collections_checked,
                "total": collections_total,
                "percent": _pct(collections_checked, collections_total),
            },
            "people": {
                "enriched": people_enriched,
                "total": people_total,
                "percent": _pct(people_enriched, people_total),
            },
            "tvSeasons": {
                "seasons": tv_seasons_total,
                "episodes": tv_episodes_total,
                "enrichedSeries": tv_series_enriched,
                "notFoundSeries": tv_series_not_found,
                "totalSeries": tv_series_total,
                "percent": _pct(tv_series_enriched + tv_series_not_found, tv_series_total),
            },
            "popularityMomentum": {
                "tracked": momentum_total,
                "total": catalog_total,
                "percent": _pct(momentum_total, catalog_total),
                "latestDate": latest_momentum_row[0] if latest_momentum_row else None,
            },
        }

    def _store_named_links(
        self,
        items: object,
        entity_table: str,
        link_table: str,
        id_column: str,
        key: tuple[str, int],
    ) -> int:
        if not isinstance(items, list):
            return 0
        added = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            entity_id = item.get("id")
            name = item.get("name")
            if not isinstance(entity_id, int) or isinstance(entity_id, bool):
                continue
            if not isinstance(name, str) or not name.strip():
                continue
            self.connection.execute(
                f"""
                INSERT INTO {entity_table} (id, name) VALUES (?, ?)
                ON CONFLICT (id) DO UPDATE SET name = excluded.name
                """,
                (entity_id, name),
            )
            added += self.connection.execute(
                f"INSERT OR IGNORE INTO {link_table} (media_type, tmdb_id, {id_column}) VALUES (?, ?, ?)",
                (*key, entity_id),
            ).rowcount
        return added

    def _upsert_person(self, person: dict[str, Any]) -> int | None:
        person_id = person.get("id")
        name = person.get("name")
        if not isinstance(person_id, int) or isinstance(person_id, bool) or person_id <= 0:
            return None
        if not isinstance(name, str) or not name.strip():
            return None
        popularity = person.get("popularity")
        if isinstance(popularity, bool) or not isinstance(popularity, (int, float)):
            popularity = None
        self.connection.execute(
            """
            INSERT INTO people (
                id, name, original_name, known_for_department, gender, popularity, profile_path
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                name = excluded.name,
                original_name = COALESCE(excluded.original_name, people.original_name),
                known_for_department = COALESCE(excluded.known_for_department, people.known_for_department),
                gender = COALESCE(excluded.gender, people.gender),
                popularity = COALESCE(excluded.popularity, people.popularity),
                profile_path = COALESCE(excluded.profile_path, people.profile_path)
            """,
            (
                person_id,
                name.strip(),
                person.get("original_name"),
                person.get("known_for_department"),
                person.get("gender"),
                popularity,
                person.get("profile_path"),
            ),
        )
        return person_id

    def _store_credits(
        self, credits: object, key: tuple[str, int], *, compact: bool = False
    ) -> int:
        if not isinstance(credits, dict):
            return 0
        key_jobs = {
            "Director",
            "Creator",
            "Screenplay",
            "Writer",
            "Original Music Composer",
        }
        added = 0
        for credit_type in ("cast", "crew"):
            items = credits.get(credit_type)
            if not isinstance(items, list):
                continue
            if compact and credit_type == "cast":
                items = items[:10]
            for index, person in enumerate(items):
                if not isinstance(person, dict):
                    continue
                if compact and credit_type == "crew" and person.get("job") not in key_jobs:
                    continue
                person_id = self._upsert_person(person)
                if person_id is None:
                    continue
                credit_id = person.get("credit_id")
                if not isinstance(credit_id, str) or not credit_id:
                    credit_id = f"{credit_type}:{person_id}:{index}"
                added += self.connection.execute(
                    """
                    INSERT OR IGNORE INTO media_credits (
                        media_type, tmdb_id, credit_type, credit_id, person_id,
                        department, job, character, billing_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        *key,
                        credit_type,
                        credit_id,
                        person_id,
                        person.get("department"),
                        person.get("job"),
                        person.get("character"),
                        person.get("order") if credit_type == "cast" else None,
                    ),
                ).rowcount
        return added

    def _store_tv_credits(
        self,
        created_by: object,
        aggregate_credits: object,
        fallback_credits: object,
        key: tuple[str, int],
        *,
        compact: bool = False,
    ) -> int:
        key_jobs = {
            "Director",
            "Creator",
            "Screenplay",
            "Writer",
            "Original Music Composer",
        }
        added = 0
        if isinstance(created_by, list):
            for idx, creator in enumerate(created_by):
                if not isinstance(creator, dict):
                    continue
                person_id = self._upsert_person(creator)
                if person_id is None:
                    continue
                cid = str(creator.get("credit_id") or f"creator:{person_id}:{idx}")
                added += self.connection.execute(
                    """
                    INSERT OR IGNORE INTO media_credits (
                        media_type, tmdb_id, credit_type, credit_id, person_id,
                        department, job, character, billing_order
                    ) VALUES (?, ?, 'crew', ?, ?, 'Writing', 'Creator', NULL, ?)
                    """,
                    (*key, cid, person_id, idx),
                ).rowcount

        cast_cap = 40 if compact else 100
        crew_cap = 30 if compact else 80

        if isinstance(aggregate_credits, dict) and (
            isinstance(aggregate_credits.get("cast"), list)
            or isinstance(aggregate_credits.get("crew"), list)
        ):
            cast_items = aggregate_credits.get("cast")
            if isinstance(cast_items, list):
                for idx, person in enumerate(cast_items[:cast_cap]):
                    if not isinstance(person, dict):
                        continue
                    person_id = self._upsert_person(person)
                    if person_id is None:
                        continue
                    roles = person.get("roles")
                    character = None
                    cid = f"tv_cast:{person_id}:{idx}"
                    if isinstance(roles, list) and roles and isinstance(roles[0], dict):
                        character = roles[0].get("character")
                        if isinstance(roles[0].get("credit_id"), str) and roles[0]["credit_id"]:
                            cid = roles[0]["credit_id"]
                    order = person.get("order")
                    billing = order if isinstance(order, int) and not isinstance(order, bool) else idx
                    added += self.connection.execute(
                        """
                        INSERT OR IGNORE INTO media_credits (
                            media_type, tmdb_id, credit_type, credit_id, person_id,
                            department, job, character, billing_order
                        ) VALUES (?, ?, 'cast', ?, ?, 'Acting', NULL, ?, ?)
                        """,
                        (*key, cid, person_id, character, billing),
                    ).rowcount

            crew_items = aggregate_credits.get("crew")
            if isinstance(crew_items, list):
                for idx, person in enumerate(crew_items[:crew_cap]):
                    if not isinstance(person, dict):
                        continue
                    dept = person.get("department")
                    jobs = person.get("jobs")
                    if not isinstance(jobs, list) or not jobs:
                        continue
                    filtered_jobs = [
                        j
                        for j in jobs[:3]
                        if isinstance(j, dict)
                        and isinstance(j.get("job"), str)
                        and j.get("job")
                        and (not compact or j.get("job") in key_jobs)
                    ]
                    if not filtered_jobs:
                        continue
                    person_id = self._upsert_person(person)
                    if person_id is None:
                        continue
                    for j_idx, job_obj in enumerate(filtered_jobs):
                        jname = job_obj["job"]
                        cid = str(
                            job_obj.get("credit_id")
                            or f"tv_crew:{person_id}:{idx}:{j_idx}"
                        )
                        added += self.connection.execute(
                            """
                            INSERT OR IGNORE INTO media_credits (
                                media_type, tmdb_id, credit_type, credit_id, person_id,
                                department, job, character, billing_order
                            ) VALUES (?, ?, 'crew', ?, ?, ?, ?, NULL, NULL)
                            """,
                            (*key, cid, person_id, dept, jname),
                        ).rowcount
            return added

        if isinstance(fallback_credits, dict):
            for credit_type in ("cast", "crew"):
                items = fallback_credits.get(credit_type)
                if not isinstance(items, list):
                    continue
                cap = cast_cap if credit_type == "cast" else crew_cap
                for idx, person in enumerate(items[:cap]):
                    if not isinstance(person, dict):
                        continue
                    if compact and credit_type == "crew" and person.get("job") not in key_jobs:
                        continue
                    person_id = self._upsert_person(person)
                    if person_id is None:
                        continue
                    cid = str(person.get("credit_id") or f"tv_{credit_type}:{person_id}:{idx}")
                    added += self.connection.execute(
                        """
                        INSERT OR IGNORE INTO media_credits (
                            media_type, tmdb_id, credit_type, credit_id, person_id,
                            department, job, character, billing_order
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            *key,
                            credit_type,
                            cid,
                            person_id,
                            person.get("department"),
                            person.get("job"),
                            person.get("character"),
                            person.get("order") if credit_type == "cast" else None,
                        ),
                    ).rowcount
        return added

    def _store_companies(self, items: object, key: tuple[str, int]) -> None:
        if not isinstance(items, list):
            return
        for company in items:
            if not isinstance(company, dict):
                continue
            company_id = company.get("id")
            name = company.get("name")
            if not isinstance(company_id, int) or isinstance(company_id, bool):
                continue
            if not isinstance(name, str) or not name.strip():
                continue
            self.connection.execute(
                """
                INSERT INTO production_companies (id, name, origin_country, logo_path)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    name = excluded.name, origin_country = excluded.origin_country,
                    logo_path = excluded.logo_path
                """,
                (company_id, name, company.get("origin_country"), company.get("logo_path")),
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO media_companies (media_type, tmdb_id, company_id) VALUES (?, ?, ?)",
                (*key, company_id),
            )

    def _store_networks(self, items: object, key: tuple[str, int]) -> None:
        if not isinstance(items, list):
            return
        for network in items:
            if not isinstance(network, dict):
                continue
            network_id = network.get("id")
            name = network.get("name")
            if not isinstance(network_id, int) or isinstance(network_id, bool) or network_id <= 0:
                continue
            if not isinstance(name, str) or not name.strip():
                continue
            self.connection.execute(
                """
                INSERT INTO tv_networks (id, name, origin_country, logo_path)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    name = excluded.name,
                    origin_country = COALESCE(excluded.origin_country, tv_networks.origin_country),
                    logo_path = COALESCE(excluded.logo_path, tv_networks.logo_path)
                """,
                (network_id, name.strip(), network.get("origin_country"), network.get("logo_path")),
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO media_networks (media_type, tmdb_id, network_id) VALUES (?, ?, ?)",
                (*key, network_id),
            )

    def _store_countries(self, items: object, key: tuple[str, int]) -> None:
        if not isinstance(items, list):
            return
        for country in items:
            if not isinstance(country, dict):
                continue
            code, name = country.get("iso_3166_1"), country.get("name")
            if not isinstance(code, str) or not code or not isinstance(name, str) or not name:
                continue
            self.connection.execute(
                """
                INSERT INTO production_countries (iso_3166_1, name) VALUES (?, ?)
                ON CONFLICT (iso_3166_1) DO UPDATE SET name = excluded.name
                """,
                (code, name),
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO media_countries (media_type, tmdb_id, iso_3166_1) VALUES (?, ?, ?)",
                (*key, code),
            )

    def _store_languages(self, items: object, key: tuple[str, int]) -> None:
        if not isinstance(items, list):
            return
        for language in items:
            if not isinstance(language, dict):
                continue
            code, english_name = language.get("iso_639_1"), language.get("english_name")
            if (
                not isinstance(code, str)
                or not code
                or not isinstance(english_name, str)
                or not english_name
            ):
                continue
            self.connection.execute(
                """
                INSERT INTO spoken_languages (iso_639_1, english_name, name) VALUES (?, ?, ?)
                ON CONFLICT (iso_639_1) DO UPDATE SET
                    english_name = excluded.english_name, name = excluded.name
                """,
                (code, english_name, language.get("name")),
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO media_languages (media_type, tmdb_id, iso_639_1) VALUES (?, ?, ?)",
                (*key, code),
            )

    def _store_release_dates(self, response: object, tmdb_id: int) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return
        for region in response["results"]:
            if not isinstance(region, dict) or not isinstance(region.get("release_dates"), list):
                continue
            region_code = region.get("iso_3166_1")
            if not isinstance(region_code, str) or not region_code:
                continue
            for release in region["release_dates"]:
                if not isinstance(release, dict):
                    continue
                release_date = release.get("release_date")
                if not isinstance(release_date, str) or not release_date:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO movie_release_dates (
                        media_type, tmdb_id, region, certification, release_date, release_type, note
                    ) VALUES ('movie', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tmdb_id,
                        region_code,
                        release.get("certification") or "",
                        release_date,
                        release.get("type") if isinstance(release.get("type"), int) else 0,
                        release.get("note") or "",
                    ),
                )

    def _store_tv_content_ratings(self, response: object, tmdb_id: int) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return
        for entry in response["results"]:
            if not isinstance(entry, dict):
                continue
            region = entry.get("iso_3166_1")
            rating = entry.get("rating")
            if not (
                isinstance(region, str)
                and region.strip()
                and isinstance(rating, str)
                and rating.strip()
            ):
                continue
            self.connection.execute(
                """
                INSERT OR IGNORE INTO tv_content_ratings (media_type, tmdb_id, region, rating)
                VALUES ('tv', ?, ?, ?)
                """,
                (tmdb_id, region.strip(), rating.strip()),
            )

    def record_interaction(self, event: InteractionEvent) -> dict[str, Any]:
        with self._write_tx():
            self._upsert_interaction_event(event)
        return self.get_user_media_signals(
            event.key.tmdb_id, event.key.media_type.value, event.user_id
        )

    def _upsert_interaction_event(self, event: InteractionEvent) -> None:
        if event.source_key:
            self.connection.execute(
                """
                INSERT INTO interaction_events (
                    event_id, user_id, media_type, tmdb_id, signal_type, note,
                    rating, rewatch_count, acquisition_source, source_context_json,
                    source_key, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, source_key) WHERE source_key IS NOT NULL
                DO UPDATE SET
                    occurred_at = excluded.occurred_at,
                    rating = COALESCE(excluded.rating, interaction_events.rating),
                    rewatch_count = COALESCE(excluded.rewatch_count, interaction_events.rewatch_count),
                    acquisition_source = COALESCE(excluded.acquisition_source, interaction_events.acquisition_source),
                    source_context_json = COALESCE(excluded.source_context_json, interaction_events.source_context_json)
                """,
                (
                    str(event.event_id),
                    event.user_id,
                    event.key.media_type.value,
                    event.key.tmdb_id,
                    event.signal_type.value,
                    event.note,
                    event.rating,
                    event.rewatch_count,
                    event.acquisition_source,
                    event.source_context_json,
                    event.source_key,
                    event.occurred_at.isoformat(),
                ),
            )
        else:
            self.connection.execute(
                """
                INSERT INTO interaction_events (
                    event_id, user_id, media_type, tmdb_id, signal_type, note,
                    rating, rewatch_count, acquisition_source, source_context_json,
                    source_key, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    str(event.event_id),
                    event.user_id,
                    event.key.media_type.value,
                    event.key.tmdb_id,
                    event.signal_type.value,
                    event.note,
                    event.rating,
                    event.rewatch_count,
                    event.acquisition_source,
                    event.source_context_json,
                    event.occurred_at.isoformat(),
                ),
            )

    def import_cinescope_backup(self, parsed: "ParsedCinescopeBackup") -> dict[str, Any]:
        """Persist a parsed CineScope user backup idempotently and return library enrichment stats."""
        imported_at = datetime.now(timezone.utc).isoformat()
        uid = parsed.user_id

        with self._write_tx():
            self.connection.execute(
                """
                INSERT INTO user_profiles (
                    user_id, display_name, region, allow_adult,
                    preferred_languages_json, favorite_genres_json, favorite_vibes_json,
                    hide_watched, app_version, exported_at, imported_at, raw_settings_json
                ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    region = excluded.region,
                    allow_adult = 0,
                    preferred_languages_json = excluded.preferred_languages_json,
                    favorite_genres_json = excluded.favorite_genres_json,
                    favorite_vibes_json = excluded.favorite_vibes_json,
                    hide_watched = excluded.hide_watched,
                    app_version = excluded.app_version,
                    exported_at = excluded.exported_at,
                    imported_at = excluded.imported_at,
                    raw_settings_json = excluded.raw_settings_json
                """,
                (
                    uid,
                    parsed.display_name,
                    parsed.region,
                    json.dumps(parsed.preferred_languages, separators=(",", ":")),
                    json.dumps(parsed.favorite_genres, separators=(",", ":")),
                    json.dumps(parsed.favorite_vibes, separators=(",", ":")),
                    int(parsed.hide_watched),
                    parsed.app_version,
                    parsed.exported_at.isoformat(),
                    imported_at,
                    json.dumps(parsed.raw_settings, ensure_ascii=False, separators=(",", ":")),
                ),
            )

            self.connection.execute("DELETE FROM user_media_library WHERE user_id = ?", (uid,))
            self.connection.execute("DELETE FROM user_favorite_people WHERE user_id = ?", (uid,))
            self.connection.execute("DELETE FROM user_saved_universes WHERE user_id = ?", (uid,))
            self.connection.execute("DELETE FROM user_tv_progress WHERE user_id = ?", (uid,))
            self.connection.execute("DELETE FROM user_search_history WHERE user_id = ?", (uid,))
            self.connection.execute(
                "DELETE FROM interaction_events WHERE user_id = ? AND source_key LIKE 'cinescope:%'",
                (uid,),
            )

            for item in parsed.library_items:
                self.connection.execute(
                    """
                    INSERT INTO user_media_library (
                        user_id, media_type, tmdb_id, list_state, added_at, watched_at,
                        user_rating, reaction, rewatch_count, is_adult,
                        stub_title, stub_year, stub_poster_path, stub_genres_json,
                        stub_language, stub_vote_average, stub_overview, provenance_json, updated_at
                    ) VALUES (
                        :user_id, :media_type, :tmdb_id, :list_state, :added_at, :watched_at,
                        :user_rating, :reaction, :rewatch_count, :is_adult,
                        :stub_title, :stub_year, :stub_poster_path, :stub_genres_json,
                        :stub_language, :stub_vote_average, :stub_overview, :provenance_json, :updated_at
                    )
                    ON CONFLICT (user_id, media_type, tmdb_id) DO UPDATE SET
                        list_state = CASE
                            WHEN user_media_library.list_state = 'watched' THEN 'watched'
                            ELSE excluded.list_state
                        END,
                        added_at = MIN(user_media_library.added_at, excluded.added_at),
                        watched_at = COALESCE(excluded.watched_at, user_media_library.watched_at),
                        user_rating = COALESCE(excluded.user_rating, user_media_library.user_rating),
                        reaction = COALESCE(excluded.reaction, user_media_library.reaction),
                        rewatch_count = COALESCE(excluded.rewatch_count, user_media_library.rewatch_count),
                        is_adult = MAX(user_media_library.is_adult, excluded.is_adult),
                        stub_title = excluded.stub_title,
                        stub_year = COALESCE(excluded.stub_year, user_media_library.stub_year),
                        stub_poster_path = COALESCE(excluded.stub_poster_path, user_media_library.stub_poster_path),
                        stub_genres_json = excluded.stub_genres_json,
                        stub_language = COALESCE(excluded.stub_language, user_media_library.stub_language),
                        stub_vote_average = COALESCE(excluded.stub_vote_average, user_media_library.stub_vote_average),
                        stub_overview = COALESCE(excluded.stub_overview, user_media_library.stub_overview),
                        provenance_json = excluded.provenance_json,
                        updated_at = excluded.updated_at
                    """,
                    item,
                )

            for person in parsed.favorite_people:
                person_row = {"reaction": None, **person}
                self.connection.execute(
                    """
                    INSERT INTO user_favorite_people (
                        user_id, person_id, name, department, profile_path, is_adult,
                        reaction, known_for_titles, credit_ids_json, top_credits_json, added_at
                    ) VALUES (
                        :user_id, :person_id, :name, :department, :profile_path, :is_adult,
                        :reaction, :known_for_titles, :credit_ids_json, :top_credits_json, :added_at
                    )
                    ON CONFLICT (user_id, person_id) DO UPDATE SET
                        name = excluded.name,
                        department = excluded.department,
                        profile_path = COALESCE(excluded.profile_path, user_favorite_people.profile_path),
                        is_adult = excluded.is_adult,
                        reaction = COALESCE(excluded.reaction, user_favorite_people.reaction),
                        known_for_titles = COALESCE(excluded.known_for_titles, user_favorite_people.known_for_titles),
                        credit_ids_json = excluded.credit_ids_json,
                        top_credits_json = excluded.top_credits_json
                    """,
                    person_row,
                )

            for uni in parsed.saved_universes:
                self.connection.execute(
                    """
                    INSERT INTO user_saved_universes (
                        user_id, entry_id, entry_kind, collection_id, name, overview,
                        poster_path, is_adult, total_parts, parts_json, sibling_franchises_json, added_at
                    ) VALUES (
                        :user_id, :entry_id, :entry_kind, :collection_id, :name, :overview,
                        :poster_path, :is_adult, :total_parts, :parts_json, :sibling_franchises_json, :added_at
                    )
                    ON CONFLICT (user_id, entry_id) DO UPDATE SET
                        name = excluded.name,
                        overview = COALESCE(excluded.overview, user_saved_universes.overview),
                        poster_path = COALESCE(excluded.poster_path, user_saved_universes.poster_path),
                        is_adult = excluded.is_adult,
                        total_parts = excluded.total_parts,
                        parts_json = excluded.parts_json,
                        sibling_franchises_json = excluded.sibling_franchises_json
                    """,
                    uni,
                )

            for prog in parsed.tv_progress:
                self.connection.execute(
                    """
                    INSERT INTO user_tv_progress (
                        user_id, tmdb_id, series_title, total_seasons, total_episodes,
                        total_released_episodes, watched_episodes_count, completion_ratio,
                        is_marked_complete, engagement_state, last_watched_season,
                        last_watched_episode, last_watched_at, updated_at, watched_episodes_json
                    ) VALUES (
                        :user_id, :tmdb_id, :series_title, :total_seasons, :total_episodes,
                        :total_released_episodes, :watched_episodes_count, :completion_ratio,
                        :is_marked_complete, :engagement_state, :last_watched_season,
                        :last_watched_episode, :last_watched_at, :updated_at, :watched_episodes_json
                    )
                    ON CONFLICT (user_id, tmdb_id) DO UPDATE SET
                        series_title = excluded.series_title,
                        total_seasons = MAX(user_tv_progress.total_seasons, excluded.total_seasons),
                        total_episodes = MAX(user_tv_progress.total_episodes, excluded.total_episodes),
                        total_released_episodes = MAX(user_tv_progress.total_released_episodes, excluded.total_released_episodes),
                        watched_episodes_count = MAX(user_tv_progress.watched_episodes_count, excluded.watched_episodes_count),
                        completion_ratio = MAX(user_tv_progress.completion_ratio, excluded.completion_ratio),
                        is_marked_complete = MAX(user_tv_progress.is_marked_complete, excluded.is_marked_complete),
                        engagement_state = excluded.engagement_state,
                        last_watched_season = COALESCE(excluded.last_watched_season, user_tv_progress.last_watched_season),
                        last_watched_episode = COALESCE(excluded.last_watched_episode, user_tv_progress.last_watched_episode),
                        last_watched_at = COALESCE(excluded.last_watched_at, user_tv_progress.last_watched_at),
                        updated_at = excluded.updated_at,
                        watched_episodes_json = excluded.watched_episodes_json
                    """,
                    prog,
                )

            for sh in parsed.search_history:
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO user_search_history (
                        user_id, query, occurred_at, timestamp_ms
                    ) VALUES (:user_id, :query, :occurred_at, :timestamp_ms)
                    """,
                    sh,
                )

            for event in parsed.events:
                self._upsert_interaction_event(event)

            for tbl in (
                "user_profiles",
                "user_media_library",
                "user_favorite_people",
                "user_saved_universes",
                "user_tv_progress",
                "user_search_history",
                "interaction_events",
            ):
                cnt = self.connection.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                self._set_table_count(tbl, cnt)

        hydration_stats = self.user_library_hydration_status(uid)
        return {**parsed.summary, "hydration": hydration_stats}

    def user_library_hydration_status(self, user_id: str = "local") -> dict[str, int]:
        rows = self.connection.execute(
            """
            SELECT
                uml.media_type,
                COUNT(*) AS total,
                SUM(CASE WHEN mc.tmdb_id IS NOT NULL THEN 1 ELSE 0 END) AS enriched
            FROM user_media_library uml
            LEFT JOIN media_catalog mc
              ON mc.media_type = uml.media_type AND mc.tmdb_id = uml.tmdb_id
            WHERE uml.user_id = ?
            GROUP BY uml.media_type
            """,
            (user_id,),
        ).fetchall()
        stats = {
            "moviesTotal": 0,
            "moviesEnriched": 0,
            "moviesMissing": 0,
            "tvTotal": 0,
            "tvEnriched": 0,
            "tvMissing": 0,
            "totalMissing": 0,
        }
        for media_type, total, enriched in rows:
            tot = total or 0
            enr = enriched or 0
            if media_type == "movie":
                stats["moviesTotal"] = tot
                stats["moviesEnriched"] = enr
                stats["moviesMissing"] = max(0, tot - enr)
            elif media_type == "tv":
                stats["tvTotal"] = tot
                stats["tvEnriched"] = enr
                stats["tvMissing"] = max(0, tot - enr)
        stats["totalMissing"] = stats["moviesMissing"] + stats["tvMissing"]
        return stats

    def select_missing_user_library_items(
        self,
        user_id: str = "local",
        media_type: str | None = None,
        retry_failed: bool = True,
        limit: int | None = None,
    ) -> list[tuple[str, int]]:
        """Select (media_type, tmdb_id) in the user's library not yet enriched in media_catalog."""
        conditions = [
            "uml.user_id = ?",
            "COALESCE(uml.is_adult, 0) = 0",
            "mc.tmdb_id IS NULL",
        ]
        params: list[Any] = [user_id]
        if media_type in ("movie", "tv"):
            conditions.append("uml.media_type = ?")
            params.append(media_type)
        if retry_failed:
            conditions.append("(st.status IS NULL OR st.status IN ('fetching', 'failed'))")
        else:
            conditions.append("(st.status IS NULL OR st.status = 'fetching')")

        limit_clause = "LIMIT ?" if limit is not None else ""
        if limit is not None:
            params.append(int(limit))

        rows = self.connection.execute(
            f"""
            SELECT uml.media_type, uml.tmdb_id
            FROM user_media_library uml
            LEFT JOIN media_catalog mc
              ON mc.media_type = uml.media_type AND mc.tmdb_id = uml.tmdb_id
            LEFT JOIN ingestion_state st
              ON st.media_type = uml.media_type AND st.tmdb_id = uml.tmdb_id
            WHERE {' AND '.join(conditions)}
            ORDER BY
                CASE uml.list_state WHEN 'watched' THEN 0 WHEN 'watchlist' THEN 1 ELSE 2 END,
                uml.is_adult ASC,
                uml.updated_at DESC
            {limit_clause}
            """,
            params,
        ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def get_user_media_signals(
        self, tmdb_id: int, media_type: str = "movie", user_id: str = "local"
    ) -> dict[str, bool]:
        rows = self.connection.execute(
            """
            SELECT signal_type
            FROM interaction_events
            WHERE user_id = ? AND media_type = ? AND tmdb_id = ?
            ORDER BY occurred_at ASC, rowid ASC
            """,
            (user_id, media_type, tmdb_id),
        ).fetchall()
        return summarize_signal_stream([row[0] for row in rows])

    def checkpoint_wal_passive(self) -> None:
        """Non-blocking WAL checkpoint so long runs do not stall on store.close()."""
        try:
            self.connection.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass

    def close(self) -> None:
        self.connection.close()


def inspect_catalog_integrity(
    connection: sqlite3.Connection,
    *,
    user_id: str = "local",
    ingestion_running: bool = False,
    deep_check: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Run read-only SQLite + schema + ingestion consistency checks."""
    if deep_check:
        if progress_cb:
            progress_cb(5, 6, "Running SQLite B-tree check (PRAGMA quick_check)…")
        try:
            quick_row = connection.execute("PRAGMA quick_check(1)").fetchone()
            quick_ok = bool(quick_row and str(quick_row[0]).lower() == "ok")
        except sqlite3.Error:
            quick_ok = False

        if progress_cb:
            progress_cb(6, 6, "Verifying foreign key integrity across tables…")
        try:
            fk_violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        except sqlite3.Error:
            fk_violations = 0
    else:
        quick_ok = True
        fk_violations = 0

    st_rows = connection.execute(
        """
        SELECT media_type, status, COUNT(*) AS cnt
        FROM ingestion_state
        GROUP BY media_type, status
        """
    ).fetchall()
    failed_movies = failed_tv = fetching_cnt = not_found_cnt = rejected_cnt = fetched_cnt = 0
    for mtype, status, cnt in st_rows:
        c = int(cnt or 0)
        if status == "failed":
            if mtype == "tv":
                failed_tv += c
            else:
                failed_movies += c
        elif status == "fetching":
            fetching_cnt += c
        elif status == "not_found":
            not_found_cnt += c
        elif status == "rejected":
            rejected_cnt += c
        elif status == "fetched":
            fetched_cnt += c

    if deep_check:
        phantom_fetched = connection.execute(
            """
            SELECT COUNT(*)
            FROM ingestion_state st
            LEFT JOIN media_catalog mc
              ON mc.media_type = st.media_type AND mc.tmdb_id = st.tmdb_id
            WHERE st.status = 'fetched' AND mc.tmdb_id IS NULL
            """
        ).fetchone()[0]

        unindexed_catalog = connection.execute(
            """
            SELECT COUNT(*)
            FROM media_catalog mc
            LEFT JOIN ingestion_state st
              ON st.media_type = mc.media_type AND st.tmdb_id = mc.tmdb_id
            WHERE mc.adult = 0
              AND (st.status IS NULL OR st.status != 'fetched')
            """
        ).fetchone()[0]

        missing_movie_inventory_catalog = connection.execute(
            """
            SELECT COUNT(*)
            FROM movie_id_inventory inv
            LEFT JOIN media_catalog mc
              ON mc.media_type = 'movie' AND mc.tmdb_id = inv.tmdb_id
            WHERE COALESCE(inv.adult, 0) = 0
              AND mc.tmdb_id IS NULL
            """
        ).fetchone()[0]
        missing_tv_inventory_catalog = connection.execute(
            """
            SELECT COUNT(*)
            FROM tv_id_inventory inv
            LEFT JOIN media_catalog mc
              ON mc.media_type = 'tv' AND mc.tmdb_id = inv.tmdb_id
            WHERE COALESCE(inv.adult, 0) = 0
              AND mc.tmdb_id IS NULL
            """
        ).fetchone()[0]

        incomplete_catalog_records = connection.execute(
            """
            SELECT COUNT(*)
            FROM media_catalog
            WHERE adult = 0
              AND (
                  TRIM(COALESCE(title, '')) = ''
                  OR TRIM(COALESCE(overview, '')) = ''
                  OR TRIM(COALESCE(original_language, '')) = ''
                  OR TRIM(COALESCE(status, '')) = ''
                  OR vote_count IS NULL
                  OR (media_type = 'movie' AND TRIM(COALESCE(release_date, '')) = '')
                  OR (media_type = 'tv' AND TRIM(COALESCE(release_date, '')) = '')
                  OR (media_type = 'tv' AND number_of_episodes IS NULL)
              )
            """
        ).fetchone()[0]
    else:
        phantom_fetched = 0
        unindexed_catalog = 0
        missing_movie_inventory_catalog = 0
        missing_tv_inventory_catalog = 0
        incomplete_catalog_records = 0

    lib_gap_rows = connection.execute(
        """
        SELECT COALESCE(st.status, 'pending') AS eff_status, COUNT(*) AS cnt
        FROM user_media_library uml
        LEFT JOIN media_catalog mc
          ON mc.media_type = uml.media_type AND mc.tmdb_id = uml.tmdb_id
        LEFT JOIN ingestion_state st
          ON st.media_type = uml.media_type AND st.tmdb_id = uml.tmdb_id
        WHERE uml.user_id = ?
          AND COALESCE(uml.is_adult, 0) = 0
          AND mc.tmdb_id IS NULL
        GROUP BY COALESCE(st.status, 'pending')
        """,
        (user_id,),
    ).fetchall()
    lib_pending = lib_failed = lib_unavailable = 0
    for eff_status, cnt in lib_gap_rows:
        c = int(cnt or 0)
        if eff_status == "failed":
            lib_failed += c
        elif eff_status in {"not_found", "rejected"}:
            lib_unavailable += c
        else:
            lib_pending += c

    adult_leaks = (
        connection.execute(
            "SELECT COUNT(*) FROM media_catalog WHERE adult = 1"
        ).fetchone()[0]
        + connection.execute(
            "SELECT COUNT(*) FROM user_media_library WHERE COALESCE(is_adult, 0) = 1"
        ).fetchone()[0]
        + connection.execute(
            "SELECT COUNT(*) FROM user_favorite_people WHERE COALESCE(is_adult, 0) = 1"
        ).fetchone()[0]
        + connection.execute(
            "SELECT COUNT(*) FROM user_saved_universes WHERE COALESCE(is_adult, 0) = 1"
        ).fetchone()[0]
    )

    stranded_fetching = 0 if ingestion_running else fetching_cnt
    healthy = (
        quick_ok
        and fk_violations == 0
        and phantom_fetched == 0
        and unindexed_catalog == 0
        and adult_leaks == 0
        and stranded_fetching == 0
        and missing_movie_inventory_catalog == 0
        and missing_tv_inventory_catalog == 0
        and incomplete_catalog_records == 0
    )

    return {
        "healthy": healthy,
        "sqliteQuickCheckOk": quick_ok,
        "foreignKeyViolations": fk_violations,
        "inFlightFetching": fetching_cnt,
        "strandedFetching": stranded_fetching,
        "failedRetryable": failed_movies + failed_tv,
        "failedMovies": failed_movies,
        "failedTv": failed_tv,
        "notFoundCount": not_found_cnt,
        "rejectedCount": rejected_cnt,
        "fetchedCount": fetched_cnt,
        "phantomFetched": phantom_fetched,
        "unindexedCatalog": unindexed_catalog,
        "missingMovieInventoryCatalog": missing_movie_inventory_catalog,
        "missingTvInventoryCatalog": missing_tv_inventory_catalog,
        "incompleteCatalogRecords": incomplete_catalog_records,
        "libraryMissingTotal": lib_pending + lib_failed + lib_unavailable,
        "libraryPending": lib_pending,
        "libraryFailed": lib_failed,
        "libraryUnavailableOnTmdb": lib_unavailable,
        "adultLeaks": adult_leaks,
    }


def summarize_signal_stream(signals: Iterable[str]) -> dict[str, bool]:
    state = {
        "liked": False,
        "disliked": False,
        "watched": False,
        "watchlist": False,
        "dismissed": False,
    }
    for sig in signals:
        if sig == SignalType.LIKED.value:
            state["liked"] = True
            state["disliked"] = False
            state["dismissed"] = False
        elif sig in {SignalType.DISLIKED.value, SignalType.DROPPED.value}:
            state["disliked"] = True
            state["liked"] = False
        elif sig == SignalType.MARKED_WATCHED.value:
            state["watched"] = True
            state["dismissed"] = False
        elif sig == SignalType.MARKED_UNWATCHED.value:
            state["watched"] = False
        elif sig == SignalType.WATCHLIST_ADDED.value:
            state["watchlist"] = True
            state["dismissed"] = False
        elif sig == SignalType.WATCHLIST_REMOVED.value:
            state["watchlist"] = False
        elif sig == SignalType.DISMISSED.value:
            state["dismissed"] = True
            state["liked"] = False
            state["watchlist"] = False
    return state