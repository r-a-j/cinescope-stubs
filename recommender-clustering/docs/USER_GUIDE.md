# CineScope Recommender Lab User Guide

The local dashboard is available at `http://127.0.0.1:8000`.

All application data is stored locally in SQLite. Runtime databases, exports, imports, virtual environments, logs, and cache files are not committed to Git.

## Start the Dashboard

```powershell
.\.venv\Scripts\python.exe -m recommender_clustering.dashboard
```

The dashboard is restricted to localhost and refreshes its overview and ingestion state periodically.

## Sidebar Sections

| Section | Purpose |
|---|---|
| Overview | Database summary and TMDB enrichment progress |
| Movie & TV catalog | Search and inspect Movies and TV Series |
| CineScope user | Import a backup and inspect taste/profile data |
| Cluster galaxy | Run and explore UMAP/HDBSCAN or K-Means clusters |
| Recommender lab | Test personal, swimlane, watchlist, similarity, and vibe recommendations |
| Ingestion & exports | Enrich the catalog and synchronize TMDB exports |
| Run logs | Review ingestion, sync, clustering, hydration, and enrichment runs |
| Data tables | Inspect the SQLite schema and live row counts |

## Overview

The overview shows:

- Total Movie and TV catalog coverage
- TMDB average rating
- Keyword and graph link counts
- People and credit counts
- Active cluster count
- Combined and per-media enrichment progress
- CineScope library hydration progress when library data is present

Use **Fetch today's IDs** to download the latest TMDB daily export and update the snapshot. **Review changes** opens:

- Daily snapshot changes: newly listed and removed IDs
- Local enrichment gaps: exports not yet enriched and local IDs inactive on TMDB
- Recovery items: failed IDs and missing CineScope library titles

The values in this dashboard are live database values and should not be interpreted as fixed catalog totals.

## Catalog Explorer

The catalog supports both Movies and TV Series.

Available controls include:

- Media type: all titles, Movies only, or TV Series only
- Title and original-title search
- Genre filter
- Sorting by weighted rating, popularity, vote count, release date, raw rating, title, or fetch time
- DS-eligible-only filtering
- Minimum vote threshold
- Taste-state filtering
- Cluster filtering
- Pagination

### Data Science eligibility

The `DS eligible only` option hides records that fail the local quality gate. A title is excluded for reasons such as:

- Adult content
- Direct-to-video or compilation content
- Missing or empty synopsis
- Low audience vote count
- Unreleased status
- Talk Show, News, or Reality TV type

`weighted_rating` is an IMDb-style Bayesian rating that reduces the impact of very low-vote outliers.

## Selected Record

Selecting a catalog row opens its detail panel.

The panel includes:

- Poster, title, original title, synopsis, tagline, and release data
- Bayesian rating, TMDB rating, popularity, and vote count
- Runtime and original language
- Budget and revenue when available
- Genres and keywords
- Key director/creator/producer/music/photography roles
- Cast members
- TMDB recommendation and similarity neighbors
- Production companies
- Regional release certifications or TV content ratings
- Streaming providers
- Videos, reviews, alternative titles, and watch information
- Compressed raw TMDB JSON
- Related SQLite table data

### Taste controls

Each title can receive timestamped taste signals:

- `Like`
- `Watched`
- `Watchlist`
- `Dislike`
- `Dismiss`

These signals are written to `interaction_events` and are used by filtering and personalized recommendation logic.

## CineScope User Import

Use **Choose backup** in the CineScope user section to upload a CineScope JSON export.

The import parser supports modern backups and legacy v1 backups. It extracts:

- Movie and TV watched/watchlist/library state
- Likes, dislikes, dismissals, and drops
- TV progress and inferred completion/stalling
- Favorite people
- Saved universes and franchises
- Search history
- Preferred genres and languages
- Region and adult-content preferences

Adult media is excluded even when a backup has adult-content enabled. Synthetic `universe_*` and `franchise_*` entries are separated from actual TMDB media.

After import, use **Hydrate missing library** to enrich every missing Movie and TV title in the user's library.

