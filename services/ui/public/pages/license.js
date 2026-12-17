// A licence's own page: its term and where it stands, its code for ISMS
// managers, the assets naming it and their owners, its files and links, its
// comments and its history.
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPostForm,
  assetHref,
  confirmAction,
  errorText,
  fmtTs,
  getCurrentFramework,
  initNavbar,
  isoDateToDisplay,
  loadEntityChangelog,
  markRecordNotificationsRead,
  node,
  toast,
  withFramework,
} from '/app.js';
import { activateTabFromHashOrQuery } from '/pages/isms-detail-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';
import { addLinkRow, editLinks, formLinks, linkList } from '/pages/outside-links.js';
import { chosenFiles, renderFiles } from '/pages/record-files.js';
import { licensePayload, termBadge, termText } from '/pages/license-common.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(location.search);
const licenseId = params.get('id') || '';
const $ = (id) => document.getElementById(id);
const status = $('status');
const canManage = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
const base = `/api/v1/isms/licenses/${encodeURIComponent(licenseId)}`;
const fw = `framework=${encodeURIComponent(framework)}`;
let license = null;

const fields = {
  name: $('licenseName'),
  description: $('licenseDescription'),
  starts: $('licenseStarts'),
  ends: $('licenseEnds'),
  notice: $('licenseNotice'),
  autoRenews: $('licenseAutoRenews'),
  code: $('licenseCode'),
};

// The threads load when the Comments tab opens.
mountCommentThreads({
  panel: $('licenseComments'),
  me,
  status,
  placeholder: 'Write a comment about this licence',
  entity: () => ({ type: 'isms_license', id: licenseId }),
});

function dateOrDash(value) {
  return value ? isoDateToDisplay(value) : '-';
}

function renderAssets(items) {
  $('licenseAssetCount').textContent = String(items.length);
  $('licenseAssets').replaceChildren(
    ...(items.length
      ? items.map((item) =>
          node(
            'tr',
            {},
            node('td', {}, node('a', { href: assetHref(item.id, framework) }, item.name)),
            node(
              'td',
              {},
              node(
                'span',
                {
                  class: `badge ${item.status === 'active' ? 'badge-soft' : 'text-bg-secondary'}`,
                },
                item.status_label,
              ),
            ),
            node('td', {}, item.owner_org_node?.name || '-'),
          ),
        )
      : [
          node(
            'tr',
            {},
            node('td', { colspan: '3', class: 'small-muted' }, 'No asset names this licence.'),
          ),
        ]),
  );
}

function renderLicense(row) {
  license = row;
  document.title = `Keen - ${row.name}`;
  $('licenseTitle').textContent = row.name;
  $('licenseMeta').textContent = [termText(row), `updated ${fmtTs(row.updated_at)}`]
    .filter((part) => part !== '-')
    .join(' · ');
  $('licenseDescriptionText').textContent = row.description || 'No description recorded.';
  const term = row.term;
  $('licenseTerm').replaceChildren(
    term ? term.label : 'No end date',
    ...[termBadge(term)].filter(Boolean),
  );
  $('licenseStartsText').textContent = dateOrDash(row.starts_on);
  $('licenseEndsText').textContent = dateOrDash(row.ends_on);
  $('licenseRenews').textContent = row.auto_renews ? 'Yes' : 'No';
  $('licenseNoticeText').textContent = `${row.renewal_notice_days} days before it ends`;
  $('licenseCodeState').textContent = row.has_code ? 'Recorded' : 'Not recorded';
  // Only managers read a code, one request at a time; each read is recorded.
  $('showLicenseCode').hidden = !(canManage && row.has_code);
  $('licenseCodeValue').hidden = true;
  $('showLicenseCode').textContent = 'Show';
  $('licenseUpdated').textContent = fmtTs(row.updated_at);
  $('licenseAlerts').replaceChildren(
    ...(term && term.status !== 'current'
      ? [
          node(
            'div',
            {
              class: `alert alert-${term.status === 'expired' ? 'danger' : 'warning'} py-2`,
              role: 'status',
            },
            `${term.label}: the owners of the active assets below are told.`,
          ),
        ]
      : []),
  );
  renderAssets(row.assets);
  renderFiles($('licenseFiles'), row.attachments, { canEdit: canManage });
  $('licenseFileForm').hidden = !canManage;
  $('licenseLinks').replaceChildren(linkList(row.links));
  $('editLicenseLinks').hidden = !canManage;
  $('editLicense').hidden = !canManage;
  $('deleteLicense').hidden = !canManage;
  // A licence an asset names stays until no asset names it.
  $('deleteLicense').disabled = row.assets.length > 0;
  $('deleteLicense').title = row.assets.length
    ? 'Assets name this licence; choose another licence for them first.'
    : '';
}

