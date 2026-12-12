// Protect spreadsheet exports while preserving numeric values. The rule is the
// server's (mosp's security/csv.py), character for character.

// What importers skip before a cell's first character.
const SKIPPED = ' \\t\\r\\n\\v\\f\\x00\\ufeff';
// A spreadsheet that splits on semicolons or tabs starts a cell after each one,
// and after a line break, whatever this file's delimiter and quoting; what
// follows is skipped as the start of a value is. So a formula is guarded when
// the run of separators and skipped characters before it holds a separator.
// Each run is matched only from its first character: a run read again from
// every character within it would cost the square of its length.
const RUN_BEFORE_FORMULA = new RegExp(`(?<![;${SKIPPED}])[;${SKIPPED}]+(?=[=+@-])`, 'g');
const SEPARATOR = /[;\t\r\n]/;
const FORMULA_START = new RegExp(`^[${SKIPPED}]*[=+@-]`);

export function csvEscape(value) {
  if (value == null) return '';
  let text = String(value);
  if (typeof value === 'string') {
    text = text.replace(RUN_BEFORE_FORMULA, (run) => (SEPARATOR.test(run) ? `${run}'` : run));
    if (FORMULA_START.test(text) || /^[\t\r\n]/.test(text)) {
      text = "'" + text;
    }
  }
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}
