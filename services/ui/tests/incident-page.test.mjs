// One incident: notes, people and links as text, linked records with their
// placeholders, removing and linking records, controls and clauses, the edit
// form and deleting, and what failures leave.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (value) => JSON.parse(JSON.stringify(value));
const HOSTILE = '<img src=x onerror=alert(1)>';

function incident(overrides = {}) {
  return {
    id: 'i1',
    title: `Mailbox ${HOSTILE}`,
    status: 'in_progress',
    status_label: 'In progress',
    phase: 2,
    version: 4,
    notes: '<p>Contained</p><script>alert(1)</script>',
    notes_version: 2,
    created_by: 'alice',
    updated_at: '2026-06-01',
    coordinator: { id: 'u1', username: 'alice' },
    smes: [{ id: 'u2', username: `bob ${HOSTILE}` }],
    others: [],
    events: [
      { id: 'e1', title: 'Sign-in', url: '/event.html?id=e1', withheld: false },
      { id: null, title: 'Event you cannot view', withheld: true },
    ],
    stories: [{ id: 's1', title: 'Phishing', url: '/story.html?id=s1', withheld: false }],
    relationships: [
      { target_type: 'risk', target_id: 'r1', title: 'Takeover', url: '/risk.html?id=r1' },
      { target_type: 'asset', target_id: 'a1', title: 'Mail', url: '/isms-asset.html?id=a1' },
    ],
    links: [
      { id: 'l1', title: 'Status', url: 'https://status.example/1' },
      { id: 'l2', title: '', url: 'javascript:alert(1)' },
    ],
    controls: [{ id: 'c1', ref: 'A.5.24', title: 'Planning' }],
    clauses: [],
    attachments: [],
    can_edit: true,
    can_delete: true,
    ...overrides,
  };
}

const META = {
  min_phase: 0,
  max_phase: 99,
  statuses: [
    { code: 'new', label: 'New' },
    { code: 'in_progress', label: 'In progress' },
    { code: 'resolved', label: 'Resolved' },
  ],
  users: [
    { id: 'u1', username: 'alice' },
    { id: 'u2', username: 'bob' },
    { id: 'u3', username: 'carol' },
  ],
};

async function incidentPage(t, options = {}) {
  const state = {
    patched: [],
    posted: [],
    removed: [],
    restored: [],
    revisionLists: 0,
    revisions: options.revisions ?? [],
    current: options.incident ?? incident(),
  };
  const fail = options.fail || {};
  const ui = await page(t, 'incident', {
    query: options.query ?? '&id=i1',
    me: options.me ?? { can_manage_incidents: true },
    confirm: options.confirm,
    globals: options.globals,
    get: async (u) => {
      const p = u.pathname;
      if (p === '/api/v1/incidents/i1') {
        if (fail.load) throw new Error('Incident <b>gone</b>');
        return structuredClone(state.current);
      }
      if (p === '/api/v1/incidents/i1/changelog') return { items: [] };
      if (p === '/api/v1/incidents/i1/revisions') {
        state.revisionLists += 1;
        return structuredClone(state.revisions);
      }
      if (p.startsWith('/api/v1/incidents/i1/revisions/')) {
        const version = Number(p.split('/').pop());
        return {
          version,
          sha256: `sha-${version}`,
          content_html: options.texts?.[version] ?? `<p>Notes ${version}</p>`,
          created_at: '2026-06-01T00:00:00',
        };
      }
      if (p === '/api/v1/incidents/') throw new Error('Incident not found');
      if (p === '/api/v1/incidents/meta') {
        if (fail.meta) throw new Error('Meta refused');
        return META;
      }
      if (p.startsWith('/api/v1/incidents/choices/')) {
        if (fail.choices) throw new Error('Search refused');
        return options.choices ?? { items: [] };
      }
      if (p === '/api/v1/controls') {
        if (fail.catalogue) throw new Error('Catalogue offline');
        return {
          items: [
            { id: 'c1', ref: 'A.5.24', title: 'Planning' },
            { id: 'c2', ref: 'A.5.26' },
          ],
        };
      }
      if (p === '/api/v1/clauses') return { items: [{ id: 'k1', ref: '10.2' }] };
      throw new Error('Unexpected GET ' + u);
    },
    patch: async (u, body) => {
      state.patched.push({ path: u.pathname + u.search, body: plain(body) });
      if (fail.save) throw new Error('Save refused');
      // Notes that change take a new version of their own.
      const notes = 'notes' in body && body.notes !== state.current.notes;
      state.current = {
        ...state.current,
        ...(notes ? { notes: body.notes, notes_version: state.current.notes_version + 1 } : {}),
        version: state.current.version + 1,
      };
      return structuredClone(state.current);
    },
    post: async (u, body) => {
      if (u.pathname.endsWith('/restore')) {
        state.restored.push({ path: u.pathname + u.search, body: plain(body) });
        if (fail.restore) throw new Error('This incident changed. Reload before saving.');
        const from = Number(u.pathname.split('/').at(-2));
        const next = body.expected_content_version + 1;
        state.revisions = [
          { version: next, created_at: '2026-06-03T00:00:00', restored_from_version: from },
          ...state.revisions,
        ];
        state.current = {
          ...state.current,
          notes: `<p>Notes ${from}</p>`,
          notes_version: next,
          version: state.current.version + 1,
        };
        return structuredClone(state.current);
      }
      // A form carries files: record their names.
      const sent =
        body instanceof FormData ? { files: body.getAll('attachments').map((f) => f.name) } : body;
      state.posted.push({ path: u.pathname + u.search, body: plain(sent) });
      if (fail.add) throw new Error('Link refused');
      return structuredClone(state.current);
    },
    remove: async (u) => {
      state.removed.push(u.pathname + u.search);
      if (fail.remove) throw new Error('Delete refused');
      // Removing a file answers with the incident; deleting it, with ok.
      return u.pathname.includes('/attachments/') ? structuredClone(state.current) : { ok: true };
    },
  });
  await settle(() => ui.el('incidentTitle').textContent !== 'Loading');
  await settle(() => ui.idle());
  return { ui, state };
}

