// Drawing helpers shared by the bipartite relationship graphs: risks to
// controls, clauses to PESTLE(E) items, a record and what it is linked to,
// sources, clauses and controls to each other, and an audit's scope. Each graph
// keeps its own colours and tooltips; drawBipartiteGraph lays out the graphs
// that have no layout of their own.
import { esc, openLink } from '/app.js';

// Wraps a label onto at most `maxLines` lines of about `maxChars`, ending with
// an ellipsis when words are dropped.
export function splitLabel(value, maxChars = 34, maxLines = 2) {
  const text = String(value).replace(/\s+/g, ' ').trim() || '-';
  if (text.length <= maxChars) return [text];
  const words = text.split(' ');
  const lines = [];
  let current = '';
  for (const word of words) {
    const next = current ? `${current} ${word}` : word;
    if (next.length > maxChars && current) {
      lines.push(current);
      current = word;
      if (lines.length >= maxLines) break;
    } else {
      current = next;
    }
  }
  if (lines.length < maxLines && current) lines.push(current);
  if (lines.join(' ').length < text.length) {
    // Words were dropped: always mark the cut, even when the last line is short.
    const last = lines.length - 1;
    lines[last] = `${lines[last].slice(0, Math.max(8, maxChars - 1)).trimEnd()}…`;
  }
  return lines.slice(0, maxLines);
}

// Appends one SVG text element with a tspan per line. Text is set through the
// DOM text API, so labels are never parsed as markup.
export function addSvgText(
  selection,
  lines,
  {
    x = 0,
    y = 0,
    anchor = 'start',
    fontSize = 12,
    weight = 600,
    lineHeight = 13,
    opacity = 1,
    underline = false,
  } = {},
) {
  const text = selection
    .append('text')
    .attr('x', x)
    .attr('y', y)
    .attr('font-size', fontSize)
    .attr('font-weight', weight)
    .attr('text-anchor', anchor)
    .attr('fill', 'currentColor')
    .attr('opacity', opacity);
  if (underline) text.style('text-decoration', 'underline');
  lines.forEach((line, idx) => {
    text
      .append('tspan')
      .attr('x', x)
      .attr('dy', idx === 0 ? 0 : lineHeight)
      .text(line);
  });
  return text;
}

function zoomButton(label, action, title) {
  return `<button class="viz-zoom-btn" type="button" data-zoom="${esc(action)}" title="${esc(title)}" aria-label="${esc(title)}">${esc(label)}</button>`;
}

// Adds zoom in, zoom out and reset buttons to `el` and fits the scene into the
// viewport. Dragging pans; the mouse wheel scrolls the page.
export function addZoom(
  el,
  svg,
  scene,
  { contentWidth, contentHeight, viewportWidth, viewportHeight },
) {
  // d3 is the page's vendored global, as in the graphs that call this.
  const controls = document.createElement('div');
  controls.className = 'viz-zoom-controls no-print';
  controls.innerHTML = [
    zoomButton('+', 'in', 'Zoom in'),
    zoomButton('−', 'out', 'Zoom out'),
    zoomButton('Reset', 'reset', 'Reset zoom to fit'),
  ].join('');
  el.insertBefore(controls, svg.node());
  const fitScale = Math.min(
    1,
    (viewportWidth - 20) / contentWidth,
    (viewportHeight - 20) / contentHeight,
  );
  const fitX = Math.max(10, (viewportWidth - contentWidth * fitScale) / 2);
  const fitY = Math.max(10, (viewportHeight - contentHeight * fitScale) / 2);
  const fitTransform = d3.zoomIdentity.translate(fitX, fitY).scale(fitScale);
  const zoom = d3
    .zoom()
    .scaleExtent([Math.min(0.15, fitScale), 4])
    .translateExtent([
      [-contentWidth, -contentHeight],
      [contentWidth * 2, contentHeight * 2],
    ])
    .on('zoom', (ev) => scene.attr('transform', ev.transform));
  svg.call(zoom).on('wheel.zoom', null);
  svg.call(zoom.transform, fitTransform);
  controls.addEventListener('click', (ev) => {
    const btn = ev.target?.closest?.('[data-zoom]');
    if (!btn) return;
    const action = btn.getAttribute('data-zoom');
    if (action === 'in') svg.transition().duration(160).call(zoom.scaleBy, 1.25);
    else if (action === 'out') svg.transition().duration(160).call(zoom.scaleBy, 0.8);
    else svg.transition().duration(160).call(zoom.transform, fitTransform);
  });
}

