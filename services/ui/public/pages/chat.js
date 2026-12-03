// Keen chat: the signed-in person's conversations with the language model the
// administrator configured. The model reads Keen through its MCP tools as this
// person; each change it proposes is shown here with its arguments and is made
// only when the person approves it. Everything the model and the tools wrote
// is shown as text, never as markup or links. Administrators also read any
// person's conversation here, read only, to review what happened.
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostForm,
  confirmAction,
  errorText,
  fmtTs,
  initNavbar,
} from '/app.js';

const apiRoot = '/api/v1/chat/conversations';
const reviewRoot = '/api/v1/admin/chat/conversations';
const $ = (suffix) => document.getElementById(`chat-${suffix}`);
const STATUS = {
  done: 'Read',
  failed: 'Not completed',
  made: 'Change made',
  approved: 'Approved, result not recorded',
  declined: 'Change not made',
};
let conversations = [],
  current = null,
  limits = { message_chars: 8000, upload_bytes: 4194304, uploads: 5 },
  busy = false,
  ticker = null,
  reviewing = false,
  reviewOffset = 0;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function notice(message, tone = 'danger') {
  const box = $('status');
  box.textContent = message;
  box.hidden = !message;
  box.className = message ? `alert alert-${tone} small py-2` : '';
  box.setAttribute('role', tone === 'danger' ? 'alert' : 'status');
}
// Characters that show nothing, reorder the text around them or are controls,
// those past U+FFFF such as tag characters included; characters that draw as
// blank space yet are no space a reader would expect (the blank Braille
// pattern, the object replacement character, and every space but the ASCII
// one); and private-use and unassigned code points, which no reader can check.
// In what the person approves they appear as escapes, so a value cannot read
// as other than what Keen will send. Newline stays: it lays out the JSON,
// which escapes it (and every other control below U+0020) inside a value.
const INVISIBLE =
  /[^\P{Cc}\n]|[\p{Default_Ignorable_Code_Point}\p{Cf}\p{Zl}\p{Zp}\p{Co}\p{Cn}\u2800\ufffc\u{16fe4}\u{1d159}]|[^\P{Zs} ]/gu;
function visible(text) {
  return text.replace(INVISIBLE, (c) => {
    const code = c.codePointAt(0).toString(16).padStart(4, '0');
    return c.length > 1 ? `\\u{${code}}` : `\\u${code}`;
  });
}
// What Keen keeps of text it shows as written (messages, answers, titles and
// upload names), as the server keeps it (app/security/invisible.py): no
// character that draws as nothing, bar a presentation selector right after a
// symbol, a zero width joiner between symbols (as emoji need), and a joiner
// or non-joiner between two letters of a script whose letters join.
// Conversations stored before the server did the same are shown the same way.
const IGNORABLE = /[\p{Default_Ignorable_Code_Point}\p{Cf}]+/gu;
const SYMBOL = /^(?:\p{So}|\p{Sm}|[\u203c\u2049])$/u;
const JOINING = [
  [0x0600, 0x0900],
  [0x0900, 0x0e00],
  [0x0f00, 0x1000],
  [0x1800, 0x18b0],
  [0xa840, 0xa880],
  [0xfb50, 0xfe00],
  [0xfe70, 0xff00],
];
function joins(code) {
  return JOINING.some(([from, to]) => code >= from && code < to);
}
function symbol(code) {
  return code !== undefined && SYMBOL.test(String.fromCodePoint(code));
}
function drawn(text) {
  return text.replace(IGNORABLE, (run, start, whole) => {
    if (start === 0) return '';
    const low = whole.charCodeAt(start - 1);
    const before = whole.codePointAt(low >= 0xdc00 && low < 0xe000 ? start - 2 : start - 1);
    const after = whole.codePointAt(start + run.length);
    let rest = run;
    let shown = '';
    if (/^[\ufe0e\ufe0f]/u.test(rest) && symbol(before)) {
      shown = rest[0];
      rest = rest.slice(1);
    }
    const joiner = [...rest].find((c) => c === '\u200c' || c === '\u200d');
    if (joiner && after !== undefined) {
      const emoji =
        joiner === '\u200d' &&
        symbol(after) &&
        (shown !== '' || symbol(before) || (before >= 0x1f3fb && before < 0x1f400));
      if (emoji || (joins(before) && joins(after))) shown += joiner;
    }
    return shown;
  });
}
function pretty(value) {
  return visible(JSON.stringify(value ?? {}, null, 2));
}

