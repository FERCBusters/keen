import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';

// Keen's additions to the design-system navbar: grouped risk and ISMS menus,
// Help, framework reconciliation and the account-aware notification bell.
const LINKS = [
  ['Controls', '/controls.html?framework=A'],
  ['Clauses', '/clauses.html?framework=A'],
  ['Events', '/events.html?framework=A'],
  ['Risks', '/risks.html?framework=A'],
  ['Audits', '/audits.html?framework=A'],
];

// The navbar markup the design system renders for these links, with its
// Account link and Logout button.
function navbarHtml(links, account) {
  const items = links
    .map(
      ([label, href, attrs = 'data-nav-fw="1"', active = '']) =>
        `<li class="nav-item"><a class="nav-link${active}" ${attrs} href="${href}">${label}</a></li>`,
    )
    .join('');
  return `<nav class="navbar"><ul class="navbar-nav me-auto">${items}</ul>
    <select id="navFrameworkSelect" disabled><option>Loading</option></select>
    <div class="mosp-nav-actions">${account ? '<a class="btn btn-sm btn-light me-2" href="/account.html">Account</a>' : ''}
    <button class="btn btn-sm btn-outline-light" id="navLogout" type="button">Logout</button></div></nav>`;
}

const CATALOG = {
  items: [{ slug: 'A', name: 'Framework A', has_clauses: true }],
  default: 'A',
};

async function shell(
  t,
  {
    links = LINKS,
    account = true,
    publishesMe = false,
    catalog = CATALOG,
    catalogRequest,
    me = { is_admin: true, user: 'admin' },
    url = 'https://keen.example/controls.html?framework=A',
    globals = {},
    apiPost,
    vendor = {},
  } = {},
) {
  let win;
  const seen = { config: null, catalogRequests: [], events: [] };
  const ui = await loadUi('app.js', {
    html: '<div id="navbar"></div>',
    url,
    globals,
    setup(window) {
      win = window;
      window.addEventListener('keen:framework-catalog-changed', (event) =>
        seen.events.push(JSON.parse(JSON.stringify(event.detail))),
      );
    },
    vendor: {
      getUiConfig: (overrides) => ({
        nav: {},
        framework: {},
        auth: {},
        bell: {},
        storage: { frameworkKey: 'keen_framework' },
        ...(overrides || {}),
      }),
      initCollapsibleFilterSections: () => {},
      getCurrentFramework: () => new URL(win.location.href).searchParams.get('framework') || '',
      getLoadedFrameworkCatalog: () => catalog,
      apiGet: async (path) => {
        seen.catalogRequests.push(path);
        if (!catalogRequest) throw new Error('Unexpected GET ' + path);
        return catalogRequest(path);
      },
      apiPost: apiPost ?? (async () => ({})),
      initNavbar: async (config) => {
        seen.config = config;
        // The design system publishes the account, renders the navbar, then
        // waits on its own requests before it returns.
        if (publishesMe) win.mospMe = me;
        win.document.getElementById('navbar').innerHTML = navbarHtml(links, account);
        await new Promise((resolve) => win.setTimeout(resolve, 0));
        seen.whileWaiting = win.document.getElementById('navbar').innerHTML;
        return me;
      },
      ...vendor,
    },
  });
  t.after(ui.close);
  const result = await ui.api.initNavbar();
  const nav = ui.document.getElementById('navbar');
  const topLevel = () =>
    [...nav.querySelectorAll('ul.navbar-nav > li')].map((li) =>
      li.querySelector('a').textContent.trim(),
    );
  const menu = (id) =>
    [...nav.querySelectorAll(`[aria-labelledby="${id}"] a`)].map((a) => [
      a.textContent.trim(),
      a.getAttribute('href'),
    ]);
  return { ...ui, me: result, nav, seen, topLevel, menu, window: win };
}

test('the design system receives the Stories, Incidents and Anomalies links for accounts that may read them, the Map and Chat', async (t) => {
  const ui = await shell(t);
  assert.deepEqual(JSON.parse(JSON.stringify(ui.seen.config.links)), [
    {
      key: 'stories',
      label: 'Stories',
      href: '/stories.html',
      requireAny: ['is_admin', 'can_view_stories'],
      words: 'narratives timelines activity',
    },
    // Incidents are also for the people named on one.
    {
      key: 'incidents',
      label: 'Incidents',
      href: '/incidents.html',
      requireAny: ['is_admin', 'can_view_incidents'],
      words: 'breaches response activity',
    },
    // The Map names no permission: it shows each person their own records.
    { key: 'map', label: 'Map', href: '/map.html', words: 'graph relationships links' },
    // Chat is for accounts that may use Keen chat while it is enabled.
    {
      key: 'chat',
      label: 'Chat',
      href: '/chat.html',
      requireAny: ['can_chat'],
      words: 'assistant ask',
    },
    // Anomalies come last; the Activity menu places them beside Sources.
    {
      key: 'anomalies',
      label: 'Anomalies',
      href: '/anomalies.html',
      requireAny: ['is_admin', 'can_view_anomalies'],
      words: 'spikes quiet alerts unusual activity',
    },
  ]);
});