// The column headings above each side and the count line under the left one.
export function addHeadings(scene, { leftX, rightX, titles, summary, y = 24, summaryY = y + 22 }) {
  addSvgText(scene, [titles[0]], { x: leftX - 16, y, anchor: 'end', fontSize: 13, weight: 700 });
  addSvgText(scene, [titles[1]], { x: rightX + 16, y, anchor: 'start', fontSize: 13, weight: 700 });
  scene
    .append('text')
    .attr('x', leftX - 16)
    .attr('y', summaryY)
    .attr('font-size', 12)
    .attr('fill', 'currentColor')
    .attr('opacity', 0.72)
    .attr('text-anchor', 'end')
    .text(summary);
}

// A curve from a node on the left column to one on the right.
export function curvedLink(leftX, rightX, leftY, rightY, fallbackY) {
  return (link) => {
    const y1 = leftY(link.source) || fallbackY;
    const y2 = rightY(link.target) || fallbackY;
    const mid = (leftX + rightX) / 2;
    return `M${leftX},${y1} C${mid},${y1} ${mid},${y2} ${rightX},${y2}`;
  };
}

// Baseline to baseline: between a name's lines, and from its last line to the
// muted line under it.
export const LABEL_LINE = 12.5;
export const LABEL_DETAIL_GAP = 15;

// Where a label's first baseline goes, and its muted line's, so the name's
// lines and the muted line under them are centred on the node together,
// however many lines the name takes. Text reaches about 9 pixels above its
// baseline and 3 below.
export function labelBaselines(primaryCount, hasDetail) {
  const last = (Math.max(1, primaryCount) - 1) * LABEL_LINE;
  const span = last + (hasDetail ? LABEL_DETAIL_GAP : 0);
  const top = (6 - span) / 2;
  return { primary: top, detail: hasDetail ? top + last + LABEL_DETAIL_GAP : null };
}

// A node's label: its name (underlined and clickable when it opens something)
// and an optional muted line under it. Left-column labels sit to the left. A
// node opens `href`, in a new tab with Ctrl or Cmd held, or calls `open` with
// the click.
export function addNodeLabel(group, { left, primaryLines, secondaryLines = [], href, open }) {
  const opens = open || (href ? (ev) => openLink(href, ev) : null);
  const x = left ? -14 : 14;
  const anchor = left ? 'end' : 'start';
  const at = labelBaselines(primaryLines.length, secondaryLines.length > 0);
  addSvgText(group, primaryLines, {
    x,
    y: at.primary,
    anchor,
    fontSize: 12,
    weight: 650,
    lineHeight: LABEL_LINE,
    underline: Boolean(opens),
  });
  if (secondaryLines.length)
    addSvgText(group, secondaryLines, {
      x,
      y: at.detail,
      anchor,
      fontSize: 10.5,
      weight: 400,
      opacity: 0.68,
    });
  if (opens) group.style('cursor', 'pointer').on('click', opens);
}

// A graph whose longer column has more rows than this packs them closer and
// names each node on one line, its detail after its name, so it stays
// readable before any zoom.
const DENSE_ROWS = 24;

/**
 * Draws a many-to-many graph in `el`, laid out as the risk and PESTLE(E)
 * graphs are: a column of nodes on each side, joined by curves, in a scene
 * the zoom controls move.
 *
 * - svg: an SVG already in `el` to draw in, or null to add one.
 * - ariaLabel and sceneClass name the SVG and its scene.
 * - titles: the two column headings; summary: the count line under the left.
 * - left, right: nodes, each { id, label, detail, colour, title, open }. A
 *   node without `open` opens nothing; `open` is called with the click.
 * - links: each { source, target, colour, width, opacity, dashed, title,
 *   open }, joining a left node's id to a right node's.
 *
 * Returns the drawing's own size, for an export of all of it.
 */
