import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const hostile = '<img src=x onerror=alert(1)>';
const LIMITS = { message_chars: 8000, upload_bytes: 4194304, uploads: 5 };

function conversation(id, overrides = {}) {
  return {
    id,
    title: `Conversation ${id}`,
    updated_at: '2026-11-30T01:00:00Z',
    busy: false,
    messages: [],
    uploads: [],
    model: 'm',
    changes: true,
    limits: LIMITS,
    ...overrides,
  };
}

// A stand-in for the chat API: conversations by id, and handlers a test can
// replace to answer a message, a change or an upload.
async function chat(t, { query = '', listFails = false, changes = true, ...options } = {}) {
  const state = {
    views: { c1: conversation('c1'), c2: conversation('c2', { title: hostile }) },
    order: ['c1', 'c2'],
    posts: [],
    deleted: [],
    answer: null,
    created: 0,
  };
  const ui = await page(t, 'chat', {
    me: { can_chat: true },
    query,
    get: async (url) => {
      if (url.pathname === '/api/v1/chat/conversations') {
        if (listFails) throw new Error('Keen chat is not enabled');
        return {
          items: state.order.map((id) => ({
            id,
            title: state.views[id].title,
            updated_at: state.views[id].updated_at,
          })),
          model: 'test-model',
          changes,
          limits: LIMITS,
        };
      }
      const id = url.pathname.split('/').pop();
      if (!state.views[id]) throw new Error('Conversation not found');
      return structuredClone(state.views[id]);
    },
    post: async (url, body) => {
      state.posts.push({ path: url.pathname, body });
      if (url.pathname === '/api/v1/chat/conversations') {
        const id = `n${++state.created}`;
        state.views[id] = conversation(id, { title: 'New conversation' });
        state.order.unshift(id);
        return { id, title: 'New conversation', updated_at: '2026-11-30T02:00:00Z' };
      }
      return state.answer(url, body);
    },
    remove: async (url) => {
      state.deleted.push(url.pathname);
      if (state.removeFails) throw new Error(state.removeFails);
      const parts = url.pathname.split('/');
      if (parts.includes('uploads')) {
        const id = parts[5];
        state.views[id].uploads = [];
      } else {
        state.order = state.order.filter((id) => id !== parts.pop());
      }
      return { ok: true };
    },
    ...options,
  });
  await settle(() => ui.el('chat-meta').textContent !== 'Loading conversations');
  return { ui, state };
}

const listed = (ui) => [...ui.el('chat-list').querySelectorAll('[data-conversation]')];

test('the page lists conversations, warns about hostile content and opens one', async (t) => {
  const { ui } = await chat(t);
  assert.equal(
    ui.el('chat-meta').textContent,
    'Model: test-model. It can propose changes, which you approve or decline.',
  );
  const warning = ui.el('chat-warning');
  assert.match(warning.textContent, /Review everything you give the assistant/);
  assert.match(warning.textContent, /never changes anything until you approve it/);
  assert.match(ui.el('chat-upload-note').textContent, /hidden instructions/);
  assert.equal(ui.el('chat-text').maxLength, 8000);
  assert.equal(ui.el('chat-count').textContent, '0 / 8000 characters');
  assert.deepEqual(
    listed(ui).map((b) => b.querySelector('.fw-semibold').textContent),
    ['Conversation c1', hostile],
  );
  assert.equal(ui.document.querySelector('img'), null);
  assert.equal(ui.el('chat-pane').hidden, true);

  listed(ui)[1].click();
  await settle(() => !ui.el('chat-pane').hidden);
  assert.equal(ui.el('chat-title').textContent, hostile);
  assert.equal(ui.window.location.search, '?id=c2');
  assert.equal(listed(ui)[1].getAttribute('aria-current'), 'true');
  assert.equal(ui.el('chat-thread').textContent, 'Ask a question to begin.');

  ui.el('chat-text').value = 'abc';
  ui.el('chat-text').dispatchEvent(new ui.window.Event('input'));
  assert.equal(ui.el('chat-count').textContent, '3 / 8000 characters');
});

