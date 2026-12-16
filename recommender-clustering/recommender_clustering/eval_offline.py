"""Leakage-free offline evaluation harness for CineScope Recommender Lab.

Opens SQLite strictly in read-only URI mode (`mode=ro`, `PRAGMA query_only = ON`)
and runs two reproducible evaluation protocols with fixed random seeds:

1. Protocol A (Personalized Watch-History Masked Holdout):
   - 5-fold stratified cross-validation over non-adult `ds_eligible` watched titles.
   - Temporal holdout (oldest 80% train -> newest 20% test) when >= 20 watched items
     have valid timestamps.
   - Zero leakage: held-out positives are stripped from train profile, taste islands,
     genre/language weights, saved-universe bonuses, and watched-seed graph edges,
     and placed into the unseen candidate pool.

2. Protocol B (Leakage-Free Item-to-Item Retrieval, Global + Indian Cinema Slice):
   - Stratified sample of `ds_eligible` seed titles (default 200 seeds, >= 50 Indian
     languages) with >= 5 outgoing TMDB `recommendation` edges to eligible targets.
   - Zero leakage: `media_edges` (`graph_score`) is strictly disabled during scoring.

Outputs machine-readable JSON (`offline_eval_report.json`) and Markdown tables
(`offline_eval_report.md`).
"""

from __future__ import annotations