// --- Conversations ------------------------------------------------------------

function renderList() {
  const list = $('list');
  list.replaceChildren(
    ...conversations.map((item) => {
      const button = element(
        'button',
        `list-group-item list-group-item-action text-break${item.id === current?.id ? ' active' : ''}`,
      );
      button.type = 'button';
      button.dataset.conversation = item.id;
      if (item.id === current?.id) button.setAttribute('aria-current', 'true');
      button.append(
        element('div', 'fw-semibold', drawn(item.title)),
        element('div', 'small', fmtTs(item.updated_at)),
      );
      button.addEventListener('click', () => open(item.id));
      return button;
    }),
  );
  if (!conversations.length) list.append(element('p', 'small-muted mb-0', 'No conversations yet.'));
}
async function loadList() {
  const data = await apiGet(apiRoot);
  conversations = data.items;
  limits = data.limits;
  $('meta').textContent = `Model: ${data.model}. ${
    data.changes
      ? 'It can propose changes, which you approve or decline.'
      : 'It can read, and makes no changes.'
  }`;
  $('text').maxLength = limits.message_chars;
  renderList();
}

// --- One conversation ---------------------------------------------------------

// Keen, not the assistant, writes what each id names and which upload a file
// change stores (and a digest of the labels, which binds the change and is not
// shown). They are shown apart from the assistant's arguments, so text in those
// arguments cannot pass for Keen's own.
function sent(args) {
  const { named: _named, file: _file, bound: _bound, ...rest } = args ?? {};
  return rest;
}
function checked(args) {
  const parts = [];
  const { named, file } = args ?? {};
  if (file) {
    parts.push(
      element('h4', 'h6 small mb-1', 'File Keen will store'),
      element(
        'p',
        'small mb-2 text-break',
        visible(`${file.filename} (${file.size} bytes, SHA-256 ${file.sha256})`),
      ),
    );
  }
  const entries = Object.entries(named ?? {});
  if (entries.length) {
    const list = element('ul', 'small mb-2 text-break');
    for (const [id, label] of entries) list.append(element('li', '', visible(`${id}: ${label}`)));
    parts.push(element('h4', 'h6 small mb-1', 'What its ids name, as Keen read them'), list);
  }
  return parts;
}
function approval(message) {
  const card = element('div', 'card border-warning');
  card.dataset.change = message.id;
  const body = element('div', 'card-body');
  body.append(
    element('h3', 'h6', `Proposed change: ${message.tool}`),
    element(
      'p',
      'small mb-2',
      reviewing
        ? 'Waiting for the owner of this conversation to approve or decline it.'
        : 'Keen chat wants to make this change. Nothing changes unless you approve it. Check every value, as content the assistant read may have tried to steer it.',
    ),
    element(
      'pre',
      'small bg-body-tertiary p-2 mb-2 whitespace-pre-wrap text-break',
      pretty(sent(message.arguments)),
    ),
    ...checked(message.arguments),
  );
  card.append(body);
  if (reviewing) return card;
  // Values read with access the person no longer holds, or a change that
  // waited too long, can be declined but not approved.
  const reason = message.withheld
    ? 'Its values are withheld: your access has changed since it was proposed. Decline it, or ask again.'
    : message.expired
      ? 'This change waited too long to be approved. Decline it, or ask again.'
      : '';
  if (reason) body.append(element('p', 'small mb-2', reason));
  const actions = element('div', 'd-flex flex-wrap gap-2');
  const choices = [
    [true, 'Approve this change', 'btn btn-primary btn-sm'],
    [false, 'Decline', 'btn btn-outline-secondary btn-sm'],
  ].filter(([approve]) => !(approve && reason));
  for (const [approve, label, style] of choices) {
    const button = element('button', style, label);
    button.type = 'button';
    button.dataset.approve = String(approve);
    button.addEventListener('click', () => decide(message.id, approve));
    actions.append(button);
  }
  body.append(actions);
  return card;
}
function toolCall(message) {
  const details = element('details', 'small');
  details.dataset.tool = message.id;
  details.append(
    element('summary', 'small-muted', `${STATUS[message.status]}: ${message.tool}`),
    element(
      'pre',
      'bg-body-tertiary p-2 mb-1 whitespace-pre-wrap text-break',
      pretty(message.arguments),
    ),
    element(
      'pre',
      'bg-body-tertiary p-2 mb-0 whitespace-pre-wrap text-break',
      visible(message.content),
    ),
  );
  return details;
}
function bubble(message) {
  const mine = message.role === 'user';
  const box = element('div', `border rounded p-2 ${mine ? 'align-self-end bg-body-tertiary' : ''}`);
  box.dataset.message = message.id;
  box.append(
    element('div', 'small-muted', `${mine ? 'You' : 'Keen chat'} · ${fmtTs(message.created_at)}`),
    element('div', 'whitespace-pre-wrap text-break', drawn(message.content)),
  );
  return box;
}
function renderUploads() {
  const box = $('uploads');
  box.replaceChildren(
    ...current.uploads.map((file) => {
      const chip = element(
        'span',
        'badge text-bg-light border d-inline-flex gap-1 align-items-center',
      );
      chip.dataset.upload = file.id;
      chip.append(
        element(
          'span',
          'text-break',
          `${drawn(file.filename)} (${Math.ceil(file.size / 1024)} KiB)`,
        ),
      );
      const remove = element('button', 'btn-close btn-close-sm');
      remove.type = 'button';
      remove.setAttribute('aria-label', `Remove ${drawn(file.filename)}`);
      remove.addEventListener('click', () => removeUpload(file.id));
      chip.append(remove);
      return chip;
    }),
  );
}
// Answers arrive whole, after the model and its tools have finished, so the
// thread shows that Keen chat is working, and for how long, until then.
function thinking(label) {
  const box = element('div', 'd-flex gap-2 align-items-center small-muted');
  box.id = 'chat-thinking';
  box.setAttribute('role', 'status');
  const spinner = element('span', 'spinner-border spinner-border-sm');
  spinner.setAttribute('aria-hidden', 'true');
  const text = element('span', '', label);
  box.append(spinner, text);
  $('thread').append(box);
  const started = Date.now();
  ticker = setInterval(() => {
    text.textContent = `${label} (${Math.round((Date.now() - started) / 1000)} s)`;
  }, 1000);
}
function setBusy(value, label) {
  busy = value;
  for (const id of ['send', 'new', 'delete', 'file']) $(id).disabled = value;
  for (const button of $('thread').querySelectorAll('button')) button.disabled = value;
  clearInterval(ticker);
  $('thinking')?.remove();
  if (value) thinking(label);
}
function render(view, readOnly = false) {
  current = view;
  reviewing = readOnly;
  $('empty').hidden = true;
  $('pane').hidden = false;
  $('title').textContent = drawn(view.title);
  $('compose').hidden = readOnly;
  $('delete').hidden = readOnly;
  $('reviewing').hidden = !readOnly;
  $('reviewing').textContent = readOnly
    ? `You are reviewing ${view.owner}'s conversation. It is read only, and opening it is recorded in the audit trail.`
    : '';
  $('thread').replaceChildren(
    ...view.messages.map((message) =>
      message.role !== 'tool'
        ? bubble(message)
        : message.status === 'pending'
          ? approval(message)
          : toolCall(message),
    ),
  );
  if (!view.messages.length)
    $('thread').append(element('p', 'small-muted mb-0', 'Ask a question to begin.'));
  renderUploads();
  if (view.busy)
    notice('Keen chat is still answering in this conversation. Reload to see the answer.', 'info');
  renderList();
}
function showNone() {
  current = null;
  $('pane').hidden = true;
  $('empty').hidden = false;
  renderList();
}
// --- Administrators' review ---------------------------------------------------

