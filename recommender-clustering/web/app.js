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
  clusterProjectionDirty: false,
  clusterProjectionRunning: false,
  clusterStatusTimer: null,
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
  latestLogText: '',
  pollInFlight: false,
  pollTick: 0,
  detailAbortController: null,
  recResultsComputed: false,
  hasActiveBackup: false,
  uploadedBackupName: null,
  lastFailedCount: 0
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
    description:
      'Inspect retryable failed TMDB requests, unhydrated CineScope user library titles, and policy-filtered rejections (excluded from catalog & data science).',
    categories: [
      { id: 'failed_records', label: 'Failed (retryable)' },
      { id: 'missing_library', label: 'Unhydrated user library' },
      { id: 'rejected_records', label: 'Rejected (Policy Filtered)' }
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
  clearBackupBtn: document.querySelector('#clear-backup-btn'),
  userStatsStrip: document.querySelector('#user-stats-strip'),
  userDnaSection: document.querySelector('#user-dna-section'),
  tasteIslandsGrid: document.querySelector('#taste-islands-grid'),
  userExtrasDrawer: document.querySelector('#user-extras-drawer'),
  userExtrasBody: document.querySelector('#user-extras-body'),
  // Cluster Galaxy
  clusterMetaBadge: document.querySelector('#cluster-meta-badge'),
  clusterAlgoSelect: document.querySelector('#cluster-algo-select'),
  clusterMediaSelect: document.querySelector('#cluster-media-select'),
  clusterParamSelect: document.querySelector('#cluster-param-select'),
  highlightUserToggle: document.querySelector('#highlight-user-toggle'),
  runClusteringBtn: document.querySelector('#run-clustering-btn'),
  clusterCanvas: document.querySelector('#cluster-canvas'),
  galaxyOrbitBtn: document.querySelector('#galaxy-orbit-btn'),
  galaxyResetBtn: document.querySelector('#galaxy-reset-btn'),
  galaxyPointCount: document.querySelector('#galaxy-point-count'),
  galaxyRefreshState: document.querySelector('#galaxy-refresh-state'),
  galaxyLoader: document.querySelector('#galaxy-loader'),
  galaxyLoaderTitle: document.querySelector('#galaxy-loader-title'),
  galaxyLoaderDetail: document.querySelector('#galaxy-loader-detail'),
  galaxyTooltip: document.querySelector('#galaxy-tooltip'),
  clusterPills: document.querySelector('#cluster-pills'),
  clusterStage: document.querySelector('#cluster-stage'),
  clusterStageNote: document.querySelector('#cluster-stage-note'),
  // Recommender Lab
  recMediaFilter: document.querySelector('#rec-media-filter'),
  recAvailabilityFilter: document.querySelector('#rec-availability-filter'),
  recScenarioTabs: document.querySelector('#rec-scenario-tabs'),
  recVibeControls: document.querySelector('#rec-vibe-controls'),
  vibeQueryInput: document.querySelector('#vibe-query-input'),
  runVibeBtn: document.querySelector('#run-vibe-btn'),
  recSimilarControls: document.querySelector('#rec-similar-controls'),
  similarSeedLabel: document.querySelector('#similar-seed-label'),
  includeCollectionToggle: document.querySelector('#include-collection-toggle'),
  clearSelectedBtn: document.querySelector('#clear-selected-btn'),
  clearDetailBtn: document.querySelector('#clear-detail-btn'),
  runRecommenderBtn: document.querySelector('#run-recommender-btn'),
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
  miningHubGrid: document.querySelector('#mining-hub-grid'),
  refreshMiningHubBtn: document.querySelector('#refresh-mining-hub-btn'),
  exportsSyncProgress: document.querySelector('#exports-sync-progress'),
  exportsSyncPhaseLabel: document.querySelector('#exports-sync-phase-label'),
  exportsSyncPercent: document.querySelector('#exports-sync-percent'),
  exportsSyncBar: document.querySelector('#exports-sync-bar'),
  syncAllExportsBtn: document.querySelector('#sync-all-exports-btn'),
  progressBar: document.querySelector('#catalog-progress-bar'),
  ingestionActivity: document.querySelector('#ingestion-activity'),
  ingestionActivityLabel: document.querySelector('#ingestion-activity-label'),
  ingestionActivityDetail: document.querySelector('#ingestion-activity-detail'),
  bannerStopBtn: document.querySelector('#banner-stop-btn'),
  integritySummary: document.querySelector('#integrity-summary'),
  healProgressWrap: document.querySelector('#heal-progress-wrap'),
  healProgressLabel: document.querySelector('#heal-progress-label'),
  healProgressPercent: document.querySelector('#heal-progress-percent'),
  healProgressBar: document.querySelector('#heal-progress-bar'),
  healConfirmDialog: document.querySelector('#heal-confirm-dialog'),
  closeHealConfirm: document.querySelector('#close-heal-confirm'),
  cancelHealBtn: document.querySelector('#cancel-heal-btn'),
  confirmHealBtn: document.querySelector('#confirm-heal-btn'),
  healEstimateTime: document.querySelector('#heal-estimate-time'),
  healEstimateNote: document.querySelector('#heal-estimate-note'),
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
  if (elements.clearDetailBtn) elements.clearDetailBtn.disabled = false;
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

function renderIslandsSkeleton(message = 'Analyzing watch history and building taste clusters…') {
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

function setGalaxyLoader(visible, title = 'LOADING 3D GALAXY', detail = '') {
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

// ==========================================
// 3D CLUSTER GALAXY (WEBGL2 + COLUMNAR BUFFERS)
// ==========================================
let galaxyClusterLabels = new Map();

function galaxyPointCount(snapshot = state.clusterSnapshot) {
  if (!snapshot) return 0;
  if (snapshot.columns) return snapshot.columns.count || 0;
  return snapshot.points ? snapshot.points.length : 0;
}

function getGalaxyPoint(index, snapshot = state.clusterSnapshot) {
  if (!snapshot || index < 0) return null;
  if (snapshot.columns) {
    const c = snapshot.columns;
    if (index >= (c.count || 0)) return null;
    const cid = c.clusterId[index];
    const ucode = c.userState[index];
    return {
      mediaType: c.mediaType[index] === 1 ? 'tv' : 'movie',
      tmdbId: c.tmdbId[index],
      clusterId: cid,
      clusterLabel: galaxyClusterLabels.get(Number(cid)) || 'Unclustered',
      x: c.x[index],
      y: c.y[index],
      z: c.z[index],
      title: c.title[index],
      year: c.year[index],
      weightedRating: c.weightedRating[index],
      posterPath: c.posterPath ? (c.posterPath[index] || null) : null,
      userState: ucode === 1 ? 'watched' : ucode === 2 ? 'watchlist' : null
    };
  }
  return snapshot.points?.[index] || null;
}

async function loadClusters(showOverlay = true) {
  if (!elements.clusterCanvas || !state.phase2ApiAvailable) return;
  const mediaFilter = elements.clusterMediaSelect?.value || 'all';
  if (showOverlay) {
    setGalaxyLoader(true, 'LOADING 3D GALAXY', 'Loading the 3D cluster projection…');
  }
  try {
    const snapshot = await requestJson(`/api/clusters?mediaType=${mediaFilter}`, {
      busyLabel: 'Loading 3D cluster galaxy…'
    });
    state.clusterSnapshot = snapshot;
    galaxyTooltipPointIndex = -1;
    state.clusterProjectionDirty = Boolean(snapshot.projectionDirty);
    state.clusterProjectionRunning = Boolean(snapshot.projectionRunning);
    galaxyClusterLabels = new Map(
      (snapshot.clusters || []).map((cl) => [Number(cl.clusterId), cl.label])
    );
    const totalPts = galaxyPointCount(snapshot);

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
      elements.clusterMetaBadge.textContent = 'Not computed yet';
      elements.clusterPills.replaceChildren();
      if (elements.galaxyPointCount) elements.galaxyPointCount.textContent = '0 TITLES';
      if (elements.galaxyRefreshState) {
        elements.galaxyRefreshState.textContent = snapshot.projectionRunning
          ? 'BUILDING PROJECTION'
          : snapshot.projectionDirty
            ? 'READY TO RECOMPUTE'
            : 'NO PROJECTION YET';
      }
      drawGalaxyCanvas();
      if (snapshot.projectionRunning) startClusterStatusPolling();
      else stopClusterStatusPolling();
      return;
    }

    const r = snapshot.run;
    const silPart =
      r.silhouetteScore !== null && r.silhouetteScore !== undefined
        ? ` · Silhouette ${Number(r.silhouetteScore).toFixed(3)}`
        : '';
    elements.clusterMetaBadge.textContent =
      `${r.algorithm.toUpperCase()} · ${formatNumber(r.clusterCount)} clusters · ${formatNumber(r.itemCount)} titles${silPart}`;
    if (elements.galaxyPointCount) {
      elements.galaxyPointCount.textContent = `${formatNumber(totalPts)} TITLES`;
    }
    if (elements.galaxyRefreshState) {
      elements.galaxyRefreshState.textContent = snapshot.projectionRunning
        ? 'UPDATING CATALOG'
        : snapshot.projectionDirty
          ? 'NEW DATA · CLICK RECOMPUTE'
          : 'COLUMNAR · GPU RENDERED';
    }

    elements.clusterPills.replaceChildren();
    const allPill = node(
      'button',
      `cluster-pill${state.activeGalaxyCluster === null ? ' active' : ''}`,
      `All titles (${formatNumber(totalPts)})`
    );
    allPill.type = 'button';
    allPill.addEventListener('click', () => {
      state.activeGalaxyCluster = null;
      state.clusterFilter = '';
      if (elements.clusterFilter) elements.clusterFilter.value = '';
      renderClusterPillSelection();
      flyGalaxyTo(0, 0, 0, 3.25);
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
        flyGalaxyToCluster(state.activeGalaxyCluster);
        loadMovies().catch(() => {});
      });
      elements.clusterPills.append(pill);
    }

    drawGalaxyCanvas();
    if (snapshot.projectionRunning) {
      startClusterStatusPolling();
    } else {
      stopClusterStatusPolling();
    }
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

const galaxyVertexShader = `#version 300 es
precision highp float;
layout(location = 0) in vec3 a_position;
layout(location = 1) in vec4 a_color;
layout(location = 2) in float a_size;
layout(location = 3) in int a_clusterId;
uniform float u_yaw;
uniform float u_pitch;
uniform float u_distance;
uniform vec3 u_target;
uniform float u_aspect;
uniform float u_pixelRatio;
uniform int u_selectedIndex;
uniform int u_pickMode;
out vec4 v_color;
flat out int v_clusterId;
flat out uint v_id;
flat out int v_selected;
void main() {
  vec3 pos = a_position - u_target;
  float cy = cos(u_yaw);
  float sy = sin(u_yaw);
  float cp = cos(u_pitch);
  float sp = sin(u_pitch);
  vec3 rotated = vec3(
    pos.x * cy - pos.z * sy,
    pos.x * sy * sp + pos.y * cp + pos.z * cy * sp,
    pos.x * sy * cp - pos.y * sp + pos.z * cy * cp
  );
  float depth = u_distance - rotated.z;
  if (depth <= 0.08) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    gl_PointSize = 0.0;
    return;
  }
  float focal = 1.65;
  gl_Position = vec4(
    rotated.x * focal / u_aspect,
    rotated.y * focal,
    depth * 1.0134 - 0.1611,
    depth
  );
  gl_PointSize = clamp(a_size * u_pixelRatio * 2.2 / depth, 2.0, 18.0);
  if (u_pickMode == 1) gl_PointSize = min(gl_PointSize * 1.6, 24.0);
  if (gl_VertexID == u_selectedIndex) gl_PointSize = min(gl_PointSize * 1.8, 20.0);
  v_selected = gl_VertexID == u_selectedIndex ? 1 : 0;
  v_color = v_selected == 1 ? vec4(1.0) : a_color;
  v_clusterId = a_clusterId;
  v_id = uint(gl_VertexID) + 1u;
}
`;

const galaxyFragmentShader = `#version 300 es
precision highp float;
precision highp int;
in vec4 v_color;
flat in int v_clusterId;
flat in uint v_id;
flat in int v_selected;
uniform int u_activeCluster;
uniform int u_pickMode;
out vec4 outColor;
void main() {
  float radius = length(gl_PointCoord - vec2(0.5)) * 2.0;
  if (radius > 1.0) discard;
  if (u_pickMode == 1) {
    if (u_activeCluster != -2 && v_clusterId != u_activeCluster) discard;
    uint id = v_id;
    outColor = vec4(
      float(id & 255u) / 255.0,
      float((id >> 8u) & 255u) / 255.0,
      float((id >> 16u) & 255u) / 255.0,
      float((id >> 24u) & 255u) / 255.0
    );
    return;
  }
  float alpha = v_color.a;
  if (u_activeCluster != -2 && v_clusterId != u_activeCluster && v_selected == 0) alpha *= 0.09;
  float glow = exp(-radius * 4.2);
  float core = 1.0 - smoothstep(0.15, 1.0, radius);
  outColor = vec4(
    v_color.rgb * (0.72 + core * 1.1),
    alpha * (0.32 + glow * 0.68)
  );
}
`;

const GALAXY_MIN_DISTANCE = 0.35;
const GALAXY_MAX_DISTANCE = 8.5;
const galaxyCamera = {
  yaw: -0.5,
  pitch: 0.3,
  distance: 3.25,
  target: [0, 0, 0],
  orbit: true
};
let galaxyFlyFrame = 0;
let galaxyDragMode = null;
let galaxyTooltipPointIndex = -1;
const galaxyBuffers = {};
let galaxyGl = null;
let galaxyRendererUnavailable = false;
let galaxyRenderFailed = false;
let galaxyProgram = null;
let galaxyUniforms = null;
let galaxyPickingTarget = null;
let galaxyUploadedSnapshot = null;
let galaxyUploadedHighlightState = null;
let galaxyUploadedSelectionKey = null;
let galaxySelectedIndex = -1;
let galaxyAnimationFrame = 0;
let galaxyLastFrameTime = 0;
let galaxyPointer = null;
let galaxyLastHitIndex = -1;
let galaxyDragging = false;
let galaxyMovedDuringDrag = false;
let galaxyHoverFramePending = false;

function createGalaxyShader(gl, type, source) {
  const shader = gl.createShader(type);
  if (!shader) throw new Error('WebGL could not allocate a cluster shader.');
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const message = gl.getShaderInfoLog(shader) || 'Unknown shader compilation error.';
    gl.deleteShader(shader);
    throw new Error(`3D galaxy shader compilation failed: ${message}`);
  }
  return shader;
}

function initializeGalaxyRenderer() {
  if (galaxyGl) return true;
  if (galaxyRendererUnavailable || galaxyRenderFailed) return false;
  const canvas = elements.clusterCanvas;
  if (!canvas) return false;
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: true, premultipliedAlpha: false });
  if (!gl) {
    galaxyRendererUnavailable = true;
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.fillStyle = '#a8a8b4';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('This browser does not support WebGL2.', canvas.width / 2, canvas.height / 2);
    }
    if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'WEBGL2 UNAVAILABLE';
    return false;
  }

  const vertex = createGalaxyShader(gl, gl.VERTEX_SHADER, galaxyVertexShader);
  const fragment = createGalaxyShader(gl, gl.FRAGMENT_SHADER, galaxyFragmentShader);
  const program = gl.createProgram();
  if (!program) throw new Error('WebGL could not allocate the cluster program.');
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const message = gl.getProgramInfoLog(program) || 'Unknown program link error.';
    gl.deleteProgram(program);
    throw new Error(`3D galaxy program linking failed: ${message}`);
  }

  galaxyGl = gl;
  galaxyProgram = program;
  galaxyUniforms = {
    yaw: gl.getUniformLocation(program, 'u_yaw'),
    pitch: gl.getUniformLocation(program, 'u_pitch'),
    distance: gl.getUniformLocation(program, 'u_distance'),
    target: gl.getUniformLocation(program, 'u_target'),
    aspect: gl.getUniformLocation(program, 'u_aspect'),
    pixelRatio: gl.getUniformLocation(program, 'u_pixelRatio'),
    selectedIndex: gl.getUniformLocation(program, 'u_selectedIndex'),
    activeCluster: gl.getUniformLocation(program, 'u_activeCluster'),
    pickMode: gl.getUniformLocation(program, 'u_pickMode')
  };
  for (const name of ['position', 'color', 'size', 'cluster']) {
    galaxyBuffers[name] = gl.createBuffer();
    if (!galaxyBuffers[name]) throw new Error(`WebGL could not allocate the ${name} buffer.`);
  }
  return true;
}

