// Comments: the thread panel every record page shows on its Comments tab,
// and the row helper for the Comments page and each person's own comments.
// The API decides who may start, reply to and delete threads; the panel shows
// the actions it reports. Everything is built as elements with text, never as
// HTML. (The thread styles are the design system's question-thread classes.)
import { featureEnabled } from '/pages/feature-availability.js';
import {
  errorText,
  apiDelete,
  apiGet,
  apiPost,
  apiPostForm,
  confirmAction,
  fmtTs,
  icon,
  localPath,
  node,
  safeExternalHref,
  toast,
  withFramework,
} from '/app.js';

const REPLY_RULE = "The thread's author and the people who manage this record can reply.";
const MAX_CHARS = '10000';

// The comments address of a record.
export function commentsUrl(type, id) {
  return `/api/v1/comments/entities/${encodeURIComponent(type)}/${encodeURIComponent(id)}`;
}

export function unreadBadge(unread) {
  return unread ? node('span', { class: 'badge text-bg-warning' }, 'Unread') : null;
}

// Where a thread opens: its record's Comments tab, from the server.
export function commentHref(item, framework) {
  if (!item?.target_url) return '#';
  // The server builds target_url as a Keen path; anything else, another site
  // or a javascript: or data: link included, opens nothing.
  return localPath(withFramework(item.target_url, framework)) || '#';
}

export function commentTitle(item) {
  return item?.target_label || '(no title)';
}

export function commentSubline(item) {
  const posts = Number(item?.posts) || 0;
  return [
    item?.created_by_username ? `Started by ${item.created_by_username}` : '',
    `${posts} ${posts === 1 ? 'post' : 'posts'}`,
  ]
    .filter(Boolean)
    .join(' · ');
}

// Asks first; resolves to true once the thread is deleted.
export async function deleteCommentThread(threadId) {
  if (
    !(await confirmAction({
      title: 'Delete comment thread',
      message: 'Delete this comment thread and all of its replies?',
      confirmLabel: 'Delete',
      danger: true,
    }))
  )
    return false;
  await apiDelete(`/api/v1/comments/${encodeURIComponent(threadId)}`);
  return true;
}

// A row of a list of threads: the record, unread or not, the last post and
// the actions. Delete buttons carry data-delete-comment for the list's own
// click handler.
export function commentRow(item, { framework, canDelete }) {
  const actions = node(
    'div',
    { class: 'btn-group btn-group-sm', role: 'group', 'aria-label': 'Comment actions' },
    node('a', { class: 'btn btn-outline-primary', href: commentHref(item, framework) }, 'Open'),
    canDelete
      ? node(
          'button',
          {
            class: 'btn btn-outline-danger',
            type: 'button',
            'data-delete-comment': String(item.thread_id),
          },
          'Delete',
        )
      : null,
  );
  return node(
    'tr',
    { class: item.unread ? 'table-warning' : '' },
    node(
      'td',
      { class: 'wrap' },
      node('div', { class: 'fw-semibold' }, commentTitle(item)),
      node('div', { class: 'small-muted' }, commentSubline(item)),
    ),
    node('td', {}, unreadBadge(!!item.unread)),
    node('td', { class: 'small-muted' }, item.updated_at ? fmtTs(item.updated_at) : '-'),
    node('td', { class: 'text-end' }, actions),
  );
}

function message(text, className = 'small-muted') {
  return node('div', { class: className }, text);
}