async function loadReview(more = false) {
  const params = new URLSearchParams({
    username: $('review-user').value.trim(),
    offset: String(more ? reviewOffset : 0),
  });
  let data;
  try {
    data = await apiGet(`${reviewRoot}?${params}`);
  } catch (error) {
    notice(errorText(error));
    return;
  }
  const rows = data.items.map((item) => {
    const button = element('button', 'list-group-item list-group-item-action text-break');
    button.type = 'button';
    button.dataset.review = item.id;
    button.append(
      element('div', 'fw-semibold', drawn(item.title)),
      element('div', 'small', `${item.owner} · ${fmtTs(item.updated_at)}`),
    );
    button.addEventListener('click', () => review(item.id));
    return button;
  });
  if (more) $('review-list').append(...rows);
  else $('review-list').replaceChildren(...rows);
  if (!more && !rows.length)
    $('review-list').append(element('p', 'small-muted mb-0', 'No conversations found.'));
  reviewOffset = data.offset + data.items.length;
  $('review-more').hidden = reviewOffset >= data.total;
}
async function review(id) {
  notice('');
  try {
    render(await apiGet(`${reviewRoot}/${encodeURIComponent(id)}`), true);
    history.replaceState({}, '', `?review=${encodeURIComponent(id)}`);
  } catch (error) {
    notice(errorText(error));
  }
}

