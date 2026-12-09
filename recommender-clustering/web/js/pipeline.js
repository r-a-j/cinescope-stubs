// ==========================================
// 7 DAILY EXPORTS HUB & INGESTION PIPELINE
// ==========================================
function syncExportStatusIndicators(refresh) {
  state.lastExportRefresh = refresh || null;
  state.exportRefreshRunning = refresh?.status === 'running';
  if (elements.ingestionStatus && !state.ingestionRunning) {
    if (state.exportRefreshRunning) {
      elements.ingestionStatus.textContent = 'SYNCING EXPORTS';
      elements.ingestionStatus.className = 'status-badge running';
    } else if (state.ingestionStatus) {
      elements.ingestionStatus.textContent = state.ingestionStatus.toUpperCase();
      elements.ingestionStatus.className = `status-badge ${state.ingestionStatus}`;
    }
  }
  if (elements.ingestionActivity && !state.ingestionRunning) {
    elements.ingestionActivity.hidden = !state.exportRefreshRunning;
    if (elements.bannerStopBtn) elements.bannerStopBtn.hidden = true;
    if (state.exportRefreshRunning && refresh) {
      const stepNum = Math.min(refresh.totalCount || 7, (refresh.completedCount || 0) + 1);
      const stageText = refresh.phase === 'preflight' ? 'Downloading & validating' : 'Importing into SQLite';
      if (elements.ingestionActivityLabel) {
        elements.ingestionActivityLabel.textContent = 'DAILY EXPORTS SYNC IN PROGRESS';
      }
      if (elements.ingestionActivityDetail) {
        elements.ingestionActivityDetail.textContent = `${stageText} (${stepNum}/${refresh.totalCount || 1}): ${refresh.currentLabel || refresh.exportKind || ''}${refresh.itemDetail ? ` · ${refresh.itemDetail}` : ''}`;
      }
    }
  }
  updateOperationButtons();
}

