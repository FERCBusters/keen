import {
  apiGet,
  apiPost,
  apiPut,
  apiDelete,
  confirmAction,
  refreshFrameworkNavigation,
  refreshPicker,
  errorText,
  createPager,
} from '/app.js';

import { frameworkRegions } from './framework-regions.js';

import { frameworkComparison } from './framework-compare.js';

import { createRelatedControlsBrowser } from './related-controls.js';

const comparison = frameworkComparison(document.getElementById('frameworkComparison'));
const relatedControls = createRelatedControlsBrowser(document, {
  canRemove: true,
  prefix: 'feCrossFramework',
});
const $ = (id) => document.getElementById(`fe-${id}`);
let frameworks = [];
let nodes = [];
let selected = null;
// The links shown belong to the node selected when they were requested.
let linksRequest = 0;
// Each source framework's controls, fetched once while the editor is open.
const sourceControls = new Map();
let cataloguePage = 0,
  catalogueCategory = 'All';
const catalogueSize = 8;
const regionsFor = (slug) =>
  Object.hasOwn(frameworkRegions, slug) ? frameworkRegions[slug] : ['Other'];
function filterCatalogue() {
  const term = $('catalogue-search').value.trim().toLocaleLowerCase();
  const cards = [...$('organisation-frameworks').children];
  const matches = cards.filter(
    (card) =>
      (catalogueCategory === 'All' || card._regions.includes(catalogueCategory)) &&
      (!$('enabled-only').checked || card.querySelector('input').checked) &&
      card._search.includes(term),
  );
  cataloguePage = Math.min(
    cataloguePage,
    Math.max(0, Math.ceil(matches.length / catalogueSize) - 1),
  );
  const visible = new Set(
    matches.slice(cataloguePage * catalogueSize, (cataloguePage + 1) * catalogueSize),
  );
  for (const card of cards) card.hidden = !visible.has(card);
  const page = cataloguePager.update({
    total: matches.length,
    offset: cataloguePage * catalogueSize,
    limit: catalogueSize,
  });
  $('page-status').textContent = matches.length
    ? `Showing ${page.start}-${page.end} of ${page.total} frameworks`
    : 'No frameworks match these filters.';
  for (const button of $('categories').children) {
    const active = button.dataset.category === catalogueCategory;
    button.setAttribute('aria-pressed', String(active));
    button.className = `btn btn-sm rounded-pill ${active ? 'btn-primary' : 'btn-outline-secondary'}`;
  }
}
function openEditor() {
  $('catalogue').hidden = true;
  document.getElementById('frameworkComparison').hidden = true;
  $('editor').hidden = false;
  $('editor-heading').focus();
}
$('back').onclick = () => {
  $('editor').hidden = true;
  $('catalogue').hidden = false;
  $('catalogue-search').focus();
};
$('create').onclick = () => {
  openEditor();
  $('new-framework').click();
};
for (const id of ['catalogue-search', 'enabled-only'])
  $(id).addEventListener('input', () => {
    cataloguePage = 0;
    filterCatalogue();
  });
const cataloguePager = createPager({
  top: $('pager-top'),
  bottom: $('pager-bottom'),
  label: 'Framework catalogue pages',
  onPage: (offset) => {
    cataloguePage = offset / catalogueSize;
    filterCatalogue();
  },
});
const message = (value) => {
  $('message').textContent = value;
};
const key = (node) => `${node.kind}\0${node.ref}`;
// Clauses are structure; everything else is a control with an applicability.
const isControl = (kind) => kind !== 'clause';
const url = (kind, ref) =>
  `/api/v1/admin/frameworks/${encodeURIComponent($('frameworks').value)}/nodes/${encodeURIComponent(kind)}/${encodeURIComponent(ref)}`;

async function refreshFrameworks(preferred) {
  const data = await apiGet('/api/v1/admin/framework-selection');
  renderOrganisationFrameworks(data);
  frameworks = data.items;
  $('frameworks').replaceChildren();
  for (const fw of frameworks) $('frameworks').add(new Option(`${fw.name} (${fw.slug})`, fw.slug));
  $('frameworks').value = preferred || $('frameworks').value;
  await selectFramework();
}

async function selectFramework() {
  const fw = frameworks.find((item) => item.slug === $('frameworks').value);
  if (!fw) return;
  $('node-editor').hidden = false;
  $('slug').dataset.original = fw.slug;
  for (const [field, value] of Object.entries({
    slug: fw.slug,
    name: fw.name,
    version: fw.version || '',
    description: fw.description || '',
    url: fw.upstream_url || '',
  }))
    $(field).value = value;
  const data = await apiGet(`/api/v1/admin/frameworks/${encodeURIComponent(fw.slug)}/nodes`);
  nodes = data.items;
  selected = null;
  newNode();
  renderTree();
}

