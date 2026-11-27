const TMDB_IMAGE_BASE = 'https://image.tmdb.org/t/p';

const state = {
  page: 1,
  pageSize: 20,
  query: '',
  genre: '',
  genreName: '',
  sort: 'title',
  direction: 'asc',
  dsOnly: false,
  minVotes: 0,
  signalFilter: '',
  selectedId: null,
  searchTimer: null,
  changeScope: 'snapshot',
  changeKind: 'added',
  changePage: 1,
  changeQuery: '',
  changeSearchTimer: null,
  ingestionRunning: false,
  ingestionStatus: 'idle',
  exportRefreshRunning: false
};

const CHANGE_CATEGORIES = {
  snapshot: {
    description: 'Compare the latest daily TMDB ID snapshot with the previous full snapshot.',
    categories: [
      { id: 'added', label: 'Newly listed' },
      { id: 'removed', label: 'Removed' }
    ]
  },
  enrichment: {
    description: 'Compare the active ID export with enriched records (ordered by popularity). Missing records are retained and marked inactive.',
    categories: [
      { id: 'not_enriched', label: 'In export, not enriched' },
      { id: 'missing_from_snapshot', label: 'Inactive on TMDB' }
    ]
  }
};

const elements = {
  notice: document.querySelector('#notice'),
  refreshButton: document.querySelector('#refresh-button'),
  navLinks: document.querySelectorAll('.nav-link'),
  databaseName: document.querySelector('#database-name'),
  databaseSubtitle: document.querySelector('#database-subtitle'),
  metricMovies: document.querySelector('#metric-movies'),
  metricMoviesFoot: document.querySelector('#metric-movies-foot'),
  metricRating: document.querySelector('#metric-rating'),
  metricKeywords: document.querySelector('#metric-keywords'),
  metricKeywordsFoot: document.querySelector('#metric-keywords-foot'),
  metricPeople: document.querySelector('#metric-people'),
  metricCredits: document.querySelector('#metric-credits'),
  resultCount: document.querySelector('#result-count'),
  movieRows: document.querySelector('#movie-rows'),
  pageLabel: document.querySelector('#page-label'),
  previousPage: document.querySelector('#previous-page'),
  nextPage: document.querySelector('#next-page'),
  searchInput: document.querySelector('#search-input'),
  genreFilter: document.querySelector('#genre-filter'),
  sortSelect: document.querySelector('#sort-select'),
  dsOnlyToggle: document.querySelector('#ds-only-toggle'),
  minVotesFilter: document.querySelector('#min-votes-filter'),
  signalFilter: document.querySelector('#signal-filter'),
  detailTitle: document.querySelector('#detail-title'),
  detailId: document.querySelector('#detail-id'),
  movieDetail: document.querySelector('#movie-detail'),
  tableList: document.querySelector('#table-list'),
  tableCount: document.querySelector('#table-count'),
  ingestionStatus: document.querySelector('#ingestion-status'),
  ingestionSummary: document.querySelector('#ingestion-summary'),
  ingestionDetail: document.querySelector('#ingestion-detail'),
  ingestionErrors: document.querySelector('#ingestion-errors'),
  ingestionErrorList: document.querySelector('#ingestion-error-list'),
  batchPreset: document.querySelector('#batch-preset'),
  rpsSelect: document.querySelector('#rps-select'),
  errorPolicySelect: document.querySelector('#error-policy-select'),
  progressBar: document.querySelector('#catalog-progress-bar'),
  ingestionActivity: document.querySelector('#ingestion-activity'),
  ingestionActivityLabel: document.querySelector('#ingestion-activity-label'),
  ingestionActivityDetail: document.querySelector('#ingestion-activity-detail'),
  progressPercent: document.querySelector('#progress-percent'),
  progressCompleted: document.querySelector('#progress-completed'),
  progressRemaining: document.querySelector('#progress-remaining'),
  progressSource: document.querySelector('#progress-source'),
  exportRefreshStatus: document.querySelector('#export-refresh-status'),
  exportDiff: document.querySelector('#export-diff'),
  refreshExport: document.querySelector('#refresh-export'),
  metadataStage: document.querySelector('#metadata-stage'),
  metadataStageNote: document.querySelector('#metadata-stage-note'),
  runBatch: document.querySelector('#run-batch'),
  stopBatch: document.querySelector('#stop-batch'),
  openChanges: document.querySelector('#open-changes'),
  changesDialog: document.querySelector('#changes-dialog'),
  closeChanges: document.querySelector('#close-changes'),
  changeScopeTabs: document.querySelector('#change-scope-tabs'),
  changeKindTabs: document.querySelector('#change-kind-tabs'),
  changesDescription: document.querySelector('#changes-description'),
  changesSearch: document.querySelector('#changes-search'),
  changesResultCount: document.querySelector('#changes-result-count'),
  changesRows: document.querySelector('#changes-rows'),
  changesPageLabel: document.querySelector('#changes-page-label'),
  changesPreviousPage: document.querySelector('#changes-previous-page'),
  changesNextPage: document.querySelector('#changes-next-page')
};