async function loadExportsHub() {
  if (!elements.exportsHubGrid || !state.phase2ApiAvailable) return;
  try {
    const payload = await requestJson('/api/exports', { silent: true });
    syncExportStatusIndicators(payload.refresh);
    const isRunning = payload.refresh?.status === 'running';
    const activeKind = payload.refresh?.exportKind;
    const phase = payload.refresh?.phase || 'importing';
    const currentKind = payload.refresh?.currentKind;
    const currentLabel = payload.refresh?.currentLabel;
    const completedCount = payload.refresh?.completedCount || 0;
    const completedKinds = Array.isArray(payload.refresh?.completedKinds)
      ? payload.refresh.completedKinds
      : null;
    const totalCount = payload.refresh?.totalCount || 7;
    const itemProgress = Math.max(0, Math.min(1, Number(payload.refresh?.itemProgress || 0)));
    const itemDetail = payload.refresh?.itemDetail || '';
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
          pct = Math.min(99, Math.round(base + ((completedCount + itemProgress) / totalCount) * 50));
        } else {
          pct = phase === 'importing' ? Math.min(98, Math.round(30 + itemProgress * 68)) : 20;
        }
        if (elements.exportsStagePreflight) {
          elements.exportsStagePreflight.classList.toggle('is-active', phase === 'preflight');
          elements.exportsStagePreflight.classList.toggle('is-done', phase === 'importing');
        }
        if (elements.exportsStageImport) {
          elements.exportsStageImport.classList.toggle('is-active', phase === 'importing');
          elements.exportsStageImport.classList.remove('is-done');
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
        if (elements.exportsSyncDetail) {
          elements.exportsSyncDetail.textContent =
            itemDetail ||
            (phase === 'preflight'
              ? 'Verifying latest TMDB .json.gz archive before touching SQLite…'
              : 'Streaming verified records into SQLite…');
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
        isRunning &&
        activeKind === 'all_entities' &&
        !thisRunning &&
        (completedKinds ? completedKinds.includes(exp.exportKind) : idx < completedCount);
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
      card.append(top, meta);
      if (thisRunning) {
        const subWrap = node('div', 'export-card-progress');
        const subBar = document.createElement('progress');
        subBar.className = `track-bar track-bar-tv${itemProgress <= 0.05 ? ' is-indeterminate' : ''}`;
        subBar.max = 100;
        if (itemProgress > 0.05) subBar.value = Math.round(itemProgress * 100);
        subBar.setAttribute('aria-label', `${exp.label} sync progress`);
        const subNote = node(
          'small',
          'export-card-progress-note',
          itemDetail || (phase === 'preflight' ? 'Downloading & validating…' : 'Importing…')
        );
        subWrap.append(subBar, subNote);
        card.append(subWrap);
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
      card.append(btn);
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

function activeOptionPresetForRun(run) {
  if (!run || (run.status !== 'running' && run.status !== 'stopping')) return null;
  const mode = run.mode || 'export';
  if (mode === 'export') {
    if (run.targetMediaType === 'tv') return 'all_tv';
    if (run.targetMediaType === 'movie') return 'all_movies';
    return 'all_media';
  }
  if (mode === 'backfill_raw_payloads') {
    return run.includeExisting ? 'refresh_all_raw_payloads' : 'backfill_raw_payloads';
  }
  return mode;
}

function formatEtaSeconds(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  if (seconds < 60) return `~${Math.ceil(seconds)}s left`;
  if (seconds < 3600) return `~${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s left`;
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return `~${h}h ${m}m left`;
}

function buildOptionProgressGroups() {
  const prog = state.lastOverviewProgress || {};
  const movies = prog.movies || {};
  const tv = prog.tv || {};
  const combined = prog.combined || {};
  const library = prog.library || {};
  const m = state.lastMiningOverview || {};
  const raw = m.rawPayloads || {};
  const arch = m.normalizedArchives || {};
  const dp = m.deepPages || {};
  const imdb = m.imdbRatings || {};
  const wd = m.wikidata || {};
  const col = m.collections || {};
  const ppl = m.people || {};
  const tvS = m.tvSeasons || {};
  const mom = m.popularityMomentum || {};
  const failedCnt = Number(state.lastFailedCount || 0);

  return [
    {
      group: 'Core TMDB Catalog',
      items: [
        {
          preset: 'all_media',
          label: 'All TV & Movies',
          done: combined.enriched || 0,
          total: combined.total || 0,
          percent: combined.percent || 0,
          barClass: 'track-bar-combined',
          detail: `${formatNumber(combined.enriched || 0)} / ${formatNumber(combined.total || 0)} IDs`
        },
        {
          preset: 'all_movies',
          label: 'All Movies',
          done: movies.enriched || 0,
          total: movies.total || 0,
          percent: movies.percent || 0,
          barClass: 'track-bar-movie',
          detail: `${formatNumber(movies.enriched || 0)} / ${formatNumber(movies.total || 0)} IDs`
        },
        {
          preset: 'all_tv',
          label: 'All TV Series',
          done: tv.enriched || 0,
          total: tv.total || 0,
          percent: tv.percent || 0,
          barClass: 'track-bar-tv',
          detail: `${formatNumber(tv.enriched || 0)} / ${formatNumber(tv.total || 0)} IDs`
        },
        {
          preset: 'hydrate_library',
          label: 'CineScope Library',
          done: library.enriched || 0,
          total: library.total || 0,
          percent: library.available ? library.percent || 0 : 0,
          barClass: 'track-bar-library',
          detail: library.available
            ? `${formatNumber(library.enriched || 0)} / ${formatNumber(library.total || 0)} titles`
            : 'No backup loaded'
        },
        {
          preset: 'retry_failed',
          label: 'Failed Recovery',
          done: failedCnt === 0 ? 1 : 0,
          total: failedCnt === 0 ? 1 : failedCnt,
          percent: failedCnt === 0 ? 100 : 0,
          barClass: 'track-bar-local',
          detail: failedCnt === 0 ? '0 failed (clean)' : `${formatNumber(failedCnt)} retryable`
        }
      ]
    },
    {
      group: 'Raw JSON & Local Indexing',
      items: [
        {
          preset: 'backfill_raw_payloads',
          label: 'Raw JSON Archive',
          done: raw.stored || 0,
          total: m.catalogTotal || 0,
          percent: raw.percent || 0,
          barClass: 'track-bar-movie',
          detail:
            (raw.missing || 0) > 0
              ? `${formatNumber(raw.stored || 0)} / ${formatNumber(m.catalogTotal || 0)} (${formatNumber(raw.missing)} left)`
              : `${formatNumber(raw.stored || 0)} / ${formatNumber(m.catalogTotal || 0)} saved`
        },
        {
          preset: 'reindex_raw_payloads',
          label: 'Local Raw JSON Re-Index',
          done: arch.indexedTitles || 0,
          total: arch.total || raw.stored || 0,
          percent: arch.percent || 0,
          barClass: 'track-bar-local',
          detail: `${formatNumber(arch.indexedTitles || 0)} / ${formatNumber(arch.total || raw.stored || 0)} indexed`
        }
      ]
    },
    {
      group: 'Deep TMDB Mining (Resumable)',
      items: [
        {
          preset: 'deep_pages',
          label: 'Deep Pages (2-5)',
          done: dp.completedTitles || 0,
          total: dp.total || raw.stored || 0,
          percent: dp.percent || 0,
          barClass: 'track-bar-movie',
          detail: `${formatNumber(dp.completedTitles || 0)} / ${formatNumber(dp.total || raw.stored || 0)} titles`
        },
        {
          preset: 'mine_collections',
          label: 'Collection Details',
          done: col.checked !== undefined ? col.checked : col.enriched || 0,
          total: col.total || 0,
          percent: col.percent || 0,
          barClass: 'track-bar-movie',
          detail: col.notFound
            ? `${formatNumber(col.enriched || 0)} / ${formatNumber(col.total || 0)} (${formatNumber(col.notFound)} 404)`
            : `${formatNumber(col.enriched || 0)} / ${formatNumber(col.total || 0)} collections`
        },
        {
          preset: 'mine_tv_seasons',
          label: 'TV Seasons & Episodes',
          done: (tvS.enrichedSeries || 0) + (tvS.notFoundSeries || 0),
          total: tvS.totalSeries || 0,
          percent: tvS.percent || 0,
          barClass: 'track-bar-tv',
          detail: `${formatNumber(tvS.enrichedSeries || 0)} / ${formatNumber(tvS.totalSeries || 0)} series · ${formatNumber(tvS.seasons || 0)} seasons`
        },
        {
          preset: 'mine_people',
          label: 'People Biographies',
          done: ppl.enriched || 0,
          total: ppl.total || 0,
          percent: ppl.percent || 0,
          barClass: 'track-bar-library',
          detail: `${formatNumber(ppl.enriched || 0)} / ${formatNumber(ppl.total || 0)} people`
        }
      ]
    },
    {
      group: 'External & Derived Signals',
      items: [
        {
          preset: 'sync_imdb',
          label: 'IMDb Public Ratings',
          done: imdb.stored || 0,
          total: imdb.total || 0,
          percent: imdb.percent || 0,
          barClass: 'track-bar-tv',
          detail: imdb.stored
            ? `TSV synced · ${formatNumber(imdb.stored)} / ${formatNumber(imdb.total || 0)} rated`
            : `0 / ${formatNumber(imdb.total || 0)} IMDb IDs`
        },
        {
          preset: 'mine_wikidata',
          label: 'Wikidata Awards & IDs',
          done: wd.stored || 0,
          total: wd.total || 0,
          percent: wd.percent || 0,
          barClass: 'track-bar-tv',
          detail: `${formatNumber(wd.stored || 0)} / ${formatNumber(wd.total || 0)} Q-IDs`
        },
        {
          preset: 'compute_momentum',
          label: 'Popularity Momentum',
          done: mom.tracked || 0,
          total: mom.total || m.catalogTotal || 0,
          percent: mom.percent || 0,
          barClass: 'track-bar-local',
          detail: `${formatNumber(mom.tracked || 0)} / ${formatNumber(mom.total || m.catalogTotal || 0)} tracked`
        }
      ]
    }
  ];
}

function renderActiveJobProgress(run) {
  if (!elements.activeJobProgress) return;
  const running = run && (run.status === 'running' || run.status === 'stopping');
  elements.activeJobProgress.hidden = !running;
  if (!running) return;

  const activePreset = activeOptionPresetForRun(run);
  const groups = buildOptionProgressGroups();
  let matchedItem = null;
  for (const g of groups) {
    for (const it of g.items) {
      if (it.preset === activePreset || (activePreset === 'refresh_all_raw_payloads' && it.preset === 'backfill_raw_payloads')) {
        matchedItem = it;
        break;
      }
    }
  }

  const label =
    MINING_MODE_LABELS[run.mode] ||
    (matchedItem ? matchedItem.label : 'TMDB Extraction');
  if (elements.activeJobLabel) {
    elements.activeJobLabel.textContent =
      run.status === 'stopping' ? `Stopping ${label}…` : label;
  }

  const processed = Number(run.processed || 0);
  const stored = Number(run.stored || 0);
  const total = run.target || (matchedItem && matchedItem.total) || 0;
  const liveDone = matchedItem
    ? matchedItem.done > 0
      ? matchedItem.done
      : processed
    : processed;
  let pct = 0;
  if (activePreset === 'refresh_all_raw_payloads' && total > 0) {
    pct = Math.min(100, (processed / total) * 100);
  } else if (matchedItem && matchedItem.total > 0) {
    pct = Math.min(100, (Math.min(matchedItem.total, liveDone) / matchedItem.total) * 100);
  } else if (total > 0) {
    pct = Math.min(100, (processed / total) * 100);
  }

  const isPreparing = processed === 0;
  if (elements.activeJobBar) {
    elements.activeJobBar.classList.toggle('is-indeterminate', isPreparing);
    if (isPreparing) {
      elements.activeJobBar.removeAttribute('value');
    } else {
      elements.activeJobBar.value = Math.max(0.5, Number(pct.toFixed(2)));
    }
  }
  if (elements.activeJobPercent) {
    elements.activeJobPercent.textContent = isPreparing
      ? 'PREPARING…'
      : `${pct.toFixed(pct >= 10 || pct === 0 ? 1 : 2)}%`;
  }

  let rateText = 'Initializing workers…';
  if (processed > 0 && run.startedAt) {
    const elapsedSec = Math.max(1, (Date.now() - Date.parse(run.startedAt)) / 1000);
    const rate = processed / elapsedSec;
    const rem = total > 0 ? Math.max(0, total - (matchedItem ? matchedItem.done : processed)) : 0;
    const eta = rem > 0 && rate > 0.1 ? formatEtaSeconds(rem / rate) : '';
    rateText = `${rate.toFixed(1)} items/s${eta ? ` · ${eta}` : ''}`;
  }
  if (elements.activeJobCounts) {
    elements.activeJobCounts.textContent = isPreparing
      ? 'Scanning SQLite queue & preparing first batch…'
      : `Attempted ${formatNumber(processed)} · stored ${formatNumber(stored)}${matchedItem && matchedItem.total ? ` · overall ${formatNumber(liveDone)} / ${formatNumber(matchedItem.total)}` : ''}`;
  }
  if (elements.activeJobRate) {
    elements.activeJobRate.textContent = rateText;
  }
}

function renderExtractionProgressMatrix() {
  if (!elements.extractionProgressGrid) return;
  const groups = buildOptionProgressGroups();
  const activePreset = activeOptionPresetForRun(state.lastIngestionRun);
  const selectedPreset = elements.batchPreset ? elements.batchPreset.value : 'all_media';

  elements.extractionProgressGrid.replaceChildren();
  for (const grp of groups) {
    const section = node('div', 'option-progress-group');
    section.append(node('div', 'option-progress-group-title', grp.group));
    const list = node('div', 'option-progress-list');
    for (const item of grp.items) {
      const isRunningThis =
        activePreset === item.preset ||
        (activePreset === 'refresh_all_raw_payloads' && item.preset === 'backfill_raw_payloads');
      const isSelected =
        selectedPreset === item.preset ||
        (selectedPreset === 'refresh_all_raw_payloads' && item.preset === 'backfill_raw_payloads');

      const row = node(
        'button',
        `option-progress-item${isRunningThis ? ' is-active' : ''}${isSelected ? ' is-selected' : ''}`
      );
      row.type = 'button';
      row.dataset.preset = item.preset;

      const head = node('div', 'option-progress-head');
      const titleWrap = node('span', 'option-progress-title');
      titleWrap.append(node('strong', '', item.label));
      if (isRunningThis) {
        titleWrap.append(node('span', 'track-live-pill', 'ACTIVE'));
      }
      const pctLabel = node('span', 'option-progress-pct', formatOptionPercent(item.percent, item.done, item.total));
      head.append(titleWrap, pctLabel);

      const bar = document.createElement('progress');
      bar.className = `track-bar ${item.barClass}${isRunningThis && (state.lastIngestionRun?.processed || 0) === 0 ? ' is-indeterminate' : ''}`;
      bar.max = 100;
      if (!(isRunningThis && (state.lastIngestionRun?.processed || 0) === 0)) {
        bar.value = Math.max(0, Math.min(100, Number(item.percent || 0)));
      }
      bar.setAttribute('aria-label', `${item.label} progress`);

      const foot = node('div', 'option-progress-foot', item.detail);
      row.append(head, bar, foot);
      row.addEventListener('click', () => {
        if (elements.batchPreset) {
          elements.batchPreset.value = item.preset;
          renderExtractionProgressMatrix();
        }
      });
      list.append(row);
    }
    section.append(list);
    elements.extractionProgressGrid.append(section);
  }
  renderScopePicker();
}

// ==========================================
// TARGET SCOPE PICKER (custom listbox with per-option progress)
// ==========================================
function progressItemForPreset(preset, groups) {
  const lookup = preset === 'refresh_all_raw_payloads' ? 'backfill_raw_payloads' : preset;
  for (const g of groups) {
    for (const it of g.items) {
      if (it.preset === lookup) return it;
    }
  }
  return null;
}

function formatOptionPercent(value, done = null, total = null) {
  let pct = Number(value || 0);
  if (total !== null && total > 0 && done !== null) {
    if (done >= total) return '100%';
    if (pct >= 99.95) pct = 99.9;
  }
  return `${pct.toFixed(pct >= 10 || pct === 0 ? 1 : 2)}%`;
}

function splitOptionText(text) {
  const idx = text.indexOf(' · ');
  if (idx === -1) return { title: text.trim(), sub: '' };
  return { title: text.slice(0, idx).trim(), sub: text.slice(idx + 3).trim() };
}

function scopePickerIsOpen() {
  return Boolean(elements.scopePickerPanel && !elements.scopePickerPanel.hidden);
}

function setScopePreset(preset) {
  if (!elements.batchPreset || elements.batchPreset.value === preset) return;
  elements.batchPreset.value = preset;
  elements.batchPreset.dispatchEvent(new Event('change', { bubbles: true }));
}

function renderScopePicker() {
  const select = elements.batchPreset;
  const panel = elements.scopePickerPanel;
  if (!select || !panel || !elements.scopePickerTrigger) return;

  const groups = buildOptionProgressGroups();
  const activePreset = activeOptionPresetForRun(state.lastIngestionRun);
  const isPreparing = (state.lastIngestionRun?.processed || 0) === 0;
  const selected = select.value;
  const focusedPreset = document.activeElement?.closest?.('.scope-option')?.dataset.preset;

  // Trigger summary for the selected option
  const selectedOption = select.selectedOptions[0];
  const selText = splitOptionText(selectedOption ? selectedOption.textContent : '');
  const selItem = progressItemForPreset(selected, groups);
  const selRunning = activePreset === selected;
  if (elements.scopeTriggerTitle) elements.scopeTriggerTitle.textContent = selText.title;
  if (elements.scopeTriggerSub) {
    elements.scopeTriggerSub.textContent = selItem
      ? `${selText.sub}${selText.sub ? ' · ' : ''}${selItem.detail}`
      : selText.sub;
  }
  if (elements.scopeTriggerPct) {
    elements.scopeTriggerPct.textContent = selRunning
      ? 'RUNNING'
      : selItem
        ? formatOptionPercent(selItem.percent, selItem.done, selItem.total)
        : '';
    elements.scopeTriggerPct.classList.toggle('is-running', selRunning);
  }
  if (elements.scopeTriggerBar) {
    elements.scopeTriggerBar.hidden = !selItem;
    if (selItem) {
      elements.scopeTriggerBar.className = `track-bar ${selItem.barClass}${selRunning && isPreparing ? ' is-indeterminate' : ''}`;
      if (selRunning && isPreparing) elements.scopeTriggerBar.removeAttribute('value');
      else elements.scopeTriggerBar.value = Math.max(0, Math.min(100, Number(selItem.percent || 0)));
    }
  }
  elements.scopePickerTrigger.classList.toggle('is-running', selRunning);

  // Option list mirrors the native <select> optgroups exactly
  panel.replaceChildren();
  for (const optgroup of select.querySelectorAll('optgroup')) {
    const groupEl = node('div', 'scope-group');
    groupEl.setAttribute('role', 'group');
    const groupTitle = node('div', 'scope-group-title', optgroup.label);
    groupEl.setAttribute('aria-label', optgroup.label);
    groupEl.append(groupTitle);

    for (const opt of optgroup.querySelectorAll('option')) {
      const text = splitOptionText(opt.textContent);
      const item = progressItemForPreset(opt.value, groups);
      const isSel = opt.value === selected;
      const isRun = activePreset === opt.value;
      // Full refresh re-fetches everything, so its "coverage" is shown as the archive coverage
      const isRefresh = opt.value === 'refresh_all_raw_payloads';

      const row = node(
        'button',
        `scope-option${isSel ? ' is-selected' : ''}${isRun ? ' is-running' : ''}`
      );
      row.type = 'button';
      row.tabIndex = -1;
      row.dataset.preset = opt.value;
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(isSel));

      const copy = node('span', 'scope-option-copy');
      const titleLine = node('span', 'scope-option-title');
      titleLine.append(node('strong', '', text.title));
      if (isRun) titleLine.append(node('span', 'track-live-pill', 'ACTIVE'));
      else if (isSel) titleLine.append(node('span', 'scope-selected-pill', 'SELECTED'));
      copy.append(titleLine);
      if (text.sub) copy.append(node('small', 'scope-option-sub', text.sub));

      const prog = node('span', 'scope-option-progress');
      if (item) {
        const head = node('span', 'scope-option-progress-head');
        head.append(
          node('span', 'scope-option-detail', isRefresh ? `Archive ${item.detail}` : item.detail),
          node('span', 'scope-option-pct', formatOptionPercent(item.percent, item.done, item.total))
        );
        const bar = document.createElement('progress');
        const indeterminate = isRun && isPreparing;
        bar.className = `track-bar ${item.barClass}${indeterminate ? ' is-indeterminate' : ''}`;
        bar.max = 100;
        if (!indeterminate) bar.value = Math.max(0, Math.min(100, Number(item.percent || 0)));
        bar.setAttribute('aria-label', `${text.title} progress ${formatOptionPercent(item.percent, item.done, item.total)}`);
        prog.append(head, bar);
      } else {
        prog.append(node('span', 'scope-option-detail', 'Progress loading…'));
      }

      row.append(copy, prog);
      row.addEventListener('click', () => {
        setScopePreset(opt.value);
        closeScopePicker(true);
      });
      groupEl.append(row);
    }
    panel.append(groupEl);
  }

  if (scopePickerIsOpen() && focusedPreset) {
    panel.querySelector(`.scope-option[data-preset="${focusedPreset}"]`)?.focus({ preventScroll: true });
  }
}

function openScopePicker() {
  if (!elements.scopePickerPanel) return;
  renderScopePicker();
  elements.scopePickerPanel.hidden = false;
  elements.scopePickerTrigger.setAttribute('aria-expanded', 'true');
  elements.scopePicker.classList.add('is-open');
  // Parent .panel clips overflow; let the listbox escape while open
  elements.scopePicker.closest('.panel')?.classList.add('has-open-popover');
  const current =
    elements.scopePickerPanel.querySelector('.scope-option.is-selected') ||
    elements.scopePickerPanel.querySelector('.scope-option');
  if (current) {
    current.focus({ preventScroll: true });
    current.scrollIntoView({ block: 'nearest' });
  }
}

function closeScopePicker(returnFocus = false) {
  if (!elements.scopePickerPanel || elements.scopePickerPanel.hidden) return;
  elements.scopePickerPanel.hidden = true;
  elements.scopePickerTrigger.setAttribute('aria-expanded', 'false');
  elements.scopePicker.classList.remove('is-open');
  elements.scopePicker.closest('.panel')?.classList.remove('has-open-popover');
  if (returnFocus) elements.scopePickerTrigger.focus();
}

function initScopePicker() {
  if (!elements.scopePicker || !elements.scopePickerTrigger || !elements.scopePickerPanel) return;
  elements.scopePickerTrigger.addEventListener('click', () => {
    if (scopePickerIsOpen()) closeScopePicker();
    else openScopePicker();
  });
  elements.scopePickerTrigger.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      openScopePicker();
    }
  });
  elements.scopePickerPanel.addEventListener('keydown', (event) => {
    const options = [...elements.scopePickerPanel.querySelectorAll('.scope-option')];
    const idx = options.indexOf(document.activeElement);
    let next = null;
    if (event.key === 'ArrowDown') next = options[Math.min(options.length - 1, idx + 1)];
    else if (event.key === 'ArrowUp') next = options[Math.max(0, idx - 1)];
    else if (event.key === 'Home') next = options[0];
    else if (event.key === 'End') next = options[options.length - 1];
    else if (event.key === 'Escape') {
      event.preventDefault();
      closeScopePicker(true);
      return;
    } else if (event.key === 'Tab') {
      closeScopePicker();
      return;
    }
    if (next) {
      event.preventDefault();
      next.focus();
      next.scrollIntoView({ block: 'nearest' });
    }
  });
  document.addEventListener('pointerdown', (event) => {
    if (scopePickerIsOpen() && !elements.scopePicker.contains(event.target)) closeScopePicker();
  });
  renderScopePicker();
}

