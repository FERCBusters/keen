// Adding an asset one step at a time: what it is, its owner and place, its
// model, purchase and licence, its stock and first people, its controls and
// clauses, then a check before anything is saved.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';
import { category, clause, control, licence, orgNode } from './support/isms-register-fixture.mjs';

const hostile = '<img src=x onerror=alert(1)>';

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
      control('c1', 'A.5.9', 'Inventory'),
      control('c2', 'A.8.1'),
      { ...control('k9', '4.1'), type: 'clause' },
    ],
    clauses: [clause('k1', '4.1', 'Context')],
    ...fields,
  };
}

async function wizard(
  t,
  {
    me = { is_admin: true },
    meta = assetMeta(),
    metaFail = false,
    people = [
      { id: 'p1', name: hostile + 'Ada' },
      { id: 'p2', name: 'Bob' },
    ],
    peopleFail = false,
    created = (body) => ({ id: 'new1', name: body.asset }),
    assign,
  } = {},
) {
  const sent = [];
  const ui = await page(t, 'asset-wizard', {
    me,
    get: async (u) => {
      if (u.pathname === '/api/v1/isms/meta') {
        if (metaFail) throw new Error('Register offline');
        return structuredClone(meta);
      }
      if (u.pathname === '/api/v1/isms/people') {
        if (peopleFail) throw new Error('People offline');
        return { items: structuredClone(people) };
      }
      throw new Error('Unexpected GET ' + u);
    },
    post: async (u, body) => {
      sent.push({
        method: 'POST',
        url: u.pathname + u.search,
        body: JSON.parse(JSON.stringify(body)),
      });
      const answer = created(body);
      if (answer instanceof Error) throw answer;
      return answer;
    },
    put: async (u, body) => {
      sent.push({
        method: 'PUT',
        url: u.pathname + u.search,
        body: JSON.parse(JSON.stringify(body)),
      });
      const answer = assign?.(u);
      if (answer instanceof Error) throw answer;
      return {};
    },
  });
  await new Promise((r) => setTimeout(r, 20));
  const step = () =>
    [...ui.document.querySelectorAll('.risk-wizard-step')].find((s) => !s.hidden)?.dataset.step;
  const next = () =>
    ui.el('wizardForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  const statusIs = (text) => settle(() => ui.el('status').textContent === text);
  const fill = (values) => {
    for (const [id, value] of Object.entries(values)) {
      ui.el(id).value = value;
      ui.el(id).dispatchEvent(new ui.window.Event('input', { bubbles: true }));
    }
  };
  const review = () =>
    [...ui.el('reviewSummary').querySelectorAll('dt')].map((dt) => [
      dt.textContent,
      dt.nextElementSibling.querySelector('span').textContent,
    ]);
  return { ...ui, sent, step, next, statusIs, fill, review };
}

test('the wizard walks through each step and adds the asset with its first people', async (t) => {
  const ui = await wizard(t);
  await settle(() => ui.step() === 'what');
  const stepper = () =>
    [...ui.el('wizardSteps').querySelectorAll('button')].map((b) => [
      b.textContent,
      b.className.includes('btn-primary'),
      b.disabled,
    ]);
  assert.deepEqual(stepper(), [
    ['1. What it is', true, false],
    ['2. Owner and location', false, true],
    ['3. Model and purchase', false, true],
    ['4. Stock and people', false, true],
    ['5. Controls and clauses', false, true],
    ['6. Check and add', false, true],
  ]);
  assert.equal(ui.el('backStep').hidden, true);
  assert.equal(ui.el('skipStep').hidden, true);
  assert.equal(ui.el('nextStep').textContent, 'Next');
  assert.deepEqual(
    [...ui.el('assetCategoryOptions').options].map((o) => o.value),
    ['Data', 'Hardware'],
  );

  // Each answer the first step needs is asked for in turn.
  ui.next();
  await ui.statusIs('Give the asset a name.');
  assert.equal(ui.document.activeElement.id, 'assetName');
  ui.fill({ assetName: '  Staff laptops ' });
  assert.equal(ui.el('unsaved').hidden, false);
  ui.next();
  await ui.statusIs('Choose or type a category.');
  ui.fill({ assetCategory: 'hardware' });
  assert.deepEqual(
    [...ui.el('assetSubcategoryOptions').options].map((o) => o.value),
    ['Laptops', 'Phones'],
  );
  ui.next();
  await ui.statusIs('Choose or type a subcategory.');
  ui.fill({ assetSubcategory: 'Laptops', assetDescription: 'For staff' });
  ui.el('assetStatus').value = 'maintenance';
  ui.next();
  await settle(() => ui.step() === 'where');
  assert.equal(ui.el('status').style.display, 'none');
  assert.equal(ui.el('backStep').hidden, false);
  assert.equal(ui.el('skipStep').hidden, false);
  assert.deepEqual(
    [...ui.el('assetOwner').options].map((o) => o.textContent),
    ['-', 'IT lead (role)', 'Facilities (team)'],
  );
  assert.equal(ui.el('assetVendorField').hidden, false);
  ui.el('assetOwner').value = 'o1';
  ui.el('assetLocation').value = 'loc1';
  ui.el('assetVendor').value = 'v1';
  ui.next();
  await settle(() => ui.step() === 'purchase');
  ui.fill({
    assetManufacturer: 'Lenovo',
    assetModel: 'T14',
    assetEra: 'Gen 3',
    assetPurchasedFrom: 'Shop',
    assetPurchaseDate: '2024-05-06',
    assetPurchaseReference: 'INV-1',
    assetPurchaseCost: '1234.50',
    assetPurchaseCurrency: 'aud',
    assetWarranty: '2027-05-06',
  });
  ui.el('assetLicense').value = 'lic1';
  ui.next();
  await settle(() => ui.step() === 'stock');
  assert.equal(ui.el('assignPanel').hidden, false);
  assert.deepEqual(
    [...ui.el('assignPerson').options].map((o) => o.textContent),
    ['Choose a person', hostile + 'Ada', 'Bob'],
  );
  ui.fill({ assetQuantity: '3', assetThreshold: '1' });
  ui.el('addAssignment').click();
  await ui.statusIs('Choose a person to assign.');
  ui.el('assignPerson').value = 'p1';
  ui.el('assignUnits').value = '2';
  ui.el('addAssignment').click();
  // Choosing a person again changes their units.
  ui.el('assignPerson').value = 'p1';
  ui.el('assignUnits').value = '0';
  ui.el('addAssignment').click();
  ui.el('assignPerson').value = 'p2';
  ui.el('assignUnits').value = '3';
  ui.el('addAssignment').click();
  const listed = () =>
    [...ui.el('assignmentList').querySelectorAll('li span')].map((s) => s.textContent);
  assert.deepEqual(listed(), [hostile + 'Ada · 1 unit', 'Bob · 3 units']);
  assert.equal(ui.el('assignmentList').querySelector('img'), null);
  assert.equal(ui.el('assignPerson').value, '');
  assert.equal(ui.el('assignUnits').value, '1');
  ui.next();
  await ui.statusIs('4 units are assigned, more than the 3 held.');
  ui.el('assignmentList').querySelector('[data-remove-assignment="1"]').click();
  ui.el('assignmentList').click();
  assert.deepEqual(listed(), [hostile + 'Ada · 1 unit']);
  ui.next();
  await settle(() => ui.step() === 'links');
  // The catalogue's clause rows are left out of the controls.
  assert.deepEqual(
    [...ui.el('assetControls').options].map((o) => o.value),
    ['c1', 'c2'],
  );
  assert.equal(ui.el('assetClausesField').hidden, false);
  ui.el('assetControls').options[0].selected = true;
  ui.el('assetClauses').options[0].selected = true;
  ui.next();
  await settle(() => ui.step() === 'review');
  assert.equal(ui.el('nextStep').textContent, 'Add asset');
  assert.deepEqual(ui.review(), [
    ['Name', 'Staff laptops'],
    ['Category', 'hardware / Laptops'],
    ['Status', 'In maintenance'],
    ['Owner', 'IT lead (role)'],
    ['Location', 'Head office'],
    ['Vendor', 'Dell'],
    ['Model', 'Lenovo T14 Gen 3'],
    ['Purchase', 'Shop · 2024-05-06 · INV-1 · 1234.50 AUD'],
    ['Warranty ends', '2027-05-06'],
    ['Licence', 'Windows'],
    ['Stock', '3 held, warn at 1 left'],
    ['Assigned to', hostile + 'Ada (1)'],
    ['Controls', 'A.5.9 Inventory'],
    ['Clauses', '4.1 Context'],
  ]);
  assert.equal(ui.el('reviewSummary').querySelector('img'), null);
  // Change goes back to a step; the stepper returns to steps already seen.
  ui.el('reviewSummary').querySelector('[data-goto-step="where"]').click();
  assert.equal(ui.step(), 'where');
  // Later steps open only by answering the ones before them.
  assert.equal(ui.el('wizardSteps').querySelector('[data-goto-step="review"]').disabled, true);
  ui.el('backStep').click();
  assert.equal(ui.step(), 'what');
  for (const expected of ['where', 'purchase', 'stock', 'links', 'review']) {
    ui.next();
    await settle(() => ui.step() === expected);
  }
  ui.next();
  await settle(() => ui.step() === 'done');
  assert.deepEqual(ui.sent, [
    {
      method: 'POST',
      url: '/api/v1/isms/assets?framework=A',
      body: {
        asset: 'Staff laptops',
        category_name: 'hardware',
        subcategory_name: 'Laptops',
        status: 'maintenance',
        description: 'For staff',
        owner_org_node_id: 'o1',
        location_id: 'loc1',
        manufacturer: 'Lenovo',
        model: 'T14',
        era: 'Gen 3',
        purchased_from: 'Shop',
        purchase_date: '2024-05-06',
        purchase_reference: 'INV-1',
        purchase_cost: '1234.50',
        purchase_currency: 'AUD',
        warranty_expires_on: '2027-05-06',
        quantity: 3,
        low_stock_threshold: 1,
        controls: ['c1'],
        clauses: ['k1'],
        vendor_id: 'v1',
        license_id: 'lic1',
      },
    },
    {
      method: 'PUT',
      url: '/api/v1/isms/assets/new1/assignments/p1?framework=A',
      body: { quantity: 1 },
    },
  ]);
  assert.equal(ui.el('wizardSteps').hidden, true);
  assert.equal(ui.el('wizardFooter').hidden, true);
  assert.equal(ui.el('unsaved').hidden, true);
  assert.equal(ui.el('status').style.display, 'none');
  assert.equal(ui.el('doneTitle').textContent, 'Staff laptops is in the register');
  assert.deepEqual(
    [...ui.el('doneActions').querySelectorAll('a')].map((a) => [
      a.textContent,
      a.getAttribute('href'),
    ]),
    [
      ['Open the asset', '/isms-asset.html?id=new1&framework=A'],
      ['Add another asset', '/asset-wizard.html?framework=A'],
      ['Back to the asset matrix', '/isms.html?tab=assets&framework=A'],
    ],
  );
});

test('a new category and licence, skipped steps and an asset not counted in stock', async (t) => {
  const meta = assetMeta({ clauses: [] });
  delete meta.vendors;
  const ui = await wizard(t, { meta });
  await settle(() => ui.step() === 'what');
  ui.fill({ assetName: 'Jira', assetCategory: 'Cloud', assetSubcategory: 'Subscriptions' });
  assert.deepEqual([...ui.el('assetSubcategoryOptions').options], []);
  ui.next();
  await settle(() => ui.step() === 'where');
  assert.equal(ui.el('assetVendorField').hidden, true);
  ui.el('skipStep').click();
  assert.equal(ui.step(), 'purchase');
  ui.fill({ assetNewLicense: ' Atlassian Cloud ' });
  ui.el('assetLicense').value = 'lic2';
  ui.next();
  await settle(() => ui.step() === 'stock');
  // A threshold needs a quantity to count down from.
  ui.fill({ assetThreshold: '2' });
  ui.next();
  await ui.statusIs('Set the quantity held before a low-stock threshold.');
  assert.equal(ui.document.activeElement.id, 'assetThreshold');
  ui.fill({ assetThreshold: '' });
  ui.el('skipStep').click();
  assert.equal(ui.step(), 'links');
  assert.equal(ui.el('assetClausesField').hidden, true);
  ui.el('skipStep').click();
  assert.equal(ui.step(), 'review');
  assert.equal(ui.el('skipStep').hidden, true);
  assert.deepEqual(ui.review(), [
    ['Name', 'Jira'],
    ['Category', 'Cloud / Subscriptions (new)'],
    ['Status', 'Active'],
    ['Owner', 'No owner yet'],
    ['Location', '-'],
    ['Model', '-'],
    ['Purchase', '-'],
    ['Warranty ends', '-'],
    ['Licence', 'Atlassian Cloud (new)'],
    ['Stock', 'Not counted'],
    ['Assigned to', 'Nobody yet'],
    ['Controls', 'None yet'],
  ]);
  ui.next();
  await settle(() => ui.step() === 'done');
  const [created] = ui.sent;
  assert.equal(created.body.license_name, 'Atlassian Cloud');
  assert.equal('license_id' in created.body, false);
  assert.equal('vendor_id' in created.body, false);
  assert.deepEqual(
    [
      created.body.owner_org_node_id,
      created.body.purchase_cost,
      created.body.purchase_date,
      created.body.quantity,
      created.body.low_stock_threshold,
    ],
    [null, null, null, null, null],
  );
  assert.equal(ui.sent.length, 1);
  // Without a licence chosen or named, the asset names none.
  const plain = await wizard(t);
  await settle(() => plain.step() === 'what');
  plain.fill({ assetName: 'Desk', assetCategory: 'Data', assetSubcategory: 'Databases' });
  for (const expected of ['where', 'purchase', 'stock', 'links', 'review']) {
    plain.next();
    await settle(() => plain.step() === expected);
  }
  assert.deepEqual(plain.review()[9], ['Licence', '-']);
  plain.next();
  await settle(() => plain.step() === 'done');
  assert.equal(plain.sent[0].body.license_id, null);
});

test('a refused asset says why, and a refused assignment is said once the asset is added', async (t) => {
  let refuse = true;
  const ui = await wizard(t, {
    created: (body) =>
      refuse ? new Error('Asset already exists') : { id: 'new2', name: body.asset },
    assign: (u) => (u.pathname.includes('/p2') ? new Error('Bob has 0 of 1 unit left') : undefined),
  });
  await settle(() => ui.step() === 'what');
  ui.fill({ assetName: 'Phone', assetCategory: 'Hardware', assetSubcategory: 'Phones' });
  for (const expected of ['where', 'purchase', 'stock']) {
    ui.next();
    await settle(() => ui.step() === expected);
  }
  ui.fill({ assetQuantity: '5' });
  for (const person of ['p1', 'p2']) {
    ui.el('assignPerson').value = person;
    ui.el('addAssignment').click();
  }
  for (const expected of ['links', 'review']) {
    ui.next();
    await settle(() => ui.step() === expected);
  }
  assert.deepEqual(
    ui.review().find(([label]) => label === 'Stock'),
    ['Stock', '5 held'],
  );
  ui.next();
  await ui.statusIs('Could not add the asset: Asset already exists');
  assert.equal(ui.step(), 'review');
  assert.equal(ui.el('nextStep').disabled, false);
  refuse = false;
  ui.next();
  await settle(() => ui.step() === 'done');
  assert.equal(
    ui.el('status').textContent,
    'The asset was added, but not every assignment: Bob: Bob has 0 of 1 unit left',
  );
  assert.deepEqual(
    ui.sent.filter((s) => s.method === 'PUT').map((s) => s.url),
    [
      '/api/v1/isms/assets/new2/assignments/p1?framework=A',
      '/api/v1/isms/assets/new2/assignments/p2?framework=A',
    ],
  );
});

test('readers, a register that cannot be read and the people register', async (t) => {
  const reader = await wizard(t, { me: { can_view_isms: true } });
  await reader.statusIs('You need permission to manage the ISMS to add an asset.');
  assert.equal(reader.el('wizardForm').hidden, true);
  assert.equal(reader.el('wizardSteps').hidden, true);
  assert.equal(
    reader.calls.some((c) => c.url.startsWith('/api/v1/isms/')),
    false,
  );
  const offline = await wizard(t, { metaFail: true });
  await offline.statusIs('Could not load the asset register: Register offline');
  assert.equal(offline.el('wizardForm').hidden, true);
  const noPeople = await wizard(t, { peopleFail: true });
  await settle(() => noPeople.step() === 'what');
  assert.equal(noPeople.el('status').textContent, 'Could not list people: People offline');
  assert.deepEqual(
    [...noPeople.el('assignPerson').options].map((o) => o.textContent),
    ['Choose a person'],
  );
  // Without the People register there is nobody to assign.
  const off = await wizard(t, { me: { is_admin: true, features: { enabled: { people: false } } } });
  await settle(() => off.step() === 'what');
  assert.equal(off.el('assignPanel').hidden, true);
  assert.equal(
    off.calls.some((c) => c.url === '/api/v1/isms/people'),
    false,
  );
  off.fill({ assetName: 'Kiosk', assetCategory: 'Data', assetSubcategory: 'Databases' });
  for (const expected of ['where', 'purchase', 'stock', 'links', 'review']) {
    off.next();
    await settle(() => off.step() === expected);
  }
  assert.equal(
    off.review().some(([label]) => label === 'Assigned to'),
    false,
  );
});
