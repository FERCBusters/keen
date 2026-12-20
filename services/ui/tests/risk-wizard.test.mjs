// The risk wizard: one guided path through method, subject, who it affects,
// description, rating, controls, clauses and review, creating the asset, people and
// vendors it needs along the way; editing an existing risk; the PESTLE(E) path; and the
// hand-off from the Mitigator.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';
import { SIGNED_IN, accountEntry, accountValue } from './support/account-storage.mjs';

const plain = (v) => JSON.parse(JSON.stringify(v));

const categories = [
  { id: 'cat1', name: 'Information', subcategories: [{ id: 'sub1', name: 'Databases' }] },
  { id: 'cat2', name: 'People', subcategories: [{ id: 'sub2', name: 'Staff' }] },
];
const assets = [
  {
    id: 'a1',
    name: 'Payroll DB',
    category: { name: 'Information' },
    subcategory: { name: 'Databases' },
  },
  { id: 'a2', name: '<b>Laptops</b>', category: { name: 'Hardware' } },
];
const users = {
  items: [{ id: 'u1', username: 'dana' }],
  roles: [{ id: 'role1', name: 'Security lead' }],
};
const controls = [
  { id: 'c1', ref: 'A.5.1', title: 'Policies for information security' },
  { id: 'c2', ref: 'A.8.13', title: 'Information backup', in_scope: false },
  // The controls catalogue also holds a row for each clause; the control step
  // leaves it out, as clauses have a step of their own.
  { id: 'x612', ref: '6.1.2', title: 'Risk assessment', type: 'clause' },
];
const library = [
  {
    id: 'tpl1',
    name: 'Ransomware',
    method: 'risk',
    risk_types: ['Availability'],
    threat_summary: 'Ransomware encrypts the data',
    treatment_guidance: 'Keep offline backups',
    suggested_assessment: {
      asset: 'Payroll DB',
      inherent_likelihood: 4,
      inherent_impact: 5,
      residual_likelihood: 2,
      residual_impact: 3,
      keen_af_control_refs: ['BC-1'],
    },
  },
  {
    id: 'tpl2',
    name: 'Privacy law change',
    method: 'pestle',
    pestle_type: 'Legal',
    lens: 'External',
    risk_types: [],
    threat_summary: 'New retention duties',
    treatment_guidance: 'Regulator guidance is due',
    suggested_assessment: {},
  },
];
// The people, vendors and assets /api/v1/affected/options lists.
const affectedOptions = {
  people: [{ kind: 'person', id: 'p1', label: 'Dana <b>Lee</b>', detail: 'DPO' }],
  vendors: [{ kind: 'vendor', id: 'v1', label: 'CloudCo', detail: 'Hosting' }],
  assets: [{ kind: 'asset', id: 'a1', label: 'Payroll DB', detail: 'Information › Databases' }],
  can_add: { person: true, vendor: true },
};
const pestleMeta = {
  types: ['Political', 'Legal'],
  lenses: ['Internal', 'External'],
  relevance_levels: [
    { code: 'high', label: '1 High' },
    { code: 'low', label: '3 Low' },
    { code: 'na', label: 'Not applicable' },
  ],
};
const existingRisk = {
  id: 'r1',
  title: 'Payroll held to ransom',
  display: 'Payroll held to ransom',
  asset_id: 'a1',
  asset: 'Payroll DB',
  threat_summary: 'Ransomware encrypts the payroll database',
  note: 'Seen at a peer organisation',
  risk_types: ['Availability'],
  affected: [
    {
      kind: 'person',
      id: 'p1',
      label: 'Dana <b>Lee</b>',
      detail: 'DPO',
      href: '/person.html?id=p1',
    },
  ],
  register_likelihood: 3,
  register_impact: 4,
  register_residual_likelihood: 2,
  register_residual_impact: 2,
  risk_owner: { id: 'role1', type: 'role', name: 'Security lead' },
  treatment_strategy: 'mitigate',
  treatment_status: 'in_progress',
  treatment_due_at: '2026-12-01',
  treatment_plan: 'Restore drills',
  controls: [{ id: 'c2', ref: 'A.8.13' }],
  clauses: [{ id: 'cl1', ref: '6.1.2' }],
};

function memoryStorage(initial = {}) {
  const data = { ...initial };
  return {
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => (data[k] = String(v)),
    removeItem: (k) => delete data[k],
    data,
  };
}