async function loadChangelog() {
  await loadEntityChangelog(
    $('licenseChangelog'),
    `/api/v1/isms/license/${encodeURIComponent(licenseId)}/changelog?limit=100`,
    { empty: 'No changes have been recorded for this licence yet.' },
  );
}

const tabs = () => ({
  comments: $('licenseCommentsTab'),
  changelog: $('licenseChangelogTab'),
});

async function load() {
  if (!licenseId) {
    toast(status, 'Missing licence id.', 'danger');
    return;
  }
  try {
    const row = await apiGet(base);
    renderLicense(row);
    markRecordNotificationsRead('license', row.id);
    await loadChangelog();
    activateTabFromHashOrQuery(params, tabs());
  } catch (e) {
    toast(status, `Failed to load licence: ${errorText(e)}`, 'danger');
  }
}

// Save, refresh the licence from the answer, and say so; a refusal says why.
async function change(request, message) {
  try {
    renderLicense(await request());
    await loadChangelog();
    toast(status, message, 'success');
    return true;
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return false;
  }
}

// --- Details ----------------------------------------------------------------------

function showForm(visible) {
  $('licenseFormCard').hidden = !visible;
  if (!visible) return;
  fields.name.value = license.name;
  fields.description.value = license.description;
  fields.starts.value = license.starts_on || '';
  fields.ends.value = license.ends_on || '';
  fields.notice.value = String(license.renewal_notice_days);
  fields.autoRenews.checked = license.auto_renews;
  fields.code.value = '';
  $('licenseClearCode').checked = false;
  fields.name.focus();
}

$('editLicense').addEventListener('click', () => showForm($('licenseFormCard').hidden));
$('cancelLicense').addEventListener('click', () => showForm(false));
$('licenseForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const payload = licensePayload(fields, { clearCode: $('licenseClearCode').checked });
  if (await change(() => apiPatch(`${base}?${fw}`, payload), 'Licence saved.')) showForm(false);
});

$('deleteLicense').addEventListener('click', async () => {
  if (
    !(await confirmAction({
      title: `Delete ${license.name}`,
      message: 'Delete the licence, its files and its links?',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return;
  try {
    await apiDelete(`${base}?${fw}`);
    location.assign(withFramework('/isms.html?tab=licenses', framework));
  } catch (e) {
    toast(status, errorText(e), 'danger');
  }
});

$('showLicenseCode').addEventListener('click', async () => {
  const shown = $('licenseCodeValue');
  if (!shown.hidden) {
    shown.hidden = true;
    shown.querySelector('code').textContent = '';
    $('showLicenseCode').textContent = 'Show';
    return;
  }
  try {
    const { code } = await apiPost(`${base}/code`, {});
    shown.querySelector('code').textContent = code;
    shown.hidden = false;
    $('showLicenseCode').textContent = 'Hide';
    await loadChangelog();
  } catch (e) {
    toast(status, errorText(e), 'danger');
  }
});

// --- Files ------------------------------------------------------------------------

$('licenseFileForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  let data;
  try {
    data = chosenFiles($('licenseFileInput'));
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return;
  }
  if (!data) return;
  $('licenseFileSubmit').disabled = true;
  const saved = await change(() => apiPostForm(`${base}/attachments`, data), 'Files attached.');
  $('licenseFileSubmit').disabled = false;
  if (saved) $('licenseFileInput').value = '';
});

$('licenseFiles').addEventListener('click', async (ev) => {
  const button = ev.target.closest('[data-remove-attachment]');
  if (!button) return;
  if (
    !(await confirmAction({
      title: 'Remove this file',
      message: `Remove “${button.dataset.attachmentName}” from this licence? The file is deleted.`,
      confirmLabel: 'Remove',
      danger: true,
    }))
  )
    return;
  await change(
    () => apiDelete(`${base}/attachments/${encodeURIComponent(button.dataset.removeAttachment)}`),
    'File removed.',
  );
});

// --- Links ------------------------------------------------------------------------

$('editLicenseLinks').addEventListener('click', () => {
  editLinks($('licenseLinkRows'), license.links);
  $('licenseLinksForm').hidden = false;
  $('licenseLinks').hidden = true;
});
$('addLicenseLink').addEventListener('click', () => addLinkRow($('licenseLinkRows')));
$('cancelLicenseLinks').addEventListener('click', () => {
  $('licenseLinksForm').hidden = true;
  $('licenseLinks').hidden = false;
});
$('licenseLinksForm').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  let links;
  try {
    links = formLinks($('licenseLinkRows'));
  } catch (e) {
    toast(status, errorText(e), 'danger');
    return;
  }
  if (await change(() => apiPatch(`${base}?${fw}`, { links }), 'Links saved.')) {
    $('licenseLinksForm').hidden = true;
    $('licenseLinks').hidden = false;
  }
});

window.addEventListener('hashchange', () => activateTabFromHashOrQuery(params, tabs()));
load();
