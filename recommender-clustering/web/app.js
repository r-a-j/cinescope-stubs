const TMDB_IMAGE_BASE = 'https://image.tmdb.org/t/p';

const CLUSTER_PALETTE = [
  '#e50914', '#f5c518', '#56b4e9', '#8dd4a8', '#ff7f50',
  '#c792ea', '#4dd0e1', '#ff9e80', '#aed581', '#f48fb1',
  '#ffd54f', '#90caf9', '#ce93d8', '#80cbc4', '#ffab91',
  '#e6ee9c', '#81d4fa', '#b39ddb'
];

const state = {
  page: 1,
  pageSize: 20,
  mediaType: 'all',
  query: '',
  genre: '',
  genreName: '',
  sort: 'title',
  direction: 'asc',
  dsOnly: false,
  minVotes: 0,
  signalFilter: '',
  clusterFilter: '',
  selectedKey: null,
  searchTimer: null,
  changeScope: 'snapshot',
  changeKind: 'added',
  changePage: 1,
  changeQuery: '',
  changeSearchTimer: null,
  ingestionRunning: false,
  ingestionStatus: 'idle',
  exportRefreshRunning: false,
  clusterSnapshot: null,
  activeGalaxyCluster: null,
  highlightUserLibrary: true,
  recMode: 'discover',
  recMediaFilter: 'all',
  includeCollection: false,
  vibeQuery: '',
  phase2ApiAvailable: true,
  activeRequests: 0,
  catalogInitialized: false,
  selectedRunId: null,
  logsTypeFilter: 'all',
  logsStatusFilter: 'all',
  latestLogText: ''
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
  },
  recovery: {
    description: 'Inspect retryable failed TMDB requests and unhydrated CineScope user library titles (pending, failed, or 404 on TMDB).',
    categories: [
      { id: 'failed_records', label: 'Failed (retryable)' },
      { id: 'missing_library', label: 'Unhydrated user library' }
    ]
  }
};

const elements = {
  topLoader: document.querySelector('#top-loader'),
  globalBusyPill: document.querySelector('#global-busy-pill'),
  globalBusyText: document.querySelector('#global-busy-text'),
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
  metricClusters: document.querySelector('#metric-clusters'),
  catalogHeading: document.querySelector('#catalog-heading'),
  mediaTypeFilter: document.querySelector('#media-type-filter'),
  resultCount: document.querySelector('#result-count'),
  tableWrap: document.querySelector('#catalog .table-wrap'),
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
  clusterFilter: document.querySelector('#cluster-filter'),
  detailTitle: document.querySelector('#detail-title'),
  detailId: document.querySelector('#detail-id'),
  movieDetail: document.querySelector('#movie-detail'),
  tableList: document.querySelector('#table-list'),
  tableCount: document.querySelector('#table-count'),
  // CineScope User Lab
  userProfileBadge: document.querySelector('#user-profile-badge'),
  userImportTitle: document.querySelector('#user-import-title'),
  userImportSubtitle: document.querySelector('#user-import-subtitle'),
  backupFileInput: document.querySelector('#backup-file-input'),
  backupUploadLabel: document.querySelector('label[for="backup-file-input"]'),
  hydrateLibraryBtn: document.querySelector('#hydrate-library-btn'),
  userStatsStrip: document.querySelector('#user-stats-strip'),
  tasteIslandsGrid: document.querySelector('#taste-islands-grid'),
  userExtrasBody: document.querySelector('#user-extras-body'),
  // Cluster Galaxy
  clusterMetaBadge: document.querySelector('#cluster-meta-badge'),
  clusterAlgoSelect: document.querySelector('#cluster-algo-select'),
  clusterMediaSelect: document.querySelector('#cluster-media-select'),
  clusterParamSelect: document.querySelector('#cluster-param-select'),
  highlightUserToggle: document.querySelector('#highlight-user-toggle'),
  runClusteringBtn: document.querySelector('#run-clustering-btn'),
  clusterCanvas: document.querySelector('#cluster-canvas'),
  galaxyLoader: document.querySelector('#galaxy-loader'),
  galaxyLoaderTitle: document.querySelector('#galaxy-loader-title'),
  galaxyLoaderDetail: document.querySelector('#galaxy-loader-detail'),
  galaxyTooltip: document.querySelector('#galaxy-tooltip'),
  clusterPills: document.querySelector('#cluster-pills'),
  clusterStage: document.querySelector('#cluster-stage'),
  clusterStageNote: document.querySelector('#cluster-stage-note'),
  // Recommender Lab
  recMediaFilter: document.querySelector('#rec-media-filter'),
  recScenarioTabs: document.querySelector('#rec-scenario-tabs'),
  recVibeControls: document.querySelector('#rec-vibe-controls'),
  vibeQueryInput: document.querySelector('#vibe-query-input'),
  runVibeBtn: document.querySelector('#run-vibe-btn'),
  recSimilarControls: document.querySelector('#rec-similar-controls'),
  similarSeedLabel: document.querySelector('#similar-seed-label'),
  includeCollectionToggle: document.querySelector('#include-collection-toggle'),
  recResultsBody: document.querySelector('#rec-results-body'),
  // Pipeline & Exports
  ingestionStatus: document.querySelector('#ingestion-status'),
  ingestionSummary: document.querySelector('#ingestion-summary'),
  ingestionDetail: document.querySelector('#ingestion-detail'),
  ingestionErrors: document.querySelector('#ingestion-errors'),
  ingestionErrorList: document.querySelector('#ingestion-error-list'),
  batchPreset: document.querySelector('#batch-preset'),
  rpsSelect: document.querySelector('#rps-select'),
  errorPolicySelect: document.querySelector('#error-policy-select'),
  exportsHubGrid: document.querySelector('#exports-hub-grid'),
  syncAllExportsBtn: document.querySelector('#sync-all-exports-btn'),
  progressBar: document.querySelector('#catalog-progress-bar'),
  ingestionActivity: document.querySelector('#ingestion-activity'),
  ingestionActivityLabel: document.querySelector('#ingestion-activity-label'),
  ingestionActivityDetail: document.querySelector('#ingestion-activity-detail'),
  bannerStopBtn: document.querySelector('#banner-stop-btn'),
  integritySummary: document.querySelector('#integrity-summary'),
  retryFailedBtn: document.querySelector('#retry-failed-btn'),
  inspectMissedBtn: document.querySelector('#inspect-missed-btn'),
  healDbBtn: document.querySelector('#heal-db-btn'),
  progressPercent: document.querySelector('#progress-percent'),
  progressCombinedPercent: document.querySelector('#progress-combined-percent'),
  progressCompleted: document.querySelector('#progress-completed'),
  progressRemaining: document.querySelector('#progress-remaining'),
  progressSource: document.querySelector('#progress-source'),
  progressTrackCombined: document.querySelector('#progress-track-combined'),
  progressTrackMovies: document.querySelector('#progress-track-movies'),
  progressTrackTv: document.querySelector('#progress-track-tv'),
  progressTrackLibrary: document.querySelector('#progress-track-library'),
  progressMoviesBar: document.querySelector('#progress-movies-bar'),
  progressMoviesPercent: document.querySelector('#progress-movies-percent'),
  progressMoviesCompleted: document.querySelector('#progress-movies-completed'),
  progressMoviesRemaining: document.querySelector('#progress-movies-remaining'),
  progressTvBar: document.querySelector('#progress-tv-bar'),
  progressTvPercent: document.querySelector('#progress-tv-percent'),
  progressTvCompleted: document.querySelector('#progress-tv-completed'),
  progressTvRemaining: document.querySelector('#progress-tv-remaining'),
  progressTvSource: document.querySelector('#progress-tv-source'),
  progressLibraryBar: document.querySelector('#progress-library-bar'),
  progressLibraryPercent: document.querySelector('#progress-library-percent'),
  progressLibraryCompleted: document.querySelector('#progress-library-completed'),
  progressLibraryRemaining: document.querySelector('#progress-library-remaining'),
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
  changesNextPage: document.querySelector('#changes-next-page'),
  // Run Logs & Diagnostics
  logsStatusBadge: document.querySelector('#logs-status-badge'),
  logsTypeFilter: document.querySelector('#logs-type-filter'),
  logsStatusFilter: document.querySelector('#logs-status-filter'),
  logsDirHint: document.querySelector('#logs-dir-hint'),
  refreshLogsBtn: document.querySelector('#refresh-logs-btn'),
  runsList: document.querySelector('#runs-list'),
  runLogViewerTitle: document.querySelector('#run-log-viewer-title'),
  runLogViewerMeta: document.querySelector('#run-log-viewer-meta'),
  copyRunLogBtn: document.querySelector('#copy-run-log-btn'),
  runLogContent: document.querySelector('#run-log-content')
};

