// A document's Revisions and Comments tabs: saved versions of the text written
// in Keen, previewed through the shared sanitiser, and the comment threads of
// the shared panel, which load when their tab opens.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (v) => JSON.parse(JSON.stringify(v));
const hostile = '<img src=x onerror=alert(1)>';
const base = '/api/v1/isms/documents/d1';

const documentRow = {
  id: 'd1',
  title: 'Access policy',
  document_type: 'policy',
  description: '',
  tags: [],
  content_html: '<p>Current</p>',
  controls: [],
  clauses: [],
  updated_at: '2026-02-01T00:00:00',
};

async function documentPage(
  t,
  {
    me = { is_admin: true },
    query = '',
    row = {},
    revisions = [],
    texts = {},
    threads = [],
    fail = {},
    tabs = null,
    confirm = true,
  } = {},
) {
  const state = { posted: [], marked: [], restored: [], revisionReads: [], revisions };
  const ui = await page(t, 'isms-document', {
    me,
    confirm,
    query: '&id=d1' + query,
    setup(window) {
      // Bootstrap's tab component, recording which tab was shown.
      if (tabs)
        window.bootstrap = {
          Tab: { getOrCreateInstance: (el) => ({ show: () => tabs.push(el.id) }) },
        };
    },
    get: async (u) => {
      const p = u.pathname;
      if (p === base) return structuredClone({ ...documentRow, ...row });
      if (p === `${base}/revisions`) {
        if (fail.revisions) throw new Error(fail.revisions);
        return structuredClone(state.revisions);
      }
      if (p.startsWith(`${base}/revisions/`)) {
        if (fail.revision) throw new Error(fail.revision);
        const version = Number(decodeURIComponent(p.split('/').pop()));
        state.revisionReads.push(version);
        return {
          version,
          sha256: `sha-${version}${hostile}`,
          content_html: texts[version] ?? `<p>Version ${version} text</p><script>alert(1)</script>`,
          created_at: '2026-01-01T00:00:00',
        };
      }
      if (p === '/api/v1/comments/entities/isms_document/d1') {
        if (fail.comments) throw new Error(fail.comments);
        return { can_comment: !!me.is_admin, threads: structuredClone(threads) };
      }
      if (p === '/api/v1/isms/document/d1/changelog') return { items: [] };
      if (p === '/api/v1/isms/swot') return { items: [], total: 0 };
      if (p === '/api/v1/stories') return { items: [], total: 0 };
      throw new Error('Unexpected GET ' + u);
    },
    post: async (u, body) => {
      if (u.pathname === '/api/v1/me/inbox/records/document/d1/read') {
        state.marked.push(u.pathname);
        return { marked: 1 };
      }
      if (u.pathname.endsWith('/restore')) {
        state.restored.push({ path: u.pathname, body: plain(body) });
        if (fail.restore) throw new Error(fail.restore);
        const version = Number(u.pathname.split('/').at(-2));
        const next = body.expected_content_version + 1;
        state.revisions = [
          {
            version: next,
            sha256: 'n',
            created_at: '2026-03-01T00:00:00',
            restored_from_version: version,
          },
          ...state.revisions,
        ];
        return {
          ...documentRow,
          ...row,
          content_html: `<p>Restored text of ${version}</p>`,
          content_version: next,
        };
      }
      state.posted.push({ path: u.pathname, body: plain(body) });
      if (fail.post) throw new Error(fail.post);
      return { thread_id: 't9' };
    },
  });
  await settle(() => !/^Loading/.test(ui.el('revisionList').textContent));
  return { ui, state };
}

const openComments = async (ui) => {
  ui.el('documentCommentsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(
    () =>
      ui.el('documentComments').querySelector('[data-comment-list]').textContent !==
      'Loading comments',
  );
};

const submitComment = (ui) =>
  ui
    .el('documentComments')
    .querySelector('[data-comment-start]')
    .dispatchEvent(new ui.window.Event('submit', { cancelable: true }));

