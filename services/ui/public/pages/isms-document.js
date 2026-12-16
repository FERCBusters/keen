import {
  errorText,
  safeExternalHref,
  initNavbar,
  apiGet,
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
} from '/app.js';

import {
  activateTabFromHashOrQuery,
  clauseBadges,
  controlBadges,
} from '/pages/isms-detail-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';
import { mountDocumentDiagrams } from '/pages/document-diagrams.js';
import { mountTextRevisions } from '/pages/text-revisions.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(window.location.search);
const documentId = params.get('id') || params.get('document') || '';
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);
const canManageIsms = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
const canSampleAudits = canSampleIntoAudit(me, 'isms');
let documentRow = null;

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

function element(tag, className, text = '') {
  const el = document.createElement(tag);
  el.className = className;
  el.textContent = text;
  return el;
}

// The text written in Keen keeps every revision, shown by the shared panel.
const revisions = mountTextRevisions({
  host: $('documentRevisions'),
  api: `/api/v1/isms/documents/${encodeURIComponent(documentId)}/revisions`,
  query: `?framework=${encodeURIComponent(framework)}`,
  status,
  intro:
    'Each save that changes the text written in Keen is a numbered revision. Choose one to read it with its SHA-256 checksum, or compare two revisions line by line. Restoring an earlier revision saves its text as a new revision, so nothing is lost.',
  empty: 'No text written in Keen has been saved yet.',
  text: 'the document’s text',
  current: () => documentRow.content_version,
  canRestore: () => canManageIsms,
  savedVersion: (saved) => saved.content_version,
  async onRestored(saved) {
    renderDocument(saved);
    await loadChangelog();
  },
});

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
      revisions.refresh(),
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

window.addEventListener('hashchange', () => activateTabFromHashOrQuery(params, TABS));
load();

import { mountRelatedItems } from '/pages/related-items-tab.js';
mountRelatedItems({ me, kind: 'document', id: new URLSearchParams(location.search).get('id') });
