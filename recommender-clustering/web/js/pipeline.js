// ==========================================
// 7 DAILY EXPORTS HUB & INGESTION PIPELINE
// ==========================================
async function loadExportsHub() {
  if (!elements.exportsHubGrid || !state.phase2ApiAvailable) return;
  try {
    const payload = await requestJson('/api/exports', { silent: true });
    const isRunning = payload.refresh?.status === 'running';
    const activeKind = payload.refresh?.exportKind;
    const phase = payload.refresh?.phase || 'importing';
    const currentKind = payload.refresh?.currentKind;
    const currentLabel = payload.refresh?.currentLabel;
    const completedCount = payload.refresh?.completedCount || 0;
    const totalCount = payload.refresh?.totalCount || 7;
    if (elements.syncAllExportsBtn) {
      elements.syncAllExportsBtn.disabled = isRunning || state.ingestionRunning;
      const stepNum = Math.min(totalCount, completedCount + 1);
      elements.syncAllExportsBtn.textContent =
        isRunning && activeKind === 'all_entities'
          ? currentLabel
            ? `${phase === 'preflight' ? 'Downloading' : 'Importing'} ${stepNum}/${totalCount}: ${currentLabel}…`
            : 'Syncing all 7 exports…'
          : 'Sync all 7 daily exports ↻';
    }
    if (elements.exportsSyncProgress) {
      elements.exportsSyncProgress.hidden = !isRunning;
      if (isRunning) {
        const stepNum = Math.min(totalCount, completedCount + 1);
        let pct = 0;
        if (activeKind === 'all_entities') {
          const base = phase === 'importing' ? 50 : 0;
          pct = Math.min(99, Math.round(base + (completedCount / totalCount) * 50));
        } else {
          pct = phase === 'importing' ? 55 : 20;
        }
        if (elements.exportsSyncBar) elements.exportsSyncBar.value = pct;
        if (elements.exportsSyncPercent) elements.exportsSyncPercent.textContent = `${pct}%`;
        if (elements.exportsSyncPhaseLabel) {
          const verb =
            phase === 'preflight'
              ? 'Stage 1/2 · Downloading & validating'
              : activeKind === 'all_entities'
                ? 'Stage 2/2 · Importing into SQLite'
                : 'Syncing snapshot';
          elements.exportsSyncPhaseLabel.textContent = currentLabel
            ? `${verb} (${stepNum}/${totalCount}): ${currentLabel}…`
            : `${verb}…`;
        }
      }
    }
    elements.exportsHubGrid.replaceChildren();
    const exportsList = payload.exports || [];
    for (let idx = 0; idx < exportsList.length; idx++) {
      const exp = exportsList[idx];
      const thisRunning =
        isRunning &&
        (activeKind === exp.exportKind ||
          (activeKind === 'all_entities' && currentKind === exp.exportKind));
      const syncedInAll =
        isRunning && activeKind === 'all_entities' && idx < completedCount;
      const queuedInAll =
        isRunning &&
        activeKind === 'all_entities' &&
        !thisRunning &&
        !syncedInAll;
      const card = node('div', thisRunning ? 'export-kind-card is-syncing' : 'export-kind-card');
      const top = node('div', 'export-kind-top');
      top.append(
        node('strong', '', exp.label),
        node('span', 'export-kind-rows', `${formatNumber(exp.dbRows)} rows`)
      );
      const snapLabel = exp.snapshotDate
        ? `Snapshot: ${exp.snapshotDate}`
        : exp.localFile
          ? `Snapshot: ${exp.localFile}`
          : `${exp.prefix}_MM_DD_YYYY.json.gz`;
      const meta = node('div', 'export-kind-meta', snapLabel);
      if (exp.localFile) {
        meta.title = exp.localFile;
      }
      const btn = node(
        'button',
        'export-sync-link',
        thisRunning
          ? phase === 'preflight'
            ? 'Downloading…'
            : 'Importing…'
          : syncedInAll
            ? phase === 'preflight'
              ? 'Validated ✓'
              : 'Synced ✓'
            : queuedInAll
              ? 'Queued in batch…'
              : exp.localFile
                ? 'Refresh snapshot ↻'
                : 'Download & sync ↓'
      );
      btn.type = 'button';
      btn.disabled = isRunning || state.ingestionRunning;
      btn.addEventListener('click', () => triggerExportKindSync(exp.exportKind, btn));
      card.append(top, meta, btn);
      elements.exportsHubGrid.append(card);
    }
  } catch {
    // Ignore if server process has not been restarted yet
  }
}

async function triggerExportKindSync(exportKind, clickedBtn = null) {
  showNotice('');
  if (clickedBtn) {
    clickedBtn.disabled = true;
    clickedBtn.textContent = 'Starting sync…';
  }
  try {
    await requestJson('/api/exports/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ exportKind }),
      busyLabel: `Syncing ${exportKind} export…`
    });
    await Promise.all([
      loadOverview(true),
      refreshExport(true),
      loadExportsHub(),
      loadRunLogs(true)
    ]);
  } catch (error) {
    showNotice(error.message);
    if (clickedBtn) clickedBtn.disabled = false;
  }
}

