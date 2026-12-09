// The anomalies page: the register and its filter, one anomaly with what its
// reviewer may do, and each source's watch. Hostile titles, labels and notes
// stay text.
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
    detail = OPEN,
    watches = WATCHES,
    post,
    put,
    failList = false,
    failDetail = false,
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
      if (failDetail) throw new Error('Anomaly not found');
      return detail;
    },
    post,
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
    '/anomalies.html?id=a1&framework=A',
  );
  assert.equal(ui.el('meta').textContent, '1-2 of 2 · 1 open');
  assert.equal(ui.el('detail').hidden, true);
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
  const empty = await anomalies(t, { items: [] });
  assert.equal(empty.ui.el('rows').textContent, 'No anomalies match the current filter.');
  const failed = await anomalies(t, { failList: true });
  assert.equal(failed.ui.el('meta').textContent, '-');
  assert.equal(
    failed.ui.el('status').textContent,
    'Failed to load anomalies: Register <b>offline</b>',
  );
});

test('one anomaly shows each source, the context and what its reviewer may do', async (t) => {
  const { ui } = await anomalies(t, { query: '&id=a1' });
  await settle(() => !ui.el('detail').hidden);
  assert.equal(ui.el('detailTitle').textContent, 'Spikes in <img src=x> and Web');
  assert.equal(
    ui.el('detailMeta').textContent,
    'Started 2026-10-10T09:00:00 · continuing · detected 2026-10-10T11:20:00',
  );
  assert.deepEqual(
    [...ui.el('detailBadges').children].map((badge) => badge.textContent),
    ['Open', 'Sources changed together'],
  );
  assert.match(ui.el('detailContext').textContent, /do not usually rise and fall together/);
  const members = [...ui.el('members').rows].map((row) =>
    [...row.cells].map((cell) => cell.textContent),
  );
  assert.deepEqual(members, [
    ['CI <b>runner</b>', 'Spike', '2026-10-10T09:00:00', '2026-10-10T10:00:00', '41', '1.5'],
    [
      'Web',
      'Spike (usually moves with another source)',
      '2026-10-10T09:00:00',
      'Continuing',
      '30',
      '2',
    ],
  ]);
  assert.equal(ui.el('members').querySelector('b'), null);
  assert.equal(
    ui.el('members').querySelectorAll('a')[1].getAttribute('href'),
    '/source.html?source=web%2Fapp&tab=insights&framework=A',
  );
  assert.equal(ui.el('settled').hidden, true);
  assert.equal(ui.el('actions').hidden, false);
  assert.equal(ui.el('makeStory').hidden, false);
  assert.equal(ui.el('makeIncident').textContent, 'Open incident');
  assert.equal(ui.el('dismissForm').hidden, false);
  assert.equal(ui.el('promoteTitle').value, OPEN.title);
});

