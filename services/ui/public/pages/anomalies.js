// Anomalies: the register of sources whose rhythm changed, each opening on its
// own page (pages/anomaly.js), and each source's watch. A tile for each status
// counts its anomalies and lists them. Open anomalies are ongoing or, once
// their changes have ended, awaiting review, and those awaiting review can be
// dismissed together. The API checks every permission; the page only leaves
// out what the reader cannot do.
import {
  confirmAction,
  errorText,
  initNavbar,
  apiGet,
  apiPost,
  apiPut,
  fmtLasted,
  fmtTs,
  icon,
  node,
  toast,
  getCurrentFramework,
  offsetPagerState,
  sourceBadge,
  withFramework,
} from '/app.js';
import { ANOMALY_STATES, anomalyStateBadge } from '/pages/anomaly-common.js';

const $ = (id) => document.getElementById(id);
const me = await initNavbar();
const framework = getCurrentFramework();
const manager = Boolean(me?.is_admin || me?.can_manage_anomalies);
// Each filter's query (a status, and whether the anomalies' changes ended) and
// the states of the anomalies it lists.
const FILTERS = {
  open: { query: { status: 'open' }, states: ['ongoing', 'awaiting_review'] },
  'open-continuing': { query: { status: 'open', ended: 'false' }, states: ['ongoing'] },
  'open-ended': { query: { status: 'open', ended: 'true' }, states: ['awaiting_review'] },
  dismissed: { query: { status: 'dismissed' }, states: ['dismissed'] },
  promoted: { query: { status: 'promoted' }, states: ['promoted'] },
  all: { query: {}, states: Object.keys(ANOMALY_STATES) },
};
// The tiles, as open and settled, each listing only the anomalies in its state.
const TILE_GROUPS = [
  ['Open', ['ongoing', 'awaiting_review']],
  ['Settled', ['dismissed', 'promoted']],
];
const STATE_FILTERS = {
  ongoing: 'open-continuing',
  awaiting_review: 'open-ended',
  dismissed: 'dismissed',
  promoted: 'promoted',
};
const DISMISSALS = { false_positive: 'False positive', expected: 'Expected' };
const SENSITIVITIES = { low: 'Low', normal: 'Normal', high: 'High' };
// How long a source can be muted for, in hours; Forever lasts until someone
// unmutes the source.
const MUTES = [
  [24, '24 hours'],
  [24 * 7, '1 week'],
  [24 * 30, '1 month'],
  [24 * 90, '3 months'],
  [24 * 365, '1 year'],
  ['forever', 'Forever'],
];
const state = { status: 'open', limit: 50, offset: 0, total: 0, items: [] };

const enc = encodeURIComponent;

function readUrl() {
  const params = new URLSearchParams(location.search);
  const status = params.get('status');
  state.status = Object.hasOwn(FILTERS, status) ? status : 'open';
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

function anomaliesText(count) {
  return count === 1 ? '1 anomaly' : `${count} anomalies`;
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
    node(
      'td',
      { class: 'small-muted' },
      anomaly.ended_at ? fmtLasted(anomaly.started_at, anomaly.ended_at) : 'Continuing',
    ),
    node('td', { class: 'small-muted' }, fmtTs(anomaly.detected_at)),
    node('td', {}, anomalyStateBadge(anomaly.state)),
  );
}

// A state's tile: how many anomalies are in it, or "-" when the register
// could not be read, opening the register filtered to that state. The tiles of
// the filter shown are marked current, so the open filter marks both states
// that make up an open anomaly.
function tile(key, counts) {
  const meta = ANOMALY_STATES[key];
  const filter = STATE_FILTERS[key];
  return node(
    'a',
    {
      class: 'kpi anomaly-tile text-decoration-none',
      href: withFramework(`/anomalies.html?status=${filter}`, framework),
      'data-state': key,
      'data-tone': meta.tone,
      ...(FILTERS[state.status].states.includes(key) ? { 'aria-current': 'true' } : {}),
    },
    node('span', { class: 'label' }, icon(`${meta.icon} me-1`), meta.label),
    node('span', { class: 'value' }, counts ? String(counts[key]) : '-'),
    node('span', { class: 'small-muted' }, meta.detail),
  );
}

function showTiles(counts) {
  $('stateTiles').replaceChildren(
    ...TILE_GROUPS.map(([caption, keys]) =>
      node(
        'div',
        { class: 'anomaly-tile-group' },
        node('div', { class: 'small-muted mb-1' }, caption),
        node('div', { class: 'anomaly-tile-row' }, ...keys.map((key) => tile(key, counts))),
      ),
    ),
  );
}

