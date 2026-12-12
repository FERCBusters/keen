// An asset's own page: what it warns about, its details, the people it is
// assigned to, its files and its links, for managers and readers.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';
import { assetDetail } from './support/isms-register-fixture.mjs';

const hostile = '<img src=x onerror=alert(1)>';
const base = '/api/v1/isms/assets/x1';

function full(fields = {}) {
  return assetDetail('x1', 'Laptops', {
    status: 'maintenance',
    status_label: 'In maintenance',
    manufacturer: 'Lenovo',
    model: 'T14',
    era: 'Gen 3',
    location: { id: 'loc1', name: 'Head office' },
    vendor: { id: 'v1', name: hostile + 'Dell' },
    license_name: 'Windows',
    license_term: { status: 'due', days: 5, label: 'Expires in 5 days' },
    purchased_from: 'Shop',
    purchase_date: '2024-01-02',
    purchase_reference: 'PO-1',
    purchase_cost: '999.00',
    purchase_currency: 'AUD',
    warranty_expires_on: '2025-01-02',
    warranty: { status: 'expired', days: -10, label: 'Expired' },
    quantity: 3,
    low_stock_threshold: 1,
    stock: {
      quantity: 3,
      assigned: 2,
      available: 1,
      threshold: 1,
      low: true,
      over_allocated: false,
    },
    assignments: [
      {
        person: { id: 'p1', name: hostile + 'Ada', position: '' },
        quantity: 2,
        assigned_on: '2026-01-05',
        notes: 'SN 1, SN 2',
      },
      {
        person: { id: 'p2', name: 'Bob', position: '' },
        quantity: 1,
        assigned_on: null,
        notes: '',
      },
    ],
    links: [
      { id: 'u1', title: 'Ticket', url: 'https://support.example/1' },
      { id: 'u2', title: '', url: 'javascript:alert(1)' },
    ],
    attachments: [
      {
        id: 'f1',
        filename: 'order.pdf',
        content_type: 'application/pdf',
        size_bytes: 2048,
        sha256: '0',
        uploaded_by: 'alice',
        uploaded_at: '2026-01-05T10:00:00',
        download_url: `${base}/attachments/f1/download`,
      },
      {
        id: 'f2',
        filename: '',
        content_type: 'image/png',
        size_bytes: 3 * 1024 * 1024,
        sha256: '0',
        uploaded_by: null,
        uploaded_at: '2026-01-06T10:00:00',
        download_url: 'https://elsewhere.example/f2',
      },
    ],
    ...fields,
  });
}

async function assetPage(
  t,
  {
    row = full(),
    me = { is_admin: true },
    people = [
      { id: 'p1', name: 'Ada' },
      { id: 'p2', name: 'Bob' },
    ],
    peopleFail = false,
    confirm = true,
    respond,
  } = {},
) {
  const sent = [];
  let current = structuredClone(row);
  const record = (method) => async (u, body) => {
    sent.push({
      method,
      url: u.pathname + u.search,
      body:
        body instanceof FormData
          ? { files: body.getAll('attachments').map((f) => f.name) }
          : body === undefined
            ? undefined
            : JSON.parse(JSON.stringify(body)),
    });
    if (u.pathname.startsWith('/api/v1/me/inbox/')) return { marked: 0 };
    const answer = respond?.(method, u, body);
    if (answer instanceof Error) throw answer;
    return answer ?? current;
  };
  const ui = await page(t, 'isms-asset', {
    query: '&id=x1',
    me,
    confirm,
    get: async (u) => {
      if (u.pathname === base) return structuredClone(current);
      if (u.pathname.endsWith('/changelog')) return { items: [] };
      if (u.pathname === '/api/v1/isms/people') {
        if (peopleFail) throw new Error('People offline');
        return { items: structuredClone(people) };
      }
      throw new Error('Unexpected GET ' + u);
    },
    post: record('POST'),
    patch: record('PATCH'),
    put: record('PUT'),
    remove: record('DELETE'),
  });
  await settle(() => ui.el('assetTitle').textContent === row.asset);
  await new Promise((r) => setTimeout(r, 20));
  const writes = () => sent.filter((s) => !s.url.startsWith('/api/v1/me/inbox/'));
  const submit = (id) =>
    ui.el(id).dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  const statusIs = (text) => settle(() => ui.el('status').textContent === text);
  return { ...ui, sent, writes, submit, statusIs, setRow: (next) => (current = next) };
}

