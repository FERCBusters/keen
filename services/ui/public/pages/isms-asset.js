import {
  errorText,
  initNavbar,
  apiGet,
  apiPatch,
  apiPut,
  apiDelete,
  apiPostForm,
  confirmAction,
  markRecordNotificationsRead,
  fmtTs,
  getCurrentFramework,
  toast,
  withFramework,
  canSampleIntoAudit,
  openAuditSampleModal,
  loadEntityChangelog,
  isoDateToDisplay,
  userDisplayName,
  node,
  assetHref,
} from '/app.js';
import {
  activateTabFromHashOrQuery,
  clauseBadgeNodes,
  controlBadgeNodes,
} from '/pages/isms-detail-common.js';
import { featureEnabled } from '/pages/feature-availability.js';
import {
  riskDisplayTitle,
  riskHref,
  scoreClass,
  treatmentLabel,
  treatmentStatusLabel,
} from '/pages/risk-common.js';
import { fetchedCard, mountRelatedItems } from '/pages/related-items-tab.js';
import { mountCommentThreads } from '/pages/comment-threads.js';
import { addLinkRow, editLinks, formLinks, linkList } from '/pages/outside-links.js';
import { chosenFiles, renderFiles } from '/pages/record-files.js';
import { chosenIds, controlsOnly, fillCatalogueSelect } from '/pages/catalogue-options.js';
import { licenseHref, termBadge } from '/pages/license-common.js';
import { fillCategoryLists, fillPlaces, numberOrNull, stockProblem } from '/pages/asset-fields.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(location.search);
const assetId = params.get('id') || params.get('asset') || '';
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);
const canManageIsms = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
const canSampleAudits = canSampleIntoAudit(me, 'isms');
const canViewRisks =
  featureEnabled(me, 'risk_cia') && !!(me?.is_admin || me?.can_view_risks || me?.can_manage_risks);
// Assets are assigned to People records while that register is on.
const canAssign = canManageIsms && featureEnabled(me, 'people');
const base = `/api/v1/isms/assets/${encodeURIComponent(assetId)}`;
const fw = `framework=${encodeURIComponent(framework)}`;
let asset = null;
let people = null;
// The asset section's lists, read when a manager first edits the asset.
let meta = null;
// The threads load when the Comments tab opens.
mountCommentThreads({
  panel: $('assetComments'),
  me,
  status,
  placeholder: 'Write a comment about this asset',
  entity: () => ({ type: 'isms_asset', id: assetId }),
});

// What the asset needs attention for, as Keen works it out: its stock, its
// licence's term and its warranty. A licence's alert opens the licence.
function alertNode(row, reason) {
  const alert = node(
    'div',
    { class: `alert alert-${reason.tone} py-2`, role: 'status' },
    reason.label,
  );
  if (reason.kind === 'license')
    alert.append(
      ' · ',
      node(
        'a',
        { class: 'alert-link', href: licenseHref(row.license_id, framework) },
        row.license_name,
      ),
    );
  if (reason.kind === 'stock' && row.stock.over_allocated)
    alert.append(
      `: ${row.stock.assigned} units are assigned, more than the ${row.stock.quantity} held`,
    );
  return alert;
}

function dateOrDash(value) {
  return value ? isoDateToDisplay(value) : '-';
}

function renderDetails(row) {
  const model = (value) => value || '-';
  $('assetStatus').textContent = row.status_label;
  $('assetManufacturer').textContent = model(row.manufacturer);
  $('assetModel').textContent = model(row.model);
  $('assetEra').textContent = model(row.era);
  $('assetLocation').textContent = row.location?.name || '-';
  $('assetVendor').replaceChildren(
    row.vendor
      ? node(
          'a',
          {
            href: withFramework(`/vendor.html?id=${encodeURIComponent(row.vendor.id)}`, framework),
          },
          row.vendor.name,
        )
      : '-',
  );
  $('assetStock').textContent = row.stock
    ? `${row.stock.quantity}, ${row.stock.available} left`
    : 'Not counted';
  $('assetThreshold').textContent =
    row.low_stock_threshold === null ? '-' : `${row.low_stock_threshold} left`;
  $('assetPurchasedFrom').textContent = model(row.purchased_from);
  $('assetPurchaseDate').textContent = dateOrDash(row.purchase_date);
  $('assetPurchaseReference').textContent = model(row.purchase_reference);
  $('assetPurchaseCost').textContent = row.purchase_cost
    ? `${row.purchase_cost}${row.purchase_currency ? ` ${row.purchase_currency}` : ''}`
    : '-';
  $('assetWarranty').textContent = dateOrDash(row.warranty_expires_on);
  $('assetAlerts').replaceChildren(...row.attention.map((reason) => alertNode(row, reason)));
}

