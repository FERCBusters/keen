// An asset's own page: what it warns about, its details, the people it is
// assigned to, its files and its links, for managers and readers.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';
import {
  assetDetail,
  category,
  clause,
  control,
  licence,
  orgNode,
} from './support/isms-register-fixture.mjs';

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
    license_id: 'lic1',
    license_name: 'Windows',
    license_term: { status: 'due', days: 5, label: 'Expires in 5 days' },
    purchased_from: 'Shop',
    purchase_date: '2024-01-02',
    purchase_reference: 'PO-1',
    purchase_cost: '999.00',
    purchase_currency: 'AUD',
    warranty_expires_on: '2025-01-02',
    warranty: { status: 'expired', days: -10, label: 'Expired' },
    attention: [
      { kind: 'stock', tone: 'warning', label: 'Low stock, 1 of 3 left' },
      { kind: 'license', tone: 'warning', label: 'Licence expires in 5 days' },
      { kind: 'warranty', tone: 'danger', label: 'Warranty expired' },
    ],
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
    meta = assetMeta(),
    metaFail = false,
    globals = {},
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
    globals,
    get: async (u) => {
      if (u.pathname === base) return structuredClone(current);
      if (u.pathname === '/api/v1/isms/meta') {
        if (metaFail) throw new Error('Register offline');
        return structuredClone(meta);
      }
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

// The asset section's lists, as the meta endpoint sends them.
function assetMeta(fields = {}) {
  return {
    asset_categories: [
      category('cat1', 'Data', [['sub1', 'Databases']]),
      category('cat2', 'Hardware', [
        ['sub2', 'Laptops'],
        ['sub3', 'Phones'],
      ]),
    ],
    licenses: [licence('lic1', 'Windows'), licence('lic2', 'macOS')],
    asset_locations: [
      { id: 'loc1', name: 'Head office' },
      { id: 'loc2', name: 'Store room' },
    ],
    vendors: [{ id: 'v1', name: 'Dell' }],
    org_nodes: [orgNode('o1', 'IT lead'), orgNode('o2', 'Facilities', { node_type: 'team' })],
    controls: [
      control('c1', 'A.5.9'),
      control('c2', 'A.8.1'),
      { ...control('k9', '4.1'), type: 'clause' },
    ],
    clauses: [clause('k1', '4.1', 'Context')],
    ...fields,
  };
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
    ['alert alert-warning py-2', 'Low stock, 1 of 3 left'],
    ['alert alert-warning py-2', 'Licence expires in 5 days · Windows'],
    ['alert alert-danger py-2', 'Warranty expired'],
  ]);
  // The licence's alert, and its row, open the licence's page.
  assert.equal(
    ui.el('assetAlerts').querySelector('a').getAttribute('href'),
    '/license.html?id=lic1&framework=A',
  );
  assert.equal(
    ui.el('assetLicense').querySelector('a').getAttribute('href'),
    '/license.html?id=lic1&framework=A',
  );
  assert.equal(ui.el('assetLicense').textContent, 'WindowsExpires in 5 days');
  assert.equal(ui.el('assetThreshold').textContent, '1 left');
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
      '3, 1 left',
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
  for (const id of ['editDetails', 'editPurchase', 'editStock', 'editCatalogue', 'deleteAsset'])
    assert.equal(ui.el(id).hidden, true, id);
  assert.equal(ui.el('assetLicense').textContent, '-');
  assert.equal(ui.el('assetThreshold').textContent, '-');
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
      attention: [
        { kind: 'stock', tone: 'danger', label: 'Over-allocated' },
        { kind: 'license', tone: 'danger', label: 'Licence expired' },
      ],
    }),
  });
  assert.deepEqual(
    [...ui.el('assetAlerts').querySelectorAll('.alert')].map((a) => [a.className, a.textContent]),
    [
      ['alert alert-danger py-2', 'Over-allocated: 2 units are assigned, more than the 1 held'],
      ['alert alert-danger py-2', 'Licence expired · Windows'],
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

// --- Editing on the asset's page ---------------------------------------------------

test('managers edit an asset’s details in its own card', async (t) => {
  const ui = await assetPage(t, {
    row: full({
      category_id: 'cat2',
      category_name: 'Hardware',
      subcategory_id: 'sub2',
      subcategory_name: 'Laptops',
      description: 'Staff laptops',
      owner_org_node_id: 'o1',
      location_id: 'loc1',
      vendor_id: 'v1',
    }),
  });
  assert.equal(ui.el('detailsForm').hidden, true);
  ui.el('editDetails').click();
  await settle(() => !ui.el('detailsForm').hidden);
  assert.equal(ui.el('detailsView').hidden, true);
  const value = (id) => ui.el(id).value;
  assert.deepEqual(
    [
      'editName',
      'editCategory',
      'editSubcategory',
      'editStatus',
      'editDescription',
      'editManufacturer',
      'editModel',
      'editEra',
      'editLicense',
      'editOwner',
      'editLocation',
      'editVendor',
    ].map(value),
    [
      'Laptops',
      'Hardware',
      'Laptops',
      'maintenance',
      'Staff laptops',
      'Lenovo',
      'T14',
      'Gen 3',
      'lic1',
      'o1',
      'loc1',
      'v1',
    ],
  );
  assert.deepEqual(
    [...ui.el('editOwner').options].map((o) => o.textContent),
    ['-', 'IT lead (role)', 'Facilities (team)'],
  );
  assert.equal(ui.el('editVendorField').hidden, false);
  // The subcategories offered follow the category typed.
  const offered = (id) => [...ui.el(id).options].map((o) => o.value);
  assert.deepEqual(offered('editCategoryOptions'), ['Data', 'Hardware']);
  assert.deepEqual(offered('editSubcategoryOptions'), ['Laptops', 'Phones']);
  ui.el('editCategory').value = 'data';
  ui.el('editCategory').dispatchEvent(new ui.window.Event('input', { bubbles: true }));
  assert.deepEqual(offered('editSubcategoryOptions'), ['Databases']);
  ui.el('editCategory').value = 'Cloud';
  ui.el('editCategory').dispatchEvent(new ui.window.Event('input', { bubbles: true }));
  assert.deepEqual(offered('editSubcategoryOptions'), []);
  ui.el('editSubcategory').value = 'Accounts';
  ui.el('editName').value = '  Staff laptops ';
  ui.el('editLicense').value = '';
  ui.el('editLocation').value = 'loc2';
  ui.submit('detailsForm');
  await ui.statusIs('Details saved.');
  assert.equal(ui.el('detailsForm').hidden, true);
  assert.equal(ui.el('detailsView').hidden, false);
  assert.deepEqual(ui.writes(), [
    {
      method: 'PATCH',
      url: `${base}?framework=A`,
      body: {
        asset: 'Staff laptops',
        category_name: 'Cloud',
        subcategory_name: 'Accounts',
        status: 'maintenance',
        description: 'Staff laptops',
        manufacturer: 'Lenovo',
        model: 'T14',
        era: 'Gen 3',
        license_id: null,
        owner_org_node_id: 'o1',
        location_id: 'loc2',
        vendor_id: 'v1',
      },
    },
  ]);
  // The register's lists are read once.
  ui.el('editDetails').click();
  await settle(() => !ui.el('detailsForm').hidden);
  assert.equal(ui.calls.filter((c) => c.url.startsWith('/api/v1/isms/meta')).length, 1);
  assert.equal(
    ui.calls.find((c) => c.url.startsWith('/api/v1/isms/meta')).url,
    '/api/v1/isms/meta?framework=A&section=assets',
  );
});

test('without the vendor register the details leave the vendor as it is', async (t) => {
  const meta = assetMeta();
  delete meta.vendors;
  const ui = await assetPage(t, { meta });
  ui.el('editDetails').click();
  await settle(() => !ui.el('detailsForm').hidden);
  assert.equal(ui.el('editVendorField').hidden, true);
  assert.equal(ui.el('editVendor').options.length, 1);
  ui.submit('detailsForm');
  await ui.statusIs('Details saved.');
  assert.equal('vendor_id' in ui.writes()[0].body, false);
});

test('purchase and stock are edited in their own cards', async (t) => {
  const ui = await assetPage(t);
  ui.el('editPurchase').click();
  await settle(() => !ui.el('purchaseForm').hidden);
  assert.equal(ui.el('purchaseView').hidden, true);
  assert.deepEqual(
    [
      'editPurchasedFrom',
      'editPurchaseDate',
      'editPurchaseReference',
      'editPurchaseCost',
      'editPurchaseCurrency',
      'editWarranty',
    ].map((id) => ui.el(id).value),
    ['Shop', '2024-01-02', 'PO-1', '999.00', 'AUD', '2025-01-02'],
  );
  // Opening another card closes this one.
  ui.el('editStock').click();
  await settle(() => !ui.el('stockForm').hidden);
  assert.equal(ui.el('purchaseForm').hidden, true);
  assert.equal(ui.el('purchaseView').hidden, false);
  assert.deepEqual(
    ['editQuantity', 'editThreshold'].map((id) => ui.el(id).value),
    ['3', '1'],
  );
  ui.el('editQuantity').value = '';
  ui.submit('stockForm');
  await ui.statusIs('Set the quantity held before a low-stock threshold.');
  assert.deepEqual(ui.writes(), []);
  ui.el('editQuantity').value = '5';
  ui.submit('stockForm');
  await ui.statusIs('Stock saved.');
  ui.el('editPurchase').click();
  await settle(() => !ui.el('purchaseForm').hidden);
  ui.el('editPurchaseCost').value = ' ';
  ui.el('editPurchaseCurrency').value = ' eur ';
  ui.el('editPurchaseDate').value = '';
  ui.el('editWarranty').value = '';
  ui.submit('purchaseForm');
  await ui.statusIs('Purchase and warranty saved.');
  assert.deepEqual(
    ui.writes().map((w) => w.body),
    [
      { quantity: 5, low_stock_threshold: 1 },
      {
        purchased_from: 'Shop',
        purchase_date: null,
        purchase_reference: 'PO-1',
        purchase_cost: null,
        purchase_currency: 'EUR',
        warranty_expires_on: null,
      },
    ],
  );
  // Cancel closes a card without sending anything.
  ui.el('editStock').click();
  await settle(() => !ui.el('stockForm').hidden);
  ui.el('stockForm').querySelector('[data-cancel-editor]').click();
  assert.equal(ui.el('stockForm').hidden, true);
  assert.equal(ui.writes().length, 2);
});

test('an asset not counted in stock edits blank stock fields', async (t) => {
  const ui = await assetPage(t, {
    row: assetDetail('x1', 'Laptops', { purchase_date: null, warranty_expires_on: null }),
  });
  ui.el('editStock').click();
  await settle(() => !ui.el('stockForm').hidden);
  assert.deepEqual(
    ['editQuantity', 'editThreshold'].map((id) => ui.el(id).value),
    ['', ''],
  );
  ui.submit('stockForm');
  await ui.statusIs('Stock saved.');
  ui.el('editPurchase').click();
  await settle(() => !ui.el('purchaseForm').hidden);
  assert.deepEqual(
    ['editPurchaseDate', 'editPurchaseCost', 'editWarranty'].map((id) => ui.el(id).value),
    ['', '', ''],
  );
  assert.deepEqual(ui.writes()[0].body, { quantity: null, low_stock_threshold: null });
});

test('controls and clauses are chosen from the framework’s catalogue', async (t) => {
  const ui = await assetPage(t, {
    row: full({
      controls: [{ id: 'c1', ref: 'A.5.9', title: 'Inventory' }],
      clauses: [],
    }),
  });
  ui.el('editCatalogue').click();
  await settle(() => !ui.el('catalogueForm').hidden);
  assert.equal(ui.el('catalogueView').hidden, true);
  // The catalogue's clause rows are left out of the controls.
  assert.deepEqual(
    [...ui.el('editControls').options].map((o) => [o.value, o.selected]),
    [
      ['c1', true],
      ['c2', false],
    ],
  );
  assert.equal(ui.el('editClausesField').hidden, false);
  ui.el('editControls').options[1].selected = true;
  ui.el('editClauses').options[0].selected = true;
  ui.submit('catalogueForm');
  await ui.statusIs('Controls and clauses saved.');
  assert.deepEqual(ui.writes()[0].body, { controls: ['c1', 'c2'], clauses: ['k1'] });

  // A framework without clauses hides them, unless the asset has some.
  const plain = await assetPage(t, { meta: assetMeta({ clauses: [] }) });
  plain.el('editCatalogue').click();
  await settle(() => !plain.el('catalogueForm').hidden);
  assert.equal(plain.el('editClausesField').hidden, true);
  const kept = await assetPage(t, {
    row: full({ clauses: [{ id: 'k7', ref: '9.2', title: 'Internal audit' }] }),
    meta: assetMeta({ clauses: [] }),
  });
  kept.el('editCatalogue').click();
  await settle(() => !kept.el('catalogueForm').hidden);
  assert.equal(kept.el('editClausesField').hidden, false);
  assert.deepEqual(
    [...kept.el('editClauses').options].map((o) => [o.value, o.selected]),
    [['k7', true]],
  );
});

test('a register that cannot be read, or a refused save, is said', async (t) => {
  const offline = await assetPage(t, { metaFail: true });
  offline.el('editDetails').click();
  await offline.statusIs('Could not load the asset register: Register offline');
  assert.equal(offline.el('detailsForm').hidden, true);
  const refused = await assetPage(t, {
    respond: (method) => (method === 'PATCH' ? new Error('Asset already exists') : undefined),
  });
  refused.el('editDetails').click();
  await settle(() => !refused.el('detailsForm').hidden);
  refused.submit('detailsForm');
  await refused.statusIs('Asset already exists');
  assert.equal(refused.el('detailsForm').hidden, false);
});

test('managers delete an asset and return to the matrix', async (t) => {
  const assigned = [];
  const location = {
    origin: 'https://keen.example',
    href: 'https://keen.example/isms-asset.html?framework=A&id=x1',
    search: '?framework=A&id=x1',
    assign: (u) => assigned.push(u),
  };
  const declined = await assetPage(t, { confirm: false, globals: { location } });
  declined.el('deleteAsset').click();
  await settle(() => declined.confirmations.length === 1);
  assert.equal(declined.confirmations[0].danger, true);
  assert.deepEqual(declined.writes(), []);
  const failed = await assetPage(t, {
    globals: { location },
    respond: (method) =>
      method === 'DELETE' ? new Error('Cannot delete an asset referenced by risks') : undefined,
  });
  failed.el('deleteAsset').click();
  await failed.statusIs('Cannot delete an asset referenced by risks');
  const ui = await assetPage(t, { globals: { location } });
  ui.el('deleteAsset').click();
  await settle(() => assigned.length === 1);
  assert.deepEqual(ui.writes(), [
    { method: 'DELETE', url: `${base}?framework=A`, body: undefined },
  ]);
  assert.deepEqual(assigned, ['/isms.html?tab=assets&framework=A']);
});
