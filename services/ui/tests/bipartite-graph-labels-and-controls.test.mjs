// The drawing helpers shared by the bipartite relationship graphs: labels
// with no readable text, curves for links whose node has no position, the
// zoom controls when a click lands between their buttons, labels opened in a
// new tab, and a whole graph laid out in a narrow pane.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { loadUi } from './support/load-ui.mjs';

const script = await readFile(new URL('./node_modules/d3/dist/d3.min.js', import.meta.url), 'utf8');

// The graphs read the page's vendored D3 global, loaded here as the page loads it.
async function helpers(t) {
  const ui = await loadUi('pages/bipartite-graph.js', {
    html: '<div id="graph"></div>',
    // The test draws with the same D3 the page code uses.
    scripts: [script, 'window.d3 = d3;'],
    // D3's transitions run on timers.
    globals: { setInterval, clearInterval },
  });
  t.after(ui.close);
  return { ...ui, d3: ui.window.d3 };
}

test('a node label with no readable text is drawn as a dash', async (t) => {
  const ui = await helpers(t);
  const { d3 } = ui;
  assert.deepEqual([...ui.api.splitLabel('')], ['-']);
  assert.deepEqual([...ui.api.splitLabel(' \n\t ')], ['-']);
  assert.deepEqual([...ui.api.splitLabel('  Access   policy ')], ['Access policy']);
  const svg = d3.select(ui.document.getElementById('graph')).append('svg');
  ui.api.addNodeLabel(svg.append('g'), {
    left: true,
    primaryLines: ui.api.splitLabel(''),
    href: '',
  });
  assert.equal(svg.select('text').text(), '-');
  assert.equal(svg.select('text').attr('text-anchor'), 'end');
});

test('a link to a node without a position is drawn from the top of its column', async (t) => {
  const ui = await helpers(t);
  const { d3 } = ui;
  const leftY = d3.scalePoint().domain(['risk-1']).range([100, 200]);
  const rightY = d3.scalePoint().domain(['A1']).range([100, 200]);
  const path = ui.api.curvedLink(10, 90, leftY, rightY, 70);
  assert.equal(path({ source: 'risk-1', target: 'A1' }), 'M10,150 C50,150 50,150 90,150');
  assert.equal(path({ source: 'risk-gone', target: 'A1' }), 'M10,70 C50,70 50,150 90,150');
  assert.equal(path({ source: 'risk-1', target: 'A9' }), 'M10,150 C50,150 50,70 90,70');
});

test('a click between the zoom buttons leaves the view, and a button still zooms', async (t) => {
  const ui = await helpers(t);
  const { d3 } = ui;
  const host = ui.document.getElementById('graph');
  const svg = d3.select(host).append('svg');
  // jsdom lays nothing out; give the SVG the size a browser would report.
  for (const [name, value] of [
    ['width', 820],
    ['height', 620],
  ])
    Object.defineProperty(svg.node(), name, { value: { baseVal: { value } } });
  const scene = svg.append('g');
  ui.api.addZoom(host, svg, scene, {
    contentWidth: 400,
    contentHeight: 300,
    viewportWidth: 820,
    viewportHeight: 620,
  });
  const fitted = scene.attr('transform');
  assert.equal(fitted, 'translate(210,160) scale(1)');
  const controls = host.querySelector('.viz-zoom-controls');
  controls.click();
  await new Promise((resolve) => setTimeout(resolve, 250));
  assert.equal(scene.attr('transform'), fitted);
  controls.querySelector('[data-zoom="in"]').click();
  await new Promise((resolve) => setTimeout(resolve, 250));
  assert.match(scene.attr('transform'), /scale\(1\.25\)$/);
});

test('a node label that links to a record opens it when clicked', async (t) => {
  const ui = await helpers(t);
  const { d3 } = ui;
  const svg = d3.select(ui.document.getElementById('graph')).append('svg');
  const linked = svg.append('g');
  ui.api.addNodeLabel(linked, {
    left: false,
    primaryLines: ['Access control'],
    secondaryLines: ['Control'],
    href: '/events.html?framework=F1#control-a1',
  });
  const plain = svg.append('g');
  ui.api.addNodeLabel(plain, { left: true, primaryLines: ['Unlinked risk'] });
  assert.equal(linked.style('cursor'), 'pointer');
  assert.equal(linked.select('text').style('text-decoration'), 'underline');
  plain.node().dispatchEvent(new ui.window.MouseEvent('click', { bubbles: true }));
  assert.equal(ui.window.location.hash, '');
  linked.node().dispatchEvent(new ui.window.MouseEvent('click', { bubbles: true }));
  assert.equal(ui.window.location.hash, '#control-a1');
  assert.equal(plain.style('cursor'), '');
});