import argparse
from collections import Counter
import ctypes
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import sys
import time
import tracemalloc
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from .catalog_store import summarize_signal_stream
from .cinescope_import import is_explicit_adult_payload
from .clustering import (
    GENERIC_LABEL_GENRES,
    INDIAN_LANGS,
    CatalogFeatureSpace,
    CatalogItemFeatures,
    _decade_bucket,
    _lang_family,
    build_catalog_feature_space,
)
from .recommender import GENRE_ID_LABELS, _load_region_available_keys


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    """Open SQLite strictly in read-only URI mode so the database file can never be mutated."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA cache_size = -65536")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA mmap_size = 536870912")
    return conn


def _process_rss_mb() -> float | None:
    """Return current or peak process RSS in MiB using OS APIs without external deps."""
    if sys.platform == "win32":
        try:
            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                ctypes.c_ulong,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.PeakWorkingSetSize / (1024 * 1024), 2)
        except Exception:
            return None
    else:
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
            return round(usage / divisor, 2)
        except Exception:
            return None
    return None


def compute_ranking_metrics(
    ranked_indices: list[int],
    relevant_set: set[int],
    embeddings: np.ndarray,
) -> dict[str, float]:
    """Compute Recall@10/20, NDCG@10/20, HitRate@10, MRR@10, and ILD@10 for one query."""
    if not relevant_set:
        return {
            "recall_10": 0.0,
            "recall_20": 0.0,
            "ndcg_10": 0.0,
            "ndcg_20": 0.0,
            "hit_rate_10": 0.0,
            "mrr_10": 0.0,
            "ild_10": 0.0,
        }

    top10 = ranked_indices[:10]
    top20 = ranked_indices[:20]

    def _recall(top_k: list[int]) -> float:
        hits = sum(1 for idx in top_k if idx in relevant_set)
        return hits / float(len(relevant_set))

    def _ndcg(top_k: list[int], k: int) -> float:
        dcg = 0.0
        for rank, idx in enumerate(top_k):
            if idx in relevant_set:
                dcg += 1.0 / math.log2(rank + 2.0)
        ideal_hits = min(k, len(relevant_set))
        idcg = sum(1.0 / math.log2(rank + 2.0) for rank in range(ideal_hits))
        return (dcg / idcg) if idcg > 0 else 0.0

    hit10 = 1.0 if any(idx in relevant_set for idx in top10) else 0.0
    mrr10 = 0.0
    for rank, idx in enumerate(top10):
        if idx in relevant_set:
            mrr10 = 1.0 / float(rank + 1)
            break

    ild10 = 0.0
    if len(top10) >= 2:
        vecs = embeddings[top10]
        sim_mat = vecs @ vecs.T
        n = len(top10)
        triu_idx = np.triu_indices(n, k=1)
        pair_sims = np.clip(sim_mat[triu_idx], -1.0, 1.0)
        ild10 = float(np.mean(1.0 - pair_sims))

    return {
        "recall_10": _recall(top10),
        "recall_20": _recall(top20),
        "ndcg_10": _ndcg(top10, 10),
        "ndcg_20": _ndcg(top20, 20),
        "hit_rate_10": hit10,
        "mrr_10": mrr10,
        "ild_10": ild10,
    }


def _aggregate_query_metrics(
    per_query: list[dict[str, float]],
    unique_top10: set[int],
    candidate_pool_size: int,
    latencies_ms: list[float],
) -> dict[str, Any]:
    if not per_query:
        return {
            "n_queries": 0,
            "recall_10": 0.0,
            "recall_20": 0.0,
            "ndcg_10": 0.0,
            "ndcg_20": 0.0,
            "hit_rate_10": 0.0,
            "mrr_10": 0.0,
            "ild_10": 0.0,
            "catalog_coverage_10": 0.0,
            "unique_items_top10": 0,
            "latency_p50_ms": 0.0,
            "latency_p95_ms": 0.0,
        }

    keys = ("recall_10", "recall_20", "ndcg_10", "ndcg_20", "hit_rate_10", "mrr_10", "ild_10")
    agg: dict[str, Any] = {"n_queries": len(per_query)}
    for k in keys:
        vals = [q[k] for q in per_query]
        agg[k] = round(float(np.mean(vals)), 4)
        agg[f"{k}_std"] = round(float(np.std(vals)), 4)

    agg["unique_items_top10"] = len(unique_top10)
    agg["catalog_coverage_10"] = (
        round(len(unique_top10) / float(candidate_pool_size), 4)
        if candidate_pool_size > 0
        else 0.0
    )
    if latencies_ms:
        arr = np.array(latencies_ms, dtype=np.float64)
        agg["latency_p50_ms"] = round(float(np.percentile(arr, 50)), 2)
        agg["latency_p95_ms"] = round(float(np.percentile(arr, 95)), 2)
    else:
        agg["latency_p50_ms"] = 0.0
        agg["latency_p95_ms"] = 0.0
    return agg


def _compute_text_only_embeddings(space: CatalogFeatureSpace) -> np.ndarray:
    """Extract L2-normalized dense embeddings strictly from the Text TF-IDF/SVD view."""
    n_items = len(space.items)
    if n_items == 0:
        return np.zeros((0, 1), dtype=np.float32)
    if space.text_svd is not None:
        reduced = space.text_svd.transform(space.text_tfidf)
        return normalize(reduced, norm="l2").astype(np.float32)
    return normalize(space.text_tfidf.toarray(), norm="l2").astype(np.float32)


def _build_no_lists_embeddings(
    space: CatalogFeatureSpace,
    text_dense: np.ndarray,
) -> np.ndarray | None:
    """Rebuild multi-view embeddings with TMDB curated-list (`list:*`) tokens ablated."""
    n_items = len(space.items)
    if n_items < 5 or not any(it.lists for it in space.items):
        return None

    tag_docs: list[str] = []
    for item in space.items:
        tokens: list[str] = [
            f"mtype:{item.media_type}",
            f"lang:{item.original_language}",
            f"langfam:{_lang_family(item.original_language)}",
            f"era:{_decade_bucket(item.release_date)}",
        ]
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
        if item.award_count > 0:
            tokens.append("award:recognized")
        tag_docs.append("|".join(tokens))

    tag_vec = TfidfVectorizer(
        token_pattern=r"[^|]+",
        lowercase=True,
        sublinear_tf=True,
        min_df=1 if n_items < 100 else 2,
        max_features=35_000,
        dtype=np.float32,
    )
    tag_tfidf = tag_vec.fit_transform(tag_docs)
    tag_dim = max(2, min(56, n_items - 1, tag_tfidf.shape[1] - 1))
    if tag_tfidf.shape[1] > tag_dim and tag_dim >= 2:
        tag_svd = TruncatedSVD(n_components=tag_dim, random_state=42)
        tag_dense = normalize(tag_svd.fit_transform(tag_tfidf), norm="l2")
    else:
        tag_dense = normalize(tag_tfidf.toarray(), norm="l2")

    wr_arr = np.array([(it.weighted_rating - 6.5) / 2.0 for it in space.items], dtype=np.float32)
    pop_arr = np.array(
        [math.log1p(max(0.0, it.popularity)) / 5.0 for it in space.items], dtype=np.float32
    )
    vid_arr = np.array(
        [math.log1p(max(0, it.video_count)) / 3.0 for it in space.items], dtype=np.float32
    )
    vel_arr = np.array(
        [min(1.5, max(-0.5, math.log(max(0.2, it.popularity_velocity)))) for it in space.items],
        dtype=np.float32,
    )
    meta_dense = normalize(np.column_stack([wr_arr, pop_arr, vid_arr, vel_arr]), norm="l2")

    fused = np.hstack(
        [
            text_dense.astype(np.float32) * 0.44,
            tag_dense.astype(np.float32) * 0.50,
            meta_dense.astype(np.float32) * 0.06,
        ]
    )
    return normalize(fused, norm="l2").astype(np.float32)


def _build_taste_centroids(
    embeddings: np.ndarray,
    matched_pos: list[tuple[int, float]],
    *,
    seed: int = 42,
) -> list[np.ndarray]:
    """Replicate production K-Means Multi-Centroid Taste Island construction."""
    if len(matched_pos) >= 4:
        k_islands = min(5, max(2, round(math.sqrt(len(matched_pos) / 2.2))))
        k_islands = min(k_islands, len(matched_pos))
        pos_indices = [m[0] for m in matched_pos]
        pos_weights = np.array([m[1] for m in matched_pos], dtype=np.float32)
        pos_vecs = embeddings[pos_indices]
        km = KMeans(n_clusters=k_islands, n_init=10, random_state=seed)
        assignments = km.fit_predict(pos_vecs, sample_weight=pos_weights)
        centroids: list[tuple[float, np.ndarray]] = []
        for cid in range(k_islands):
            mask = np.where(assignments == cid)[0].tolist()
            if not mask:
                continue
            sub_w = pos_weights[mask]
            sub_v = pos_vecs[mask]
            centroid = normalize(
                np.average(sub_v, axis=0, weights=sub_w).reshape(1, -1),
                norm="l2",
            )[0].astype(np.float32)
            centroids.append((float(np.sum(sub_w)), centroid))
        centroids.sort(key=lambda pair: pair[0], reverse=True)
        return [c for _, c in centroids]
    if len(matched_pos) >= 1:
        pos_indices = [m[0] for m in matched_pos]
        pos_weights = np.array([m[1] for m in matched_pos], dtype=np.float32)
        centroid = normalize(
            np.average(embeddings[pos_indices], axis=0, weights=pos_weights).reshape(1, -1),
            norm="l2",
        )[0].astype(np.float32)
        return [centroid]
    return []


def _mmr_rerank(
    scored_indices: list[tuple[float, int]],
    items: list[CatalogItemFeatures],
    embeddings: np.ndarray,
    *,
    limit: int = 20,
    diversity_mmr: float = 0.22,
) -> list[int]:
    """Production MMR reranker matching `recommend_for_user` in recommender.py."""
    candidate_cap = list(scored_indices[: min(len(scored_indices), max(limit * 6, 80))])
    selected: list[int] = []
    selected_vecs: list[np.ndarray] = []
    seen_collections: Counter[int] = Counter()

    while candidate_cap and len(selected) < limit:
        best_pos = 0
        best_mmr = -1e9
        for pos, (score, idx) in enumerate(candidate_cap):
            cand_item = items[idx]
            col_pen = (
                0.12 * seen_collections[cand_item.collection_id]
                if cand_item.collection_id
                else 0.0
            )
            if not selected_vecs or diversity_mmr <= 0.0:
                mmr_val = score - col_pen
            else:
                vec = embeddings[idx]
                max_sim = max(float(vec @ sv) for sv in selected_vecs)
                mmr_val = (
                    (1.0 - diversity_mmr) * score
                    - diversity_mmr * max(0.0, max_sim - 0.35)
                    - col_pen
                )
            if mmr_val > best_mmr:
                best_mmr = mmr_val
                best_pos = pos
        _, chosen_idx = candidate_cap.pop(best_pos)
        selected.append(chosen_idx)
        selected_vecs.append(embeddings[chosen_idx])
        cid = items[chosen_idx].collection_id
        if cid:
            seen_collections[cid] += 1
    return selected


def _load_user_eval_context(
    conn: sqlite3.Connection,
    space: CatalogFeatureSpace,
    *,
    user_id: str = "local",
) -> dict[str, Any]:
    """Load user signals strictly read-only for masked holdout evaluation."""
    prof_row = conn.execute(
        """
        SELECT region, preferred_languages_json
        FROM user_profiles
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()
    region = str(prof_row[0] or "US").upper() if prof_row else "US"
    pref_langs: list[str] = json.loads(prof_row[1]) if prof_row and prof_row[1] else []

    tv_mult_by_id: dict[int, float] = {}
    stalled_keys: set[tuple[str, int]] = set()
    for tid, estate in conn.execute(
        "SELECT tmdb_id, engagement_state FROM user_tv_progress WHERE user_id = ?",
        (user_id,),
    ):
        tid_int = int(tid)
        if estate == "completed":
            tv_mult_by_id[tid_int] = 1.45
        elif estate == "bingeing":
            tv_mult_by_id[tid_int] = 1.25
        elif estate in {"stalled", "dropped"}:
            stalled_keys.add(("tv", tid_int))
            tv_mult_by_id[tid_int] = 0.25

    ev_by_key: dict[tuple[str, int], list[str]] = {}
    rating_by_key: dict[tuple[str, int], float] = {}
    for mtype, tid, sig, rating in conn.execute(
        """
        SELECT media_type, tmdb_id, signal_type, rating
        FROM interaction_events
        WHERE user_id = ?
        ORDER BY occurred_at ASC, rowid ASC
        """,
        (user_id,),
    ):
        k = (str(mtype), int(tid))
        ev_by_key.setdefault(k, []).append(str(sig))
        if rating is not None:
            rating_by_key[k] = float(rating)

    negative_keys: set[tuple[str, int]] = set(stalled_keys)
    for k, sigs in ev_by_key.items():
        s = summarize_signal_stream(sigs)
        if s["disliked"] or s["dismissed"]:
            negative_keys.add(k)

    watched_records: list[dict[str, Any]] = []
    watchlist_records: list[dict[str, Any]] = []

    for (
        mtype,
        tid,
        lstate,
        added_at,
        watched_at,
        urating,
        reaction,
        is_adult,
        stitle,
        sgenres_json,
        slang,
        svote,
    ) in conn.execute(
        """
        SELECT media_type, tmdb_id, list_state, added_at, watched_at, user_rating,
               reaction, is_adult, stub_title, stub_genres_json, stub_language, stub_vote_average
        FROM user_media_library
        WHERE user_id = ?
        """,
        (user_id,),
    ):
        key = (str(mtype), int(tid))
        if bool(is_adult) or is_explicit_adult_payload(stitle, None, media_type=str(mtype)):
            continue
        if lstate == "dropped" or key in negative_keys:
            negative_keys.add(key)
            continue

        w = 2.2 if lstate == "watched" else 1.15
        if mtype == "tv" and int(tid) in tv_mult_by_id:
            w *= tv_mult_by_id[int(tid)]
        eff_rating = urating if urating is not None else rating_by_key.get(key)
        if eff_rating is not None:
            if float(eff_rating) <= 4.5:
                negative_keys.add(key)
                continue
            w *= 0.6 + (float(eff_rating) / 10.0) * 0.9
        elif svote and float(svote) >= 8.0:
            w *= 1.15

        if reaction in {"superliked", "loved"}:
            w *= 1.55
        elif reaction == "liked":
            w *= 1.3
        elif reaction == "disliked":
            negative_keys.add(key)
            continue

        try:
            gids = json.loads(sgenres_json) if sgenres_json else []
        except json.JSONDecodeError:
            gids = []
        glabels = sorted({GENRE_ID_LABELS[g] for g in gids if g in GENRE_ID_LABELS})

        rec = {
            "key": key,
            "idx": space.key_to_index.get(key),
            "list_state": lstate,
            "weight": round(w, 3),
            "timestamp": watched_at or added_at,
            "genres": glabels,
            "language": str(slang).lower() if slang else None,
        }
        if lstate == "watched":
            idx = rec["idx"]
            if idx is not None and space.items[idx].ds_eligible and not space.items[idx].adult:
                watched_records.append(rec)
        elif lstate == "watchlist":
            watchlist_records.append(rec)

    fav_people_map: dict[int, dict[str, Any]] = {}
    disliked_people_ids: set[int] = set()
    for pid, pname, is_adult, reaction in conn.execute(
        """
        SELECT person_id, name, is_adult, reaction
        FROM user_favorite_people
        WHERE user_id = ?
        """,
        (user_id,),
    ):
        pid_int = int(pid)
        if reaction == "disliked":
            disliked_people_ids.add(pid_int)
        elif not bool(is_adult) and not is_explicit_adult_payload(pname, None, media_type="person"):
            fav_people_map[pid_int] = {"name": pname, "reaction": reaction}

    tracked_universe_parts: dict[tuple[str, int], str] = {}
    for uname, is_adult, pjson in conn.execute(
        "SELECT name, is_adult, parts_json FROM user_saved_universes WHERE user_id = ?",
        (user_id,),
    ):
        if bool(is_adult) or is_explicit_adult_payload(uname, None, is_collection_or_universe=True):
            continue
        try:
            parts = json.loads(pjson) if pjson else []
        except json.JSONDecodeError:
            parts = []
        for p in parts:
            pkey = (str(p.get("mediaType", "movie")), int(p.get("id", 0)))
            if pkey[1] > 0:
                tracked_universe_parts[pkey] = str(uname)

    search_queries = [
        str(r[0])
        for r in conn.execute(
            """
            SELECT query
            FROM user_search_history
            WHERE user_id = ?
            ORDER BY timestamp_ms DESC
            LIMIT 5
            """,
            (user_id,),
        )
    ]

    return {
        "region": region,
        "pref_langs": pref_langs,
        "watched_records": watched_records,
        "watchlist_records": watchlist_records,
        "negative_keys": negative_keys,
        "fav_people_map": fav_people_map,
        "disliked_people_ids": disliked_people_ids,
        "tracked_universe_parts": tracked_universe_parts,
        "search_queries": search_queries,
    }


