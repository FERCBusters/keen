// What can be done with one event wherever it is shown: on its own page, and
// from its row's menu in a list of events.
import { getCurrentFramework, openAuditSampleModal, withFramework } from '/app.js';

// Mapping rules are an administrator's to write.
export function canMapEvents(me) {
  return Boolean(me?.is_admin);
}

// The mapping editor, opened with the event as the draft of a new rule and
// any chosen controls or clauses as its targets.
export function mappingRuleHref(eventId, framework, refs = []) {
  const p = new URLSearchParams();
  p.set('framework', framework);
  p.set('from_event', eventId);
  if (refs.length) p.set('targets', refs.join(','));
  return '/admin.html?' + p.toString() + '#evidence-config';
}

// The sampling dialog for one event. The evidence reference it offers is the
// event's own page, whichever page the dialog opens on.
export function sampleEventIntoAudit({ me, event, framework, statusEl, onSampled = null }) {
  const fw = framework || getCurrentFramework();
  return openAuditSampleModal({
    me,
    entityType: 'event',
    entityId: event.id,
    title: event.summary,
    evidenceUrl: withFramework(`/event.html?id=${encodeURIComponent(event.id)}`, fw),
    framework: fw,
    statusEl,
    onSampled,
  });
}