// The comment threads of one record: a form to start a thread, then each
// thread with its posts and a reply box. `entity()` returns the record's type
// and id, or null while the record is unsaved. When the panel sits in a tab,
// the threads reload as the tab opens, and they are read (marked seen) only
// while it is open, unless `markSeen` is false. A link naming a thread opens
// the tab and scrolls to it.
export function mountCommentThreads({
  panel,
  me,
  entity,
  status,
  placeholder = 'Write a comment',
  unsaved = 'Save the record first.',
  markSeen = true,
  onCount,
  onFocus,
}) {
  const focusId = String(new URLSearchParams(location.search).get('thread') || '');
  let focused = false;
  let attachments = false;
  const body = node('textarea', {
    id: 'commentBody',
    name: 'body',
    class: 'form-control',
    rows: '3',
    maxlength: MAX_CHARS,
    placeholder,
  });
  const files = node('input', {
    class: 'form-control form-control-sm mt-2',
    type: 'file',
    name: 'attachments',
    multiple: '',
    'aria-label': 'Comment attachments',
    hidden: true,
  });
  const submit = node('button', { class: 'btn btn-sm btn-primary', type: 'submit' }, 'Comment');
  const form = node(
    'form',
    { class: 'no-print mb-3', 'data-comment-start': '', hidden: true },
    node('label', { class: 'form-label', for: 'commentBody' }, 'Add a comment'),
    body,
    files,
    node('div', { class: 'd-flex justify-content-end mt-2' }, submit),
  );
  const list = node('div', { 'data-comment-list': '', class: 'small-muted' }, 'Loading comments');
  panel.replaceChildren(form, list);
  const pane = panel.closest('.tab-pane');
  const tab = pane?.id ? document.querySelector(`[data-bs-target="#${pane.id}"]`) : null;
  const open = () => !pane || pane.classList.contains('active');
  tab?.addEventListener('shown.bs.tab', () => refresh());

  function address() {
    const record = entity();
    return record?.id ? commentsUrl(record.type, record.id) : null;
  }

  function send(url, text, input) {
    if (!attachments || !input?.files?.length) return apiPost(url, { body: text });
    const data = new FormData();
    data.append('body', text);
    for (const file of [...input.files].slice(0, 10)) data.append('attachments', file, file.name);
    return apiPostForm(url, data);
  }

  function attachmentLinks(items) {
    const links = (Array.isArray(items) ? items : [])
      .map((a) => {
        const href = safeExternalHref(a?.download_url);
        if (!href) return null;
        const name = a.filename || `attachment-${String(a.artifact_id).slice(0, 8)}`;
        return node(
          'a',
          { class: 'mono me-2', href, target: '_blank', rel: 'noopener noreferrer' },
          icon('bi-paperclip'),
          ` ${name}`,
        );
      })
      .filter(Boolean);
    return links.length
      ? node('div', { class: 'question-attachments small-muted mt-1' }, ...links)
      : null;
  }

  function postElement(post) {
    // Line breaks in the text show as written; it is never read as HTML.
    return node(
      'div',
      { class: 'question-post' },
      node(
        'div',
        { class: 'question-post-meta' },
        node(
          'div',
          { class: 'small-muted' },
          node('span', { class: 'fw-bold' }, post?.author_username || '-'),
          ` · ${post?.created_at ? fmtTs(post.created_at) : '-'}`,
        ),
      ),
      node('div', { class: 'mt-2 whitespace-pre-wrap' }, String(post.body)),
      attachmentLinks(post?.attachments),
    );
  }

  function replyElement(thread) {
    if (!thread.can_reply) return message(REPLY_RULE, 'small-muted mt-3');
    const replyId = `commentReply-${thread.id}`;
    return node(
      'div',
      { class: 'mt-3 no-print' },
      node('label', { class: 'small-muted mb-1', for: replyId }, 'Reply'),
      node('textarea', {
        class: 'form-control',
        rows: '3',
        maxlength: MAX_CHARS,
        id: replyId,
        placeholder: 'Write a reply',
      }),
      attachments
        ? node('input', {
            class: 'form-control form-control-sm mt-2',
            type: 'file',
            multiple: '',
            'aria-label': 'Reply attachments',
          })
        : null,
      node(
        'div',
        { class: 'd-flex flex-wrap gap-2 align-items-center mt-2' },
        node(
          'button',
          { class: 'btn btn-sm btn-primary', type: 'button', 'data-comment-action': 'reply' },
          'Send reply',
        ),
      ),
      node('div', { class: 'form-text' }, REPLY_RULE),
    );
  }

  function threadElement(thread, canDelete) {
    const tid = String(thread.id);
    const posts = thread.posts.map(postElement);
    // The requested thread keeps its highlight when the list is drawn again.
    const highlight = focused && tid === focusId ? ' question-thread-focus' : '';
    return node(
      'div',
      { class: `question-thread${highlight}`, id: `thread-${tid}`, 'data-thread': tid },
      node(
        'div',
        { class: 'question-header' },
        node(
          'div',
          {},
          node(
            'div',
            { class: 'question-title' },
            'Thread by ',
            node('span', { class: 'mono' }, thread?.created_by_username || '-'),
          ),
          node(
            'div',
            { class: 'small-muted' },
            `Started ${thread?.created_at ? fmtTs(thread.created_at) : '-'} · Last post ${fmtTs(thread.updated_at)}`,
          ),
        ),
        node(
          'div',
          { class: 'd-flex flex-wrap gap-2 align-items-center' },
          unreadBadge(!!thread.unread),
          canDelete
            ? node(
                'button',
                {
                  class: 'btn btn-sm btn-outline-danger',
                  type: 'button',
                  'data-comment-action': 'delete',
                },
                'Delete',
              )
            : null,
        ),
      ),
      ...(posts.length ? posts : [message('No posts yet.', 'small-muted mt-2')]),
      replyElement(thread),
    );
  }

  // Opens the thread named in ?thread= once, for links from the Comments page.
  function focusRequestedThread() {
    const el = focusId && !focused ? document.getElementById(`thread-${focusId}`) : null;
    if (!el) return;
    focused = true;
    if (onFocus) onFocus();
    else if (tab && window.bootstrap?.Tab) window.bootstrap.Tab.getOrCreateInstance(tab).show();
    el.classList.add('question-thread-focus');
    try {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch {
      el.scrollIntoView();
    }
  }

  async function refresh() {
    if (!featureEnabled(me, 'comments')) return;
    const url = address();
    if (!url) {
      form.hidden = true;
      list.replaceChildren(message(unsaved));
      return;
    }
    try {
      const res = await apiGet(url);
      attachments = !!res.attachments;
      form.hidden = !res.can_comment;
      files.hidden = !attachments;
      const threads = res.threads;
      list.className = '';
      list.replaceChildren(
        ...(threads.length
          ? threads.map((thread) => threadElement(thread, !!res.can_delete))
          : [message('No comments yet.')]),
      );
      onCount?.(threads.length);
      // Reading the threads reads them for the navigation's count.
      if (markSeen && open() && threads.some((thread) => thread.unread)) {
        try {
          await apiPost(`${url}/mark-seen`, {});
          window.keenRefreshBell?.();
        } catch {
          // The navbar count catches up on its next poll.
        }
      }
      focusRequestedThread();
    } catch (err) {
      list.replaceChildren(
        message(`Failed to load comments: ${errorText(err)}`, 'text-danger small'),
      );
    }
  }

  // Disables `button` while `work` runs, showing `busy` as its label.
  async function busyWhile(button, busy, work) {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = busy;
    try {
      await work();
    } catch (err) {
      toast(status, errorText(err), 'danger');
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const url = address();
    const text = body.value.trim();
    if (!text) return toast(status, 'Please enter a comment', 'warning');
    await busyWhile(submit, 'Posting', async () => {
      await send(url, text, files);
      form.reset();
      await refresh();
      toast(status, 'Comment posted', 'success');
    });
  });

  list.addEventListener('click', async (ev) => {
    const button = ev.target.closest?.('[data-comment-action]');
    const thread = button?.closest('[data-thread]');
    if (!thread) return;
    const tid = thread.dataset.thread;
    if (button.dataset.commentAction === 'delete') {
      await busyWhile(button, 'Delete', async () => {
        if (!(await deleteCommentThread(tid))) return;
        await refresh();
        toast(status, 'Comment thread deleted', 'success');
      });
      return;
    }
    // The other action is a reply.
    const text = thread.querySelector('textarea').value.trim();
    if (!text) return toast(status, 'Please enter a reply', 'warning');
    await busyWhile(button, 'Sending', async () => {
      await send(
        `/api/v1/comments/${encodeURIComponent(tid)}/posts`,
        text,
        thread.querySelector('input[type="file"]'),
      );
      await refresh();
      toast(status, 'Reply sent', 'success');
    });
  });

  return { refresh };
}
