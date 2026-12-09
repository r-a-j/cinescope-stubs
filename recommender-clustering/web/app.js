// CineScope Recommender Lab — Event bindings, live status polling & bootstrap
// Domain modules loaded via defer in web/js/{core,catalog,user-profile,galaxy,recommender,pipeline}.js


elements.refreshButton.addEventListener('click', () => {
  showNotice('');
  refreshDashboard(true);
});
elements.previousPage.addEventListener('click', () => {
  state.page = Math.max(1, state.page - 1);
  loadMovies().catch((error) => showNotice(error.message));
});
elements.nextPage.addEventListener('click', () => {
  state.page += 1;
  loadMovies().catch((error) => showNotice(error.message));
});
if (elements.mediaTypeFilter) {
  elements.mediaTypeFilter.addEventListener('change', () => {
    state.mediaType = elements.mediaTypeFilter.value;
    state.page = 1;
    Promise.all([loadGenres(), loadMovies()]).catch((err) => showNotice(err.message));
  });
}
elements.genreFilter.addEventListener('change', () => {
  state.genre = elements.genreFilter.value;
  state.genreName = elements.genreFilter.selectedOptions[0]?.dataset.genreName || '';
  state.page = 1;
  loadMovies().catch((error) => showNotice(error.message));
});
elements.searchInput.addEventListener('input', () => {
  window.clearTimeout(state.searchTimer);
  state.searchTimer = window.setTimeout(() => {
    state.query = elements.searchInput.value.trim();
    state.page = 1;
    loadMovies().catch((error) => showNotice(error.message));
  }, 220);
});
elements.searchInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    event.preventDefault();
    window.clearTimeout(state.searchTimer);
    state.query = elements.searchInput.value.trim();
    state.page = 1;
    loadMovies().catch((error) => showNotice(error.message));
  }
});
elements.sortSelect.addEventListener('change', () => {
  const [sort, direction] = elements.sortSelect.value.split(':');
  state.sort = sort;
  state.direction = direction;
  state.page = 1;
  loadMovies().catch((error) => showNotice(error.message));
});
if (elements.dsOnlyToggle) {
  elements.dsOnlyToggle.addEventListener('change', () => {
    state.dsOnly = elements.dsOnlyToggle.checked;
    state.page = 1;
    loadMovies().catch((error) => showNotice(error.message));
  });
}
if (elements.minVotesFilter) {
  elements.minVotesFilter.addEventListener('change', () => {
    state.minVotes = Number(elements.minVotesFilter.value || 0);
    state.page = 1;
    loadMovies().catch((error) => showNotice(error.message));
  });
}
if (elements.signalFilter) {
  elements.signalFilter.addEventListener('change', () => {
    state.signalFilter = elements.signalFilter.value;
    state.page = 1;
    loadMovies().catch((error) => showNotice(error.message));
  });
}
if (elements.clusterFilter) {
  elements.clusterFilter.addEventListener('change', () => {
    state.clusterFilter = elements.clusterFilter.value;
    state.activeGalaxyCluster =
      state.clusterFilter === '' ? null : Number(state.clusterFilter);
    state.page = 1;
    renderClusterPillSelection();
    drawGalaxyCanvas();
    loadMovies().catch((error) => showNotice(error.message));
  });
}

if (elements.backupFileInput) {
  elements.backupFileInput.addEventListener('change', () => {
    const file = elements.backupFileInput.files?.[0];
    if (file) handleBackupUpload(file);
  });
}
if (elements.hydrateLibraryBtn) {
  elements.hydrateLibraryBtn.addEventListener('click', startLibraryHydration);
}
if (elements.clearBackupBtn) {
  elements.clearBackupBtn.addEventListener('click', clearActiveBackup);
}

if (elements.runClusteringBtn) {
  elements.runClusteringBtn.addEventListener('click', triggerClusteringRun);
}
if (elements.clusterMediaSelect) {
  elements.clusterMediaSelect.addEventListener('change', () => {
    state.activeGalaxyCluster = null;
    loadClusters(true).catch((err) => showNotice(err.message));
  });
}
if (elements.highlightUserToggle) {
  elements.highlightUserToggle.addEventListener('change', () => {
    state.highlightUserLibrary = elements.highlightUserToggle.checked;
    drawGalaxyCanvas();
  });
}