test('a node label keeps its muted line under the last line of its name, centred on the node', async (t) => {
  const ui = await helpers(t);
  const svg = ui.d3.select(ui.document.getElementById('graph')).append('svg');
  const baselines = (g) => {
    const [name, detail] = g.selectAll('text').nodes();
    const first = Number(name.getAttribute('y'));
    const steps = [...name.querySelectorAll('tspan')].map((span) =>
      Number(span.getAttribute('dy')),
    );
    const last = first + steps.reduce((sum, dy) => sum + dy, 0);
    return { first, last, steps, detail: detail ? Number(detail.getAttribute('y')) : null };
  };
  // A PESTLE(E) item or a risk names itself in up to three lines.
  for (const lines of [['One'], ['One', 'Two'], ['One', 'Two', 'Three']]) {
    const g = svg.append('g');
    ui.api.addNodeLabel(g, {
      left: false,
      primaryLines: lines,
      secondaryLines: ['Social / Internal'],
    });
    const at = baselines(g);
    assert.deepEqual(
      at.steps,
      lines.map((_, i) => (i ? 12.5 : 0)),
    );
    assert.equal(at.detail, at.last + 15, `${lines.length} lines`);
    // From about 9 pixels above the first baseline to 3 below the last.
    assert.equal(at.first - 9 + at.detail + 3, 0, `${lines.length} lines`);
  }
  // Without a muted line the name alone is centred.
  const alone = svg.append('g');
  ui.api.addNodeLabel(alone, { left: true, primaryLines: ['One', 'Two'] });
  const at = baselines(alone);
  assert.equal(at.detail, null);
  assert.equal(at.first - 9 + at.last + 3, 0);
});

test('a node label opens its record in a new tab with Ctrl or Cmd held', async (t) => {
  const ui = await helpers(t);
  const opened = [];
  ui.window.open = (...args) => void opened.push(args);
  const svg = ui.d3.select(ui.document.getElementById('graph')).append('svg');
  const linked = svg.append('g');
  ui.api.addNodeLabel(linked, {
    left: false,
    primaryLines: ['A.5.1'],
    href: '/control.html?id=c1',
  });
  linked.node().dispatchEvent(new ui.window.MouseEvent('click', { bubbles: true, ctrlKey: true }));
  linked.node().dispatchEvent(new ui.window.MouseEvent('click', { bubbles: true, metaKey: true }));
  assert.deepEqual(opened, [
    ['/control.html?id=c1', '_blank', 'noopener'],
    ['/control.html?id=c1', '_blank', 'noopener'],
  ]);
  assert.equal(ui.window.location.hash, '');
});

test('a graph in a narrow pane is laid out compactly, and opens only what it is given', async (t) => {
  const ui = await helpers(t);
  const host = ui.document.getElementById('graph');
  Object.defineProperty(host, 'clientWidth', { value: 500 });
  const clicked = [];
  const extent = ui.api.drawBipartiteGraph(host, {
    svg: null,
    ariaLabel: 'Left to right graph',
    sceneClass: 'test-scene',
    titles: ['Left', 'Right'],
    summary: '2 left, 1 right',
    left: [
      {
        id: 'l1',
        label: 'Opens',
        detail: 'First',
        colour: '#123456',
        title: 'L1',
        open: () => clicked.push('l1'),
      },
      {
        id: 'l2',
        label: 'A rather long name that a compact column has to wrap',
        detail: '',
        colour: '#654321',
        title: 'L2',
      },
    ],
    right: [{ id: 'r1', label: 'Target', detail: '', colour: '#475569', title: 'R1' }],
    links: [
      {
        source: 'l1',
        target: 'r1',
        colour: '#123456',
        width: 2,
        opacity: 0.3,
        title: 'L1 × R1',
        open: () => clicked.push('edge'),
      },
      {
        source: 'l2',
        target: 'r1',
        colour: '#654321',
        width: 1,
        opacity: 0.3,
        dashed: true,
        title: 'L2 × R1',
      },
    ],
  });
  const svg = host.querySelector('svg');
  assert.ok(host.classList.contains('bipartite-viz'));
  assert.equal(svg.getAttribute('viewBox'), '0 0 500 520');
  assert.equal(
    svg.querySelector('.bipartite-scene').getAttribute('class'),
    'bipartite-scene test-scene',
  );
  // Compact columns: 180 + 220 + 180 + 56.
  assert.deepEqual([extent.contentWidth, extent.contentHeight], [636, 372]);
  const [opens, plain] = host.querySelectorAll('g.bipartite-left');
  assert.equal(opens.style.cursor, 'pointer');
  assert.equal(plain.style.cursor, '');
  // A compact name wraps at 28 characters onto at most two lines.
  assert.deepEqual(
    [...plain.querySelector('text').querySelectorAll('tspan')].map((x) => x.textContent),
    ['A rather long name that a', 'compact column has to wrap'],
  );
  const [edge, dashed] = host.querySelectorAll('path.bipartite-link');
  assert.equal(edge.style.cursor, 'pointer');
  assert.equal(dashed.style.cursor, '');
  assert.equal(dashed.getAttribute('stroke-dasharray'), '5 5');
  for (const element of [opens, plain, edge, dashed])
    element.dispatchEvent(new ui.window.MouseEvent('click', { bubbles: true }));
  assert.deepEqual(clicked, ['l1', 'edge']);
});