function parseGalaxyColor(value) {
  const match = /^#?([0-9a-f]{6})$/i.exec(value || '');
  if (!match) return [120, 160, 255];
  const hex = match[1];
  return [
    Number.parseInt(hex.slice(0, 2), 16),
    Number.parseInt(hex.slice(2, 4), 16),
    Number.parseInt(hex.slice(4, 6), 16)
  ];
}

function pointMatchesSelection(point) {
  return Boolean(point && state.selectedKey) &&
    state.selectedKey.tmdbId === point.tmdbId &&
    state.selectedKey.mediaType === point.mediaType;
}

function uploadGalaxyPoints() {
  const gl = galaxyGl;
  const snapshot = state.clusterSnapshot;
  if (!gl || !snapshot) return;
  const count = galaxyPointCount(snapshot);
  const cols = snapshot.columns;
  const selectionKey = state.selectedKey
    ? `${state.selectedKey.mediaType}:${state.selectedKey.tmdbId}`
    : '';
  if (galaxyUploadedSnapshot === snapshot && galaxyUploadedHighlightState === state.highlightUserLibrary) {
    if (galaxyUploadedSelectionKey !== selectionKey) {
      galaxySelectedIndex = -1;
      if (state.selectedKey) {
        const selIsTv = state.selectedKey.mediaType === 'tv' ? 1 : 0;
        const selId = state.selectedKey.tmdbId;
        for (let i = 0; i < count; i++) {
          if (cols) {
            if (cols.tmdbId[i] === selId && cols.mediaType[i] === selIsTv) {
              galaxySelectedIndex = i;
              break;
            }
          } else if (pointMatchesSelection(snapshot.points[i])) {
            galaxySelectedIndex = i;
            break;
          }
        }
      }
      galaxyUploadedSelectionKey = selectionKey;
    }
    return;
  }

  const positions = new Float32Array(count * 3);
  const colors = new Uint8Array(count * 4);
  const sizes = new Float32Array(count);
  const clusters = new Int32Array(count);
  const basePointSize = count > 100_000
    ? 2.4
    : count > 30_000
      ? 2.8
      : count > 10_000
        ? 3.4
        : count > 1_000
          ? 4.8
          : 8.0;
  galaxySelectedIndex = -1;

  for (let i = 0; i < count; i++) {
    let x, y, z, cid, ustate, mtype, tid;
    if (cols) {
      x = cols.x[i] || 0;
      y = cols.y[i] || 0;
      z = cols.z[i] || 0;
      cid = cols.clusterId[i];
      const ucode = cols.userState[i];
      ustate = ucode === 1 ? 'watched' : ucode === 2 ? 'watchlist' : null;
      mtype = cols.mediaType[i] === 1 ? 'tv' : 'movie';
      tid = cols.tmdbId[i];
    } else {
      const point = snapshot.points[i];
      x = Number(point.x) || 0;
      y = Number(point.y) || 0;
      z = Number(point.z) || 0;
      cid = Number(point.clusterId);
      ustate = point.userState;
      mtype = point.mediaType;
      tid = point.tmdbId;
    }

    positions[i * 3] = x;
    positions[i * 3 + 1] = y;
    positions[i * 3 + 2] = z;
    clusters[i] = Number(cid);

    let color;
    if (state.highlightUserLibrary && ustate === 'watched') color = [245, 197, 24];
    else if (state.highlightUserLibrary && ustate === 'watchlist') color = [229, 9, 20];
    else color = parseGalaxyColor(clusterColor(cid));
    colors.set([...color, ustate && state.highlightUserLibrary ? 255 : 218], i * 4);
    sizes[i] = ustate && state.highlightUserLibrary ? basePointSize * 1.45 : basePointSize;

    if (
      galaxySelectedIndex < 0 &&
      state.selectedKey &&
      state.selectedKey.tmdbId === tid &&
      state.selectedKey.mediaType === mtype
    ) {
      galaxySelectedIndex = i;
    }
  }

  const attributes = [
    ['position', positions, 0, 3, gl.FLOAT, false],
    ['color', colors, 1, 4, gl.UNSIGNED_BYTE, true],
    ['size', sizes, 2, 1, gl.FLOAT, false],
    ['cluster', clusters, 3, 1, gl.INT, false]
  ];
  for (const [name, data, location, attrCount, type, normalized] of attributes) {
    gl.bindBuffer(gl.ARRAY_BUFFER, galaxyBuffers[name]);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(location);
    if (name === 'cluster') gl.vertexAttribIPointer(location, attrCount, type, 0, 0);
    else gl.vertexAttribPointer(location, attrCount, type, normalized, 0, 0);
  }
  galaxyUploadedSnapshot = snapshot;
  galaxyUploadedHighlightState = state.highlightUserLibrary;
  galaxyUploadedSelectionKey = selectionKey;
  if (elements.galaxyPointCount) elements.galaxyPointCount.textContent = `${formatNumber(count)} TITLES`;
}

