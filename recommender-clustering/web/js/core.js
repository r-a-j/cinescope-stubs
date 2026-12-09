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
  ingestionErrorsTitle: document.querySelector('#ingestion-errors-title'),
  dismissErrorsBtn: document.querySelector('#dismiss-errors-btn'),
  ingestionErrorList: document.querySelector('#ingestion-error-list'),
  batchPreset: document.querySelector('#batch-preset'),
  scopePicker: document.querySelector('#scope-picker'),
  scopePickerTrigger: document.querySelector('#scope-picker-trigger'),
  scopePickerPanel: document.querySelector('#scope-picker-panel'),
  scopeTriggerTitle: document.querySelector('#scope-trigger-title'),
  scopeTriggerSub: document.querySelector('#scope-trigger-sub'),
  scopeTriggerPct: document.querySelector('#scope-trigger-pct'),
  scopeTriggerBar: document.querySelector('#scope-trigger-bar'),
  rpsSelect: document.querySelector('#rps-select'),
  errorPolicySelect: document.querySelector('#error-policy-select'),
  exportsHubGrid: document.querySelector('#exports-hub-grid'),
  miningHubGrid: document.querySelector('#mining-hub-grid'),
  refreshMiningHubBtn: document.querySelector('#refresh-mining-hub-btn'),
  extractionProgressGrid: document.querySelector('#extraction-progress-grid'),
  activeJobProgress: document.querySelector('#active-job-progress'),
  activeJobLabel: document.querySelector('#active-job-label'),
  activeJobPercent: document.querySelector('#active-job-percent'),
  activeJobBar: document.querySelector('#active-job-bar'),
  activeJobCounts: document.querySelector('#active-job-counts'),
  activeJobRate: document.querySelector('#active-job-rate'),
  exportsSyncProgress: document.querySelector('#exports-sync-progress'),
  exportsStagePreflight: document.querySelector('#exports-stage-preflight'),
  exportsStageImport: document.querySelector('#exports-stage-import'),
  exportsSyncPhaseLabel: document.querySelector('#exports-sync-phase-label'),
  exportsSyncPercent: document.querySelector('#exports-sync-percent'),
  exportsSyncBar: document.querySelector('#exports-sync-bar'),
  exportsSyncDetail: document.querySelector('#exports-sync-detail'),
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


const VIEW_BREADCRUMBS = {
  overview: 'OVERVIEW',
  catalog: 'MOVIE & TV CATALOG',
  'user-lab': 'CINESCOPE USER & TASTE PROFILE',
  clusters: '3D CLUSTER GALAXY',
  recommender: 'RECOMMENDER LAB',
  pipeline: 'INGESTION & DEEP MINING CONSOLE',
  'run-logs': 'RUN LOGS & EXECUTION HISTORY',
  tables: 'SQLITE DATA TABLES'
};

function setPipelineTab(tabName) {
  const target = tabName || 'extraction';
  const tabsWrap = document.querySelector('#pipeline-tabs');
  if (tabsWrap) {
    for (const btn of tabsWrap.querySelectorAll('[data-pipeline-tab]')) {
      const active = btn.dataset.pipelineTab === target;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    }
  }
  for (const pane of document.querySelectorAll('[data-pipeline-pane]')) {
    pane.hidden = pane.dataset.pipelinePane !== target;
  }
  if (target === 'integrity' && typeof loadDiagnostics === 'function') {
    loadDiagnostics(true).catch(() => {});
  } else if (target === 'exports' && typeof loadExportsHub === 'function') {
    loadExportsHub().catch(() => {});
  }
}

function setActiveView(sectionId, options = {}) {
  const valid = Object.prototype.hasOwnProperty.call(VIEW_BREADCRUMBS, sectionId)
    ? sectionId
    : 'overview';
  state.activeView = valid;
  const mainEl = document.querySelector('#main-content');
  if (mainEl) mainEl.dataset.activeView = valid;

  for (const link of elements.navLinks) {
    link.classList.toggle('active', link.dataset.section === valid);
  }
  const crumb = document.querySelector('#topbar-breadcrumb');
  if (crumb) {
    crumb.replaceChildren(
      document.createTextNode('RESEARCH '),
      node('span', '', '/'),
      document.createTextNode(` ${VIEW_BREADCRUMBS[valid]}`)
    );
  }
  if (options.pipelineTab && valid === 'pipeline') {
    setPipelineTab(options.pipelineTab);
  }
  if (!options.skipHash && window.history && window.history.replaceState) {
    window.history.replaceState(null, '', `#${valid}`);
  }
  if (valid === 'clusters' && typeof drawGalaxyCanvas === 'function') {
    window.requestAnimationFrame(() => drawGalaxyCanvas());
  }
  if (typeof loadActiveSectionData === 'function') {
    loadActiveSectionData(valid, false).catch(() => {});
  }
  window.scrollTo({ top: 0, behavior: 'auto' });
}

function setMobileMenuOpen(open) {
  const sidebar = document.querySelector('#sidebar');
  const backdrop = document.querySelector('#sidebar-backdrop');
  const menuBtn = document.querySelector('#mobile-menu-btn');
  if (sidebar) sidebar.classList.toggle('is-open', Boolean(open));
  if (backdrop) backdrop.hidden = !open;
  if (menuBtn) menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
  document.body.classList.toggle('drawer-open', Boolean(open));
}

function setupSidebarNavigation() {
  const menuBtn = document.querySelector('#mobile-menu-btn');
  const closeBtn = document.querySelector('#mobile-menu-close');
  const backdrop = document.querySelector('#sidebar-backdrop');
  if (menuBtn) {
    menuBtn.addEventListener('click', () => {
      const sidebar = document.querySelector('#sidebar');
      setMobileMenuOpen(!(sidebar && sidebar.classList.contains('is-open')));
    });
  }
  if (closeBtn) closeBtn.addEventListener('click', () => setMobileMenuOpen(false));
  if (backdrop) backdrop.addEventListener('click', () => setMobileMenuOpen(false));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') setMobileMenuOpen(false);
  });

  const brandLink = document.querySelector('.sidebar .brand');
  if (brandLink) {
    brandLink.addEventListener('click', (event) => {
      event.preventDefault();
      setActiveView('overview');
      setMobileMenuOpen(false);
    });
  }

  for (const link of elements.navLinks) {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      if (link.dataset.section) setActiveView(link.dataset.section);
      setMobileMenuOpen(false);
    });
  }
  const tabsWrap = document.querySelector('#pipeline-tabs');
  if (tabsWrap) {
    tabsWrap.addEventListener('click', (event) => {
      const btn = event.target.closest('[data-pipeline-tab]');
      if (btn && btn.dataset.pipelineTab) setPipelineTab(btn.dataset.pipelineTab);
    });
  }
  const shortcuts = document.querySelector('#overview-shortcuts');
  if (shortcuts) {
    shortcuts.addEventListener('click', (event) => {
      const card = event.target.closest('[data-jump-section]');
      if (!card) return;
      setActiveView(card.dataset.jumpSection, { pipelineTab: card.dataset.jumpTab || null });
    });
  }
  window.addEventListener('hashchange', () => {
    const hashView = (window.location.hash || '').replace(/^#/, '');
    if (hashView && Object.prototype.hasOwnProperty.call(VIEW_BREADCRUMBS, hashView)) {
      setActiveView(hashView, { skipHash: true });
    }
  });
  const initialHash = (window.location.hash || '').replace(/^#/, '');
  setActiveView(
    Object.prototype.hasOwnProperty.call(VIEW_BREADCRUMBS, initialHash) ? initialHash : 'overview',
    { skipHash: true }
  );
}
