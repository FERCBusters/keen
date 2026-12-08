// The design system's folder tree, as Keen's page tests see it.
//
// Page tests run against a stand-in for the design system, so this follows
// the contract of mountFolderTree in mosp-design-system
// (src/js/200-folder-tree.js): the same options and returned functions, the
// two views and the folders reachable from the top level as tree items
// (data-folder-key, data-folder-name), names written as text, and a click on
// an item opening it. The real tree, with its keyboard, in-place editing,
// dragging and Move dialog, has its own tests there; this lets a page test
// drive what the page handed to it (`window.mospFolderTrees`).
export function folderTreeStandIn(window) {
  const { document } = window;
  const trees = [];
  window.mospFolderTrees = trees;
  function mountFolderTree(options) {
    let folders = [];
    let selected = null;
    let items = new Map();
    let counts = { all: 0, unfiled: 0 };
    const moves = [];
    const byId = () => new Map(folders.map((folder) => [folder.id, folder]));
    const trail = (id) => {
      const map = byId();
      const out = [];
      const seen = new Set();
      let current = map.get(id);
      while (current && !seen.has(current.id)) {
        seen.add(current.id);
        out.unshift(current);
        current = map.get(current.parent_id);
      }
      return out;
    };
    const entry = (key, name, count) => {
      const li = document.createElement('li');
      li.setAttribute('role', 'treeitem');
      li.dataset.folderKey = key;
      li.setAttribute(
        'aria-selected',
        String((selected ?? 'all') === key || (selected === '' && key === 'unfiled')),
      );
      const label = document.createElement('span');
      label.dataset.folderName = key;
      label.textContent = name;
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = String(count);
      li.append(label, badge);
      return li;
    };
    function render() {
      const map = byId();
      const tree = document.createElement('ul');
      tree.setAttribute('role', 'tree');
      tree.append(
        entry('all', options.labels?.all ?? 'All items', counts.all),
        entry('unfiled', options.labels?.unfiled ?? 'Unfiled', counts.unfiled),
      );
      const visit = (folder, seen) => {
        if (seen.has(folder.id)) return;
        seen.add(folder.id);
        tree.append(entry(folder.id, folder.name, folder.count));
        for (const child of folders.filter((f) => f.parent_id === folder.id)) visit(child, seen);
      };
      const seen = new Set();
      for (const top of folders.filter((f) => !map.has(f.parent_id))) visit(top, seen);
      options.panel.replaceChildren(tree);
    }
    const api = {
      options,
      moves,
      items: () => items,
      counts: () => counts,
      async load() {
        folders = (await options.source.list()).map((folder) => ({
          ...folder,
          id: String(folder.id),
          parent_id: folder.parent_id ? String(folder.parent_id) : null,
        }));
        if (selected && !byId().has(selected)) selected = null;
        render();
      },
      select(view) {
        selected = view && !byId().has(view) ? null : view;
        render();
        options.onSelect?.(selected);
      },
      selected: () => selected,
      trail,
      pathOf: (id) => trail(id).map((folder) => folder.name),
      folders: () => folders,
      setItems(list) {
        items = new Map(list.map((item) => [item.id, item]));
      },
      setCounts(next) {
        counts = next;
        render();
      },
      attachItemRows(rows) {
        api.rows = rows;
      },
      moveItem(id) {
        moves.push(id);
      },
    };
    options.panel.addEventListener('click', (ev) => {
      const li = ev.target.closest('[role="treeitem"]');
      if (!li) return;
      const key = li.dataset.folderKey;
      api.select(key === 'all' ? null : key === 'unfiled' ? '' : key);
    });
    trees.push(api);
    return api;
  }
  return { mountFolderTree, FOLDER_ALL: null, FOLDER_UNFILED: '' };
}
