from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
import math
import re
import unicodedata
from uuid import UUID, uuid4


MOVIE_ELIGIBLE_STATUSES = frozenset({"Released"})
TV_ELIGIBLE_STATUSES = frozenset({"Ended", "Returning Series", "Canceled"})
EXCLUDED_TV_TYPES = frozenset({"Talk Show", "News", "Reality", "Video"})


class MediaType(str, Enum):
    MOVIE = "movie"
    TV = "tv"


class ExportKind(str, Enum):
    MOVIE = "movie"
    TV_SERIES = "tv_series"
    PERSON = "person"
    COLLECTION = "collection"
    TV_NETWORK = "tv_network"
    KEYWORD = "keyword"
    PRODUCTION_COMPANY = "production_company"


class SignalType(str, Enum):
    WATCHLIST_ADDED = "watchlist_added"
    WATCHLIST_REMOVED = "watchlist_removed"
    MARKED_WATCHED = "marked_watched"
    MARKED_UNWATCHED = "marked_unwatched"
    LIKED = "liked"
    DISLIKED = "disliked"
    DISMISSED = "dismissed"
    DROPPED = "dropped"


def compute_weighted_rating(
    vote_average: float | None,
    vote_count: int | None,
    prior_mean: float = 6.7,
    min_votes: float = 50.0,
) -> float | None:
    """Compute IMDb-style Bayesian weighted rating to prevent low-vote outliers."""
    if (
        vote_average is None
        or vote_count is None
        or isinstance(vote_average, bool)
        or isinstance(vote_count, bool)
        or vote_count <= 0
        or not math.isfinite(vote_average)
    ):
        return None
    v = float(vote_count)
    m = max(1.0, float(min_votes))
    return round((v / (v + m)) * float(vote_average) + (m / (v + m)) * float(prior_mean), 4)


def compute_blended_rating(
    tmdb_average: float | None,
    tmdb_votes: int | None,
    imdb_average: float | None = None,
    imdb_votes: int | None = None,
    prior_mean: float = 6.7,
    min_votes: float = 50.0,
) -> float | None:
    """Blend TMDB and IMDb ratings via vote-weighted Bayesian shrinkage."""
    t_ok = (
        tmdb_average is not None
        and tmdb_votes is not None
        and not isinstance(tmdb_average, bool)
        and not isinstance(tmdb_votes, bool)
        and tmdb_votes > 0
        and math.isfinite(tmdb_average)
    )
    i_ok = (
        imdb_average is not None
        and imdb_votes is not None
        and not isinstance(imdb_average, bool)
        and not isinstance(imdb_votes, bool)
        and imdb_votes > 0
        and math.isfinite(imdb_average)
    )
    if not t_ok and not i_ok:
        return None
    if t_ok and not i_ok:
        return compute_weighted_rating(tmdb_average, tmdb_votes, prior_mean, min_votes)
    if i_ok and not t_ok:
        return compute_weighted_rating(imdb_average, imdb_votes, prior_mean, min_votes)
    # Weight IMDb votes (usually 10x larger) smoothly using log/sqrt dampening so TMDB still contributes
    w_tmdb = float(tmdb_votes)
    w_imdb = min(float(imdb_votes), max(float(tmdb_votes) * 4.0, 200.0))
    combined_avg = (w_tmdb * float(tmdb_average) + w_imdb * float(imdb_average)) / (w_tmdb + w_imdb)
    combined_votes = int(round(w_tmdb + w_imdb))
    return compute_weighted_rating(combined_avg, combined_votes, prior_mean, min_votes)


