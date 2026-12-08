// The folder tree beside Policies & processes is the design system's
// mountFolderTree (its keyboard, in-place editing, dragging and Move dialog
// are tested there). These tests cover what Keen hands it and does with it:
// the folder and document endpoints, the counts, the documents each view
// lists, the path above the table, the Move action and who may arrange
// folders. The API answers as services/api/app/services/isms/documents.py
// does, and the register reloads after each change.
import test from 'node:test';
import assert from 'node:assert/strict';
import { documentRecord, register, settle } from './support/isms-register-fixture.mjs';

const hostile = '<img src=x onerror=alert(1)>';
const folder = (id, name, parent_id = null) => ({
  id,
  name,
  parent_id,
  created_at: '2026-03-01T09:00:00',
  updated_at: '2026-03-01T09:00:00',
});

// Governance › Policies › Standards, and People beside Governance.
const tree = () => [
  folder('f1', 'Governance'),
  folder('f2', 'Policies', 'f1'),
  folder('f3', 'Standards', 'f2'),
  folder('f4', 'People'),
];
const docs = () => [
  documentRecord('d1', 'Access policy', { folder_id: 'f2' }),
  documentRecord('d2', 'Backup process', { folder_id: null }),
  documentRecord('d3', `${hostile}Screening`, { folder_id: 'f4' }),
];

async function panel(t, { me, folders = tree(), documents = docs(), confirm } = {}) {
  const db = { folders: structuredClone(folders) };
  const records = { documents: structuredClone(documents) };
  const counted = () =>
    db.folders.map((f) => ({
      ...f,
      document_count: records.documents.filter((d) => d.folder_id === f.id).length,
    }));
  const ui = await register(t, {
    tab: 'documents',
    me,
    confirm,
    records,
    get: (u) => (u.pathname === '/api/v1/isms/document-folders' ? counted() : undefined),
    respond: (method, u, body) => {
      const path = u.pathname;
      if (path === '/api/v1/isms/document-folders' && method === 'POST') {
        const made = folder(`f${db.folders.length + 10}`, body.name, body.parent_id);
        db.folders.push(made);
        return { ...made, document_count: 0 };
      }
      if (path.startsWith('/api/v1/isms/document-folders/')) {
        const id = path.split('/').pop();
        if (method === 'DELETE') {
          db.folders = db.folders.filter((f) => f.id !== id);
          return { ok: true };
        }
        Object.assign(
          db.folders.find((f) => f.id === id),
          body,
        );
        return { id, ...body };
      }
      if (path.startsWith('/api/v1/isms/documents/') && method === 'PATCH') {
        records.documents.find((d) => d.id === path.split('/').pop()).folder_id = body.folder_id;
        return { ok: true };
      }
      return undefined;
    },
  });
  await settle(() => ui.el('documentsRows').querySelector('[data-isms-row="document"]'));
  // The folder choices are filled once the folders have loaded.
  await settle(() => ui.el('docFolder').options.length === db.folders.length + 1);
  const folderTree = ui.window.mospFolderTrees.at(-1);
  const item = (key) => ui.el('docFolderPanel').querySelector(`[data-folder-key="${key}"]`);
  const shown = () =>
    [...ui.el('documentsRows').querySelectorAll('[data-isms-row="document"]')].map(
      (tr) => tr.querySelector('a').textContent,
    );
  const crumbs = () =>
    [...ui.el('docFolderPath').querySelectorAll('li')].map((li) => li.textContent);
  return { ui, db, records, folderTree, item, shown, crumbs };
}

test('Keen hands the tree its folders with their document counts, and the counts of each view', async (t) => {
  const p = await panel(t, { folders: [...tree(), folder('f9', hostile, 'gone')] });
  const { options } = p.folderTree;
  assert.equal(options.canManage, true);
  assert.equal(options.panel, p.ui.el('docFolderPanel'));
  assert.equal(options.labels.tree, 'Document folders');
  assert.equal(options.labels.all, 'All documents');
  assert.deepEqual(
    p.folderTree.folders().map((f) => [f.id, f.count]),
    [
      ['f1', 0],
      ['f2', 1],
      ['f3', 0],
      ['f4', 1],
      ['f9', 0],
    ],
  );
  assert.deepEqual({ ...p.folderTree.counts() }, { all: 3, unfiled: 1 });
  // The tree is told each document by its title and folder, for moves.
  assert.deepEqual(
    [...p.folderTree.items().values()].map((d) => [d.id, d.name, d.folder_id]),
    [
      ['d1', 'Access policy', 'f2'],
      ['d2', 'Backup process', null],
      ['d3', `${hostile}Screening`, 'f4'],
    ],
  );
  // Managers drag document rows and move documents from their actions.
  assert.equal(p.folderTree.rows, p.ui.el('documentsRows'));
  const row = p.ui.el('documentsRows').querySelector('[data-folder-item="d1"]');
  assert.equal(row.getAttribute('draggable'), 'true');
  assert.ok(p.ui.el('documentsRows').querySelector('[data-doc-move="d1"]'));
  assert.match(p.ui.el('docFolderHint').textContent, /Drag documents and folders/);
  // In All documents each filed document shows where it is filed, as text.
  assert.match(row.textContent, /Governance › Policies/);
  assert.equal(p.ui.el('documentsRows').querySelector('img'), null);
  assert.equal(p.ui.el('docFolderPanel').querySelector('img'), null);
});

