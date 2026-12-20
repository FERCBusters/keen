// The incident register: filters that follow the URL, paging, starting an
// incident and what a failure leaves.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const INCIDENTS = [
  {
    id: 'i1',
    title: 'Mailbox <b>compromise</b>',
    status: 'in_progress',
    status_label: 'In progress',
    coordinator: { id: 'u1', username: 'alice' },
    event_count: 3,
    story_count: 1,
    updated_at: '2026-06-01T09:00:00',
  },
  {
    id: 'i2',
    title: 'Lost laptop',
    status: 'resolved',
    status_label: 'Resolved',
    coordinator: null,
    event_count: 0,
    story_count: 0,
    updated_at: '2026-05-01T09:00:00',
  },
];

async function register(
  t,
  { me = { can_view_incidents: true }, query = '', post, globals, items = INCIDENTS, total } = {},
) {
  const requests = [];
  const ui = await page(t, 'incidents', {
    me,
    query,
    globals,
    get: async (url) => {
      requests.push(url.search);
      if (url.searchParams.get('q') === 'offline') throw new Error('Register <b>offline</b>');
      return {
        items,
        total: total ?? items.length,
        limit: 50,
        offset: Number(url.searchParams.get('offset')),
      };
    },
    post,
  });
  await settle(() => ui.el('meta').textContent !== 'Loading');
  const rows = () =>
    [...ui.document.querySelectorAll('#rows [data-incident-id]')].map((tr) =>
      [...tr.cells].map((td) => td.textContent),
    );
  return { ui, requests, rows };
}

test('incidents list with their status, coordinator and counts', async (t) => {
  const { ui, requests, rows } = await register(t);
  assert.deepEqual(requests, ['?limit=50&offset=0']);
  assert.deepEqual(rows(), [
    ['Mailbox <b>compromise</b>', 'In progress', 'alice', '3', '1', '2026-06-01T09:00:00'],
    ['Lost laptop', 'Resolved', '-', '0', '0', '2026-05-01T09:00:00'],
  ]);
  assert.equal(ui.document.querySelector('#rows b'), null);
  assert.equal(
    ui.document.querySelector('#rows a').getAttribute('href'),
    '/incident.html?id=i1&framework=A',
  );
  assert.equal(ui.el('meta').textContent, '1-2 of 2');
  assert.equal(ui.el('showCreate').hidden, true);
  // One page: neither pager shows.
  assert.equal(ui.el('pagerTop').hidden, true);
  assert.equal(ui.el('pagerBottom').hidden, true);
});

test('filters are read from and written to the URL', async (t) => {
  const { ui, requests } = await register(t, {
    query: '&status=waiting&q=mail&mine=true&offset=50',
    total: 60,
  });
  assert.deepEqual(requests, ['?q=mail&status=waiting&mine=true&limit=50&offset=50']);
  assert.equal(ui.el('statusFilter').value, 'waiting');
  assert.equal(ui.el('mine').checked, true);
  ui.el('q').value = ' laptop ';
  ui.el('statusFilter').value = '';
  ui.el('mine').checked = false;
  ui.el('filters').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => requests.length === 2);
  assert.equal(requests[1], '?q=laptop&limit=50&offset=0');
  assert.equal(new URL(ui.window.location.href).search, '?framework=A&q=laptop');
  ui.el('mine').checked = true;
  ui.el('reset').click();
  await settle(() => requests.length === 3);
  assert.equal(requests[2], '?limit=50&offset=0');
  assert.equal(new URL(ui.window.location.href).search, '?framework=A');
  assert.equal(ui.el('mine').checked, false);
});

test('an unknown status in the address is ignored and paging moves through the register', async (t) => {
  const { ui, requests } = await register(t, { query: '&status=closed', total: 120 });
  assert.equal(ui.el('statusFilter').value, '');
  const button = (host, name) => ui.el(host).querySelector(`[data-pager="${name}"]`);
  assert.equal(button('pagerTop', 'next').disabled, false);
  button('pagerTop', 'next').click();
  await settle(() => requests.length === 2);
  assert.equal(requests[1], '?limit=50&offset=50');
  assert.match(ui.window.location.search, /offset=50/);
  await settle(() => ui.el('meta').textContent === '51-100 of 120');
  button('pagerBottom', 'first').click();
  await settle(() => requests.length === 3);
  assert.equal(requests[2], '?limit=50&offset=0');
});

test('an empty register says so, and a failed load is reported', async (t) => {
  const empty = await register(t, { items: [] });
  assert.equal(empty.ui.el('rows').textContent, 'No incidents match the current filters.');
  const failed = await register(t, { query: '&q=offline' });
  assert.equal(failed.ui.el('meta').textContent, '-');
  assert.equal(
    failed.ui.el('status').textContent,
    'Failed to load incidents: Register <b>offline</b>',
  );
});

test('a manager starts an incident and lands on its page', async (t) => {
  const assigned = [];
  const posted = [];
  let fail = true;
  const { ui } = await register(t, {
    me: { can_manage_incidents: true },
    globals: {
      location: {
        origin: 'https://keen.example',
        href: 'https://keen.example/incidents.html?framework=A',
        search: '?framework=A',
        assign: (u) => assigned.push(u),
      },
    },
    post: async (url, body) => {
      posted.push([url.pathname + url.search, plain(body)]);
      if (fail) throw new Error('Title refused');
      return { id: 'new' };
    },
  });
  assert.equal(ui.el('showCreate').hidden, false);
  ui.el('showCreate').click();
  assert.equal(ui.el('createCard').hidden, false);
  ui.el('createTitle').value = '  Mailbox compromise ';
  ui.el('createStatus').value = 'in_progress';
  ui.el('createForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent.includes('Title refused'));
  assert.equal(ui.el('status').textContent, 'Failed to create the incident: Title refused');
  fail = false;
  ui.el('createForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => assigned.length === 1);
  assert.deepEqual(posted[1], [
    '/api/v1/incidents?framework=A',
    { title: 'Mailbox compromise', status: 'in_progress' },
  ]);
  assert.deepEqual(assigned, ['/incident.html?id=new&framework=A']);
  ui.el('cancelCreate').click();
  assert.equal(ui.el('createCard').hidden, true);
  // Administrators start incidents too.
  const admin = await register(t, { me: { is_admin: true } });
  assert.equal(admin.ui.el('showCreate').hidden, false);
});