function renderAssignments(row) {
  $('assetStockSummary').textContent = row.stock
    ? `${row.stock.assigned} of ${row.stock.quantity} assigned`
    : '';
  const items = row.assignments;
  $('assetAssignments').replaceChildren(
    ...(items.length
      ? items.map((entry) =>
          node(
            'tr',
            {},
            node(
              'td',
              {},
              node(
                'a',
                {
                  href: withFramework(
                    `/person.html?id=${encodeURIComponent(entry.person.id)}`,
                    framework,
                  ),
                },
                entry.person.name,
              ),
            ),
            node('td', {}, String(entry.quantity)),
            node('td', {}, dateOrDash(entry.assigned_on)),
            node('td', { class: 'small-muted text-break' }, entry.notes || '-'),
            node(
              'td',
              { class: 'text-nowrap no-print' },
              canAssign
                ? node(
                    'div',
                    { class: 'btn-group btn-group-sm' },
                    node(
                      'button',
                      {
                        class: 'btn btn-outline-primary',
                        type: 'button',
                        'data-assignment-edit': entry.person.id,
                      },
                      'Edit',
                    ),
                    node(
                      'button',
                      {
                        class: 'btn btn-outline-danger',
                        type: 'button',
                        'data-assignment-return': entry.person.id,
                      },
                      'Return',
                    ),
                  )
                : null,
            ),
          ),
        )
      : [
          node(
            'tr',
            {},
            node('td', { colspan: '5', class: 'small-muted' }, 'Not assigned to anyone.'),
          ),
        ]),
  );
  $('assignmentForm').hidden = !canAssign;
}

function renderAsset(row) {
  asset = row;
  const title = asset.asset || asset.name;
  document.title = `Keen - ${title}`;
  $('assetTitle').textContent = title;
  $('assetMeta').textContent = [
    asset.category?.name || asset.category_name,
    asset.subcategory_name,
    asset.license_name || asset.license,
    `updated ${fmtTs(asset.updated_at)}`,
  ]
    .filter(Boolean)
    .join(' · ');
  $('assetDescription').textContent = asset.description || 'No description recorded.';
  $('assetCategory').textContent = asset.category?.name || asset.category_name || '-';
  $('assetSubcategory').textContent = asset.subcategory_name || '-';
  $('assetLicense').replaceChildren(
    asset.license_id
      ? node('a', { href: licenseHref(asset.license_id, framework) }, asset.license_name)
      : '-',
    ...[termBadge(asset.license_term)].filter(Boolean),
  );
  $('assetOwner').textContent = asset.owner_org_node?.name || '-';
  // An ISMS reader who reads no risks is not told how many name the asset.
  $('assetRiskCount').textContent = asset.risk_count ?? '-';
  $('assetUpdated').textContent = fmtTs(asset.updated_at);
  $('assetControls').replaceChildren(...controlBadgeNodes(asset.controls, framework));
  $('assetClauses').replaceChildren(...clauseBadgeNodes(asset.clauses, framework));
  renderDetails(asset);
  renderAssignments(asset);
  renderFiles($('assetFiles'), asset.attachments, { canEdit: canManageIsms });
  $('assetFileForm').hidden = !canManageIsms;
  $('assetLinks').replaceChildren(linkList(asset.links));
  $('editAssetLinks').hidden = !canManageIsms;

  for (const id of ['editDetails', 'editPurchase', 'editStock', 'editCatalogue', 'deleteAsset'])
    $(id).hidden = !canManageIsms;
  const sample = $('sampleAssetAudit');
  if (sample) sample.style.display = canSampleAudits ? '' : 'none';
}

async function loadChangelog() {
  await loadEntityChangelog(
    $('assetChangelog'),
    `/api/v1/isms/asset/${encodeURIComponent(assetId)}/changelog?limit=100`,
    { empty: 'No asset changes have been recorded yet.' },
  );
}

