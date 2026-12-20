import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';

const plain = (v) => JSON.parse(JSON.stringify(v));

function selection(overrides = {}) {
  return {
    items: [
      {
        slug: 'A',
        name: 'Alpha',
        enabled: true,
        allowed: true,
        version: '2022',
        description: 'Desc',
        upstream_url: 'https://a.example',
      },
      { slug: 'B', name: 'Beta', enabled: false, allowed: true },
      { slug: 'C', name: '<b>Gamma</b>', enabled: false, allowed: false },
    ],
    default: 'A',
    version: 3,
    environment_restricted: true,
    unknown_environment_slugs: ['zz'],
    ...overrides,
  };
}

const nodesA = [
  { kind: 'clause', ref: '4', title: 'Context', sort_order: 0, in_scope: true },
  { kind: 'clause', ref: '4.10', title: 'Later', parent_ref: '4', sort_order: 0, in_scope: true },
  { kind: 'clause', ref: '4.2', title: 'Earlier', parent_ref: '4', sort_order: 0, in_scope: true },
  {
    id: 'id-a5',
    kind: 'annex_control',
    ref: 'A.5',
    title: 'Policies',
    in_scope: true,
    justification: 'Best Practice',
  },
  {
    id: 'id-a51',
    kind: 'annex_control',
    ref: 'A.5.1',
    title: '<img src=x>Policy',
    parent_ref: 'A.5',
    clause_refs: ['4.2'],
    in_scope: false,
    exclusion_reason: 'Handled by the parent policy',
    sort_order: 2,
    description: 'D',
    upstream_url: 'https://u.example',
  },
  // A corrupt cycle must not hang the tree renderer.
  { kind: 'custom', ref: 'X', title: 'Loop X', parent_ref: 'Y' },
  { kind: 'custom', ref: 'Y', title: 'Loop Y', parent_ref: 'X' },
];

async function editor(t, options = {}) {
  const state = {
    selection: options.selection || selection(),
    nodes: { A: structuredClone([...nodesA, ...(options.extraNodes || [])]), B: [] },
    put: [],
    posted: [],
    removed: [],
    // Cross-framework links into each control, by control id.
    links: structuredClone(options.links || {}),
    sourceRequests: [],
  };
  const ui = await page(t, 'framework-editor', {
    htmlName: 'admin',
    query: options.query,
    globals: options.globals,
    confirm: options.confirm,
    get: async (u) => {
      if (u.pathname === '/api/v1/admin/framework-selection') {
        if (options.fail) throw new Error('Selection offline');
        return structuredClone(state.selection);
      }
      const m = u.pathname.match(/^\/api\/v1\/admin\/frameworks\/([^/]+)\/nodes$/);
      if (m && options.nodesFail?.includes(decodeURIComponent(m[1])))
        throw new Error('Nodes offline');
      if (m) return { items: structuredClone(state.nodes[decodeURIComponent(m[1])] || []) };
      const links = u.pathname.match(/^\/api\/v1\/controls\/([^/]+)\/cross-framework$/);
      if (links) {
        await options.linksGate?.(decodeURIComponent(links[1]));
        if (options.linksFail) throw new Error('Links offline');
        return { items: structuredClone(state.links[decodeURIComponent(links[1])] || []) };
      }
      if (u.pathname === '/api/v1/controls') {
        state.sourceRequests.push(u.searchParams.get('framework'));
        await options.sourceGate;
        if (options.sourceFail) throw new Error('Catalogue offline');
        return {
          items: [
            { id: 'b7', ref: 'B7', title: '<b>Backups</b>', type: 'control' },
            { id: 'b8', ref: 'B8', title: '', type: 'control' },
          ],
        };
      }
      throw new Error('Unexpected GET ' + u);
    },
    put: async (u, b) => {
      state.put.push({ path: u.pathname, body: plain(b) });
      if (options.putFail) throw new Error('Node rejected');
      if (u.pathname === '/api/v1/admin/framework-selection') {
        state.selection = {
          ...state.selection,
          version: 4,
          default: b.default,
          items: state.selection.items.map((i) => ({ ...i, enabled: b.enabled.includes(i.slug) })),
        };
        return structuredClone(state.selection);
      }
      const existing = state.nodes.A.findIndex((n) => n.kind === b.kind && n.ref === b.ref);
      if (existing >= 0) state.nodes.A[existing] = b;
      else state.nodes.A.push(b);
      return b;
    },
    post: async (u, b) => {
      state.posted.push({ path: u.pathname, body: plain(b) });
      const links = u.pathname.match(/^\/api\/v1\/controls\/([^/]+)\/cross-framework$/);
      if (links) {
        if (options.linkFail) throw new Error('Link refused');
        const target = decodeURIComponent(links[1]);
        state.links[target] = [
          ...(state.links[target] || []),
          {
            id: `x-${b.source_control_id}`,
            source_control_id: b.source_control_id,
            source_framework: 'B',
            source_framework_name: 'Beta',
            source_ref: 'B7',
            source_title: 'Backups',
            rationale: b.rationale,
          },
        ];
        return {};
      }
      state.selection.items.push({ slug: b.slug, name: b.name, enabled: false, allowed: true });
      state.nodes[b.slug] = [];
      return b;
    },
    remove: async (u) => {
      state.removed.push(u.pathname);
      const link = u.pathname.match(/^\/api\/v1\/controls\/([^/]+)\/cross-framework\/([^/]+)$/);
      if (link) {
        if (options.unlinkFail) throw new Error('Unlink refused');
        const target = decodeURIComponent(link[1]);
        state.links[target] = state.links[target].filter(
          (item) => item.id !== decodeURIComponent(link[2]),
        );
        return null;
      }
      if (options.deleteFail) throw new Error('Node has children');
      state.nodes.A = state.nodes.A.filter(
        (n) => !(n.kind === 'annex_control' && n.ref === 'A.5.1'),
      );
      return { ok: true };
    },
  });
  const $ = (id) => ui.el('fe-' + id);
  await settle(
    () =>
      options.ready?.($) ||
      $('tree').children.length ||
      $('message').textContent ||
      ($('slug').value && !state.nodes[$('slug').value]?.length),
  );
  return { ui, state, $ };
}

