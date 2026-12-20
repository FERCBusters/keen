import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle, pickFilter, filterChips, chosenChips } from './support/page-fixture.mjs';
import { designSystemTableSorting } from './support/design-system-table-sorting.mjs';

const sources = [
  {
    source: 'github',
    label: 'GitHub',
    color: '#000',
    total_events: 1200,
    mapped_events: 1000,
    unmapped_events: 200,
    last_seen: '2026-05-01T00:00:00Z',
  },
  { source: 'aws', label: '', total_events: 3, mapped_events: 3, unmapped_events: 0 },
  { source: '' },
];

function event(i, overrides = {}) {
  return {
    id: `e${i}`,
    timestamp: `2026-05-0${i}T00:00:00Z`,
    summary: `<img src=x onerror=alert(${i})> push ${i}`,
    identifier: 'repo/<b>keen</b>',
    source_url: 'https://github.example/commit/' + i,
    artifact_count: i,
    controls: Array.from({ length: 7 }, (_, n) => ({ id: `c${n}`, ref: `A${n}` })),
    ...overrides,
  };
}

const insights = {
  source: 'github',
  days: 90,
  status: 'quiet',
  window_events: 6000,
  sample_size: 5000,
  sampled: true,
  last_seen: '2026-05-01T00:00:00Z',
  since_last_seconds: 3 * 86400,
  typical_gap_seconds: 3600,
  usual_longest_gap_seconds: 7200,
  quiet_threshold_seconds: 14400,
  baseline_weeks: 16,
  weeks_compared: 5,
  weeks_silent: 1,
  watch: {
    source: 'github',
    sensitivity: 'high',
    muted_until: '2026-05-02T00:00:00Z',
    evaluated_through: null,
  },
  message: 'No events for 3 days; the average is 66.67 events per day over this 90-day window.',
  quiet_periods: [
    {
      start: '2026-04-01T00:00:00Z',
      end: '2026-04-03T00:00:00Z',
      seconds: 172800,
      label: '2 days',
    },
  ],
  daily: [
    { date: '2026-04-29', count: 0 },
    { date: '2026-04-30', count: 4 },
    { date: '2026-05-01', count: 1 },
  ],
  spikes: [{ date: '2026-04-30', count: 4, baseline: 1, ratio: 4 }],
  trend: { recent_7_days: 5, previous_7_days: 10, change_pct: -50 },
  repeated_summaries: [
    {
      pattern: 'push # to <b>main</b>',
      example: 'push 1 to <b>main</b>',
      example_event_id: 'e7',
      count: 3,
      unmapped_count: 2,
      share_pct: 60,
      last_seen: '2026-05-01T00:00:00Z',
    },
  ],
};

async function sourcePage(t, options = {}) {
  const fail = options.fail || {};
  let win;
  const ui = await page(t, 'source', {
    query: options.query ?? '&source=github',
    globals: options.globals,
    // The design system's own header sorting, for tests of the table header.
    ...(options.sorting && {
      vendor: designSystemTableSorting(() => win),
      setup(window) {
        win = window;
      },
    }),
    post: options.post,
    me: options.me || { is_admin: true },
    get: async (u) => {
      const p = u.pathname;
      if (p === '/api/v1/sources') {
        if (fail.sources) throw new Error('down');
        return { items: sources };
      }
      if (p === '/api/v1/events') {
        if (fail.events) throw new Error('Events offline');
        return {
          total: 130,
          items: options.events ?? [
            event(1),
            event(2, {
              identifier: undefined,
              system: 'sys',
              source_url: 'javascript:alert(1)',
              artifact_count: 0,
              controls: [],
            }),
          ],
        };
      }
      if (p === '/api/v1/sources/github/insights') {
        if (fail.insights) throw new Error('down');
        return typeof options.insights === 'function'
          ? options.insights(u)
          : (options.insights ?? insights);
      }
      if (p === '/api/v1/sources/github/effectiveness-measures') {
        if (fail.effectiveness) throw new Error('down');
        return {
          items: options.measures ?? [
            {
              id: 'm1',
              summary: '<b>MTTR</b>',
              metric_key: 'mttr',
              target_display: '< 4 h',
              target_value: 4,
              threshold_operator: 'lt',
              controls: [{ id: 'c1', ref: 'A1' }],
              metric_entries: [
                {
                  source_type: 'github',
                  recorded_at: '2026-01-01',
                  metric_value: 9,
                  value_display: '9 h',
                },
                {
                  source_type: 'github',
                  recorded_at: '2026-02-01',
                  metric_value: 3,
                  value_display: '3 h',
                  period: 'Feb',
                  source_url: 'https://github.example/report',
                  source_title: 'Report <i>Feb</i>',
                  source_reference: 'REF-2',
                  source_event_id: 'e9',
                },
                { source_type: 'jira', recorded_at: '2026-03-01', metric_value: 1 },
              ],
            },
            { id: 'm2', summary: 'Count', metric_entries: [{ source_type: 'jira' }] },
          ],
        };
      }
      if (options.get) return options.get(u);
      throw new Error('Unexpected GET ' + u);
    },
  });
  await settle(
    () =>
      (ui.el('eventResultMeta').textContent &&
        ui.el('eventResultMeta').textContent !== 'Loading') ||
      ui.el('status').textContent,
  );
  return ui;
}