// The risks recorded against the asset, as a card of the Related items tab.
function risksTable(items) {
  const score = (value) =>
    node('span', { class: `badge ${scoreClass(value)}` }, String(Number(value || 0)));
  return {
    columns: [
      { label: 'Risk' },
      { label: 'Treatment', width: '220px' },
      { label: 'Risk', width: '90px', align: 'end' },
      { label: 'Residual', width: '100px', align: 'end' },
      { label: 'Owner', width: '140px' },
    ],
    rows: items.map((r) => {
      const due = isoDateToDisplay(r.treatment_due_at);
      const owner = userDisplayName(r.risk_owner);
      return [
        [
          node('a', { class: 'fw-semibold', href: riskHref(r.id, framework) }, riskDisplayTitle(r)),
          ...(r.risk_types.length
            ? [
                node(
                  'div',
                  {},
                  ...r.risk_types.map((type) =>
                    node('span', { class: 'badge badge-soft me-1' }, type),
                  ),
                ),
              ]
            : []),
        ],
        [
          treatmentLabel(r.treatment_strategy),
          node(
            'div',
            { class: 'small-muted' },
            `${treatmentStatusLabel(r.treatment_status)}${due ? ` · due ${due}` : ''}`,
          ),
        ],
        score(r.risk_score),
        score(r.residual_risk_score),
        owner
          ? node('span', { class: 'badge badge-soft user-pill' }, owner)
          : node('span', { class: 'small-muted' }, '-'),
      ];
    }),
  };
}

const related = mountRelatedItems({
  me,
  kind: 'asset',
  id: assetId,
  framework,
  first: canViewRisks
    ? [
        fetchedCard({
          id: 'assetRisksCard',
          title: 'Risks',
          description: 'Risks recorded against this asset, highest first.',
          what: 'risks',
          empty: 'No risks are recorded against this asset.',
          read: async () => {
            const data = await apiGet(
              `/api/v1/risks?asset_id=${encodeURIComponent(assetId)}&framework=${encodeURIComponent(framework)}&limit=500`,
            );
            return { count: data.items.length, table: risksTable(data.items) };
          },
        }),
      ]
    : [],
});
// An address that names the Risks tab, as earlier pages did, opens the tab
// the risks are on now.
const tabs = () => ({
  comments: $('assetCommentsTab'),
  changelog: $('assetChangelogTab'),
  ...(related ? { related: related.tab } : {}),
  ...(related && canViewRisks ? { risks: related.tab } : {}),
});

async function load() {
  if (!assetId) {
    toast(status, 'Missing asset id.', 'danger');
    return;
  }
  try {
    const row = await apiGet(
      `/api/v1/isms/assets/${encodeURIComponent(assetId)}?framework=${encodeURIComponent(framework)}`,
    );
    renderAsset(row);
    markRecordNotificationsRead('asset', row.id);
    if (canAssign) await loadPeople();
    await loadChangelog();
    activateTabFromHashOrQuery(params, tabs());
  } catch (e) {
    toast(status, `Failed to load asset: ${errorText(e)}`, 'danger');
  }
}

$('sampleAssetAudit')?.addEventListener('click', () => {
  openAuditSampleModal({
    me,
    entityType: 'isms_asset',
    entityId: asset.id,
    title: asset.asset,
    evidenceUrl: assetHref(asset.id, framework),
    framework,
    statusEl: status,
  });
});

// --- People holding the asset ----------------------------------------------------

async function loadPeople() {
  try {
    people = (await apiGet('/api/v1/isms/people')).items;
  } catch (e) {
    toast(status, `Could not list people: ${errorText(e)}`, 'warning');
    people = [];
  }
  $('assignmentPerson').replaceChildren(
    ...people.map((person) => node('option', { value: person.id }, person.name)),
  );
}

// Save, refresh the asset from the answer, and say so; a refusal says why.
async function change(request, message) {
  try {
    renderAsset(await request());
    await loadChangelog();
    toast(status, message, 'success');
    return true;
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return false;
  }
}

$('assignmentForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const personId = $('assignmentPerson').value;
  if (!personId) return;
  const saved = await change(
    () =>
      apiPut(`${base}/assignments/${encodeURIComponent(personId)}?${fw}`, {
        quantity: Number($('assignmentQuantity').value || 1),
        assigned_on: $('assignmentDate').value || null,
        notes: $('assignmentNotes').value,
      }),
    'Assignment saved.',
  );
  if (saved) $('assignmentForm').reset();
});

