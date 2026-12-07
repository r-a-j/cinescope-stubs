async function loadOverview(silent = false, force = false) {
  const url = force ? '/api/overview?force=1' : '/api/overview';
  const payload = await requestJson(url, {
    silent,
    busyLabel: 'Loading catalog overview…'
  });
  const catalog = payload.catalog;
  elements.databaseName.textContent = payload.database;
  if (elements.databaseSubtitle && catalog.interactionEvents !== undefined) {
    elements.databaseSubtitle.textContent = `SQLite · ${formatNumber(catalog.interactionEvents)} taste events`;
  }
  const totalTitles = catalog.totalTitles !== undefined ? catalog.totalTitles : catalog.movies;
  state.totalCatalogTitles = Number(totalTitles) || 0;
  setMetricText(elements.metricMovies, formatNumber(totalTitles));
  if (elements.metricMoviesFoot) {
    if (catalog.tvSeries !== undefined && catalog.tvSeries > 0) {
      elements.metricMoviesFoot.textContent =
        `${formatNumber(catalog.movies)} movies · ${formatNumber(catalog.tvSeries)} TV · ${formatNumber(catalog.dsEligibleTitles || catalog.dsEligibleMovies)} DS-ready`;
    } else if (catalog.dsEligibleMovies !== undefined) {
      elements.metricMoviesFoot.textContent = `${formatNumber(catalog.dsEligibleMovies)} DS-eligible movies`;
    }
  }
  setMetricText(elements.metricRating, catalog.averageRating ?? '—');
  setMetricText(elements.metricKeywords, formatNumber(catalog.keywordLinks));
  if (elements.metricKeywordsFoot && catalog.recommendationEdges !== undefined && catalog.recommendationEdges > 0) {
    elements.metricKeywordsFoot.textContent = `${formatNumber(catalog.recommendationEdges)} graph similarity edges`;
  }
  setMetricText(elements.metricPeople, formatNumber(catalog.people));
  setMetricText(elements.metricCredits, formatNumber(catalog.creditLinks));
  if (elements.metricClusters && catalog.activeClusters !== undefined) {
    setMetricText(elements.metricClusters, formatNumber(catalog.activeClusters));
  }
  if (elements.clusterStage && catalog.activeClusters > 0) {
    elements.clusterStage.classList.add('stage-done');
    if (elements.clusterStageNote) {
      elements.clusterStageNote.textContent = `${catalog.activeClusters} thematic clusters`;
    }
  }
  state.lastOverviewProgress = payload.progress;
  renderProgress(payload.progress);
  if (typeof renderExtractionProgressMatrix === 'function') {
    renderExtractionProgressMatrix();
  }
}

