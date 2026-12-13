// The anomalies page: the register and its filter, each anomaly opening on its
// own page, the ended ones dismissed together, and each source's watch.
// Hostile titles and labels stay text.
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
const ENDED = {
  ...OPEN,
  id: 'a3',
  title: 'Builds went quiet',
  direction: 'drop',
  version: 2,
  ended_at: '2026-10-10T11:30:00',
  members: [{ ...MEMBERS[0], kind: 'quiet', source: 'builds', label: 'Builds' }],
};
const WATCHES = [
  {
    source: 'ci',
    label: 'CI <b>runner</b>',
    color: '#1d4ed8',
    sensitivity: 'high',
    muted_until: '2026-10-12T00:00:00',
    muted_forever: false,
    evaluated_through: '2026-10-10T11:00:00',
  },
  {
    source: 'web/app',
    label: 'web/app',
    color: 'not a colour',
    sensitivity: 'normal',
    muted_until: null,
    muted_forever: false,
    evaluated_through: null,
  },
  {
    source: 'deploys',
    label: 'Deploys',
    color: '#64748b',
    sensitivity: 'low',
    muted_until: null,
    muted_forever: true,
    evaluated_through: '2026-10-10T11:00:00',
  },
];

async function anomalies(
  t,
  {
    me = { can_manage_anomalies: true },
    query = '',
    items = [OPEN, DROP],
    total,
    endedCount = 0,
    watches = WATCHES,
    post,
    put,
    failList = false,
    failWatches = false,
    confirm = true,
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
          ended_count: endedCount,
          limit: 50,
          offset: Number(url.searchParams.get('offset')),
        };
      }
      throw new Error('Unexpected GET ' + url);
    },
    post,
    put,
    confirm,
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
      'Continuing',
      '2026-10-10T11:20:00',
      'Open',
    ],
    [
      'Deploys went quiet',
      'Drop',
      '2026-10-10T09:00:00',
      '1 d',
      '2026-10-10T11:20:00',
      'Dismissed',
    ],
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

test('open anomalies are listed as still going or ended, with how long each lasted', async (t) => {
  const going = await anomalies(t, { query: '&status=open-continuing', items: [OPEN] });
  assert.equal(going.ui.el('statusFilter').value, 'open-continuing');
  assert.ok(going.requests.includes('/api/v1/anomalies?status=open&ended=false&limit=50&offset=0'));
  assert.equal(going.ui.el('dismissEndedForm').hidden, true);
  const ended = await anomalies(t, {
    query: '&status=open-ended',
    items: [ENDED],
    endedCount: 3,
  });
  assert.ok(ended.requests.includes('/api/v1/anomalies?status=open&ended=true&limit=50&offset=0'));
  assert.equal(ended.ui.el('meta').textContent, '1-1 of 1 · 1 open · 3 ended, awaiting review');
  assert.deepEqual(ended.rows()[0].slice(3, 4), ['2 h 30 min']);
});

