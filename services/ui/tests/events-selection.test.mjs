// Selecting events on the Events page to create a story or an incident, or add
// to one.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { page, settle } from './support/page-fixture.mjs';
import { designSystemTableSorting } from './support/design-system-table-sorting.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const EVENTS = [
  { id: 'e1', source: 'ci', summary: 'Deploy <v2>', timestamp: '2026-01-01', controls: [] },
  { id: 'e2', source: 'ci', summary: 'Rollback', timestamp: '2026-01-02', controls: [] },
];

async function events(
  t,
  {
    me,
    post,
    globals,
    stories = [],
    incidents = [],
    audits = [],
    items = EVENTS,
    sorting = false,
  } = {},
) {
  let win;
  const calls = { get: [], post: [] };
  const ui = await page(t, 'events', {
    me: { can_view_events: true, ...me },
    globals,
    // The design system's own header sorting, for tests of the table header.
    ...(sorting && {
      vendor: designSystemTableSorting(() => win),
      setup(window) {
        win = window;
      },
    }),
    get: async (u) => {
      calls.get.push(u.pathname + u.search);
      if (u.pathname === '/api/v1/sources/meta') return { items: [] };
      if (u.pathname === '/api/v1/controls') return { items: [] };
      if (u.pathname === '/api/v1/events/facets') return { sources: [], controls: [] };
      if (u.pathname === '/api/v1/events') return { total: items.length, items };
      if (u.pathname === '/api/v1/stories') {
        if (stories === null) throw new Error('Stories offline');
        return { items: stories };
      }
      if (u.pathname === '/api/v1/stories/s1') return { id: 's1', version: 7 };
      if (u.pathname === '/api/v1/incidents') {
        if (incidents === null) throw new Error('Incidents offline');
        return { items: incidents };
      }
      if (u.pathname === '/api/v1/incidents/i1') return { id: 'i1', title: 'Outage', version: 3 };
      if (u.pathname === '/api/v1/audits') return { items: audits };
      throw new Error('Unexpected GET ' + u);
    },
    post:
      post ||
      (async (u, body) => {
        calls.post.push([u.pathname + u.search, body]);
        return { id: 'new', title: 'Created' };
      }),
  });
  await settle(
    () => ui.document.querySelectorAll('#rows tr[data-event-id]').length === items.length,
  );
  const boxes = () => [...ui.document.querySelectorAll('#rows [data-select-event]')];
  const check = (id, on = true) => {
    const box = boxes().find((b) => b.value === id);
    box.checked = on;
    box.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
  };
  return { ui, calls, boxes, check };
}

test('readers without story rights see no selection column', async (t) => {
  const { ui, boxes } = await events(t);
  assert.equal(boxes().length, 0);
  assert.equal(ui.el('selectHeader').hidden, true);
  assert.equal(ui.el('selectionBar').hidden, true);
  // Colspans fit the table without the extra column.
  assert.equal(ui.document.querySelector('#rows tr td').getAttribute('colspan'), null);
  // With nothing to offer, a right-click keeps the browser's own menu.
  const context = new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true });
  ui.document.querySelector('#rows tr[data-event-id]').dispatchEvent(context);
  assert.equal(context.defaultPrevented, false);
  assert.equal(ui.el('rowMenu').hidden, true);
});

const FRAMEWORK_A = {
  location: {
    origin: 'https://keen.example',
    href: 'https://keen.example/events.html?framework=A',
    pathname: '/events.html',
    search: '?framework=A',
  },
};
const rightClick = (ui, id) =>
  ui.document
    .querySelector(`#rows tr[data-event-id="${id}"]`)
    .dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
const offered = (ui) =>
  [...ui.el('rowMenu').querySelectorAll('.dropdown-item:not([hidden])')].map((item) =>
    item.textContent.trim(),
  );

test('a story author is offered no mapping or sampling action', async (t) => {
  const { ui } = await events(t, { me: { can_manage_stories: true } });
  rightClick(ui, 'e1');
  assert.deepEqual(offered(ui), [
    'Create story from 1 selected',
    'Add selected to a story',
    'Clear selection',
  ]);
  // The rule sets Clear selection apart at the foot of the menu.
  const divider = ui.el('rowMenu').querySelector('.dropdown-divider');
  assert.equal(divider.hidden, false);
  assert.equal(divider.nextElementSibling.dataset.menuAction, 'clear');
});