test('revisions are listed newest first and a chosen version is previewed safely', async (t) => {
  const { ui } = await documentPage(t, {
    revisions: [
      { version: 2, sha256: 'b', created_at: '2026-01-02T03:04:05' },
      { version: 1, sha256: 'a', created_at: '2026-01-01T00:00:00' },
    ],
  });
  const buttons = [...ui.el('revisionList').querySelectorAll('[data-revision]')];
  assert.deepEqual(
    buttons.map((button) => [button.textContent, button.getAttribute('aria-pressed')]),
    [
      ['Version 2 · 2026-01-02T03:04:05', 'false'],
      ['Version 1 · 2026-01-01T00:00:00', 'false'],
    ],
  );
  // A click beside the buttons opens nothing.
  ui.el('revisionList').click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(ui.el('revisionPreview').textContent, '');

  buttons[1].click();
  await settle(() => ui.el('revisionPreview').textContent.includes('Version 1 text'));
  const preview = ui.el('revisionPreview');
  assert.equal(preview.querySelector('.fw-semibold').textContent, 'Version 1');
  // The checksum is text, and stored revision HTML passes through the sanitiser.
  assert.equal(preview.querySelector('code').textContent, `sha-1${hostile}`);
  assert.equal(preview.querySelector('img'), null);
  assert.equal(preview.querySelector('script'), null);
  assert.deepEqual(
    buttons.map((button) => button.getAttribute('aria-pressed')),
    ['false', 'true'],
  );
  // The current document is left as it is.
  assert.equal(ui.el('documentContent').textContent, 'Current');
});

test('a document without revisions or comments says so', async (t) => {
  const { ui } = await documentPage(t);
  assert.equal(ui.el('revisionList').textContent, 'No text written in Keen has been saved yet.');
  // Comments wait for their tab.
  assert.ok(!ui.calls.some((c) => c.url.startsWith('/api/v1/comments/')));
  await openComments(ui);
  assert.equal(ui.el('documentComments').textContent.includes('No comments yet.'), true);
  assert.equal(ui.el('status').textContent, '');
});

test('the Comments tab shows the document’s threads and posts new ones', async (t) => {
  const { ui, state } = await documentPage(t, {
    threads: [
      {
        id: 't1',
        created_by_username: 'dana',
        posts: [{ author_username: 'dana', body: `${hostile}Looks good` }],
      },
    ],
  });
  await openComments(ui);
  assert.equal(ui.el('documentComments').querySelector('img'), null);
  assert.match(ui.el('thread-t1').textContent, /<img src=x onerror=alert\(1\)>Looks good/);
  ui.el('commentBody').value = 'Reviewed for Q1';
  submitComment(ui);
  await settle(() => ui.el('status').textContent === 'Comment posted');
  assert.deepEqual(state.posted, [
    { path: '/api/v1/comments/entities/isms_document/d1', body: { body: 'Reviewed for Q1' } },
  ]);
});

test('readers without comment.create see threads without the form', async (t) => {
  const { ui } = await documentPage(t, { me: { can_view_isms: true } });
  await openComments(ui);
  assert.equal(ui.el('documentComments').querySelector('[data-comment-start]').hidden, true);
});

test('revisions and comments that cannot load are each reported, leaving the other', async (t) => {
  const revisionsDown = await documentPage(t, { fail: { revisions: 'Revisions offline' } });
  assert.equal(revisionsDown.ui.el('revisionList').textContent, 'Revisions could not be loaded.');
  assert.equal(
    revisionsDown.ui.el('status').textContent,
    'Could not load revisions: Revisions offline',
  );
  assert.equal(revisionsDown.ui.el('status').dataset.alert, 'warning');

  const commentsDown = await documentPage(t, {
    fail: { comments: 'Comments offline' },
    revisions: [{ version: 1, sha256: 'a', created_at: '2026-01-01T00:00:00' }],
  });
  await openComments(commentsDown.ui);
  assert.equal(
    commentsDown.ui.el('documentComments').querySelector('[data-comment-list]').textContent,
    'Failed to load comments: Comments offline',
  );
  assert.equal(commentsDown.ui.el('revisionList').querySelectorAll('[data-revision]').length, 1);
});

