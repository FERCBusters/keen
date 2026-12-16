// A meeting's Revisions tab: every version of its agenda, minutes and notes,
// for ISMS readers, who read its change history; managers restore an earlier
// one as a new revision. Attendees without ISMS access read the minutes alone.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (v) => JSON.parse(JSON.stringify(v));
const base = '/api/v1/isms/meetings/m1';

const MEETING = {
  id: 'm1',
  title: 'Management review',
  date: '2026-12-01',
  attendees: [],
  apologies: [],
  links: [],
  controls: [],
  clauses: [],
  agenda_minutes_notes: '<p>Minutes</p>',
  minutes_version: 2,
};

async function meetingPage(t, { me = { is_admin: true }, query = '', tabs = null } = {}) {
  const state = {
    calls: { revisions: 0, changelog: 0 },
    restored: [],
    revisions: [
      { version: 2, created_at: '2026-12-02T00:00:00' },
      { version: 1, created_at: '2026-12-01T00:00:00' },
    ],
    current: structuredClone(MEETING),
  };
  const ui = await page(t, 'isms-meeting', {
    me,
    query: '&id=m1' + query,
    setup(window) {
      if (tabs)
        window.bootstrap = {
          Tab: { getOrCreateInstance: (el) => ({ show: () => tabs.push(el.id) }) },
        };
    },
    get: async (u) => {
      const p = u.pathname;
      if (p === base) return structuredClone(state.current);
      if (p === `${base}/revisions`) {
        state.calls.revisions += 1;
        return structuredClone(state.revisions);
      }
      if (p.startsWith(`${base}/revisions/`)) {
        const version = Number(p.split('/').pop());
        return {
          version,
          sha256: `sha-${version}`,
          content_html: `<p>Minutes ${version}</p>`,
          created_at: '2026-12-01T00:00:00',
        };
      }
      if (p === '/api/v1/isms/meeting/m1/changelog') {
        state.calls.changelog += 1;
        return { items: [] };
      }
      if (p.startsWith('/api/v1/isms/swot') || p.startsWith('/api/v1/stories'))
        return { items: [], total: 0 };
      if (p.startsWith('/api/v1/incidents') || p === '/api/v1/isms/legal-register')
        return { items: [], total: 0 };
      throw new Error('Unexpected GET ' + u);
    },
    post: async (u, body) => {
      if (u.pathname.endsWith('/restore')) {
        state.restored.push({ path: u.pathname + u.search, body: plain(body) });
        const from = Number(u.pathname.split('/').at(-2));
        const next = body.expected_content_version + 1;
        state.revisions = [
          { version: next, created_at: '2026-12-03T00:00:00', restored_from_version: from },
          ...state.revisions,
        ];
        state.current = {
          ...state.current,
          agenda_minutes_notes: `<p>Minutes ${from}</p>`,
          minutes_version: next,
        };
        return structuredClone(state.current);
      }
      // Opening the minutes marks their notifications read.
      return { marked: 0 };
    },
  });
  await settle(() => ui.el('meetingTitle').textContent === 'Management review');
  await settle(() => ui.idle());
  return { ui, state };
}

test('ISMS readers read and compare the minutes’ revisions, and restore none', async (t) => {
  const { ui, state } = await meetingPage(t, { me: { can_view_isms: true } });
  await settle(() => ui.el('revisionList').querySelector('[data-revision]'));
  assert.equal(state.calls.revisions, 1);
  assert.equal(ui.el('meetingRevisionsItem').hidden, false);
  assert.match(
    ui.el('meetingRevisions').textContent,
    /Each save that changes the agenda, minutes and notes/,
  );
  assert.deepEqual(
    [...ui.el('revisionList').querySelectorAll('[data-revision]')].map((b) => b.textContent),
    ['Version 2 · 2026-12-02T00:00:00 · current', 'Version 1 · 2026-12-01T00:00:00'],
  );
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-compare-with-current]'));
  assert.equal(ui.el('revisionPreview').querySelector('[data-restore-revision]'), null);
  ui.el('revisionPreview').querySelector('[data-compare-with-current]').click();
  await settle(() => ui.window.mospTextDiffs.length === 1);
  assert.deepEqual(
    [ui.window.mospTextDiffs[0].before, ui.window.mospTextDiffs[0].after],
    ['Minutes 1', 'Minutes 2'],
  );
});

test('a manager restores earlier minutes as a new revision, after asking', async (t) => {
  const { ui, state } = await meetingPage(t);
  await settle(() => ui.el('revisionList').querySelector('[data-revision="1"]'));
  assert.equal(state.calls.changelog, 1);
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => ui.el('status').textContent === 'Version 1 restored as version 3.');
  assert.deepEqual(plain(ui.confirmations), [
    {
      title: 'Restore version 1?',
      message:
        'Version 1’s text becomes the meeting’s agenda, minutes and notes again, saved as version 3. The text it replaces stays in the history as version 2.',
      confirmLabel: 'Restore version 1',
    },
  ]);
  assert.deepEqual(state.restored, [
    {
      path: '/api/v1/isms/meetings/m1/revisions/1/restore?framework=A',
      body: { expected_content_version: 2 },
    },
  ]);
  assert.equal(ui.el('meetingNotes').textContent, 'Minutes 1');
  await settle(() => ui.el('revisionList').querySelector('[data-revision="3"]'));
  assert.equal(
    ui.el('revisionList').querySelector('[data-revision="3"]').textContent,
    'Version 3 · 2026-12-03T00:00:00 · restored from version 1 · current',
  );
  // The change history shows the restore too.
  assert.equal(state.calls.changelog, 2);
});

test('the tab parameter opens the Revisions tab for ISMS readers', async (t) => {
  const tabs = [];
  await meetingPage(t, { me: { can_view_isms: true }, query: '&tab=revisions', tabs });
  await settle(() => tabs.length === 1);
  assert.deepEqual(tabs, ['meetingRevisionsTab']);
});

test('an attendee without ISMS access reads the minutes without their revisions', async (t) => {
  const tabs = [];
  const { ui, state } = await meetingPage(t, { me: {}, query: '&tab=revisions', tabs });
  assert.equal(ui.el('meetingNotes').textContent, 'Minutes');
  assert.equal(ui.el('meetingRevisionsItem').hidden, true);
  assert.equal(state.calls.revisions, 0);
  assert.equal(ui.el('meetingRevisions').textContent, '');
  assert.deepEqual(tabs, []);
});
