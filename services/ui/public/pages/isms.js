import {
  isoDateToDisplay,
  errorText,
  safeExternalHref,
  initNavbar,
  apiGet,
  apiPost,
  apiPatch,
  apiDelete,
  apiPostForm,
  confirmAction,
  enableTableSorting,
  esc,
  fmtTs,
  getCurrentFramework,
  shorten,
  toast,
  withFramework,
  initCollapsibleFilterSections,
  initRichTextEditors,
  refreshPicker,
  plainTextFromRichText,
  setRichTextEditorValue,
  syncRichTextEditor,
  userPillHtml,
  userPillsHtml,
  canSampleIntoAudit,
  openAuditSampleModal,
  effectivenessMetricValueHtml,
  effectivenessMetricThresholdBadgeHtml,
  lookupTab,
  assetHref,
  loadEntityChangelog,
  markRecordNotificationsRead,
  node,
  mountFolderTree,
  FOLDER_ALL as ALL,
  FOLDER_UNFILED as UNFILED,
} from '/app.js';

import { featureEnabled, sectionFeatures } from '/pages/feature-availability.js';
import { renderBoard, renderTimeline, normalise, statuses, label } from '/pages/planning-views.js';
import { mountMeasurementExamples } from '/pages/measurement-examples.js';
import { clauseBadges, controlBadges } from '/pages/isms-detail-common.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const canManage = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
const canSampleAudits = canSampleIntoAudit(me, 'isms');
enableTableSorting();
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);
const metaEl = document.getElementById('ismsMeta');

let meta = {
  users: [],
  org_nodes: [],
  documents: [],
  assets: [],
  asset_categories: [],
  asset_locations: [],
  licenses: [],
  controls: [],
  clauses: [],
  effectiveness_metric_sources: [],
  effectiveness_metric_source_types: [],
  effectiveness_threshold_operators: [],
};
let data = {
  counts: {},
  objectives: [],
  documents: [],
  org_nodes: [],
  assets: [],
  access_control_matrix: [],
  effectiveness_measures: [],
  meetings: [],
};
let meetingPeople = [];
let documentTags = [];
let documentTagFilter = '';
const documentTagColors = ['primary', 'success', 'warning', 'info', 'danger', 'secondary'];
function documentTagColor(tag) {
  return documentTagColors[
    Array.from(tag).reduce((value, character) => value + character.codePointAt(0), 0) %
      documentTagColors.length
  ];
}
function tagChip(tag, removable = false) {
  return `<button type="button" class="btn btn-sm btn-outline-${documentTagColor(tag)} rounded-pill me-1 mb-1" ${removable ? `data-remove-doc-tag="${esc(tag)}"` : `data-filter-doc-tag="${esc(tag)}"`}>${esc(tag)}${removable ? ' ×' : ''}</button>`;
}
function renderDocumentTags() {
  $('docSelectedTags').innerHTML = documentTags.map((tag) => tagChip(tag, true)).join('');
  const known = [...new Set(data.documents.flatMap((doc) => doc.tags))].filter(
    (tag) => !documentTags.includes(tag),
  );
  $('docTagChoices').innerHTML = known
    .map(
      (tag) =>
        `<button type="button" class="btn btn-sm btn-link p-1" data-add-doc-tag="${esc(tag)}">+ ${esc(tag)}</button>`,
    )
    .join('');
}
function addDocumentTag(value) {
  const tag = value.trim();
  if (
    tag &&
    tag.length <= 64 &&
    !documentTags.some((item) => item.toLowerCase() === tag.toLowerCase()) &&
    documentTags.length < 30
  )
    documentTags.push(tag);
  renderDocumentTags();
}
function documentMedium() {
  return document.querySelector('input[name="docMedium"]:checked').value;
}
function showDocumentMedium() {
  const medium = documentMedium();
  for (const [key, id] of Object.entries({
    write: 'docWritePane',
    upload: 'docUploadPane',
    link: 'docLinkPane',
  }))
    $(id).hidden = key !== medium;
}
// The folder tree beside the documents table (the design system's, shared
// with MIDENA); choosing a folder shows the documents filed in it.
const DOCUMENT_FOLDERS = '/api/v1/isms/document-folders';
const documentFolderPanel = mountFolderTree({
  panel: $('docFolderPanel'),
  canManage,
  labels: { tree: 'Document folders', all: 'All documents' },
  source: {
    list: async () =>
      (await apiGet(DOCUMENT_FOLDERS)).map((folder) => ({
        ...folder,
        count: folder.document_count,
      })),
    create: (body) => apiPost(DOCUMENT_FOLDERS, body),
    update: (folder, body) =>
      apiPatch(`${DOCUMENT_FOLDERS}/${encodeURIComponent(folder.id)}`, body),
    remove: (folder) => apiDelete(`${DOCUMENT_FOLDERS}/${encodeURIComponent(folder.id)}`),
    file: (doc, folderId) =>
      apiPatch(
        `/api/v1/isms/documents/${encodeURIComponent(doc.id)}?framework=${encodeURIComponent(framework)}`,
        { folder_id: folderId },
      ),
  },
  removeMessage: (folder) =>
    `Delete the folder “${folder.name}”? Only an empty folder can be deleted; move its documents and folders out first.`,
  confirm: confirmAction,
  notify: (message, tone) => toast(status, message, tone),
  errorText,
  onSelect: () => renderDocuments(),
  onChange: async () => {
    fillDocumentFolderSelect();
    invalidateIsmsCache();
    await ensureSection('documents', { force: true });
  },
});
// Managers drag document rows onto a folder to file them.
if (canManage) {
  documentFolderPanel.attachItemRows($('documentsRows'));
  $('docFolderHint').textContent =
    'Choose a folder to see what is filed in it. Drag documents and folders onto a folder to move them.';
}

// The real folder the tree has open, or '' for none.
function openDocumentFolder() {
  const view = documentFolderPanel.selected();
  return view === ALL || view === UNFILED ? '' : view;
}

function fillDocumentFolderSelect() {
  const select = $('docFolder');
  const chosen = select.value;
  const options = documentFolderPanel
    .folders()
    .map((folder) => [documentFolderPanel.pathOf(folder.id).join(' / '), folder.id])
    .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
    .map(([path, id]) => new Option(path, id));
  select.replaceChildren(new Option('Unfiled', ''), ...options);
  select.value = chosen;
}

async function loadDocumentFolders() {
  await documentFolderPanel.load();
  fillDocumentFolderSelect();
}

// "All documents › Policies › HR", with each folder a button that opens it.
function renderDocumentFolderPath() {
  const view = documentFolderPanel.selected();
  const crumb = (text, target, current) => {
    const li = document.createElement('li');
    li.className = `breadcrumb-item${current ? ' active' : ''}`;
    if (current) {
      li.setAttribute('aria-current', 'location');
      li.textContent = text;
    } else {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-link btn-sm p-0 align-baseline';
      button.textContent = text;
      button.addEventListener('click', () => documentFolderPanel.select(target));
      li.append(button);
    }
    return li;
  };
  const list = document.createElement('ol');
  list.className = 'breadcrumb small mb-0';
  list.append(crumb('All documents', ALL, view === ALL));
  if (view === UNFILED) list.append(crumb('Unfiled', UNFILED, true));
  const folders = documentFolderPanel.trail(view);
  folders.forEach((folder, at) =>
    list.append(crumb(folder.name, folder.id, at === folders.length - 1)),
  );
  $('docFolderPath').replaceChildren(list);
}

async function loadMeetingPeople() {
  if (!featureEnabled(me, 'people')) return;
  try {
    meetingPeople = (await apiGet('/api/v1/isms/people')).items;
  } catch (err) {
    meetingPeople = [];
    toast(status, `Could not load People: ${errorText(err)}`, 'warning');
  }
}

function populateMeetingPeople() {
  const options = optionList(meetingPeople, {
    label: (p) => `${p.name}${p.email ? ` · ${p.email}` : ''}`,
  });
  for (const id of ['meetingPersonAttendees', 'meetingPersonApologies']) {
    const previous = selectedValues($(id));
    $(id).innerHTML = options;
    setSelectValues($(id), previous);
  }
}

function updateMeetingPersonBubble() {
  const name = $('meetingNewPersonName')?.value.trim() || '';
  const email = $('meetingNewPersonEmail')?.value.trim().toLowerCase() || '';
  const matching = meetingPeople.find((p) =>
    email
      ? p.email?.trim().toLowerCase() === email
      : p.name?.trim().toLowerCase() === name.toLowerCase(),
  );
  if (matching) {
    const option = Array.from($('meetingPersonAttendees').options).find(
      (o) => o.value === matching.id,
    );
    if (option) option.selected = true;
    refreshPicker($('meetingPersonAttendees'));
  }
  $('meetingCreatePerson').hidden = !(canManage && name && !matching);
}

const loadedMetaSections = new Set();
const loadedSummarySections = new Set();
const sectionLoadPromises = new Map();
const sectionByKind = {
  objective: 'objectives',
  document: 'documents',
  org: 'org',
  asset: 'assets',
  access: 'access',
  effectiveness: 'effectiveness',
  meeting: 'meetings',
};
// The section that lists records of an edit or add kind. Own keys only, so
// ?edit=constructor:… selects no section.
function sectionForKind(kind) {
  return Object.hasOwn(sectionByKind, kind) ? sectionByKind[kind] : null;
}
const tabIdBySection = {
  swot: 'swotTab',
  overview: 'overviewTab',
  objectives: 'objectivesTab',
  documents: 'documentsTab',
  org: 'orgTab',
  assets: 'assetsTab',
  access: 'accessControlTab',
  effectiveness: 'effectivenessTab',
  meetings: 'meetingsTab',
  soa: 'soaTab',
};
const sectionAliases = {
  swot: 'swot',
  overview: 'overview',
  summary: 'overview',
  objective: 'objectives',
  objectives: 'objectives',
  document: 'documents',
  documents: 'documents',
  policies: 'documents',
  policy: 'documents',
  processes: 'documents',
  org: 'org',
  organisation: 'org',
  organization: 'org',
  orgnode: 'org',
  org_node: 'org',
  orgnodes: 'org',
  org_nodes: 'org',
  asset: 'assets',
  assets: 'assets',
  access: 'access',
  accesscontrol: 'access',
  access_control: 'access',
  accesscontrolmatrix: 'access',
  access_control_matrix: 'access',
  effectiveness: 'effectiveness',
  effectivenessmeasure: 'effectiveness',
  effectiveness_measure: 'effectiveness',
  effectivenessmeasures: 'effectiveness',
  effectiveness_measures: 'effectiveness',
  measures: 'effectiveness',
  metrics: 'effectiveness',
  meeting: 'meetings',
  meetings: 'meetings',
  soa: 'soa',
};

const rows = {
  objectives: $('objectivesRows'),
  documents: $('documentsRows'),
  org: $('orgRows'),
  assets: $('assetsRows'),
  licenses: $('licensesRows'),
  locations: $('locationsRows'),
  access: $('accessMatrixRows'),
  effectiveness: $('effectivenessRows'),
  meetings: $('meetingsRows'),
};

const editState = { kind: null, id: null };
const endpoints = {
  objective: 'objectives',
  document: 'documents',
  org: 'org-nodes',
  asset: 'assets',
  access: 'access-control-matrix',
  effectiveness: 'effectiveness-measures',
  meeting: 'meetings',
};
const formIds = {
  objective: 'objectiveForm',
  document: 'documentForm',
  org: 'orgForm',
  asset: 'assetForm',
  access: 'accessControlForm',
  effectiveness: 'effectivenessForm',
  meeting: 'meetingForm',
};
const submitLabels = {
  objective: ['Create objective', 'Save objective'],
  document: ['Create document record', 'Save document record'],
  org: ['Create org node', 'Save org node'],
  asset: ['Create asset', 'Save asset'],
  access: ['Create access control row', 'Save access control row'],
  effectiveness: ['Create effectiveness measure', 'Save effectiveness measure'],
  meeting: ['Create meeting minutes', 'Save meeting minutes'],
};

function setCount(id, n) {
  const el = $(id);
  if (el) el.textContent = String(Number(n || 0));
}
function names(list) {
  return (
    (list || [])
      .map((x) => x?.username || x?.user?.username)
      .filter(Boolean)
      .join(', ') || '-'
  );
}
function userBadges(list) {
  return userPillsHtml(list);
}
function objectiveUserPill(user) {
  return userPillHtml(user, { className: 'isms-objective-user-pill' });
}
function objectiveUserBadges(list) {
  return userPillsHtml(list, { className: 'isms-objective-user-pill' });
}
// How many MIDENA diagrams a document shows (pages/document-diagrams.js).
function diagramBadge(d) {
  const count = (d.diagrams || []).length;
  if (!count) return '';
  return `<span class="badge text-bg-info"><i class="bi bi-diagram-3 me-1" aria-hidden="true"></i>${esc(count === 1 ? '1 diagram' : `${count} diagrams`)}</span> `;
}
function docLink(d) {
  if (d.external_url)
    return `<a href="${esc(safeExternalHref(d.external_url) || '#')}" target="_blank" rel="noopener noreferrer">External URL</a>`;
  if (d.has_file)
    return `<a href="/api/v1/isms/documents/${encodeURIComponent(d.id)}/file" target="_blank" rel="noopener noreferrer">${esc(d.filename || 'Uploaded file')}</a>`;
  return '<span class="small-muted">-</span>';
}
function optionList(
  items,
  { value = 'id', label = 'username', includeBlank = false, blankLabel = '-' } = {},
) {
  const opts = [];
  if (includeBlank) opts.push(`<option value="">${esc(blankLabel)}</option>`);
  for (const it of items) {
    const text = typeof label === 'function' ? label(it) : it[label];
    opts.push(`<option value="${esc(it[value])}">${esc(text)}</option>`);
  }
  return opts.join('');
}
function selectedValues(select) {
  return Array.from(select?.selectedOptions || [])
    .map((o) => o.value)
    .filter(Boolean);
}

function initMeetingNotesEditor() {
  initRichTextEditors(document.getElementById('meetingForm'));
}

function setMeetingNotesValue(value) {
  initMeetingNotesEditor();
  setRichTextEditorValue('meetingNotes', value);
}

function getMeetingNotesValue() {
  initMeetingNotesEditor();
  return syncRichTextEditor($('meetingNotes'));
}

