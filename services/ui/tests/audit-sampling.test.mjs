import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';
import { accountEntry, accountValue } from './support/account-storage.mjs';

// The shared "Sample into audit" dialog used by event, ISMS and risk pages.
const AUDITS = [
  {
    id: 'a1',
    title: 'Q1 review',
    status: 'open',
    start_date: '2026-01-01',
    end_date: '2026-03-31',
    created_by_user_id: 'u1',
  },
  { id: 'a2', title: 'Closed review', status: 'completed', created_by_user_id: 'u1' },
  { id: 'a3', title: 'Colleague review', status: 'in_progress', created_by_user_id: 'u2' },
  { id: 'a4', title: '', status: 'in_progress', created_by_user_id: 'u1' },
];
const AUDITOR = { can_manage_audits: true, can_view_events: true, user_id: 'u1' };

async function sampling(t, { audits = AUDITS, auditsError, post, url, globals } = {}) {
  const calls = [];
  const toasts = [];
  const modal = { shown: 0, hidden: 0 };
  const ui = await loadUi('app.js', {
    html: '<div id="pageStatus"></div>',
    url: url ?? 'https://keen.example/risk.html?id=r1&framework=A',
    globals,
    setup(window) {
      window.bootstrap = {
        Modal: {
          getOrCreateInstance: () => ({
            show: () => modal.shown++,
            hide: () => modal.hidden++,
          }),
        },
      };
    },
    vendor: {
      // The page's navigation names the signed-in account first, as on every page.
      initNavbar: async () => AUDITOR,
      initCollapsibleFilterSections: () => {},
      toast: (el, message, type) => toasts.push({ el: el?.id, message, type }),
      apiGet: async (path) => {
        calls.push({ method: 'GET', path });
        if (auditsError) throw new Error(auditsError);
        return { items: audits };
      },
      apiPost: async (path, body) => {
        calls.push({ method: 'POST', path, body: JSON.parse(JSON.stringify(body)) });
        return post ? post(path, body) : { ok: true };
      },
    },
  });
  t.after(ui.close);
  await ui.api.initNavbar();
  // Only the dialog's own requests are of interest.
  calls.length = 0;
  const el = (id) => ui.document.getElementById(id);
  const open = (options = {}) =>
    ui.api.openAuditSampleModal({
      me: AUDITOR,
      entityType: 'risk',
      entityId: 'r1',
      title: 'Deploy',
      framework: 'A',
      statusEl: el('pageStatus'),
      ...options,
    });
  const submit = async () => {
    el('entityAuditSampleSubmit').click();
    await new Promise((resolve) => setTimeout(resolve, 5));
  };
  return { ...ui, calls, toasts, modal, el, open, submit };
}

test('the dialog offers only active audits the user may add to', async (t) => {
  const ui = await sampling(t);

  await ui.open();

  assert.deepEqual(ui.calls, [{ method: 'GET', path: '/api/v1/audits?framework=A&limit=500' }]);
  assert.deepEqual(
    [...ui.el('entityAuditSampleSelect').options].map((o) => [o.value, o.textContent]),
    [
      ['a1', 'Q1 review · 2026-01-01 → 2026-03-31 · Open'],
      ['a4', 'Audit · In progress'],
    ],
  );
  assert.equal(ui.el('entityAuditSampleTitle').textContent, 'Sample “Deploy” into audit');
  assert.equal(
    ui.el('entityAuditSampleCreate').getAttribute('href'),
    '/audit-wizard.html?framework=A',
  );
  assert.equal(ui.el('entityAuditSampleSubmit').disabled, false);
  assert.equal(ui.el('entityAuditSampleUseCurrentUrl').checked, true);
  assert.equal(ui.modal.shown, 1);
});

