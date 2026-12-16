// The incidents that include a record, relate to it or bear on a control or
// clause, shown on the record's own page. Incident managers add the record to
// an open incident or start an incident with it; controls and clauses are
// chosen on the incident's own page, so their list has no forms.
import { featureEnabled } from '/pages/feature-availability.js';
import {
  errorText,
  apiGet,
  apiPost,
  fmtTs,
  getCurrentFramework,
  node,
  relatedCard,
  updateRelatedCard,
  withFramework,
} from '/app.js';

// What each kind of record is called in a sentence.
export const INCIDENT_NOUNS = {
  event: 'event',
  story: 'story',
  document: 'document',
  asset: 'asset',
  risk: 'risk',
  control: 'control',
  clause: 'clause',
};

// How a new incident names the record it starts with.
const START_WITH = {
  event: (id) => ({ event_ids: [id] }),
  story: (id) => ({ story_ids: [id] }),
  document: (id) => ({ relationships: [{ target_type: 'document', target_id: id }] }),
  asset: (id) => ({ relationships: [{ target_type: 'asset', target_id: id }] }),
  risk: (id) => ({ relationships: [{ target_type: 'risk', target_id: id }] }),
};

export function canViewIncidents(me) {
  return featureEnabled(me, 'incidents') && Boolean(me?.is_admin || me?.can_view_incidents);
}

export function canManageIncidents(me) {
  return canViewIncidents(me) && Boolean(me?.is_admin || me?.can_manage_incidents);
}

export function incidentHref(incident, framework = getCurrentFramework()) {
  return withFramework(`/incident.html?id=${encodeURIComponent(incident.id)}`, framework);
}

// Resolved incidents are grey; every other status still needs attention.
export function statusBadge(incident) {
  return node(
    'span',
    { class: `badge ${incident.status === 'resolved' ? 'text-bg-secondary' : 'text-bg-warning'}` },
    incident.status_label,
  );
}

// The phase an incident is in, beside its status.
export function phaseBadge(incident) {
  return node('span', { class: 'badge text-bg-info' }, `Phase ${incident.phase}`);
}

// "Coordinator alice · updated …", for one line under an incident's title.
export function incidentDetail(incident) {
  const coordinator = incident.coordinator
    ? `Coordinator ${incident.coordinator.username}`
    : 'No coordinator';
  return `${coordinator} · updated ${fmtTs(incident.updated_at)}`;
}

function listNode(incidents, kind, framework) {
  if (!incidents.length)
    return node(
      'p',
      { class: 'small-muted mb-0' },
      `No incident includes this ${INCIDENT_NOUNS[kind]} yet.`,
    );
  return node(
    'ul',
    { class: 'list-group mb-0' },
    ...incidents.map((incident) =>
      node(
        'li',
        { class: 'list-group-item text-break', 'data-incident-id': incident.id },
        node(
          'a',
          { class: 'fw-semibold me-1', href: incidentHref(incident, framework) },
          incident.title,
        ),
        statusBadge(incident),
        node('div', { class: 'small-muted' }, incidentDetail(incident)),
      ),
    ),
  );
}

function formsNode(kind) {
  const noun = INCIDENT_NOUNS[kind];
  const choice = node(
    'select',
    { class: 'form-select', id: 'incidentRelatedChoice', required: '' },
    node('option', { value: '' }, 'Loading open incidents'),
  );
  return node(
    'div',
    {},
    node(
      'form',
      { class: 'row g-2 align-items-end mt-3', 'data-incident-add': '' },
      node(
        'div',
        { class: 'col-12 col-md' },
        node(
          'label',
          { class: 'form-label', for: 'incidentRelatedChoice' },
          `Add this ${noun} to an incident`,
        ),
        choice,
      ),
      node(
        'div',
        { class: 'col-12 col-md-auto' },
        node('button', { class: 'btn btn-outline-primary', type: 'submit' }, 'Add to incident'),
      ),
    ),
    node(
      'form',
      { class: 'row g-2 align-items-end mt-1', 'data-incident-start': '' },
      node(
        'div',
        { class: 'col-12 col-md' },
        node(
          'label',
          { class: 'form-label', for: 'incidentRelatedTitle' },
          'Or start an incident with it',
        ),
        node('input', {
          class: 'form-control',
          id: 'incidentRelatedTitle',
          maxlength: '256',
          required: '',
          placeholder: 'What is happening',
        }),
      ),
      node(
        'div',
        { class: 'col-12 col-md-auto' },
        node('button', { class: 'btn btn-outline-warning', type: 'submit' }, 'Start an incident'),
      ),
    ),
  );
}