const formCardIds = {
  objective: 'objectiveFormCard',
  document: 'documentFormCard',
  org: 'orgFormCard',
  asset: 'assetFormCard',
  access: 'accessControlFormCard',
  effectiveness: 'effectivenessFormCard',
  meeting: 'meetingFormCard',
};
const ismsTableSections = [
  {
    key: 'objectives',
    kind: 'objective',
    rowsId: 'objectivesRows',
    countId: 'objectivesCount',
    formCardId: 'objectiveFormCard',
    title: 'Objective filters',
    placeholder: 'Filter objectives by goal, metric, owner, controls or clauses',
    addLabel: 'Add new objective',
  },
  {
    key: 'documents',
    kind: 'document',
    rowsId: 'documentsRows',
    countId: 'documentsCount',
    formCardId: 'documentFormCard',
    title: 'Policies & processes filters',
    placeholder: 'Filter documents by title, type, description, controls or clauses',
    addLabel: 'Add new policy/process',
  },
  {
    key: 'org',
    kind: 'org',
    rowsId: 'orgRows',
    countId: 'orgCount',
    formCardId: 'orgFormCard',
    title: 'Organisation chart filters',
    placeholder: 'Filter organisation chart rows by name, parent, people, controls or clauses',
    addLabel: 'Add new org node',
  },
  {
    key: 'assets',
    kind: 'asset',
    rowsId: 'assetsRows',
    countId: 'assetsCount',
    formCardId: 'assetFormCard',
    title: 'Asset matrix filters',
    placeholder: 'Filter assets by name, category, owner, license, controls or clauses',
    addLabel: 'Add new asset',
  },
  {
    key: 'access',
    kind: 'access',
    rowsId: 'accessMatrixRows',
    countId: 'accessControlCount',
    formCardId: 'accessControlFormCard',
    title: 'Access control matrix filters',
    placeholder: 'Filter access rows by task/action, service, account, role or status',
    addLabel: 'Add new access row',
  },
  {
    key: 'effectiveness',
    kind: 'effectiveness',
    rowsId: 'effectivenessRows',
    countId: 'effectivenessCount',
    formCardId: 'effectivenessFormCard',
    title: 'Effectiveness measures filters',
    placeholder:
      'Filter effectiveness measures by summary, description, metric, linked controls, owner, source or latest value',
    addLabel: 'Add new effectiveness measure',
  },
  {
    key: 'meetings',
    kind: 'meeting',
    rowsId: 'meetingsRows',
    countId: 'meetingsCount',
    formCardId: 'meetingFormCard',
    title: 'Minutes of meetings filters',
    placeholder: 'Filter meetings by date, title, attendees, links, controls or clauses',
    addLabel: 'Add new meeting',
  },
];

function formCardIdForKind(kind) {
  return formCardIds[kind];
}

function formCardForKind(kind) {
  return $(formCardIdForKind(kind));
}

function setFormCardVisible(kind, visible) {
  const card = formCardForKind(kind);
  card.dataset.ismsFormOpen = visible ? '1' : '0';
  card.style.display = visible ? '' : 'none';
}

function hideAllIsmsForms(exceptKind = '') {
  for (const kind of Object.keys(formIds)) {
    if (kind === exceptKind) continue;
    setFormCardVisible(kind, false);
  }
  const assetCategoryCard = $('assetCategoryCard');
  if (assetCategoryCard && exceptKind !== 'assetCategory') assetCategoryCard.style.display = 'none';
  const licenseCard = $('licenseCard');
  if (licenseCard && exceptKind !== 'license') licenseCard.style.display = 'none';
  const locationCard = $('locationCard');
  if (locationCard && exceptKind !== 'location') locationCard.style.display = 'none';
  const metricEntryCard = $('metricEntryFormCard');
  if (metricEntryCard && exceptKind !== 'metricEntry') metricEntryCard.style.display = 'none';
}

function tableCardForSection(cfg) {
  return $(cfg.countId).closest('.card');
}

function addHeaderButton(header, { html, dataset }) {
  let actionWrap = header.querySelector('[data-isms-section-actions]');
  if (!actionWrap) {
    actionWrap = document.createElement('div');
    actionWrap.className = 'd-flex flex-wrap gap-2 align-items-center justify-content-end no-print';
    actionWrap.setAttribute('data-isms-section-actions', '1');
    const count = Array.from(header.querySelectorAll('.badge[id]')).find((el) =>
      /Count$/.test(el.id),
    );
    count.replaceWith(actionWrap);
    actionWrap.appendChild(count);
  }
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn btn-sm btn-primary';
  button.innerHTML = html;
  for (const [k, v] of Object.entries(dataset)) button.setAttribute(k, v);
  actionWrap.appendChild(button);
  return button;
}

function installIsmsSectionChrome() {
  for (const cfg of ismsTableSections) {
    const card = tableCardForSection(cfg);
    const header = card.querySelector(':scope > .card-header');
    if (canManage) {
      addHeaderButton(header, {
        html: `<i class="bi bi-plus-lg me-1" aria-hidden="true"></i>${esc(cfg.addLabel)}`,
        dataset: { 'data-isms-add': cfg.kind },
      });
      if (cfg.kind === 'asset') {
        addHeaderButton(header, {
          html: 'Manage categories',
          dataset: { 'data-isms-toggle-card': 'assetCategoryCard' },
        });
        addHeaderButton(header, {
          html: 'Manage licenses',
          dataset: { 'data-isms-toggle-card': 'licenseCard' },
        });
        addHeaderButton(header, {
          html: 'Manage locations',
          dataset: { 'data-isms-toggle-card': 'locationCard' },
        });
      }
    }
    const filterId = `${cfg.key}TableFilter`;
    if (!document.getElementById(filterId)) {
      const filter = document.createElement('div');
      filter.className = 'card mb-3 no-print';
      filter.setAttribute('data-mosp-filter-section', `${cfg.key}-isms-filters`);
      filter.setAttribute('data-mosp-filter-title', cfg.title);
      filter.innerHTML = `<div class="card-body" data-mosp-filter-body>
        <label class="form-label small-muted mb-1" for="${esc(filterId)}">${cfg.key === 'objectives' ? 'Search objectives' : 'Filter table'}</label>
        <div class="input-group input-group-sm">
          <input id="${esc(filterId)}" class="form-control" type="search" data-isms-table-filter="${esc(cfg.rowsId)}" placeholder="${esc(cfg.placeholder)}">
          <button class="btn btn-outline-secondary" type="button" data-isms-filter-clear="${esc(filterId)}">Reset</button>
        </div>
      </div>`;
      if (cfg.key === 'objectives') {
        const body = filter.querySelector('[data-mosp-filter-body]');
        body.insertAdjacentHTML(
          'beforeend',
          `<label class="form-label mt-2" for="objectivesStatus">Status</label><select class="form-select" id="objectivesStatus"><option value="">All statuses</option>${statuses.map((value) => `<option value="${value}">${label(value)}</option>`).join('')}</select>`,
        );
        body
          .querySelector('#objectivesStatus')
          .addEventListener('change', () => applyIsmsTableFilter($(filterId)));
      }
      if (cfg.key === 'documents') {
        // Choosing a tag is a filter too, so the tags sit with the search and
        // fold away with it.
        const tags = document.createElement('div');
        tags.className = 'mt-3';
        const heading = document.createElement('div');
        heading.className = 'form-label small-muted mb-1';
        heading.textContent = 'Tags';
        tags.append(heading, $('docTagCloud'));
        filter.querySelector('[data-mosp-filter-body]').append(tags);
      }
      card.insertAdjacentElement('beforebegin', filter);
    }
  }
  try {
    initCollapsibleFilterSections();
  } catch {}
}

function applyIsmsTableFilter(input) {
  const rowsId = input.getAttribute('data-isms-table-filter');
  const tbody = $(rowsId);
  const q = String(input.value || '')
    .trim()
    .toLowerCase();
  for (const tr of Array.from(tbody.querySelectorAll('tr'))) {
    if (tr.querySelector('td[colspan]')) {
      tr.style.display = '';
      continue;
    }
    const text = String(tr.getAttribute('data-isms-filter-text') || tr.textContent).toLowerCase();
    const statusMatches =
      rowsId !== 'objectivesRows' ||
      !$('objectivesStatus')?.value ||
      tr.dataset.objectiveStatus === $('objectivesStatus').value;
    tr.style.display = (!q || text.includes(q)) && statusMatches ? '' : 'none';
  }
  if (rowsId === 'objectivesRows') renderObjectivePlanning();
}

function showNewIsmsForm(kind) {
  hideAllIsmsForms(kind);
  resetForm(kind);
  setFormMode(kind, null);
  // A new document is filed in the folder the tree has open.
  if (kind === 'document') $('docFolder').value = openDocumentFolder();
  setFormCardVisible(kind, true);
  const form = $(formIds[kind]);
  form?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const first = form?.querySelector('input:not([type="hidden"]), textarea, select');
  setTimeout(() => first?.focus?.(), 80);
}

