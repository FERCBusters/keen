import {
  errorText,
  safeExternalHref,
  initNavbar,
  apiGet,
  apiPost,
  confirmAction,
  esc,
  fmtTs,
  getCurrentFramework,
  isoDateToDisplay,
  markRecordNotificationsRead,
  toast,
  withFramework,
  userDisplayName,
  userPillHtml,
  canSampleIntoAudit,
  openAuditSampleModal,
  loadEntityChangelog,
  renderRichTextContent,
  renderTextDiff,
  richTextDiffText,
} from '/app.js';

import {
  activateTabFromHashOrQuery,
  clauseBadges,
  controlBadges,
} from '/pages/isms-detail-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';
import { mountDocumentDiagrams } from '/pages/document-diagrams.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(window.location.search);
const documentId = params.get('id') || params.get('document') || '';
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);
const canManageIsms = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
const canSampleAudits = canSampleIntoAudit(me, 'isms');
let documentRow = null;
// Each revision's text once read, by version.
const revisionTexts = new Map();

function documentHref(id = documentId) {
  return withFramework(`/isms-document.html?id=${encodeURIComponent(id)}`, framework);
}

function fileHref(row) {
  return row?.has_file ? `/api/v1/isms/documents/${encodeURIComponent(row.id)}/file` : '';
}

function renderDocument(row) {
  documentRow = row;
  const title = documentRow.title || 'Policy / Process';
  document.title = `Keen - ${title}`;
  $('documentTitle').textContent = title;
  $('documentMeta').textContent = [
    documentRow.document_type || 'document',
    documentRow.has_file ? 'uploaded file' : '',
    documentRow.external_url ? 'external URL' : '',
    `updated ${fmtTs(documentRow.updated_at)}`,
  ]
    .filter(Boolean)
    .join(' · ');
  $('documentDescription').textContent = documentRow.description || 'No description recorded.';
  $('documentContentCard').hidden = !documentRow.content_html;
  $('documentContent').innerHTML = renderRichTextContent(documentRow.content_html);
  $('documentTags').textContent = (documentRow.tags || []).join(', ') || '-';
  $('documentType').textContent = documentRow.document_type || '-';
  $('documentOwner').replaceChildren(ownerNode(documentRow.owner));
  $('documentReview').replaceChildren(...reviewNodes(documentRow));
  $('documentUpdated').textContent = fmtTs(documentRow.updated_at);
  $('documentUploadedAt').textContent = fmtTs(documentRow.uploaded_at) || '-';
  $('documentUploadedBy').innerHTML = userPillHtml(documentRow.uploaded_by);
  $('documentControls').innerHTML = controlBadges(documentRow.controls, framework, { tab: '' });
  $('documentClauses').innerHTML = clauseBadges(documentRow.clauses, framework);

  const external = documentRow.external_url || '';
  const file = fileHref(documentRow);
  $('documentUrl').innerHTML = external
    ? `<a href="${esc(safeExternalHref(external) || '#')}" target="_blank" rel="noopener noreferrer">${esc(external)}</a>`
    : '<span class="small-muted">-</span>';
  $('documentFile').innerHTML = file
    ? `<a href="${esc(file)}" target="_blank" rel="noopener noreferrer">${esc(documentRow.filename || 'Uploaded file')}</a>`
    : '<span class="small-muted">-</span>';

  const open = $('openDocumentLink');
  if (open) {
    const href = safeExternalHref(external) || file;
    open.href = href || documentHref(documentRow.id);
    open.style.display = href ? '' : 'none';
  }
  const edit = $('editDocumentLink');
  if (edit) {
    edit.href = withFramework(
      `/isms.html?tab=documents&edit=document:${encodeURIComponent(documentRow.id)}`,
      framework,
    );
    edit.style.display = canManageIsms ? '' : 'none';
  }
  const sample = $('sampleDocumentAudit');
  if (sample) sample.style.display = canSampleAudits ? '' : 'none';
}

// The document's owner as a pill, built as text.
function ownerNode(owner) {
  const name = userDisplayName(owner);
  if (!name) return element('span', 'small-muted', '-');
  const pill = element('span', 'badge badge-soft user-pill', name);
  pill.title = owner.email || name;
  return pill;
}

// How many days, as the review badge says them.
const days = (count) => `${count} day${count === 1 ? '' : 's'}`;