test('the framework editor lists frameworks and renders the node hierarchy in order', async (t) => {
  const { ui, $ } = await editor(t);
  assert.deepEqual(
    [...$('frameworks').options].map((o) => o.textContent),
    ['Alpha (A)', 'Beta (B)', '<b>Gamma</b> (C)'],
  );
  assert.equal($('slug').value, 'A');
  assert.equal($('version').value, '2022');
  assert.equal($('url').value, 'https://a.example');
  const rows = [...$('tree').children].map((b) => b.textContent);
  // Children follow their parent, ordered numerically by reference.
  assert.deepEqual(rows.slice(0, 5), [
    '4  Context · clause',
    '4.2  Earlier · clause',
    '4.10  Later · clause',
    'A.5  Policies · annex_control',
    'A.5.1  <img src=x>Policy · annex_control',
  ]);
  assert.equal($('tree').querySelector('img'), null);
  assert.ok(rows.includes('X  Loop X · custom') && rows.includes('Y  Loop Y · custom'));
  assert.equal($('tree').children[1].style.paddingLeft, '30px');
  $('search').value = 'policy';
  $('search').dispatchEvent(new ui.window.Event('input'));
});

test('organisation framework selection respects environment restrictions and saves the version', async (t) => {
  const { ui, state, $ } = await editor(t);
  const boxes = [...$('organisation-frameworks').querySelectorAll('input')];
  assert.deepEqual(
    boxes.map((b) => [b.value, b.checked, b.disabled]),
    [
      ['A', true, false],
      ['B', false, false],
      ['C', false, true],
    ],
  );
  assert.match($('organisation-frameworks').textContent, /<b>Gamma<\/b> · excluded by environment/);
  assert.equal($('organisation-frameworks').querySelector('b'), null);
  assert.equal(
    $('organisation-note').textContent,
    'KEEN_ENABLED_FRAMEWORKS limits the available choices. Unknown environment slugs: zz',
  );
  assert.deepEqual(
    [...$('organisation-default').options].map((o) => o.value),
    ['A'],
  );

  $('select-all').click();
  assert.deepEqual(
    boxes.map((b) => b.checked),
    [true, true, false],
  );
  assert.deepEqual(
    [...$('organisation-default').options].map((o) => o.value),
    ['A', 'B'],
  );
  assert.equal($('organisation-default').value, 'A');
  $('organisation-default').value = 'B';
  $('save-selection').click();
  await settle(() => /Organisation selection saved/.test($('organisation-note').textContent));
  assert.deepEqual(state.put[0], {
    path: '/api/v1/admin/framework-selection',
    body: { enabled: ['A', 'B'], default: 'B', version: 3 },
  });
  // The saved catalogue's version is used for the next save.
  $('save-selection').click();
  await settle(() => state.put.length === 2);
  assert.equal(state.put[1].body.version, 4);
  await settle(() => $('save-selection').disabled === false);
  assert.equal(ui.window.mospFrameworkDefault, 'B');
});

test('saving an empty organisation selection is refused locally', async (t) => {
  const { ui, state, $ } = await editor(t, {
    selection: selection({ environment_restricted: false, unknown_environment_slugs: [] }),
  });
  assert.equal(
    $('organisation-note').textContent,
    'Choose at least one framework. Saving also updates the navigation.',
  );
  $('deselect-all').click();
  assert.equal($('organisation-default').disabled, true);
  assert.match($('organisation-note').textContent, /All frameworks deselected/);
  $('save-selection').click();
  await settle(() => $('organisation-note').textContent === 'Choose at least one framework.');
  assert.equal(state.put.length, 0);
});

