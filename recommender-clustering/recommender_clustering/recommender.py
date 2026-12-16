"""Multi-scenario cinema & TV recommendation engine tailored for CineScope.

Implements three integrated recommendation scenarios:
1. Hybrid Item-to-Item Similarity (`recommend_similar_items`):
   - Dense multi-view cosine + Thematic Keyword/Genre IDF overlap + Shared Director/Creator/Cast
     + TMDB `recommendations`/`similar` graph edges + Franchise/Collection toggle.
2. Multi-Centroid Personal Taste Engine (`recommend_for_user` & `build_user_taste_profile`):
   - Learns $K$ distinct **User Taste Islands** from CineScope backups (`watched`, `watchlist`,
     `tvProgress` completion vs abandonment, `favoritePeople`, `savedUniverses`, `searchHistory`)
     and dashboard `interaction_events` (`liked`, `disliked`, `dismissed`).
   - Supports `discover` (new gems via MMR diversity across Taste Islands),
     `watchlist` (CineMatch Watchlist picker), and `lanes` (CineScope `AiRecommendationLaneDto`
     personalized swimlane sections with `matchPercent`, `matchBadge`, and `matchReason`).
3. Semantic Vibe & Cluster Discovery (`recommend_by_vibe_or_cluster`):
   - Natural-language thematic search + micro-cluster exploration.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import normalize

from .catalog_store import summarize_signal_stream
from .cinescope_import import is_explicit_adult_payload
from .clustering import (
    INDIAN_LANGS,
    LANG_NAMES,
    CatalogFeatureSpace,
    CatalogItemFeatures,
    get_cached_feature_space,
)

GENRE_ID_LABELS = {
    28: "Action",
    12: "Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Family",
    14: "Fantasy",
    36: "History",
    27: "Horror",
    10402: "Music",
    9648: "Mystery",
    10749: "Romance",
    878: "Sci-Fi",
    53: "Thriller",
    10752: "War",
    37: "Western",
    10759: "Action & Adventure",
    10765: "Sci-Fi & Fantasy",
    10768: "War & Politics",
}


def _serialize_catalog_card(
    item: CatalogItemFeatures,
    *,
    match_percent: int,
    match_badge: str,
    match_reason: str,
    raw_score: float,
    island_label: str | None = None,
    providers: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "mediaType": item.media_type,
        "tmdbId": item.tmdb_id,
        "title": item.title,
        "year": item.year,
        "releaseDate": item.release_date,
        "runtimeMinutes": item.runtime_minutes,
        "originalLanguage": item.original_language,
        "genres": item.genres[:4],
        "keywords": item.keywords[:5],
        "directors": [name for _, name in item.directors[:2]],
        "composers": [name for _, name in item.composers[:2]],
        "writers": [name for _, name in item.writers[:2]],
        "weightedRating": round(item.weighted_rating, 2),
        "voteAverage": round(item.vote_average, 1),
        "voteCount": item.vote_count,
        "popularity": round(item.popularity, 1),
        "posterPath": item.poster_path,
        "collectionName": item.collection_name,
        "matchPercent": int(max(55, min(99, match_percent))),
        "matchBadge": match_badge,
        "matchReason": match_reason,
        "score": round(float(raw_score), 4),
        "tasteIsland": island_label,
        "watchProviders": providers or [],
        "imdbRating": round(item.imdb_rating, 1) if item.imdb_rating is not None else None,
        "imdbVotes": item.imdb_votes,
        "awardCount": item.award_count,
        "popularityVelocity": round(item.popularity_velocity, 2),
        "videoCount": item.video_count,
    }


def _load_region_available_keys(
    connection: sqlite3.Connection,
    keys: list[tuple[str, int]],
    region: str | None,
    *,
    flatrate_only: bool = False,
) -> set[tuple[str, int]]:
    """Fast PK-indexed check for which candidate keys are available in `region`."""
    if not keys or not region:
        return set()
    by_type: dict[str, list[int]] = {}
    for mtype, tid in keys:
        by_type.setdefault(mtype, []).append(int(tid))
    upper_region = region.upper()
    mon_clause = (
        "AND monetization_type IN ('flatrate', 'free')"
        if flatrate_only
        else ""
    )
    available: set[tuple[str, int]] = set()
    for mtype, tids in by_type.items():
        unique_ids = list(dict.fromkeys(tids))
        for start in range(0, len(unique_ids), 800):
            chunk = unique_ids[start : start + 800]
            placeholders = ",".join("?" for _ in chunk)
            for (tid,) in connection.execute(
                f"""
                SELECT DISTINCT tmdb_id
                FROM media_watch_providers
                WHERE media_type = ?
                  AND tmdb_id IN ({placeholders})
                  AND region = ?
                  {mon_clause}
                """,
                (mtype, *chunk, upper_region),
            ):
                available.add((mtype, int(tid)))
    return available


def _load_region_providers(
    connection: sqlite3.Connection,
    keys: list[tuple[str, int]],
    region: str,
) -> dict[tuple[str, int], list[str]]:
    """Point-lookup streaming providers for only the rendered candidate keys using the PK index."""
    if not keys or not region:
        return {}
    by_type: dict[str, list[int]] = {}
    for mtype, tid in keys:
        by_type.setdefault(mtype, []).append(int(tid))

    result: dict[tuple[str, int], list[str]] = {}
    upper_region = region.upper()
    for mtype, tids in by_type.items():
        unique_ids = list(dict.fromkeys(tids))
        placeholders = ",".join("?" for _ in unique_ids)
        for tid, pname in connection.execute(
            f"""
            SELECT tmdb_id, provider_name
            FROM media_watch_providers
            WHERE media_type = ?
              AND tmdb_id IN ({placeholders})
              AND region = ?
              AND monetization_type IN ('flatrate', 'free')
            ORDER BY COALESCE(display_priority, 999) ASC
            """,
            (mtype, *unique_ids, upper_region),
        ):
            k = (mtype, int(tid))
            bucket = result.setdefault(k, [])
            if pname not in bucket and len(bucket) < 3:
                bucket.append(pname)
    return result


def recommend_similar_items(
    connection: sqlite3.Connection,
    *,
    media_type: str,
    tmdb_id: int,
    limit: int = 12,
    media_filter: str = "all",
    include_same_collection: bool = False,
    allow_adult: bool = False,
    region: str | None = None,
    availability: str = "any",
    space: CatalogFeatureSpace | None = None,
    use_graph_edges: bool = True,
) -> dict[str, Any]:
    """Scenario 1: Hybrid Item-to-Item similarity with multi-view features & explainability."""
    fspace = space or get_cached_feature_space(
        connection,
        media_filter="all",
        ds_only=True,
        include_keys=((media_type, int(tmdb_id)),),
    )
    seed_idx = fspace.key_to_index.get((media_type, int(tmdb_id)))
    if seed_idx is None:
        raise ValueError(f"{media_type.upper()} #{tmdb_id} is not in the enriched local catalog.")

    seed = fspace.items[seed_idx]
    seed_vec = fspace.embeddings[seed_idx]
    dense_sims = (fspace.embeddings @ seed_vec).ravel()
    tag_sims = (fspace.tag_tfidf @ fspace.tag_tfidf[seed_idx].T).toarray().ravel()

    # Load direct TMDB recommendation/similar edges from seed
    edge_bonuses: dict[tuple[str, int], float] = {}
    if use_graph_edges:
        for edge_kind, t_type, t_id, rank_order in connection.execute(
            """
            SELECT edge_kind, target_type, target_id, rank_order
            FROM media_edges
            WHERE source_type = ? AND source_id = ?
            """,
            (media_type, int(tmdb_id)),
        ):
            decay = max(0.35, 1.0 - (int(rank_order) * 0.03))
            weight = (1.0 if edge_kind == "recommendation" else 0.65) * decay
            key = (t_type, int(t_id))
            edge_bonuses[key] = max(edge_bonuses.get(key, 0.0), weight)

    seed_dirs = {pid for pid, _ in seed.directors}
    seed_dir_names = {pid: name for pid, name in seed.directors}
    seed_comps = {pid for pid, _ in seed.composers}
    seed_comp_names = {pid: name for pid, name in seed.composers}
    seed_writers = {pid for pid, _ in seed.writers}
    seed_writer_names = {pid: name for pid, name in seed.writers}
    seed_cast = {pid for pid, _ in seed.cast}
    seed_cast_names = {pid: name for pid, name in seed.cast}
    seed_kws = set(seed.keywords)
    seed_genres = set(seed.genres)
    seed_lists = set(seed.lists)

    # Shortlist top candidates with NumPy before detailed Python explanation scoring
    if len(fspace.items) > 1500:
        fast_sim = 0.65 * np.maximum(0.0, dense_sims) + 0.35 * np.maximum(0.0, tag_sims)
        if media_filter in {"movie", "tv"}:
            type_mask = np.fromiter(
                (it.media_type == media_filter for it in fspace.items),
                dtype=bool,
                count=len(fspace.items),
            )
            fast_sim = np.where(type_mask, fast_sim, -1.0)
        fast_sim[seed_idx] = -1.0
        top_k = min(len(fspace.items), 2500 if availability != "any" else 1500)
        top_part = np.argpartition(fast_sim, -top_k)[-top_k:]
        extra = {
            fspace.key_to_index[k]
            for k in edge_bonuses
            if k in fspace.key_to_index
        }
        candidate_indices = list(set(top_part.tolist()) | extra)
    else:
        candidate_indices = list(range(len(fspace.items)))

    avail_set: set[tuple[str, int]] | None = None
    if region and availability in {"region_any", "region_flatrate"}:
        avail_set = _load_region_available_keys(
            connection,
            [fspace.items[i].media_key for i in candidate_indices],
            region,
            flatrate_only=(availability == "region_flatrate"),
        )

    candidates: list[tuple[float, int, str]] = []
    for idx in candidate_indices:
        if idx == seed_idx:
            continue
        cand = fspace.items[idx]
        if media_filter in {"movie", "tv"} and cand.media_type != media_filter:
            continue
        if cand.adult:
            continue
        if not cand.ds_eligible:
            continue
        if avail_set is not None and cand.media_key not in avail_set:
            continue
        if (
            not include_same_collection
            and seed.collection_id is not None
            and cand.collection_id == seed.collection_id
        ):
            continue

        cand_dirs = {pid for pid, _ in cand.directors}
        cand_comps = {pid for pid, _ in cand.composers}
        cand_writers = {pid for pid, _ in cand.writers}
        cand_cast = {pid for pid, _ in cand.cast}
        shared_dirs = seed_dirs & cand_dirs
        shared_comps = seed_comps & cand_comps
        shared_writers = seed_writers & cand_writers
        shared_cast = seed_cast & cand_cast
        shared_kws = [kw for kw in cand.keywords if kw in seed_kws]
        shared_genres = [g for g in cand.genres if g in seed_genres and g != "Drama"]
        shared_lists_cnt = len(seed_lists & set(cand.lists)) if seed_lists and cand.lists else 0

        people_score = min(
            1.0,
            len(shared_dirs) * 0.70
            + len(shared_comps) * 0.50
            + len(shared_writers) * 0.45
            + len(shared_cast) * 0.30,
        )
        graph_score = edge_bonuses.get(cand.media_key, 0.0) if use_graph_edges else 0.0
        list_bonus = min(0.08, shared_lists_cnt * 0.025)
        quality_norm = min(1.0, max(0.0, (cand.weighted_rating - 5.2) / 3.8))
        lang_bonus = 0.04 if cand.original_language == seed.original_language else 0.0
        col_bonus = (
            0.12
            if include_same_collection
            and seed.collection_id is not None
            and cand.collection_id == seed.collection_id
            else 0.0
        )

        hybrid = (
            0.44 * float(max(0.0, dense_sims[idx]))
            + 0.24 * float(max(0.0, tag_sims[idx]))
            + 0.12 * people_score
            + 0.11 * graph_score
            + 0.07 * quality_norm
            + list_bonus
            + lang_bonus
            + col_bonus
        )

        reasons: list[str] = []
        if shared_dirs:
            dname = seed_dir_names[next(iter(shared_dirs))]
            reasons.append(f"Shares creator/director {dname}")
        elif shared_comps:
            cname = seed_comp_names[next(iter(shared_comps))]
            reasons.append(f"Music by {cname}")
        elif shared_writers:
            wname = seed_writer_names[next(iter(shared_writers))]
            reasons.append(f"Written by {wname}")
        elif shared_cast:
            cname = seed_cast_names[next(iter(shared_cast))]
            reasons.append(f"Co-stars {cname}")

        if shared_dirs and shared_comps:
            extra_comps = shared_comps - shared_dirs
            if extra_comps:
                reasons.append(f"music by {seed_comp_names[next(iter(extra_comps))]}")
        if len(reasons) < 2:
            if shared_lists_cnt >= 2:
                reasons.append(f"co-listed in {shared_lists_cnt} curated lists")
            elif shared_kws:
                reasons.append(f"themes: {', '.join(shared_kws[:3])}")
            elif shared_genres:
                reasons.append(f"{' × '.join(shared_genres[:2])} DNA")

        if graph_score >= 0.6 and not reasons:
            reasons.append(f"Direct audience neighbor of {seed.title}")

        reason_str = (
            " · ".join(reasons[:2])
            if reasons
            else f"Matches the tone & pacing of {seed.title}"
        )
        candidates.append((hybrid, idx, reason_str[0].upper() + reason_str[1:]))

    candidates.sort(key=lambda x: x[0], reverse=True)
    top_slice = candidates[: max(1, int(limit))]
    peak = top_slice[0][0] if top_slice else 1.0
    provider_map = (
        _load_region_providers(
            connection, [fspace.items[idx].media_key for _, idx, _ in top_slice], region
        )
        if region
        else {}
    )

    cards = []
    for raw_score, idx, reason in top_slice:
        rel = raw_score / max(0.45, peak)
        pct = int(round(58 + min(40.0, rel * 39.0)))
        it = fspace.items[idx]
        cards.append(
            _serialize_catalog_card(
                it,
                match_percent=pct,
                match_badge=f"{pct}% Similarity",
                match_reason=reason,
                raw_score=raw_score,
                providers=provider_map.get(it.media_key),
            )
        )

    return {
        "seed": {
            "mediaType": seed.media_type,
            "tmdbId": seed.tmdb_id,
            "title": seed.title,
            "year": seed.year,
            "genres": seed.genres,
            "keywords": seed.keywords[:8],
            "directors": [name for _, name in seed.directors],
            "composers": [name for _, name in seed.composers],
            "writers": [name for _, name in seed.writers],
        },
        "results": cards,
    }


def build_user_taste_profile(
    connection: sqlite3.Connection,
    *,
    user_id: str = "local",
    space: CatalogFeatureSpace | None = None,
) -> dict[str, Any]:
    """Construct a complete User Taste DNA profile + Multi-Centroid Taste Islands."""
    prof_row = connection.execute(
        """
        SELECT display_name, region, allow_adult, preferred_languages_json,
               favorite_genres_json, favorite_vibes_json, app_version, exported_at, imported_at
        FROM user_profiles
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()

    display_name = prof_row[0] if prof_row else "Local Researcher"
    region = prof_row[1] if prof_row else "US"
    allow_adult = False
    pref_langs: list[str] = json.loads(prof_row[3]) if prof_row and prof_row[3] else []

    # Load TV progress engagement multipliers
    tv_progress_rows = connection.execute(
        """
        SELECT tmdb_id, series_title, watched_episodes_count, total_released_episodes,
               total_episodes, completion_ratio, engagement_state, last_watched_at
        FROM user_tv_progress
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchall()
    tv_mult_by_id: dict[int, float] = {}
    stalled_keys: set[tuple[str, int]] = set()
    tv_progress_summary: list[dict[str, Any]] = []
    for tid, stitle, weps, rel_eps, tot_eps, ratio, estate, lwat in tv_progress_rows:
        tid_int = int(tid)
        if estate == "completed":
            tv_mult_by_id[tid_int] = 1.45
        elif estate == "bingeing":
            tv_mult_by_id[tid_int] = 1.25
        elif estate in {"stalled", "dropped"}:
            stalled_keys.add(("tv", tid_int))
            tv_mult_by_id[tid_int] = 0.25
        tv_progress_summary.append(
            {
                "tmdbId": tid_int,
                "seriesTitle": stitle,
                "watchedEpisodesCount": weps,
                "totalEpisodes": rel_eps or tot_eps,
                "completionRatio": ratio,
                "engagementState": estate,
                "lastWatchedAt": lwat,
            }
        )

    # Load user_media_library
    lib_rows = connection.execute(
        """
        SELECT media_type, tmdb_id, list_state, added_at, watched_at, user_rating,
               reaction, is_adult, stub_title, stub_year, stub_genres_json,
               stub_language, stub_vote_average, provenance_json
        FROM user_media_library
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchall()

    # Load live dashboard interaction_events to layer on top of imported library
    ev_rows = connection.execute(
        """
        SELECT media_type, tmdb_id, signal_type, rating, occurred_at
        FROM interaction_events
        WHERE user_id = ?
        ORDER BY occurred_at ASC, rowid ASC
        """,
        (user_id,),
    ).fetchall()
    ev_by_key: dict[tuple[str, int], list[str]] = {}
    rating_by_key: dict[tuple[str, int], float] = {}
    for mtype, tid, sig, rating, _ in ev_rows:
        k = (mtype, int(tid))
        ev_by_key.setdefault(k, []).append(sig)
        if rating is not None:
            rating_by_key[k] = float(rating)

    watched_keys: set[tuple[str, int]] = set()
    watchlist_keys: set[tuple[str, int]] = set()
    liked_keys: set[tuple[str, int]] = set()
    negative_keys: set[tuple[str, int]] = set(stalled_keys)

    positive_weights: dict[tuple[str, int], float] = {}
    seed_titles: dict[tuple[str, int], str] = {}
    genre_weights: Counter[str] = Counter()
    pair_weights: Counter[str] = Counter()
    lang_weights: Counter[str] = Counter()
    provenance_counts: Counter[str] = Counter()
    conversion_velocities_days: list[float] = []

    for plang in pref_langs:
        lang_weights[plang] += 3.0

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
        syear,
        sgenres_json,
        slang,
        svote,
        prov_json,
    ) in lib_rows:
        key = (mtype, int(tid))
        if bool(is_adult) or is_explicit_adult_payload(stitle, None, media_type=mtype):
            continue

        seed_titles[key] = stitle
        if added_at and watched_at and lstate == "watched":
            try:
                dt_add = datetime.fromisoformat(added_at)
                dt_wat = datetime.fromisoformat(watched_at)
                diff_days = (dt_wat - dt_add).total_seconds() / 86400.0
                if diff_days >= 0.01:
                    conversion_velocities_days.append(diff_days)
            except ValueError:
                pass

        if prov_json:
            try:
                pobj = json.loads(prov_json)
                if "matchPercent" in pobj:
                    provenance_counts["Recommender Match"] += 1
                elif "smart_category" in pobj:
                    provenance_counts["AI Smart Search"] += 1
                elif "credit_id" in pobj or "character" in pobj:
                    provenance_counts["Actor Filmography"] += 1
                elif "importance" in pobj:
                    provenance_counts["Universe Tracker"] += 1
                else:
                    provenance_counts["Direct Library"] += 1
            except json.JSONDecodeError:
                pass

        if lstate == "dropped" or key in stalled_keys:
            negative_keys.add(key)
            continue

        w = 2.2 if lstate == "watched" else 1.15
        if mtype == "tv" and int(tid) in tv_mult_by_id:
            w *= tv_mult_by_id[int(tid)]
        eff_rating = urating if urating is not None else rating_by_key.get(key)
        if eff_rating is not None:
            if eff_rating <= 4.5:
                negative_keys.add(key)
                continue
            w *= 0.6 + (float(eff_rating) / 10.0) * 0.9
        elif svote and float(svote) >= 8.0:
            w *= 1.15

        if reaction in {"superliked", "loved"}:
            w *= 1.55
            liked_keys.add(key)
        elif reaction == "liked":
            w *= 1.3
            liked_keys.add(key)
        elif reaction == "disliked":
            negative_keys.add(key)
            continue

        if lstate == "watched":
            watched_keys.add(key)
        elif lstate == "watchlist":
            watchlist_keys.add(key)

        positive_weights[key] = round(w, 3)

        if slang:
            lang_weights[slang.lower()] += w
        try:
            gids = json.loads(sgenres_json) if sgenres_json else []
        except json.JSONDecodeError:
            gids = []
        glabels = sorted({GENRE_ID_LABELS[g] for g in gids if g in GENRE_ID_LABELS})
        for gl in glabels:
            genre_weights[gl] += w
        non_gen = [gl for gl in glabels if gl != "Drama"]
        psrc = non_gen if len(non_gen) >= 2 else glabels
        for i in range(len(psrc)):
            for j in range(i + 1, len(psrc)):
                pair_weights[f"{psrc[i]} × {psrc[j]}"] += w

    # Layer explicit dashboard interaction events
    for key, sigs in ev_by_key.items():
        summary = summarize_signal_stream(sigs)
        if summary["disliked"] or summary["dismissed"]:
            negative_keys.add(key)
            positive_weights.pop(key, None)
            watched_keys.discard(key)
            watchlist_keys.discard(key)
            continue
        if summary["liked"]:
            liked_keys.add(key)
            watched_keys.add(key)
            positive_weights[key] = max(positive_weights.get(key, 0.0), 2.85)
        elif summary["watched"]:
            watched_keys.add(key)
            positive_weights[key] = max(positive_weights.get(key, 0.0), 2.2)
        elif summary["watchlist"] and key not in watched_keys:
            watchlist_keys.add(key)
            positive_weights[key] = max(positive_weights.get(key, 0.0), 1.15)

    # Favorite people
    fav_people_rows = connection.execute(
        """
        SELECT person_id, name, department, profile_path, is_adult, known_for_titles, reaction
        FROM user_favorite_people
        WHERE user_id = ?
        ORDER BY added_at DESC
        """,
        (user_id,),
    ).fetchall()
    favorite_people = [
        {
            "personId": int(r[0]),
            "name": r[1],
            "department": r[2],
            "profilePath": r[3],
            "knownFor": r[5],
            "reaction": r[6],
        }
        for r in fav_people_rows
        if not bool(r[4])
        and not is_explicit_adult_payload(r[1], None, media_type="person")
        and r[6] != "disliked"
    ]
    disliked_people_ids = {int(r[0]) for r in fav_people_rows if r[6] == "disliked"}

    # Saved universes & franchises
    uni_rows = connection.execute(
        """
        SELECT entry_id, entry_kind, collection_id, name, is_adult, total_parts, parts_json
        FROM user_saved_universes
        WHERE user_id = ?
        ORDER BY total_parts DESC
        """,
        (user_id,),
    ).fetchall()
    saved_universes = []
    tracked_universe_parts: dict[tuple[str, int], str] = {}
    for eid, ekind, cid, uname, is_adult, tparts, pjson in uni_rows:
        if bool(is_adult) or is_explicit_adult_payload(
            uname, None, is_collection_or_universe=True
        ):
            continue
        try:
            parts = json.loads(pjson) if pjson else []
        except json.JSONDecodeError:
            parts = []
        watched_in_uni = 0
        for p in parts:
            pkey = (p.get("mediaType", "movie"), int(p.get("id", 0)))
            if pkey[1] > 0:
                tracked_universe_parts[pkey] = uname
                if pkey in watched_keys:
                    watched_in_uni += 1
        saved_universes.append(
            {
                "entryId": eid,
                "kind": ekind,
                "collectionId": cid,
                "name": uname,
                "totalParts": tparts,
                "watchedParts": watched_in_uni,
            }
        )

    # Search history
    search_queries = [
        {"query": r[0], "occurredAt": r[1]}
        for r in connection.execute(
            """
            SELECT query, occurred_at
            FROM user_search_history
            WHERE user_id = ?
            ORDER BY timestamp_ms DESC
            LIMIT 15
            """,
            (user_id,),
        ).fetchall()
    ]

    fspace = space or get_cached_feature_space(
        connection, media_filter="all", ds_only=True, include_user_id=user_id
    )

    # Enrich genre/language weights from catalog records for local-only interactions
    for key, w in positive_weights.items():
        idx = fspace.key_to_index.get(key)
        if idx is not None and key not in seed_titles:
            it = fspace.items[idx]
            seed_titles[key] = it.title
            lang_weights[it.original_language] += w
            for g in it.genres:
                genre_weights[g] += w

    # Build Multi-Centroid User Taste Islands over enriched positive items
    matched_pos: list[tuple[int, float, tuple[str, int]]] = []
    for key, w in positive_weights.items():
        idx = fspace.key_to_index.get(key)
        if idx is not None:
            island_w = w * (1.35 if key in watched_keys else 0.72)
            matched_pos.append((idx, island_w, key))

    taste_islands: list[dict[str, Any]] = []
    island_centroids: list[np.ndarray] = []

    if len(matched_pos) >= 4:
        k_islands = min(5, max(2, round(math.sqrt(len(matched_pos) / 2.2))))
        k_islands = min(k_islands, len(matched_pos))
        pos_indices = [m[0] for m in matched_pos]
        pos_weights = np.array([m[1] for m in matched_pos], dtype=np.float32)
        pos_vecs = fspace.embeddings[pos_indices]

        km = KMeans(n_clusters=k_islands, n_init=10, random_state=42)
        assignments = km.fit_predict(pos_vecs, sample_weight=pos_weights)

        used_names: set[str] = set()
        for cid in range(k_islands):
            mask = np.where(assignments == cid)[0].tolist()
            if not mask:
                continue
            sub_weights = pos_weights[mask]
            sub_vecs = pos_vecs[mask]
            centroid = normalize(
                np.average(sub_vecs, axis=0, weights=sub_weights).reshape(1, -1),
                norm="l2",
            )[0].astype(np.float32)

            sub_items = sorted(
                [
                    (
                        matched_pos[m][1]
                        * max(0.25, float(fspace.embeddings[matched_pos[m][0]] @ centroid)),
                        fspace.items[matched_pos[m][0]],
                    )
                    for m in mask
                ],
                key=lambda x: x[0],
                reverse=True,
            )
            g_cnt: Counter[str] = Counter()
            kw_cnt: Counter[str] = Counter()
            lg_cnt: Counter[str] = Counter()
            for w_item, it in sub_items:
                lg_cnt[it.original_language] += w_item
                for g in it.genres:
                    if g != "Drama":
                        g_cnt[g] += w_item
                for kw in it.keywords[:8]:
                    kw_cnt[kw] += w_item

            top_g = [g for g, _ in g_cnt.most_common(2)] or ["Drama"]
            top_kw = [kw for kw, _ in kw_cnt.most_common(3)]
            dom_lg, dom_lg_w = lg_cnt.most_common(1)[0]
            tot_lg_w = sum(lg_cnt.values()) or 1.0
            lg_prefix = ""
            if dom_lg != "en" and (dom_lg_w / tot_lg_w) >= 0.42:
                lg_prefix = f"{LANG_NAMES.get(dom_lg, dom_lg.upper())} "
            elif sum(v for k, v in lg_cnt.items() if k in INDIAN_LANGS) / tot_lg_w >= 0.48:
                lg_prefix = "Indian "

            island_name = f"{lg_prefix}{' × '.join(top_g)}"
            if island_name in used_names and top_kw:
                island_name = f"{island_name} · {top_kw[0].title()}"
            used_names.add(island_name)

            seed_examples = [it.title for _, it in sub_items[:3]]
            taste_islands.append(
                {
                    "islandId": len(island_centroids),
                    "label": island_name,
                    "weight": round(float(np.sum(sub_weights)), 2),
                    "itemCount": len(mask),
                    "topGenres": top_g,
                    "topKeywords": top_kw,
                    "dominantLanguage": dom_lg,
                    "seedTitles": seed_examples,
                }
            )
            island_centroids.append(centroid)

        order = sorted(
            range(len(taste_islands)),
            key=lambda i: taste_islands[i]["weight"],
            reverse=True,
        )
        taste_islands = [
            {**taste_islands[idx], "islandId": new_i} for new_i, idx in enumerate(order)
        ]
        island_centroids = [island_centroids[idx] for idx in order]
    elif len(matched_pos) >= 1:
        pos_indices = [m[0] for m in matched_pos]
        pos_weights = np.array([m[1] for m in matched_pos], dtype=np.float32)
        centroid = normalize(
            np.average(fspace.embeddings[pos_indices], axis=0, weights=pos_weights).reshape(1, -1),
            norm="l2",
        )[0].astype(np.float32)
        top_g = [g for g, _ in genre_weights.most_common(2) if g != "Drama"] or ["Cinema"]
        taste_islands.append(
            {
                "islandId": 0,
                "label": " × ".join(top_g),
                "weight": round(float(np.sum(pos_weights)), 2),
                "itemCount": len(matched_pos),
                "topGenres": top_g,
                "topKeywords": [],
                "dominantLanguage": lang_weights.most_common(1)[0][0] if lang_weights else "en",
                "seedTitles": [fspace.items[i].title for i in pos_indices[:3]],
            }
        )
        island_centroids.append(centroid)

    # Negative repulsion centroid
    neg_indices = [fspace.key_to_index[k] for k in negative_keys if k in fspace.key_to_index]
    neg_centroid = (
        normalize(fspace.embeddings[neg_indices].mean(axis=0, keepdims=True), norm="l2")[0].astype(
            np.float32
        )
        if neg_indices
        else None
    )

    hydration_row = connection.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN mc.tmdb_id IS NOT NULL THEN 1 ELSE 0 END) AS enriched
        FROM user_media_library uml
        LEFT JOIN media_catalog mc
          ON mc.media_type = uml.media_type AND mc.tmdb_id = uml.tmdb_id
        WHERE uml.user_id = ?
        """,
        (user_id,),
    ).fetchone()
    lib_total = hydration_row[0] or 0
    lib_enriched = hydration_row[1] or 0

    median_conversion_days = (
        round(float(np.median(conversion_velocities_days)), 1)
        if conversion_velocities_days
        else None
    )

    return {
        "userId": user_id,
        "displayName": display_name,
        "region": region,
        "allowAdultContent": allow_adult,
        "hasImportedBackup": prof_row is not None,
        "appVersion": prof_row[6] if prof_row else None,
        "exportedAt": prof_row[7] if prof_row else None,
        "importedAt": prof_row[8] if prof_row else None,
        "counts": {
            "watched": len(watched_keys),
            "watchlist": len(watchlist_keys),
            "liked": len(liked_keys),
            "negative": len(negative_keys),
            "favoritePeople": len(favorite_people),
            "savedUniverses": len(saved_universes),
            "searchQueries": len(search_queries),
            "libraryTotal": lib_total,
            "libraryEnriched": lib_enriched,
            "libraryMissingHydration": max(0, lib_total - lib_enriched),
        },
        "topGenres": [
            {"genre": g, "score": round(sc, 1)} for g, sc in genre_weights.most_common(8)
        ],
        "topGenrePairs": [
            {"pair": p, "score": round(sc, 1)} for p, sc in pair_weights.most_common(6)
        ],
        "topLanguages": [
            {
                "code": code,
                "name": LANG_NAMES.get(code, code.upper()),
                "score": round(sc, 1),
            }
            for code, sc in lang_weights.most_common(6)
        ],
        "conversionVelocityMedianDays": median_conversion_days,
        "discoveryProvenance": dict(provenance_counts),
        "tasteIslands": taste_islands,
        "favoritePeople": favorite_people,
        "savedUniverses": saved_universes,
        "tvProgress": tv_progress_summary,
        "searchHistory": search_queries,
        "_internal": {
            "space": fspace,
            "island_centroids": island_centroids,
            "neg_centroid": neg_centroid,
            "watched_keys": watched_keys,
            "watchlist_keys": watchlist_keys,
            "negative_keys": negative_keys,
            "positive_weights": positive_weights,
            "genre_weights": genre_weights,
            "lang_weights": lang_weights,
            "tracked_universe_parts": tracked_universe_parts,
            "disliked_people_ids": disliked_people_ids,
        },
    }


def recommend_for_user(
    connection: sqlite3.Connection,
    *,
    user_id: str = "local",
    mode: str = "discover",
    media_filter: str = "all",
    limit: int = 18,
    diversity_mmr: float = 0.22,
    availability: str = "any",
    region_override: str | None = None,
) -> dict[str, Any]:
    """Scenario 2: Personalized recommendations powered by Multi-Centroid User Taste Islands."""
    if mode not in {"discover", "watchlist", "lanes"}:
        raise ValueError("mode must be 'discover', 'watchlist', or 'lanes'")
    if availability not in {"any", "region_any", "region_flatrate"}:
        raise ValueError("availability must be 'any', 'region_any', or 'region_flatrate'")

    profile = build_user_taste_profile(connection, user_id=user_id)
    internal = profile.pop("_internal")
    fspace: CatalogFeatureSpace = internal["space"]
    island_centroids: list[np.ndarray] = internal["island_centroids"]
    neg_centroid: np.ndarray | None = internal["neg_centroid"]
    watched_keys: set[tuple[str, int]] = internal["watched_keys"]
    watchlist_keys: set[tuple[str, int]] = internal["watchlist_keys"]
    negative_keys: set[tuple[str, int]] = internal["negative_keys"]
    genre_weights: Counter[str] = internal["genre_weights"]
    lang_weights: Counter[str] = internal["lang_weights"]
    tracked_universe_parts: dict[tuple[str, int], str] = internal["tracked_universe_parts"]

    region = (region_override or profile["region"] or "US").upper()
    taste_islands = profile["tasteIslands"]

    fav_people_map = {p["personId"]: p for p in profile["favoritePeople"]}
    disliked_people_ids: set[int] = internal.get("disliked_people_ids", set())
    max_g_w = max(genre_weights.values(), default=1.0)
    top_lang_set = {entry["code"] for entry in profile["topLanguages"][:4]} or {"en"}

    # Optional search intent query boost from recent CineScope searchHistory
    intent_scores = np.zeros(len(fspace.items), dtype=np.float32)
    if profile["searchHistory"] and fspace.text_vectorizer is not None:
        combined_q = " ".join(q["query"] for q in profile["searchHistory"][:5])
        q_scores = fspace.encode_free_text_query(combined_q)
        if q_scores is not None:
            intent_scores = q_scores

    island_mat = (
        np.vstack(island_centroids)
        if island_centroids
        else np.zeros((0, fspace.embeddings.shape[1]), dtype=np.float32)
    )
    island_sims = (
        fspace.embeddings @ island_mat.T
        if island_mat.shape[0] > 0
        else np.zeros((len(fspace.items), 0), dtype=np.float32)
    )
    neg_sims = (
        (fspace.embeddings @ neg_centroid).ravel()
        if neg_centroid is not None
        else np.zeros(len(fspace.items), dtype=np.float32)
    )

    # Batch direct graph edges from the user's top watched/liked items (1-2 SQL queries)
    top_pos_keys = [
        k
        for k, _ in sorted(
            internal["positive_weights"].items(), key=lambda x: x[1], reverse=True
        )
        if k in watched_keys
    ][:35]
    seed_edge_map: dict[tuple[str, int], tuple[float, str]] = {}
    if top_pos_keys:
        by_source_type: dict[str, list[int]] = {}
        for s_type, s_id in top_pos_keys:
            by_source_type.setdefault(s_type, []).append(int(s_id))
        for s_type, s_ids in by_source_type.items():
            placeholders = ",".join("?" for _ in s_ids)
            for s_id, edge_kind, t_type, t_id, r_ord in connection.execute(
                f"""
                SELECT source_id, edge_kind, target_type, target_id, rank_order
                FROM media_edges
                WHERE source_type = ? AND source_id IN ({placeholders}) AND rank_order < 12
                """,
                (s_type, *s_ids),
            ):
                s_idx = fspace.key_to_index.get((s_type, int(s_id)))
                s_title = fspace.items[s_idx].title if s_idx is not None else f"#{s_id}"
                eb = (0.12 if edge_kind == "recommendation" else 0.07) * max(
                    0.4, 1.0 - int(r_ord) * 0.05
                )
                tkey = (t_type, int(t_id))
                if eb > seed_edge_map.get(tkey, (0.0, ""))[0]:
                    seed_edge_map[tkey] = (eb, s_title)

    # Pre-filter candidate indices with NumPy instead of scoring all 25k+ rows in Python
    if mode == "watchlist":
        candidate_indices = [
            fspace.key_to_index[k] for k in watchlist_keys if k in fspace.key_to_index
        ]
    elif island_sims.shape[1] > 0 and len(fspace.items) > 2000:
        max_isl = np.max(island_sims, axis=1)
        qual_vec = np.fromiter(
            (min(1.0, max(0.15, (it.weighted_rating - 5.0) / 4.0)) for it in fspace.items),
            dtype=np.float32,
            count=len(fspace.items),
        )
        fast_rank = 0.65 * np.maximum(0.0, max_isl) + 0.35 * qual_vec
        if media_filter in {"movie", "tv"}:
            type_mask = np.fromiter(
                (it.media_type == media_filter for it in fspace.items),
                dtype=bool,
                count=len(fspace.items),
            )
            fast_rank = np.where(type_mask, fast_rank, -1.0)
        top_k = min(len(fspace.items), 3500 if availability != "any" else 2000)
        top_part = np.argpartition(fast_rank, -top_k)[-top_k:]
        extra = {
            fspace.key_to_index[k]
            for k in (*seed_edge_map.keys(), *tracked_universe_parts.keys())
            if k in fspace.key_to_index
        }
        candidate_indices = list(set(top_part.tolist()) | extra)
    else:
        candidate_indices = list(range(len(fspace.items)))

    cand_keys = [fspace.items[i].media_key for i in candidate_indices]
    region_flatrate_set = _load_region_available_keys(
        connection, cand_keys, region, flatrate_only=True
    )
    region_any_set = (
        _load_region_available_keys(connection, cand_keys, region, flatrate_only=False)
        if availability == "region_any"
        else region_flatrate_set
    )

    scored_pool: list[dict[str, Any]] = []
    for idx in candidate_indices:
        cand = fspace.items[idx]
        key = cand.media_key
        if media_filter in {"movie", "tv"} and cand.media_type != media_filter:
            continue
        if cand.adult:
            continue
        if key in negative_keys:
            continue
        if availability == "region_flatrate" and key not in region_flatrate_set:
            continue
        if availability == "region_any" and key not in region_any_set:
            continue

        if mode == "watchlist":
            if key not in watchlist_keys:
                continue
        else:
            if key in watched_keys or key in watchlist_keys:
                continue
            if not cand.ds_eligible:
                continue

        best_island_idx = -1
        island_sim = 0.0
        if island_sims.shape[1] > 0:
            best_island_idx = int(np.argmax(island_sims[idx]))
            island_sim = float(max(0.0, island_sims[idx, best_island_idx]))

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

        # Check Favorite Artist / Director / Composer / Writer match & disliked artist penalty
        matched_fav_person: str | None = None
        matched_person_role: str | None = None
        matched_person_reaction: str | None = None
        has_disliked_person = False
        credit_groups = (
            ("director", cand.directors),
            ("composer", cand.composers),
            ("writer", cand.writers),
            ("cast", cand.cast),
        )
        for role, people_list in credit_groups:
            for pid, _ in people_list:
                if pid in disliked_people_ids:
                    has_disliked_person = True
                if matched_fav_person is None and pid in fav_people_map:
                    matched_fav_person = fav_people_map[pid]["name"]
                    matched_person_role = role
                    matched_person_reaction = fav_people_map[pid].get("reaction")
        if matched_fav_person:
            person_bonus = (
                0.20
                if matched_person_reaction == "superliked"
                else (0.17 if matched_person_reaction == "liked" else 0.14)
            )
        else:
            person_bonus = 0.0
        if has_disliked_person:
            person_bonus -= 0.10

        edge_bonus, edge_seed_title = seed_edge_map.get(key, (0.0, ""))
        uni_name = tracked_universe_parts.get(key)
        uni_bonus = 0.08 if uni_name else 0.0
        intent_bonus = min(0.10, float(intent_scores[idx]) * 0.25)
        neg_penalty = max(0.0, float(neg_sims[idx]) - 0.55) * 0.35
        # Soft boosts from enriched signals (region streaming, awards, momentum, production trailers)
        provider_bonus = 0.035 if key in region_flatrate_set else 0.0
        award_bonus = 0.025 if cand.award_count > 0 else 0.0
        momentum_bonus = 0.025 if cand.popularity_velocity >= 1.5 else 0.0
        video_bonus = 0.015 if cand.video_count >= 3 else 0.0
        extra_signal_bonus = provider_bonus + award_bonus + momentum_bonus + video_bonus

        if island_sims.shape[1] > 0:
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

        island_info = (
            taste_islands[best_island_idx]
            if 0 <= best_island_idx < len(taste_islands)
            else None
        )
        island_label = island_info["label"] if island_info else None
        isl_top_genres = set(island_info.get("topGenres") or []) if island_info else set()
        isl_dom_lang = island_info.get("dominantLanguage", "en") if island_info else "en"
        isl_lang_name = LANG_NAMES.get(isl_dom_lang, isl_dom_lang.upper())
        fits_isl_lang = (
            cand.original_language == isl_dom_lang
            if (island_label and isl_dom_lang != "en" and island_label.startswith(f"{isl_lang_name} "))
            else (
                cand.original_language in INDIAN_LANGS
                if (island_label and island_label.startswith("Indian "))
                else True
            )
        )
        fits_isl_genre = bool(set(cand.genres) & isl_top_genres)

        if matched_fav_person:
            if matched_person_role == "composer":
                reason = f"Music by favorite composer {matched_fav_person}"
            elif matched_person_role == "writer":
                reason = f"Written by favorite writer {matched_fav_person}"
            else:
                reason = f"Features favorite artist {matched_fav_person}"
            if island_label and island_sim >= 0.44 and fits_isl_lang and fits_isl_genre:
                reason += f" · fits {island_label}"
            elif cand.genres:
                reason += f" · {' & '.join(cand.genres[:2])}"
        elif edge_bonus >= 0.08 and edge_seed_title:
            reason = f"Recommended from {edge_seed_title}"
            if cand.keywords:
                reason += f" · {', '.join(cand.keywords[:2])}"
        elif uni_name:
            reason = f"Part of your saved {uni_name}"
        elif island_info and island_info["seedTitles"] and fits_isl_lang:
            seed_ex = " & ".join(island_info["seedTitles"][:2])
            reason = f"Matches your {island_label} island ({seed_ex})"
        elif cand.genres:
            reason = f"High-rated {' & '.join(cand.genres[:2])} pick"
        else:
            reason = "Strong Bayesian rating in catalog"

        scored_pool.append(
            {
                "idx": idx,
                "score": raw_score,
                "island_idx": best_island_idx,
                "island_label": island_label,
                "matched_person": matched_fav_person,
                "matched_person_role": matched_person_role,
                "reason": reason,
            }
        )

    scored_pool.sort(key=lambda x: x["score"], reverse=True)

    results: list[dict[str, Any]] = []
    if mode != "lanes":
        # MMR Diversity Selection across top candidates so recommendations span all Taste Islands
        candidate_cap = scored_pool[: min(len(scored_pool), max(limit * 6, 80))]
        selected_entries: list[dict[str, Any]] = []
        selected_vecs: list[np.ndarray] = []
        seen_collections: Counter[int] = Counter()

        while candidate_cap and len(selected_entries) < limit:
            best_pos = 0
            best_mmr = -1e9
            for pos, entry in enumerate(candidate_cap):
                cand_item = fspace.items[entry["idx"]]
                col_pen = (
                    0.12 * seen_collections[cand_item.collection_id]
                    if cand_item.collection_id
                    else 0.0
                )
                if not selected_vecs or diversity_mmr <= 0:
                    mmr_val = entry["score"] - col_pen
                else:
                    vec = fspace.embeddings[entry["idx"]]
                    max_sim_to_sel = max(float(vec @ sv) for sv in selected_vecs)
                    mmr_val = (
                        (1.0 - diversity_mmr) * entry["score"]
                        - diversity_mmr * max(0.0, max_sim_to_sel - 0.35)
                        - col_pen
                    )
                if mmr_val > best_mmr:
                    best_mmr = mmr_val
                    best_pos = pos

            chosen = candidate_cap.pop(best_pos)
            selected_entries.append(chosen)
            selected_vecs.append(fspace.embeddings[chosen["idx"]])
            cid = fspace.items[chosen["idx"]].collection_id
            if cid:
                seen_collections[cid] += 1

        provider_map = _load_region_providers(
            connection,
            [fspace.items[e["idx"]].media_key for e in selected_entries],
            region,
        )

        peak_score = selected_entries[0]["score"] if selected_entries else 1.0
        for entry in selected_entries:
            it = fspace.items[entry["idx"]]
            rel = entry["score"] / max(0.55, peak_score)
            pct = int(round(62 + min(36.0, rel * 35.0)))
            badge = (
                f"{pct}% CineMatch"
                if mode == "watchlist"
                else f"{pct}% Taste Match"
            )
            results.append(
                _serialize_catalog_card(
                    it,
                    match_percent=pct,
                    match_badge=badge,
                    match_reason=entry["reason"],
                    raw_score=entry["score"],
                    island_label=entry["island_label"],
                    providers=provider_map.get(it.media_key),
                )
            )

    lanes: list[dict[str, Any]] = []
    if mode == "lanes" and taste_islands:
        used_across_lanes: set[int] = set()
        for island in taste_islands[:4]:
            iid = island["islandId"]
            isl_label = island["label"]
            dom_lg = island.get("dominantLanguage", "en")
            lg_name = LANG_NAMES.get(dom_lg, dom_lg.upper())
            strict_lang = (
                dom_lg
                if (dom_lg != "en" and isl_label.startswith(f"{lg_name} "))
                else None
            )
            indian_only = isl_label.startswith("Indian ")
            isl_genres = {g for g in (island.get("topGenres") or []) if g != "Cinema"}

            strict_candidates: list[tuple[float, dict[str, Any]]] = []
            for e in scored_pool:
                c_idx = e["idx"]
                if c_idx in used_across_lanes:
                    continue
                it = fspace.items[c_idx]
                if strict_lang and it.original_language != strict_lang:
                    continue
                if indian_only and it.original_language not in INDIAN_LANGS:
                    continue

                shared_g = set(it.genres) & isl_genres
                sim_to_isl = (
                    float(max(0.0, island_sims[c_idx, iid]))
                    if iid < island_sims.shape[1]
                    else 0.0
                )
                if isl_genres and not shared_g and sim_to_isl < 0.54:
                    continue

                g_fit = len(shared_g) / max(1, len(isl_genres)) if isl_genres else 0.5
                lane_score = 0.48 * sim_to_isl + 0.24 * g_fit + 0.28 * float(e["score"])
                strict_candidates.append((lane_score, e))

            strict_candidates.sort(key=lambda pair: pair[0], reverse=True)

            lane_pool: list[tuple[float, dict[str, Any]]] = []
            lane_cols: Counter[int] = Counter()
            for l_score, e in strict_candidates:
                it = fspace.items[e["idx"]]
                if it.collection_id and lane_cols[it.collection_id] >= 2:
                    continue
                lane_pool.append((l_score, e))
                if it.collection_id:
                    lane_cols[it.collection_id] += 1
                if len(lane_pool) >= 10:
                    break

            if len(lane_pool) < 3:
                fallback = [
                    (float(e["score"]), e)
                    for e in scored_pool
                    if e["island_idx"] == iid and e["idx"] not in used_across_lanes
                ][:10]
                if len(fallback) > len(lane_pool):
                    lane_pool = fallback

            if not lane_pool:
                continue

            lane_providers = _load_region_providers(
                connection,
                [fspace.items[e["idx"]].media_key for _, e in lane_pool],
                region,
            )
            lane_peak = lane_pool[0][0]
            seeds_sub = " & ".join(island["seedTitles"][:2])
            lane_cards = []
            for l_score, e in lane_pool:
                used_across_lanes.add(e["idx"])
                it = fspace.items[e["idx"]]
                pct = int(round(65 + min(33.0, (l_score / max(0.50, lane_peak)) * 32.0)))
                if e.get("matched_person"):
                    shared_g_list = [g for g in it.genres if g in isl_genres] or it.genres[:2]
                    role = e.get("matched_person_role")
                    prefix = (
                        "Music by"
                        if role == "composer"
                        else ("Written by" if role == "writer" else "Features")
                    )
                    l_reason = (
                        f"{prefix} {e['matched_person']} · {' × '.join(shared_g_list[:2])}"
                        if shared_g_list
                        else f"{prefix} {e['matched_person']}"
                    )
                elif seeds_sub:
                    l_reason = f"Matches {isl_label} ({seeds_sub})"
                else:
                    l_reason = e["reason"]

                lane_cards.append(
                    _serialize_catalog_card(
                        it,
                        match_percent=pct,
                        match_badge=f"{pct}% Taste Match",
                        match_reason=l_reason,
                        raw_score=l_score,
                        island_label=isl_label,
                        providers=lane_providers.get(it.media_key),
                    )
                )
            lanes.append(
                {
                    "id": f"taste-island-{iid}",
                    "title": isl_label.upper(),
                    "subtitle": f"Because you loved {seeds_sub}" if seeds_sub else "From your Taste DNA",
                    "tasteIsland": island,
                    "items": lane_cards,
                }
            )

    return {
        "mode": mode,
        "profile": profile,
        "results": results,
        "lanes": lanes,
    }


def recommend_by_vibe_or_cluster(
    connection: sqlite3.Connection,
    *,
    query: str = "",
    cluster_id: int | None = None,
    media_filter: str = "all",
    limit: int = 16,
    allow_adult: bool = False,
    region: str | None = None,
    availability: str = "any",
) -> dict[str, Any]:
    """Scenario 3: Natural-language concept/vibe search or thematic micro-cluster exploration."""
    fspace = get_cached_feature_space(connection, media_filter=media_filter, ds_only=True)
    if not fspace.items:
        return {"query": query, "clusterId": cluster_id, "results": []}

    cluster_members: set[tuple[str, int]] | None = None
    cluster_label_lookup: dict[tuple[str, int], str] = {}
    for mtype, tid, cid, clabel in connection.execute(
        "SELECT media_type, tmdb_id, cluster_id, cluster_label FROM media_clusters"
    ):
        cluster_label_lookup[(mtype, int(tid))] = clabel
        if cluster_id is not None and int(cid) == int(cluster_id):
            if cluster_members is None:
                cluster_members = set()
            cluster_members.add((mtype, int(tid)))

    text_scores = (
        fspace.encode_free_text_query(query)
        if query.strip()
        else np.zeros(len(fspace.items), dtype=np.float32)
    )
    if text_scores is None:
        text_scores = np.zeros(len(fspace.items), dtype=np.float32)

    q_lower = query.strip().lower()
    q_terms = [t for t in q_lower.split() if len(t) >= 3]

    # Vectorized pre-filter for full-catalog 270k+ scale speed
    if len(fspace.items) > 4000 and query.strip() and cluster_id is None:
        top_k = min(len(fspace.items), 3000)
        top_text = set(np.argpartition(text_scores, -top_k)[-top_k:].tolist())
        # Also include exact title/keyword matches even if TF-IDF missed a rare term
        for idx, it in enumerate(fspace.items):
            if q_lower in it.title.lower():
                top_text.add(idx)
        scan_indices = list(top_text)
    else:
        scan_indices = list(range(len(fspace.items)))

    avail_set: set[tuple[str, int]] | None = None
    if region and availability in {"region_any", "region_flatrate"}:
        avail_set = _load_region_available_keys(
            connection,
            [fspace.items[i].media_key for i in scan_indices],
            region,
            flatrate_only=(availability == "region_flatrate"),
        )

    candidates: list[tuple[float, int, str]] = []
    for idx in scan_indices:
        it = fspace.items[idx]
        if it.adult:
            continue
        if cluster_id is not None and (cluster_members is None or it.media_key not in cluster_members):
            continue
        if avail_set is not None and it.media_key not in avail_set:
            continue

        t_sim = float(text_scores[idx])
        kw_hits = [kw for kw in it.keywords if any(term in kw for term in q_terms)]
        genre_hits = [g for g in it.genres if g.lower() in q_lower]
        title_hit = 0.25 if q_lower and q_lower in it.title.lower() else 0.0
        qual = min(1.0, max(0.1, (it.weighted_rating - 5.0) / 4.0))

        if query.strip():
            if t_sim <= 0.01 and not kw_hits and not genre_hits and title_hit == 0.0:
                continue
            score = (
                0.55 * t_sim
                + 0.18 * min(1.0, len(kw_hits) * 0.45 + len(genre_hits) * 0.35)
                + title_hit
                + 0.22 * qual
            )
            matched_bits = kw_hits[:3] or genre_hits[:2]
            reason = (
                f"Matches vibe concepts: {', '.join(matched_bits)}"
                if matched_bits
                else f"Semantic synopsis match · WR {it.weighted_rating:.1f}"
            )
        else:
            pop_norm = min(1.0, math.log1p(max(0.0, it.popularity)) / 5.0)
            score = 0.65 * qual + 0.35 * pop_norm
            clab = cluster_label_lookup.get(it.media_key, "Thematic Cluster")
            reason = f"Exemplar in {clab}"

        candidates.append((score, idx, reason))

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[: max(1, int(limit))]
    peak = top[0][0] if top else 1.0
    provider_map = (
        _load_region_providers(
            connection, [fspace.items[idx].media_key for _, idx, _ in top], region
        )
        if region
        else {}
    )

    cards = []
    for sc, idx, reason in top:
        it = fspace.items[idx]
        pct = int(round(60 + min(38.0, (sc / max(0.35, peak)) * 37.0)))
        cards.append(
            _serialize_catalog_card(
                it,
                match_percent=pct,
                match_badge=f"{pct}% Vibe Match",
                match_reason=reason,
                raw_score=sc,
                island_label=cluster_label_lookup.get(it.media_key),
                providers=provider_map.get(it.media_key),
            )
        )

    return {
        "query": query,
        "clusterId": cluster_id,
        "results": cards,
    }