// The asset matrix's own lists, each in a card of its own.
const auxCardKinds = {
  assetCategoryCard: 'assetCategory',
  licenseCard: 'license',
  locationCard: 'location',
};
function toggleAuxCard(id) {
  const card = $(id);
  const nextVisible = card.style.display === 'none' || card.hidden;
  if (nextVisible) hideAllIsmsForms(auxCardKinds[id]);
  card.hidden = false;
  card.style.display = nextVisible ? '' : 'none';
  if (nextVisible) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function assetCategories() {
  return meta.asset_categories;
}
function currentAssetCategory() {
  const id = $('assetCategory')?.value || '';
  return assetCategories().find((c) => String(c.id) === String(id)) || assetCategories()[0] || null;
}
function renderAssetSubcategoryOptions(targetValue = '') {
  const select = $('assetSubcategory');
  const category = currentAssetCategory();
  const subs = category?.subcategories || [];
  const cur = targetValue || select.value || subs[0]?.id || '';
  select.innerHTML =
    subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('') ||
    '<option value="">Add a subcategory first</option>';
  select.value = subs.some((s) => String(s.id) === String(cur)) ? cur : subs[0]?.id || '';
}
function renderAssetCategoryList() {
  const holder = $('assetCategoryList');
  const cats = assetCategories();
  if (!cats.length) {
    holder.innerHTML = '<span class="small-muted">No asset categories yet.</span>';
    return;
  }
  holder.innerHTML = `<div class="vstack gap-2">${cats
    .map(
      (c) => `
    <div class="border rounded-3 p-2">
      <div class="fw-semibold">${esc(c.name)}</div>
      <div class="d-flex flex-wrap gap-1 mt-1">${c.subcategories.map((s) => `<span class="badge badge-soft">${esc(s.name)}</span>`).join('') || '<span class="small-muted">No subcategories</span>'}</div>
    </div>`,
    )
    .join('')}</div>`;
}
function populateAssetCategoryControls(targetCategoryId = '', targetSubcategoryId = '') {
  const cats = assetCategories();
  const opts = cats.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
  for (const id of ['assetCategory', 'assetSubcategoryCategory']) {
    const el = $(id);
    const cur = targetCategoryId || el.value || cats[0]?.id || '';
    el.innerHTML = opts || '<option value="">Add a category first</option>';
    el.value = cats.some((c) => String(c.id) === String(cur)) ? cur : cats[0]?.id || '';
    el.disabled = !cats.length;
  }
  renderAssetSubcategoryOptions(targetSubcategoryId);
  renderAssetCategoryList();
}

function licenses() {
  return meta.licenses;
}
function licenseLabel(value) {
  const text = String(value || '').trim();
  return text || '-';
}
function renderLicenseOptions(targetValue = '') {
  const select = $('assetLicense');
  const opts = optionList(licenses(), { label: 'name', includeBlank: true, blankLabel: '-' });
  const cur = targetValue || select.value || '';
  select.innerHTML = opts;
  select.value = licenses().some((l) => String(l.id) === String(cur)) ? cur : '';
}
// Where a licence's term or an asset's warranty stands, as a badge once it is
// due or past; nothing while it is current or has no end.
function termBadge(term) {
  if (!term || term.status === 'current') return '';
  const tone = term.status === 'expired' ? 'danger' : 'warning';
  return ` <span class="badge text-bg-${tone}">${esc(term.label)}</span>`;
}
function termText(l) {
  if (!l.starts_on && !l.ends_on) return '-';
  if (!l.ends_on) return `From ${isoDateToDisplay(l.starts_on)}`;
  const end = isoDateToDisplay(l.ends_on);
  return l.starts_on ? `${isoDateToDisplay(l.starts_on)} – ${end}` : `Until ${end}`;
}
function licenseCodeCell(l) {
  if (!l.has_code) return '<span class="small-muted">-</span>';
  // Only managers read a code, one request at a time; each read is recorded.
  const show = canManage
    ? ` <button class="btn btn-sm btn-outline-secondary" type="button" data-license-code="${esc(l.id)}">Show</button><div class="mt-1" data-license-code-value="${esc(l.id)}" hidden><code class="user-select-all whitespace-pre-wrap"></code></div>`
    : '';
  return `Recorded${show}`;
}
function renderLicenses() {
  const items = licenses();
  rows.licenses.innerHTML =
    items
      .map(
        (l) => `<tr data-license-row="${esc(l.id)}">
    <td class="fw-semibold">${esc(l.name)}</td>
    <td class="wrap small-muted">${esc(shorten(l.description || '', 180) || '-')}</td>
    <td>${esc(termText(l))}${l.auto_renews ? ' <span class="small-muted">· renews</span>' : ''}${termBadge(l.term)}</td>
    <td>${licenseCodeCell(l)}</td>
    <td>${Number(l.asset_count || 0)}</td>
    <td class="text-nowrap no-print"><div class="btn-group btn-group-sm" role="group"><button class="btn btn-outline-secondary" type="button" data-license-history="${esc(l.id)}"><i class="bi bi-clock-history" aria-hidden="true"></i><span class="visually-hidden">License history</span></button>${canManage ? `<button class="btn btn-outline-primary" type="button" data-license-edit="${esc(l.id)}"><i class="bi bi-pencil" aria-hidden="true"></i><span class="visually-hidden">Edit license</span></button><button class="btn btn-outline-danger" type="button" data-license-delete="${esc(l.id)}"><i class="bi bi-trash" aria-hidden="true"></i><span class="visually-hidden">Delete license</span></button>` : ''}</div></td>
  </tr>`,
      )
      .join('') || emptyRow(6, 'No licenses yet.');
}
function resetLicenseForm(item = null) {
  $('licenseId').value = item?.id || '';
  $('licenseName').value = item?.name || '';
  $('licenseDescription').value = item?.description || '';
  $('licenseStarts').value = item?.starts_on || '';
  $('licenseEnds').value = item?.ends_on || '';
  $('licenseNotice').value = String(item ? item.renewal_notice_days : 30);
  $('licenseAutoRenews').checked = !!item?.auto_renews;
  $('licenseCode').value = '';
  $('licenseClearCode').checked = false;
  $('licenseClearCode').disabled = !item?.has_code;
  $('saveLicense').textContent = item ? 'Save license' : 'Add license';
}

function locations() {
  return meta.asset_locations;
}
function locationButton(kind, id, iconName, label, tone) {
  return node(
    'button',
    { class: `btn btn-outline-${tone}`, type: 'button', [`data-location-${kind}`]: id },
    node('i', { class: `bi ${iconName}`, 'aria-hidden': 'true' }),
    node('span', { class: 'visually-hidden' }, label),
  );
}
function renderLocations() {
  const items = locations();
  rows.locations.replaceChildren(
    ...(items.length
      ? items.map((l) =>
          node(
            'tr',
            {},
            node('td', { class: 'fw-semibold' }, l.name),
            node('td', { class: 'wrap small-muted' }, shorten(l.description, 180) || '-'),
            node('td', {}, String(l.asset_count)),
            node(
              'td',
              { class: 'text-nowrap no-print' },
              node(
                'div',
                { class: 'btn-group btn-group-sm', role: 'group' },
                locationButton('edit', l.id, 'bi-pencil', 'Edit location', 'primary'),
                locationButton('delete', l.id, 'bi-trash', 'Delete location', 'danger'),
              ),
            ),
          ),
        )
      : [
          node(
            'tr',
            {},
            node('td', { colspan: '4', class: 'p-4 small-muted' }, 'No locations yet.'),
          ),
        ]),
  );
}
function resetLocationForm(item = null) {
  $('locationId').value = item?.id || '';
  $('locationName').value = item?.name || '';
  $('locationDescription').value = item?.description || '';
  $('saveLocation').textContent = item ? 'Save location' : 'Add location';
}
// The asset form's lists of locations, and of vendors while their register is on.
function placeOptions(select, items) {
  select.replaceChildren(
    node('option', { value: '' }, '-'),
    ...items.map((item) => node('option', { value: item.id }, item.name)),
  );
}
function renderAssetPlaceOptions() {
  placeOptions($('assetLocation'), locations());
  $('assetVendorField').hidden = !meta.vendors;
  placeOptions($('assetVendor'), meta.vendors || []);
}

function setSelectValues(select, values = []) {
  const wanted = new Set(values.map((v) => String(v)));
  for (const opt of Array.from(select.options)) opt.selected = wanted.has(String(opt.value));
  refreshPicker(select);
}
function clearFileInput(input) {
  if (input) input.value = '';
}
// The API sends a meeting's times as HH:MM:SS, or null when none was recorded.
function timeForInput(value) {
  return value ? value.slice(0, 5) : '';
}
function itemControls(item) {
  return item.controls.map((x) => x.id).filter(Boolean);
}
function itemClauses(item) {
  return item.clauses.map((x) => x.id).filter(Boolean);
}
function actionsHtml(kind, id, extraClass = '') {
  const cls = ['text-nowrap', 'no-print', extraClass].filter(Boolean).join(' ');
  const sample = canSampleAudits
    ? `<button class="btn btn-outline-success" type="button" data-audit-sample-entity="${esc(kind)}" data-isms-id="${esc(id)}" title="Sample into audit"><i class="bi bi-clipboard2-plus" aria-hidden="true"></i><span class="visually-hidden">Sample into audit</span></button>`
    : '';
  const move =
    canManage && kind === 'document'
      ? `<button class="btn btn-outline-secondary" type="button" data-doc-move="${esc(id)}" title="Move to a folder"><i class="bi bi-folder-symlink" aria-hidden="true"></i><span class="visually-hidden">Move to a folder</span></button>`
      : '';
  const editDelete = canManage
    ? `${move}<button class="btn btn-outline-primary" type="button" data-isms-edit="${esc(kind)}" data-isms-id="${esc(id)}"><i class="bi bi-pencil" aria-hidden="true"></i><span class="visually-hidden">Edit</span></button><button class="btn btn-outline-danger" type="button" data-isms-delete="${esc(kind)}" data-isms-id="${esc(id)}"><i class="bi bi-trash" aria-hidden="true"></i><span class="visually-hidden">Delete</span></button>`
    : '';
  if (!sample && !editDelete) return `<td class="${esc(cls)}"></td>`;
  return `<td class="${esc(cls)}"><div class="btn-group btn-group-sm" role="group">${sample}${editDelete}</div></td>`;
}
function emptyRow(colspan, message) {
  return `<tr><td colspan="${colspan}" class="p-4 small-muted">${esc(message)}</td></tr>`;
}
function findItem(kind, id) {
  const keys = {
    objective: 'objectives',
    document: 'documents',
    org: 'org_nodes',
    asset: 'assets',
    access: 'access_control_matrix',
    effectiveness: 'effectiveness_measures',
    meeting: 'meetings',
  };
  if (!Object.hasOwn(keys, kind)) return null;
  return data[keys[kind]].find((x) => String(x.id) === String(id)) || null;
}

const auditSampleEntityTypes = {
  objective: 'isms_objective',
  document: 'isms_document',
  org: 'isms_org_node',
  asset: 'isms_asset',
  access: 'isms_access_control_matrix',
  effectiveness: 'isms_effectiveness_measure',
  meeting: 'isms_meeting',
};

function objectiveHref(item) {
  return withFramework(`/isms-objective.html?id=${encodeURIComponent(item.id)}`, framework);
}

function documentHref(item) {
  return withFramework(`/isms-document.html?id=${encodeURIComponent(item.id)}`, framework);
}

function accessControlHref(item) {
  return withFramework(`/isms-access.html?id=${encodeURIComponent(item.id)}`, framework);
}

function meetingHref(item) {
  return withFramework(`/isms-meeting.html?id=${encodeURIComponent(item.id)}`, framework);
}

function ismsEntityEvidenceUrl(kind, item) {
  if (kind === 'objective') return objectiveHref(item);
  if (kind === 'document') return documentHref(item);
  if (kind === 'asset') return assetHref(item.id, framework);
  if (kind === 'access') return accessControlHref(item);
  if (kind === 'effectiveness') return effectivenessMeasureHref(item);
  if (kind === 'meeting') return meetingHref(item);
  return null;
}

function ismsSampleTitle(kind, item) {
  if (kind === 'objective') return item.goal;
  if (kind === 'org') return item.name;
  if (kind === 'asset') return item.asset;
  if (kind === 'access') return item.task_action;
  if (kind === 'effectiveness') return item.summary || 'Effectiveness measure';
  // Documents and meetings are named by their titles.
  return item.title;
}

function sampleIsmsEntity(kind, id) {
  const entityType = auditSampleEntityTypes[kind];
  const item = findItem(kind, id);
  openAuditSampleModal({
    me,
    entityType,
    entityId: id,
    title: ismsSampleTitle(kind, item),
    evidenceUrl: ismsEntityEvidenceUrl(kind, item),
    framework,
    statusEl: status,
  });
}
function ensureCancelButton(kind) {
  const form = $(formIds[kind]);
  if (!form || form.querySelector('[data-isms-cancel-edit]')) return;
  const submit = form.querySelector('button[type="submit"]');
  submit.insertAdjacentHTML(
    'afterend',
    ` <button class="btn btn-outline-secondary ms-2" type="button" style="display:none;" data-isms-cancel-edit="${esc(kind)}">Cancel edit</button>`,
  );
}
function setFormMode(kind, item = null) {
  ensureCancelButton(kind);
  if (item) {
    for (const [otherKind, formId] of Object.entries(formIds)) {
      if (otherKind === kind) continue;
      const otherForm = $(formId);
      otherForm.dataset.editingId = '';
      const otherSubmit = otherForm.querySelector('button[type="submit"]');
      if (otherSubmit) otherSubmit.textContent = submitLabels[otherKind][0];
      const otherCancel = otherForm.querySelector('[data-isms-cancel-edit]');
      if (otherCancel) otherCancel.style.display = 'none';
    }
  }
  editState.kind = item ? kind : null;
  editState.id = item?.id || null;
  const form = $(formIds[kind]);
  const submit = form.querySelector('button[type="submit"]');
  if (submit) submit.textContent = item ? submitLabels[kind][1] : submitLabels[kind][0];
  const cancel = form.querySelector('[data-isms-cancel-edit]');
  if (cancel) cancel.style.display = item ? '' : 'none';
  form.dataset.editingId = item?.id || '';
}
function resetForm(kind) {
  const form = $(formIds[kind]);
  form.reset();
  setFormMode(kind, null);
  if (kind === 'document') {
    clearFileInput($('docFile'));
    documentTags = [];
    renderDocumentTags();
    setRichTextEditorValue('docContent', '');
    $('docMediumWrite').checked = true;
    showDocumentMedium();
  }
  if (kind === 'access') renderAccessFormOptions();
  if (kind === 'effectiveness') renderEffectivenessFormOptions();
  if (kind === 'asset') {
    populateAssetCategoryControls();
    renderLicenseOptions();
    renderAssetPlaceOptions();
  }
  if (kind === 'meeting') {
    resetMeetingExternalLinks();
    setMeetingNotesValue('');
  }
  setFormCardVisible(kind, false);
}
function addMeetingExternalLinkRow(title = '', url = '') {
  const holder = $('meetingExternalLinks');
  const row = document.createElement('div');
  row.className = 'meeting-external-link-row row g-2 align-items-start';
  row.innerHTML = `
    <div class="col-12 col-lg-5"><input class="form-control form-control-sm" data-meeting-link-title="1" placeholder="Link title" value="${esc(title || '')}"></div>
    <div class="col-12 col-lg-6"><input class="form-control form-control-sm" data-meeting-link-url="1" type="url" placeholder="https://" value="${esc(url || '')}"></div>
    <div class="col-12 col-lg-1 text-lg-end"><button class="btn btn-sm btn-outline-danger" type="button" data-remove-meeting-link="1" title="Remove link"><i class="bi bi-x-lg" aria-hidden="true"></i><span class="visually-hidden">Remove link</span></button></div>`;
  holder.appendChild(row);
}
function resetMeetingExternalLinks(links = null) {
  const holder = $('meetingExternalLinks');
  holder.innerHTML = '';
  const external = Array.isArray(links)
    ? links.filter((l) => l.link_type === 'external_url' && l.url)
    : [];
  if (external.length) {
    for (const link of external) addMeetingExternalLinkRow(link.title, link.url);
  } else {
    addMeetingExternalLinkRow();
  }
}
function selectedMeetingLinks() {
  const meetingLinks = selectedValues($('meetingDocuments')).map((id) => ({
    link_type: 'isms_document',
    document_id: id,
  }));
  for (const row of Array.from(document.querySelectorAll('.meeting-external-link-row'))) {
    const title = String(row.querySelector('[data-meeting-link-title]')?.value || '').trim();
    const url = String(row.querySelector('[data-meeting-link-url]')?.value || '').trim();
    if (!title && !url) continue;
    if (!url) throw new Error('External meeting links need a URL.');
    meetingLinks.push({ link_type: 'external_url', title: title || null, url });
  }
  return meetingLinks;
}
function accessPayloadFromForm() {
  return {
    task_action: $('accessTaskAction').value,
    service_asset_id: $('accessService').value,
    role_org_node_ids: selectedValues($('accessRole')),
    notes: $('accessNotes').value,
  };
}
function populateEditForm(kind, item) {
  hideAllIsmsForms(kind);
  setFormCardVisible(kind, true);
  setFormMode(kind, item);
  if (kind === 'objective') {
    $('objRequirement').value = item.requirement;
    $('objGoal').value = item.goal;
    $('objMetric').value = item.metric || '';
    $('objOwner').value = item.owner_user_id || '';
    $('objTarget').value = item.completion_target_date || '';
    $('objStart').value = item.start_date || '';
    $('objStatus').value = item.status === 'not_started' ? 'defined' : item.status;
    $('objCompletion').value = item.completion_method || '';
    $('objEvaluation').value = item.evaluation_method || '';
    $('objResourceText').value = item.resource_requirements_text || '';
    setSelectValues($('objResources'), item.resource_user_ids);
    setSelectValues($('objControls'), itemControls(item));
    setSelectValues($('objClauses'), itemClauses(item));
  } else if (kind === 'document') {
    $('docTitle').value = item.title;
    $('docType').value = item.document_type || 'policy';
    $('docUrl').value = item.external_url || '';
    $('docDescription').value = item.description || '';
    $('docFolder').value = item.folder_id || '';
    if (item.folder_id && $('docFolder').value !== item.folder_id) {
      loadDocumentFolders()
        .then(() => {
          if ($('documentForm').dataset.editingId === item.id)
            $('docFolder').value = item.folder_id;
        })
        .catch((err) =>
          toast(status, `Could not load document folder: ${errorText(err)}`, 'warning'),
        );
    }
    documentTags = [...item.tags];
    renderDocumentTags();
    initRichTextEditors($('documentForm'));
    setRichTextEditorValue('docContent', item.content_html || '');
    $('docExistingFile').textContent = item.has_file
      ? `Current file: ${item.filename || 'uploaded file'}`
      : '';
    $(
      item.content_html
        ? 'docMediumWrite'
        : item.has_file
          ? 'docMediumUpload'
          : item.external_url
            ? 'docMediumLink'
            : 'docMediumWrite',
    ).checked = true;
    showDocumentMedium();
    clearFileInput($('docFile'));
    setSelectValues($('docControls'), itemControls(item));
    setSelectValues($('docClauses'), itemClauses(item));
  } else if (kind === 'org') {
    $('orgParent').value = item.parent_id || '';
    $('orgName').value = item.name;
    $('orgType').value = item.node_type;
    $('orgDescription').value = item.description || '';
    setSelectValues($('orgUsers'), item.people.map((x) => x?.user?.id).filter(Boolean));
    setSelectValues($('orgControls'), itemControls(item));
    setSelectValues($('orgClauses'), itemClauses(item));
  } else if (kind === 'asset') {
    $('assetName').value = item.asset;
    populateAssetCategoryControls(item.category_id, item.subcategory_id);
    renderLicenseOptions();
    $('assetLicense').value = item.license_id || '';
    $('assetOwner').value = item.owner_org_node_id || '';
    $('assetDescription').value = item.description || '';
    renderAssetPlaceOptions();
    $('assetStatus').value = item.status;
    $('assetLocation').value = item.location_id || '';
    $('assetVendor').value = item.vendor_id || '';
    $('assetManufacturer').value = item.manufacturer;
    $('assetModel').value = item.model;
    $('assetEra').value = item.era;
    $('assetPurchasedFrom').value = item.purchased_from;
    $('assetPurchaseDate').value = item.purchase_date || '';
    $('assetPurchaseReference').value = item.purchase_reference;
    $('assetPurchaseCost').value = item.purchase_cost ?? '';
    $('assetPurchaseCurrency').value = item.purchase_currency;
    $('assetWarranty').value = item.warranty_expires_on || '';
    $('assetQuantity').value = item.quantity ?? '';
    $('assetThreshold').value = item.low_stock_threshold ?? '';
    setSelectValues($('assetControls'), itemControls(item));
    setSelectValues($('assetClauses'), itemClauses(item));
  } else if (kind === 'access') {
    renderAccessFormOptions();
    $('accessTaskAction').value = item.task_action;
    $('accessService').value = item.service_asset_id;
    setSelectValues($('accessRole'), item.role_org_node_ids);
    $('accessNotes').value = item.notes || '';
  } else if (kind === 'effectiveness') {
    $('effSummary').value = item.summary;
    $('effDescription').value = item.description || '';
    $('effMetricKey').value = item.metric_key || '';
    renderEffectivenessFormOptions();
    $('effSourceType').value = item.source_type;
    if ($('effSourceType').value !== item.source_type) $('effSourceType').value = 'other';
    $('effThresholdOperator').value = item.threshold_operator || '';
    $('effTargetValue').value = item.target_value ?? '';
    $('effTargetUnit').value = item.target_unit;
    measureExampleUpdate();
    $('effOwner').value = item.owner_user_id || '';
    $('effFrequency').value = item.frequency || '';
    $('effNotes').value = item.notes || '';
    setSelectValues($('effControls'), itemControls(item));
  } else if (kind === 'meeting') {
    $('meetingTitle').value = item.title;
    $('meetingDate').value = item.date;
    $('meetingStart').value = timeForInput(item.start_time);
    $('meetingEnd').value = timeForInput(item.end_time);
    setSelectValues($('meetingAttendees'), item.attendee_user_ids);
    setSelectValues($('meetingApologies'), item.apology_user_ids);
    setSelectValues($('meetingPersonAttendees'), item.attendee_person_ids);
    setSelectValues($('meetingPersonApologies'), item.apology_person_ids);
    setSelectValues(
      $('meetingDocuments'),
      item.links
        .filter((l) => l.link_type === 'isms_document' && l.document_id)
        .map((l) => l.document_id),
    );
    resetMeetingExternalLinks(item.links);
    setMeetingNotesValue(item.agenda_minutes_notes);
    setSelectValues($('meetingControls'), itemControls(item));
    setSelectValues($('meetingClauses'), itemClauses(item));
  }
  const card = $(
    kind === 'access'
      ? 'accessControlFormCard'
      : kind === 'effectiveness'
        ? 'effectivenessFormCard'
        : `${kind}FormCard`,
  );
  if (card) card.style.display = '';
  formIds[kind] && $(formIds[kind])?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
async function saveIsms(kind, createPayload, editingId = null) {
  const ep = endpoints[kind];
  const base = `/api/v1/isms/${ep}`;
  if (editingId)
    return apiPatch(
      `${base}/${encodeURIComponent(editingId)}?framework=${encodeURIComponent(framework)}`,
      createPayload,
    );
  return apiPost(`${base}?framework=${encodeURIComponent(framework)}`, createPayload);
}
async function deleteIsms(kind, id) {
  const ep = endpoints[kind];
  const item = findItem(kind, id);
  const label = item?.display || item?.title || item?.name || item?.asset || item?.goal;
  if (
    !(await confirmAction({
      title: `Delete ${label}`,
      message: 'Delete the ISMS record and its ISMS links?',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return;
  await apiDelete(
    `/api/v1/isms/${ep}/${encodeURIComponent(id)}?framework=${encodeURIComponent(framework)}`,
  );
  if (editState.id === id && editState.kind === kind) resetForm(kind);
  await reloadAfter('ISMS item deleted');
}

function renderOverview() {
  const root = $('overviewCards');

  const link = (href) => esc(withFramework(href, framework));
  const button = ({ label, href, x, y, w, h, lines = null }) => {
    const textLines = Array.isArray(lines) && lines.length ? lines : [label];
    const centreX = x + w / 2;
    const firstY = y + h / 2 - (textLines.length - 1) * 7 + 4;
    const tspans = textLines
      .map(
        (line, idx) =>
          `<tspan x="${centreX}" ${idx ? 'dy="14"' : `y="${firstY}"`}>${esc(line)}</tspan>`,
      )
      .join('');
    return `<a class="isms-flow-button" href="${link(href)}" aria-label="Open ${esc(label)}">
      <rect class="isms-flow-button-bg" x="${x}" y="${y}" width="${w}" height="${h}" rx="8"></rect>
      <text class="isms-flow-button-label" text-anchor="middle">${tspans}</text>
    </a>`;
  };

  root.className = 'row g-3';
  root.innerHTML = `<div class="col-12">
    <div class="card isms-flow-card">
      <div class="card-header d-flex flex-wrap gap-2 align-items-center justify-content-between">
        <div>
          <div class="fw-bold">ISMS navigation flow</div>
        </div>
      </div>
      <div class="card-body">
        <div class="isms-flow-wrap">
          <svg class="isms-flow-svg" viewBox="0 0 1120 560" role="img" aria-labelledby="ismsFlowTitle ismsFlowDesc" preserveAspectRatio="xMidYMid meet">
            <title id="ismsFlowTitle">Keen ISMS circular navigation flow</title>
            <desc id="ismsFlowDesc">Clickable ISMS flow from the ISMS management section to the compliance framework, sources, evidence and diary entries, audits, and back to ISMS management.</desc>
            <defs>
              <marker id="ismsFlowArrow" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="10" markerHeight="10" orient="auto-start-reverse">
                <path class="isms-flow-arrow-head" d="M 1 1 L 11 6 L 1 11 z"></path>
              </marker>
              <marker id="ismsFlowHintArrow" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="10" markerHeight="10" orient="auto-start-reverse">
                <path class="isms-flow-hint-arrow-head" d="M 1 1 L 11 6 L 1 11 z"></path>
              </marker>
            </defs>

            <path class="isms-flow-connector" marker-end="url(#ismsFlowArrow)" d="M 355 166 H 314"></path>
            <path class="isms-flow-connector" marker-end="url(#ismsFlowArrow)" d="M 314 286 H 370 V 336 H 427"></path>
            <path class="isms-flow-connector" marker-end="url(#ismsFlowArrow)" d="M 583 336 H 700"></path>
            <path class="isms-flow-connector" marker-end="url(#ismsFlowArrow)" d="M 805 285 V 189"></path>
            <path class="isms-flow-connector" marker-end="url(#ismsFlowArrow)" d="M 827 156 H 781"></path>
            <path class="isms-flow-pulse" d="M 355 166 H 205 V 286 H 370 V 336 H 805 V 156 H 781"></path>

            <g class="isms-flow-section isms-flow-main">
              <rect class="isms-flow-section-bg" x="355" y="48" width="426" height="230" rx="18"></rect>
              <text class="isms-flow-section-title" x="568" y="88" text-anchor="middle">Strategy and planning</text>
              ${button({ label: 'Objectives', href: '/isms.html?tab=objectives', x: 384, y: 100, w: 110, h: 34 })}
              ${button({ label: 'Risks', href: '/risks.html', x: 506, y: 100, w: 138, h: 34 })}
              ${button({ label: 'PESTLE(E)', href: '/pestle.html', x: 656, y: 100, w: 96, h: 34 })}
              ${button({ label: 'Org chart', href: '/isms.html?tab=org', x: 384, y: 146, w: 110, h: 34 })}
              ${button({ label: 'People & vendors / 3rd parties', href: '/assurance.html', x: 506, y: 146, w: 138, h: 34, lines: ['People & vendors', '/ 3rd parties'] })}
              ${button({ label: 'Asset matrix', href: '/isms.html?tab=assets', x: 656, y: 146, w: 96, h: 34 })}
              ${button({ label: 'Policies & processes', href: '/isms.html?tab=documents', x: 384, y: 196, w: 174, h: 34 })}
              ${button({ label: 'Access control matrix', href: '/isms.html?tab=access', x: 570, y: 196, w: 182, h: 34, lines: ['Access control', 'matrix'] })}
              ${button({ label: 'Effectiveness measures', href: '/isms.html?tab=effectiveness', x: 384, y: 238, w: 140, h: 34, lines: ['Effectiveness', 'measures'] })}
              ${featureEnabled(me, 'swot') ? button({ label: 'SWOT', href: '/isms.html?tab=swot', x: 536, y: 238, w: 70, h: 34 }) : ''}
              ${featureEnabled(me, 'legal_register') ? button({ label: 'Legal register', href: '/legal-register.html', x: 618, y: 238, w: 134, h: 34 }) : ''}
            </g>

            <g class="isms-flow-section isms-flow-compliance">
              <rect class="isms-flow-section-bg" x="96" y="155" width="218" height="178" rx="16"></rect>
              <text class="isms-flow-section-title isms-flow-section-title-sm" x="205" y="184" text-anchor="middle">Compliance framework</text>
              <path class="isms-flow-inner-connector" marker-end="url(#ismsFlowArrow)" d="M 205 242 V 267"></path>
              ${button({ label: 'Clauses', href: '/clauses.html', x: 134, y: 206, w: 142, h: 34 })}
              ${button({ label: 'Controls', href: '/controls.html', x: 134, y: 268, w: 142, h: 34 })}
            </g>

            <g class="isms-flow-section">
              <rect class="isms-flow-section-bg" x="427" y="303" width="156" height="66" rx="14"></rect>
              ${button({ label: 'Sources', href: '/sources.html', x: 456, y: 319, w: 98, h: 34 })}
            </g>

            <g class="isms-flow-section">
              <rect class="isms-flow-section-bg" x="700" y="285" width="210" height="102" rx="16"></rect>
              <text class="isms-flow-section-title isms-flow-section-title-sm" x="805" y="312" text-anchor="middle">Evidence records</text>
              ${button({ label: 'Evidence', href: '/events.html', x: 722, y: 331, w: 82, h: 34 })}
              ${button({ label: 'Diary', href: '/events.html?source=diary', x: 814, y: 331, w: 74, h: 34 })}
            </g>

            <g class="isms-flow-section">
              <rect class="isms-flow-section-bg" x="827" y="123" width="158" height="66" rx="14"></rect>
              ${button({ label: 'Audits', href: '/audits.html', x: 858, y: 139, w: 96, h: 34 })}
            </g>
          </svg>
        </div>
      </div>
    </div>
  </div>`;
}
let objectiveMovePending = false;
function renderObjectivePlanning() {
  const view = $('objectivesView').value;
  $('objectivesTable').hidden = view !== 'table';
  $('objectivesPlanning').hidden = view === 'table';
  $('objectivesPlanningHint').hidden = view !== 'kanban' || !canManage;
  if (view === 'table') return;
  const visible = new Set(
    [...rows.objectives.querySelectorAll('tr[data-isms-id]')]
      .filter((row) => row.style.display !== 'none')
      .map((row) => row.dataset.ismsId),
  );
  const items = data.objectives
    .filter((row) => visible.has(String(row.id)))
    .map((row) => normalise(row, true));
  if (view === 'timeline') renderTimeline($('objectivesPlanningView'), items, framework);
  else
    renderBoard($('objectivesPlanningView'), items, {
      view: 'kanban',
      framework,
      onMove: canManage ? moveObjective : null,
    });
}
async function moveObjective(id, nextStatus) {
  if (objectiveMovePending) {
    renderObjectivePlanning();
    return;
  }
  objectiveMovePending = true;
  $('objectivesPlanningView').setAttribute('aria-busy', 'true');
  try {
    await apiPatch(
      `/api/v1/isms/objectives/${encodeURIComponent(id)}?framework=${encodeURIComponent(framework)}`,
      { status: nextStatus },
    );
    await ensureSection('objectives', { force: true });
    const card = [...$('objectivesPlanningView').querySelectorAll('[data-drag-id]')].find(
      (node) => node.dataset.dragId === id,
    );
    card?.classList.add('planning-saved');
    toast(status, `Status changed to ${label(nextStatus)}.`, 'success');
  } catch (error) {
    renderObjectivePlanning();
    let message = errorText(error);
    try {
      await ensureSection('objectives', { force: true });
    } catch {
      message += ' Unable to refresh objectives; reload before trying again.';
    }
    toast(status, message, 'danger');
  } finally {
    objectiveMovePending = false;
    $('objectivesPlanningView').removeAttribute('aria-busy');
  }
}
$('objectivesView').addEventListener('change', () => {
  renderObjectivePlanning();
  const url = new URL(location.href);
  url.searchParams.set('view', $('objectivesView').value);
  history.replaceState(null, '', url.pathname + url.search + url.hash);
});
function renderObjectives() {
  const items = data.objectives;
  setCount('objectivesCount', items.length);
  rows.objectives.innerHTML =
    items
      .map(
        (
          o,
        ) => `<tr data-isms-row="objective" data-isms-id="${esc(o.id)}" data-objective-status="${esc(normalise(o, true).status)}">
    <td class="wrap"><div class="fw-semibold"><a href="${esc(objectiveHref(o))}">${esc(shorten(o.goal, 150))}</a></div><div class="small-muted">${esc(shorten(o.requirement || '', 160))}</div></td>
    <td class="wrap">${esc(shorten(o.metric || '-', 180))}</td>
    <td class="isms-objectives-owner-cell">${objectiveUserPill(o.owner)}</td>
    <td class="wrap">${esc(isoDateToDisplay(o.completion_target_date) || '-')}</td>
    <td class="isms-objectives-resources-cell">${objectiveUserBadges(o.resource_users)}<div class="small-muted">${esc(shorten(o.resource_requirements_text || '', 100))}</div></td>
    <td class="wrap">${controlBadges(o.controls, framework)}</td><td class="wrap">${clauseBadges(o.clauses, framework)}</td>${actionsHtml('objective', o.id, 'isms-objectives-actions')}
  </tr>`,
      )
      .join('') || emptyRow(8, 'No ISMS objectives yet.');
  applyIsmsTableFilter($('objectivesTableFilter'));
}

// Where a document is filed, under its title when every document is listed.
// A folder the tree does not know yet, such as one added in another session,
// shows nothing until the folders reload.
function documentFolderLine(doc, view) {
  const path = view === ALL && doc.folder_id ? documentFolderPanel.pathOf(doc.folder_id) : [];
  return path.length
    ? `<div class="small-muted fw-normal"><i class="bi bi-folder2 me-1" aria-hidden="true"></i>${esc(path.join(' › '))}</div>`
    : '';
}

function renderDocuments() {
  documentFolderPanel.setItems(
    data.documents.map((doc) => ({ id: doc.id, name: doc.title, folder_id: doc.folder_id })),
  );
  documentFolderPanel.setCounts({
    all: data.documents.length,
    unfiled: data.documents.filter((doc) => !doc.folder_id).length,
  });
  renderDocumentFolderPath();
  const view = documentFolderPanel.selected();
  const items = data.documents.filter((doc) => view === ALL || (doc.folder_id || UNFILED) === view);
  setCount('documentsCount', items.length);
  const tags = [...new Set(items.flatMap((item) => item.tags))].sort();
  $('docTagCloud').innerHTML = tags.length
    ? `<button type="button" class="btn btn-sm ${documentTagFilter ? 'btn-outline-secondary' : 'btn-secondary'} rounded-pill me-1 mb-1" data-filter-doc-tag="">All</button>${tags.map((tag) => tagChip(tag)).join('')}`
    : '';
  rows.documents.innerHTML =
    items
      .filter((item) => !documentTagFilter || item.tags.includes(documentTagFilter))
      .map(
        (
          d,
        ) => `<tr data-isms-row="document"${canManage ? ` draggable="true" data-folder-item="${esc(d.id)}"` : ''}>
    <td class="fw-semibold wrap"><a href="${esc(documentHref(d))}">${esc(d.title)}</a>${documentFolderLine(d, view)}<div class="small">${d.tags.map((tag) => `<span class="badge text-bg-${documentTagColor(tag)} me-1">${esc(tag)}</span>`).join('')}</div></td><td>${esc(d.document_type || '-')}</td><td>${d.content_html ? '<span class="badge text-bg-primary">Written in Keen</span> ' : ''}${diagramBadge(d)}${docLink(d)}</td>
    <td class="wrap small-muted">${esc(shorten(d.description || '', 180) || '-')}</td><td>${controlBadges(d.controls, framework, { tab: '' })}</td><td>${clauseBadges(d.clauses, framework)}</td><td class="small-muted">${esc(fmtTs(d.updated_at))}</td>${actionsHtml('document', d.id)}
  </tr>`,
      )
      .join('') ||
    emptyRow(8, view === ALL ? 'No ISMS documents yet.' : 'No documents are filed here.');
}

function renderOrg() {
  const items = data.org_nodes;
  setCount('orgCount', items.length);
  rows.org.innerHTML =
    items
      .map(
        (n) => `<tr data-isms-row="org">
    <td class="fw-semibold">${esc(n.name)}</td><td>${esc(n.parent?.name || 'Root')}</td><td>${esc(n.node_type)}</td><td>${userBadges(n.people)}</td><td class="wrap small-muted">${esc(shorten(n.description || '', 160) || '-')}</td><td>${controlBadges(n.controls, framework)}</td><td>${clauseBadges(n.clauses, framework)}</td>${actionsHtml('org', n.id)}
  </tr>`,
      )
      .join('') || emptyRow(8, 'No organisation chart nodes yet.');
}

function orgDisplayName(node) {
  const people = names(node.people);
  return `${node.name}${people && people !== '-' ? ` (${people})` : ''}`;
}

function buildOrgHierarchy(items) {
  const nodes = new Map();
  const root = { id: 'root', name: 'ISMS organisation', node_type: 'root', children: [] };
  for (const item of items) nodes.set(String(item.id), { ...item, children: [] });
  for (const node of nodes.values()) {
    const parentId = node.parent_id;
    const parent = parentId ? nodes.get(String(parentId)) : null;
    if (parent && parent.id !== node.id) parent.children.push(node);
    else root.children.push(node);
  }
  const sortTree = (node) => {
    node.children = node.children.sort((a, b) =>
      String(a.name).localeCompare(String(b.name), undefined, { numeric: true }),
    );
    node.children.forEach(sortTree);
  };
  sortTree(root);
  return root;
}

function wrapSvgLabel(text, maxChars = 26, maxLines = 2) {
  const raw = String(text).trim();
  const words = raw.split(/\s+/);
  const lines = [];
  let line = '';
  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word;
    if (candidate.length <= maxChars || !line) {
      line = candidate;
      continue;
    }
    lines.push(line);
    line = word;
    if (lines.length === maxLines) break;
  }
  if (line && lines.length < maxLines) lines.push(line);
  const joined = lines.join(' ');
  if (joined !== raw && lines.length) {
    const lastIdx = Math.min(lines.length, maxLines) - 1;
    let last = lines[lastIdx];
    while (last.length > Math.max(1, maxChars - 1)) last = last.slice(0, -1);
    lines[lastIdx] = `${last.replace(/[.…]+$/, '')}…`;
  }
  return lines;
}

function orgNodeSubtitle(node) {
  const people = names(node.people);
  return [node.node_type, people && people !== '-' ? people : ''].filter(Boolean).join(' · ');
}

function renderOrgChart() {
  const el = $('orgChartViz');
  const items = data.org_nodes;
  el.innerHTML = '';
  if (!items.length) {
    el.innerHTML = '<div class="p-4 small-muted">No organisation chart nodes yet.</div>';
    return;
  }
  if (!window.d3) {
    el.innerHTML = '<div class="p-4 small-muted">D3 is not available.</div>';
    return;
  }
  const d3 = window.d3;
  const treeData = buildOrgHierarchy(items);
  const root = d3.hierarchy(treeData);
  const nodeBox = { width: 240, height: 76, rx: 12 };
  const nodeXSpacing = 275;
  const nodeYSpacing = 132;
  const width = Math.max(920, el.clientWidth || 920);
  const margin = { top: 48, right: 96, bottom: 64, left: 96 };
  const tree = d3.tree().nodeSize([nodeXSpacing, nodeYSpacing]);
  tree(root);
  const nodes = root.descendants();
  const minX = d3.min(nodes, (d) => d.x) || 0;
  const maxX = d3.max(nodes, (d) => d.x) || 0;
  const minY = d3.min(nodes, (d) => d.y) || 0;
  const maxY = d3.max(nodes, (d) => d.y);
  const viewW = Math.max(width, maxX - minX + margin.left + margin.right + nodeBox.width);
  const viewH = Math.max(420, maxY - minY + margin.top + margin.bottom + nodeBox.height);
  const initialTranslateX = margin.left + nodeBox.width / 2 - minX;
  const initialTranslateY = margin.top + nodeBox.height / 2 - minY;
  const svg = d3
    .select(el)
    .append('svg')
    .attr('width', '100%')
    .attr('height', viewH)
    .attr('viewBox', `0 0 ${viewW} ${viewH}`)
    .attr('role', 'img')
    .attr('aria-label', 'ISMS organisation chart hierarchy');
  const g = svg
    .append('g')
    .attr('transform', `translate(${initialTranslateX},${initialTranslateY})`);
  const link = d3
    .linkVertical()
    .x((d) => d.x)
    .y((d) => d.y);
  g.append('g')
    .attr('fill', 'none')
    .attr('stroke', 'currentColor')
    .attr('stroke-opacity', 0.32)
    .attr('stroke-width', 1.6)
    .selectAll('path')
    .data(root.links())
    .join('path')
    .attr('d', link);
  const node = g
    .append('g')
    .selectAll('g')
    .data(nodes)
    .join('g')
    .attr('transform', (d) => `translate(${d.x},${d.y})`);
  node
    .append('rect')
    .attr('x', -nodeBox.width / 2)
    .attr('y', -nodeBox.height / 2)
    .attr('width', nodeBox.width)
    .attr('height', nodeBox.height)
    .attr('rx', nodeBox.rx)
    .attr('class', (d) => (d.depth === 0 ? 'isms-org-node isms-org-node-root' : 'isms-org-node'));
  node.each(function drawNodeLabel(d) {
    const nodeGroup = d3.select(this);
    const titleLines = wrapSvgLabel(d.data.name, 28, 2);
    const subtitleLines = wrapSvgLabel(orgNodeSubtitle(d.data), 34, 1).filter((line) => line);
    const titleStart = titleLines.length > 1 ? -18 : -12;
    titleLines.forEach((line, idx) => {
      nodeGroup
        .append('text')
        .attr('text-anchor', 'middle')
        .attr('dy', `${titleStart + idx * 14}px`)
        .attr('class', 'isms-org-node-title')
        .text(line);
    });
    if (subtitleLines.length) {
      nodeGroup
        .append('text')
        .attr('text-anchor', 'middle')
        .attr('dy', `${titleLines.length > 1 ? 20 : 15}px`)
        .attr('class', 'isms-org-node-subtitle')
        .text(subtitleLines[0]);
    }
  });
  node.append('title').text((d) => orgDisplayName(d.data));
  const zoom = d3
    .zoom()
    .scaleExtent([0.35, 3])
    .on('zoom', (event) => g.attr('transform', event.transform));
  svg.call(zoom);
  const initial = d3.zoomIdentity.translate(initialTranslateX, initialTranslateY).scale(1);
  svg.call(zoom.transform, initial);
  const zoomIn = $('orgChartZoomIn');
  const zoomOut = $('orgChartZoomOut');
  const zoomReset = $('orgChartZoomReset');
  if (zoomIn) zoomIn.onclick = () => svg.transition().duration(140).call(zoom.scaleBy, 1.2);
  if (zoomOut)
    zoomOut.onclick = () =>
      svg
        .transition()
        .duration(140)
        .call(zoom.scaleBy, 1 / 1.2);
  if (zoomReset)
    zoomReset.onclick = () => svg.transition().duration(160).call(zoom.transform, initial);
}

// An asset's model and where it is held, as one line under its name.
function assetModelLine(a) {
  const model = [a.manufacturer, a.model, a.era && `(${a.era})`].filter(Boolean).join(' ');
  return [model, a.location?.name].filter(Boolean).join(' · ');
}
// How many units are left of an asset counted in stock, flagged when they are
// low or more are assigned than it holds.
function stockCell(a) {
  const stock = a.stock;
  if (!stock) return '<span class="small-muted">-</span>';
  let flag = '';
  if (stock.over_allocated) flag = ' <span class="badge text-bg-danger">Over-allocated</span>';
  else if (stock.low) flag = ' <span class="badge text-bg-warning">Low stock</span>';
  return `${esc(`${stock.available} of ${stock.quantity} left`)}${flag}`;
}
function renderAssets() {
  const items = data.assets;
  setCount('assetsCount', items.length);
  rows.assets.innerHTML =
    items
      .map((a) => {
        const line = assetModelLine(a);
        return `<tr data-isms-row="asset">
    <td class="fw-semibold"><a href="${esc(assetHref(a.id, framework))}">${esc(a.asset)}</a>${line ? `<div class="small-muted fw-normal">${esc(line)}</div>` : ''}</td>
    <td><span class="badge ${a.status === 'active' ? 'badge-soft' : 'text-bg-secondary'}">${esc(a.status_label)}</span></td>
    <td>${esc(a.category_name || '-')}</td>
    <td>${esc(a.subcategory_name || '-')}</td>
    <td>${esc(licenseLabel(a.license_name || a.license))}${termBadge(a.license_term)}</td>
    <td>${esc(a.owner_org_node?.name || '-')}</td>
    <td class="text-nowrap">${stockCell(a)}</td>
    <td class="wrap small-muted">${esc(shorten(a.description || '', 160) || '-')}</td>
    <td>${Number(a.risk_count || 0)}</td>
    <td>${controlBadges(a.controls, framework)}</td><td>${clauseBadges(a.clauses, framework)}</td>${actionsHtml('asset', a.id)}
  </tr>`;
      })
      .join('') || emptyRow(12, 'No assets yet.');
}

function accessServiceLabel(item) {
  return item.service?.asset || 'Service';
}

function accessRoles(item) {
  return item.roles;
}

function accessRoleColumns(items = []) {
  const out = [];
  const seen = new Set();
  const add = (role) => {
    const id = role.id;
    if (!id || seen.has(String(id))) return;
    seen.add(String(id));
    out.push(role);
  };
  for (const node of meta.org_nodes) {
    const type = node.node_type.toLowerCase();
    if (!type || type === 'role') add(node);
  }
  for (const entry of items) {
    for (const role of accessRoles(entry)) add(role);
  }
  return out.sort((a, b) =>
    String(a.name || '').localeCompare(String(b.name || ''), undefined, { numeric: true }),
  );
}

function accessKeyLabel(item) {
  const roles = accessRoles(item)
    .map((role) => role.name)
    .filter(Boolean)
    .join(', ');
  return [item.task_action, accessServiceLabel(item), roles, item?.notes || '']
    .filter(Boolean)
    .join(' · ');
}

function noteTooltipHtml(notes, label = 'Notes') {
  const text = String(notes || '').trim();
  if (!text) return '<span class="small-muted">-</span>';
  return `<button class="btn btn-sm btn-outline-secondary isms-note-tooltip-trigger" type="button" data-bs-toggle="tooltip" data-bs-placement="left" title="${esc(text)}" aria-label="${esc(`${label}: ${text}`)}"><i class="bi bi-card-text" aria-hidden="true"></i><span class="visually-hidden">${esc(label)}</span></button>`;
}

function initIsmsTooltips(root = document) {
  if (!window.bootstrap?.Tooltip || !root) return;
  root.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((el) => {
    new window.bootstrap.Tooltip(el, { container: 'body', trigger: 'hover focus' });
  });
}

function accessRoleCellHtml(entry, roleId) {
  const roles = accessRoles(entry);
  const matched = roles.find((role) => String(role.id) === String(roleId));
  if (!matched)
    return '<td class="isms-app-cell isms-app-cell-empty isms-access-role-cell" data-sort=""></td>';
  const name = matched.name;
  return `<td class="isms-app-cell isms-access-cell-linked isms-access-role-cell text-center" data-sort="1" title="${esc(name)}"><span aria-label="${esc(name)} included">✓</span><span class="visually-hidden"> ${esc(name)}</span></td>`;
}

function renderAccessControlMatrix() {
  const items = data.access_control_matrix;
  const roleColumns = accessRoleColumns(items);
  const head = $('accessMatrixHead');
  setCount('accessControlCount', items.length);
  if (head) {
    head.innerHTML = `<tr><th class="text-center isms-app-head-group">Service</th><th class="text-center isms-app-head-linkage">Task/action</th>${roleColumns.map((role) => `<th class="text-center isms-access-role-heading" title="${esc(role.name)}">${esc(role.name)}</th>`).join('')}<th class="text-center isms-access-notes-head" title="Notes">Notes</th><th class="text-center no-print isms-access-actions-head">Actions</th></tr>`;
  }
  if (!items.length) {
    rows.access.innerHTML = emptyRow(roleColumns.length + 4, 'No access control matrix rows yet.');
    return;
  }
  const grouped = [];
  for (const entry of items) {
    const serviceId = entry.service_asset_id;
    let group = grouped.find((g) => String(g.id) === String(serviceId));
    if (!group) {
      group = { id: serviceId, name: accessServiceLabel(entry), rows: [] };
      grouped.push(group);
    }
    group.rows.push(entry);
  }
  grouped.sort((a, b) =>
    String(a.name).localeCompare(String(b.name), undefined, { numeric: true }),
  );
  rows.access.innerHTML = grouped
    .map((group) =>
      group.rows
        .map((entry, idx) => {
          const serviceHref = entry.service?.id ? assetHref(entry.service.id, framework) : '';
          const serviceCell =
            idx === 0
              ? `<td class="isms-app-group" rowspan="${group.rows.length}" data-sort="${esc(group.name)}"><span>${serviceHref ? `<a class="link-light" href="${esc(serviceHref)}">${esc(group.name)}</a>` : esc(group.name)}</span></td>`
              : '';
          return `<tr data-isms-row="access" data-isms-filter-text="${esc(accessKeyLabel(entry))}">
      ${serviceCell}
      <td class="wrap isms-app-key-linkage" data-sort="${esc(entry.task_action)}"><div class="fw-semibold"><a href="${esc(accessControlHref(entry))}">${esc(entry.task_action)}</a></div></td>
      ${roleColumns.map((role) => accessRoleCellHtml(entry, role.id)).join('')}
      <td class="text-center small-muted isms-access-notes" data-sort="${esc(entry.notes || '')}">${noteTooltipHtml(entry.notes, 'Access row notes')}</td>
      ${actionsHtml('access', entry.id, 'isms-access-actions')}
    </tr>`;
        })
        .join(''),
    )
    .join('');
  initIsmsTooltips(rows.access);
}

function measureTitle(item) {
  return item?.summary || 'Effectiveness measure';
}

function effectivenessMeasureHref(item) {
  return withFramework(
    `/isms-effectiveness-measure.html?id=${encodeURIComponent(item.id)}`,
    framework,
  );
}

function effectivenessMetricHref(entry) {
  return withFramework(
    `/isms-effectiveness-metric.html?id=${encodeURIComponent(entry.id)}`,
    framework,
  );
}

function metricValueHtml(entry, measure) {
  if (!entry) return '<span class="small-muted">No metric entries yet.</span>';
  const period =
    entry.period || [entry.period_start || '', entry.period_end || ''].filter(Boolean).join(' → ');
  const source = entry.source_url
    ? `<a href="${esc(safeExternalHref(entry.source_url) || '#')}" target="_blank" rel="noopener noreferrer">${esc(entry.source_title || entry.source_type)}</a>`
    : esc(entry.source_title || entry.source_type);
  const eventLink = entry.source_event_id
    ? ` · <a class="font-monospace" href="${esc(withFramework(`/event.html?id=${encodeURIComponent(entry.source_event_id)}`, framework))}" title="Open Keen event">${esc(entry.source_event_id)}</a>`
    : '';
  const valueHtml = effectivenessMetricValueHtml(entry, measure, {
    href: effectivenessMetricHref(entry),
    fallback: 'Metric entry',
  });
  const thresholdHtml = effectivenessMetricThresholdBadgeHtml(measure, entry);
  return `<div>${valueHtml}${thresholdHtml}</div><div class="small-muted">${esc(period || 'No period')} · ${source}${eventLink}</div>`;
}

function metricHistoryLinkHtml(item) {
  const count = Number(item?.metric_entry_count || 0);
  if (!count) return '';
  const label = `${count} metric ${count === 1 ? 'entry' : 'entries'}`;
  return `<div class="small-muted mt-1"><a href="${esc(effectivenessMeasureHref(item))}#metrics">${esc(label)} in metric history</a></div>`;
}

// A quiz's measure records the quiz's results and changes from the quiz.
function quizHref(quiz) {
  return withFramework(`/quiz.html?id=${encodeURIComponent(quiz.id)}`, framework);
}

function effectivenessActionsHtml(item) {
  const open = `<a class="btn btn-outline-primary" href="${esc(effectivenessMeasureHref(item))}" title="Open effectiveness measure"><i class="bi bi-box-arrow-up-right" aria-hidden="true"></i><span class="visually-hidden">Open</span></a>`;
  const editable = canManage && !item.quiz;
  const record = editable
    ? `<button class="btn btn-outline-secondary" type="button" data-effectiveness-record="${esc(item.id)}" title="Record metric entry"><i class="bi bi-plus-circle" aria-hidden="true"></i><span class="visually-hidden">Record metric entry</span></button>`
    : '';
  const sample = canSampleAudits
    ? `<button class="btn btn-outline-success" type="button" data-audit-sample-entity="effectiveness" data-isms-id="${esc(item.id)}" title="Sample into audit"><i class="bi bi-clipboard2-plus" aria-hidden="true"></i><span class="visually-hidden">Sample into audit</span></button>`
    : '';
  const editDelete = editable
    ? `<button class="btn btn-outline-primary" type="button" data-isms-edit="effectiveness" data-isms-id="${esc(item.id)}"><i class="bi bi-pencil" aria-hidden="true"></i><span class="visually-hidden">Edit</span></button><button class="btn btn-outline-danger" type="button" data-isms-delete="effectiveness" data-isms-id="${esc(item.id)}"><i class="bi bi-trash" aria-hidden="true"></i><span class="visually-hidden">Delete</span></button>`
    : '';
  return `<td class="text-nowrap no-print isms-effectiveness-actions"><div class="btn-group btn-group-sm" role="group">${open}${record}${sample}${editDelete}</div></td>`;
}

function effectivenessFilterText(item) {
  const entryBits = item.metric_entries.flatMap((entry) => [
    entry?.value_display,
    entry?.source_type,
    entry?.source_title,
    entry?.source_reference,
  ]);
  return [
    item.summary,
    item.description,
    item.source_type,
    item.metric_key,
    item.target_display,
    item.owner?.username,
    item.frequency,
    item.notes,
    item.latest_entry?.value_display,
    item.latest_entry?.source_type,
    item.latest_entry?.source_title,
    ...entryBits,
    ...item.controls.map((c) => `${c.ref || ''} ${c.title || ''}`),
  ]
    .filter(Boolean)
    .join(' · ');
}

function renderEffectivenessMeasures() {
  const items = data.effectiveness_measures;
  setCount('effectivenessCount', items.length);
  rows.effectiveness.innerHTML =
    items
      .map(
        (
          item,
        ) => `<tr data-isms-row="effectiveness" data-isms-id="${esc(item.id)}" data-isms-filter-text="${esc(effectivenessFilterText(item))}">
    <td class="wrap"><div class="fw-semibold"><a href="${esc(effectivenessMeasureHref(item))}">${esc(shorten(item.summary || 'Effectiveness measure', 140))}</a></div>${item.description ? `<div class="small-muted whitespace-pre-wrap mt-1">${esc(shorten(item.description, 260))}</div>` : ''}${item.metric_key ? `<div class="small-muted mt-1"><code>${esc(item.metric_key)}</code></div>` : ''}${item.quiz ? `<div class="small-muted mt-1"><i class="bi bi-patch-question me-1" aria-hidden="true"></i>Results of the quiz <a href="${esc(quizHref(item.quiz))}">${esc(item.quiz.title)}</a></div>` : ''}</td>
    <td class="wrap">${measureSourceHtml(item)}</td>
    <td class="wrap">${metricValueHtml(item.latest_entry, item)}${metricHistoryLinkHtml(item)}</td>
    <td>${esc(item.target_display || '-')}</td>
    <td>${userPillHtml(item.owner)}</td>
    <td class="wrap">${controlBadges(item.controls, framework, { tab: '' })}</td>
    ${effectivenessActionsHtml(item)}
  </tr>`,
      )
      .join('') || emptyRow(7, 'No effectiveness measures yet.');
  initIsmsTooltips(rows.effectiveness);
}

function measureSourceHtml(item) {
  const source = String(item?.source_type || 'other').trim();
  if (source === 'other') return '<span class="small-muted">Other</span>';
  const option = effectivenessMetricSourceOptions().find((src) => src.id === source);
  return `<a class="badge badge-soft text-decoration-none" href="${esc(withFramework(`/source.html?source=${encodeURIComponent(source)}`, framework))}">${esc(option?.label || source)}</a>`;
}

function effectivenessMetricSourceOptions() {
  const sources =
    Array.isArray(meta.effectiveness_metric_sources) && meta.effectiveness_metric_sources.length
      ? meta.effectiveness_metric_sources
      : meta.effectiveness_metric_source_types.map((x) => ({
          id: x,
          source: x,
          label: x === 'other' ? 'Other' : x,
        }));
  const seen = new Set();
  const out = [];
  for (const src of sources) {
    const id = String(src?.id || src?.source).trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push({
      id,
      label: id === 'other' ? 'Other' : src.label,
      source: src.source,
    });
  }
  if (!seen.has('other')) out.push({ id: 'other', label: 'Other', source: 'other' });
  return out;
}

function renderEffectivenessFormOptions() {
  const measureSelect = $('metricMeasureId');
  if (measureSelect)
    measureSelect.innerHTML = optionList(data.effectiveness_measures, {
      label: (m) => `${measureTitle(m)}${m.metric_key ? ` (${m.metric_key})` : ''}`,
    });
  const owner = $('effOwner');
  if (owner) owner.innerHTML = optionList(meta.users, { label: 'username', includeBlank: true });
  const sourceOptions = optionList(effectivenessMetricSourceOptions(), {
    label: (src) => (src.source === 'other' ? 'Other' : `${src.label} (${src.source})`),
  });
  for (const id of ['metricSourceType', 'effSourceType']) {
    const select = $(id);
    const current = select.value;
    select.innerHTML = sourceOptions;
    select.value = current;
    if (select.value !== current) select.value = 'other';
  }
}

// A measure names the source expected to supply its values; a new entry for
// it starts there and keeps that choice while the operator picks a measure.
function applyMeasureDefaultsToMetricEntry(measure) {
  const sourceType = $('metricSourceType');
  if (sourceType) {
    const expected = measure?.source_type || 'other';
    sourceType.value = expected;
    if (sourceType.value !== expected) sourceType.value = 'other';
  }
  const unit = $('metricUnit');
  if (unit) unit.value = measure?.target_unit || '';
}

function resetMetricEntryForm(measureId = '') {
  $('metricEntryForm').reset();
  renderEffectivenessFormOptions();
  if (measureId) $('metricMeasureId').value = measureId;
  applyMeasureDefaultsToMetricEntry(findItem('effectiveness', measureId));
}

function showMetricEntryForm(measureId = '') {
  if (!canManage) return;
  hideAllIsmsForms('metricEntry');
  const card = $('metricEntryFormCard');
  resetMetricEntryForm(measureId);
  card.style.display = '';
  card.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function metricEntryPayloadFromForm() {
  const raw = {
    recorded_at: null,
    period_start: $('metricPeriodStart')?.value || null,
    period_end: $('metricPeriodEnd')?.value || null,
    metric_value: $('metricValue')?.value === '' ? null : Number($('metricValue')?.value),
    metric_unit: $('metricUnit').value,
    qualitative_value: $('metricQualitative')?.value || '',
    source_type: $('metricSourceType').value,
    source_title: $('metricSourceTitle')?.value || '',
    source_url: $('metricSourceUrl')?.value || null,
    source_reference: $('metricSourceReference')?.value || '',
    source_event_id: $('metricSourceEventId')?.value || null,
    notes: $('metricNotes')?.value || '',
    raw_payload: {},
  };
  if (raw.metric_value === null && !raw.qualitative_value.trim())
    throw new Error('Provide a numeric value or a qualitative value.');
  return raw;
}

function renderMeetings() {
  const items = data.meetings;
  setCount('meetingsCount', items.length);
  rows.meetings.innerHTML =
    items
      .map((m) => {
        const links =
          m.links
            .map((l) =>
              l.link_type === 'isms_document' && l.document
                ? `<a class="badge badge-soft text-decoration-none me-1" href="${esc(documentHref(l.document))}">${esc(l.document.title)}</a>`
                : l.url
                  ? `<a href="${esc(safeExternalHref(l.url) || '#')}" target="_blank" rel="noopener noreferrer">${esc(l.title || l.url)}</a>`
                  : '',
            )
            .filter(Boolean)
            .join('<br>') || '<span class="small-muted">-</span>';
        const href = meetingHref(m);
        return `<tr data-isms-row="meeting"><td>${esc(isoDateToDisplay(m.date))}</td><td class="fw-semibold wrap"><a href="${esc(href)}">${esc(m.title)}</a><div class="small-muted">${esc(shorten(plainTextFromRichText(m.agenda_minutes_notes || ''), 140))}</div></td><td>${esc([m.start_time, m.end_time].filter(Boolean).join('-') || '-')}</td><td>${userBadges(m.attendees)}</td><td>${userBadges(m.apologies)}</td><td>${links}</td><td>${controlBadges(m.controls, framework)}</td><td>${clauseBadges(m.clauses, framework)}</td>${actionsHtml('meeting', m.id)}</tr>`;
      })
      .join('') || emptyRow(9, 'No meeting minutes yet.');
}

function populateForms() {
  initRichTextEditors($('documentForm'));
  loadDocumentFolders().catch((err) =>
    toast(status, `Could not load document folders: ${errorText(err)}`, 'warning'),
  );
  for (const id of [
    'objectiveFormCard',
    'documentFormCard',
    'orgFormCard',
    'assetFormCard',
    'assetCategoryCard',
    'licenseCard',
    'locationCard',
    'accessControlFormCard',
    'meetingFormCard',
  ]) {
    const el = $(id);
    if (el) el.style.display = 'none';
  }
  for (const kind of Object.keys(formIds)) ensureCancelButton(kind);
  const userOpts = optionList(meta.users, { label: 'username' });
  for (const id of ['objResources', 'orgUsers', 'meetingAttendees', 'meetingApologies']) {
    const el = $(id);
    if (el) el.innerHTML = userOpts;
  }
  populateMeetingPeople();
  const owner = $('objOwner');
  if (owner) owner.innerHTML = optionList(meta.users, { label: 'username', includeBlank: true });
  const docType = $('docType');
  if (docType)
    docType.innerHTML = optionList(
      (meta.document_types || []).map((x) => ({ id: x, name: x })),
      { label: 'name' },
    );
  // A node without a parent sits at the root; an asset without an owner has
  // none.
  const orgOpts = (blankLabel) =>
    optionList(meta.org_nodes, {
      label: (n) => `${n.name} (${n.node_type})`,
      includeBlank: true,
      blankLabel,
    });
  $('orgParent').innerHTML = orgOpts('Root');
  $('assetOwner').innerHTML = orgOpts('-');
  const controlOpts = optionList(meta.controls, {
    label: (c) => `${c.ref} ${c.title || ''}`.trim(),
  });
  const clauseOpts = optionList(meta.clauses, {
    label: (c) => `${c.ref} ${c.title || ''}`.trim(),
  });
  for (const id of [
    'objControls',
    'docControls',
    'orgControls',
    'assetControls',
    'effControls',
    'meetingControls',
  ]) {
    const el = $(id);
    if (el) el.innerHTML = controlOpts;
  }
  for (const id of ['objClauses', 'docClauses', 'orgClauses', 'assetClauses', 'meetingClauses']) {
    const el = $(id);
    if (el) el.innerHTML = clauseOpts;
  }
  const meetingDocs = $('meetingDocuments');
  if (meetingDocs) meetingDocs.innerHTML = optionList(meta.documents, { label: 'title' });
  renderAccessFormOptions();
  renderEffectivenessFormOptions();
  renderLicenseOptions();
  populateAssetCategoryControls();
  renderAssetPlaceOptions();
  // Readers open the licences from a notification; only managers change them.
  $('licenseForm').hidden = !canManage;
}

// Services are assets, grouped by category, so cloud accounts and projects
// appear together under Cloud services.
function renderServiceOptions(select) {
  const groups = new Map();
  for (const asset of meta.assets) {
    const category = asset.category_name || 'Uncategorised';
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(asset);
  }
  const optgroups = [...groups.keys()]
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }))
    .map((category) => {
      const group = document.createElement('optgroup');
      group.label = category;
      for (const asset of groups.get(category)) {
        const option = document.createElement('option');
        option.value = asset.id;
        option.textContent = asset.asset;
        group.append(option);
      }
      return group;
    });
  select.replaceChildren(...optgroups);
}
function renderAccessFormOptions() {
  const service = $('accessService');
  if (service) renderServiceOptions(service);
  const role = $('accessRole');
  if (role)
    role.innerHTML = optionList(meta.org_nodes, {
      label: (n) => `${n.name} (${n.node_type})`,
    });
}

// A refused save leaves the form as it was and says why.
function reportIsmsFailure(error) {
  toast(status, `Could not save: ${errorText(error)}`, 'danger');
}
function onIsmsSubmit(id, handler) {
  $(id)?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    try {
      await handler(ev);
    } catch (error) {
      reportIsmsFailure(error);
    }
  });
}
function onIsmsClick(id, handler) {
  $(id)?.addEventListener('click', async (ev) => {
    try {
      await handler(ev);
    } catch (error) {
      reportIsmsFailure(error);
    }
  });
}

$('assetCategory')?.addEventListener('change', () => renderAssetSubcategoryOptions());
onIsmsClick('addAssetCategory', async () => {
  const input = $('assetCategoryName');
  const name = input.value.trim();
  if (!name) return;
  await apiPost('/api/v1/isms/asset-categories', { name });
  if (input) input.value = '';
  await reloadAfter('Asset category added');
});
onIsmsClick('addAssetSubcategory', async () => {
  const input = $('assetSubcategoryName');
  const name = input.value.trim();
  const categoryId = $('assetSubcategoryCategory').value;
  if (!name || !categoryId) return;
  await apiPost('/api/v1/isms/asset-subcategories', { name, category_id: categoryId });
  if (input) input.value = '';
  await reloadAfter('Asset subcategory added');
});

onIsmsSubmit('licenseForm', async (ev) => {
  const licenseId = $('licenseId').value;
  const payload = {
    name: $('licenseName').value,
    description: $('licenseDescription').value,
    starts_on: $('licenseStarts').value || null,
    ends_on: $('licenseEnds').value || null,
    renewal_notice_days: Number($('licenseNotice').value || 0),
    auto_renews: $('licenseAutoRenews').checked,
  };
  // A blank code keeps the recorded one; removing it sends an empty code.
  const code = $('licenseCode').value.trim();
  if (code) payload.code = code;
  else if ($('licenseClearCode').checked) payload.code = '';
  if (licenseId) {
    await apiPatch(
      `/api/v1/isms/licenses/${encodeURIComponent(licenseId)}?framework=${encodeURIComponent(framework)}`,
      payload,
    );
  } else {
    await apiPost(`/api/v1/isms/licenses?framework=${encodeURIComponent(framework)}`, payload);
  }
  resetLicenseForm();
  await reloadAfter(licenseId ? 'License updated' : 'License added');
});

onIsmsSubmit('locationForm', async () => {
  const locationId = $('locationId').value;
  const payload = { name: $('locationName').value, description: $('locationDescription').value };
  if (locationId)
    await apiPatch(`/api/v1/isms/asset-locations/${encodeURIComponent(locationId)}`, payload);
  else await apiPost('/api/v1/isms/asset-locations', payload);
  resetLocationForm();
  await reloadAfter(locationId ? 'Location updated' : 'Location added');
});

// Show a licence's code below its row, or hide it again.
async function toggleLicenseCode(id) {
  const holder = document.querySelector(`[data-license-code-value="${CSS.escape(id)}"]`);
  const button = document.querySelector(`[data-license-code="${CSS.escape(id)}"]`);
  const value = holder.querySelector('code');
  if (!holder.hidden) {
    holder.hidden = true;
    value.textContent = '';
    button.textContent = 'Show';
    return;
  }
  const result = await apiPost(`/api/v1/isms/licenses/${encodeURIComponent(id)}/code`, {});
  value.textContent = result.code;
  holder.hidden = false;
  button.textContent = 'Hide';
}

async function showLicenseHistory(id) {
  const item = licenses().find((l) => String(l.id) === String(id));
  $('licenseHistoryTitle').textContent = `History of ${item.name}`;
  $('licenseHistory').hidden = false;
  await loadEntityChangelog(
    $('licenseHistoryList'),
    `/api/v1/isms/license/${encodeURIComponent(id)}/changelog?limit=50`,
    { empty: 'No changes have been recorded for this licence yet.' },
  );
}

function selectedLinkPayload(prefix) {
  return {
    controls: selectedValues($(`${prefix}Controls`)),
    clauses: selectedValues($(`${prefix}Clauses`)),
  };
}

function selectedControlOnlyPayload(prefix) {
  return { controls: selectedValues($(`${prefix}Controls`)) };
}

function normaliseIsmsSection(value) {
  const key = String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, '_');
  const section =
    lookupTab(sectionAliases, key) || lookupTab(sectionAliases, key.replace(/_/g, ''));
  return sectionFeatures[section] && !featureEnabled(me, sectionFeatures[section])
    ? 'overview'
    : section;
}