test('selecting a node fills the editor and saving sends the full node definition', async (t) => {
  const { ui, state, $ } = await editor(t);
  const child = [...$('tree').children].find((b) => b.textContent.startsWith('A.5.1'));
  child.click();
  assert.equal($('kind').value, 'annex_control');
  assert.equal($('ref').value, 'A.5.1');
  assert.equal($('parent').value, 'A.5');
  assert.equal($('scope').checked, false);
  assert.equal($('sort').value, '2');
  // A node cannot be its own parent; clause choices are offered for controls.
  assert.ok(![...$('parent').options].some((o) => o.value === 'A.5.1'));
  assert.deepEqual(
    [...$('clauses').selectedOptions].map((o) => o.value),
    ['4.2'],
  );
  assert.equal($('clauses').disabled, false);
  // Selections set on the listed clauses redraw the shared picker.
  assert.equal(ui.pickers.refreshed.at(-1), 'fe-clauses');
  $('title').value = 'Information security policy';
  for (const o of $('clauses').options) o.selected = o.value === '4' || o.value === '4.10';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.deepEqual(state.put[0], {
    path: '/api/v1/admin/frameworks/A/nodes/annex_control/A.5.1',
    body: {
      kind: 'annex_control',
      ref: 'A.5.1',
      title: 'Information security policy',
      description: 'D',
      upstream_url: 'https://u.example',
      parent_ref: 'A.5',
      clause_refs: ['4', '4.10'],
      in_scope: false,
      sort_order: 2,
      justification: null,
      exclusion_reason: 'Handled by the parent policy',
    },
  });
  // The saved node stays selected after reloading.
  assert.equal($('title').value, 'Information security policy');
});

test('nodes in catalogue-specific categories can be edited and saved', async (t) => {
  // Seeded catalogues use categories beyond the editor defaults, such as these.
  const extraNodes = [
    { kind: 'trust_framework_control', ref: 'CC1', title: 'Control environment', in_scope: true },
    {
      kind: 'trust_framework_control',
      ref: 'CC1.1',
      title: 'Integrity and ethics',
      parent_ref: 'CC1',
      in_scope: true,
    },
  ];
  const { state, $ } = await editor(t, { extraNodes });
  [...$('tree').children].find((b) => b.textContent.startsWith('CC1.1')).click();
  assert.equal($('kind').value, 'trust_framework_control');
  assert.equal($('parent').value, 'CC1');
  assert.deepEqual(
    [...$('parent').options].map((o) => o.value),
    ['', 'CC1'],
  );
  $('title').value = 'Integrity and ethical values';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.equal(state.put[0].path, '/api/v1/admin/frameworks/A/nodes/trust_framework_control/CC1.1');
  assert.equal(state.put[0].body.kind, 'trust_framework_control');
  assert.equal(state.put[0].body.parent_ref, 'CC1');
  // Switching to a default category still works, and the added category stays available.
  [...$('tree').children].find((b) => b.textContent.startsWith('A.5.1')).click();
  assert.equal($('kind').value, 'annex_control');
  [...$('tree').children].find((b) => b.textContent.startsWith('CC1 ')).click();
  assert.equal($('kind').value, 'trust_framework_control');
  assert.equal(
    [...$('kind').options].filter((o) => o.value === 'trust_framework_control').length,
    1,
  );
});

test('node references are stable and required fields are validated', async (t) => {
  const { ui, state, $ } = await editor(t);
  $('save-node').click();
  await settle(() => $('message').textContent === 'Reference and title are required');
  [...$('tree').children][0].click();
  assert.equal($('clauses').disabled, true);
  $('ref').value = '5';
  $('save-node').click();
  await settle(
    () => $('message').textContent === 'Create a new node to change its reference or category',
  );
  assert.equal(state.put.length, 0);
  // New nodes start blank with default scope and ordering.
  $('new').click();
  assert.equal($('ref').value, '');
  assert.equal($('sort').value, '0');
  assert.equal($('scope').checked, true);
  $('kind').value = 'clause';
  $('kind').dispatchEvent(new ui.window.Event('change'));
  assert.deepEqual(
    [...$('parent').options].map((o) => o.value),
    ['', '4', '4.10', '4.2'],
  );
  $('ref').value = '5';
  $('title').value = 'Leadership';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.equal(state.put[0].path, '/api/v1/admin/frameworks/A/nodes/clause/5');
  assert.equal(state.put[0].body.parent_ref, null);
});

test('node deletion confirms and reports server refusals', async (t) => {
  const prompts = [];
  const { ui, state, $ } = await editor(t, {
    confirm: (options) => (prompts.push(options), true),
  });
  $('delete-node').click();
  assert.equal(prompts.length, 0);
  [...$('tree').children].find((b) => b.textContent.startsWith('A.5.1')).click();
  $('delete-node').click();
  await settle(() => $('message').textContent === 'Node deleted');
  assert.deepEqual(state.removed, ['/api/v1/admin/frameworks/A/nodes/annex_control/A.5.1']);
  assert.equal(prompts[0].title, 'Delete annex_control A.5.1');

  const refused = await editor(t, { deleteFail: true });
  [...refused.$('tree').children][0].click();
  refused.$('delete-node').click();
  await settle(() => refused.$('message').textContent === 'Node has children');
});