function choose(ui, names) {
  const input = ui.el('assetFileInput');
  const files = names.map((name) => new File(['%PDF-1.7'], name, { type: 'application/pdf' }));
  Object.defineProperty(input, 'files', { value: files, configurable: true });
}

test('an asset shows what it warns about and its details', async (t) => {
  const ui = await assetPage(t);
  const alerts = [...ui.el('assetAlerts').querySelectorAll('.alert')].map((a) => [
    a.className,
    a.textContent,
  ]);
  assert.deepEqual(alerts, [
    ['alert alert-warning py-2', 'Licence Windows: Expires in 5 days'],
    ['alert alert-warning py-2', 'Low stock: 1 of 3 left (threshold 1)'],
    ['alert alert-danger py-2', 'Warranty: Expired'],
  ]);
  const text = (id) => ui.el(id).textContent;
  assert.deepEqual(
    [
      'assetStatus',
      'assetManufacturer',
      'assetModel',
      'assetEra',
      'assetLocation',
      'assetVendor',
      'assetStock',
      'assetPurchasedFrom',
      'assetPurchaseDate',
      'assetPurchaseReference',
      'assetPurchaseCost',
      'assetWarranty',
    ].map(text),
    [
      'In maintenance',
      'Lenovo',
      'T14',
      'Gen 3',
      'Head office',
      hostile + 'Dell',
      '1 of 3 left',
      'Shop',
      '2024-01-02',
      'PO-1',
      '999.00 AUD',
      '2025-01-02',
    ],
  );
  assert.equal(
    ui.el('assetVendor').querySelector('a').getAttribute('href'),
    '/vendor.html?id=v1&framework=A',
  );
  assert.equal(ui.document.querySelector('main img'), null);
  assert.equal(text('assetStockSummary'), '2 of 3 assigned');
  // The page marks its notifications read.
  assert.deepEqual(
    ui.sent.filter((s) => s.url.startsWith('/api/v1/me/inbox/')).map((s) => s.url),
    ['/api/v1/me/inbox/records/asset/x1/read'],
  );
  // Files: a local download link, and a name alone for anything else.
  const files = [...ui.el('assetFiles').querySelectorAll('li')].map((li) => li.textContent);
  assert.match(files[0], /order\.pdf.*2\.0 KiB · added by alice/);
  assert.match(files[1], /attachment.*3\.0 MiB · added by a removed account/);
  assert.equal(ui.el('assetFiles').querySelectorAll('a').length, 1);
  // Links open in a new tab; an unsafe address opens nothing.
  const links = [...ui.el('assetLinks').querySelectorAll('a')];
  assert.deepEqual(
    links.map((a) => [a.textContent, a.getAttribute('href')]),
    [
      ['Ticket', 'https://support.example/1'],
      ['javascript:alert(1)', '#'],
    ],
  );
});

test('an asset without details, stock or warnings shows dashes', async (t) => {
  const ui = await assetPage(t, {
    row: assetDetail('x1', 'Wiki', { status_label: 'Active', purchase_cost: '10.00' }),
    me: { can_view_isms: true },
  });
  assert.equal(ui.el('assetAlerts').textContent, '');
  assert.deepEqual(
    [
      'assetManufacturer',
      'assetLocation',
      'assetVendor',
      'assetStock',
      'assetPurchaseDate',
      'assetPurchaseCost',
    ].map((id) => ui.el(id).textContent),
    ['-', '-', '-', 'Not counted', '-', '10.00'],
  );
  assert.equal(ui.el('assetStockSummary').textContent, '');
  assert.equal(ui.el('assetAssignments').textContent, 'Not assigned to anyone.');
  assert.equal(ui.el('assetFiles').textContent, 'No files attached.');
  assert.equal(ui.el('assetLinks').textContent, 'No links recorded.');
  // Readers change nothing, and the people register is not listed for them.
  assert.equal(ui.el('assignmentForm').hidden, true);
  assert.equal(ui.el('assetFileForm').hidden, true);
  assert.equal(ui.el('editAssetLinks').hidden, true);
  assert.equal(
    ui.calls.some((c) => c.url === '/api/v1/isms/people'),
    false,
  );
});

