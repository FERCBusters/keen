// Audit scope selection and the scope graph beyond the common path covered in
// audit-page.test.mjs: ticking controls, filters, parent clauses, node order
// and large scopes.
import { deselectAll, scopeBox, scopeChosen } from './support/scope-lists.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { settle } from './support/page-fixture.mjs';
import { apiAudit, auditPage, change, reloaded } from './support/audit-pages.mjs';

// Chooses an entry of a scope list as the picker would.
const tick = (ui, attr, id, checked = true) =>
  change(ui, scopeBox(ui, attr.split('-')[1], id), { checked });

test('ticking a control adds it to the scope that is saved', async (t) => {
  const { ui, state } = await auditPage(t, {
    audit: apiAudit({ scoped_controls: [{ id: 'c1', ref: 'A1', title: 'Access', type: 'x' }] }),
  });
  tick(ui, 'data-control-id', 'c2');
  assert.equal(ui.el('controlScopeCount').textContent, '2 selected');
  ui.el('saveScope').click();
  await settle(() => state.put);
  assert.deepEqual(state.put.body.controls, ['c1', 'c2']);
  await reloaded(ui);
});

test('the scope lists name an untitled control by its reference alone', async (t) => {
  const { ui } = await auditPage(t, {
    responses: {
      '/api/v1/controls': {
        items: [
          { id: 'c1', ref: 'A1', title: 'Access', type: 'annex_control' },
          { id: 'c9', ref: 'A9', title: null, type: 'annex_control' },
        ],
      },
    },
  });
  assert.deepEqual(
    [...ui.el('controlsList').options].map((option) => [option.value, option.textContent]),
    [
      ['c1', 'A1 Access'],
      ['c9', 'A9'],
    ],
  );
});

test('choosing a parent clause reports the child clauses and controls it added', async (t) => {
  const { ui } = await auditPage(t, {
    responses: {
      '/api/v1/clauses': {
        items: [
          { id: 'cl4', ref: '4', title: 'Context', parent_id: null },
          { id: 'cl41', ref: '4.1', title: 'Organisation', parent_id: 'cl4' },
          { id: 'cl5', ref: '5', title: 'Leadership', parent_id: null },
          { id: 'cl51', ref: '5.1', title: 'Commitment', parent_id: 'cl5' },
        ],
      },
      '/api/v1/graph/clause_control': {
        nodes: [],
        links: [
          { source: 'clause:cl41', target: 'control:c1' },
          { source: 'clause:cl51', target: 'control:c2' },
        ],
      },
    },
  });
  const status = () => ui.el('status').textContent;
  // One child clause and its one control are named in the singular.
  tick(ui, 'data-clause-id', 'cl5');
  assert.equal(status(), 'Selected 1 child clause and 1 linked control.');
  // A parent whose children are all chosen still brings back their controls.
  tick(ui, 'data-clause-id', 'cl4');
  deselectAll(ui, 'control');
  tick(ui, 'data-clause-id', 'cl4');
  assert.equal(status(), 'Selected 0 child clauses and 1 linked control.');
  assert.equal(scopeBox(ui, 'control', 'c1').checked, true);
  assert.equal(scopeBox(ui, 'control', 'c2').checked, false);
  // With nothing left to add, nothing is reported.
  ui.el('status').textContent = '';
  tick(ui, 'data-clause-id', 'cl4');
  assert.equal(status(), '');
});