function renderProgress(progress) {
  const movies = progress.movies || progress;
  const tv = progress.tv || { available: false, total: 0, enriched: 0, remaining: 0, percent: 0, source: null };
  const combined = progress.combined || {
    available: movies.available || tv.available,
    total: (movies.total || 0) + (tv.total || 0),
    enriched: (movies.enriched || 0) + (tv.enriched || 0),
    remaining: (movies.remaining || 0) + (tv.remaining || 0),
    percent: progress.available ? progress.percent : 0
  };
  const library = progress.library || { available: false, total: 0, enriched: 0, remaining: 0, percent: 0 };

  const overallPercent = combined.available ? combined.percent : 0;
  elements.progressBar.value = overallPercent;
  elements.progressPercent.textContent = `${overallPercent}%`;
  if (elements.progressCombinedPercent) {
    elements.progressCombinedPercent.textContent = `${overallPercent}%`;
  }
  elements.progressCompleted.textContent = combined.available
    ? `${formatNumber(combined.enriched)} enriched / ${formatNumber(combined.total)} total IDs`
    : 'No TMDB exports available';
  elements.progressRemaining.textContent = combined.available
    ? `${formatNumber(combined.remaining)} remaining`
    : '— remaining';

  const moviePercent = movies.available ? movies.percent : 0;
  if (elements.progressMoviesBar) elements.progressMoviesBar.value = moviePercent;
  if (elements.progressMoviesPercent) elements.progressMoviesPercent.textContent = `${moviePercent}%`;
  if (elements.progressMoviesCompleted) {
    elements.progressMoviesCompleted.textContent = movies.available
      ? `${formatNumber(movies.enriched)} / ${formatNumber(movies.total)} IDs`
      : 'No movie export';
  }
  if (elements.progressMoviesRemaining) {
    elements.progressMoviesRemaining.textContent = movies.available
      ? `${formatNumber(movies.remaining)} left`
      : '—';
  }
  elements.progressSource.textContent = movies.available && movies.source
    ? movies.source
    : 'Sync daily movie export';

  const tvPercent = tv.available ? tv.percent : 0;
  if (elements.progressTvBar) elements.progressTvBar.value = tvPercent;
  if (elements.progressTvPercent) elements.progressTvPercent.textContent = `${tvPercent}%`;
  if (elements.progressTvCompleted) {
    elements.progressTvCompleted.textContent = tv.total > 0
      ? `${formatNumber(tv.enriched)} / ${formatNumber(tv.total)} IDs`
      : 'Not synced yet';
  }
  if (elements.progressTvRemaining) {
    elements.progressTvRemaining.textContent = tv.total > 0
      ? `${formatNumber(tv.remaining)} left`
      : '—';
  }
  if (elements.progressTvSource) {
    elements.progressTvSource.textContent = tv.source
      ? tv.source
      : 'Click Sync all 7 daily exports';
  }

  if (elements.progressTrackLibrary) {
    elements.progressTrackLibrary.hidden = !library.available;
    if (library.available) {
      if (elements.progressLibraryBar) elements.progressLibraryBar.value = library.percent;
      if (elements.progressLibraryPercent) elements.progressLibraryPercent.textContent = `${library.percent}%`;
      if (elements.progressLibraryCompleted) {
        elements.progressLibraryCompleted.textContent =
          `${formatNumber(library.enriched)} / ${formatNumber(library.total)} titles`;
      }
      if (elements.progressLibraryRemaining) {
        elements.progressLibraryRemaining.textContent =
          library.remaining > 0 ? `${formatNumber(library.remaining)} missing` : '100% hydrated';
      }
    }
  }
}

function updateActiveProgressTracks(run) {
  const running = run && (run.status === 'running' || run.status === 'stopping');
  const mode = (run && run.mode) || 'export';
  const liveType = (run && run.mediaType) || 'movie';
  const targetType = (run && run.targetMediaType) || liveType;

  const activeMap = [
    [
      elements.progressTrackCombined,
      running &&
        (targetType === 'all' ||
          mode === 'retry_failed' ||
          mode === 'backfill_raw_payloads' ||
          mode === 'reindex_raw_payloads' ||
          mode === 'deep_pages' ||
          mode === 'sync_imdb' ||
          mode === 'mine_wikidata' ||
          mode === 'mine_collections' ||
          mode === 'mine_people' ||
          mode === 'mine_tv_seasons' ||
          mode === 'compute_momentum')
    ],
    [elements.progressTrackMovies, running && mode === 'export' && liveType === 'movie'],
    [elements.progressTrackTv, running && mode === 'export' && liveType === 'tv'],
    [elements.progressTrackLibrary, running && mode === 'hydrate_library']
  ];
  for (const [trackEl, isActive] of activeMap) {
    if (!trackEl) continue;
    trackEl.classList.toggle('is-active', Boolean(isActive));
    const pill = trackEl.querySelector('.track-live-pill');
    if (pill) pill.hidden = !isActive;
  }
}

async function loadTables() {
  const payload = await requestJson('/api/tables', { busyLabel: 'Reading SQLite tables…' });
  elements.tableCount.textContent = `${payload.results.length} TABLES`;
  elements.tableList.replaceChildren();
  for (const table of payload.results) {
    const item = node('li');
    item.append(node('span', '', table.name), node('span', '', formatNumber(table.rows)));
    elements.tableList.append(item);
  }
}