// The review date, where the review stands and when the owner is told.
function reviewNodes(row) {
  if (!row.review_due_on) return ['-'];
  const out = [isoDateToDisplay(row.review_due_on)];
  const review = row.review;
  if (review.status !== 'current') {
    const badge = element(
      'span',
      `badge ms-2 text-bg-${review.status === 'overdue' ? 'danger' : 'warning'}`,
      review.status === 'overdue'
        ? `Overdue by ${days(-review.days)}`
        : review.days === 0
          ? 'Due today'
          : `Due in ${days(review.days)}`,
    );
    out.push(badge);
  }
  out.push(
    element(
      'div',
      'small-muted',
      row.review_notice_days
        ? `The owner is told ${days(row.review_notice_days)} before.`
        : 'The owner is told on the day.',
    ),
  );
  return out;
}

async function loadChangelog() {
  await loadEntityChangelog(
    $('documentChangelog'),
    `/api/v1/isms/document/${encodeURIComponent(documentId)}/changelog?limit=100`,
    { empty: 'No document changes have been recorded yet.' },
  );
}

function documentApi(path) {
  return `/api/v1/isms/documents/${encodeURIComponent(documentId)}/${path}`;
}

function element(tag, className, text = '') {
  const el = document.createElement(tag);
  el.className = className;
  el.textContent = text;
  return el;
}

// A revision as its button and the comparison's choices name it.
function revisionLabel(revision) {
  const restored = revision.restored_from_version
    ? ` · restored from version ${revision.restored_from_version}`
    : '';
  const current = revision.version === documentRow.content_version ? ' · current' : '';
  return `Version ${revision.version} · ${fmtTs(revision.created_at)}${restored}${current}`;
}

// Saved versions of the text written in Keen, newest first.
async function loadRevisions() {
  const revisions = await apiGet(documentApi('revisions'));
  const list = $('revisionList');
  $('revisionCompare').hidden = revisions.length < 2;
  if (!revisions.length) {
    list.textContent = 'No text written in Keen has been saved yet.';
    return;
  }
  list.className = 'd-flex flex-wrap gap-2';
  list.replaceChildren(
    ...revisions.map((revision) => {
      const button = element('button', 'btn btn-outline-secondary btn-sm', revisionLabel(revision));
      button.type = 'button';
      button.dataset.revision = String(revision.version);
      button.setAttribute('aria-pressed', 'false');
      return button;
    }),
  );
  // The comparison starts from the revision before the newest.
  for (const [id, chosen] of [
    ['revisionFrom', revisions[1]],
    ['revisionTo', revisions[0]],
  ]) {
    const select = $(id);
    select.replaceChildren(
      ...revisions.map((revision) => new Option(revisionLabel(revision), revision.version)),
    );
    if (chosen) select.value = String(chosen.version);
  }
}

async function revisionText(version) {
  const key = Number(version);
  if (!revisionTexts.has(key))
    revisionTexts.set(key, await apiGet(documentApi(`revisions/${encodeURIComponent(key)}`)));
  return revisionTexts.get(key);
}

async function showRevision(button) {
  const revision = await revisionText(button.dataset.revision);
  for (const other of $('revisionList').querySelectorAll('[data-revision]'))
    other.setAttribute('aria-pressed', String(other === button));
  const heading = element('div', 'fw-semibold', `Version ${revision.version}`);
  const checksum = element('div', 'small-muted text-break', 'SHA-256 ');
  checksum.append(element('code', '', revision.sha256));
  const preview = element('div', 'alert alert-secondary mb-0');
  preview.append(heading, checksum);
  if (revision.version !== documentRow.content_version) {
    const actions = element('div', 'd-flex flex-wrap gap-2 mt-2 no-print');
    const compare = element(
      'button',
      'btn btn-sm btn-outline-secondary',
      'Compare with the current text',
    );
    compare.type = 'button';
    compare.dataset.compareWithCurrent = String(revision.version);
    actions.append(compare);
    if (canManageIsms) {
      const restore = element(
        'button',
        'btn btn-sm btn-outline-danger',
        `Restore version ${revision.version}`,
      );
      restore.type = 'button';
      restore.dataset.restoreRevision = String(revision.version);
      actions.append(restore);
    }
    preview.append(actions);
  }
  const content = element('div', 'mt-2');
  content.innerHTML = renderRichTextContent(revision.content_html);
  preview.append(content);
  $('revisionPreview').replaceChildren(preview);
}

// The two chosen revisions' text, line by line, as git shows a change.
async function compareRevisions() {
  const from = Number($('revisionFrom').value);
  const to = Number($('revisionTo').value);
  const host = $('revisionDiff');
  if (from === to) {
    host.textContent = 'Choose two different versions to compare.';
    return;
  }
  const [before, after] = await Promise.all([revisionText(from), revisionText(to)]);
  renderTextDiff(
    host,
    richTextDiffText(before.content_html),
    richTextDiffText(after.content_html),
    { labels: { before: `version ${from}`, after: `version ${to}` } },
  );
}