test('an administrator creates a mapping rule from the event under the pointer', async (t) => {
  const { ui, boxes } = await events(t, { me: { is_admin: true }, globals: FRAMEWORK_A });
  rightClick(ui, 'e2');
  const menu = ui.el('rowMenu');
  // The event's own actions follow the selection's, and Clear selection,
  // below a rule, ends the menu.
  assert.deepEqual(offered(ui), [
    'Create story from 1 selected',
    'Add selected to a story',
    'Start an incident from 1 selected',
    'Add selected to an incident',
    'Create mapping from this event',
    'Sample this event into audit',
    'Clear selection',
  ]);
  const divider = menu.querySelector('.dropdown-divider');
  assert.equal(divider.hidden, false);
  assert.equal(divider.previousElementSibling.dataset.menuAction, 'sample');
  assert.equal(divider.nextElementSibling.dataset.menuAction, 'clear');
  assert.equal(menu.lastElementChild, divider.nextElementSibling);
  const link = menu.querySelector('[data-mapping-action]');
  assert.equal(link.getAttribute('href'), '/admin.html?framework=A&from_event=e2#evidence-config');
  // The link is the event's own, whatever else is selected.
  rightClick(ui, 'e1');
  assert.equal(link.getAttribute('href'), '/admin.html?framework=A&from_event=e1#evidence-config');
  assert.deepEqual(
    boxes().map((b) => b.checked),
    [true, true],
  );
  // Following it closes the menu; the browser does the rest.
  menu.addEventListener('click', (ev) => ev.preventDefault());
  link.click();
  assert.equal(menu.hidden, true);
});

test('an auditor samples the event under the pointer into an audit', async (t) => {
  const long = 'Deploy <v2> '.repeat(20).trim();
  const { ui, calls, boxes } = await events(t, {
    me: { can_manage_audits: true, user_id: 'u1' },
    globals: FRAMEWORK_A,
    audits: [{ id: 'a1', title: 'Q1 review', status: 'open', created_by_user_id: 'u1' }],
    items: [EVENTS[1], { ...EVENTS[0], summary: long }],
  });
  // Nothing is selected by an account that has no use for a selection.
  assert.equal(boxes().length, 0);
  rightClick(ui, 'e1');
  assert.deepEqual(offered(ui), ['Sample this event into audit']);
  assert.equal(ui.el('selectionBar').hidden, true);
  ui.el('rowMenu').querySelector('[data-menu-action="sample"]').click();
  assert.equal(ui.el('rowMenu').hidden, true);
  await settle(() => ui.el('entityAuditSampleSelect').value === 'a1');
  assert.ok(calls.get.includes('/api/v1/audits?framework=A&limit=500'));
  ui.el('entityAuditSampleNotes').value = 'Checked';
  ui.el('entityAuditSampleSubmit').click();
  await settle(() => ui.el('status').textContent === 'Evidence sampled into audit');
  // The evidence is titled with the whole summary and points at the event's page.
  assert.deepEqual(plain(calls.post), [
    [
      '/api/v1/audits/a1/evidence',
      {
        event_id: 'e1',
        evidence_url: '/event.html?id=e1&framework=A',
        title: long,
        notes: 'Checked',
      },
    ],
  ]);
});

test('a story author selects events and creates a story from them', async (t) => {
  const assigned = [];
  const { ui, calls, boxes, check } = await events(t, {
    me: { can_manage_stories: true },
    globals: {
      location: {
        origin: 'https://keen.example',
        href: 'https://keen.example/events.html?framework=A',
        search: '?framework=A',
        assign: (u) => assigned.push(u),
      },
    },
  });
  assert.equal(ui.el('selectHeader').hidden, false);
  assert.deepEqual(
    boxes().map((b) => b.getAttribute('aria-label')),
    ['Select Deploy <v2>', 'Select Rollback'],
  );
  check('e1');
  assert.equal(ui.el('selectionBar').hidden, false);
  assert.equal(
    ui.el('selectionBar').querySelector('[data-selection-count]').textContent,
    '1 selected',
  );
  const title = ui.el('selectionBar').querySelector('[data-story-title]');
  assert.equal(title.placeholder, 'Story about “Deploy <v2>”');
  // Selecting every row on the page, then dropping one.
  ui.el('selectAll').checked = true;
  ui.el('selectAll').dispatchEvent(new ui.window.Event('change'));
  assert.equal(
    ui.el('selectionBar').querySelector('[data-selection-count]').textContent,
    '2 selected',
  );
  check('e2', false);
  assert.equal(ui.el('selectAll').indeterminate, true);
  // A selection survives the list being drawn again.
  ui.el('filters').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => calls.get.filter((u) => u.startsWith('/api/v1/events?')).length === 2);
  await settle(() => boxes().length === 2);
  assert.deepEqual(
    boxes().map((b) => b.checked),
    [true, false],
  );
  // A click on the checkbox cell does not open the side panel.
  boxes()[1].click();
  assert.equal(ui.el('eventPanel').classList.contains('show'), false);
  assert.equal(
    ui.el('selectionBar').querySelector('[data-selection-count]').textContent,
    '2 selected',
  );

  title.value = 'Release incident';
  ui.el('selectionBar').querySelector('[data-create-story]').click();
  await settle(() => assigned.length === 1);
  assert.deepEqual(plain(calls.post), [
    [
      '/api/v1/stories?framework=A',
      {
        title: 'Release incident',
        items: [
          { kind: 'event', entity_id: 'e1' },
          { kind: 'event', entity_id: 'e2' },
        ],
      },
    ],
  ]);
  assert.deepEqual(assigned, ['/story.html?id=new&framework=A']);
  assert.equal(ui.el('selectionBar').hidden, true);
});