function newNode() {
  selected = null;
  for (const id of ['ref', 'title', 'node-description', 'node-url', 'justification'])
    $(id).value = '';
  $('exclusion-reason').value = '';
  $('sort').value = '0';
  $('scope').checked = true;
  $('clauses').replaceChildren();
  updateChoices();
  showApplicability();
  loadLinks();
  markSelectedRow();
  message('');
}

// The tree row of the node being edited stays marked, and comes into view
// when the editor opens a node the user did not click on.
function markSelectedRow({ scroll = false } = {}) {
  const rows = [...$('tree').children];
  const current = selected ? key(selected) : null;
  let marked = null;
  for (const row of rows) {
    const isCurrent = current !== null && row.dataset.nodeKey === current;
    row.classList.toggle('active', isCurrent);
    row.classList.toggle('framework-section-row-selected', isCurrent);
    if (isCurrent) row.setAttribute('aria-current', 'true');
    else row.removeAttribute('aria-current');
    if (isCurrent) marked = row;
  }
  if (marked && scroll) marked.scrollIntoView({ block: 'nearest' });
  const index = marked ? rows.indexOf(marked) : -1;
  $('prev-node').disabled = index <= 0;
  $('next-node').disabled = index < 0 || index >= rows.length - 1;
  return marked;
}

// Opens the row before or after the marked one in the tree's current order.
function step(offset) {
  const rows = [...$('tree').children];
  const current = rows.findIndex((row) => row.dataset.nodeKey === key(selected));
  const target = rows[current + offset];
  const item = nodes.find((node) => key(node) === target.dataset.nodeKey);
  if (item) editNode(item, { scroll: true });
}

// A control's justification shows beside its scope, and a control out of
// scope must say why.
function showApplicability() {
  const control = isControl($('kind').value);
  const excluded = control && !$('scope').checked;
  $('applicability').hidden = !control;
  $('exclusion').hidden = !excluded;
  $('exclusion-reason').required = excluded;
}

// Taking a control out of scope asks for the reason straight away.
function scopeChanged() {
  showApplicability();
  if ($('exclusion').hidden) return;
  $('exclusion-reason').focus();
  if (!$('exclusion-reason').value.trim())
    message('Explain why this control is out of scope, then save the node.');
}

// Links belong to a saved control; a clause or an unsaved node has none.
async function loadLinks() {
  const request = ++linksRequest;
  const control = selected && isControl(selected.kind) ? selected : null;
  $('links').hidden = !control;
  $('link-message').textContent = '';
  if (!control) return;
  const others = frameworks.filter((fw) => fw.slug !== $('frameworks').value);
  const previous = $('link-framework').value;
  $('link-framework').replaceChildren(new Option('Choose framework', ''));
  for (const fw of others) $('link-framework').add(new Option(fw.name, fw.slug));
  if (others.some((fw) => fw.slug === previous)) $('link-framework').value = previous;
  else $('link-control').replaceChildren(new Option('Choose control', ''));
  try {
    const data = await apiGet(`/api/v1/controls/${encodeURIComponent(control.id)}/cross-framework`);
    if (request === linksRequest) relatedControls.update(data.items);
  } catch (error) {
    if (request === linksRequest)
      relatedControls.showError(`Could not load control links: ${errorText(error)}`);
  }
}

async function loadSourceControls() {
  const source = $('link-framework').value;
  $('link-control').replaceChildren(new Option('Choose control', ''));
  if (!source) return;
  try {
    if (!sourceControls.has(source)) {
      const data = await apiGet(
        `/api/v1/controls?framework=${encodeURIComponent(source)}&limit=5000`,
      );
      sourceControls.set(source, data.items);
    }
    // The choice may have moved on while the list loaded.
    if ($('link-framework').value !== source) return;
    for (const control of sourceControls.get(source))
      $('link-control').add(
        new Option(`${control.ref} · ${control.title || control.type}`, control.id),
      );
  } catch (error) {
    $('link-message').textContent = `Could not load source controls: ${errorText(error)}`;
  }
}

function updateChoices() {
  const kind = $('kind').value;
  $('parent').replaceChildren(new Option('No parent', ''));
  for (const item of nodes.filter(
    (item) => item.kind === kind && (!selected || key(item) !== key(selected)),
  ))
    $('parent').add(new Option(`${item.ref} - ${item.title}`, item.ref));
  $('clauses').replaceChildren();
  $('clauses').disabled = kind === 'clause';
  for (const item of nodes.filter((item) => item.kind === 'clause'))
    $('clauses').add(new Option(`${item.ref} - ${item.title}`, item.ref));
}