test('the design system links carry the other names search finds them by', async (t) => {
  const ui = await shell(t, {
    vendor: {
      getUiConfig: (overrides) => ({
        nav: {},
        framework: {},
        auth: {},
        bell: {},
        storage: { frameworkKey: 'keen_framework' },
        links: [
          { key: 'events', label: 'Events', href: '/events.html' },
          { key: 'other', label: 'Other', href: '/other.html' },
        ],
        ...(overrides || {}),
      }),
    },
  });
  const links = JSON.parse(JSON.stringify(ui.seen.config.links));
  assert.deepEqual(links[0], {
    key: 'events',
    label: 'Events',
    href: '/events.html',
    words: 'evidence logs activity',
  });
  // A link Keen gives no other names is passed on as it is.
  assert.deepEqual(links[1], { key: 'other', label: 'Other', href: '/other.html' });
});

test('the search dialog is for everyone, finds pages, and offers events only to their readers', async (t) => {
  const ui = await shell(t, {
    vendor: {
      getUiConfig: (overrides) => ({
        nav: {},
        framework: {},
        auth: {},
        bell: {},
        storage: { frameworkKey: 'keen_framework' },
        search: {
          enabled: true,
          datalistEndpoint: '/api/v1/me/saved-searches',
          requireAny: ['is_admin', 'can_view_events'],
        },
        ...(overrides || {}),
      }),
    },
  });
  const search = ui.seen.config.search;
  // The design system's saved shortcuts stay as they are.
  assert.equal(search.enabled, true);
  assert.equal(search.datalistEndpoint, '/api/v1/me/saved-searches');
  assert.equal(search.results, true);
  assert.deepEqual(Array.from(search.requireAny), []);
  assert.equal(search.targetPath, '/events.html');
  assert.equal(search.targetLabel, 'Search events for “{query}”');
  // Being an administrator is not enough while evidence is switched off:
  // /me then reports can_view_events false.
  assert.deepEqual(Array.from(search.targetRequireAny), ['can_view_events']);
  // Links the navigation hides, by permission, catalogue or feature, are not offered.
  assert.equal(search.navigationSkip, '[hidden], [data-feature-hidden]');
  const reader = { can_view_events: true };
  const other = { is_admin: true };
  assert.equal(search.placeholder(reader), 'Search pages, shortcuts or events');
  assert.equal(search.placeholder(other), 'Search pages and shortcuts');
  assert.match(search.help(reader), /The last result searches events for your words\.$/);
  assert.doesNotMatch(search.help(other), /events/);
  assert.equal(search.help(null), search.help(other));
  // Without design-system defaults the dialog is configured all the same.
  assert.equal(ui.api.navSearch(undefined).results, true);
});

test('Help, Settings and the bell carry the other names search finds them by', async (t) => {
  const ui = await shell(t);
  assert.equal(
    ui.nav.querySelector('[data-keen-documentation]').dataset.searchWords,
    'documentation handbook guide manual',
  );
  assert.match(
    ui.nav.querySelector('[aria-labelledby="navAccount"] a[href="/account.html"]').dataset
      .searchWords,
    /preferences/,
  );
  assert.deepEqual(
    Array.from(ui.api.bellItems({ is_admin: true }), (item) => item.words),
    ['inbox', 'discussions questions', 'mapping rules suggestions'],
  );
});

