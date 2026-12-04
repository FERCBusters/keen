// The incidents that include a record, on the record's own page: the list,
// the forms that add the record to an open incident or start one with it, the
// read-only list of a control or clause, the Related items card, and what
// readers, other accounts and failures see.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';
import { settle } from './support/page-fixture.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const PAGE =
  '<main><ul class="nav nav-tabs"><li><button id="incidentsTab">Incidents</button></li></ul>' +
  '<section id="incidentsPane"></section></main>';
const RELATED = [
  {
    id: 'i1',
    title: 'Mailbox <b>compromise</b>',
    status: 'in_progress',
    status_label: 'In progress',
    coordinator: { id: 'u1', username: 'alice' },
    updated_at: '2026-06-01',
    version: 3,
  },
  {
    id: 'i2',
    title: 'Lost laptop',
    status: 'resolved',
    status_label: 'Resolved',
    coordinator: null,
    updated_at: '2026-06-02',
    version: 1,
  },
];
const OPEN = [
  RELATED[0],
  { id: 'i3', title: 'Phishing <i>wave</i>', status: 'new', version: 7 },
  { id: 'i4', title: 'Old outage', status: 'resolved', version: 2 },
];

async function mount(
  t,
  {
    me = { is_admin: true },
    kind = 'event',
    id = 'e1',
    trigger = true,
    related = () => ({ items: RELATED }),
    open = () => ({ items: OPEN }),
    post = async () => ({ id: 'new', title: 'New incident' }),
    options = {},
  } = {},
) {
  const calls = [];
  const answer = (handler) => async (url, body) => {
    calls.push({ url, body: body === undefined ? undefined : plain(body) });
    return handler(url, body);
  };
  const ui = await loadUi('pages/incident-related.js', {
    html: PAGE,
    url: 'https://keen.example/event.html?framework=A&id=e1',
    vendor: {
      apiGet: answer(async (url) => {
        if (url.startsWith('/api/v1/incidents/related/')) return related(url);
        if (url === '/api/v1/incidents?limit=200') return open(url);
        throw new Error('Unexpected GET ' + url);
      }),
      apiPost: answer(post),
      withFramework: (path, fw) => {
        const u = new URL(path, 'https://keen.example');
        u.searchParams.set('framework', fw);
        return u.pathname + u.search;
      },
      getCurrentFramework: () => 'A',
      fmtTs: (value) => `on ${value}`,
    },
  });
  t.after(ui.close);
  const el = (name) => ui.document.getElementById(name);
  const mounted = ui.api.mountIncidentRelated({
    me,
    kind,
    id,
    host: el('incidentsPane'),
    trigger: trigger ? el('incidentsTab') : null,
    ...options,
  });
  const show = () => el('incidentsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  const submit = (selector) =>
    ui.document
      .querySelector(selector)
      .dispatchEvent(new ui.window.Event('submit', { bubbles: true, cancelable: true }));
  const status = () => el('incidentsPane').querySelector('[role="status"]');
  return { ui, calls, mounted, el, show, submit, status };
}

test('the incidents load when their tab is first shown, once', async (t) => {
  const loaded = [];
  const view = await mount(t, { options: { onLoad: (items) => loaded.push(items.length) } });
  const { el, calls } = view;
  assert.match(el('incidentsPane').textContent, /Loading incidents/);
  assert.deepEqual(calls, [], 'nothing loads until the tab is shown');
  view.show();
  await settle(() => el('incidentRelatedChoice').options.length === 2);
  assert.equal(calls[0].url, '/api/v1/incidents/related/event/e1');
  const pane = el('incidentsPane');
  assert.deepEqual(
    [...pane.querySelectorAll('.list-group a')].map((a) => [a.textContent, a.getAttribute('href')]),
    [
      ['Mailbox <b>compromise</b>', '/incident.html?id=i1&framework=A'],
      ['Lost laptop', '/incident.html?id=i2&framework=A'],
    ],
  );
  assert.equal(pane.querySelector('.list-group b'), null);
  assert.deepEqual(
    [...pane.querySelectorAll('.list-group .badge')].map((b) => [b.textContent, b.className]),
    [
      ['In progress', 'badge text-bg-warning'],
      ['Resolved', 'badge text-bg-secondary'],
    ],
  );
  assert.deepEqual(
    [...pane.querySelectorAll('.list-group .small-muted')].map((m) => m.textContent),
    ['Coordinator alice · updated on 2026-06-01', 'No coordinator · updated on 2026-06-02'],
  );
  // Open incidents only, without those that already include the record.
  assert.deepEqual(
    [...el('incidentRelatedChoice').options].map((o) => [
      o.value,
      o.textContent,
      o.dataset.version,
    ]),
    [
      ['', 'Choose an open incident', undefined],
      ['i3', 'Phishing <i>wave</i>', '7'],
    ],
  );
  assert.deepEqual(loaded, [2]);
  view.show();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(calls.length, 2);
});

test('managers add the record to an open incident or start one with it', async (t) => {
  let related = RELATED;
  const posted = [];
  const view = await mount(t, {
    trigger: false,
    related: () => ({ items: related }),
    post: async (url, body) => {
      posted.push([url, plain(body)]);
      if (url.endsWith('/records?framework=A')) related = [...RELATED, OPEN[1]];
      return { id: 'i9', title: plain(body).title };
    },
  });
  const { el, submit, status } = view;
  // Without a tab, the list loads straight away.
  await settle(() => el('incidentRelatedChoice').options.length === 2);

  // Nothing chosen and nothing typed: nothing is sent.
  submit('[data-incident-add]');
  el('incidentRelatedTitle').value = '   ';
  submit('[data-incident-start]');
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(posted, []);

  el('incidentRelatedChoice').value = 'i3';
  submit('[data-incident-add]');
  await settle(() => /Added to/.test(status().textContent));
  assert.deepEqual(posted[0], [
    '/api/v1/incidents/i3/records?framework=A',
    { records: [{ kind: 'event', entity_id: 'e1' }], expected_version: 7 },
  ]);
  assert.equal(status().textContent, 'Added to Phishing <i>wave</i>.');
  assert.equal(status().className, 'small mt-2 text-success');
  assert.equal(el('incidentsPane').querySelectorAll('.list-group li').length, 3);
  assert.equal(el('incidentRelatedChoice').options[0].textContent, 'No other open incidents');

  el('incidentRelatedTitle').value = '  Supplier outage  ';
  submit('[data-incident-start]');
  await settle(() => /Started the incident/.test(status().textContent));
  assert.deepEqual(posted[1], [
    '/api/v1/incidents?framework=A',
    { title: 'Supplier outage', event_ids: ['e1'] },
  ]);
  assert.equal(status().textContent, 'Started the incident Supplier outage.');
  assert.equal(el('incidentRelatedTitle').value, '');
});

test('each kind of record starts an incident naming it', async (t) => {
  for (const [kind, named] of [
    ['story', { story_ids: ['x1'] }],
    ['document', { relationships: [{ target_type: 'document', target_id: 'x1' }] }],
    ['asset', { relationships: [{ target_type: 'asset', target_id: 'x1' }] }],
    ['risk', { relationships: [{ target_type: 'risk', target_id: 'x1' }] }],
  ]) {
    const posted = [];
    const view = await mount(t, {
      kind,
      id: 'x1',
      trigger: false,
      post: async (url, body) => {
        posted.push(plain(body));
        return { id: 'i9', title: 'New' };
      },
    });
    await settle(() => view.el('incidentRelatedChoice').options.length === 2);
    assert.match(view.el('incidentsPane').textContent, new RegExp(`Add this ${kind} to an`));
    view.el('incidentRelatedTitle').value = 'New';
    view.submit('[data-incident-start]');
    await settle(() => posted.length === 1);
    assert.deepEqual(posted[0], { title: 'New', ...named }, kind);
  }
});

test('failures are said in the card and leave the forms usable', async (t) => {
  const view = await mount(t, {
    trigger: false,
    open: () => {
      throw new Error('Listing <b>refused</b>');
    },
    post: async () => {
      throw new Error('Saving refused');
    },
  });
  const { el, submit, status } = view;
  await settle(() => /Could not list incidents/.test(status().textContent));
  assert.equal(status().textContent, 'Could not list incidents: Listing <b>refused</b>');
  assert.equal(status().className, 'small mt-2 text-danger');
  assert.deepEqual(
    [...el('incidentRelatedChoice').options].map((o) => o.textContent),
    ['Incidents could not be listed'],
  );
  // A chosen incident that cannot be saved is reported, and the choices are read again.
  el('incidentRelatedChoice').append(view.ui.document.createElement('option'));
  const option = el('incidentRelatedChoice').lastElementChild;
  option.value = 'i3';
  option.dataset.version = '7';
  option.textContent = 'Picked';
  el('incidentRelatedChoice').value = 'i3';
  submit('[data-incident-add]');
  await settle(
    () => view.calls.filter((c) => c.url === '/api/v1/incidents?limit=200').length === 2,
  );
  assert.equal(status().textContent, 'Could not list incidents: Listing <b>refused</b>');
  el('incidentRelatedTitle').value = 'Outage';
  submit('[data-incident-start]');
  await settle(() => /Could not start the incident/.test(status().textContent));
  assert.equal(status().textContent, 'Could not start the incident: Saving refused');
  assert.equal(el('incidentRelatedTitle').value, 'Outage');
});

test('a refused add says so before the choices are read again', async (t) => {
  const view = await mount(t, {
    trigger: false,
    post: async () => {
      throw new Error('Version changed');
    },
  });
  await settle(() => view.el('incidentRelatedChoice').options.length === 2);
  view.el('incidentRelatedChoice').value = 'i3';
  view.submit('[data-incident-add]');
  await settle(() => /Could not add it/.test(view.status().textContent));
  assert.equal(view.status().textContent, 'Could not add it to the incident: Version changed');
});

test('an unreadable list is said, and showing the tab again tries once more', async (t) => {
  let fail = true;
  const view = await mount(t, {
    related: () => {
      if (fail) throw new Error('forbidden');
      return { items: [] };
    },
  });
  view.show();
  await settle(() => /unavailable/.test(view.el('incidentsPane').textContent));
  assert.equal(view.calls.length, 1, 'no choices are read without a list');
  fail = false;
  view.show();
  await settle(() =>
    /No incident includes this event yet\./.test(view.el('incidentsPane').textContent),
  );
});

test('readers see the list without forms, and a control or clause never has them', async (t) => {
  for (const options of [
    { me: { can_view_incidents: true } },
    { kind: 'control', id: 'c1' },
    { kind: 'clause', id: 'k1' },
  ]) {
    const view = await mount(t, { trigger: false, ...options });
    await settle(() => view.el('incidentsPane').querySelectorAll('.list-group li').length === 2);
    assert.equal(view.el('incidentRelatedChoice'), null);
    assert.equal(view.calls.length, 1);
  }
});

test('a tab already open loads the list at once', async (t) => {
  const active = await (async () => {
    const ui = await loadUi('pages/incident-related.js', {
      html: PAGE.replace('id="incidentsTab"', 'id="incidentsTab" class="active"'),
      vendor: {
        apiGet: async () => ({ items: [] }),
        getCurrentFramework: () => 'A',
        withFramework: (path) => path,
      },
    });
    t.after(ui.close);
    // Without a framework the page's own is used, and without onLoad nothing breaks.
    ui.api.mountIncidentRelated({
      me: { can_view_incidents: true },
      kind: 'clause',
      id: 'k1',
      host: ui.document.getElementById('incidentsPane'),
      trigger: ui.document.getElementById('incidentsTab'),
    });
    return ui;
  })();
  await settle(() =>
    /No incident includes this clause yet\./.test(
      active.document.getElementById('incidentsPane').textContent,
    ),
  );
});

test('nothing mounts without a record, a known kind or a reader of incidents', async (t) => {
  for (const options of [
    { id: '' },
    { kind: 'vendor' },
    { me: { can_view_stories: true } },
    { me: null },
    { me: { is_admin: true, features: { enabled: { incidents: false } } } },
  ]) {
    const view = await mount(t, options);
    assert.equal(view.mounted, null, JSON.stringify(options));
    assert.equal(view.el('incidentsPane').textContent, '');
  }
  const helpers = (await mount(t)).ui.api;
  assert.equal(helpers.canManageIncidents({ can_view_incidents: true }), false);
  assert.equal(
    helpers.canManageIncidents({ can_view_incidents: true, can_manage_incidents: true }),
    true,
  );
  assert.equal(helpers.incidentHref({ id: 'a b' }), '/incident.html?id=a+b&framework=A');
});

test('the Related items card counts the incidents and is left out for others', async (t) => {
  const view = await mount(t, { trigger: false, me: null });
  const { api, document } = view.ui;
  const tab = document.getElementById('incidentsTab');
  const card = api.incidentsCard({
    me: { can_view_incidents: true },
    kind: 'document',
    id: 'd1',
    framework: 'A',
    trigger: tab,
  });
  document.body.append(card);
  assert.equal(card.id, 'relatedIncidentsCard');
  assert.match(card.textContent, /Incidents that include this document\./);
  tab.dispatchEvent(new view.ui.window.Event('shown.bs.tab'));
  await settle(() => card.querySelector('.mosp-related-card-count').textContent === '2');
  assert.equal(
    api.incidentsCard({ me: null, kind: 'document', id: 'd1', framework: 'A', trigger: tab }),
    null,
  );
});
