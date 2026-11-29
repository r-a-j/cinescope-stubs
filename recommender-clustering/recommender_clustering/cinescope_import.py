"""CineScope user backup parser, sanitizer, and SQLite ingestion pipeline.

Supports:
1. Modern CineScope v1/v2 backup exports (`content`, `settings`, `discoverPreferences`,
   `tvProgress`, `searchHistory`).
2. Legacy CineScope backups (`data.watchlist_contents`, `data.watched_contents`, `data.settings`).
3. Extended Data Science fields (`dismissedRecommendations`, `userRating` / `rating`,
   `reaction`, `rewatchCount`, `moodTags`, `acquisitionSource`, `dropped` TV status,
   and multi-profile `profileId` / `profileName`).

Handles all real-world CineScope export quirks verified in production backups:
- `universe_*` and `franchise_*` items disguised with `mediaType: "movie"` and synthetic hash IDs
  (e.g. `universe_mcu` -> `tmdbId: 1551266981`).
- Watchlist-to-Watched conversion velocity (`addedAt` vs `watchedAt` on watched items).
- Discovery provenance embedded inside `payload` (`matchPercent`, `matchReason`, `smart_category`,
  `character`/`credit_id`, `importance`).
- Explicit adult/erotic safety hygiene (`isAdultContentDoc` + `EXPLICIT_ADULT_COLLECTION_PATTERN`
  parity with CineScope's `content-safety.util.ts`).
- Implicit TV completion vs stalled detection from `tvProgress` (`8/8` episodes watched even when
  `content.lists` still says `["watchlist"]`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .models import InteractionEvent, MediaKey, MediaType, SignalType


MAINSTREAM_VIN_DIESEL_XXX_RE = re.compile(
    r"\bxXx(?:\s*:\s*(?:state\s+of\s+the\s+union|return\s+of\s+xander\s+cage)|\s+collection)?\b"
)
UNSAFE_EROTIC_TITLE_RE = re.compile(
    r"\b(sexy breasts?|bikini(?!\s+bottom)|erotic|uncensored|softcore|gravure|adult film|porn|"
    r"mastram|gandi baat|charmsukh|palang tod|rasbhari|virgin bhasskar|xxx)\b",
    re.IGNORECASE,
)
EXPLICIT_ADULT_COLLECTION_RE = re.compile(
    r"\b(blacked\s*raw|blacked\s*out|brazzers|bangbros|naughty\s*america|pornhub|"
    r"xvideos|passionate\s*sex|hardcore\s*porn|pornographic|adult\s*film|xxx)\b",
    re.IGNORECASE,
)
UNSAFE_EROTIC_SEED_TITLE_RE = re.compile(
    r"\b(nymphomaniac|emmanuelle|caligula|365\s*days)\b",
    re.IGNORECASE,
)
EXPLICIT_ADULT_OVERVIEW_RE = re.compile(
    r"\b(pornographic|explicit\s+sex|passionate\s+sex|hardcore\s+sex|adult\s+video)\b",
    re.IGNORECASE,
)
REGULAR_EPISODE_KEY_RE = re.compile(r"^s[1-9]\d*e[1-9]\d*$", re.IGNORECASE)


def is_explicit_adult_payload(
    title: str | None,
    payload: dict[str, Any] | None,
    *,
    is_collection_or_universe: bool = False,
    media_type: str = "movie",
) -> bool:
    """Parity with CineScope's `isAdultContentDoc` & `content-safety.util.ts`."""
    data = payload or {}
    if bool(data.get("adult")) or bool(data.get("softcore")):
        return True

    belongs = data.get("belongs_to_collection")
    if isinstance(belongs, dict) and bool(belongs.get("adult")):
        return True

    text_title = (title or data.get("title") or data.get("name") or "").strip()
    if text_title and MAINSTREAM_VIN_DIESEL_XXX_RE.search(text_title):
        return False
    overview = str(data.get("overview") or "").strip()

    if (
        UNSAFE_EROTIC_TITLE_RE.search(text_title)
        or EXPLICIT_ADULT_COLLECTION_RE.search(text_title)
        or EXPLICIT_ADULT_COLLECTION_RE.search(overview)
        or EXPLICIT_ADULT_OVERVIEW_RE.search(overview)
    ):
        return True

    if not is_collection_or_universe and UNSAFE_EROTIC_SEED_TITLE_RE.search(text_title):
        return True

    parts = data.get("parts")
    if isinstance(parts, list) and parts:
        valid_parts = [p for p in parts[:8] if isinstance(p, dict)]
        if valid_parts:
            adult_matches = sum(
                1
                for p in valid_parts
                if bool(p.get("adult"))
                or EXPLICIT_ADULT_COLLECTION_RE.search(str(p.get("title") or p.get("name") or ""))
                or UNSAFE_EROTIC_TITLE_RE.search(str(p.get("title") or p.get("name") or ""))
            )
            if adult_matches >= max(1, (len(valid_parts) + 1) // 2):
                return True

    if media_type == "person":
        for credit_field in ("top_credits", "known_for"):
            credits = data.get(credit_field)
            if isinstance(credits, list) and credits:
                dict_credits = [c for c in credits if isinstance(c, dict)]
                if dict_credits and all(bool(c.get("adult")) for c in dict_credits):
                    return True

    return False


def parse_iso_or_ms_timestamp(value: Any, fallback: datetime) -> datetime:
    """Parse ISO-8601 strings (including trailing 'Z') or Unix epoch milliseconds into UTC datetime."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        seconds = value / 1000.0 if value > 10_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return fallback
    if isinstance(value, str) and value.strip():
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            pass
    return fallback


def extract_stub_genre_ids(payload: dict[str, Any]) -> list[int]:
    genre_ids: list[int] = []
    raw_ids = payload.get("genre_ids")
    if isinstance(raw_ids, list):
        for gid in raw_ids:
            if isinstance(gid, int) and not isinstance(gid, bool) and gid > 0 and gid not in genre_ids:
                genre_ids.append(gid)
    raw_genres = payload.get("genres")
    if isinstance(raw_genres, list):
        for item in raw_genres:
            gid = item.get("id") if isinstance(item, dict) else item
            if isinstance(gid, int) and not isinstance(gid, bool) and gid > 0 and gid not in genre_ids:
                genre_ids.append(gid)
    return genre_ids


def extract_provenance(item: dict[str, Any], payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Infer how the user discovered this title in CineScope from embedded payload metadata."""
    explicit_src = item.get("acquisitionSource") or payload.get("acquisitionSource")
    ctx: dict[str, Any] = {}

    for key in (
        "matchPercent",
        "matchBadge",
        "matchReason",
        "smart_category",
        "character",
        "credit_id",
        "importance",
    ):
        if payload.get(key) is not None:
            ctx[key] = payload[key]

    mood_tags = item.get("moodTags") or payload.get("moodTags")
    if isinstance(mood_tags, list) and mood_tags:
        ctx["moodTags"] = [str(tag).strip() for tag in mood_tags if str(tag).strip()]

    if isinstance(explicit_src, str) and explicit_src.strip():
        return explicit_src.strip(), ctx
    if "matchPercent" in ctx or "matchReason" in ctx:
        return "cinescope_recommender", ctx
    if "smart_category" in ctx:
        return "cinescope_smart_search", ctx
    if "credit_id" in ctx or "character" in ctx:
        return "cinescope_person_filmography", ctx
    if "importance" in ctx:
        return "cinescope_universe_tracker", ctx
    return "cinescope_backup", ctx


def classify_backup_content_entry(item: dict[str, Any]) -> str:
    """Classify a `content[]` entry into 'movie', 'tv', 'person', 'universe', 'franchise', or 'skip'."""
    raw_id = str(item.get("id") or "").strip()
    lists = item.get("lists") if isinstance(item.get("lists"), list) else []
    list_set = {str(x).strip().lower() for x in lists}
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}

    if raw_id.startswith("universe_") or "universe" in list_set or bool(payload.get("isUniverse")):
        return "universe"
    if raw_id.startswith("franchise_") or "franchise" in list_set:
        return "franchise"

    media_type = str(item.get("mediaType") or "").strip().lower()
    if raw_id.startswith("person_") or media_type == "person" or "favorite" in list_set:
        return "person"
    if raw_id.startswith("tv_") or media_type == "tv":
        return "tv"
    if raw_id.startswith("movie_") or media_type == "movie":
        return "movie"
    return "skip"


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _resolve_tmdb_id(item: dict[str, Any], prefix: str) -> int | None:
    direct = _positive_int(item.get("tmdbId"))
    if direct is not None:
        return direct
    payload = item.get("payload")
    if isinstance(payload, dict):
        from_payload = _positive_int(payload.get("id") or payload.get("contentId"))
        if from_payload is not None:
            return from_payload
    raw_id = str(item.get("id") or "").strip()
    if raw_id.startswith(f"{prefix}_"):
        return _positive_int(raw_id[len(prefix) + 1 :])
    return None


