// An event range on a story: how many of its events the reader may see, and
// the Events page filters it keeps, in one line.
const FILTER_LABELS = {
  source: 'source',
  control: 'control',
  clause: 'clause',
  rule: 'mapping rule',
};

export function rangeSummary(range) {
  const count = range.event_count;
  const parts = [
    Number.isInteger(count)
      ? `${count} event${count === 1 ? '' : 's'}`
      : 'not counted: a regular expression filters it',
  ];
  const filters = range.filters || {};
  for (const [name, label] of Object.entries(FILTER_LABELS)) {
    if (filters[name]) parts.push(`${label} ${filters[name]}`);
  }
  const texts = Array.isArray(filters.f) ? filters.f.length : 0;
  if (texts) parts.push(`${texts} text filter${texts === 1 ? '' : 's'}`);
  if (filters.unmapped) parts.push('unmapped only');
  return parts.join(' · ');
}