test('risk and ISMS pages are grouped into menus that keep the framework', async (t) => {
  const ui = await shell(t);

  assert.deepEqual(ui.topLevel(), [
    'Controls',
    'Clauses',
    'Activity',
    'Risks',
    'ISMS',
    'Audits',
    'Help',
  ]);
  assert.deepEqual(ui.menu('riskAssessmentsDropdown'), [
    ['Risks dashboard', '/risks.html?framework=A'],
    ['Add a risk', '/risk-wizard.html?framework=A'],
    ['PESTLE(E) method', '/pestle.html?framework=A'],
    ['Keen Mitigator', '/mitigator.html?framework=A'],
  ]);
  assert.deepEqual(ui.menu('ismsDropdown'), [
    ['ISMS overview', '/isms.html?framework=A'],
    ['Objectives', '/isms.html?tab=objectives&framework=A'],
    ['SWOT analysis', '/swot.html?framework=A'],
    ['Legal register', '/legal-register.html?framework=A'],
    ['Effectiveness measures', '/isms.html?tab=effectiveness&framework=A'],
    ['Quizzes', '/quizzes.html?framework=A'],
    ['Policies & processes', '/isms.html?tab=documents&framework=A'],
    ['Organisation chart', '/isms.html?tab=org&framework=A'],
    ['Asset matrix', '/isms.html?tab=assets&framework=A'],
    ['Licences', '/isms.html?tab=licenses&framework=A'],
    ['People & vendors / 3rd parties', '/assurance.html?framework=A'],
    ['Access control matrix', '/isms.html?tab=access&framework=A'],
    ['Minutes of meetings', '/isms.html?tab=meetings&framework=A'],
    ['Statement of Applicability', '/statement-of-applicability.html?framework=A'],
  ]);
  // Each item names what search finds it by, among them the words people use.
  const words = (label) =>
    [...ui.nav.querySelectorAll('.dropdown-menu a')].find((a) => a.textContent.trim() === label)
      .dataset.searchWords;
  assert.match(words('PESTLE(E) method'), /\bpestlee\b/);
  assert.match(words('Policies & processes'), /\bdocuments\b/);
  assert.match(words('Quizzes'), /\bquiz\b/);
  assert.match(words('Statement of Applicability'), /\bsoa\b/);
  assert.ok(
    [...ui.nav.querySelectorAll('.dropdown-menu a.dropdown-item')]
      .filter((a) => a.closest('#riskAssessmentsDropdown + ul, #ismsDropdown + ul'))
      .every((a) => a.dataset.searchWords),
  );
  // The menus are built as elements; the Mitigator keeps its icon.
  const mitigator = ui.nav.querySelector('a[href^="/mitigator.html"]');
  assert.equal(mitigator.className, 'dropdown-item d-inline-flex align-items-center gap-2');
  assert.equal(mitigator.querySelector('img').getAttribute('src'), '/keen-mitigator-64.png');
  assert.equal(mitigator.querySelector('img').getAttribute('alt'), '');
  assert.equal(ui.nav.querySelectorAll('#ismsDropdown + ul hr.dropdown-divider').length, 1);
  assert.equal(
    ui.nav.querySelector('#riskAssessmentsDropdown').getAttribute('aria-expanded'),
    'false',
  );
  const help = ui.nav.querySelector('[data-keen-documentation]');
  assert.equal(help.closest('li').className, 'nav-item');
  assert.deepEqual(
    [help.getAttribute('href'), help.target, help.rel, help.getAttribute('aria-haspopup')],
    ['/help/', '_blank', 'noopener noreferrer', 'dialog'],
  );
  assert.equal(help.dataset.helpTopic, 'page');

  // A second page module on the same document shares the navbar.
  assert.equal(await ui.api.initNavbar(), ui.me);
  assert.equal(ui.nav.querySelectorAll('[data-keen-documentation]').length, 1);
  assert.equal(ui.nav.querySelectorAll('#ismsDropdown').length, 1);
});

test('the PESTLE(E) link is hidden with the PESTLE(E) feature, not with CIA risks', async (t) => {
  const item = (ui) =>
    [...ui.nav.querySelectorAll('[aria-labelledby="riskAssessmentsDropdown"] a')].find(
      (a) => a.textContent.trim() === 'PESTLE(E) method',
    ).parentElement;
  const noPestle = await shell(t, {
    me: { is_admin: true, user: 'a', features: { enabled: { pestle: false } } },
  });
  assert.ok(item(noPestle).hasAttribute('data-feature-hidden'));
  const noCia = await shell(t, {
    me: { is_admin: true, user: 'a', features: { enabled: { risk_cia: false } } },
  });
  assert.ok(!item(noCia).hasAttribute('data-feature-hidden'));
});

test('without risk access the ISMS menu still joins the navigation', async (t) => {
  const ui = await shell(t, {
    links: LINKS.filter(([label]) => label !== 'Risks'),
  });
  assert.equal(ui.nav.querySelector('#riskAssessmentsDropdown'), null);
  assert.ok(ui.topLevel().includes('ISMS'));
  assert.equal(ui.menu('ismsDropdown').length, 14);
});

test('an ISMS link supplied by the design system is used as it is', async (t) => {
  const ui = await shell(t, { links: [...LINKS, ['ISMS', '/isms.html?framework=A']] });
  assert.equal(ui.nav.querySelector('#ismsDropdown'), null);
  assert.equal(ui.topLevel().filter((label) => label === 'ISMS').length, 1);
});