if (elements.recScenarioTabs) {
  elements.recScenarioTabs.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-rec-mode]');
    if (btn && btn.dataset.recMode) setRecTab(btn.dataset.recMode);
  });
}
if (elements.recMediaFilter) {
  elements.recMediaFilter.addEventListener('change', () => {
    state.recResultsComputed = false;
    renderRecommenderIdle();
  });
}
if (elements.recAvailabilityFilter) {
  elements.recAvailabilityFilter.addEventListener('change', () => {
    state.recResultsComputed = false;
    renderRecommenderIdle();
  });
}
if (elements.refreshMiningHubBtn) {
  elements.refreshMiningHubBtn.addEventListener('click', () => {
    loadMiningHub(false, true).catch((err) => showNotice(err.message));
  });
}
if (elements.batchPreset) {
  elements.batchPreset.addEventListener('change', () => {
    if (typeof renderExtractionProgressMatrix === 'function') {
      renderExtractionProgressMatrix();
    }
  });
}
if (typeof initScopePicker === 'function') {
  initScopePicker();
}
if (elements.dismissErrorsBtn) {
  elements.dismissErrorsBtn.addEventListener('click', () => {
    state.dismissedErrorKey = state.lastSeenErrorKey || 'dismissed';
    if (elements.ingestionErrors) elements.ingestionErrors.hidden = true;
  });
}
if (elements.includeCollectionToggle) {
  elements.includeCollectionToggle.addEventListener('change', () => {
    state.includeCollection = elements.includeCollectionToggle.checked;
    state.recResultsComputed = false;
    renderRecommenderIdle();
  });
}
if (elements.runRecommenderBtn) {
  elements.runRecommenderBtn.addEventListener('click', () => {
    runRecommenderView().catch((err) => showNotice(err.message));
  });
}
if (elements.clearSelectedBtn) {
  elements.clearSelectedBtn.addEventListener('click', clearSelectedRecord);
}
if (elements.clearDetailBtn) {
  elements.clearDetailBtn.addEventListener('click', clearSelectedRecord);
}
if (elements.runVibeBtn) {
  elements.runVibeBtn.addEventListener('click', () => {
    state.recResultsComputed = true;
    loadRecommenderView(true).catch((err) => showNotice(err.message));
  });
}
if (elements.vibeQueryInput) {
  elements.vibeQueryInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      state.recResultsComputed = true;
      loadRecommenderView(true).catch((err) => showNotice(err.message));
    }
  });
}
if (elements.syncAllExportsBtn) {
  elements.syncAllExportsBtn.addEventListener('click', () =>
    triggerExportKindSync('all_entities', elements.syncAllExportsBtn)
  );
}

elements.runBatch.addEventListener('click', startBatch);
elements.stopBatch.addEventListener('click', stopExtraction);
if (elements.bannerStopBtn) {
  elements.bannerStopBtn.addEventListener('click', stopExtraction);
}
if (elements.retryFailedBtn) {
  elements.retryFailedBtn.addEventListener('click', startRetryFailed);
}
if (elements.inspectMissedBtn) {
  elements.inspectMissedBtn.addEventListener('click', openRecoveryInspector);
}
if (elements.cleanSpamBtn) {
  elements.cleanSpamBtn.addEventListener('click', () => {
    void triggerCleanSpam();
  });
}
if (elements.healDbBtn) {
  elements.healDbBtn.addEventListener('click', openHealConfirmDialog);
}
if (elements.closeHealConfirm && elements.healConfirmDialog) {
  elements.closeHealConfirm.addEventListener('click', () => elements.healConfirmDialog.close());
}
if (elements.cancelHealBtn && elements.healConfirmDialog) {
  elements.cancelHealBtn.addEventListener('click', () => elements.healConfirmDialog.close());
}
if (elements.confirmHealBtn && elements.healConfirmDialog) {
  elements.confirmHealBtn.addEventListener('click', () => {
    elements.healConfirmDialog.close();
    void triggerDatabaseHeal();
  });
}
elements.openChanges.addEventListener('click', openChanges);
elements.closeChanges.addEventListener('click', () => elements.changesDialog.close());
elements.changeScopeTabs.addEventListener('click', (event) => {
  const tab = event.target.closest('[data-scope]');
  if (!tab || tab.dataset.scope === state.changeScope) return;
  state.changeScope = tab.dataset.scope;
  state.changePage = 1;
  renderChangeTabs();
  loadChanges().catch(renderChangeError);
});
elements.changeKindTabs.addEventListener('click', (event) => {
  const tab = event.target.closest('[data-kind]');
  if (!tab || tab.dataset.kind === state.changeKind) return;
  state.changeKind = tab.dataset.kind;
  state.changePage = 1;
  renderChangeTabs();
  loadChanges().catch(renderChangeError);
});
elements.changesSearch.addEventListener('input', () => {
  window.clearTimeout(state.changeSearchTimer);
  state.changeSearchTimer = window.setTimeout(() => {
    state.changeQuery = elements.changesSearch.value.trim();
    state.changePage = 1;
    loadChanges().catch(renderChangeError);
  }, 220);
});
elements.changesPreviousPage.addEventListener('click', () => {
  state.changePage = Math.max(1, state.changePage - 1);
  loadChanges().catch(renderChangeError);
});
elements.changesNextPage.addEventListener('click', () => {
  state.changePage += 1;
  loadChanges().catch(renderChangeError);
});
elements.refreshExport.addEventListener('click', async () => {
  elements.refreshExport.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/export/refresh', {
      method: 'POST',
      busyLabel: 'Refreshing daily TMDB IDs…'
    });
    await Promise.all([refreshExport(true), loadExportsHub(), loadRunLogs(true)]);
  } catch (error) {
    showNotice(error.message);
    elements.refreshExport.disabled = false;
  }
});