test('the right-click menu selects the row and offers the story actions', async (t) => {
  const { ui, calls, check } = await events(t, {
    me: { can_manage_stories: true },
    stories: [
      { id: 's1', title: 'Mine <open>', can_edit: true },
      { id: 's2', title: "Someone else's", can_edit: false },
    ],
  });
  const row = ui.document.querySelector('#rows tr[data-event-id="e2"]');
  const menuEvent = new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true });
  row.dispatchEvent(menuEvent);
  assert.equal(menuEvent.defaultPrevented, true);
  assert.equal(ui.el('rowMenu').hidden, false);
  assert.equal(ui.el('rowMenu').querySelector('[data-selection-count]').textContent, '1');
  assert.equal(ui.el('selectionBar').hidden, false);
  // "Add to a story" lists the stories the account can edit.
  ui.el('rowMenu').querySelector('[data-menu-action="add"]').click();
  assert.equal(ui.el('rowMenu').hidden, true);
  const target = ui.el('selectionBar').querySelector('[data-story-target]');
  await settle(() => target.options.length === 2);
  assert.deepEqual(
    [...target.options].map((o) => [o.value, o.textContent]),
    [
      ['', 'Choose a story'],
      ['s1', 'Mine <open>'],
    ],
  );
  check('e1');
  target.value = 's1';
  ui.el('selectionBar').querySelector('[data-add-to-story]').click();
  await settle(() => calls.post.length === 1);
  assert.deepEqual(plain(calls.post[0]), [
    '/api/v1/stories/s1/items?framework=A',
    {
      items: [
        { kind: 'event', entity_id: 'e2' },
        { kind: 'event', entity_id: 'e1' },
      ],
      expected_version: 7,
    },
  ]);
  await settle(() => ui.el('status').textContent.startsWith('Added to the story'));
  assert.equal(
    ui.el('status').querySelector('a').getAttribute('href'),
    '/story.html?id=new&framework=A',
  );
  assert.equal(ui.el('selectionBar').hidden, true);
  // Escape closes the menu; clearing empties the selection.
  row.dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  ui.document.dispatchEvent(new ui.window.KeyboardEvent('keydown', { key: 'Escape' }));
  assert.equal(ui.el('rowMenu').hidden, true);
  ui.el('selectionBar').querySelector('[data-clear-selection]').click();
  assert.equal(ui.el('selectionBar').hidden, true);
  assert.equal(ui.document.querySelector('#rows [data-select-event]:checked'), null);
});

test('the selection stops at the number of events a story holds', async (t) => {
  const many = Array.from({ length: 201 }, (_, i) => ({
    id: `e${i}`,
    source: 'ci',
    summary: `Event ${i}`,
    timestamp: '2026-01-01',
    controls: [],
  }));
  const ui = await page(t, 'events', {
    me: { can_view_events: true, can_manage_stories: true },
    get: async (u) => {
      if (u.pathname === '/api/v1/sources/meta') return { items: [] };
      if (u.pathname === '/api/v1/controls') return { items: [] };
      if (u.pathname === '/api/v1/events/facets') return { sources: [], controls: [] };
      if (u.pathname === '/api/v1/events') return { total: 201, items: many };
      throw new Error('Unexpected GET ' + u);
    },
  });
  await settle(() => ui.document.querySelectorAll('#rows [data-select-event]').length === 201);
  ui.el('selectAll').checked = true;
  ui.el('selectAll').dispatchEvent(new ui.window.Event('change'));
  assert.equal(
    ui.el('selectionBar').querySelector('[data-selection-count]').textContent,
    '200 selected',
  );
  assert.equal(
    ui.el('status').textContent,
    'Up to 200 events can be selected at once; the selection is full.',
  );
  assert.equal(ui.document.querySelectorAll('#rows [data-select-event]:checked').length, 200);
});