$('assetAssignments').addEventListener('click', async (ev) => {
  const edit = ev.target.closest('[data-assignment-edit]');
  if (edit) {
    const entry = asset.assignments.find((a) => a.person.id === edit.dataset.assignmentEdit);
    $('assignmentPerson').value = entry.person.id;
    $('assignmentQuantity').value = String(entry.quantity);
    $('assignmentDate').value = entry.assigned_on || '';
    $('assignmentNotes').value = entry.notes;
    $('assignmentQuantity').focus();
    return;
  }
  const back = ev.target.closest('[data-assignment-return]');
  if (!back) return;
  const entry = asset.assignments.find((a) => a.person.id === back.dataset.assignmentReturn);
  if (
    !(await confirmAction({
      title: 'Return this asset',
      message: `Return ${entry.person.name}’s units of this asset to stock?`,
      confirmLabel: 'Return',
    }))
  )
    return;
  await change(
    () => apiDelete(`${base}/assignments/${encodeURIComponent(entry.person.id)}?${fw}`),
    'Units returned to stock.',
  );
});

// --- Files ------------------------------------------------------------------------

$('assetFileForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  let data;
  try {
    data = chosenFiles($('assetFileInput'));
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return;
  }
  if (!data) return;
  $('assetFileSubmit').disabled = true;
  const saved = await change(
    () => apiPostForm(`${base}/attachments?${fw}`, data),
    'Files attached.',
  );
  $('assetFileSubmit').disabled = false;
  if (saved) $('assetFileInput').value = '';
});

$('assetFiles').addEventListener('click', async (ev) => {
  const button = ev.target.closest('[data-remove-attachment]');
  if (!button) return;
  if (
    !(await confirmAction({
      title: 'Remove this file',
      message: `Remove “${button.dataset.attachmentName}” from this asset? The file is deleted.`,
      confirmLabel: 'Remove',
      danger: true,
    }))
  )
    return;
  await change(
    () =>
      apiDelete(`${base}/attachments/${encodeURIComponent(button.dataset.removeAttachment)}?${fw}`),
    'File removed.',
  );
});

// --- Links ------------------------------------------------------------------------

$('editAssetLinks').addEventListener('click', () => {
  editLinks($('assetLinkRows'), asset.links);
  $('assetLinksForm').hidden = false;
  $('assetLinks').hidden = true;
});
$('addAssetLink').addEventListener('click', () => addLinkRow($('assetLinkRows')));
$('cancelAssetLinks').addEventListener('click', () => {
  $('assetLinksForm').hidden = true;
  $('assetLinks').hidden = false;
});
$('assetLinksForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  let links;
  try {
    links = formLinks($('assetLinkRows'));
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return;
  }
  if (await change(() => apiPatch(`${base}?${fw}`, { links }), 'Links saved.')) {
    $('assetLinksForm').hidden = true;
    $('assetLinks').hidden = false;
  }
});

// --- Editing, one card at a time ----------------------------------------------

const editors = {
  editDetails: ['detailsForm', 'detailsView', fillDetails],
  editPurchase: ['purchaseForm', 'purchaseView', fillPurchase],
  editStock: ['stockForm', 'stockView', fillStock],
  editCatalogue: ['catalogueForm', 'catalogueView', fillCatalogue],
};

async function ensureMeta() {
  meta ||= await apiGet(`/api/v1/isms/meta?${fw}&section=assets`);
  return meta;
}

function closeEditors() {
  for (const [form, view] of Object.values(editors)) {
    $(form).hidden = true;
    $(view).hidden = false;
  }
}

function fillDetails() {
  $('editName').value = asset.name;
  $('editCategory').value = asset.category_name;
  $('editSubcategory').value = asset.subcategory_name;
  $('editStatus').value = asset.status;
  $('editDescription').value = asset.description;
  $('editManufacturer').value = asset.manufacturer;
  $('editModel').value = asset.model;
  $('editEra').value = asset.era;
  fillCategoryLists(
    meta,
    $('editCategoryOptions'),
    $('editSubcategoryOptions'),
    asset.category_name,
  );
  fillPlaces(
    meta,
    {
      owner: $('editOwner'),
      location: $('editLocation'),
      vendor: $('editVendor'),
      vendorField: $('editVendorField'),
      license: $('editLicense'),
    },
    asset,
  );
}