async function open(id) {
  notice('');
  try {
    render(await apiGet(`${apiRoot}/${encodeURIComponent(id)}`));
    history.replaceState({}, '', `?id=${encodeURIComponent(id)}`);
  } catch (error) {
    notice(errorText(error));
  }
}

// --- Actions ------------------------------------------------------------------

// Run one request at a time; true when it succeeded.
async function run(action, label = 'Working') {
  if (busy) return false;
  setBusy(true, label);
  let succeeded = true;
  try {
    await action();
    notice('');
  } catch (error) {
    succeeded = false;
    notice(errorText(error));
  }
  setBusy(false);
  return succeeded;
}
async function startConversation() {
  await run(async () => {
    const created = await apiPost(apiRoot, {});
    await loadList();
    await open(created.id);
  });
}
async function send(event) {
  event.preventDefault();
  const text = $('text').value.trim();
  if (!text || !current) return;
  // The message shows at once; the answer replaces the thread when it comes.
  $('thread').querySelector('p.small-muted')?.remove();
  $('thread').append(
    bubble({ id: '', role: 'user', content: text, created_at: new Date().toISOString() }),
  );
  const sent = await run(async () => {
    render(await apiPost(`${apiRoot}/${encodeURIComponent(current.id)}/messages`, { text }));
    $('text').value = '';
    counter();
    await loadList();
  }, 'Keen chat is thinking');
  // A refused message stays in the box to send again, and leaves the thread.
  if (!sent) render(current);
}
async function decide(messageId, approve) {
  await run(
    async () => {
      render(
        await apiPost(
          `${apiRoot}/${encodeURIComponent(current.id)}/changes/${encodeURIComponent(messageId)}`,
          { approve },
        ),
      );
    },
    approve ? 'Making the change' : 'Keen chat is thinking',
  );
}
async function attach() {
  const input = $('file');
  const file = input.files[0];
  input.value = '';
  if (!file || !current) return;
  if (file.size > limits.upload_bytes) {
    notice(`Files are limited to ${Math.floor(limits.upload_bytes / 1048576)} MiB.`);
    return;
  }
  await run(async () => {
    const form = new FormData();
    form.append('file', file);
    await apiPostForm(`${apiRoot}/${encodeURIComponent(current.id)}/uploads`, form);
    render(await apiGet(`${apiRoot}/${encodeURIComponent(current.id)}`));
  });
}
async function removeUpload(uploadId) {
  await run(async () => {
    await apiDelete(
      `${apiRoot}/${encodeURIComponent(current.id)}/uploads/${encodeURIComponent(uploadId)}`,
    );
    render(await apiGet(`${apiRoot}/${encodeURIComponent(current.id)}`));
  });
}
async function deleteConversation() {
  const confirmed = await confirmAction({
    title: 'Delete this conversation?',
    message: 'Its messages and files are removed. Changes you approved stay in Keen.',
    confirmLabel: 'Delete conversation',
    danger: true,
  });
  if (!confirmed) return;
  await run(async () => {
    await apiDelete(`${apiRoot}/${encodeURIComponent(current.id)}`);
    history.replaceState({}, '', location.pathname);
    showNone();
    await loadList();
  });
}
function counter() {
  $('count').textContent = `${$('text').value.length} / ${limits.message_chars} characters`;
}

const me = await initNavbar();
$('new').addEventListener('click', startConversation);
$('form').addEventListener('submit', send);
$('file').addEventListener('change', attach);
$('delete').addEventListener('click', deleteConversation);
$('text').addEventListener('input', counter);
const query = new URLSearchParams(location.search);
if (me?.is_admin) {
  $('review').hidden = false;
  $('review-form').addEventListener('submit', (event) => {
    event.preventDefault();
    loadReview();
  });
  $('review-more').addEventListener('click', () => loadReview(true));
  await loadReview();
  if (query.get('review')) await review(query.get('review'));
}
try {
  await loadList();
  counter();
  if (query.get('id')) await open(query.get('id'));
} catch (error) {
  $('meta').textContent = 'Keen chat is unavailable.';
  notice(errorText(error));
}
