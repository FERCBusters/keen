// The design system's text diff, as Keen's page tests see it.
//
// Page tests run against a stand-in for the design system, so this follows
// the contract of diffWords and renderTextDiff in mosp-design-system
// (src/js/220-text-diff.js): diffWords gives {before, after} lists of
// {text, changed} pieces that join back into each text, and renderTextDiff
// draws a summary and the lines of `host` with every piece of text written as
// text, returning {tooLarge, added, removed}. The real comparison, which
// matches lines and words by their longest common subsequence within bounds,
// has its own tests there. This one marks the middle between the common start
// and end, and lists each comparison a page asked for (`window.mospTextDiffs`).
export function textDiffStandIn(window) {
  const { document } = window;
  const diffs = [];
  window.mospTextDiffs = diffs;

  function middle(a, b) {
    let start = 0;
    while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
    let end = 0;
    while (
      end < a.length - start &&
      end < b.length - start &&
      a[a.length - 1 - end] === b[b.length - 1 - end]
    )
      end += 1;
    return [start, end];
  }

  function pieces(tokens, start, end) {
    return [
      { text: tokens.slice(0, start).join(''), changed: false },
      { text: tokens.slice(start, tokens.length - end).join(''), changed: true },
      { text: tokens.slice(tokens.length - end).join(''), changed: false },
    ].filter((piece) => piece.text);
  }

  function diffWords(before, after) {
    const split = (text) =>
      String(text ?? '')
        .split(/(\s+|[^\p{L}\p{N}_\s])/u)
        .filter(Boolean);
    const a = split(before);
    const b = split(after);
    const [start, end] = middle(a, b);
    return { before: pieces(a, start, end), after: pieces(b, start, end) };
  }

  function renderTextDiff(host, before, after, options = {}) {
    diffs.push({ host, before, after, options });
    const lines = (text) => (text ? String(text).split('\n') : []);
    const a = lines(before);
    const b = lines(after);
    const [start, end] = middle(a, b);
    const removed = a.slice(start, a.length - end);
    const added = b.slice(start, b.length - end);
    const summary = document.createElement('p');
    summary.className = 'mosp-diff-summary';
    summary.textContent = `From ${options.labels?.before} to ${options.labels?.after}: ${added.length} added, ${removed.length} removed.`;
    const list = document.createElement('div');
    list.className = 'mosp-diff-lines';
    for (const [kind, text] of [
      ...a.slice(0, start).map((text) => ['same', text]),
      ...removed.map((text) => ['del', text]),
      ...added.map((text) => ['add', text]),
      ...a.slice(a.length - end).map((text) => ['same', text]),
    ]) {
      const row = document.createElement('div');
      row.className = `mosp-diff-line mosp-diff-${kind}`;
      row.textContent = text;
      list.append(row);
    }
    host.replaceChildren(summary, list);
    return { tooLarge: false, added: added.length, removed: removed.length };
  }

  return { diffWords, renderTextDiff };
}