test('a revision that cannot be opened is reported and the preview is unchanged', async (t) => {
  const { ui } = await documentPage(t, {
    revisions: [{ version: 3, sha256: 'c', created_at: '2026-01-03T00:00:00' }],
    fail: { revision: 'Revision gone' },
  });
  ui.el('revisionList').querySelector('[data-revision="3"]').click();
  await settle(() => ui.el('status').textContent.includes('Revision gone'));
  assert.equal(ui.el('status').textContent, 'Could not open the revision: Revision gone');
  assert.equal(ui.el('revisionPreview').textContent, '');
});

test('the tab parameter and the address hash open the Revisions, Comments or Changelog tab', async (t) => {
  const tabs = [];
  const { ui } = await documentPage(t, { query: '&tab=comments', tabs });
  await settle(() => tabs.length === 1);
  assert.deepEqual(tabs, ['documentCommentsTab']);
  const revisions = [];
  const second = await documentPage(t, { query: '&tab=revisions', tabs: revisions });
  await settle(() => revisions.length === 1);
  assert.deepEqual(revisions, ['documentRevisionsTab']);
  ui.window.dispatchEvent(new ui.window.HashChangeEvent('hashchange'));
  assert.deepEqual(tabs, ['documentCommentsTab', 'documentCommentsTab']);
  second.ui.close();
});

const three = [
  { version: 3, sha256: 'c', created_at: '2026-01-03T00:00:00', restored_from_version: 1 },
  { version: 2, sha256: 'b', created_at: '2026-01-02T00:00:00' },
  { version: 1, sha256: 'a', created_at: '2026-01-01T00:00:00' },
];
const versionTexts = {
  1: '<h2>Access</h2><p>Staff must lock screens.</p>',
  // The hostile text is written as text, as the editor stores it.
  2: '<h2>Access</h2><p>Staff should lock screens.</p><p>&lt;img src=x onerror=alert(1)&gt;</p>',
  3: '<h2>Access</h2><p>Staff must lock screens.</p>',
};
const optionValues = (select) => [...select.options].map((option) => option.value);
const submit = (ui, id) =>
  ui.el(id).dispatchEvent(new ui.window.Event('submit', { cancelable: true }));

test('opening the document marks its notifications read', async (t) => {
  const { state } = await documentPage(t);
  await settle(() => state.marked.length === 1);
  assert.deepEqual(state.marked, ['/api/v1/me/inbox/records/document/d1/read']);
});

test('the owner and review date say where the review stands and when the owner hears', async (t) => {
  const owner = { id: 'u1', username: `dana${hostile}`, email: 'dana@example.test' };
  const cases = [
    [{ status: 'due', days: 3 }, 14, 'Due in 3 days', 'The owner is told 14 days before.'],
    [{ status: 'due', days: 1 }, 1, 'Due in 1 day', 'The owner is told 1 day before.'],
    [{ status: 'due', days: 0 }, 0, 'Due today', 'The owner is told on the day.'],
    [{ status: 'overdue', days: -2 }, 30, 'Overdue by 2 days', 'The owner is told 30 days before.'],
  ];
  for (const [review, notice, badge, told] of cases) {
    const { ui } = await documentPage(t, {
      row: { owner, review_due_on: '2027-01-31', review_notice_days: notice, review },
    });
    const cell = ui.el('documentReview');
    assert.equal(cell.querySelector('.badge').textContent, badge);
    assert.equal(
      cell.querySelector('.badge').className,
      `badge ms-2 text-bg-${review.status === 'overdue' ? 'danger' : 'warning'}`,
    );
    assert.equal(cell.textContent, `2027-01-31${badge}${told}`);
    assert.equal(ui.el('documentOwner').textContent, owner.username);
    assert.equal(ui.el('documentOwner').querySelector('img'), null);
    assert.equal(ui.el('documentOwner').firstChild.title, 'dana@example.test');
  }
  // A review still to come has no badge; a document without one shows a dash.
  const current = await documentPage(t, {
    row: {
      review_due_on: '2027-06-30',
      review_notice_days: 30,
      review: { status: 'current', days: 200 },
    },
  });
  assert.equal(current.ui.el('documentReview').querySelector('.badge'), null);
  assert.equal(current.ui.el('documentOwner').textContent, '-');
  // An owner without an address is named in the pill's tooltip.
  const plainOwner = await documentPage(t, { row: { owner: { id: 'u2', username: 'erin' } } });
  assert.equal(plainOwner.ui.el('documentOwner').firstChild.title, 'erin');
  const none = await documentPage(t);
  assert.equal(none.ui.el('documentReview').textContent, '-');
});