function editNode(item, { scroll = false } = {}) {
  selected = item;
  $('kind').value = item.kind;
  if ($('kind').value !== item.kind) {
    // Catalogues may use categories beyond the defaults; offer and select them.
    $('kind').add(new Option(item.kind, item.kind));
    $('kind').value = item.kind;
  }
  $('ref').value = item.ref;
  $('title').value = item.title;
  $('node-description').value = item.description || '';
  $('node-url').value = item.upstream_url || '';
  $('sort').value = item.sort_order || 0;
  $('scope').checked = item.in_scope;
  $('justification').value = item.justification || '';
  $('exclusion-reason').value = item.exclusion_reason || '';
  updateChoices();
  $('parent').value = item.parent_ref || '';
  for (const option of $('clauses').options)
    option.selected = (item.clause_refs || []).includes(option.value);
  refreshPicker($('clauses'));
  showApplicability();
  markSelectedRow({ scroll });
  message('');
  loadLinks();
}

function renderTree() {
  const query = $('search').value.toLowerCase();
  const byKey = new Map(nodes.map((node) => [key(node), node]));
  const container = $('tree');
  container.replaceChildren();
  const ordered = [];
  const visited = new Set();
  function visit(item, depth) {
    if (visited.has(key(item))) return;
    visited.add(key(item));
    ordered.push({ item, depth });
    for (const child of nodes
      .filter((n) => n.kind === item.kind && n.parent_ref === item.ref)
      .sort(compare))
      visit(child, depth + 1);
  }
  for (const item of nodes
    .filter((n) => !n.parent_ref || !nodes.some((p) => p.kind === n.kind && p.ref === n.parent_ref))
    .sort(compare))
    visit(item, 0);
  for (const item of nodes) visit(item, 0);
  for (const { item, depth } of ordered) {
    if (query && !`${item.ref} ${item.title} ${item.kind}`.toLowerCase().includes(query)) continue;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'list-group-item list-group-item-action text-start';
    let root = item;
    const ancestors = new Set();
    while (root.parent_ref && !ancestors.has(key(root))) {
      ancestors.add(key(root));
      const parent = byKey.get(`${root.kind}\0${root.parent_ref}`);
      if (!parent) break;
      root = parent;
    }
    const group = (root.ref.match(/^[A-Za-z]+|^\d+/) || [root.ref])[0];
    let hue = 0;
    for (const character of group) hue = (hue * 31 + character.charCodeAt(0)) % 360;
    button.classList.add('framework-section-row');
    button.style.setProperty('--section-hue', String((hue * 137.508) % 360));
    button.title = `Section ${group} · ${item.kind}`;
    button.style.paddingLeft = `${12 + Math.min(depth, 8) * 18}px`;
    button.textContent = `${item.ref}  ${item.title} · ${item.kind}`;
    button.dataset.nodeKey = key(item);
    button.addEventListener('click', () => editNode(item));
    container.append(button);
  }
  markSelectedRow();
}
function compare(a, b) {
  return (
    (a.sort_order || 0) - (b.sort_order || 0) ||
    a.ref.localeCompare(b.ref, undefined, { numeric: true })
  );
}