test('frameworks are created through New framework and existing slugs cannot be renamed', async (t) => {
  const { ui, state, $ } = await editor(t);
  $('slug').value = 'A2';
  $('save-framework').click();
  await settle(
    () => $('message').textContent === 'Framework slugs cannot be renamed; use New framework',
  );
  $('new-framework').click();
  assert.equal($('slug').value, '');
  assert.match($('message').textContent, /Enter a new slug/);
  $('save-framework').click();
  await settle(() => $('message').textContent === 'A framework slug is required');
  $('slug').value = ' NEW ';
  $('name').value = 'New framework';
  $('save-framework').click();
  await settle(() => $('message').textContent === 'Framework saved');
  assert.deepEqual(state.posted[0].body, {
    slug: 'NEW',
    name: 'New framework',
    version: '',
    description: '',
    upstream_url: '',
  });
  assert.equal($('frameworks').value, 'NEW');
  assert.equal($('tree').children.length, 0);
});

test('changing framework loads its nodes and load failures are reported', async (t) => {
  const { ui, $ } = await editor(t);
  $('frameworks').value = 'B';
  $('frameworks').dispatchEvent(new ui.window.Event('change'));
  await settle(() => $('slug').value === 'B' && $('tree').children.length === 0);
  const failed = await editor(t, { fail: true });
  assert.equal(failed.$('message').textContent, 'Selection offline');
  const putFail = await editor(t, { putFail: true });
  putFail.$('ref').value = 'Z';
  putFail.$('title').value = 'Z';
  putFail.$('save-node').click();
  await settle(() => putFail.$('message').textContent === 'Node rejected');
  putFail.$('save-selection').click();
  await settle(() => putFail.$('organisation-note').textContent === 'Node rejected');
});

test('the node being edited is marked in the tree and brought into view after a save', async (t) => {
  const { ui, $ } = await editor(t);
  const scrolled = [];
  ui.window.HTMLElement.prototype.scrollIntoView = function (options) {
    scrolled.push([this.dataset.nodeKey, plain(options)]);
  };
  const rows = () => [...$('tree').children];
  const marked = () =>
    rows()
      .filter((row) => row.classList.contains('framework-section-row-selected'))
      .map((row) => [
        row.textContent.split('  ')[0],
        row.classList.contains('active'),
        row.getAttribute('aria-current'),
      ]);
  assert.deepEqual(marked(), []);
  assert.equal($('prev-node').disabled, true);
  assert.equal($('next-node').disabled, true);

  rows()
    .find((row) => row.textContent.startsWith('A.5.1'))
    .click();
  assert.deepEqual(marked(), [['A.5.1', true, 'true']]);
  // A row the user clicked is already in view.
  assert.deepEqual(scrolled, []);

  // Saving reloads the tree; the saved node stays marked and scrolls into view.
  $('title').value = 'Renamed';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.deepEqual(marked(), [['A.5.1', true, 'true']]);
  assert.deepEqual(scrolled, [['annex_control\0A.5.1', { block: 'nearest' }]]);

  // A search that hides the node leaves nothing marked; showing it again marks it.
  $('search').value = 'context';
  $('search').dispatchEvent(new ui.window.Event('input'));
  assert.deepEqual(marked(), []);
  $('search').value = '';
  $('search').dispatchEvent(new ui.window.Event('input'));
  assert.deepEqual(marked(), [['A.5.1', true, 'true']]);

  // New node clears the mark.
  $('new').click();
  assert.deepEqual(marked(), []);
});

test('Previous and Next move through the tree in its displayed order', async (t) => {
  const { ui, $ } = await editor(t);
  const scrolled = [];
  ui.window.HTMLElement.prototype.scrollIntoView = function () {
    scrolled.push(this.dataset.nodeKey);
  };
  const rows = () => [...$('tree').children];
  const order = rows().map((row) => row.textContent.split('  ')[0]);
  assert.deepEqual(order.slice(0, 5), ['4', '4.2', '4.10', 'A.5', 'A.5.1']);

  rows()[0].click();
  assert.equal($('prev-node').disabled, true);
  assert.equal($('next-node').disabled, false);

  $('next-node').click();
  assert.equal($('ref').value, '4.2');
  $('next-node').click();
  assert.equal($('ref').value, '4.10');
  assert.equal($('prev-node').disabled, false);
  $('prev-node').click();
  assert.equal($('ref').value, '4.2');
  assert.deepEqual(scrolled, ['clause\x004.2', 'clause\x004.10', 'clause\x004.2']);
  assert.equal(
    rows()
      .find((row) => row.classList.contains('framework-section-row-selected'))
      .textContent.split('  ')[0],
    '4.2',
  );

  // The last row has no next node.
  rows().at(-1).click();
  assert.equal($('next-node').disabled, true);
  $('next-node').click();
  assert.equal($('ref').value, rows().at(-1).textContent.split('  ')[0]);
});

