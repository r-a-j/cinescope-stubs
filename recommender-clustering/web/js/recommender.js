// ==========================================
// MULTI-SCENARIO RECOMMENDER LAB
// ==========================================
function renderRecommenderIdle() {
  if (!elements.recResultsBody) return;
  let message = 'Results are ready to compute. Press “Run recommendations” to start.';
  if (state.recMode === 'similar' && !state.selectedKey) {
    message = 'No selected record. Pick a movie or TV series, then press “Run recommendations”.';
  } else if (state.recMode === 'vibe') {
    message = 'Enter a theme and press “Search”, or run the current query.';
  } else if (!state.hasActiveBackup) {
    message = 'No backup selected. Upload a CineScope backup, then press “Run recommendations”.';
  }
  elements.recResultsBody.replaceChildren(node('div', 'empty-inline', message));
}

function clearSelectedRecord() {
  if (state.detailAbortController) {
    state.detailAbortController.abort();
  }
  state.selectedKey = null;
  state.recResultsComputed = false;
  if (elements.detailTitle) elements.detailTitle.textContent = 'Pick a movie or series';
  if (elements.detailId) elements.detailId.textContent = '—';
  if (elements.clearDetailBtn) elements.clearDetailBtn.disabled = true;
  if (elements.movieDetail) {
    const empty = node('div', 'detail-empty');
    empty.append(node('span', '', '◉'), node('p', '', 'Select any Movie, TV Series, Cluster point, or Recommendation card to inspect details.'));
    elements.movieDetail.replaceChildren(empty);
  }
  updateSelectedRowHighlight();
  galaxySelectedIndex = -1;
  drawGalaxyCanvas();
  renderRecommenderIdle();
}

function setRecTab(mode) {
  state.recMode = mode;
  state.recResultsComputed = false;
  for (const tab of elements.recScenarioTabs?.querySelectorAll('[data-rec-mode]') || []) {
    tab.classList.toggle('active', tab.dataset.recMode === mode);
  }
  if (elements.recVibeControls) elements.recVibeControls.hidden = mode !== 'vibe';
  if (elements.recSimilarControls) elements.recSimilarControls.hidden = mode !== 'similar';
  renderRecommenderIdle();
}

function buildRecCard(item) {
  const mtype = item.mediaType || 'movie';
  const isSelected =
    Boolean(state.selectedKey) &&
    state.selectedKey.tmdbId === Number(item.tmdbId) &&
    state.selectedKey.mediaType === mtype;

  const card = node('article', `rec-card${isSelected ? ' selected' : ''}`);
  card.dataset.tmdbId = String(item.tmdbId);
  card.dataset.mediaType = mtype;
  card.tabIndex = 0;
  card.setAttribute('aria-label', `Inspect ${item.title}`);

  const posterWrap = node('div', 'rec-poster-wrap');
  const appendFallbackPoster = () => {
    posterWrap.replaceChildren(
      node('div', 'rec-poster-empty', mtype === 'tv' ? 'TV' : '▤')
    );
  };

  if (item.posterPath) {
    const img = document.createElement('img');
    img.className = 'rec-poster';
    img.src = `${TMDB_IMAGE_BASE}/w185${item.posterPath}`;
    img.alt = '';
    img.loading = 'lazy';
    img.addEventListener('error', appendFallbackPoster);
    posterWrap.append(img);
  } else {
    appendFallbackPoster();
  }
  card.append(posterWrap);

  const copy = node('div', 'rec-card-copy');
  const badgeRow = node('div', 'rec-badge-row');
  badgeRow.append(
    node('span', 'rec-match-badge', item.matchBadge || `${item.matchPercent}% Match`)
  );
  if (item.watchProviders && item.watchProviders.length > 0) {
    const provText = `▶ ${item.watchProviders[0]}${item.watchProviders.length > 1 ? ` +${item.watchProviders.length - 1}` : ''}`;
    const provPill = node('span', 'rec-provider-pill', provText);
    provPill.title = `Streaming on: ${item.watchProviders.join(', ')}`;
    badgeRow.append(provPill);
  }

  const titleBlock = node('div', 'rec-title-group');
  const titleEl = node('div', 'rec-title', item.title);
  titleEl.title = item.title;
  titleBlock.append(
    titleEl,
    node(
      'div',
      'rec-submeta',
      `${mtype.toUpperCase()} · ${item.year || '—'} · ${(item.originalLanguage || 'en').toUpperCase()} · WR ${item.weightedRating}`
    )
  );

  const reasonEl = node('div', 'rec-reason', item.matchReason || '');
  if (item.matchReason) reasonEl.title = item.matchReason;

  copy.append(badgeRow, titleBlock, reasonEl);
  card.append(copy);

  card.addEventListener('click', () => selectMedia(mtype, item.tmdbId, item.title));
  card.addEventListener('keydown', (evt) => {
    if (evt.key === 'Enter' || evt.key === ' ') {
      evt.preventDefault();
      selectMedia(mtype, item.tmdbId, item.title);
    }
  });
  return card;
}