function node(tagName, className, text) {
  const element = document.createElement(tagName);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

// ==========================================
// GLOBAL & SECTION LOADING HELPERS
// ==========================================
function beginBusy(label) {
  state.activeRequests += 1;
  if (elements.topLoader) elements.topLoader.hidden = false;
  if (elements.globalBusyPill) {
    elements.globalBusyPill.hidden = false;
    if (label && elements.globalBusyText) {
      elements.globalBusyText.textContent = label;
    }
  }
}

function endBusy() {
  state.activeRequests = Math.max(0, state.activeRequests - 1);
  if (state.activeRequests === 0) {
    if (elements.topLoader) elements.topLoader.hidden = true;
    if (elements.globalBusyPill) elements.globalBusyPill.hidden = true;
  }
}

async function requestJson(path, options = {}) {
  const { silent = false, busyLabel = '', ...fetchOptions } = options;
  if (!silent) beginBusy(busyLabel);
  try {
    const response = await fetch(path, fetchOptions);
    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error(`Unexpected response (${response.status})`);
    }
    if (!response.ok) {
      const err = new Error(payload.error || `Request failed (${response.status})`);
      err.status = response.status;
      throw err;
    }
    return payload;
  } finally {
    if (!silent) endBusy();
  }
}

function renderTableSkeletonRows(tbody, rowCount = 8, colCount = 5) {
  tbody.replaceChildren();
  for (let i = 0; i < rowCount; i++) {
    const tr = node('tr', 'skeleton-row');
    const titleTd = node('td');
    const wrap = node('div', 'skel-title-wrap');
    wrap.append(node('span', 'skeleton-block skel-thumb'));
    const lines = node('div', 'skel-lines');
    lines.append(
      node('div', 'skeleton-block skel-line'),
      node('div', 'skeleton-block skel-line short')
    );
    wrap.append(lines);
    titleTd.append(wrap);
    tr.append(titleTd);

    for (let c = 1; c < colCount; c++) {
      const td = node('td');
      td.append(
        node(
          'div',
          `skeleton-block ${c === 2 || c === 4 ? 'skel-line tiny' : 'skel-line short'}`
        )
      );
      tr.append(td);
    }
    tbody.append(tr);
  }
}

