// The comment thread panel every record page shows, driven directly: what the
// API reports decides the form, the replies and the deletions; threads are read
// only while their tab is open; hostile text stays text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';

const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
const post = (extra = {}) => ({
  id: 'p1',
  body: 'Why was <b>this</b> skipped?\nSecond line',
  author_user_id: 'u2',
  author_username: 'erin',
  created_at: '2026-01-01T00:00:00Z',
  attachments: [],
  ...extra,
});
const thread = (extra = {}) => ({
  id: 't1',
  created_by_user_id: 'u2',
  created_by_username: 'erin',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
  unread: false,
  can_reply: true,
  posts: [post()],
  ...extra,
});
const listing = (extra = {}) => ({
  can_comment: true,
  can_delete: true,
  attachments: false,
  threads: [thread()],
  ...extra,
});

// The panel in a page: inside a tab pane named by a tab button unless `bare`.
async function panel(
  t,
  {
    me = { is_admin: true, user_id: 'u1' },
    query = '',
    response = listing(),
    entity = () => ({ type: 'risk', id: 'r1' }),
    html,
    paneActive = true,
    confirm = true,
    fail = {},
    setup,
    ...options
  } = {},
) {
  const requests = [],
    notices = [],
    focused = [],
    state = { response, bell: 0 };
  const markup =
    html ??
    `<button id="commentsTab" data-bs-target="#commentsPane"></button>
     <section class="tab-pane${paneActive ? ' active' : ''}" id="commentsPane"><div id="panel"></div></section>
     <div id="status"></div>`;
  const ui = await loadUi('pages/comment-threads.js', {
    html: markup,
    url: 'https://keen.example/risk.html?id=r1' + query,
    globals: { FormData },
    setup(window) {
      window.keenRefreshBell = () => (state.bell += 1);
      setup?.(window);
    },
    modules: { 'pages/confirm-modal.js': { confirmAction: async () => confirm } },
    vendor: {
      apiGet: async (url) => {
        requests.push(['GET', url]);
        if (fail.get) throw new Error('Comments offline');
        return structuredClone(state.response);
      },
      apiPost: async (url, body) => {
        requests.push(['POST', url, JSON.parse(JSON.stringify(body))]);
        if (fail.post && !url.endsWith('/mark-seen')) throw new Error('Post refused');
        if (fail.seen && url.endsWith('/mark-seen')) throw new Error('Seen refused');
        return {};
      },
      apiPostForm: async (url, data) => {
        requests.push(['FORM', url, [...data.keys()]]);
        return {};
      },
      apiDelete: async (url) => {
        requests.push(['DELETE', url]);
        return {};
      },
      toast: (element, message, kind) => notices.push([message, kind]),
      withFramework: (url, framework) => `${url}${url.includes('?') ? '&' : '?'}fw=${framework}`,
      safeExternalHref: (url) => (String(url).startsWith('/api/') ? url : ''),
    },
  });
  t.after(ui.close);
  const host = ui.document.getElementById('panel');
  const threads = ui.api.mountCommentThreads({
    panel: host,
    me,
    status: ui.document.getElementById('status'),
    entity,
    onFocus: options.onFocus === false ? undefined : () => focused.push(true),
    ...options,
  });
  return { ui, host, threads, requests, notices, focused, state };
}

const sent = (requests) => requests.filter(([method]) => method !== 'GET');

