import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


class CatalogStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=30)
        journal_mode = self.connection.execute("PRAGMA journal_mode").fetchone()[0]
        if journal_mode.lower() != "wal":
            self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA foreign_keys = ON")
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
                popularity REAL,
                vote_average REAL,
                vote_count INTEGER,
                adult INTEGER,
                tmdb_active INTEGER NOT NULL DEFAULT 1 CHECK (tmdb_active IN (0, 1)),
                inactive_since TEXT,
                status TEXT,
                tagline TEXT,
                poster_path TEXT,
                backdrop_path TEXT,
                imdb_id TEXT,
                collection_id INTEGER,
                collection_name TEXT,
                fetched_at TEXT NOT NULL,
                raw_payload_json TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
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
            CREATE TABLE IF NOT EXISTS ingestion_state (
                media_type TEXT NOT NULL CHECK (media_type = 'movie'),
                tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
                status TEXT NOT NULL CHECK (
                    status IN ('fetching', 'fetched', 'not_found', 'rejected', 'failed')
                ),
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (media_type, tmdb_id)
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
            CREATE TABLE IF NOT EXISTS dashboard_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self._migrate_movie_id_inventory()
        self._migrate_tmdb_activity()
        self._remove_legacy_expiry_column()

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
                    popularity if isinstance(popularity, (int, float)) else None,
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

    def movie_id_progress(self) -> tuple[int, int]:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total,
                   COUNT(media_catalog.tmdb_id) AS enriched
            FROM movie_id_inventory
            LEFT JOIN media_catalog
              ON media_catalog.media_type = 'movie'
             AND media_catalog.tmdb_id = movie_id_inventory.tmdb_id
            """
        ).fetchone()
        return row[0], row[1]

    def get_dashboard_state(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM dashboard_state WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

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

    def get_status(self, tmdb_id: int) -> str | None:
        row = self.connection.execute(
            "SELECT status FROM ingestion_state WHERE media_type = 'movie' AND tmdb_id = ?",
            (tmdb_id,),
        ).fetchone()
        return row[0] if row else None

    def mark_status(self, tmdb_id: int, status: str, error: str | None = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES ('movie', ?, ?, 1, ?, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = excluded.status,
                    attempts = ingestion_state.attempts +
                        CASE WHEN excluded.status = 'fetching' THEN 1 ELSE 0 END,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (tmdb_id, status, error, now),
            )

    def store_movie(self, payload: dict[str, Any]) -> None:
        tmdb_id = payload.get("id")
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            raise ValueError("TMDB movie response must contain a positive integer id")

        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"TMDB movie {tmdb_id} has no title")

        retrieved_at = datetime.now(timezone.utc)
        collection = payload.get("belongs_to_collection")
        if not isinstance(collection, dict):
            collection = None
        external_ids = payload.get("external_ids")
        if not isinstance(external_ids, dict):
            external_ids = {}

        with self.connection:
            self.connection.execute(
                """
                INSERT INTO media_catalog (
                    media_type, tmdb_id, title, original_title, overview, release_date,
                    runtime_minutes, original_language, popularity, vote_average, vote_count,
                    adult, status, tagline, poster_path, backdrop_path, imdb_id,
                    collection_id, collection_name, fetched_at, raw_payload_json
                ) VALUES (
                    'movie', :tmdb_id, :title, :original_title, :overview, :release_date,
                    :runtime_minutes, :original_language, :popularity, :vote_average, :vote_count,
                    :adult, :status, :tagline, :poster_path, :backdrop_path, :imdb_id,
                    :collection_id, :collection_name, :fetched_at, :raw_payload_json
                )
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    title = excluded.title,
                    original_title = excluded.original_title,
                    overview = excluded.overview,
                    release_date = excluded.release_date,
                    runtime_minutes = excluded.runtime_minutes,
                    original_language = excluded.original_language,
                    popularity = excluded.popularity,
                    vote_average = excluded.vote_average,
                    vote_count = excluded.vote_count,
                    adult = excluded.adult,
                    status = excluded.status,
                    tagline = excluded.tagline,
                    poster_path = excluded.poster_path,
                    backdrop_path = excluded.backdrop_path,
                    imdb_id = excluded.imdb_id,
                    collection_id = excluded.collection_id,
                    collection_name = excluded.collection_name,
                    fetched_at = excluded.fetched_at,
                    raw_payload_json = excluded.raw_payload_json
                """,
                {
                    "tmdb_id": tmdb_id,
                    "title": title,
                    "original_title": payload.get("original_title"),
                    "overview": payload.get("overview"),
                    "release_date": payload.get("release_date") or None,
                    "runtime_minutes": payload.get("runtime"),
                    "original_language": payload.get("original_language"),
                    "popularity": payload.get("popularity"),
                    "vote_average": payload.get("vote_average"),
                    "vote_count": payload.get("vote_count"),
                    "adult": int(payload["adult"]) if isinstance(payload.get("adult"), bool) else None,
                    "status": payload.get("status"),
                    "tagline": payload.get("tagline"),
                    "poster_path": payload.get("poster_path"),
                    "backdrop_path": payload.get("backdrop_path"),
                    "imdb_id": external_ids.get("imdb_id") or payload.get("imdb_id"),
                    "collection_id": collection.get("id") if collection else None,
                    "collection_name": collection.get("name") if collection else None,
                    "fetched_at": retrieved_at.isoformat(),
                    "raw_payload_json": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                },
            )

            key = ("movie", tmdb_id)
            for table in (
                "media_genres",
                "media_keywords",
                "media_credits",
                "media_companies",
                "media_countries",
                "media_languages",
            ):
                self.connection.execute(
                    f"DELETE FROM {table} WHERE media_type = ? AND tmdb_id = ?", key
                )
            self.connection.execute("DELETE FROM movie_release_dates WHERE tmdb_id = ?", (tmdb_id,))

            if collection:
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
            self.connection.execute(
                """
                INSERT INTO ingestion_state (media_type, tmdb_id, status, attempts, error, updated_at)
                VALUES ('movie', ?, 'fetched', 0, NULL, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    status = 'fetched', error = NULL, updated_at = excluded.updated_at
                """,
                (tmdb_id, retrieved_at.isoformat()),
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
                f"INSERT INTO {link_table} (media_type, tmdb_id, {id_column}) VALUES (?, ?, ?)",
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
                self.connection.execute(
                    """
                    INSERT INTO people (id, name, original_name, known_for_department, gender, profile_path)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        name = excluded.name,
                        original_name = excluded.original_name,
                        known_for_department = excluded.known_for_department,
                        gender = excluded.gender,
                        profile_path = excluded.profile_path
                    """,
                    (
                        person_id,
                        name,
                        person.get("original_name"),
                        person.get("known_for_department"),
                        person.get("gender"),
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
                "INSERT INTO media_companies (media_type, tmdb_id, company_id) VALUES (?, ?, ?)",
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
                "INSERT INTO media_countries (media_type, tmdb_id, iso_3166_1) VALUES (?, ?, ?)",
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
                "INSERT INTO media_languages (media_type, tmdb_id, iso_639_1) VALUES (?, ?, ?)",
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

    def close(self) -> None:
        self.connection.close()
