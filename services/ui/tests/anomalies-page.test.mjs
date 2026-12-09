// The anomalies page: the register and its filter, each anomaly opening on its
// own page, and each source's watch. Hostile titles and labels stay text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const MEMBERS = [
  {
    source: 'ci',
    label: 'CI <b>runner</b>',
    kind: 'spike',
    started_at: '2026-10-10T09:00:00',
    ended_at: '2026-10-10T10:00:00',
    observed_events: 41,
    expected_events: 1.5,
    usually_together: false,
  },
  {
    source: 'web/app',
    label: 'Web',
    kind: 'spike',
    started_at: '2026-10-10T09:00:00',
    ended_at: null,
    observed_events: 30,
    expected_events: 2,
    usually_together: true,
  },
];
const OPEN = {
  id: 'a1',
  title: 'Spikes in <img src=x> and Web',
  direction: 'spike',
  status: 'open',
  started_at: '2026-10-10T09:00:00',
  ended_at: null,
  detected_at: '2026-10-10T11:20:00',
  correlated: true,
  broad: false,
  version: 1,
  members: MEMBERS,
  note: '',
  decided_by: null,
  decided_at: null,
  story: null,
  incident: null,
  can_manage: true,
  can_make_story: true,
  can_make_incident: true,
};
const DROP = {
  ...OPEN,
  id: 'a2',
  title: 'Deploys went quiet',
  direction: 'drop',
  status: 'dismissed',
  correlated: false,
  ended_at: '2026-10-11T09:00:00',
  members: [{ ...MEMBERS[0], kind: 'quiet', source: 'deploys', label: 'Deploys' }],
};
const WATCHES = [
  {
    source: 'ci',
    sensitivity: 'high',
    muted_until: '2026-10-12T00:00:00',
    evaluated_through: '2026-10-10T11:00:00',
  },
  { source: 'web', sensitivity: 'normal', muted_until: null, evaluated_through: null },
];

async function anomalies(
  t,
  {
    me = { can_manage_anomalies: true },
    query = '',
    items = [OPEN, DROP],
    total,
    watches = WATCHES,
    put,
    failList = false,
    failWatches = false,
  } = {},
) {
  const requests = [];
  const ui = await page(t, 'anomalies', {
    me,
    query,
    get: async (url) => {
      requests.push(url.pathname + url.search);
      if (url.pathname === '/api/v1/anomalies/watches') {
        if (failWatches) throw new Error('Watches <b>offline</b>');
        return { items: watches };
      }
      if (url.pathname === '/api/v1/anomalies') {
        if (failList) throw new Error('Register <b>offline</b>');
        return {
          items,
          total: total ?? items.length,
          open_count: 1,
          limit: 50,
          offset: Number(url.searchParams.get('offset')),
        };
      }
      throw new Error('Unexpected GET ' + url);
    },
    put,
  });
  await settle(() => ui.el('meta').textContent !== 'Loading' && ui.idle());
  const rows = () =>
    [...ui.document.querySelectorAll('#rows [data-anomaly-id]')].map((tr) =>
      [...tr.cells].map((td) => td.textContent),
    );
  return { ui, requests, rows };
}

test('open anomalies are listed first, as text, and the filter follows the URL', async (t) => {
  const { ui, requests, rows } = await anomalies(t);
  assert.deepEqual(requests.slice(0, 2).sort(), [
    '/api/v1/anomalies/watches',
    '/api/v1/anomalies?status=open&limit=50&offset=0',
  ]);
  assert.deepEqual(rows(), [
    [
      'Spikes in <img src=x> and Web',
      'Spike',
      '2026-10-10T09:00:00',
      '2026-10-10T11:20:00',
      'Open',
    ],
    ['Deploys went quiet', 'Drop', '2026-10-10T09:00:00', '2026-10-10T11:20:00', 'Dismissed'],
  ]);
  assert.equal(ui.document.querySelector('#rows img'), null);
  assert.equal(
    ui.document.querySelector('#rows a').getAttribute('href'),
    '/anomaly.html?id=a1&framework=A',
  );
  assert.equal(ui.el('meta').textContent, '1-2 of 2 · 1 open');
  ui.el('statusFilter').value = 'all';
  ui.el('filters').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => requests.includes('/api/v1/anomalies?limit=50&offset=0'));
  assert.match(ui.window.location.search, /status=all/);
});