function node(tagName, className, text) {
  const element = document.createElement(tagName);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

async function requestJson(path, options) {
  const response = await fetch(path, options);
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`Unexpected response (${response.status})`);
  }
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

function showNotice(message) {
  elements.notice.textContent = message;
  elements.notice.hidden = !message;
}

function formatNumber(value) {
  return new Intl.NumberFormat().format(value || 0);
}

function formatVotes(count) {
  const n = Number(count || 0);
  return `${formatNumber(n)} ${n === 1 ? 'vote' : 'votes'}`;
}

function formatCurrency(amount) {
  if (!amount || amount <= 0) return null;
  if (amount >= 1_000_000_000) return `$${(amount / 1_000_000_000).toFixed(2)}B`;
  if (amount >= 1_000_000) return `$${(amount / 1_000_000).toFixed(1)}M`;
  return `$${formatNumber(amount)}`;
}

function formatDate(value) {
  if (!value) return '—';
  const yearMatch = /^(\d{4})/.exec(String(value));
  if (yearMatch) return yearMatch[1];
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.getFullYear();
}

function setMetricText(element, value) {
  if (!element) return;
  element.textContent = value === null || value === undefined ? '—' : value;
}

function updateSelectedRowHighlight() {
  for (const row of elements.movieRows.querySelectorAll('tr[data-tmdb-id]')) {
    const rowId = Number(row.dataset.tmdbId);
    row.classList.toggle('selected', rowId === state.selectedId);
  }
}

function signalBadgeLabel(signals) {
  if (!signals) return '';
  if (signals.liked) return '♥';
  if (signals.disliked) return '✕';
  if (signals.watchlist) return '🔖';
  if (signals.watched) return '👁';
  if (signals.dismissed) return '⊘';
  return '';
}

async function loadOverview() {
  const payload = await requestJson('/api/overview');
  const catalog = payload.catalog;
  elements.databaseName.textContent = payload.database;
  if (elements.databaseSubtitle && catalog.interactionEvents !== undefined) {
    elements.databaseSubtitle.textContent = `SQLite · ${formatNumber(catalog.interactionEvents)} taste events`;
  }
  setMetricText(elements.metricMovies, formatNumber(catalog.movies));
  if (elements.metricMoviesFoot && catalog.dsEligibleMovies !== undefined) {
    const inactivePart = catalog.inactiveMovies ? ` · ${formatNumber(catalog.inactiveMovies)} inactive` : '';
    elements.metricMoviesFoot.textContent = `${formatNumber(catalog.dsEligibleMovies)} DS-eligible${inactivePart}`;
  }
  setMetricText(elements.metricRating, catalog.averageRating ?? '—');
  setMetricText(elements.metricKeywords, formatNumber(catalog.keywordLinks));
  if (elements.metricKeywordsFoot && catalog.recommendationEdges !== undefined && catalog.recommendationEdges > 0) {
    elements.metricKeywordsFoot.textContent = `${formatNumber(catalog.recommendationEdges)} graph similarity edges`;
  }
  setMetricText(elements.metricPeople, formatNumber(catalog.people));
  setMetricText(elements.metricCredits, formatNumber(catalog.creditLinks));
  renderProgress(payload.progress);
}

function renderProgress(progress) {
  const percent = progress.available ? progress.percent : 0;
  elements.progressBar.value = percent;
  elements.progressPercent.textContent = `${percent}%`;
  elements.progressCompleted.textContent = progress.available
    ? `Catalog total · ${formatNumber(progress.enriched)} enriched / ${formatNumber(progress.total)} IDs`
    : 'No ID export available';
  elements.progressRemaining.textContent = progress.available
    ? `${formatNumber(progress.remaining)} remaining`
    : '— remaining';
  elements.progressSource.textContent = progress.available
    ? `Active ID snapshot · ${progress.source}`
    : 'Add a local TMDB movie ID export or fetch today’s snapshot';
}