test('events, sources, stories and incidents are one Activity menu where Events was', async (t) => {
  const ui = await shell(t, {
    links: [
      ['Controls', '/controls.html?framework=A'],
      ['Incidents', '/incidents.html?framework=A'],
      ['Events', '/events.html?framework=A'],
      ['Risks', '/risks.html?framework=A'],
      ['Stories', '/stories.html?framework=A', 'data-nav-fw="1"', ' active'],
      ['Sources', '/sources.html?framework=A'],
      ['Map', '/map.html?framework=A'],
    ],
  });
  // The menu takes the place of the first of its links, in its own order.
  assert.deepEqual(ui.topLevel(), ['Controls', 'Activity', 'Risks', 'ISMS', 'Map', 'Help']);
  assert.deepEqual(ui.menu('activityDropdown'), [
    ['Events', '/events.html?framework=A'],
    ['Sources', '/sources.html?framework=A'],
    ['Stories', '/stories.html?framework=A'],
    ['Incidents', '/incidents.html?framework=A'],
  ]);
  // The page's own entry is marked, and so is the menu that holds it.
  const toggle = ui.nav.querySelector('#activityDropdown');
  assert.equal(toggle.className, 'nav-link dropdown-toggle active');
  // The item is marked for assistive technology without Bootstrap's highlight.
  assert.equal(ui.nav.querySelectorAll('[aria-labelledby="activityDropdown"] .active').length, 0);
  assert.equal(
    ui.nav.querySelector('[aria-labelledby="activityDropdown"] [aria-current="page"]').textContent,
    'Stories',
  );
  assert.ok(
    [...ui.nav.querySelectorAll('[aria-labelledby="activityDropdown"] a')].every(
      (a) => a.classList.contains('dropdown-item') && !a.classList.contains('nav-link'),
    ),
  );
  // The links keep what framework reconciliation reads.
  assert.equal(ui.nav.querySelector('[aria-labelledby="activityDropdown"] a').dataset.navFw, '1');
});

test('the Activity menu holds only what the switched-on features allow', async (t) => {
  const links = [
    ['Events', '/events.html?framework=A'],
    ['Stories', '/stories.html?framework=A'],
    ['Audits', '/audits.html?framework=A'],
  ];
  const some = await shell(t, {
    links,
    me: { is_admin: true, user: 'a', features: { enabled: { stories: false } } },
  });
  assert.deepEqual(some.menu('activityDropdown'), [['Events', '/events.html?framework=A']]);
  const none = await shell(t, {
    links,
    me: { is_admin: true, user: 'a', features: { enabled: { stories: false, evidence: false } } },
  });
  assert.equal(none.nav.querySelector('#activityDropdown'), null);
  assert.ok(!none.topLevel().includes('Activity'));
  assert.ok(none.topLevel().includes('Audits'));
  // An account that may open none of them gets no menu.
  const without = await shell(t, { links: [['Audits', '/audits.html?framework=A']] });
  assert.equal(without.nav.querySelector('#activityDropdown'), null);
});

test('Settings and Logout are one Account menu, keeping the sign-out button', async (t) => {
  const ui = await shell(t);
  const toggle = ui.nav.querySelector('#navAccount');
  assert.equal(toggle.textContent, 'Account');
  assert.equal(toggle.dataset.bsToggle, 'dropdown');
  const items = [...ui.nav.querySelectorAll('[aria-labelledby="navAccount"] li')];
  assert.deepEqual(
    items.map((li) => li.firstElementChild.className),
    ['dropdown-item', 'dropdown-divider', 'dropdown-item'],
  );
  assert.deepEqual(
    [items[0].firstElementChild.textContent, items[0].firstElementChild.getAttribute('href')],
    ['Settings', '/account.html'],
  );
  assert.equal(items[2].firstElementChild.id, 'navLogout');
  assert.equal(
    ui.nav.querySelector('#navAccountWrap').closest('.mosp-nav-actions'),
    ui.nav.querySelector('.mosp-nav-actions'),
  );
  // Without an account link, Logout stays where the design system put it.
  const bare = await shell(t, { account: false });
  assert.equal(bare.nav.querySelector('#navAccount'), null);
  assert.equal(bare.nav.querySelector('#navLogout').className, 'btn btn-sm btn-outline-light');
});

