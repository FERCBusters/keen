// Compiled-Bootstrap colour bindings in the app stylesheet, and live-region
// roles on the toast-populated status strips. The colour values here are the
// ones verified for WCAG AA contrast (see the comment block near the top of
// public/styles.css): white text on the compiled danger red #dc3545 measures
// 4.53:1, with almost no margin over the 4.5:1 small status text needs; the
// bound red #cd2a3a measures 5.27:1. The raw .text-danger and .text-secondary
// utilities fall to 4.17:1 and 4.32:1 on the tinted canvas and lower on the
// dark panels.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';

const publicRoot = new URL('../public/', import.meta.url);
const readPublic = (name) => readFile(new URL(name, publicRoot), 'utf8');

// WCAG 2 contrast ratio between two #rrggbb colours.
function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const value = parseInt(hex.slice(i, i + 2), 16) / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

// Every surface a button sits on, measured in Chromium with Bootstrap 5.3.8
// and the pinned design system: the page canvas, cards with their headers and
// footers, list groups, tables, modals, dropdowns, .bg-light, .bg-white,
// tertiary panels and the six alert colours, in all nine themes.
const SURFACES = {
  light: [
    '#f6efe2',
    '#f8f9fa',
    '#ffffff',
    '#efe9dc',
    '#f8d7da',
    '#d1e7dd',
    '#e2e3e5',
    '#fcfcfd',
    '#fff3cd',
    '#cff4fc',
    '#f1f6fc',
    '#eaeff5',
    '#f4f8ff',
    '#edf1f8',
    '#f3fbf6',
    '#ecf4ef',
    '#fff7f2',
    '#f8f0eb',
    '#fff5fa',
    '#f8eef3',
    '#f6f8fb',
    '#eff1f4',
    '#f3fbfa',
    '#ecf4f3',
    '#f7f4fb',
    '#f0edf4',
  ],
  dark: [
    '#191611',
    '#262117',
    '#322c20',
    '#2b3035',
    '#2c0b0e',
    '#051b11',
    '#161719',
    '#343a40',
    '#332701',
    '#032830',
    '#141820',
    '#202631',
    '#29313e',
  ],
};
// Bootstrap 5.3.8 compiles these into its outline buttons, and sets these
// emphasis tokens for each colour mode.
const COMPILED = {
  success: '#198754',
  danger: '#dc3545',
  warning: '#ffc107',
  info: '#0dcaf0',
  dark: '#212529',
};
const EMPHASIS = {
  light: { success: '#0a3622', danger: '#58151c', warning: '#664d03', info: '#055160' },
  dark: { success: '#75b798', danger: '#ea868f', warning: '#ffda6a', info: '#6edff6' },
};
// The design system's body text in the dark themes: the Sand family's, which
// the other palettes keep, and Ink's.
const DARK_BODY_TEXT = ['#f2ede2', '#edf0f6'];

// The colours each outline button's text and border take in each mode, read
// from a stylesheet the way the browser resolves them.
function outlineColours(css) {
  const declarations = (selector) =>
    [...css.matchAll(new RegExp(`(?:^|\\n)${selector} \\{([^}]*)\\}`, 'g'))]
      .map((m) => m[1])
      .join('\n');
  const declared = (block, property) =>
    (block.match(new RegExp(`${property}:\\s*([^;]+);`)) || [])[1]?.trim();
  const resolve = (value, mode) => {
    const token = value.match(/^var\((--[a-z-]+)\)$/)?.[1];
    if (!token) return [value];
    const emphasis = token.match(/^--bs-([a-z]+)-text-emphasis$/);
    if (emphasis) return [EMPHASIS[mode][emphasis[1]]];
    if (token === '--bs-body-color' && mode === 'dark') return DARK_BODY_TEXT;
    const root = declarations(':root');
    const own =
      mode === 'dark'
        ? declared(declarations(":root\\[data-bs-theme='dark'\\]"), token)
        : undefined;
    const bound = own || declared(root, token);
    assert.ok(bound, `${token} is declared for the ${mode} themes`);
    return resolve(bound, mode);
  };
  const out = { light: {}, dark: {} };
  for (const mode of ['light', 'dark']) {
    for (const colour of Object.keys(COMPILED)) {
      const selector = `\\.btn-outline-${colour}`;
      const block = [
        declarations(selector),
        mode === 'dark' ? declarations(`:root\\[data-bs-theme='dark'\\] ${selector}`) : '',
      ].join('\n');
      const text = declared(block, '--bs-btn-color');
      assert.equal(
        declared(block, '--bs-btn-border-color'),
        text,
        `.btn-outline-${colour} keeps its border the colour of its text`,
      );
      out[mode][colour] = text ? resolve(text, mode) : [COMPILED[colour]];
    }
  }
  return out;
}

