const state = {
  page: 1,
  pageSize: 20,
  query: '',
  genre: '',
  genreName: '',
  sort: 'title',
  direction: 'asc',
  selectedId: null,
  searchTimer: null,
  changeScope: 'snapshot',
  changeKind: 'added',
  changePage: 1,
  changeQuery: '',
  changeSearchTimer: null,
  ingestionRunning: false,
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
    description: 'Compare the active ID export with enriched records. Missing records are retained and marked inactive, not deleted.',
    categories: [
      { id: 'not_enriched', label: 'In export, not enriched' },
      { id: 'missing_from_snapshot', label: 'Inactive on TMDB' }
    ]
  }
};

const elements = {
  notice: document.querySelector('#notice'),
  refreshButton: document.querySelector('#refresh-button'),
  databaseName: document.querySelector('#database-name'),
  metricMovies: document.querySelector('#metric-movies'),
  metricRating: document.querySelector('#metric-rating'),
  metricKeywords: document.querySelector('#metric-keywords'),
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
  detailTitle: document.querySelector('#detail-title'),
  detailId: document.querySelector('#detail-id'),
  movieDetail: document.querySelector('#movie-detail'),
  tableList: document.querySelector('#table-list'),
  tableCount: document.querySelector('#table-count'),
  ingestionStatus: document.querySelector('#ingestion-status'),
  ingestionSummary: document.querySelector('#ingestion-summary'),
  ingestionDetail: document.querySelector('#ingestion-detail'),
  progressBar: document.querySelector('#catalog-progress-bar'),
  progressPercent: document.querySelector('#progress-percent'),
  progressCompleted: document.querySelector('#progress-completed'),
  progressRemaining: document.querySelector('#progress-remaining'),
  progressSource: document.querySelector('#progress-source'),
  exportRefreshStatus: document.querySelector('#export-refresh-status'),
  exportDiff: document.querySelector('#export-diff'),
  refreshExport: document.querySelector('#refresh-export'),
  metadataStage: document.querySelector('#metadata-stage'),
  metadataStageNote: document.querySelector('#metadata-stage-note'),
  batchSize: document.querySelector('#batch-size'),
  runBatch: document.querySelector('#run-batch'),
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

function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.getFullYear();
}

function setMetricText(element, value) {
  element.textContent = value === null || value === undefined ? '—' : value;
}

async function loadOverview() {
  const payload = await requestJson('/api/overview');
  const catalog = payload.catalog;
  elements.databaseName.textContent = payload.database;
  setMetricText(elements.metricMovies, formatNumber(catalog.movies));
  setMetricText(elements.metricRating, catalog.averageRating ?? '—');
  setMetricText(elements.metricKeywords, formatNumber(catalog.keywordLinks));
  setMetricText(elements.metricPeople, formatNumber(catalog.people));
  setMetricText(elements.metricCredits, formatNumber(catalog.creditLinks));
  renderProgress(payload.progress);
  renderIngestion(payload.ingestion, payload.ingestionStatuses);
}

