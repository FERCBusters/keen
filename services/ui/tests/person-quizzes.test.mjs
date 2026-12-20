import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';
import { settle } from './support/page-fixture.mjs';

test('person quiz history escapes content, paginates both lists, and retries failed reads', async (t) => {
  const calls = [];
  let fail = false;
  const ui = await loadUi('pages/person-quizzes.js', {
    html: '<section id="host"></section>',
    vendor: {
      isoDateToDisplay: (iso) => iso.split('-').reverse().join('/'),
      withFramework: (url) => url,
      apiGet: async (url) => {
        calls.push(url);
        if (fail) throw new Error('Offline');
        const later = url.includes('offset=50');
        return {
          eligible: false,
          assignments: [{ id: 'q1', title: '<img src=x>' }],
          assignments_total: 51,
          assignments_next_offset: later ? null : 50,
          items: [
            {
              quiz_id: 'q1',
              title: '<b>Quiz</b>',
              opens_on: '2026-01-01',
              due_on: '2026-02-01',
              status: 'complete',
              round_status: 'closed',
              completed_at: '2026-01-02',
              score: 85,
              passed: null,
            },
          ],
          total: 51,
          next_offset: later ? null : 50,
        };
      },
    },
  });
  t.after(() => ui.close());
  const host = ui.document.getElementById('host');
  const controller = ui.api.personQuizzes(host, 'person-1');
  await controller.load();
  assert.equal(host.querySelector('img,b'), null);
  assert.match(host.textContent, /01\/01\/2026 \/ 01\/02\/2026/);
  assert.match(host.textContent, /85% · No pass mark/);
  const button = (where, name) => host.querySelector(`[data-${where}] [data-pager="${name}"]`);
  // Each list has its pager above and below it.
  assert.equal(host.querySelectorAll('[data-pager="last"]').length, 4);
  assert.equal(button('assignment-pages-top', 'prev').disabled, true);
  button('assignment-pages-bottom', 'last').click();
  await settle(() => calls.length === 2 && host.querySelector('[data-result-pages-top]'));
  assert.match(calls[1], /assignments_offset=50/);
  // The redrawn pager keeps the press in place: Last is off, so Previous.
  assert.equal(ui.document.activeElement, button('assignment-pages-bottom', 'prev'));
  button('assignment-pages-top', 'first').click();
  await settle(() => calls.length === 3 && host.querySelector('[data-result-pages-top]'));
  assert.match(calls[2], /assignments_offset=0/);
  assert.equal(ui.document.activeElement, button('assignment-pages-top', 'next'));
  button('result-pages-top', 'next').click();
  await settle(() => calls.length === 4 && host.querySelector('[data-result-pages-top]'));
  assert.match(calls[3], /\?offset=50/);
  assert.equal(ui.document.activeElement, button('result-pages-top', 'prev'));
  fail = true;
  await controller.load();
  assert.match(host.textContent, /could not be loaded/);
  fail = false;
  host.querySelector('button').click();
  await settle(() => host.querySelector('table'));
});