test('a reviewer makes a story, then escalates it to an incident', async (t) => {
  const posted = [];
  let fail = true;
  const story = {
    ...OPEN,
    status: 'promoted',
    version: 2,
    decided_by: 'alice',
    decided_at: '2026-10-10T12:00:00',
    story: { id: 's1', title: 'Release <i>storm</i>' },
    incident: { withheld: true },
    can_make_story: false,
    evidence_held: false,
  };
  const { ui } = await anomalies(t, {
    query: '&id=a1',
    post: async (url, body) => {
      posted.push([url.pathname + url.search, plain(body)]);
      if (fail) throw new Error('stories.manage permission required');
      return posted.length === 2 ? story : { ...story, version: 3, can_make_incident: false };
    },
  });
  await settle(() => !ui.el('detail').hidden);
  ui.el('promoteForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  ui.el('promoteTitle').value = '  Release storm ';
  ui.el('makeStory').click();
  await settle(() => ui.el('status').textContent.includes('permission'));
  assert.equal(
    ui.el('status').textContent,
    'Failed to settle the anomaly: stories.manage permission required',
  );
  fail = false;
  ui.el('makeStory').click();
  await settle(() => ui.el('status').textContent === 'Story created.');
  assert.deepEqual(posted[1], [
    '/api/v1/anomalies/a1/promote?framework=A',
    { target: 'story', title: 'Release storm', expected_version: 1 },
  ]);
  assert.equal(ui.el('settled').hidden, false);
  assert.equal(
    ui.el('settled').textContent,
    'Made into a record by alice on 2026-10-10T12:00:00.Evidence retention has deleted the events this anomaly covered.Story: Release <i>storm</i>A incident you cannot open.',
  );
  assert.equal(
    ui.el('settled').querySelector('a').getAttribute('href'),
    '/story.html?id=s1&framework=A',
  );
  assert.equal(ui.el('makeStory').hidden, true);
  assert.equal(ui.el('makeIncident').textContent, 'Escalate to incident');
  assert.equal(ui.el('dismissForm').hidden, true);
  ui.el('promoteTitle').value = ' ';
  ui.el('makeIncident').click();
  await settle(() => ui.el('status').textContent === 'Incident opened.');
  assert.deepEqual(posted[2], [
    '/api/v1/anomalies/a1/promote?framework=A',
    { target: 'incident', expected_version: 2 },
  ]);
  // Nothing is left to do with it.
  assert.equal(ui.el('actions').hidden, true);
});

test('a reviewer dismisses an anomaly with a reason and a note', async (t) => {
  const posted = [];
  const { ui } = await anomalies(t, {
    query: '&id=a1',
    post: async (url, body) => {
      posted.push([url.pathname, plain(body)]);
      return {
        ...DROP,
        id: 'a1',
        dismissal: 'expected',
        note: 'Planned <b>migration</b>',
        decided_by: null,
        decided_at: '2026-10-10T12:00:00',
        broad: true,
        incident: { id: 'i1', title: 'Outage' },
        can_make_story: false,
        can_make_incident: false,
        evidence_held: true,
      };
    },
  });
  await settle(() => !ui.el('detail').hidden);
  ui.el('dismissal').value = 'expected';
  ui.el('dismissNote').value = '  Planned migration ';
  ui.el('dismissForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent === 'Anomaly dismissed.');
  assert.deepEqual(posted[0], [
    '/api/v1/anomalies/a1/dismiss',
    { dismissal: 'expected', note: 'Planned migration', expected_version: 1 },
  ]);
  const settled = ui.el('settled').textContent;
  assert.match(settled, /^Dismissed as expected by a removed account on 2026-10-10T12:00:00\./);
  assert.match(settled, /Planned <b>migration<\/b>/);
  assert.match(settled, /Incident: Outage/);
  assert.match(ui.el('detailContext').textContent, /Most watched sources changed at once/);
  assert.match(ui.el('detailMeta').textContent, / · ended 2026-10-11T09:00:00 · /);
  assert.equal(ui.el('actions').hidden, true);
});

test('a reader sees an anomaly without actions, and a missing one is reported', async (t) => {
  const reader = await anomalies(t, {
    me: { can_view_anomalies: true },
    query: '&id=a2&status=dismissed',
    detail: {
      ...DROP,
      dismissal: 'false_positive',
      decided_by: 'bob',
      evidence_held: true,
      can_manage: false,
      can_make_story: false,
      can_make_incident: false,
    },
  });
  await settle(() => !reader.ui.el('detail').hidden);
  assert.equal(reader.ui.el('statusFilter').value, 'dismissed');
  assert.equal(reader.ui.el('actions').hidden, true);
  assert.equal(reader.ui.el('detailContext').hidden, true);
  assert.equal(reader.ui.el('members').rows[0].cells[1].textContent, 'Went quiet');
  assert.match(reader.ui.el('settled').textContent, /^Dismissed as a false positive by bob/);
  const missing = await anomalies(t, { query: '&id=gone', failDetail: true });
  await settle(() => missing.ui.el('status').textContent.includes('not found'));
  assert.equal(
    missing.ui.el('status').textContent,
    'Failed to load the anomaly: Anomaly not found',
  );
  assert.equal(missing.ui.el('detail').hidden, true);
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