$('frameworks').addEventListener('change', () =>
  selectFramework().catch((error) => message(errorText(error))),
);
$('search').addEventListener('input', renderTree);
$('new').addEventListener('click', newNode);
$('prev-node').addEventListener('click', () => step(-1));
$('next-node').addEventListener('click', () => step(1));
$('kind').addEventListener('change', () => {
  updateChoices();
  showApplicability();
});
$('scope').addEventListener('change', scopeChanged);
$('link-framework').addEventListener('change', loadSourceControls);
$('link-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const target = selected;
  try {
    await apiPost(`/api/v1/controls/${encodeURIComponent(target.id)}/cross-framework`, {
      source_control_id: $('link-control').value,
      rationale: $('link-rationale').value,
    });
    $('link-rationale').value = '';
    await loadLinks();
    $('link-message').textContent = 'Control link saved. Its evidence now counts for this control.';
  } catch (error) {
    $('link-message').textContent = `Could not link controls: ${errorText(error)}`;
  }
});
$('links').addEventListener('click', async (event) => {
  const button = event.target.closest('[data-remove-cross-link]');
  if (!button) return;
  const target = selected;
  if (
    !(await confirmAction({
      title: 'Remove inherited evidence relationship',
      message: 'Remove the inherited evidence relationship with this control?',
      confirmLabel: 'Remove',
    }))
  )
    return;
  try {
    await apiDelete(
      `/api/v1/controls/${encodeURIComponent(target.id)}/cross-framework/${encodeURIComponent(button.dataset.removeCrossLink)}`,
    );
    await loadLinks();
    $('link-message').textContent = 'Control link removed.';
  } catch (error) {
    $('link-message').textContent = `Could not remove control link: ${errorText(error)}`;
  }
});
$('new-framework').addEventListener('click', () => {
  $('node-editor').hidden = true;
  for (const id of ['slug', 'name', 'version', 'description', 'url']) $(id).value = '';
  $('slug').dataset.original = '';
  message('Enter a new slug and save the framework before adding nodes');
});
$('save-framework').addEventListener('click', async () => {
  try {
    const slug = $('slug').value.trim();
    if (!slug) throw new Error('A framework slug is required');
    if (
      frameworks.some((f) => f.slug === $('frameworks').value) &&
      $('slug').dataset.original === $('frameworks').value &&
      slug !== $('frameworks').value
    )
      throw new Error('Framework slugs cannot be renamed; use New framework');
    await apiPost('/api/v1/frameworks', {
      slug,
      name: $('name').value,
      version: $('version').value,
      description: $('description').value,
      upstream_url: $('url').value,
    });
    await refreshFrameworks(slug);
    message('Framework saved');
  } catch (error) {
    message(errorText(error));
  }
});
$('save-node').addEventListener('click', async () => {
  try {
    const kind = $('kind').value,
      ref = $('ref').value.trim();
    if (!ref || !$('title').value.trim()) throw new Error('Reference and title are required');
    if (selected && (selected.ref !== ref || selected.kind !== kind))
      throw new Error('Create a new node to change its reference or category');
    const control = isControl(kind);
    if (control && !$('scope').checked && !$('exclusion-reason').value.trim()) {
      $('exclusion-reason').focus();
      throw new Error('Explain why this control is out of scope');
    }
    await apiPut(url(kind, ref), {
      kind,
      ref,
      title: $('title').value,
      description: $('node-description').value,
      upstream_url: $('node-url').value,
      parent_ref: $('parent').value || null,
      clause_refs: [...$('clauses').selectedOptions].map((option) => option.value),
      in_scope: $('scope').checked,
      sort_order: Number($('sort').value),
      justification: control ? $('justification').value || null : null,
      exclusion_reason: control && !$('scope').checked ? $('exclusion-reason').value.trim() : null,
    });
    await selectFramework();
    const item = nodes.find((n) => n.kind === kind && n.ref === ref);
    if (item) editNode(item, { scroll: true });
    message('Node saved');
  } catch (error) {
    message(errorText(error));
  }
});
$('delete-node').addEventListener('click', async () => {
  if (!selected) return;
  if (
    !(await confirmAction({
      title: `Delete ${selected.kind} ${selected.ref}`,
      message: 'Remove this node from the framework catalogue?',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return;
  try {
    await apiDelete(url(selected.kind, selected.ref));
    await selectFramework();
    message('Node deleted');
  } catch (error) {
    message(errorText(error));
  }
});
// A link such as the control page's "Edit in framework editor" names a node:
// admin.html?framework=<slug>&node=<kind>:<ref>#framework-editor.
async function openRequestedNode() {
  const params = new URLSearchParams(location.search);
  const requested = params.get('node');
  const slug = params.get('framework');
  if (!requested || !frameworks.some((fw) => fw.slug === slug)) return;
  const split = requested.indexOf(':');
  const kind = requested.slice(0, split);
  const ref = requested.slice(split + 1);
  openEditor();
  $('frameworks').value = slug;
  await selectFramework();
  const item = nodes.find((n) => n.kind === kind && n.ref === ref);
  if (item) editNode(item, { scroll: true });
  else message(`${requested} is not in this framework`);
}

refreshFrameworks()
  .then(openRequestedNode)
  .catch((error) => {
    message(errorText(error));
    $('organisation-note').textContent = errorText(error);
  });

let selectionVersion = 0;
function renderOrganisationFrameworks(data) {
  selectionVersion = data.version;
  const container = $('organisation-frameworks');
  container.replaceChildren();
  for (const framework of data.items) {
    const wrapper = document.createElement('div');
    wrapper.className = 'col-sm-6 col-xl-3 framework-catalogue-column';
    wrapper._regions = regionsFor(framework.slug);
    wrapper._search = [framework.name, framework.slug, framework.description, ...wrapper._regions]
      .join(' ')
      .toLocaleLowerCase();
    const label = document.createElement('label');
    label.className = 'd-flex align-items-start gap-2 mb-2';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'form-check-input flex-shrink-0';
    checkbox.value = framework.slug;
    checkbox.checked = framework.enabled;
    checkbox.disabled = !framework.allowed;
    const text = document.createElement('span');
    text.textContent = `${framework.name}${framework.allowed ? '' : ' · excluded by environment'}`;
    label.append(checkbox, text);
    const card = document.createElement('article');
    card.className = 'card h-100 framework-catalogue-card';
    const body = document.createElement('div');
    body.className = 'card-body d-flex flex-column p-3';
    body.append(label);
    const description = document.createElement('p');
    description.className = 'small-muted framework-catalogue-description mb-3';
    description.textContent = framework.description || 'No description provided.';
    body.append(description);
    const actions = document.createElement('div');
    actions.className = 'd-flex gap-2 mt-auto';
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'btn btn-sm btn-outline-primary';
    edit.textContent = 'Edit';
    edit.setAttribute('aria-label', `Edit ${framework.name}`);
    edit.dataset.editFramework = framework.slug;
    edit.onclick = async () => {
      openEditor();
      $('frameworks').value = framework.slug;
      try {
        await selectFramework();
      } catch (error) {
        message(errorText(error));
      }
    };
    actions.append(edit);
    const compare = document.createElement('button');
    compare.type = 'button';
    compare.className = 'btn btn-sm btn-outline-secondary';
    compare.textContent = 'Compare';
    compare.setAttribute('aria-label', `Compare ${framework.name}`);
    compare.dataset.compareFramework = framework.slug;
    compare.onclick = () => comparison.open(framework.slug, frameworks);
    actions.append(compare);
    body.append(actions);
    card.append(body);
    wrapper.append(card);
    container.append(wrapper);
  }
  const refreshDefaults = () => {
    const previous = $('organisation-default').value || data.default;
    $('organisation-default').replaceChildren();
    for (const checkbox of container.querySelectorAll('input:checked')) {
      const framework = data.items.find((item) => item.slug === checkbox.value);
      $('organisation-default').add(new Option(framework.name, checkbox.value));
    }
    $('organisation-default').disabled = !$('organisation-default').options.length;
    if ([...$('organisation-default').options].some((option) => option.value === previous))
      $('organisation-default').value = previous;
  };
  container.onchange = () => {
    refreshDefaults();
    filterCatalogue();
  };
  refreshDefaults();
  const selectAll = (checked) => {
    for (const checkbox of container.querySelectorAll('input:not(:disabled)'))
      checkbox.checked = checked;
    refreshDefaults();
    filterCatalogue();
    $('organisation-note').textContent = checked
      ? 'All available frameworks selected. Save to apply.'
      : 'All frameworks deselected. Choose at least one framework before saving.';
  };
  $('categories').replaceChildren();
  for (const category of [
    'All',
    'Global',
    'EU',
    'Europe',
    'Americas',
    'Middle East',
    'Africa',
    'Asia-Pacific',
    'Other',
  ]) {
    const count = data.items.filter(
      (f) => category === 'All' || regionsFor(f.slug).includes(category),
    ).length;
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.category = category;
    button.textContent = `${category} (${count})`;
    button.onclick = () => {
      catalogueCategory = category;
      cataloguePage = 0;
      filterCatalogue();
    };
    $('categories').append(button);
  }
  filterCatalogue();
  $('select-all').onclick = () => selectAll(true);
  $('deselect-all').onclick = () => selectAll(false);
  $('organisation-note').textContent =
    (data.environment_restricted ? 'KEEN_ENABLED_FRAMEWORKS limits the available choices. ' : '') +
    (data.unknown_environment_slugs?.length
      ? `Unknown environment slugs: ${data.unknown_environment_slugs.join(', ')}`
      : 'Choose at least one framework. Saving also updates the navigation.');
}
$('save-selection').addEventListener('click', async () => {
  const button = $('save-selection');
  button.disabled = true;
  try {
    const enabled = [...$('organisation-frameworks').querySelectorAll('input:checked')].map(
      (input) => input.value,
    );
    if (!enabled.length) throw new Error('Choose at least one framework.');
    const data = await apiPut('/api/v1/admin/framework-selection', {
      enabled,
      default: $('organisation-default').value,
      version: selectionVersion,
    });
    renderOrganisationFrameworks(data);
    await refreshFrameworkNavigation(data);
    $('organisation-note').textContent = 'Organisation selection saved. Navigation updated.';
  } catch (error) {
    $('organisation-note').textContent = errorText(error);
  } finally {
    button.disabled = false;
  }
});

$('compare').addEventListener('click', () => comparison.open($('frameworks').value, frameworks));
