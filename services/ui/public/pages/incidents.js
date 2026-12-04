// The incident register: search, open and start incidents.
import {
  errorText,
  initNavbar,
  apiGet,
  apiPost,
  fmtTs,
  node,
  toast,
  getCurrentFramework,
  offsetPagerState,
} from '/app.js';
import { incidentHref, statusBadge } from '/pages/incident-related.js';

const $ = (id) => document.getElementById(id);
const me = await initNavbar();
const framework = getCurrentFramework();
const STATUSES = ['new', 'in_progress', 'pending_review', 'waiting', 'resolved'];
const state = { q: '', status: '', mine: false, limit: 50, offset: 0, total: 0 };

function readUrl() {
  const params = new URLSearchParams(location.search);
  state.q = params.get('q') || '';
  state.status = STATUSES.includes(params.get('status')) ? params.get('status') : '';
  state.mine = params.get('mine') === 'true';
  state.offset = Math.max(0, Number(params.get('offset')) || 0);
  $('q').value = state.q;
  $('statusFilter').value = state.status;
  $('mine').checked = state.mine;
}

function query() {
  return [
    ['q', state.q],
    ['status', state.status],
    ['mine', state.mine ? 'true' : ''],
  ];
}

function syncUrl() {
  const url = new URL(String(location.href), document.baseURI);
  for (const [key, value] of [...query(), ['offset', state.offset ? String(state.offset) : '']]) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  history.replaceState(history.state, '', url.pathname + url.search + url.hash);
}

function row(incident) {
  return node(
    'tr',
    { 'data-incident-id': incident.id },
    node(
      'td',
      { class: 'wrap' },
      node('a', { class: 'fw-semibold', href: incidentHref(incident, framework) }, incident.title),
    ),
    node('td', {}, statusBadge(incident)),
    node('td', { class: 'small-muted' }, incident.coordinator?.username || '-'),
    node('td', {}, String(incident.event_count)),
    node('td', {}, String(incident.story_count)),
    node('td', { class: 'small-muted' }, fmtTs(incident.updated_at)),
  );
}

async function load() {
  const params = new URLSearchParams(query().filter(([, value]) => value));
  params.set('limit', String(state.limit));
  params.set('offset', String(state.offset));
  $('meta').textContent = 'Loading';
  try {
    const data = await apiGet(`/api/v1/incidents?${params}`);
    state.total = data.total;
    const page = offsetPagerState(state);
    $('meta').textContent = `${page.start}-${page.end} of ${page.total}`;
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
                'No incidents match the current filters.',
              ),
            ),
          ]),
    );
  } catch (error) {
    toast($('status'), `Failed to load incidents: ${errorText(error)}`, 'danger');
    $('meta').textContent = '-';
  }
}

function reload() {
  syncUrl();
  load();
}

$('filters').addEventListener('submit', (ev) => {
  ev.preventDefault();
  state.q = $('q').value.trim();
  state.status = $('statusFilter').value;
  state.mine = $('mine').checked;
  state.offset = 0;
  reload();
});
$('reset').addEventListener('click', () => {
  $('q').value = '';
  $('statusFilter').value = '';
  $('mine').checked = false;
  Object.assign(state, { q: '', status: '', mine: false, offset: 0 });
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
$('showCreate').hidden = !(me?.is_admin || me?.can_manage_incidents);
$('showCreate').addEventListener('click', () => {
  $('createCard').hidden = false;
  $('createTitle').focus();
});
$('cancelCreate').addEventListener('click', () => {
  $('createCard').hidden = true;
});
$('createForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  try {
    const incident = await apiPost(`/api/v1/incidents?framework=${encodeURIComponent(framework)}`, {
      title: $('createTitle').value.trim(),
      status: $('createStatus').value,
    });
    location.assign(incidentHref(incident, framework));
  } catch (error) {
    toast($('status'), `Failed to create the incident: ${errorText(error)}`, 'danger');
  }
});

readUrl();
load();