async function wizard(t, options = {}) {
  const state = { posted: [], patched: [], gets: [] };
  const ui = await page(t, 'risk-wizard', {
    query: options.query || '',
    me: options.me || { is_admin: true, user_id: SIGNED_IN },
    globals: { sessionStorage: options.storage || memoryStorage(), ...(options.globals || {}) },
    get: async (u) => {
      const p = u.pathname;
      state.gets.push(p + u.search);
      if (p === '/api/v1/risks/categories') return { items: categories };
      if (p === '/api/v1/risks/assets') return { items: options.assets ?? assets };
      if (p === '/api/v1/risks/users') return users;
      if (p === '/api/v1/controls') return { items: controls };
      if (p === '/api/v1/risks/library') return { items: library };
      if (p === '/api/v1/affected/options') {
        if (options.affectedFail) throw new Error('Registers offline');
        return structuredClone(options.affectedOptions ?? affectedOptions);
      }
      if (p === '/api/v1/risks/register/heatmap') {
        if (options.registerFail) throw new Error('offline');
        return {
          inherent: [],
          residual: [],
          thresholds: { low_max: 4, moderate_max: 9, high_max: 16 },
        };
      }
      if (p === '/api/v1/pestle/meta') return pestleMeta;
      if (p === '/api/v1/clauses') {
        if (options.clausesFail) throw new Error('Clauses offline');
        return { items: [{ id: 'cl1', ref: '6.1.2', title: 'Risk assessment' }] };
      }
      if (p === '/api/v1/risks/r1') {
        if (options.riskFail) throw new Error('Risk gone');
        return existingRisk;
      }
      throw new Error('Unexpected GET ' + u);
    },
    post: async (u, b) => {
      state.posted.push({ path: u.pathname, body: plain(b) });
      if (options.postFail) throw new Error('Rejected');
      if (u.pathname === '/api/v1/pestle/items') return { id: 'pi-new' };
      return { id: 'new1' };
    },
    patch: async (u, b) => {
      state.patched.push({ path: u.pathname, body: plain(b) });
      return { id: 'r1' };
    },
  });
  await settle(
    () =>
      ui.el('methodChoices').querySelector('input') ||
      ui.el('status').textContent ||
      !ui.el('wizardForm').hidden === false,
  );
  return { ui, state };
}