const lastEvents = (ui) =>
  new URL(
    ui.calls.filter((c) => c.url.startsWith('/api/v1/events?')).at(-1).url,
    'https://keen.example',
  );

test('source page shows summary counts, filtered event links and safe event rows', async (t) => {
  const ui = await sourcePage(t);
  assert.match(ui.el('sourceTitle').textContent, /GitHub/);
  assert.equal(ui.document.title, 'Keen - GitHub');
  assert.equal(
    ui.el('sourceMeta').textContent,
    '1,200 events · 1,000 mapped · 200 unmapped · last seen 2026-05-01T00:00:00Z',
  );
  assert.equal(
    ui.el('openEventsLink').getAttribute('href'),
    '/events.html?framework=A&source=github',
  );
  assert.equal(
    ui.el('openUnmappedLink').getAttribute('href'),
    '/events.html?framework=A&source=github&unmapped=true',
  );
  // Administrators get a shortcut to this source's retention settings.
  const retention = [...ui.document.querySelectorAll('a')].find(
    (a) => a.textContent === 'Evidence retention',
  );
  assert.equal(retention.getAttribute('href'), '/admin.html?retention_source=github#retention');
  assert.equal(ui.el('eventResultMeta').textContent, '1-50 of 130');
  const rows = [...ui.el('eventRows').querySelectorAll('tr')];
  assert.equal(ui.el('eventRows').querySelector('img'), null);
  assert.equal(ui.el('eventRows').querySelector('b'), null);
  assert.match(rows[0].textContent, /repo\/<b>keen<\/b>/);
  assert.match(rows[1].textContent, /sys/);
  // Five control badges are shown, with the remainder summarised.
  assert.equal(rows[0].querySelectorAll('a.badge').length, 5);
  assert.match(rows[0].textContent, /\+2/);
  // Only absolute HTTP(S) upstream links are rendered.
  assert.ok(rows[0].querySelector('a[href="https://github.example/commit/1"]'));
  assert.equal(rows[1].querySelector('a[href^="javascript"]'), null);
  assert.equal(rows[1].cells[5].textContent.trim(), '-');
  assert.equal(lastEvents(ui).searchParams.get('source'), 'github');
});

test('event filters normalise dates, persist in the URL and drive paging', async (t) => {
  const ui = await sourcePage(t);
  ui.el('eventQ').value = '  deploy ';
  ui.el('eventStartDate').value = '2026-05-31';
  ui.el('eventEndDate').value = '2026-05-01';
  ui.el('eventLimit').value = '100';
  ui.el('eventUnmapped').checked = true;
  ui.el('sourceEventFilters').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => lastEvents(ui).searchParams.get('q') === 'deploy');
  const sent = lastEvents(ui).searchParams;
  // Reversed dates are swapped into a usable range.
  assert.equal(sent.get('start_date'), '2026-05-01');
  assert.equal(sent.get('end_date'), '2026-05-31');
  assert.equal(sent.get('unmapped'), 'true');
  assert.equal(sent.get('limit'), '100');
  assert.match(
    ui.window.location.search,
    /q=deploy.*start_date=2026-05-01.*unmapped=true.*limit=100/,
  );
  const button = (host, name) => ui.el(host).querySelector(`[data-pager="${name}"]`);
  // The pager pages what is shown, so it waits for the filtered list.
  await settle(() => ui.el('eventResultMeta').textContent === '1-100 of 130');
  button('eventPagerTop', 'next').click();
  await settle(() => lastEvents(ui).searchParams.get('offset') === '100');
  // Previous becomes available once the second page has loaded.
  await settle(() => !button('eventPagerTop', 'prev').disabled);
  assert.equal(button('eventPagerBottom', 'next').disabled, true);
  assert.equal(button('eventPagerBottom', 'last').disabled, true);
  button('eventPagerBottom', 'first').click();
  await settle(() => lastEvents(ui).searchParams.get('offset') === '0');
  ui.el('eventReset').click();
  await settle(() => !lastEvents(ui).searchParams.has('q'));
  assert.equal(ui.el('eventUnmapped').checked, false);
  assert.equal(ui.el('eventStartDate').value, '');
});