test('threads show their posts as text, with the actions the API reports', async (t) => {
  const { host, threads, requests } = await panel(t, {
    response: listing({
      threads: [
        thread({ unread: true }),
        thread({
          id: 't2',
          can_reply: false,
          created_by_username: '',
          created_at: '',
          posts: [post({ author_username: '', created_at: '' })],
        }),
        thread({ id: 't3', posts: [] }),
      ],
    }),
  });
  await threads.refresh();
  assert.deepEqual(requests[0], ['GET', '/api/v1/comments/entities/risk/r1']);
  const body = host.querySelector('#thread-t1 .question-post .mt-2');
  assert.equal(body.textContent, 'Why was <b>this</b> skipped?\nSecond line');
  assert.equal(host.querySelector('b'), null);
  assert.equal(host.querySelector('#thread-t1 .badge').textContent, 'Unread');
  assert.ok(host.querySelector('#thread-t1 [data-comment-action="reply"]'));
  assert.ok(host.querySelector('#thread-t1 [data-comment-action="delete"]'));
  const quiet = host.querySelector('#thread-t2');
  assert.equal(quiet.querySelector('[data-comment-action="reply"]'), null);
  assert.match(quiet.textContent, /The thread's author and the people who manage/);
  assert.match(quiet.querySelector('.question-title').textContent, /Thread by -/);
  assert.match(quiet.textContent, /Started -/);
  assert.match(quiet.querySelector('.question-post-meta').textContent, /^- · -$/);
  assert.match(host.querySelector('#thread-t3').textContent, /No posts yet\./);
  assert.equal(host.querySelector('[data-comment-start]').hidden, false);
  // Opening the tab with unread threads reads them.
  assert.deepEqual(sent(requests), [['POST', '/api/v1/comments/entities/risk/r1/mark-seen', {}]]);
});

test('a reader who cannot comment or delete sees no form and no delete buttons', async (t) => {
  const { host, threads } = await panel(t, {
    response: listing({ can_comment: false, can_delete: false, threads: [] }),
  });
  await threads.refresh();
  assert.equal(host.querySelector('[data-comment-start]').hidden, true);
  assert.equal(host.querySelector('[data-comment-action="delete"]'), null);
  assert.equal(host.querySelector('[data-comment-list]').textContent, 'No comments yet.');
});

test('threads are read only while their tab is open, and reload as it opens', async (t) => {
  const counts = [];
  const { ui, threads, requests, state } = await panel(t, {
    paneActive: false,
    response: listing({ threads: [thread({ unread: true })] }),
    onCount: (count) => counts.push(count),
  });
  await threads.refresh();
  assert.deepEqual(sent(requests), []);
  ui.document.getElementById('commentsPane').classList.add('active');
  ui.document.getElementById('commentsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await tick();
  assert.equal(requests.filter(([m]) => m === 'GET').length, 2);
  assert.deepEqual(sent(requests), [['POST', '/api/v1/comments/entities/risk/r1/mark-seen', {}]]);
  assert.equal(state.bell, 1);
  assert.deepEqual(counts, [1, 1]);
});

test('a print view and a list with nothing unread mark nothing seen', async (t) => {
  const printed = await panel(t, {
    markSeen: false,
    response: listing({ threads: [thread({ unread: true })] }),
  });
  await printed.threads.refresh();
  assert.deepEqual(sent(printed.requests), []);
  const read = await panel(t);
  await read.threads.refresh();
  assert.deepEqual(sent(read.requests), []);
});

test('a failed read of the threads leaves the count for the next poll', async (t) => {
  const { threads, requests, state } = await panel(t, {
    fail: { seen: true },
    response: listing({ threads: [thread({ unread: true })] }),
  });
  await threads.refresh();
  assert.equal(sent(requests).length, 1);
  assert.equal(state.bell, 0);
});

test('a panel outside a tab pane, or in a pane no tab names, reads on load', async (t) => {
  const bare = await panel(t, {
    html: '<div id="panel"></div><div id="status"></div>',
    response: listing({ threads: [thread({ unread: true })] }),
  });
  await bare.threads.refresh();
  assert.equal(sent(bare.requests).length, 1);
  const unnamed = await panel(t, {
    html: '<section class="tab-pane active"><div id="panel"></div></section><div id="status"></div>',
    response: listing({ threads: [thread({ unread: true })] }),
  });
  await unnamed.threads.refresh();
  assert.equal(sent(unnamed.requests).length, 1);
});

test('an unsaved record, comments turned off and a failed load each say so', async (t) => {
  const unsaved = await panel(t, { entity: () => null, unsaved: 'Save the item first.' });
  await unsaved.threads.refresh();
  assert.equal(
    unsaved.host.querySelector('[data-comment-list]').textContent,
    'Save the item first.',
  );
  assert.equal(unsaved.host.querySelector('[data-comment-start]').hidden, true);
  assert.deepEqual(unsaved.requests, []);

  const off = await panel(t, {
    me: { is_admin: true, features: { enabled: { comments: false } } },
  });
  await off.threads.refresh();
  assert.deepEqual(off.requests, []);
  assert.equal(off.host.querySelector('[data-comment-list]').textContent, 'Loading comments');

  const failed = await panel(t, { fail: { get: true } });
  await failed.threads.refresh();
  const list = failed.host.querySelector('[data-comment-list]');
  assert.equal(list.textContent, 'Failed to load comments: Comments offline');
  assert.equal(list.firstChild.className, 'text-danger small');
});

test('starting a thread posts the text, and an empty one asks for text', async (t) => {
  const { ui, host, threads, requests, notices } = await panel(t, {
    response: listing({ threads: [] }),
    placeholder: 'Write about the <risk>',
  });
  await threads.refresh();
  const form = host.querySelector('[data-comment-start]');
  assert.equal(form.elements.body.getAttribute('placeholder'), 'Write about the <risk>');
  assert.equal(form.elements.attachments.hidden, true);
  form.elements.body.value = '   ';
  form.dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await tick();
  assert.deepEqual(notices.pop(), ['Please enter a comment', 'warning']);
  form.elements.body.value = '  Who approved this?  ';
  form.dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await tick();
  assert.deepEqual(sent(requests), [
    ['POST', '/api/v1/comments/entities/risk/r1', { body: 'Who approved this?' }],
  ]);
  assert.deepEqual(notices.pop(), ['Comment posted', 'success']);
  assert.equal(form.elements.body.value, '');
});

test('a refused post shows its error and leaves the button usable', async (t) => {
  const { ui, host, threads, notices } = await panel(t, { fail: { post: true } });
  await threads.refresh();
  const form = host.querySelector('[data-comment-start]');
  form.elements.body.value = 'Hello';
  form.dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await tick();
  assert.deepEqual(notices.pop(), ['Post refused', 'danger']);
  const button = form.querySelector('[type="submit"]');
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, 'Comment');
});

test('evidence comments take attachments, on new threads and replies', async (t) => {
  const { ui, host, threads, requests } = await panel(t, {
    response: listing({
      attachments: true,
      threads: [
        thread({
          posts: [
            post({
              attachments: [
                { artifact_id: 'a1abcdef99', download_url: '/api/v1/artifacts/a1/download' },
                { artifact_id: 'a2', filename: 'x.pdf', download_url: 'javascript:alert(1)' },
                {
                  artifact_id: 'a3',
                  filename: '<b>report</b>.pdf',
                  download_url: '/api/v1/artifacts/a3/download',
                },
              ],
            }),
            post({ id: 'p2', attachments: 'not a list' }),
          ],
        }),
      ],
    }),
  });
  await threads.refresh();
  const links = [...host.querySelectorAll('.question-attachments a')];
  assert.deepEqual(
    links.map((a) => [a.getAttribute('href'), a.textContent.trim()]),
    [
      ['/api/v1/artifacts/a1/download', 'attachment-a1abcdef'],
      ['/api/v1/artifacts/a3/download', '<b>report</b>.pdf'],
    ],
  );
  assert.equal(host.querySelectorAll('.question-attachments').length, 1);
  const form = host.querySelector('[data-comment-start]');
  assert.equal(form.elements.attachments.hidden, false);
  const file = new File(['%PDF-1.7'], 'a.pdf', { type: 'application/pdf' });
  const pick = (input) =>
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
  pick(form.elements.attachments);
  form.elements.body.value = 'See attached';
  form.dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await tick();
  const replyBox = host.querySelector('#thread-t1');
  replyBox.querySelector('textarea').value = 'And this';
  pick(replyBox.querySelector('input[type="file"]'));
  replyBox.querySelector('[data-comment-action="reply"]').click();
  await tick();
  assert.deepEqual(sent(requests), [
    ['FORM', '/api/v1/comments/entities/risk/r1', ['body', 'attachments']],
    ['FORM', '/api/v1/comments/t1/posts', ['body', 'attachments']],
  ]);
});

test('replies and deletions act on their own thread; other clicks do nothing', async (t) => {
  const { ui, host, threads, requests, notices } = await panel(t);
  await threads.refresh();
  host.querySelector('.question-post').click();
  await tick();
  assert.deepEqual(sent(requests), []);

  const box = host.querySelector('#thread-t1');
  box.querySelector('textarea').value = '  ';
  box.querySelector('[data-comment-action="reply"]').click();
  await tick();
  assert.deepEqual(notices.pop(), ['Please enter a reply', 'warning']);
  host.querySelector('#thread-t1 textarea').value = 'The committee';
  host.querySelector('#thread-t1 [data-comment-action="reply"]').click();
  await tick();
  assert.deepEqual(sent(requests).pop(), [
    'POST',
    '/api/v1/comments/t1/posts',
    { body: 'The committee' },
  ]);
  assert.deepEqual(notices.pop(), ['Reply sent', 'success']);

  host.querySelector('#thread-t1 [data-comment-action="delete"]').click();
  await tick();
  assert.deepEqual(sent(requests).pop(), ['DELETE', '/api/v1/comments/t1']);
  assert.deepEqual(notices.pop(), ['Comment thread deleted', 'success']);
  assert.equal(ui.document.querySelector('#commentReply-t1').tagName, 'TEXTAREA');
});

test('a declined deletion keeps the thread and sends nothing', async (t) => {
  const { host, threads, requests, notices } = await panel(t, { confirm: false });
  await threads.refresh();
  host.querySelector('[data-comment-action="delete"]').click();
  await tick();
  assert.deepEqual(sent(requests), []);
  assert.deepEqual(notices, []);
  const remove = host.querySelector('[data-comment-action="delete"]');
  assert.equal(remove.disabled, false);
  assert.equal(remove.textContent, 'Delete');
});

test('a linked thread opens once, through the page, its tab or neither', async (t) => {
  const scrolls = [];
  const linked = await panel(t, {
    query: '&thread=t1',
    setup(window) {
      window.HTMLElement.prototype.scrollIntoView = function (options) {
        // Older browsers reject the options object.
        if (options) throw new TypeError('scrollIntoView options are not supported');
        scrolls.push(this.id);
      };
    },
  });
  await linked.threads.refresh();
  assert.ok(linked.host.querySelector('#thread-t1').classList.contains('question-thread-focus'));
  await linked.threads.refresh();
  // Drawn again, the thread keeps its highlight and is not scrolled to twice.
  assert.ok(linked.host.querySelector('#thread-t1').classList.contains('question-thread-focus'));
  assert.deepEqual(scrolls, ['thread-t1']);
  assert.deepEqual(linked.focused, [true]);

  const shown = [];
  const tabbed = await panel(t, {
    query: '&thread=t1',
    onFocus: false,
    setup(window) {
      window.HTMLElement.prototype.scrollIntoView = () => {};
      window.bootstrap = {
        Tab: { getOrCreateInstance: (el) => ({ show: () => shown.push(el.id) }) },
      };
    },
  });
  await tabbed.threads.refresh();
  assert.deepEqual(shown, ['commentsTab']);

  const plain = await panel(t, {
    query: '&thread=t1',
    onFocus: false,
    html: '<div id="panel"></div><div id="status"></div>',
    setup(window) {
      window.HTMLElement.prototype.scrollIntoView = () => {};
    },
  });
  await plain.threads.refresh();
  assert.ok(plain.host.querySelector('#thread-t1').classList.contains('question-thread-focus'));

  const missing = await panel(t, { query: '&thread=t9' });
  await missing.threads.refresh();
  assert.deepEqual(missing.focused, []);
});

test('list rows link to the record and offer deletion only when allowed', async (t) => {
  const { ui } = await panel(t);
  const row = ui.api.commentRow(
    {
      thread_id: 't1',
      unread: true,
      posts: 1,
      created_by_username: 'erin',
      updated_at: 'then',
      target_url: '/risk.html?id=r1&tab=comments',
      target_label: '<b>Risk</b>',
    },
    { framework: 'A', canDelete: true },
  );
  assert.ok(row.classList.contains('table-warning'));
  assert.equal(row.querySelector('.fw-semibold').textContent, '<b>Risk</b>');
  assert.equal(row.querySelector('.small-muted').textContent, 'Started by erin · 1 post');
  assert.equal(row.querySelector('a').getAttribute('href'), '/risk.html?id=r1&tab=comments&fw=A');
  assert.equal(row.querySelector('[data-delete-comment]').dataset.deleteComment, 't1');
  const plain = ui.api.commentRow(
    { thread_id: 't2', posts: 'x' },
    { framework: 'A', canDelete: false },
  );
  assert.equal(plain.className, '');
  assert.equal(plain.querySelector('.fw-semibold').textContent, '(no title)');
  assert.equal(plain.querySelector('.small-muted').textContent, '0 posts');
  assert.equal(plain.cells[2].textContent, '-');
  assert.equal(plain.querySelector('a').getAttribute('href'), '#');
  assert.equal(plain.querySelector('[data-delete-comment]'), null);
  assert.equal(ui.api.commentSubline({ posts: 3 }), '3 posts');
});
