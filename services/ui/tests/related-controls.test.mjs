import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { loadUi } from './support/load-ui.mjs';

async function fixture(t, canRemove = false, { page = 'control', prefix } = {}) {
  const html = await readFile(new URL(`../public/${page}.html`, import.meta.url), 'utf8');
  const ui = await loadUi('pages/related-controls.js', {
    html,
    vendor: {
      withFramework: (path, framework) => `${path}&framework=${encodeURIComponent(framework)}`,
    },
  });
  t.after(ui.close);
  return {
    ...ui,
    browser: ui.api.createRelatedControlsBrowser(ui.document, { canRemove, prefix }),
    el: (id) => ui.document.getElementById(id),
    button: (host, name) =>
      ui.document.getElementById(host).querySelector(`[data-pager="${name}"]`),
    choose(value) {
      const select = ui.document.getElementById('crossFrameworkView');
      select.value = value;
      select.dispatchEvent(new ui.window.Event('change'));
    },
  };
}
const NAMES = { A: 'Alpha', B: 'Beta' };
const link = (i, framework = 'A', derived = false) => ({
  id: `link-${i}`,
  source_control_id: `control-${i}`,
  source_framework: framework,
  source_framework_name: NAMES[framework] || framework,
  source_ref: `${framework}${i}`,
  source_title: `Control ${i}`,
  rationale: 'Evidence overlap',
  derived,
});

test('initial view stays compact and selects only frameworks with links', async (t) => {
  const ui = await fixture(t);
  ui.browser.update([link(1), link(2), link(3, 'B')]);
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 0);
  assert.deepEqual(
    [...ui.el('crossFrameworkView').options].map((o) => o.textContent),
    ['Choose framework', 'Alpha (2)', 'Beta (1)'],
  );
  ui.choose('B');
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 1);
  assert.match(ui.el('crossFrameworkLinks').textContent, /B3/);
  assert.equal(ui.el('crossFrameworkLinks').querySelector('details').open, false);
  assert.equal(ui.el('crossFrameworkLinks').querySelector('button'), null);
});

test('large frameworks paginate and preserve selection after refresh/removal', async (t) => {
  const ui = await fixture(t, true);
  const links = Array.from({ length: 12 }, (_, i) => link(i));
  ui.browser.update(links);
  ui.choose('A');
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 10);
  ui.button('crossFrameworkPagerTop', 'last').click();
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 2);
  assert.equal(ui.button('crossFrameworkPagerBottom', 'next').disabled, true);
  ui.browser.update(links.slice(0, 10));
  assert.equal(ui.el('crossFrameworkView').value, 'A');
  assert.equal(ui.el('crossFrameworkPagerTop').hidden, true);
  assert.equal(ui.el('crossFrameworkPagerBottom').hidden, true);
  assert.match(ui.el('crossFrameworkSummary').textContent, /1-10 of 10/);
  ui.browser.update([link(1, 'B')]);
  assert.equal(ui.el('crossFrameworkView').value, '');
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 0);
});

test('only direct links can be removed, when allowed, and untrusted text is escaped', async (t) => {
  const ui = await fixture(t, true);
  ui.browser.update([
    {
      ...link(1),
      source_title: '<img src=x onerror=alert(1)>',
      rationale: '<script>bad()</script>',
    },
    link(2, 'A', true),
  ]);
  ui.choose('A');
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('[data-remove-cross-link]').length, 1);
  assert.equal(ui.el('crossFrameworkLinks').querySelector('img,script'), null);
  assert.match(ui.el('crossFrameworkLinks').textContent, /<script>/);
  ui.browser.showError('Unavailable');
  assert.equal(ui.el('crossFrameworkBrowser').hidden, true);
  assert.equal(ui.el('crossFrameworkLinks').textContent, 'Unavailable');
  ui.browser.update([]);
  assert.match(ui.el('crossFrameworkLinks').textContent, /No related controls/);
});

test('frameworks are listed by the name each link gives, ordered by name, with the slug as a hint', async (t) => {
  const ui = await fixture(t);
  ui.browser.update([
    { ...link(1, 'iso_27001_2022'), source_framework_name: 'ISO 27001:2022' },
    { ...link(2, 'cis_v8'), source_framework_name: 'CIS Controls v8' },
    { ...link(3, 'iso_27001_2022'), source_framework_name: 'ISO 27001:2022' },
    { ...link(4, 'x'), source_framework_name: '<img src=x onerror=alert(1)>' },
  ]);
  assert.deepEqual(
    [...ui.el('crossFrameworkView').options].map((o) => [o.value, o.textContent, o.title]),
    [
      ['', 'Choose framework', ''],
      ['x', '<img src=x onerror=alert(1)> (1)', '<img src=x onerror=alert(1)> (x)'],
      ['cis_v8', 'CIS Controls v8 (1)', 'CIS Controls v8 (cis_v8)'],
      ['iso_27001_2022', 'ISO 27001:2022 (2)', 'ISO 27001:2022 (iso_27001_2022)'],
    ],
  );
  assert.equal(ui.el('crossFrameworkView').querySelector('img'), null);
  ui.choose('iso_27001_2022');
  assert.match(ui.el('crossFrameworkSummary').textContent, /1-2 of 2/);
});

test('Previous returns to the earlier page of related controls', async (t) => {
  const ui = await fixture(t);
  ui.browser.update(Array.from({ length: 12 }, (_, i) => link(i)));
  ui.choose('A');
  const note = () => ui.el('crossFrameworkPagerBottom').querySelector('.mosp-pager-page');
  ui.button('crossFrameworkPagerBottom', 'next').click();
  assert.equal(ui.button('crossFrameworkPagerBottom', 'prev').disabled, false);
  assert.equal(note().textContent, 'Page 2 of 2');
  ui.button('crossFrameworkPagerBottom', 'prev').click();
  assert.equal(ui.el('crossFrameworkLinks').querySelectorAll('a').length, 10);
  assert.equal(note().textContent, 'Page 1 of 2');
  assert.equal(ui.button('crossFrameworkPagerTop', 'prev').disabled, true);
  assert.match(ui.el('crossFrameworkSummary').textContent, /1-10 of 12/);
});

test("the framework editor's copy finds its own elements by their prefix", async (t) => {
  const ui = await fixture(t, true, { page: 'admin', prefix: 'feCrossFramework' });
  ui.browser.update([link(1), link(2, 'B', true)]);
  assert.equal(ui.el('feCrossFrameworkBrowser').hidden, false);
  const select = ui.el('feCrossFrameworkView');
  select.value = 'A';
  select.dispatchEvent(new ui.window.Event('change'));
  assert.equal(
    ui.el('feCrossFrameworkLinks').querySelectorAll('[data-remove-cross-link]').length,
    1,
  );
  // The control page's browser elements are not on the admin page at all.
  assert.equal(ui.el('crossFrameworkBrowser'), null);
});
