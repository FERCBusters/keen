// The numbered revisions of the rich text a record keeps: a policy or
// process's text written in Keen, an incident's notes, a meeting's agenda,
// minutes and notes. Every record page that keeps revisions shows them
// through this one panel: listed newest first, one previewed through the
// shared sanitiser with its checksum, any two compared line by line as git
// shows a change (richTextDiffText and the design system's renderTextDiff,
// which write every line as text), and, for those who may, an earlier one
// restored after asking, saved as a new revision so nothing is lost.
import {
  apiGet,
  apiPost,
  confirmAction,
  errorText,
  fmtTs,
  node,
  renderRichTextContent,
  renderTextDiff,
  richTextDiffText,
  toast,
} from '/app.js';

// Mount the panel in `host` for the record whose revisions `api` serves
// (`/api/v1/<record>/revisions`). `current()` is the record's text version
// as the page shows it, `canRestore()` whether the reader may restore, and
// `onRestored(saved)` shows the record a restore answers with, whose text
// version `savedVersion(saved)` reads. `query` is added to the restore's
// address, such as the selected framework. `text` names the text in the
// restore's question ("the document’s text"), `intro` says what the panel
// holds and `empty` what it says before anything is saved.
//
// Returns `refresh()`, which lists the revisions again once the record's text
// version has moved past the newest listed, as after a save on the page.
export function mountTextRevisions({
  host,
  api,
  status,
  intro,
  empty,
  text,
  current,
  canRestore,
  onRestored,
  savedVersion,
  query = '',
}) {
  const from = node('select', { id: 'revisionFrom', class: 'form-select form-select-sm' });
  const to = node('select', { id: 'revisionTo', class: 'form-select form-select-sm' });
  const swap = node(
    'button',
    { id: 'revisionSwap', type: 'button', class: 'btn btn-sm btn-outline-secondary' },
    'Swap',
  );
  const compare = node(
    'form',
    { id: 'revisionCompare', class: 'row g-2 align-items-end mt-3 no-print', hidden: true },
    node(
      'div',
      { class: 'col-sm-4' },
      node('label', { class: 'form-label', for: 'revisionFrom' }, 'From'),
      from,
    ),
    node(
      'div',
      { class: 'col-sm-4' },
      node('label', { class: 'form-label', for: 'revisionTo' }, 'To'),
      to,
    ),
    node(
      'div',
      { class: 'col-sm-4 d-flex gap-2' },
      node('button', { type: 'submit', class: 'btn btn-sm btn-primary' }, 'Compare'),
      swap,
    ),
  );
  const list = node('div', { id: 'revisionList', class: 'small-muted' }, 'Loading revisions');
  const diff = node('div', { id: 'revisionDiff', class: 'mt-3' });
  const preview = node('div', { id: 'revisionPreview', class: 'mt-3', 'aria-live': 'polite' });
  host.replaceChildren(node('p', { class: 'small-muted' }, intro), list, compare, diff, preview);

  // Each revision's text once read, by version: a version never changes.
  const texts = new Map();
  // The newest version listed, and the listing under way.
  let listed = null;
  let loading = null;

  // A revision as its button and the comparison's choices name it.
  function label(revision) {
    const restored = revision.restored_from_version
      ? ` · restored from version ${revision.restored_from_version}`
      : '';
    const latest = revision.version === current() ? ' · current' : '';
    return `Version ${revision.version} · ${fmtTs(revision.created_at)}${restored}${latest}`;
  }

  async function listRevisions() {
    const revisions = await apiGet(api);
    listed = revisions[0]?.version ?? 0;
    compare.hidden = revisions.length < 2;
    if (!revisions.length) {
      list.textContent = empty;
      return;
    }
    list.className = 'd-flex flex-wrap gap-2';
    list.replaceChildren(
      ...revisions.map((revision) =>
        node(
          'button',
          {
            class: 'btn btn-outline-secondary btn-sm',
            type: 'button',
            'data-revision': String(revision.version),
            'aria-pressed': 'false',
          },
          label(revision),
        ),
      ),
    );
    // The comparison starts from the revision before the newest.
    for (const [select, chosen] of [
      [from, revisions[1]],
      [to, revisions[0]],
    ]) {
      select.replaceChildren(
        ...revisions.map((revision) => new Option(label(revision), revision.version)),
      );
      if (chosen) select.value = String(chosen.version);
    }
  }

  // Revisions report their own failure, so the rest of the page stays readable.
  function load() {
    loading ||= listRevisions()
      .catch((err) => {
        list.className = 'small-muted';
        list.textContent = 'Revisions could not be loaded.';
        toast(status, `Could not load revisions: ${errorText(err)}`, 'warning');
      })
      .finally(() => {
        loading = null;
      });
    return loading;
  }

  function refresh() {
    if (loading) return loading;
    return listed === current() ? Promise.resolve() : load();
  }

  async function revisionText(version) {
    const key = Number(version);
    if (!texts.has(key)) texts.set(key, await apiGet(`${api}/${encodeURIComponent(key)}`));
    return texts.get(key);
  }

  async function show(button) {
    const revision = await revisionText(button.dataset.revision);
    for (const other of list.querySelectorAll('[data-revision]'))
      other.setAttribute('aria-pressed', String(other === button));
    const box = node(
      'div',
      { class: 'alert alert-secondary mb-0' },
      node('div', { class: 'fw-semibold' }, `Version ${revision.version}`),
      node(
        'div',
        { class: 'small-muted text-break' },
        'SHA-256 ',
        node('code', {}, revision.sha256),
      ),
    );
    if (revision.version !== current()) {
      box.append(
        node(
          'div',
          { class: 'd-flex flex-wrap gap-2 mt-2 no-print' },
          node(
            'button',
            {
              class: 'btn btn-sm btn-outline-secondary',
              type: 'button',
              'data-compare-with-current': String(revision.version),
            },
            'Compare with the current text',
          ),
          canRestore()
            ? node(
                'button',
                {
                  class: 'btn btn-sm btn-outline-danger',
                  type: 'button',
                  'data-restore-revision': String(revision.version),
                },
                `Restore version ${revision.version}`,
              )
            : null,
        ),
      );
    }
    const content = node('div', { class: 'mt-2' });
    content.innerHTML = renderRichTextContent(revision.content_html);
    box.append(content);
    preview.replaceChildren(box);
  }

  // The two chosen revisions' text, line by line, as git shows a change.
  async function compareChosen() {
    const before = Number(from.value);
    const after = Number(to.value);
    if (before === after) {
      diff.textContent = 'Choose two different versions to compare.';
      return;
    }
    const [older, newer] = await Promise.all([revisionText(before), revisionText(after)]);
    renderTextDiff(
      diff,
      richTextDiffText(older.content_html),
      richTextDiffText(newer.content_html),
      {
        labels: { before: `version ${before}`, after: `version ${after}` },
      },
    );
  }

  // An earlier revision's text saved as a new revision, after asking.
  async function restore(version) {
    const latest = current();
    const confirmed = await confirmAction({
      title: `Restore version ${version}?`,
      message: `Version ${version}’s text becomes ${text} again, saved as version ${latest + 1}. The text it replaces stays in the history as version ${latest}.`,
      confirmLabel: `Restore version ${version}`,
    });
    if (!confirmed) return;
    const saved = await apiPost(`${api}/${encodeURIComponent(version)}/restore${query}`, {
      expected_content_version: latest,
    });
    preview.replaceChildren();
    diff.replaceChildren();
    await onRestored(saved);
    toast(status, `Version ${version} restored as version ${savedVersion(saved)}.`, 'success');
    await refresh();
  }

  list.addEventListener('click', async (ev) => {
    const button = ev.target.closest('[data-revision]');
    if (!button) return;
    try {
      await show(button);
    } catch (err) {
      toast(status, `Could not open the revision: ${errorText(err)}`, 'danger');
    }
  });

  compare.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    try {
      await compareChosen();
    } catch (err) {
      toast(status, `Could not compare the revisions: ${errorText(err)}`, 'danger');
    }
  });

  swap.addEventListener('click', () => {
    [from.value, to.value] = [to.value, from.value];
    compare.requestSubmit();
  });

  preview.addEventListener('click', async (ev) => {
    const compareButton = ev.target.closest('[data-compare-with-current]');
    const restoreButton = ev.target.closest('[data-restore-revision]');
    if (compareButton) {
      from.value = compareButton.dataset.compareWithCurrent;
      to.value = String(current());
      compare.requestSubmit();
    } else if (restoreButton) {
      const version = Number(restoreButton.dataset.restoreRevision);
      try {
        await restore(version);
      } catch (err) {
        toast(status, `Could not restore version ${version}: ${errorText(err)}`, 'danger');
      }
    }
  });

  return { refresh };
}