/**
 * Show the incidents that include a record, in `host`.
 *
 * The list loads when `trigger`, the tab it is on, is first shown, or
 * straight away without one. `onLoad` receives the incidents each time.
 * Answers `{ load, refresh }`, or null for a reader who cannot see incidents.
 */
export function mountIncidentRelated({
  me,
  kind,
  id,
  host,
  trigger = null,
  framework = getCurrentFramework(),
  onLoad = () => {},
}) {
  if (!id || !INCIDENT_NOUNS[kind] || !canViewIncidents(me)) return null;
  const manage = Boolean(START_WITH[kind]) && canManageIncidents(me);
  const list = node('div', {}, node('p', { class: 'small-muted mb-0' }, 'Loading incidents'));
  const status = node('div', { class: 'small mt-2', role: 'status' });
  const forms = manage ? formsNode(kind) : null;
  host.replaceChildren(list, status, ...(forms ? [forms] : []));
  let loaded = null;
  let included = new Set();

  function say(message, tone) {
    status.className = `small mt-2 text-${tone}`;
    status.textContent = message;
  }

  async function loadChoices() {
    const select = forms.querySelector('#incidentRelatedChoice');
    try {
      const data = await apiGet('/api/v1/incidents?limit=200');
      const open = data.items.filter((i) => i.status !== 'resolved' && !included.has(i.id));
      select.replaceChildren(
        node(
          'option',
          { value: '' },
          open.length ? 'Choose an open incident' : 'No other open incidents',
        ),
        ...open.map((i) =>
          node('option', { value: i.id, 'data-version': String(i.version) }, i.title),
        ),
      );
    } catch (error) {
      select.replaceChildren(node('option', { value: '' }, 'Incidents could not be listed'));
      say(`Could not list incidents: ${errorText(error)}`, 'danger');
    }
  }

  async function refresh() {
    try {
      const data = await apiGet(
        `/api/v1/incidents/related/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`,
      );
      included = new Set(data.items.map((i) => i.id));
      list.replaceChildren(listNode(data.items, kind, framework));
      onLoad(data.items);
    } catch {
      loaded = null;
      list.replaceChildren(
        node(
          'p',
          { class: 'small-muted mb-0' },
          'Incidents are unavailable with your current access.',
        ),
      );
      return;
    }
    if (forms) await loadChoices();
  }

  function load() {
    loaded ||= refresh();
    return loaded;
  }

  forms?.querySelector('[data-incident-add]').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const option = forms.querySelector('#incidentRelatedChoice').selectedOptions[0];
    if (!option?.value) return;
    try {
      await apiPost(
        `/api/v1/incidents/${encodeURIComponent(option.value)}/records?framework=${encodeURIComponent(framework)}`,
        { records: [{ kind, entity_id: id }], expected_version: Number(option.dataset.version) },
      );
    } catch (error) {
      say(`Could not add it to the incident: ${errorText(error)}`, 'danger');
      await loadChoices();
      return;
    }
    await refresh();
    say(`Added to ${option.textContent}.`, 'success');
  });
  forms?.querySelector('[data-incident-start]').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const title = forms.querySelector('#incidentRelatedTitle');
    if (!title.value.trim()) return;
    let incident;
    try {
      incident = await apiPost(`/api/v1/incidents?framework=${encodeURIComponent(framework)}`, {
        title: title.value.trim(),
        ...START_WITH[kind](id),
      });
    } catch (error) {
      say(`Could not start the incident: ${errorText(error)}`, 'danger');
      return;
    }
    title.value = '';
    await refresh();
    say(`Started the incident ${incident.title}.`, 'success');
  });

  if (trigger) {
    trigger.addEventListener('shown.bs.tab', load);
    if (trigger.classList.contains('active')) load();
  } else load();
  return { load, refresh };
}

/**
 * The card of a record's Related items listing the incidents that include
 * it, or null for a reader who cannot see incidents.
 */
export function incidentsCard({ me, kind, id, framework, trigger }) {
  const host = node('div', { id: 'relatedIncidents' });
  const card = relatedCard({
    id: 'relatedIncidentsCard',
    title: 'Incidents',
    description: `Incidents that include this ${INCIDENT_NOUNS[kind]}.`,
    body: host,
    wide: true,
  });
  const mounted = mountIncidentRelated({
    me,
    kind,
    id,
    framework,
    host,
    trigger,
    onLoad: (incidents) => updateRelatedCard(card, { count: incidents.length }),
  });
  return mounted ? card : null;
}