const MINING_MODE_LABELS = {
  backfill_raw_payloads: 'Raw JSON Backfill',
  reindex_raw_payloads: 'Local Raw JSON Re-Index',
  deep_pages: 'Deep Pages 2-5 (Lists/Reviews/Recs)',
  sync_imdb: 'IMDb Public Ratings Sync',
  mine_wikidata: 'Wikidata Awards & External IDs',
  mine_collections: 'Collections Metadata Mining',
  mine_people: 'People Biographies Mining',
  mine_tv_seasons: 'TV Seasons & Episodes Mining',
  compute_momentum: 'Daily Popularity Momentum'
};

async function loadMiningHub(silent = true) {
  if (!elements.miningHubGrid || !state.phase2ApiAvailable) return;
  try {
    const m = await requestJson('/api/mining/overview', { silent });
    const raw = m.rawPayloads || {};
    const arch = m.normalizedArchives || {};
    const dp = m.deepPages || {};
    const imdb = m.imdbRatings || {};
    const wd = m.wikidata || {};
    const col = m.collections || {};
    const ppl = m.people || {};
    const tv = m.tvSeasons || {};
    const mom = m.popularityMomentum || {};

    const cardsSpec = [
      {
        preset: 'backfill_raw_payloads',
        tag: 'TMDB · RESUMABLE',
        title: 'Raw JSON Archive',
        stat: `${formatNumber(raw.stored || 0)} / ${formatNumber(m.catalogTotal || 0)} (${raw.percent || 0}%)`,
        sub: `${formatNumber(raw.missing || 0)} titles missing raw JSON`,
        btn: raw.missing > 0 ? 'Resume backfill ↗' : 'Refresh all ↗',
        overridePreset: raw.missing > 0 ? 'backfill_raw_payloads' : 'refresh_all_raw_payloads'
      },
      {
        preset: 'reindex_raw_payloads',
        tag: 'LOCAL · 0 API CALLS',
        title: 'Index Raw JSON Archives',
        stat: `${formatNumber(arch.mediaLists || 0)} list links · ${formatNumber(arch.translations || 0)} translations`,
        sub: `${formatNumber(arch.images || 0)} images · smart DS & aggregate credits`,
        btn: 'Run local re-index ↗'
      },
      {
        preset: 'deep_pages',
        tag: 'TMDB · RESUMABLE',
        title: 'Deep Pages (2-5)',
        stat: `${formatNumber(dp.completedTitles || 0)} titles scanned`,
        sub: `${formatNumber(arch.uniqueLists || 0)} curated lists · extra reviews & recs`,
        btn: 'Start / Resume ↗'
      },
      {
        preset: 'sync_imdb',
        tag: 'FREE TSV · OFFLINE JOIN',
        title: 'IMDb Public Ratings',
        stat: `${formatNumber(imdb.stored || 0)} IMDb ratings matched`,
        sub: 'Blends IMDb votes & upgrades ds_eligible',
        btn: 'Sync IMDb TSV ↗'
      },
      {
        preset: 'mine_wikidata',
        tag: 'WIKIDATA · 50/REQ',
        title: 'Wikidata Awards & IDs',
        stat: `${formatNumber(wd.stored || 0)} Q-IDs enriched`,
        sub: 'Oscars/awards, movements, RT & Letterboxd IDs',
        btn: 'Start / Resume ↗'
      },
      {
        preset: 'mine_collections',
        tag: 'TMDB · ~10K TOTAL',
        title: 'Collection Details',
        stat: `${formatNumber(col.enriched || 0)} / ${formatNumber(col.total || 0)} (${col.percent || 0}%)`,
        sub: 'Full franchise overviews & ordered parts',
        btn: 'Start / Resume ↗'
      },
      {
        preset: 'mine_tv_seasons',
        tag: 'TMDB · RESUMABLE',
        title: 'TV Seasons & Episodes',
        stat: `${formatNumber(tv.seasons || 0)} seasons · ${formatNumber(tv.episodes || 0)} episodes`,
        sub: 'Episode ratings, air dates & guest stars',
        btn: 'Start / Resume ↗'
      },
      {
        preset: 'mine_people',
        tag: 'TMDB · RESUMABLE',
        title: 'People Biographies',
        stat: `${formatNumber(ppl.enriched || 0)} / ${formatNumber(ppl.total || 0)} enriched`,
        sub: 'Favorites first, then top credited artists',
        btn: 'Start / Resume ↗'
      },
      {
        preset: 'compute_momentum',
        tag: 'LOCAL · 0 API CALLS',
        title: 'Popularity Momentum',
        stat: `${formatNumber(mom.tracked || 0)} titles tracked`,
        sub: mom.latestDate ? `Latest diff: ${mom.latestDate}` : 'Diffs local daily export snapshots',
        btn: 'Compute velocity ↗'
      }
    ];

    elements.miningHubGrid.replaceChildren();
    for (const spec of cardsSpec) {
      const category = spec.tag.startsWith('LOCAL')
        ? 'local'
        : spec.tag.startsWith('TMDB')
          ? 'tmdb'
          : 'external';
      const card = node('div', `mining-card mining-card-${category}`);
      const head = node('div', 'mining-card-head');
      head.append(
        node('strong', '', spec.title),
        node('span', `mining-tag mining-tag-${category}`, spec.tag)
      );
      const stat = node('div', 'mining-stat', spec.stat);
      const sub = node('small', 'mining-sub', spec.sub);
      const btn = node('button', 'secondary-button mini-btn mining-start-btn', spec.btn);
      btn.type = 'button';
      btn.disabled = state.ingestionRunning || state.exportRefreshRunning;
      btn.addEventListener('click', () => {
        const targetPreset = spec.overridePreset || spec.preset;
        if (elements.batchPreset) elements.batchPreset.value = targetPreset;
        startBatch();
      });
      card.append(head, stat, sub, btn);
      elements.miningHubGrid.append(card);
    }
  } catch {
    // Keep last rendered state on transient failure
  }
}

