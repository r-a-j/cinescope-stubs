# CineScope Recommender Lab User Guide

The Recommender Lab is a local research dashboard for importing TMDB catalog data and CineScope backups, curating a personal taste profile, exploring thematic clusters, and testing content-based recommendation scenarios.

Open the running dashboard at <http://127.0.0.1:8000/>.

**Screenshot notice:** the images in this guide were captured from an earlier dashboard version. In particular, the cluster image predates the current 3D view, and some controls and labels have changed. Catalog totals and export dates in those images are historical. Replace them before presenting the guide as a current product walkthrough. Personal recommendation cards and taste details should use synthetic or anonymized data.

## 1. Start Here

### Start the local dashboard

From `recommender-clustering`:

```powershell
.\.venv\Scripts\python.exe -m recommender_clustering.dashboard
```

Then open <http://127.0.0.1:8000/>. The dashboard reads and writes the local SQLite database at `data/catalog.sqlite3` by default.

For catalog browsing and existing recommendations, start the dashboard normally. TMDB ingestion, snapshot downloads, and library hydration also need a TMDB read access token. Set it in PowerShell before starting the dashboard:

```powershell
$env:TMDB_ACCESS_TOKEN = "<your-token>"
```

Or configure an env file and pass it with `--env-file`. The token is read by the Python server; it is not sent to the browser. Do not commit the token, local database, or CineScope backup to Git.

Install the machine-learning dependencies if they are not already installed:

```powershell
pip install -e ".[ds]"
```

### Navigate the workspace

The sidebar links to these sections:

| Section | Use it to |
|---|---|
| Overview | Check catalog coverage, export snapshots, and database summary |
| Movie & TV catalog | Search, filter, and inspect enriched titles |
| CineScope user | Import a backup and inspect the resulting taste profile |
| Cluster galaxy | Run and explore the persisted UMAP/clustering view |
| Recommender lab | Try personal ranking, watchlist, similar-item, and semantic search scenarios |
| Ingestion & exports | Enrich titles, synchronize exports, and recover failed work |
| Run logs | Inspect the history and logs of pipeline operations |
| Data tables | Inspect the SQLite tables and their current row counts |

Use the refresh button in the header to reload dashboard data.

## 2. How the System Fits Together

The workspace has four connected parts:

1. **TMDB daily exports** provide ID inventories and popularity metadata.
2. **TMDB enrichment** fetches full Movie and TV Series details, then stores normalized fields and a compressed copy of each full payload in SQLite.
3. **CineScope imports and dashboard taste actions** add a local user library and interaction signals.
4. **Feature building, clustering, and recommendations** use the local catalog and user data to group titles or rank candidates.

The canonical media key is `(media_type, tmdb_id)`. A Movie and a TV Series can share a numeric TMDB ID without being treated as the same record.

TMDB artwork is displayed from TMDB’s image service. Catalog storage, feature construction, clustering, and recommendation scoring run locally.

## 3. Overview and Catalog Coverage

![Current TMDB catalog coverage, per-media progress, and snapshot controls](screenshots/01-overview-and-coverage.png)

The overview shows:

- Combined, Movie, and TV Series enrichment progress
- The current Movie and TV export filenames
- The daily Movie snapshot’s added/removed counts
- Catalog title count and DS-eligible count
- TMDB rating average, keyword/graph links, people, credits, and latest cluster count

These are live values, not goals or fixed expected totals.

### Refresh and review a snapshot

1. Select **Fetch today’s IDs** to refresh the daily Movie export snapshot.
2. The dashboard validates and compares it with the previous snapshot.
3. Select **Review changes** to search and page through changes.
4. Use the tabs to switch between daily snapshot changes, local enrichment gaps, and failed or missed records.

This top-level refresh button is for Movie IDs. Use the export cards in **Ingestion & exports** to refresh other export types.

## 4. Browse and Inspect the Catalog

![Catalog search and filters](screenshots/02-catalog-explorer-and-detail.png)

### Find a title

1. Open **Movie & TV catalog**.
2. Choose **All titles**, **Movies only**, or **TV Series only**.
3. Search by title (including its original title).
4. Optionally select a genre, sort order, vote floor, taste state, cluster, or **DS eligible only**.
5. Select a row to open the record in the selected-record panel.