test('framework cards and the selected framework open comparison without changing organisation selection', async (t) => {
  const { ui, $, state } = await editor(t);
  const checked = [...$('organisation-frameworks').querySelectorAll('input:checked')].map(
    (el) => el.value,
  );
  ui.document.querySelector('[data-compare-framework="B"]').click();
  const host = ui.el('frameworkComparison');
  assert.equal(host.hidden, false);
  assert.equal(host.querySelector('[data-before]').value, 'B');
  assert.deepEqual(
    [...$('organisation-frameworks').querySelectorAll('input:checked')].map((el) => el.value),
    checked,
  );
  host.querySelector('[data-close]').click();
  $('compare').click();
  assert.equal(host.querySelector('[data-before]').value, 'A');
  assert.equal(state.put.length, 0);
});

test('catalogue pages and filters preserve selection outside the visible cards', async (t) => {
  const items = Array.from({ length: 19 }, (_, i) => ({
    slug: `f${i}`,
    name: `Framework ${i}`,
    description: `Description ${i}`,
    enabled: i === 0,
    allowed: i !== 18,
  }));
  const { ui, $, state } = await editor(t, { selection: selection({ items, default: 'f0' }) });
  const visible = () => [...$('organisation-frameworks').children].filter((c) => !c.hidden);
  assert.equal(visible().length, 8);
  const button = (host, name) => $(host).querySelector(`[data-pager="${name}"]`);
  assert.equal($('page-status').textContent, 'Showing 1-8 of 19 frameworks');
  assert.equal($('pager-top').querySelector('.mosp-pager-page').textContent, 'Page 1 of 3');
  assert.equal(button('pager-top', 'prev').disabled, true);
  button('pager-top', 'next').click();
  const box = visible()[0].querySelector('input');
  box.checked = true;
  box.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
  $('catalogue-search').value = 'Description 17';
  $('catalogue-search').dispatchEvent(new ui.window.Event('input'));
  assert.equal(visible().length, 1);
  assert.match(visible()[0].textContent, /Framework 17/);
  $('save-selection').click();
  await settle(() => state.put.length === 1);
  assert.deepEqual(state.put[0].body.enabled, ['f0', 'f8']);
  await settle(() => $('organisation-note').textContent.includes('saved'));
  $('catalogue-search').value = '';
  $('catalogue-search').dispatchEvent(new ui.window.Event('input'));
  $('enabled-only').checked = true;
  $('enabled-only').dispatchEvent(new ui.window.Event('input'));
  assert.equal(visible().length, 2);
  $('select-all').click();
  assert.equal($('organisation-frameworks').querySelectorAll('input:checked').length, 18);
  $('deselect-all').click();
  assert.equal(visible().length, 0);
  assert.match($('page-status').textContent, /No frameworks/);
  $('enabled-only').checked = false;
  $('enabled-only').dispatchEvent(new ui.window.Event('input'));
  button('pager-bottom', 'last').click();
  assert.equal(visible().length, 3);
  assert.equal(button('pager-bottom', 'next').disabled, true);
  button('pager-bottom', 'prev').click();
  assert.equal($('page-status').textContent, 'Showing 9-16 of 19 frameworks');
  button('pager-top', 'first').click();
  assert.equal($('page-status').textContent, 'Showing 1-8 of 19 frameworks');
});

test('catalogue categories use OSA regions and safely put custom names under Other', async (t) => {
  const items = [
    { slug: 'iso_27001_2022', name: 'ISO 27001', enabled: true, allowed: true },
    { slug: 'apra_cps_234', name: 'APRA', allowed: true },
    { slug: 'api_1164', name: 'API', allowed: true },
    {
      slug: 'constructor',
      name: '<img src=x>',
      description: '<script>bad()</script>',
      allowed: true,
    },
  ];
  const { ui, $ } = await editor(t, { selection: selection({ items, default: items[0].slug }) });
  const visible = () => [...$('organisation-frameworks').children].filter((c) => !c.hidden);
  const region = (name) => [...$('categories').children].find((b) => b.dataset.category === name);
  region('Asia-Pacific').click();
  assert.equal(visible().length, 1);
  assert.match(visible()[0].textContent, /APRA/);
  assert.equal(region('Asia-Pacific').getAttribute('aria-pressed'), 'true');
  region('Americas').click();
  assert.equal(visible().length, 1);
  region('Global').click();
  assert.equal(visible().length, 2);
  region('Other').click();
  assert.equal(visible().length, 1);
  assert.equal($('organisation-frameworks').querySelector('img,script'), null);
  assert.match(visible()[0].textContent, /<script>bad/);
  region('Africa').click();
  assert.equal(visible().length, 0);
});