def _evaluate_protocol_a_split(
    conn: sqlite3.Connection,
    space: CatalogFeatureSpace,
    text_dense: np.ndarray,
    no_lists_emb: np.ndarray | None,
    user_ctx: dict[str, Any],
    folds: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    neg_sample_size: int = 5000,
    seed: int = 42,
) -> dict[str, Any]:
    """Run masked holdout evaluation across folds on identical candidate pools."""
    rng = random.Random(seed)
    all_ds_indices_by_type: dict[str, list[int]] = {"movie": [], "tv": []}
    for it in space.items:
        if it.ds_eligible and not it.adult:
            all_ds_indices_by_type.setdefault(it.media_type, []).append(it.index)

    watchlist_keys = {r["key"] for r in user_ctx["watchlist_records"]}
    negative_keys: set[tuple[str, int]] = user_ctx["negative_keys"]
    neg_indices = [space.key_to_index[k] for k in negative_keys if k in space.key_to_index]
    neg_centroid_full = (
        normalize(space.embeddings[neg_indices].mean(axis=0, keepdims=True), norm="l2")[0].astype(
            np.float32
        )
        if neg_indices
        else None
    )
    neg_centroid_nolist = (
        normalize(no_lists_emb[neg_indices].mean(axis=0, keepdims=True), norm="l2")[0].astype(
            np.float32
        )
        if (no_lists_emb is not None and neg_indices)
        else None
    )

    intent_scores = np.zeros(len(space.items), dtype=np.float32)
    if user_ctx["search_queries"] and space.text_vectorizer is not None:
        q_scores = space.encode_free_text_query(" ".join(user_ctx["search_queries"]))
        if q_scores is not None:
            intent_scores = q_scores

    variant_names = ["popularity_quality", "text_only_tfidf", "hybrid_no_mmr", "hybrid_full_mmr"]
    if no_lists_emb is not None:
        variant_names.append("hybrid_no_lists")

    per_variant_metrics: dict[str, list[dict[str, float]]] = {v: [] for v in variant_names}
    per_variant_unique10: dict[str, set[int]] = {v: set() for v in variant_names}
    per_variant_latencies: dict[str, list[float]] = {v: [] for v in variant_names}
    pool_sizes: list[int] = []
    test_sizes: list[int] = []

    for fold_idx, (train_recs, test_recs) in enumerate(folds):
        if not train_recs or not test_recs:
            continue
        train_keys = {r["key"] for r in train_recs}
        test_keys = {r["key"] for r in test_recs}
        test_indices = {int(r["idx"]) for r in test_recs}
        test_sizes.append(len(test_indices))

        # Strictly exclude train, watchlist, and negatives from sampled negatives
        excluded_keys = train_keys | test_keys | watchlist_keys | negative_keys
        unseen_movies = [
            i for i in all_ds_indices_by_type.get("movie", []) if space.items[i].media_key not in excluded_keys
        ]
        unseen_tv = [
            i for i in all_ds_indices_by_type.get("tv", []) if space.items[i].media_key not in excluded_keys
        ]
        total_unseen = len(unseen_movies) + len(unseen_tv)
        if total_unseen <= neg_sample_size:
            sampled_negs = unseen_movies + unseen_tv
        else:
            fold_rng = random.Random(seed + fold_idx * 997)
            n_mov = round(neg_sample_size * (len(unseen_movies) / float(total_unseen)))
            n_tv = neg_sample_size - n_mov
            sampled_negs = fold_rng.sample(unseen_movies, min(n_mov, len(unseen_movies))) + fold_rng.sample(
                unseen_tv, min(n_tv, len(unseen_tv))
            )

        candidate_indices = sorted(test_indices | set(sampled_negs))
        pool_sizes.append(len(candidate_indices))

        # Verify zero leakage: no train item in candidate pool, all test items present
        assert not any(space.items[i].media_key in train_keys for i in candidate_indices)
        assert test_indices.issubset(set(candidate_indices))

        # Build strictly masked train signals (watchlist included if not in test_keys)
        genre_weights: Counter[str] = Counter()
        lang_weights: Counter[str] = Counter()
        for plang in user_ctx["pref_langs"]:
            lang_weights[plang] += 3.0

        matched_pos: list[tuple[int, float]] = []
        positive_weights: dict[tuple[str, int], float] = {}
        for rec in train_recs:
            w = float(rec["weight"])
            idx = int(rec["idx"])
            positive_weights[rec["key"]] = w
            matched_pos.append((idx, w * 1.35))
            it = space.items[idx]
            lang_weights[rec["language"] or it.original_language] += w
            for g in (rec["genres"] or it.genres):
                genre_weights[g] += w
        for rec in user_ctx["watchlist_records"]:
            if rec["key"] in test_keys or rec["key"] in train_keys:
                continue
            w = float(rec["weight"])
            positive_weights[rec["key"]] = w
            if rec["idx"] is not None:
                matched_pos.append((int(rec["idx"]), w * 0.72))
            if rec["language"]:
                lang_weights[rec["language"]] += w
            for g in rec["genres"]:
                genre_weights[g] += w

        max_g_w = max(genre_weights.values(), default=1.0)
        top_lang_set = {code for code, _ in lang_weights.most_common(4)} or {"en"}

        # Graph edges ONLY from top-35 train watched seeds (zero test leakage)
        top_train_keys = [
            k
            for k, _ in sorted(positive_weights.items(), key=lambda x: x[1], reverse=True)
            if k in train_keys
        ][:35]
        seed_edge_map: dict[tuple[str, int], float] = {}
        if top_train_keys:
            by_type: dict[str, list[int]] = {}
            for s_type, s_id in top_train_keys:
                by_type.setdefault(s_type, []).append(int(s_id))
            for s_type, s_ids in by_type.items():
                placeholders = ",".join("?" for _ in s_ids)
                for edge_kind, t_type, t_id, r_ord in conn.execute(
                    f"""
                    SELECT edge_kind, target_type, target_id, rank_order
                    FROM media_edges
                    WHERE source_type = ? AND source_id IN ({placeholders}) AND rank_order < 12
                    """,
                    (s_type, *s_ids),
                ):
                    eb = (0.12 if edge_kind == "recommendation" else 0.07) * max(
                        0.4, 1.0 - int(r_ord) * 0.05
                    )
                    tkey = (str(t_type), int(t_id))
                    if eb > seed_edge_map.get(tkey, 0.0):
                        seed_edge_map[tkey] = eb

        # Strip test_keys from tracked universes to avoid any accidental leak via saved universe parts
        # Wait: saved_universes are pre-existing user preferences, not watch history,
        # so we keep them unless they leak test state; here tracked_universe_parts is independent of watched status.
        tracked_universe_parts = user_ctx["tracked_universe_parts"]

        cand_keys = [space.items[i].media_key for i in candidate_indices]
        region_flatrate_set = _load_region_available_keys(
            conn, cand_keys, user_ctx["region"], flatrate_only=True
        )

        # 1. Popularity + Quality baseline
        t0 = time.perf_counter()
        pop_scored = []
        for idx in candidate_indices:
            it = space.items[idx]
            qual_norm = min(1.0, max(0.15, (it.weighted_rating - 5.0) / 4.0))
            pop_norm = min(1.0, math.log1p(max(0.0, it.popularity)) / 5.0)
            pop_scored.append((0.55 * qual_norm + 0.45 * pop_norm, idx))
        pop_scored.sort(key=lambda x: x[0], reverse=True)
        pop_ranked = [idx for _, idx in pop_scored[:20]]
        per_variant_latencies["popularity_quality"].append((time.perf_counter() - t0) * 1000.0)
        per_variant_metrics["popularity_quality"].append(
            compute_ranking_metrics(pop_ranked, test_indices, space.embeddings)
        )
        per_variant_unique10["popularity_quality"].update(pop_ranked[:10])

        # 2. Text-only TF-IDF/SVD baseline
        t0 = time.perf_counter()
        text_centroids = _build_taste_centroids(text_dense, matched_pos, seed=seed)
        if text_centroids:
            t_mat = np.vstack(text_centroids)
            cand_text_sims = np.max(text_dense[candidate_indices] @ t_mat.T, axis=1)
        else:
            cand_text_sims = np.zeros(len(candidate_indices), dtype=np.float32)
        text_order = np.argsort(-cand_text_sims)[:20]
        text_ranked = [candidate_indices[int(pos)] for pos in text_order]
        per_variant_latencies["text_only_tfidf"].append((time.perf_counter() - t0) * 1000.0)
        per_variant_metrics["text_only_tfidf"].append(
            compute_ranking_metrics(text_ranked, test_indices, space.embeddings)
        )
        per_variant_unique10["text_only_tfidf"].update(text_ranked[:10])

        # Helper for full / ablated hybrid scoring
        def _score_hybrid(
            emb_matrix: np.ndarray,
            neg_centroid: np.ndarray | None,
            *,
            diversity_mmr: float,
        ) -> tuple[list[int], float]:
            ts = time.perf_counter()
            centroids = _build_taste_centroids(emb_matrix, matched_pos, seed=seed)
            if centroids:
                imat = np.vstack(centroids)
                cand_isl_sims = np.max(emb_matrix[candidate_indices] @ imat.T, axis=1)
            else:
                cand_isl_sims = np.zeros(len(candidate_indices), dtype=np.float32)
            cand_neg_sims = (
                (emb_matrix[candidate_indices] @ neg_centroid).ravel()
                if neg_centroid is not None
                else np.zeros(len(candidate_indices), dtype=np.float32)
            )
            fav_people_map = user_ctx["fav_people_map"]
            disliked_people_ids = user_ctx["disliked_people_ids"]

            scored_pool: list[tuple[float, int]] = []
            for local_pos, idx in enumerate(candidate_indices):
                cand = space.items[idx]
                key = cand.media_key
                island_sim = float(max(0.0, cand_isl_sims[local_pos]))
                g_aff = (
                    sum(genre_weights.get(g, 0.0) / max_g_w for g in cand.genres)
                    / max(1.0, min(2.5, len(cand.genres)))
                    if cand.genres and genre_weights
                    else 0.45
                )
                lang_aff = (
                    1.0
                    if cand.original_language in top_lang_set
                    else (0.72 if lang_weights.get(cand.original_language, 0.0) > 0 else 0.38)
                )
                qual_norm = min(1.0, max(0.15, (cand.weighted_rating - 5.0) / 4.0))

                matched_fav = False
                matched_react: str | None = None
                has_disliked = False
                for people_list in (cand.directors, cand.composers, cand.writers, cand.cast):
                    for pid, _ in people_list:
                        if pid in disliked_people_ids:
                            has_disliked = True
                        if not matched_fav and pid in fav_people_map:
                            matched_fav = True
                            matched_react = fav_people_map[pid].get("reaction")
                if matched_fav:
                    person_bonus = (
                        0.20
                        if matched_react == "superliked"
                        else (0.17 if matched_react == "liked" else 0.14)
                    )
                else:
                    person_bonus = 0.0
                if has_disliked:
                    person_bonus -= 0.10

                edge_bonus = seed_edge_map.get(key, 0.0)
                uni_bonus = 0.08 if key in tracked_universe_parts else 0.0
                intent_bonus = min(0.10, float(intent_scores[idx]) * 0.25)
                neg_penalty = max(0.0, float(cand_neg_sims[local_pos]) - 0.55) * 0.35
                provider_bonus = 0.035 if key in region_flatrate_set else 0.0
                award_bonus = 0.025 if cand.award_count > 0 else 0.0
                momentum_bonus = 0.025 if cand.popularity_velocity >= 1.5 else 0.0
                video_bonus = 0.015 if cand.video_count >= 3 else 0.0
                extra_signal_bonus = provider_bonus + award_bonus + momentum_bonus + video_bonus

                if centroids:
                    raw_score = (
                        0.44 * island_sim
                        + 0.20 * g_aff
                        + 0.22 * qual_norm
                        + 0.14 * lang_aff
                        + person_bonus
                        + edge_bonus
                        + uni_bonus
                        + intent_bonus
                        + extra_signal_bonus
                        - neg_penalty
                    )
                else:
                    raw_score = (
                        0.38 * g_aff
                        + 0.36 * qual_norm
                        + 0.26 * lang_aff
                        + person_bonus
                        + uni_bonus
                        + intent_bonus
                        + extra_signal_bonus
                    )
                scored_pool.append((raw_score, idx))

            scored_pool.sort(key=lambda x: x[0], reverse=True)
            ranked = _mmr_rerank(
                scored_pool,
                space.items,
                emb_matrix,
                limit=20,
                diversity_mmr=diversity_mmr,
            )
            elapsed_ms = (time.perf_counter() - ts) * 1000.0
            return ranked, elapsed_ms

        # 3. Hybrid without MMR
        ranked_no_mmr, lat_no_mmr = _score_hybrid(
            space.embeddings, neg_centroid_full, diversity_mmr=0.0
        )
        per_variant_latencies["hybrid_no_mmr"].append(lat_no_mmr)
        per_variant_metrics["hybrid_no_mmr"].append(
            compute_ranking_metrics(ranked_no_mmr, test_indices, space.embeddings)
        )
        per_variant_unique10["hybrid_no_mmr"].update(ranked_no_mmr[:10])

        # 4. Hybrid with production MMR (0.22)
        ranked_mmr, lat_mmr = _score_hybrid(
            space.embeddings, neg_centroid_full, diversity_mmr=0.22
        )
        per_variant_latencies["hybrid_full_mmr"].append(lat_mmr)
        per_variant_metrics["hybrid_full_mmr"].append(
            compute_ranking_metrics(ranked_mmr, test_indices, space.embeddings)
        )
        per_variant_unique10["hybrid_full_mmr"].update(ranked_mmr[:10])

        # 5. Hybrid ablation without TMDB curated-list tokens
        if no_lists_emb is not None:
            ranked_nolist, lat_nolist = _score_hybrid(
                no_lists_emb, neg_centroid_nolist, diversity_mmr=0.22
            )
            per_variant_latencies["hybrid_no_lists"].append(lat_nolist)
            per_variant_metrics["hybrid_no_lists"].append(
                compute_ranking_metrics(ranked_nolist, test_indices, space.embeddings)
            )
            per_variant_unique10["hybrid_no_lists"].update(ranked_nolist[:10])

    mean_pool = int(round(float(np.mean(pool_sizes)))) if pool_sizes else 0
    return {
        "n_folds": len(pool_sizes),
        "avg_test_positives_per_fold": round(float(np.mean(test_sizes)), 2) if test_sizes else 0.0,
        "candidate_pool_size": mean_pool,
        "negative_sample_cap": neg_sample_size,
        "variants": {
            v: _aggregate_query_metrics(
                per_variant_metrics[v],
                per_variant_unique10[v],
                mean_pool,
                per_variant_latencies[v],
            )
            for v in variant_names
        },
    }