// Every tab in #ismsTabs is listed in tabIdBySection.
function sectionFromTabId(id) {
  return Object.keys(tabIdBySection).find((section) => tabIdBySection[section] === id);
}

function currentIsmsSection() {
  const active = document.querySelector('#ismsTabs [data-bs-toggle="tab"].active');
  return sectionFromTabId(active.id);
}

function mergePayload(target, payload) {
  for (const [key, value] of Object.entries(payload)) {
    if (key === 'counts') target.counts = { ...target.counts, ...value };
    else target[key] = value;
  }
}

function renderMetaSummary() {
  const c = data.counts;
  const counts = [
    ['objectives', 'objectives', 'objectives'],
    ['documents', 'documents', 'documents'],
    ['org_nodes', 'org nodes', 'organisation'],
    ['assets', 'assets', 'assets'],
    ['licenses', 'licences', 'assets'],
    ['access_control_matrix', 'access rows', 'access_control'],
    ['effectiveness_measures', 'effectiveness measures', 'effectiveness'],
    ['effectiveness_metric_entries', 'metric entries', 'effectiveness'],
    ['meetings', 'meetings', 'meetings'],
  ]
    .filter(([, , feature]) => featureEnabled(me, feature))
    .map(([key, label]) => `${c[key] || 0} ${label}`);
  metaEl.textContent = [data.framework || meta.framework || framework, ...counts].join(' · ');
}

