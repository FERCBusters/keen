// Anomalies: the register of sources whose rhythm changed, one anomaly in
// detail with what its reviewer may do, and each source's watch. The API
// checks every permission; the page only leaves out what the reader cannot do.
import {
  errorText,
  initNavbar,
  apiGet,
  apiPost,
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
const KINDS = { spike: 'Spike', quiet: 'Went quiet', collection_failing: 'Collection failing' };
const DISMISSALS = { false_positive: 'a false positive', expected: 'expected' };
const SENSITIVITIES = { low: 'Low', normal: 'Normal', high: 'High' };
const MUTE_HOURS = 24;
const state = { status: 'open', id: '', limit: 50, offset: 0, total: 0 };
let current = null;

const enc = encodeURIComponent;

function readUrl() {
  const params = new URLSearchParams(location.search);
  const status = params.get('status');
  state.status = FILTERS.includes(status) ? status : 'open';
  state.id = params.get('id') || '';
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
  return withFramework(`/anomalies.html?id=${enc(id)}`, framework);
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

// --- One anomaly ------------------------------------------------------------------

function memberRow(member) {
  const kind = KINDS[member.kind];
  return node(
    'tr',
    { 'data-source': member.source },
    node(
      'td',
      {},
      node(
        'a',
        {
          href: withFramework(`/source.html?source=${enc(member.source)}&tab=insights`, framework),
        },
        member.label,
      ),
    ),
    node('td', {}, member.usually_together ? `${kind} (usually moves with another source)` : kind),
    node('td', { class: 'small-muted' }, fmtTs(member.started_at)),
    node('td', { class: 'small-muted' }, member.ended_at ? fmtTs(member.ended_at) : 'Continuing'),
    node('td', {}, String(member.observed_events)),
    node('td', {}, String(member.expected_events)),
  );
}

// The story or incident made from the anomaly, or a note that the reader
// cannot open it.
function linked(record, noun, href) {
  if (!record) return null;
  if (record.withheld) return node('div', { class: 'small-muted' }, `A ${noun} you cannot open.`);
  return node(
    'div',
    {},
    `${noun[0].toUpperCase()}${noun.slice(1)}: `,
    node('a', { href: withFramework(`${href}?id=${enc(record.id)}`, framework) }, record.title),
  );
}

function settledNode(anomaly) {
  const by = anomaly.decided_by || 'a removed account';
  const when = fmtTs(anomaly.decided_at);
  const line =
    anomaly.status === 'dismissed'
      ? `Dismissed as ${DISMISSALS[anomaly.dismissal]} by ${by} on ${when}.`
      : `Made into a record by ${by} on ${when}.`;
  return [
    node('div', {}, line),
    anomaly.note ? node('div', { class: 'small-muted' }, anomaly.note) : null,
    anomaly.evidence_held
      ? null
      : node(
          'div',
          { class: 'small-muted' },
          'Evidence retention has deleted the events this anomaly covered.',
        ),
    linked(anomaly.story, 'story', '/story.html'),
    linked(anomaly.incident, 'incident', '/incident.html'),
  ].filter(Boolean);
}

function context(anomaly) {
  if (anomaly.broad)
    return "Most watched sources changed at once: check Keen's own collection and network first.";
  if (anomaly.correlated)
    return 'These sources do not usually rise and fall together, so a common cause is worth checking.';
  return '';
}

function renderDetail(anomaly) {
  current = anomaly;
  $('detail').hidden = false;
  $('detailTitle').textContent = anomaly.title;
  $('detailMeta').textContent =
    `Started ${fmtTs(anomaly.started_at)} · ` +
    `${anomaly.ended_at ? `ended ${fmtTs(anomaly.ended_at)}` : 'continuing'} · ` +
    `detected ${fmtTs(anomaly.detected_at)}`;
  $('detailBadges').replaceChildren(
    badge(STATUS[anomaly.status]),
    ...(anomaly.correlated ? [badge(['text-bg-info', 'Sources changed together'])] : []),
  );
  const text = context(anomaly);
  $('detailContext').hidden = !text;
  $('detailContext').textContent = text;
  $('members').replaceChildren(...anomaly.members.map(memberRow));
  $('settled').hidden = anomaly.status === 'open';
  $('settled').replaceChildren(...(anomaly.status === 'open' ? [] : settledNode(anomaly)));
  const open = anomaly.status === 'open';
  $('actions').hidden = !anomaly.can_manage || !(open || anomaly.can_make_incident);
  $('makeStory').hidden = !anomaly.can_make_story;
  $('makeIncident').hidden = !anomaly.can_make_incident;
  $('makeIncident').textContent = open ? 'Open incident' : 'Escalate to incident';
  $('dismissForm').hidden = !open;
  $('promoteTitle').value = anomaly.title;
}

async function loadDetail() {
  try {
    renderDetail(await apiGet(`/api/v1/anomalies/${enc(state.id)}`));
  } catch (error) {
    toast($('status'), `Failed to load the anomaly: ${errorText(error)}`, 'danger');
  }
}

async function settle(action, body, done) {
  try {
    renderDetail(
      await apiPost(`/api/v1/anomalies/${enc(current.id)}/${action}?framework=${enc(framework)}`, {
        ...body,
        expected_version: current.version,
      }),
    );
    toast($('status'), done, 'success');
    load();
  } catch (error) {
    toast($('status'), `Failed to settle the anomaly: ${errorText(error)}`, 'danger');
  }
}

function promote(target) {
  const title = $('promoteTitle').value.trim();
  settle(
    'promote',
    title ? { target, title } : { target },
    target === 'story' ? 'Story created.' : 'Incident opened.',
  );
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
$('makeStory').addEventListener('click', () => promote('story'));
$('makeIncident').addEventListener('click', () => promote('incident'));
$('promoteForm').addEventListener('submit', (ev) => ev.preventDefault());
$('dismissForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  settle(
    'dismiss',
    { dismissal: $('dismissal').value, note: $('dismissNote').value.trim() },
    'Anomaly dismissed.',
  );
});

readUrl();
if (state.id) loadDetail();
load();
loadWatches();