function renderIngestion(run, statuses, currentRecord, recentErrors) {
  const status = run.status || 'idle';
  elements.ingestionStatus.textContent = status.toUpperCase();
  elements.ingestionStatus.className = `status-badge ${status}`;
  state.ingestionStatus = status;
  state.ingestionRunning = status === 'running' || status === 'stopping';
  updateOperationButtons();
  updateActiveProgressTracks(run);
  elements.ingestionActivity.hidden = !state.ingestionRunning;
  if (state.ingestionRunning) {
    const currentId = run.currentId || (currentRecord && currentRecord.tmdb_id);
    const currentTitle = currentRecord && currentRecord.title;
    elements.ingestionActivityLabel.textContent =
      status === 'stopping' ? 'STOPPING' : 'EXTRACTION IN PROGRESS';
    const mtypeTag = (run.mediaType || 'movie').toUpperCase();
    const formattedTitle =
      currentTitle && currentTitle !== `TMDB #${currentId}`
        ? `${currentTitle} · ${mtypeTag} #${currentId}`
        : currentId
          ? `${mtypeTag} #${currentId}`
          : 'Preparing next TMDB request';
    elements.ingestionActivityDetail.textContent =
      `${formattedTitle} · ${formatNumber(run.stored)} stored this run`;
  }
  const scopeTag =
    run.targetMediaType === 'all'
      ? `ALL TV & MOVIES · ${(run.mediaType || 'tv').toUpperCase()}`
      : (run.mediaType || 'movie').toUpperCase();
  const stratNote =
    run.mode === 'hydrate_library'
      ? ' (CineScope User Library)'
      : run.mode === 'retry_failed'
        ? ' (Retrying Failed Records)'
        : MINING_MODE_LABELS[run.mode]
          ? ` (${MINING_MODE_LABELS[run.mode]})`
          : run.strategy === 'popularity'
            ? ` (${scopeTag} Popularity DESC)`
            : '';
  elements.ingestionSummary.textContent =
    status === 'running'
      ? run.target === null
        ? `Continuous extraction running${stratNote}`
        : `Enriching batch of ${formatNumber(run.target)} records${stratNote}`
      : status === 'stopping'
        ? 'Waiting for the current request to finish safely'
        : status === 'completed'
          ? run.processed === 0
            ? 'All eligible titles in this scope are already enriched'
            : `Extraction complete · stored ${formatNumber(run.stored)} this run`
          : status === 'warning'
            ? `Completed with ${formatNumber(run.failed || 0)} failed · stored ${formatNumber(run.stored)} this run`
            : status === 'stopped'
              ? `Extraction stopped safely · stored ${formatNumber(run.stored)} this run`
              : status === 'failed'
                ? 'Extraction stopped after an error'
                : 'No extraction running';

  const statusParts = [
    `Fetched ${formatNumber(statuses.fetched)}`,
    `not found ${formatNumber(statuses.not_found)}`,
    `failed ${formatNumber(statuses.failed)}`,
    `rejected ${formatNumber(statuses.rejected)}`
  ];
  if (statuses.fetching) statusParts.push(`in-flight ${formatNumber(statuses.fetching)}`);

  elements.ingestionDetail.textContent = run.error
    ? run.error
    : state.ingestionRunning
      ? `Attempted ${formatNumber(run.processed)} · stored ${formatNumber(run.stored)} · not found ${formatNumber(run.notFound)} this run`
      : statusParts.join(' · ');

  elements.metadataStage.classList.toggle('stage-done', (statuses.fetched || 0) > 0);
  elements.metadataStageNote.textContent =
    status === 'running'
      ? `Running at ${run.requestsPerSecond || 5} req/s`
      : `${formatNumber(statuses.fetched)} records enriched`;

  elements.ingestionErrorList.replaceChildren();
  for (const error of recentErrors) {
    const item = node(
      'li',
      '',
      `${error.occurred_at} · ${error.tmdb_id ? `TMDB #${error.tmdb_id}` : 'Run'} · ${error.message}`
    );
    elements.ingestionErrorList.append(item);
  }
  elements.ingestionErrors.hidden = recentErrors.length === 0;
}

