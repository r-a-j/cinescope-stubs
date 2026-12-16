"""Multi-view feature engineering, UMAP 3D manifold projection, and clustering.

Builds a unified dense feature space over Movies and TV Series combining:
1. Semantic Synopsis & Review LSA (`TfidfVectorizer` word/bigram -> `TruncatedSVD`)
2. Curated Thematic Tags (`keywords`, `genres`, `Genre × Genre` co-occurrence pairs,
   `collections`, `tv_networks`, `directors/creators`, `lead cast`, `language` & `era`)
3. Bayesian Quality & Popularity priors

Persists cluster summaries to `cluster_runs` and per-title 3D coordinates + micro-cluster
assignments to `media_clusters`.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import warnings
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import numpy as np
from scipy import sparse
from sklearn.cluster import HDBSCAN, KMeans, MiniBatchKMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import normalize

from .catalog_store import CatalogStore
from .cinescope_import import is_explicit_adult_payload


INDIAN_LANGS = frozenset(
    {"hi", "ml", "ta", "te", "kn", "mr", "bn", "pa", "gu", "ur", "or", "as"}
)
EAST_ASIAN_LANGS = frozenset({"ja", "ko", "zh", "cn", "th", "id", "vi", "tl"})
EUROPEAN_LANGS = frozenset(
    {"de", "fr", "es", "it", "pt", "sv", "da", "no", "nl", "pl", "ru", "cs", "fi", "el", "tr"}
)
LANG_NAMES = {
    "en": "English",
    "hi": "Hindi",
    "ml": "Malayalam",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "mr": "Marathi",
    "bn": "Bengali",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "sv": "Swedish",
    "da": "Danish",
    "no": "Norwegian",
    "fa": "Persian",
    "tr": "Turkish",
}
GENERIC_LABEL_GENRES = frozenset({"Drama", "TV Movie"})


def _lang_family(code: str | None) -> str:
    if not code:
        return "other"
    c = code.lower().strip()
    if c == "en":
        return "english"
    if c in INDIAN_LANGS:
        return "indian"
    if c in EAST_ASIAN_LANGS:
        return "east_asian"
    if c in EUROPEAN_LANGS:
        return "european"
    return "other"


def _decade_bucket(release_date: str | None) -> str:
    if not release_date or len(release_date) < 4 or not release_date[:4].isdigit():
        return "unknown_era"
    year = int(release_date[:4])
    if year < 1970:
        return "classic_pre70s"
    if year < 1990:
        return "retro_70s_80s"
    return f"{(year // 10) * 10}s"


@dataclass
class CatalogItemFeatures:
    index: int
    media_type: str
    tmdb_id: int
    title: str
    release_date: str | None
    year: int | None
    runtime_minutes: int | None
    original_language: str
    popularity: float
    vote_average: float
    vote_count: int
    weighted_rating: float
    poster_path: str | None
    collection_id: int | None
    collection_name: str | None
    adult: bool
    ds_eligible: bool
    genres: list[str] = field(default_factory=list)
    genre_ids: list[int] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    directors: list[tuple[int, str]] = field(default_factory=list)
    composers: list[tuple[int, str]] = field(default_factory=list)
    writers: list[tuple[int, str]] = field(default_factory=list)
    cast: list[tuple[int, str]] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)
    lists: list[str] = field(default_factory=list)
    video_count: int = 0
    award_count: int = 0
    popularity_velocity: float = 1.0
    imdb_rating: float | None = None
    imdb_votes: int = 0

    @property
    def media_key(self) -> tuple[str, int]:
        return (self.media_type, self.tmdb_id)


@dataclass
class CatalogFeatureSpace:
    items: list[CatalogItemFeatures]
    key_to_index: dict[tuple[str, int], int]
    embeddings: np.ndarray  # shape (N, D), L2-normalized float32
    text_tfidf: sparse.csr_matrix
    tag_tfidf: sparse.csr_matrix
    text_vectorizer: TfidfVectorizer | None
    text_svd: TruncatedSVD | None
    text_weight: float

    def encode_free_text_query(self, query: str) -> np.ndarray | None:
        """Project a free-text semantic query into the text subspace or TF-IDF similarity vector."""
        if not query.strip() or self.text_vectorizer is None:
            return None
        q_vec = self.text_vectorizer.transform([query.strip()])
        if q_vec.nnz == 0:
            return None
        scores = (self.text_tfidf @ q_vec.T).toarray().ravel()
        return scores.astype(np.float32)


_FEATURE_SPACE_LOCK = threading.Lock()
_FEATURE_SPACE_BUILD_LOCK = threading.Lock()
_FEATURE_SPACE_CACHE: OrderedDict[tuple[Any, ...], CatalogFeatureSpace] = OrderedDict()
_MAX_CACHE_ENTRIES = 4


def _read_catalog_revision(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        "SELECT value FROM dashboard_state WHERE key = 'cluster_catalog_revision'"
    ).fetchone()
    if row is not None and row[0] is not None:
        return str(row[0])
    cat_sig = connection.execute(
        "SELECT COUNT(*), MAX(fetched_at) FROM media_catalog WHERE tmdb_active = 1 AND adult = 0"
    ).fetchone()
    return f"{cat_sig[0] if cat_sig else 0}:{cat_sig[1] if cat_sig else ''}"


def get_cached_feature_space(
    connection: sqlite3.Connection,
    *,
    media_filter: str = "all",
    ds_only: bool = True,
    include_user_id: str | None = "local",
    max_items: int | None = None,
    include_keys: tuple[tuple[str, int], ...] | None = None,
) -> CatalogFeatureSpace:
    """Return a cached CatalogFeatureSpace with O(1) revision checks and single-flight builds."""
    effective_max = max_items if max_items is not None else (None if ds_only else 100_000)
    db_row = connection.execute("PRAGMA database_list").fetchone()
    db_id = db_row[2] if db_row and len(db_row) > 2 and db_row[2] else id(connection)
    catalog_rev = _read_catalog_revision(connection)
    uml_sig = (
        connection.execute(
            """
            SELECT COUNT(*), MAX(updated_at)
            FROM user_media_library
            WHERE user_id = ? AND COALESCE(is_adult, 0) = 0
            """,
            (include_user_id,),
        ).fetchone()
        if include_user_id
        else (0, None)
    )
    norm_keys = tuple(sorted(set(include_keys))) if include_keys else ()
    cache_key = (
        db_id,
        media_filter,
        bool(ds_only),
        include_user_id,
        effective_max,
        norm_keys,
        catalog_rev,
        uml_sig[0] if uml_sig else 0,
        uml_sig[1] if uml_sig else None,
    )

    if db_row and db_row[2]:
        with _FEATURE_SPACE_LOCK:
            cached = _FEATURE_SPACE_CACHE.get(cache_key)
            if cached is not None:
                _FEATURE_SPACE_CACHE.move_to_end(cache_key)
                return cached

    with _FEATURE_SPACE_BUILD_LOCK:
        if db_row and db_row[2]:
            with _FEATURE_SPACE_LOCK:
                cached = _FEATURE_SPACE_CACHE.get(cache_key)
                if cached is not None:
                    _FEATURE_SPACE_CACHE.move_to_end(cache_key)
                    return cached

        query_only = bool(connection.execute("PRAGMA query_only").fetchone()[0])
        if query_only:
            # Read-only database URIs still allow temporary staging tables used by the feature loader.
            connection.execute("PRAGMA query_only = OFF")
        try:
            built = build_catalog_feature_space(
                connection,
                media_filter=media_filter,
                ds_only=ds_only,
                include_user_id=include_user_id,
                max_items=effective_max,
                include_keys=norm_keys or None,
            )
        finally:
            if query_only:
                connection.execute("PRAGMA query_only = ON")

        if db_row and db_row[2]:
            with _FEATURE_SPACE_LOCK:
                _FEATURE_SPACE_CACHE[cache_key] = built
                _FEATURE_SPACE_CACHE.move_to_end(cache_key)
                while len(_FEATURE_SPACE_CACHE) > _MAX_CACHE_ENTRIES:
                    _FEATURE_SPACE_CACHE.popitem(last=False)
        return built


def build_catalog_feature_space(
    connection: sqlite3.Connection,
    *,
    media_filter: str = "all",
    ds_only: bool = True,
    include_user_id: str | None = "local",
    max_items: int | None = None,
    include_keys: tuple[tuple[str, int], ...] | None = None,
) -> CatalogFeatureSpace:
    """Load catalog items via covering indexes and construct multi-view L2-normalized embeddings."""
    type_clause = "AND m.media_type = ?" if media_filter in {"movie", "tv"} else ""
    elig_clause = "AND m.ds_eligible = 1" if ds_only else ""

    params: list[Any] = []
    if media_filter in {"movie", "tv"}:
        params.append(media_filter)

    order_clause = "ORDER BY m.popularity DESC, m.tmdb_id ASC"
    limit_clause = ""
    if max_items is not None:
        params.append(int(max_items))
        limit_clause = "LIMIT ?"

    select_cols = """
        m.media_type, m.tmdb_id, m.title, m.original_title, m.tagline, m.overview,
        m.release_date, m.runtime_minutes, m.original_language,
        m.popularity, m.vote_average, m.vote_count, m.weighted_rating,
        m.poster_path, m.collection_id, m.collection_name, m.adult, m.ds_eligible
    """

    rows = list(
        connection.execute(
            f"""
            SELECT {select_cols}
            FROM media_catalog m
            WHERE m.tmdb_active = 1
              AND m.adult = 0
              {type_clause}
              {elig_clause}
            {order_clause}
            {limit_clause}
            """,
            params,
        ).fetchall()
    )

    # Always merge the active user's enriched library items via a tiny indexed join
    # (including non-DS library items so personal taste/watchlist seeds are always represented).
    seen_keys = {(r[0], int(r[1])) for r in rows}
    if include_user_id:
        user_params: list[Any] = [include_user_id]
        user_type_clause = ""
        if media_filter in {"movie", "tv"}:
            user_type_clause = "AND uml.media_type = ?"
            user_params.append(media_filter)
        user_rows = connection.execute(
            f"""
            SELECT {select_cols}
            FROM user_media_library uml
            JOIN media_catalog m
              ON m.media_type = uml.media_type AND m.tmdb_id = uml.tmdb_id
            WHERE uml.user_id = ?
              AND COALESCE(uml.is_adult, 0) = 0
              AND m.tmdb_active = 1
              AND m.adult = 0
              AND COALESCE(m.video, 0) = 0
              {user_type_clause}
            """,
            user_params,
        ).fetchall()
        for urow in user_rows:
            ukey = (urow[0], int(urow[1]))
            if ukey not in seen_keys:
                seen_keys.add(ukey)
                rows.append(urow)

    if include_keys:
        for kmtype, ktid in include_keys:
            if (kmtype, int(ktid)) in seen_keys:
                continue
            krow = connection.execute(
                f"""
                SELECT {select_cols}
                FROM media_catalog m
                WHERE m.media_type = ? AND m.tmdb_id = ? AND m.adult = 0
                """,
                (kmtype, int(ktid)),
            ).fetchone()
            if krow is not None:
                seen_keys.add((krow[0], int(krow[1])))
                rows.append(krow)

    if not rows:
        return CatalogFeatureSpace(
            items=[],
            key_to_index={},
            embeddings=np.zeros((0, 1), dtype=np.float32),
            text_tfidf=sparse.csr_matrix((0, 1), dtype=np.float32),
            tag_tfidf=sparse.csr_matrix((0, 1), dtype=np.float32),
            text_vectorizer=None,
            text_svd=None,
            text_weight=0.45,
        )

    items: list[CatalogItemFeatures] = []
    key_to_index: dict[tuple[str, int], int] = {}
    raw_synopses: list[str] = []

    for row in rows:
        mtype = row[0]
        tid = int(row[1])
        title = str(row[2] or "")
        tagline = str(row[4] or "")
        overview = str(row[5] or "")
        if bool(row[16]) or is_explicit_adult_payload(
            title, {"overview": overview}, media_type=mtype
        ):
            continue
        idx = len(items)
        rel_date = row[6] if isinstance(row[6], str) and row[6] else None
        year = (
            int(rel_date[:4])
            if rel_date and len(rel_date) >= 4 and rel_date[:4].isdigit()
            else None
        )
        wr = float(row[12]) if row[12] is not None else (float(row[10]) if row[10] else 6.5)

        feat = CatalogItemFeatures(
            index=idx,
            media_type=mtype,
            tmdb_id=tid,
            title=title,
            release_date=rel_date,
            year=year,
            runtime_minutes=int(row[7]) if row[7] is not None else None,
            original_language=str(row[8] or "en").lower(),
            popularity=float(row[9] or 0.0),
            vote_average=float(row[10] or 0.0),
            vote_count=int(row[11] or 0),
            weighted_rating=wr,
            poster_path=row[13],
            collection_id=int(row[14]) if row[14] is not None else None,
            collection_name=row[15],
            adult=False,
            ds_eligible=bool(row[17]),
        )
        items.append(feat)
        key_to_index[(mtype, tid)] = idx
        raw_synopses.append(f"{title}. {tagline} {tagline}. {overview}".strip())

    if not items:
        return CatalogFeatureSpace(
            items=[],
            key_to_index={},
            embeddings=np.zeros((0, 1), dtype=np.float32),
            text_tfidf=sparse.csr_matrix((0, 1), dtype=np.float32),
            tag_tfidf=sparse.csr_matrix((0, 1), dtype=np.float32),
            text_vectorizer=None,
            text_svd=None,
            text_weight=0.45,
        )

    connection.execute("DROP TABLE IF EXISTS temp.cluster_feature_keys")
    connection.execute(
        """
        CREATE TEMP TABLE cluster_feature_keys (
            media_type TEXT NOT NULL,
            tmdb_id INTEGER NOT NULL,
            PRIMARY KEY (media_type, tmdb_id)
        )
        """
    )
    connection.executemany(
        "INSERT INTO temp.cluster_feature_keys (media_type, tmdb_id) VALUES (?, ?)",
        key_to_index,
    )

    # Batch-load genres (drive join from temp.cluster_feature_keys PK to avoid full table scans)
    for mtype, tid, gid, gname in connection.execute(
        """
        SELECT mg.media_type, mg.tmdb_id, g.id, g.name
        FROM temp.cluster_feature_keys fk
        CROSS JOIN media_genres mg
          ON mg.media_type = fk.media_type AND mg.tmdb_id = fk.tmdb_id
        CROSS JOIN genres g ON g.id = mg.genre_id
        ORDER BY g.name
        """
    ):
        idx = key_to_index.get((mtype, tid))
        if idx is not None:
            items[idx].genres.append(gname)
            items[idx].genre_ids.append(int(gid))

    # Batch-load keywords
    for mtype, tid, kw_name in connection.execute(
        """
        SELECT mk.media_type, mk.tmdb_id, k.name
        FROM temp.cluster_feature_keys fk
        CROSS JOIN media_keywords mk
          ON mk.media_type = fk.media_type AND mk.tmdb_id = fk.tmdb_id
        CROSS JOIN keywords k ON k.id = mk.keyword_id
        """
    ):
        idx = key_to_index.get((mtype, tid))
        if idx is not None and len(items[idx].keywords) < 30:
            items[idx].keywords.append(kw_name.lower().strip())

    # Batch-load key directors/creators, composers, writers & lead/recurring cast
    for mtype, tid, ctype, job, billing, pid, pname in connection.execute(
        """
        SELECT mc.media_type, mc.tmdb_id, mc.credit_type, mc.job, mc.billing_order,
               p.id, p.name
        FROM temp.cluster_feature_keys fk
        CROSS JOIN media_credits mc
          ON mc.media_type = fk.media_type AND mc.tmdb_id = fk.tmdb_id
        CROSS JOIN people p ON p.id = mc.person_id
        WHERE (mc.credit_type = 'crew' AND mc.job IN ('Director', 'Creator', 'Screenplay', 'Writer', 'Original Music Composer'))
           OR (mc.credit_type = 'cast' AND COALESCE(mc.billing_order, 99) < 10)
        ORDER BY mc.credit_type DESC, COALESCE(mc.billing_order, 99) ASC
        """
    ):
        idx = key_to_index.get((mtype, tid))
        if idx is None:
            continue
        if ctype == "crew" and job in ("Director", "Creator"):
            if (int(pid), pname) not in items[idx].directors and len(items[idx].directors) < 4:
                items[idx].directors.append((int(pid), pname))
        elif ctype == "crew" and job == "Original Music Composer":
            if (int(pid), pname) not in items[idx].composers and len(items[idx].composers) < 3:
                items[idx].composers.append((int(pid), pname))
        elif ctype == "crew" and job in ("Screenplay", "Writer"):
            if (int(pid), pname) not in items[idx].writers and len(items[idx].writers) < 3:
                items[idx].writers.append((int(pid), pname))
        elif ctype == "cast":
            if (int(pid), pname) not in items[idx].cast and len(items[idx].cast) < 10:
                items[idx].cast.append((int(pid), pname))

    # Batch-load TV networks
    existing_tables = {
        r[0]
        for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "media_networks" in existing_tables:
        for mtype, tid, net_name in connection.execute(
            """
            SELECT mn.media_type, mn.tmdb_id, tn.name
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_networks mn
              ON mn.media_type = fk.media_type AND mn.tmdb_id = fk.tmdb_id
            CROSS JOIN tv_networks tn ON tn.id = mn.network_id
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None and len(items[idx].networks) < 4:
                items[idx].networks.append(net_name)

    # Batch-load TMDB curated list co-occurrence memberships (collaborative signal)
    if "media_lists" in existing_tables:
        for mtype, tid, list_id in connection.execute(
            """
            SELECT ml.media_type, ml.tmdb_id, ml.list_id
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_lists ml
              ON ml.media_type = fk.media_type AND ml.tmdb_id = fk.tmdb_id
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None and len(items[idx].lists) < 15:
                items[idx].lists.append(str(list_id))

    # Batch-load video/trailer counts (production & marketing support proxy)
    if "media_videos" in existing_tables:
        for mtype, tid, vcnt in connection.execute(
            """
            SELECT mv.media_type, mv.tmdb_id, COUNT(*)
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_videos mv
              ON mv.media_type = fk.media_type AND mv.tmdb_id = fk.tmdb_id
            GROUP BY mv.media_type, mv.tmdb_id
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None:
                items[idx].video_count = int(vcnt)

    # Batch-load IMDb ratings, Wikidata awards, and Popularity Momentum when available
    if "imdb_ratings" in existing_tables:
        for mtype, tid, iavg, ivotes in connection.execute(
            """
            SELECT fk.media_type, fk.tmdb_id, ir.average_rating, ir.num_votes
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_catalog m ON m.media_type = fk.media_type AND m.tmdb_id = fk.tmdb_id
            CROSS JOIN imdb_ratings ir ON ir.imdb_id = m.imdb_id
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None:
                items[idx].imdb_rating = float(iavg)
                items[idx].imdb_votes = int(ivotes)

    if "wikidata_metadata" in existing_tables:
        for mtype, tid, acnt in connection.execute(
            """
            SELECT fk.media_type, fk.tmdb_id, wm.award_count
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_catalog m ON m.media_type = fk.media_type AND m.tmdb_id = fk.tmdb_id
            CROSS JOIN wikidata_metadata wm ON wm.wikidata_id = m.wikidata_id
            WHERE wm.award_count > 0
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None:
                items[idx].award_count = int(acnt)

    if "media_popularity_momentum" in existing_tables:
        for mtype, tid, vel in connection.execute(
            """
            SELECT pm.media_type, pm.tmdb_id, pm.velocity_ratio
            FROM temp.cluster_feature_keys fk
            CROSS JOIN media_popularity_momentum pm
              ON pm.media_type = fk.media_type AND pm.tmdb_id = fk.tmdb_id
            """
        ):
            idx = key_to_index.get((mtype, tid))
            if idx is not None:
                items[idx].popularity_velocity = float(vel)

    # Batch-load up to 2 concise review snippets per item to capture tone/vibe language
    review_counts: dict[tuple[str, int], int] = {}
    for mtype, tid, content in connection.execute(
        """
        SELECT mr.media_type, mr.tmdb_id, SUBSTR(mr.content, 1, 420)
        FROM temp.cluster_feature_keys fk
        CROSS JOIN media_reviews mr
          ON mr.media_type = fk.media_type AND mr.tmdb_id = fk.tmdb_id
        """
    ):
        key = (mtype, tid)
        seen_n = review_counts.get(key, 0)
        if seen_n < 2 and key in key_to_index:
            review_counts[key] = seen_n + 1
            raw_synopses[key_to_index[key]] += f" {content}"
    connection.execute("DROP TABLE temp.cluster_feature_keys")

    # Build structured pipe-delimited tokens per item
    tag_docs: list[str] = []
    for item in items:
        tokens: list[str] = [
            f"mtype:{item.media_type}",
            f"lang:{item.original_language}",
            f"langfam:{_lang_family(item.original_language)}",
            f"era:{_decade_bucket(item.release_date)}",
        ]
        if item.keywords:
            raw_synopses[item.index] += " " + " ".join(item.keywords[:15])

        for g in item.genres:
            g_slug = g.lower()
            tokens.append(f"genre:{g_slug}")
            if g not in GENERIC_LABEL_GENRES:
                tokens.append(f"genre:{g_slug}")

        sorted_g = sorted(set(item.genres))
        for i in range(len(sorted_g)):
            for j in range(i + 1, len(sorted_g)):
                tokens.append(f"pair:{sorted_g[i].lower()}_{sorted_g[j].lower()}")

        for kw in item.keywords:
            tokens.append(f"kw:{kw}")
            tokens.append(f"kw:{kw}")

        for pid, _ in item.directors:
            tokens.append(f"dir:{pid}")
            tokens.append(f"dir:{pid}")

        for pid, _ in item.composers[:3]:
            tokens.append(f"comp:{pid}")
            if item.original_language in INDIAN_LANGS:
                tokens.append(f"comp:{pid}")

        for pid, _ in item.writers[:3]:
            tokens.append(f"writ:{pid}")

        for pid, _ in item.cast[:8]:
            tokens.append(f"cast:{pid}")

        if item.collection_id:
            tokens.append(f"col:{item.collection_id}")
        for net in item.networks:
            tokens.append(f"net:{net.lower()}")
        for lid in item.lists[:15]:
            tokens.append(f"list:{lid}")
        if item.award_count > 0:
            tokens.append("award:recognized")

        tag_docs.append("|".join(tokens))

    n_items = len(items)

    # 1. Textual TF-IDF
    text_vec = TfidfVectorizer(
        max_features=10_000,
        ngram_range=(1, 2),
        stop_words="english",
        sublinear_tf=True,
        min_df=1 if n_items < 40 else 2,
        dtype=np.float32,
    )
    try:
        text_tfidf = text_vec.fit_transform(raw_synopses)
    except ValueError:
        text_tfidf = sparse.csr_matrix((n_items, 1), dtype=np.float32)
        text_vec = None

    # 2. Structured Tag TF-IDF (capped vocabulary for 2M-scale safety)
    tag_vec = TfidfVectorizer(
        token_pattern=r"[^|]+",
        lowercase=True,
        sublinear_tf=True,
        min_df=1 if n_items < 100 else 2,
        max_features=35_000,
        dtype=np.float32,
    )
    tag_tfidf = tag_vec.fit_transform(tag_docs)

    # Dimensionality reduction into dense L2-normalized blocks
    text_svd: TruncatedSVD | None = None
    if n_items <= 4 or (text_tfidf.shape[1] <= 2 and tag_tfidf.shape[1] <= 2):
        combined_sparse = sparse.hstack([text_tfidf * 0.65, tag_tfidf * 0.75]).tocsr()
        dense = normalize(combined_sparse.toarray(), norm="l2").astype(np.float32)
        return CatalogFeatureSpace(
            items=items,
            key_to_index=key_to_index,
            embeddings=dense,
            text_tfidf=text_tfidf,
            tag_tfidf=tag_tfidf,
            text_vectorizer=text_vec,
            text_svd=None,
            text_weight=0.45,
        )

    text_dim = max(2, min(48, n_items - 1, text_tfidf.shape[1] - 1))
    if text_tfidf.shape[1] > text_dim and text_dim >= 2:
        text_svd = TruncatedSVD(n_components=text_dim, random_state=42)
        text_dense = normalize(text_svd.fit_transform(text_tfidf), norm="l2")
    else:
        text_dense = normalize(text_tfidf.toarray(), norm="l2")

    tag_dim = max(2, min(56, n_items - 1, tag_tfidf.shape[1] - 1))
    if tag_tfidf.shape[1] > tag_dim and tag_dim >= 2:
        tag_svd = TruncatedSVD(n_components=tag_dim, random_state=42)
        tag_dense = normalize(tag_svd.fit_transform(tag_tfidf), norm="l2")
    else:
        tag_dense = normalize(tag_tfidf.toarray(), norm="l2")

    # Scalar metadata block (Bayesian quality, log-popularity, video/marketing richness & momentum)
    wr_arr = np.array([(it.weighted_rating - 6.5) / 2.0 for it in items], dtype=np.float32)
    pop_arr = np.array([math.log1p(max(0.0, it.popularity)) / 5.0 for it in items], dtype=np.float32)
    vid_arr = np.array([math.log1p(max(0, it.video_count)) / 3.0 for it in items], dtype=np.float32)
    vel_arr = np.array([min(1.5, max(-0.5, math.log(max(0.2, it.popularity_velocity)))) for it in items], dtype=np.float32)
    meta_dense = normalize(np.column_stack([wr_arr, pop_arr, vid_arr, vel_arr]), norm="l2")

    fused = np.hstack(
        [
            text_dense.astype(np.float32) * 0.44,
            tag_dense.astype(np.float32) * 0.50,
            meta_dense.astype(np.float32) * 0.06,
        ]
    )
    embeddings = normalize(fused, norm="l2").astype(np.float32)

    return CatalogFeatureSpace(
        items=items,
        key_to_index=key_to_index,
        embeddings=embeddings,
        text_tfidf=text_tfidf,
        tag_tfidf=tag_tfidf,
        text_vectorizer=text_vec,
        text_svd=text_svd,
        text_weight=0.44,
    )


def _project_3d(embeddings: np.ndarray) -> np.ndarray:
    """Project embeddings with UMAP up to 30k rows and scalable SVD beyond that."""
    n_samples = embeddings.shape[0]
    if n_samples == 0:
        return np.zeros((0, 3), dtype=np.float32)
    if n_samples == 1:
        return np.zeros((1, 3), dtype=np.float32)

    coords: np.ndarray | None = None
    if 20 <= n_samples <= 30_000:
        try:
            import umap  # type: ignore
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                reducer = umap.UMAP(
                    n_components=3,
                    n_neighbors=min(18, n_samples - 1),
                    min_dist=0.14,
                    metric="cosine",
                    init="spectral" if n_samples >= 35 else "random",
                    random_state=42,
                    n_jobs=1,
                )
                coords = np.asarray(reducer.fit_transform(embeddings), dtype=np.float32)
        except ImportError:
            coords = None

    if coords is None:
        components = min(3, embeddings.shape[1], n_samples - 1)
        if components >= 1:
            svd3 = TruncatedSVD(n_components=components, random_state=42)
            reduced = svd3.fit_transform(embeddings).astype(np.float32)
            coords = np.pad(reduced, ((0, 0), (0, 3 - components)))
        else:
            coords = np.zeros((n_samples, 3), dtype=np.float32)

    mins = coords.min(axis=0)
    maxs = coords.max(axis=0)
    spans = np.where((maxs - mins) > 1e-6, maxs - mins, 1.0)
    scaled = 2.0 * ((coords - mins) / spans) - 1.0
    return np.round(scaled, 4).astype(np.float32)


def _generate_cluster_label(
    cluster_items: list[CatalogItemFeatures],
    global_kw_freq: Counter[str],
    total_items: int,
    used_labels: set[str],
) -> tuple[str, list[str], list[str]]:
    """Generate a specific, cinema-grade human-readable micro-cluster name."""
    size = max(1, len(cluster_items))
    genre_counts: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    kw_counts: Counter[str] = Counter()
    lang_counts: Counter[str] = Counter()

    for it in cluster_items:
        lang_counts[it.original_language] += 1
        distinct_g = [g for g in dict.fromkeys(it.genres)]
        for g in distinct_g:
            genre_counts[g] += 1
        non_generic = [g for g in distinct_g if g not in GENERIC_LABEL_GENRES]
        pair_source = non_generic if len(non_generic) >= 2 else distinct_g
        for i in range(len(pair_source)):
            for j in range(i + 1, len(pair_source)):
                g1, g2 = sorted((pair_source[i], pair_source[j]))
                pair_counts[(g1, g2)] += 1
        for kw in set(it.keywords):
            kw_counts[kw] += 1

    scored_kws: list[tuple[float, str]] = []
    for kw, cnt in kw_counts.items():
        if cnt < 2 and size >= 6:
            continue
        global_cnt = max(1, global_kw_freq[kw])
        idf = math.log((total_items + 1.0) / (global_cnt + 1.0)) + 1.0
        lift = (cnt / size) * idf * math.log1p(cnt)
        scored_kws.append((lift, kw))
    scored_kws.sort(reverse=True)
    top_kws = [kw for _, kw in scored_kws[:4]]

    non_generic_genres = [
        g for g, _ in genre_counts.most_common() if g not in GENERIC_LABEL_GENRES
    ]
    top_genres = (non_generic_genres + [g for g, _ in genre_counts.most_common()])[:3]
    top_genres = list(dict.fromkeys(top_genres))[:3]

    lang_prefix = ""
    if lang_counts:
        dom_lang, dom_cnt = lang_counts.most_common(1)[0]
        if dom_lang != "en" and (dom_cnt / size) >= 0.45:
            lang_prefix = f"{LANG_NAMES.get(dom_lang, dom_lang.upper())} "
        else:
            indian_share = sum(cnt for lg, cnt in lang_counts.items() if lg in INDIAN_LANGS) / size
            if indian_share >= 0.50:
                lang_prefix = "Indian "

    if pair_counts:
        (g1, g2), pcnt = pair_counts.most_common(1)[0]
        if pcnt / size >= 0.24:
            core = f"{g1} × {g2}"
        else:
            core = " & ".join(top_genres[:2]) if top_genres else "Eclectic Cinema"
    elif top_genres:
        core = " & ".join(top_genres[:2])
    else:
        core = "Thematic Cinema"

    kw_suffix = ""
    if top_kws:
        pretty_kws = [k.title() for k in top_kws[:2] if k.lower() not in core.lower()]
        if pretty_kws:
            kw_suffix = f" · {' & '.join(pretty_kws)}"

    base_label = f"{lang_prefix}{core}{kw_suffix}".strip()
    candidate = base_label
    suffix_num = 2
    while candidate in used_labels:
        if len(top_kws) >= suffix_num:
            alt_kw = top_kws[suffix_num - 1].title()
            candidate = f"{lang_prefix}{core} · {alt_kw}"
        else:
            candidate = f"{base_label} ({suffix_num})"
        suffix_num += 1
    used_labels.add(candidate)
    return candidate, top_genres, top_kws


def run_catalog_clustering(
    database_path_or_store: CatalogStore,
    *,
    media_filter: str = "all",
    algorithm: str = "hdbscan",
    n_clusters: int = 14,
    min_cluster_size: int = 18,
    assign_outliers: bool = True,
    ds_only: bool = True,
    max_items: int | None = None,
    include_user_id: str | None = None,
    write_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """Cluster DS-eligible active non-adult titles and persist their 3D projection."""
    if media_filter not in {"all", "movie", "tv"}:
        raise ValueError("media_filter must be 'all', 'movie', or 'tv'")
    if algorithm not in {"hdbscan", "kmeans"}:
        raise ValueError("algorithm must be 'hdbscan' or 'kmeans'")

    store = database_path_or_store
    revision_row = store.connection.execute(
        "SELECT value FROM dashboard_state WHERE key = 'cluster_catalog_revision'"
    ).fetchone()
    catalog_revision = str(revision_row[0]) if revision_row else "0"
    space = build_catalog_feature_space(
        store.connection,
        media_filter=media_filter,
        ds_only=ds_only,
        include_user_id=include_user_id,
        max_items=max_items,
    )
    n_items = len(space.items)
    if n_items < 3:
        raise ValueError(
            "Need at least 3 active, non-adult catalog titles to build the cluster map."
        )

    coords_3d = _project_3d(space.embeddings)

    if n_items >= 25 and space.embeddings.shape[1] > 14:
        svd_cluster = TruncatedSVD(
            n_components=min(14, n_items - 2, space.embeddings.shape[1] - 1),
            random_state=42,
        )
        cluster_space = normalize(svd_cluster.fit_transform(space.embeddings), norm="l2")
    else:
        cluster_space = space.embeddings

    probs = np.ones(n_items, dtype=np.float32)
    raw_noise_count = 0
    effective_algorithm = algorithm
    eff_k = 0

    use_large_catalog_clustering = algorithm == "hdbscan" and n_items > 30_000
    if algorithm == "hdbscan" and n_items >= 8 and not use_large_catalog_clustering:
        eff_min_size = max(3, min(int(min_cluster_size), max(3, n_items // 4)))
        eff_min_samples = max(2, min(8, eff_min_size // 2))
        clusterer = HDBSCAN(
            min_cluster_size=eff_min_size,
            min_samples=eff_min_samples,
            metric="euclidean",
            cluster_selection_method="eom",
            copy=False,
        )
        labels = clusterer.fit_predict(cluster_space)
        if hasattr(clusterer, "probabilities_") and clusterer.probabilities_ is not None:
            probs = np.asarray(clusterer.probabilities_, dtype=np.float32)

        unique_clusters = sorted(c for c in set(labels.tolist()) if c >= 0)
        raw_noise_count = int(np.sum(labels == -1))

        if len(unique_clusters) < 2:
            eff_k = max(2, min(int(n_clusters), max(2, int(math.sqrt(n_items)))))
            effective_algorithm = "kmeans_fallback"
            km = KMeans(n_clusters=eff_k, n_init=10, random_state=42)
            labels = km.fit_predict(cluster_space)
            probs = np.ones(n_items, dtype=np.float32)
            raw_noise_count = 0
        elif assign_outliers and raw_noise_count > 0:
            centroids = np.vstack(
                [
                    normalize(cluster_space[labels == cid].mean(axis=0, keepdims=True))[0]
                    for cid in unique_clusters
                ]
            )
            outlier_mask = labels == -1
            sims = cluster_space[outlier_mask] @ centroids.T
            best_idx = np.argmax(sims, axis=1)
            best_sim = np.max(sims, axis=1)
            reassigned_ids = np.array([unique_clusters[i] for i in best_idx], dtype=labels.dtype)
            labels[outlier_mask] = reassigned_ids
            probs[outlier_mask] = np.clip(best_sim * 0.75, 0.15, 0.85).astype(np.float32)
    else:
        if use_large_catalog_clustering:
            effective_algorithm = "minibatch_kmeans"
            eff_k = max(
                int(n_clusters),
                min(96, max(24, int(math.sqrt(n_items) / 3))),
            )
        else:
            eff_k = max(2, min(int(n_clusters), n_items - 1))
        if n_items > 4000:
            if algorithm != "hdbscan":
                effective_algorithm = "minibatch_kmeans"
            km = MiniBatchKMeans(n_clusters=eff_k, random_state=42, batch_size=1024, n_init=5)
        else:
            km = KMeans(n_clusters=eff_k, n_init=10, random_state=42)
        labels = km.fit_predict(cluster_space)

    valid_mask = labels >= 0
    distinct_valid = set(labels[valid_mask].tolist())
    sil_score: float | None = None
    if len(distinct_valid) >= 2 and int(np.sum(valid_mask)) > len(distinct_valid):
        sample_size = min(2500, int(np.sum(valid_mask)))
        try:
            sil_score = round(
                float(
                    silhouette_score(
                        cluster_space[valid_mask],
                        labels[valid_mask],
                        metric="cosine",
                        sample_size=sample_size,
                        random_state=42,
                    )
                ),
                4,
            )
        except ValueError:
            sil_score = None

    global_kw_freq: Counter[str] = Counter()
    for it in space.items:
        for kw in set(it.keywords):
            global_kw_freq[kw] += 1

    raw_cids = sorted(c for c in set(labels.tolist()) if c >= 0)
    cluster_sizes = np.bincount(labels[labels >= 0])
    raw_cids.sort(key=lambda cid: int(cluster_sizes[cid]), reverse=True)
    cid_remap = {old_cid: new_idx for new_idx, old_cid in enumerate(raw_cids)}

    remapped_labels = np.array(
        [cid_remap[c] if c >= 0 else -1 for c in labels.tolist()], dtype=np.int32
    )

    used_labels: set[str] = set()
    cluster_summaries: list[dict[str, Any]] = []
    cluster_label_map: dict[int, str] = {-1: "Unclustered Outliers"}
    cluster_members: list[list[int]] = [[] for _ in raw_cids]
    for item_index, cluster_id in enumerate(remapped_labels):
        if cluster_id >= 0:
            cluster_members[int(cluster_id)].append(item_index)

    for new_cid in range(len(raw_cids)):
        member_indices = cluster_members[new_cid]
        member_items = [space.items[i] for i in member_indices]
        label, top_genres, top_kws = _generate_cluster_label(
            member_items, global_kw_freq, n_items, used_labels
        )
        cluster_label_map[new_cid] = label

        exemplars = sorted(
            member_items,
            key=lambda m: m.weighted_rating * math.log1p(max(1.0, m.popularity)),
            reverse=True,
        )[:5]
        lang_dist = Counter(m.original_language for m in member_items).most_common(3)
        cx, cy, cz = (
            float(value)
            for value in np.mean(coords_3d[member_indices], axis=0)
        )
        avg_wr = round(float(np.mean([m.weighted_rating for m in member_items])), 2)

        cluster_summaries.append(
            {
                "clusterId": new_cid,
                "label": label,
                "size": len(member_items),
                "moviesCount": sum(1 for m in member_items if m.media_type == "movie"),
                "tvCount": sum(1 for m in member_items if m.media_type == "tv"),
                "avgWeightedRating": avg_wr,
                "topGenres": top_genres,
                "topKeywords": top_kws,
                "dominantLanguages": [lg for lg, _ in lang_dist],
                "exemplars": [
                    {
                        "mediaType": ex.media_type,
                        "tmdbId": ex.tmdb_id,
                        "title": ex.title,
                        "year": ex.year,
                    }
                    for ex in exemplars
                ],
                "centroidX": round(cx, 4),
                "centroidY": round(cy, 4),
                "centroidZ": round(cz, 4),
            }
        )

    run_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    params_obj = {
        "mediaFilter": media_filter,
        "algorithm": algorithm,
        "nClusters": n_clusters,
        "minClusterSize": min_cluster_size,
        "assignOutliers": assign_outliers,
        "dsOnly": ds_only,
        "maxItems": max_items,
        "effectiveAlgorithm": (
            effective_algorithm
        ),
    }

    def _persist_clusters() -> None:
        with store.connection:
            valid_rows = [
                (
                    run_id,
                    space.items[i].media_type,
                    space.items[i].tmdb_id,
                    int(remapped_labels[i]),
                    cluster_label_map.get(int(remapped_labels[i]), "Unclustered"),
                    round(float(probs[i]), 4),
                    float(coords_3d[i, 0]),
                    float(coords_3d[i, 1]),
                    float(coords_3d[i, 2]),
                )
                for i in range(n_items)
            ]
            store.connection.execute(
                """
                INSERT INTO cluster_runs (
                    run_id, media_filter, algorithm, item_count, cluster_count,
                    noise_count, silhouette_score, parameters_json, clusters_summary_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    media_filter,
                    params_obj["effectiveAlgorithm"],
                    len(valid_rows),
                    len(cluster_summaries),
                    int(np.sum(remapped_labels == -1)),
                    sil_score,
                    json.dumps(params_obj, separators=(",", ":")),
                    json.dumps(cluster_summaries, ensure_ascii=False, separators=(",", ":")),
                    created_at,
                ),
            )
            if media_filter == "all":
                store.connection.execute("DELETE FROM media_clusters")
            else:
                store.connection.execute(
                    "DELETE FROM media_clusters WHERE media_type = ?", (media_filter,)
                )
            store.connection.executemany(
                """
                INSERT INTO media_clusters (
                    run_id, media_type, tmdb_id, cluster_id, cluster_label,
                    membership_prob, coord_x, coord_y, coord_z
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (media_type, tmdb_id) DO UPDATE SET
                    run_id = excluded.run_id,
                    cluster_id = excluded.cluster_id,
                    cluster_label = excluded.cluster_label,
                    membership_prob = excluded.membership_prob,
                    coord_x = excluded.coord_x,
                    coord_y = excluded.coord_y,
                    coord_z = excluded.coord_z
                """,
                valid_rows,
            )
            if hasattr(store, "_set_table_count"):
                store._set_table_count(
                    "media_clusters",
                    store.connection.execute("SELECT COUNT(*) FROM media_clusters").fetchone()[0],
                )
                store._set_table_count(
                    "cluster_runs",
                    store.connection.execute("SELECT COUNT(*) FROM cluster_runs").fetchone()[0],
                )
            if media_filter == "all":
                store.connection.execute(
                    """
                    UPDATE dashboard_state SET value = '0'
                    WHERE key = 'cluster_projection_dirty'
                      AND (
                        SELECT value FROM dashboard_state
                        WHERE key = 'cluster_catalog_revision'
                      ) = ?
                    """,
                    (catalog_revision,),
                )

    eff_lock = write_lock or getattr(store, "_write_lock", None)
    if eff_lock is not None:
        with eff_lock:
            _persist_clusters()
    else:
        _persist_clusters()

    return {
        "runId": run_id,
        "createdAt": created_at,
        "mediaFilter": media_filter,
        "algorithm": params_obj["effectiveAlgorithm"],
        "itemCount": n_items,
        "clusterCount": len(cluster_summaries),
        "rawOutliersFound": raw_noise_count,
        "unassignedCount": int(np.sum(remapped_labels == -1)),
        "silhouetteScore": sil_score,
        "clusters": cluster_summaries,
    }


def get_cluster_map_snapshot(
    connection: sqlite3.Connection,
    *,
    media_filter: str = "all",
    cluster_id: int | None = None,
    user_id: str | None = None,
    max_points: int | None = None,
) -> dict[str, Any]:
    """Read persisted 3D points for the latest clustering run in compact columnar format."""
    run_row = connection.execute(
        """
        SELECT run_id, media_filter, algorithm, item_count, cluster_count,
               noise_count, silhouette_score, clusters_summary_json, created_at
        FROM cluster_runs
        ORDER BY created_at DESC
        LIMIT 1
        """
    ).fetchone()
    dirty_row = connection.execute(
        "SELECT value FROM dashboard_state WHERE key = 'cluster_projection_dirty'"
    ).fetchone()
    projection_dirty = bool(dirty_row and dirty_row[0] == "1")
    if run_row is None:
        return {
            "available": False,
            "run": None,
            "clusters": [],
            "columns": None,
            "points": [],
            "projectionDirty": projection_dirty,
        }

    clusters = json.loads(run_row[7]) if run_row[7] else []
    conditions = ["c.adult = 0", "c.tmdb_active = 1"]
    params: list[Any] = []
    if media_filter in {"movie", "tv"}:
        conditions.append("mc.media_type = ?")
        params.append(media_filter)
    if cluster_id is not None:
        conditions.append("mc.cluster_id = ?")
        params.append(int(cluster_id))
    order_limit_clause = ""
    if max_points is not None:
        order_limit_clause = "ORDER BY c.popularity DESC LIMIT ?"
        params.append(int(max_points))

    user_watched: set[tuple[str, int]] = set()
    user_watchlist: set[tuple[str, int]] = set()
    if user_id:
        for mtype, tid, lstate in connection.execute(
            """
            SELECT media_type, tmdb_id, list_state
            FROM user_media_library
            WHERE user_id = ? AND COALESCE(is_adult, 0) = 0
            """,
            (user_id,),
        ):
            if lstate == "watched":
                user_watched.add((mtype, int(tid)))
            elif lstate == "watchlist":
                user_watchlist.add((mtype, int(tid)))

        for mtype, tid, sig in connection.execute(
            "SELECT media_type, tmdb_id, signal_type FROM interaction_events WHERE user_id = ?",
            (user_id,),
        ):
            if sig in {"marked_watched", "liked"}:
                user_watched.add((mtype, int(tid)))
            elif sig == "watchlist_added" and (mtype, int(tid)) not in user_watched:
                user_watchlist.add((mtype, int(tid)))

    point_rows = connection.execute(
        f"""
        SELECT
            mc.media_type, mc.tmdb_id, mc.cluster_id,
            mc.coord_x, mc.coord_y, mc.coord_z,
            c.title, SUBSTR(c.release_date, 1, 4) AS year,
            c.weighted_rating, c.poster_path
        FROM media_clusters mc
        JOIN media_catalog c
          ON c.media_type = mc.media_type AND c.tmdb_id = mc.tmdb_id
        WHERE {' AND '.join(conditions)}
        {order_limit_clause}
        """,
        params,
    ).fetchall()

    media_types: list[int] = []   # 0 = movie, 1 = tv
    tmdb_ids: list[int] = []
    cluster_ids: list[int] = []
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    titles: list[str] = []
    years: list[str] = []
    ratings: list[float | None] = []
    poster_paths: list[str] = []
    user_states: list[int] = []   # 0 = none, 1 = watched, 2 = watchlist

    for mtype, tid, cid, x, y, z, title, year, wr, poster_path in point_rows:
        tid_int = int(tid)
        key = (mtype, tid_int)
        ustate = 1 if key in user_watched else (2 if key in user_watchlist else 0)
        media_types.append(1 if mtype == "tv" else 0)
        tmdb_ids.append(tid_int)
        cluster_ids.append(int(cid))
        xs.append(round(float(x), 4))
        ys.append(round(float(y), 4))
        zs.append(round(float(z), 4))
        titles.append(title or "")
        years.append(year or "")
        ratings.append(round(float(wr), 1) if wr is not None else None)
        poster_paths.append(poster_path or "")
        user_states.append(ustate)

    return {
        "available": True,
        "run": {
            "runId": run_row[0],
            "mediaFilter": run_row[1],
            "algorithm": run_row[2],
            "itemCount": run_row[3],
            "clusterCount": run_row[4],
            "noiseCount": run_row[5],
            "silhouetteScore": run_row[6],
            "createdAt": run_row[8],
        },
        "clusters": clusters,
        "columns": {
            "count": len(tmdb_ids),
            "mediaType": media_types,
            "tmdbId": tmdb_ids,
            "clusterId": cluster_ids,
            "x": xs,
            "y": ys,
            "z": zs,
            "title": titles,
            "year": years,
            "weightedRating": ratings,
            "posterPath": poster_paths,
            "userState": user_states,
        },
        "projectionDirty": projection_dirty,
    }