function ensureGalaxyPickingTarget() {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  if (!gl || !canvas) return null;
  if (galaxyPickingTarget && galaxyPickingTarget.width === canvas.width && galaxyPickingTarget.height === canvas.height) {
    return galaxyPickingTarget;
  }
  if (galaxyPickingTarget) {
    gl.deleteTexture(galaxyPickingTarget.texture);
    gl.deleteRenderbuffer(galaxyPickingTarget.depth);
    gl.deleteFramebuffer(galaxyPickingTarget.framebuffer);
  }
  const framebuffer = gl.createFramebuffer();
  const texture = gl.createTexture();
  const depth = gl.createRenderbuffer();
  if (!framebuffer || !texture || !depth) throw new Error('WebGL could not allocate the picking buffer.');
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, canvas.width, canvas.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
  gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
  gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, canvas.width, canvas.height);
  gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
  gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    throw new Error('WebGL could not create the galaxy picking framebuffer.');
  }
  galaxyPickingTarget = { framebuffer, texture, depth, width: canvas.width, height: canvas.height };
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  return galaxyPickingTarget;
}

function galaxyActiveClusterId() {
  return state.activeGalaxyCluster === null ? -2 : Number(state.activeGalaxyCluster);
}

function drawGalaxyPass(pickMode = false) {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  const snapshot = state.clusterSnapshot;
  if (!gl || !canvas) return;
  const rect = canvas.getBoundingClientRect();
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.max(1, Math.floor((rect.width || 900) * pixelRatio));
  const height = Math.max(1, Math.floor((rect.height || 540) * pixelRatio));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    galaxyPickingTarget = null;
  }

  gl.bindFramebuffer(gl.FRAMEBUFFER, pickMode ? ensureGalaxyPickingTarget()?.framebuffer || null : null);
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clearColor(0, 0, 0, pickMode ? 0 : 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  const count = galaxyPointCount(snapshot);
  if (!count) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return;
  }
  gl.useProgram(galaxyProgram);
  gl.uniform1f(galaxyUniforms.yaw, galaxyCamera.yaw);
  gl.uniform1f(galaxyUniforms.pitch, galaxyCamera.pitch);
  gl.uniform1f(galaxyUniforms.distance, galaxyCamera.distance);
  gl.uniform3f(
    galaxyUniforms.target,
    galaxyCamera.target[0],
    galaxyCamera.target[1],
    galaxyCamera.target[2]
  );
  gl.uniform1f(galaxyUniforms.aspect, canvas.width / canvas.height);
  gl.uniform1f(galaxyUniforms.pixelRatio, pixelRatio);
  gl.uniform1i(galaxyUniforms.selectedIndex, galaxySelectedIndex);
  gl.uniform1i(galaxyUniforms.activeCluster, galaxyActiveClusterId());
  gl.uniform1i(galaxyUniforms.pickMode, pickMode ? 1 : 0);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  if (pickMode) gl.disable(gl.BLEND);
  else {
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
  }
  gl.drawArrays(gl.POINTS, 0, count);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
}

