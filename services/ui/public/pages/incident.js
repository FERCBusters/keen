// One incident: its notes, people and links, the records it gathers and
// relates to, its attachments, its controls and clauses, and its changelog.
import {
  errorText,
  initNavbar,
  apiGet,
  apiPost,
  apiPostForm,
  apiPatch,
  apiDelete,
  confirmAction,
  fmtTs,
  toast,
  getCurrentFramework,
  withFramework,
  localPath,
  loadEntityChangelog,
  node,
  initRichTextEditors,
  setRichTextEditorValue,
  syncRichTextEditor,
  renderRichTextContent,
  safeExternalHref,
  icon,
} from '/app.js';
import { chosenIds, controlsOnly, fillCatalogueSelect } from '/pages/catalogue-options.js';
import { statusBadge } from '/pages/incident-related.js';

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
await initNavbar();
const framework = getCurrentFramework();
const incidentId = params.get('id') || '';
const base = `/api/v1/incidents/${encodeURIComponent(incidentId)}`;
const fw = `framework=${encodeURIComponent(framework)}`;
// Each kind of linked record, with its heading.
const KINDS = [
  ['event', 'Events'],
  ['story', 'Stories'],
  ['document', 'Documents'],
  ['asset', 'Assets'],
  ['risk', 'Risks'],
];
let incident = null;
let meta = null;

function fail(error) {
  toast($('status'), errorText(error), 'danger');
}

function badges(users) {
  return users.length
    ? users.map((user) => node('span', { class: 'badge badge-soft me-1' }, user.username))
    : [node('span', { class: 'small-muted' }, '-')];
}

function renderDetails() {
  document.title = `Keen - ${incident.title}`;
  $('incidentTitle').textContent = incident.title;
  $('incidentStatus').replaceChildren(statusBadge(incident));
  $('incidentMeta').textContent =
    `opened by ${incident.created_by || 'a removed account'} · updated ${fmtTs(incident.updated_at)}`;
  $('notesView').innerHTML = renderRichTextContent(
    incident.notes,
    '<p class="small-muted mb-0">No notes yet.</p>',
  );
  $('coordinatorView').replaceChildren(
    ...badges(incident.coordinator ? [incident.coordinator] : []),
  );
  $('smesView').replaceChildren(...badges(incident.smes));
  $('othersView').replaceChildren(...badges(incident.others));
  $('linksView').replaceChildren(
    incident.links.length
      ? node(
          'ul',
          { class: 'mb-0' },
          ...incident.links.map((link) =>
            node(
              'li',
              {},
              node(
                'a',
                {
                  href: safeExternalHref(link.url) || '#',
                  target: '_blank',
                  rel: 'noopener noreferrer',
                },
                link.title || link.url,
              ),
            ),
          ),
        )
      : node('span', { class: 'small-muted' }, 'No links recorded.'),
  );
  $('edit').hidden = !incident.can_edit;
  $('deleteIncident').hidden = !incident.can_delete;
}

// --- Linked records ------------------------------------------------------------

// The records of one kind, each as { id, title, url, withheld }.
function recordsOf(kind) {
  if (kind === 'event') return incident.events;
  if (kind === 'story') return incident.stories;
  return incident.relationships
    .filter((link) => link.target_type === kind)
    .map((link) => ({ id: link.target_id, title: link.title, url: link.url, withheld: false }));
}

function recordNode(kind, record) {
  if (record.withheld)
    return node('li', { class: 'list-group-item small-muted fst-italic' }, record.title);
  return node(
    'li',
    { class: 'list-group-item d-flex justify-content-between align-items-center gap-2' },
    node(
      'a',
      { class: 'text-break', href: localPath(withFramework(record.url, framework)) },
      record.title,
    ),
    incident.can_edit
      ? node(
          'button',
          {
            class: 'btn btn-sm btn-outline-danger',
            type: 'button',
            'data-remove-kind': kind,
            'data-remove-id': record.id,
          },
          'Remove',
        )
      : null,
  );
}

function renderRecords() {
  let total = 0;
  $('recordLists').replaceChildren(
    ...KINDS.map(([kind, label]) => {
      const records = recordsOf(kind);
      total += records.length;
      return node(
        'section',
        { 'data-records': kind },
        node('h2', { class: 'h6' }, `${label} (${records.length})`),
        records.length
          ? node('ul', { class: 'list-group' }, ...records.map((r) => recordNode(kind, r)))
          : node('p', { class: 'small-muted mb-0' }, 'None linked.'),
      );
    }),
  );
  $('recordCount').textContent = total ? String(total) : '';
  $('addRecords').hidden = !incident.can_edit;
}

