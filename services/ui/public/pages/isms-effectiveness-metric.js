import {
  errorText,
  safeExternalHref,
  initNavbar,
  apiGet,
  esc,
  fmtTs,
  getCurrentFramework,
  toast,
  withFramework,
  userPillHtml,
  sourceBadge,
  canSampleIntoAudit,
  openAuditSampleModal,
  effectivenessMetricValueHtml,
  effectivenessMetricThresholdBadgeHtml,
  loadSourceLabels,
  metricHref,
} from '/app.js';
import { effectivenessControlBadges } from '/pages/isms-detail-common.js';
import { mountCommentThreads } from '/pages/comment-threads.js';

const me = await initNavbar();
const framework = getCurrentFramework();
const params = new URLSearchParams(window.location.search);
const metricId = params.get('id') || params.get('metric') || '';
const status = document.getElementById('status');
const $ = (id) => document.getElementById(id);
const canSampleAudits = canSampleIntoAudit(me, 'isms');
let entry = null;
let sourceMeta = {};
// The entry's page has no tabs: its comments follow the details.
const comments = mountCommentThreads({
  panel: $('metricComments'),
  me,
  status,
  placeholder: 'Write a comment about this metric entry',
  entity: () => ({ type: 'isms_effectiveness_metric', id: metricId }),
});

function measureHref(id) {
  return withFramework(
    `/isms-effectiveness-measure.html?id=${encodeURIComponent(id || '')}`,
    framework,
  );
}

function linkOrDash(url, label) {
  if (!url) return '-';
  return `<a href="${esc(safeExternalHref(url) || '#')}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}

function renderMetric(row) {
  entry = row;
  const measure = entry.measure;
  const title = entry.value_display || 'Metric entry';
  document.title = `Keen - ${title}`;
  $('metricTitle').textContent = title;
  $('metricMeta').textContent = [
    measure.summary || 'Effectiveness measure',
    entry.period || '',
    entry.source_type || 'other',
  ]
    .filter(Boolean)
    .join(' · ');
  $('metricValue').innerHTML =
    `${effectivenessMetricValueHtml(entry, measure, { fallback: 'Metric entry' })}${effectivenessMetricThresholdBadgeHtml(measure, entry)}`;
  $('metricPeriod').textContent = entry.period || 'No period recorded';
  $('metricQualitative').textContent = entry.qualitative_value || '';
  const sourceType = entry.source_type || 'other';
  $('sourceType').replaceChildren(
    sourceBadge(
      sourceType,
      sourceMeta[sourceType],
      withFramework(`/source.html?source=${encodeURIComponent(sourceType)}`, framework),
    ),
  );
  $('sourceTitle').textContent = entry.source_title || '-';
  $('sourceReference').textContent = entry.source_reference || '-';
  $('sourceUrl').innerHTML = linkOrDash(entry.source_url, entry.source_url || 'Open source');
  $('sourceEvent').innerHTML = entry.source_event_id
    ? `<a class="font-monospace" href="${esc(withFramework(`/event.html?id=${encodeURIComponent(entry.source_event_id)}`, framework))}" title="Open Keen event">${esc(entry.source_event_id)}</a>`
    : '-';
  $('metricNotes').textContent = entry.notes || 'No notes recorded.';
  $('rawPayload').textContent = JSON.stringify(entry.raw_payload || {}, null, 2);
  $('metricRecorded').textContent = fmtTs(entry.recorded_at);
  $('metricCreated').textContent = fmtTs(entry.created_at);
  $('metricUpdated').textContent = fmtTs(entry.updated_at);
  $('metricControls').innerHTML = effectivenessControlBadges(measure.controls, framework);

  const parentTitle = measure.summary || 'Effectiveness measure';
  const parentHref = measureHref(measure.id || entry.measure_id);
  $('parentMeasureTitle').textContent = parentTitle;
  $('parentMeasureTitle').href = parentHref;
  $('parentMetricKey').innerHTML = measure.metric_key
    ? `<code>${esc(measure.metric_key)}</code>${measure.owner ? ` · ${userPillHtml(measure.owner)}` : ''}`
    : measure.owner
      ? userPillHtml(measure.owner)
      : '-';
  $('parentMetricDefinition').textContent = measure.description || '-';
  $('openMeasureLink').href = parentHref;
  $('metricBreadcrumb').href = parentHref;

  const sample = $('sampleMetricAudit');
  if (sample) sample.style.display = canSampleAudits ? '' : 'none';
}

async function load() {
  if (!metricId) {
    toast(status, 'Missing effectiveness metric id.', 'danger');
    return;
  }
  try {
    sourceMeta = await loadSourceLabels();
    const row = await apiGet(
      `/api/v1/isms/effectiveness-metrics/${encodeURIComponent(metricId)}?framework=${encodeURIComponent(framework)}`,
    );
    renderMetric(row);
    await comments.refresh();
  } catch (e) {
    toast(status, `Failed to load effectiveness metric: ${errorText(e)}`, 'danger');
  }
}

// The button is shown once the entry has loaded.
$('sampleMetricAudit')?.addEventListener('click', () => {
  openAuditSampleModal({
    me,
    entityType: 'isms_effectiveness_metric',
    entityId: entry.id,
    title: entry.value_display || 'Metric entry',
    evidenceUrl: metricHref(entry.id, framework),
    framework,
    statusEl: status,
  });
});

load();