if (elements.logsTypeFilter) {
  elements.logsTypeFilter.addEventListener('change', () => {
    state.logsTypeFilter = elements.logsTypeFilter.value;
    state.selectedRunId = null;
    loadRunLogs(false).catch((err) => showNotice(err.message));
  });
}
if (elements.logsStatusFilter) {
  elements.logsStatusFilter.addEventListener('change', () => {
    state.logsStatusFilter = elements.logsStatusFilter.value;
    state.selectedRunId = null;
    loadRunLogs(false).catch((err) => showNotice(err.message));
  });
}
if (elements.refreshLogsBtn) {
  elements.refreshLogsBtn.addEventListener('click', () => {
    loadRunLogs(false).catch((err) => showNotice(err.message));
  });
}
if (elements.copyRunLogBtn) {
  elements.copyRunLogBtn.addEventListener('click', async () => {
    if (!state.latestLogText || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(state.latestLogText);
      const orig = elements.copyRunLogBtn.textContent;
      elements.copyRunLogBtn.textContent = 'Copied ✓';
      window.setTimeout(() => {
        elements.copyRunLogBtn.textContent = orig;
      }, 1500);
    } catch {
      // Ignore clipboard permission errors
    }
  });
}

async function pollLiveStatus() {
  if (state.pollInFlight) return;
  state.pollInFlight = true;
  state.pollTick += 1;

  const prevIngestion = state.ingestionRunning;
  const prevExport = state.exportRefreshRunning;
  try {
    // Keep active polling to 2 lightweight endpoints so browser sockets stay free for Stop & clicks
    const tasks = [refreshIngestion(true), refreshExport(true)];
    if (state.ingestionRunning && state.pollTick % 5 === 0) {
      tasks.push(loadOverview(true));
    }
    await Promise.all(tasks);

    if (state.exportRefreshRunning && state.activeView === 'pipeline') {
      await loadExportsHub();
    } else if (prevExport && !state.exportRefreshRunning) {
      await Promise.all([
        loadOverview(true, true),
        refreshExport(true),
        loadActiveSectionData(state.activeView, true)
      ]);
    }

    if (state.ingestionRunning && state.pollTick % 2 === 0) {
      if (state.activeView === 'run-logs') {
        await loadRunLogs(true);
      } else if (state.activeView === 'pipeline') {
        await loadMiningHub(true, true);
      }
    } else if (prevIngestion && !state.ingestionRunning) {
      await Promise.all([
        loadOverview(true, true),
        loadUserProfile(false),
        loadActiveSectionData(state.activeView, true)
      ]);
    }
  } catch {
    // Silent background poll resilience
  } finally {
    state.pollInFlight = false;
  }
}

setupSidebarNavigation();
setupGalaxyInteractions();
refreshDashboard(false);
window.setInterval(pollLiveStatus, 3000);