test('managers dismiss the ended anomalies listed together, or none of them', async (t) => {
  const posted = [];
  let fail = false;
  const { ui, requests } = await anomalies(t, {
    query: '&status=open-ended&offset=50',
    items: [ENDED, { ...ENDED, id: 'a4', version: 3 }],
    total: 52,
    post: async (url, body) => {
      posted.push([url.pathname, plain(body)]);
      if (fail) throw new Error('This anomaly is still going');
      return { dismissed: 2 };
    },
  });
  assert.equal(ui.el('dismissEndedForm').hidden, false);
  assert.equal(ui.el('dismissEnded').textContent, 'Dismiss these 2 anomalies');
  ui.el('endedDismissal').value = 'expected';
  ui.el('endedNote').value = '  Planned <b>maintenance</b> ';
  ui.el('dismissEndedForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent === '2 anomalies dismissed.');
  assert.deepEqual(posted, [
    [
      '/api/v1/anomalies/dismiss-ended',
      {
        dismissal: 'expected',
        note: 'Planned <b>maintenance</b>',
        anomalies: [
          { id: 'a3', expected_version: 2 },
          { id: 'a4', expected_version: 3 },
        ],
      },
    ],
  ]);
  assert.equal(ui.el('endedNote').value, '');
  // The list loads again from its first page.
  await settle(() =>
    requests.includes('/api/v1/anomalies?status=open&ended=true&limit=50&offset=0'),
  );
  // A refusal changes nothing: the list loads again for the reviewer to look.
  fail = true;
  ui.el('endedNote').value = 'Again';
  ui.el('dismissEndedForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent.startsWith('Failed'));
  assert.equal(
    ui.el('status').textContent,
    'Failed to dismiss the anomalies: This anomaly is still going',
  );
  assert.equal(ui.el('endedNote').value, 'Again');
  // Declined, nothing is sent.
  const declined = await anomalies(t, {
    query: '&status=open-ended',
    items: [ENDED],
    confirm: (options) => {
      assert.deepEqual(plain(options), {
        title: 'Dismiss ended anomalies',
        message: 'Dismiss the 1 anomaly listed as False positive?',
        confirmLabel: 'Dismiss',
      });
      return false;
    },
    post: async () => assert.fail('Nothing is dismissed'),
  });
  assert.equal(declined.ui.el('dismissEnded').textContent, 'Dismiss these 1 anomaly');
  declined.ui
    .el('dismissEndedForm')
    .dispatchEvent(new declined.ui.window.Event('submit', { cancelable: true }));
  await new Promise((r) => setTimeout(r, 20));
  // Readers, an empty list and a failed list offer nothing to dismiss.
  for (const options of [{ me: { can_view_anomalies: true } }, { items: [] }, { failList: true }]) {
    const other = await anomalies(t, { query: '&status=open-ended', items: [ENDED], ...options });
    assert.equal(other.ui.el('dismissEndedForm').hidden, true);
  }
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
  const [ci, web, deploys] = ui.el('watches').rows;
  const periods = '24 hours1 week1 month3 months1 yearForeverMute';
  assert.deepEqual(cells(ci), [
    'CI <b>runner</b>',
    'LowNormalHigh',
    '2026-10-12T00:00:00',
    '2026-10-10T11:00:00',
    'Unmute',
  ]);
  assert.deepEqual(cells(web).slice(2), ['-', 'Not yet', periods]);
  assert.deepEqual(cells(deploys).slice(2), ['Forever', '2026-10-10T11:00:00', 'Unmute']);
  // Each source is the badge the Sources page shows, opening the source's page.
  const badges = [...ui.el('watches').querySelectorAll('a.badge-source')];
  assert.equal(ui.el('watches').querySelector('b'), null);
  assert.deepEqual(
    badges.map((badge) => [
      badge.getAttribute('href'),
      badge.title,
      badge.style.getPropertyValue('--src-rgb'),
    ]),
    [
      ['/source.html?source=ci&framework=A', 'ci', '29,78,216'],
      ['/source.html?source=web%2Fapp&framework=A', '', ''],
      ['/source.html?source=deploys&framework=A', 'deploys', '100,116,139'],
    ],
  );
  const select = ci.querySelector('select');
  assert.equal(select.value, 'high');
  assert.equal(select.getAttribute('aria-label'), 'Sensitivity for CI <b>runner</b>');
  select.value = 'low';
  select.dispatchEvent(new ui.window.Event('change'));
  await settle(() => ui.el('status').textContent === 'Watch for CI <b>runner</b> saved.');
  // A muted source is unmuted at any time, whether its mute is timed or not.
  ci.querySelector('button').click();
  deploys.querySelector('button').click();
  // Any other is muted for the period chosen, 24 hours unless another is.
  const period = web.querySelectorAll('select')[1];
  assert.equal(period.getAttribute('aria-label'), 'Mute web/app for');
  const mute = web.querySelector('button');
  mute.click();
  for (const value of [String(24 * 7), String(24 * 30), String(24 * 90), String(24 * 365)]) {
    period.value = value;
    mute.click();
  }
  period.value = 'forever';
  mute.click();
  await settle(() => saved.length === 9);
  const watch = (change) => ['/api/v1/anomalies/watches', change];
  assert.deepEqual(saved, [
    watch({ source: 'ci', sensitivity: 'low' }),
    watch({ source: 'ci', mute_hours: 0 }),
    watch({ source: 'deploys', mute_hours: 0 }),
    watch({ source: 'web/app', mute_hours: 24 }),
    watch({ source: 'web/app', mute_hours: 168 }),
    watch({ source: 'web/app', mute_hours: 720 }),
    watch({ source: 'web/app', mute_hours: 2160 }),
    watch({ source: 'web/app', mute_hours: 8760 }),
    watch({ source: 'web/app', mute_forever: true }),
  ]);
  await settle(() => requests.filter((r) => r.endsWith('/watches')).length === 10);
  fail = true;
  ui.el('watches').rows[0].querySelector('button').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed'));
  assert.equal(ui.el('status').textContent, 'Failed to save the watch: Source not found');
  const reader = await anomalies(t, { me: { can_view_anomalies: true } });
  assert.deepEqual(cells(reader.ui.el('watches').rows[0]), [
    'CI <b>runner</b>',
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