function drawGalaxyCanvas() {
  try {
    if (!initializeGalaxyRenderer()) {
      if (galaxyRendererUnavailable && galaxyCamera.orbit) setGalaxyOrbit(false);
      return;
    }
    uploadGalaxyPoints();
    drawGalaxyPass(false);
  } catch (error) {
    galaxyRenderFailed = true;
    window.cancelAnimationFrame(galaxyAnimationFrame);
    galaxyCamera.orbit = false;
    if (elements.galaxyOrbitBtn) {
      elements.galaxyOrbitBtn.textContent = 'Orbit: off';
      elements.galaxyOrbitBtn.setAttribute('aria-pressed', 'false');
    }
    if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'RENDERER ERROR';
    showNotice(error.message);
  }
}

function setGalaxyOrbit(enabled) {
  galaxyCamera.orbit = enabled;
  if (elements.galaxyOrbitBtn) {
    elements.galaxyOrbitBtn.textContent = `Orbit: ${enabled ? 'on' : 'off'}`;
    elements.galaxyOrbitBtn.setAttribute('aria-pressed', String(enabled));
  }
  window.cancelAnimationFrame(galaxyAnimationFrame);
  galaxyLastFrameTime = 0;
  if (enabled) {
    const animate = (time) => {
      if (!galaxyCamera.orbit) return;
      if (!galaxyLastFrameTime || time - galaxyLastFrameTime >= 33) {
        if (galaxyLastFrameTime) galaxyCamera.yaw += Math.min(time - galaxyLastFrameTime, 50) * 0.000035;
        galaxyLastFrameTime = time;
        drawGalaxyCanvas();
      }
      galaxyAnimationFrame = window.requestAnimationFrame(animate);
    };
    galaxyAnimationFrame = window.requestAnimationFrame(animate);
  } else {
    drawGalaxyCanvas();
  }
}

