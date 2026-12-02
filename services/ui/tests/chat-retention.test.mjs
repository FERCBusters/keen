import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { loadUi } from './support/load-ui.mjs';
import { settle } from './support/page-fixture.mjs';

const html = await readFile(new URL('../public/admin.html', import.meta.url), 'utf8');

async function fixture(t, { admin = true, policy = { retention_days: 30 }, fail = {} } = {}) {
  const puts = [];
  const ui = await loadUi('pages/chat-retention.js', {
    html,
    url: 'https://keen.example/admin.html#retention',
    vendor: {
      apiGet: async (path) => {
        assert.equal(path, '/api/v1/admin/chat-retention');
        if (fail.get) throw new Error(fail.get);
        return policy;
      },
      apiPut: async (path, body) => {
        assert.equal(path, '/api/v1/admin/chat-retention');
        puts.push(JSON.parse(JSON.stringify(body)));
        if (fail.put) throw new Error(fail.put);
        return body;
      },
    },
  });
  t.after(() => ui.close());
  ui.api.initChatRetention(admin);
  const el = (suffix) => ui.document.getElementById(`chat-retention-${suffix}`);
  const shown = () =>
    ui.document
      .getElementById('tab-retention')
      .dispatchEvent(new ui.window.Event('shown.bs.tab', { bubbles: true }));
  const submit = () =>
    el('form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  return { ui, el, shown, submit, puts };
}

test('chat retention loads when its tab opens, and saves days or keeping', async (t) => {
  const { el, shown, submit, puts, ui } = await fixture(t);
  assert.equal(el('save').disabled, true);
  shown();
  await settle(() => !el('save').disabled);
  assert.equal(el('mode').value, 'days');
  assert.equal(el('days').value, '30');
  assert.equal(el('days-wrap').hidden, false);
  assert.equal(el('days').required, true);

  el('days').value = '7';
  submit();
  await settle(() => el('status').textContent.startsWith('Conversations are deleted'));
  assert.equal(
    el('status').textContent,
    'Conversations are deleted 7 days after their last message.',
  );

  el('mode').value = 'keep';
  el('mode').dispatchEvent(new ui.window.Event('change'));
  assert.equal(el('days-wrap').hidden, true);
  assert.equal(el('days').required, false);
  submit();
  await settle(() => el('status').textContent.startsWith('Conversations are kept'));
  assert.deepEqual(puts, [{ retention_days: 7 }, { retention_days: null }]);
  assert.equal(el('mode').value, 'keep');
  assert.equal(el('days').value, '');

  el('mode').value = 'days';
  for (const bad of ['0', '3651', '1.5', '']) {
    el('days').value = bad;
    submit();
    assert.equal(el('status').textContent, 'Enter a whole number of days from 1 to 3650.');
  }
  assert.equal(puts.length, 2);
});

test('chat retention reports what could not be loaded or saved', async (t) => {
  const failing = await fixture(t, { fail: { get: 'Admin role required' } });
  failing.shown();
  await settle(() => failing.el('status').textContent);
  assert.equal(
    failing.el('status').textContent,
    'Chat retention could not be loaded: Admin role required',
  );

  const refused = await fixture(t, { policy: { retention_days: null }, fail: { put: 'Invalid' } });
  refused.shown();
  await settle(() => !refused.el('save').disabled);
  assert.equal(refused.el('mode').value, 'keep');
  refused.submit();
  await settle(() => refused.el('status').textContent);
  assert.equal(refused.el('status').textContent, 'Chat retention was not saved: Invalid');
  assert.equal(refused.el('save').disabled, false);
});

test('chat retention is left alone for people who are not administrators', async (t) => {
  const { el, shown } = await fixture(t, { admin: false });
  shown();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(el('save').disabled, true);
});