function updateOperationButtons() {
  elements.runBatch.disabled = state.ingestionRunning || state.exportRefreshRunning;
  elements.stopBatch.disabled =
    state.ingestionStatus !== 'running' || state.exportRefreshRunning;
  if (elements.bannerStopBtn) {
    elements.bannerStopBtn.disabled = state.ingestionStatus !== 'running';
  }
  elements.refreshExport.disabled = state.ingestionRunning || state.exportRefreshRunning;
  if (elements.clearBackupBtn && !elements.clearBackupBtn.hidden) {
    elements.clearBackupBtn.disabled = state.ingestionRunning;
  }
  if (elements.retryFailedBtn && state.lastFailedCount !== undefined) {
    elements.retryFailedBtn.disabled =
      state.ingestionRunning || state.exportRefreshRunning || state.lastFailedCount === 0;
  }
  if (elements.miningHubGrid) {
    for (const btn of elements.miningHubGrid.querySelectorAll('.mining-start-btn')) {
      btn.disabled = state.ingestionRunning || state.exportRefreshRunning;
    }
  }
}

async function refreshDashboard(force = false) {
  if (elements.refreshButton) elements.refreshButton.classList.add('spinning');
  try {
    // Stage 1: Paint fast SQLite catalog & overview panels immediately
    await Promise.all([
      loadOverview(false, force),
      loadTables(),
      loadGenres(),
      loadMovies(),
      refreshIngestion(true),
      refreshExport(true)
    ]);

    // Stage 2: Load user profile first so hasActiveBackup is known and SVD builds at most once
    await loadUserProfile(false);
    await Promise.all([
      loadRecommenderView(),
      loadClusters(true),
      loadExportsHub(),
      loadMiningHub(true),
      loadDiagnostics(true),
      loadRunLogs(true)
    ]);
  } catch (error) {
    showNotice(error.message);
  } finally {
    if (elements.refreshButton) elements.refreshButton.classList.remove('spinning');
  }
}

async function loadDiagnostics(silent = true) {
  if (!elements.integritySummary || !state.phase2ApiAvailable) return;
  try {
    const d = await requestJson('/api/diagnostics', { silent });
    const failedTotal = d.failedRetryable || 0;
    state.lastFailedCount = failedTotal;
    if (elements.retryFailedBtn) {
      elements.retryFailedBtn.textContent = `Retry failed (${formatNumber(failedTotal)}) ↻`;
      elements.retryFailedBtn.disabled =
        state.ingestionRunning || state.exportRefreshRunning || failedTotal === 0;
    }
    const bits = [
      d.sqliteQuickCheckOk && d.foreignKeyViolations === 0 ? 'SQLite WAL & FK OK' : 'SQLite check warning',
      `${formatNumber(failedTotal)} retryable failed`,
      `${formatNumber((d.libraryPending || 0) + (d.libraryFailed || 0))} library pending/failed`
    ];
    if (d.libraryUnavailableOnTmdb > 0) {
      bits.push(`${formatNumber(d.libraryUnavailableOnTmdb)} 404/rejected on TMDB`);
    }
    if (d.strandedFetching > 0 || d.phantomFetched > 0 || d.unindexedCatalog > 0) {
      bits.push(
        `Heal needed (${d.strandedFetching} stranded · ${d.phantomFetched} phantom · ${d.unindexedCatalog} unindexed)`
      );
    }
    elements.integritySummary.textContent = bits.join(' · ');
    renderHealProgress(d.healStatus);
  } catch {
    // Ignore on pre-restart server process
  }
}

let healPollTimer = null;

function renderHealProgress(healStatus) {
  if (!elements.healProgressWrap) return;
  const isRunning = healStatus && healStatus.status === 'running';
  elements.healProgressWrap.hidden = !isRunning;
  if (elements.healDbBtn) {
    elements.healDbBtn.disabled = isRunning;
    elements.healDbBtn.textContent = isRunning ? 'Verifying…' : 'Verify & heal DB ✓';
  }
  if (!isRunning) return;
  const pct = healStatus.percent || 0;
  const stepPrefix = healStatus.step ? `Step ${healStatus.step}/${healStatus.totalSteps || 6} · ` : '';
  if (elements.healProgressLabel) {
    elements.healProgressLabel.textContent = `${stepPrefix}${healStatus.label || 'Verifying SQLite catalog…'}`;
  }
  if (elements.healProgressPercent) elements.healProgressPercent.textContent = `${pct}%`;
  if (elements.healProgressBar) elements.healProgressBar.value = pct;
}

function estimateHealDuration(totalTitles) {
  if (totalTitles >= 1_000_000) return '~5–10 minutes';
  if (totalTitles >= 300_000) return '~2–5 minutes';
  if (totalTitles >= 50_000) return '~30–90 seconds';
  return '~5–15 seconds';
}

