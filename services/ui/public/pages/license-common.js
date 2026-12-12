// What the licence pages, the asset matrix and an asset's page show alike: a
// licence's page, its term and where that term stands.
import { isoDateToDisplay, node, withFramework } from '/app.js';

export function licenseHref(id, framework) {
  return withFramework(`/license.html?id=${encodeURIComponent(id)}`, framework);
}

// Where a licence's term or an asset's warranty stands, as a badge once it is
// due or past; nothing while it is current or has no end.
export function termBadge(term) {
  if (!term || term.status === 'current') return null;
  const tone = term.status === 'expired' ? 'danger' : 'warning';
  return node('span', { class: `badge text-bg-${tone} ms-1` }, term.label);
}

// A licence's dates as one phrase: from, until, or from and until.
export function termText(license) {
  if (!license.starts_on && !license.ends_on) return '-';
  if (!license.ends_on) return `From ${isoDateToDisplay(license.starts_on)}`;
  const end = isoDateToDisplay(license.ends_on);
  return license.starts_on ? `${isoDateToDisplay(license.starts_on)} – ${end}` : `Until ${end}`;
}

// The fields of a licence form, as the API takes them. A blank code keeps the
// recorded one unless `clearCode` asks to remove it.
export function licensePayload(fields, { clearCode = false } = {}) {
  const payload = {
    name: fields.name.value,
    description: fields.description.value,
    starts_on: fields.starts.value || null,
    ends_on: fields.ends.value || null,
    auto_renews: fields.autoRenews.checked,
    renewal_notice_days: Number(fields.notice.value || 0),
  };
  const code = fields.code.value;
  if (clearCode) payload.code = '';
  else if (code.trim()) payload.code = code;
  return payload;
}
