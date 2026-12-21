// One anomaly on its own page: each source with a link to its events in the
// change's window, the context, what its reviewer may do (settle it, or
// reopen a dismissed one), its comments and its changelog. Hostile titles,
// labels and notes stay text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const MEMBERS = [
  {
    source: 'ci',
    label: 'CI <b>runner</b>',
    color: '#1d4ed8',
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
    color: '#fde68a',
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
  state: 'ongoing',
  started_at: '2026-10-10T09:00:00',
  ended_at: null,
  detected_at: '2026-10-10T11:20:00',
  correlated: true,
  broad: false,
  dismissal: null,
  version: 1,
  members: MEMBERS,
  note: '',
  decided_by: null,
  decided_at: null,
  evidence_held: true,
  story: null,
  incident: null,
  can_manage: true,
  can_make_story: true,
  can_make_incident: true,
  can_reopen: false,
};
const DISMISSED = {
  ...OPEN,
  title: 'Deploys went quiet',
  direction: 'drop',
  status: 'dismissed',
  state: 'dismissed',
  dismissal: 'false_positive',
  note: 'Planned <b>migration</b>',
  decided_by: 'bob',
  decided_at: '2026-10-10T12:00:00',
  correlated: false,
  ended_at: '2026-10-11T09:00:00',
  version: 2,
  members: [{ ...MEMBERS[0], kind: 'quiet', source: 'deploys', label: 'Deploys' }],
  can_make_story: false,
  can_make_incident: false,
  can_reopen: true,
};
const CHANGE = {
  id: 'c1',
  action: 'updated',
  summary: 'Updated Dismissed as, Note, Status',
  changed_at: '2026-10-10T12:00:00',
  changed_by_username: 'bob',
  changes: [{ field: 'status', label: 'Status', before: 'Open', after: 'Dismissed' }],
};
const THREAD = {
  id: 't1',
  created_by_username: 'ann',
  created_at: '2026-10-10T12:30:00',
  updated_at: '2026-10-10T12:30:00',
  unread: false,
  can_reply: false,
  posts: [
    { id: 'p1', author_username: 'ann', created_at: '2026-10-10T12:30:00', body: 'Load test?' },
  ],
};

async function anomaly(
  t,
  {
    me = { can_manage_anomalies: true },
    query = '&id=a1',
    detail = OPEN,
    threads = [],
    changes = [],
    post,
    failDetail = false,
    failChangelog = false,
    setup,
  } = {},
) {
  const requests = [];
  const ui = await page(t, 'anomaly', {
    me,
    query,
    setup,
    get: async (url) => {
      requests.push(url.pathname + url.search);
      if (url.pathname === '/api/v1/comments/entities/anomaly/a1')
        return { can_comment: true, threads };
      if (url.pathname === '/api/v1/anomalies/a1/changelog') {
        if (failChangelog) throw new Error('Changelog offline');
        return { items: changes };
      }
      if (url.pathname === '/api/v1/anomalies/a1') {
        if (failDetail) throw new Error('Anomaly not found');
        return detail;
      }
      throw new Error('Unexpected GET ' + url);
    },
    post: async (url, body) => {
      if (url.pathname.startsWith('/api/v1/me/inbox/')) {
        requests.push(`POST ${url.pathname}`);
        return { marked: 1 };
      }
      if (!post) throw new Error('Unexpected POST ' + url);
      return post(url, body);
    },
  });
  await settle(() => ui.el('anomalyTitle').textContent !== 'Loading' && ui.idle());
  const members = () =>
    [...ui.el('members').rows].map((row) => [...row.cells].map((cell) => cell.textContent));
  return { ui, requests, members };
}