test('initial URL filters are validated before use', async (t) => {
  const ui = await sourcePage(t, {
    query: '&source=github&q=x&start_date=bad&limit=7&offset=-3&unmapped=yes',
  });
  const sent = lastEvents(ui).searchParams;
  assert.equal(sent.get('limit'), '50');
  assert.equal(sent.get('offset'), '0');
  assert.equal(sent.get('unmapped'), 'true');
  assert.equal(ui.el('eventStartDate').value, '');
  assert.equal(ui.el('eventUnmapped').checked, true);
});

test('effectiveness measures show the latest entry recorded against this source', async (t) => {
  const ui = await sourcePage(t);
  ui.el('sourceRelatedTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => ui.el('sourceEffectivenessView').querySelectorAll('tbody tr').length === 2);
  assert.match(ui.window.location.search, /tab=related/);
  // The measures are a card of the source's Related items, the last tab.
  assert.deepEqual(
    [...ui.document.querySelectorAll('main .nav-tabs button')].map((b) => b.id),
    ['sourceEventsTab', 'sourceInsightsTab', 'sourceVisualisationsTab', 'sourceRelatedTab'],
  );
  assert.equal(ui.el('sourceRelatedTab').textContent, 'Related items');
  const card = ui.el('sourceEffectivenessCard');
  assert.equal(card.closest('#sourceRelatedPane') !== null, true);
  assert.equal(
    card.querySelector('.mosp-related-card-title').textContent,
    'Effectiveness measures',
  );
  assert.equal(card.querySelector('.mosp-related-card-count').textContent, '2');
  assert.deepEqual(
    [...card.querySelectorAll('th')].map((th) => th.textContent),
    ['Measure', 'Target', 'Latest matching value', 'Controls'],
  );
  assert.deepEqual(
    [...card.querySelectorAll('.mosp-related-card-tools a')].map((a) => [
      a.textContent,
      a.getAttribute('href'),
    ]),
    [['Open effectiveness measures', '/isms.html?tab=effectiveness&framework=A']],
  );
  const [first, second] = ui.el('sourceEffectivenessView').querySelectorAll('tbody tr');
  assert.equal(ui.el('sourceEffectivenessView').querySelector('b'), null);
  assert.equal(ui.el('sourceEffectivenessView').querySelector('i'), null);
  assert.match(first.textContent, /3 h/);
  assert.match(first.textContent, /Meets target/);
  assert.match(first.textContent, /Feb/);
  assert.match(first.textContent, /REF-2/);
  assert.ok(first.querySelector('a[href="https://github.example/report"]'));
  assert.match(first.querySelector('a.font-monospace').getAttribute('href'), /event\.html\?id=e9/);
  assert.match(first.querySelector('code').textContent, /mttr/);
  assert.equal(first.querySelectorAll('td')[1].textContent, '< 4 h');
  assert.match(second.textContent, /Count/);
  assert.equal(second.querySelectorAll('td')[1].textContent, '-');
  assert.match(card.textContent, /Measures with metric entries recorded against github\./);
  // Switching back clears the tab parameter; the tab loads once.
  ui.el('sourceEventsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.doesNotMatch(ui.window.location.search, /tab=/);
  ui.el('sourceVisualisationsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.match(ui.window.location.search, /tab=visualisations/);
  const before = ui.calls.length;
  ui.el('sourceRelatedTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.equal(ui.calls.length, before);
});

test('addresses naming the tab, old or new, load it immediately; empty and failed loads are explained', async (t) => {
  const empty = await sourcePage(t, { query: '&source=github&tab=effectiveness', measures: [] });
  await settle(() =>
    /No effectiveness measures have metric entries for github/.test(
      empty.el('sourceEffectivenessView').textContent,
    ),
  );
  const named = await sourcePage(t, { query: '&source=github&tab=related' });
  await settle(() => named.el('sourceEffectivenessView').querySelector('table'));
  const failed = await sourcePage(t, {
    query: '&source=github&tab=effectiveness-measures',
    fail: { effectiveness: true },
  });
  await settle(() =>
    /Failed to load effectiveness measures/.test(failed.el('sourceEffectivenessView').textContent),
  );
});

test('readers without ISMS access do not see source effectiveness measures', async (t) => {
  const ui = await sourcePage(t, { me: { can_view_events: true } });
  assert.ok(ui.el('sourceRelatedTabItem').classList.contains('d-none'));
  assert.ok(
    ![...ui.document.querySelectorAll('a')].some((a) => a.textContent === 'Evidence retention'),
  );
  ui.el('sourceRelatedTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.ok(!ui.calls.some((c) => c.url.includes('/effectiveness-measures')));
});

test('source summary and event failures are reported', async (t) => {
  const ui = await sourcePage(t, { fail: { sources: true, events: true } });
  assert.equal(ui.el('sourceMeta').textContent, 'Source summary unavailable.');
  await settle(() =>
    /Failed to load source events: Events offline/.test(ui.el('status').textContent),
  );
  assert.match(ui.el('eventRows').textContent, /Failed to load source events/);
  const empty = await sourcePage(t, { events: [] });
  assert.match(empty.el('eventRows').textContent, /No events match this source/);
});

test('a source page without a source name explains how to open one', async (t) => {
  const ui = await sourcePage(t, { query: '' });
  assert.equal(ui.el('status').textContent, 'Missing source name.');
  assert.ok(!ui.calls.some((c) => c.url.startsWith('/api/v1/events')));
});

async function sourcesPage(t, options = {}) {
  const ui = await page(t, 'sources', {
    query: options.query || '',
    get: async (u) => {
      if (u.pathname === '/api/v1/sources') {
        if (options.fail) throw new Error('Offline');
        return { items: options.items || sources.slice(0, 2) };
      }
      throw new Error('Unexpected GET ' + u);
    },
  });
  await settle(
    () =>
      ui.el('rows').querySelector('td:not([colspan])') ||
      /No sources|Failed/.test(ui.el('rows').textContent),
  );
  return ui;
}

test('sources list links each source and its unmapped events', async (t) => {
  const ui = await sourcesPage(t);
  const rows = [...ui.el('rows').querySelectorAll('tr')];
  assert.equal(rows.length, 2);
  const links = [...rows[0].querySelectorAll('a.btn')].map((a) => a.getAttribute('href'));
  assert.deepEqual(links, [
    '/source.html?framework=A&source=github',
    '/source.html?framework=A&source=github&unmapped=true',
  ]);
  assert.match(rows[0].textContent, /1200[\s\S]*1000[\s\S]*200/);
  ui.el('sourcesVisualisationsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.match(ui.window.location.search, /tab=visualisations/);
  ui.el('sourcesRegisterTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  assert.doesNotMatch(ui.window.location.search, /tab=/);
  ui.el('reload').click();
  await settle(() => ui.calls.filter((c) => c.url.startsWith('/api/v1/sources')).length === 2);
});

test('the sources list can be filtered by name with an escaped filter label', async (t) => {
  const ui = await sourcesPage(t, { query: '&source=AWS' });
  assert.equal(ui.el('rows').querySelectorAll('tr').length, 1);
  assert.match(ui.el('sourcesFilter').textContent, /Filtered: AWS/);
  const none = await sourcesPage(t, { query: '&source=<b>zzz</b>' });
  assert.equal(none.el('sourcesFilter').querySelector('b'), null);
  assert.match(none.el('rows').textContent, /No sources match "<b>zzz<\/b>"/);
  assert.equal(none.el('rows').querySelector('b'), null);
});

test('the register narrows by several source types, a name and coverage, keeping the address current', async (t) => {
  const ui = await sourcesPage(t, { query: '&type=aws,retired' });
  const shown = () =>
    [...ui.el('rows').querySelectorAll('tr td[data-sort]:first-child')].map(
      (td) => td.dataset.sort,
    );
  assert.deepEqual(shown(), ['aws']);
  assert.deepEqual(chosenChips(ui, 'sourceTypes'), [
    ['aws', 'aws'],
    ['retired', 'retired'],
  ]);
  assert.deepEqual(filterChips(ui, 'sourceTypes'), [
    ['aws', 'aws'],
    ['retired', 'retired'],
    ['github', 'GitHub (github)'],
  ]);
  assert.match(ui.el('sourcesFilter').textContent, /Filtered: 2 source types/);

  pickFilter(ui, 'sourceTypes', 'github');
  assert.deepEqual(shown(), ['github', 'aws']);
  const address = () => new URL(ui.window.location.href).searchParams;
  assert.equal(address().get('source'), 'aws,retired,github');
  assert.equal(address().has('type'), false);

  ui.el('sourcesCoverage').value = 'unmapped';
  ui.el('sourcesCoverage').dispatchEvent(new ui.window.Event('change'));
  assert.deepEqual(shown(), ['github']);
  assert.equal(address().get('coverage'), 'unmapped');
  ui.el('sourcesCoverage').value = 'none';
  ui.el('sourcesCoverage').dispatchEvent(new ui.window.Event('change'));
  assert.deepEqual(shown(), ['aws']);

  // The name filter reads labels as well as source keys.
  ui.el('sourcesCoverage').value = '';
  ui.el('sourcesCoverage').dispatchEvent(new ui.window.Event('change'));
  ui.el('sourcesSearch').value = 'hub';
  ui.el('sourcesSearch').dispatchEvent(new ui.window.Event('input'));
  assert.deepEqual(shown(), ['github']);
  assert.equal(address().get('q'), 'hub');
  assert.match(ui.el('sourcesFilter').textContent, /name contains “hub”/);
  ui.el('sourcesSearch').value = 'nothing';
  ui.el('sourcesSearch').dispatchEvent(new ui.window.Event('input'));
  assert.match(
    ui.el('rows').textContent,
    /No sources match "3 source types; name contains “nothing”"/,
  );
});

test('the name filter reads source labels as well as keys', async (t) => {
  const ui = await sourcesPage(t, {
    items: [
      {
        source: 'github',
        label: 'Code host',
        total_events: 1,
        mapped_events: 1,
        unmapped_events: 0,
      },
      { source: 'aws', label: '', total_events: 1, mapped_events: 1, unmapped_events: 0 },
    ],
  });
  ui.el('sourcesSearch').value = 'code';
  ui.el('sourcesSearch').dispatchEvent(new ui.window.Event('input'));
  assert.deepEqual(
    [...ui.el('rows').querySelectorAll('td[data-sort]:first-child')].map((td) => td.dataset.sort),
    ['github'],
  );
});

test('filters set in the address narrow the register when it loads', async (t) => {
  const ui = await sourcesPage(t, { query: '&q=git&coverage=mapped' });
  assert.equal(ui.el('rows').querySelectorAll('tr').length, 1);
  assert.equal(ui.el('sourcesSearch').value, 'git');
  assert.equal(ui.el('sourcesCoverage').value, 'mapped');
  const unknown = await sourcesPage(t, { query: '&coverage=weird' });
  assert.equal(unknown.el('sourcesCoverage').value, '');
  assert.equal(unknown.el('rows').querySelectorAll('tr').length, 2);
});

test('source list failures are reported', async (t) => {
  const ui = await sourcesPage(t, { fail: true });
  assert.match(ui.el('status').textContent, /Failed to load sources: Offline/);
});

test('metric source links on the source page only allow web or Keen URLs', async (t) => {
  const entry = (source_url) => ({
    source_type: 'github',
    recorded_at: '2026-02-01',
    metric_value: 3,
    value_display: '3 h',
    source_url,
    source_title: 'Report',
  });
  const ui = await sourcePage(t, {
    query: '&source=github&tab=effectiveness',
    measures: [
      { id: 'm1', summary: 'Scripted', metric_entries: [entry('javascript:alert(1)')] },
      {
        id: 'm2',
        metric: 'Data',
        metric_entries: [entry('data:text/html,<script>alert(1)</script>')],
      },
      { id: 'm3', metric: 'Protocol-relative', metric_entries: [entry('//evil.example/x')] },
      { id: 'm4', metric: 'Web', metric_entries: [entry('https://reports.example/1')] },
    ],
  });
  ui.el('sourceRelatedTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => ui.el('sourceEffectivenessView').querySelectorAll('tbody tr').length === 4);
  const hrefs = [...ui.el('sourceEffectivenessView').querySelectorAll('tbody tr')].map((row) =>
    [...row.querySelectorAll('a')].find((a) => a.textContent === 'Report').getAttribute('href'),
  );
  assert.deepEqual(hrefs, ['#', '#', '#', 'https://reports.example/1']);
});

test('a quiet source shows a notice, marks the Insights tab and explains its rhythm', async (t) => {
  const ui = await sourcePage(t);
  await settle(() => ui.el('sourceInsightStatus'));
  assert.ok(ui.calls.some((c) => c.url === '/api/v1/sources/github/insights?framework=A&days=90'));
  assert.equal(ui.el('sourceQuietNotice').hidden, false);
  assert.match(
    ui.el('sourceQuietMessage').textContent,
    /GitHub has gone quiet\. No events for 3 days/,
  );
  assert.equal(ui.el('status').style.display, 'none');
  ui.el('sourceQuietOpen').click();
  assert.equal(ui.el('sourceInsightsBadge').hidden, false);
  assert.equal(ui.el('sourceInsightStatus').textContent, 'Quiet');
  assert.match(
    ui.el('sourceInsightsMeta').textContent,
    /6,000 events in the last 90 days \(repeated summaries use the most recent 5,000\)/,
  );
  const text = ui.el('sourceInsights').textContent;
  assert.match(text, /3 days ago/);
  assert.match(
    text,
    /Median gap: 1 hour; 90% of the gaps in the last 16 weeks are at most 2 hours/,
  );
  assert.match(text, /Events at this time in 4 of the 5 nearby weeks compared/);
  assert.match(text, /high sensitivity; muted until 2026-05-02T00:00:00Z/);
  assert.match(text, /5 in the last 7 days, down 50% on the 7 days before/);
  assert.match(text, /2 days/);
  const bars = ui.el('sourceInsights').querySelectorAll('.source-insight-bar');
  assert.equal(bars.length, 3);
  assert.ok(bars[0].classList.contains('is-empty'));
  assert.equal(bars[1].style.height, '100%');
  assert.match(bars[1].getAttribute('href'), /start_date=2026-04-30&end_date=2026-04-30/);
  const repeat = ui.el('sourceInsights').querySelector('a[title="Open an example event"]');
  assert.equal(repeat.querySelector('b'), null);
  assert.match(repeat.textContent, /push 1 to <b>main<\/b>/);
  assert.match(repeat.getAttribute('href'), /event\.html\?id=e7&framework=A/);
  assert.match(text, /spike|×4/);
});
test('active and empty sources show no notice; the window selector reloads insights', async (t) => {
  const active = await sourcePage(t, {
    insights: {
      ...insights,
      status: 'active',
      message: 'Last event 10 minutes ago.',
      quiet_periods: [],
      spikes: [],
      repeated_summaries: [],
    },
  });
  await settle(() => active.el('sourceInsightStatus'));
  assert.equal(active.el('sourceQuietNotice').hidden, true);
  assert.equal(active.el('sourceInsightsBadge').hidden, true);
  assert.match(
    active.el('sourceInsights').textContent,
    /No unusually long gaps.*No day stands out.*No summary repeats/s,
  );
  active.el('sourceInsightsDays').value = '30';
  active.el('sourceInsightsDays').dispatchEvent(new active.window.Event('change'));
  await settle(() => active.calls.some((c) => c.url.endsWith('/insights?framework=A&days=30')));
  const empty = await sourcePage(t, {
    insights: {
      status: 'no_events',
      message: 'This source has no events yet.',
      daily: [],
      trend: {},
    },
  });
  await settle(() => empty.el('sourceInsightStatus'));
  assert.equal(empty.el('sourceInsightStatus').textContent, 'No events');
  assert.match(
    empty.el('sourceInsights').textContent,
    /needs at least 3 events in the last 0 weeks/,
  );
  assert.match(empty.el('sourceInsights').textContent, /no silence to compare at the moment/);
  assert.doesNotMatch(empty.el('sourceInsights').textContent, /Anomaly watch/);
  const failed = await sourcePage(t, { fail: { insights: true } });
  await settle(() => failed.el('sourceInsights').textContent.includes('Failed'));
  assert.equal(failed.el('status').style.display, 'none');
});
test('a source muted until someone unmutes it says so', async (t) => {
  const forever = await sourcePage(t, {
    insights: {
      ...insights,
      watch: { ...insights.watch, muted_until: null, muted_forever: true },
    },
  });
  await settle(() => forever.el('sourceInsightStatus'));
  assert.match(
    forever.el('sourceInsights').textContent,
    /high sensitivity; muted until someone unmutes it/,
  );
});
test('a source whose collection fails says so; a usual lull and an unwatched source do not', async (t) => {
  const failing = await sourcePage(t, {
    insights: {
      ...insights,
      status: 'failing',
      message: 'No events for 3 days, and every connection of the last run failed.',
      watch: { ...insights.watch, sensitivity: 'normal', muted_until: null },
    },
  });
  await settle(() => failing.el('sourceInsightStatus'));
  assert.equal(failing.el('sourceInsightStatus').textContent, 'Collection failing');
  assert.equal(failing.el('sourceQuietNotice').hidden, false);
  assert.match(
    failing.el('sourceQuietMessage').textContent,
    /^GitHub is not being collected\. No events for 3 days/,
  );
  assert.equal(failing.el('sourceInsightsBadge').hidden, false);
  assert.match(failing.el('sourceInsights').textContent, /normal sensitivity(?!;)/);
  for (const [status, label] of [
    ['usual_lull', 'Usual lull'],
    ['paused', 'Collection paused'],
    ['disabled', 'Not collected'],
  ]) {
    const calm = await sourcePage(t, { insights: { ...insights, status } });
    await settle(() => calm.el('sourceInsightStatus'));
    assert.equal(calm.el('sourceInsightStatus').textContent, label);
    assert.equal(calm.el('sourceQuietNotice').hidden, true);
    assert.equal(calm.el('sourceInsightsBadge').hidden, true);
  }
});
test('a source with too little history says so, whatever retention kept', async (t) => {
  for (const [history_from, said] of [
    [
      '2026-04-28T00:00:00Z',
      /Too little history to compare: Keen holds this source's events from 2026-04-28T00:00:00Z; it compares earlier weeks once it holds 3 weeks/,
    ],
    [null, /Keen holds only events retention keeps for audits and incidents/],
  ]) {
    const ui = await sourcePage(t, {
      insights: { ...insights, history_short: true, history_from },
    });
    await settle(() => ui.el('sourceInsightStatus'));
    assert.match(ui.el('sourceInsights').textContent, said);
  }
  const calm = await sourcePage(t, {
    insights: { ...insights, status: 'active', weeks_compared: 0, history_short: false },
  });
  await settle(() => calm.el('sourceInsightStatus'));
  assert.match(calm.el('sourceInsights').textContent, /no silence to compare at the moment/);
});
test('the insights tab deep link opens that tab', async (t) => {
  const ui = await sourcePage(t, { query: '&source=github&tab=insights' });
  await settle(() => ui.el('sourceInsightStatus'));
  assert.ok(ui.el('sourceInsightsTab'));
});

test('source insight drilldown supports multi-selection and story creation', async (t) => {
  const posted = [],
    navigated = [];
  const ui = await sourcePage(t, {
    query: '&source=github&start_date=2026-05-01&end_date=2026-05-01',
    globals: { location: { assign: (url) => navigated.push(url), search: '?source=github' } },
    post: async (url, body) => {
      posted.push({ url: url.pathname, body });
      return { id: 'story-1' };
    },
  });
  const all = ui.el('selectAll');
  all.checked = true;
  all.dispatchEvent(new ui.window.Event('change', { bubbles: true }));
  assert.equal(ui.el('selectionBar').hidden, false);
  assert.match(ui.el('selectionBar').textContent, /2 selected/);
  const row = ui.el('eventRows').querySelector('tr');
  row.dispatchEvent(new ui.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  assert.equal(ui.el('rowMenu').hidden, false);
  ui.document.querySelector('[data-story-title]').value = 'Review feed';
  ui.document.querySelector('[data-create-story]').click();
  await settle(() => navigated.length === 1);
  assert.equal(posted[0].url, '/api/v1/stories');
  assert.deepEqual(JSON.parse(JSON.stringify(posted[0].body)), {
    title: 'Review feed',
    items: [
      { kind: 'event', entity_id: 'e1' },
      { kind: 'event', entity_id: 'e2' },
    ],
  });
  assert.equal(ui.el('selectionBar').hidden, true);
});

test('source events: select all in the sortable header and sort by a column', async (t) => {
  const rows = (ui) =>
    [...ui.el('eventRows').querySelectorAll('tr[data-event-id]')].map((tr) => tr.dataset.eventId);
  const header = (ui, name) =>
    [...ui.document.querySelectorAll('thead th')].find((th) => th.textContent.trim() === name);
  // Identifiers run opposite to time, so sorting by the wrong column shows.
  const events = [event(1, { id: 'z1' }), event(2, { id: 'a2' }), event(3, { id: 'm3' })];
  for (const me of [{ is_admin: true }, { can_view_events: true }]) {
    const ui = await sourcePage(t, { me, events, sorting: true });
    if (me.is_admin) {
      ui.el('selectAll').click();
      assert.match(ui.el('selectionBar').textContent, /3 selected/);
      assert.deepEqual(rows(ui), ['z1', 'a2', 'm3']);
    }
    header(ui, 'Time').click();
    assert.deepEqual(rows(ui), ['z1', 'a2', 'm3']);
    header(ui, 'Time').click();
    assert.deepEqual(rows(ui), ['m3', 'a2', 'z1']);
    header(ui, 'Event UUID').click();
    assert.deepEqual(rows(ui), ['a2', 'm3', 'z1']);
  }
});

test('source selection obeys story and incident permissions and feature availability', async (t) => {
  const rightClick = (page) =>
    page
      .el('eventRows')
      .querySelector('tr')
      .dispatchEvent(
        new page.window.MouseEvent('contextmenu', { bubbles: true, cancelable: true }),
      );
  const reader = await sourcePage(t, { me: { can_view_events: true } });
  assert.equal(reader.el('selectHeader').hidden, true);
  assert.equal(reader.document.querySelector('[data-select-event]'), null);
  rightClick(reader);
  assert.equal(reader.el('rowMenu').hidden, true);
  // Without stories and incidents nothing is selected, and an administrator's
  // menu still offers the event's own actions.
  const admin = await sourcePage(t, {
    me: { is_admin: true, features: { enabled: { stories: false, incidents: false } } },
  });
  assert.equal(admin.el('selectHeader').hidden, true);
  assert.equal(admin.document.querySelector('[data-select-event]'), null);
  rightClick(admin);
  const menu = admin.el('rowMenu');
  assert.equal(menu.hidden, false);
  assert.equal(admin.el('selectionBar').hidden, true);
  assert.deepEqual(
    [...menu.querySelectorAll('.dropdown-item:not([hidden])')].map((item) => item.textContent),
    ['Create mapping from this event', 'Sample this event into audit'],
  );
  // Nothing can be selected, so neither Clear selection nor its rule shows.
  assert.equal(menu.querySelector('.dropdown-divider').hidden, true);
  const eventId = admin.el('eventRows').querySelector('tr').dataset.eventId;
  assert.equal(
    menu.querySelector('[data-mapping-action]').getAttribute('href'),
    `/admin.html?framework=A&from_event=${eventId}#evidence-config`,
  );
  // With stories off, an incident manager still selects events for incidents.
  const ui = await sourcePage(t, {
    me: { is_admin: true, features: { enabled: { stories: false } } },
  });
  assert.equal(ui.el('selectHeader').hidden, false);
  const bar = ui.el('selectionBar');
  assert.equal(bar.querySelector('[data-story-actions]').hidden, true);
  assert.equal(bar.querySelector('[data-incident-actions]').hidden, false);
});

test('batched source insights distinguish daily volume from gaps', async (t) => {
  const ui = await sourcePage(t, {
    insights: {
      ...insights,
      days: 7,
      window_events: 35,
      average_events_per_day: 5,
      typical_gap_seconds: 0,
      usual_longest_gap_seconds: 86400,
      message: 'Five per day.',
    },
  });
  await settle(() => ui.el('sourceInsights').textContent.includes('Average activity'));
  const text = ui.el('sourceInsights').textContent;
  assert.match(text, /5 events per day over this 7-day window/);
  assert.match(text, /Median gap: under a minute/);
  assert.match(text, /Events may arrive in batches/);
  assert.doesNotMatch(text, /one every|several a minute/);
});