test('the navbar takes its menus as soon as it is rendered, not when initNavbar returns', async (t) => {
  const links = [...LINKS, ['Home', '/index.html'], ['Stories', '/stories.html?framework=A']];
  const early = await shell(t, { links, publishesMe: true });
  // Nothing the menus gather is ever painted on its own.
  const waiting = early.document.createElement('div');
  waiting.innerHTML = early.seen.whileWaiting;
  const top = [...waiting.querySelectorAll('ul.navbar-nav > li > a')].map((a) =>
    a.textContent.trim(),
  );
  assert.deepEqual(top, ['Controls', 'Clauses', 'Activity', 'Risks', 'ISMS', 'Audits', 'Help']);
  assert.ok(waiting.querySelector('[aria-labelledby="navAccount"] #navLogout'));
  // Shaping again once initNavbar returns leaves the navbar as it was.
  for (const part of ['ul.navbar-nav', '.mosp-nav-actions']) {
    assert.equal(early.nav.querySelector(part).outerHTML, waiting.querySelector(part).outerHTML);
  }
  assert.equal(early.nav.querySelectorAll('#activityDropdown, #navAccount').length, 2);
  // Reconciling a retired framework afterwards leaves the menu toggles alone.
  const retired = await shell(t, {
    links: links.map(([label, href]) => [label, href.replace('framework=A', 'framework=OLD')]),
    url: 'https://keen.example/events.html?framework=OLD',
    publishesMe: true,
  });
  assert.equal(retired.window.location.search, '?framework=A');
  assert.deepEqual(retired.topLevel(), top);
  for (const id of ['activityDropdown', 'riskAssessmentsDropdown', 'ismsDropdown']) {
    assert.equal(retired.nav.querySelector(`#${id}`).getAttribute('href'), '#');
  }
  assert.deepEqual(retired.menu('activityDropdown'), [
    ['Events', '/events.html?framework=A'],
    ['Stories', '/stories.html?framework=A'],
  ]);
  // A design system that does not publish the account first is shaped when it returns.
  const late = await shell(t, { links });
  assert.doesNotMatch(late.seen.whileWaiting, /activityDropdown/);
  assert.deepEqual(late.topLevel(), top);
});

test('the Home link to the explorer is removed and other Home pages stay', async (t) => {
  const ui = await shell(t, {
    links: [['Home', '/index.html'], ['Home', '/home.html'], ...LINKS],
  });
  const homes = [...ui.nav.querySelectorAll('a')].filter((a) => a.textContent === 'Home');
  assert.deepEqual(
    homes.map((a) => a.getAttribute('href')),
    ['/home.html'],
  );
});

test('the account shell turns off account caching and asks the bell for the right summary', async (t) => {
  const ui = await shell(t);
  const config = ui.seen.config;
  assert.equal(config.auth.meCacheMs, 0);
  assert.equal(config.brandIcon, '/keen-mitigator-64.png');
  assert.equal(config.nav.expandClass, 'navbar-expand-lg');
  // Audits start from the Audits page: the design system's Start audit
  // button is replaced by nothing.
  assert.equal(config.nav.extraHtml, '');
  assert.deepEqual([config.framework.selectMinChars, config.framework.selectMaxChars], [14, 19]);
  const summary = config.bell.summaryEndpoint;
  assert.equal(summary({ is_admin: true }), '/api/v1/comments/summary');
  assert.equal(summary({ is_admin: false }), '/api/v1/comments/summary');
  assert.equal(summary({ is_admin: true, features: { enabled: { comments: false } } }), '');
});

test('a framework no longer enabled gives way to the default, everywhere on the page', async (t) => {
  const stored = new Map();
  const ui = await shell(t, {
    url: 'https://keen.example/controls.html?framework=OLD#evidence',
    catalog: null,
    catalogRequest: async () => ({
      items: [
        { slug: 'A', name: 'Framework A', has_clauses: false },
        { slug: 'OLD', name: 'Retired framework', enabled: false },
      ],
      default: 'A',
    }),
    links: [
      ['Controls', '/controls.html?framework=OLD'],
      ['Clauses', '/clauses.html?framework=OLD'],
      ['Guide', 'https://docs.example/guide?framework=OLD', ''],
      ['Account', '/account.html', ''],
    ],
    globals: { localStorage: { setItem: (key, value) => stored.set(key, value) } },
  });

  assert.deepEqual(ui.seen.catalogRequests, ['/api/v1/frameworks']);
  assert.equal(ui.window.location.search, '?framework=A');
  assert.equal(ui.window.location.hash, '#evidence');
  // The design system's getCurrentFramework reads these globals.
  assert.equal(ui.window.mospFramework, 'A');
  assert.equal(ui.window.mospFrameworkDefault, 'A');
  assert.equal(stored.get('keen_framework'), 'A');
  const hrefs = Object.fromEntries(
    [...ui.nav.querySelectorAll('ul.navbar-nav a')].map((a) => [
      a.textContent.trim(),
      a.getAttribute('href'),
    ]),
  );
  assert.equal(hrefs.Controls, '/controls.html?framework=A');
  assert.equal(hrefs.Guide, 'https://docs.example/guide?framework=OLD');
  assert.equal(hrefs.Account, '/account.html');

  // Only enabled frameworks are offered, and the picker names its choice.
  const picker = ui.document.getElementById('navFrameworkSelect');
  assert.deepEqual(
    [...picker.options].map((o) => [o.value, o.textContent, o.title]),
    [['A', 'Framework A', 'Framework A (A)']],
  );
  assert.equal(picker.value, 'A');
  assert.equal(picker.disabled, false);
  assert.equal(picker.title, 'Framework A (A)');
  assert.equal(picker.getAttribute('aria-label'), 'Framework: Framework A (A)');
  // The default framework has no clauses, so Clauses is hidden.
  assert.equal(ui.nav.querySelector('a[href^="/clauses.html"]').closest('li').hidden, true);
  assert.deepEqual(ui.seen.events.at(-1), {
    items: [{ slug: 'A', name: 'Framework A', has_clauses: false }],
    default: 'A',
  });
});