function pickGalaxyPoint(clientX, clientY) {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  const snapshot = state.clusterSnapshot;
  const count = galaxyPointCount(snapshot);
  if (!gl || !canvas || !count) return -1;
  uploadGalaxyPoints();
  const target = ensureGalaxyPickingTarget();
  drawGalaxyPass(true);
  const rect = canvas.getBoundingClientRect();
  const px = Math.max(0, Math.min(canvas.width - 1, Math.floor((clientX - rect.left) * canvas.width / rect.width)));
  const py = Math.max(0, Math.min(canvas.height - 1, canvas.height - 1 - Math.floor((clientY - rect.top) * canvas.height / rect.height)));
  const pixel = new Uint8Array(4);
  gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
  gl.readPixels(px, py, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  const id = pixel[0] + pixel[1] * 256 + pixel[2] * 65536 + pixel[3] * 16777216;
  return id > 0 && id <= count ? id - 1 : -1;
}

function cancelGalaxyFly() {
  if (galaxyFlyFrame) {
    window.cancelAnimationFrame(galaxyFlyFrame);
    galaxyFlyFrame = 0;
  }
}

function flyGalaxyTo(tx, ty, tz, targetDistance = 1.4, durationMs = 460) {
  cancelGalaxyFly();
  const startTarget = [...galaxyCamera.target];
  const startDist = galaxyCamera.distance;
  const clampedDist = Math.max(GALAXY_MIN_DISTANCE, Math.min(GALAXY_MAX_DISTANCE, targetDistance));
  const startTime = performance.now();

  const step = (now) => {
    const t = Math.min(1, (now - startTime) / durationMs);
    const ease = 1 - Math.pow(1 - t, 3);
    galaxyCamera.target = [
      startTarget[0] + (tx - startTarget[0]) * ease,
      startTarget[1] + (ty - startTarget[1]) * ease,
      startTarget[2] + (tz - startTarget[2]) * ease
    ];
    galaxyCamera.distance = startDist + (clampedDist - startDist) * ease;
    drawGalaxyCanvas();
    if (t < 1) {
      galaxyFlyFrame = window.requestAnimationFrame(step);
    } else {
      galaxyFlyFrame = 0;
    }
  };
  galaxyFlyFrame = window.requestAnimationFrame(step);
}

function flyGalaxyToCluster(clusterId) {
  if (clusterId === null || clusterId === undefined) {
    flyGalaxyTo(0, 0, 0, 3.25);
    return;
  }
  const cluster = (state.clusterSnapshot?.clusters || []).find(
    (c) => Number(c.clusterId) === Number(clusterId)
  );
  if (cluster && cluster.centroidX !== undefined) {
    flyGalaxyTo(
      Number(cluster.centroidX) || 0,
      Number(cluster.centroidY) || 0,
      Number(cluster.centroidZ) || 0,
      1.35
    );
  } else {
    drawGalaxyCanvas();
  }
}

function showGalaxyTooltip(pointIndex, clientX, clientY) {
  const tooltip = elements.galaxyTooltip;
  const canvas = elements.clusterCanvas;
  const point = getGalaxyPoint(pointIndex);
  if (!tooltip || !canvas || !point) {
    galaxyTooltipPointIndex = -1;
    if (tooltip) tooltip.hidden = true;
    return;
  }

  if (pointIndex !== galaxyTooltipPointIndex) {
    galaxyTooltipPointIndex = pointIndex;
    const posterWrap = node('div', 'galaxy-tooltip-poster-wrap');
    const appendPlaceholder = () => {
      posterWrap.replaceChildren(
        node('span', 'galaxy-tooltip-poster-empty', point.mediaType === 'tv' ? 'TV' : '▤')
      );
    };
    if (point.posterPath) {
      const img = document.createElement('img');
      img.className = 'galaxy-tooltip-poster';
      img.src = `${TMDB_IMAGE_BASE}/w92${point.posterPath}`;
      img.alt = '';
      img.addEventListener('error', appendPlaceholder);
      posterWrap.append(img);
    } else {
      appendPlaceholder();
    }

    const copy = node('div', 'galaxy-tooltip-copy');
    copy.append(
      node('strong', '', `${point.title} (${point.year || '—'})`),
      node(
        'small',
        '',
        `${point.mediaType.toUpperCase()} · WR ${point.weightedRating ? Number(point.weightedRating).toFixed(1) : '—'}${point.userState ? ` · ★ ${point.userState.toUpperCase()}` : ''}`
      ),
      node('small', 'galaxy-tooltip-cluster', point.clusterLabel)
    );
    tooltip.replaceChildren(posterWrap, copy);
  }

  const rect = canvas.getBoundingClientRect();
  const mx = clientX - rect.left;
  const my = clientY - rect.top;
  const tipWidth = 288;
  const tipHeight = 82;
  const left = mx + 16 + tipWidth > rect.width ? Math.max(8, mx - tipWidth - 12) : Math.max(8, mx + 14);
  const top = Math.min(rect.height - tipHeight - 8, Math.max(8, my - 36));
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
  tooltip.hidden = false;
}

function setupGalaxyInteractions() {
  const canvas = elements.clusterCanvas;
  if (!canvas) return;
  canvas.addEventListener('contextmenu', (event) => event.preventDefault());
  canvas.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 && event.button !== 1 && event.button !== 2) return;
    cancelGalaxyFly();
    galaxyDragging = true;
    galaxyDragMode = (event.button === 2 || event.button === 1 || event.shiftKey) ? 'pan' : 'orbit';
    galaxyMovedDuringDrag = false;
    galaxyPointer = { x: event.clientX, y: event.clientY };
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('is-dragging');
    setGalaxyOrbit(false);
  });
  canvas.addEventListener('pointermove', (event) => {
    if (galaxyDragging && galaxyPointer) {
      const dx = event.clientX - galaxyPointer.x;
      const dy = event.clientY - galaxyPointer.y;
      if (Math.abs(dx) + Math.abs(dy) > 2) galaxyMovedDuringDrag = true;
      galaxyPointer = { x: event.clientX, y: event.clientY };

      if (galaxyDragMode === 'pan') {
        const cy = Math.cos(galaxyCamera.yaw);
        const sy = Math.sin(galaxyCamera.yaw);
        const cp = Math.cos(galaxyCamera.pitch);
        const sp = Math.sin(galaxyCamera.pitch);
        const panScale = galaxyCamera.distance * 0.0014;
        const clamp = (v) => Math.max(-1.25, Math.min(1.25, v));
        // Move pivot opposite camera-right (dx) and along camera-up (dy)
        galaxyCamera.target[0] = clamp(
          galaxyCamera.target[0] - dx * panScale * cy + dy * panScale * sy * sp
        );
        galaxyCamera.target[1] = clamp(
          galaxyCamera.target[1] + dy * panScale * cp
        );
        galaxyCamera.target[2] = clamp(
          galaxyCamera.target[2] + dx * panScale * sy + dy * panScale * cy * sp
        );
      } else {
        galaxyCamera.yaw += dx * 0.006;
        galaxyCamera.pitch = Math.max(-1.35, Math.min(1.35, galaxyCamera.pitch + dy * 0.006));
      }

      drawGalaxyCanvas();
      galaxyTooltipPointIndex = -1;
      elements.galaxyTooltip.hidden = true;
      return;
    }
    galaxyPointer = { x: event.clientX, y: event.clientY };
    if (galaxyHoverFramePending) return;
    galaxyHoverFramePending = true;
    window.requestAnimationFrame(() => {
      galaxyHoverFramePending = false;
      if (!galaxyDragging && galaxyPointer) {
        galaxyLastHitIndex = pickGalaxyPoint(galaxyPointer.x, galaxyPointer.y);
        showGalaxyTooltip(galaxyLastHitIndex, galaxyPointer.x, galaxyPointer.y);
      }
    });
  });
  const finishDrag = () => {
    galaxyDragging = false;
    galaxyPointer = null;
    canvas.classList.remove('is-dragging');
  };
  canvas.addEventListener('pointerup', finishDrag);
  canvas.addEventListener('pointercancel', finishDrag);
  canvas.addEventListener('pointerleave', () => {
    if (!galaxyDragging) {
      galaxyPointer = null;
      galaxyLastHitIndex = -1;
      elements.galaxyTooltip.hidden = true;
    }
  });
  canvas.addEventListener('wheel', (event) => {
    event.preventDefault();
    const zoomFactor = Math.exp(event.deltaY * 0.0012);
    galaxyCamera.distance = Math.max(
      GALAXY_MIN_DISTANCE,
      Math.min(GALAXY_MAX_DISTANCE, galaxyCamera.distance * zoomFactor)
    );
    drawGalaxyCanvas();
  }, { passive: false });
  canvas.addEventListener('keydown', (event) => {
    let handled = true;
    if (event.key === 'ArrowLeft') galaxyCamera.yaw -= 0.12;
    else if (event.key === 'ArrowRight') galaxyCamera.yaw += 0.12;
    else if (event.key === 'ArrowUp') galaxyCamera.pitch = Math.max(-1.35, galaxyCamera.pitch - 0.12);
    else if (event.key === 'ArrowDown') galaxyCamera.pitch = Math.min(1.35, galaxyCamera.pitch + 0.12);
    else if (event.key === '+' || event.key === '=') {
      galaxyCamera.distance = Math.max(GALAXY_MIN_DISTANCE, galaxyCamera.distance * 0.88);
    } else if (event.key === '-' || event.key === '_') {
      galaxyCamera.distance = Math.min(GALAXY_MAX_DISTANCE, galaxyCamera.distance / 0.88);
    }
    else if (event.key === 'Home') {
      galaxyCamera.yaw = -0.5;
      galaxyCamera.pitch = 0.3;
      galaxyCamera.distance = 3.25;
    } else handled = false;
    if (handled) {
      event.preventDefault();
      setGalaxyOrbit(false);
    }
  });
  canvas.addEventListener('click', (event) => {
    if (galaxyMovedDuringDrag) {
      galaxyMovedDuringDrag = false;
      return;
    }
    if (galaxyDragging) return;
    const index = pickGalaxyPoint(event.clientX, event.clientY);
    const point = getGalaxyPoint(index);
    if (point) selectMedia(point.mediaType, point.tmdbId, point.title);
  });
  if (elements.galaxyOrbitBtn) {
    elements.galaxyOrbitBtn.addEventListener('click', () => setGalaxyOrbit(!galaxyCamera.orbit));
  }
  if (elements.galaxyResetBtn) {
    elements.galaxyResetBtn.addEventListener('click', () => {
      galaxyCamera.yaw = -0.5;
      galaxyCamera.pitch = 0.3;
      galaxyCamera.distance = 3.25;
      setGalaxyOrbit(true);
    });
  }
  window.addEventListener('resize', drawGalaxyCanvas);
  setGalaxyOrbit(galaxyCamera.orbit);
}

