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
  clauseBadges,
  controlBadges,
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

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(window.location.search);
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
// The threads load when the Comments tab opens.
mountCommentThreads({
  panel: $('assetComments'),
  me,
  status,
  placeholder: 'Write a comment about this asset',
  entity: () => ({ type: 'isms_asset', id: assetId }),
});

// What the asset warns about: its licence's end, its stock and its warranty.
function alertsFor(row) {
  const alerts = [];
  const due = (term) => term && term.status !== 'current';
  const tone = (term) => (term.status === 'expired' ? 'danger' : 'warning');
  if (due(row.license_term))
    alerts.push([tone(row.license_term), `Licence ${row.license_name}: ${row.license_term.label}`]);
  if (row.stock?.over_allocated)
    alerts.push([
      'danger',
      `${row.stock.assigned} units are assigned, more than the ${row.stock.quantity} held`,
    ]);
  else if (row.stock?.low)
    alerts.push([
      'warning',
      `Low stock: ${row.stock.available} of ${row.stock.quantity} left (threshold ${row.stock.threshold})`,
    ]);
  if (due(row.warranty)) alerts.push([tone(row.warranty), `Warranty: ${row.warranty.label}`]);
  return alerts;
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
    ? `${row.stock.available} of ${row.stock.quantity} left`
    : 'Not counted';
  $('assetPurchasedFrom').textContent = model(row.purchased_from);
  $('assetPurchaseDate').textContent = dateOrDash(row.purchase_date);
  $('assetPurchaseReference').textContent = model(row.purchase_reference);
  $('assetPurchaseCost').textContent = row.purchase_cost
    ? `${row.purchase_cost}${row.purchase_currency ? ` ${row.purchase_currency}` : ''}`
    : '-';
  $('assetWarranty').textContent = dateOrDash(row.warranty_expires_on);
  $('assetAlerts').replaceChildren(
    ...alertsFor(row).map(([alertTone, text]) =>
      node('div', { class: `alert alert-${alertTone} py-2`, role: 'status' }, text),
    ),
  );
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
  $('assetLicense').textContent = asset.license_name || asset.license || '-';
  $('assetOwner').textContent = asset.owner_org_node?.name || '-';
  $('assetRiskCount').textContent = Number(asset.risk_count || 0);
  $('assetUpdated').textContent = fmtTs(asset.updated_at);
  $('assetControls').innerHTML = controlBadges(asset.controls, framework);
  $('assetClauses').innerHTML = clauseBadges(asset.clauses, framework);
  renderDetails(asset);
  renderAssignments(asset);
  renderFiles($('assetFiles'), asset.attachments, { canEdit: canManageIsms });
  $('assetFileForm').hidden = !canManageIsms;
  $('assetLinks').replaceChildren(linkList(asset.links));
  $('editAssetLinks').hidden = !canManageIsms;

  const edit = $('editAssetLink');
  if (edit) {
    edit.href = withFramework(
      `/isms.html?tab=assets&edit=asset:${encodeURIComponent(asset.id)}`,
      framework,
    );
    edit.style.display = canManageIsms ? '' : 'none';
  }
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

window.addEventListener('hashchange', () => activateTabFromHashOrQuery(params, tabs()));
load();