// What a save names to remove one record; withheld ones stay on the server.
function withoutRecord(kind, id) {
  const keep = (records) => records.filter((r) => !r.withheld && r.id !== id).map((r) => r.id);
  if (kind === 'event') return { event_ids: keep(incident.events) };
  if (kind === 'story') return { story_ids: keep(incident.stories) };
  return {
    relationships: incident.relationships
      .filter((link) => !(link.target_type === kind && link.target_id === id))
      .map((link) => ({ target_type: link.target_type, target_id: link.target_id })),
  };
}

async function save(change, message) {
  try {
    apply(await apiPatch(`${base}?${fw}`, { ...change, expected_version: incident.version }));
    toast($('status'), message, 'success');
    return true;
  } catch (error) {
    fail(error);
    return false;
  }
}

$('recordLists').addEventListener('click', (ev) => {
  const button = ev.target.closest('[data-remove-kind]');
  if (!button) return;
  save(
    withoutRecord(button.dataset.removeKind, button.dataset.removeId),
    'Removed from the incident.',
  );
});

$('searchForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const kind = $('addKind').value;
  const list = $('candidates');
  try {
    const data = await apiGet(
      `/api/v1/incidents/choices/${encodeURIComponent(kind)}?q=${encodeURIComponent($('addSearch').value.trim())}`,
    );
    list.replaceChildren(
      ...(data.items.length
        ? data.items.map((item) =>
            node(
              'li',
              { class: 'list-group-item d-flex justify-content-between align-items-center gap-2' },
              node('span', { class: 'text-break' }, item.title),
              node(
                'button',
                {
                  class: 'btn btn-sm btn-outline-primary',
                  type: 'button',
                  'data-add-kind': kind,
                  'data-add-id': item.target_id || item.id,
                },
                'Link',
              ),
            ),
          )
        : [node('li', { class: 'list-group-item small-muted' }, 'Nothing you can read matches.')]),
    );
    list.hidden = false;
  } catch (error) {
    fail(error);
  }
});

$('candidates').addEventListener('click', async (ev) => {
  const button = ev.target.closest('[data-add-kind]');
  if (!button) return;
  try {
    apply(
      await apiPost(`${base}/records?${fw}`, {
        records: [{ kind: button.dataset.addKind, entity_id: button.dataset.addId }],
        expected_version: incident.version,
      }),
    );
    button.closest('li').remove();
    toast($('status'), 'Linked to the incident.', 'success');
  } catch (error) {
    fail(error);
  }
});

// --- Attachments ---------------------------------------------------------------

// The most files one upload takes; the server checks it too.
const MAX_FILES = 10;

function sizeText(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

function attachmentNode(file) {
  // A download link only to a path on this Keen; the name is shown as text.
  const href = localPath(file.download_url);
  const name = file.filename || 'attachment';
  return node(
    'li',
    { class: 'list-group-item d-flex justify-content-between align-items-center gap-2' },
    node(
      'div',
      { class: 'text-break' },
      href
        ? node('a', { class: 'mono', href }, icon('bi-paperclip'), ` ${name}`)
        : node('span', { class: 'mono' }, name),
      node(
        'div',
        { class: 'small-muted' },
        `${sizeText(file.size_bytes)} · added by ${file.uploaded_by || 'a removed account'} · ${fmtTs(file.uploaded_at)}`,
      ),
    ),
    incident.can_edit
      ? node(
          'button',
          {
            class: 'btn btn-sm btn-outline-danger',
            type: 'button',
            'data-remove-attachment': file.id,
            'data-attachment-name': name,
            'aria-label': `Remove ${name}`,
          },
          'Remove',
        )
      : null,
  );
}

function renderAttachments() {
  const files = incident.attachments;
  $('attachmentList').replaceChildren(
    files.length
      ? node('ul', { class: 'list-group' }, ...files.map(attachmentNode))
      : node('p', { class: 'small-muted mb-0' }, 'No files attached.'),
  );
  $('attachmentCount').textContent = files.length ? String(files.length) : '';
  $('attachmentForm').hidden = !incident.can_edit;
}

$('attachmentForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const chosen = [...$('attachmentFiles').files];
  if (!chosen.length) return;
  if (chosen.length > MAX_FILES) {
    fail(new Error(`Attach up to ${MAX_FILES} files at a time.`));
    return;
  }
  const data = new FormData();
  for (const file of chosen) data.append('attachments', file, file.name);
  $('attachSubmit').disabled = true;
  try {
    apply(await apiPostForm(`${base}/attachments?${fw}`, data));
    $('attachmentFiles').value = '';
    toast($('status'), chosen.length === 1 ? 'File attached.' : 'Files attached.', 'success');
  } catch (error) {
    fail(error);
  } finally {
    $('attachSubmit').disabled = false;
  }
});