function renderMiningHubCards() {
  if (!elements.miningHubGrid || !state.lastMiningOverview) return;
  const m = state.lastMiningOverview;
  const raw = m.rawPayloads || {};
  const arch = m.normalizedArchives || {};
  const dp = m.deepPages || {};
  const imdb = m.imdbRatings || {};
  const wd = m.wikidata || {};
  const col = m.collections || {};
  const ppl = m.people || {};
  const tv = m.tvSeasons || {};
  const mom = m.popularityMomentum || {};
  const activePreset = activeOptionPresetForRun(state.lastIngestionRun);

  const cardsSpec = [
    {
      preset: 'backfill_raw_payloads',
      tag: 'TMDB · RESUMABLE',
      title: 'Raw JSON Archive',
      percent: raw.percent || 0,
      barClass: 'track-bar-movie',
      stat: `${formatNumber(raw.stored || 0)} / ${formatNumber(m.catalogTotal || 0)}`,
      sub: `${formatNumber(raw.missing || 0)} titles missing raw JSON`,
      btn: raw.missing > 0 ? 'Resume backfill ↗' : 'Refresh all ↗',
      overridePreset: raw.missing > 0 ? 'backfill_raw_payloads' : 'refresh_all_raw_payloads'
    },
    {
      preset: 'reindex_raw_payloads',
      tag: 'LOCAL · 0 API CALLS',
      title: 'Index Raw JSON Archives',
      percent: arch.percent || 0,
      barClass: 'track-bar-local',
      stat: `${formatNumber(arch.indexedTitles || 0)} / ${formatNumber(arch.total || raw.stored || 0)} indexed`,
      sub: `${formatNumber(arch.mediaLists || 0)} lists · ${formatNumber(arch.translations || 0)} translations · ${formatNumber(arch.images || 0)} images`,
      btn: 'Run local re-index ↗'
    },
    {
      preset: 'deep_pages',
      tag: 'TMDB · RESUMABLE',
      title: 'Deep Pages (2-5)',
      percent: dp.percent || 0,
      barClass: 'track-bar-movie',
      stat: `${formatNumber(dp.completedTitles || 0)} / ${formatNumber(dp.total || raw.stored || 0)} titles`,
      sub: `${formatNumber(arch.uniqueLists || 0)} curated lists · extra reviews & recs`,
      btn: 'Start / Resume ↗'
    },
    {
      preset: 'sync_imdb',
      tag: 'FREE TSV · OFFLINE JOIN',
      title: 'IMDb Public Ratings',
      percent: imdb.percent || 0,
      barClass: 'track-bar-tv',
      stat: imdb.stored
        ? `TSV synced · ${formatNumber(imdb.stored)} / ${formatNumber(imdb.total || 0)} rated`
        : `0 / ${formatNumber(imdb.total || 0)} IMDb IDs`,
      sub: 'Blends IMDb votes & upgrades ds_eligible (remaining titles have no IMDb votes)',
      btn: 'Sync IMDb TSV ↗'
    },
    {
      preset: 'mine_wikidata',
      tag: 'WIKIDATA · 50/REQ',
      title: 'Wikidata Awards & IDs',
      percent: wd.percent || 0,
      barClass: 'track-bar-tv',
      stat: `${formatNumber(wd.stored || 0)} / ${formatNumber(wd.total || 0)} Q-IDs`,
      sub: 'Oscars/awards, movements, RT & Letterboxd IDs',
      btn: 'Start / Resume ↗'
    },
    {
      preset: 'mine_collections',
      tag: 'TMDB · ~10K TOTAL',
      title: 'Collection Details',
      percent: col.percent || 0,
      done: col.checked !== undefined ? col.checked : col.enriched || 0,
      total: col.total || 0,
      barClass: 'track-bar-movie',
      stat: col.notFound
        ? `${formatNumber(col.enriched || 0)} / ${formatNumber(col.total || 0)} (${formatNumber(col.notFound)} 404)`
        : `${formatNumber(col.enriched || 0)} / ${formatNumber(col.total || 0)} collections`,
      sub: 'Full franchise overviews & ordered parts',
      btn: 'Start / Resume ↗'
    },
    {
      preset: 'mine_tv_seasons',
      tag: 'TMDB · RESUMABLE',
      title: 'TV Seasons & Episodes',
      percent: tv.percent || 0,
      done: (tv.enrichedSeries || 0) + (tv.notFoundSeries || 0),
      total: tv.totalSeries || 0,
      barClass: 'track-bar-tv',
      stat: `${formatNumber(tv.seasons || 0)} seasons · ${formatNumber(tv.episodes || 0)} episodes`,
      sub: `${formatNumber(tv.enrichedSeries || 0)} / ${formatNumber(tv.totalSeries || 0)} series${tv.notFoundSeries ? ` (${formatNumber(tv.notFoundSeries)} 404)` : ''}`,
      btn: 'Start / Resume ↗'
    },
    {
      preset: 'mine_people',
      tag: 'TMDB · RESUMABLE',
      title: 'People Biographies',
      percent: ppl.percent || 0,
      barClass: 'track-bar-library',
      stat: `${formatNumber(ppl.enriched || 0)} / ${formatNumber(ppl.total || 0)} people`,
      sub: 'Favorites first, then top credited artists',
      btn: 'Start / Resume ↗'
    },
    {
      preset: 'compute_momentum',
      tag: 'LOCAL · 0 API CALLS',
      title: 'Popularity Momentum',
      percent: mom.percent || 0,
      barClass: 'track-bar-local',
      stat: `${formatNumber(mom.tracked || 0)} / ${formatNumber(mom.total || m.catalogTotal || 0)} tracked`,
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
    const isRunningThis =
      activePreset === spec.preset ||
      (activePreset === 'refresh_all_raw_payloads' && spec.preset === 'backfill_raw_payloads');

    const card = node('div', `mining-card mining-card-${category}${isRunningThis ? ' is-running' : ''}`);
    const head = node('div', 'mining-card-head');
    head.append(
      node('strong', '', spec.title),
      isRunningThis
        ? node('span', 'track-live-pill', 'ACTIVE')
        : node('span', `mining-tag mining-tag-${category}`, spec.tag)
    );

    const progWrap = node('div', 'mining-progress-wrap');
    const progRow = node('div', 'mining-progress-row');
    progRow.append(
      node('span', 'mining-stat', spec.stat),
      node('strong', 'mining-pct', formatOptionPercent(spec.percent, spec.done, spec.total))
    );
    const bar = document.createElement('progress');
    bar.className = `track-bar ${spec.barClass}${isRunningThis && (state.lastIngestionRun?.processed || 0) === 0 ? ' is-indeterminate' : ''}`;
    bar.max = 100;
    if (!(isRunningThis && (state.lastIngestionRun?.processed || 0) === 0)) {
      bar.value = Math.max(0, Math.min(100, Number(spec.percent || 0)));
    }
    bar.setAttribute('aria-label', `${spec.title} progress`);
    progWrap.append(progRow, bar);

    const sub = node('small', 'mining-sub', spec.sub);
    const btn = node(
      'button',
      isRunningThis
        ? 'secondary-button mini-btn mining-start-btn banner-stop-btn'
        : 'secondary-button mini-btn mining-start-btn',
      isRunningThis ? 'Stop extraction ✕' : spec.btn
    );
    btn.type = 'button';
    if (isRunningThis) {
      btn.disabled = state.ingestionStatus === 'stopping';
      btn.addEventListener('click', () => stopBatch());
    } else {
      btn.disabled = state.ingestionRunning || state.exportRefreshRunning;
      btn.addEventListener('click', () => {
        const targetPreset = spec.overridePreset || spec.preset;
        if (elements.batchPreset) elements.batchPreset.value = targetPreset;
        startBatch();
      });
    }
    card.append(head, progWrap, sub, btn);
    elements.miningHubGrid.append(card);
  }
}

async function loadMiningHub(silent = true, force = false) {
  if (!state.phase2ApiAvailable) return;
  try {
    const url = force ? '/api/mining/overview?force=1' : '/api/mining/overview';
    state.lastMiningOverview = await requestJson(url, { silent });
    renderMiningHubCards();
    renderExtractionProgressMatrix();
    if (state.lastIngestionRun) {
      renderActiveJobProgress(state.lastIngestionRun);
    }
  } catch {
    // Keep last rendered state on transient failure
  }
}

function renderIngestion(run, statuses, currentRecord, recentErrors) {
  state.lastIngestionRun = run;
  const status = run.status || 'idle';
  state.ingestionStatus = status;
  state.ingestionRunning = status === 'running' || status === 'stopping';
  if (state.exportRefreshRunning && !state.ingestionRunning) {
    elements.ingestionStatus.textContent = 'SYNCING EXPORTS';
    elements.ingestionStatus.className = 'status-badge running';
  } else {
    elements.ingestionStatus.textContent = status.toUpperCase();
    elements.ingestionStatus.className = `status-badge ${status}`;
  }
  updateOperationButtons();
  updateActiveProgressTracks(run);
  renderActiveJobProgress(run);
  renderExtractionProgressMatrix();
  renderMiningHubCards();
  const showGlobalBar = state.ingestionRunning || state.exportRefreshRunning;
  elements.ingestionActivity.hidden = !showGlobalBar;
  if (elements.bannerStopBtn) {
    elements.bannerStopBtn.hidden = !state.ingestionRunning;
  }
  if (state.ingestionRunning) {
    const processed = Number(run.processed || 0);
    const currentId = run.currentId || (processed > 0 && currentRecord && currentRecord.tmdb_id);
    const currentTitle = processed > 0 && currentRecord && currentRecord.title;
    const jobName = MINING_MODE_LABELS[run.mode] || 'EXTRACTION';
    elements.ingestionActivityLabel.textContent =
      status === 'stopping' ? `STOPPING ${jobName.toUpperCase()}` : `${jobName.toUpperCase()} IN PROGRESS`;
    const mtypeTag = (run.mediaType || 'movie').toUpperCase();
    const formattedTitle =
      processed === 0
        ? 'Preparing queue & connecting…'
        : currentTitle && currentTitle !== `TMDB #${currentId}`
          ? `${currentTitle} · ${mtypeTag} #${currentId}`
          : currentId
            ? `${mtypeTag} #${currentId}`
            : 'Processing next batch…';
    elements.ingestionActivityDetail.textContent =
      `${formattedTitle} · ${formatNumber(run.stored)} stored this run`;
  } else if (state.exportRefreshRunning && state.lastExportRefresh) {
    const r = state.lastExportRefresh;
    const stepNum = Math.min(r.totalCount || 7, (r.completedCount || 0) + 1);
    const stageText = r.phase === 'preflight' ? 'Downloading & validating' : 'Importing into SQLite';
    elements.ingestionActivityLabel.textContent = 'DAILY EXPORTS SYNC IN PROGRESS';
    elements.ingestionActivityDetail.textContent = `${stageText} (${stepNum}/${r.totalCount || 1}): ${r.currentLabel || r.exportKind || ''}${r.itemDetail ? ` · ${r.itemDetail}` : ''}`;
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

  elements.ingestionErrorList.replaceChildren();
  for (const error of recentErrors) {
    const item = node(
      'li',
      '',
      `${error.occurred_at} · ${error.tmdb_id ? `TMDB #${error.tmdb_id}` : 'Run'} · ${error.message}`
    );
    elements.ingestionErrorList.append(item);
  }
  const latestErrKey = recentErrors[0] ? `${recentErrors[0].occurred_at}:${recentErrors.length}` : '';
  if (state.lastSeenErrorKey !== latestErrKey) {
    state.lastSeenErrorKey = latestErrKey;
    if (latestErrKey && state.dismissedErrorKey && state.dismissedErrorKey !== latestErrKey) {
      state.dismissedErrorKey = '';
    }
  }
  if (elements.ingestionErrorsTitle) {
    elements.ingestionErrorsTitle.textContent = `Recent extraction errors (${recentErrors.length})`;
  }
  elements.ingestionErrors.hidden =
    recentErrors.length === 0 || state.dismissedErrorKey === latestErrKey;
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
      if (btn.classList.contains('banner-stop-btn')) {
        btn.disabled = state.ingestionStatus !== 'running';
      } else {
        btn.disabled = state.ingestionRunning || state.exportRefreshRunning;
      }
    }
  }
}