test('a read-only chat says so, and a missing conversation is reported', async (t) => {
  const { ui } = await chat(t, { changes: false, query: '&id=gone' });
  assert.equal(
    ui.el('chat-meta').textContent,
    'Model: test-model. It can read, and makes no changes.',
  );
  await settle(() => !ui.el('chat-status').hidden);
  assert.equal(ui.el('chat-status').textContent, 'Conversation not found');
  assert.equal(ui.el('chat-pane').hidden, true);
});

test('an unavailable chat says so', async (t) => {
  const { ui } = await chat(t, { listFails: true });
  assert.equal(ui.el('chat-meta').textContent, 'Keen chat is unavailable.');
  assert.equal(ui.el('chat-status').textContent, 'Keen chat is not enabled');
});

test('a message shows at once, then the answer, the reads and a change to approve', async (t) => {
  const { ui, state } = await chat(t, { query: '&id=c1' });
  await settle(() => !ui.el('chat-pane').hidden);
  let release;
  state.answer = (url, body) =>
    new Promise((resolve) => {
      release = () =>
        resolve(
          conversation('c1', {
            title: 'List risks',
            messages: [
              { id: 'm1', role: 'user', content: body.text, created_at: 't1' },
              {
                id: 'm2',
                role: 'tool',
                tool: 'list_risks',
                arguments: { q: hostile },
                status: 'done',
                content: `{"items":["${hostile}"]}`,
                created_at: 't2',
              },
              {
                id: 'm3',
                role: 'tool',
                tool: 'create_record',
                arguments: { kind: 'risk', fields: { title: hostile } },
                status: 'pending',
                content: '',
                created_at: 't3',
              },
              { id: 'm4', role: 'assistant', content: `I proposed ${hostile}`, created_at: 't4' },
            ],
          }),
        );
    });
  ui.el('chat-text').value = '  List risks  ';
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('chat-thinking'));
  assert.match(ui.el('chat-thread').textContent, /You · .*List risks/);
  assert.match(ui.el('chat-thinking').textContent, /Keen chat is thinking/);
  assert.equal(ui.el('chat-send').disabled, true);
  assert.equal(ui.el('chat-new').disabled, true);
  await new Promise((r) => setTimeout(r, 1100));
  assert.match(ui.el('chat-thinking').textContent, /Keen chat is thinking \(1 s\)/);
  release();
  await settle(() => !ui.el('chat-thinking'));
  assert.deepEqual(JSON.parse(JSON.stringify(state.posts.at(-1))), {
    path: '/api/v1/chat/conversations/c1/messages',
    body: { text: 'List risks' },
  });
  assert.equal(ui.el('chat-text').value, '');
  assert.equal(ui.el('chat-send').disabled, false);
  assert.equal(ui.document.querySelector('img'), null);
  const read = ui.document.querySelector('[data-tool="m2"]');
  assert.equal(read.querySelector('summary').textContent, 'Read: list_risks');
  assert.match(read.textContent, /onerror/);
  const change = ui.document.querySelector('[data-change="m3"]');
  assert.equal(change.querySelector('h3').textContent, 'Proposed change: create_record');
  assert.match(change.textContent, /Nothing changes unless you approve it/);
  assert.deepEqual(JSON.parse(change.querySelector('pre').textContent), {
    kind: 'risk',
    fields: { title: hostile },
  });

  assert.match(ui.document.querySelector('[data-message="m4"]').textContent, /Keen chat · t4/);

  state.answer = (url, body) => {
    assert.equal(body.approve, true);
    assert.equal(url.pathname, '/api/v1/chat/conversations/c1/changes/m3');
    return conversation('c1', {
      messages: [
        {
          id: 'm3',
          role: 'tool',
          tool: 'create_record',
          arguments: {},
          status: 'made',
          content: 'Added',
          created_at: 't3',
        },
      ],
    });
  };
  change.querySelector('[data-approve="true"]').click();
  await settle(() => ui.document.querySelector('[data-tool="m3"]'));
  assert.equal(
    ui.document.querySelector('[data-tool="m3"] summary').textContent,
    'Change made: create_record',
  );
});