function openHealConfirmDialog() {
  if (!elements.healConfirmDialog) {
    void triggerDatabaseHeal();
    return;
  }
  const count = state.totalCatalogTitles || 0;
  if (elements.healEstimateTime) {
    elements.healEstimateTime.textContent = estimateHealDuration(count);
  }
  if (elements.healEstimateNote) {
    elements.healEstimateNote.textContent = count > 0
      ? `Based on ${formatNumber(count)} enriched titles in SQLite. Runs in the background — you can continue browsing.`
      : 'Runs in the background — you can continue browsing while it completes.';
  }
  elements.healConfirmDialog.showModal();
}

async function triggerDatabaseHeal() {
  if (!elements.healDbBtn) return;
  elements.healDbBtn.disabled = true;
  elements.healDbBtn.textContent = 'Starting…';
  showNotice('');
  try {
    const initial = await requestJson('/api/diagnostics/heal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ async: true }),
      busyLabel: 'Starting SQLite catalog verification…'
    });
    renderHealProgress(initial);

    if (healPollTimer) window.clearTimeout(healPollTimer);
    const pollHeal = async () => {
      try {
        const d = await requestJson('/api/diagnostics', { silent: true });
        const hs = d.healStatus || {};
        renderHealProgress(hs);
        if (hs.status === 'running') {
          healPollTimer = window.setTimeout(pollHeal, 900);
          return;
        }
        if (hs.status === 'failed') {
          showNotice(`Integrity check failed: ${hs.error || 'Unknown error'}`);
          return;
        }
        if (hs.status === 'completed' && hs.result) {
          const h = hs.result.healed || {};
          const diag = hs.result.diagnostics || d;
          showNotice(
            `Database verified (${diag.sqliteQuickCheckOk ? 'SQLite OK' : 'Warning'}): reset ${h.strandedReset || 0} stranded fetches, healed ${h.backfilledFetchedState || 0} unindexed & ${h.phantomFetchedCleared || 0} phantom states. ${diag.failedRetryable || 0} retryable failed records.`
          );
          await Promise.all([
            loadOverview(true, true),
            loadDiagnostics(true),
            loadTables(),
            loadUserProfile(false),
            loadRunLogs(true)
          ]);
        }
      } catch (err) {
        showNotice(`Integrity check failed: ${err.message}`);
      }
    };
    healPollTimer = window.setTimeout(pollHeal, 600);
  } catch (err) {
    showNotice(`Integrity check failed: ${err.message}`);
    elements.healDbBtn.disabled = false;
    elements.healDbBtn.textContent = 'Verify & heal DB ✓';
  }
}

async function startRetryFailed() {
  if (elements.retryFailedBtn) elements.retryFailedBtn.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: 'retry_failed',
        all: true,
        requestsPerSecond: Number(elements.rpsSelect?.value || 10),
        stopOnError: false
      }),
      busyLabel: 'Starting failed-record recovery…'
    });
    await Promise.all([refreshIngestion(), loadRunLogs(true)]);
  } catch (err) {
    showNotice(err.message);
    loadDiagnostics(true).catch(() => {});
  }
}

async function openRecoveryInspector() {
  state.changeScope = 'recovery';
  state.changeKind = (state.lastFailedCount || 0) > 0 ? 'failed_records' : 'missing_library';
  state.changePage = 1;
  state.changeQuery = '';
  elements.changesSearch.value = '';
  showNotice('');
  renderChangeTabs();
  elements.changesDialog.showModal();
  try {
    await loadChanges();
  } catch (error) {
    renderChangeError(error);
  }
}

// ==========================================
// PERSISTENT RUN LOGS & DIAGNOSTICS VIEWER
// ==========================================
const RUN_TYPE_LABELS = {
  export_sync: 'EXPORT SYNC',
  tmdb_enrichment: 'TMDB ENRICHMENT',
  library_hydration: 'LIBRARY HYDRATION',
  retry_failed: 'FAILED RETRY',
  raw_payload_backfill: 'RAW JSON BACKFILL',
  local_reindex: 'LOCAL RE-INDEX',
  deep_pages: 'DEEP PAGES 2-5',
  imdb_sync: 'IMDB RATINGS',
  wikidata_mining: 'WIKIDATA AWARDS',
  collection_mining: 'COLLECTIONS',
  people_mining: 'PEOPLE BIOS',
  tv_seasons_mining: 'TV EPISODES',
  momentum_compute: 'MOMENTUM',
  cinescope_import: 'BACKUP IMPORT',
  clustering: 'CLUSTERING',
  diagnostics: 'DB INTEGRITY'
};

function formatDurationMs(ms) {
  if (ms === null || ms === undefined) return 'in progress…';
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;
}