@dataclass
class ParsedCinescopeBackup:
    user_id: str
    display_name: str
    format_kind: str
    version: int
    app_version: str | None
    exported_at: datetime
    region: str
    allow_adult: bool
    preferred_languages: list[str]
    favorite_genres: list[str]
    favorite_vibes: list[str]
    hide_watched: bool
    raw_settings: dict[str, Any]
    library_items: list[dict[str, Any]]
    events: list[InteractionEvent]
    favorite_people: list[dict[str, Any]]
    saved_universes: list[dict[str, Any]]
    tv_progress: list[dict[str, Any]]
    search_history: list[dict[str, Any]]
    summary: dict[str, Any]


def parse_cinescope_backup(
    raw_data: str | bytes | dict[str, Any],
    *,
    user_id: str | None = None,
    display_name: str | None = None,
) -> ParsedCinescopeBackup:
    """Parse and normalize a CineScope JSON backup (modern v1/v2 or legacy format)."""
    if isinstance(raw_data, (str, bytes)):
        text = raw_data.decode("utf-8-sig") if isinstance(raw_data, bytes) else raw_data.lstrip("\ufeff")
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid CineScope backup JSON: {error}") from error
    elif isinstance(raw_data, dict):
        doc = raw_data
    else:
        raise ValueError("CineScope backup input must be JSON text or a dict")

    if not isinstance(doc, dict):
        raise ValueError("CineScope backup root must be a JSON object")

    now_utc = datetime.now(timezone.utc)
    is_legacy = isinstance(doc.get("data"), dict) and not isinstance(doc.get("content"), list)
    format_kind = "legacy" if is_legacy else "modern"

    if not is_legacy and not any(
        key in doc for key in ("content", "settings", "tvProgress", "searchHistory", "dismissedRecommendations")
    ):
        raise ValueError("JSON does not contain recognized CineScope backup fields")

    exported_at = parse_iso_or_ms_timestamp(
        doc.get("exportedAt") or doc.get("createdAt"), now_utc
    )
    version = int(doc.get("version") or 1) if isinstance(doc.get("version"), int) else 1
    app_version = str(doc.get("appVersion")).strip() if doc.get("appVersion") else None

    raw_settings = (
        doc["data"].get("settings")
        if is_legacy and isinstance(doc.get("data"), dict)
        else doc.get("settings")
    )
    if not isinstance(raw_settings, dict):
        raw_settings = {}

    resolved_user_id = (
        (user_id or str(doc.get("profileId") or raw_settings.get("profileId") or "local"))
        .strip()[:64]
        or "local"
    )
    resolved_display_name = (
        (
            display_name
            or str(doc.get("profileName") or raw_settings.get("profileName") or "").strip()
            or ("CineScope User" if resolved_user_id == "local" else resolved_user_id)
        )[:100]
    )

    backup_allow_adult = bool(raw_settings.get("allowAdultContent", False))
    allow_adult = False
    raw_settings = {
        **raw_settings,
        "backupAllowAdultContent": backup_allow_adult,
        "allowAdultContent": False,
    }
    raw_region = str(raw_settings.get("region") or "US").strip().upper()
    region = raw_region if 2 <= len(raw_region) <= 5 else "US"

    discover_prefs = doc.get("discoverPreferences")
    if not isinstance(discover_prefs, dict):
        discover_prefs = {}
    preferred_languages = [
        str(code).strip().lower()
        for code in (discover_prefs.get("preferredLanguages") or [])
        if isinstance(code, str) and len(code.strip()) >= 2
    ]
    favorite_genres = [
        str(g).strip().lower()
        for g in (discover_prefs.get("favoriteGenres") or [])
        if isinstance(g, str) and g.strip()
    ]
    favorite_vibes = [
        str(v).strip().lower()
        for v in (discover_prefs.get("favoriteVibes") or [])
        if isinstance(v, str) and v.strip()
    ]
    hide_watched = bool(discover_prefs.get("hideWatchedInDiscover", True))

    # Normalize legacy content into modern content list if needed
    content_entries: list[dict[str, Any]] = []
    if is_legacy:
        legacy_data = doc["data"]
        for list_name, key_name in (
            ("watchlist", "watchlist_contents"),
            ("watched", "watched_contents"),
        ):
            items = legacy_data.get(key_name)
            if not isinstance(items, list):
                continue
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                tid = _positive_int(item.get("contentId") or item.get("id"))
                if tid is None:
                    continue
                mtype = (
                    "tv"
                    if bool(item.get("isTv"))
                    or item.get("media_type") == "tv"
                    or (not item.get("isMovie") and bool(item.get("name") and not item.get("title")))
                    else "movie"
                )
                content_entries.append(
                    {
                        "id": f"{mtype}_{tid}",
                        "tmdbId": tid,
                        "mediaType": mtype,
                        "lists": [list_name],
                        "addedAt": item.get("addedAt") or exported_at.isoformat(),
                        "watchedAt": item.get("watchedAt")
                        if list_name == "watched"
                        else None,
                        "payload": item,
                    }
                )
    elif isinstance(doc.get("content"), list):
        content_entries = [entry for entry in doc["content"] if isinstance(entry, dict)]

    # Pre-index TV progress so we can detect implicit completion (e.g. 8/8 episodes on a watchlist show)
    tv_progress_list: list[dict[str, Any]] = []
    tv_progress_by_id: dict[int, dict[str, Any]] = {}
    adult_tv_ids: set[int] = set()
    adult_filtered_count = 0
    raw_tv_progress = doc.get("tvProgress")
    if isinstance(raw_tv_progress, list):
        for prog in raw_tv_progress:
            if not isinstance(prog, dict):
                continue
            tid = _positive_int(prog.get("tmdbId"))
            if tid is None:
                raw_pid = str(prog.get("id") or "")
                if raw_pid.startswith("tv_"):
                    tid = _positive_int(raw_pid[3:])
            if tid is None:
                continue

            series_title_raw = str(prog.get("seriesTitle") or f"TV #{tid}").strip()
            if bool(prog.get("adult")) or is_explicit_adult_payload(
                series_title_raw, prog, media_type="tv"
            ):
                adult_tv_ids.add(tid)
                adult_filtered_count += 1
                continue

            watched_eps_raw = prog.get("watchedEpisodes")
            watched_eps = (
                [
                    str(ep).strip().lower()
                    for ep in watched_eps_raw
                    if isinstance(ep, str) and REGULAR_EPISODE_KEY_RE.match(ep.strip())
                ]
                if isinstance(watched_eps_raw, list)
                else []
            )
            total_seasons = max(1, int(prog.get("totalSeasons") or 1))
            total_episodes = max(0, int(prog.get("totalEpisodes") or 0))
            total_released = int(
                prog.get("totalReleasedEpisodes")
                if isinstance(prog.get("totalReleasedEpisodes"), int)
                else total_episodes
            )
            is_marked_complete = bool(prog.get("isMarkedComplete", False))
            if is_marked_complete and total_episodes > 0:
                unwatched = prog.get("unwatchedEpisodes")
                unwatched_cnt = len(unwatched) if isinstance(unwatched, list) else 0
                watched_count = max(len(set(watched_eps)), max(0, total_episodes - unwatched_cnt))
            else:
                watched_count = max(
                    int(prog.get("watchedEpisodesCount") or 0),
                    len(set(watched_eps)),
                )

            denom = total_released if total_released > 0 else total_episodes
            ratio = round(min(1.0, watched_count / denom), 4) if denom > 0 else 0.0

            last_watched_dt = (
                parse_iso_or_ms_timestamp(prog.get("lastWatchedAt"), exported_at)
                if prog.get("lastWatchedAt")
                else None
            )
            updated_dt = parse_iso_or_ms_timestamp(prog.get("updatedAt"), exported_at)
            ref_dt = last_watched_dt or updated_dt
            days_stale = max(0.0, (exported_at - ref_dt).total_seconds() / 86400.0)

            explicit_status = str(prog.get("userStatus") or "").strip().lower()
            if explicit_status == "dropped":
                engagement_state = "dropped"
            elif is_marked_complete or (denom > 0 and ratio >= 0.95):
                engagement_state = "completed"
            elif ratio >= 0.65:
                engagement_state = "bingeing"
            elif ratio >= 0.25:
                engagement_state = "in_progress"
            elif watched_count == 0:
                engagement_state = "unstarted"
            elif watched_count <= 2 and days_stale > 25:
                engagement_state = "stalled"
            else:
                engagement_state = "sampled"

            normalized_prog = {
                "user_id": resolved_user_id,
                "tmdb_id": tid,
                "series_title": str(prog.get("seriesTitle") or f"TV #{tid}").strip(),
                "total_seasons": total_seasons,
                "total_episodes": total_episodes,
                "total_released_episodes": total_released,
                "watched_episodes_count": watched_count,
                "completion_ratio": ratio,
                "is_marked_complete": int(is_marked_complete or ratio >= 0.95),
                "engagement_state": engagement_state,
                "last_watched_season": _positive_int(prog.get("lastWatchedSeason")),
                "last_watched_episode": _positive_int(prog.get("lastWatchedEpisode")),
                "last_watched_at": last_watched_dt.isoformat() if last_watched_dt else None,
                "updated_at": updated_dt.isoformat(),
                "watched_episodes_json": json.dumps(sorted(set(watched_eps)), separators=(",", ":")),
            }
            tv_progress_by_id[tid] = normalized_prog
            tv_progress_list.append(normalized_prog)

    library_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    events_by_source_key: dict[str, InteractionEvent] = {}
    favorite_people_by_id: dict[int, dict[str, Any]] = {}
    saved_universes_by_id: dict[str, dict[str, Any]] = {}

    def add_event(
        media_type_enum: MediaType,
        tid: int,
        sig: SignalType,
        occurred: datetime,
        *,
        suffix: str = "",
        note: str | None = None,
        rating: float | None = None,
        rewatch_count: int | None = None,
        acq_source: str | None = None,
        context_dict: dict[str, Any] | None = None,
    ) -> None:
        skey = f"cinescope:{media_type_enum.value}:{tid}:{sig.value}{(':' + suffix) if suffix else ''}"
        det_uuid = uuid5(NAMESPACE_URL, f"{resolved_user_id}:{skey}")
        events_by_source_key[skey] = InteractionEvent(
            key=MediaKey(media_type_enum, tid),
            signal_type=sig,
            occurred_at=occurred,
            event_id=det_uuid,
            user_id=resolved_user_id,
            note=note,
            rating=rating,
            rewatch_count=rewatch_count,
            acquisition_source=acq_source,
            source_context_json=(
                json.dumps(context_dict, ensure_ascii=False, separators=(",", ":"))
                if context_dict
                else None
            ),
            source_key=skey,
        )

    for entry in content_entries:
        kind = classify_backup_content_entry(entry)
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        lists = [str(x).strip().lower() for x in (entry.get("lists") or []) if str(x).strip()]
        added_at = parse_iso_or_ms_timestamp(entry.get("addedAt"), exported_at)

        if kind in {"universe", "franchise"}:
            raw_entry_id = str(entry.get("id") or "").strip()
            if kind == "universe":
                slug = re.sub(r"^(universe_)+", "", raw_entry_id or str(payload.get("id") or "custom"))
                entry_id = f"universe_{slug}"
                collection_id = None  # Never treat synthetic universe hash IDs as TMDB collection IDs!
            else:
                cid = _resolve_tmdb_id(entry, "franchise")
                collection_id = cid
                entry_id = raw_entry_id if raw_entry_id.startswith("franchise_") else f"franchise_{cid or 'unknown'}"

            name = str(payload.get("name") or payload.get("title") or entry_id).strip()
            is_adult = bool(entry.get("adult")) or is_explicit_adult_payload(
                name, payload, is_collection_or_universe=True, media_type="movie"
            )
            if is_adult:
                adult_filtered_count += 1
                continue

            raw_parts = payload.get("parts") if isinstance(payload.get("parts"), list) else []
            clean_parts: list[dict[str, Any]] = []
            for part in raw_parts:
                if not isinstance(part, dict):
                    continue
                pid = _positive_int(part.get("id"))
                if pid is None:
                    continue
                part_title = str(part.get("title") or part.get("name") or f"#{pid}").strip()
                if bool(part.get("adult")) or is_explicit_adult_payload(part_title, part):
                    continue
                pmtype = "tv" if part.get("mediaType") == "tv" or part.get("media_type") == "tv" else "movie"
                clean_parts.append(
                    {
                        "id": pid,
                        "mediaType": pmtype,
                        "title": part_title,
                        "importance": str(part.get("importance") or "essential"),
                        "release_date": part.get("release_date") or part.get("first_air_date"),
                    }
                )

            siblings = (
                payload.get("siblingFranchises")
                if isinstance(payload.get("siblingFranchises"), list)
                else []
            )
            saved_universes_by_id[entry_id] = {
                "user_id": resolved_user_id,
                "entry_id": entry_id,
                "entry_kind": kind,
                "collection_id": collection_id,
                "name": name,
                "overview": str(payload.get("overview") or "").strip() or None,
                "poster_path": payload.get("poster_path")
                if isinstance(payload.get("poster_path"), str)
                else None,
                "is_adult": 0,
                "total_parts": len(clean_parts),
                "parts_json": json.dumps(clean_parts, ensure_ascii=False, separators=(",", ":")),
                "sibling_franchises_json": json.dumps(
                    siblings, ensure_ascii=False, separators=(",", ":")
                ),
                "added_at": added_at.isoformat(),
            }
            continue

        if kind == "person":
            pid = _resolve_tmdb_id(entry, "person")
            if pid is None:
                continue
            pname = str(payload.get("name") or f"Person #{pid}").strip()
            is_adult = bool(entry.get("adult")) or is_explicit_adult_payload(
                pname, payload, media_type="person"
            )
            if is_adult:
                adult_filtered_count += 1
                continue
            credit_ids = (
                [str(x) for x in payload.get("credit_ids", []) if isinstance(x, str)]
                if isinstance(payload.get("credit_ids"), list)
                else []
            )
            top_credits = (
                [
                    c
                    for c in payload.get("top_credits", [])
                    if isinstance(c, dict)
                    and not bool(c.get("adult"))
                    and not is_explicit_adult_payload(
                        str(c.get("title") or c.get("name") or ""), c
                    )
                ]
                if isinstance(payload.get("top_credits"), list)
                else []
            )
            raw_person_reaction = (
                str(entry.get("reaction") or payload.get("reaction") or "").strip().lower()
            )
            person_reaction = (
                "superliked"
                if raw_person_reaction == "loved"
                else (
                    raw_person_reaction
                    if raw_person_reaction in {"liked", "disliked", "superliked"}
                    else None
                )
            )
            favorite_people_by_id[pid] = {
                "user_id": resolved_user_id,
                "person_id": pid,
                "name": pname,
                "department": str(payload.get("known_for_department") or "Acting").strip(),
                "profile_path": payload.get("profile_path")
                if isinstance(payload.get("profile_path"), str)
                else None,
                "is_adult": 0,
                "reaction": person_reaction,
                "known_for_titles": str(payload.get("known_for_titles") or "").strip() or None,
                "credit_ids_json": json.dumps(credit_ids, separators=(",", ":")),
                "top_credits_json": json.dumps(
                    top_credits[:25], ensure_ascii=False, separators=(",", ":")
                ),
                "added_at": added_at.isoformat(),
            }
            continue

        if kind not in {"movie", "tv"}:
            continue

        tid = _resolve_tmdb_id(entry, kind)
        if tid is None:
            continue

        media_enum = MediaType.TV if kind == "tv" else MediaType.MOVIE
        title = str(
            payload.get("title")
            or payload.get("name")
            or payload.get("original_title")
            or payload.get("original_name")
            or f"{kind.upper()} #{tid}"
        ).strip()
        is_adult = (
            bool(entry.get("adult"))
            or (kind == "tv" and tid in adult_tv_ids)
            or is_explicit_adult_payload(title, payload, media_type=kind)
        )
        if is_adult:
            if not (kind == "tv" and tid in adult_tv_ids):
                adult_filtered_count += 1
            if kind == "tv":
                adult_tv_ids.add(tid)
                if tid in tv_progress_by_id:
                    tv_progress_by_id.pop(tid, None)
                    tv_progress_list = [p for p in tv_progress_list if p["tmdb_id"] != tid]
            continue

        watched_at_raw = entry.get("watchedAt") or payload.get("watchedAt")
        watched_at = (
            parse_iso_or_ms_timestamp(watched_at_raw, added_at)
            if watched_at_raw
            else None
        )

        # Check TV progress completion override (e.g., Matka King 8/8 episodes watched while still in watchlist)
        tv_prog = tv_progress_by_id.get(tid) if kind == "tv" else None
        implicit_tv_complete = bool(
            tv_prog and tv_prog["engagement_state"] in {"completed", "bingeing"}
        )

        if "watched" in lists or implicit_tv_complete:
            list_state = "watched"
            effective_watched_at = watched_at or (
                parse_iso_or_ms_timestamp(tv_prog["last_watched_at"], added_at)
                if tv_prog and tv_prog.get("last_watched_at")
                else added_at
            )
        elif "dropped" in lists or (tv_prog and tv_prog["engagement_state"] == "dropped"):
            list_state = "dropped"
            effective_watched_at = None
        elif "inbox" in lists:
            list_state = "inbox"
            effective_watched_at = None
        else:
            list_state = "watchlist"
            effective_watched_at = None

        # Optional extended DS fields
        raw_rating = (
            entry.get("userRating")
            if entry.get("userRating") is not None
            else entry.get("rating", payload.get("userRating", payload.get("rating")))
        )
        user_rating: float | None = None
        if isinstance(raw_rating, (int, float)) and not isinstance(raw_rating, bool):
            if 0.0 < float(raw_rating) <= 10.0:
                user_rating = round(float(raw_rating), 2)

        reaction = str(entry.get("reaction") or payload.get("reaction") or "").strip().lower() or None
        raw_rewatch = entry.get("rewatchCount", payload.get("rewatchCount"))
        rewatch_count = (
            int(raw_rewatch)
            if isinstance(raw_rewatch, int) and not isinstance(raw_rewatch, bool) and raw_rewatch >= 0
            else None
        )

        acq_source, prov_ctx = extract_provenance(entry, payload)
        if lists:
            prov_ctx["lists"] = lists
        if implicit_tv_complete and "watched" not in lists:
            prov_ctx["implicitTvCompletion"] = tv_prog["completion_ratio"] if tv_prog else 1.0

        raw_date = str(payload.get("release_date") or payload.get("first_air_date") or "").strip()
        stub_year = raw_date[:4] if len(raw_date) >= 4 and raw_date[:4].isdigit() else None
        stub_genres = extract_stub_genre_ids(payload)
        stub_lang = (
            str(payload.get("original_language")).strip().lower()
            if isinstance(payload.get("original_language"), str)
            and payload.get("original_language").strip()
            else None
        )
        stub_vote = payload.get("vote_average")
        stub_vote_val = (
            float(stub_vote)
            if isinstance(stub_vote, (int, float)) and not isinstance(stub_vote, bool)
            else None
        )

        library_by_key[(kind, tid)] = {
            "user_id": resolved_user_id,
            "media_type": kind,
            "tmdb_id": tid,
            "list_state": list_state,
            "added_at": added_at.isoformat(),
            "watched_at": effective_watched_at.isoformat() if effective_watched_at else None,
            "user_rating": user_rating,
            "reaction": reaction,
            "rewatch_count": rewatch_count,
            "is_adult": int(is_adult),
            "stub_title": title,
            "stub_year": stub_year,
            "stub_poster_path": payload.get("poster_path")
            if isinstance(payload.get("poster_path"), str)
            else None,
            "stub_genres_json": json.dumps(stub_genres, separators=(",", ":")),
            "stub_language": stub_lang,
            "stub_vote_average": stub_vote_val,
            "stub_overview": str(payload.get("overview") or "").strip()[:2000] or None,
            "provenance_json": json.dumps(prov_ctx, ensure_ascii=False, separators=(",", ":")),
            "updated_at": (effective_watched_at or added_at).isoformat(),
        }

        # Reconstruct immutable InteractionEvents (including watchlist -> watched conversion!)
        was_watchlisted_first = (
            list_state == "watchlist"
            or bool(payload.get("isWatchlist"))
            or (
                effective_watched_at is not None
                and (effective_watched_at - added_at).total_seconds() >= 60
            )
        )
        if was_watchlisted_first:
            add_event(
                media_enum,
                tid,
                SignalType.WATCHLIST_ADDED,
                added_at,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )

        if list_state == "watched" and effective_watched_at is not None:
            add_event(
                media_enum,
                tid,
                SignalType.MARKED_WATCHED,
                effective_watched_at,
                rating=user_rating,
                rewatch_count=rewatch_count,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )
        elif list_state == "dropped":
            add_event(
                media_enum,
                tid,
                SignalType.DROPPED,
                added_at,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )

        if (
            "liked" in lists
            or "loved" in lists
            or "superliked" in lists
            or reaction in {"liked", "loved", "superliked"}
            or (user_rating is not None and user_rating >= 8.0)
        ):
            if reaction:
                prov_ctx["reaction"] = reaction
            add_event(
                media_enum,
                tid,
                SignalType.LIKED,
                effective_watched_at or added_at,
                rating=user_rating,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )
        elif (
            "disliked" in lists
            or reaction == "disliked"
            or (user_rating is not None and user_rating <= 4.0)
        ):
            add_event(
                media_enum,
                tid,
                SignalType.DISLIKED,
                effective_watched_at or added_at,
                rating=user_rating,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )

        if "dismissed" in lists:
            add_event(
                media_enum,
                tid,
                SignalType.DISMISSED,
                added_at,
                acq_source=acq_source,
                context_dict=prov_ctx,
            )

    # Backfill synthetic tvProgress for watched TV shows without an explicit tvProgress entry
    for (mtype, tid), lib_row in library_by_key.items():
        if mtype == "tv" and lib_row["list_state"] == "watched" and tid not in tv_progress_by_id:
            synth = {
                "user_id": resolved_user_id,
                "tmdb_id": tid,
                "series_title": lib_row["stub_title"],
                "total_seasons": 1,
                "total_episodes": 0,
                "total_released_episodes": 0,
                "watched_episodes_count": 0,
                "completion_ratio": 1.0,
                "is_marked_complete": 1,
                "engagement_state": "completed",
                "last_watched_season": None,
                "last_watched_episode": None,
                "last_watched_at": lib_row["watched_at"],
                "updated_at": lib_row["updated_at"],
                "watched_episodes_json": "[]",
            }
            tv_progress_by_id[tid] = synth
            tv_progress_list.append(synth)

    # Parse optional extended `dismissedRecommendations` array (from CineScope's TasteProfileService)
    raw_dismissed = doc.get("dismissedRecommendations")
    dismissed_count = 0
    if isinstance(raw_dismissed, list):
        for rec in raw_dismissed:
            if isinstance(rec, str) and "_" in rec:
                prefix, id_part = rec.split("_", 1)
                tid = _positive_int(id_part)
                mtype_enum = MediaType.TV if prefix == "tv" else MediaType.MOVIE
                if tid is not None:
                    add_event(
                        mtype_enum,
                        tid,
                        SignalType.DISMISSED,
                        exported_at,
                        acq_source="cinescope_dismissed",
                    )
                    dismissed_count += 1
            elif isinstance(rec, dict):
                if bool(rec.get("adult")) or is_explicit_adult_payload(
                    str(rec.get("title") or ""), rec
                ):
                    adult_filtered_count += 1
                    continue
                raw_mtype = str(rec.get("mediaType") or "").lower()
                if not raw_mtype and isinstance(rec.get("key"), str) and "_" in rec["key"]:
                    raw_mtype = rec["key"].split("_", 1)[0].lower()
                mtype_enum = MediaType.TV if raw_mtype == "tv" else MediaType.MOVIE
                tid = _positive_int(rec.get("tmdbId"))
                if tid is None and isinstance(rec.get("key"), str) and "_" in rec["key"]:
                    tid = _positive_int(rec["key"].split("_", 1)[1])
                if tid is not None:
                    occ = parse_iso_or_ms_timestamp(rec.get("dismissedAt"), exported_at)
                    ctx = {}
                    if rec.get("title"):
                        ctx["title"] = rec["title"]
                    if isinstance(rec.get("genreIds"), list):
                        ctx["genreIds"] = rec["genreIds"]
                    add_event(
                        mtype_enum,
                        tid,
                        SignalType.DISMISSED,
                        occ,
                        acq_source="cinescope_dismissed",
                        context_dict=ctx or None,
                    )
                    dismissed_count += 1

    # Parse searchHistory
    search_history: list[dict[str, Any]] = []
    seen_queries: set[tuple[str, int]] = set()
    if isinstance(doc.get("searchHistory"), list):
        for item in doc["searchHistory"]:
            if not isinstance(item, dict):
                continue
            q = str(item.get("query") or "").strip()[:120]
            if not q:
                continue
            if is_explicit_adult_payload(q, {}):
                adult_filtered_count += 1
                continue
            occ = parse_iso_or_ms_timestamp(item.get("timestamp"), exported_at)
            ts_ms = int(occ.timestamp() * 1000)
            if (q.lower(), ts_ms) in seen_queries:
                continue
            seen_queries.add((q.lower(), ts_ms))
            search_history.append(
                {
                    "user_id": resolved_user_id,
                    "query": q,
                    "occurred_at": occ.isoformat(),
                    "timestamp_ms": ts_ms,
                }
            )

    library_items = list(library_by_key.values())
    movies_count = sum(1 for x in library_items if x["media_type"] == "movie")
    tv_count = sum(1 for x in library_items if x["media_type"] == "tv")
    watched_count = sum(1 for x in library_items if x["list_state"] == "watched")
    watchlist_count = sum(1 for x in library_items if x["list_state"] == "watchlist")

    summary = {
        "userId": resolved_user_id,
        "displayName": resolved_display_name,
        "format": format_kind,
        "version": version,
        "appVersion": app_version,
        "exportedAt": exported_at.isoformat(),
        "region": region,
        "allowAdultContent": False,
        "backupAllowAdultContent": backup_allow_adult,
        "totalLibraryTitles": len(library_items),
        "moviesCount": movies_count,
        "tvCount": tv_count,
        "watchedCount": watched_count,
        "watchlistCount": watchlist_count,
        "favoritePeopleCount": len(favorite_people_by_id),
        "savedUniversesCount": sum(
            1 for u in saved_universes_by_id.values() if u["entry_kind"] == "universe"
        ),
        "savedFranchisesCount": sum(
            1 for u in saved_universes_by_id.values() if u["entry_kind"] == "franchise"
        ),
        "tvProgressCount": len(tv_progress_list),
        "searchHistoryCount": len(search_history),
        "dismissedCount": dismissed_count,
        "eventsGenerated": len(events_by_source_key),
        "adultFilteredCount": adult_filtered_count,
        "adultFlaggedCount": adult_filtered_count,
    }

    return ParsedCinescopeBackup(
        user_id=resolved_user_id,
        display_name=resolved_display_name,
        format_kind=format_kind,
        version=version,
        app_version=app_version,
        exported_at=exported_at,
        region=region,
        allow_adult=allow_adult,
        preferred_languages=preferred_languages,
        favorite_genres=favorite_genres,
        favorite_vibes=favorite_vibes,
        hide_watched=hide_watched,
        raw_settings=raw_settings,
        library_items=library_items,
        events=list(events_by_source_key.values()),
        favorite_people=list(favorite_people_by_id.values()),
        saved_universes=list(saved_universes_by_id.values()),
        tv_progress=tv_progress_list,
        search_history=search_history,
        summary=summary,
    )


def load_cinescope_backup_file(
    path: Path,
    *,
    user_id: str | None = None,
    display_name: str | None = None,
) -> ParsedCinescopeBackup:
    return parse_cinescope_backup(
        path.read_bytes(), user_id=user_id, display_name=display_name
    )