test('the scope graph lists linked items first, then by reference, and greys unlinked controls', async (t) => {
  const { ui } = await auditPage(t, {
    responses: {
      '/api/v1/audits/a1/scope-map': {
        clauses: [
          { id: 'k10', ref: '10', title: 'Improvement' },
          { id: 'k2', ref: '2', title: 'References' },
          { id: 'k5', ref: '5', title: 'Leadership' },
        ],
        controls: [
          { id: 'c9', ref: 'A9', title: null, type: 'annex_control' },
          { id: 'c3', ref: 'A3', title: 'Crypto', type: 'annex_control' },
          { id: 'c1', ref: 'A1', title: 'Access', type: 'annex_control' },
        ],
        links: [{ clause_id: 'k5', control_id: 'c9', applicability: 'applicable' }],
        summary: {
          clause_count: 3,
          control_count: 3,
          relationship_count: 1,
          controls_in_scope_without_selected_clause_link: 2,
          clauses_without_selected_control_link: 2,
        },
      },
    },
  });
  const svg = ui.el('scopeHeatmap').querySelector('svg');
  const nodes = (side) => [...svg.querySelectorAll(`g.bipartite-${side}`)];
  const names = (side) =>
    nodes(side).map((g) => [...g.querySelectorAll('text')].map((x) => x.textContent));
  assert.deepEqual(names('left'), [
    ['5', 'Leadership'],
    ['2', 'References'],
    ['10', 'Improvement'],
  ]);
  // An untitled control is named by its reference alone.
  assert.deepEqual(names('right'), [['A9'], ['A1', 'Access'], ['A3', 'Crypto']]);
  assert.deepEqual(
    nodes('right').map((g) => g.querySelector('circle').getAttribute('fill')),
    ['#475569', '#adb5bd', '#adb5bd'],
  );
  assert.deepEqual(
    nodes('right').map((g) => g.querySelector(':scope > title').textContent),
    [
      'A9\n1 linked clause(s) in this audit scope',
      'A1 - Access\n0 linked clause(s) in this audit scope',
      'A3 - Crypto\n0 linked clause(s) in this audit scope',
    ],
  );
  assert.equal(
    ui.el('scopeHeatmapSummary').textContent,
    '3 clause(s), 3 control(s), 1 clause/control relationship(s) in this audit scope. 2 selected clause(s) have no selected control link; 2 selected control(s) have no selected clause link.',
  );
});

const many = (n, prefix, extra = {}) =>
  Array.from({ length: n }, (_, i) => ({
    id: `${prefix}${i}`,
    ref: `${prefix.toUpperCase()}${i}`,
    title: i === 0 ? 'Information security roles and responsibilities for every team' : '',
    ...extra,
  }));

test('a scope of over twenty-four items packs its rows and names each item on one line', async (t) => {
  const { ui } = await auditPage(t, {
    responses: {
      '/api/v1/audits/a1/scope-map': {
        clauses: many(55, 'k'),
        controls: many(2, 'c', { type: 'annex_control' }),
        links: [],
        summary: {},
      },
    },
  });
  const svg = ui.el('scopeHeatmap').querySelector('svg');
  // 55 rows 24px apart, with room for the headings.
  assert.equal(svg.getAttribute('height'), String(55 * 24 + 116));
  // The first item's title follows its reference on the one line, cut at a word.
  const first = svg.querySelector('g.bipartite-left');
  assert.deepEqual(
    [...first.querySelectorAll('text')].map((x) => x.textContent),
    ['K0 · Information security roles and…'],
  );
  // An item without a title is named by its reference alone.
  assert.equal(svg.querySelectorAll('g.bipartite-left')[1].textContent.startsWith('K1'), true);
  assert.equal(svg.querySelectorAll('g.bipartite-left')[1].querySelector('text').textContent, 'K1');
});

test('with documents switched off, the documents already in scope are listed and can be ticked', async (t) => {
  const scoped = {
    id: 'd1',
    title: 'Policy <b>one</b>',
    document_type: 'policy',
    external_url: null,
    filename: null,
  };
  const { ui, state } = await auditPage(t, {
    me: { is_admin: true, user_id: 'u1', features: { enabled: { documents: false } } },
    audit: apiAudit({ scoped_documents: [scoped] }),
  });
  assert.ok(!state.gets.some((path) => path.startsWith('/api/v1/isms/documents')));
  const row = scopeBox(ui, 'document', 'd1').option;
  assert.equal(row.textContent, 'Policy <b>one</b>');
  assert.equal(row.dataset.badge, 'policy');
  assert.equal(row.title, '0 clauses, 0 controls');
  assert.equal(row.querySelector('b'), null);
  tick(ui, 'data-document-id', 'd1', false);
  assert.equal(ui.el('documentScopeCount').textContent, '0 selected');
  tick(ui, 'data-document-id', 'd1');
  assert.equal(ui.el('documentScopeCount').textContent, '1 selected');
  // A document without links brings no clauses or controls with it.
  assert.equal(ui.el('clauseScopeCount').textContent, '0 selected');
  assert.equal(ui.el('controlScopeCount').textContent, '0 selected');
});