Sorting options include Bayesian weighted rating, popularity, vote count, newest release, raw rating, title, and recently fetched.

### Understand filters and ratings

- **DS eligible only** applies the stored quality gate. Adult items, compilation videos, unreleased/low-signal records, synopsis-less records, and noisy Talk Show/News/Reality TV entries may be excluded.
- **Minimum votes** hides titles below the selected threshold.
- **Taste state** filters by saved user signals such as liked, watched, watchlist, disliked, or dismissed.
- **Thematic cluster** filters to titles assigned to a cluster.
- **Weighted rating** blends a title’s TMDB rating with a prior mean to reduce low-vote outliers. The raw TMDB rating and vote count remain visible for context.

### Inspect a selected record

![Selected record details, taste controls, and catalog features](screenshots/04-selected-record-details.png)

The detail panel can show a title’s overview, tagline, release/runtime data, ratings, DS gate or cluster, genres, keywords, key crew, cast, production companies, streaming availability, certifications, TMDB graph neighbors, and raw TMDB JSON.

![Key crew, cast, and TMDB graph neighbors for a selected title](screenshots/05-record-credits-and-neighbors.png)

The **Taste Bar** records local signals:

- **Like** and **Dislike** express positive or negative preference.
- **Watched** and **Watchlist** can be toggled on or off.
- **Dismiss** hides an individual title without treating it as a dislike of its broader theme.

Signals are timestamped in `interaction_events` and contribute to the local taste profile. Selecting a row does not record a taste signal; you must click a Taste Bar control.

The **Explore hybrid similar titles** action opens the Similar to Selected scenario using that title as the seed.

## 5. Import a CineScope Backup and Build a Taste Profile

![CineScope backup upload and library hydration controls](screenshots/07-cinescope-backup-import.png)

### Import a backup

1. Open **CineScope user**.
2. Select **Upload backup JSON** and choose a CineScope export.
3. Wait for the import summary and profile to refresh.
4. If titles are missing from the enriched catalog, select **Hydrate missing titles**.

The dashboard supports modern and legacy backup formats. The upload is handled by the local dashboard; the request limit is 32 MB.

The importer can read Movie/TV library state, watched dates and ratings, reactions, TV progress, favorite people, saved universes/franchises, search history, and discovery preferences. Importing the same backup is designed to be idempotent.

Adult content is filtered from the recommendation/catalog workflow even if a backup preference allows it. Synthetic universe/franchise entries are stored separately from TMDB media records.

**Privacy:** a CineScope backup can reveal viewing history and preferences. Keep it local and never add it to a public repository or issue attachment.

### What the profile contains

The profile combines imported library state with dashboard interactions. It can use:

- Watched, watchlist, liked, disliked, dropped, and dismissed signals
- User ratings and reactions
- TV completion, bingeing, stalled, or dropped progress
- Favorite or disliked people
- Saved universes/franchises
- Preferred genres and languages
- Recent CineScope search history

The profile groups positive examples into multiple taste clusters rather than representing a user with one genre vector. The expanded profile view also shows favorite artists, universes, TV progress, and language preferences.

## 6. Explore the Cluster Galaxy

The cluster view displays every active, non-adult movie and TV title in a persisted 3D projection. A WebGL2 point renderer draws the complete projection on the GPU; there is no display sampling limit. The feature space combines synopsis/review text, genres and genre pairs, keywords, creators, cast, collections, networks, language, era, and quality/popularity signals.

### Run or change a clustering job

1. Choose **HDBSCAN** or **K-Means**.
2. Choose a granularity preset.
3. Optionally turn on **Highlight my library** to distinguish watched and watchlist items.
4. Select **Recompute all titles** and wait for the projection to finish.

HDBSCAN finds density-based groups and can leave noise/outliers; for catalogs above 30,000 records, it uses MiniBatch K-Means to keep clustering scalable. K-Means partitions the feature space into a chosen number of groups. The granularity presets map to these settings:

| Preset | HDBSCAN minimum cluster size | K-Means cluster count |
|---|---:|---:|
| Fine | 14 | 18 |
| Balanced | 22 | 14 |
| Broad | 35 | 10 |

Recomputing is CPU/memory-intensive on larger catalogs and writes a new cluster run and assignments to SQLite. The projection uses UMAP on smaller catalogs and a scalable SVD projection on larger catalogs, while retaining every title. It is separate from running recommendations.