export function drawBipartiteGraph(
  el,
  { svg, ariaLabel, sceneClass, titles, summary, left, right, links },
) {
  el.classList.add('bipartite-viz');
  const compact = el.clientWidth && el.clientWidth < 720;
  const viewportWidth = Math.max(compact ? 460 : 720, Math.floor(el.clientWidth || 980));
  const rowCount = Math.max(left.length, right.length, 4);
  const dense = rowCount > DENSE_ROWS;
  const rowGap = dense ? 24 : 64;
  const topPad = 76;
  const bottomPad = 40;
  const contentHeight = Math.max(340, rowCount * rowGap + topPad + bottomPad);
  const viewportHeight = Math.max(520, Math.min(dense ? 1600 : 920, contentHeight));
  const leftColumnWidth = Math.max(
    compact ? 180 : 280,
    Math.min(compact ? 300 : 430, viewportWidth * 0.34),
  );
  const rightColumnWidth = Math.max(
    compact ? 180 : 250,
    Math.min(compact ? 300 : 380, viewportWidth * 0.3),
  );
  const middleWidth = Math.max(compact ? 220 : 330, Math.min(560, viewportWidth * 0.42));
  const contentWidth = Math.ceil(leftColumnWidth + middleWidth + rightColumnWidth + 56);
  const leftX = Math.round(leftColumnWidth + 18);
  const rightX = Math.round(leftX + middleWidth);
  const column = (nodes) =>
    d3
      .scalePoint()
      .domain(nodes.map((node) => node.id))
      .range([topPad + 32, contentHeight - bottomPad])
      .padding(0.6);
  const leftY = column(left);
  const rightY = column(right);

  const drawing = (svg || d3.select(el).append('svg'))
    .attr('width', '100%')
    .attr('height', viewportHeight)
    // A height another chart set on a shared SVG would override the attribute.
    .style('height', null)
    .attr('viewBox', `0 0 ${viewportWidth} ${viewportHeight}`)
    .attr('preserveAspectRatio', 'xMidYMid meet')
    .attr('role', 'img')
    .attr('aria-label', ariaLabel);
  const scene = drawing.append('g').attr('class', `bipartite-scene ${sceneClass}`);
  addZoom(el, drawing, scene, { contentWidth, contentHeight, viewportWidth, viewportHeight });
  addHeadings(scene, { leftX, rightX, titles, summary });
  scene
    .append('g')
    .attr('fill', 'none')
    .selectAll('path')
    .data(links)
    .join('path')
    .attr('class', 'bipartite-link')
    .attr('d', curvedLink(leftX, rightX, leftY, rightY, topPad))
    .attr('stroke', (link) => link.colour)
    .attr('stroke-opacity', (link) => link.opacity)
    .attr('stroke-width', (link) => link.width)
    .attr('stroke-dasharray', (link) => (link.dashed ? '5 5' : null))
    .style('cursor', (link) => (link.open ? 'pointer' : null))
    .on('click', (ev, link) => link.open?.(ev))
    .append('title')
    .text((link) => link.title);

  const maxPrimary = compact ? 28 : 40;
  const maxSecondary = compact ? 28 : 44;
  const renderNode = (selection, side) => {
    const isLeft = side === 'left';
    const y = isLeft ? leftY : rightY;
    selection
      .attr('class', `bipartite-node bipartite-${side}`)
      .attr('transform', (node) => `translate(${isLeft ? leftX : rightX},${y(node.id)})`);
    selection
      .append('circle')
      .attr('r', isLeft ? 7 : 6)
      .attr('fill', (node) => node.colour)
      .attr('opacity', isLeft ? 0.85 : 0.62);
    selection.each(function (node) {
      const lines = dense
        ? {
            primaryLines: splitLabel(
              node.detail ? `${node.label} · ${node.detail}` : node.label,
              maxSecondary,
              1,
            ),
          }
        : {
            primaryLines: splitLabel(node.label, maxPrimary, 2),
            secondaryLines: node.detail ? splitLabel(node.detail, maxSecondary, 1) : [],
          };
      addNodeLabel(d3.select(this), { left: isLeft, ...lines, open: node.open });
    });
    selection.append('title').text((node) => node.title);
  };
  scene.append('g').selectAll('g').data(left).join('g').call(renderNode, 'left');
  scene.append('g').selectAll('g').data(right).join('g').call(renderNode, 'right');
  return { contentWidth, contentHeight };
}