// The URL parser resolves dot segments, so "/.//host" and "/x/%2e%2e//host"
// have the path "//host"; written out as a path again, that names the host.
test('framework reconciliation keeps dot-segment links and the page itself on Keen', async (t) => {
  for (const url of [
    'https://keen.example/controls.html?framework=bogus',
    'https://keen.example//evil.example/phish?framework=bogus#part',
  ]) {
    const ui = await shell(t, {
      url,
      links: [
        ['Controls', '/controls.html?framework=OLD'],
        ['Dots', '/.//evil.example/phish?framework=OLD', ''],
        ['Encoded', '/x/%2e%2e//evil.example/phish', 'data-nav-fw="1"'],
      ],
    });
    // The page keeps its own path, on Keen, with the default framework.
    const page = new URL(ui.window.location.href);
    assert.equal(page.origin, 'https://keen.example', url);
    assert.equal(page.pathname, new URL(url).pathname, url);
    assert.equal(page.searchParams.get('framework'), 'A', url);
    assert.equal(page.hash, new URL(url).hash, url);
    const links = Object.fromEntries(
      [...ui.nav.querySelectorAll('ul.navbar-nav a')].map((a) => [a.textContent.trim(), a]),
    );
    assert.equal(links.Controls.getAttribute('href'), '/controls.html?framework=A');
    for (const name of ['Dots', 'Encoded']) {
      const target = new URL(links[name].href);
      assert.equal(target.origin, 'https://keen.example', name);
      assert.equal(target.pathname, '//evil.example/phish', name);
      assert.equal(target.searchParams.get('framework'), 'A', name);
      assert.equal(links[name].getAttribute('href').startsWith('//'), false, name);
    }
  }
});

test('a saved organisation catalogue updates the navigation without a reload', async (t) => {
  const ui = await shell(t);
  const clauses = ui.nav.querySelector('a[href^="/clauses.html"]').closest('li');
  assert.equal(clauses.hidden, false);

  const catalog = await ui.api.refreshFrameworkNavigation({
    items: [{ slug: 'A', name: 'Renamed A', has_clauses: false }],
    default: 'A',
  });

  assert.equal(catalog.items[0].name, 'Renamed A');
  assert.equal(clauses.hidden, true);
  assert.equal(ui.document.getElementById('navFrameworkSelect').title, 'Renamed A (A)');
  assert.deepEqual(ui.seen.catalogRequests, []);
});

test('while the catalogue loads, Clauses stays hidden until it applies', async (t) => {
  let release;
  const pending = new Promise((resolve) => (release = resolve));
  const ui = await shell(t, { catalogRequest: () => pending });
  const clauses = ui.nav.querySelector('a[href^="/clauses.html"]').closest('li');
  assert.equal(clauses.hidden, false);

  const refreshed = ui.api.refreshFrameworkNavigation();

  assert.equal(clauses.hidden, true);
  release(CATALOG);
  await refreshed;
  assert.equal(clauses.hidden, false);
  assert.deepEqual(ui.seen.catalogRequests, ['/api/v1/frameworks']);
});

test('with no frameworks available the picker explains why it is empty', async (t) => {
  const ui = await shell(t, { catalog: { items: [], default: '' } });
  const picker = ui.document.getElementById('navFrameworkSelect');
  assert.equal(picker.options.length, 0);
  assert.equal(picker.disabled, true);
  assert.equal(
    picker.title,
    'No frameworks available; ask an administrator to check organisation settings',
  );
  assert.equal(ui.nav.querySelector('a[href^="/clauses.html"]').closest('li').hidden, true);
  assert.equal(ui.window.location.search, '?framework=A');
});

