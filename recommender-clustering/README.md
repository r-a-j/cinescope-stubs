# Recommender Clustering

Local research workspace for a shared movie catalog and per-user taste signals. Catalog ingestion writes to SQLite; user events remain modeled separately and local to each user.

## Domain rules

- A media identity is `(media_type, tmdb_id)` because movie and TV IDs occupy separate namespaces.
- Catalog metadata is retained indefinitely under the project's TMDB agreement; it is not user-library state.
- User actions are separate immutable events. Saving, watching, liking, disliking, and dismissing are not interchangeable labels.
- Model-specific signal weights belong to a versioned model, not to the captured event.
- Every catalog record retains the full response plus normalized feature tables and its fetch timestamp.
- The ingestion command defaults to 10 records, paces requests at 5 per second, retries transient failures and 429 responses, and resumes past successful/not-found records.
- SQLite files and the supplied TMDB ID export are ignored by Git.

## Python environment

From this directory, create and activate the project virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

In VS Code, select `.venv\Scripts\python.exe` with **Python: Select Interpreter**. The current project uses only Python's standard library, so no `pip install` step is needed.

## Ingest a small pilot

The script reads `TMDB_ACCESS_TOKEN` from the process environment or the sibling `cinescope/cinescope-api/.env.local`. It never prints the token. From this directory:

```powershell
python -m recommender_clustering.tmdb_ingest --limit 10
```

By default, the database is written to `data/catalog.sqlite3`. Increase scope intentionally with `--limit N`; `--all` opts into processing the full export. Use `--database` for a separate pilot database.

The client uses TMDB's movie details endpoint with appended credits, keywords, release dates, and external IDs. It does not download image files or call the Cinescope end-user proxy.

## Local dashboard

Start the interactive catalog explorer from this directory:

```powershell
python -m recommender_clustering.dashboard
```

Open `http://127.0.0.1:8000`. The dashboard reads `data/pilot.sqlite3` by default, listens only on localhost, and makes catalog/detail queries read-only. It includes title search, genre filters, sorting, feature/credit inspection, raw-response viewing, table counts, and ingestion status. Its optional **Enrich next batch** control can request up to 100 records; the token stays in the Python process and is never sent to the browser. The UI is local HTML/CSS/JavaScript with no external packages, CDNs, or extension dependencies.

The dashboard's top progress bar counts IDs in the active export against enriched movie records in SQLite. Use **Fetch today's IDs** to download and validate the daily TMDB movie export. The first refresh also downloads yesterday's snapshot so the dashboard can report newly listed and removed IDs; later refreshes compare the two latest daily snapshots. The active inventory and export path are stored in SQLite, and the downloaded snapshots are kept under `data/exports/` (already Git-ignored). Newly listed IDs increase the total and remaining count; metadata enrichment remains a separate, manually started batch.

Use **Review changes** for a searchable, paginated comparison view. **Daily snapshots** shows IDs newly listed or removed since the previous export, with export titles when available. **Local enrichment** separates IDs present in the active export but not yet enriched from enriched catalog records absent from that export. The view requests one page at a time, so large enrichment gaps do not load into the browser at once.

Movies absent from a newer full TMDB ID snapshot are retained in `media_catalog` and marked inactive with `tmdb_active = 0` and `inactive_since`; they are not hard-deleted. If an ID reappears in a later snapshot, the record is marked active again. This flag represents membership in the latest ID export, separately from the movie's TMDB release/status field.

The standalone dashboard includes local copies of the CineScope app's logo, favicon, and Inter/Bebas Neue fonts from `cinescope/cinescope/src/assets`, with the app's OLED-black, red, and gold palette.

Use `--database PATH` to inspect another SQLite catalog, or `--port PORT` if the default port is busy.

## Verify

Run the unit tests from this directory:

```powershell
python -m unittest discover -s tests -v
```
