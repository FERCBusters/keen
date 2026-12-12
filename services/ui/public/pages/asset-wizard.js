// Add an asset one step at a time: what it is, who owns it and where it is,
// its model, purchase and licence, its stock and first people, and the
// controls and clauses it relates to. Nothing is saved until the last step,
// when the asset is created and then assigned to the people chosen. Later
// changes are made on the asset's own page.
import {
  apiGet,
  apiPost,
  apiPut,
  assetHref,
  errorText,
  getCurrentFramework,
  initNavbar,
  isoDateToDisplay,
  node,
  toast,
  unsavedGuard,
  withFramework,
} from '/app.js';
import { featureEnabled } from '/pages/feature-availability.js';
import {
  catalogueLabel,
  controlsOnly,
  fillCatalogueSelect,
  chosenIds,
} from '/pages/catalogue-options.js';
import {
  categoryNamed,
  fillCategoryLists,
  fillOptions,
  fillPlaces,
  numberOrNull,
  stockProblem,
} from '/pages/asset-fields.js';

const $ = (id) => document.getElementById(id);
const unsaved = unsavedGuard({ root: $('wizardForm'), hint: $('unsaved') });
$('wizardForm').addEventListener('submit', (ev) => ev.preventDefault());

const me = await initNavbar();
const framework = getCurrentFramework();
const fw = encodeURIComponent(framework);
const status = $('status');
const canManage = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
// Assets are assigned to People records while that register is on.
const canAssign = featureEnabled(me, 'people');

const STEPS = [
  ['what', 'What it is'],
  ['where', 'Owner and location'],
  ['purchase', 'Model and purchase'],
  ['stock', 'Stock and people'],
  ['links', 'Controls and clauses'],
  ['review', 'Check and add'],
];
const HINTS = {
  what: 'A name, a category and a subcategory are enough to begin.',
  where: 'An asset without an owner tells nobody when it needs attention.',
  purchase: 'You can add these later on the asset’s page.',
  stock: 'Leave the quantity blank for an asset not counted in stock.',
  links: 'You can link controls and clauses later, on the asset’s page.',
  review: '',
};
const SKIPPABLE = ['where', 'purchase', 'stock', 'links'];

let stepIndex = 0;
let meta = null;
let people = [];
const assignments = [];
let created = null;

function notify(message, kind = 'danger') {
  toast(status, message, kind);
}

// --- Steps -------------------------------------------------------------------

function currentStep() {
  return STEPS[stepIndex][0];
}

function renderStepper() {
  $('wizardSteps').replaceChildren(
    ...STEPS.map(([step, label], index) => {
      const tone =
        index === stepIndex
          ? 'btn-primary'
          : index < stepIndex
            ? 'btn-outline-success'
            : 'btn-outline-secondary';
      const button = node(
        'button',
        { class: `btn btn-sm ${tone}`, type: 'button', 'data-goto-step': step },
        `${index + 1}. ${label}`,
      );
      if (index === stepIndex) button.setAttribute('aria-current', 'step');
      button.disabled = index > stepIndex;
      return node('li', {}, button);
    }),
  );
}

function showStep(step) {
  for (const section of document.querySelectorAll('.risk-wizard-step'))
    section.hidden = section.dataset.step !== step;
  const done = step === 'done';
  $('wizardSteps').hidden = done;
  $('wizardFooter').hidden = done;
  $('backStep').hidden = stepIndex === 0;
  $('skipStep').hidden = !SKIPPABLE.includes(step);
  $('nextStep').replaceChildren(
    ...(step === 'review'
      ? [node('i', { class: 'bi bi-check2 me-1', 'aria-hidden': 'true' }), 'Add asset']
      : ['Next', node('i', { class: 'bi bi-arrow-right ms-1', 'aria-hidden': 'true' })]),
  );
  $('stepHint').textContent = HINTS[step] || '';
  if (!done) renderStepper();
  if (step === 'review') renderReview();
  const heading = document.querySelector(`.risk-wizard-step[data-step="${step}"] h2`);
  heading.setAttribute('tabindex', '-1');
  heading.focus();
}