function summarizeRunMetrics(run) {
  const m = run.metrics || {};
  if (run.errorMessage) return `Error: ${run.errorMessage}`;
  if (run.runType === 'export_sync') {
    if (m.exports && typeof m.exports === 'object') {
      const count = Object.keys(m.exports).length;
      return `${count} export${count === 1 ? '' : 's'} verified · active=${m.activeMovieExport || '—'}`;
    }
    if (m.movieRows) {
      return `${formatNumber(m.movieRows)} IDs · +${formatNumber(m.movieAdded)} / -${formatNumber(m.movieRemoved)}`;
    }
    if (m.completedExports) {
      return `Completed ${m.completedExports}/${m.totalExports || 7} exports`;
    }
  }
  if (
    run.runType === 'tmdb_enrichment' ||
    run.runType === 'library_hydration' ||
    run.runType === 'retry_failed' ||
    run.runType === 'raw_payload_backfill' ||
    run.runType === 'local_reindex' ||
    run.runType === 'deep_pages' ||
    run.runType === 'imdb_sync' ||
    run.runType === 'wikidata_mining' ||
    run.runType === 'collection_mining' ||
    run.runType === 'people_mining' ||
    run.runType === 'tv_seasons_mining' ||
    run.runType === 'momentum_compute'
  ) {
    const failBit = m.failed ? ` · failed ${formatNumber(m.failed)}` : '';
    return `Attempted ${formatNumber(m.processed)} · stored ${formatNumber(m.stored)} · 404 ${formatNumber(m.notFound)}${failBit}`;
  }
  if (run.runType === 'diagnostics') {
    return `${m.healthy ? 'SQLite healthy' : 'Repaired anomalies'} · stranded=${m.strandedReset || 0}, retryable=${m.failedRetryable || 0}`;
  }
  if (run.runType === 'cinescope_import') {
    const policyBit = m.adultFilteredCount ? ` · ${m.adultFilteredCount} policy-filtered` : '';
    return `${formatNumber(m.totalLibraryTitles)} titles (${m.moviesCount || 0}M / ${m.tvCount || 0}TV)${policyBit}`;
  }
  if (run.runType === 'clustering') {
    return `${formatNumber(m.clusterCount)} clusters over ${formatNumber(m.itemCount)} items${m.silhouetteScore ? ` · sil ${m.silhouetteScore}` : ''}`;
  }
  return run.logFile || '';
}

async function loadRunLogs(silent = true) {
  if (!elements.runsList || !state.phase2ApiAvailable) return;
  try {
    const params = new URLSearchParams({
      type: state.logsTypeFilter || 'all',
      status: state.logsStatusFilter || 'all',
      limit: '35'
    });
    const payload = await requestJson(`/api/runs?${params}`, {
      silent,
      busyLabel: 'Loading pipeline run logs…'
    });
    const counts = payload.counts || {};
    if (elements.logsDirHint && payload.logsDir) {
      elements.logsDirHint.textContent = `${payload.logsDir}/*.log · ${formatNumber(counts.total || 0)} total runs`;
    }
    if (elements.logsStatusBadge) {
      if ((counts.running || 0) > 0) {
        elements.logsStatusBadge.textContent = `${counts.running} RUNNING`;
        elements.logsStatusBadge.className = 'status-badge running';
      } else if ((counts.failed || 0) > 0) {
        elements.logsStatusBadge.textContent = `${counts.failed} ERRORS · ${counts.completed || 0} OK`;
        elements.logsStatusBadge.className = 'status-badge failed';
      } else {
        elements.logsStatusBadge.textContent = `${counts.completed || 0} COMPLETED`;
        elements.logsStatusBadge.className = 'status-badge completed';
      }
    }

    const runs = payload.runs || [];
    elements.runsList.replaceChildren();
    if (runs.length === 0) {
      elements.runsList.append(
        node(
          'div',
          'empty-inline',
          'No pipeline runs match these filters yet. Start an export sync, TMDB extraction, backup import, or clustering run to generate a .log file.'
        )
      );
      return;
    }

    const hasSelected = runs.some((r) => r.runId === state.selectedRunId);
    if (!state.selectedRunId || !hasSelected) {
      state.selectedRunId = runs[0].runId;
    }

    for (const run of runs) {
      const isSel = run.runId === state.selectedRunId;
      const item = node('button', `run-item-card${isSel ? ' active' : ''}`);
      item.type = 'button';
      item.dataset.runId = run.runId;

      const top = node('div', 'run-item-top');
      top.append(
        node('span', 'run-type-chip', RUN_TYPE_LABELS[run.runType] || run.runType.toUpperCase()),
        node('span', `status-badge ${run.status}`, run.status.toUpperCase())
      );

      const title = node('div', 'run-item-title', run.title);
      const timeStamp = (run.startedAt || '').replace('T', ' ').slice(0, 19) + 'Z';
      const sub = node(
        'div',
        'run-item-meta',
        `${timeStamp} · ${formatDurationMs(run.durationMs)}`
      );
      const metricsLine = node(
        'div',
        `run-item-summary${run.errorMessage ? ' is-error' : ''}`,
        summarizeRunMetrics(run)
      );

      item.append(top, title, sub, metricsLine);
      item.addEventListener('click', () => {
        state.selectedRunId = run.runId;
        for (const card of elements.runsList.querySelectorAll('.run-item-card')) {
          card.classList.toggle('active', card.dataset.runId === run.runId);
        }
        selectRunLog(run.runId, false).catch((err) => showNotice(err.message));
      });
      elements.runsList.append(item);
    }

    if (state.selectedRunId) {
      await selectRunLog(state.selectedRunId, true);
    }
  } catch (err) {
    if (err && err.status === 404) {
      if (elements.logsStatusBadge) {
        elements.logsStatusBadge.textContent = 'RESTART PYTHON';
        elements.logsStatusBadge.className = 'status-badge running';
      }
      elements.runsList.replaceChildren(
        node(
          'div',
          'empty-inline',
          'Restart your local Python dashboard server process (Ctrl+C and re-run) so the new /api/runs diagnostics and 7-export sync endpoints load into memory.'
        )
      );
    } else if (!silent) {
      throw err;
    }
  }
}

