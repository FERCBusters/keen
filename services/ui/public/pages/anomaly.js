// One anomaly on its own page: each source's change with a link to its events
// in the change's time window, the context, what its reviewer may do, its
// comments and its changelog. The API checks every permission; the page only
// leaves out what the reader cannot do.
import {
  errorText,
  initNavbar,
  apiGet,
  apiPost,
  fmtLasted,
  fmtTs,
  node,
  toast,
  getCurrentFramework,
  sourceBadge,
  withFramework,
  loadEntityChangelog,
  markRecordNotificationsRead,
} from '/app.js';
import { anomalyStateBadge } from '/pages/anomaly-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';

const $ = (id) => document.getElementById(id);
const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(location.search);
const anomalyId = params.get('id') || '';
const enc = encodeURIComponent;
const base = `/api/v1/anomalies/${enc(anomalyId)}`;
const KINDS = { spike: 'Spike', quiet: 'Went quiet', collection_failing: 'Collection failing' };
const DISMISSALS = { false_positive: 'a false positive', expected: 'expected' };
let current = null;

function badge([className, label]) {
  return node('span', { class: `badge ${className}` }, label);
}

// The source's events from the start of its change to its end, or to now
// while it continues. Times are UTC, as the Events page reads them.
function eventsHref(member) {
  const query = new URLSearchParams({ source: member.source, start_ts: member.started_at });
  if (member.ended_at) query.set('end_ts', member.ended_at);
  return withFramework(`/events.html?${query}`, framework);
}

function memberRow(member) {
  const kind = KINDS[member.kind];
  return node(
    'tr',
    { 'data-source': member.source },
    node(
      'td',
      {},
      sourceBadge(
        member.source,
        member,
        withFramework(`/source.html?source=${enc(member.source)}&tab=insights`, framework),
      ),
    ),
    node('td', {}, member.usually_together ? `${kind} (usually moves with another source)` : kind),
    node('td', { class: 'small-muted' }, fmtTs(member.started_at)),
    node('td', { class: 'small-muted' }, member.ended_at ? fmtTs(member.ended_at) : 'Continuing'),
    node('td', {}, String(member.observed_events)),
    node('td', {}, String(member.expected_events)),
    node(
      'td',
      { class: 'text-end' },
      node(
        'a',
        {
          class: 'btn btn-sm btn-outline-primary',
          href: eventsHref(member),
          'data-events-link': '',
        },
        'View events',
      ),
    ),
  );
}

// The story or incident made from the anomaly, or a note that the reader
// cannot open it.
function linked(record, [label, withheld], href) {
  if (!record) return null;
  if (record.withheld) return node('div', { class: 'small-muted' }, withheld);
  return node(
    'div',
    {},
    `${label}: `,
    node('a', { href: withFramework(`${href}?id=${enc(record.id)}`, framework) }, record.title),
  );
}

function settledNode(anomaly) {
  const by = anomaly.decided_by || 'a removed account';
  const when = fmtTs(anomaly.decided_at);
  const line =
    anomaly.status === 'dismissed'
      ? `Dismissed as ${DISMISSALS[anomaly.dismissal]} by ${by} on ${when}.`
      : `Made into a record by ${by} on ${when}.`;
  return [
    node('div', {}, line),
    anomaly.note ? node('div', { class: 'small-muted' }, anomaly.note) : null,
    anomaly.evidence_held
      ? null
      : node(
          'div',
          { class: 'small-muted' },
          'Evidence retention has deleted the events this anomaly covered.',
        ),
    linked(anomaly.story, ['Story', 'A story you cannot open.'], '/story.html'),
    linked(anomaly.incident, ['Incident', 'An incident you cannot open.'], '/incident.html'),
  ].filter(Boolean);
}

function context(anomaly) {
  if (anomaly.broad)
    return "Most watched sources changed at once: check Keen's own collection and network first.";
  if (anomaly.correlated)
    return 'These sources do not usually rise and fall together, so a common cause is worth checking.';
  return '';
}