test('choosing a folder lists what is filed in it, and the path above the table opens folders', async (t) => {
  const p = await panel(t);
  p.item('f2').click();
  assert.deepEqual(p.shown(), ['Access policy']);
  assert.deepEqual(p.crumbs(), ['All documents', 'Governance', 'Policies']);
  assert.equal(p.ui.el('docFolderPath').querySelector('[aria-current]').textContent, 'Policies');
  // The path opens a folder further up.
  p.ui.el('docFolderPath').querySelectorAll('button')[1].click();
  assert.equal(p.folderTree.selected(), 'f1');
  assert.equal(p.ui.el('documentsRows').textContent.includes('No documents are filed here.'), true);
  p.item('unfiled').click();
  assert.deepEqual(p.shown(), ['Backup process']);
  assert.deepEqual(p.crumbs(), ['All documents', 'Unfiled']);
  p.ui.el('docFolderPath').querySelector('button').click();
  assert.equal(p.shown().length, 3);
});

test('folders are created, renamed, moved and deleted through the document-folder endpoints', async (t) => {
  const p = await panel(t);
  const { source } = p.folderTree.options;
  await source.create({ name: 'Records', parent_id: 'f1' });
  await source.update(p.folderTree.folders()[3], { name: 'Personnel', parent_id: null });
  await source.remove({ id: 'f3', name: 'Standards' });
  assert.deepEqual(p.ui.writes(), [
    {
      method: 'POST',
      url: '/api/v1/isms/document-folders',
      body: { name: 'Records', parent_id: 'f1' },
    },
    {
      method: 'PATCH',
      url: '/api/v1/isms/document-folders/f4',
      body: { name: 'Personnel', parent_id: null },
    },
    { method: 'DELETE', url: '/api/v1/isms/document-folders/f3', body: null },
  ]);
  // After a change the folder choices and the documents reload.
  await p.folderTree.options.onChange();
  await p.folderTree.load();
  await settle(() =>
    [...p.ui.el('docFolder').options].some((o) => o.textContent === 'Governance / Records'),
  );
  assert.deepEqual(
    [...p.ui.el('docFolder').options].map((o) => o.textContent),
    ['Unfiled', 'Governance', 'Governance / Policies', 'Governance / Records', 'Personnel'],
  );
});

test('a document is filed through its framework-scoped endpoint, and the Move button opens the dialog', async (t) => {
  const p = await panel(t);
  const { source } = p.folderTree.options;
  await source.file({ id: 'd2', name: 'Backup process', folder_id: null }, 'f3');
  await source.file({ id: 'd1', name: 'Access policy', folder_id: 'f2' }, null);
  assert.deepEqual(p.ui.writes(), [
    { method: 'PATCH', url: '/api/v1/isms/documents/d2?framework=A', body: { folder_id: 'f3' } },
    { method: 'PATCH', url: '/api/v1/isms/documents/d1?framework=A', body: { folder_id: null } },
  ]);
  p.ui.el('documentsRows').querySelector('[data-doc-move="d2"]').click();
  await settle(() => p.folderTree.moves.length === 1);
  assert.deepEqual(p.folderTree.moves, ['d2']);
});

test('the tree asks through the shared dialog, and reports through the status line', async (t) => {
  const asked = [];
  const p = await panel(t, {
    confirm: (options) => {
      asked.push(options);
      return true;
    },
  });
  const { options } = p.folderTree;
  assert.equal(
    options.removeMessage({ name: hostile }),
    `Delete the folder “${hostile}”? Only an empty folder can be deleted; move its documents and folders out first.`,
  );
  assert.equal(
    await options.confirm({ title: 'Delete folder', message: 'Sure?', danger: true }),
    true,
  );
  assert.equal(asked[0].message, 'Sure?');
  options.notify('Folder “People” deleted.', 'success');
  assert.equal(p.ui.el('status').textContent, 'Folder “People” deleted.');
  options.notify('Could not delete the folder: Folder is not empty', 'danger');
  assert.equal(p.ui.el('status').dataset.alert, 'danger');
  assert.equal(options.errorText(new Error('Unknown folder')), 'Unknown folder');
});

test('a folder deleted in another session closes, and the table returns to All documents', async (t) => {
  const p = await panel(t);
  p.item('f4').click();
  assert.deepEqual(p.shown(), [`${hostile}Screening`]);
  p.records.documents[2].folder_id = null;
  p.db.folders = p.db.folders.filter((f) => f.id !== 'f4');
  await p.folderTree.load();
  await p.folderTree.options.onChange();
  p.folderTree.select(p.folderTree.selected());
  await settle(() => p.shown().length === 3);
  assert.equal(p.folderTree.selected(), null);
});

test('readers explore the tree without arranging folders or moving documents', async (t) => {
  const p = await panel(t, { me: { can_view_isms: true } });
  assert.equal(p.folderTree.options.canManage, false);
  assert.equal(p.folderTree.rows, undefined);
  assert.equal(p.ui.el('documentsRows').querySelector('[data-folder-item]'), null);
  assert.equal(p.ui.el('documentsRows').querySelector('[data-doc-move]'), null);
  assert.match(
    p.ui.el('docFolderHint').textContent,
    /^Choose a folder to see what is filed in it\.$/,
  );
  p.item('f4').click();
  assert.deepEqual(p.shown(), [`${hostile}Screening`]);
});