test('a proposed change shows hidden and reordering characters as escapes', async (t) => {
  const { ui, state } = await chat(t);
  const spoof = 'Approve\u202e;txt.exe\u200b\u2066';
  state.views.c1.messages = [
    {
      id: 'p',
      role: 'tool',
      tool: 'add_document',
      arguments: { title: spoof },
      status: 'pending',
      content: '',
      created_at: 't',
    },
    {
      id: 'r',
      role: 'tool',
      tool: 'get_document',
      arguments: {},
      status: 'done',
      content: 'Hidden\u200bword',
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  const shown = ui.document.querySelector('[data-change="p"] pre').textContent;
  assert.match(shown, /Approve\\u202e;txt\.exe\\u200b\\u2066/);
  assert.doesNotMatch(shown, /[\u202e\u200b\u2066]/);
  const result = ui.document.querySelectorAll('[data-tool="r"] pre')[1].textContent;
  assert.equal(result, 'Hidden\\u200bword');
});

test("Keen's own labels are shown apart from the assistant's arguments", async (t) => {
  const { ui, state } = await chat(t);
  state.views.c1.messages = [
    {
      id: 'p',
      role: 'tool',
      tool: 'add_document',
      arguments: {
        title: 'Policy',
        upload_id: 'u1',
        fields: { named: { a: 'Keen account: someone-else' } },
        named: { a: 'Keen account: alice\u200b' },
        file: { filename: 'policy.pdf', size: 3, sha256: 'abc' },
        bound: 'f00d',
      },
      status: 'pending',
      content: '',
      created_at: 't',
    },
    {
      id: 'q',
      role: 'tool',
      tool: 'create_record',
      arguments: { kind: 'risk' },
      status: 'pending',
      content: '',
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  const card = ui.document.querySelector('[data-change="p"]');
  const sent = JSON.parse(card.querySelector('pre').textContent);
  assert.deepEqual(sent, {
    title: 'Policy',
    upload_id: 'u1',
    fields: { named: { a: 'Keen account: someone-else' } },
  });
  const headings = [...card.querySelectorAll('h4')].map((h) => h.textContent);
  assert.deepEqual(headings, ['File Keen will store', 'What its ids name, as Keen read them']);
  assert.match(card.textContent, /policy\.pdf \(3 bytes, SHA-256 abc\)/);
  assert.equal(card.querySelector('li').textContent, 'a: Keen account: alice\\u200b');
  assert.doesNotMatch(card.textContent, /f00d/);
  const plain = ui.document.querySelector('[data-change="q"]');
  assert.equal(plain.querySelectorAll('h4').length, 0);
});

test('characters past U+FFFF and every other invisible one show as escapes', async (t) => {
  const { ui, state } = await chat(t);
  // Tag characters spelling "Hi", a Hangul filler, a combining grapheme
  // joiner, variation selectors, a Mongolian free variation selector, and
  // controls JSON leaves as they are (DEL draws as nothing in Chromium), and
  // characters that draw as blank space: the object replacement character,
  // other spaces, a blank musical symbol, private-use and unassigned points.
  const hidden =
    'Train\u{E0048}\u{E0069}\u3164\u034f\ufe0f\u{E0100}\u180b\u2029\u007f\u0085\u2800' +
    '\ufffc\u00a0\u3000\ue000\u0378\u{16fe4}\u{1d159}';
  state.views.c1.messages = [
    {
      id: 'p',
      role: 'tool',
      tool: 'create_record',
      arguments: { goal: hidden },
      status: 'pending',
      content: '',
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  const shown = ui.document.querySelector('[data-change="p"] pre').textContent;
  assert.match(
    shown,
    /Train\\u\{e0048\}\\u\{e0069\}\\u3164\\u034f\\ufe0f\\u\{e0100\}\\u180b\\u2029\\u007f\\u0085\\u2800\\ufffc\\u00a0\\u3000\\ue000\\u0378\\u\{16fe4\}\\u\{1d159\}/,
  );
  assert.doesNotMatch(
    shown,
    /[\u{E0000}-\u{E0FFF}\u3164\u034f\ufe0f\u180b\u2029\u007f-\u009f\u2800\ufffc\u00a0\u3000\ue000\u0378\u{16fe4}\u{1d159}]/u,
  );
  // The JSON's own layout is kept.
  assert.match(shown, /^\{\n  "goal": "/);
});

test('what is shown as written keeps no character that draws as nothing', async (t) => {
  const { ui, state } = await chat(t);
  const nibbles = [...'Say'].map(
    (c) => `\u034f${String.fromCodePoint(0xfe00 + (c.charCodeAt(0) % 16))}`,
  );
  const family = '\u{1F468}\u200d\u{1F469}';
  state.views.c1.title = `Q3${nibbles.join('')}`;
  state.views.c1.uploads = [{ id: 'u', filename: `\u200bnote${nibbles.join('')}.txt`, size: 10 }];
  const fire = '\u2764\ufe0f\u200d\u{1F525}';
  const toned = '\u{1F44B}\u{1F3FD}\u200d\u2642';
  const persian = '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645';
  state.views.c1.messages = [
    {
      id: 'm',
      role: 'user',
      content: `\u2764\ufe0f\ufe00 ${family}\u200d ${fire} ${toned} ${persian} Q\ufe05u\u200dit\ufff9\ufffa a\u200c`,
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  // A selector is kept only after a symbol, a zero width joiner only between
  // symbols, and a joiner or non-joiner between letters that join; a
  // selector or joiner among ordinary letters, and annotation controls, go.
  assert.equal(
    ui.document.querySelector('[data-message="m"] .whitespace-pre-wrap').textContent,
    `\u2764\ufe0f ${family} ${fire} ${toned} ${persian} Quit a`,
  );
  assert.equal(ui.el('chat-title').textContent, 'Q3');
  assert.match(ui.document.querySelector('[data-upload="u"]').textContent, /^note\.txt \(1 KiB\)$/);
});

test('a change whose values are withheld offers no approval', async (t) => {
  const { ui, state } = await chat(t);
  state.views.c1.messages = [
    {
      id: 'w',
      role: 'tool',
      tool: 'create_record',
      arguments: {},
      status: 'pending',
      withheld: true,
      content: 'Withheld',
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  const card = ui.document.querySelector('[data-change="w"]');
  assert.deepEqual(
    [...card.querySelectorAll('button')].map((b) => b.textContent),
    ['Decline'],
  );
  assert.match(card.textContent, /Its values are withheld/);
});

test('a change that waited too long can only be declined', async (t) => {
  const { ui, state } = await chat(t);
  state.views.c1.messages = [
    {
      id: 'x',
      role: 'tool',
      tool: 'create_record',
      arguments: { kind: 'objective' },
      status: 'pending',
      withheld: false,
      expired: true,
      content: '',
      created_at: 't',
    },
  ];
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  const card = ui.document.querySelector('[data-change="x"]');
  assert.deepEqual(
    [...card.querySelectorAll('button')].map((b) => b.textContent),
    ['Decline'],
  );
  assert.match(card.textContent, /waited too long/);
});

test('a declined change, a failed request and a busy conversation are shown', async (t) => {
  const { ui, state } = await chat(t);
  state.views.c1.messages = [
    {
      id: 'p',
      role: 'tool',
      tool: 'update_record',
      arguments: null,
      status: 'pending',
      content: '',
      created_at: 't',
    },
    {
      id: 'd',
      role: 'tool',
      tool: 'list_risks',
      arguments: null,
      status: 'done',
      content: 'None',
      created_at: 't',
    },
  ];
  state.views.c1.busy = true;
  listed(ui)[0].click();
  await settle(() => !ui.el('chat-pane').hidden);
  assert.match(ui.el('chat-status').textContent, /still answering/);
  assert.equal(ui.document.querySelector('[data-change="p"] pre').textContent, '{}');
  assert.equal(ui.document.querySelector('[data-tool="d"] pre').textContent, '{}');

  state.answer = async (url, body) => {
    assert.equal(body.approve, false);
    throw new Error('This change was already answered');
  };
  ui.document.querySelector('[data-approve="false"]').click();
  await settle(() => ui.el('chat-status').textContent === 'This change was already answered');

  // A refused message stays in the box and leaves the thread.
  state.answer = async () => {
    throw new Error('Keen chat is still answering in this conversation');
  };
  ui.el('chat-text').value = 'Again';
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('chat-status').textContent.startsWith('Keen chat is still answering'));
  assert.equal(ui.el('chat-text').value, 'Again');
  assert.equal(ui.document.querySelectorAll('[data-message]').length, 0);

  // A blank message sends nothing.
  const sent = state.posts.length;
  ui.el('chat-text').value = '   ';
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  assert.equal(state.posts.length, sent);
});

test('one request runs at a time', async (t) => {
  const { ui, state } = await chat(t, { query: '&id=c1' });
  await settle(() => !ui.el('chat-pane').hidden);
  let release;
  state.answer = () => new Promise((resolve) => (release = () => resolve(conversation('c1'))));
  ui.el('chat-text').value = 'First';
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  ui.el('chat-text').value = 'Second';
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  assert.equal(state.posts.length, 1);
  release();
  await settle(() => !ui.el('chat-thinking'));
});

test('new conversations start, files attach and are removed, and conversations are deleted', async (t) => {
  let decline = true;
  const { ui, state } = await chat(t, {
    confirm: (options) => {
      assert.equal(options.danger, true);
      return !decline;
    },
  });
  state.answer = () => {
    throw new Error('Unexpected');
  };
  // Without a conversation, a message and a file go nowhere.
  ui.el('chat-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));

  ui.el('chat-new').click();
  await settle(() => ui.el('chat-title').textContent === 'New conversation');
  assert.equal(state.order[0], 'n1');
  assert.equal(ui.window.location.search, '?id=n1');

  const file = (size, name = 'policy.md') =>
    Object.defineProperty(new File(['x'], name), 'size', { value: size });
  const choose = (chosen) => {
    Object.defineProperty(ui.el('chat-file'), 'files', { value: chosen, configurable: true });
    ui.el('chat-file').dispatchEvent(new ui.window.Event('change'));
  };
  choose([]);
  choose([file(LIMITS.upload_bytes + 1)]);
  assert.equal(ui.el('chat-status').textContent, 'Files are limited to 4 MiB.');

  const uploads = [];
  ui.calls.length = 0;
  state.answer = (url, body) => {
    uploads.push(url.pathname);
    assert.equal(body.get('file').name, hostile);
    state.views.n1.uploads = [
      { id: 'u1', filename: hostile, size: 2048, text: true, expires_at: 'x' },
    ];
    return { id: 'u1' };
  };
  choose([file(10, hostile)]);
  await settle(() => ui.document.querySelector('[data-upload="u1"]'));
  assert.deepEqual(uploads, ['/api/v1/chat/conversations/n1/uploads']);
  const chip = ui.document.querySelector('[data-upload="u1"]');
  assert.equal(chip.textContent, `${hostile} (2 KiB)`);
  assert.equal(chip.querySelector('button').getAttribute('aria-label'), `Remove ${hostile}`);
  chip.querySelector('button').click();
  await settle(() => !ui.document.querySelector('[data-upload]'));
  assert.equal(state.deleted.at(-1), '/api/v1/chat/conversations/n1/uploads/u1');

  ui.el('chat-delete').click();
  await settle(() => ui.confirmations.length === 1);
  assert.equal(ui.el('chat-pane').hidden, false);
  decline = false;
  state.removeFails = 'Wait for the answer before deleting this conversation';
  ui.el('chat-delete').click();
  await settle(() => ui.el('chat-status').textContent === state.removeFails);
  state.removeFails = null;
  ui.el('chat-delete').click();
  await settle(() => ui.el('chat-pane').hidden);
  assert.equal(state.deleted.at(-1), '/api/v1/chat/conversations/n1');
  assert.equal(ui.window.location.search, '');
  assert.deepEqual(state.order, ['c1', 'c2']);
  assert.equal(ui.el('chat-empty').hidden, false);
});

test('an empty list says so', async (t) => {
  const { ui, state } = await chat(t, {
    get: async () => ({ items: [], model: 'm', changes: false, limits: LIMITS }),
  });
  assert.equal(state.order.length, 2);
  assert.equal(ui.el('chat-list').textContent, 'No conversations yet.');
});

// --- Administrators' review ------------------------------------------------------

async function reviewer(t, { query = '', failList = false, failView = false } = {}) {
  const people = Array.from({ length: 3 }, (_, n) => ({
    id: `r${n}`,
    title: n ? `Chat ${n}` : hostile,
    owner: n ? `person${n}` : hostile,
    updated_at: '2026-11-30T03:00:00Z',
  }));
  const asked = [];
  const ui = await page(t, 'chat', {
    me: { is_admin: true, can_chat: true },
    query,
    get: async (url) => {
      if (url.pathname === '/api/v1/chat/conversations')
        return { items: [], model: 'm', changes: true, limits: LIMITS };
      if (url.pathname === '/api/v1/admin/chat/conversations') {
        asked.push(Object.fromEntries(url.searchParams));
        if (failList) throw new Error('Admin role required');
        const name = url.searchParams.get('username');
        const offset = Number(url.searchParams.get('offset'));
        const found = people.filter((item) => !name || item.owner.includes(name));
        return { items: found.slice(offset, offset + 2), total: found.length, offset, limit: 2 };
      }
      if (failView) throw new Error('Conversation not found');
      const id = url.pathname.split('/').pop();
      assert.equal(url.pathname, `/api/v1/admin/chat/conversations/${id}`);
      return conversation(id, {
        title: `Reviewed ${id}`,
        owner: hostile,
        messages: [
          { id: 'u', role: 'user', content: 'Add a risk', created_at: 't' },
          {
            id: 'p',
            role: 'tool',
            tool: 'create_record',
            arguments: { kind: 'risk' },
            status: 'pending',
            content: '',
            created_at: 't',
          },
          {
            id: 'a',
            role: 'tool',
            tool: 'create_record',
            arguments: {},
            status: 'approved',
            content: 'Approved, but Keen recorded no result',
            created_at: 't',
          },
        ],
      });
    },
  });
  await settle(() => ui.el('chat-meta').textContent !== 'Loading conversations');
  return { ui, asked };
}

test("administrators read anyone's conversation, read only", async (t) => {
  const { ui, asked } = await reviewer(t);
  assert.equal(ui.el('chat-review').hidden, false);
  const rows = () => [...ui.el('chat-review-list').querySelectorAll('[data-review]')];
  assert.equal(rows().length, 2);
  assert.equal(rows()[0].textContent, `${hostile}${hostile} · 2026-11-30T03:00:00Z`);
  assert.equal(ui.document.querySelector('img'), null);
  assert.equal(ui.el('chat-review-more').hidden, false);
  ui.el('chat-review-more').click();
  await settle(() => rows().length === 3);
  assert.equal(ui.el('chat-review-more').hidden, true);
  assert.deepEqual(
    asked.map((q) => q.offset),
    ['0', '2'],
  );

  rows()[1].click();
  await settle(() => !ui.el('chat-pane').hidden);
  assert.equal(ui.el('chat-title').textContent, 'Reviewed r1');
  assert.equal(ui.window.location.search, '?review=r1');
  assert.equal(ui.el('chat-compose').hidden, true);
  assert.equal(ui.el('chat-delete').hidden, true);
  assert.equal(
    ui.el('chat-reviewing').textContent,
    `You are reviewing ${hostile}'s conversation. It is read only, and opening it is recorded in the audit trail.`,
  );
  const card = ui.document.querySelector('[data-change="p"]');
  assert.equal(card.querySelectorAll('button').length, 0);
  assert.match(card.textContent, /Waiting for the owner/);
  assert.equal(
    ui.document.querySelector('[data-tool="a"] summary').textContent,
    'Approved, result not recorded: create_record',
  );

  ui.el('chat-review-user').value = ' person2 ';
  ui.el('chat-review-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => rows().length === 1);
  assert.equal(asked.at(-1).username, 'person2');
  ui.el('chat-review-user').value = 'nobody';
  ui.el('chat-review-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('chat-review-list').textContent === 'No conversations found.');
});

test('a review link opens the conversation, and refusals are reported', async (t) => {
  const linked = await reviewer(t, { query: '&review=r2' });
  await settle(() => !linked.ui.el('chat-pane').hidden);
  assert.equal(linked.ui.el('chat-title').textContent, 'Reviewed r2');

  const refused = await reviewer(t, { failList: true, failView: true, query: '&review=r9' });
  await settle(() => refused.ui.el('chat-status').textContent === 'Conversation not found');
  refused.ui
    .el('chat-review-form')
    .dispatchEvent(new refused.ui.window.Event('submit', { cancelable: true }));
  await settle(() => refused.ui.el('chat-status').textContent === 'Admin role required');
  assert.equal(refused.ui.el('chat-pane').hidden, true);
});