function goTo(step) {
  stepIndex = STEPS.findIndex(([name]) => name === step);
  showStep(step);
}

// The first problem with the step's answers, as the field to fix and why.
function problemWith(step) {
  if (step === 'what') {
    if (!$('assetName').value.trim()) return ['assetName', 'Give the asset a name.'];
    if (!$('assetCategory').value.trim()) return ['assetCategory', 'Choose or type a category.'];
    if (!$('assetSubcategory').value.trim())
      return ['assetSubcategory', 'Choose or type a subcategory.'];
  }
  if (step === 'stock') {
    const quantity = numberOrNull($('assetQuantity').value);
    const problem = stockProblem(quantity, numberOrNull($('assetThreshold').value));
    if (problem) return ['assetThreshold', problem];
    const units = assignments.reduce((sum, entry) => sum + entry.quantity, 0);
    if (quantity !== null && units > quantity)
      return ['assetQuantity', `${units} units are assigned, more than the ${quantity} held.`];
  }
  return null;
}

async function next() {
  const step = currentStep();
  const problem = problemWith(step);
  if (problem) {
    notify(problem[1], 'warning');
    $(problem[0]).focus();
    return;
  }
  if (step === 'review') {
    await create();
    return;
  }
  status.style.display = 'none';
  goTo(STEPS[stepIndex + 1][0]);
}

// --- Choices -----------------------------------------------------------------

function fillChoices() {
  fillCategoryLists(
    meta,
    $('assetCategoryOptions'),
    $('assetSubcategoryOptions'),
    $('assetCategory').value,
  );
  fillPlaces(meta, {
    owner: $('assetOwner'),
    location: $('assetLocation'),
    vendor: $('assetVendor'),
    vendorField: $('assetVendorField'),
    license: $('assetLicense'),
  });
  fillCatalogueSelect($('assetControls'), controlsOnly(meta.controls));
  fillCatalogueSelect($('assetClauses'), meta.clauses);
  // Most frameworks have controls and no clauses.
  $('assetClausesField').hidden = !meta.clauses.length;
}

async function loadPeople() {
  $('assignPanel').hidden = !canAssign;
  if (!canAssign) return;
  try {
    people = (await apiGet('/api/v1/isms/people')).items;
  } catch (e) {
    notify(`Could not list people: ${errorText(e)}`, 'warning');
    people = [];
  }
  fillOptions($('assignPerson'), people, { blank: 'Choose a person' });
}

function renderAssignments() {
  $('assignmentList').replaceChildren(
    ...assignments.map((entry, index) =>
      node(
        'li',
        { class: 'list-group-item d-flex justify-content-between align-items-center' },
        node(
          'span',
          {},
          `${entry.person.name} · ${entry.quantity} unit${entry.quantity === 1 ? '' : 's'}`,
        ),
        node(
          'button',
          {
            class: 'btn btn-sm btn-outline-danger',
            type: 'button',
            'data-remove-assignment': String(index),
          },
          'Remove',
        ),
      ),
    ),
  );
}

$('addAssignment').addEventListener('click', () => {
  const person = people.find((p) => String(p.id) === $('assignPerson').value);
  if (!person) {
    notify('Choose a person to assign.', 'warning');
    return;
  }
  const quantity = Math.max(1, Math.trunc(Number($('assignUnits').value) || 1));
  const existing = assignments.find((entry) => entry.person.id === person.id);
  if (existing) existing.quantity = quantity;
  else assignments.push({ person, quantity });
  $('assignPerson').value = '';
  $('assignUnits').value = '1';
  status.style.display = 'none';
  renderAssignments();
});
$('assignmentList').addEventListener('click', (ev) => {
  const button = ev.target.closest('[data-remove-assignment]');
  if (!button) return;
  assignments.splice(Number(button.dataset.removeAssignment), 1);
  renderAssignments();
});