function setSectionLoading(section) {
  const loading = 'Loading this ISMS section';
  if (section === 'objectives' && rows.objectives) rows.objectives.innerHTML = emptyRow(9, loading);
  if (section === 'documents' && rows.documents) rows.documents.innerHTML = emptyRow(8, loading);
  if (section === 'org' && rows.org) rows.org.innerHTML = emptyRow(8, loading);
  if (section === 'assets' && rows.assets) rows.assets.innerHTML = emptyRow(12, loading);
  if (section === 'access' && rows.access) rows.access.innerHTML = emptyRow(3, loading);
  if (section === 'effectiveness' && rows.effectiveness)
    rows.effectiveness.innerHTML = emptyRow(8, loading);
  if (section === 'meetings' && rows.meetings) rows.meetings.innerHTML = emptyRow(9, loading);
}

function renderSection(section) {
  if (section === 'overview') {
    renderOverview();
    return;
  }
  if (section === 'objectives') {
    renderObjectives();
    return;
  }
  if (section === 'documents') {
    renderDocuments();
    return;
  }
  if (section === 'org') {
    renderOrg();
    renderOrgChart();
    return;
  }
  if (section === 'assets') {
    renderLicenses();
    renderLocations();
    renderAssets();
    return;
  }
  if (section === 'access') {
    renderAccessControlMatrix();
    return;
  }
  if (section === 'effectiveness') {
    renderEffectivenessMeasures();
    return;
  }
  if (section === 'meetings') {
    renderMeetings();
    return;
  }
}