async function loadTables() {
  const payload = await requestJson('/api/tables');
  elements.tableCount.textContent = `${payload.results.length} TABLES`;
  elements.tableList.replaceChildren();
  for (const table of payload.results) {
    const item = node('li');
    item.append(node('span', '', table.name), node('span', '', formatNumber(table.rows)));
    elements.tableList.append(item);
  }
}

async function loadGenres() {
  const payload = await requestJson('/api/genres');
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
    direction: state.direction
  });
  if (state.query) params.set('q', state.query);
  if (state.genre) params.set('genre', state.genre);
  if (state.dsOnly) params.set('dsOnly', '1');
  if (state.minVotes > 0) params.set('minVotes', String(state.minVotes));
  if (state.signalFilter) params.set('signal', state.signalFilter);

  let payload;
  try {
    payload = await requestJson(`/api/movies?${params}`);
  } catch (err) {
    // Fallback if server hasn't restarted yet and sort=weighted isn't registered in old process
    if (state.sort === 'weighted' || state.sort === 'votes') {
      params.set('sort', 'rating');
      payload = await requestJson(`/api/movies?${params}`);
    } else {
      throw err;
    }
  }

  elements.movieRows.replaceChildren();
  elements.resultCount.textContent = `${formatNumber(payload.total)} RECORDS`;

  if (payload.results.length === 0) {
    const row = node('tr');
    const empty = node('td', 'empty-cell', 'No movies match these filters.');
    empty.colSpan = 5;
    row.append(empty);
    elements.movieRows.append(row);
  }

  for (const movie of payload.results) {
    const row = node('tr', movie.tmdb_id === state.selectedId ? 'selected' : '');
    row.dataset.tmdbId = String(movie.tmdb_id);
    row.tabIndex = 0;
    row.setAttribute('aria-label', `Open ${movie.title}, TMDB ${movie.tmdb_id}`);

    const titleCell = node('td');
    const titleInner = node('div', 'title-cell-inner');
    if (movie.poster_path) {
      const thumb = document.createElement('img');
      thumb.className = 'mini-poster';
      thumb.src = `${TMDB_IMAGE_BASE}/w92${movie.poster_path}`;
      thumb.alt = '';
      thumb.loading = 'lazy';
      thumb.addEventListener('error', () => thumb.remove());
      titleInner.append(thumb);
    } else {
      titleInner.append(node('span', 'mini-poster-placeholder', '▤'));
    }

    const titleWrap = node('div', 'title-text-wrap');
    const nameRow = node('div', 'movie-name-row');
    nameRow.append(node('span', 'movie-name', movie.title));
    const sigIcon = signalBadgeLabel(movie.user_signals);
    if (sigIcon) {
      nameRow.append(node('span', 'signal-dot', sigIcon));
    }
    const metaParts = [formatDate(movie.release_date), `#${movie.tmdb_id}`];
    if (movie.runtime_minutes) metaParts.push(`${movie.runtime_minutes}m`);
    titleWrap.append(nameRow, node('span', 'movie-meta', metaParts.join(' · ')));
    if (!movie.tmdb_active) {
      titleWrap.append(
        node('span', 'inactive-badge', `INACTIVE · ${movie.inactive_since || 'UNKNOWN'}`)
      );
    }
    titleInner.append(titleWrap);
    titleCell.append(titleInner);

    const genreCell = node('td');
    if (movie.genres) {
      const wrap = node('div', 'genre-cell-wrap');
      const allGenres = movie.genres.split(', ');
      const shown = allGenres.slice(0, 2);
      for (const name of shown) {
        wrap.append(
          node('span', `genre-pill${name === state.genreName ? ' genre-highlight' : ''}`, name)
        );
      }
      if (allGenres.length > 2) {
        wrap.append(node('span', 'genre-pill', `+${allGenres.length - 2}`));
      }
      genreCell.append(wrap);
    } else {
      genreCell.textContent = '—';
    }

    const keywordCell = node('td', '', formatNumber(movie.keyword_count));

    const ratingCell = node('td');
    const hasVotes = (movie.vote_count || 0) > 0;
    const primaryScore = movie.weighted_rating !== undefined && movie.weighted_rating !== null
      ? Number(movie.weighted_rating).toFixed(1)
      : hasVotes && movie.vote_average !== null
        ? Number(movie.vote_average).toFixed(1)
        : '—';
    const scoreLine = node('span', 'rating-value', primaryScore);
    if (
      hasVotes &&
      movie.weighted_rating !== undefined &&
      movie.weighted_rating !== null &&
      movie.vote_average !== null
    ) {
      scoreLine.append(node('span', 'rating-sub', `(${Number(movie.vote_average).toFixed(1)})`));
    }
    ratingCell.append(scoreLine, node('span', 'rating-count', formatVotes(movie.vote_count)));

    const popularityCell = node(
      'td',
      '',
      movie.popularity === null || movie.popularity === undefined
        ? '—'
        : Number(movie.popularity).toFixed(1)
    );

    row.append(titleCell, genreCell, keywordCell, ratingCell, popularityCell);
    row.addEventListener('click', () => selectMovie(movie.tmdb_id));
    row.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectMovie(movie.tmdb_id);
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

async function selectMovie(tmdbId) {
  state.selectedId = tmdbId;
  updateSelectedRowHighlight();
  showNotice('');
  try {
    const movie = await requestJson(`/api/movies/${tmdbId}`);
    renderMovieDetail(movie);
  } catch (error) {
    showNotice(error.message);
  }
}

async function triggerInteraction(tmdbId, signalType) {
  showNotice('');
  try {
    const result = await requestJson('/api/interactions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tmdbId, mediaType: 'movie', signalType })
    });
    const movie = await requestJson(`/api/movies/${tmdbId}`);
    movie.user_signals = result.signals;
    renderMovieDetail(movie);
    await Promise.all([loadOverview(), loadMovies(), loadTables()]);
  } catch (error) {
    showNotice(error.message);
  }
}

