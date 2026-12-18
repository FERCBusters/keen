// Charts take their colours from what they are drawn on: the canvas behind
// them, and the theme's ink and accent.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';

let win;
const ui = await loadUi('app.js', {
  setup: (window) => {
    win = window;
  },
  globals: { getComputedStyle: (el) => win.getComputedStyle(el) },
});
const a = ui.api;
const doc = ui.document;
test.after(() => ui.close());

const render = (html) => {
  doc.body.innerHTML = html;
  return doc.body;
};

test('charts read the canvas they sit on, and lift the accent on a dark one', () => {
  // Colours read from rgb(), rgba() and hex; anything else is no colour.
  assert.deepEqual(
    { ...a.parseRgbColour('rgba(10, 20, 30, 0.5)') },
    { r: 10, g: 20, b: 30, a: 0.5 },
  );
  assert.deepEqual({ ...a.parseRgbColour(' #ff8000 ') }, { r: 255, g: 128, b: 0, a: 1 });
  assert.equal(a.parseRgbColour('rgb(1, two, 3)'), null);
  assert.equal(a.parseRgbColour('var(--mosp-viz-canvas)'), null);
  // The canvas is the first background from the chart outwards that shows;
  // a near see-through one does not, and with none the page is white.
  render(
    '<div id="outer" style="background-color: rgb(24, 24, 32)">' +
      '<div style="background-color: rgba(255, 255, 255, 0.02)"><div id="chart"></div></div></div>',
  );
  const chart = doc.getElementById('chart');
  const outer = doc.getElementById('outer');
  assert.deepEqual({ ...a.chartCanvas(chart) }, { r: 24, g: 24, b: 32, a: 1 });
  assert.equal(a.isDarkCanvas(a.chartCanvas(chart)), true);
  outer.style.backgroundColor = '';
  assert.deepEqual({ ...a.chartCanvas(chart) }, { r: 255, g: 255, b: 255, a: 1 });
  assert.equal(a.isDarkCanvas(a.chartCanvas(chart)), false);
  // The accent is the theme's on a light canvas, and 45% of the way to white
  // on a dark one; without a theme accent, Bootstrap's blue.
  const root = doc.documentElement.style;
  root.setProperty('--bs-primary', '#004987');
  assert.equal(a.chartAccent(chart), 'rgb(0,73,135)');
  outer.style.backgroundColor = 'rgb(24, 24, 32)';
  assert.equal(a.chartAccent(chart), 'rgb(115,155,189)');
  root.removeProperty('--bs-primary');
  assert.equal(a.chartAccent(chart), 'rgb(122,175,254)');
  // Neutral marks take the theme's ink.
  root.setProperty('--keen-ink', '#e6e6f0');
  assert.equal(a.chartInk(0.2), 'rgba(230,230,240,0.2)');
  root.removeProperty('--keen-ink');
  assert.equal(a.chartInk(0.2), 'rgba(31,31,42,0.2)');
});