### Explore the map

- Each point represents a catalog title positioned in the 3D projection.
- Drag to orbit, scroll to zoom, and use **Reset view** to restore the camera.
- Hover a point for its title context; click it to inspect the record.
- Click a cluster pill to focus the selected cluster.
- Use the media selector to filter the displayed points; recomputing always includes both movies and TV.
- The legend marks watched items in gold and watchlist items in crimson when library highlighting is enabled.

New catalog inserts, updates, or removals mark the projection stale. After ingestion finishes, CineScope automatically recomputes the full-catalog projection in the background; the galaxy status shows when a refresh is queued or running.

## 7. Use the Recommender Lab

The recommender does not require a freshly computed UMAP map. It builds or reuses local catalog features as needed. Its first request on a large catalog can take longer while the feature space is built and cached.

At the top of the panel, choose whether recommendations should include **Movies & TV**, **Movies only**, or **TV Series only**. Select one of the scenario tabs:

![Semantic search results for a sample catalog query](screenshots/06-recommender-lab-vibe.png)

### A. Personal Picks (Discover)

1. Import a CineScope backup and hydrate missing titles, or record taste signals in the catalog.
2. Open **Personal Picks (Discover)**.
3. Choose a media scope.
4. Review the ranked cards, match explanation, weighted rating, and provider information where available.
5. Select a card to inspect that title.

Discover excludes already-watched, watchlist, dismissed, disliked, and dropped titles where appropriate. It combines similarity to taste clusters with genre and language affinity, quality, favorite people, saved-universe and TMDB graph signals, and search intent. A diversity step avoids returning many near-duplicates or titles from one collection.

With little user history, the recommender has a content/quality/language fallback. More meaningful personalization requires useful positive and negative signals.

### B. Themed Recommendation Lanes

This scenario groups suggestions into horizontal recommendation lanes. Each lane is organized around a theme, language, or genre derived from the user's taste clusters. Results include the seed titles or favorite artists that influenced the match.

If there are not enough enriched watched or liked titles to form taste clusters, add more signals or import and hydrate a backup first.

### C. Watchlist Ranking

This scenario scores titles already saved to the user’s watchlist; it is a way to prioritize the queue, not to create a new watchlist. If a saved title has not been enriched yet, hydrate the library before expecting it to appear here.

### D. Similar to Selected

1. Select a Movie or TV Series in the catalog, cluster map, or a recommendation card.
2. Open **Similar to Selected** (or use **Explore hybrid similar titles** in the detail panel).
3. Choose the recommendation media scope.
4. Optionally enable **Include same franchise/collection**.
5. Select a result to inspect it or use it as another seed.

This hybrid content-based score combines dense feature similarity, genre/keyword overlap, shared directors/creators and cast, TMDB recommendation/similarity edges, and quality/language signals. The collection toggle controls whether same-collection candidates are allowed. Match percentages are relative ranking indicators, not calibrated probabilities.

### E. Semantic Search

1. Select **Semantic Search**.
2. Describe a theme or mood in the search box, for example `time loop mystery` or `hopeful science fiction about found family`.
3. Select **Search** or press Enter.
4. Browse the returned cards and explanations.

The search compares the query with local synopsis text and thematic keywords, with genre/title matches and rating quality contributing to ranking. It is a local content-search feature, not a chat/LLM prompt, and does not require a user profile. Terms absent from the local catalog text may produce few matches.

When opening the semantic search tab, the UI starts with an example query. Replace it with a query for another theme and run the search again.

## 8. Ingestion and Daily Exports

![Ingestion scope, pacing, error policy, and start/stop controls](screenshots/03-ingestion-pipeline-controls.png)

### Enrich the catalog

1. Confirm the TMDB token is available to the Python process.
2. Choose a target:
   - All TV & Movies
   - All Movies
   - All TV Series
   - CineScope Library missing titles
   - Retry failed records
3. Choose request pacing: 5 requests/sec (conservative), 15 requests/sec (standard), or 25 requests/sec (high).
4. Choose **Skip & log failed** or **Pause on first error**.
5. Select **Start extraction**. Progress and current status appear in the overview and pipeline panel.
6. Select **Stop extraction** to stop after the in-flight request; a later run skips already fetched titles.

