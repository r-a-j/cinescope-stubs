// ==========================================
// CINESCOPE USER BACKUP & TASTE PROFILE
// ==========================================
async function loadUserProfile(showSkeleton = true) {
  if (!elements.userStatsStrip) return;
  if (showSkeleton && state.hasActiveBackup) renderIslandsSkeleton();

  let profile;
  try {
    profile = await requestJson('/api/cinescope/profile', {
      silent: !state.hasActiveBackup,
      busyLabel: 'Building user taste clusters…'
    });
    state.phase2ApiAvailable = true;
  } catch (err) {
    if (err.status === 404) {
      state.phase2ApiAvailable = false;
      showNotice(
        'Phase 2 UI is loaded! Restart your local dashboard Python server process so the new Phase 2 clustering, TV, and CineScope backup API endpoints become active.'
      );
      return;
    }
    throw err;
  }

  state.hasActiveBackup = Boolean(profile.hasImportedBackup && !profile.requiresBackup);
  state.uploadedBackupName = profile.filename || null;

  if (!state.hasActiveBackup) {
    elements.userProfileBadge.textContent = 'NO BACKUP SELECTED';
    elements.userProfileBadge.className = 'status-badge';
    elements.userImportTitle.textContent = 'No CineScope Backup Selected';
    elements.userImportSubtitle.textContent =
      'Upload a CineScope backup (.json) to build a taste profile and enable personalized recommendations.';
    elements.hydrateLibraryBtn.hidden = true;
    elements.hydrateLibraryBtn.disabled = true;
    if (elements.clearBackupBtn) {
      elements.clearBackupBtn.hidden = true;
      elements.clearBackupBtn.disabled = true;
    }
    elements.userStatsStrip.hidden = true;
    elements.userStatsStrip.replaceChildren();
    if (elements.userDnaSection) elements.userDnaSection.hidden = true;
    elements.tasteIslandsGrid.replaceChildren();
    if (elements.userExtrasDrawer) {
      elements.userExtrasDrawer.hidden = true;
      elements.userExtrasDrawer.open = false;
    }
    elements.userExtrasBody.replaceChildren();
    return;
  }

  elements.userStatsStrip.hidden = false;
  if (elements.userDnaSection) elements.userDnaSection.hidden = false;
  if (elements.userExtrasDrawer) elements.userExtrasDrawer.hidden = false;

  const c = profile.counts || {};
  const missingHydration = c.libraryMissingHydration || 0;
  elements.userProfileBadge.textContent = `ACTIVE · ${profile.region} · POLICY FILTERED`;
  elements.userProfileBadge.className = 'status-badge completed';

  const fileTag = state.uploadedBackupName ? ` (${state.uploadedBackupName})` : '';
  elements.userImportTitle.textContent =
    `${profile.displayName} · CineScope v${profile.appVersion || '2.0'}${fileTag}`;
  elements.userImportSubtitle.textContent =
    `Exported ${profile.exportedAt ? profile.exportedAt.slice(0, 10) : 'recently'} · ${formatNumber(c.libraryEnriched)}/${formatNumber(c.libraryTotal)} library titles hydrated with full TMDB features`;

  elements.hydrateLibraryBtn.hidden = false;
  elements.hydrateLibraryBtn.disabled = missingHydration === 0 || state.ingestionRunning;
  elements.hydrateLibraryBtn.textContent =
    missingHydration > 0
      ? `Hydrate ${formatNumber(missingHydration)} missing titles ↻`
      : 'Library 100% hydrated ✓';
  if (elements.clearBackupBtn) {
    elements.clearBackupBtn.hidden = false;
    elements.clearBackupBtn.disabled = state.ingestionRunning;
  }

  elements.userStatsStrip.replaceChildren();
  const statPairs = [
    ['WATCHED', formatNumber(c.watched)],
    ['WATCHLIST', formatNumber(c.watchlist)],
    ['FAVORITE PEOPLE', formatNumber(c.favoritePeople)],
    ['UNIVERSES', formatNumber(c.savedUniverses)],
    [
      'MEDIAN CONVERSION',
      profile.conversionVelocityMedianDays !== null && profile.conversionVelocityMedianDays !== undefined
        ? `${profile.conversionVelocityMedianDays} days`
        : '—'
    ],
    [
      'TOP LANGUAGES',
      (profile.topLanguages || []).slice(0, 3).map((l) => l.code.toUpperCase()).join(' · ') || '—'
    ]
  ];
  for (const [label, val] of statPairs) {
    const box = node('div', 'mini-stat');
    box.append(node('span', '', label), node('strong', '', val));
    elements.userStatsStrip.append(box);
  }

  elements.tasteIslandsGrid.replaceChildren();
  const islands = profile.tasteIslands || [];
  if (islands.length === 0) {
    elements.tasteIslandsGrid.append(
      node(
        'div',
        'empty-inline',
        'Backup loaded, but no enriched watched/liked titles were matched in the catalog yet. Click Hydrate missing titles to enrich your library.'
      )
    );
  } else {
    for (const isl of islands) {
      const card = node('div', 'island-card');
      const head = node('div', 'island-head');
      head.append(
        node('span', 'island-title', isl.label),
        node('span', 'island-count', `${isl.itemCount} seeds`)
      );
      const seeds = node(
        'div',
        'island-seeds',
        `Anchored by: ${(isl.seedTitles || []).join(', ')}`
      );
      const kws = node('div', 'island-kws');
      for (const kw of (isl.topKeywords || []).slice(0, 3)) {
        kws.append(node('span', '', kw));
      }
      card.append(head, seeds, kws);
      card.addEventListener('click', () => {
        setRecTab('lanes');
        document.getElementById('recommender')?.scrollIntoView({ behavior: 'smooth' });
      });
      elements.tasteIslandsGrid.append(card);
    }
  }

  elements.userExtrasBody.replaceChildren();
  const addExtraPills = (heading, items, cls = 'neutral') => {
    if (!items || items.length === 0) return;
    const sec = node('div', 'extras-row');
    sec.append(node('h4', '', heading));
    const list = node('div', 'tag-list');
    for (const txt of items) list.append(node('span', `tag ${cls}`, txt));
    sec.append(list);
    elements.userExtrasBody.append(sec);
  };

  addExtraPills(
    'Top Genre × Genre Intersections',
    (profile.topGenrePairs || []).map((p) => `${p.pair} (${p.score})`),
    'keyword'
  );
  addExtraPills(
    'Favorite Actors & Creators',
    (profile.favoritePeople || []).map((p) => `${p.name} · ${p.department}`)
  );
  addExtraPills(
    'Saved Cinematic Universes & Franchises',
    (profile.savedUniverses || []).map(
      (u) => `${u.name} (${u.watchedParts}/${u.totalParts} watched)`
    )
  );
  addExtraPills(
    'TV Episode Progress Signals',
    (profile.tvProgress || [])
      .slice(0, 14)
      .map(
        (t) =>
          `${t.seriesTitle}: ${Math.round((t.completionRatio || 0) * 100)}% (${t.engagementState})`
      )
  );
  addExtraPills(
    'Recent Search Intent',
    (profile.searchHistory || []).map((s) => `“${s.query}”`)
  );
}