async function loadGenres() {
  const params = new URLSearchParams();
  if (state.mediaType) params.set('mediaType', state.mediaType);
  const payload = await requestJson(`/api/genres?${params}`, { silent: true });
  const currentValue = elements.genreFilter.value;
  elements.genreFilter.replaceChildren(new Option('All genres', ''));
  for (const genre of payload.results) {
    const option = new Option(`${genre.name} · ${genre.movie_count}`, genre.id);
    option.dataset.genreName = genre.name;
    elements.genreFilter.add(option);
  }
  elements.genreFilter.value = currentValue;
  const selectedOption = elements.genreFilter.selectedOptions[0];
  state.genre = selectedOption?.value || '';
  state.genreName = selectedOption?.dataset.genreName || '';
}

async function loadMovies() {
  const params = new URLSearchParams({
    page: String(state.page),
    pageSize: String(state.pageSize),
    sort: state.sort,
    direction: state.direction,
    mediaType: state.mediaType
  });
  if (state.query) params.set('q', state.query);
  if (state.genre) params.set('genre', state.genre);
  if (state.dsOnly) params.set('dsOnly', '1');
  if (state.minVotes > 0) params.set('minVotes', String(state.minVotes));
  if (state.signalFilter) params.set('signal', state.signalFilter);
  if (state.clusterFilter !== '') params.set('cluster', String(state.clusterFilter));

  if (elements.catalogHeading) {
    elements.catalogHeading.textContent =
      state.mediaType === 'tv'
        ? 'TV Series records'
        : state.mediaType === 'movie'
          ? 'Movie records'
          : 'Movie & TV records';
  }

  elements.resultCount.textContent = 'Loading…';
  if (!state.catalogInitialized) {
    renderTableSkeletonRows(elements.movieRows, 8, 5);
  } else if (elements.tableWrap) {
    elements.tableWrap.classList.add('is-loading');
  }

  let payload;
  try {
    try {
      payload = await requestJson(`/api/movies?${params}`, {
        busyLabel: 'Filtering catalog…'
      });
    } catch (err) {
      if (state.sort === 'weighted' || state.sort === 'votes') {
        params.set('sort', 'rating');
        payload = await requestJson(`/api/movies?${params}`, {
          busyLabel: 'Filtering catalog…'
        });
      } else {
        throw err;
      }
    }
  } finally {
    if (elements.tableWrap) elements.tableWrap.classList.remove('is-loading');
  }

  state.catalogInitialized = true;
  elements.movieRows.replaceChildren();
  elements.resultCount.textContent = `${formatNumber(payload.total)} RECORDS`;

  if (payload.results.length === 0) {
    const row = node('tr');
    const empty = node('td', 'empty-cell', 'No catalog records match these filters.');
    empty.colSpan = 5;
    row.append(empty);
    elements.movieRows.append(row);
  }

  for (const item of payload.results) {
    const mtype = item.media_type || 'movie';
    const isSel =
      Boolean(state.selectedKey) &&
      state.selectedKey.tmdbId === item.tmdb_id &&
      state.selectedKey.mediaType === mtype;
    const row = node('tr', isSel ? 'selected' : '');
    row.dataset.tmdbId = String(item.tmdb_id);
    row.dataset.mediaType = mtype;
    row.tabIndex = 0;
    row.setAttribute('aria-label', `Open ${item.title}, TMDB ${item.tmdb_id}`);

    const titleCell = node('td');
    const titleInner = node('div', 'title-cell-inner');
    if (item.poster_path) {
      const thumb = document.createElement('img');
      thumb.className = 'mini-poster';
      thumb.src = `${TMDB_IMAGE_BASE}/w92${item.poster_path}`;
      thumb.alt = '';
      thumb.loading = 'lazy';
      thumb.addEventListener('error', () => thumb.remove());
      titleInner.append(thumb);
    } else {
      titleInner.append(node('span', 'mini-poster-placeholder', mtype === 'tv' ? 'TV' : '▤'));
    }

    const titleWrap = node('div', 'title-text-wrap');
    const nameRow = node('div', 'movie-name-row');
    if (state.mediaType === 'all' || mtype === 'tv') {
      nameRow.append(
        node('span', `media-badge${mtype === 'tv' ? ' tv' : ''}`, mtype === 'tv' ? 'TV' : 'FILM')
      );
    }
    nameRow.append(node('span', 'movie-name', item.title));
    const sigIcon = signalBadgeLabel(item.user_signals);
    if (sigIcon) {
      nameRow.append(node('span', 'signal-dot', sigIcon));
    }
    const metaParts = [formatDate(item.release_date), `#${item.tmdb_id}`];
    if (mtype === 'tv' && item.number_of_seasons) {
      metaParts.push(`${item.number_of_seasons}S`);
    } else if (item.runtime_minutes) {
      metaParts.push(`${item.runtime_minutes}m`);
    }
    if (item.original_language) metaParts.push(item.original_language.toUpperCase());
    titleWrap.append(nameRow, node('span', 'movie-meta', metaParts.join(' · ')));
    if (!item.tmdb_active) {
      titleWrap.append(
        node('span', 'inactive-badge', `INACTIVE · ${item.inactive_since || 'UNKNOWN'}`)
      );
    }
    titleInner.append(titleWrap);
    titleCell.append(titleInner);

    const genreCell = node('td');
    const wrap = node('div', 'genre-cell-wrap');
    if (item.genres) {
      const allGenres = item.genres.split(', ');
      for (const name of allGenres.slice(0, 2)) {
        wrap.append(
          node('span', `genre-pill${name === state.genreName ? ' genre-highlight' : ''}`, name)
        );
      }
      if (allGenres.length > 2) {
        wrap.append(node('span', 'genre-pill', `+${allGenres.length - 2}`));
      }
    }
    if (item.cluster_label) {
      wrap.append(node('span', 'cluster-mini-pill', item.cluster_label));
    }
    if (wrap.childNodes.length > 0) {
      genreCell.append(wrap);
    } else {
      genreCell.textContent = '—';
    }

    const keywordCell = node('td', '', formatNumber(item.keyword_count));

    const ratingCell = node('td');
    const hasVotes = (item.vote_count || 0) > 0;
    const primaryScore =
      item.weighted_rating !== undefined && item.weighted_rating !== null
        ? Number(item.weighted_rating).toFixed(1)
        : hasVotes && item.vote_average !== null
          ? Number(item.vote_average).toFixed(1)
          : '—';
    const scoreLine = node('span', 'rating-value', primaryScore);
    if (
      hasVotes &&
      item.weighted_rating !== undefined &&
      item.weighted_rating !== null &&
      item.vote_average !== null
    ) {
      scoreLine.append(node('span', 'rating-sub', `(${Number(item.vote_average).toFixed(1)})`));
    }
    ratingCell.append(scoreLine, node('span', 'rating-count', formatVotes(item.vote_count)));

    const popularityCell = node(
      'td',
      '',
      item.popularity === null || item.popularity === undefined
        ? '—'
        : Number(item.popularity).toFixed(1)
    );

    row.append(titleCell, genreCell, keywordCell, ratingCell, popularityCell);
    row.addEventListener('click', () => selectMedia(mtype, item.tmdb_id, item.title));
    row.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectMedia(mtype, item.tmdb_id, item.title);
      }
    });
    elements.movieRows.append(row);
  }

  const pageCount = Math.max(1, Math.ceil(payload.total / payload.pageSize));
  elements.pageLabel.textContent = `PAGE ${payload.page} / ${pageCount}`;
  elements.previousPage.disabled = payload.page <= 1;
  elements.nextPage.disabled = payload.page >= pageCount;
}