const next = (ui) =>
  ui.el('wizardForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
const visibleStep = (ui) =>
  [...ui.document.querySelectorAll('.risk-wizard-step')].find((s) => !s.hidden)?.dataset.step;
const input = (ui, id, value, type = 'input') => {
  ui.el(id).value = value;
  ui.el(id).dispatchEvent(new ui.window.Event(type, { bubbles: true }));
};
const check = (ui, selector, checked = true) => {
  const box = ui.document.querySelector(selector);
  box.checked = checked;
  box.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
};
// The control and clause steps are multiple selects, which the design system
// presents as its picker; a test chooses as the picker would, by selecting the
// option and reporting the change.
const linkList = (ui, kind) => ui.el(kind === 'control' ? 'controlList' : 'clauseList');
const link = (ui, kind, id) => [...linkList(ui, kind).options].find((o) => o.value === id);
const pick = (ui, kind, id, on = true, level) => {
  link(ui, kind, id).selected = on;
  if (level) link(ui, kind, id).dataset.extra = level;
  linkList(ui, kind).dispatchEvent(new ui.window.Event('change', { bubbles: true }));
};
const picked = (ui, kind) => [...linkList(ui, kind).selectedOptions].map((o) => o.value);
const levelsOffered = (ui, kind) => JSON.parse(linkList(ui, kind).dataset.pickerExtra || 'null');
const tick = () => new Promise((r) => setTimeout(r, 5));
// The affected picker waits for typing to pause before it searches.
const pause = () => new Promise((r) => setTimeout(r, 140));
const chosenAffected = (ui) =>
  [...ui.el('affectedChosen').querySelectorAll('.badge')].map((b) => b.textContent);
const reviewText = (ui) =>
  [...ui.el('reviewSummary').querySelectorAll('dt, dd > span')]
    .map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    .join(' ');

test('the wizard walks a simple risk from method to saved, adding the asset and a vendor it needs', async (t) => {
  const { ui, state } = await wizard(t);
  assert.equal(visibleStep(ui), 'method');
  assert.deepEqual(
    [...ui.el('methodChoices').querySelectorAll('input')].map((i) => i.value),
    ['general', 'cia', 'pestle'],
  );
  assert.equal(ui.el('stepHint').textContent, 'Step 1 of 8');
  // Risk templates only, until PESTLE(E) is chosen.
  assert.match(ui.el('templateList').textContent, /Ransomware/);
  assert.doesNotMatch(ui.el('templateList').textContent, /Privacy law change/);
  assert.equal(ui.el('wizardBreadcrumb').getAttribute('href'), '/risks.html?framework=A');

  next(ui);
  assert.equal(visibleStep(ui), 'subject');
  assert.equal(ui.el('skipStep').hidden, true);
  assert.equal(ui.el('assetList').querySelector('b'), null);
  assert.match(ui.el('assetList').textContent, /<b>Laptops<\/b>/);
  // Nothing chosen: the wizard explains what it needs.
  next(ui);
  assert.equal(visibleStep(ui), 'subject');
  assert.match(ui.el('status').textContent, /Pick an asset, or type a name/);
  input(ui, 'assetSearch', 'HR portal');
  await tick();
  assert.equal(ui.el('newAssetPanel').hidden, false);
  assert.equal(ui.el('newAssetName').textContent, 'HR portal');
  next(ui);
  assert.match(ui.el('status').textContent, /Say what kind of asset it is/);
  input(ui, 'newAssetCategory', 'Information');
  assert.deepEqual(
    [...ui.el('assetSubcategoryOptions').options].map((o) => o.value),
    ['Databases'],
  );
  next(ui);
  assert.match(ui.el('status').textContent, /Add a subcategory too/);
  input(ui, 'newAssetSubcategory', 'Web apps');
  assert.match(
    ui.el('selectedAssetSummary').textContent,
    /A new asset HR portal will be added under Information › Web apps/,
  );
  next(ui);

  assert.equal(visibleStep(ui), 'parties');
  assert.equal(ui.el('skipStep').hidden, false);
  assert.equal(ui.el('affectedList').querySelector('b'), null);
  assert.equal(ui.el('affectedList').querySelectorAll('[data-affected]').length, 3);
  check(ui, '[data-affected="vendor:v1"]');
  assert.deepEqual(chosenAffected(ui), ['CloudCo']);
  input(ui, 'affectedSearch', 'Fair Work Ombudsman');
  await pause();
  assert.equal(ui.el('affectedList').querySelectorAll('[data-affected]').length, 0);
  assert.equal(ui.el('affectedAddPanel').hidden, false);
  ui.el('affectedAddPanel').querySelector('[data-add-affected="new_vendor"]').click();
  assert.deepEqual(chosenAffected(ui), ['CloudCo', 'Fair Work Ombudsmannew vendor / 3rd party']);
  // Removing a chip and re-ticking keeps the list consistent.
  ui.el('affectedChosen').querySelector('[data-remove-affected="vendor:v1"]').click();
  assert.deepEqual(chosenAffected(ui), ['Fair Work Ombudsmannew vendor / 3rd party']);
  check(ui, '[data-affected="person:p1"]');
  next(ui);

  assert.equal(visibleStep(ui), 'describe');
  assert.equal(ui.document.querySelector('[data-method-only="cia"]').hidden, true);
  next(ui);
  assert.match(ui.el('status').textContent, /Give the risk a short name/);
  ui.el('riskTitle').value = 'HR portal credentials phished';
  ui.el('riskDescription').value = 'Staff logins are stolen and payslips changed.';
  ui.el('riskNote').value = 'Raised by payroll';
  next(ui);

  assert.equal(visibleStep(ui), 'rate');
  assert.equal(ui.document.querySelector('[data-score="inherent"]').textContent, '1');
  input(ui, 'inherent-likelihood', '4');
  input(ui, 'inherent-impact', '5');
  assert.equal(ui.document.querySelector('[data-score="inherent"]').textContent, '20');
  assert.equal(ui.document.querySelector('[data-severity="inherent"]').textContent, 'Critical');
  assert.match(
    ui.document.querySelector('[data-scale-word="inherent-likelihood"]').textContent,
    /Likely/i,
  );
  input(ui, 'residual-likelihood', '2');
  input(ui, 'residual-impact', '3');
  assert.equal(ui.document.querySelector('[data-severity="residual"]').textContent, 'Moderate');
  assert.deepEqual(
    [...ui.el('riskOwner').options].map((o) => o.value),
    ['', 'user:u1', 'role:role1'],
  );
  ui.el('riskOwner').value = 'user:u1';
  ui.el('treatmentStrategy').value = 'mitigate';
  ui.el('treatmentStatus').value = 'in_progress';
  ui.el('treatmentDue').value = '2027-01-31';
  ui.el('treatmentPlan').value = 'Turn on MFA';
  next(ui);

  assert.equal(visibleStep(ui), 'controls');
  assert.equal(ui.el('controlsFramework').textContent, 'A');
  assert.equal(ui.el('controlList').multiple, true);
  assert.ok(![...ui.el('controlList').options].some((o) => o.value === 'x612'));
  assert.ok([...ui.el('controlList').options].some((o) => o.dataset.badge === 'out of scope'));
  pick(ui, 'control', 'c1');
  assert.equal(picked(ui, 'control').length, 1);
  // A register risk links controls plainly, with no relevance to choose.
  assert.equal(levelsOffered(ui, 'control'), null);
  assert.equal(
    ui.document.querySelector('[data-links-intro="controls"]:not([hidden])').dataset.linksFor,
    'risk',
  );
  next(ui);

  assert.equal(visibleStep(ui), 'clauses');
  assert.equal(ui.el('clausesFramework').textContent, 'A');
  assert.equal(ui.el('skipStep').hidden, false);
  assert.equal(levelsOffered(ui, 'clause'), null);
  pick(ui, 'clause', 'cl1');
  assert.equal(picked(ui, 'clause').length, 1);
  next(ui);

  assert.equal(visibleStep(ui), 'review');
  const review = reviewText(ui);
  assert.match(review, /Kind of risk Simple risk/);
  assert.match(review, /Asset HR portal new Information › Web apps/);
  assert.match(review, /Affects Fair Work Ombudsman new, Dana <b>Lee<\/b>/);
  assert.match(review, /Today 20 \(Critical\), after controls 6 \(Moderate\)/);
  assert.match(review, /Owner dana/);
  assert.match(review, /Treatment Mitigate \(In progress, due 2027-01-31\)/);
  assert.match(review, /Controls A\.5\.1/);
  assert.match(review, /Clauses 6\.1\.2/);
  assert.match(review, /Notes Raised by payroll/);
  assert.equal(ui.el('reviewSummary').querySelector('b'), null);
  assert.match(ui.el('nextStep').textContent, /Create risk/);
  // "Change" jumps back to a step and forward again through the stepper.
  ui.el('reviewSummary').querySelector('[data-goto-step="describe"]').click();
  assert.equal(visibleStep(ui), 'describe');
  assert.equal(ui.el('riskTitle').value, 'HR portal credentials phished');
  ui.el('wizardSteps').querySelector('[data-goto-step="method"]').click();
  assert.equal(visibleStep(ui), 'method');
  for (let i = 0; i < 7; i += 1) next(ui);
  assert.equal(visibleStep(ui), 'review');

  next(ui);
  await settle(() => state.posted.length === 1);
  assert.deepEqual(state.posted[0], {
    path: '/api/v1/risks',
    body: {
      framework: 'A',
      title: 'HR portal credentials phished',
      threat_summary: 'Staff logins are stolen and payslips changed.',
      note: 'Raised by payroll',
      risk_types: [],
      register_likelihood: 4,
      register_impact: 5,
      register_residual_likelihood: 2,
      register_residual_impact: 3,
      treatment_strategy: 'mitigate',
      treatment_status: 'in_progress',
      treatment_plan: 'Turn on MFA',
      treatment_due_at: '2027-01-31',
      controls: ['c1'],
      clauses: ['cl1'],
      affected: [{ new_vendor: 'Fair Work Ombudsman' }, { person_id: 'p1' }],
      asset_name: 'HR portal',
      category_id: 'cat1',
      subcategory_name: 'Web apps',
      risk_owner_user_id: 'u1',
      risk_owner_role_id: null,
    },
  });
  await settle(() => visibleStep(ui) === 'done');
  assert.equal(ui.el('doneTitle').textContent, 'Risk recorded');
  assert.match(
    ui.el('doneDetail').textContent,
    /Keen also added the asset “HR portal” and 1 new vendor \/ 3rd party for you/,
  );
  assert.equal(
    ui.el('doneActions').querySelector('a').getAttribute('href'),
    '/risk.html?id=new1&framework=A',
  );
  assert.equal(ui.el('wizardFooter').hidden, true);
});

test('a CIA risk needs at least one property, and a template fills the blanks', async (t) => {
  const { ui, state } = await wizard(t, { query: '&method=cia' });
  assert.equal(ui.document.querySelector('input[name="riskMethod"]:checked').value, 'cia');
  ui.el('templateList').querySelector('[data-template="tpl1"]').click();
  assert.match(ui.el('status').textContent, /Template loaded/);
  const chosen = ui.el('templateList').querySelector('[data-template="tpl1"]');
  assert.ok(chosen.classList.contains('active'));
  // The choice is announced as well as shown.
  assert.equal(chosen.getAttribute('aria-pressed'), 'true');
  next(ui);
  // The template's example asset matched an existing one.
  assert.match(ui.el('selectedAssetSummary').textContent, /Using existing asset Payroll DB/);
  next(ui);
  ui.el('skipStep').click();
  assert.equal(visibleStep(ui), 'describe');
  assert.equal(ui.document.querySelector('[data-method-only="cia"]').hidden, false);
  assert.equal(ui.el('riskTitle').value, 'Ransomware');
  assert.equal(ui.el('riskDescription').value, 'Ransomware encrypts the data');
  assert.equal(ui.el('riskNote').value, 'Keep offline backups');
  assert.equal(ui.document.querySelector('[data-cia="Availability"]').checked, true);
  check(ui, '[data-cia="Availability"]', false);
  next(ui);
  assert.match(
    ui.el('status').textContent,
    /Tick at least one of confidentiality, integrity or availability/,
  );
  check(ui, '[data-cia="Integrity"]');
  next(ui);
  assert.equal(visibleStep(ui), 'rate');
  assert.equal(ui.document.querySelector('[data-score="inherent"]').textContent, '20');
  assert.equal(ui.document.querySelector('[data-score="residual"]').textContent, '6');
  next(ui);
  assert.equal(visibleStep(ui), 'controls');
  assert.match(ui.el('suggestedControlsNote').textContent, /BC-1.*not enabled here/);
  ui.el('skipStep').click();
  assert.equal(visibleStep(ui), 'clauses');
  pick(ui, 'clause', 'cl1');
  // Skipping drops what was ticked.
  ui.el('skipStep').click();
  assert.match(ui.el('reviewSummary').textContent, /Template\s*Ransomware/);
  assert.match(ui.el('reviewSummary').textContent, /Security properties\s*Integrity/);
  next(ui);
  await settle(() => state.posted.length === 1);
  const body = state.posted[0].body;
  assert.deepEqual(body.risk_types, ['Integrity']);
  assert.equal(body.asset_id, 'a1');
  assert.equal(body.library_template_id, 'tpl1');
  assert.deepEqual(body.controls, []);
  assert.deepEqual(body.clauses, []);
  assert.deepEqual(body.affected, []);
  await settle(() => visibleStep(ui) === 'done');
  assert.equal(ui.el('doneDetail').textContent, 'Everything is in the register.');
});

test('a template can be deselected, and changing method clears a template of the other kind', async (t) => {
  const { ui } = await wizard(t, { query: '&template=tpl2' });
  // A PESTLE(E) template switches the wizard to the PESTLE(E) method.
  assert.equal(ui.document.querySelector('input[name="riskMethod"]:checked').value, 'pestle');
  assert.match(ui.el('templateList').textContent, /Privacy law change/);
  assert.equal(ui.el('stepHint').textContent, 'Step 1 of 6');
  const radio = ui.document.querySelector('input[name="riskMethod"][value="general"]');
  radio.checked = true;
  radio.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
  assert.equal(ui.el('templateList').querySelector('.active'), null);
  assert.equal(ui.el('stepHint').textContent, 'Step 1 of 8');
  ui.el('templateList').querySelector('[data-template="tpl1"]').click();
  ui.el('templateList').querySelector('[data-template="tpl1"]').click();
  assert.equal(ui.el('templateList').querySelector('.active'), null);
  assert.equal(ui.el('templateList').querySelector('[aria-pressed="true"]'), null);
  input(ui, 'templateSearch', 'zzz');
  await tick();
  assert.match(ui.el('templateList').textContent, /No risk templates match/);
  const missing = await wizard(t, { query: '&template=nope' });
  assert.match(missing.ui.el('status').textContent, /That template no longer exists/);
});

test('the PESTLE(E) path records an item with the controls and clauses it bears on', async (t) => {
  const { ui, state } = await wizard(t, { query: '&method=pestle' });
  next(ui);
  // A factor names who and what it affects too, a new person among them.
  assert.equal(visibleStep(ui), 'parties');
  check(ui, '[data-affected="asset:a1"]');
  input(ui, 'affectedSearch', 'Payroll officer');
  await pause();
  ui.el('affectedAddPanel').querySelector('[data-add-affected="new_person"]').click();
  next(ui);
  assert.equal(visibleStep(ui), 'describe');
  assert.equal(ui.el('riskTitle').closest('.col-12').hidden, true);
  next(ui);
  assert.match(ui.el('status').textContent, /Describe the item/);
  ui.el('riskDescription').value = 'Privacy law tightens retention';
  next(ui);
  assert.match(ui.el('status').textContent, /Choose which kind of influence/);
  const legal = ui.document.querySelector('input[name="pestleType"][value="Legal"]');
  legal.checked = true;
  legal.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
  assert.ok(legal.closest('label').classList.contains('btn-info'));
  ui.el('pestleLens').value = 'Internal';
  input(ui, 'pestleRelevance', 'low', 'change');
  ui.el('pestleRationale').value = 'Draft bill published';
  ui.el('riskNote').value = 'Watch the consultation';
  next(ui);
  // A factor has no likelihood or impact; it goes straight to what it bears on.
  assert.equal(visibleStep(ui), 'controls');
  assert.equal(
    ui.document.querySelector('[data-links-intro="controls"]:not([hidden])').dataset.linksFor,
    'pestle',
  );
  // Each chosen record carries a relevance: the picker offers every level but
  // "not applicable", and a newly chosen record starts at the factor's overall
  // relevance.
  assert.deepEqual(
    levelsOffered(ui, 'control').choices.map(([code]) => code),
    ['high', 'low'],
  );
  assert.equal(levelsOffered(ui, 'control').label, 'Relevance');
  assert.equal(levelsOffered(ui, 'control').default, 'low');
  pick(ui, 'control', 'c1');
  next(ui);
  assert.equal(visibleStep(ui), 'clauses');
  assert.equal(levelsOffered(ui, 'clause').default, 'low');
  pick(ui, 'clause', 'cl1', true, 'high');
  next(ui);
  assert.equal(visibleStep(ui), 'review');
  const review = reviewText(ui);
  assert.match(review, /Relevant controls A\.5\.1/);
  assert.match(review, /Affects Payroll DB, Payroll officer new/);
  assert.match(review, /Type and lens Legal · Internal/);
  assert.match(review, /Overall relevance 3 Low/);
  assert.match(review, /Relevant clauses 6\.1\.2/);
  assert.match(ui.el('nextStep').textContent, /Create PESTLE\(E\) item/);
  next(ui);
  await settle(() => state.patched.length === 2);
  assert.deepEqual(state.posted, [
    {
      path: '/api/v1/pestle/items',
      body: {
        framework: 'A',
        type: 'Legal',
        lens: 'Internal',
        item: 'Privacy law tightens retention',
        overall_relevance_code: 'low',
        rationale: 'Draft bill published\n\nWatch the consultation',
        affected: [{ asset_id: 'a1' }, { new_person: 'Payroll officer' }],
      },
    },
  ]);
  assert.deepEqual(state.patched, [
    {
      path: '/api/v1/pestle/items/pi-new/controls',
      body: { items: [{ control_id: 'c1', relevance_code: 'low' }] },
    },
    {
      path: '/api/v1/pestle/items/pi-new/clauses',
      body: { items: [{ clause_id: 'cl1', relevance_code: 'high' }] },
    },
  ]);
  assert.equal(ui.el('doneTitle').textContent, 'PESTLE(E) item recorded');
  assert.equal(ui.el('doneDetail').textContent, 'Keen also added 1 new person for you.');
  assert.equal(
    ui.el('doneActions').querySelector('a').getAttribute('href'),
    '/pestle_item.html?id=pi-new&tab=details&framework=A',
  );
  assert.match(
    ui.el('doneActions').querySelectorAll('a')[2].getAttribute('href'),
    /risks\.html\?tab=pestle&framework=A/,
  );
});

test('editing an existing risk starts at the subject with everything filled in and saves with PATCH', async (t) => {
  const { ui, state } = await wizard(t, { query: '&id=r1' });
  assert.equal(ui.el('wizardTitle').textContent, 'Edit risk');
  assert.match(ui.el('wizardIntro').textContent, /Payroll held to ransom/);
  assert.equal(visibleStep(ui), 'subject');
  assert.equal(ui.el('wizardSteps').querySelector('[data-goto-step="method"]'), null);
  assert.match(ui.el('selectedAssetSummary').textContent, /Using existing asset Payroll DB/);
  // Choosing another asset, then changing one's mind.
  ui.el('selectedAssetSummary').querySelector('#clearAsset').click();
  assert.equal(ui.el('selectedAssetSummary').hidden, true);
  ui.el('assetList').querySelector('[data-asset="a2"]').click();
  assert.match(ui.el('selectedAssetSummary').textContent, /<b>Laptops<\/b>/);
  assert.equal(ui.el('assetSearch').value, '<b>Laptops</b>');
  ui.el('selectedAssetSummary').querySelector('#clearAsset').click();
  ui.el('assetList').querySelector('[data-asset="a1"]').click();
  next(ui);
  assert.equal(ui.document.querySelector('[data-affected="person:p1"]').checked, true);
  next(ui);
  assert.equal(ui.el('riskTitle').value, 'Payroll held to ransom');
  assert.equal(ui.document.querySelector('[data-cia="Availability"]').checked, true);
  next(ui);
  assert.equal(ui.el('riskOwner').value, 'role:role1');
  assert.equal(ui.el('treatmentPlan').value, 'Restore drills');
  assert.equal(ui.document.querySelector('[data-score="inherent"]').textContent, '12');
  ui.el('backStep').click();
  assert.equal(visibleStep(ui), 'describe');
  next(ui);
  next(ui);
  assert.equal(link(ui, 'control', 'c2').selected, true);
  next(ui);
  assert.equal(visibleStep(ui), 'clauses');
  assert.equal(link(ui, 'clause', 'cl1').selected, true);
  next(ui);
  assert.match(ui.el('nextStep').textContent, /Save changes/);
  assert.match(ui.el('reviewSummary').textContent, /Owner\s*Security lead/);
  next(ui);
  await settle(() => state.patched.length === 1);
  assert.equal(state.patched[0].path, '/api/v1/risks/r1');
  const body = state.patched[0].body;
  assert.equal(body.asset_id, 'a1');
  assert.equal(body.title, 'Payroll held to ransom');
  assert.deepEqual(body.risk_types, ['Availability']);
  assert.deepEqual(body.affected, [{ person_id: 'p1' }]);
  assert.equal(body.risk_owner_role_id, 'role1');
  assert.equal(body.risk_owner_user_id, null);
  assert.deepEqual(body.controls, ['c2']);
  assert.deepEqual(body.clauses, ['cl1']);
  assert.equal('library_template_id' in body, false);
  await settle(() => visibleStep(ui) === 'done');
  assert.equal(ui.el('doneTitle').textContent, 'Risk updated');
  assert.equal(
    ui.el('doneActions').querySelector('a').getAttribute('href'),
    '/risk.html?id=r1&framework=A',
  );
});

test('a Mitigator draft pre-fills the wizard and pre-ticks its suggested controls', async (t) => {
  const storage = memoryStorage({
    ...accountEntry('riskWizardDraft', {
      method: 'general',
      risk_types: ['Confidentiality', 'Bogus'],
      title: 'Phishing of payroll staff',
      threat_summary: 'Attackers phish payroll staff for credentials',
      asset_name: 'Payroll DB',
      controls: ['c1', 'unknown'],
      affected: [
        { kind: 'vendor', id: 'v1', label: 'CloudCo', detail: 'Hosting' },
        // A record the draft names that the registers no longer hold is kept.
        { kind: 'asset', id: 'a9', label: 'Old CRM', detail: '' },
      ],
      mitigator_context: { query: 'phishing payroll' },
    }),
  });
  const { ui, state } = await wizard(t, { storage });
  assert.match(
    ui.el('status').textContent,
    /Mitigator's analysis has been carried into the wizard/,
  );
  assert.equal(storage.getItem('keen.riskWizardDraft'), null);
  // A CIA type in the draft turns a general draft into a CIA risk.
  assert.equal(ui.document.querySelector('input[name="riskMethod"]:checked').value, 'cia');
  next(ui);
  assert.match(ui.el('selectedAssetSummary').textContent, /Using existing asset Payroll DB/);
  next(ui);
  assert.deepEqual(chosenAffected(ui), ['CloudCo', 'Old CRM']);
  next(ui);
  assert.equal(ui.el('riskTitle').value, 'Phishing of payroll staff');
  assert.equal(ui.document.querySelector('[data-cia="Confidentiality"]').checked, true);
  next(ui);
  next(ui);
  assert.equal(link(ui, 'control', 'c1').selected, true);
  // The suggested control leads the list and is marked.
  assert.match(ui.el('controlList').options[0].textContent, /^A\.5\.1/);
  assert.equal(ui.el('controlList').options[0].dataset.badge, 'suggested');
  assert.match(ui.el('suggestedControlsNote').textContent, /The Mitigator suggested 1 control/);
  next(ui);
  next(ui);
  next(ui);
  await settle(() => state.posted.length === 1);
  const body = state.posted[0].body;
  assert.deepEqual(body.controls, ['c1']);
  assert.deepEqual(body.risk_types, ['Confidentiality']);
  assert.deepEqual(body.mitigator_context, { query: 'phishing payroll' });
  assert.deepEqual(body.affected, [{ vendor_id: 'v1' }, { asset_id: 'a9' }]);
});

test('a draft naming an unknown asset proposes it as new, with the category it suggested', async (t) => {
  const storage = memoryStorage({
    ...accountEntry('riskWizardDraft', {
      asset_name: 'Badge system',
      category_name: 'People',
      subcategory_name: 'Staff',
    }),
  });
  const { ui, state } = await wizard(t, { storage });
  next(ui);
  await tick();
  assert.equal(ui.el('assetSearch').value, 'Badge system');
  assert.equal(ui.el('newAssetCategory').value, 'People');
  next(ui);
  ui.el('skipStep').click();
  ui.el('riskTitle').value = 'Badge cloning';
  next(ui);
  next(ui);
  ui.el('skipStep').click();
  ui.el('skipStep').click();
  next(ui);
  await settle(() => state.posted.length === 1);
  assert.equal(state.posted[0].body.asset_name, 'Badge system');
  assert.equal(state.posted[0].body.category_id, 'cat2');
  assert.equal(state.posted[0].body.subcategory_id, 'sub2');
});

test('save failures keep the wizard on the review step and say why', async (t) => {
  const { ui, state } = await wizard(t, { postFail: true, assets: [] });
  next(ui);
  assert.match(ui.el('assetList').textContent, /No assets yet/);
  input(ui, 'assetSearch', 'Thing');
  await tick();
  input(ui, 'newAssetCategory', 'Information');
  input(ui, 'newAssetSubcategory', 'Databases');
  next(ui);
  ui.el('skipStep').click();
  ui.el('riskTitle').value = 'Thing breaks';
  next(ui);
  next(ui);
  ui.el('skipStep').click();
  ui.el('skipStep').click();
  next(ui);
  await settle(() => /Could not save: Rejected/.test(ui.el('status').textContent));
  assert.equal(visibleStep(ui), 'review');
  assert.equal(ui.el('nextStep').disabled, false);
  assert.equal(state.posted[0].body.subcategory_id, 'sub1');
});

test('load problems and permissions are explained', async (t) => {
  const { ui } = await wizard(t, { me: { can_view_risks: true } });
  assert.match(ui.el('status').textContent, /You need risk.manage permission/);
  assert.equal(ui.el('wizardForm').hidden, true);
  const gone = await wizard(t, { query: '&id=r1', riskFail: true });
  assert.match(gone.ui.el('status').textContent, /Could not start the risk wizard: Risk gone/);
  // Without the PESTLE(E) feature the method is not offered and its data is not fetched.
  const noPestle = await wizard(t, {
    me: { is_admin: true, features: { enabled: { pestle: false, mitigator: false } } },
    registerFail: true,
  });
  assert.deepEqual(
    [...noPestle.ui.el('methodChoices').querySelectorAll('input')].map((i) => i.value),
    ['general', 'cia'],
  );
  assert.equal(noPestle.ui.el('wizardMitigatorLink').hidden, true);
  assert.ok(!noPestle.state.gets.some((g) => g.startsWith('/api/v1/pestle')));
});

test('a template asset the register lacks is typed in as new, with a category of its own', async (t) => {
  const { ui, state } = await wizard(t, { assets: [assets[1]] });
  ui.el('templateList').querySelector('[data-template="tpl1"]').click();
  next(ui);
  assert.equal(visibleStep(ui), 'subject');
  // The template's example asset is offered as the name of a new asset.
  assert.equal(ui.el('assetSearch').value, 'Payroll DB');
  input(ui, 'assetSearch', 'Payroll DB');
  await tick();
  assert.equal(ui.el('newAssetPanel').hidden, false);
  input(ui, 'newAssetCategory', 'Facilities');
  input(ui, 'newAssetSubcategory', 'Server rooms');
  assert.match(
    ui.el('selectedAssetSummary').textContent,
    /A new asset Payroll DB will be added under Facilities › Server rooms/,
  );
  next(ui);
  ui.el('skipStep').click();
  next(ui);
  next(ui);
  assert.equal(visibleStep(ui), 'controls');
  pick(ui, 'control', 'c1');
  pick(ui, 'control', 'c2');
  assert.equal(picked(ui, 'control').length, 2);
  pick(ui, 'control', 'c2', false);
  assert.equal(picked(ui, 'control').length, 1);

  // Stepping back to the subject redraws it with the new asset still chosen.
  ui.document.querySelector('[data-goto-step="subject"]').click();
  assert.equal(visibleStep(ui), 'subject');
  assert.match(ui.el('selectedAssetSummary').textContent, /A new asset Payroll DB/);
  assert.equal(ui.el('assetList').querySelector('[data-asset="a1"]'), null);
  for (const step of ['parties', 'describe', 'rate', 'controls', 'clauses', 'review']) {
    next(ui);
    assert.equal(visibleStep(ui), step);
  }
  assert.match(reviewText(ui), /Controls A\.5\.1/);
  next(ui);
  await settle(() => state.posted.length === 1);
  const body = state.posted[0].body;
  assert.equal(body.asset_name, 'Payroll DB');
  assert.equal(body.category_name, 'Facilities');
  assert.equal('category_id' in body, false);
  assert.equal(body.subcategory_name, 'Server rooms');
  assert.deepEqual(body.controls, ['c1']);
});

test('a PESTLE(E) clause can be unticked, and a clause list that cannot load leaves the step out', async (t) => {
  const describe = (ui) => {
    next(ui);
    ui.el('skipStep').click();
    assert.equal(visibleStep(ui), 'describe');
    ui.el('riskDescription').value = 'Privacy law tightens retention';
    const legal = ui.document.querySelector('input[name="pestleType"][value="Legal"]');
    legal.checked = true;
    legal.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
    next(ui);
    assert.equal(visibleStep(ui), 'controls');
    next(ui);
  };
  const { ui } = await wizard(t, { query: '&method=pestle' });
  describe(ui);
  assert.equal(visibleStep(ui), 'clauses');
  pick(ui, 'clause', 'cl1');
  assert.deepEqual(picked(ui, 'clause'), ['cl1']);
  pick(ui, 'clause', 'cl1', false);
  next(ui);
  assert.equal(reviewText(ui).includes('Relevant clauses None yet'), true);

  // Without clauses there is nothing to link: the step and its review row are left out.
  const offline = await wizard(t, { query: '&method=pestle', clausesFail: true });
  assert.equal(offline.ui.el('stepHint').textContent, 'Step 1 of 5');
  describe(offline.ui);
  assert.equal(visibleStep(offline.ui), 'review');
  assert.doesNotMatch(reviewText(offline.ui), /Relevant clauses/);
  assert.match(reviewText(offline.ui), /Relevant controls None yet/);
});

test('a register risk in a framework without clauses saves no clause links', async (t) => {
  const { ui, state } = await wizard(t, { clausesFail: true });
  assert.equal(ui.el('stepHint').textContent, 'Step 1 of 7');
  next(ui);
  ui.el('assetList').querySelector('[data-asset="a1"]').click();
  next(ui);
  ui.el('skipStep').click();
  ui.el('riskTitle').value = 'Laptop theft';
  next(ui);
  next(ui);
  ui.el('skipStep').click();
  assert.equal(visibleStep(ui), 'review');
  assert.doesNotMatch(reviewText(ui), /Clauses/);
  next(ui);
  await settle(() => state.posted.length === 1);
  assert.equal('clauses' in state.posted[0].body, false);

  // Without the clauses feature none are fetched either.
  const off = await wizard(t, {
    me: { is_admin: true, features: { enabled: { clauses: false } } },
  });
  assert.equal(off.ui.el('stepHint').textContent, 'Step 1 of 7');
  assert.ok(!off.state.gets.some((g) => g.startsWith('/api/v1/clauses')));
});