test('two revisions are compared line by line, from the one before the newest', async (t) => {
  const { ui, state } = await documentPage(t, {
    row: { content_version: 3 },
    revisions: three,
    texts: versionTexts,
  });
  assert.equal(ui.el('revisionCompare').hidden, false);
  assert.deepEqual(optionValues(ui.el('revisionFrom')), ['3', '2', '1']);
  assert.equal(ui.el('revisionFrom').value, '2');
  assert.equal(ui.el('revisionTo').value, '3');
  // The newest names the version it restored and that it is the current text.
  assert.equal(
    ui.el('revisionList').querySelector('[data-revision="3"]').textContent,
    'Version 3 · 2026-01-03T00:00:00 · restored from version 1 · current',
  );
  assert.equal(
    ui.el('revisionTo').selectedOptions[0].textContent,
    'Version 3 · 2026-01-03T00:00:00 · restored from version 1 · current',
  );

  submit(ui, 'revisionCompare');
  await settle(() => ui.window.mospTextDiffs.length === 1);
  const [diff] = ui.window.mospTextDiffs;
  assert.equal(diff.host, ui.el('revisionDiff'));
  // Each revision is read as lines of plain text, its markup never parsed.
  assert.equal(diff.before, `## Access\nStaff should lock screens.\n${hostile}`);
  assert.equal(diff.after, '## Access\nStaff must lock screens.');
  assert.deepEqual(plain(diff.options), { labels: { before: 'version 2', after: 'version 3' } });
  assert.equal(ui.el('revisionDiff').querySelector('img'), null);
  assert.equal(ui.el('revisionDiff').querySelectorAll('.mosp-diff-del').length, 2);

  // Swapping compares the other way, reading each revision once.
  ui.el('revisionSwap').click();
  await settle(() => ui.window.mospTextDiffs.length === 2);
  assert.deepEqual([ui.el('revisionFrom').value, ui.el('revisionTo').value], ['3', '2']);
  assert.deepEqual(plain(ui.window.mospTextDiffs[1].options.labels), {
    before: 'version 3',
    after: 'version 2',
  });
  assert.deepEqual(state.revisionReads.sort(), [2, 3]);

  // One version compared with itself asks for two.
  ui.el('revisionTo').value = '3';
  ui.el('revisionFrom').value = '3';
  submit(ui, 'revisionCompare');
  assert.equal(ui.el('revisionDiff').textContent, 'Choose two different versions to compare.');
  assert.equal(ui.window.mospTextDiffs.length, 2);
});

test('a comparison that cannot read a revision says so', async (t) => {
  const { ui } = await documentPage(t, {
    row: { content_version: 2 },
    revisions: three.slice(1),
    fail: { revision: 'Revision gone' },
  });
  submit(ui, 'revisionCompare');
  await settle(() => ui.el('status').textContent.includes('Revision gone'));
  assert.equal(ui.el('status').textContent, 'Could not compare the revisions: Revision gone');
  assert.equal(ui.el('status').dataset.alert, 'danger');
});

test('one revision offers nothing to compare', async (t) => {
  const { ui } = await documentPage(t, {
    row: { content_version: 1 },
    revisions: three.slice(2),
  });
  assert.equal(ui.el('revisionCompare').hidden, true);
  // The current revision's preview offers no comparison or restore.
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').textContent.includes('Version 1'));
  assert.equal(ui.el('revisionPreview').querySelector('button'), null);
});