function fillPurchase() {
  $('editPurchasedFrom').value = asset.purchased_from;
  $('editPurchaseDate').value = asset.purchase_date || '';
  $('editPurchaseReference').value = asset.purchase_reference;
  $('editPurchaseCost').value = asset.purchase_cost || '';
  $('editPurchaseCurrency').value = asset.purchase_currency;
  $('editWarranty').value = asset.warranty_expires_on || '';
}

function fillStock() {
  $('editQuantity').value = asset.quantity === null ? '' : String(asset.quantity);
  $('editThreshold').value =
    asset.low_stock_threshold === null ? '' : String(asset.low_stock_threshold);
}

function fillCatalogue() {
  const ids = (items) => items.map((item) => item.id);
  fillCatalogueSelect(
    $('editControls'),
    controlsOnly(meta.controls),
    ids(asset.controls),
    asset.controls,
  );
  fillCatalogueSelect($('editClauses'), meta.clauses, ids(asset.clauses), asset.clauses);
  // Most frameworks have controls and no clauses.
  $('editClausesField').hidden = !meta.clauses.length && !asset.clauses.length;
}

for (const [button, [form, view, fill]] of Object.entries(editors)) {
  $(button).addEventListener('click', async () => {
    try {
      await ensureMeta();
    } catch (e) {
      toast(status, `Could not load the asset register: ${errorText(e)}`, 'danger');
      return;
    }
    closeEditors();
    fill();
    $(view).hidden = true;
    $(form).hidden = false;
    $(form).querySelector('input, select, textarea').focus();
  });
}
for (const button of document.querySelectorAll('[data-cancel-editor]'))
  button.addEventListener('click', closeEditors);

// Save one card's fields; the answer redraws the page.
async function save(payload, message) {
  if (await change(() => apiPatch(`${base}?${fw}`, payload), message)) closeEditors();
}

$('detailsForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const text = (id) => $(id).value.trim();
  const payload = {
    asset: text('editName'),
    category_name: text('editCategory'),
    subcategory_name: text('editSubcategory'),
    status: $('editStatus').value,
    description: $('editDescription').value,
    manufacturer: text('editManufacturer'),
    model: text('editModel'),
    era: text('editEra'),
    license_id: $('editLicense').value || null,
    owner_org_node_id: $('editOwner').value || null,
    location_id: $('editLocation').value || null,
  };
  // The vendor is named only while the vendors register is on.
  if (meta.vendors) payload.vendor_id = $('editVendor').value || null;
  save(payload, 'Details saved.');
});
$('editCategory').addEventListener('input', () =>
  fillCategoryLists(
    meta,
    $('editCategoryOptions'),
    $('editSubcategoryOptions'),
    $('editCategory').value,
  ),
);

$('purchaseForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  save(
    {
      purchased_from: $('editPurchasedFrom').value.trim(),
      purchase_date: $('editPurchaseDate').value || null,
      purchase_reference: $('editPurchaseReference').value.trim(),
      purchase_cost: $('editPurchaseCost').value.trim() || null,
      purchase_currency: $('editPurchaseCurrency').value.trim().toUpperCase(),
      warranty_expires_on: $('editWarranty').value || null,
    },
    'Purchase and warranty saved.',
  );
});

$('stockForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const quantity = numberOrNull($('editQuantity').value);
  const threshold = numberOrNull($('editThreshold').value);
  const problem = stockProblem(quantity, threshold);
  if (problem) {
    toast(status, problem, 'warning');
    $('editThreshold').focus();
    return;
  }
  save({ quantity, low_stock_threshold: threshold }, 'Stock saved.');
});

$('catalogueForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  save(
    { controls: chosenIds($('editControls')), clauses: chosenIds($('editClauses')) },
    'Controls and clauses saved.',
  );
});

$('deleteAsset').addEventListener('click', async () => {
  if (
    !(await confirmAction({
      title: `Delete ${asset.name}`,
      message: 'Delete the asset, its files, links and assignments, and its ISMS links?',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return;
  try {
    await apiDelete(`${base}?${fw}`);
    location.assign(withFramework('/isms.html?tab=assets', framework));
  } catch (e) {
    toast(status, errorText(e), 'danger');
  }
});

window.addEventListener('hashchange', () => activateTabFromHashOrQuery(params, tabs()));
load();