// --- Review and create -------------------------------------------------------

function chosenText(select) {
  return select.value ? select.selectedOptions[0].textContent : '';
}

function payload() {
  const text = (id) => $(id).value.trim();
  const body = {
    asset: text('assetName'),
    category_name: text('assetCategory'),
    subcategory_name: text('assetSubcategory'),
    status: $('assetStatus').value,
    description: $('assetDescription').value,
    owner_org_node_id: $('assetOwner').value || null,
    location_id: $('assetLocation').value || null,
    manufacturer: text('assetManufacturer'),
    model: text('assetModel'),
    era: text('assetEra'),
    purchased_from: text('assetPurchasedFrom'),
    purchase_date: $('assetPurchaseDate').value || null,
    purchase_reference: text('assetPurchaseReference'),
    purchase_cost: text('assetPurchaseCost') || null,
    purchase_currency: text('assetPurchaseCurrency').toUpperCase(),
    warranty_expires_on: $('assetWarranty').value || null,
    quantity: numberOrNull($('assetQuantity').value),
    low_stock_threshold: numberOrNull($('assetThreshold').value),
    controls: chosenIds($('assetControls')),
    clauses: chosenIds($('assetClauses')),
  };
  if (meta.vendors) body.vendor_id = $('assetVendor').value || null;
  // A new licence's name adds it; otherwise the licence chosen, if any.
  if (text('assetNewLicense')) body.license_name = text('assetNewLicense');
  else body.license_id = $('assetLicense').value || null;
  return body;
}

function catalogueSummary(select) {
  const ids = new Set(chosenIds(select));
  const records = [...controlsOnly(meta.controls), ...meta.clauses].filter((record) =>
    ids.has(String(record.id)),
  );
  return records.map(catalogueLabel).join(', ');
}

function renderReview() {
  const category = categoryNamed(meta, $('assetCategory').value);
  const model = [$('assetManufacturer').value, $('assetModel').value, $('assetEra').value]
    .map((part) => part.trim())
    .filter(Boolean)
    .join(' ');
  const purchase = [
    $('assetPurchasedFrom').value.trim(),
    isoDateToDisplay($('assetPurchaseDate').value),
    $('assetPurchaseReference').value.trim(),
    $('assetPurchaseCost').value
      ? `${$('assetPurchaseCost').value} ${$('assetPurchaseCurrency').value.toUpperCase()}`.trim()
      : '',
  ]
    .filter(Boolean)
    .join(' · ');
  const quantity = numberOrNull($('assetQuantity').value);
  const threshold = numberOrNull($('assetThreshold').value);
  const rows = [
    ['Name', $('assetName').value.trim(), 'what'],
    [
      'Category',
      `${$('assetCategory').value.trim()} / ${$('assetSubcategory').value.trim()}${category ? '' : ' (new)'}`,
      'what',
    ],
    ['Status', chosenText($('assetStatus')), 'what'],
    ['Owner', chosenText($('assetOwner')) || 'No owner yet', 'where'],
    ['Location', chosenText($('assetLocation')) || '-', 'where'],
    ...(meta.vendors ? [['Vendor', chosenText($('assetVendor')) || '-', 'where']] : []),
    ['Model', model || '-', 'purchase'],
    ['Purchase', purchase || '-', 'purchase'],
    ['Warranty ends', isoDateToDisplay($('assetWarranty').value) || '-', 'purchase'],
    [
      'Licence',
      $('assetNewLicense').value.trim()
        ? `${$('assetNewLicense').value.trim()} (new)`
        : chosenText($('assetLicense')) || '-',
      'purchase',
    ],
    [
      'Stock',
      quantity === null
        ? 'Not counted'
        : `${quantity} held${threshold === null ? '' : `, warn at ${threshold} left`}`,
      'stock',
    ],
    ...(canAssign
      ? [
          [
            'Assigned to',
            assignments.map((entry) => `${entry.person.name} (${entry.quantity})`).join(', ') ||
              'Nobody yet',
            'stock',
          ],
        ]
      : []),
    ['Controls', catalogueSummary($('assetControls')) || 'None yet', 'links'],
    ...(meta.clauses.length
      ? [['Clauses', catalogueSummary($('assetClauses')) || 'None yet', 'links']]
      : []),
  ];
  $('reviewSummary').replaceChildren(
    ...rows.flatMap(([label, value, step]) => [
      node('dt', { class: 'col-sm-3' }, label),
      node(
        'dd',
        { class: 'col-sm-9 d-flex gap-3 justify-content-between align-items-start' },
        node('span', { class: 'text-break' }, value),
        node(
          'button',
          { class: 'btn btn-link btn-sm p-0', type: 'button', 'data-goto-step': step },
          'Change',
        ),
      ),
    ]),
  );
}