async function loadActiveSectionData(section, force = false) {
  const sec = section || state.activeView || 'overview';
  state.loadedSections = state.loadedSections || {};
  if (!force && state.loadedSections[sec]) {
    if (sec === 'recommender') await loadRecommenderView();
    return;
  }
  if (sec === 'catalog') {
    await Promise.all([loadGenres(), loadMovies()]);
  } else if (sec === 'clusters') {
    if (force || !state.clusterSnapshot) {
      await loadClusters(true);
    }
  } else if (sec === 'recommender') {
    await loadRecommenderView();
  } else if (sec === 'pipeline') {
    await Promise.all([
      loadExportsHub(),
      loadMiningHub(true, force)
    ]);
    if (force) {
      await loadDiagnostics(true);
    }
  } else if (sec === 'run-logs') {
    await loadRunLogs(true);
  } else if (sec === 'tables') {
    await loadTables();
  }
  state.loadedSections[sec] = true;
}

async function refreshDashboard(force = false) {
  if (elements.refreshButton) elements.refreshButton.classList.add('spinning');
  try {
    // Only load lightweight status + overview + the currently visible section on startup
    await Promise.all([
      loadOverview(false, force),
      refreshIngestion(true),
      refreshExport(true),
      loadUserProfile(false)
    ]);
    await loadActiveSectionData(state.activeView, force);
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

async function triggerCleanSpam() {
  if (!elements.cleanSpamBtn) return;
  elements.cleanSpamBtn.disabled = true;
  elements.cleanSpamBtn.textContent = 'Cleaning spam…';
  showNotice('');
  try {
    const res = await requestJson('/api/diagnostics/clean-spam', {
      method: 'POST',
      busyLabel: 'Cleaning spam & junk catalog records…'
    });
    const removed = Number(res.removed || 0);
    showNotice(
      removed > 0
        ? `Removed ${formatNumber(removed)} spam/junk records and marked them rejected so they will not re-download.`
        : 'No spam/junk titles found in catalog.'
    );
    await Promise.all([loadOverview(true, true), loadDiagnostics(true)]);
  } catch (err) {
    showNotice(err.message);
  } finally {
    elements.cleanSpamBtn.disabled = false;
    elements.cleanSpamBtn.textContent = 'Clean spam / junk ✕';
  }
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
  syncExportStatusIndicators(refresh);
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