$('attachmentList').addEventListener('click', async (ev) => {
  const button = ev.target.closest('[data-remove-attachment]');
  if (!button) return;
  if (
    !(await confirmAction({
      title: 'Remove this file',
      message: `Remove “${button.dataset.attachmentName}” from this incident? The file is deleted.`,
      confirmLabel: 'Remove',
      danger: true,
    }))
  )
    return;
  try {
    apply(
      await apiDelete(
        `${base}/attachments/${encodeURIComponent(button.dataset.removeAttachment)}?${fw}`,
      ),
    );
    toast($('status'), 'File removed.', 'success');
  } catch (error) {
    fail(error);
  }
});

// --- Controls and clauses ------------------------------------------------------

const PICKERS = { controls: 'incidentControls', clauses: 'incidentClauses' };
let catalogue = null;
let catalogueLoading = null;

function refLinks(host, records, page) {
  host.replaceChildren(
    ...(records.length
      ? records.map((record) =>
          node(
            'a',
            {
              class: 'badge badge-soft me-1 mb-1',
              href: withFramework(`/${page}.html?id=${encodeURIComponent(record.id)}`, framework),
              title: record.title || record.ref,
            },
            record.ref,
          ),
        )
      : [node('span', { class: 'small-muted' }, 'None assigned.')]),
  );
}

function fillPickers() {
  for (const kind of ['controls', 'clauses'])
    fillCatalogueSelect(
      $(PICKERS[kind]),
      catalogue[kind],
      incident[kind].map((record) => record.id),
    );
}

function renderFramework() {
  refLinks($('linkedControls'), incident.controls, 'control');
  refLinks($('linkedClauses'), incident.clauses, 'clause');
  const total = incident.controls.length + incident.clauses.length;
  $('frameworkCount').textContent = total ? String(total) : '';
  $('frameworkForm').hidden = !incident.can_edit;
  if (catalogue) fillPickers();
}

async function readCatalogue() {
  $('frameworkStatus').textContent = 'Loading controls and clauses';
  try {
    const [controls, clauses] = await Promise.all([
      apiGet(`/api/v1/controls?${fw}&limit=5000`),
      apiGet(`/api/v1/clauses?${fw}&limit=5000`),
    ]);
    catalogue = { controls: controlsOnly(controls.items), clauses: clauses.items };
    $('frameworkStatus').textContent = '';
    $('saveFramework').disabled = false;
    fillPickers();
  } catch (error) {
    // Opening the tab again tries once more.
    catalogueLoading = null;
    $('frameworkStatus').textContent =
      `Controls and clauses could not be listed: ${errorText(error)}`;
  }
}

$('incidentFrameworkTab').addEventListener('shown.bs.tab', () => {
  if (incident?.can_edit) catalogueLoading ||= readCatalogue();
});
$('frameworkForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  // Without the catalogue nothing was chosen, so nothing is replaced.
  if (!catalogue) return;
  save(
    { controls: chosenIds($(PICKERS.controls)), clauses: chosenIds($(PICKERS.clauses)) },
    'Controls and clauses saved.',
  );
});

// --- The incident's own fields -------------------------------------------------

function options(select, rows, { blank = null, chosen = [] } = {}) {
  select.replaceChildren(
    ...(blank === null ? [] : [node('option', { value: '' }, blank)]),
    ...rows.map((row) => {
      const option = node('option', { value: row.id }, row.label);
      option.selected = chosen.includes(row.id);
      return option;
    }),
  );
}