test('story failures are reported and the selection is kept for another try', async (t) => {
  const { ui, check } = await events(t, {
    me: { can_manage_stories: true },
    stories: null,
    post: async () => {
      throw new Error('Stories offline');
    },
  });
  const row = ui.document.querySelector('#rows tr[data-event-id="e1"]');
  row.dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  // "Create a story" moves the viewer to the title field.
  ui.el('rowMenu').querySelector('[data-menu-action="create"]').click();
  assert.equal(ui.el('rowMenu').hidden, true);
  const title = ui.el('selectionBar').querySelector('[data-story-title]');
  assert.equal(ui.document.activeElement, title);

  ui.el('selectionBar').querySelector('[data-create-story]').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed to create the story'));
  assert.equal(ui.el('status').textContent, 'Failed to create the story: Stories offline');
  assert.equal(ui.el('status').dataset.alert, 'danger');
  assert.equal(ui.el('selectionBar').hidden, false);
  assert.equal(ui.document.querySelectorAll('#rows [data-select-event]:checked').length, 1);

  const target = ui.el('selectionBar').querySelector('[data-story-target]');
  target.dispatchEvent(new ui.window.Event('focus'));
  await settle(() => ui.el('status').textContent.startsWith('Failed to list stories'));
  assert.equal(target.options.length, 1);

  check('e2');
  target.add(new ui.window.Option('Mine', 's1'));
  target.value = 's1';
  ui.el('selectionBar').querySelector('[data-add-to-story]').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed to add to the story'));
  assert.equal(ui.el('status').textContent, 'Failed to add to the story: Stories offline');
  assert.equal(
    ui.el('selectionBar').querySelector('[data-selection-count]').textContent,
    '2 selected',
  );
});

const shown = (root, selector) =>
  [...root.querySelectorAll(selector)].map((el) => (el.hidden ? 'hidden' : 'shown'));

test('a story author sees the story actions and no incident actions', async (t) => {
  const { ui, check } = await events(t, { me: { can_manage_stories: true } });
  check('e1');
  assert.deepEqual(shown(ui.el('selectionBar'), '[data-story-actions]'), ['shown']);
  assert.deepEqual(shown(ui.el('selectionBar'), '[data-incident-actions]'), ['hidden']);
  assert.deepEqual(shown(ui.el('rowMenu'), '[data-incident-actions]'), ['hidden', 'hidden']);
});

test('an incident manager starts an incident with the selected events', async (t) => {
  const assigned = [];
  const { ui, calls, boxes, check } = await events(t, {
    // Incidents need the reading right that comes with managing them.
    me: { can_view_incidents: true, can_manage_incidents: true },
    globals: {
      location: {
        origin: 'https://keen.example',
        href: 'https://keen.example/events.html?framework=A',
        search: '?framework=A',
        assign: (u) => assigned.push(u),
      },
    },
  });
  assert.equal(ui.el('selectHeader').hidden, false);
  assert.equal(boxes().length, 2);
  const bar = ui.el('selectionBar');
  assert.deepEqual(shown(bar, '[data-story-actions]'), ['hidden']);
  assert.deepEqual(shown(bar, '[data-incident-actions]'), ['shown']);
  assert.deepEqual(shown(ui.el('rowMenu'), '[data-story-actions]'), ['hidden', 'hidden']);
  assert.deepEqual(shown(ui.el('rowMenu'), '[data-incident-actions]'), ['shown', 'shown']);
  check('e1');
  check('e2');
  const title = bar.querySelector('[data-incident-title]');
  // An event's summary, which its source wrote, never names the incident.
  assert.equal(title.placeholder, 'Incident title');
  // The right-click menu offers the incident actions and moves to the title.
  const row = ui.document.querySelector('#rows tr[data-event-id="e1"]');
  row.dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  assert.deepEqual(
    [...ui.el('rowMenu').querySelectorAll('[data-selection-count]')].map((el) => el.textContent),
    ['2', '2'],
  );
  assert.equal(ui.document.activeElement.dataset.menuAction, 'start-incident');
  ui.el('rowMenu').querySelector('[data-menu-action="start-incident"]').click();
  assert.equal(ui.el('rowMenu').hidden, true);
  assert.equal(ui.document.activeElement, title);

  // Without a title, nothing is sent and the title field is asked for.
  const start = bar.querySelector('[data-start-incident]');
  start.click();
  await settle(() => ui.el('status').textContent.startsWith('Give the incident'));
  assert.deepEqual(calls.post, []);
  assert.equal(ui.document.activeElement, title);
  title.value = '  Release outage ';
  start.click();
  // The button is held while the request runs, so a second click sends nothing.
  assert.equal(start.disabled, true);
  start.click();
  await settle(() => assigned.length === 1);
  assert.deepEqual(plain(calls.post), [
    ['/api/v1/incidents?framework=A', { title: 'Release outage', event_ids: ['e1', 'e2'] }],
  ]);
  assert.equal(start.disabled, false);
  assert.deepEqual(assigned, ['/incident.html?id=new&framework=A']);
  assert.equal(bar.hidden, true);
});

