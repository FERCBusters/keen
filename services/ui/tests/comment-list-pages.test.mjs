// The Comments page: the threads a person follows, unread first, with the
// other views, deletion for those allowed and "Mark all as read".
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const items = [
  {
    thread_id: 't1',
    unread: true,
    posts: 2,
    target_type: 'event',
    target_label: '<img src=x onerror=alert(1)> Evidence: auth - Login',
    target_url: '/event.html?id=e1&tab=comments&thread=t1',
    updated_at: '2026-01-02T00:00:00Z',
    created_by_username: 'erin',
  },
  {
    thread_id: 't2',
    unread: false,
    posts: 1,
    target_type: 'pestle_item',
    target_label: 'PESTLE(E) item: Legal / External - Privacy law',
    target_url: '/pestle_item.html?id=p1&tab=comments&thread=t2',
  },
];

async function commentsPage(t, options = {}) {
  const state = {
    items: structuredClone(options.items ?? items),
    removed: [],
    views: [],
    bell: 0,
    marked: 0,
  };
  const ui = await page(t, 'comments', {
    me: options.me || { is_admin: true },
    confirm: options.confirm,
    vendor: options.vendor,
    setup(window) {
      // The design system's navbar exposes this hook for the bell.
      window.keenRefreshBell = () => (state.bell += 1);
    },
    get: async (u) => {
      if (u.pathname === '/api/v1/comments') {
        state.views.push(u.searchParams.get('view'));
        if (options.fail) throw new Error('Comments offline');
        return {
          view: u.searchParams.get('view'),
          can_delete: !!options.canDelete,
          items: state.items,
        };
      }
      throw new Error('Unexpected GET ' + u);
    },
    post: async (u) => {
      if (u.pathname === '/api/v1/comments/mark-all-seen') {
        if (options.markFail) throw new Error('Mark refused');
        state.marked += 1;
        state.items = state.items.map((i) => ({ ...i, unread: false }));
        return { unread_count: 0 };
      }
      throw new Error('Unexpected POST ' + u);
    },
    remove: async (u) => {
      state.removed.push(u.pathname);
      if (options.deleteFail) throw new Error('Delete refused');
      state.items = state.items.filter((i) => !u.pathname.endsWith('/' + i.thread_id));
      return { deleted: true };
    },
  });
  await settle(() => state.views.length === 1 && ui.idle());
  await new Promise((r) => setTimeout(r, 5));
  return { ui, state };
}

const rows = (ui) => [...ui.el('commentsTbody').querySelectorAll('tr')];

test('unread threads show first, as text, linked to their record', async (t) => {
  const { ui, state } = await commentsPage(t);
  assert.deepEqual(state.views, ['unread']);
  assert.equal(state.bell, 1);
  const [first, second] = rows(ui);
  assert.equal(ui.el('commentsTbody').querySelector('img'), null);
  assert.match(first.textContent, /<img src=x onerror=alert\(1\)> Evidence: auth - Login/);
  assert.match(first.textContent, /Started by erin · 2 posts/);
  assert.ok(first.classList.contains('table-warning'));
  assert.match(first.textContent, /Unread/);
  assert.equal(second.className, '');
  assert.deepEqual(
    rows(ui).map((r) => r.querySelector('a.btn').getAttribute('href')),
    [
      '/event.html?id=e1&tab=comments&thread=t1&framework=A',
      '/pestle_item.html?id=p1&tab=comments&thread=t2&framework=A',
    ],
  );
  assert.equal(ui.document.querySelector('[data-delete-comment]'), null);
});