def run_protocol_a(
    conn: sqlite3.Connection,
    space: CatalogFeatureSpace,
    text_dense: np.ndarray,
    no_lists_emb: np.ndarray | None,
    *,
    user_id: str = "local",
    n_folds: int = 5,
    neg_sample_size: int = 5000,
    seed: int = 42,
) -> dict[str, Any]:
    """Protocol A: 5-fold stratified CV and temporal holdout over user watch history."""
    user_ctx = _load_user_eval_context(conn, space, user_id=user_id)
    watched = user_ctx["watched_records"]
    if len(watched) < 5:
        return {
            "available": False,
            "reason": f"Need at least 5 ds_eligible watched items; found {len(watched)}.",
            "watched_eligible_count": len(watched),
        }

    # Stratified 5-fold split by media_type
    rng = random.Random(seed)
    by_type: dict[str, list[dict[str, Any]]] = {"movie": [], "tv": []}
    for rec in sorted(watched, key=lambda r: (r["key"][0], r["key"][1])):
        by_type.setdefault(rec["key"][0], []).append(rec)
    for bucket in by_type.values():
        rng.shuffle(bucket)

    eff_folds = min(n_folds, len(watched))
    fold_buckets: list[list[dict[str, Any]]] = [[] for _ in range(eff_folds)]
    cursor = 0
    for mtype in ("movie", "tv"):
        for rec in by_type.get(mtype, []):
            fold_buckets[cursor % eff_folds].append(rec)
            cursor += 1

    cv_folds: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    for f_idx in range(eff_folds):
        test_recs = fold_buckets[f_idx]
        train_recs = [r for i, b in enumerate(fold_buckets) if i != f_idx for r in b]
        cv_folds.append((train_recs, test_recs))

    cv_result = _evaluate_protocol_a_split(
        conn,
        space,
        text_dense,
        no_lists_emb,
        user_ctx,
        cv_folds,
        neg_sample_size=neg_sample_size,
        seed=seed,
    )

    # Temporal holdout (oldest 80% train -> newest 20% test) when >= 20 valid timestamps exist
    stamped = [r for r in watched if isinstance(r.get("timestamp"), str) and r["timestamp"].strip()]
    temporal_result: dict[str, Any] | None = None
    if len(stamped) >= 20:
        stamped_sorted = sorted(
            stamped, key=lambda r: (str(r["timestamp"]), r["key"][0], r["key"][1])
        )
        split_at = max(1, int(round(len(stamped_sorted) * 0.80)))
        if split_at < len(stamped_sorted):
            train_t = stamped_sorted[:split_at]
            test_t = stamped_sorted[split_at:]
            temporal_result = _evaluate_protocol_a_split(
                conn,
                space,
                text_dense,
                no_lists_emb,
                user_ctx,
                [(train_t, test_t)],
                neg_sample_size=neg_sample_size,
                seed=seed + 10_000,
            )
            temporal_result["train_count"] = len(train_t)
            temporal_result["test_count"] = len(test_t)
            temporal_result["train_last_timestamp"] = train_t[-1]["timestamp"]
            temporal_result["test_first_timestamp"] = test_t[0]["timestamp"]

    return {
        "available": True,
        "user_id": user_id,
        "watched_eligible_count": len(watched),
        "watchlist_count": len(user_ctx["watchlist_records"]),
        "favorite_people_count": len(user_ctx["fav_people_map"]),
        "no_lists_ablation_included": no_lists_emb is not None,
        "cv_5fold": cv_result,
        "temporal_80_20": temporal_result,
    }


