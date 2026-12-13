// Selecting events on the Events page to start a story or an incident with
// them, or to add them to one. Story authors see the story actions and
// incident managers the incident actions. The selection survives paging and
// filtering until it is cleared or used.
//
// A row's right-click menu also acts on that one event: administrators create
// a mapping rule from it, and auditors sample it into an audit, as the event's
// own page does.
import {
  errorText,
  apiGet,
  apiPost,
  canSampleIntoAudit,
  esc,
  node,
  toast,
  withFramework,
} from '/app.js';
import { canMapEvents, mappingRuleHref, sampleEventIntoAudit } from '/pages/event-actions.js';
import { featureEnabled } from '/pages/feature-availability.js';
import { canManageIncidents, incidentHref } from '/pages/incident-related.js';

// A story holds up to 200 events and an incident 500, so one selection fits
// either.
export const MAX_SELECTED = 200;

export function createEventSelection({ me, framework, tbody, bar, menu, statusEl }) {
  const stories = Boolean(
    featureEnabled(me, 'stories') && (me?.is_admin || me?.can_manage_stories),
  );
  const incidents = canManageIncidents(me);
  const enabled = stories || incidents;
  // What the menu offers for the one event under the pointer.
  const mapping = canMapEvents(me);
  const sampling = canSampleIntoAudit(me, 'event');
  const menuEnabled = enabled || mapping || sampling;
  const mappingLink = menu?.querySelector('[data-mapping-action]');
  let menuEvent = null; // the event the menu was opened on
  const selected = new Map(); // event id -> summary
  const count = bar?.querySelector('[data-selection-count]');
  const titleInput = bar?.querySelector('[data-story-title]');
  const targetSelect = bar?.querySelector('[data-story-target]');
  const incidentTitle = bar?.querySelector('[data-incident-title]');
  const incidentTarget = bar?.querySelector('[data-incident-target]');
  // Each chooser's list is read once, however often it is opened; a failed
  // read is tried again on the next.
  let storiesLoading = null;
  let incidentsLoading = null;

  // Each group of actions shows only to those who may use it.
  for (const host of [bar, menu].filter(Boolean)) {
    for (const el of host.querySelectorAll('[data-story-actions]')) el.hidden = !stories;
    for (const el of host.querySelectorAll('[data-incident-actions]')) el.hidden = !incidents;
    for (const el of host.querySelectorAll('[data-selection-actions]')) el.hidden = !enabled;
    for (const el of host.querySelectorAll('[data-mapping-action]')) el.hidden = !mapping;
    for (const el of host.querySelectorAll('[data-sample-action]')) el.hidden = !sampling;
    // The rule between the selection's actions and the event's own.
    for (const el of host.querySelectorAll('[data-event-actions-divider]'))
      el.hidden = !(enabled && (mapping || sampling));
  }

  function storyUrl(id) {
    return withFramework(`/story.html?id=${encodeURIComponent(id)}`, framework);
  }

  function syncRows() {
    for (const box of tbody.querySelectorAll('[data-select-event]'))
      box.checked = selected.has(box.value);
    const all = document.getElementById('selectAll');
    if (all) {
      const boxes = [...tbody.querySelectorAll('[data-select-event]')];
      all.checked = boxes.length > 0 && boxes.every((box) => box.checked);
      all.indeterminate = !all.checked && boxes.some((box) => box.checked);
    }
  }

  function render() {
    bar.hidden = selected.size === 0;
    if (count) count.textContent = `${selected.size} selected`;
    if (titleInput && !titleInput.value && selected.size) {
      const [first] = selected.values();
      titleInput.placeholder = first ? `Story about “${first.slice(0, 60)}”` : 'Story title';
    }
    syncRows();
  }

  function toggle(id, summary, on) {
    if (on) {
      if (selected.size >= MAX_SELECTED && !selected.has(id)) {
        toast(
          statusEl,
          `Up to ${MAX_SELECTED} events can be selected at once; the selection is full.`,
          'warning',
        );
        return;
      }
      selected.set(id, summary);
    } else selected.delete(id);
    render();
  }

  function clear() {
    selected.clear();
    render();
  }

  function items(ids = [...selected.keys()]) {
    return ids.map((id) => ({ kind: 'event', entity_id: id }));
  }

  // Take what was sent out of the selection; events ticked meanwhile stay.
  function sent(ids) {
    for (const id of ids) selected.delete(id);
    render();
  }

  // A link to what the selection was added to, after the status message.
  function openLink(href, label) {
    const link = node('a', { href, class: 'ms-2' }, label);
    statusEl?.append(link);
  }

  // The bar holding Create story shows only while events are selected, and its
  // title field always has a placeholder.
  async function createStory() {
    const title = (titleInput.value || titleInput.placeholder).trim();
    try {
      const story = await apiPost(`/api/v1/stories?framework=${encodeURIComponent(framework)}`, {
        title,
        items: items(),
      });
      clear();
      location.assign(storyUrl(story.id));
    } catch (error) {
      toast(statusEl, `Failed to create the story: ${errorText(error)}`, 'danger');
    }
  }

  async function readStories() {
    try {
      const data = await apiGet('/api/v1/stories?status=open&limit=200');
      const own = data.items.filter((story) => story.can_edit);
      targetSelect.innerHTML =
        '<option value="">Choose a story</option>' +
        own
          .map((story) => `<option value="${esc(story.id)}">${esc(story.title)}</option>`)
          .join('');
    } catch (error) {
      storiesLoading = null;
      toast(statusEl, `Failed to list stories: ${errorText(error)}`, 'danger');
    }
  }

  function loadStories() {
    if (targetSelect) storiesLoading ||= readStories();
  }

  async function addToStory() {
    const id = targetSelect?.value;
    if (!id || !selected.size) return;
    const ids = [...selected.keys()];
    try {
      const story = await apiGet(`/api/v1/stories/${encodeURIComponent(id)}`);
      const saved = await apiPost(
        `/api/v1/stories/${encodeURIComponent(id)}/items?framework=${encodeURIComponent(framework)}`,
        { items: items(ids), expected_version: story.version },
      );
      sent(ids);
      toast(statusEl, `Added to the story “${saved.title}”.`, 'success');
      openLink(storyUrl(saved.id), 'Open the story');
    } catch (error) {
      toast(statusEl, `Failed to add to the story: ${errorText(error)}`, 'danger');
    }
  }

  // An incident starts with the selected events and the title its manager
  // gives it: the events' own text, which their sources wrote, never names it.
  async function startIncident() {
    const title = incidentTitle.value.trim();
    if (!title) {
      toast(statusEl, 'Give the incident a title to start it.', 'warning');
      incidentTitle.focus();
      return;
    }
    try {
      const incident = await apiPost(
        `/api/v1/incidents?framework=${encodeURIComponent(framework)}`,
        { title, event_ids: [...selected.keys()] },
      );
      clear();
      location.assign(incidentHref(incident, framework));
    } catch (error) {
      toast(statusEl, `Failed to start the incident: ${errorText(error)}`, 'danger');
    }
  }

  // The chooser offers the incidents that still need attention, as an
  // event's own Incidents tab does.
  async function readIncidents() {
    try {
      const data = await apiGet('/api/v1/incidents?limit=200');
      const open = data.items.filter((incident) => incident.status !== 'resolved');
      // Titles can repeat, so each says its status too.
      incidentTarget.replaceChildren(
        node('option', { value: '' }, open.length ? 'Choose an incident' : 'No open incidents'),
        ...open.map((incident) =>
          node(
            'option',
            { value: incident.id },
            `${incident.title} (${incident.status_label || incident.status})`,
          ),
        ),
      );
    } catch (error) {
      incidentsLoading = null;
      toast(statusEl, `Failed to list incidents: ${errorText(error)}`, 'danger');
    }
  }

  function loadIncidents() {
    if (incidentTarget) incidentsLoading ||= readIncidents();
  }

  async function addToIncident() {
    const id = incidentTarget?.value;
    if (!id || !selected.size) return;
    const ids = [...selected.keys()];
    try {
      // The incident as it is now: adding keeps what it holds, and the
      // version guards against a save made in between.
      const incident = await apiGet(`/api/v1/incidents/${encodeURIComponent(id)}`);
      const saved = await apiPost(
        `/api/v1/incidents/${encodeURIComponent(id)}/records?framework=${encodeURIComponent(framework)}`,
        { records: items(ids), expected_version: incident.version },
      );
      sent(ids);
      toast(statusEl, `Added to the incident “${saved.title}”.`, 'success');
      openLink(incidentHref(saved, framework), 'Open the incident');
    } catch (error) {
      toast(statusEl, `Failed to add to the incident: ${errorText(error)}`, 'danger');
    }
  }

  function hideMenu() {
    menu.hidden = true;
  }

  function showMenu(ev, row) {
    ev.preventDefault();
    const id = row.dataset.eventId;
    if (enabled && !selected.has(id))
      toggle(id, row.querySelector('[data-event-summary]')?.textContent, true);
    for (const el of menu.querySelectorAll('[data-selection-count]'))
      el.textContent = String(selected.size);
    // The event's own summary: the row shows a shortened one.
    menuEvent = { id, summary: row.querySelector('.story-select-cell').dataset.summary };
    mappingLink.href = mappingRuleHref(id, framework);
    menu.hidden = false;
    menu.style.left = `${ev.pageX}px`;
    menu.style.top = `${ev.pageY}px`;
    menu.querySelector('.dropdown-item:not([hidden])')?.focus();
  }

  // What each menu action does: most move to the bar's field for it.
  const ACTIONS = {
    create: () => {
      bar?.scrollIntoView({ block: 'nearest' });
      titleInput?.focus();
    },
    add: () => {
      loadStories();
      targetSelect?.focus();
    },
    'start-incident': () => {
      bar?.scrollIntoView({ block: 'nearest' });
      incidentTitle?.focus();
    },
    'add-incident': () => {
      loadIncidents();
      incidentTarget?.focus();
    },
    sample: () => sampleEventIntoAudit({ me, event: menuEvent, framework, statusEl }),
    clear,
  };

  if (enabled) {
    tbody.addEventListener('change', (ev) => {
      // The rows hold no other form controls.
      const box = ev.target.closest('[data-select-event]');
      const row = box.closest('tr[data-event-id]');
      toggle(box.value, row?.querySelector('[data-event-summary]')?.textContent, box.checked);
    });
    document.getElementById('selectAll')?.addEventListener('change', (ev) => {
      // Each toggle redraws the header box, so read its state once.
      const on = ev.target.checked;
      for (const box of tbody.querySelectorAll('[data-select-event]')) {
        const row = box.closest('tr[data-event-id]');
        toggle(box.value, row?.querySelector('[data-event-summary]')?.textContent, on);
      }
    });
    bar?.querySelector('[data-clear-selection]')?.addEventListener('click', clear);
    // A button is held while its request runs, so a second click sends nothing.
    const act = (selector, work) => {
      const button = bar?.querySelector(selector);
      button?.addEventListener('click', async () => {
        button.disabled = true;
        try {
          await work();
        } finally {
          button.disabled = false;
        }
      });
    };
    if (stories) {
      act('[data-create-story]', createStory);
      act('[data-add-to-story]', addToStory);
      targetSelect?.addEventListener('focus', loadStories);
    }
    if (incidents) {
      act('[data-start-incident]', startIncident);
      act('[data-add-to-incident]', addToIncident);
      incidentTarget?.addEventListener('focus', loadIncidents);
    }
  }
  if (menu && menuEnabled) {
    tbody.addEventListener('contextmenu', (ev) => {
      const row = ev.target.closest('tr[data-event-id]');
      if (!row || !tbody.contains(row)) return;
      showMenu(ev, row);
    });
    menu.addEventListener('click', (ev) => {
      const item = ev.target.closest('.dropdown-item');
      if (!item) return;
      hideMenu();
      // The mapping link has no action of its own: the browser follows it.
      const action = item.dataset.menuAction;
      if (Object.hasOwn(ACTIONS, action)) ACTIONS[action]();
    });
    document.addEventListener('click', (ev) => {
      if (!menu.hidden && !menu.contains(ev.target)) hideMenu();
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') hideMenu();
    });
  }
  const header = document.getElementById('selectHeader');
  if (header) header.hidden = !enabled;

  return {
    enabled,
    columns: enabled ? 1 : 0,
    cellHtml(event) {
      // Header sorting reads each row's cells by header position, and the
      // hidden selection header still holds the first one.
      // The cell also carries the event's summary for the row's menu.
      const summary = String(event.summary);
      if (!enabled)
        return `<td class="story-select-cell" data-summary="${esc(summary)}" hidden></td>`;
      return `<td class="story-select-cell" data-summary="${esc(summary)}"><input class="form-check-input" type="checkbox" data-select-event value="${esc(event.id)}" aria-label="Select ${esc(summary.slice(0, 80) || 'event')}"></td>`;
    },
    rendered: syncRows,
    clear,
  };
}