async function selectRunLog(runId, silent = true) {
  if (!runId || !elements.runLogContent) return;
  const detail = await requestJson(`/api/runs/${encodeURIComponent(runId)}`, {
    silent,
    busyLabel: 'Reading .log file from disk…'
  });
  state.latestLogText = detail.logContent || '';
  if (elements.runLogViewerTitle) {
    elements.runLogViewerTitle.textContent = `${detail.title} (${detail.status.toUpperCase()})`;
  }
  if (elements.runLogViewerMeta) {
    elements.runLogViewerMeta.textContent = detail.logPath || detail.logFile || runId;
  }
  if (elements.copyRunLogBtn) {
    elements.copyRunLogBtn.disabled = !state.latestLogText;
  }
  elements.runLogContent.textContent = state.latestLogText || 'Log file is empty.';
  if (detail.status === 'running') {
    elements.runLogContent.scrollTop = elements.runLogContent.scrollHeight;
  }
}

async function refreshIngestion(silent = false) {
  const payload = await requestJson('/api/ingestion', { silent });
  renderIngestion(
    payload.run,
    payload.recordStatuses,
    payload.currentRecord,
    payload.recentErrors
  );
}

async function refreshExport(silent = false) {
  const payload = await requestJson('/api/export', { silent });
  const refresh = payload.refresh;
  state.exportRefreshRunning = refresh.status === 'running';
  updateOperationButtons();
  const runningText =
    refresh.currentLabel && (refresh.totalCount || 0) > 1
      ? `Syncing ${(refresh.completedCount || 0) + 1}/${refresh.totalCount}: ${refresh.currentLabel}…`
      : `Downloading and syncing ${refresh.currentLabel || refresh.exportKind || 'daily'} snapshot…`;
  elements.exportRefreshStatus.textContent = refresh.error
    ? `Refresh failed: ${refresh.error}`
    : refresh.status === 'running'
      ? runningText
      : `Active movie snapshot · ${payload.activeExport}`;
  const comparison = refresh.comparison;
  elements.exportDiff.textContent = comparison
    ? `${formatNumber(comparison.added)} newly listed · ${formatNumber(comparison.removed)} removed vs previous`
    : refresh.status === 'idle'
      ? 'First refresh downloads the latest two published snapshots.'
      : '';
}

function renderChangeTabs() {
  const config = CHANGE_CATEGORIES[state.changeScope];
  if (!config.categories.some((category) => category.id === state.changeKind)) {
    state.changeKind = config.categories[0].id;
  }
  for (const tab of elements.changeScopeTabs.querySelectorAll('[data-scope]')) {
    const active = tab.dataset.scope === state.changeScope;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', String(active));
  }
  elements.changeKindTabs.replaceChildren();
  for (const category of config.categories) {
    const active = category.id === state.changeKind;
    const tab = node('button', `change-tab${active ? ' active' : ''}`, category.label);
    tab.type = 'button';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', String(active));
    tab.dataset.kind = category.id;
    elements.changeKindTabs.append(tab);
  }
  elements.changesDescription.textContent = config.description;
}

function renderChangeError(error) {
  const message = error instanceof Error ? error.message : String(error);
  elements.changesRows.replaceChildren();
  const row = node('tr');
  const cell = node('td', 'empty-cell', `Unable to load changes: ${message}`);
  cell.colSpan = 3;
  row.append(cell);
  elements.changesRows.append(row);
  elements.changesResultCount.textContent = 'Load failed';
  elements.changesPageLabel.textContent = 'Change data unavailable';
  elements.changesPreviousPage.disabled = true;
  elements.changesNextPage.disabled = true;
}

