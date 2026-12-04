// The Comments page: the threads the signed-in person follows. Unread threads
// show first; the other views list every followed thread and the person's own.
import { errorText, initNavbar, apiGet, apiPost, node, toast, getCurrentFramework } from '/app.js';
import { commentRow, deleteCommentThread } from '/pages/comment-threads.js';

await initNavbar();
const framework = getCurrentFramework();

const statusEl = document.getElementById('status');
const viewEl = document.getElementById('commentsView');
const tbodyEl = document.getElementById('commentsTbody');
const EMPTY = {
  unread: 'Nothing unread.',
  all: 'No comment threads to follow yet.',
  mine: 'You have not started or replied to a thread yet.',
};

async function load() {
  statusEl.style.display = 'none';
  try {
    const view = viewEl.value;
    const data = await apiGet(`/api/v1/comments?view=${encodeURIComponent(view)}`);
    const canDelete = !!data.can_delete;
    tbodyEl.replaceChildren(
      ...(data.items.length
        ? data.items.map((item) => commentRow(item, { framework, canDelete }))
        : [node('tr', {}, node('td', { colspan: '4', class: 'small-muted' }, EMPTY[view]))]),
    );
    // Keep the navbar's comment count in step with the list.
    window.keenRefreshBell?.();
  } catch (err) {
    statusEl.className = 'alert alert-danger';
    statusEl.style.display = '';
    statusEl.textContent = `Failed to load comments: ${errorText(err)}`;
  }
}

tbodyEl.addEventListener('click', async (ev) => {
  const button = ev.target.closest?.('[data-delete-comment]');
  if (!button) return;
  ev.preventDefault();
  try {
    if (await deleteCommentThread(button.dataset.deleteComment)) {
      toast(statusEl, 'Comment thread deleted', 'success');
      await load();
    }
  } catch (err) {
    toast(statusEl, errorText(err), 'danger');
  }
});

document.getElementById('btnMarkAllRead').addEventListener('click', async (ev) => {
  const button = ev.currentTarget;
  button.disabled = true;
  try {
    await apiPost('/api/v1/comments/mark-all-seen', {});
    toast(statusEl, 'Every thread is marked as read', 'success');
    await load();
  } catch (err) {
    toast(statusEl, errorText(err), 'danger');
  } finally {
    button.disabled = false;
  }
});
document.getElementById('btnRefresh').addEventListener('click', load);
viewEl.addEventListener('change', load);

await load();