test('an anomaly shows each source with its events, the context and what its reviewer may do', async (t) => {
  const { ui, requests, members } = await anomaly(t, { threads: [THREAD], changes: [CHANGE] });
  assert.equal(ui.el('anomalyTitle').textContent, OPEN.title);
  assert.equal(ui.document.title, `Keen - ${OPEN.title}`);
  assert.equal(
    ui.el('anomalyMeta').textContent,
    'Started 2026-10-10T09:00:00 · continuing · detected 2026-10-10T11:20:00',
  );
  // Its status is the register's badge, its meaning in the tooltip.
  assert.deepEqual(
    [...ui.el('anomalyBadges').children].map((badge) => [badge.textContent, badge.title]),
    [
      ['Ongoing', 'Open, and its change continues'],
      ['Sources changed together', ''],
    ],
  );
  assert.match(ui.el('anomalyContext').textContent, /do not usually rise and fall together/);
  assert.deepEqual(members(), [
    [
      'CI <b>runner</b>',
      'Spike',
      '2026-10-10T09:00:00',
      '2026-10-10T10:00:00',
      '41',
      '1.5',
      'View events',
    ],
    [
      'Web',
      'Spike (usually moves with another source)',
      '2026-10-10T09:00:00',
      'Continuing',
      '30',
      '2',
      'View events',
    ],
  ]);
  assert.equal(ui.el('members').querySelector('b'), null);
  assert.equal(ui.document.querySelector('main img'), null);
  const links = [...ui.el('members').querySelectorAll('[data-events-link]')].map((a) =>
    a.getAttribute('href'),
  );
  // The change's window: to its end, or open while it continues.
  assert.deepEqual(links, [
    '/events.html?source=ci&start_ts=2026-10-10T09%3A00%3A00&end_ts=2026-10-10T10%3A00%3A00&framework=A',
    '/events.html?source=web%2Fapp&start_ts=2026-10-10T09%3A00%3A00&framework=A',
  ]);
  // Each source is the badge the Sources page shows, opening its Insights tab.
  const [ci, web] = ui.el('members').querySelectorAll('a.badge-source');
  assert.equal(web.getAttribute('href'), '/source.html?source=web%2Fapp&tab=insights&framework=A');
  assert.deepEqual(
    [ci, web].map((badge) => [
      badge.title,
      badge.style.getPropertyValue('--src-rgb'),
      badge.style.color,
    ]),
    [
      ['ci', '29,78,216', ''],
      ['web/app', '253,230,138', 'rgb(17, 24, 39)'],
    ],
  );
  assert.equal(ui.el('settled').hidden, true);
  assert.equal(ui.el('actions').hidden, false);
  assert.equal(ui.el('promoteForm').hidden, false);
  assert.equal(ui.el('makeStory').hidden, false);
  assert.equal(ui.el('makeIncident').textContent, 'Open incident');
  assert.equal(ui.el('dismissForm').hidden, false);
  assert.equal(ui.el('reopenRow').hidden, true);
  assert.equal(ui.el('promoteTitle').value, OPEN.title);
  // Its comments and changelog load with it, and its notifications are read.
  assert.ok(requests.includes('/api/v1/anomalies/a1/changelog?limit=100'));
  assert.ok(requests.includes('POST /api/v1/me/inbox/records/anomaly/a1/read'));
  assert.equal(ui.el('commentCount').textContent, '1');
  assert.match(ui.el('commentPanel').textContent, /Load test\?/);
  assert.match(ui.el('changelog').textContent, /Updated Dismissed as, Note, Status/);
});