The user lab displays taste islands, favorite people, universes, library state, and TV progress learned from the imported backup and dashboard interactions.

## Cluster Galaxy

The cluster galaxy combines multiple feature views:

- Synopsis and review text
- TF-IDF/LSA semantics
- Genres and Genre × Genre combinations
- Keywords
- Directors and creators
- Lead cast
- Collections
- TV networks
- Language and release era
- Rating, popularity, and quality signals

Controls include:

- Media filter: all, Movies, or TV
- HDBSCAN or K-Means
- HDBSCAN minimum-cluster or K-Means cluster-count parameters
- Watched/watchlist highlighting
- Cluster selection

The canvas is interactive. Hovering a point displays title details, while cluster pills narrow or highlight groups.

Running clustering again creates a new cluster run and replaces the active cluster snapshot after completing successfully.

## Recommender Lab

Select a media filter and recommendation scenario.

### Personal Discover

Builds several taste islands from library state and interactions, then returns diverse recommendations with match scores and explanations.

### CineScope Swimlanes

Groups recommendations into personalized swimlane sections using the same taste profile.

### CineMatch Watchlist

Ranks likely additions or next watches from the user's watchlist signals.

### Hybrid Item Similarity

Choose a seed title to find similar Movies or TV Series.

The score combines:

- Dense catalog feature similarity
- Keyword/genre overlap
- Shared cast and directors/creators
- TMDB recommendation/similarity edges
- Optional franchise/collection membership
- Quality and language bonuses

The toggle for franchises or collections controls whether titles from the seed collection or franchise can be included.

### Semantic Vibe Search

Enter a natural-language prompt such as:

- `slow-burn psychological thriller`
- `hopeful science fiction about found family`
- `moody European crime drama`

The engine projects the prompt into the catalog text feature space and returns matching titles and micro-clusters.

## Ingestion and Exports

TMDB enrichment reads `TMDB_ACCESS_TOKEN` from the environment or a configured env file. It writes to `data/catalog.sqlite3` by default.

Ingestion settings include:

- Target scope or batch size
- Media type
- Minimum popularity
- Requests per second
- Skip-and-log or pause-on-first-error behavior

The controls are also available through the `tmdb_ingest` module and entry-point commands.

The ingestion runner:

- Orders missing IDs by popularity
- Skips compilation `video=true` records where appropriate
- Retries retryable network and 429 failures
- Stores failed IDs for later diagnosis
- Stops cleanly after the current request when **Stop** is selected
- Resumes without re-downloading already-fetched records

Use **Sync all exports** to refresh all seven TMDB daily export kinds. Run logs retain the status and details of export sync, clustering, enrichment, hydration, retry, and recovery operations.

## Run Logs and Diagnostics

The Run Logs section filters and opens structured run records. Each run can include:

- Run type and status
- Start and completion time
- Summary counts
- Processed and failed IDs
- Error entries
- Full text log

Diagnostics show stranded ingestion states, failed records, inactive IDs, missing backup titles, and SQLite integrity information.

The repair action heals recoverable processing states and retries suitable failed operations.

## SQLite and Data Tables

The database stores normalized data in tables such as:

- `media_catalog`
- `media_raw_payloads`
- `genres`, `media_genres`
- `keywords`, `media_keywords`
- `people`, `media_credits`
- `collections`
- `tv_networks`, `media_networks`
- `media_edges`
- `media_watch_providers`
- `media_videos`
- `media_reviews`
- `interaction_events`
- `user_media_library`
- `user_favorite_people`
- `user_saved_universes`
- `user_tv_progress`
- `cluster_runs`, `media_clusters`
- `movie_id_inventory`, `tv_id_inventory`
- `export_snapshots`
- `pipeline_runs`

The Data Tables section reports the current row count for each table.

## Local Development

Run the test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The suite verifies TMDB ingestion, normalized storage, CineScope backup parsing, TV support, adult filtering, snapshot synchronization, clustering, recommendation scenarios, and dashboard behavior.
