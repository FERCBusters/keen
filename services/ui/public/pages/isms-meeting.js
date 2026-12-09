import {
  isoDateToDisplay,
  errorText,
  safeExternalHref,
  initNavbar,
  apiGet,
  esc,
  fmtTs,
  getCurrentFramework,
  toast,
  withFramework,
  renderRichTextContent,
  loadEntityChangelog,
  userPillsHtml,
  markRecordNotificationsRead,
} from '/app.js';
import { mountRelatedItems } from '/pages/related-items-tab.js';
import {
  activateTabFromHashOrQuery,
  clauseBadges,
  controlBadges,
} from '/pages/isms-detail-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';

const me = await initNavbar();
const canManageIsms = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
// Someone recorded on a meeting reads it without ISMS access, from My meetings.
const canReadIsms = !!(me?.is_admin || me?.can_view_isms);

const framework = getCurrentFramework();
const params = new URLSearchParams(window.location.search);
const meetingId = params.get('id') || '';
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);

function personBadges(list) {
  return userPillsHtml(list);
}

function linkHtml(link) {
  if (link?.link_type === 'isms_document' && link.document && !canReadIsms)
    return `<li>${esc(link.document.title || link.title)}<span class="small-muted ms-2">ISMS document</span></li>`;
  if (link?.link_type === 'isms_document' && link.document) {
    const doc = link.document;
    const href = withFramework(`/isms-document.html?id=${encodeURIComponent(doc.id)}`, framework);
    return `<li><a href="${esc(href)}">${esc(doc.title)}</a><span class="small-muted ms-2">ISMS document</span></li>`;
  }
  if (link?.url) {
    return `<li><a href="${esc(safeExternalHref(link.url) || '#')}" target="_blank" rel="noopener noreferrer">${esc(link.title || link.url)}</a></li>`;
  }
  return '';
}

function renderMeetingNotes(text) {
  return renderRichTextContent(text, '<p>No agenda/minutes/notes recorded.</p>');
}

function renderMeeting(meeting) {
  const title = meeting.title || 'Meeting minutes';
  document.title = `Keen - ${title}`;
  $('meetingTitle').textContent = title;
  $('meetingMeta').textContent =
    `${isoDateToDisplay(meeting.date) || 'No date'} · ${[meeting.start_time, meeting.end_time].filter(Boolean).join('-') || 'No time recorded'}`;
  $('meetingDate').textContent = isoDateToDisplay(meeting.date) || '-';
  $('meetingTime').textContent =
    [meeting.start_time, meeting.end_time].filter(Boolean).join('-') || '-';
  $('meetingAttendees').innerHTML = personBadges(meeting.attendees);
  $('meetingApologies').innerHTML = personBadges(meeting.apologies);
  $('meetingUpdated').textContent = fmtTs(meeting.updated_at);
  $('meetingNotes').innerHTML = renderMeetingNotes(meeting.agenda_minutes_notes);
  $('meetingLinks').innerHTML = meeting.links.length
    ? `<ul class="mb-0">${meeting.links.map(linkHtml).filter(Boolean).join('')}</ul>`
    : '<span class="small-muted">No supporting links recorded.</span>';
  $('meetingControls').innerHTML = controlBadges(meeting.controls, framework);
  $('meetingClauses').innerHTML = clauseBadges(meeting.clauses, framework);
  const edit = $('editMeetingLink');
  if (edit) {
    edit.href = withFramework(
      `/isms.html?tab=meetings&edit=meeting:${encodeURIComponent(meeting.id)}`,
      framework,
    );
    edit.style.display = canManageIsms ? '' : 'none';
  }
}

async function loadChangelog() {
  await loadEntityChangelog(
    $('meetingChangelog'),
    `/api/v1/isms/meeting/${encodeURIComponent(meetingId)}/changelog?limit=100`,
    { empty: 'No meeting changes have been recorded yet.' },
  );
}

// The threads load when the Comments tab opens.
mountCommentThreads({
  panel: $('meetingComments'),
  me,
  status,
  placeholder: 'Write a comment about these meeting minutes',
  entity: () => ({ type: 'isms_meeting', id: meetingId }),
});

// Attendees read and discuss the minutes; the change history is for ISMS readers.
function activateMeetingTab() {
  activateTabFromHashOrQuery(params, {
    comments: $('meetingCommentsTab'),
    ...(canReadIsms ? { changelog: $('meetingChangelogTab') } : {}),
  });
}

// Without ISMS access the way back is My meetings, and the change history,
// kept for ISMS readers, is left out.
function showAsAttendee() {
  for (const link of [$('meetingBackLink'), $('meetingBackButton')]) {
    link.href = '/account.html#my-meetings';
    link.removeAttribute('data-nav-fw');
  }
  $('meetingBackLink').textContent = '← My meetings';
  $('meetingBackButton').textContent = 'Back to my meetings';
  $('meetingChangelogItem').hidden = true;
}

async function load() {
  if (!meetingId) {
    toast(status, 'Missing meeting id.', 'danger');
    return;
  }
  try {
    const meeting = await apiGet(
      `/api/v1/isms/meetings/${encodeURIComponent(meetingId)}?framework=${encodeURIComponent(framework)}`,
    );
    renderMeeting(meeting);
    markRecordNotificationsRead('meeting', meeting.id);
    if (canReadIsms) await loadChangelog();
    activateMeetingTab();
  } catch (e) {
    toast(status, `Failed to load meeting minutes: ${errorText(e)}`, 'danger');
  }
}

if (!canReadIsms) showAsAttendee();
window.addEventListener('hashchange', activateMeetingTab);
mountRelatedItems({ me, kind: 'meeting', id: meetingId, framework });
load();