test('when the catalogue cannot be checked the page still opens with Clauses hidden', async (t) => {
  const ui = await shell(t, {
    catalog: null,
    catalogRequest: async () => {
      throw new Error('Catalogue unavailable');
    },
  });
  assert.equal(ui.me.is_admin, true);
  assert.equal(ui.nav.querySelector('a[href^="/clauses.html"]').closest('li').hidden, true);
  assert.equal(ui.nav.querySelector('a[href^="/controls.html"]').closest('li').hidden, false);
});

test('single sign-on sign-out continues at the provider address the server returns', async (t) => {
  const posts = [];
  const location = { href: 'https://keen.example/controls.html' };
  const ui = await shell(t, {
    me: { is_admin: true, user: 'admin', logout_url: '/api/v1/auth/oidc/logout' },
    globals: { location },
    apiPost: async (path) => {
      posts.push(path);
      return { logout_url: 'https://idp.example/logout?client_id=keen' };
    },
  });

  ui.document.getElementById('navLogout').click();

  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(posts, ['/api/v1/auth/oidc/logout']);
  assert.equal(location.href, 'https://idp.example/logout?client_id=keen');
});

test('a local sign-out returns to the sign-in page', async (t) => {
  const posts = [];
  const location = { href: 'https://keen.example/controls.html' };
  const ui = await shell(t, {
    me: { is_admin: true, user: 'admin', logout_url: '' },
    globals: { location },
    // A completed local sign-out has no response body.
    apiPost: async (path) => {
      posts.push(path);
      return null;
    },
  });
  ui.document.getElementById('navLogout').click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(posts, ['/api/v1/auth/logout']);
  assert.equal(location.href, '/login.html');
});

test('a provider logout address the design system handles is left to it', async (t) => {
  const posts = [];
  const ui = await shell(t, {
    me: { is_admin: true, user: 'admin', logout_url: '/oauth2/sign_out' },
    apiPost: async (path) => {
      posts.push(path);
      return {};
    },
  });
  ui.document.getElementById('navLogout').click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(posts, []);
});

test('every page asks the design system for its multi-select picker, once', async (t) => {
  const asked = [];
  const refreshed = [];
  const ui = await shell(t, {
    vendor: {
      enhanceMultiSelects: (...args) => asked.push(args),
      refreshMultiSelect: (select) => refreshed.push(select),
    },
  });
  // The whole document, so each list of several choices works the same way.
  assert.deepEqual(asked, [[]]);
  await ui.api.initNavbar();
  assert.equal(asked.length, 1, 'a second page module shares the setup');
  // Code that sets selections on options already listed asks for a redraw.
  const select = ui.document.createElement('select');
  ui.api.refreshPicker(select);
  assert.deepEqual(refreshed, [select]);
});

test('a design system from before the picker leaves native lists in place', async (t) => {
  const ui = await shell(t);
  assert.equal(ui.me.user, 'admin', 'the shell still starts');
  // Asking for a redraw is harmless too.
  assert.equal(ui.api.refreshPicker(ui.document.createElement('select')), undefined);
});

test('a hostile framework in the address stays a value in the menu links', async (t) => {
  const hostile = '"><img src=x onerror=alert(1)>';
  const ui = await shell(t, {
    url: `https://keen.example/controls.html?framework=${encodeURIComponent(hostile)}`,
    catalog: { items: [{ slug: hostile, name: hostile, has_clauses: true }], default: hostile },
  });
  // Only the Mitigator's own icon is an image.
  assert.deepEqual(
    [...ui.nav.querySelectorAll('img')].map((img) => img.getAttribute('src')),
    ['/keen-mitigator-64.png'],
  );
  for (const a of ui.nav.querySelectorAll(
    '#riskAssessmentsDropdown + ul a, #ismsDropdown + ul a',
  )) {
    const target = new URL(a.getAttribute('href'), 'https://keen.example');
    assert.equal(target.origin, 'https://keen.example');
    assert.equal(target.searchParams.get('framework'), hostile);
  }
});

// The design system's kept page shell, as a stand-in: what the tab kept, by
// version, and what the page keeps, applies and forgets.
function keptShells({ version = '', kept = null } = {}) {
  const calls = { kept: [], applied: 0, forgotten: 0 };
  return {
    calls,
    vendor: {
      shellVersion: () => version,
      keptShell: (asked) => (asked && kept?.version === asked ? kept : null),
      keepShell: (shell) => calls.kept.push(JSON.parse(JSON.stringify(shell))),
      shellApplied: () => {
        calls.applied += 1;
      },
      forgetShell: () => {
        calls.forgotten += 1;
      },
    },
  };
}