function outlineFailures(css) {
  const failures = [];
  for (const [mode, colours] of Object.entries(outlineColours(css))) {
    for (const [colour, values] of Object.entries(colours)) {
      for (const value of values) {
        const worst = Math.min(...SURFACES[mode].map((surface) => contrast(value, surface)));
        if (worst < 4.5) failures.push(`${mode} .btn-outline-${colour} ${worst.toFixed(2)}:1`);
      }
    }
  }
  return failures;
}

test('outline status buttons clear 4.5:1 on every surface in every theme', async () => {
  const css = await readPublic('styles.css');
  assert.deepEqual(outlineFailures(css), []);
  // Bootstrap's compiled palette fails the same check, so the check would
  // catch a binding that went missing.
  assert.deepEqual(outlineFailures(''), [
    'light .btn-outline-success 3.39:1',
    'light .btn-outline-danger 3.39:1',
    'light .btn-outline-warning 1.22:1',
    'light .btn-outline-info 1.47:1',
    'dark .btn-outline-success 2.54:1',
    'dark .btn-outline-danger 2.54:1',
    'dark .btn-outline-dark 1.01:1',
  ]);
});

test('the compiled danger palette is bound to a red that passes 4.5:1 with white', async () => {
  const css = await readPublic('styles.css');
  assert.match(css, /--bs-danger: #cd2a3a;/);
  assert.match(css, /--bs-danger-rgb: 205, 42, 58;/);
});

test('the .text-danger and .text-secondary utilities resolve to accessible tokens', async () => {
  const css = await readPublic('styles.css');
  assert.match(css, /\.text-danger \{\s*color: var\(--bs-danger-text-emphasis\) !important;/);
  assert.match(css, /\.text-secondary \{\s*color: var\(--keen-muted\) !important;/);
});

test('app-owned danger literals reuse the bound danger token', async () => {
  const [css, planning] = await Promise.all([readPublic('styles.css'), readPublic('planning.css')]);
  // The score pill, the ISMS applicability matrix cells and the SWOT
  // quadrant border carry status colour; none may keep the failing literal.
  assert.match(css, /\.score-pill\.score-high \{\s*background: var\(--bs-danger\);/);
  assert.match(
    css,
    /\.isms-app-matrix-table \.isms-app-cell-high \{\s*--bs-table-bg: var\(--bs-danger\);/,
  );
  assert.match(planning, /\.quadrant-threat \{\s*border-top: 4px solid var\(--bs-danger\);/);
});

// Every rule in a stylesheet, comments removed, as [selector list, body].
const rules = (css) =>
  [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [
    m[1].trim().replace(/\s+/g, ' '),
    m[2],
  ]);
const DARK = ":root[data-bs-theme='dark'] ";

// Text and focus or selection outlines drawn in the darker accent shades (the
// raw accent, Bootstrap's primary that the design system binds to it, and its
// 700 shade) measure 1.4:1 to 2:1 on the dark canvases. Such a rule takes a
// mode-aware token (--bs-link-color for text, --keen-chart-accent for outlines)
// or comes with a dark-theme rule of its own. Status colours used as text sit
// at 3.1:1 to 4:1 on their washes, so text takes the emphasis shades.
function darkUnsafeColours(sheets) {
  const failures = [];
  for (const [name, css] of Object.entries(sheets)) {
    const all = rules(css);
    const darkSelectors = new Set(
      all.flatMap(([selectors]) => selectors.split(/\s*,\s*/)).filter((s) => s.startsWith(DARK)),
    );
    for (const [selectors, body] of all) {
      for (const [, property, value] of body.matchAll(/(?:^|;)\s*([a-z-]+)\s*:\s*([^;]+)/g)) {
        if (/var\(--bs-(success|danger|warning|info)\)/.test(value) && property === 'color')
          failures.push(`${name} ${selectors} ${property} takes a raw status colour`);
        if (!['color', '--bs-table-color', 'outline', 'outline-color'].includes(property)) continue;
        if (!/var\(--(keen-accent-700|keen-accent|bs-primary)\)/.test(value)) continue;
        for (const selector of selectors.split(/\s*,\s*/)) {
          if (selector.startsWith(DARK) || darkSelectors.has(DARK + selector)) continue;
          failures.push(`${name} ${selector} ${property} has no dark-theme colour`);
        }
      }
    }
  }
  return failures;
}

test('accent and status colours stay legible on the dark canvases', async () => {
  const sheets = Object.fromEntries(
    await Promise.all(
      ['styles.css', 'planning.css', 'admin-workspace.css'].map(async (name) => [
        name,
        await readPublic(name),
      ]),
    ),
  );
  assert.deepEqual(darkUnsafeColours(sheets), []);
  // The rules this check was written for, as they were, all fail it.
  assert.deepEqual(
    darkUnsafeColours({
      'admin-workspace.css': '.ig-state.busy { color: var(--keen-accent-700); }',
      'styles.css':
        '.eff-metric-value-ok { color: var(--bs-success); }\n' +
        '.keen-home .home-task:hover,\n.keen-home .home-task:focus-visible { outline: 2px solid var(--bs-primary); }\n' +
        '.keen-home .home-source-list a:hover { color: var(--keen-accent-700); }\n' +
        ":root[data-bs-theme='dark'] .keen-home .home-source-list a:hover { color: var(--bs-link-color); }",
    }),
    [
      'admin-workspace.css .ig-state.busy color has no dark-theme colour',
      'styles.css .eff-metric-value-ok color takes a raw status colour',
      'styles.css .keen-home .home-task:hover outline has no dark-theme colour',
      'styles.css .keen-home .home-task:focus-visible outline has no dark-theme colour',
    ],
  );
});

test('text on the risk severity colours stays dark and readable in every theme', async () => {
  const [css, common] = await Promise.all([
    readPublic('styles.css'),
    readPublic('pages/risk-common.js'),
  ]);
  // The colours severityFor gives, and the text the risk-severity class sets
  // on badges, table cells and anything else.
  const colours = [...common.matchAll(/color: '(#[0-9a-f]{6})'/g)].map((m) => m[1]);
  assert.equal(colours.length, 5);
  const rule = css.match(/\n\.risk-severity \{([^}]*)\}/)[1];
  const ink = rule.match(/\n\s*color: (#[0-9a-f]{6});/)[1];
  assert.match(rule, new RegExp(`--bs-badge-color: ${ink};`));
  assert.match(rule, new RegExp(`--bs-table-color-state: ${ink};`));
  for (const colour of colours) assert.ok(contrast(ink, colour) >= 4.5, colour);
  // The design system turns .text-dark light in the dark themes, where it
  // would leave light text on these light tints.
  for (const name of (await readdir(new URL('pages/', publicRoot))).filter((n) =>
    n.endsWith('.js'),
  ))
    assert.doesNotMatch(await readPublic(`pages/${name}`), /\btext-dark\b/, name);
});

test('alert strips hidden until a status arrives carry a live role', async () => {
  const names = (await readdir(new URL('.', publicRoot)))
    .filter((name) => name.endsWith('.html'))
    .sort();
  const statusStripIds =
    /^(status|.*Status|selectedAssetSummary|suggestedControlsNote|quizNotice)$/;
  const staticNotices = new Set([
    // Rendered once with their own content, never populated with a status.
    'groupDetailEmpty',
    'myQuizzesUnlinked',
    'ec-draft-notice',
    'ec-source-scope-help',
  ]);
  const liveRole = /role="(status|alert)"|aria-live=/;
  let checked = 0;
  for (const name of names) {
    const html = await readFile(new URL(name, publicRoot), 'utf8');
    const divRe = /<div\b([^>]*)>/g;
    let attrs;
    while ((attrs = divRe.exec(html))) {
      if (!/class="[^"]*\balert\b[^"]*"/.test(attrs[1])) continue;
      const id = (attrs[1].match(/id="([^"]*)"/) || [])[1] || '';
      const isStatusStrip = statusStripIds.test(id) || /style="display:\s*none"/.test(attrs[1]);
      if (!isStatusStrip || staticNotices.has(id)) continue;
      checked++;
      assert.match(
        attrs[1],
        liveRole,
        `${name} #${id} is populated after page load and needs role="status"`,
      );
    }
  }
  assert.ok(checked >= 40, `expected the page-shell status strips, found ${checked}`);
});

test('the selection bars announce their updated count', async () => {
  for (const name of ['events.html', 'audit.html']) {
    const html = await readPublic(name);
    const bar = html.match(/<div\s+id="(selectionBar|evidenceSelectionBar)"[^>]*>/);
    assert.ok(bar, `${name} selection bar`);
    assert.match(bar[0], /aria-live="polite"/);
  }
});