test('selected events join an open incident at its current version', async (t) => {
  const { ui, calls, check } = await events(t, {
    me: { is_admin: true },
    incidents: [
      {
        id: 'i1',
        title: 'Outage <b>now</b>',
        status: 'in_progress',
        status_label: 'In progress',
        version: 1,
      },
      { id: 'i2', title: 'Old', status: 'resolved', version: 5 },
      // A status without its label is shown by its code.
      { id: 'i3', title: 'Bare', status: 'waiting', version: 2 },
    ],
    post: async (u, body) => {
      calls.post.push([u.pathname + u.search, body]);
      return { id: 'i1', title: 'Outage <b>now</b>' };
    },
  });
  // Administrators hold both kinds of action.
  assert.deepEqual(shown(ui.el('selectionBar'), '[data-story-actions]'), ['shown']);
  assert.deepEqual(shown(ui.el('selectionBar'), '[data-incident-actions]'), ['shown']);
  const row = ui.document.querySelector('#rows tr[data-event-id="e2"]');
  row.dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  ui.el('rowMenu').querySelector('[data-menu-action="add-incident"]').click();
  const target = ui.el('selectionBar').querySelector('[data-incident-target]');
  await settle(() => target.options.length === 3);
  // Resolved incidents are left out, titles are text, and each says its
  // status, since titles can repeat.
  assert.deepEqual(
    [...target.options].map((o) => [o.value, o.textContent]),
    [
      ['', 'Choose an incident'],
      ['i1', 'Outage <b>now</b> (In progress)'],
      ['i3', 'Bare (waiting)'],
    ],
  );
  assert.equal(target.querySelector('b'), null);
  assert.equal(ui.document.activeElement, target);
  // Focusing the chooser again reads the list once.
  target.dispatchEvent(new ui.window.Event('focus'));
  // Adding without a choice sends nothing.
  const add = ui.el('selectionBar').querySelector('[data-add-to-incident]');
  add.click();
  await settle(() => !add.disabled);
  check('e1');
  target.value = 'i1';
  add.click();
  // What is sent is the selection when the button was pressed.
  check('e2', false);
  await settle(() => calls.post.length === 1);
  assert.equal(calls.get.filter((u) => u.startsWith('/api/v1/incidents?')).length, 1);
  assert.deepEqual(plain(calls.post[0]), [
    '/api/v1/incidents/i1/records?framework=A',
    {
      records: [
        { kind: 'event', entity_id: 'e2' },
        { kind: 'event', entity_id: 'e1' },
      ],
      // The version read just before the change, not the list's.
      expected_version: 3,
    },
  ]);
  await settle(() => ui.el('status').textContent.startsWith('Added to the incident'));
  assert.equal(ui.el('status').querySelector('b'), null);
  assert.equal(
    ui.el('status').querySelector('a').getAttribute('href'),
    '/incident.html?id=i1&framework=A',
  );
  assert.equal(ui.el('selectionBar').hidden, true);
  assert.equal(ui.document.querySelector('#rows [data-select-event]:checked'), null);
});