function renderDetailSkeleton(titleHint = 'Loading record…') {
  elements.detailTitle.textContent = titleHint;
  elements.detailId.textContent = 'LOADING…';
  elements.movieDetail.scrollTop = 0;

  const wrap = node('div', 'detail-skel-wrap');
  const banner = node('div', 'loading-banner');
  banner.append(
    node('span', 'mini-spinner'),
    node('span', '', 'Fetching normalized metadata, credits & raw TMDB payload…')
  );

  const hero = node('div', 'detail-skel-hero');
  hero.append(node('div', 'skeleton-block detail-skel-poster'));
  const copy = node('div', 'detail-skel-copy');
  copy.append(
    node('div', 'skeleton-block skel-line'),
    node('div', 'skeleton-block skel-line'),
    node('div', 'skeleton-block skel-line short')
  );
  hero.append(copy);

  const grid = node('div', 'detail-skel-grid');
  for (let i = 0; i < 6; i++) {
    grid.append(node('div', 'skeleton-block detail-skel-stat'));
  }

  wrap.append(banner, hero, grid);
  elements.movieDetail.replaceChildren(wrap);
}

function renderRecSkeleton(
  message = 'Scoring multi-view recommendations…',
  count = 6,
  asSwimlanes = false
) {
  if (!elements.recResultsBody) return;
  const container = node('div');
  const banner = node('div', 'loading-banner');
  banner.append(node('span', 'mini-spinner'), node('span', '', message));
  container.append(banner);

  const makeSkelCard = () => {
    const card = node('div', 'rec-skel-card');
    card.append(node('div', 'skeleton-block rec-skel-poster'));
    const copy = node('div', 'rec-skel-copy');
    copy.append(
      node('div', 'skeleton-block skel-line short'),
      node('div', 'skeleton-block skel-line'),
      node('div', 'skeleton-block skel-line short')
    );
    card.append(copy);
    return card;
  };

  if (asSwimlanes) {
    const stack = node('div', 'swimlane-stack');
    for (let l = 0; l < 2; l++) {
      const block = node('div', 'swimlane-block');
      const head = node('div', 'swimlane-head');
      head.append(node('div', 'skeleton-block skel-line short'));
      const row = node('div', 'swimlane-row');
      for (let i = 0; i < 4; i++) row.append(makeSkelCard());
      block.append(head, row);
      stack.append(block);
    }
    container.append(stack);
  } else {
    const grid = node('div', 'rec-grid');
    for (let i = 0; i < count; i++) grid.append(makeSkelCard());
    container.append(grid);
  }
  elements.recResultsBody.replaceChildren(container);
}

function renderIslandsSkeleton(message = 'Analyzing watch history & Multi-Centroid Taste Islands…') {
  if (!elements.tasteIslandsGrid) return;
  const frag = document.createDocumentFragment();
  for (let i = 0; i < 3; i++) {
    const card = node('div', 'island-skel-card');
    card.append(
      node('div', 'skeleton-block skel-line short'),
      node('div', 'skeleton-block skel-line'),
      node('div', 'skeleton-block skel-line short')
    );
    frag.append(card);
  }
  elements.tasteIslandsGrid.replaceChildren(frag);
  if (elements.userProfileBadge) {
    elements.userProfileBadge.textContent = 'ANALYZING…';
    elements.userProfileBadge.className = 'status-badge running';
  }
  if (elements.userImportSubtitle && message) {
    elements.userImportSubtitle.textContent = message;
  }
}