test('the other views and Refresh load again, and an empty view says why', async (t) => {
  const { ui, state } = await commentsPage(t, { items: [] });
  assert.match(ui.el('commentsTbody').textContent, /Nothing unread/);
  ui.el('commentsView').value = 'mine';
  ui.el('commentsView').dispatchEvent(new ui.window.Event('change'));
  await settle(() => state.views.length === 2);
  await settle(() => /started or replied/.test(ui.el('commentsTbody').textContent));
  ui.el('btnRefresh').click();
  await settle(() => state.views.length === 3);
  assert.deepEqual(state.views, ['unread', 'mine', 'mine']);
  ui.el('commentsView').value = 'all';
  ui.el('commentsView').dispatchEvent(new ui.window.Event('change'));
  await settle(() => /No comment threads to follow yet/.test(ui.el('commentsTbody').textContent));
});

test('a failed load says so', async (t) => {
  const { ui } = await commentsPage(t, { fail: true });
  assert.equal(ui.el('status').textContent, 'Failed to load comments: Comments offline');
  assert.match(ui.el('status').className, /alert-danger/);
});

test('Mark all as read reads every thread, and a refusal is reported', async (t) => {
  const { ui, state } = await commentsPage(t);
  ui.el('btnMarkAllRead').click();
  await settle(() => state.views.length === 2);
  assert.equal(state.marked, 1);
  assert.equal(ui.el('status').textContent, 'Every thread is marked as read');
  assert.equal(ui.el('btnMarkAllRead').disabled, false);
  const failed = await commentsPage(t, { markFail: true });
  failed.ui.el('btnMarkAllRead').click();
  await settle(() => failed.ui.el('status').textContent === 'Mark refused');
  assert.equal(failed.ui.el('btnMarkAllRead').disabled, false);
});

test('deletion confirms, reloads the list and reports a refusal', async (t) => {
  const cancelled = await commentsPage(t, { canDelete: true, confirm: false });
  cancelled.ui.document.querySelector('[data-delete-comment="t1"]').click();
  await settle(() => cancelled.ui.confirmations.length === 1);
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(cancelled.state.removed, []);
  // A click elsewhere in the list deletes nothing.
  cancelled.ui.el('commentsTbody').querySelector('.fw-semibold').click();
  assert.equal(cancelled.ui.confirmations.length, 1);

  const { ui, state } = await commentsPage(t, { canDelete: true });
  ui.document.querySelector('[data-delete-comment="t2"]').click();
  await settle(() => rows(ui).length === 1);
  assert.deepEqual(state.removed, ['/api/v1/comments/t2']);
  assert.equal(ui.el('status').textContent, 'Comment thread deleted');

  const failed = await commentsPage(t, { canDelete: true, deleteFail: true });
  failed.ui.document.querySelector('[data-delete-comment="t1"]').click();
  await settle(() => failed.ui.el('status').textContent === 'Delete refused');
});

// The pinned design system's withFramework writes a same-origin URL out as its
// path and returns another site's address in full, framework included.
function pinnedWithFramework(url, framework) {
  const u = new URL(String(url || ''), 'https://keen.example');
  u.searchParams.set('framework', framework);
  return u.origin === 'https://keen.example' ? u.pathname + u.search + u.hash : u.href;
}

test('a thread opens only a path on Keen, whatever address the server sends', async (t) => {
  const hostile = [
    'https://evil.example/phish',
    'http://evil.example/phish',
    '//evil.example/phish',
    '/.//evil.example/phish',
    '/x/%2e%2e//evil.example/phish',
    '/\\evil.example/phish',
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
  ];
  const { ui } = await commentsPage(t, {
    items: [
      { thread_id: 'ok', target_url: '/risk.html?id=r1&tab=comments' },
      { thread_id: 'none' },
      ...hostile.map((target_url, i) => ({ thread_id: `h${i}`, target_url })),
    ],
    vendor: { withFramework: pinnedWithFramework },
  });
  const hrefs = rows(ui).map((r) => r.querySelector('a.btn').getAttribute('href'));
  assert.equal(hrefs[0], '/risk.html?id=r1&tab=comments&framework=A');
  assert.deepEqual(hrefs.slice(1), ['#', ...hostile.map(() => '#')]);
});