test('incident failures are reported and the selection is kept for another try', async (t) => {
  const { ui, check } = await events(t, {
    me: { can_view_incidents: true, can_manage_incidents: true },
    incidents: null,
    post: async () => {
      throw new Error('Incidents offline');
    },
  });
  check('e1');
  const bar = ui.el('selectionBar');
  bar.querySelector('[data-incident-title]').value = 'Release outage';
  bar.querySelector('[data-start-incident]').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed to start'));
  assert.equal(ui.el('status').textContent, 'Failed to start the incident: Incidents offline');
  assert.equal(bar.hidden, false);

  const target = bar.querySelector('[data-incident-target]');
  target.dispatchEvent(new ui.window.Event('focus'));
  await settle(() => ui.el('status').textContent.startsWith('Failed to list incidents'));
  assert.equal(target.options.length, 1);

  target.add(new ui.window.Option('Outage', 'i1'));
  target.value = 'i1';
  bar.querySelector('[data-add-to-incident]').click();
  await settle(() => ui.el('status').textContent.startsWith('Failed to add to the incident'));
  assert.equal(ui.el('status').textContent, 'Failed to add to the incident: Incidents offline');
  assert.equal(bar.querySelector('[data-selection-count]').textContent, '1 selected');
});

test('an incident chooser with nothing open says so', async (t) => {
  const { ui, check } = await events(t, {
    me: { can_view_incidents: true, can_manage_incidents: true },
    incidents: [{ id: 'i2', title: 'Old', status: 'resolved', version: 5 }],
  });
  check('e1');
  const target = ui.el('selectionBar').querySelector('[data-incident-target]');
  target.dispatchEvent(new ui.window.Event('focus'));
  await settle(() => target.options[0].textContent === 'No open incidents');
  assert.equal(target.options.length, 1);
});

test('incident actions follow the incidents feature and the right to manage them', async (t) => {
  for (const me of [
    { can_view_incidents: true },
    {
      can_view_incidents: true,
      can_manage_incidents: true,
      features: { enabled: { incidents: false } },
    },
  ]) {
    const { ui, boxes } = await events(t, { me });
    assert.equal(boxes().length, 0, JSON.stringify(me));
    assert.equal(ui.el('selectHeader').hidden, true);
  }
});

test('a hidden selection bar stays hidden despite its Bootstrap display class', async () => {
  const html = await readFile(new URL('../public/events.html', import.meta.url), 'utf8');
  assert.match(html, /id="selectionBar" class="[^"]*d-flex[^"]*"[^>]*hidden/);
  const css = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');
  assert.match(css, /\[hidden\] \{\s*display: none !important;/);
});

const rowOrder = (ui) =>
  [...ui.document.querySelectorAll('#rows tr[data-event-id]')].map((tr) => tr.dataset.eventId);
const header = (ui, name) =>
  [...ui.document.querySelectorAll('thead th')].find((th) => th.textContent.trim() === name);

test('the select-all box in the sortable header selects every row', async (t) => {
  const { ui, boxes } = await events(t, { me: { can_manage_stories: true }, sorting: true });
  const count = ui.el('selectionBar').querySelector('[data-selection-count]');
  // The selection column has nothing to sort by, so its header is no sort button.
  assert.equal(ui.el('selectHeader').getAttribute('role'), null);
  ui.el('selectAll').click();
  assert.deepEqual(
    boxes().map((b) => b.checked),
    [true, true],
  );
  assert.equal(count.textContent, '2 selected');
  ui.el('selectAll').click();
  assert.deepEqual(
    boxes().map((b) => b.checked),
    [false, false],
  );
  assert.equal(ui.el('selectionBar').hidden, true);
  assert.deepEqual(rowOrder(ui), ['e1', 'e2']);
});

test('a sorted column orders rows by its own cells, with or without the selection column', async (t) => {
  // Sources run opposite to time, so sorting by the wrong column shows.
  const items = [
    { id: 'e1', source: 'zeta', summary: 'First', timestamp: '2026-01-01', controls: [] },
    { id: 'e2', source: 'alpha', summary: 'Second', timestamp: '2026-01-02', controls: [] },
    { id: 'e3', source: 'mid', summary: 'Third', timestamp: '2026-01-03', controls: [] },
  ];
  for (const me of [{}, { can_manage_stories: true }]) {
    const { ui } = await events(t, { me, items, sorting: true });
    header(ui, 'Time').click();
    assert.deepEqual(rowOrder(ui), ['e1', 'e2', 'e3']);
    header(ui, 'Time').click();
    assert.deepEqual(rowOrder(ui), ['e3', 'e2', 'e1']);
    header(ui, 'Source').click();
    assert.deepEqual(rowOrder(ui), ['e2', 'e3', 'e1']);
  }
});