async function loadMetaSection(section, { force = false } = {}) {
  if (!force && loadedMetaSections.has(section)) return false;
  const payload = await apiGet(
    `/api/v1/isms/meta?framework=${encodeURIComponent(framework)}&section=${encodeURIComponent(section)}`,
  );
  mergePayload(meta, payload);
  loadedMetaSections.add(section);
  return true;
}

// Records are always fetched: a section's records can arrive after a refresh
// cleared the register, while its meta is fetched again.
async function loadSummarySection(section) {
  const payload = await apiGet(
    `/api/v1/isms/summary?framework=${encodeURIComponent(framework)}&section=${encodeURIComponent(section)}`,
  );
  mergePayload(data, payload);
  loadedSummarySections.add(section);
  return true;
}

let swotOffset = 0;
let swotLoading = false;
async function loadSwotOverview() {
  if (swotLoading) return;
  swotLoading = true;
  $('swotEdit').hidden = !canManage;
  $('swotPrevious').disabled = true;
  $('swotNext').disabled = true;
  try {
    const result = await apiGet(
      `/api/v1/isms/swot?framework=${encodeURIComponent(framework)}&limit=100&offset=${swotOffset}`,
    );
    renderBoard($('swotQuadrants'), result.items, { view: 'quadrant', framework });
    $('swotSummary').textContent =
      `${result.total ? swotOffset + 1 : 0}-${swotOffset + result.items.length} of ${result.total} items.`;
    $('swotPrevious').disabled = swotOffset === 0;
    $('swotNext').disabled = swotOffset + result.items.length >= result.total;
  } catch (error) {
    $('swotQuadrants').replaceChildren();
    $('swotSummary').textContent = `Unable to load SWOT: ${errorText(error)}`;
    $('swotPrevious').disabled = swotOffset === 0;
  } finally {
    swotLoading = false;
  }
}
$('swotPrevious').addEventListener('click', () => {
  if (!swotLoading) {
    swotOffset = Math.max(0, swotOffset - 100);
    loadSwotOverview();
  }
});
$('swotNext').addEventListener('click', () => {
  if (!swotLoading) {
    swotOffset += 100;
    loadSwotOverview();
  }
});
async function ensureSection(section, { force = false } = {}) {
  const target = normaliseIsmsSection(section);
  if (target === 'swot') return loadSwotOverview();
  if (target === 'soa') {
    renderMetaSummary();
    return;
  }
  if (!force && loadedMetaSections.has(target) && loadedSummarySections.has(target)) {
    renderMetaSummary();
    renderSection(target);
    return;
  }
  if (!force && sectionLoadPromises.has(target)) return sectionLoadPromises.get(target);
  const task = (async () => {
    if (status) status.style.display = 'none';
    setSectionLoading(target);
    const metaChanged = await loadMetaSection(target, { force });
    await loadSummarySection(target);
    if (target === 'meetings' && metaChanged) await loadMeetingPeople();
    renderMetaSummary();
    if (metaChanged) populateForms();
    renderSection(target);
  })();
  if (!force) sectionLoadPromises.set(target, task);
  try {
    await task;
  } finally {
    if (!force) sectionLoadPromises.delete(target);
  }
}