test('over-allocation and an expired licence are danger alerts', async (t) => {
  const ui = await assetPage(t, {
    row: full({
      license_term: { status: 'expired', days: -1, label: 'Expired' },
      stock: {
        quantity: 1,
        assigned: 2,
        available: 0,
        threshold: null,
        low: false,
        over_allocated: true,
      },
      warranty: { status: 'current', days: 100, label: 'Current' },
    }),
  });
  assert.deepEqual(
    [...ui.el('assetAlerts').querySelectorAll('.alert')].map((a) => [a.className, a.textContent]),
    [
      ['alert alert-danger py-2', 'Licence Windows: Expired'],
      ['alert alert-danger py-2', '2 units are assigned, more than the 1 held'],
    ],
  );
});

test('managers assign units, change them and take them back', async (t) => {
  const ui = await assetPage(t);
  assert.deepEqual(
    [...ui.el('assignmentPerson').options].map((o) => o.textContent),
    ['Ada', 'Bob'],
  );
  const row = ui.el('assetAssignments').querySelector('tr');
  assert.deepEqual(
    [...ui.el('assetAssignments').querySelectorAll('tr')].map((tr) =>
      [...tr.querySelectorAll('td')].slice(0, 4).map((td) => td.textContent),
    ),
    [
      [hostile + 'Ada', '2', '2026-01-05', 'SN 1, SN 2'],
      ['Bob', '1', '-', '-'],
    ],
  );
  // Editing Bob, who has no date or note, leaves those fields empty.
  ui.el('assetAssignments').querySelector('[data-assignment-edit="p2"]').click();
  assert.deepEqual(
    ['assignmentPerson', 'assignmentDate', 'assignmentNotes'].map((id) => ui.el(id).value),
    ['p2', '', ''],
  );
  assert.equal(row.querySelector('a').getAttribute('href'), '/person.html?id=p1&framework=A');

  // Edit fills the form with the person's assignment.
  row.querySelector('[data-assignment-edit="p1"]').click();
  assert.deepEqual(
    ['assignmentPerson', 'assignmentQuantity', 'assignmentDate', 'assignmentNotes'].map(
      (id) => ui.el(id).value,
    ),
    ['p1', '2', '2026-01-05', 'SN 1, SN 2'],
  );
  ui.el('assignmentQuantity').value = '';
  ui.el('assignmentDate').value = '';
  ui.submit('assignmentForm');
  await ui.statusIs('Assignment saved.');
  // A click elsewhere in the table does nothing.
  ui.el('assetAssignments').querySelector('td').click();
  // Returning asks first.
  ui.el('assetAssignments').querySelector('[data-assignment-return="p1"]').click();
  await ui.statusIs('Units returned to stock.');
  assert.deepEqual(ui.writes(), [
    {
      method: 'PUT',
      url: `${base}/assignments/p1?framework=A`,
      body: { quantity: 1, assigned_on: null, notes: 'SN 1, SN 2' },
    },
    { method: 'DELETE', url: `${base}/assignments/p1?framework=A`, body: undefined },
  ]);
  assert.match(ui.confirmations[0].message, /Return .*Ada’s units of this asset to stock\?/);
});

test('a refused assignment says why, and nothing is sent without a person', async (t) => {
  const ui = await assetPage(t, {
    people: [],
    confirm: false,
    respond: (method) =>
      method === 'PUT' ? new Error('Laptops has 0 of 3 units left to assign') : undefined,
  });
  ui.submit('assignmentForm');
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(ui.writes(), []);
  const option = ui.document.createElement('option');
  option.value = 'p9';
  ui.el('assignmentPerson').append(option);
  ui.el('assignmentPerson').value = 'p9';
  ui.el('assignmentNotes').value = 'kept';
  ui.submit('assignmentForm');
  await ui.statusIs('Laptops has 0 of 3 units left to assign');
  assert.equal(ui.el('assignmentNotes').value, 'kept');
  // A declined return sends nothing.
  ui.el('assetAssignments').querySelector('[data-assignment-return="p1"]').click();
  await settle(() => ui.confirmations.length === 1);
  assert.equal(ui.writes().length, 1);
});