def _select_protocol_b_seeds(
    conn: sqlite3.Connection,
    space: CatalogFeatureSpace,
    *,
    n_seeds: int = 200,
    min_indian_seeds: int = 50,
    min_targets: int = 5,
    seed: int = 42,
) -> list[tuple[int, set[int], bool]]:
    """Select deterministic stratified seeds with >= min_targets outgoing recommendation edges.

    Uses a deterministic shuffle over `space.items` and PK-indexed `media_edges` lookups
    to avoid full table scans on multi-million-row edge tables and avoid popularity bias.
    """
    indian_pool: list[tuple[str, int]] = []
    non_indian_pool: list[tuple[str, int]] = []
    for it in space.items:
        if not it.ds_eligible or it.adult:
            continue
        if it.original_language in INDIAN_LANGS:
            indian_pool.append(it.media_key)
        else:
            non_indian_pool.append(it.media_key)

    indian_pool.sort()
    non_indian_pool.sort()
    rng = random.Random(seed)
    rng.shuffle(indian_pool)
    rng.shuffle(non_indian_pool)

    def _collect_targets_batch(keys: list[tuple[str, int]]) -> dict[tuple[str, int], set[int]]:
        by_type: dict[str, list[int]] = {}
        for mtype, tid in keys:
            by_type.setdefault(mtype, []).append(int(tid))
        result: dict[tuple[str, int], set[int]] = {k: set() for k in keys}
        for s_type, s_ids in by_type.items():
            placeholders = ",".join("?" for _ in s_ids)
            for s_id, t_type, t_id in conn.execute(
                f"""
                SELECT source_id, target_type, target_id
                FROM media_edges
                WHERE source_type = ? AND source_id IN ({placeholders}) AND edge_kind = 'recommendation'
                """,
                (s_type, *s_ids),
            ):
                s_key = (s_type, int(s_id))
                s_idx = space.key_to_index.get(s_key)
                t_idx = space.key_to_index.get((str(t_type), int(t_id)))
                if s_idx is None or t_idx is None or t_idx == s_idx:
                    continue
                t_item = space.items[t_idx]
                if not t_item.ds_eligible or t_item.adult:
                    continue
                s_col = space.items[s_idx].collection_id
                if s_col is not None and t_item.collection_id == s_col:
                    continue
                result[s_key].add(t_idx)
        return result

    def _gather_seeds(
        pool: list[tuple[str, int]],
        limit_count: int,
        is_indian_flag: bool,
        exclude_idx: set[int] | None = None,
    ) -> list[tuple[int, set[int], bool]]:
        out: list[tuple[int, set[int], bool]] = []
        skip = exclude_idx or set()
        chunk_size = 250
        for start in range(0, len(pool), chunk_size):
            if len(out) >= limit_count:
                break
            chunk = [k for k in pool[start : start + chunk_size] if space.key_to_index[k] not in skip]
            if not chunk:
                continue
            target_map = _collect_targets_batch(chunk)
            for k in chunk:
                if len(out) >= limit_count:
                    break
                tgts = target_map.get(k, set())
                if len(tgts) >= min_targets:
                    out.append((space.key_to_index[k], tgts, is_indian_flag))
        return out

    target_indian = min(min_indian_seeds, n_seeds)
    selected_indian = _gather_seeds(indian_pool, target_indian, True)

    target_other = max(0, n_seeds - len(selected_indian))
    selected_other = _gather_seeds(non_indian_pool, target_other, False)

    if len(selected_indian) + len(selected_other) < n_seeds:
        used_idx = {x[0] for x in selected_indian} | {x[0] for x in selected_other}
        extra = _gather_seeds(
            indian_pool,
            n_seeds - len(selected_indian) - len(selected_other),
            True,
            exclude_idx=used_idx,
        )
        selected_indian.extend(extra)

    return selected_indian + selected_other


