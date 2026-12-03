# CineScope Recommender & Clustering Engine

Python recommendation, clustering, and semantic search system for [CineScope](https://cinescope-rho.vercel.app/tabs/discover), an Android and web movie/TV discovery application. This project implements the catalog ingestion and recommendation research pipeline used to evaluate movie and TV ranking strategies.

The main ML and data engineering codebase lives in [`recommender-clustering/`](./recommender-clustering/).

## System Overview

| Area | Implementation |
| :--- | :--- |
| **Catalog ingestion** | Tracks **1,517,957** TMDB IDs (movies and TV) with daily snapshot diffing, request pacing, resumable retries, and normalized SQLite storage. Enriched records retain `zlib`-compressed TMDB payloads. |
| **Feature engineering** | Builds features from synopsis and review text (`TF-IDF/LSA`), genres, genre pairs, keywords, cast and crew, collections, networks, language, release era, TMDB graph edges, and Bayesian weighted ratings. A `ds_eligible` gate filters low-quality catalog entries. |
| **Clustering** | Runs HDBSCAN or MiniBatch K-Means based on catalog size and generates UMAP or SVD projections for a WebGL2 dashboard. |
| **Ranking and search** | Combines user taste vectors, item similarity, weighted ratings, favorite people, franchise signals, and diversity re-ranking. It also supports local semantic search over title and keyword text. |
| **Verification** | Uses `unittest` to cover ingestion, SQLite normalization, CineScope backup import, adult-content filtering, retries, clustering, ranking, and dashboard endpoints. |

---

## Visual Overview

### 1. TMDB Catalog Ingestion & Daily Snapshot Diffing
![TMDB catalog coverage and daily snapshot diffing](./recommender-clustering/docs/screenshots/01-overview-and-coverage.png)

### 2. Recommendation Scenarios and Semantic Search
![Recommendation and semantic search results in Recommender Lab](./recommender-clustering/docs/screenshots/06-recommender-lab-vibe.png)

### 3. UMAP + HDBSCAN Cluster Galaxy
![Cluster galaxy visualization](./recommender-clustering/docs/screenshots/08-cluster-galaxy.png)

---

## Architecture

```mermaid
flowchart LR
    A["TMDB Daily Exports (1.5M+ IDs)"] --> B["Resumable Ingestion & Diffing (tmdb_ingest.py)"]
    C["CineScope User Backups & Taste Signals"] --> D["Normalized SQLite + zlib Payloads (catalog_store.py)"]
    B --> D
    D --> E["Multi-View Features (TF-IDF/LSA + Metadata + Graph)"]
    E --> F["Clustering & Projection (HDBSCAN / MiniBatch K-Means / UMAP / SVD)"]
    E --> G["Recommendation Engine (Taste Profiles, Hybrid Similarity, Semantic Search)"]
    F --> H["Local Dashboard & WebGL2 Renderer (dashboard.py)"]
    G --> H
```

---

## Code Map (`recommender-clustering/`)

| File | Responsibility |
| :--- | :--- |
| [`recommender_clustering/tmdb_exports.py`](./recommender-clustering/recommender_clustering/tmdb_exports.py) | Imports all 7 TMDB daily export feeds and diffs added/removed IDs. |
| [`recommender_clustering/tmdb_ingest.py`](./recommender-clustering/recommender_clustering/tmdb_ingest.py) | Popularity-prioritized TMDB enrichment with request pacing, retries, and stop/resume state. |
| [`recommender_clustering/catalog_store.py`](./recommender-clustering/recommender_clustering/catalog_store.py) | Normalized SQLite storage (`(media_type, tmdb_id)` composite key), `zlib` payloads, and `ds_eligible` filtering. |
| [`recommender_clustering/clustering.py`](./recommender-clustering/recommender_clustering/clustering.py) | Multi-view feature matrix, HDBSCAN / MiniBatch K-Means clustering, and UMAP / SVD projection. |
| [`recommender_clustering/recommender.py`](./recommender-clustering/recommender_clustering/recommender.py) | Personal ranking, diversity re-ranking, watchlist scoring, hybrid item similarity, and semantic search. |
| [`recommender_clustering/cinescope_import.py`](./recommender-clustering/recommender_clustering/cinescope_import.py) | Idempotent import of CineScope user libraries, watch progress, and taste signals. |
| [`recommender_clustering/dashboard.py`](./recommender-clustering/recommender_clustering/dashboard.py) | Local Python HTTP server (`127.0.0.1:8000`) and background projection refresh runner. |
| [`tests/`](./recommender-clustering/tests/) | Unit and integration tests (`test_models.py`, `test_tmdb_ingest.py`, `test_phase2.py`, `test_dashboard.py`). |

For full walkthroughs and screenshots, see [`recommender-clustering/docs/USER_GUIDE.md`](./recommender-clustering/docs/USER_GUIDE.md).

---

## Quick Start & Tests

```bash
cd recommender-clustering
python -m venv .venv
# Activate venv, then install ML dependencies:
pip install -e ".[ds]"

# Run the unit test suite:
python -m unittest discover -s tests -v

# Start the local research dashboard (http://127.0.0.1:8000):
python -m recommender_clustering.dashboard
```

---

## Workspace Layout

- [`recommender-clustering/`](./recommender-clustering/) - CineScope ML recommendation, clustering, and TMDB catalog engine (primary project).
- [`feed-runner/`](./feed-runner/) - Companion Angular feed UI stub (`npm run start -w feed-runner`).