function setGalaxyLoader(visible, title = 'LOADING CLUSTER GALAXY', detail = '') {
  if (!elements.galaxyLoader) return;
  elements.galaxyLoader.hidden = !visible;
  if (visible) {
    if (elements.galaxyLoaderTitle) elements.galaxyLoaderTitle.textContent = title;
    if (elements.galaxyLoaderDetail) elements.galaxyLoaderDetail.textContent = detail;
  }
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

function clusterColor(clusterId) {
  if (clusterId === null || clusterId === undefined || clusterId < 0) return '#666666';
  return CLUSTER_PALETTE[Math.abs(Number(clusterId)) % CLUSTER_PALETTE.length];
}

function updateSelectedRowHighlight() {
  for (const row of elements.movieRows.querySelectorAll('tr[data-tmdb-id]')) {
    const rowId = Number(row.dataset.tmdbId);
    const rowType = row.dataset.mediaType || 'movie';
    const isSel =
      Boolean(state.selectedKey) &&
      state.selectedKey.tmdbId === rowId &&
      state.selectedKey.mediaType === rowType;
    row.classList.toggle('selected', isSel);
  }
  if (elements.recResultsBody) {
    for (const card of elements.recResultsBody.querySelectorAll('.rec-card[data-tmdb-id]')) {
      const cId = Number(card.dataset.tmdbId);
      const cType = card.dataset.mediaType || 'movie';
      const isSel =
        Boolean(state.selectedKey) &&
        state.selectedKey.tmdbId === cId &&
        state.selectedKey.mediaType === cType;
      card.classList.toggle('selected', isSel);
    }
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

async function loadOverview(silent = false) {
  const payload = await requestJson('/api/overview', {
    silent,
    busyLabel: 'Loading catalog overview…'
  });
  const catalog = payload.catalog;
  elements.databaseName.textContent = payload.database;
  if (elements.databaseSubtitle && catalog.interactionEvents !== undefined) {
    elements.databaseSubtitle.textContent = `SQLite · ${formatNumber(catalog.interactionEvents)} taste events`;
  }
  const totalTitles = catalog.totalTitles !== undefined ? catalog.totalTitles : catalog.movies;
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
  renderProgress(payload.progress);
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
    [elements.progressTrackCombined, running && (targetType === 'all' || mode === 'retry_failed')],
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
  state.selectedKey = { mediaType, tmdbId: Number(tmdbId), title: titleHint || '' };
  updateSelectedRowHighlight();
  renderDetailSkeleton(titleHint || `Loading ${mediaType.toUpperCase()} #${tmdbId}…`);
  showNotice('');
  try {
    let record;
    try {
      record = await requestJson(`/api/media/${mediaType}/${tmdbId}`, {
        busyLabel: `Loading ${titleHint || 'record'}…`
      });
    } catch (err) {
      if (mediaType === 'movie' && err.status === 404) {
        record = await requestJson(`/api/movies/${tmdbId}`, {
          busyLabel: `Loading ${titleHint || 'movie'}…`
        });
      } else {
        throw err;
      }
    }
    state.selectedKey.title = record.title || `#${tmdbId}`;
    renderMediaDetail(record);
    if (state.recMode === 'similar') {
      loadRecommenderView().catch(() => {});
    }
    drawGalaxyCanvas();
  } catch (error) {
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
    // Refresh lightweight views immediately and recompute ML views non-blockingly
    await Promise.all([loadOverview(true), loadMovies(), loadTables()]);
    Promise.all([loadUserProfile(false), loadClusters(false)]).then(() => drawGalaxyCanvas()).catch(() => {});
    loadRecommenderView().catch(() => {});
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

  const rawDetails = node('details', 'detail-raw');
  rawDetails.append(node('summary', '', 'VIEW FULL TMDB RESPONSE'));
  const rawJson = node('pre');
  rawJson.textContent = JSON.stringify(record.raw_payload, null, 2);
  rawDetails.append(rawJson);
  elements.movieDetail.append(rawDetails);
}

// ==========================================
// CINESCOPE USER BACKUP & TASTE ISLANDS
// ==========================================
async function loadUserProfile(showSkeleton = true) {
  if (!elements.userStatsStrip) return;
  if (showSkeleton) renderIslandsSkeleton();

  let profile;
  try {
    profile = await requestJson('/api/cinescope/profile', {
      busyLabel: 'Computing user Taste Islands…'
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

  const c = profile.counts || {};
  const missingHydration = c.libraryMissingHydration || 0;
  elements.userProfileBadge.textContent = profile.hasImportedBackup
    ? `ACTIVE · ${profile.region} · 18+ FILTERED`
    : 'LOCAL EVENTS';
  elements.userProfileBadge.className = `status-badge ${profile.hasImportedBackup ? 'completed' : ''}`;

  if (profile.hasImportedBackup) {
    elements.userImportTitle.textContent = `${profile.displayName} · CineScope v${profile.appVersion || '2.0'}`;
    elements.userImportSubtitle.textContent =
      `Exported ${profile.exportedAt ? profile.exportedAt.slice(0, 10) : 'recently'} · ${formatNumber(c.libraryEnriched)}/${formatNumber(c.libraryTotal)} library titles hydrated with full TMDB features`;
  }

  elements.hydrateLibraryBtn.disabled = missingHydration === 0 || state.ingestionRunning;
  elements.hydrateLibraryBtn.textContent =
    missingHydration > 0
      ? `Hydrate ${formatNumber(missingHydration)} missing titles ↻`
      : 'Library 100% hydrated ✓';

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
        'Import a CineScope backup JSON (or mark catalog titles as Watched/Liked) to compute your Multi-Centroid Taste Islands.'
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
      body: JSON.stringify(parsedJson),
      busyLabel: 'Importing CineScope backup…'
    });
    const missing = result.hydration?.totalMissing || 0;
    const adultDropped = result.adultFilteredCount || 0;
    const adultNote = adultDropped > 0 ? ` (${adultDropped} explicit 18+ items excluded)` : '';
    showNotice(
      `Imported CineScope backup: ${formatNumber(result.totalLibraryTitles)} titles (${result.moviesCount} movies, ${result.tvCount} TV), ${result.favoritePeopleCount} favorite people, ${result.savedUniversesCount + result.savedFranchisesCount} universes/franchises${adultNote}. ${missing > 0 ? `${missing} titles ready for TMDB hydration.` : 'All titles already enriched!'}`
    );
    await refreshDashboard();
  } catch (error) {
    showNotice(`Backup import failed: ${error.message}`);
    loadRunLogs(true).catch(() => {});
  } finally {
    if (elements.backupUploadLabel) elements.backupUploadLabel.classList.remove('is-busy');
    if (labelSpan) labelSpan.textContent = origUploadText;
    elements.backupFileInput.value = '';
  }
}

async function startLibraryHydration() {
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

// ==========================================
// 2D CLUSTER GALAXY (HTML5 CANVAS)
// ==========================================
async function loadClusters(showOverlay = true) {
  if (!elements.clusterCanvas || !state.phase2ApiAvailable) return;
  const mediaFilter = elements.clusterMediaSelect?.value || 'all';
  if (showOverlay) {
    setGalaxyLoader(true, 'LOADING CLUSTER GALAXY', 'Reading 2D UMAP coordinates & thematic micro-clusters…');
  }
  try {
    const snapshot = await requestJson(`/api/clusters?mediaType=${mediaFilter}`, {
      busyLabel: 'Loading 2D cluster map…'
    });
    state.clusterSnapshot = snapshot;

    if (elements.clusterFilter) {
      const prev = elements.clusterFilter.value;
      elements.clusterFilter.replaceChildren(new Option('All thematic clusters', ''));
      for (const cl of snapshot.clusters || []) {
        elements.clusterFilter.add(
          new Option(`#${cl.clusterId} ${cl.label} (${cl.size})`, String(cl.clusterId))
        );
      }
      elements.clusterFilter.value = prev;
    }

    if (!snapshot.available || !snapshot.run) {
      elements.clusterMetaBadge.textContent = 'Click Recompute clusters to project catalog';
      elements.clusterPills.replaceChildren();
      drawGalaxyCanvas();
      return;
    }

    const r = snapshot.run;
    const silPart =
      r.silhouetteScore !== null && r.silhouetteScore !== undefined
        ? ` · Silhouette ${Number(r.silhouetteScore).toFixed(3)}`
        : '';
    elements.clusterMetaBadge.textContent =
      `${r.algorithm.toUpperCase()} · ${formatNumber(r.clusterCount)} clusters · ${formatNumber(r.itemCount)} titles${silPart}`;

    elements.clusterPills.replaceChildren();
    const allPill = node(
      'button',
      `cluster-pill${state.activeGalaxyCluster === null ? ' active' : ''}`,
      `All (${formatNumber(snapshot.points.length)})`
    );
    allPill.type = 'button';
    allPill.addEventListener('click', () => {
      state.activeGalaxyCluster = null;
      state.clusterFilter = '';
      if (elements.clusterFilter) elements.clusterFilter.value = '';
      renderClusterPillSelection();
      drawGalaxyCanvas();
      loadMovies().catch(() => {});
    });
    elements.clusterPills.append(allPill);

    for (const cl of snapshot.clusters || []) {
      const pill = node(
        'button',
        `cluster-pill${state.activeGalaxyCluster === cl.clusterId ? ' active' : ''}`
      );
      pill.type = 'button';
      pill.dataset.clusterId = String(cl.clusterId);
      const swatch = node('span', 'cluster-swatch');
      swatch.style.background = clusterColor(cl.clusterId);
      pill.append(swatch, node('span', '', `${cl.label} · ${cl.size}`));
      pill.addEventListener('click', () => {
        state.activeGalaxyCluster =
          state.activeGalaxyCluster === cl.clusterId ? null : cl.clusterId;
        state.clusterFilter =
          state.activeGalaxyCluster === null ? '' : String(state.activeGalaxyCluster);
        if (elements.clusterFilter) elements.clusterFilter.value = state.clusterFilter;
        state.page = 1;
        renderClusterPillSelection();
        drawGalaxyCanvas();
        loadMovies().catch(() => {});
      });
      elements.clusterPills.append(pill);
    }

    drawGalaxyCanvas();
  } finally {
    setGalaxyLoader(false);
  }
}

function renderClusterPillSelection() {
  for (const btn of elements.clusterPills.querySelectorAll('.cluster-pill')) {
    const cid = btn.dataset.clusterId;
    const isAct =
      cid === undefined
        ? state.activeGalaxyCluster === null
        : Number(cid) === state.activeGalaxyCluster;
    btn.classList.toggle('active', isAct);
  }
}

let renderedPointsCache = [];

function drawGalaxyCanvas() {
  const canvas = elements.clusterCanvas;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const width = Math.max(320, Math.floor(rect.width || 860));
  const height = Math.max(280, Math.floor(rect.height || 390));
  if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
    canvas.width = width * dpr;
    canvas.height = height * dpr;
  }
  const ctx = canvas.getContext('2d');
  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);

  ctx.strokeStyle = 'rgba(255, 255, 255, 0.04)';
  ctx.lineWidth = 1;
  for (let gx = 1; gx < 6; gx++) {
    const x = (width / 6) * gx;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
    ctx.stroke();
  }
  for (let gy = 1; gy < 4; gy++) {
    const y = (height / 4) * gy;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }

  const snap = state.clusterSnapshot;
  renderedPointsCache = [];
  if (!snap || !snap.available || !snap.points || snap.points.length === 0) {
    ctx.fillStyle = '#888888';
    ctx.font = '12px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(
      'Click "Recompute clusters" above to project Movies & TV into 2D space.',
      width / 2,
      height / 2
    );
    ctx.restore();
    return;
  }

  const pad = 28;
  const toScreenX = (x) => pad + ((x + 1) / 2) * (width - pad * 2);
  const toScreenY = (y) => pad + ((1 - (y + 1) / 2)) * (height - pad * 2);

  for (const pt of snap.points) {
    const dimmed =
      state.activeGalaxyCluster !== null && pt.clusterId !== state.activeGalaxyCluster;
    const sx = toScreenX(pt.x);
    const sy = toScreenY(pt.y);
    const isUser = state.highlightUserLibrary && Boolean(pt.userState);
    const isSelected =
      Boolean(state.selectedKey) &&
      state.selectedKey.tmdbId === pt.tmdbId &&
      state.selectedKey.mediaType === pt.mediaType;

    renderedPointsCache.push({ pt, sx, sy });

    if (isUser || isSelected) continue;
    ctx.globalAlpha = dimmed ? 0.1 : 0.68;
    ctx.fillStyle = clusterColor(pt.clusterId);
    ctx.beginPath();
    ctx.arc(sx, sy, pt.mediaType === 'tv' ? 3.2 : 2.5, 0, Math.PI * 2);
    ctx.fill();
  }

  for (const { pt, sx, sy } of renderedPointsCache) {
    const isUser = state.highlightUserLibrary && Boolean(pt.userState);
    const isSelected =
      Boolean(state.selectedKey) &&
      state.selectedKey.tmdbId === pt.tmdbId &&
      state.selectedKey.mediaType === pt.mediaType;
    if (!isUser && !isSelected) continue;

    const dimmed =
      state.activeGalaxyCluster !== null &&
      pt.clusterId !== state.activeGalaxyCluster &&
      !isSelected;
    ctx.globalAlpha = dimmed ? 0.25 : 0.98;
    const radius = isSelected ? 6.5 : pt.userState === 'watched' ? 4.4 : 3.8;
    ctx.fillStyle = isSelected
      ? '#ffffff'
      : pt.userState === 'watched'
        ? '#f5c518'
        : '#e50914';
    ctx.beginPath();
    ctx.arc(sx, sy, radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.lineWidth = isSelected ? 2 : 1;
    ctx.strokeStyle = isSelected ? '#e50914' : '#000000';
    ctx.stroke();
  }

  ctx.globalAlpha = 0.86;
  ctx.font = '600 9.5px Inter, sans-serif';
  ctx.textAlign = 'center';
  const shownClusters = (snap.clusters || []).slice(0, 10);
  for (const cl of shownClusters) {
    if (state.activeGalaxyCluster !== null && cl.clusterId !== state.activeGalaxyCluster) {
      continue;
    }
    const cx = toScreenX(cl.centroidX || 0);
    const cy = toScreenY(cl.centroidY || 0);
    const shortLabel = cl.label.split(' · ')[0];
    const metrics = ctx.measureText(shortLabel);
    const bw = metrics.width + 10;
    ctx.fillStyle = 'rgba(8, 8, 10, 0.80)';
    ctx.fillRect(cx - bw / 2, cy - 17, bw, 14);
    ctx.fillStyle = '#ececec';
    ctx.fillText(shortLabel, cx, cy - 7);
  }

  ctx.restore();
}

function setupGalaxyInteractions() {
  const canvas = elements.clusterCanvas;
  if (!canvas) return;

  const findNearestPoint = (evt) => {
    const rect = canvas.getBoundingClientRect();
    const mx = evt.clientX - rect.left;
    const my = evt.clientY - rect.top;
    let best = null;
    let bestDist2 = 120;
    for (const item of renderedPointsCache) {
      if (
        state.activeGalaxyCluster !== null &&
        item.pt.clusterId !== state.activeGalaxyCluster
      ) {
        continue;
      }
      const dx = item.sx - mx;
      const dy = item.sy - my;
      const d2 = dx * dx + dy * dy;
      if (d2 < bestDist2) {
        bestDist2 = d2;
        best = { ...item, mx, my, rect };
      }
    }
    return best;
  };

  canvas.addEventListener('mousemove', (evt) => {
    const hit = findNearestPoint(evt);
    if (!hit) {
      elements.galaxyTooltip.hidden = true;
      return;
    }
    const { pt, mx, my, rect } = hit;
    elements.galaxyTooltip.replaceChildren(
      node('strong', '', `${pt.title} (${pt.year || '—'})`),
      node(
        'small',
        '',
        `${pt.mediaType.toUpperCase()} · WR ${pt.weightedRating ? Number(pt.weightedRating).toFixed(1) : '—'}${pt.userState ? ` · ★ ${pt.userState.toUpperCase()}` : ''}`
      ),
      node('small', '', pt.clusterLabel)
    );
    elements.galaxyTooltip.style.left = `${Math.min(rect.width - 235, Math.max(8, mx + 12))}px`;
    elements.galaxyTooltip.style.top = `${Math.max(8, my - 46)}px`;
    elements.galaxyTooltip.hidden = false;
  });

  canvas.addEventListener('mouseleave', () => {
    elements.galaxyTooltip.hidden = true;
  });

  canvas.addEventListener('click', (evt) => {
    const hit = findNearestPoint(evt);
    if (hit) {
      selectMedia(hit.pt.mediaType, hit.pt.tmdbId, hit.pt.title);
    }
  });

  window.addEventListener('resize', () => drawGalaxyCanvas());
}

async function triggerClusteringRun() {
  elements.runClusteringBtn.disabled = true;
  elements.runClusteringBtn.textContent = 'Computing UMAP + clusters…';
  showNotice('');
  const algorithm = elements.clusterAlgoSelect?.value || 'hdbscan';
  const mediaFilter = elements.clusterMediaSelect?.value || 'all';
  const gran = Number(elements.clusterParamSelect?.value || 22);
  const nClusters = gran <= 14 ? 18 : gran >= 35 ? 10 : 14;

  setGalaxyLoader(
    true,
    `RUNNING ${algorithm.toUpperCase()} + 2D UMAP`,
    'Building TF-IDF/SVD embeddings, projecting 2D manifold, and auto-labeling cinema micro-clusters…'
  );
  try {
    await requestJson('/api/clusters/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        algorithm,
        mediaFilter,
        minClusterSize: gran,
        nClusters,
        assignOutliers: true,
        dsOnly: true
      }),
      busyLabel: 'Computing UMAP + HDBSCAN clusters…'
    });
    state.activeGalaxyCluster = null;
    await Promise.all([
      loadClusters(false),
      loadOverview(true),
      loadMovies(),
      loadTables(),
      loadRecommenderView(),
      loadRunLogs(true)
    ]);
  } catch (error) {
    showNotice(error.message);
    loadRunLogs(true).catch(() => {});
  } finally {
    setGalaxyLoader(false);
    elements.runClusteringBtn.disabled = false;
    elements.runClusteringBtn.textContent = 'Recompute clusters ✦';
  }
}

