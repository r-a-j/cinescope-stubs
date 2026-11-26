from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
import math
from uuid import UUID, uuid4


class MediaType(str, Enum):
    MOVIE = "movie"
    TV = "tv"


class SignalType(str, Enum):
    WATCHLIST_ADDED = "watchlist_added"
    WATCHLIST_REMOVED = "watchlist_removed"
    MARKED_WATCHED = "marked_watched"
    MARKED_UNWATCHED = "marked_unwatched"
    LIKED = "liked"
    DISLIKED = "disliked"
    DISMISSED = "dismissed"


def _require_aware_datetime(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")


def _require_positive_id(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")


def _validate_id_tuple(values: tuple[int, ...], field_name: str) -> None:
    if not isinstance(values, tuple):
        raise ValueError(f"{field_name} must be an immutable tuple")
    for value in values:
        _require_positive_id(value, field_name)
    if len(values) != len(set(values)):
        raise ValueError(f"{field_name} cannot contain duplicates")


@dataclass(frozen=True)
class MediaKey:
    media_type: MediaType
    tmdb_id: int

    def __post_init__(self) -> None:
        if not isinstance(self.media_type, MediaType):
            raise ValueError("media_type must be a MediaType")
        _require_positive_id(self.tmdb_id, "tmdb_id")


@dataclass(frozen=True)
class CatalogItem:
    key: MediaKey
    title: str
    retrieved_at: datetime
    overview: str | None = None
    release_date: date | None = None
    original_language: str | None = None
    runtime_minutes: int | None = None
    popularity: float | None = None
    vote_average: float | None = None
    vote_count: int | None = None
    genre_ids: tuple[int, ...] = ()
    keyword_ids: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.key, MediaKey):
            raise ValueError("key must be a MediaKey")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("title must be a non-empty string")

        _require_aware_datetime(self.retrieved_at, "retrieved_at")

        if self.overview is not None and not isinstance(self.overview, str):
            raise ValueError("overview must be a string or None")
        if self.release_date is not None and (
            not isinstance(self.release_date, date) or isinstance(self.release_date, datetime)
        ):
            raise ValueError("release_date must be a date or None")
        if self.original_language is not None and (
            not isinstance(self.original_language, str) or not self.original_language.strip()
        ):
            raise ValueError("original_language must be a non-empty string or None")
        if self.runtime_minutes is not None and (
            isinstance(self.runtime_minutes, bool)
            or not isinstance(self.runtime_minutes, int)
            or self.runtime_minutes < 0
        ):
            raise ValueError("runtime_minutes must be a non-negative integer or None")
        if self.vote_count is not None and (
            isinstance(self.vote_count, bool)
            or not isinstance(self.vote_count, int)
            or self.vote_count < 0
        ):
            raise ValueError("vote_count must be a non-negative integer or None")

        for field_name in ("popularity", "vote_average"):
            value = getattr(self, field_name)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            ):
                raise ValueError(f"{field_name} must be a finite number or None")
        if self.popularity is not None and self.popularity < 0:
            raise ValueError("popularity must be non-negative")
        if self.vote_average is not None and not 0 <= self.vote_average <= 10:
            raise ValueError("vote_average must be between 0 and 10")

        _validate_id_tuple(self.genre_ids, "genre_ids")
        _validate_id_tuple(self.keyword_ids, "keyword_ids")


@dataclass(frozen=True)
class InteractionEvent:
    key: MediaKey
    signal_type: SignalType
    occurred_at: datetime
    event_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not isinstance(self.key, MediaKey):
            raise ValueError("key must be a MediaKey")
        if not isinstance(self.signal_type, SignalType):
            raise ValueError("signal_type must be a SignalType")
        if not isinstance(self.event_id, UUID):
            raise ValueError("event_id must be a UUID")
        _require_aware_datetime(self.occurred_at, "occurred_at")