test('a reviewer makes a story, then escalates it to an incident', async (t) => {
  const posted = [];
  let fail = true;
  const story = {
    ...OPEN,
    status: 'promoted',
    state: 'promoted',
    version: 2,
    decided_by: 'alice',
    decided_at: '2026-10-10T12:00:00',
    story: { id: 's1', title: 'Release <i>storm</i>' },
    incident: { withheld: true },
    can_make_story: false,
    evidence_held: false,
  };
  const { ui, requests } = await anomaly(t, {
    post: async (url, body) => {
      posted.push([url.pathname + url.search, plain(body)]);
      if (fail) throw new Error('stories.manage permission required');
      return posted.length === 2 ? story : { ...story, version: 3, can_make_incident: false };
    },
  });
  ui.el('promoteForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  ui.el('promoteTitle').value = '  Release storm ';
  ui.el('makeStory').click();
  await settle(() => ui.el('status').textContent.includes('permission'));
  assert.equal(
    ui.el('status').textContent,
    'Failed to change the anomaly: stories.manage permission required',
  );
  fail = false;
  ui.el('makeStory').click();
  await settle(() => ui.el('status').textContent === 'Story created.');
  assert.deepEqual(posted[1], [
    '/api/v1/anomalies/a1/promote?framework=A',
    { target: 'story', title: 'Release storm', expected_version: 1 },
  ]);
  // The changelog shows the change.
  await settle(() => requests.filter((r) => r.includes('/changelog')).length === 2);
  assert.equal(ui.el('anomalyBadges').firstChild.textContent, 'Made into a record');
  assert.equal(ui.el('settled').hidden, false);
  assert.equal(
    ui.el('settled').textContent,
    'Made into a record by alice on 2026-10-10T12:00:00.Evidence retention has deleted the events this anomaly covered.Story: Release <i>storm</i>An incident you cannot open.',
  );
  assert.equal(
    ui.el('settled').querySelector('a').getAttribute('href'),
    '/story.html?id=s1&framework=A',
  );
  assert.equal(ui.el('makeStory').hidden, true);
  assert.equal(ui.el('makeIncident').textContent, 'Escalate to incident');
  assert.equal(ui.el('dismissForm').hidden, true);
  assert.equal(ui.el('reopenRow').hidden, true);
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

test('a reviewer dismisses an anomaly, then reopens it', async (t) => {
  const posted = [];
  const { ui } = await anomaly(t, {
    post: async (url, body) => {
      posted.push([url.pathname, plain(body)]);
      if (url.pathname.endsWith('/reopen')) return { ...OPEN, version: 3 };
      return { ...DISMISSED, dismissal: 'expected', decided_by: null, broad: true };
    },
  });
  let bells = 0;
  ui.window.keenRefreshBell = () => (bells += 1);
  ui.el('dismissal').value = 'expected';
  ui.el('dismissNote').value = '  Planned migration ';
  ui.el('dismissForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent === 'Anomaly dismissed.');
  // Its notifications were read for the person who dismissed it.
  assert.equal(bells, 1);
  assert.deepEqual(posted[0], [
    '/api/v1/anomalies/a1/dismiss',
    { dismissal: 'expected', note: 'Planned migration', expected_version: 1 },
  ]);
  assert.equal(ui.el('anomalyBadges').firstChild.textContent, 'Dismissed');
  const settled = ui.el('settled').textContent;
  assert.match(settled, /^Dismissed as expected by a removed account on 2026-10-10T12:00:00\./);
  assert.match(settled, /Planned <b>migration<\/b>/);
  assert.match(ui.el('anomalyContext').textContent, /Most watched sources changed at once/);
  assert.match(ui.el('anomalyMeta').textContent, / · ended 2026-10-11T09:00:00, lasted 1 d · /);
  // Only Reopen is offered.
  assert.equal(ui.el('actions').hidden, false);
  assert.equal(ui.el('promoteForm').hidden, true);
  assert.equal(ui.el('dismissForm').hidden, true);
  assert.equal(ui.el('reopenRow').hidden, false);
  ui.el('reopen').click();
  await settle(() => ui.el('status').textContent === 'Anomaly reopened.');
  assert.deepEqual(posted[1], ['/api/v1/anomalies/a1/reopen', { expected_version: 2 }]);
  assert.equal(ui.el('settled').hidden, true);
  assert.equal(ui.el('dismissForm').hidden, false);
  assert.equal(ui.el('reopenRow').hidden, true);
});

test('a reader sees an anomaly without actions', async (t) => {
  const { ui } = await anomaly(t, {
    me: { can_view_anomalies: true },
    detail: { ...DISMISSED, can_manage: false, can_reopen: false },
    failChangelog: true,
  });
  assert.equal(ui.el('actions').hidden, true);
  assert.equal(ui.el('anomalyContext').hidden, true);
  assert.equal(ui.el('members').rows[0].cells[1].textContent, 'Went quiet');
  assert.match(ui.el('settled').textContent, /^Dismissed as a false positive by bob/);
  assert.equal(ui.el('commentCount').textContent, '');
  assert.equal(ui.el('changelog').textContent, 'Failed to load changelog.');
});

test('a tab named in the address opens, and a missing anomaly is reported', async (t) => {
  for (const tab of ['comments', 'changelog', 'details']) {
    const shown = [];
    await anomaly(t, {
      query: `&id=a1&tab=${tab}`,
      setup(window) {
        window.bootstrap = {
          Tab: { getOrCreateInstance: (el) => ({ show: () => shown.push(el.id) }) },
        };
      },
    });
    assert.deepEqual(shown, tab === 'details' ? [] : [`${tab}Tab`]);
  }
  const missing = await anomaly(t, { failDetail: true });
  await settle(() => missing.ui.el('status').textContent.includes('not found'));
  assert.equal(
    missing.ui.el('status').textContent,
    'Failed to load the anomaly: Anomaly not found',
  );
  assert.equal(missing.ui.el('anomalyTitle').textContent, 'Anomaly unavailable');
  const unnamed = await anomaly(t, { query: '' });
  assert.equal(
    unnamed.ui.el('status').textContent,
    'Failed to load the anomaly: No anomaly was named.',
  );
  assert.deepEqual(unnamed.requests, []);
  // Nothing is marked read for an anomaly that did not open.
  assert.ok(!missing.requests.some((request) => request.startsWith('POST')));
});