test('catalogue edit and new actions reveal a separate editor and retain browsing state', async (t) => {
  const { ui, $ } = await editor(t);
  assert.equal($('editor').hidden, true);
  assert.equal($('catalogue').hidden, false);
  $('catalogue-search').value = 'Beta';
  $('catalogue-search').dispatchEvent(new ui.window.Event('input'));
  ui.document.querySelector('[data-edit-framework="B"]').click();
  await settle(() => $('slug').value === 'B');
  assert.equal($('editor').hidden, false);
  assert.equal($('catalogue').hidden, true);
  $('back').click();
  assert.equal($('editor').hidden, true);
  assert.equal($('catalogue-search').value, 'Beta');
  assert.equal(ui.document.activeElement, $('catalogue-search'));
  $('create').click();
  assert.equal($('editor').hidden, false);
  assert.equal($('slug').value, '');
});

test('an empty framework catalogue offers nothing to edit and requests no nodes', async (t) => {
  const { ui, $ } = await editor(t, {
    selection: selection({ items: [], default: '', environment_restricted: false }),
    ready: ($) => $('page-status').textContent,
  });
  await settle(() => ui.idle());
  assert.equal($('page-status').textContent, 'No frameworks match these filters.');
  assert.equal($('message').textContent, '');
  assert.equal($('frameworks').options.length, 0);
  assert.equal($('slug').value, '');
  assert.equal($('tree').children.length, 0);
  assert.equal(
    ui.calls.some((c) => c.url.includes('/nodes')),
    false,
  );
});

test('nodes whose parent is missing, or whose reference starts with a symbol, form their own section', async (t) => {
  const { $ } = await editor(t, {
    extraNodes: [
      { kind: 'annex_control', ref: 'B.2', title: 'Orphan', parent_ref: 'B' },
      { kind: 'custom', ref: '§7', title: 'Symbol' },
    ],
  });
  const row = (ref) => [...$('tree').children].find((b) => b.textContent.startsWith(`${ref}  `));
  assert.equal(row('B.2').title, 'Section B · annex_control');
  assert.equal(row('§7').title, 'Section §7 · custom');
  assert.equal(row('A.5.1').title, 'Section A · annex_control');
});

test('a declined deletion keeps the node', async (t) => {
  const prompts = [];
  const { $, state } = await editor(t, { confirm: (options) => (prompts.push(options), false) });
  [...$('tree').children].find((b) => b.textContent.startsWith('A.5.1')).click();
  $('delete-node').click();
  await settle(() => prompts.length === 1);
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(state.removed, []);
  assert.equal($('ref').value, 'A.5.1');
  assert.equal($('message').textContent, '');
});

test("a framework card's Edit reports nodes that cannot load", async (t) => {
  const { ui, $ } = await editor(t, { nodesFail: ['B'] });
  ui.document.querySelector('[data-edit-framework="B"]').click();
  await settle(() => $('message').textContent === 'Nodes offline');
  assert.equal($('editor').hidden, false);
  assert.equal($('slug').value, 'B');
});

const pick = ($, prefix) => [...$('tree').children].find((b) => b.textContent.startsWith(prefix));
const change = (ui, el) => el.dispatchEvent(new ui.window.Event('change'));

test('a control shows its justification; taking it out of scope asks why', async (t) => {
  const { ui, state, $ } = await editor(t);
  pick($, '4.2').click();
  // Clauses are structure: no applicability and no links.
  assert.equal($('applicability').hidden, true);
  assert.equal($('links').hidden, true);

  pick($, 'A.5 ').click();
  assert.equal($('applicability').hidden, false);
  assert.equal($('justification').value, 'Best Practice');
  assert.equal($('exclusion').hidden, true);
  $('scope').checked = false;
  change(ui, $('scope'));
  assert.equal($('exclusion').hidden, false);
  assert.equal($('exclusion-reason').required, true);
  assert.equal(ui.document.activeElement, $('exclusion-reason'));
  assert.equal(
    $('message').textContent,
    'Explain why this control is out of scope, then save the node.',
  );
  // Saving without a reason is refused before anything is sent.
  $('exclusion-reason').value = '   ';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Explain why this control is out of scope');
  assert.equal(state.put.length, 0);
  assert.equal(ui.document.activeElement, $('exclusion-reason'));

  $('exclusion-reason').value = '  Run by our hosting provider  ';
  $('justification').value = 'Limited Applicability';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.deepEqual(
    [
      state.put[0].body.in_scope,
      state.put[0].body.justification,
      state.put[0].body.exclusion_reason,
    ],
    [false, 'Limited Applicability', 'Run by our hosting provider'],
  );
  assert.equal($('exclusion-reason').value, 'Run by our hosting provider');

  // Back in scope, the reason is hidden and not sent.
  $('scope').checked = true;
  change(ui, $('scope'));
  assert.equal($('exclusion').hidden, true);
  assert.equal($('exclusion-reason').required, false);
  $('justification').value = '';
  $('save-node').click();
  await settle(() => state.put.length === 2);
  await settle(() => ui.idle());
  assert.equal(state.put[1].body.justification, null);
  assert.equal(state.put[1].body.exclusion_reason, null);
});