// An earlier revision's text saved as a new revision, after asking.
async function restoreRevision(version) {
  const current = documentRow.content_version;
  const confirmed = await confirmAction({
    title: `Restore version ${version}?`,
    message: `Version ${version}’s text becomes the document’s text again, saved as version ${current + 1}. The text it replaces stays in the history as version ${current}.`,
    confirmLabel: `Restore version ${version}`,
  });
  if (!confirmed) return;
  const saved = await apiPost(documentApi(`revisions/${encodeURIComponent(version)}/restore`), {
    expected_content_version: current,
  });
  renderDocument(saved);
  $('revisionPreview').replaceChildren();
  $('revisionDiff').replaceChildren();
  toast(status, `Version ${version} restored as version ${saved.content_version}.`, 'success');
  await Promise.all([loadHistory(), loadChangelog()]);
}

// Revisions report their own failure, so the rest of the page stays readable.
async function loadHistory() {
  try {
    await loadRevisions();
  } catch (err) {
    $('revisionList').textContent = 'Revisions could not be loaded.';
    toast(status, `Could not load revisions: ${errorText(err)}`, 'warning');
  }
}

// The comment panel loads when its tab opens and reports its own failure in
// place.
mountCommentThreads({
  panel: $('documentComments'),
  me,
  status,
  placeholder: 'Write a comment about this document',
  entity: () => ({ type: 'isms_document', id: documentId }),
});

const TABS = {
  revisions: $('documentRevisionsTab'),
  comments: $('documentCommentsTab'),
  changelog: $('documentChangelogTab'),
};

async function load() {
  if (!documentId) {
    toast(status, 'Missing document id.', 'danger');
    return;
  }
  try {
    const row = await apiGet(
      `/api/v1/isms/documents/${encodeURIComponent(documentId)}?framework=${encodeURIComponent(framework)}`,
    );
    renderDocument(row);
    await Promise.all([
      loadChangelog(),
      loadHistory(),
      mountDocumentDiagrams({
        documentId,
        row,
        me,
        canManage: canManageIsms,
        framework,
        statusEl: status,
        onChange: loadChangelog,
      }),
    ]);
    activateTabFromHashOrQuery(params, TABS);
    markRecordNotificationsRead('document', documentId);
  } catch (e) {
    toast(status, `Failed to load document: ${errorText(e)}`, 'danger');
  }
}

$('sampleDocumentAudit')?.addEventListener('click', () => {
  openAuditSampleModal({
    me,
    entityType: 'isms_document',
    entityId: documentRow.id,
    title: documentRow.title,
    evidenceUrl: documentHref(documentRow.id),
    framework,
    statusEl: status,
  });
});

$('revisionList').addEventListener('click', async (ev) => {
  const button = ev.target.closest('[data-revision]');
  if (!button) return;
  try {
    await showRevision(button);
  } catch (err) {
    toast(status, `Could not open the revision: ${errorText(err)}`, 'danger');
  }
});

$('revisionCompare').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  try {
    await compareRevisions();
  } catch (err) {
    toast(status, `Could not compare the revisions: ${errorText(err)}`, 'danger');
  }
});

$('revisionSwap').addEventListener('click', () => {
  const from = $('revisionFrom').value;
  $('revisionFrom').value = $('revisionTo').value;
  $('revisionTo').value = from;
  $('revisionCompare').requestSubmit();
});

$('revisionPreview').addEventListener('click', async (ev) => {
  const compare = ev.target.closest('[data-compare-with-current]');
  const restore = ev.target.closest('[data-restore-revision]');
  if (compare) {
    $('revisionFrom').value = compare.dataset.compareWithCurrent;
    $('revisionTo').value = String(documentRow.content_version);
    $('revisionCompare').requestSubmit();
  } else if (restore) {
    const version = Number(restore.dataset.restoreRevision);
    try {
      await restoreRevision(version);
    } catch (err) {
      toast(status, `Could not restore version ${version}: ${errorText(err)}`, 'danger');
    }
  }
});

window.addEventListener('hashchange', () => activateTabFromHashOrQuery(params, TABS));
load();

import { mountRelatedItems } from '/pages/related-items-tab.js';
mountRelatedItems({ me, kind: 'document', id: new URLSearchParams(location.search).get('id') });