test('sampling records the item, its notes and its page in the chosen audit', async (t) => {
  const sampled = [];
  const ui = await sampling(t);
  await ui.open({
    evidenceUrl: '/risks.html?risk=r1&framework=A',
    onSampled: (auditId) => sampled.push(auditId),
  });
  assert.equal(
    ui.el('entityAuditSampleUseCurrentUrlLabel').textContent,
    'Store the current page URL as the evidence reference',
  );
  ui.el('entityAuditSampleSelect').value = 'a4';
  ui.el('entityAuditSampleNotes').value = 'Approvals checked';

  await ui.submit();

  assert.deepEqual(ui.calls.at(-1), {
    method: 'POST',
    path: '/api/v1/audits/a4/evidence',
    body: {
      entity_type: 'risk',
      entity_id: 'r1',
      evidence_url: '/risks.html?risk=r1&framework=A',
      title: 'Deploy',
      notes: 'Approvals checked',
    },
  });
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'pageStatus',
    message: 'Item sampled into audit',
    type: 'success',
  });
  assert.equal(ui.modal.hidden, 1);
  assert.deepEqual(sampled, ['a4']);
  assert.equal(ui.el('entityAuditSampleSubmit').textContent, 'Sample into audit');
  assert.equal(ui.el('entityAuditSampleSubmit').disabled, false);
});

test('the page reference is the current page unless the auditor leaves it out', async (t) => {
  const ui = await sampling(t, { url: 'https://keen.example/risk.html?id=r1&framework=A#detail' });
  await ui.open({ entityType: 'risk', entityId: 'r1', title: '' });
  assert.equal(ui.el('entityAuditSampleTitle').textContent, 'Sample item into audit');
  await ui.submit();
  assert.equal(ui.calls.at(-1).body.evidence_url, '/risk.html?id=r1&framework=A');
  assert.equal(ui.calls.at(-1).body.title, 'Keen item');

  await ui.open({ entityType: 'risk', entityId: 'r1' });
  ui.el('entityAuditSampleUseCurrentUrl').checked = false;
  await ui.submit();
  assert.equal(ui.calls.at(-1).body.evidence_url, null);
  // Reopening the dialog leaves one submit action, so each click samples once.
  assert.equal(ui.calls.filter((c) => c.method === 'POST').length, 2);
});

test('without an active audit the dialog explains how to start one', async (t) => {
  const ui = await sampling(t, { audits: [AUDITS[1], AUDITS[2]] });
  await ui.open();
  assert.deepEqual(
    [...ui.el('entityAuditSampleSelect').options].map((o) => o.textContent),
    ['No open or in-progress audits - start one first'],
  );
  for (const id of [
    'entityAuditSampleSubmit',
    'entityAuditSampleNotes',
    'entityAuditSampleUseCurrentUrl',
  ])
    assert.equal(ui.el(id).disabled, true, id);
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'entityAuditSampleStatus',
    message:
      'No open or in-progress audits are available. Start an Audit first, then sample this item into it.',
    type: 'warning',
  });
});

test('audits that cannot be listed are reported in the dialog', async (t) => {
  const ui = await sampling(t, { auditsError: 'Service unavailable' });
  await ui.open();
  assert.deepEqual(
    [...ui.el('entityAuditSampleSelect').options].map((o) => o.textContent),
    ['Failed to load audits'],
  );
  assert.equal(ui.el('entityAuditSampleSubmit').disabled, true);
  assert.equal(ui.el('entityAuditSampleNotes').disabled, true);
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'entityAuditSampleStatus',
    message: 'Failed to load audits: Service unavailable',
    type: 'danger',
  });
});

test('a refused sample is reported and the dialog stays open', async (t) => {
  const ui = await sampling(t, {
    post: async () => {
      throw new Error('Audit is locked');
    },
  });
  await ui.open();

  await ui.submit();

  assert.deepEqual(ui.toasts.at(-1), {
    el: 'entityAuditSampleStatus',
    message: 'Failed: Audit is locked',
    type: 'danger',
  });
  assert.equal(ui.modal.hidden, 0);
  assert.equal(ui.el('entityAuditSampleSubmit').disabled, false);
  assert.equal(ui.el('entityAuditSampleSubmit').textContent, 'Sample into audit');
});

test('sampling needs a chosen audit', async (t) => {
  const ui = await sampling(t);
  await ui.open();
  ui.el('entityAuditSampleSelect').add(new ui.window.Option('Choose', ''));
  ui.el('entityAuditSampleSelect').value = '';
  await ui.submit();
  assert.equal(ui.calls.filter((c) => c.method === 'POST').length, 0);
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'entityAuditSampleStatus',
    message: 'Start an Audit first, then sample this item into it.',
    type: 'warning',
  });
});