test('a control already excluded keeps its reason, and clauses send none', async (t) => {
  const { ui, state, $ } = await editor(t);
  pick($, 'A.5.1').click();
  assert.equal($('exclusion').hidden, false);
  assert.equal($('exclusion-reason').value, 'Handled by the parent policy');
  // Unticking again with a reason already given asks nothing more.
  $('scope').checked = true;
  change(ui, $('scope'));
  $('scope').checked = false;
  change(ui, $('scope'));
  assert.equal($('message').textContent, '');

  // A new node switched to a clause hides applicability and sends none.
  $('new').click();
  assert.equal($('links').hidden, true);
  $('kind').value = 'clause';
  change(ui, $('kind'));
  assert.equal($('applicability').hidden, true);
  $('scope').checked = false;
  change(ui, $('scope'));
  assert.equal($('exclusion').hidden, true);
  $('justification').value = 'Best Practice';
  $('ref').value = '5';
  $('title').value = 'Leadership';
  $('save-node').click();
  await settle(() => $('message').textContent === 'Node saved');
  assert.deepEqual(
    [
      state.put[0].body.in_scope,
      state.put[0].body.justification,
      state.put[0].body.exclusion_reason,
    ],
    [false, null, null],
  );
});

test("a control's links to other frameworks are listed, added and removed in the editor", async (t) => {
  const prompts = [];
  const { ui, state, $ } = await editor(t, {
    confirm: (options) => (prompts.push(options), true),
    links: {
      'id-a5': [
        {
          id: 'x1',
          source_control_id: 'b9',
          source_framework: 'B',
          source_framework_name: 'Beta',
          source_ref: 'B9',
          source_title: '<img src=x onerror=alert(1)>',
          rationale: 'Overlap',
        },
      ],
    },
  });
  pick($, 'A.5 ').click();
  assert.equal($('links').hidden, false);
  await settle(() => !ui.el('feCrossFrameworkBrowser').hidden);
  // Source frameworks leave out the framework being edited.
  assert.deepEqual(
    [...$('link-framework').options].map((o) => [o.value, o.textContent]),
    [
      ['', 'Choose framework'],
      ['B', 'Beta'],
      ['C', '<b>Gamma</b>'],
    ],
  );
  const view = ui.el('feCrossFrameworkView');
  view.value = 'B';
  change(ui, view);
  assert.equal(ui.el('feCrossFrameworkLinks').querySelector('img'), null);

  $('link-framework').value = 'B';
  change(ui, $('link-framework'));
  await settle(() => $('link-control').options.length === 3);
  assert.equal($('link-control').querySelector('b'), null);
  assert.deepEqual(
    [...$('link-control').options].map((o) => [o.value, o.textContent]),
    [
      ['', 'Choose control'],
      ['b7', 'B7 · <b>Backups</b>'],
      ['b8', 'B8 · control'],
    ],
  );
  $('link-control').value = 'b7';
  $('link-rationale').value = 'Same backups';
  $('link-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => /Control link saved/.test($('link-message').textContent));
  assert.deepEqual(state.posted.at(-1), {
    path: '/api/v1/controls/id-a5/cross-framework',
    body: { source_control_id: 'b7', rationale: 'Same backups' },
  });
  assert.equal($('link-rationale').value, '');
  assert.equal(state.links['id-a5'].length, 2);

  // Moving to the next control keeps the source framework and its list,
  // fetched once.
  pick($, 'A.5.1').click();
  await settle(
    () => ui.el('feCrossFrameworkLinks').textContent === 'No related controls in other frameworks.',
  );
  assert.equal($('link-framework').value, 'B');
  $('link-framework').value = '';
  change(ui, $('link-framework'));
  assert.deepEqual(
    [...$('link-control').options].map((o) => o.value),
    [''],
  );
  $('link-framework').value = 'B';
  change(ui, $('link-framework'));
  await settle(() => $('link-control').options.length === 3);
  assert.deepEqual(state.sourceRequests, ['B']);

  pick($, 'A.5 ').click();
  await settle(() => !ui.el('feCrossFrameworkBrowser').hidden);
  view.value = 'B';
  change(ui, view);
  // Clicks beside Remove do nothing.
  ui.el('feCrossFrameworkLinks').firstElementChild.click();
  ui.el('feCrossFrameworkLinks').querySelector('[data-remove-cross-link="x1"]').click();
  await settle(() => /Control link removed/.test($('link-message').textContent));
  assert.deepEqual(state.removed, ['/api/v1/controls/id-a5/cross-framework/x1']);
  assert.equal(prompts.length, 1);
  assert.equal(prompts[0].title, 'Remove inherited evidence relationship');
});

test('declined removals, failures and stale answers leave the links as they were', async (t) => {
  let releaseSource;
  const sourceGate = new Promise((resolve) => (releaseSource = resolve));
  let releaseFirst;
  const firstGate = new Promise((resolve) => (releaseFirst = resolve));
  const { ui, state, $ } = await editor(t, {
    confirm: () => false,
    sourceGate,
    linksGate: (id) => (id === 'id-a5' ? firstGate : null),
    links: {
      'id-a5': [
        {
          id: 'x1',
          source_control_id: 'b9',
          source_framework: 'B',
          source_framework_name: 'Beta',
          source_ref: 'B9',
          source_title: 'Old link',
          rationale: 'Overlap',
        },
      ],
    },
  });
  // The first control's links arrive after the editor moved on: they are dropped.
  pick($, 'A.5 ').click();
  pick($, 'A.5.1').click();
  await settle(
    () => ui.el('feCrossFrameworkLinks').textContent === 'No related controls in other frameworks.',
  );
  releaseFirst();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(
    ui.el('feCrossFrameworkLinks').textContent,
    'No related controls in other frameworks.',
  );

  // A source list that arrives after the choice changed fills nothing.
  $('link-framework').value = 'B';
  change(ui, $('link-framework'));
  $('link-framework').value = '';
  change(ui, $('link-framework'));
  releaseSource();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(
    [...$('link-control').options].map((o) => o.value),
    [''],
  );

  pick($, 'A.5 ').click();
  await settle(() => !ui.el('feCrossFrameworkBrowser').hidden);
  const view = ui.el('feCrossFrameworkView');
  view.value = 'B';
  change(ui, view);
  ui.el('feCrossFrameworkLinks').querySelector('[data-remove-cross-link]').click();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(state.removed, []);
});

test('link failures are reported beside the links', async (t) => {
  const failing = await editor(t, { linksFail: true });
  pick(failing.$, 'A.5 ').click();
  await settle(() =>
    /Could not load control links: Links offline/.test(
      failing.ui.el('feCrossFrameworkLinks').textContent,
    ),
  );

  const { ui, $ } = await editor(t, {
    sourceFail: true,
    linkFail: true,
    unlinkFail: true,
    confirm: () => true,
    links: {
      'id-a5': [
        {
          id: 'x1',
          source_control_id: 'b9',
          source_framework: 'B',
          source_framework_name: 'Beta',
          source_ref: 'B9',
          source_title: 'Linked',
          rationale: 'Overlap',
        },
      ],
    },
  });
  pick($, 'A.5 ').click();
  await settle(() => !ui.el('feCrossFrameworkBrowser').hidden);
  $('link-framework').value = 'B';
  change(ui, $('link-framework'));
  await settle(
    () => $('link-message').textContent === 'Could not load source controls: Catalogue offline',
  );
  $('link-control').add(new ui.window.Option('B7', 'b7'));
  $('link-control').value = 'b7';
  $('link-form').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => $('link-message').textContent === 'Could not link controls: Link refused');
  const view = ui.el('feCrossFrameworkView');
  view.value = 'B';
  change(ui, view);
  ui.el('feCrossFrameworkLinks').querySelector('[data-remove-cross-link]').click();
  await settle(
    () => $('link-message').textContent === 'Could not remove control link: Unlink refused',
  );
});