test('an unknown filter reads as open, paging moves through the register, and failures are reported', async (t) => {
  const { ui, requests } = await anomalies(t, { query: '&status=closed&offset=50', total: 120 });
  assert.equal(ui.el('statusFilter').value, 'open');
  assert.ok(requests.includes('/api/v1/anomalies?status=open&limit=50&offset=50'));
  ui.el('next').click();
  await settle(() => requests.includes('/api/v1/anomalies?status=open&limit=50&offset=100'));
  assert.match(ui.window.location.search, /offset=100/);
  ui.el('prev').click();
  ui.el('prev').click();
  await settle(() => !/offset/.test(ui.window.location.search));
  const promoted = await anomalies(t, { query: '&status=promoted' });
  assert.equal(promoted.ui.el('statusFilter').value, 'promoted');
  assert.ok(promoted.requests.includes('/api/v1/anomalies?status=promoted&limit=50&offset=0'));
  const empty = await anomalies(t, { items: [] });
  assert.equal(empty.ui.el('rows').textContent, 'No anomalies match the current filter.');
  const failed = await anomalies(t, { failList: true });
  assert.equal(failed.ui.el('meta').textContent, '-');
  assert.equal(
    failed.ui.el('status').textContent,
    'Failed to load anomalies: Register <b>offline</b>',
  );
});

test('managers tune each source; readers see the watch only', async (t) => {
  const saved = [];
  let fail = false;
  const { ui, requests } = await anomalies(t, {
    put: async (url, body) => {
      saved.push([url.pathname, plain(body)]);
      if (fail) throw new Error('Source not found');
      return body;
    },
  });
  const cells = (row) => [...row.cells].map((cell) => cell.textContent);
  const [ci, web] = ui.el('watches').rows;
  assert.deepEqual(cells(ci), [
    'ci',
    'LowNormalHigh',
    '2026-10-12T00:00:00',
    '2026-10-10T11:00:00',
    'Unmute',
  ]);
  assert.deepEqual(cells(web).slice(2), ['-', 'Not yet', 'Mute for 24 hours']);
  const select = ci.querySelector('select');
  assert.equal(select.value, 'high');
  assert.equal(select.getAttribute('aria-label'), 'Sensitivity for ci');
  select.value = 'low';
  select.dispatchEvent(new ui.window.Event('change'));
  await settle(() => ui.el('status').textContent === 'Watch for ci saved.');
  ci.querySelector('button').click();
  web.querySelector('button').click();
  await settle(() => saved.length === 3);
  assert.deepEqual(saved, [
    ['/api/v1/anomalies/watches', { source: 'ci', sensitivity: 'low' }],
    ['/api/v1/anomalies/watches', { source: 'ci', mute_hours: 0 }],
    ['/api/v1/anomalies/watches', { source: 'web', mute_hours: 24 }],
  ]);
  await settle(() => requests.filter((r) => r.endsWith('/watches')).length === 4);
  fail = true;
  ui.el('watches').rows[0].querySelector('button').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed'));
  assert.equal(ui.el('status').textContent, 'Failed to save the watch: Source not found');
  const reader = await anomalies(t, { me: { can_view_anomalies: true } });
  assert.deepEqual(cells(reader.ui.el('watches').rows[0]), [
    'ci',
    'High',
    '2026-10-12T00:00:00',
    '2026-10-10T11:00:00',
    '',
  ]);
  const empty = await anomalies(t, { watches: [] });
  assert.equal(empty.ui.el('watches').textContent, 'Keen has not judged any source yet.');
  const failed = await anomalies(t, { failWatches: true });
  assert.equal(
    failed.ui.el('watches').textContent,
    'Failed to load watched sources: Watches <b>offline</b>',
  );
  // Administrators manage watches too.
  const admin = await anomalies(t, { me: { is_admin: true } });
  assert.ok(admin.ui.el('watches').querySelector('select'));
});

test('a link sent before anomalies had their own page opens the anomaly there', async (t) => {
  const moved = [];
  const ui = await page(t, 'anomalies', {
    me: { can_view_anomalies: true },
    globals: { location: { search: '?id=a%201&framework=A', replace: (url) => moved.push(url) } },
    get: async (url) => {
      throw new Error('Unexpected GET ' + url);
    },
  });
  await settle(() => moved.length === 1);
  assert.deepEqual(moved, ['/anomaly.html?id=a+1&framework=A']);
  assert.equal(ui.el('meta').textContent, 'Loading');
});
