// The statuses an anomaly is shown in, shared by the Anomalies register and
// each anomaly's page. The API names each anomaly's state: an open anomaly is
// ongoing while its change continues, and awaits review once its change has
// ended. Both open states keep the open colour, so they read as open, and
// their words and icons tell them apart. Each status's tile says what it
// means, and its badge's tooltip says so with whether it is open.
import { icon, node } from '/app.js';

export const ANOMALY_STATES = {
  ongoing: {
    label: 'Ongoing',
    detail: 'Its change continues',
    title: 'Open, and its change continues',
    tone: 'warning',
    icon: 'bi-activity',
  },
  awaiting_review: {
    label: 'Awaiting review',
    detail: 'Its change has ended',
    title: 'Open, and its change has ended',
    tone: 'warning',
    icon: 'bi-flag-fill',
  },
  dismissed: {
    label: 'Dismissed',
    detail: 'A false positive, or expected',
    title: 'Dismissed as a false positive, or as expected',
    tone: 'secondary',
    icon: 'bi-slash-circle',
  },
  promoted: {
    label: 'Made into a record',
    detail: 'A story or an incident',
    title: 'Made into a story or an incident',
    tone: 'success',
    icon: 'bi-check2-circle',
  },
};

// An anomaly's status as a badge, its meaning in the badge's tooltip.
export function anomalyStateBadge(state) {
  const meta = ANOMALY_STATES[state];
  return node(
    'span',
    { class: `badge text-bg-${meta.tone}`, title: meta.title, 'data-state': state },
    icon(`${meta.icon} me-1`),
    meta.label,
  );
}