def evaluate_ds_eligibility(
    *,
    adult: bool | int | None,
    video: bool | int | None,
    status: str | None,
    overview: str | None,
    vote_count: int | None,
    min_votes: int = 3,
    tv_type: str | None = None,
    media_type: str | None = None,
    number_of_episodes: int | None = None,
    imdb_votes: int | None = None,
    popularity: float | None = None,
    has_imdb: bool = False,
    has_poster: bool = False,
    genre_count: int | None = None,
    credit_count: int | None = None,
) -> bool:
    """Determine whether a catalog record has clean, sufficient signal for DS/clustering.

    Uses a multi-signal gate: passes hard content/status/synopsis checks plus either
    TMDB votes >= min_votes, IMDb votes >= 25, or rich metadata completeness
    (meaningful synopsis + discoverability/IMDb/poster + genres or credits).
    """
    if bool(adult) or bool(video):
        return False
    if media_type == MediaType.MOVIE.value:
        if status not in MOVIE_ELIGIBLE_STATUSES:
            return False
    elif media_type == MediaType.TV.value:
        if status not in TV_ELIGIBLE_STATUSES:
            return False
        if number_of_episodes is not None and number_of_episodes <= 0:
            return False
    elif status not in MOVIE_ELIGIBLE_STATUSES | TV_ELIGIBLE_STATUSES:
        return False
    if tv_type in EXCLUDED_TV_TYPES:
        return False
    if not isinstance(overview, str) or not overview.strip():
        return False

    tmdb_v = (
        vote_count
        if isinstance(vote_count, int) and not isinstance(vote_count, bool)
        else 0
    )
    if tmdb_v >= min_votes:
        return True

    imdb_v = (
        imdb_votes
        if isinstance(imdb_votes, int) and not isinstance(imdb_votes, bool)
        else 0
    )
    if imdb_v >= 25:
        return True

    # Smart metadata-richness fallback for indie/regional/classic titles with low TMDB votes
    overview_len = len(overview.strip())
    pop = float(popularity) if isinstance(popularity, (int, float)) and not isinstance(popularity, bool) else 0.0
    g_cnt = int(genre_count) if isinstance(genre_count, int) else 0
    c_cnt = int(credit_count) if isinstance(credit_count, int) else 0
    if (
        overview_len >= 40
        and (tmdb_v >= 1 or pop >= 1.5 or imdb_v >= 10)
        and (has_imdb or has_poster)
        and (g_cnt >= 1 or c_cnt >= 3)
    ):
        return True
    return False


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
    budget: int | None = None
    revenue: int | None = None
    adult: bool = False
    video: bool = False
    wikidata_id: str | None = None
    weighted_rating: float | None = None
    ds_eligible: bool = True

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
        for int_field in ("runtime_minutes", "vote_count", "budget", "revenue"):
            int_val = getattr(self, int_field)
            if int_val is not None and (
                isinstance(int_val, bool) or not isinstance(int_val, int) or int_val < 0
            ):
                raise ValueError(f"{int_field} must be a non-negative integer or None")

        for field_name in ("popularity", "vote_average", "weighted_rating"):
            value = getattr(self, field_name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{field_name} must be a finite number or None")
        if self.popularity is not None and self.popularity < 0:
            raise ValueError("popularity must be non-negative")
        if self.vote_average is not None and not 0 <= self.vote_average <= 10:
            raise ValueError("vote_average must be between 0 and 10")
        if self.weighted_rating is not None and not 0 <= self.weighted_rating <= 10:
            raise ValueError("weighted_rating must be between 0 and 10")
        if not isinstance(self.adult, bool) or not isinstance(self.video, bool):
            raise ValueError("adult and video must be booleans")
        if not isinstance(self.ds_eligible, bool):
            raise ValueError("ds_eligible must be a boolean")

        _validate_id_tuple(self.genre_ids, "genre_ids")
        _validate_id_tuple(self.keyword_ids, "keyword_ids")


@dataclass(frozen=True)
class InteractionEvent:
    key: MediaKey
    signal_type: SignalType
    occurred_at: datetime
    event_id: UUID = field(default_factory=uuid4)
    user_id: str = "local"
    note: str | None = None
    rating: float | None = None
    rewatch_count: int | None = None
    acquisition_source: str | None = None
    source_context_json: str | None = None
    source_key: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.key, MediaKey):
            raise ValueError("key must be a MediaType MediaKey")
        if not isinstance(self.signal_type, SignalType):
            raise ValueError("signal_type must be a SignalType")
        if not isinstance(self.event_id, UUID):
            raise ValueError("event_id must be a UUID")
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        if self.note is not None and not isinstance(self.note, str):
            raise ValueError("note must be a string or None")
        if self.rating is not None and (
            isinstance(self.rating, bool)
            or not isinstance(self.rating, (int, float))
            or not math.isfinite(self.rating)
            or not 0.0 <= float(self.rating) <= 10.0
        ):
            raise ValueError("rating must be a number between 0 and 10 or None")
        if self.rewatch_count is not None and (
            isinstance(self.rewatch_count, bool)
            or not isinstance(self.rewatch_count, int)
            or self.rewatch_count < 0
        ):
            raise ValueError("rewatch_count must be a non-negative integer or None")
        _require_aware_datetime(self.occurred_at, "occurred_at")


_SPAM_TITLE_PATTERNS = (
    re.compile(r"(?:\+?1[-.\s]?)?\(?8(?:00|33|44|55|66|77|88)\)?[-.\s]*\d{3}[-.\s]*\d{4}"),
    re.compile(
        r"(?:\[\[|\]\]|@#).{0,60}(?:guide|help|faq|support|service|airline|airways|cruise|priceline|expedia|crypto|wallet|refund|24/7|representative)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:✈|🐾|📞|☎|©).{0,60}(?:faq|guide|speak directly|representative|customer service|helpline|24/7|booking process)",
        re.IGNORECASE,
    ),
    re.compile(r"~#?\s*quick\s*@\s*guide", re.IGNORECASE),
)


def is_spam_title(title: str | None, *, vote_count: int | None = None) -> bool:
    """Return True for zero-vote TMDB SEO/support-scam spam titles."""
    if not isinstance(title, str) or not title.strip():
        return False
    if vote_count is not None and vote_count > 0:
        return False
    normalized = unicodedata.normalize("NFKC", title)
    return any(pattern.search(normalized) for pattern in _SPAM_TITLE_PATTERNS)