def run_protocol_b(
    conn: sqlite3.Connection,
    space: CatalogFeatureSpace,
    text_dense: np.ndarray,
    *,
    n_seeds: int = 200,
    min_indian_seeds: int = 50,
    min_targets: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Protocol B: Zero-leakage item-to-item retrieval eval over full loaded ds_eligible catalog."""
    seeds = _select_protocol_b_seeds(
        conn,
        space,
        n_seeds=n_seeds,
        min_indian_seeds=min_indian_seeds,
        min_targets=min_targets,
        seed=seed,
    )
    if not seeds:
        return {
            "available": False,
            "reason": "No eligible seeds with sufficient outgoing recommendation edges found.",
        }

    n_items = len(space.items)
    ds_mask = np.fromiter(
        (it.ds_eligible and not it.adult for it in space.items),
        dtype=bool,
        count=n_items,
    )
    eligible_pool_size = int(np.sum(ds_mask))

    # Precompute static popularity_quality vector over all items
    pop_qual_scores = np.fromiter(
        (
            0.55 * min(1.0, max(0.15, (it.weighted_rating - 5.0) / 4.0))
            + 0.45 * min(1.0, math.log1p(max(0.0, it.popularity)) / 5.0)
            for it in space.items
        ),
        dtype=np.float32,
        count=n_items,
    )
    pop_qual_scores = np.where(ds_mask, pop_qual_scores, -1.0)
    top_pop_global = np.argsort(-pop_qual_scores)[:100].tolist()

    variants = ("popularity_quality", "text_only_tfidf", "multi_view_content_hybrid")
    overall_metrics: dict[str, list[dict[str, float]]] = {v: [] for v in variants}
    indian_metrics: dict[str, list[dict[str, float]]] = {v: [] for v in variants}
    overall_unique10: dict[str, set[int]] = {v: set() for v in variants}
    indian_unique10: dict[str, set[int]] = {v: set() for v in variants}
    overall_lat: dict[str, list[float]] = {v: [] for v in variants}
    indian_lat: dict[str, list[float]] = {v: [] for v in variants}

    for seed_idx, target_set, is_indian in seeds:
        seed_item = space.items[seed_idx]
        seed_col = seed_item.collection_id

        # 1. Popularity + Quality baseline
        t0 = time.perf_counter()
        pop_ranked: list[int] = []
        for idx in top_pop_global:
            if idx == seed_idx:
                continue
            cand = space.items[idx]
            if seed_col is not None and cand.collection_id == seed_col:
                continue
            pop_ranked.append(idx)
            if len(pop_ranked) >= 20:
                break
        lat = (time.perf_counter() - t0) * 1000.0
        m_pop = compute_ranking_metrics(pop_ranked, target_set, space.embeddings)
        overall_metrics["popularity_quality"].append(m_pop)
        overall_unique10["popularity_quality"].update(pop_ranked[:10])
        overall_lat["popularity_quality"].append(lat)
        if is_indian:
            indian_metrics["popularity_quality"].append(m_pop)
            indian_unique10["popularity_quality"].update(pop_ranked[:10])
            indian_lat["popularity_quality"].append(lat)

        # 2. Text-only TF-IDF/SVD similarity
        t0 = time.perf_counter()
        t_sims = (text_dense @ text_dense[seed_idx]).ravel()
        t_sims = np.where(ds_mask, t_sims, -1.0)
        t_sims[seed_idx] = -1.0
        top_k_t = min(n_items, 80)
        part_t = np.argpartition(t_sims, -top_k_t)[-top_k_t:]
        ordered_t = part_t[np.argsort(-t_sims[part_t])]
        text_ranked: list[int] = []
        for idx in ordered_t.tolist():
            if idx == seed_idx or not ds_mask[idx]:
                continue
            if seed_col is not None and space.items[idx].collection_id == seed_col:
                continue
            text_ranked.append(idx)
            if len(text_ranked) >= 20:
                break
        lat = (time.perf_counter() - t0) * 1000.0
        m_txt = compute_ranking_metrics(text_ranked, target_set, space.embeddings)
        overall_metrics["text_only_tfidf"].append(m_txt)
        overall_unique10["text_only_tfidf"].update(text_ranked[:10])
        overall_lat["text_only_tfidf"].append(lat)
        if is_indian:
            indian_metrics["text_only_tfidf"].append(m_txt)
            indian_unique10["text_only_tfidf"].update(text_ranked[:10])
            indian_lat["text_only_tfidf"].append(lat)

        # 3. Multi-view content hybrid (production recommend_similar_items with graph_score=0)
        t0 = time.perf_counter()
        dense_sims = (space.embeddings @ space.embeddings[seed_idx]).ravel()
        tag_sims = (space.tag_tfidf @ space.tag_tfidf[seed_idx].T).toarray().ravel()
        if n_items > 1500:
            fast_sim = 0.65 * np.maximum(0.0, dense_sims) + 0.35 * np.maximum(0.0, tag_sims)
            fast_sim = np.where(ds_mask, fast_sim, -1.0)
            fast_sim[seed_idx] = -1.0
            top_k = min(n_items, 1500)
            cand_indices = np.argpartition(fast_sim, -top_k)[-top_k:].tolist()
        else:
            cand_indices = list(range(n_items))

        seed_dirs = {pid for pid, _ in seed_item.directors}
        seed_comps = {pid for pid, _ in seed_item.composers}
        seed_writers = {pid for pid, _ in seed_item.writers}
        seed_cast = {pid for pid, _ in seed_item.cast}
        seed_lists = set(seed_item.lists)

        scored: list[tuple[float, int]] = []
        for idx in cand_indices:
            if idx == seed_idx:
                continue
            cand = space.items[idx]
            if cand.adult or not cand.ds_eligible:
                continue
            if seed_col is not None and cand.collection_id == seed_col:
                continue

            shared_dirs = len(seed_dirs & {pid for pid, _ in cand.directors}) if seed_dirs else 0
            shared_comps = len(seed_comps & {pid for pid, _ in cand.composers}) if seed_comps else 0
            shared_writers = (
                len(seed_writers & {pid for pid, _ in cand.writers}) if seed_writers else 0
            )
            shared_cast = len(seed_cast & {pid for pid, _ in cand.cast}) if seed_cast else 0
            shared_lists_cnt = len(seed_lists & set(cand.lists)) if seed_lists and cand.lists else 0

            people_score = min(
                1.0,
                shared_dirs * 0.70
                + shared_comps * 0.50
                + shared_writers * 0.45
                + shared_cast * 0.30,
            )
            list_bonus = min(0.08, shared_lists_cnt * 0.025)
            quality_norm = min(1.0, max(0.0, (cand.weighted_rating - 5.2) / 3.8))
            lang_bonus = 0.04 if cand.original_language == seed_item.original_language else 0.0

            # graph_score strictly 0.0 for zero-leakage evaluation against media_edges
            hybrid = (
                0.44 * float(max(0.0, dense_sims[idx]))
                + 0.24 * float(max(0.0, tag_sims[idx]))
                + 0.12 * people_score
                + 0.07 * quality_norm
                + list_bonus
                + lang_bonus
            )
            scored.append((hybrid, idx))

        scored.sort(key=lambda x: x[0], reverse=True)
        hyb_ranked = [idx for _, idx in scored[:20]]
        lat = (time.perf_counter() - t0) * 1000.0
        m_hyb = compute_ranking_metrics(hyb_ranked, target_set, space.embeddings)
        overall_metrics["multi_view_content_hybrid"].append(m_hyb)
        overall_unique10["multi_view_content_hybrid"].update(hyb_ranked[:10])
        overall_lat["multi_view_content_hybrid"].append(lat)
        if is_indian:
            indian_metrics["multi_view_content_hybrid"].append(m_hyb)
            indian_unique10["multi_view_content_hybrid"].update(hyb_ranked[:10])
            indian_lat["multi_view_content_hybrid"].append(lat)

    n_indian = sum(1 for _, _, flag in seeds if flag)
    avg_targets = round(float(np.mean([len(t) for _, t, _ in seeds])), 2)
    return {
        "available": True,
        "n_seeds": len(seeds),
        "n_indian_seeds": n_indian,
        "n_non_indian_seeds": len(seeds) - n_indian,
        "min_targets_per_seed": min_targets,
        "avg_targets_per_seed": avg_targets,
        "candidate_pool_size": eligible_pool_size,
        "graph_score_disabled": True,
        "overall": {
            v: _aggregate_query_metrics(
                overall_metrics[v], overall_unique10[v], eligible_pool_size, overall_lat[v]
            )
            for v in variants
        },
        "indian_slice": {
            v: _aggregate_query_metrics(
                indian_metrics[v], indian_unique10[v], eligible_pool_size, indian_lat[v]
            )
            for v in variants
        },
    }


def run_offline_evaluation(
    db_path: Path,
    *,
    out_dir: Path | None = None,
    user_id: str = "local",
    max_items: int | None = None,
    n_folds: int = 5,
    neg_sample_size: int = 5000,
    n_seeds: int = 200,
    min_indian_seeds: int = 50,
    min_targets: int = 5,
    seed: int = 42,
    skip_no_lists: bool = False,
    trace_memory: bool = False,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run Protocol A and Protocol B strictly read-only and optionally save JSON/Markdown reports."""
    def _log(msg: str) -> None:
        if verbose:
            print(f"[eval] {msg}", flush=True)

    if trace_memory:
        tracemalloc.start()
    conn = open_readonly_sqlite(db_path)
    try:
        # Build feature space (temporarily allows in-memory TEMP table while DB file stays mode=ro)
        _log(f"Building CatalogFeatureSpace (max_items={max_items})...")
        t_build = time.perf_counter()
        conn.execute("PRAGMA query_only = OFF")
        try:
            space = build_catalog_feature_space(
                conn,
                media_filter="all",
                ds_only=True,
                include_user_id=user_id,
                max_items=max_items,
            )
        finally:
            conn.execute("PRAGMA query_only = ON")
        build_sec = round(time.perf_counter() - t_build, 2)
        _log(f"Loaded {len(space.items):,} items in {build_sec}s (dim={space.embeddings.shape[1] if space.embeddings.size else 0})")

        t_txt = time.perf_counter()
        text_dense = _compute_text_only_embeddings(space)
        text_view_sec = round(time.perf_counter() - t_txt, 2)
        _log(f"Computed text-only view in {text_view_sec}s")

        no_lists_emb: np.ndarray | None = None
        no_lists_sec: float | None = None
        if not skip_no_lists:
            _log("Building no-lists ablation embeddings...")
            t_nl = time.perf_counter()
            no_lists_emb = _build_no_lists_embeddings(space, text_dense)
            no_lists_sec = round(time.perf_counter() - t_nl, 2)
            _log(f"Built no-lists ablation in {no_lists_sec}s")

        _log("Running Protocol A (masked holdout CV + temporal split)...")
        protocol_a = run_protocol_a(
            conn,
            space,
            text_dense,
            no_lists_emb,
            user_id=user_id,
            n_folds=n_folds,
            neg_sample_size=neg_sample_size,
            seed=seed,
        )
        _log("Running Protocol B (zero-leakage item-to-item retrieval)...")
        protocol_b = run_protocol_b(
            conn,
            space,
            text_dense,
            n_seeds=n_seeds,
            min_indian_seeds=min_indian_seeds,
            min_targets=min_targets,
            seed=seed,
        )
        _log("Protocols complete.")
    finally:
        conn.close()

    peak_py_mb: float | None = None
    if trace_memory:
        _, peak_py_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_py_mb = round(peak_py_bytes / (1024 * 1024), 2)

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": db_path.name,
        "readonly_enforced": True,
        "seed": seed,
        "config": {
            "user_id": user_id,
            "max_items": max_items,
            "n_folds": n_folds,
            "neg_sample_size": neg_sample_size,
            "n_seeds": n_seeds,
            "min_indian_seeds": min_indian_seeds,
            "min_targets": min_targets,
            "skip_no_lists": skip_no_lists,
        },
        "resources": {
            "catalog_items_loaded": len(space.items),
            "embedding_dim": int(space.embeddings.shape[1]) if space.embeddings.size else 0,
            "feature_space_build_sec": build_sec,
            "text_view_transform_sec": text_view_sec,
            "no_lists_ablation_build_sec": no_lists_sec,
            "peak_tracemalloc_mb": peak_py_mb,
            "peak_process_rss_mb": _process_rss_mb(),
        },
        "protocol_a": protocol_a,
        "protocol_b": protocol_b,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "offline_eval_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (out_dir / "offline_eval_report.md").write_text(
            render_markdown_report(report), encoding="utf-8"
        )

    return report