const SHELL_ME = {
  is_admin: true,
  user: 'admin',
  features: { enabled: { comments: false, swot: true } },
};
const PAGE_SHELL = {
  version: 'b'.repeat(32),
  me: SHELL_ME,
  frameworks: CATALOG,
  saved_searches: [{ name: 'Mine', url: '/events.html?q=mine' }],
  bell: { '/api/v1/me/inbox/summary': { unread_count: 2 } },
};

test('a kept navigation of the version the page names is drawn at once, before the shell answers', async (t) => {
  let answer;
  const answered = new Promise((resolve) => {
    answer = resolve;
  });
  const kept = {
    version: 'a'.repeat(32),
    me: { is_admin: true, user: 'admin' },
    frameworks: CATALOG,
  };
  const shells = keptShells({ version: kept.version, kept });
  const ui = await shell(t, {
    vendor: shells.vendor,
    catalogRequest: (path) => {
      assert.equal(path, '/api/v1/me/shell');
      return answered;
    },
  });
  const boot = ui.seen.config.boot;
  assert.equal(JSON.stringify(boot.me), JSON.stringify(kept.me));
  assert.equal(boot.frameworks, CATALOG);
  // The navbar is drawn and the page goes on while saved searches and counts are on their way.
  assert.equal(ui.seen.catalogRequests.length, 1);
  assert.equal(shells.calls.applied, 1);
  assert.deepEqual(shells.calls.kept, []);
  answer(PAGE_SHELL);
  assert.equal(JSON.stringify(await boot.savedSearches), JSON.stringify(PAGE_SHELL.saved_searches));
  assert.equal(JSON.stringify(await boot.bell), JSON.stringify(PAGE_SHELL.bell));
  // The answer is kept for the next page, with what that page can hide before its first paint.
  assert.deepEqual(shells.calls.kept, [
    {
      version: PAGE_SHELL.version,
      me: SHELL_ME,
      frameworks: CATALOG,
      hide: { features: ['comments'], paths: ['/comments.html'] },
    },
  ]);
});

test('a page whose version the tab has not kept draws its navigation from the shell it asks for', async (t) => {
  const kept = { version: 'a'.repeat(32), me: { user: 'earlier' }, frameworks: CATALOG };
  const shells = keptShells({ version: PAGE_SHELL.version, kept });
  const ui = await shell(t, { vendor: shells.vendor, catalogRequest: async () => PAGE_SHELL });
  const boot = ui.seen.config.boot;
  assert.equal(JSON.stringify(boot.me), JSON.stringify(SHELL_ME));
  assert.equal(JSON.stringify(boot.savedSearches), JSON.stringify(PAGE_SHELL.saved_searches));
  assert.equal(JSON.stringify(boot.bell), JSON.stringify(PAGE_SHELL.bell));
  assert.deepEqual(ui.seen.catalogRequests, ['/api/v1/me/shell']);
  assert.equal(shells.calls.kept.length, 1);
});

test('without the shell the design system asks for each part as before', async (t) => {
  const shells = keptShells({ version: 'a'.repeat(32) });
  const ui = await shell(t, {
    vendor: shells.vendor,
    catalogRequest: async () => {
      throw new Error('Shell unavailable');
    },
  });
  assert.equal(Object.hasOwn(ui.seen.config, 'boot'), false);
  assert.deepEqual(shells.calls.kept, []);
  assert.equal(shells.calls.applied, 1);
});

test('a design system without kept shells is not given one', async (t) => {
  const ui = await shell(t);
  assert.equal(Object.hasOwn(ui.seen.config, 'boot'), false);
  assert.deepEqual(ui.seen.catalogRequests, []);
});

test('a switched-off page still gives way to what its account allows', async (t) => {
  const shells = keptShells();
  await assert.rejects(
    shell(t, {
      vendor: shells.vendor,
      url: 'https://keen.example/comments.html',
      catalogRequest: async () => ({ ...PAGE_SHELL, me: SHELL_ME }),
      me: SHELL_ME,
    }),
    /Feature disabled/,
  );
  assert.equal(shells.calls.applied, 1);
});

test('signing out forgets the navigation the tab kept', async (t) => {
  const shells = keptShells();
  const ui = await shell(t, { vendor: shells.vendor, catalogRequest: async () => PAGE_SHELL });
  ui.api.forgetAccountStorage();
  assert.equal(shells.calls.forgotten, 1);
});
