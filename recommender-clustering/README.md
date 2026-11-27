# CineScope Recommender Clustering

Local research workspace for curating a high-signal TMDB catalog, capturing local user taste signals, and building multi-scenario clustering and recommendation models.

## Domain & Architecture Rules

- **Media identity**: `(media_type, tmdb_id)` because movie and TV IDs occupy separate namespaces.
- **Compressed raw + normalized storage**: Every catalog record retains its complete TMDB JSON payload in `media_raw_payloads` (`zlib`-compressed) alongside indexed normalized tables (`media_catalog`, `media_genres`, `media_keywords`, `media_credits`, `media_edges`, `media_watch_providers`, `media_videos`, `media_reviews`, `media_alternative_titles`).
- **Data Science quality gates**: Each record precomputes an IMDb-style Bayesian `weighted_rating` and a `ds_eligible` flag excluding adult, direct-to-video compilation (`video=true`), unreleased, synopsis-less, and near-zero-vote stubs.
- **Popularity-first ingestion**: Candidate IDs are prioritized by `popularity DESC` from `movie_id_inventory` so core cinema (`popularity >= 2.0`, ~20k titles) enriches in minutes rather than ~70 hours of sequential long-tail stubs.
- **Immutable user taste events**: Saving (`watchlist_added`/`watchlist_removed`), watching (`marked_watched`/`marked_unwatched`), liking (`liked`), disliking (`disliked`), and dismissing (`dismissed`) are stored as immutable `InteractionEvent` rows in `interaction_events`.

## Python Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Core catalog ingestion and the interactive dashboard run with zero required third-party packages. When installing Data Science & clustering packages declared in `pyproject.toml`:

```powershell
pip install -e ".[ds,embeddings,dev]"
```

## Ingest TMDB Metadata

`tmdb_ingest` reads `TMDB_ACCESS_TOKEN` from the environment or `../../cinescope/cinescope-api/.env.local` and writes to `data/catalog.sqlite3` by default (ordered by `popularity DESC`, skipping `video=true` compilations):

```powershell
# Enrich top 100 un-fetched movies by popularity
python -m recommender_clustering.tmdb_ingest --limit 100

# Enrich Tier 1 Core Gold catalog (popularity >= 2.0) at 15 req/s
python -m recommender_clustering.tmdb_ingest --all --min-popularity 2.0 --requests-per-second 15
```

Each single HTTP request appends `credits,keywords,release_dates,external_ids,recommendations,similar,alternative_titles,watch/providers,videos,reviews`.

## Interactive Dashboard

Start the local dashboard (defaults to `data/catalog.sqlite3`, auto-initializing the schema on first launch):

```powershell
python -m recommender_clustering.dashboard
```

Open `http://127.0.0.1:8000` to:
- Browse and filter records by title, genre, Bayesian weighted rating, DS eligibility, minimum votes, and personal taste state.
- Inspect posters, key creative crew (`Director`, `Writer`, `Composer`, `Cinematographer`), cast, graph neighbors, certifications, and raw JSON responses.
- Record local taste events (`Like`, `Watched`, `Watchlist`, `Dislike`, `Dismiss`) directly on any movie.
- Run tiered or batch extractions (`Tier 1`, `Tier 2`, `Top 100`, `Top 500`, `Full`) with configurable pacing and error policies, and refresh daily TMDB ID snapshots with automatic UTC publication fallback.

## Verify

```powershell
python -m unittest discover -s tests -v
```