const submit = (ui, id) =>
  ui.el(id).dispatchEvent(new ui.window.Event('submit', { bubbles: true, cancelable: true }));

test('the incident shows its notes, people and links as text', async (t) => {
  const { ui } = await incidentPage(t);
  assert.equal(ui.el('incidentTitle').textContent, `Mailbox ${HOSTILE}`);
  assert.equal(ui.document.title, `Keen - Mailbox ${HOSTILE}`);
  assert.equal(ui.document.querySelector('main img'), null);
  assert.equal(ui.el('incidentStatus').textContent, 'In progress');
  // The phase the incident is in is a badge beside its status.
  assert.equal(ui.el('incidentPhase').textContent, 'Phase 2');
  assert.equal(ui.el('incidentPhase').firstChild.className, 'badge text-bg-info');
  assert.equal(ui.el('incidentMeta').textContent, 'opened by alice · updated 2026-06-01');
  assert.equal(ui.el('notesView').querySelector('script'), null);
  assert.match(ui.el('notesView').innerHTML, /<p>Contained<\/p>/);
  assert.equal(ui.el('coordinatorView').textContent, 'alice');
  assert.equal(ui.el('smesView').textContent, `bob ${HOSTILE}`);
  assert.equal(ui.el('othersView').textContent, '-');
  assert.deepEqual(
    [...ui.el('linksView').querySelectorAll('a')].map((a) => [
      a.textContent,
      a.getAttribute('href'),
    ]),
    [
      ['Status', 'https://status.example/1'],
      // A link without a title shows its address, and an unsafe one goes nowhere.
      ['javascript:alert(1)', '#'],
    ],
  );
  assert.equal(ui.el('edit').hidden, false);
  assert.equal(ui.el('deleteIncident').hidden, false);
  assert.ok(ui.calls.some((c) => c.url === '/api/v1/incidents/i1/changelog?limit=100'));
});