function buildTasteBar(movie) {
  const signals = movie.user_signals || {};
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
    btn.addEventListener('click', () => triggerInteraction(movie.tmdb_id, action.nextSignal));
    bar.append(btn);
  }
  return bar;
}

function renderMovieDetail(movie) {
  elements.detailTitle.textContent = movie.title || 'Untitled';
  elements.detailId.textContent = `TMDB ${movie.tmdb_id}`;
  elements.movieDetail.replaceChildren();
  elements.movieDetail.scrollTop = 0;

  const hero = node('div', 'detail-hero');
  if (movie.poster_path) {
    const poster = document.createElement('img');
    poster.className = 'detail-poster';
    poster.src = `${TMDB_IMAGE_BASE}/w342${movie.poster_path}`;
    poster.alt = `${movie.title} poster`;
    poster.addEventListener('error', () => poster.remove());
    hero.append(poster);
  }
  const heroCopy = node('div', 'detail-hero-copy');
  if (movie.tagline) {
    heroCopy.append(node('p', 'detail-tagline', `“${movie.tagline}”`));
  }
  if (movie.overview) {
    heroCopy.append(node('p', 'detail-overview', movie.overview));
  } else {
    heroCopy.append(node('p', 'detail-overview', 'No synopsis recorded on TMDB.'));
  }
  hero.append(heroCopy);
  elements.movieDetail.append(hero);

  elements.movieDetail.append(buildTasteBar(movie));

  const stats = node('div', 'detail-meta');
  const budgetStr = formatCurrency(movie.budget);
  const revenueStr = formatCurrency(movie.revenue);
  const financials = budgetStr || revenueStr ? `${budgetStr || '—'} / ${revenueStr || '—'}` : 'Unreported';

  const metaPairs = [
    ['RELEASE', movie.release_date || 'Unknown'],
    ['RUNTIME', movie.runtime_minutes ? `${movie.runtime_minutes} min` : '—'],
    ['LANGUAGE / ORIGIN', [movie.original_language, movie.origin_country].filter(Boolean).join(' · ') || '—'],
    ['VOTES & BAYESIAN WR', `${formatVotes(movie.vote_count)}${movie.weighted_rating ? ` · WR ${Number(movie.weighted_rating).toFixed(2)}` : ''}`],
    ['BUDGET / REVENUE', financials],
    [
      'DS QUALITY GATE',
      movie.ds_eligible === undefined
        ? (movie.tmdb_active ? 'Active' : `Inactive (${movie.inactive_since || 'unknown'})`)
        : movie.ds_eligible
          ? 'Eligible for clustering'
          : (movie.video ? 'Excluded (Video compilation)' : 'Filtered (Low signal)')
    ]
  ];
  for (const [label, value] of metaPairs) {
    const item = node('div', 'detail-stat');
    item.append(node('span', '', label), node('strong', '', value));
    stats.append(item);
  }
  elements.movieDetail.append(stats);

  appendSection(elements.movieDetail, 'Genres', (movie.genres || []).map((item) => item.name));
  appendSection(
    elements.movieDetail,
    'Keywords',
    (movie.keywords || []).map((item) => item.name),
    'keyword',
    18
  );

  // Key Creative Crew (Directors, Writers, Composers, Cinematographers)
  const keyCrew = movie.key_crew || (movie.credits || []).filter(
    (c) => c.credit_type === 'crew' && ['Director', 'Screenplay', 'Writer', 'Original Music Composer', 'Director of Photography'].includes(c.job)
  );
  if (keyCrew.length > 0) {
    const crewSec = node('section', 'detail-section');
    crewSec.append(node('h3', '', `Key crew · ${keyCrew.length}`));
    const crewList = node('div', 'credit-list');
    for (const member of keyCrew.slice(0, 8)) {
      const row = node('div', 'credit-row crew-row');
      row.append(node('span', '', member.name), node('small', '', member.job || member.department || 'Crew'));
      crewList.append(row);
    }
    crewSec.append(crewList);
    elements.movieDetail.append(crewSec);
  }

  // Top Billed Cast
  const castItems = movie.cast || (movie.credits || []).filter((c) => c.credit_type === 'cast');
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

  if (movie.recommendations && movie.recommendations.length > 0) {
    const recSec = node('section', 'detail-section');
    recSec.append(node('h3', '', `TMDB graph neighbors · ${movie.recommendations.length}`));
    const recTags = node('div', 'tag-list');
    for (const rec of movie.recommendations) {
      const label = rec.in_catalog ? `${rec.title} ↗` : rec.title;
      const pill = node('span', rec.in_catalog ? 'tag clickable' : 'tag neutral', label);
      if (rec.in_catalog) {
        pill.tabIndex = 0;
        pill.title = `Inspect ${rec.title} (#${rec.tmdb_id})`;
        pill.addEventListener('click', () => selectMovie(rec.tmdb_id));
      }
      recTags.append(pill);
    }
    recSec.append(recTags);
    elements.movieDetail.append(recSec);
  }

  appendSection(
    elements.movieDetail,
    'Production',
    (movie.companies || []).map((item) => item.name),
    'neutral',
    8
  );
  appendSection(
    elements.movieDetail,
    'Release certifications',
    (movie.release_dates || []).map((item) =>
      [item.region, item.certification, (item.release_date || '').slice(0, 10)].filter(Boolean).join(' · ')
    ),
    'neutral',
    6
  );

  const rawDetails = node('details', 'detail-raw');
  rawDetails.append(node('summary', '', 'VIEW FULL TMDB RESPONSE'));
  const rawJson = node('pre');
  rawJson.textContent = JSON.stringify(movie.raw_payload, null, 2);
  rawDetails.append(rawJson);
  elements.movieDetail.append(rawDetails);
}

