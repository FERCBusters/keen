// Anomalies: the register of sources whose rhythm changed, each opening on its
// own page (pages/anomaly.js), and each source's watch. The API checks every
// permission; the page only leaves out what the reader cannot do.
import {
  errorText,
  initNavbar,
  apiGet,
  apiPut,
  fmtTs,
  node,
  toast,
  getCurrentFramework,
  offsetPagerState,
  withFramework,
} from '/app.js';

const $ = (id) => document.getElementById(id);
const me = await initNavbar();
const framework = getCurrentFramework();
const manager = Boolean(me?.is_admin || me?.can_manage_anomalies);
const FILTERS = ['open', 'dismissed', 'promoted', 'all'];
const STATUS = {
  open: ['text-bg-warning', 'Open'],
  dismissed: ['text-bg-secondary', 'Dismissed'],
  promoted: ['text-bg-success', 'Made into a record'],
};
const SENSITIVITIES = { low: 'Low', normal: 'Normal', high: 'High' };
const MUTE_HOURS = 24;
const state = { status: 'open', limit: 50, offset: 0, total: 0 };

const enc = encodeURIComponent;

function readUrl() {
  const params = new URLSearchParams(location.search);
  const status = params.get('status');
  state.status = FILTERS.includes(status) ? status : 'open';
  state.offset = Math.max(0, Number(params.get('offset')) || 0);
  $('statusFilter').value = state.status;
}

function syncUrl() {
  const url = new URL(String(location.href), document.baseURI);
  url.searchParams.set('status', state.status);
  if (state.offset) url.searchParams.set('offset', String(state.offset));
  else url.searchParams.delete('offset');
  history.replaceState(history.state, '', url.pathname + url.search + url.hash);
}

function anomalyHref(id) {
  return withFramework(`/anomaly.html?id=${enc(id)}`, framework);
}

function badge([className, label]) {
  return node('span', { class: `badge ${className}` }, label);
}

function row(anomaly) {
  return node(
    'tr',
    { 'data-anomaly-id': anomaly.id },
    node(
      'td',
      { class: 'wrap' },
      node('a', { class: 'fw-semibold', href: anomalyHref(anomaly.id) }, anomaly.title),
    ),
    node('td', {}, anomaly.direction === 'spike' ? 'Spike' : 'Drop'),
    node('td', { class: 'small-muted' }, fmtTs(anomaly.started_at)),
    node('td', { class: 'small-muted' }, fmtTs(anomaly.detected_at)),
    node('td', {}, badge(STATUS[anomaly.status])),
  );
}

async function load() {
  const params = new URLSearchParams();
  if (state.status !== 'all') params.set('status', state.status);
  params.set('limit', String(state.limit));
  params.set('offset', String(state.offset));
  $('meta').textContent = 'Loading';
  try {
    const data = await apiGet(`/api/v1/anomalies?${params}`);
    state.total = data.total;
    const page = offsetPagerState(state);
    $('meta').textContent = `${page.start}-${page.end} of ${page.total} · ${data.open_count} open`;
    $('prev').disabled = state.offset <= 0;
    $('next').disabled = state.offset + state.limit >= state.total;
    $('rows').replaceChildren(
      ...(data.items.length
        ? data.items.map(row)
        : [
            node(
              'tr',
              {},
              node(
                'td',
                { colspan: '5', class: 'small-muted p-4' },
                'No anomalies match the current filter.',
              ),
            ),
          ]),
    );
  } catch (error) {
    toast($('status'), `Failed to load anomalies: ${errorText(error)}`, 'danger');
    $('meta').textContent = '-';
  }
}

// --- Watches ----------------------------------------------------------------------

async function saveWatch(body) {
  try {
    await apiPut('/api/v1/anomalies/watches', body);
    toast($('status'), `Watch for ${body.source} saved.`, 'success');
    loadWatches();
  } catch (error) {
    toast($('status'), `Failed to save the watch: ${errorText(error)}`, 'danger');
  }
}

function sensitivityCell(watch) {
  if (!manager) return node('td', {}, SENSITIVITIES[watch.sensitivity]);
  const select = node(
    'select',
    { class: 'form-select form-select-sm', 'aria-label': `Sensitivity for ${watch.source}` },
    ...Object.entries(SENSITIVITIES).map(([value, label]) => node('option', { value }, label)),
  );
  select.value = watch.sensitivity;
  select.addEventListener('change', () =>
    saveWatch({ source: watch.source, sensitivity: select.value }),
  );
  return node('td', {}, select);
}

function muteCell(watch) {
  if (!manager) return node('td', {});
  const button = node(
    'button',
    { class: 'btn btn-sm btn-outline-secondary', type: 'button' },
    watch.muted_until ? 'Unmute' : `Mute for ${MUTE_HOURS} hours`,
  );
  button.addEventListener('click', () =>
    saveWatch({ source: watch.source, mute_hours: watch.muted_until ? 0 : MUTE_HOURS }),
  );
  return node('td', {}, button);
}

function watchRow(watch) {
  return node(
    'tr',
    { 'data-source': watch.source },
    node('td', {}, watch.source),
    sensitivityCell(watch),
    node('td', { class: 'small-muted' }, watch.muted_until ? fmtTs(watch.muted_until) : '-'),
    node(
      'td',
      { class: 'small-muted' },
      watch.evaluated_through ? fmtTs(watch.evaluated_through) : 'Not yet',
    ),
    muteCell(watch),
  );
}

async function loadWatches() {
  const empty = (text) =>
    node('tr', {}, node('td', { colspan: '5', class: 'small-muted p-3' }, text));
  try {
    const data = await apiGet('/api/v1/anomalies/watches');
    $('watches').replaceChildren(
      ...(data.items.length
        ? data.items.map(watchRow)
        : [empty('Keen has not judged any source yet.')]),
    );
  } catch (error) {
    $('watches').replaceChildren(empty(`Failed to load watched sources: ${errorText(error)}`));
  }
}

// --- Wiring -----------------------------------------------------------------------

function reload() {
  syncUrl();
  load();
}

$('filters').addEventListener('submit', (ev) => {
  ev.preventDefault();
  state.status = $('statusFilter').value;
  state.offset = 0;
  reload();
});
$('prev').addEventListener('click', () => {
  state.offset = Math.max(0, state.offset - state.limit);
  reload();
});
$('next').addEventListener('click', () => {
  state.offset += state.limit;
  reload();
});

// A link sent before each anomaly had its own page still opens it.
const legacy = new URLSearchParams(location.search).get('id');
if (legacy) {
  location.replace(anomalyHref(legacy));
} else {
  readUrl();
  load();
  loadWatches();
}