function renderBackupRequiredPrompt() {
  const promptBox = node('div', 'empty-inline');
  promptBox.append(
    node(
      'p',
      '',
      'No personal backup JSON is selected. Upload a CineScope backup to generate personal picks, themed lanes, and watchlist rankings.'
    )
  );
  const uploadBtn = node('button', 'primary-button', 'Upload CineScope backup JSON ↑');
  uploadBtn.type = 'button';
  uploadBtn.addEventListener('click', () => elements.backupFileInput?.click());
  promptBox.append(uploadBtn);
  elements.recResultsBody.replaceChildren(promptBox);
}

async function runRecommenderView() {
  state.recResultsComputed = true;
  await loadRecommenderView(true);
}

async function loadRecommenderView(force = false) {
  if (!elements.recResultsBody || !state.phase2ApiAvailable) return;
  if (!force && !state.recResultsComputed) {
    renderRecommenderIdle();
    return;
  }
  const mode = state.recMode;
  const mediaFilter = elements.recMediaFilter?.value || 'all';
  const availability = elements.recAvailabilityFilter?.value || 'any';

  if (mode === 'similar') {
    if (!state.selectedKey) {
      elements.similarSeedLabel.textContent =
        'Click any Movie or TV Series in the Catalog Explorer or Cluster Galaxy first.';
      elements.recResultsBody.replaceChildren(
        node('div', 'empty-inline', 'Select a seed title to compute hybrid multi-view neighbors.')
      );
      return;
    }
    const seedTitle = state.selectedKey.title || '#' + state.selectedKey.tmdbId;
    elements.similarSeedLabel.textContent =
      `Seed: ${seedTitle} (${state.selectedKey.mediaType.toUpperCase()} #${state.selectedKey.tmdbId})`;
    renderRecSkeleton(`Computing hybrid multi-view neighbors for ${seedTitle}…`);
    const params = new URLSearchParams({
      mediaType: state.selectedKey.mediaType,
      tmdbId: String(state.selectedKey.tmdbId),
      mediaFilter,
      availability,
      includeCollection: state.includeCollection ? '1' : '0',
      limit: '12'
    });
    const payload = await requestJson(`/api/recommendations/similar?${params}`, {
      busyLabel: 'Computing similar titles…'
    });
    renderRecCardsGrid(payload.results, 'No similar items found for this filter.');
    return;
  }

  if (mode === 'vibe') {
    const q = elements.vibeQueryInput?.value.trim() || 'mind bending mystery thriller';
    if (elements.vibeQueryInput && !elements.vibeQueryInput.value) {
      elements.vibeQueryInput.value = q;
    }
    renderRecSkeleton(`Searching semantic synopsis & keyword vectors for “${q}”…`);
    if (elements.runVibeBtn) elements.runVibeBtn.disabled = true;
    try {
      const params = new URLSearchParams({
        q,
        mediaFilter,
        availability,
        limit: '12'
      });
      const payload = await requestJson(`/api/recommendations/vibe?${params}`, {
        busyLabel: 'Running semantic search…'
      });
      renderRecCardsGrid(payload.results, 'No catalog items matched that semantic search query.');
    } finally {
      if (elements.runVibeBtn) elements.runVibeBtn.disabled = false;
    }
    return;
  }

  if (!state.hasActiveBackup) {
    renderBackupRequiredPrompt();
    return;
  }

  const skelMsg =
    mode === 'lanes'
      ? 'Building personalized recommendation lanes from your taste clusters…'
      : mode === 'watchlist'
        ? 'Ranking your saved watchlist…'
        : 'Ranking recommendations across your taste clusters…';
  renderRecSkeleton(skelMsg, 6, mode === 'lanes');

  const params = new URLSearchParams({
    mode,
    mediaType: mediaFilter,
    availability,
    limit: '16'
  });
  const payload = await requestJson(`/api/recommendations/personal?${params}`, {
    busyLabel: 'Scoring personal recommendations…'
  });

  if (payload.requiresBackup) {
    state.hasActiveBackup = false;
    renderBackupRequiredPrompt();
    return;
  }

  if (mode === 'lanes') {
    elements.recResultsBody.replaceChildren();
    const lanes = payload.lanes || [];
    if (lanes.length === 0) {
      elements.recResultsBody.append(
        node(
          'div',
          'empty-inline',
          'Add several enriched watched or liked titles before generating personalized recommendation lanes.'
        )
      );
      return;
    }
    const stack = node('div', 'swimlane-stack');
    for (const lane of lanes) {
      const items = lane.items || [];
      const block = node('div', 'swimlane-block');
      const head = node('div', 'swimlane-head');

      const titleGroup = node('div', 'swimlane-title-group');
      const titleRow = node('div', 'swimlane-title-row');
      titleRow.append(
        node('strong', '', lane.title),
        node('span', 'swimlane-count-pill', `${items.length} ${items.length === 1 ? 'PICK' : 'PICKS'}`)
      );
      titleGroup.append(titleRow);
      if (lane.subtitle) {
        titleGroup.append(node('small', '', lane.subtitle));
      }

      const nav = node('div', 'swimlane-nav');
      const prevBtn = node('button', 'page-button swimlane-scroll-btn', '‹');
      prevBtn.type = 'button';
      prevBtn.setAttribute('aria-label', `Scroll ${lane.title} left`);
      const nextBtn = node('button', 'page-button swimlane-scroll-btn', '›');
      nextBtn.type = 'button';
      nextBtn.setAttribute('aria-label', `Scroll ${lane.title} right`);
      nav.append(prevBtn, nextBtn);

      head.append(titleGroup, nav);

      const row = node('div', 'swimlane-row');
      for (const it of items) {
        row.append(buildRecCard(it));
      }

      const syncScrollButtons = () => {
        const maxScroll = Math.max(0, row.scrollWidth - row.clientWidth);
        prevBtn.disabled = row.scrollLeft <= 4;
        nextBtn.disabled = maxScroll <= 4 || row.scrollLeft >= maxScroll - 4;
      };
      prevBtn.addEventListener('click', () => {
        row.scrollBy({ left: -550, behavior: 'smooth' });
      });
      nextBtn.addEventListener('click', () => {
        row.scrollBy({ left: 550, behavior: 'smooth' });
      });
      row.addEventListener('scroll', syncScrollButtons, { passive: true });
      window.requestAnimationFrame(syncScrollButtons);

      block.append(head, row);
      stack.append(block);
    }
    elements.recResultsBody.append(stack);
    return;
  }

  renderRecCardsGrid(
    payload.results,
    mode === 'watchlist'
      ? 'No enriched Watchlist items match this filter yet (click Hydrate missing titles if needed).'
      : 'No discovery candidates matched this filter.'
  );
}

function renderRecCardsGrid(items, emptyMessage) {
  elements.recResultsBody.replaceChildren();
  if (!items || items.length === 0) {
    elements.recResultsBody.append(node('div', 'empty-inline', emptyMessage));
    return;
  }
  const grid = node('div', 'rec-grid');
  for (const it of items) {
    grid.append(buildRecCard(it));
  }
  elements.recResultsBody.append(grid);
}