function invalidateIsmsCache() {
  loadedMetaSections.clear();
  loadedSummarySections.clear();
  sectionLoadPromises.clear();
}

async function load() {
  try {
    await ensureSection('overview');
  } catch (e) {
    toast(status, `Failed to load ISMS: ${errorText(e)}`, 'danger');
  }
}

async function reloadAfter(message, section = null) {
  try {
    const target = section || currentIsmsSection();
    invalidateIsmsCache();
    await ensureSection(target, { force: true });
    toast(status, message, 'success');
  } catch (e) {
    toast(status, `Failed to reload ISMS: ${errorText(e)}`, 'danger');
  }
}

onIsmsSubmit('objectiveForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  await saveIsms(
    'objective',
    {
      requirement: $('objRequirement').value,
      goal: $('objGoal').value,
      metric: $('objMetric').value,
      owner_user_id: $('objOwner').value || null,
      completion_target_date: $('objTarget').value || null,
      start_date: $('objStart').value || null,
      status: $('objStatus').value,
      completion_method: $('objCompletion').value,
      evaluation_method: $('objEvaluation').value,
      resource_requirements_text: $('objResourceText').value,
      resource_user_ids: selectedValues($('objResources')),
      ...selectedLinkPayload('obj'),
    },
    editingId,
  );
  resetForm('objective');
  await reloadAfter(editingId ? 'ISMS objective updated' : 'ISMS objective created');
});

onIsmsSubmit('documentForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  const medium = documentMedium();
  const file = medium === 'upload' ? $('docFile')?.files?.[0] : null;
  const existing = editingId ? findItem('document', editingId) : null;
  if (medium === 'upload' && !file && !existing?.has_file) {
    toast(status, 'Select a document to upload.', 'warning');
    return;
  }
  if (medium === 'link' && !$('docUrl').value.trim()) {
    toast(status, 'Enter the document URL.', 'warning');
    return;
  }
  const payload = {
    title: $('docTitle').value,
    document_type: $('docType').value,
    external_url: medium === 'link' ? $('docUrl').value.trim() : null,
    description: $('docDescription').value,
    folder_id: $('docFolder').value || null,
    tags: documentTags,
    ...selectedLinkPayload('doc'),
  };
  if (medium === 'write') {
    payload.content_html = syncRichTextEditor($('docContent'));
    if (editingId) payload.expected_content_version = existing?.content_version;
  } else if (existing?.content_html) {
    // Clear authored content when switching to a link or uploaded file.
    payload.content_html = '';
    payload.expected_content_version = existing.content_version;
  }
  const saved = await saveIsms('document', payload, editingId);
  if (file && saved?.id) {
    const fd = new FormData();
    fd.append('file', file, file.name);
    await apiPostForm(`/api/v1/isms/documents/${encodeURIComponent(saved.id)}/file`, fd);
  }
  resetForm('document');
  await reloadAfter(
    file ? 'Document saved and file uploaded' : editingId ? 'Document updated' : 'Document created',
  );
});
$('docTags').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' || event.key === ',') {
    event.preventDefault();
    addDocumentTag(event.target.value.replace(/,$/, ''));
    event.target.value = '';
  }
});
$('docTags').addEventListener('blur', (event) => {
  if (event.target.value.trim()) {
    addDocumentTag(event.target.value);
    event.target.value = '';
  }
});
$('docTagChoices').addEventListener('click', (event) => {
  const button = event.target.closest('[data-add-doc-tag]');
  if (button) addDocumentTag(button.dataset.addDocTag);
});
$('docSelectedTags').addEventListener('click', (event) => {
  const button = event.target.closest('[data-remove-doc-tag]');
  if (button) {
    documentTags = documentTags.filter((tag) => tag !== button.dataset.removeDocTag);
    renderDocumentTags();
  }
});
$('docTagCloud').addEventListener('click', (event) => {
  const button = event.target.closest('[data-filter-doc-tag]');
  if (button) {
    documentTagFilter = button.dataset.filterDocTag;
    renderDocuments();
  }
});
document
  .querySelectorAll('input[name="docMedium"]')
  .forEach((input) => input.addEventListener('change', showDocumentMedium));

onIsmsSubmit('orgForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  await saveIsms(
    'org',
    {
      parent_id: $('orgParent').value || null,
      name: $('orgName').value,
      node_type: $('orgType').value || 'role',
      description: $('orgDescription').value,
      user_ids: selectedValues($('orgUsers')),
      ...selectedLinkPayload('org'),
    },
    editingId,
  );
  resetForm('org');
  await reloadAfter(
    editingId ? 'Organisation chart node updated' : 'Organisation chart node created',
  );
});

// A number field's value, or null when it is blank.
function numberOrNull(id) {
  const raw = $(id).value.trim();
  return raw === '' ? null : Number(raw);
}

onIsmsSubmit('assetForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  await saveIsms(
    'asset',
    {
      asset: $('assetName').value,
      category_id: $('assetCategory').value,
      subcategory_id: $('assetSubcategory').value,
      license_id: $('assetLicense').value || null,
      owner_org_node_id: $('assetOwner').value || null,
      description: $('assetDescription').value,
      status: $('assetStatus').value,
      location_id: $('assetLocation').value || null,
      // The vendor stays as it is while the vendor register is off.
      ...(meta.vendors ? { vendor_id: $('assetVendor').value || null } : {}),
      manufacturer: $('assetManufacturer').value,
      model: $('assetModel').value,
      era: $('assetEra').value,
      purchased_from: $('assetPurchasedFrom').value,
      purchase_date: $('assetPurchaseDate').value || null,
      purchase_reference: $('assetPurchaseReference').value,
      purchase_cost: numberOrNull('assetPurchaseCost'),
      purchase_currency: $('assetPurchaseCurrency').value,
      warranty_expires_on: $('assetWarranty').value || null,
      quantity: numberOrNull('assetQuantity'),
      low_stock_threshold: numberOrNull('assetThreshold'),
      ...selectedLinkPayload('asset'),
    },
    editingId,
  );
  resetForm('asset');
  await reloadAfter(editingId ? 'ISMS asset updated' : 'ISMS asset created');
});

onIsmsSubmit('effectivenessForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  const targetRaw = $('effTargetValue')?.value;
  await saveIsms(
    'effectiveness',
    {
      summary: $('effSummary').value,
      description: $('effDescription').value,
      metric_key: $('effMetricKey').value || null,
      source_type: $('effSourceType').value,
      threshold_operator: $('effThresholdOperator').value,
      target_value: targetRaw === '' ? null : Number(targetRaw),
      target_unit: $('effTargetUnit').value,
      owner_user_id: $('effOwner').value || null,
      frequency: $('effFrequency').value || '',
      notes: $('effNotes').value || '',
      ...selectedControlOnlyPayload('eff'),
    },
    editingId,
  );
  resetForm('effectiveness');
  await reloadAfter(editingId ? 'Effectiveness measure updated' : 'Effectiveness measure created');
});