async function pollClusterStatus() {
  if (!state.clusterStatusTimer || !state.phase2ApiAvailable) return;
  try {
    const status = await requestJson('/api/clusters/status', { silent: true });
    state.clusterProjectionDirty = Boolean(status.projectionDirty);
    state.clusterProjectionRunning = Boolean(status.projectionRunning);
    if (elements.galaxyRefreshState) {
      elements.galaxyRefreshState.textContent = status.projectionRunning
        ? 'UPDATING CATALOG'
        : status.projectionDirty
          ? 'NEW DATA · CLICK RECOMPUTE'
          : 'COLUMNAR · GPU RENDERED';
    }
    if (!status.projectionRunning) {
      stopClusterStatusPolling();
      if (status.available) await loadClusters(false);
      else {
        if (elements.clusterMetaBadge) elements.clusterMetaBadge.textContent = 'No projection available';
        if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'NO PROJECTION YET';
      }
    }
  } catch (error) {
    stopClusterStatusPolling();
    showNotice(`Could not check the 3D projection status: ${error.message}`);
  }
}

function startClusterStatusPolling() {
  if (state.clusterStatusTimer) return;
  state.clusterStatusTimer = window.setInterval(pollClusterStatus, 2500);
  pollClusterStatus();
}

function stopClusterStatusPolling() {
  if (!state.clusterStatusTimer) return;
  window.clearInterval(state.clusterStatusTimer);
  state.clusterStatusTimer = null;
}