test('a link to a node opens the editor on it', async (t) => {
  const { $ } = await editor(t, { query: '&node=annex_control%3AA.5.1' });
  // The tree fills from the first load before the linked node opens.
  await settle(() => $('ref').value === 'A.5.1');
  assert.equal($('editor').hidden, false);
  assert.equal($('frameworks').value, 'A');
  assert.equal($('ref').value, 'A.5.1');
  assert.equal(
    [...$('tree').children]
      .find((b) => b.getAttribute('aria-current') === 'true')
      .textContent.split(' ')[0],
    'A.5.1',
  );
});

test('a link to a missing node or framework opens nothing it cannot find', async (t) => {
  const missing = await editor(t, { query: '&node=annex_control%3AZ.9' });
  await settle(
    () => missing.$('message').textContent === 'annex_control:Z.9 is not in this framework',
  );
  assert.equal(missing.$('editor').hidden, false);

  // The address names framework A, which this catalogue does not have.
  const unknown = await editor(t, {
    query: '&node=annex_control%3AA.5.1',
    selection: selection({
      items: [{ slug: 'B', name: 'Beta', enabled: true, allowed: true }],
      default: 'B',
    }),
  });
  // Once every request has settled, nothing has opened.
  await settle(() => unknown.ui.idle());
  assert.equal(unknown.$('editor').hidden, true);
  assert.equal(unknown.$('ref').value, '');
});