async function handleBackupUpload(file) {
  if (!file) return;
  showNotice('');
  const labelSpan = elements.backupUploadLabel?.querySelector('span');
  const origUploadText = labelSpan ? labelSpan.textContent : 'Upload backup JSON ↑';
  if (elements.backupUploadLabel) elements.backupUploadLabel.classList.add('is-busy');
  if (labelSpan) labelSpan.textContent = 'Importing backup JSON…';
  renderIslandsSkeleton('Parsing CineScope backup JSON & writing normalized library records…');

  try {
    const rawText = await file.text();
    const parsedJson = JSON.parse(rawText);
    const result = await requestJson('/api/cinescope/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ backup: parsedJson, filename: file.name }),
      busyLabel: 'Importing CineScope backup…'
    });
    state.hasActiveBackup = true;
    state.uploadedBackupName = result.filename || file.name;
    const missing = result.hydration?.totalMissing || 0;
    const policyDropped = result.adultFilteredCount || 0;
    const policyNote = policyDropped > 0 ? ` (${policyDropped} policy-filtered items excluded)` : '';
    showNotice(
      `Imported ${state.uploadedBackupName}: ${formatNumber(result.totalLibraryTitles)} titles (${result.moviesCount} movies, ${result.tvCount} TV), ${result.favoritePeopleCount} favorite people, ${result.savedUniversesCount + result.savedFranchisesCount} universes/franchises${policyNote}. ${missing > 0 ? `${missing} titles ready for TMDB hydration.` : 'All titles already enriched!'}`
    );
    await refreshDashboard(true);
  } catch (error) {
    showNotice(`Backup import failed: ${error.message}`);
    loadUserProfile(false).catch(() => {});
    loadRunLogs(true).catch(() => {});
  } finally {
    if (elements.backupUploadLabel) elements.backupUploadLabel.classList.remove('is-busy');
    if (labelSpan) labelSpan.textContent = origUploadText;
    elements.backupFileInput.value = '';
  }
}

async function clearActiveBackup() {
  showNotice('');
  if (elements.clearBackupBtn) elements.clearBackupBtn.disabled = true;
  try {
    await requestJson('/api/cinescope/clear', {
      method: 'POST',
      busyLabel: 'Clearing active backup…'
    });
    state.hasActiveBackup = false;
    state.uploadedBackupName = null;
    await Promise.all([loadOverview(true, true), loadUserProfile(false)]);
    await Promise.all([
      loadRecommenderView(),
      loadClusters(false),
      loadDiagnostics(true)
    ]);
  } catch (error) {
    showNotice(error.message);
    if (elements.clearBackupBtn) elements.clearBackupBtn.disabled = false;
  }
}

async function startLibraryHydration() {
  if (!state.hasActiveBackup) {
    showNotice('Upload a CineScope backup JSON first to hydrate your library.');
    return;
  }
  elements.hydrateLibraryBtn.disabled = true;
  elements.hydrateLibraryBtn.textContent = 'Starting TMDB hydration…';
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: 'hydrate_library',
        all: true,
        requestsPerSecond: Number(elements.rpsSelect?.value || 15),
        stopOnError: false
      }),
      busyLabel: 'Starting library hydration…'
    });
    await Promise.all([refreshIngestion(), loadRunLogs(true)]);
  } catch (error) {
    showNotice(error.message);
    elements.hydrateLibraryBtn.disabled = false;
  }
}