onIsmsSubmit('metricEntryForm', async (ev) => {
  const measureId = $('metricMeasureId').value;
  await apiPost(
    `/api/v1/isms/effectiveness-measures/${encodeURIComponent(measureId)}/metrics?framework=${encodeURIComponent(framework)}`,
    metricEntryPayloadFromForm(),
  );
  $('metricEntryFormCard').style.display = 'none';
  await reloadAfter('Effectiveness metric recorded');
});

$('cancelMetricEntry')?.addEventListener('click', () => {
  const card = $('metricEntryFormCard');
  if (card) card.style.display = 'none';
});

$('metricMeasureId')?.addEventListener('change', (ev) => {
  applyMeasureDefaultsToMetricEntry(findItem('effectiveness', ev.target.value));
});

onIsmsSubmit('accessControlForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  await saveIsms('access', accessPayloadFromForm(), editingId);
  resetForm('access');
  await reloadAfter(
    editingId ? 'Access control matrix row updated' : 'Access control matrix row created',
  );
});

for (const id of ['meetingNewPersonName', 'meetingNewPersonEmail'])
  $(id)?.addEventListener('input', updateMeetingPersonBubble);
$('meetingCreatePerson')?.addEventListener('click', async () => {
  try {
    const name = $('meetingNewPersonName').value.trim();
    const email = $('meetingNewPersonEmail').value.trim();
    const person = await apiPost('/api/v1/isms/people', { name, email });
    meetingPeople.push(person);
    populateMeetingPeople();
    const option = Array.from($('meetingPersonAttendees').options).find(
      (o) => o.value === person.id,
    );
    if (option) option.selected = true;
    refreshPicker($('meetingPersonAttendees'));
    $('meetingNewPersonName').value = '';
    $('meetingNewPersonEmail').value = '';
    updateMeetingPersonBubble();
    toast(status, 'Person added to the directory and selected as an attendee.', 'success');
  } catch (err) {
    toast(status, `Could not add Person: ${errorText(err)}`, 'danger');
  }
});
onIsmsSubmit('meetingForm', async (ev) => {
  const editingId = ev.target.dataset.editingId || null;
  await saveIsms(
    'meeting',
    {
      title: $('meetingTitle').value || 'ISMS meeting',
      date: $('meetingDate').value,
      start_time: $('meetingStart').value || null,
      end_time: $('meetingEnd').value || null,
      attendee_user_ids: selectedValues($('meetingAttendees')),
      apology_user_ids: selectedValues($('meetingApologies')),
      attendee_person_ids: selectedValues($('meetingPersonAttendees')),
      apology_person_ids: selectedValues($('meetingPersonApologies')),
      links: selectedMeetingLinks(),
      agenda_minutes_notes: getMeetingNotesValue(),
      ...selectedLinkPayload('meeting'),
    },
    editingId,
  );
  resetForm('meeting');
  await reloadAfter(editingId ? 'Meeting minutes updated' : 'Meeting minutes created');
});

$('addMeetingExternalLink')?.addEventListener('click', () => addMeetingExternalLinkRow());
resetMeetingExternalLinks();

document.addEventListener('input', (ev) => {
  const input = ev.target?.closest?.('[data-isms-table-filter]');
  if (input) applyIsmsTableFilter(input);
});
installIsmsSectionChrome();

document.addEventListener('click', async (ev) => {
  const addBtn = ev.target.closest?.('[data-isms-add]');
  const toggleCardBtn = ev.target.closest?.('[data-isms-toggle-card]');
  const filterClearBtn = ev.target.closest?.('[data-isms-filter-clear]');
  const sampleBtn = ev.target.closest?.('[data-audit-sample-entity]');
  const editBtn = ev.target.closest?.('[data-isms-edit]');
  const deleteBtn = ev.target.closest?.('[data-isms-delete]');
  const cancelBtn = ev.target.closest?.('[data-isms-cancel-edit]');
  const licenseEditBtn = ev.target.closest?.('[data-license-edit]');
  const licenseDeleteBtn = ev.target.closest?.('[data-license-delete]');
  const licenseCodeBtn = ev.target.closest?.('[data-license-code]');
  const licenseHistoryBtn = ev.target.closest?.('[data-license-history]');
  const locationEditBtn = ev.target.closest?.('[data-location-edit]');
  const locationDeleteBtn = ev.target.closest?.('[data-location-delete]');
  const removeMeetingLinkBtn = ev.target.closest?.('[data-remove-meeting-link]');
  const effectivenessRecordBtn = ev.target.closest?.('[data-effectiveness-record]');
  const moveDocumentBtn = ev.target.closest?.('[data-doc-move]');
  try {
    if (moveDocumentBtn) {
      await documentFolderPanel.moveItem(moveDocumentBtn.dataset.docMove);
      return;
    }
    if (addBtn) {
      const kind = addBtn.getAttribute('data-isms-add');
      await ensureSection(sectionForKind(kind));
      showNewIsmsForm(kind);
      return;
    }
    if (toggleCardBtn) {
      toggleAuxCard(toggleCardBtn.getAttribute('data-isms-toggle-card'));
      return;
    }
    if (filterClearBtn) {
      const input = $(filterClearBtn.getAttribute('data-isms-filter-clear'));
      if (input) {
        input.value = '';
        if (input.id === 'objectivesTableFilter') $('objectivesStatus').value = '';
        applyIsmsTableFilter(input);
        input.focus();
      }
      return;
    }
    if (removeMeetingLinkBtn) {
      const row = removeMeetingLinkBtn.closest('.meeting-external-link-row');
      row?.remove();
      if (!document.querySelector('.meeting-external-link-row')) addMeetingExternalLinkRow();
      return;
    }
    if (effectivenessRecordBtn) {
      showMetricEntryForm(effectivenessRecordBtn.getAttribute('data-effectiveness-record'));
      return;
    }
    if (sampleBtn) {
      sampleIsmsEntity(
        sampleBtn.getAttribute('data-audit-sample-entity'),
        sampleBtn.getAttribute('data-isms-id'),
      );
      return;
    }
    if (licenseCodeBtn) {
      await toggleLicenseCode(licenseCodeBtn.getAttribute('data-license-code'));
      return;
    }
    if (licenseHistoryBtn) {
      await showLicenseHistory(licenseHistoryBtn.getAttribute('data-license-history'));
      return;
    }
    if (locationEditBtn) {
      const id = locationEditBtn.getAttribute('data-location-edit');
      resetLocationForm(locations().find((l) => String(l.id) === String(id)));
      $('locationName').focus();
      return;
    }
    if (locationDeleteBtn) {
      const id = locationDeleteBtn.getAttribute('data-location-delete');
      const item = locations().find((l) => String(l.id) === String(id));
      if (
        !(await confirmAction({
          title: `Delete ${item.name}`,
          message: 'Delete this location? A location that holds assets cannot be deleted.',
          confirmLabel: 'Delete',
        }))
      )
        return;
      await apiDelete(`/api/v1/isms/asset-locations/${encodeURIComponent(id)}`);
      resetLocationForm();
      await reloadAfter('Location deleted');
      return;
    }
    if (licenseEditBtn) {
      const id = licenseEditBtn.getAttribute('data-license-edit');
      const item = licenses().find((l) => String(l.id) === String(id));
      if (item) resetLicenseForm(item);
      $('licenseName')?.focus();
      return;
    }
    if (licenseDeleteBtn) {
      const id = licenseDeleteBtn.getAttribute('data-license-delete');
      const item = licenses().find((l) => String(l.id) === String(id));
      const label = item.name;
      if (
        !(await confirmAction({
          title: `Delete ${label}`,
          message:
            'Delete this license from the licence register? Licenses related to assets cannot be deleted.',
          confirmLabel: 'Delete',
        }))
      )
        return;
      await apiDelete(
        `/api/v1/isms/licenses/${encodeURIComponent(id)}?framework=${encodeURIComponent(framework)}`,
      );
      resetLicenseForm();
      await reloadAfter('License deleted');
      return;
    }
    if (editBtn) {
      const kind = editBtn.getAttribute('data-isms-edit');
      const id = editBtn.getAttribute('data-isms-id');
      populateEditForm(kind, findItem(kind, id));
      return;
    }
    if (deleteBtn) {
      await deleteIsms(
        deleteBtn.getAttribute('data-isms-delete'),
        deleteBtn.getAttribute('data-isms-id'),
      );
      return;
    }
    if (cancelBtn) {
      resetForm(cancelBtn.getAttribute('data-isms-cancel-edit'));
    }
  } catch (e) {
    toast(status, `ISMS action failed: ${errorText(e)}`, 'danger');
  }
});

function showLicense(id) {
  markRecordNotificationsRead('license', id);
  hideAllIsmsForms('license');
  const card = $('licenseCard');
  card.hidden = false;
  card.style.display = '';
  const item = licenses().find((l) => String(l.id) === String(id));
  if (!item) return;
  const row = document.querySelector(`[data-license-row="${CSS.escape(String(id))}"]`);
  row.classList.add('table-warning');
  row.scrollIntoView({ behavior: 'smooth', block: 'center' });
  if (canManage) resetLicenseForm(item);
}

async function activateInitialTab() {
  const params = new URLSearchParams(window.location.search);
  const edit = params.get('edit');
  if (['table', 'kanban', 'timeline'].includes(params.get('view')))
    $('objectivesView').value = params.get('view');
  let section = normaliseIsmsSection(params.get('tab')) || 'overview';
  if (edit && !params.get('tab')) {
    const [kind] = String(edit).split(':', 2);
    section = sectionForKind(kind) || section;
  }
  const measureId = params.get('measure') || params.get('effectiveness_measure');
  const recordId = params.get('record') || params.get('record_metric');
  if ((measureId || recordId) && !params.get('tab')) section = 'effectiveness';

  const target = document.getElementById(lookupTab(tabIdBySection, section, 'overviewTab'));
  if (target && window.bootstrap?.Tab && !target.classList.contains('active')) {
    window.bootstrap.Tab.getOrCreateInstance(target).show();
  }
  await ensureSection(section);

  if (edit) {
    const [kind, id] = String(edit).split(':', 2);
    const item = findItem(kind, id);
    if (item) populateEditForm(kind, item);
  }
  // A licence's page: the asset matrix's licences, with that licence marked.
  const licenseId = params.get('license');
  if (licenseId) showLicense(licenseId);
  if (recordId) {
    window.setTimeout(() => showMetricEntryForm(recordId), 180);
  } else if (measureId) {
    window.setTimeout(() => {
      const row = document.querySelector(
        `[data-isms-row="effectiveness"][data-isms-id="${CSS.escape(String(measureId))}"]`,
      );
      if (!row) return;
      row.classList.add('table-warning');
      row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 180);
  }
}

for (const btn of Array.from(document.querySelectorAll('#ismsTabs [data-bs-toggle="tab"]'))) {
  btn.addEventListener('shown.bs.tab', () => {
    const section = sectionFromTabId(btn.id);
    const tabName = section;
    const url = new URL(window.location.href);
    url.searchParams.set('tab', tabName);
    window.history.replaceState({}, '', url.toString());
    ensureSection(section).catch((e) =>
      toast(status, `Failed to load ISMS section: ${errorText(e)}`, 'danger'),
    );
  });
}

const ismsTabs = document.getElementById('ismsTabs');
const ismsNavigationToggle = document.getElementById('isms-navigation-toggle');

ismsNavigationToggle.addEventListener('click', () => {
  const open = ismsTabs.classList.toggle('admin-nav-open');
  ismsNavigationToggle.setAttribute('aria-expanded', String(open));
});
ismsTabs.addEventListener('shown.bs.tab', () => {
  ismsTabs.classList.remove('admin-nav-open');
  ismsNavigationToggle.setAttribute('aria-expanded', 'false');
});

// --- Panels that fold away ----------------------------------------------------------------------

// The menu folds down to its icons and the folders fold away, so a wide
// register has the room. Each choice is a convenience for this browser only.
function remembered(key) {
  try {
    return localStorage.getItem(key) !== 'collapsed';
  } catch {
    return true;
  }
}

function remember(key, open) {
  try {
    localStorage.setItem(key, open ? 'open' : 'collapsed');
  } catch {
    // Without storage the choice lasts until the page reloads.
  }
}

const RAIL_KEY = 'keen.isms.menu';

function showIsmsRail(open) {
  ismsTabs.classList.toggle('isms-rail-collapsed', !open);
  const toggle = $('toggleIsmsRail');
  toggle.setAttribute('aria-expanded', String(open));
  toggle.title = open ? 'Collapse the menu to icons' : 'Expand the menu';
  toggle.querySelector('i').className = open
    ? 'bi bi-chevron-double-left'
    : 'bi bi-chevron-double-right';
  toggle.querySelector('.isms-rail-label').textContent = open ? 'Collapse menu' : 'Expand menu';
  // Folded to icons, each entry is named on hover.
  for (const link of ismsTabs.querySelectorAll('.nav-link'))
    link.title = open ? '' : link.querySelector('.isms-rail-label').textContent;
}

showIsmsRail(remembered(RAIL_KEY));
$('toggleIsmsRail').addEventListener('click', () => {
  const open = ismsTabs.classList.contains('isms-rail-collapsed');
  showIsmsRail(open);
  remember(RAIL_KEY, open);
});

const FOLDERS_KEY = 'keen.isms.folders';

function showDocFolders(open) {
  $('docFolderColumn').hidden = !open;
  $('showDocFolders').hidden = open;
  // Without the folders the list takes the whole row.
  $('docListColumn').classList.toggle('col-xl-9', open);
}

showDocFolders(remembered(FOLDERS_KEY));
for (const [id, open] of [
  ['hideDocFolders', false],
  ['showDocFolders', true],
])
  $(id).addEventListener('click', () => {
    showDocFolders(open);
    remember(FOLDERS_KEY, open);
    // The keyboard follows to the button that undoes the change.
    $(open ? 'hideDocFolders' : 'showDocFolders').focus();
  });

load()
  .then(() => activateInitialTab())
  .catch((e) => toast(status, `Failed to load ISMS: ${errorText(e)}`, 'danger'));

// BookStack is part of document management and loads only when expanded.
const bookstackDocuments = document.getElementById('bookstackDocuments');
if (bookstackDocuments && me?.bookstack_enabled) {
  bookstackDocuments.hidden = false;
  let loaded = false;
  bookstackDocuments.addEventListener('toggle', async () => {
    if (!bookstackDocuments.open || loaded) return;
    loaded = true;
    try {
      const { initBookstackDocuments } = await import('./bookstack-sections.js');
      await initBookstackDocuments(me, document.getElementById('bookstackDocumentContent'));
    } catch (error) {
      loaded = false;
      toast(status, `Could not open BookStack documents: ${errorText(error)}`, 'danger');
    }
  });
  if (new URLSearchParams(location.search).get('bookstack') === '1') bookstackDocuments.open = true;
}

const measureExampleUpdate = mountMeasurementExamples($('effectivenessForm'), () => ({
  key: $('effMetricKey').value,
  framework,
  unit: $('effTargetUnit').value,
  sourceType: $('effSourceType').value,
}));
$('effectivenessForm').addEventListener('input', measureExampleUpdate);
$('effectivenessForm').addEventListener('change', measureExampleUpdate);
$('effectivenessForm').addEventListener('reset', () => queueMicrotask(measureExampleUpdate));
