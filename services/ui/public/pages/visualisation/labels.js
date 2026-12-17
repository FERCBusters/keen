// Shortening a long label for a chart.

export function truncateMiddleText(value, maxChars = 64) {
  const s = String(value || '').trim();
  const n = Number(maxChars);
  if (!n || s.length <= n) return s;
  if (n <= 4) return s.slice(0, n);
  const left = Math.ceil((n - 1) / 2);
  const right = Math.floor((n - 1) / 2);
  return `${s.slice(0, left)}…${s.slice(s.length - right)}`;
}