test('readers see the incident without its editing controls', async (t) => {
  const { ui } = await incidentPage(t, {
    me: { can_view_incidents: true },
    incident: incident({
      can_edit: false,
      can_delete: false,
      created_by: null,
      coordinator: null,
      notes: '',
      links: [],
      controls: [],
      clauses: [{ id: 'k1', ref: '10.2' }],
    }),
  });
  // A clause without a title is named by its reference.
  assert.equal(ui.el('linkedClauses').querySelector('a').title, '10.2');
  assert.equal(ui.el('edit').hidden, true);
  assert.equal(ui.el('deleteIncident').hidden, true);
  assert.equal(ui.el('addRecords').hidden, true);
  assert.equal(ui.el('frameworkForm').hidden, true);
  assert.equal(ui.el('recordLists').querySelector('[data-remove-kind]'), null);
  assert.equal(
    ui.el('incidentMeta').textContent,
    'opened by a removed account · updated 2026-06-01',
  );
  assert.equal(ui.el('notesView').textContent, 'No notes yet.');
  assert.equal(ui.el('coordinatorView').textContent, '-');
  assert.equal(ui.el('linksView').textContent, 'No links recorded.');
  assert.equal(ui.el('linkedControls').textContent, 'None assigned.');
  assert.equal(ui.el('frameworkCount').textContent, '1');
  // The tab's catalogue is read for editors only.
  ui.el('incidentFrameworkTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(!ui.calls.some((c) => c.url.startsWith('/api/v1/controls')));
});

test('linked records are listed by kind, with placeholders for those withheld', async (t) => {
  const { ui } = await incidentPage(t);
  const sections = [...ui.el('recordLists').querySelectorAll('[data-records]')];
  assert.deepEqual(
    sections.map((s) => s.querySelector('h2').textContent),
    ['Events (2)', 'Stories (1)', 'Documents (0)', 'Assets (1)', 'Risks (1)'],
  );
  assert.deepEqual(
    [...ui.el('recordLists').querySelectorAll('a')].map((a) => a.getAttribute('href')),
    [
      '/event.html?id=e1&framework=A',
      '/story.html?id=s1&framework=A',
      '/isms-asset.html?id=a1&framework=A',
      '/risk.html?id=r1&framework=A',
    ],
  );
  const withheld = ui.el('recordLists').querySelector('.fst-italic');
  assert.equal(withheld.textContent, 'Event you cannot view');
  assert.equal(withheld.querySelector('button'), null);
  assert.equal(sections[2].textContent, 'Documents (0)None linked.');
  assert.equal(ui.el('recordCount').textContent, '5');
  assert.equal(ui.el('addRecords').hidden, false);
  const none = await incidentPage(t, {
    incident: incident({ events: [], stories: [], relationships: [], controls: [] }),
  });
  assert.equal(none.ui.el('recordCount').textContent, '');
  assert.equal(none.ui.el('frameworkCount').textContent, '');
});

test('removing a record saves the rest of its kind, keeping the withheld', async (t) => {
  const { ui, state } = await incidentPage(t);
  const remove = (kind, id) =>
    ui
      .el('recordLists')
      .querySelector(`[data-remove-kind="${kind}"][data-remove-id="${id}"]`)
      .click();
  const saved = async (count) => {
    await settle(
      () =>
        state.patched.length === count &&
        ui.el('status').textContent === 'Removed from the incident.',
    );
    ui.el('status').textContent = '';
  };
  // A click beside the buttons does nothing.
  ui.el('recordLists').querySelector('h2').click();
  remove('event', 'e1');
  await saved(1);
  remove('story', 's1');
  await saved(2);
  remove('risk', 'r1');
  await saved(3);
  assert.deepEqual(
    state.patched.map((p) => [p.path, p.body]),
    [
      ['/api/v1/incidents/i1?framework=A', { event_ids: [], expected_version: 4 }],
      ['/api/v1/incidents/i1?framework=A', { story_ids: [], expected_version: 5 }],
      [
        '/api/v1/incidents/i1?framework=A',
        {
          relationships: [{ target_type: 'asset', target_id: 'a1' }],
          expected_version: 6,
        },
      ],
    ],
  );
  const failed = await incidentPage(t, { fail: { save: true } });
  failed.ui.el('recordLists').querySelector('[data-remove-kind="event"]').click();
  await settle(() => failed.ui.el('status').textContent === 'Save refused');
  assert.equal(failed.ui.el('status').dataset.alert, 'danger');
});

test('editors search for records to link and link them', async (t) => {
  const { ui, state } = await incidentPage(t, {
    choices: {
      items: [
        { target_type: 'document', target_id: 'd1', title: `Plan ${HOSTILE}` },
        { id: 's2', title: 'Story two' },
      ],
    },
  });
  ui.el('addKind').value = 'document';
  ui.el('addSearch').value = ' plan ';
  submit(ui, 'searchForm');
  await settle(() => !ui.el('candidates').hidden);
  assert.ok(ui.calls.some((c) => c.url === '/api/v1/incidents/choices/document?q=plan'));
  assert.equal(ui.el('candidates').querySelector('img'), null);
  const buttons = [...ui.el('candidates').querySelectorAll('[data-add-kind]')];
  assert.deepEqual(
    buttons.map((b) => [b.dataset.addKind, b.dataset.addId]),
    [
      ['document', 'd1'],
      ['document', 's2'],
    ],
  );
  ui.el('candidates').querySelector('span').click();
  buttons[0].click();
  await settle(() => ui.el('status').textContent === 'Linked to the incident.');
  assert.deepEqual(state.posted, [
    {
      path: '/api/v1/incidents/i1/records?framework=A',
      body: { records: [{ kind: 'document', entity_id: 'd1' }], expected_version: 4 },
    },
  ]);
  assert.equal(ui.el('candidates').querySelectorAll('li').length, 1);
});

test('a search with no match, a failed search and a failed link are said', async (t) => {
  const empty = await incidentPage(t);
  submit(empty.ui, 'searchForm');
  await settle(() => !empty.ui.el('candidates').hidden);
  assert.equal(empty.ui.el('candidates').textContent, 'Nothing you can read matches.');
  const refused = await incidentPage(t, { fail: { choices: true } });
  submit(refused.ui, 'searchForm');
  await settle(() => refused.ui.el('status').textContent === 'Search refused');
  const unlinked = await incidentPage(t, {
    fail: { add: true },
    choices: { items: [{ id: 's2', title: 'Story two' }] },
  });
  submit(unlinked.ui, 'searchForm');
  await settle(() => !unlinked.ui.el('candidates').hidden);
  unlinked.ui.el('candidates').querySelector('button').click();
  await settle(() => unlinked.ui.el('status').textContent === 'Link refused');
  assert.equal(unlinked.ui.el('candidates').querySelectorAll('li').length, 1);
});

test('controls and clauses are chosen from the framework catalogue', async (t) => {
  const { ui, state } = await incidentPage(t);
  assert.equal(ui.el('frameworkCount').textContent, '1');
  assert.deepEqual(
    [...ui.el('linkedControls').querySelectorAll('a')].map((a) => [
      a.textContent,
      a.getAttribute('href'),
    ]),
    [['A.5.24', '/control.html?id=c1&framework=A']],
  );
  assert.equal(ui.el('linkedClauses').textContent, 'None assigned.');
  // Saving before the catalogue is read replaces nothing.
  submit(ui, 'frameworkForm');
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(state.patched, []);
  ui.el('incidentFrameworkTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => ui.el('saveFramework').disabled === false);
  assert.deepEqual(
    [...ui.el('incidentControls').selectedOptions].map((o) => o.value),
    ['c1'],
  );
  ui.el('incidentClauses').options[0].selected = true;
  submit(ui, 'frameworkForm');
  await settle(() => ui.el('status').textContent === 'Controls and clauses saved.');
  assert.deepEqual(state.patched[0].body, {
    controls: ['c1'],
    clauses: ['k1'],
    expected_version: 4,
  });
  // Opening the tab again reads nothing more.
  ui.el('incidentFrameworkTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.equal(ui.calls.filter((c) => c.url.startsWith('/api/v1/controls')).length, 1);
});

test('a catalogue that cannot be read is said and read again next time', async (t) => {
  const { ui } = await incidentPage(t, { fail: { catalogue: true } });
  ui.el('incidentFrameworkTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => /could not be listed/.test(ui.el('frameworkStatus').textContent));
  assert.equal(
    ui.el('frameworkStatus').textContent,
    'Controls and clauses could not be listed: Catalogue offline',
  );
  ui.el('incidentFrameworkTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => ui.calls.filter((c) => c.url.startsWith('/api/v1/controls')).length === 2);
});

test('the edit form is filled from the incident and saves what it shows', async (t) => {
  const { ui, state } = await incidentPage(t);
  assert.equal(ui.el('incidentForm').hidden, true);
  ui.el('edit').click();
  await settle(() => !ui.el('incidentForm').hidden);
  assert.equal(ui.el('title').value, `Mailbox ${HOSTILE}`);
  assert.equal(ui.el('statusSelect').value, 'in_progress');
  // The phase is a whole number stepped with the input's arrows, within the
  // phases the server takes, 0 among them.
  const phase = ui.el('phase');
  assert.deepEqual(
    [phase.type, phase.value, phase.min, phase.max, phase.step, phase.required],
    ['number', '2', '0', '99', '1', true],
  );
  phase.stepDown(2);
  assert.equal(phase.value, '0');
  phase.stepDown();
  assert.equal(phase.value, '0');
  phase.stepUp(3);
  assert.equal(phase.value, '3');
  assert.deepEqual(
    [...ui.el('coordinator').options].map((o) => [o.value, o.textContent, o.selected]),
    [
      ['', 'No coordinator', false],
      ['u1', 'alice', true],
      ['u2', 'bob', false],
      ['u3', 'carol', false],
    ],
  );
  assert.deepEqual(
    [...ui.el('smes').selectedOptions].map((o) => o.value),
    ['u2'],
  );
  assert.deepEqual([...ui.el('others').selectedOptions], []);
  // The notes reach the editor through the shared sanitiser.
  assert.match(ui.el('notes').value, /^<p>Contained<\/p>/);
  assert.doesNotMatch(ui.el('notes').value, /<script/);
  const rows = () =>
    [...ui.el('linkRows').querySelectorAll('[data-link-row]')].map((row) => [
      row.querySelector('[data-link-title]').value,
      row.querySelector('[data-link-url]').value,
    ]);
  assert.deepEqual(rows(), [
    ['Status', 'https://status.example/1'],
    ['', 'javascript:alert(1)'],
  ]);
  // Rows are added and removed; a click beside a remove button does nothing.
  ui.el('linkRows').querySelector('[data-link-title]').click();
  ui.el('linkRows').querySelectorAll('[data-remove-link]')[1].click();
  ui.el('addLink').click();
  ui.el('addLink').click();
  const added = ui.el('linkRows').querySelectorAll('[data-link-row]');
  added[1].querySelector('[data-link-title]').value = ' Ticket ';
  added[1].querySelector('[data-link-url]').value = ' https://tickets.example/7 ';
  ui.el('title').value = ' Renamed ';
  ui.el('statusSelect').value = 'resolved';
  ui.el('coordinator').value = '';
  ui.el('others').options[2].selected = true;
  ui.el('notes').value = '<p>Done</p>';
  submit(ui, 'incidentForm');
  await settle(() => state.patched.length === 1);
  assert.deepEqual(state.patched[0].body, {
    title: 'Renamed',
    status: 'resolved',
    phase: 3,
    coordinator_user_id: null,
    sme_user_ids: ['u2'],
    other_user_ids: ['u3'],
    notes: '<p>Done</p>',
    links: [
      { title: 'Status', url: 'https://status.example/1' },
      { title: 'Ticket', url: 'https://tickets.example/7' },
    ],
    expected_version: 4,
  });
  await settle(() => ui.el('incidentForm').hidden);
  assert.equal(ui.el('status').textContent, 'Incident saved.');
  // The form is filled from the account list read once.
  ui.el('edit').click();
  await settle(() => !ui.el('incidentForm').hidden);
  assert.equal(ui.calls.filter((c) => c.url === '/api/v1/incidents/meta').length, 1);
  ui.el('cancelEdit').click();
  assert.equal(ui.el('incidentForm').hidden, true);
});

test('an incident without links offers one empty row, and a link needs its address', async (t) => {
  const { ui, state } = await incidentPage(t, {
    incident: incident({ links: [], coordinator: null }),
    fail: { save: true },
  });
  ui.el('edit').click();
  await settle(() => !ui.el('incidentForm').hidden);
  assert.equal(ui.el('coordinator').value, '');
  const row = ui.el('linkRows').querySelector('[data-link-row]');
  assert.equal(ui.el('linkRows').querySelectorAll('[data-link-row]').length, 1);
  row.querySelector('[data-link-title]').value = 'Untitled address';
  submit(ui, 'incidentForm');
  await settle(() => ui.el('status').textContent === 'Each link needs an address.');
  assert.deepEqual(state.patched, []);
  row.querySelector('[data-link-title]').value = '';
  submit(ui, 'incidentForm');
  await settle(() => ui.el('status').textContent === 'Save refused');
  assert.deepEqual(state.patched[0].body.links, []);
  // A refused save keeps the form open.
  assert.equal(ui.el('incidentForm').hidden, false);
});

test('the form stays closed when the account list cannot be read', async (t) => {
  const { ui } = await incidentPage(t, { fail: { meta: true } });
  ui.el('edit').click();
  await settle(() => ui.el('status').textContent === 'Meta refused');
  assert.equal(ui.el('incidentForm').hidden, true);
});

test('deleting asks first, then returns to the register', async (t) => {
  const assigned = [];
  const location = {
    origin: 'https://keen.example',
    href: 'https://keen.example/incident.html?framework=A&id=i1',
    search: '?framework=A&id=i1',
    assign: (u) => assigned.push(u),
  };
  const declined = await incidentPage(t, { confirm: false, globals: { location } });
  declined.ui.el('deleteIncident').click();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(declined.state.removed, []);
  assert.equal(declined.ui.confirmations[0].danger, true);
  const failed = await incidentPage(t, { fail: { remove: true }, globals: { location } });
  failed.ui.el('deleteIncident').click();
  await settle(() => failed.ui.el('status').textContent === 'Delete refused');
  const { ui, state } = await incidentPage(t, { globals: { location } });
  ui.el('deleteIncident').click();
  await settle(() => assigned.length === 1);
  assert.deepEqual(state.removed, ['/api/v1/incidents/i1?expected_version=4']);
  assert.deepEqual(assigned, ['/incidents.html?framework=A']);
});

test('an incident that cannot be read is said', async (t) => {
  const { ui } = await incidentPage(t, { fail: { load: true } });
  assert.equal(ui.el('incidentTitle').textContent, 'Incident unavailable');
  assert.equal(ui.el('status').textContent, 'Incident <b>gone</b>');
  assert.equal(ui.el('status').querySelector('b'), null);
});

test('a page that names no incident says so', async (t) => {
  const { ui } = await incidentPage(t, { query: '' });
  assert.equal(ui.el('incidentTitle').textContent, 'Incident unavailable');
  assert.equal(ui.el('status').textContent, 'Incident not found');
});

// --- Attachments ---------------------------------------------------------------

const FILES = [
  {
    id: 'f1',
    filename: `report ${HOSTILE}.pdf`,
    content_type: 'application/pdf',
    size_bytes: 2048,
    uploaded_by: 'alice',
    uploaded_at: '2026-06-02',
    download_url: '/api/v1/incidents/i1/attachments/f1/download',
  },
  {
    id: 'f2',
    filename: '',
    content_type: 'text/plain',
    size_bytes: 500,
    uploaded_by: null,
    uploaded_at: '2026-06-03',
    // Only a path on this Keen becomes a link.
    download_url: '//evil.example/steal',
  },
  {
    id: 'f3',
    filename: 'capture.zip',
    content_type: 'application/zip',
    size_bytes: 3 * 1024 * 1024,
    uploaded_by: 'bob',
    uploaded_at: '2026-06-04',
    download_url: 'https://evil.example/x',
  },
];

function choose(ui, names) {
  const input = ui.el('attachmentFiles');
  const files = names.map((name) => new File(['%PDF-1.7'], name, { type: 'application/pdf' }));
  Object.defineProperty(input, 'files', { value: files, configurable: true });
  return input;
}

test('attachments are listed as text with links only to this Keen', async (t) => {
  const { ui } = await incidentPage(t, { incident: incident({ attachments: FILES }) });
  assert.equal(ui.el('attachmentCount').textContent, '3');
  assert.equal(ui.el('attachmentList').querySelector('img'), null);
  const items = [...ui.el('attachmentList').querySelectorAll('li')];
  assert.deepEqual(
    items.map((li) => li.querySelector('.mono').textContent.trim()),
    [`report ${HOSTILE}.pdf`, 'attachment', 'capture.zip'],
  );
  assert.deepEqual(
    items.map((li) => li.querySelector('a')?.getAttribute('href') ?? null),
    ['/api/v1/incidents/i1/attachments/f1/download', null, null],
  );
  assert.deepEqual(
    items.map((li) => li.querySelector('.small-muted').textContent),
    [
      '2.0 KiB · added by alice · 2026-06-02',
      '500 B · added by a removed account · 2026-06-03',
      '3.0 MiB · added by bob · 2026-06-04',
    ],
  );
  assert.equal(ui.el('attachmentForm').hidden, false);
  assert.equal(ui.el('attachmentList').querySelectorAll('[data-remove-attachment]').length, 3);
});

test('readers download files but neither attach nor remove them', async (t) => {
  const { ui } = await incidentPage(t, {
    incident: incident({ attachments: FILES.slice(0, 1), can_edit: false }),
  });
  assert.equal(ui.el('attachmentForm').hidden, true);
  assert.equal(ui.el('attachmentList').querySelector('[data-remove-attachment]'), null);
  const empty = await incidentPage(t, { incident: incident({ can_edit: false }) });
  assert.equal(empty.ui.el('attachmentList').textContent, 'No files attached.');
  assert.equal(empty.ui.el('attachmentCount').textContent, '');
});

test('managers attach files as a form, at most ten at a time', async (t) => {
  const { ui, state } = await incidentPage(t);
  // Nothing chosen sends nothing.
  submit(ui, 'attachmentForm');
  await settle(() => ui.idle());
  assert.deepEqual(state.posted, []);
  // More than ten files are refused before they are sent.
  choose(
    ui,
    Array.from({ length: 11 }, (_, i) => `f${i}.pdf`),
  );
  submit(ui, 'attachmentForm');
  await settle(() => ui.el('status').textContent.includes('Attach up to 10'));
  assert.deepEqual(state.posted, []);

  state.current = { ...state.current, attachments: FILES.slice(0, 1) };
  choose(ui, ['report.pdf']);
  submit(ui, 'attachmentForm');
  await settle(() => ui.el('status').textContent === 'File attached.');
  assert.deepEqual(state.posted, [
    { path: '/api/v1/incidents/i1/attachments?framework=A', body: { files: ['report.pdf'] } },
  ]);
  assert.equal(ui.el('attachmentCount').textContent, '1');
  assert.equal(ui.el('attachSubmit').disabled, false);

  choose(ui, ['a.pdf', 'b.pdf']);
  submit(ui, 'attachmentForm');
  await settle(() => ui.el('status').textContent === 'Files attached.');
  assert.deepEqual(state.posted[1].body, { files: ['a.pdf', 'b.pdf'] });
});

test('a refused upload is reported and the form can be used again', async (t) => {
  const { ui, state } = await incidentPage(t, { fail: { add: true } });
  choose(ui, ['report.pdf']);
  submit(ui, 'attachmentForm');
  await settle(() => ui.el('status').textContent === 'Link refused');
  assert.equal(state.posted.length, 1);
  assert.equal(ui.el('attachSubmit').disabled, false);
});

test('removing a file asks first and names it', async (t) => {
  const answers = [false, true];
  const { ui, state } = await incidentPage(t, {
    incident: incident({ attachments: FILES }),
    confirm: () => answers.shift(),
  });
  // A click elsewhere in the list removes nothing.
  ui.el('attachmentList').querySelector('.small-muted').click();
  const remove = () =>
    ui.el('attachmentList').querySelector('[data-remove-attachment="f1"]').click();
  remove();
  await settle(() => ui.idle());
  assert.deepEqual(state.removed, []);
  assert.match(ui.confirmations[0].message, /^Remove “report <img src=x onerror=alert\(1\)>\.pdf”/);
  assert.equal(
    ui
      .el('attachmentList')
      .querySelector('[data-remove-attachment="f1"]')
      .getAttribute('aria-label'),
    `Remove report ${HOSTILE}.pdf`,
  );
  state.current = { ...state.current, attachments: FILES.slice(1) };
  remove();
  await settle(() => ui.el('status').textContent === 'File removed.');
  assert.deepEqual(state.removed, ['/api/v1/incidents/i1/attachments/f1?framework=A']);
  assert.equal(ui.el('attachmentCount').textContent, '2');
});

test('a refused removal is reported', async (t) => {
  const { ui, state } = await incidentPage(t, {
    incident: incident({ attachments: FILES }),
    fail: { remove: true },
  });
  ui.el('attachmentList').querySelector('[data-remove-attachment="f3"]').click();
  await settle(() => ui.el('status').textContent === 'Delete refused');
  assert.deepEqual(state.removed, ['/api/v1/incidents/i1/attachments/f3?framework=A']);
});

// --- Revisions of the notes ------------------------------------------------------

const NOTE_REVISIONS = [
  { version: 2, created_at: '2026-06-02T00:00:00' },
  { version: 1, created_at: '2026-06-01T00:00:00' },
];

test('the notes’ revisions are listed and compared, newest first', async (t) => {
  const { ui, state } = await incidentPage(t, {
    revisions: NOTE_REVISIONS,
    // The hostile text is written as text, as the editor stores it.
    texts: {
      1: '<p>Seen at 09:00</p>',
      2: '<p>Contained at 09:10</p><p>&lt;img src=x onerror=alert(1)&gt;</p>',
    },
  });
  await settle(() => ui.el('revisionList').querySelector('[data-revision]'));
  assert.equal(state.revisionLists, 1);
  assert.match(ui.el('incidentRevisions').textContent, /Each save that changes the notes/);
  assert.deepEqual(
    [...ui.el('revisionList').querySelectorAll('[data-revision]')].map((b) => b.textContent),
    ['Version 2 · 2026-06-02T00:00:00 · current', 'Version 1 · 2026-06-01T00:00:00'],
  );
  ui.el('revisionCompare').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.window.mospTextDiffs.length === 1);
  const [diff] = ui.window.mospTextDiffs;
  assert.equal(diff.before, 'Seen at 09:00');
  assert.equal(diff.after, `Contained at 09:10\n${HOSTILE}`);
  assert.equal(ui.el('revisionDiff').querySelector('img'), null);
});

test('restoring notes asks first, then shows them as a new revision', async (t) => {
  const { ui, state } = await incidentPage(t, { revisions: NOTE_REVISIONS });
  await settle(() => ui.el('revisionList').querySelector('[data-revision="1"]'));
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => ui.el('status').textContent === 'Version 1 restored as version 3.');
  assert.deepEqual(plain(ui.confirmations), [
    {
      title: 'Restore version 1?',
      message:
        'Version 1’s text becomes the incident’s notes again, saved as version 3. The text it replaces stays in the history as version 2.',
      confirmLabel: 'Restore version 1',
    },
  ]);
  // The restore answers with the incident, in the selected framework.
  assert.deepEqual(state.restored, [
    {
      path: '/api/v1/incidents/i1/revisions/1/restore?framework=A',
      body: { expected_content_version: 2 },
    },
  ]);
  assert.equal(ui.el('notesView').textContent, 'Notes 1');
  await settle(() => ui.el('revisionList').querySelector('[data-revision="3"]'));
  // The list is read once more, for the restore, however many ask for it.
  assert.equal(state.revisionLists, 2);
  assert.equal(
    ui.el('revisionList').querySelector('[data-revision="3"]').textContent,
    'Version 3 · 2026-06-03T00:00:00 · restored from version 1 · current',
  );
  // A later edit is made from the incident the restore answered with.
  ui.el('edit').click();
  await settle(() => !ui.el('incidentForm').hidden);
  submit(ui, 'incidentForm');
  await settle(() => state.patched.length === 1);
  assert.equal(state.patched[0].body.expected_version, 5);
});

test('readers compare the notes’ revisions and are offered no restore', async (t) => {
  const { ui } = await incidentPage(t, {
    me: {},
    incident: incident({ can_edit: false, can_delete: false }),
    revisions: NOTE_REVISIONS,
  });
  await settle(() => ui.el('revisionList').querySelector('[data-revision="1"]'));
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-compare-with-current]'));
  assert.equal(ui.el('revisionPreview').querySelector('[data-restore-revision]'), null);
});

test('a save lists the revisions again only when the notes changed', async (t) => {
  const { ui, state } = await incidentPage(t, { revisions: NOTE_REVISIONS });
  await settle(() => state.revisionLists === 1);
  // Linking a record leaves the notes as they were.
  ui.el('recordLists').querySelector('[data-remove-kind="story"]').click();
  await settle(() => state.patched.length === 1);
  await settle(() => ui.idle());
  assert.equal(state.revisionLists, 1);
  // An edit of the notes is a new revision, listed at once.
  ui.el('edit').click();
  await settle(() => !ui.el('incidentForm').hidden);
  ui.window.document.getElementById('notes').value = '<p>Eradicated</p>';
  ui.el('notes').dispatchEvent(new ui.window.Event('input'));
  submit(ui, 'incidentForm');
  await settle(() => state.revisionLists === 2);
});

test('a refused restore is said and leaves the notes as they were', async (t) => {
  const { ui } = await incidentPage(t, { revisions: NOTE_REVISIONS, fail: { restore: true } });
  const before = ui.el('notesView').innerHTML;
  await settle(() => ui.el('revisionList').querySelector('[data-revision="1"]'));
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => ui.el('status').textContent.startsWith('Could not restore'));
  assert.equal(
    ui.el('status').textContent,
    'Could not restore version 1: This incident changed. Reload before saving.',
  );
  assert.equal(ui.el('notesView').innerHTML, before);
});
