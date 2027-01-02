// Every paged list pages through the design system's pager, which puts First,
// Previous, Next and Last above the list and below it. A list paged by
// buttons of its own would have them at one end only, so first-party pages
// may name Previous or Next only on the step controls listed here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const publicRoot = new URL('../public/', import.meta.url);
const publicDir = fileURLToPath(publicRoot);

async function sources() {
  const files = [];
  for (const entry of await readdir(publicDir, { recursive: true, withFileTypes: true })) {
    const path = relative(publicDir, join(entry.parentPath ?? entry.path, entry.name));
    // The help site's chapter links and the vendored libraries are not pages.
    if (!entry.isFile() || /^(help|vendor)\//.test(path)) continue;
    if (!/\.(html|js)$/.test(entry.name)) continue;
    files.push([path, await readFile(new URL(path, publicRoot), 'utf8')]);
  }
  return files;
}

// Controls that step through something other than a list's pages.
const STEPS = new Set([
  // Wizards and the editors laid out as steps.
  'admin.html#ig-prev',
  'admin.html#ec-next-step',
  'asset-wizard.html#nextStep',
  'audit-wizard.html#nextStep',
  'risk-wizard.html#nextStep',
  'pages/asset-wizard.js',
  // The framework editor's neighbouring nodes in its tree.
  'admin.html#fe-prev-node',
  'admin.html#fe-next-node',
  // The quiz calendar's months.
  'quizzes.html#prevMonth',
  'quizzes.html#nextMonth',
]);

// Previous or Next, alone or naming what they step through ("Next page"),
// whatever arrows stand beside them.
const PAGE_WORDS = /^(?:prev|previous|next|older|newer)(?:\s+(?:page|month|\w+s))?$/i;
const words = (text) => text.replace(/^[^\p{L}]+|[^\p{L}]+$/gu, '');

// The buttons and links of a file that read as Previous or Next, by their
// text or their accessible name, as `file#id` (or the file alone).
function stepControls(path, source) {
  const found = [];
  for (const [, attrs, body] of source.matchAll(
    /<(?:button|a)\b([^>]*)>([\s\S]*?)<\/(?:button|a)>/g,
  )) {
    // The text between tags and entities, to compare with PAGE_WORDS only.
    const text = body
      .split(/<[^>]*>|&[a-z]+;/)
      .join('')
      .trim();
    const label = (attrs.match(/aria-label="([^"]*)"/) || [])[1] || '';
    if (!PAGE_WORDS.test(words(text)) && !PAGE_WORDS.test(words(label))) continue;
    const id = (attrs.match(/\bid="([^"]*)"/) || [])[1];
    found.push(id ? `${path}#${id}` : path);
  }
  // Labels a script gives to buttons it builds.
  if (path.endsWith('.js'))
    for (const [, word] of source.matchAll(/(?:textContent\s*=\s*|\[\s*)['"`]([^'"`]+)['"`]/g))
      if (PAGE_WORDS.test(words(word))) found.push(path);
  return found;
}

test('only step controls are labelled Previous or Next; lists use the shared pager', async () => {
  const unexpected = [];
  const seen = new Set();
  for (const [path, source] of await sources())
    for (const control of stepControls(path, source)) {
      seen.add(control);
      if (!STEPS.has(control)) unexpected.push(control);
    }
  assert.deepEqual(unexpected, []);
  // Each step control listed is still found, so the list stays current.
  assert.deepEqual(
    [...STEPS].filter((control) => !seen.has(control)),
    [],
  );
});

test('the check finds a list paged by buttons of its own', () => {
  assert.deepEqual(
    stepControls(
      'stories.html',
      '<button id="prev" class="btn">Prev</button><button id="next">Next</button>' +
        '<a href="?offset=50" aria-label="Next page"><i class="bi bi-arrow-right"></i></a>' +
        '<button id="older">&laquo; Older</button><button id="save">Save</button>',
    ),
    ['stories.html#prev', 'stories.html#next', 'stories.html', 'stories.html#older'],
  );
  assert.deepEqual(
    stepControls(
      'pages/devices.js',
      "button.textContent = 'More devices';\nfor (const [label] of [['Previous', 0], ['Next', 1]]) {}",
    ),
    ['pages/devices.js', 'pages/devices.js'],
  );
});

test('every pager host above a list has its partner below it', async () => {
  const unpaired = [];
  for (const [path, source] of await sources()) {
    if (!path.endsWith('.html')) continue;
    const ids = new Set([...source.matchAll(/\bid="([^"]*pager[^"]*)"/gi)].map((m) => m[1]));
    for (const id of ids) {
      const partner = id.replace(/Top$/, 'Bottom').replace(/-top$/, '-bottom');
      const reverse = id.replace(/Bottom$/, 'Top').replace(/-bottom$/, '-top');
      if (!ids.has(partner) || !ids.has(reverse)) unpaired.push(`${path}#${id}`);
    }
  }
  assert.deepEqual(unpaired, []);
});