function renderProgress(progress) {
  const percent = progress.available ? progress.percent : 0;
  elements.progressBar.value = percent;
  elements.progressPercent.textContent = `${percent}%`;
  elements.progressCompleted.textContent = progress.available
    ? `${formatNumber(progress.enriched)} enriched / ${formatNumber(progress.total)} total`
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
  const payload = await requestJson(`/api/movies?${params}`);
  elements.movieRows.replaceChildren();
  elements.resultCount.textContent = `${formatNumber(payload.total)} RECORDS`;

  if (payload.results.length === 0) {
    const row = node('tr');
    row.append(node('td', 'empty-cell', 'No movies match these filters.'));
    row.firstElementChild.colSpan = 5;
    elements.movieRows.append(row);
  }

  for (const movie of payload.results) {
    const row = node('tr', movie.tmdb_id === state.selectedId ? 'selected' : '');
    row.tabIndex = 0;
    row.setAttribute('aria-label', `Open ${movie.title}, TMDB ${movie.tmdb_id}`);
    const titleCell = node('td');
    titleCell.append(
      node('span', 'movie-name', movie.title),
      node('span', 'movie-meta', `${formatDate(movie.release_date)} · #${movie.tmdb_id}`)
    );
    if (!movie.tmdb_active) {
      titleCell.append(
        node(
          'span',
          'inactive-badge',
          `INACTIVE ON TMDB · ${movie.inactive_since || 'DATE UNKNOWN'}`
        )
      );
    }
    const genreCell = node('td');
    if (movie.genres) {
      movie.genres.split(', ').forEach((name, index) => {
        if (index > 0) genreCell.append(document.createTextNode(', '));
        genreCell.append(
          node('span', name === state.genreName ? 'genre-highlight' : '', name)
        );
      });
    } else {
      genreCell.textContent = '—';
    }
    const keywordCell = node('td', '', formatNumber(movie.keyword_count));
    const ratingCell = node('td');
    ratingCell.append(
      node('span', 'rating-value', movie.vote_average ? Number(movie.vote_average).toFixed(1) : '—'),
      node('span', 'rating-count', `${formatNumber(movie.vote_count)} votes`)
    );
    const popularityCell = node(
      'td',
      '',
      movie.popularity === null ? '—' : Number(movie.popularity).toFixed(2)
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

function appendSection(container, title, values, modifier) {
  if (!values || values.length === 0) return;
  const section = node('section', 'detail-section');
  section.append(node('h3', '', title));
  const tags = node('div', 'tag-list');
  for (const value of values) {
    tags.append(node('span', modifier ? `tag ${modifier}` : 'tag', value));
  }
  section.append(tags);
  container.append(section);
}

async function selectMovie(tmdbId) {
  state.selectedId = tmdbId;
  showNotice('');
  try {
    const movie = await requestJson(`/api/movies/${tmdbId}`);
    renderMovieDetail(movie);
    await loadMovies();
  } catch (error) {
    showNotice(error.message);
  }
}

function renderMovieDetail(movie) {
  elements.detailTitle.textContent = movie.title || 'Untitled';
  elements.detailId.textContent = `TMDB ${movie.tmdb_id}`;
  elements.movieDetail.replaceChildren();

  if (movie.overview) elements.movieDetail.append(node('p', 'detail-overview', movie.overview));

  const stats = node('div', 'detail-meta');
  for (const [label, value] of [
    ['RELEASE', movie.release_date || 'Unknown'],
    ['RUNTIME', movie.runtime_minutes ? `${movie.runtime_minutes} min` : '—'],
    ['LANGUAGE', movie.original_language || '—'],
    ['VOTE COUNT', formatNumber(movie.vote_count)],
    [
      'TMDB ID SNAPSHOT',
      movie.tmdb_active
        ? 'Active'
        : `Inactive since ${movie.inactive_since || 'unknown date'}`
    ]
  ]) {
    const item = node('div', 'detail-stat');
    item.append(node('span', '', label), node('strong', '', value));
    stats.append(item);
  }
  elements.movieDetail.append(stats);

  appendSection(elements.movieDetail, 'Genres', movie.genres.map((item) => item.name));
  appendSection(elements.movieDetail, 'Keywords', movie.keywords.map((item) => item.name), 'keyword');
  appendSection(
    elements.movieDetail,
    'Production',
    movie.companies.map((item) => item.name)
  );
  appendSection(
    elements.movieDetail,
    'Release certifications',
    movie.release_dates.map((item) =>
      [item.region, item.certification, item.release_date.slice(0, 10)].filter(Boolean).join(' · ')
    )
  );

  const credits = node('section', 'detail-section');
  credits.append(node('h3', '', `Credits · ${movie.credits.length}`));
  const creditList = node('div', 'credit-list');
  for (const credit of movie.credits.slice(0, 12)) {
    const item = node('div', 'credit-row');
    const role = credit.credit_type === 'cast' ? credit.character || 'Cast' : credit.job || credit.department;
    item.append(node('span', '', credit.name), node('small', '', role || 'Crew'));
    creditList.append(item);
  }
  credits.append(creditList);
  elements.movieDetail.append(credits);

  const rawDetails = node('details', 'detail-raw');
  rawDetails.append(node('summary', '', 'VIEW FULL TMDB RESPONSE'));
  const rawJson = node('pre');
  rawJson.textContent = JSON.stringify(movie.raw_payload, null, 2);
  rawDetails.append(rawJson);
  elements.movieDetail.append(rawDetails);
}

function renderIngestion(run, statuses, currentRecord) {
  const status = run.status || 'idle';
  elements.ingestionStatus.textContent = status.toUpperCase();
  elements.ingestionStatus.className = `status-badge ${status}`;
  state.ingestionRunning = status === 'running';
  updateOperationButtons();
  elements.ingestionSummary.textContent =
    status === 'running'
      ? `Enriching a batch of ${run.target} movies`
      : status === 'completed'
        ? `Last batch stored ${run.stored} movies`
        : status === 'failed'
          ? 'Last ingestion batch failed'
          : 'No batch running';
  elements.ingestionDetail.textContent = run.error
    ? run.error
    : status === 'running'
      ? currentRecord
        ? `Fetching TMDB #${currentRecord.tmdb_id} · ${formatNumber(statuses.fetched)} records stored`
        : 'Preparing the next movie request…'
      : `Fetched ${formatNumber(statuses.fetched)} · not found ${formatNumber(statuses.not_found)} · failed ${formatNumber(statuses.failed)}`;
  elements.metadataStage.classList.toggle('stage-done', (statuses.fetched || 0) > 0);
  elements.metadataStageNote.textContent =
    status === 'running'
      ? 'Batch currently running'
      : `${formatNumber(statuses.fetched)} records enriched`;
}

function updateOperationButtons() {
  elements.runBatch.disabled = state.ingestionRunning || state.exportRefreshRunning;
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
  renderIngestion(payload.run, payload.recordStatuses, payload.currentRecord);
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
    ? `${formatNumber(comparison.added)} newly listed · ${formatNumber(comparison.removed)} removed vs yesterday`
    : refresh.status === 'idle'
      ? 'First refresh also downloads yesterday’s snapshot for comparison.'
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
  row.append(node('td', 'empty-cell', `Unable to load changes: ${message}`));
  row.firstElementChild.colSpan = 3;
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
    row.append(node('td', 'empty-cell', emptyMessage));
    row.firstElementChild.colSpan = 3;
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

async function startBatch() {
  elements.runBatch.disabled = true;
  showNotice('');
  try {
    await requestJson('/api/ingestion/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: Number(elements.batchSize.value) })
    });
    await refreshDashboard();
  } catch (error) {
    showNotice(error.message);
    elements.runBatch.disabled = false;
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
elements.sortSelect.addEventListener('change', () => {
  const [sort, direction] = elements.sortSelect.value.split(':');
  state.sort = sort;
  state.direction = direction;
  state.page = 1;
  loadMovies().catch((error) => showNotice(error.message));
});
elements.runBatch.addEventListener('click', startBatch);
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

refreshDashboard();
window.setInterval(() => {
  loadOverview().catch((error) => showNotice(error.message));
  refreshIngestion().catch((error) => showNotice(error.message));
  refreshExport().catch((error) => showNotice(error.message));
}, 5000);