test('the dialog opens only for saved items and users who may sample them', async (t) => {
  const ui = await sampling(t);
  await ui.open({ me: { can_view_events: true } });
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'pageStatus',
    message: 'audits.manage permission required.',
    type: 'danger',
  });
  await ui.open({ entityId: '  ' });
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'pageStatus',
    message: 'Save this item before sampling it into an audit.',
    type: 'warning',
  });
  assert.deepEqual(ui.calls, []);
  assert.equal(ui.modal.shown, 0);
});

test('the dialog starts with the audit being worked on and remembers the last one used', async (t) => {
  const stored = accountEntry('samplingAudit', 'a4', AUDITOR.user_id);
  const sessionStorage = {
    getItem: (key) => stored[key] ?? null,
    setItem: (key, value) => {
      stored[key] = value;
    },
  };
  const ui = await sampling(t, { globals: { sessionStorage } });
  await ui.open();
  assert.equal(ui.el('entityAuditSampleSelect').value, 'a4');
  ui.el('entityAuditSampleSelect').value = 'a1';
  await ui.submit();
  assert.equal(accountValue(stored, 'samplingAudit'), 'a1');

  // An audit that is no longer offered is ignored.
  Object.assign(stored, accountEntry('samplingAudit', 'a2', AUDITOR.user_id));
  await ui.open();
  assert.equal(ui.el('entityAuditSampleSelect').value, 'a1');

  // Without storage the dialog works as before.
  const broken = {
    getItem: () => {
      throw new Error('blocked');
    },
    setItem: () => {
      throw new Error('blocked');
    },
  };
  const plain = await sampling(t, { globals: { sessionStorage: broken } });
  await plain.open();
  assert.equal(plain.el('entityAuditSampleSelect').value, 'a1');
  await plain.submit();
  assert.ok(plain.calls.some((c) => c.method === 'POST'));
  plain.api.rememberSamplingAudit('a4');
});

// An audit keeps a sampled event by the event's id, apart from other records.
test('an event is sampled by its id, with wording for an event', async (t) => {
  const ui = await sampling(t, { url: 'https://keen.example/events.html?framework=A' });
  const summary = 'Deploy '.repeat(40).trim();
  await ui.open({
    entityType: 'event',
    entityId: 'e1',
    title: summary,
    evidenceUrl: '/event.html?id=e1&framework=A',
  });
  // A long summary is shortened in the heading and sent whole.
  const heading = ui.el('entityAuditSampleTitle').textContent;
  assert.match(heading, /^Sample “Deploy Deploy .*…” into audit$/);
  assert.ok(heading.length < summary.length);
  assert.equal(
    ui.el('entityAuditSampleUseCurrentUrlLabel').textContent,
    'Store the event URL as the evidence reference',
  );
  assert.equal(
    ui.el('entityAuditSampleNotes').placeholder,
    'Why this event was sampled, what was verified, screenshots taken, etc.',
  );
  ui.el('entityAuditSampleNotes').value = 'Approvals checked';
  await ui.submit();
  assert.deepEqual(ui.calls.at(-1), {
    method: 'POST',
    path: '/api/v1/audits/a1/evidence',
    body: {
      event_id: 'e1',
      evidence_url: '/event.html?id=e1&framework=A',
      title: summary,
      notes: 'Approvals checked',
    },
  });
  assert.deepEqual(ui.toasts.at(-1), {
    el: 'pageStatus',
    message: 'Evidence sampled into audit',
    type: 'success',
  });

  // An event without a summary is titled generically.
  await ui.open({ entityType: 'event', entityId: 'e1', title: '' });
  assert.equal(ui.el('entityAuditSampleTitle').textContent, 'Sample event into audit');
  await ui.submit();
  assert.equal(ui.calls.at(-1).body.title, 'Keen event evidence');
  ui.el('entityAuditSampleSelect').add(new ui.window.Option('Choose', ''));
  ui.el('entityAuditSampleSelect').value = '';
  await ui.submit();
  assert.equal(ui.toasts.at(-1).message, 'Start an Audit first, then sample this event into it.');

  const none = await sampling(t, { audits: [] });
  await none.open({ entityType: 'event', entityId: 'e1' });
  assert.equal(
    none.toasts.at(-1).message,
    'No open or in-progress audits are available. Start an Audit first, then sample this event into it.',
  );
});