function renderIngestion(run, statuses, currentRecord, recentErrors) {
  const status = run.status || 'idle';
  elements.ingestionStatus.textContent = status.toUpperCase();
  elements.ingestionStatus.className = `status-badge ${status}`;
  state.ingestionStatus = status;
  state.ingestionRunning = status === 'running' || status === 'stopping';
  updateOperationButtons();
  elements.ingestionActivity.hidden = !state.ingestionRunning;
  if (state.ingestionRunning) {
    const currentId = run.currentId || (currentRecord && currentRecord.tmdb_id);
    const currentTitle = currentRecord && currentRecord.title;
    elements.ingestionActivityLabel.textContent =
      status === 'stopping' ? 'STOPPING' : 'EXTRACTION IN PROGRESS';
    const formattedTitle = currentTitle && currentTitle !== `TMDB #${currentId}`
      ? `${currentTitle} · TMDB #${currentId}`
      : currentId
        ? `TMDB #${currentId}`
        : 'Preparing the next movie request';
    elements.ingestionActivityDetail.textContent =
      `${formattedTitle} · ${formatNumber(run.stored)} stored this run`;
  }
  const stratNote = run.strategy === 'popularity' ? ' (Popularity DESC)' : '';
  elements.ingestionSummary.textContent =
    status === 'running'
      ? run.target === null
        ? `Continuous extraction running${stratNote}`
        : `Enriching batch of ${formatNumber(run.target)} movies${stratNote}`
      : status === 'stopping'
        ? 'Waiting for the current request to finish'
        : status === 'completed'
          ? `Extraction complete · stored ${formatNumber(run.stored)} this run`
          : status === 'stopped'
            ? `Extraction stopped · stored ${formatNumber(run.stored)} this run`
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
  elements.refreshExport.disabled = state.ingestionRunning || state.exportRefreshRunning;
}