function render(anomaly) {
  current = anomaly;
  document.title = `Keen - ${anomaly.title}`;
  $('anomalyTitle').textContent = anomaly.title;
  const progress = anomaly.ended_at
    ? `ended ${fmtTs(anomaly.ended_at)}, lasted ${fmtLasted(anomaly.started_at, anomaly.ended_at)}`
    : 'continuing';
  $('anomalyMeta').textContent =
    `Started ${fmtTs(anomaly.started_at)} · ${progress} · detected ${fmtTs(anomaly.detected_at)}`;
  $('anomalyBadges').replaceChildren(
    anomalyStateBadge(anomaly.state),
    ...(anomaly.correlated ? [badge(['text-bg-info', 'Sources changed together'])] : []),
  );
  const text = context(anomaly);
  $('anomalyContext').hidden = !text;
  $('anomalyContext').textContent = text;
  $('members').replaceChildren(...anomaly.members.map(memberRow));
  const open = anomaly.status === 'open';
  $('settled').hidden = open;
  $('settled').replaceChildren(...(open ? [] : settledNode(anomaly)));
  const promote = anomaly.can_make_story || anomaly.can_make_incident;
  $('actions').hidden = !anomaly.can_manage || !(open || promote || anomaly.can_reopen);
  $('promoteForm').hidden = !promote;
  $('makeStory').hidden = !anomaly.can_make_story;
  $('makeIncident').hidden = !anomaly.can_make_incident;
  $('makeIncident').textContent = open ? 'Open incident' : 'Escalate to incident';
  $('promoteTitle').value = anomaly.title;
  $('dismissForm').hidden = !open;
  $('reopenRow').hidden = !anomaly.can_reopen;
}

function loadChangelog() {
  return loadEntityChangelog($('changelog'), `${base}/changelog?limit=100`, {
    empty: 'No changes recorded.',
  });
}

async function change(action, body, done) {
  try {
    render(
      await apiPost(`${base}/${action}?framework=${enc(framework)}`, {
        ...body,
        expected_version: current.version,
      }),
    );
    toast($('status'), done, 'success');
    // Settling it reads its notifications for whoever settled it, including
    // any that arrived while the page was open.
    window.keenRefreshBell?.();
    await loadChangelog();
  } catch (error) {
    toast($('status'), `Failed to change the anomaly: ${errorText(error)}`, 'danger');
  }
}

function promote(target) {
  const title = $('promoteTitle').value.trim();
  change(
    'promote',
    title ? { target, title } : { target },
    target === 'story' ? 'Story created.' : 'Incident opened.',
  );
}

const comments = mountCommentThreads({
  panel: $('commentPanel'),
  me,
  status: $('status'),
  placeholder: 'Write a comment about this anomaly',
  // The page stops before loading comments when no anomaly is named.
  entity: () => ({ type: 'anomaly', id: anomalyId }),
  onCount: (count) => ($('commentCount').textContent = count ? String(count) : ''),
});

$('makeStory').addEventListener('click', () => promote('story'));
$('makeIncident').addEventListener('click', () => promote('incident'));
$('promoteForm').addEventListener('submit', (ev) => ev.preventDefault());
$('dismissForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  change(
    'dismiss',
    { dismissal: $('dismissal').value, note: $('dismissNote').value.trim() },
    'Anomaly dismissed.',
  );
});
$('reopen').addEventListener('click', () => change('reopen', {}, 'Anomaly reopened.'));

try {
  if (!anomalyId) throw new Error('No anomaly was named.');
  const detail = await apiGet(base);
  render(detail);
  const tab = params.get('tab');
  if (['comments', 'changelog'].includes(tab)) {
    window.bootstrap.Tab.getOrCreateInstance($(`${tab}Tab`)).show();
  }
  await Promise.all([
    comments.refresh(),
    loadChangelog(),
    markRecordNotificationsRead('anomaly', detail.id),
  ]);
} catch (error) {
  toast($('status'), `Failed to load the anomaly: ${errorText(error)}`, 'danger');
  $('anomalyTitle').textContent = 'Anomaly unavailable';
}
