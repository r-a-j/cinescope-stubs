import json
import sqlite3
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import (
    InteractionEvent,
    SignalType,
    compute_weighted_rating,
    evaluate_ds_eligibility,
)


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


def _extract_movie_fields(payload: dict[str, Any]) -> dict[str, Any]:
    collection = payload.get("belongs_to_collection")
    if not isinstance(collection, dict):
        collection = None
    external_ids = payload.get("external_ids")
    if not isinstance(external_ids, dict):
        external_ids = {}

    origin_countries = payload.get("origin_country")
    if isinstance(origin_countries, list):
        origin_country_str = ", ".join(
            code.strip()
            for code in origin_countries
            if isinstance(code, str) and code.strip()
        ) or None
    elif isinstance(origin_countries, str) and origin_countries.strip():
        origin_country_str = origin_countries.strip()
    else:
        origin_country_str = None

    adult_val = payload.get("adult")
    adult_int = int(adult_val) if isinstance(adult_val, bool) else (
        adult_val if adult_val in (0, 1) else None
    )
    video_val = payload.get("video")
    video_int = int(video_val) if isinstance(video_val, bool) else (
        video_val if video_val in (0, 1) else None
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
        popularity = None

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
    ds_eligible = int(
        evaluate_ds_eligibility(
            adult=adult_int,
            video=video_int,
            status=status,
            overview=overview,
            vote_count=vote_count,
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
        "_collection": collection,
    }


class CatalogStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=30)
        journal_mode = self.connection.execute("PRAGMA journal_mode").fetchone()[0]
        if journal_mode.lower() != "wal":
            self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA busy_timeout = 30000")
        self._create_tables()
        self._migrate_movie_id_inventory()
        self._migrate_tmdb_activity()
        self._migrate_catalog_columns()
        self._migrate_people_columns()
        self._migrate_ingestion_state_media_types()
        self._remove_legacy_expiry_column()
        self._migrate_raw_payloads_and_backfill()
        self._ensure_indexes()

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
                popularity REAL,
                vote_average REAL,
                vote_count INTEGER,
                weighted_rating REAL,
                budget INTEGER,
                revenue INTEGER,
                adult INTEGER,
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
                        'dismissed'
                    )
                ),
                note TEXT,
                occurred_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dashboard_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )

    def _ensure_indexes(self) -> None:
        self.connection.executescript(
            """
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
            CREATE INDEX IF NOT EXISTS movie_inventory_pop_idx
                ON movie_id_inventory (video, popularity DESC, tmdb_id);
            CREATE INDEX IF NOT EXISTS interaction_events_media_idx
                ON interaction_events (user_id, media_type, tmdb_id, occurred_at DESC);
            CREATE INDEX IF NOT EXISTS interaction_events_signal_idx
                ON interaction_events (user_id, signal_type, occurred_at DESC);
            """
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
        if "popularity" not in columns:
            with self.connection:
                self.connection.execute("ALTER TABLE people ADD COLUMN popularity REAL")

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

    def replace_movie_id_inventory(
        self,
        movie_records: Iterable[int | dict[str, Any]],
        source_path: Path,
        snapshot_date: str | None = None,
        snapshot_token: str | None = None,
    ) -> int:
        with self.connection:
            count = self._replace_inventory_records(movie_records)
            self._set_dashboard_state("active_export_path", str(source_path.resolve()))
            self._set_dashboard_state("movie_inventory_count", str(count))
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
    ) -> int:
        with self.connection:
            count = self._replace_inventory_records(movie_records)
            self._replace_snapshot_changes(comparison_date, added_records, removed_records)
            self._set_dashboard_state("active_export_path", str(source_path.resolve()))
            self._set_dashboard_state("movie_inventory_count", str(count))
            self._set_dashboard_state(
                "last_snapshot_comparison", json.dumps(summary, separators=(",", ":"))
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
        self._set_dashboard_state("last_tmdb_activity_snapshot", snapshot_token)

    def _replace_inventory_records(
        self, movie_records: Iterable[int | dict[str, Any]]
    ) -> int:
        self.connection.execute("DELETE FROM movie_id_inventory")
        insert = """
            INSERT OR IGNORE INTO movie_id_inventory
                (tmdb_id, original_title, popularity, adult, video)
            VALUES (?, ?, ?, ?, ?)
        """
        batch: list[tuple[int, str | None, float | None, int | None, int | None]] = []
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
            if len(batch) == 10_000:
                self.connection.executemany(insert, batch)
                batch.clear()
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
        cached_total = self.get_dashboard_state("movie_inventory_count")
        if cached_total is not None and cached_total.isdigit():
            total = int(cached_total)
        else:
            total = self.connection.execute(
                "SELECT COUNT(*) FROM movie_id_inventory"
            ).fetchone()[0]
        enriched = self.connection.execute(
            """
            SELECT COUNT(*)
            FROM media_catalog m
            JOIN movie_id_inventory i ON i.tmdb_id = m.tmdb_id
            WHERE m.media_type = 'movie'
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

    def mark_status(
        self,
        tmdb_id: int,
        status: str,
        error: str | None = None,
        media_type: str = "movie",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = excluded.status,
                    attempts = ingestion_state.attempts +
                        CASE WHEN excluded.status = 'fetching' THEN 1 ELSE 0 END,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (media_type, tmdb_id, status, error, now),
            )
            if error is not None:
                self.connection.execute(
                    """
                    INSERT INTO ingestion_errors (tmdb_id, phase, message, occurred_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (tmdb_id, status, error, now),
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
        with self.connection:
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
        with self.connection:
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
            return deleted + updated

    def select_candidate_movie_ids(
        self,
        *,
        min_popularity: float | None = None,
        exclude_video: bool = False,
        retry_failed: bool = True,
        limit: int | None = None,
    ) -> list[int]:
        conditions = [
            "("
            "st.status IS NULL "
            "OR st.status = 'fetching' "
            + ("OR st.status = 'failed'" if retry_failed else "")
            + ")"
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

    def record_ingestion_error(
        self, phase: str, message: str, tmdb_id: int | None = None
    ) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO ingestion_errors (tmdb_id, phase, message, occurred_at)
                VALUES (?, ?, ?, ?)
                """,
                (tmdb_id, phase, message, datetime.now(timezone.utc).isoformat()),
            )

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

        retrieved_at = datetime.now(timezone.utc)
        fields = _extract_movie_fields(payload)
        collection = fields.pop("_collection")
        compressed_blob = compress_payload(payload)

        with self.connection:
            self.connection.execute(
                """
                INSERT INTO media_catalog (
                    media_type, tmdb_id, title, original_title, overview, release_date,
                    runtime_minutes, original_language, origin_country, popularity,
                    vote_average, vote_count, weighted_rating, budget, revenue,
                    adult, video, ds_eligible, status, tagline, homepage,
                    poster_path, backdrop_path, imdb_id, wikidata_id,
                    collection_id, collection_name, fetched_at
                ) VALUES (
                    'movie', :tmdb_id, :title, :original_title, :overview, :release_date,
                    :runtime_minutes, :original_language, :origin_country, :popularity,
                    :vote_average, :vote_count, :weighted_rating, :budget, :revenue,
                    :adult, :video, :ds_eligible, :status, :tagline, :homepage,
                    :poster_path, :backdrop_path, :imdb_id, :wikidata_id,
                    :collection_id, :collection_name, :fetched_at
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
                    fetched_at = excluded.fetched_at
                """,
                {
                    "tmdb_id": tmdb_id,
                    "title": title,
                    "fetched_at": retrieved_at.isoformat(),
                    **fields,
                },
            )
            self.connection.execute(
                """
                INSERT INTO media_raw_payloads (media_type, tmdb_id, compression, payload_blob)
                VALUES ('movie', ?, 'zlib', ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    compression = 'zlib',
                    payload_blob = excluded.payload_blob
                """,
                (tmdb_id, compressed_blob),
            )

            key = ("movie", tmdb_id)
            for table in (
                "media_genres",
                "media_keywords",
                "media_credits",
                "media_companies",
                "media_countries",
                "media_languages",
                "media_watch_providers",
                "media_videos",
                "media_reviews",
                "media_alternative_titles",
            ):
                self.connection.execute(
                    f"DELETE FROM {table} WHERE media_type = ? AND tmdb_id = ?", key
                )
            self.connection.execute(
                "DELETE FROM media_edges WHERE source_type = ? AND source_id = ?", key
            )
            self.connection.execute("DELETE FROM movie_release_dates WHERE tmdb_id = ?", (tmdb_id,))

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

            self._store_named_links(
                payload.get("genres"), "genres", "media_genres", "genre_id", key
            )
            keywords = payload.get("keywords")
            keyword_items = keywords.get("keywords", []) if isinstance(keywords, dict) else []
            self._store_named_links(
                keyword_items, "keywords", "media_keywords", "keyword_id", key
            )
            self._store_credits(payload.get("credits"), key)
            self._store_companies(payload.get("production_companies"), key)
            self._store_countries(payload.get("production_countries"), key)
            self._store_languages(payload.get("spoken_languages"), key)
            self._store_release_dates(payload.get("release_dates"), tmdb_id)
            self._store_appended_enrichments(payload, key)

            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES ('movie', ?, 'fetched', 1, NULL, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'fetched', error = NULL, updated_at = excluded.updated_at
                """,
                (tmdb_id, retrieved_at.isoformat()),
            )

    def _store_appended_enrichments(self, payload: dict[str, Any], key: tuple[str, int]) -> None:
        self._store_edges(payload.get("recommendations"), "recommendation", key)
        self._store_edges(payload.get("similar"), "similar", key)
        self._store_watch_providers(payload.get("watch/providers"), key)
        self._store_videos(payload.get("videos"), key)
        self._store_reviews(payload.get("reviews"), key)
        self._store_alternative_titles(payload.get("alternative_titles"), key)

    def _store_edges(
        self, response: object, edge_kind: str, key: tuple[str, int]
    ) -> None:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            return
        source_type, source_id = key
        for rank_order, item in enumerate(response["results"][:40]):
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
            self.connection.execute(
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
            )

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

    def _store_named_links(
        self,
        items: object,
        entity_table: str,
        link_table: str,
        id_column: str,
        key: tuple[str, int],
    ) -> None:
        if not isinstance(items, list):
            return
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
            self.connection.execute(
                f"INSERT OR IGNORE INTO {link_table} (media_type, tmdb_id, {id_column}) VALUES (?, ?, ?)",
                (*key, entity_id),
            )

    def _store_credits(self, credits: object, key: tuple[str, int]) -> None:
        if not isinstance(credits, dict):
            return
        for credit_type in ("cast", "crew"):
            items = credits.get(credit_type)
            if not isinstance(items, list):
                continue
            for index, person in enumerate(items):
                if not isinstance(person, dict):
                    continue
                person_id = person.get("id")
                name = person.get("name")
                if not isinstance(person_id, int) or isinstance(person_id, bool):
                    continue
                if not isinstance(name, str) or not name.strip():
                    continue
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
                        original_name = excluded.original_name,
                        known_for_department = excluded.known_for_department,
                        gender = excluded.gender,
                        popularity = COALESCE(excluded.popularity, people.popularity),
                        profile_path = excluded.profile_path
                    """,
                    (
                        person_id,
                        name,
                        person.get("original_name"),
                        person.get("known_for_department"),
                        person.get("gender"),
                        popularity,
                        person.get("profile_path"),
                    ),
                )
                credit_id = person.get("credit_id")
                if not isinstance(credit_id, str) or not credit_id:
                    credit_id = f"{credit_type}:{person_id}:{index}"
                self.connection.execute(
                    """
                    INSERT INTO media_credits (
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
                )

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

    def record_interaction(self, event: InteractionEvent) -> dict[str, Any]:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO interaction_events (
                    event_id, user_id, media_type, tmdb_id, signal_type, note, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.event_id),
                    event.user_id,
                    event.key.media_type.value,
                    event.key.tmdb_id,
                    event.signal_type.value,
                    event.note,
                    event.occurred_at.isoformat(),
                ),
            )
        return self.get_user_media_signals(
            event.key.tmdb_id, event.key.media_type.value, event.user_id
        )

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

    def close(self) -> None:
        self.connection.close()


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
        elif sig == SignalType.DISLIKED.value:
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