// The ended anomalies listed, which a manager can dismiss together.
function showDismissEnded() {
  $('dismissEndedForm').hidden = !(state.status === 'open-ended' && manager && state.items.length);
}

async function load() {
  const params = new URLSearchParams(FILTERS[state.status].query);
  params.set('limit', String(state.limit));
  params.set('offset', String(state.offset));
  $('meta').textContent = 'Loading';
  try {
    const data = await apiGet(`/api/v1/anomalies?${params}`);
    state.total = data.total;
    state.items = data.items;
    const page = offsetPagerState(state);
    $('meta').textContent = `${page.start}-${page.end} of ${page.total}`;
    showTiles(data.counts);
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
                { colspan: '6', class: 'small-muted p-4' },
                'No anomalies match the current filter.',
              ),
            ),
          ]),
    );
  } catch (error) {
    state.items = [];
    toast($('status'), `Failed to load anomalies: ${errorText(error)}`, 'danger');
    $('meta').textContent = '-';
    showTiles(null);
  }
  showDismissEnded();
}

// Every ended anomaly listed is dismissed, at the version the list showed, or
// none is: the list is loaded again either way.
async function dismissEnded() {
  const listed = state.items;
  const dismissal = $('endedDismissal').value;
  const confirmed = await confirmAction({
    title: 'Dismiss ended anomalies',
    message: `Dismiss the ${anomaliesText(listed.length)} listed as ${DISMISSALS[dismissal]}?`,
    confirmLabel: 'Dismiss',
  });
  if (!confirmed) return;
  try {
    const result = await apiPost('/api/v1/anomalies/dismiss-ended', {
      dismissal,
      note: $('endedNote').value.trim(),
      anomalies: listed.map((anomaly) => ({ id: anomaly.id, expected_version: anomaly.version })),
    });
    toast($('status'), `${anomaliesText(result.dismissed)} dismissed.`, 'success');
    $('endedNote').value = '';
    state.offset = 0;
  } catch (error) {
    toast($('status'), `Failed to dismiss the anomalies: ${errorText(error)}`, 'danger');
  }
  reload();
}

// --- Watches ----------------------------------------------------------------------

async function saveWatch(watch, change) {
  try {
    await apiPut('/api/v1/anomalies/watches', { source: watch.source, ...change });
    toast($('status'), `Watch for ${watch.label} saved.`, 'success');
    loadWatches();
  } catch (error) {
    toast($('status'), `Failed to save the watch: ${errorText(error)}`, 'danger');
  }
}

function sensitivityCell(watch) {
  if (!manager) return node('td', {}, SENSITIVITIES[watch.sensitivity]);
  const select = node(
    'select',
    { class: 'form-select form-select-sm', 'aria-label': `Sensitivity for ${watch.label}` },
    ...Object.entries(SENSITIVITIES).map(([value, label]) => node('option', { value }, label)),
  );
  select.value = watch.sensitivity;
  select.addEventListener('change', () => saveWatch(watch, { sensitivity: select.value }));
  return node('td', {}, select);
}

// A muted source can be unmuted at any time; any other is muted for the
// period chosen.
function muteCell(watch) {
  if (!manager) return node('td', {});
  if (watch.muted_until || watch.muted_forever) {
    const unmute = node(
      'button',
      { class: 'btn btn-sm btn-outline-secondary', type: 'button' },
      'Unmute',
    );
    unmute.addEventListener('click', () => saveWatch(watch, { mute_hours: 0 }));
    return node('td', {}, unmute);
  }
  const period = node(
    'select',
    { class: 'form-select', 'aria-label': `Mute ${watch.label} for` },
    ...MUTES.map(([value, label]) => node('option', { value: String(value) }, label)),
  );
  const mute = node('button', { class: 'btn btn-outline-secondary', type: 'button' }, 'Mute');
  mute.addEventListener('click', () =>
    saveWatch(
      watch,
      period.value === 'forever' ? { mute_forever: true } : { mute_hours: Number(period.value) },
    ),
  );
  return node('td', {}, node('div', { class: 'input-group input-group-sm' }, period, mute));
}

function mutedText(watch) {
  if (watch.muted_forever) return 'Forever';
  return watch.muted_until ? fmtTs(watch.muted_until) : '-';
}

function watchRow(watch) {
  return node(
    'tr',
    { 'data-source': watch.source },
    node(
      'td',
      {},
      sourceBadge(
        watch.source,
        watch,
        withFramework(`/source.html?source=${enc(watch.source)}`, framework),
      ),
    ),
    sensitivityCell(watch),
    node('td', { class: 'small-muted' }, mutedText(watch)),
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
$('dismissEndedForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  dismissEnded();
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