function addLinkRow(title = '', url = '') {
  const row = node(
    'div',
    { class: 'row g-2 align-items-start', 'data-link-row': '' },
    node(
      'div',
      { class: 'col-12 col-lg-5' },
      node('input', {
        class: 'form-control form-control-sm',
        'data-link-title': '',
        'aria-label': 'Link title',
        placeholder: 'Link title',
        maxlength: '256',
      }),
    ),
    node(
      'div',
      { class: 'col-12 col-lg-6' },
      node('input', {
        class: 'form-control form-control-sm',
        'data-link-url': '',
        'aria-label': 'Link address',
        type: 'url',
        placeholder: 'https://',
        maxlength: '2048',
      }),
    ),
    node(
      'div',
      { class: 'col-12 col-lg-1 text-lg-end' },
      node(
        'button',
        { class: 'btn btn-sm btn-outline-danger', type: 'button', 'data-remove-link': '' },
        'Remove',
      ),
    ),
  );
  row.querySelector('[data-link-title]').value = title;
  row.querySelector('[data-link-url]').value = url;
  $('linkRows').append(row);
}

function formLinks() {
  return [...$('linkRows').querySelectorAll('[data-link-row]')]
    .map((row) => ({
      title: row.querySelector('[data-link-title]').value.trim(),
      url: row.querySelector('[data-link-url]').value.trim(),
    }))
    .filter((link) => link.title || link.url)
    .map((link) => {
      if (!link.url) throw new Error('Each link needs an address.');
      return link;
    });
}

async function openForm() {
  try {
    meta ||= await apiGet('/api/v1/incidents/meta');
  } catch (error) {
    fail(error);
    return;
  }
  const users = meta.users.map((user) => ({ id: user.id, label: user.username }));
  const ids = (people) => people.map((user) => user.id);
  $('title').value = incident.title;
  options(
    $('statusSelect'),
    meta.statuses.map((s) => ({ id: s.code, label: s.label })),
    { chosen: [incident.status] },
  );
  options($('coordinator'), users, {
    blank: 'No coordinator',
    chosen: incident.coordinator ? [incident.coordinator.id] : [],
  });
  options($('smes'), users, { chosen: ids(incident.smes) });
  options($('others'), users, { chosen: ids(incident.others) });
  initRichTextEditors($('incidentForm'));
  setRichTextEditorValue('notes', incident.notes);
  $('linkRows').replaceChildren();
  for (const link of incident.links) addLinkRow(link.title, link.url);
  if (!incident.links.length) addLinkRow();
  $('incidentForm').hidden = false;
  $('title').focus();
}

$('edit').addEventListener('click', openForm);
$('cancelEdit').addEventListener('click', () => {
  $('incidentForm').hidden = true;
});
$('addLink').addEventListener('click', () => addLinkRow());
$('linkRows').addEventListener('click', (ev) => {
  ev.target.closest('[data-remove-link]')?.closest('[data-link-row]').remove();
});
$('incidentForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  let links;
  try {
    links = formLinks();
  } catch (error) {
    fail(error);
    return;
  }
  const saved = await save(
    {
      title: $('title').value.trim(),
      status: $('statusSelect').value,
      coordinator_user_id: $('coordinator').value || null,
      sme_user_ids: chosenIds($('smes')),
      other_user_ids: chosenIds($('others')),
      notes: syncRichTextEditor($('notes')),
      links,
    },
    'Incident saved.',
  );
  if (saved) $('incidentForm').hidden = true;
});
$('deleteIncident').addEventListener('click', async () => {
  if (
    !(await confirmAction({
      title: 'Delete this incident',
      message:
        'Delete this incident? Its events, stories and records stay where they are; the incident, its notes, links and attached files are removed.',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return;
  try {
    await apiDelete(`${base}?expected_version=${incident.version}`);
    location.assign(withFramework('/incidents.html', framework));
  } catch (error) {
    fail(error);
  }
});

// --- Loading -------------------------------------------------------------------

function apply(next) {
  incident = next;
  renderDetails();
  renderRecords();
  renderAttachments();
  renderFramework();
  loadEntityChangelog($('changelog'), `${base}/changelog?limit=100`, {
    empty: 'No changes have been recorded yet.',
  });
}

try {
  apply(await apiGet(`${base}?${fw}`));
} catch (error) {
  $('incidentTitle').textContent = 'Incident unavailable';
  fail(error);
}