test('the page still opens when the people register cannot be listed', async (t) => {
  const ui = await assetPage(t, { peopleFail: true });
  assert.equal(ui.el('status').textContent, 'Could not list people: People offline');
  assert.equal(ui.el('assignmentPerson').options.length, 0);
  // Without the people register, nothing is assigned here.
  const off = await assetPage(t, {
    me: { is_admin: true, features: { enabled: { people: false } } },
  });
  assert.equal(off.el('assignmentForm').hidden, true);
  assert.equal(off.el('assetAssignments').querySelector('button'), null);
});

test('managers attach files, at most ten at a time, and remove them', async (t) => {
  const ui = await assetPage(t, {
    confirm: (asked) => !asked.message.includes('attachment'),
  });
  ui.submit('assetFileForm');
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(ui.writes(), []);
  choose(
    ui,
    Array.from({ length: 11 }, (_, i) => `f${i}.pdf`),
  );
  ui.submit('assetFileForm');
  await ui.statusIs('Attach up to 10 files at a time.');
  choose(ui, ['receipt.pdf']);
  ui.submit('assetFileForm');
  await ui.statusIs('Files attached.');
  assert.equal(ui.el('assetFileInput').value, '');
  assert.equal(ui.el('assetFileSubmit').disabled, false);
  // A click beside the buttons does nothing; removing asks first.
  ui.el('assetFiles').querySelector('li').click();
  ui.el('assetFiles').querySelector('[data-remove-attachment="f1"]').click();
  await ui.statusIs('File removed.');
  ui.el('assetFiles').querySelector('[data-remove-attachment="f2"]').click();
  await settle(() => ui.confirmations.length === 2);
  assert.deepEqual(ui.writes(), [
    { method: 'POST', url: `${base}/attachments?framework=A`, body: { files: ['receipt.pdf'] } },
    { method: 'DELETE', url: `${base}/attachments/f1?framework=A`, body: undefined },
  ]);
});

test('a refused upload keeps the chosen files', async (t) => {
  const ui = await assetPage(t, {
    respond: (method) =>
      method === 'POST' ? new Error('Asset attachment is too large') : undefined,
  });
  choose(ui, ['big.pdf']);
  ui.submit('assetFileForm');
  await ui.statusIs('Asset attachment is too large');
  assert.equal(ui.el('assetFileInput').files.length, 1);
});

test('managers edit an asset’s links', async (t) => {
  const ui = await assetPage(t);
  ui.el('editAssetLinks').click();
  assert.equal(ui.el('assetLinksForm').hidden, false);
  assert.equal(ui.el('assetLinks').hidden, true);
  const rows = () => [...ui.el('assetLinkRows').querySelectorAll('[data-link-row]')];
  assert.equal(rows().length, 2);
  // A click in a row beside its Remove button keeps the row.
  rows()[0].querySelector('[data-link-title]').click();
  assert.equal(rows().length, 2);
  rows()[1].querySelector('[data-remove-link]').click();
  ui.el('addAssetLink').click();
  rows()[1].querySelector('[data-link-title]').value = 'Manual';
  ui.submit('assetLinksForm');
  await ui.statusIs('Each link needs an address.');
  rows()[1].querySelector('[data-link-url]').value = 'https://example.org/manual';
  ui.el('addAssetLink').click();
  ui.submit('assetLinksForm');
  await ui.statusIs('Links saved.');
  assert.equal(ui.el('assetLinksForm').hidden, true);
  assert.deepEqual(ui.writes(), [
    {
      method: 'PATCH',
      url: `${base}?framework=A`,
      body: {
        links: [
          { title: 'Ticket', url: 'https://support.example/1' },
          { title: 'Manual', url: 'https://example.org/manual' },
        ],
      },
    },
  ]);
  // Cancelling leaves the links as they were; an asset without links starts
  // the editor with one empty row.
  ui.el('editAssetLinks').click();
  ui.el('cancelAssetLinks').click();
  assert.equal(ui.el('assetLinksForm').hidden, true);
  assert.equal(ui.el('assetLinks').hidden, false);
  const bare = await assetPage(t, {
    row: full({ links: [] }),
    respond: (method) => (method === 'PATCH' ? new Error('Links refused') : undefined),
  });
  bare.el('editAssetLinks').click();
  assert.equal(bare.el('assetLinkRows').querySelectorAll('[data-link-row]').length, 1);
  bare.submit('assetLinksForm');
  await bare.statusIs('Links refused');
  assert.equal(bare.el('assetLinksForm').hidden, false);
});
