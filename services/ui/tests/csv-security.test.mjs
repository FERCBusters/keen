import test from 'node:test';
import assert from 'node:assert/strict';
import { csvEscape } from '../public/csv.js';

test('spreadsheet exports quote hostile text as literal cells', () => {
  for (const text of ['=1+1', '+1+1', '-1+1', '@SUM(1)', '  =1']) {
    assert.equal(csvEscape(text), "'" + text);
  }
  // A reader that splits on semicolons or tabs starts a cell after each one
  // and after a line break, whatever the file's delimiter and quoting.
  assert.equal(csvEscape('\t=1'), "'\t'=1");
  assert.equal(csvEscape('\n=1'), '"\'\n\'=1"');
  assert.equal(csvEscape('x;=1+1;y'), "x;'=1+1;y");
  assert.equal(csvEscape('a\t @SUM(1)'), "a\t '@SUM(1)");
  assert.equal(csvEscape('x\n=1+1;y'), '"x\n\'=1+1;y"');
  assert.equal(csvEscape('a; b\nline = one'), '"a; b\nline = one"');
  assert.equal(
    csvEscape('=HYPERLINK("https://example.invalid","x")'),
    '"\'=HYPERLINK(""https://example.invalid"",""x"")"',
  );
  assert.equal(csvEscape(-2), '-2');
  assert.equal(csvEscape('ordinary'), 'ordinary');
  assert.equal(csvEscape('a,b'), '"a,b"');
});

test('after a separator, whatever an importer skips is skipped before the guard', () => {
  // The server's export skips these too; a semicolon-splitting reader would
  // otherwise begin a cell with the formula.
  for (const skipped of ['\v', '\f', '\x00', '﻿', '\v \f']) {
    assert.equal(csvEscape(`x;${skipped}=HYPERLINK(1)`), `x;${skipped}'=HYPERLINK(1)`);
  }
  assert.equal(csvEscape('a; ;\v=b'), "a; ;\v'=b");
  assert.equal(csvEscape('a\t\v\f@b'), "a\t\v\f'@b");
  // Without a separator, a skipped character begins no cell.
  assert.equal(csvEscape('a \v=b'), 'a \v=b');
  assert.equal(csvEscape('a\x00﻿=b'), 'a\x00﻿=b');
  assert.equal(csvEscape('a;;'), 'a;;');
});

test('the guard changes the places the separator rule names', () => {
  // The rule as written on the server: a separator, then only skipped
  // characters, before a formula's first character.
  const rule = /([;\t\r\n][ \t\r\n\v\f\x00﻿]*)(?=[=+@-])/g;
  const alphabet = ";\t\r\n \v\f\x00﻿=+-@a'";
  let seed = 7;
  const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  for (let i = 0; i < 20000; i += 1) {
    let value = '';
    for (let n = Math.floor(next() * 13); n > 0; n -= 1) {
      value += alphabet[Math.floor(next() * alphabet.length)];
    }
    let ruled = value.replace(rule, "$1'");
    if (/^[ \t\r\n\v\f\x00﻿]*[=+@-]/.test(ruled) || /^[\t\r\n]/.test(ruled)) {
      ruled = "'" + ruled;
    }
    const quoted = /[",\n\r]/.test(ruled) ? `"${ruled.replace(/"/g, '""')}"` : ruled;
    assert.equal(csvEscape(value), quoted, JSON.stringify(value));
  }
});

test('a long run of separators costs its length', () => {
  // Read again from every character of the run, 40,000 characters took
  // seconds and a few megabytes would take hours.
  for (const run of [
    ';' + '\n'.repeat(4_000_000) + 'x',
    '\t'.repeat(4_000_000),
    ' ;'.repeat(2_000_000),
  ]) {
    const started = performance.now();
    const cell = csvEscape(run);
    assert.ok(cell.length >= run.length);
    assert.ok(performance.now() - started < 1000);
  }
});
