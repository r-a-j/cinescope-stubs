# CineScope Recommender Lab

A local Python research workspace for cataloging TMDB content, importing CineScope backups, clustering Movies and TV Series, and testing personalized recommendation strategies.

The dashboard uses a local SQLite database and runs on `http://127.0.0.1:8000`. Database files and extracted exports are intentionally excluded from Git.

## System Capabilities

### Catalog and ingestion

- Enriches Movies and TV Series through the TMDB API.
- Imports all seven TMDB daily export types:
  `movie_ids`, `tv_series_ids`, `person_ids`, `collection_ids`, `tv_network_ids`, `keyword_ids`, and `production_company_ids`.
- Stores complete TMDB JSON payloads with `zlib` compression and maintains normalized SQLite tables.
- Prioritizes missing IDs by popularity, supports resumable batches, request pacing, retries, and stop/resume behavior.
- Soft-marks catalog entries inactive when they disappear from TMDB exports.

### CineScope personalization

- Imports modern and legacy CineScope JSON backups.
- Preserves watched, watchlist, liked, disliked, dismissed, dropped, favorite-person, universe, language, and TV-progress signals.
- Separates synthetic universe/franchise entries from real TMDB media.
- Applies adult-content safety independently of backup preferences.
- Hydrates missing user library titles from TMDB.

### Clustering and recommendations

- Builds dense multi-view catalog features from synopsis/review text, genres, keywords, creators, cast, networks, collections, language, and era.
- Uses TF-IDF/LSA, UMAP, and HDBSCAN or K-Means.
- Produces a 3D projection for interactive WebGL2 visualization.
- Supports:
  - Personal recommendations based on grouped taste signals
  - Themed recommendation lanes
  - Watchlist-based recommendations
  - Hybrid item similarity with a franchise/collection option
  - Semantic search using a natural-language query

### Browser dashboard

The dashboard provides catalog search and filtering, record details, TMDB artwork, raw JSON, cast/crew, streaming providers, backup upload, taste controls, enrichment controls, export synchronization, cluster controls, recommendation labs, run logs, and database diagnostics.

Clustering currently constructs the feature matrix in memory. MiniBatch K-Means changes how the estimator is updated; it does not make the feature pipeline streaming or guarantee safe processing of multi-million-record catalogs. See the [project overview](../README.md#current-scope-and-engineering-constraints) for scope and scale limitations.

## Data Model

Media identity is `(media_type, tmdb_id)` across catalog, interaction, library, and cluster data. This prevents a Movie and TV Series with the same integer TMDB ID from being conflated.

Each record includes a Bayesian weighted rating and a `ds_eligible` quality gate. The gate excludes adult records, direct-to-video compilations, low-signal and unreleased records, missing synopsis records, and talk/news/reality TV noise.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[ds]"
```

Set a TMDB read access token:

```powershell
$env:TMDB_ACCESS_TOKEN = "<your-token>"
```

Alternatively, pass `--env-file` to an env file containing `TMDB_ACCESS_TOKEN=...`.

## Run the Dashboard

```powershell
.\.venv\Scripts\python.exe -m recommender_clustering.dashboard
```

Open `http://127.0.0.1:8000`.

See [the illustrated user guide](docs/USER_GUIDE.md) for dashboard workflows and controls.

## CLI Examples

Import and hydrate a CineScope backup:

```powershell
python -m recommender_clustering.tmdb_ingest `
  --import-cinescope data/imports/cinescope-backup.json `
  --hydrate-user-library `
  --requests-per-second 20
```

Enrich popular Movie records:

```powershell
python -m recommender_clustering.tmdb_ingest `
  --media-type movie `
  --all `
  --min-popularity 2.0 `
  --requests-per-second 15
```

Enrich popular TV Series:

```powershell
python -m recommender_clustering.tmdb_ingest `
  --media-type tv `
  --limit 250 `
  --requests-per-second 15
```

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The test suite covers ingestion, SQLite normalization, CineScope imports, adult filtering, retry behavior, snapshot changes, clustering, recommendations, dashboard endpoints, and user interactions.