async function create() {
  const button = $('nextStep');
  button.disabled = true;
  try {
    created = await apiPost(`/api/v1/isms/assets?framework=${fw}`, payload());
  } catch (e) {
    notify(`Could not add the asset: ${errorText(e)}`);
    return;
  } finally {
    button.disabled = false;
  }
  unsaved.markClean();
  // The asset is saved; an assignment refused is said, and made on its page.
  const refused = [];
  for (const entry of assignments) {
    try {
      await apiPut(
        `/api/v1/isms/assets/${encodeURIComponent(created.id)}/assignments/${encodeURIComponent(entry.person.id)}?framework=${fw}`,
        { quantity: entry.quantity },
      );
    } catch (e) {
      refused.push(`${entry.person.name}: ${errorText(e)}`);
    }
  }
  if (refused.length)
    notify(`The asset was added, but not every assignment: ${refused.join('; ')}`, 'warning');
  else status.style.display = 'none';
  renderDone();
  showStep('done');
}

function renderDone() {
  $('doneTitle').textContent = `${created.name} is in the register`;
  $('doneDetail').textContent =
    'Add files such as receipts, links and more people on the asset’s own page.';
  $('doneActions').replaceChildren(
    node(
      'a',
      { class: 'btn btn-primary', href: assetHref(created.id, framework) },
      'Open the asset',
    ),
    node(
      'a',
      { class: 'btn btn-outline-secondary', href: withFramework('/asset-wizard.html', framework) },
      'Add another asset',
    ),
    node(
      'a',
      {
        class: 'btn btn-outline-secondary',
        href: withFramework('/isms.html?tab=assets', framework),
      },
      'Back to the asset matrix',
    ),
  );
}

// --- Wiring ------------------------------------------------------------------

$('wizardForm').addEventListener('submit', () => next());
$('backStep').addEventListener('click', () => goTo(STEPS[stepIndex - 1][0]));
$('skipStep').addEventListener('click', () => goTo(STEPS[stepIndex + 1][0]));
document.addEventListener('click', (ev) => {
  const target = ev.target.closest('[data-goto-step]');
  if (target) goTo(target.dataset.gotoStep);
});

async function start() {
  if (!canManage) {
    notify('You need permission to manage the ISMS to add an asset.');
    $('wizardForm').hidden = true;
    $('wizardSteps').hidden = true;
    return;
  }
  try {
    meta = await apiGet(`/api/v1/isms/meta?framework=${fw}&section=assets`);
  } catch (e) {
    notify(`Could not load the asset register: ${errorText(e)}`);
    $('wizardForm').hidden = true;
    $('wizardSteps').hidden = true;
    return;
  }
  fillChoices();
  // The subcategories offered follow the category typed.
  $('assetCategory').addEventListener('input', () =>
    fillCategoryLists(
      meta,
      $('assetCategoryOptions'),
      $('assetSubcategoryOptions'),
      $('assetCategory').value,
    ),
  );
  await loadPeople();
  showStep('what');
}

start();