async function loadChanges() {
  const pageSize = 50;
  elements.changesResultCount.textContent = 'Loading…';
  renderTableSkeletonRows(elements.changesRows, 6, 3);
  const params = new URLSearchParams({
    scope: state.changeScope,
    kind: state.changeKind,
    page: String(state.changePage),
    pageSize: String(pageSize)
  });
  if (state.changeQuery) params.set('q', state.changeQuery);
  const payload = await requestJson(`/api/changes?${params}`, {
    busyLabel: 'Loading snapshot diff…'
  });
  elements.changesRows.replaceChildren();
  for (const change of payload.results) {
    const row = node('tr');
    row.append(
      node('td', 'change-id', change.tmdb_id),
      node('td', 'change-title', change.title || '—'),
      node(
        'td',
        '',
        change.popularity === null ? '—' : Number(change.popularity).toFixed(2)
      )
    );
    elements.changesRows.append(row);
  }
  if (payload.results.length === 0) {
    const row = node('tr');
    const emptyMessage =
      state.changeScope === 'snapshot' && !payload.comparison
        ? 'No daily snapshot comparison is available yet.'
        : 'No records match this category and search.';
    const cell = node('td', 'empty-cell', emptyMessage);
    cell.colSpan = 3;
    row.append(cell);
    elements.changesRows.append(row);
  }

  const total = payload.total;
  const pageCount = Math.max(1, Math.ceil(total / payload.pageSize));
  const first = total === 0 ? 0 : (payload.page - 1) * payload.pageSize + 1;
  const last = Math.min(payload.page * payload.pageSize, total);
  const snapshotDate = payload.comparison?.currentDate;
  elements.changesResultCount.textContent = snapshotDate
    ? `${formatNumber(total)} records · ${snapshotDate}`
    : `${formatNumber(total)} records`;
  elements.changesPageLabel.textContent = `${formatNumber(first)}–${formatNumber(last)} of ${formatNumber(total)} · page ${payload.page}/${pageCount}`;
  elements.changesPreviousPage.disabled = payload.page <= 1;
  elements.changesNextPage.disabled = payload.page >= pageCount;
}

async function openChanges() {
  state.changeScope = 'snapshot';
  state.changeKind = 'added';
  state.changePage = 1;
  state.changeQuery = '';
  elements.changesSearch.value = '';
  showNotice('');
  renderChangeTabs();
  elements.changesDialog.showModal();
  try {
    await loadChanges();
  } catch (error) {
    renderChangeError(error);
  }
}

function buildIngestionRequestPayload() {
  const preset = elements.batchPreset ? elements.batchPreset.value : 'all_media';
  const requestsPerSecond = Number(elements.rpsSelect ? elements.rpsSelect.value : 15);
  const stopOnError =
    (elements.errorPolicySelect ? elements.errorPolicySelect.value : 'continue') === 'stop';

  if (preset === 'hydrate_library' || preset === 'retry_failed') {
    return {
      mode: preset,
      all: true,
      requestsPerSecond,
      stopOnError
    };
  }

  if (preset === 'backfill_raw_payloads' || preset === 'refresh_all_raw_payloads') {
    return {
      mode: 'backfill_raw_payloads',
      mediaType: 'all',
      all: true,
      includeExisting: preset === 'refresh_all_raw_payloads',
      requestsPerSecond,
      stopOnError
    };
  }

  if (
    preset === 'reindex_raw_payloads' ||
    preset === 'deep_pages' ||
    preset === 'sync_imdb' ||
    preset === 'mine_wikidata' ||
    preset === 'mine_collections' ||
    preset === 'mine_people' ||
    preset === 'mine_tv_seasons' ||
    preset === 'compute_momentum'
  ) {
    return {
      mode: preset,
      mediaType: 'all',
      all: true,
      requestsPerSecond,
      stopOnError
    };
  }

  if (preset === 'all_tv') {
    return {
      mediaType: 'tv',
      strategy: 'popularity',
      all: true,
      requestsPerSecond,
      stopOnError
    };
  }

  if (preset === 'all_movies') {
    return {
      mediaType: 'movie',
      strategy: 'popularity',
      all: true,
      excludeVideo: false,
      requestsPerSecond,
      stopOnError
    };
  }

  return {
    mediaType: 'all',
    strategy: 'popularity',
    all: true,
    excludeVideo: false,
    requestsPerSecond,
    stopOnError
  };
}

async function startBatch() {
  const payload = buildIngestionRequestPayload();
  if (payload.mode === 'hydrate_library' && !state.hasActiveBackup) {
    showNotice('Upload a CineScope backup JSON first before hydrating the user library.');
    return;
  }
  elements.runBatch.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      busyLabel: 'Starting TMDB extraction…'
    });
    await Promise.all([refreshIngestion(), loadRunLogs(true)]);
  } catch (error) {
    showNotice(error.message);
    elements.runBatch.disabled = false;
  }
}

async function stopExtraction() {
  elements.stopBatch.disabled = true;
  if (elements.bannerStopBtn) elements.bannerStopBtn.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/stop', {
      method: 'POST',
      busyLabel: 'Stopping extraction…'
    });
    state.ingestionStatus = 'stopping';
    elements.ingestionStatus.textContent = 'STOPPING';
    elements.ingestionStatus.className = 'status-badge stopping';
    elements.ingestionActivityLabel.textContent = 'STOPPING';
    elements.ingestionSummary.textContent =
      'Waiting for the current request to finish safely';
    updateOperationButtons();
    window.setTimeout(() => {
      pollLiveStatus();
    }, 450);
  } catch (error) {
    showNotice(error.message);
    elements.stopBatch.disabled = false;
    if (elements.bannerStopBtn) elements.bannerStopBtn.disabled = false;
  }
}

