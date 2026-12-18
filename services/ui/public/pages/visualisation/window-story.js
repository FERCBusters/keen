// A story from a window of the histogram: the events between two instants,
// under the page's filters, with the viewer's annotation as the first note.
// A window with more events than a story holds becomes an event range, which
// keeps the window and its filters, with a sample of its first and last events.
import { errorText, apiGet, apiPost, fmtTs, toast, withFramework } from '/app.js';
import { featureEnabled } from '/pages/feature-availability.js';

// The items a story holds, as the API refuses more.
export const WINDOW_STORY_LIMIT = 200;
// How many of a range's newest and of its oldest events the story samples.
export const RANGE_SAMPLE = 15;
const RANGE_LISTS = ['source', 'control', 'clause', 'rule'];

// The window and filters an events request names, as an event range keeps them.
export function rangeOf(url) {
  const params = url.searchParams;
  const range = { start_ts: params.get('start_ts'), end_ts: params.get('end_ts') };
  // The page writes each filter once; a repeated one is read as one list.
  for (const name of RANGE_LISTS) {
    const values = params.getAll(name);
    if (values.length) range[name] = values.join(',');
  }
  const conditions = params.getAll('f');
  if (conditions.length) range.f = conditions;
  if (params.get('unmapped') === 'true') range.unmapped = true;
  return range;
}

export function windowStoryTitle(startTs, endTs) {
  return `Events from ${fmtTs(startTs)} to ${fmtTs(endTs)}`;
}

export function createWindowStory({ me, framework, button, panel, statusEl, applyScope }) {
  const enabled = Boolean(
    featureEnabled(me, 'stories') && (me?.is_admin || me?.can_manage_stories),
  );
  const title = panel?.querySelector('[data-window-title]');
  const note = panel?.querySelector('[data-window-note]');
  const label = panel?.querySelector('[data-window]');
  let current = null;
  let autoTitle = '';

  function describe(window) {
    const parts = [`${fmtTs(window.start_ts)} - ${fmtTs(window.end_ts)}`];
    if (Number.isFinite(Number(window.total))) parts.push(`${window.total} events`);
    if (window.source) parts.push(`source ${window.source}`);
    return parts.join(' · ');
  }

  // The window a story would cover: the histogram zoom, or a bar.
  function update(window) {
    current = window && window.start_ts && window.end_ts ? { ...window } : null;
    if (button) button.classList.toggle('d-none', !(enabled && current));
    if (!current || !enabled) {
      if (panel) panel.hidden = true;
      return;
    }
    if (label) label.textContent = describe(current);
    if (title && (!title.value || title.value === autoTitle)) {
      autoTitle = windowStoryTitle(current.start_ts, current.end_ts);
      title.value = autoTitle;
    }
  }

  // The panel opens from the story button, shown only with a window to take,
  // or from a bar the page picks once stories are enabled; its Create button
  // is hidden with it whenever the window is cleared.
  function open() {
    panel.hidden = false;
    note?.focus();
  }

  async function create() {
    const url = new URL('/api/v1/events', 'https://keen.invalid');
    url.searchParams.set('framework', framework);
    url.searchParams.set('start_ts', current.start_ts);
    url.searchParams.set('end_ts', current.end_ts);
    url.searchParams.set('limit', String(WINDOW_STORY_LIMIT));
    applyScope?.(url);
    // A bar names one source; it replaces any source filter from the page.
    if (current.source) url.searchParams.set('source', current.source);
    try {
      const data = await apiGet(url.pathname + url.search);
      const items = [];
      const annotation = String(note?.value || '').trim();
      if (annotation) {
        items.push({
          kind: 'note',
          label: 'Annotation',
          note: annotation,
          occurred_at: current.start_ts,
        });
      }
      // The annotation takes one of the story's items.
      const room = WINDOW_STORY_LIMIT - items.length;
      let events = data.items.slice(0, room);
      const ranged = data.total > room;
      if (ranged) {
        items.push({ kind: 'event_range', range: rangeOf(url) });
        const oldest = new URL(url);
        oldest.searchParams.set('limit', String(RANGE_SAMPLE));
        oldest.searchParams.set('offset', String(Math.max(data.total - RANGE_SAMPLE, 0)));
        const first = await apiGet(oldest.pathname + oldest.search);
        const newest = data.items.slice(0, RANGE_SAMPLE);
        const seen = new Set(newest.map((event) => event.id));
        events = [...newest, ...first.items.filter((event) => !seen.has(event.id))];
      }
      items.push(...events.map((event) => ({ kind: 'event', entity_id: event.id })));
      if (!items.length) {
        toast(
          statusEl,
          'No events in this window; add an annotation to start a story anyway.',
          'warning',
        );
        return;
      }
      const story = await apiPost(`/api/v1/stories?framework=${encodeURIComponent(framework)}`, {
        title:
          String(title?.value || '').trim() || windowStoryTitle(current.start_ts, current.end_ts),
        items,
      });
      if (ranged) {
        toast(
          statusEl,
          `The window holds ${data.total} events, more than a story holds. The story keeps it as an event range, with ${events.length} of its first and last events.`,
          'info',
        );
      }
      location.assign(withFramework(`/story.html?id=${encodeURIComponent(story.id)}`, framework));
    } catch (error) {
      toast(statusEl, `Failed to create the story: ${errorText(error)}`, 'danger');
    }
  }

  button?.addEventListener('click', open);
  panel?.querySelector('[data-window-create]')?.addEventListener('click', create);
  panel?.querySelector('[data-window-cancel]')?.addEventListener('click', () => {
    panel.hidden = true;
  });
  if (button) button.classList.add('d-none');
  return { enabled, update, open, create };
}