The runner prioritizes by popularity, uses retries/backoff for temporary and rate-limit failures, records failures for recovery, and skips compilation-video entries by default where supported. Respect TMDB’s current terms and rate limits.

### Synchronize the seven TMDB exports

![Seven TMDB export inventories and per-export refresh controls](screenshots/09-tmdb-exports.png)

The daily export hub tracks:

1. Movies
2. TV Series
3. People
4. Collections
5. TV Networks
6. Keywords
7. Production Companies

Use **Refresh snapshot** on an individual card to refresh that inventory, or **Sync all 7 daily exports** to refresh the whole hub. These exports update ID inventories; full metadata enrichment is performed for Movies and TV Series.

### Recovery and database checks

- **Retry failed** retries eligible failed Movie/TV requests.
- **Inspect missed / failed** opens the recovery list for failed records and unhydrated library titles.
- **Verify & heal DB** checks SQLite integrity and recovers safe stranded/phantom ingestion states.

These controls may update the local database and pipeline state.

## 9. Snapshot Changes, Run Logs, and Data Tables

### Snapshot and enrichment changes

The **Review changes** dialog has three scopes:

- **Daily snapshots:** newly listed and removed Movie IDs between snapshots
- **Local enrichment:** IDs in the active export that have not been enriched, plus locally stored IDs no longer present in the export
- **Failed & missed:** retryable failed records and unhydrated CineScope library titles

Search by title or TMDB ID, switch change categories, and page through results. Daily ID exports can contain adult records; the dashboard’s catalog/recommendation adult filters still apply separately.

### Run logs

The Run Logs panel filters operations by type and status. Select a run to inspect its summary and timestamped log. Operation types include export sync, TMDB enrichment, library hydration, failed retries, CineScope imports, clustering, and integrity checks.

Logs are useful for diagnosis but can contain TMDB IDs, failure reasons, and operation timestamps. Keep local logs out of public commits.

### Data tables

The Data Tables panel lists the local SQLite tables and live row counts. The schema includes normalized catalog and relationship tables, user library/profile tables, interaction events, cluster runs/assignments, export snapshots, inventories, and pipeline state.

## 10. Common Workflows

### Get a personalized discovery list

1. Upload a CineScope backup.
2. Hydrate missing library titles if needed.
3. Add a few **Like**, **Dislike**, or **Watched** signals to known titles in the catalog.
4. Open **Personal Picks (Discover)**.
5. Choose a Movie/TV scope and review recommendations with their explanations.

### Find titles similar to a known movie or series

1. Search for the seed in the catalog.
2. Select its row.
3. Select **Explore hybrid similar titles** in the record panel.
4. Optionally include its franchise/collection, then compare the explanation on each result.

### Search by mood or theme without importing a profile

1. Open **Semantic Search**.
2. Enter a short descriptive query such as `time loop mystery`.
3. Submit the search and inspect the matching titles.

### Refresh catalog data

1. Fetch today’s Movie IDs from the Overview, or refresh individual export cards.
2. Review new and removed IDs.
3. Choose a suitable extraction scope and pacing.
4. Start enrichment and monitor Run Logs for failures.
5. Retry failed records after checking the cause.

## 11. Troubleshooting

| Symptom | What to check |
|---|---|
| Enrichment reports missing token | Set `TMDB_ACCESS_TOKEN` in the environment or configure the env file before starting the dashboard |
| Similar scenario asks for a seed | Select a catalog/cluster/recommendation title first |
| Watchlist scenario is empty | Confirm the backup contains watchlist titles and hydrate missing titles |
| Themed lanes report insufficient taste data | Import and hydrate watched or liked titles so taste clusters can be formed |
| Semantic search returns few or no results | Try different descriptive terms represented in the local synopsis and keyword corpus |
| Cluster map is unavailable | Wait for the initial full-catalog projection, or select **Recompute all titles**; recommendations can still be used independently |
| 3D galaxy reports WebGL2 unavailable | Open the dashboard in a browser with WebGL2 enabled; recommendations and catalog browsing remain available |
| A first recommendation request takes time | The local feature space may be building; the process caches it for later requests |
| Export snapshot is not from today | TMDB may not have published today’s export yet; refresh again when it is available |

## 12. Local Verification

Run the test suite from `recommender-clustering`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