async function refreshDashboard() {
  try {
    showNotice('');
    await Promise.all([
      loadOverview(),
      loadTables(),
      loadGenres(),
      loadMovies(),
      refreshIngestion(),
      refreshExport()
    ]);
  } catch (error) {
    showNotice(error.message);
  }
}

async function refreshIngestion() {
  const payload = await requestJson('/api/ingestion');
  renderIngestion(
    payload.run,
    payload.recordStatuses,
    payload.currentRecord,
    payload.recentErrors
  );
}

async function refreshExport() {
  const payload = await requestJson('/api/export');
  const refresh = payload.refresh;
  state.exportRefreshRunning = refresh.status === 'running';
  updateOperationButtons();
  elements.exportRefreshStatus.textContent = refresh.error
    ? `Refresh failed: ${refresh.error}`
    : refresh.status === 'running'
      ? 'Downloading and validating daily snapshots…'
      : `Active ID snapshot · ${payload.activeExport}`;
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
  const params = new URLSearchParams({
    scope: state.changeScope,
    kind: state.changeKind,
    page: String(state.changePage),
    pageSize: String(pageSize)
  });
  if (state.changeQuery) params.set('q', state.changeQuery);
  const payload = await requestJson(`/api/changes?${params}`);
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
  const preset = elements.batchPreset ? elements.batchPreset.value : 'all';
  const requestsPerSecond = Number(elements.rpsSelect ? elements.rpsSelect.value : 5);
  const stopOnError = (elements.errorPolicySelect ? elements.errorPolicySelect.value : 'stop') === 'stop';

  const base = {
    strategy: 'popularity',
    excludeVideo: true,
    requestsPerSecond,
    stopOnError
  };

  if (preset === 'batch100') {
    return { ...base, limit: 100 };
  }
  if (preset === 'batch500') {
    return { ...base, limit: 500 };
  }
  if (preset === 'tier1') {
    return { ...base, all: true, minPopularity: 2.0 };
  }
  if (preset === 'tier2') {
    return { ...base, all: true, minPopularity: 1.0 };
  }
  return { ...base, all: true };
}

async function startBatch() {
  elements.runBatch.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildIngestionRequestPayload())
    });
    await refreshDashboard();
  } catch (error) {
    showNotice(error.message);
    elements.runBatch.disabled = false;
  }
}

async function stopExtraction() {
  elements.stopBatch.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/stop', { method: 'POST' });
    await refreshIngestion();
  } catch (error) {
    showNotice(error.message);
    elements.stopBatch.disabled = false;
  }
}

function setupSidebarNavigation() {
  const setActiveNav = (sectionId) => {
    for (const link of elements.navLinks) {
      link.classList.toggle('active', link.dataset.section === sectionId);
    }
  };

  for (const link of elements.navLinks) {
    link.addEventListener('click', () => {
      if (link.dataset.section) setActiveNav(link.dataset.section);
    });
  }

  if ('IntersectionObserver' in window) {
    const sections = ['overview', 'catalog', 'pipeline', 'tables']
      .map((id) => document.getElementById(id))
      .filter(Boolean);
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible.length > 0) {
          setActiveNav(visible[0].target.id);
        }
      },
      { rootMargin: '-15% 0px -55% 0px', threshold: [0.1, 0.4] }
    );
    for (const sec of sections) observer.observe(sec);
  }
}

elements.refreshButton.addEventListener('click', refreshDashboard);
elements.previousPage.addEventListener('click', () => {
  state.page = Math.max(1, state.page - 1);
  loadMovies().catch((error) => showNotice(error.message));
});
elements.nextPage.addEventListener('click', () => {
  state.page += 1;
  loadMovies().catch((error) => showNotice(error.message));
});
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
elements.runBatch.addEventListener('click', startBatch);
elements.stopBatch.addEventListener('click', stopExtraction);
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
    await requestJson('/api/export/refresh', { method: 'POST' });
    await refreshExport();
  } catch (error) {
    showNotice(error.message);
    elements.refreshExport.disabled = false;
  }
});

setupSidebarNavigation();
refreshDashboard();
window.setInterval(() => {
  loadOverview().catch((error) => showNotice(error.message));
  refreshIngestion().catch((error) => showNotice(error.message));
  refreshExport().catch((error) => showNotice(error.message));
}, 5000);
