# CineScope Recommender Lab

CineScope Recommender Lab is a local Python research system for movie and TV catalog ingestion, feature engineering, clustering, and recommendation experiments. It connects TMDB's daily ID exports and title metadata with an optional CineScope user-library backup, then exposes the data and ranking workflows through a browser dashboard.

This is a research and portfolio project, not a production recommendation service. It is designed to make data coverage, feature inputs, algorithm choices, recommendation results, and run diagnostics inspectable.

## What the project demonstrates

- **Data ingestion and recovery:** synchronizes seven TMDB export inventories, enriches movie and TV IDs through the TMDB API, tracks inventory changes, and supports paced, resumable requests and retries.
- **Catalog integrity:** stores media by `(media_type, tmdb_id)`, reconciles current inventories against catalog records, and reports missing, pending, failed, not-found, and excluded records separately.
- **Feature engineering:** combines synopsis and review text (TF-IDF/LSA) with genres, keywords, cast and crew, collections, networks, language, release era, TMDB graph links, and weighted ratings. A DS-eligibility gate excludes records that do not meet the project's content and signal criteria.
- **Recommendation experiments:** supports personal ranking from local taste signals, themed recommendation lanes, watchlist ranking, similar-title retrieval, and local semantic search. Results include match explanations where available.
- **Clustering and visualization:** compares density-based clustering with K-Means variants and plots title positions in an interactive WebGL2 3D view.
- **Reproducibility and diagnostics:** stores catalog and run state in SQLite, exposes operation logs and integrity checks, and tests ingestion, ranking, clustering, imports, and dashboard endpoints.

## Data flow

```mermaid
flowchart LR
    A["TMDB daily ID exports"] --> B["Inventory sync and diff"]
    B --> C["Movie and TV metadata enrichment"]
    C --> D["Normalized SQLite catalog"]
    E["Optional CineScope backup"] --> F["Local user signals"]
    D --> G["Feature construction"]
    F --> H["Personal ranking"]
    G --> H
    G --> I["Clustering and 3D projection"]
    H --> J["Local research dashboard"]
    I --> J
```

TMDB exports provide ID inventories and some summary fields; they are not full title records. Movie and TV enrichment fetches detail data separately. Personal library data is imported locally from a CineScope backup; do not use a real user's backup in public screenshots or recordings.

## Project walkthrough

These captures were made on December 3, 2026. Catalog counts, inventory progress, and recommendation results are dataset snapshots and will change as the exports and local database change.

### Catalog and ingestion

The overview combines current Movie and TV export coverage with catalog-level counts. The extraction panel shows the seven export inventories and the recovery controls.

![Current dashboard overview with separate Movie and TV enrichment progress](./recommender-clustering/docs/screenshots/current-dashboard.png)

![Ingestion controls, database checks, and all seven TMDB export inventories](./recommender-clustering/docs/screenshots/ingestion-exports.png)

### Recommendation results

The dashboard supports personalized themed lanes and item-to-item similarity. These captures show result cards alongside the selected title and the match explanations exposed by the UI.

![Personalized themed recommendation lanes with match scores and seed-title explanations](./recommender-clustering/docs/screenshots/recommendation-lanes.png)

![Similar-title results for a selected seed, with match explanations and title details](./recommender-clustering/docs/screenshots/similar-title-results.png)

### 3D clustering video

[![Preview of the interactive 3D cluster map; open the 46-second walkthrough](./recommender-clustering/docs/screenshots/cluster-map-demo-poster.jpg)](./recommender-clustering/docs/videos/cluster-map-3d-demo.mp4)

The recording shows the 3D catalog projection, effective clustering algorithm, cluster controls, and hover inspection. The README links to a cropped copy that keeps the map and its controls in frame; the unmodified source is retained locally and excluded from Git. Silhouette is a sampled clustering diagnostic; it is not a measure of recommendation quality.

### Useful follow-up captures

The next additions that would strengthen the technical story are:

- **Per-inventory completeness:** Movie and TV missing/pending/failed/not-found/excluded buckets together, so completeness is demonstrated by ID accounting rather than a percentage alone.
- **Personal Picks:** a synthetic or anonymized taste profile with the personal-ranking results and explanations (the current recommendation capture shows themed lanes).
- **Run history:** a completed or recovered ingestion run with its status and log. Keep access tokens, personal backup data, and any private identifiers out of the image.

Keep future captures in `recommender-clustering/docs/screenshots/`. If adding another video, prefer a concise, narrated or captioned walkthrough and link it from this section. The supplied 46-second source recording is `recommender-clustering/docs/videos/CINESCOPE_Clustering-Recommendations-Demo.mp4`; the README links to the cropped `cluster-map-3d-demo.mp4`.

## Current scope and engineering constraints

- The clustering choices are determined by record count: the automatic density option uses HDBSCAN below 30,000 records and MiniBatch K-Means above that threshold; the explicit K-Means option uses ordinary K-Means through 4,000 records and MiniBatch K-Means above it.
- Mini-batching reduces estimator update work; it does **not** make feature construction streaming. The current feature matrix and map response are still built in memory. Reliable processing and delivery of a multi-million-record catalog needs a separate streaming and compact-output design and is not claimed here.
- Recommendation scoring is implemented in Python for offline research. This repository does not yet contain a trained ONNX ranker, online learning, A/B testing, or a production serving stack.
- Silhouette is a sampled diagnostic, not proof of full-catalog recommendation quality. Offline evaluation with representative data and logged user outcomes remains future work.

These constraints are part of the project story: the repository distinguishes implemented behavior from deployment and scale work that remains.

## Architecture and code map

| Component | Responsibility |
|---|---|
| [`tmdb_exports.py`](./recommender-clustering/recommender_clustering/tmdb_exports.py) | Downloads and compares TMDB daily export inventories. |
| [`tmdb_ingest.py`](./recommender-clustering/recommender_clustering/tmdb_ingest.py) | Fetches movie/TV metadata with request pacing, retries, and resumable status. |
| [`catalog_store.py`](./recommender-clustering/recommender_clustering/catalog_store.py) | SQLite schema, normalized records, export inventories, completeness checks, and user signals. |
| [`clustering.py`](./recommender-clustering/recommender_clustering/clustering.py) | Feature construction, clustering algorithm selection, and 3D projection. |
| [`recommender.py`](./recommender-clustering/recommender_clustering/recommender.py) | Personal ranking, watchlist scoring, similar-title ranking, and semantic search. |
| [`cinescope_import.py`](./recommender-clustering/recommender_clustering/cinescope_import.py) | Imports supported CineScope backup formats and user-library signals. |
| [`dashboard.py`](./recommender-clustering/recommender_clustering/dashboard.py) | Local HTTP dashboard, ingestion controls, recommendation endpoints, and run history. |

## Run locally

```powershell
cd recommender-clustering
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[ds]"
python -m recommender_clustering.dashboard
```

Open <http://127.0.0.1:8000>. A TMDB read access token is required for export downloads and metadata enrichment; set `TMDB_ACCESS_TOKEN` in the environment before starting the dashboard. The token is read by the Python server and should never be committed.

Run the test suite:

```powershell
python -m unittest discover -s tests -v
```

See the [Recommender Lab guide](./recommender-clustering/docs/USER_GUIDE.md) for dashboard and ingestion workflows.