// ==========================================
// MULTI-SCENARIO RECOMMENDER LAB
// ==========================================
function setRecTab(mode) {
  state.recMode = mode;
  for (const tab of elements.recScenarioTabs?.querySelectorAll('[data-rec-mode]') || []) {
    tab.classList.toggle('active', tab.dataset.recMode === mode);
  }
  if (elements.recVibeControls) elements.recVibeControls.hidden = mode !== 'vibe';
  if (elements.recSimilarControls) elements.recSimilarControls.hidden = mode !== 'similar';
  loadRecommenderView().catch((err) => showNotice(err.message));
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

async function loadRecommenderView() {
  if (!elements.recResultsBody || !state.phase2ApiAvailable) return;
  const mode = state.recMode;
  const mediaFilter = elements.recMediaFilter?.value || 'all';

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
        limit: '12'
      });
      const payload = await requestJson(`/api/recommendations/vibe?${params}`, {
        busyLabel: 'Searching semantic vibe…'
      });
      renderRecCardsGrid(payload.results, 'No catalog items matched that semantic vibe query.');
    } finally {
      if (elements.runVibeBtn) elements.runVibeBtn.disabled = false;
    }
    return;
  }

  const skelMsg =
    mode === 'lanes'
      ? 'Synthesizing personalized CineScope Swimlanes from your Taste Islands…'
      : mode === 'watchlist'
        ? 'Ranking your saved Watchlist with CineMatch scoring…'
        : 'Scoring MMR-diversified picks across your Taste Islands…';
  renderRecSkeleton(skelMsg, 6, mode === 'lanes');

  const params = new URLSearchParams({
    mode,
    mediaType: mediaFilter,
    limit: '16'
  });
  const payload = await requestJson(`/api/recommendations/personal?${params}`, {
    busyLabel: 'Scoring personal recommendations…'
  });

  if (mode === 'lanes') {
    elements.recResultsBody.replaceChildren();
    const lanes = payload.lanes || [];
    if (lanes.length === 0) {
      elements.recResultsBody.append(
        node(
          'div',
          'empty-inline',
          'Need at least a few enriched watched/liked titles to synthesize personalized CineScope Swimlanes.'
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

// ==========================================
// 7 DAILY EXPORTS HUB & INGESTION PIPELINE
// ==========================================
async function loadExportsHub() {
  if (!elements.exportsHubGrid || !state.phase2ApiAvailable) return;
  try {
    const payload = await requestJson('/api/exports', { silent: true });
    const isRunning = payload.refresh?.status === 'running';
    const activeKind = payload.refresh?.exportKind;
    const currentKind = payload.refresh?.currentKind;
    const currentLabel = payload.refresh?.currentLabel;
    const completedCount = payload.refresh?.completedCount || 0;
    const totalCount = payload.refresh?.totalCount || 7;
    if (elements.syncAllExportsBtn) {
      elements.syncAllExportsBtn.disabled = isRunning || state.ingestionRunning;
      elements.syncAllExportsBtn.textContent =
        isRunning && activeKind === 'all_entities'
          ? currentLabel
            ? `Syncing ${completedCount + 1}/${totalCount}: ${currentLabel}…`
            : 'Syncing all 7 exports…'
          : 'Sync all 7 daily exports ↻';
    }
    elements.exportsHubGrid.replaceChildren();
    for (const exp of payload.exports || []) {
      const card = node('div', 'export-kind-card');
      const top = node('div', 'export-kind-top');
      top.append(
        node('strong', '', exp.label),
        node('span', 'export-kind-rows', `${formatNumber(exp.dbRows)} rows`)
      );
      const meta = node(
        'div',
        'export-kind-meta',
        exp.localFile ? `Snapshot: ${exp.localFile}` : `${exp.prefix}_MM_DD_YYYY.json.gz`
      );
      const thisRunning =
        isRunning &&
        (activeKind === exp.exportKind ||
          (activeKind === 'all_entities' && currentKind === exp.exportKind));
      const queuedInAll =
        isRunning && activeKind === 'all_entities' && currentKind !== exp.exportKind;
      const btn = node(
        'button',
        'export-sync-link',
        thisRunning
          ? 'Syncing snapshot…'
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
    // Ignore if Phase 1 server process is still active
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
  if (elements.retryFailedBtn && state.lastFailedCount !== undefined) {
    elements.retryFailedBtn.disabled =
      state.ingestionRunning || state.exportRefreshRunning || state.lastFailedCount === 0;
  }
}

async function refreshDashboard() {
  if (elements.refreshButton) elements.refreshButton.classList.add('spinning');
  try {
    // Stage 1: Paint fast SQLite catalog & overview panels immediately (<50ms)
    await Promise.all([
      loadOverview(),
      loadTables(),
      loadGenres(),
      loadMovies(),
      refreshIngestion(true),
      refreshExport(true)
    ]);

    // Stage 2: Load ML-backed panels progressively with their own skeleton loaders
    await Promise.all([
      loadUserProfile(true),
      loadClusters(true),
      loadRecommenderView(),
      loadExportsHub(),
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
      `${formatNumber(d.libraryPending + d.libraryFailed)} library pending/failed`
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
  } catch {
    // Ignore on pre-restart server process
  }
}

async function triggerDatabaseHeal() {
  if (!elements.healDbBtn) return;
  elements.healDbBtn.disabled = true;
  const orig = elements.healDbBtn.textContent;
  elements.healDbBtn.textContent = 'Verifying…';
  showNotice('');
  try {
    const res = await requestJson('/api/diagnostics/heal', {
      method: 'POST',
      busyLabel: 'Verifying & healing SQLite catalog integrity…'
    });
    const h = res.healed || {};
    const d = res.diagnostics || {};
    showNotice(
      `Database verified (${d.sqliteQuickCheckOk ? 'SQLite OK' : 'Warning'}): reset ${h.strandedReset || 0} stranded fetches, healed ${h.backfilledFetchedState || 0} unindexed & ${h.phantomFetchedCleared || 0} phantom states. ${d.failedRetryable || 0} retryable failed records.`
    );
    await Promise.all([
      loadOverview(true),
      loadDiagnostics(true),
      loadTables(),
      loadUserProfile(false),
      loadRunLogs(true)
    ]);
  } catch (err) {
    showNotice(`Integrity check failed: ${err.message}`);
  } finally {
    elements.healDbBtn.disabled = false;
    elements.healDbBtn.textContent = orig;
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
    run.runType === 'retry_failed'
  ) {
    const failBit = m.failed ? ` · failed ${formatNumber(m.failed)}` : '';
    return `Attempted ${formatNumber(m.processed)} · stored ${formatNumber(m.stored)} · 404 ${formatNumber(m.notFound)}${failBit}`;
  }
  if (run.runType === 'diagnostics') {
    return `${m.healthy ? 'SQLite healthy' : 'Repaired anomalies'} · stranded=${m.strandedReset || 0}, retryable=${m.failedRetryable || 0}`;
  }
  if (run.runType === 'cinescope_import') {
    const adultBit = m.adultFilteredCount ? ` · ${m.adultFilteredCount} 18+ excluded` : '';
    return `${formatNumber(m.totalLibraryTitles)} titles (${m.moviesCount || 0}M / ${m.tvCount || 0}TV)${adultBit}`;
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
  elements.runBatch.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildIngestionRequestPayload()),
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
  showNotice('');
  try {
    await requestJson('/api/ingestion/stop', {
      method: 'POST',
      busyLabel: 'Stopping extraction…'
    });
    await Promise.all([refreshIngestion(), loadRunLogs(true)]);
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
    const sections = [
      'overview',
      'catalog',
      'user-lab',
      'clusters',
      'recommender',
      'pipeline',
      'run-logs',
      'tables'
    ]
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

elements.refreshButton.addEventListener('click', () => {
  showNotice('');
  refreshDashboard();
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
    loadRecommenderView().catch((err) => showNotice(err.message));
  });
}
if (elements.includeCollectionToggle) {
  elements.includeCollectionToggle.addEventListener('change', () => {
    state.includeCollection = elements.includeCollectionToggle.checked;
    loadRecommenderView().catch((err) => showNotice(err.message));
  });
}
if (elements.runVibeBtn) {
  elements.runVibeBtn.addEventListener('click', () => {
    loadRecommenderView().catch((err) => showNotice(err.message));
  });
}
if (elements.vibeQueryInput) {
  elements.vibeQueryInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      loadRecommenderView().catch((err) => showNotice(err.message));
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
if (elements.healDbBtn) {
  elements.healDbBtn.addEventListener('click', triggerDatabaseHeal);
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
  const prevIngestion = state.ingestionRunning;
  const prevExport = state.exportRefreshRunning;
  try {
    await Promise.all([
      loadOverview(true),
      refreshIngestion(true),
      refreshExport(true)
    ]);

    if (state.exportRefreshRunning) {
      await Promise.all([loadExportsHub(), loadRunLogs(true)]);
    } else if (prevExport && !state.exportRefreshRunning) {
      // Export sync just finished: synchronize top progress banner, 7-exports grid, tables, catalog & logs!
      await Promise.all([
        loadOverview(true),
        refreshExport(true),
        loadExportsHub(),
        loadTables(),
        loadGenres(),
        loadMovies(),
        loadRunLogs(true)
      ]);
    }

    if (state.ingestionRunning) {
      await loadRunLogs(true);
    } else if (prevIngestion && !state.ingestionRunning) {
      // Extraction or library hydration just finished: synchronize all catalog, user, diagnostics & ML views!
      await Promise.all([
        loadOverview(true),
        loadDiagnostics(true),
        loadTables(),
        loadGenres(),
        loadMovies(),
        loadUserProfile(false),
        loadRecommenderView(),
        loadClusters(false),
        loadRunLogs(true)
      ]);
    }
  } catch {
    // Silent background poll resilience
  }
}

setupSidebarNavigation();
setupGalaxyInteractions();
refreshDashboard();
window.setInterval(pollLiveStatus, 3000);