async function triggerClusteringRun() {
  elements.runClusteringBtn.disabled = true;
  elements.runClusteringBtn.textContent = 'Computing clusters…';
  showNotice('');
  const algorithm = elements.clusterAlgoSelect?.value || 'hdbscan';
  const gran = Number(elements.clusterParamSelect?.value || 22);
  const nClusters = gran <= 14 ? 18 : gran >= 35 ? 10 : 14;

  setGalaxyLoader(
    true,
    `RUNNING ${algorithm.toUpperCase()} + 3D PROJECTION`,
    'Embedding and clustering all DS-eligible movies and TV titles in 3D…'
  );
  try {
    await requestJson('/api/clusters/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        algorithm,
        mediaFilter: 'all',
        minClusterSize: gran,
        nClusters,
        assignOutliers: true,
        dsOnly: true,
        maxItems: null
      }),
      busyLabel: 'Computing 3D clusters…'
    });
    state.activeGalaxyCluster = null;
    await Promise.all([
      loadClusters(false),
      loadOverview(true, true),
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
      const card = node('div', 'mining-card');
      const head = node('div', 'mining-card-head');
      head.append(node('strong', '', spec.title), node('span', 'mining-tag', spec.tag));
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
    loadMiningHub(false).catch((err) => showNotice(err.message));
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

    if (state.exportRefreshRunning && state.pollTick % 2 === 0) {
      await Promise.all([loadExportsHub(), loadRunLogs(true)]);
    } else if (prevExport && !state.exportRefreshRunning) {
      await Promise.all([
        loadOverview(true, true),
        refreshExport(true),
        loadExportsHub(),
        loadRunLogs(true)
      ]);
      await Promise.all([loadTables(), loadGenres(), loadMovies()]);
    }

    if (state.ingestionRunning && state.pollTick % 5 === 0) {
      await Promise.all([loadRunLogs(true), loadMiningHub(true)]);
    } else if (prevIngestion && !state.ingestionRunning) {
      // Stagger post-stop updates instead of firing 9 heavy requests simultaneously
      await Promise.all([loadOverview(true, true), loadMovies(), loadRunLogs(true), loadMiningHub(true)]);
      await Promise.all([loadDiagnostics(true), loadTables(), loadGenres()]);
      await loadUserProfile(false);
      await Promise.all([loadRecommenderView(), loadClusters(false)]);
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