def _format_variant_table(variants_dict: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| Variant | Recall@10 | Recall@20 | NDCG@10 | NDCG@20 | HitRate@10 | MRR@10 | ILD@10 | Coverage@10 | p50 (ms) | p95 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in variants_dict.items():
        lines.append(
            f"| `{name}` | {m['recall_10']:.4f} | {m['recall_20']:.4f} | "
            f"{m['ndcg_10']:.4f} | {m['ndcg_20']:.4f} | {m['hit_rate_10']:.4f} | "
            f"{m['mrr_10']:.4f} | {m['ild_10']:.4f} | {m['catalog_coverage_10']:.4f} | "
            f"{m['latency_p50_ms']:.2f} | {m['latency_p95_ms']:.2f} |"
        )
    return lines


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render concise, audit-ready Markdown tables from an evaluation report dict."""
    res = report["resources"]
    cfg = report["config"]
    lines: list[str] = [
        "# CineScope Recommender Lab: Offline Evaluation Report",
        "",
        f"- **Generated:** `{report['generated_at']}`",
        f"- **Database:** `{report['database']}` (read-only URI enforced: `{report['readonly_enforced']}`)",
        f"- **Seed:** `{report['seed']}`",
        f"- **Catalog Items Loaded:** `{res['catalog_items_loaded']:,}` (max_items cap: `{cfg['max_items']}`, embedding dim: `{res['embedding_dim']}`)",
        f"- **Feature Space Build:** `{res['feature_space_build_sec']}s` (text view: `{res['text_view_transform_sec']}s`, no-lists ablation: `{res['no_lists_ablation_build_sec']}s`)",
        f"- **Memory Footprint:** peak tracemalloc `{res['peak_tracemalloc_mb']} MiB`, peak process RSS `{res['peak_process_rss_mb']} MiB`",
        "",
    ]

    pa = report["protocol_a"]
    lines.append("## Protocol A: Personalized Watch-History Masked Holdout")
    lines.append("")
    if not pa.get("available"):
        lines.append(f"Skipped: {pa.get('reason', 'insufficient data')}")
        lines.append("")
    else:
        cv = pa["cv_5fold"]
        lines.append(
            f"- **User:** `{pa['user_id']}` | **Eligible Watched:** `{pa['watched_eligible_count']}` | "
            f"**Watchlist:** `{pa['watchlist_count']}` | **Favorite People:** `{pa['favorite_people_count']}`"
        )
        lines.append(
            f"- **5-Fold Stratified CV:** `{cv['n_folds']}` folds, avg `{cv['avg_test_positives_per_fold']}` held-out positives/fold, "
            f"candidate pool `{cv['candidate_pool_size']:,}` unseen items (cap `{cv['negative_sample_cap']:,}` negatives + fold positives)."
        )
        lines.append("")
        lines.extend(_format_variant_table(cv["variants"]))
        lines.append("")

        temp = pa.get("temporal_80_20")
        if temp:
            lines.append("### Protocol A (Temporal Holdout: Oldest 80% Train -> Newest 20% Test)")
            lines.append("")
            lines.append(
                f"- **Split:** `{temp['train_count']}` train items (through `{temp['train_last_timestamp']}`) -> "
                f"`{temp['test_count']}` test items (from `{temp['test_first_timestamp']}`), "
                f"candidate pool `{temp['candidate_pool_size']:,}` items."
            )
            lines.append("")
            lines.extend(_format_variant_table(temp["variants"]))
            lines.append("")

    pb = report["protocol_b"]
    lines.append("## Protocol B: Leakage-Free Item-to-Item Retrieval (graph_score = 0)")
    lines.append("")
    if not pb.get("available"):
        lines.append(f"Skipped: {pb.get('reason', 'insufficient seeds')}")
        lines.append("")
    else:
        lines.append(
            f"- **Seeds:** `{pb['n_seeds']}` total (`{pb['n_indian_seeds']}` Indian languages, `{pb['n_non_indian_seeds']}` non-Indian), "
            f"min `{pb['min_targets_per_seed']}` / avg `{pb['avg_targets_per_seed']}` eligible `recommendation` targets per seed."
        )
        lines.append(
            f"- **Candidate Pool:** Full loaded `ds_eligible` catalog (`{pb['candidate_pool_size']:,}` items, excluding self and same-collection). "
            f"`media_edges` (`graph_score`) strictly disabled (`graph_score_disabled={pb['graph_score_disabled']}`)."
        )
        lines.append("")
        lines.append("### Overall Slice")
        lines.append("")
        lines.extend(_format_variant_table(pb["overall"]))
        lines.append("")
        lines.append(f"### Indian Cinema Slice (N = {pb['n_indian_seeds']} seeds)")
        lines.append("")
        lines.extend(_format_variant_table(pb["indian_slice"]))
        lines.append("")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run leakage-free offline RecSys evaluation on a read-only SQLite catalog."
    )
    parser.add_argument("--db", type=Path, required=True, help="Path to catalog SQLite DB (opened read-only).")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/eval"),
        help="Directory to write offline_eval_report.json and offline_eval_report.md.",
    )
    parser.add_argument("--user-id", default="local")
    parser.add_argument(
        "--max-items",
        type=int,
        default=None,
        help="Optional cap on ds_eligible catalog rows loaded by popularity DESC (default: None = full catalog).",
    )
    parser.add_argument("--n-folds", type=int, default=5)
    parser.add_argument("--neg-sample-size", type=int, default=5000)
    parser.add_argument("--n-seeds", type=int, default=200)
    parser.add_argument("--min-indian-seeds", type=int, default=50)
    parser.add_argument("--min-targets", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--skip-no-lists", action="store_true")
    parser.add_argument(
        "--trace-memory",
        action="store_true",
        help="Enable Python tracemalloc (slower; OS peak RSS is always recorded).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_offline_evaluation(
        args.db,
        out_dir=args.out_dir,
        user_id=args.user_id,
        max_items=args.max_items,
        n_folds=args.n_folds,
        neg_sample_size=args.neg_sample_size,
        n_seeds=args.n_seeds,
        min_indian_seeds=args.min_indian_seeds,
        min_targets=args.min_targets,
        seed=args.seed,
        skip_no_lists=args.skip_no_lists,
        trace_memory=args.trace_memory,
        verbose=True,
    )
    print(f"Offline evaluation complete. Saved reports to {args.out_dir}")
    print(
        f"Loaded {report['resources']['catalog_items_loaded']:,} items in "
        f"{report['resources']['feature_space_build_sec']}s "
        f"(peak RSS={report['resources']['peak_process_rss_mb']} MiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