function appendSection(container, title, values, modifier, collapseThreshold = 0) {
  if (!values || values.length === 0) return;
  const section = node('section', 'detail-section');
  section.append(node('h3', '', `${title} · ${values.length}`));

  const visibleValues = collapseThreshold > 0 ? values.slice(0, collapseThreshold) : values;
  const hiddenValues = collapseThreshold > 0 ? values.slice(collapseThreshold) : [];

  const tags = node('div', 'tag-list');
  for (const value of visibleValues) {
    tags.append(node('span', modifier ? `tag ${modifier}` : 'tag', value));
  }
  section.append(tags);

  if (hiddenValues.length > 0) {
    const more = node('details', 'detail-collapsible');
    more.append(node('summary', '', `Show ${hiddenValues.length} more`));
    const extraTags = node('div', 'tag-list');
    for (const value of hiddenValues) {
      extraTags.append(node('span', modifier ? `tag ${modifier}` : 'tag', value));
    }
    more.append(extraTags);
    section.append(more);
  }
  container.append(section);
}

async function selectMedia(mediaType, tmdbId, titleHint = '') {
  if (state.detailAbortController) {
    state.detailAbortController.abort();
  }
  const controller = new AbortController();
  state.detailAbortController = controller;

  state.selectedKey = { mediaType, tmdbId: Number(tmdbId), title: titleHint || '' };
  updateSelectedRowHighlight();
  renderDetailSkeleton(titleHint || `Loading ${mediaType.toUpperCase()} #${tmdbId}…`);
  showNotice('');
  try {
    let record;
    try {
      record = await requestJson(`/api/media/${mediaType}/${tmdbId}`, {
        busyLabel: `Loading ${titleHint || 'record'}…`,
        signal: controller.signal
      });
    } catch (err) {
      if (err.name === 'AbortError') return;
      if (mediaType === 'movie' && err.status === 404) {
        record = await requestJson(`/api/movies/${tmdbId}`, {
          busyLabel: `Loading ${titleHint || 'movie'}…`,
          signal: controller.signal
        });
      } else {
        throw err;
      }
    }
    if (controller.signal.aborted) return;
    state.selectedKey.title = record.title || `#${tmdbId}`;
    renderMediaDetail(record);
    if (window.innerWidth <= 960) {
      document.querySelector('.detail-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    drawGalaxyCanvas();
  } catch (error) {
    if (error.name === 'AbortError') return;
    showNotice(error.message);
  }
}

async function triggerInteraction(mediaType, tmdbId, signalType, clickedButton = null) {
  showNotice('');
  if (clickedButton) {
    clickedButton.disabled = true;
    clickedButton.textContent = 'Saving…';
  }
  try {
    const result = await requestJson('/api/interactions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tmdbId, mediaType, signalType }),
      busyLabel: 'Saving taste signal…'
    });
    const record = await requestJson(`/api/media/${mediaType}/${tmdbId}`, { silent: true });
    record.user_signals = result.signals;
    renderMediaDetail(record);
    await Promise.all([loadOverview(true, true), loadMovies(), loadTables()]);
    if (state.hasActiveBackup) {
      await loadUserProfile(false);
      Promise.all([loadRecommenderView(), loadClusters(false)])
        .then(() => drawGalaxyCanvas())
        .catch(() => {});
    }
  } catch (error) {
    showNotice(error.message);
    if (clickedButton) clickedButton.disabled = false;
  }
}

function buildTasteBar(record) {
  const signals = record.user_signals || {};
  const mtype = record.media_type || 'movie';
  const bar = node('div', 'taste-bar');

  const actions = [
    {
      label: signals.liked ? '♥ Liked' : '♡ Like',
      active: signals.liked,
      cls: 'active',
      nextSignal: 'liked'
    },
    {
      label: signals.watched ? '👁 Watched' : '👁 Mark watched',
      active: signals.watched,
      cls: 'active-gold',
      nextSignal: signals.watched ? 'marked_unwatched' : 'marked_watched'
    },
    {
      label: signals.watchlist ? '🔖 Saved' : '🔖 Watchlist',
      active: signals.watchlist,
      cls: 'active-gold',
      nextSignal: signals.watchlist ? 'watchlist_removed' : 'watchlist_added'
    },
    {
      label: signals.disliked ? '👎 Disliked' : '👎 Dislike',
      active: signals.disliked,
      cls: 'active',
      nextSignal: 'disliked'
    },
    {
      label: signals.dismissed ? '⊘ Dismissed' : '✕ Dismiss',
      active: signals.dismissed,
      cls: 'active',
      nextSignal: 'dismissed'
    }
  ];

  for (const action of actions) {
    const btn = node(
      'button',
      `taste-btn${action.active ? ` ${action.cls}` : ''}`,
      action.label
    );
    btn.type = 'button';
    btn.addEventListener('click', () =>
      triggerInteraction(mtype, record.tmdb_id, action.nextSignal, btn)
    );
    bar.append(btn);
  }
  return bar;
}

function renderMediaDetail(record) {
  const mtype = record.media_type || 'movie';
  elements.detailTitle.textContent = record.title || 'Untitled';
  elements.detailId.textContent = `${mtype.toUpperCase()} · ${record.tmdb_id}`;
  if (elements.clearDetailBtn) elements.clearDetailBtn.disabled = false;
  elements.movieDetail.replaceChildren();
  elements.movieDetail.scrollTop = 0;

  const hero = node('div', 'detail-hero');
  if (record.poster_path) {
    const poster = document.createElement('img');
    poster.className = 'detail-poster';
    poster.src = `${TMDB_IMAGE_BASE}/w342${record.poster_path}`;
    poster.alt = `${record.title} poster`;
    poster.addEventListener('error', () => poster.remove());
    hero.append(poster);
  }
  const heroCopy = node('div', 'detail-hero-copy');
  if (record.tagline) {
    heroCopy.append(node('p', 'detail-tagline', `“${record.tagline}”`));
  }
  heroCopy.append(
    node('p', 'detail-overview', record.overview || 'No synopsis recorded on TMDB.')
  );
  hero.append(heroCopy);
  elements.movieDetail.append(hero);

  const simBtn = node(
    'button',
    'secondary-button detail-similar-jump',
    `Explore hybrid similar titles for ${record.title} ↗`
  );
  simBtn.type = 'button';
  simBtn.addEventListener('click', () => {
    setRecTab('similar');
    document.getElementById('recommender')?.scrollIntoView({ behavior: 'smooth' });
  });
  elements.movieDetail.append(simBtn);

  elements.movieDetail.append(buildTasteBar(record));

  const stats = node('div', 'detail-meta');
  const budgetStr = formatCurrency(record.budget);
  const revenueStr = formatCurrency(record.revenue);
  const scaleOrBoxOffice =
    mtype === 'tv'
      ? [
          record.number_of_seasons ? `${record.number_of_seasons} seasons` : null,
          record.number_of_episodes ? `${record.number_of_episodes} eps` : null,
          record.tv_type || null
        ]
          .filter(Boolean)
          .join(' · ') || 'TV Series'
      : budgetStr || revenueStr
        ? `${budgetStr || '—'} / ${revenueStr || '—'}`
        : 'Unreported';

  const metaPairs = [
    [mtype === 'tv' ? 'FIRST AIR DATE' : 'RELEASE', record.release_date || 'Unknown'],
    [
      mtype === 'tv' ? 'EPISODE RUNTIME' : 'RUNTIME',
      record.runtime_minutes ? `${record.runtime_minutes} min` : '—'
    ],
    [
      'LANGUAGE / ORIGIN',
      [record.original_language, record.origin_country].filter(Boolean).join(' · ') || '—'
    ],
    [
      'VOTES & BAYESIAN WR',
      `${formatVotes(record.vote_count)}${record.weighted_rating ? ` · WR ${Number(record.weighted_rating).toFixed(2)}` : ''}`
    ],
    [mtype === 'tv' ? 'SERIES FORMAT' : 'BUDGET / REVENUE', scaleOrBoxOffice],
    [
      'CLUSTER / DS GATE',
      record.cluster
        ? `#${record.cluster.cluster_id} · ${record.cluster.cluster_label}`
        : record.ds_eligible
          ? 'Eligible for clustering'
          : 'Filtered (Low signal)'
    ]
  ];
  for (const [label, value] of metaPairs) {
    const item = node('div', 'detail-stat');
    item.append(node('span', '', label), node('strong', '', value));
    stats.append(item);
  }
  elements.movieDetail.append(stats);

  appendSection(elements.movieDetail, 'Genres', (record.genres || []).map((item) => item.name));
  appendSection(
    elements.movieDetail,
    'Keywords',
    (record.keywords || []).map((item) => item.name),
    'keyword',
    18
  );

  if (record.networks && record.networks.length > 0) {
    appendSection(
      elements.movieDetail,
      'TV Networks',
      record.networks.map((n) => n.name),
      'neutral',
      8
    );
  }

  if (record.watch_providers && record.watch_providers.length > 0) {
    appendSection(
      elements.movieDetail,
      'Streaming availability',
      record.watch_providers.map((p) => `${p.region}: ${p.provider_name} (${p.monetization_type})`),
      'neutral',
      8
    );
  }

  const keyCrew =
    record.key_crew ||
    (record.credits || []).filter(
      (c) =>
        c.credit_type === 'crew' &&
        ['Creator', 'Director', 'Screenplay', 'Writer', 'Original Music Composer'].includes(c.job)
    );
  if (keyCrew.length > 0) {
    const crewSec = node('section', 'detail-section');
    crewSec.append(node('h3', '', `Key crew & creators · ${keyCrew.length}`));
    const crewList = node('div', 'credit-list');
    for (const member of keyCrew.slice(0, 8)) {
      const row = node('div', 'credit-row crew-row');
      row.append(
        node('span', '', member.name),
        node('small', '', member.job || member.department || 'Crew')
      );
      crewList.append(row);
    }
    crewSec.append(crewList);
    elements.movieDetail.append(crewSec);
  }

  const castItems = record.cast || (record.credits || []).filter((c) => c.credit_type === 'cast');
  if (castItems.length > 0) {
    const castSec = node('section', 'detail-section');
    castSec.append(node('h3', '', `Cast · ${castItems.length}`));
    const castList = node('div', 'credit-list');
    for (const actor of castItems.slice(0, 10)) {
      const row = node('div', 'credit-row');
      row.append(node('span', '', actor.name), node('small', '', actor.character || 'Cast'));
      castList.append(row);
    }
    castSec.append(castList);
    if (castItems.length > 10) {
      const moreCast = node('details', 'detail-collapsible');
      moreCast.append(node('summary', '', `Show ${castItems.length - 10} more cast members`));
      const extraList = node('div', 'credit-list');
      for (const actor of castItems.slice(10, 40)) {
        const row = node('div', 'credit-row');
        row.append(node('span', '', actor.name), node('small', '', actor.character || 'Cast'));
        extraList.append(row);
      }
      moreCast.append(extraList);
      castSec.append(moreCast);
    }
    elements.movieDetail.append(castSec);
  }

  if (record.recommendations && record.recommendations.length > 0) {
    const recSec = node('section', 'detail-section');
    recSec.append(node('h3', '', `TMDB graph neighbors · ${record.recommendations.length}`));
    const recTags = node('div', 'tag-list');
    for (const rec of record.recommendations) {
      const label = rec.in_catalog ? `${rec.title} ↗` : rec.title;
      const pill = node('span', rec.in_catalog ? 'tag clickable' : 'tag neutral', label);
      if (rec.in_catalog) {
        pill.tabIndex = 0;
        const targetType = rec.media_type || mtype;
        pill.title = `Inspect ${rec.title} (${targetType} #${rec.tmdb_id})`;
        pill.addEventListener('click', () => selectMedia(targetType, rec.tmdb_id, rec.title));
      }
      recTags.append(pill);
    }
    recSec.append(recTags);
    elements.movieDetail.append(recSec);
  }

  appendSection(
    elements.movieDetail,
    'Production',
    (record.companies || []).map((item) => item.name),
    'neutral',
    8
  );
  appendSection(
    elements.movieDetail,
    'Certifications',
    (record.release_dates || []).map((item) =>
      [item.region, item.certification, (item.release_date || '').slice(0, 10)]
        .filter(Boolean)
        .join(' · ')
    ),
    'neutral',
    6
  );

  const rawPayload = record.raw_payload || {};
  const hasRaw = Object.keys(rawPayload).length > 0;
  const rawDetails = node('details', 'detail-raw');
  rawDetails.append(
    node('summary', '', hasRaw ? 'VIEW FULL TMDB RESPONSE' : 'RAW TMDB PAYLOAD (COMPACT RECORD)')
  );
  const rawJson = node('pre');
  rawJson.textContent = hasRaw
    ? JSON.stringify(rawPayload, null, 2)
    : 'Raw JSON blob omitted for this low-signal long-tail record (ds_eligible = 0) to keep 2M+ database size compact.';
  rawDetails.append(rawJson);
  elements.movieDetail.append(rawDetails);
}