test('an earlier revision is compared with the current text from its preview', async (t) => {
  const { ui } = await documentPage(t, {
    row: { content_version: 3 },
    revisions: three,
    texts: versionTexts,
  });
  ui.el('revisionList').querySelector('[data-revision="2"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-compare-with-current]'));
  assert.deepEqual(
    [...ui.el('revisionPreview').querySelectorAll('button')].map((button) => button.textContent),
    ['Compare with the current text', 'Restore version 2'],
  );
  // A click beside the buttons does nothing.
  ui.el('revisionPreview').querySelector('.fw-semibold').click();
  ui.el('revisionPreview').querySelector('[data-compare-with-current]').click();
  await settle(() => ui.window.mospTextDiffs.length === 1);
  assert.deepEqual(plain(ui.window.mospTextDiffs[0].options.labels), {
    before: 'version 2',
    after: 'version 3',
  });
  assert.deepEqual([ui.el('revisionFrom').value, ui.el('revisionTo').value], ['2', '3']);
});

test('readers compare revisions but are offered no restore', async (t) => {
  const { ui } = await documentPage(t, {
    me: { can_view_isms: true },
    row: { content_version: 3 },
    revisions: three,
  });
  ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-compare-with-current]'));
  assert.equal(ui.el('revisionPreview').querySelector('[data-restore-revision]'), null);
});

test('restoring a revision asks first, then saves its text as a new revision', async (t) => {
  const { ui, state } = await documentPage(t, {
    row: { content_version: 3 },
    revisions: three,
    texts: versionTexts,
  });
  ui.el('revisionList').querySelector('[data-revision="2"]').click();
  await settle(() => ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => ui.el('status').textContent === 'Version 2 restored as version 4.');
  assert.deepEqual(plain(ui.confirmations), [
    {
      title: 'Restore version 2?',
      message:
        'Version 2’s text becomes the document’s text again, saved as version 4. The text it replaces stays in the history as version 3.',
      confirmLabel: 'Restore version 2',
    },
  ]);
  assert.deepEqual(state.restored, [
    {
      path: '/api/v1/isms/documents/d1/revisions/2/restore',
      body: { expected_content_version: 3 },
    },
  ]);
  assert.equal(ui.el('status').dataset.alert, 'success');
  // The page shows the restored text and the new revision, and clears what it
  // showed of the old ones.
  assert.equal(ui.el('documentContent').textContent, 'Restored text of 2');
  await settle(() => ui.el('revisionList').querySelector('[data-revision="4"]'));
  assert.equal(
    ui.el('revisionList').querySelector('[data-revision="4"]').textContent,
    'Version 4 · 2026-03-01T00:00:00 · restored from version 2 · current',
  );
  assert.equal(ui.el('revisionPreview').textContent, '');
  assert.equal(ui.el('revisionDiff').textContent, '');
});

test('a restore that is declined or refused leaves the document as it was', async (t) => {
  const declined = await documentPage(t, {
    row: { content_version: 3 },
    revisions: three,
    confirm: false,
  });
  declined.ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => declined.ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  declined.ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => declined.ui.confirmations.length === 1);
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(declined.state.restored, []);
  assert.equal(declined.ui.el('documentContent').textContent, 'Current');

  const refused = await documentPage(t, {
    row: { content_version: 3 },
    revisions: three,
    fail: { restore: 'This document changed. Reload before saving.' },
  });
  refused.ui.el('revisionList').querySelector('[data-revision="1"]').click();
  await settle(() => refused.ui.el('revisionPreview').querySelector('[data-restore-revision]'));
  refused.ui.el('revisionPreview').querySelector('[data-restore-revision]').click();
  await settle(() => refused.ui.el('status').textContent.startsWith('Could not restore'));
  assert.equal(
    refused.ui.el('status').textContent,
    'Could not restore version 1: This document changed. Reload before saving.',
  );
  assert.equal(refused.ui.el('status').dataset.alert, 'danger');
  assert.equal(refused.ui.el('documentContent').textContent, 'Current');
});
