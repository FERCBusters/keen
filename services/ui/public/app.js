import {
  applyFeatures,
  featureEnabled,
  hiddenBeforeNavigation,
  hrefFeature,
} from '/pages/feature-availability.js';
// Re-export the MOSP design-system helpers.
export * from '/vendor/mosp-design-system/app.js';
export { confirmAction } from './pages/confirm-modal.js';
export { unsavedGuard } from './pages/unsaved-guard.js';
import { initContextHelp } from './help-launcher.js';
import { localPath } from './pages/navigation-security.js';
import {
  HELP_WORDS,
  ISMS_MENU,
  LINK_WORDS,
  RISK_MENU,
  SETTINGS_WORDS,
} from './pages/navigation-menus.js';
export { localPath };

// Design-system helpers this module uses itself; pages reach every
// design-system export through the re-export above.
import {
  errorText,
  getCurrentFramework,
  getLoadedFrameworkCatalog,
  esc,
  fmtTs,
  getUiConfig,
  shorten,
  toast,
  initNavbar as _mospInitNavbar,
  initCollapsibleFilterSections as _mospInitCollapsibleFilterSections,
} from '/vendor/mosp-design-system/app.js';
import * as mosp from '/vendor/mosp-design-system/app.js';

// Builds an element without parsing HTML: attributes are set as given and
// text children are inserted as text, so no value needs escaping. `class` sets
// the class name, `hidden` the hidden state; a null child is left out.
export function node(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name === 'class') el.className = value;
    else if (name === 'hidden') el.hidden = value;
    else el.setAttribute(name, value);
  }
  el.append(...children.filter((child) => child !== null));
  return el;
}

// How long a change lasted between two of the API's UTC timestamps, to the
// minute below a day and to the hour above, as Keen's messages say it.
export function fmtLasted(start, end) {
  const seconds = (Date.parse(`${end}Z`) - Date.parse(`${start}Z`)) / 1000;
  if (!(seconds >= 0)) return '-';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return 'under a minute';
  const hours = Math.floor(minutes / 60);
  if (!hours) return `${minutes} min`;
  const days = Math.floor(hours / 24);
  if (days) return hours % 24 ? `${days} d ${hours % 24} h` : `${days} d`;
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

// A decorative Bootstrap icon.
export function icon(name) {
  return node('i', { class: `bi ${name}`, 'aria-hidden': 'true' });
}

// Pages build API paths from record identifiers and query values, and the
// browser resolves a "." or ".." path segment (encoded or not) before the
// request leaves, so an identifier of ".." would send the page's session and
// CSRF token to another route. Every API helper refuses such a path.
export function apiPath(path) {
  const route = String(path).split(/[?#]/, 1)[0];
  const dotted = route.split('/').some((segment) => {
    let decoded = segment;
    try {
      decoded = decodeURIComponent(segment);
    } catch {}
    return decoded === '.' || decoded === '..';
  });
  if (dotted) throw new Error('Invalid API path');
  return path;
}

export async function apiGet(path, ...rest) {
  return mosp.apiGet(apiPath(path), ...rest);
}
export async function apiPost(path, ...rest) {
  return mosp.apiPost(apiPath(path), ...rest);
}
export async function apiPut(path, ...rest) {
  return mosp.apiPut(apiPath(path), ...rest);
}
export async function apiPatch(path, ...rest) {
  return mosp.apiPatch(apiPath(path), ...rest);
}
export async function apiDelete(path, ...rest) {
  return mosp.apiDelete(apiPath(path), ...rest);
}
export async function apiPostForm(path, ...rest) {
  return mosp.apiPostForm(apiPath(path), ...rest);
}
export async function apiRequest(path, ...rest) {
  return mosp.apiRequest(apiPath(path), ...rest);
}

function _frameworkForHref() {
  const p = new URLSearchParams(window.location.search || '');
  return p.get('framework') || '';
}

function _withCurrentFramework(path) {
  const fw = _frameworkForHref();
  if (!fw) return path;
  const url = new URL(path, window.location.origin);
  url.searchParams.set('framework', fw);
  return url.pathname + url.search;
}

// A navbar menu drawn from one of the lists in navigation-menus.js: its
// toggle and its items, each item carrying the other names the search dialog
// finds it by and the framework the page shows.
function _navMenu(id, label, items) {
  const toggle = node(
    'a',
    {
      class: 'nav-link dropdown-toggle',
      href: '#',
      id,
      role: 'button',
      'data-bs-toggle': 'dropdown',
      'aria-expanded': 'false',
    },
    label,
  );
  const menu = node(
    'ul',
    { class: 'dropdown-menu dropdown-menu-end', 'aria-labelledby': id },
    ...items.map((item) => {
      if (item.divider) return node('li', {}, node('hr', { class: 'dropdown-divider' }));
      const link = node('a', {
        class: 'dropdown-item',
        href: _withCurrentFramework(item.href),
        'data-search-words': item.words,
      });
      if (item.icon) {
        link.classList.add('d-inline-flex', 'align-items-center', 'gap-2');
        link.append(node('img', { src: item.icon, alt: '', class: 'keen-mitigator-icon-sm' }), ' ');
      }
      link.append(item.label);
      return node('li', {}, link);
    }),
  );
  return [toggle, menu];
}

function _patchRiskNavDropdown() {
  const navRoot = document.getElementById('navbar');
  if (!navRoot || navRoot.dataset.pestleRiskDropdownPatched === '1') return;

  const links = Array.from(navRoot.querySelectorAll('a[href]'));
  const riskLink = links.find((a) => {
    const href = String(a.getAttribute('href'));
    const txt = String(a.textContent).trim().toLowerCase();
    return href.includes('/risks.html') || txt === 'risks';
  });
  if (!riskLink) return;

  const li = riskLink.closest('li') || riskLink.parentElement;
  li.classList.add('nav-item', 'dropdown');
  li.replaceChildren(..._navMenu('riskAssessmentsDropdown', 'Risks', RISK_MENU));
  navRoot.dataset.pestleRiskDropdownPatched = '1';
}

function _patchIsmsNavDropdown() {
  const navRoot = document.getElementById('navbar');
  if (!navRoot || navRoot.dataset.ismsDropdownPatched === '1') return;

  const existing = Array.from(navRoot.querySelectorAll('a[href]')).find((a) => {
    const href = String(a.getAttribute('href'));
    const txt = String(a.textContent).trim().toLowerCase();
    return href.includes('/isms.html') || txt === 'isms';
  });
  if (existing) {
    navRoot.dataset.ismsDropdownPatched = '1';
    return;
  }

  const list = navRoot.querySelector('ul.navbar-nav') || navRoot.querySelector('ul') || navRoot;
  const links = Array.from(navRoot.querySelectorAll('a[href]'));
  const riskLink = links.find((a) => {
    const href = String(a.getAttribute('href'));
    const txt = String(a.textContent).trim().toLowerCase();
    return href.includes('/risks.html') || txt === 'risks';
  });
  const riskLi = riskLink?.closest?.('li');

  const li = node(
    'li',
    { class: 'nav-item dropdown' },
    ..._navMenu('ismsDropdown', 'ISMS', ISMS_MENU),
  );

  if (riskLi?.parentElement) {
    riskLi.insertAdjacentElement('afterend', li);
  } else if (list?.appendChild) {
    list.appendChild(li);
  }
  navRoot.dataset.ismsDropdownPatched = '1';
}

// Activity gathers the record of what happened: evidence and its sources, the
// anomalies found in them, and the stories and incidents made from it. Each entry is the design system's own
// link, kept only where its permission and feature let the reader open it, so
// the menu holds what the separate links would have shown, or is left out.
const ACTIVITY_PAGES = [
  '/events.html',
  '/sources.html',
  '/anomalies.html',
  '/stories.html',
  '/incidents.html',
];

function _groupActivityNav(me) {
  const top = [
    ...document.querySelectorAll('#navbar ul.navbar-nav > li > a.nav-link:not(.dropdown-toggle)'),
  ];
  const links = ACTIVITY_PAGES.flatMap((page) =>
    top.filter((a) => new URL(a.href, window.location.origin).pathname === page),
  );
  if (!links.length) return;
  const toggle = node(
    'a',
    {
      class: 'nav-link dropdown-toggle',
      href: '#',
      id: 'activityDropdown',
      role: 'button',
      'data-bs-toggle': 'dropdown',
      'aria-expanded': 'false',
    },
    'Activity',
  );
  const menu = node('ul', { class: 'dropdown-menu', 'aria-labelledby': 'activityDropdown' });
  links[0].closest('li').before(node('li', { class: 'nav-item dropdown' }, toggle, menu));
  for (const link of links) {
    link.closest('li').remove();
    if (!featureEnabled(me, hrefFeature(link.getAttribute('href')))) continue;
    link.classList.replace('nav-link', 'dropdown-item');
    // The menu marks the current page as the top-level link did; the item
    // itself carries no Bootstrap highlight, like the Risks and ISMS menus.
    if (link.classList.contains('active')) {
      toggle.classList.add('active');
      link.classList.remove('active');
      link.setAttribute('aria-current', 'page');
    }
    menu.append(node('li', {}, link));
  }
  if (!menu.children.length) toggle.closest('li').remove();
}

// Account opens a menu of the account's Settings and Logout. The design
// system's link and button move into it, with the sign-out handlers attached
// to the button.
function _groupAccountNav() {
  const settings = document.querySelector('#navbar a.btn[href="/account.html"]');
  const logout = document.getElementById('navLogout');
  if (!settings || !logout) return;
  const menu = node('ul', {
    class: 'dropdown-menu dropdown-menu-end',
    'aria-labelledby': 'navAccount',
  });
  settings.before(
    node(
      'div',
      { class: 'dropdown', id: 'navAccountWrap' },
      node(
        'button',
        {
          class: 'btn btn-sm btn-light dropdown-toggle',
          id: 'navAccount',
          type: 'button',
          'data-bs-toggle': 'dropdown',
          'aria-expanded': 'false',
        },
        'Account',
      ),
      menu,
    ),
  );
  settings.className = 'dropdown-item';
  settings.textContent = 'Settings';
  settings.dataset.searchWords = SETTINGS_WORDS;
  logout.className = 'dropdown-item';
  menu.append(
    node('li', {}, settings),
    node('li', {}, node('hr', { class: 'dropdown-divider' })),
    node('li', {}, logout),
  );
}

function _addHelpNavItem() {
  const navRoot = document.getElementById('navbar');
  if (navRoot && !navRoot.querySelector('[data-keen-documentation]')) {
    const list = navRoot.querySelector('.navbar-nav');
    const link = document.createElement('a');
    link.href = '/help/';
    link.textContent = 'Help';
    link.dataset.helpTopic = 'page';
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.setAttribute('aria-haspopup', 'dialog');
    link.className = 'nav-link';
    link.dataset.keenDocumentation = '1';
    link.dataset.searchWords = HELP_WORDS;
    if (list) {
      const item = document.createElement('li');
      item.className = 'nav-item';
      item.append(link);
      list.append(item);
    } else navRoot.append(link);
  }
}

// Turns the design system's navbar into Keen's. Each step changes the navbar
// once, so shaping it again leaves it as it is.
function _shapeNavbar(me) {
  _addHelpNavItem();
  _removeHomeNavItem();
  _groupActivityNav(me);
  _patchRiskNavDropdown();
  _patchIsmsNavDropdown();
  _groupAccountNav();
  applyFeatures(me);
}

// The design system renders the navbar and then waits on the framework
// catalogue, saved searches and the bell before initNavbar returns. Shaping
// the navbar as soon as it is rendered, before the browser paints, keeps the
// links the menus gather from showing on their own while it waits.
function _shapeNavbarOnRender() {
  const mount = document.getElementById('navbar');
  if (!mount) return null;
  const observer = new window.MutationObserver(() => {
    if (!window.mospMe) return;
    observer.disconnect();
    _shapeNavbar(window.mospMe);
  });
  observer.observe(mount, { childList: true });
  return observer;
}

function _removeHomeNavItem() {
  const navRoot = document.getElementById('navbar');
  if (!navRoot || navRoot.dataset.homeRemoved === '1') return;
  const links = Array.from(navRoot.querySelectorAll('a[href]'));
  for (const a of links) {
    const label = String(a.textContent).trim().toLowerCase();
    const href = String(a.getAttribute('href')).trim();
    if (label !== 'home') continue;
    let isHome = href === '/' || href === 'index.html' || href.endsWith('/index.html');
    // initNavbar has parsed every navbar link before this runs.
    const url = new URL(href, window.location.origin);
    isHome = isHome || url.pathname === '/' || url.pathname.endsWith('/index.html');
    if (!isHome) continue;
    const item = a.closest('li') || a;
    item.remove();
  }
  navRoot.dataset.homeRemoved = '1';
}

function _collapseFilterSectionsByDefault() {
  _mospInitCollapsibleFilterSections();
}

// Reconcile organisation changes without reinitialising the navbar or navigating away.
// Accept the successful save response so an old cached catalogue cannot overwrite it.
export async function refreshFrameworkNavigation(savedCatalog = null, cfgOverrides = null) {
  const cfg = getUiConfig(cfgOverrides);
  const navRoot = document.getElementById('navbar');
  const clauseLinks = [...(navRoot?.querySelectorAll('a[href]') || [])].filter(
    (a) => new URL(a.href, location.origin).pathname === '/clauses.html',
  );
  for (const link of clauseLinks) (link.closest('li') || link).hidden = true;
  const data = savedCatalog || (await getFrameworkCatalog(cfgOverrides));
  const catalog = { ...data, items: data.items.filter((item) => item.enabled !== false) };
  const allowed = new Set(catalog.items.map((item) => item.slug));
  let selected = getCurrentFramework();
  window.mospFrameworkDefault = catalog.default || '';
  if (!allowed.has(selected) && catalog.default) {
    selected = catalog.default;
    // The URL parser resolves dot segments, so a path it writes out again can
    // begin with "//" and name another host. Full addresses stay on Keen, and
    // a link keeps its path form only while that is a local path.
    const url = new URL(location.href);
    url.searchParams.set('framework', selected);
    history.replaceState(history.state, '', url.href);
    window.mospFramework = selected;
    try {
      localStorage.setItem(cfg.storage.frameworkKey, selected);
    } catch {}
    for (const link of navRoot?.querySelectorAll('a[href]') || []) {
      const target = new URL(link.href, location.origin);
      // A menu toggle's "#" names the page itself, not a page to switch.
      if (
        link.getAttribute('href').startsWith('#') ||
        target.origin !== location.origin ||
        (!link.hasAttribute('data-nav-fw') && !target.searchParams.has('framework'))
      )
        continue;
      target.searchParams.set('framework', selected);
      link.href = localPath(target.pathname + target.search + target.hash) || target.href;
    }
  }
  const picker = navRoot?.querySelector('#navFrameworkSelect');
  if (picker) {
    picker.replaceChildren(
      ...catalog.items.map((item) => {
        const option = new Option(item.name, item.slug);
        option.title = `${item.name} (${item.slug})`;
        return option;
      }),
    );
    picker.value = selected;
    picker.disabled = !catalog.items.length;
    const describe = () => {
      const item = catalog.items.find((item) => item.slug === picker.value);
      picker.title = item
        ? `${item.name} (${item.slug})`
        : 'No frameworks available; ask an administrator to check organisation settings';
      picker.setAttribute('aria-label', `Framework: ${picker.title}`);
    };
    describe();
  }
  const framework = catalog.items.find((item) => item.slug === selected);
  for (const a of clauseLinks) (a.closest('li') || a).hidden = framework?.has_clauses !== true;
  window.dispatchEvent(new CustomEvent('keen:framework-catalog-changed', { detail: catalog }));
  return catalog;
}

// Opens a Keen address from a click that is not on a link, as a link opens:
// in a new tab when Ctrl or Cmd is held.
export function openLink(href, ev) {
  if (ev.metaKey || ev.ctrlKey) window.open(href, '_blank', 'noopener');
  else location.href = href;
}

// A framework as the top navigation names it, followed by its slug, or the
// slug alone when the picker does not list it.
export function frameworkLabel(slug) {
  const picker = document.getElementById('navFrameworkSelect');
  const name = [...(picker?.options || [])]
    .find((option) => option.value === slug)
    ?.textContent.trim();
  return name && name !== slug ? `${name} (${slug})` : slug;
}

// Tab storage that belongs to the signed-in account, such as a draft carried
// from one page to the next or the audit being sampled into. Each value is kept
// with the account it belongs to and read back only for that account, and
// signing out removes them all, so nothing one account leaves in a browser tab
// reaches the next account to sign in there.
const ACCOUNT_STORAGE_PREFIX = 'keen.account.';
let signedInAccount = '';

export function storeForAccount(name, value) {
  if (!signedInAccount) return false;
  try {
    sessionStorage.setItem(
      ACCOUNT_STORAGE_PREFIX + name,
      JSON.stringify({ account: signedInAccount, value }),
    );
    return true;
  } catch {
    return false;
  }
}

// The value stored under ``name`` for the signed-in account, or null; with
// ``take`` it is removed once read. A value another account left is removed.
export function readForAccount(name, { take = false } = {}) {
  try {
    const key = ACCOUNT_STORAGE_PREFIX + name;
    const raw = sessionStorage.getItem(key);
    if (raw === null) return null;
    const stored = JSON.parse(raw);
    const mine = Boolean(signedInAccount) && stored?.account === signedInAccount;
    if (take || !mine) sessionStorage.removeItem(key);
    return mine ? (stored.value ?? null) : null;
  } catch {
    return null;
  }
}

export function forgetAccountStorage() {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(ACCOUNT_STORAGE_PREFIX)) sessionStorage.removeItem(key);
    }
  } catch {
    // Storage that cannot be read holds nothing to remove.
  }
  // The navigation the tab kept is the account's too.
  mosp.forgetShell?.();
}

// The account's page shell: its navigation (account and frameworks) with that
// navigation's version, saved searches and the bell's counts, in one request.
const PAGE_SHELL = '/api/v1/me/shell';

// What the design system draws the navigation from. nginx writes the version
// of the account's navigation into the page; when the shell this tab kept from
// an earlier page is that version, the navigation is drawn from it at once,
// in the page's first paint. Otherwise it is drawn from the account's shell
// when that arrives, and elements of features not yet known to be on stay
// hidden until then (styles.css), so nothing appears and then vanishes. Saved
// searches and counts are never kept: each page asks for its own. A design
// system without kept shells is given nothing and asks for each part itself.
async function _pageShell() {
  if (typeof mosp.keepShell !== 'function') return undefined;
  const kept = mosp.keptShell(mosp.shellVersion());
  const fresh = apiGet(PAGE_SHELL).then((shell) => {
    mosp.keepShell({
      version: shell.version,
      me: shell.me,
      frameworks: shell.frameworks,
      hide: hiddenBeforeNavigation(shell.me),
    });
    return shell;
  });
  // Unanswered, a part comes from its own request instead.
  fresh.catch(() => {});
  if (kept?.me && kept.frameworks) {
    return {
      me: kept.me,
      frameworks: kept.frameworks,
      savedSearches: fresh.then((shell) => shell.saved_searches),
      bell: fresh.then((shell) => shell.bell),
    };
  }
  try {
    const shell = await fresh;
    return {
      me: shell.me,
      frameworks: shell.frameworks,
      savedSearches: shell.saved_searches,
      bell: shell.bell,
    };
  } catch {
    return undefined;
  }
}

// Present the multiple selects a page built after it loaded as pickers too.
export function enhancePickers(root) {
  mosp.enhanceMultiSelects?.(root);
}

// Redraw a list's picker after code set `option.selected` on options that
// were already there; replaced options and change events redraw by themselves.
export function refreshPicker(select) {
  mosp.refreshMultiSelect?.(select);
}

let navbarInitialisation;
// A document can load several page modules. Share its complete shell setup,
// including notification polling, without persisting account data across loads.
export function initNavbar(...args) {
  if (!navbarInitialisation) {
    navbarInitialisation = initialiseNavbar(...args).catch((error) => {
      navbarInitialisation = null;
      throw error;
    });
  }
  return navbarInitialisation;
}

// The design system's Diary link opens Events filtered to diary entries. The
// diary is a source like any other, under Activity → Sources, and
// administrators add entries in Admin, so the navigation leaves it out.
export function withoutDiaryLink(links) {
  return (Array.isArray(links) ? links : []).filter((link) => link?.key !== 'diary');
}

// Stories sit after Audits in the navigation for accounts that can read them.
export function withStoriesLink(links = []) {
  const list = Array.isArray(links) ? [...links] : [];
  if (list.some((link) => link?.key === 'stories')) return list;
  const stories = {
    key: 'stories',
    label: 'Stories',
    href: '/stories.html',
    requireAny: ['is_admin', 'can_view_stories'],
  };
  const after = list.findIndex((link) => link?.key === 'audits');
  list.splice(after < 0 ? list.length : after + 1, 0, stories);
  return list;
}

// Incidents follow Stories for accounts that can read incidents, or are named
// on one.
export function withIncidentsLink(links) {
  const list = [...links];
  if (list.some((link) => link?.key === 'incidents')) return list;
  const after = Math.max(
    list.findIndex((link) => link?.key === 'stories'),
    list.findIndex((link) => link?.key === 'audits'),
  );
  list.splice(after < 0 ? list.length : after + 1, 0, {
    key: 'incidents',
    label: 'Incidents',
    href: '/incidents.html',
    requireAny: ['is_admin', 'can_view_incidents'],
  });
  return list;
}

// Anomalies follow Incidents for accounts that may read them; the Activity menu
// places them beside Sources.
export function withAnomaliesLink(links) {
  const list = [...links];
  if (list.some((link) => link?.key === 'anomalies')) return list;
  const after = list.findIndex((link) => link?.key === 'incidents');
  list.splice(after < 0 ? list.length : after + 1, 0, {
    key: 'anomalies',
    label: 'Anomalies',
    href: '/anomalies.html',
    requireAny: ['is_admin', 'can_view_anomalies'],
  });
  return list;
}

// The Map follows Incidents, Stories or Audits and is offered to everyone signed in:
// it shows each person only the records they can open.
export function withMapLink(links) {
  const list = [...links];
  if (list.some((link) => link?.key === 'map')) return list;
  const after = Math.max(
    ...['incidents', 'stories', 'audits'].map((key) => list.findIndex((link) => link?.key === key)),
  );
  list.splice(after < 0 ? list.length : after + 1, 0, {
    key: 'map',
    label: 'Map',
    href: '/map.html',
  });
  return list;
}

// Chat follows the Map for accounts that may use it (KEEN_CHAT_ENABLED and
// chat.use); the API refuses everyone else whatever the navigation shows.
export function withChatLink(links) {
  const list = [...links];
  if (list.some((link) => link?.key === 'chat')) return list;
  const after = list.findIndex((link) => link?.key === 'map');
  list.splice(after < 0 ? list.length : after + 1, 0, {
    key: 'chat',
    label: 'Chat',
    href: '/chat.html',
    requireAny: ['can_chat'],
  });
  return list;
}

// Each link carries the other names the search dialog finds its page by.
export function withSearchWords(links) {
  return links.map((link) =>
    Object.hasOwn(LINK_WORDS, link.key) ? { ...link, words: LINK_WORDS[link.key] } : link,
  );
}

// The navbar search dialog is for everyone signed in. It lists the pages the
// navigation offers this person, read from the navbar as drawn (so a link that
// permissions or a switched-off feature leave out is never listed), their saved
// shortcuts, and a search of events for accounts that may read them.
export function navSearch(search) {
  const events = (me) => Boolean(me?.can_view_events);
  return {
    ...search,
    results: true,
    requireAny: [],
    label: 'Search',
    placeholder: (me) =>
      events(me) ? 'Search pages, shortcuts or events' : 'Search pages and shortcuts',
    help: (me) =>
      events(me)
        ? 'Type a page’s name, such as Audits or PESTLE, or a saved shortcut, to open it. The last result searches events for your words.'
        : 'Type a page’s name, such as Audits or Quizzes, or a saved shortcut, to open it.',
    targetPath: '/events.html',
    targetLabel: 'Search events for “{query}”',
    // can_view_events is false while evidence is switched off, for administrators too.
    targetRequireAny: ['can_view_events'],
    navigationSkip: '[hidden], [data-feature-hidden]',
  };
}

// Opening a record marks the signed-in person's notifications about it as read,
// however they reached it: the inbox, an email, the home page or a list. Each
// page a notification links to calls this once its record has loaded. A
// failure leaves the notifications unread and the page as it is.
export async function markRecordNotificationsRead(type, id) {
  try {
    const result = await apiPost(
      `/api/v1/me/inbox/records/${encodeURIComponent(type)}/${encodeURIComponent(id)}/read`,
      {},
    );
    if (result.marked) window.keenRefreshBell?.();
  } catch {
    // The bell keeps its count until the next visit.
  }
}

// The bell's notification kinds: unread comments for everyone, and suggested
// mapping rules for administrators. Several kinds make the bell a menu.
export function bellItems(me) {
  // Everyone has an inbox: audits, quizzes and meeting minutes that concern them.
  const items = [
    {
      label: 'Notifications',
      href: '/notifications.html',
      icon: 'bi-inbox',
      words: 'inbox',
      summaryEndpoint: '/api/v1/me/inbox/summary',
      countKey: 'unread_count',
    },
  ];
  if (featureEnabled(me, 'comments'))
    items.push({
      label: 'Comments',
      href: '/comments.html',
      icon: 'bi-chat-left-text',
      words: 'discussions questions',
      summaryEndpoint: '/api/v1/comments/summary',
      countKey: 'unread_count',
    });
  if (me?.is_admin && featureEnabled(me, 'evidence'))
    items.push({
      label: 'Suggested rules',
      href: '/admin.html#rule-suggestions',
      icon: 'bi-lightbulb',
      words: 'mapping rules suggestions',
      summaryEndpoint: '/api/v1/admin/rule-suggestions/summary',
      countKey: 'open_count',
    });
  return items;
}

async function initialiseNavbar(...args) {
  initContextHelp();
  // Every list a person chooses several entries from is the same picker: a
  // search box, a short list to browse and the chosen entries as chips. A
  // design system from before the picker leaves the native lists in place.
  mosp.enhanceMultiSelects?.();
  const cfg = getUiConfig(args[0]);
  // A design system with bell menus lists `items` among its bell defaults; an
  // older one keeps the single comments bell that summaryEndpoint describes.
  const menus = Object.prototype.hasOwnProperty.call(cfg.bell || {}, 'items');
  const shaping = _shapeNavbarOnRender();
  const boot = await _pageShell();
  const me = await _mospInitNavbar({
    ...cfg,
    ...(boot ? { boot } : {}),
    links: withSearchWords(
      withChatLink(
        withMapLink(
          withAnomaliesLink(withIncidentsLink(withStoriesLink(withoutDiaryLink(cfg.links)))),
        ),
      ),
    ),
    search: navSearch(cfg.search),
    auth: { ...cfg.auth, meCacheMs: 0 },
    bell: {
      ...cfg.bell,
      href: '/comments.html',
      title: 'Comments',
      summaryEndpoint: (me) => (featureEnabled(me, 'comments') ? '/api/v1/comments/summary' : ''),
      countKey: 'unread_count',
      ...(menus ? { title: 'Notifications', items: bellItems } : {}),
    },
    brandIcon: '/keen-mitigator-64.png',
    // No call to action beside the search: audits are started from the Audits
    // page, which every account that may start one reaches. An empty value
    // replaces the design system's default Start audit button.
    nav: { ...cfg.nav, expandClass: 'navbar-expand-lg', extraHtml: '' },
    framework: { ...cfg.framework, selectMaxChars: 19, selectMinChars: 14 },
  });
  signedInAccount = String(me?.user_id || '');
  // Keen logout mutates authentication state and therefore uses a CSRF POST.
  const logoutButton = document.getElementById('navLogout');
  const logoutUrl = String(me?.logout_url || '').trim();
  // Registered first, so it runs however the sign-out then proceeds.
  logoutButton?.addEventListener('click', forgetAccountStorage, { capture: true });
  if (logoutButton && (!logoutUrl || logoutUrl === '/api/v1/auth/oidc/logout')) {
    logoutButton.addEventListener(
      'click',
      async (event) => {
        event.preventDefault();
        event.stopImmediatePropagation();
        logoutButton.disabled = true;
        try {
          const result = await apiPost(logoutUrl || '/api/v1/auth/logout', {});
          location.href = result?.logout_url || '/login.html';
        } catch {
          logoutButton.textContent = 'Retry logout';
          logoutButton.title = 'Logout failed. Please try again.';
          logoutButton.disabled = false;
        }
      },
      { capture: true },
    );
  }
  // A design system that renders the navbar without publishing its account
  // first leaves the navbar to be shaped here.
  shaping?.disconnect();
  try {
    _shapeNavbar(me);
    try {
      await refreshFrameworkNavigation(getLoadedFrameworkCatalog(), cfg);
    } catch {
      // Optional navigation stays hidden when the catalogue cannot be checked:
      // refreshFrameworkNavigation hides the Clauses links before it reads it.
    }
    _collapseFilterSectionsByDefault();
    setTimeout(_collapseFilterSectionsByDefault, 0);
    applyFeatures(me);
  } finally {
    // The page shows what its own account allows from here on, a page whose
    // feature is switched off included.
    mosp.shellApplied?.();
  }
  return me;
}

const RICH_TEXT_ALLOWED_TAGS = new Set([
  'a',
  'blockquote',
  'br',
  'code',
  'div',
  'em',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'hr',
  'li',
  'ol',
  'p',
  'pre',
  's',
  'strike',
  'strong',
  'u',
  'ul',
]);
const RICH_TEXT_VOID_TAGS = new Set(['br', 'hr']);
const _richTextEditors = new WeakMap();
const _pendingRichText = new Map();

export function isRichTextHtmlLike(value) {
  return /<\/?(?:p|br|hr|h[1-6]|ul|ol|li|strong|em|u|s|strike|a|blockquote|pre|code|div)\b/i.test(
    String(value),
  );
}

function _safeRichTextHref(href) {
  const raw = String(href || '').trim();
  if (!raw || /[\\\u0000-\u001f\u007f]/.test(raw) || raw.startsWith('//')) return '';
  if (raw.startsWith('/') || raw.startsWith('#')) return raw;
  try {
    const parsed = new URL(raw, window.location.origin);
    if (['http:', 'https:', 'mailto:', 'tel:'].includes(parsed.protocol)) return raw;
  } catch {}
  return '';
}

export function sanitizeRichTextHtml(source) {
  if (typeof document === 'undefined') return '';
  const template = document.createElement('template');
  template.innerHTML = String(source || '');

  const cleanNode = (node) => {
    if (node.nodeType === Node.TEXT_NODE) return document.createTextNode(node.textContent);
    if (node.nodeType !== Node.ELEMENT_NODE) return document.createTextNode('');
    const tag = node.tagName.toLowerCase();
    const fragment = document.createDocumentFragment();
    if (!RICH_TEXT_ALLOWED_TAGS.has(tag)) {
      for (const child of Array.from(node.childNodes)) fragment.appendChild(cleanNode(child));
      return fragment;
    }
    const el = document.createElement(tag === 'strike' ? 's' : tag);
    if (tag === 'a') {
      const href = _safeRichTextHref(node.getAttribute('href'));
      if (href) {
        el.setAttribute('href', href);
        if (/^https?:/i.test(href)) {
          el.setAttribute('target', '_blank');
          el.setAttribute('rel', 'noopener noreferrer');
        }
      }
    }
    if (!RICH_TEXT_VOID_TAGS.has(tag)) {
      for (const child of Array.from(node.childNodes)) el.appendChild(cleanNode(child));
    }
    return el;
  };

  const out = document.createElement('div');
  for (const child of Array.from(template.content.childNodes)) out.appendChild(cleanNode(child));
  return out.innerHTML.trim();
}

// Rich-text fields hold sanitised HTML. A value without any markup is plain
// text: it is escaped and shown as paragraphs, with its line breaks kept.
export function plainTextToRichTextHtml(text, emptyHtml = '') {
  const source = String(text || '')
    .replace(/\r\n?/g, '\n')
    .trim();
  if (!source) return emptyHtml;
  return source
    .split(/\n{2,}/)
    .map((paragraph) => `<p>${esc(paragraph.trim()).replaceAll('\n', '<br>')}</p>`)
    .join('\n');
}

export function richTextEditorValue(raw) {
  const value = String(raw || '').trim();
  if (!value) return '';
  // HTML-like values reach editable.innerHTML in setRichTextEditorValue, so
  // they pass through the shared allowlist sanitiser first; plain text is
  // escaped while it is wrapped and needs no extra pass. Top-level text then
  // goes into paragraphs, which Wysi leaves as they are (see below).
  if (!isRichTextHtmlLike(value)) return plainTextToRichTextHtml(value);
  const template = document.createElement('template');
  template.innerHTML = sanitizeRichTextHtml(value);
  _wrapTopLevelText(template.content);
  return template.innerHTML.trim();
}

export function renderRichTextContent(raw, emptyHtml = '<span class="small-muted">-</span>') {
  const value = String(raw || '').trim();
  if (!value) return emptyHtml;
  const html = isRichTextHtmlLike(value)
    ? sanitizeRichTextHtml(value)
    : plainTextToRichTextHtml(value, emptyHtml);
  return html || emptyHtml;
}

// Rich text as lines of plain text for comparing two versions of it: each
// block on a line of its own, headings as # lines, list items as - or 1.
// lines, quotes as > lines, preformatted text indented by four spaces, and
// inline marks as Markdown writes them (**bold**, *italic*, ~~struck~~,
// `code`, [text](link)), so a change of formatting shows as a changed line.
// The text passes the shared sanitiser first and is parsed in a template,
// which runs and loads nothing.
const _DIFF_MARKS = { strong: '**', em: '*', u: '_', s: '~~', code: '`' };
const _DIFF_BLOCKS = 'div,p,h1,h2,h3,h4,h5,h6,ul,ol,li,blockquote,pre,hr';
export function richTextDiffText(raw) {
  const template = document.createElement('template');
  template.innerHTML = renderRichTextContent(raw, '');
  const lines = [];
  const inline = (node) => {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent.replace(/\s+/g, ' ');
    const tag = node.tagName.toLowerCase();
    if (tag === 'br') return '\n';
    const text = Array.from(node.childNodes).map(inline).join('');
    const mark = _DIFF_MARKS[tag];
    if (mark && text.trim()) return `${mark}${text}${mark}`;
    const href = tag === 'a' ? node.getAttribute('href') : null;
    return href ? `[${text}](${href})` : text;
  };
  // Each non-blank line of `text`: the first after `first`, the rest after
  // `rest`. Whether any line was written.
  const emit = (text, first, rest) => {
    let wrote = false;
    for (const line of text.split('\n').map((part) => part.replace(/ {2,}/g, ' ').trim())) {
      if (!line) continue;
      lines.push((wrote ? rest : first) + line);
      wrote = true;
    }
    return wrote;
  };
  const block = (node, first, rest) => {
    const tag = node.tagName.toLowerCase();
    if (/^h[1-6]$/.test(tag)) {
      const hashes = `${'#'.repeat(Number(tag[1]))} `;
      return emit(inline(node), first + hashes, rest + hashes);
    }
    if (tag === 'hr') return emit('---', first, rest);
    if (tag === 'pre') {
      // Preformatted lines keep their own indent.
      let wrote = false;
      for (const line of node.textContent.split('\n')) {
        if (!line.trim()) continue;
        lines.push(`${wrote ? rest : first}    ${line.trimEnd()}`);
        wrote = true;
      }
      return wrote;
    }
    if (tag === 'ul' || tag === 'ol') {
      let wrote = false;
      let number = 0;
      for (const child of node.childNodes) {
        const item = child.nodeType === Node.ELEMENT_NODE && child.tagName === 'LI';
        if (item) number += 1;
        const marker = !item ? '' : tag === 'ol' ? `${number}. ` : '- ';
        const lead = wrote ? rest : first;
        if (
          nodes(item ? child.childNodes : [child], lead + marker, rest + ' '.repeat(marker.length))
        )
          wrote = true;
      }
      return wrote;
    }
    if (tag === 'blockquote') return nodes(node.childNodes, `${first}> `, `${rest}> `);
    return nodes(node.childNodes, first, rest);
  };
  // A run of text and inline marks is one line; each block takes its own.
  const nodes = (children, first, rest) => {
    let wrote = false;
    let run = '';
    const lead = () => (wrote ? rest : first);
    const flush = () => {
      if (emit(run, lead(), rest)) wrote = true;
      run = '';
    };
    for (const child of children) {
      if (child.nodeType === Node.ELEMENT_NODE && child.matches(_DIFF_BLOCKS)) {
        flush();
        if (block(child, lead(), rest)) wrote = true;
      } else run += inline(child);
    }
    flush();
    return wrote;
  };
  nodes(template.content.childNodes, '', '');
  return lines.join('\n');
}

export function plainTextFromRichText(value) {
  const text = String(value || '')
    .replace(/<\/?(?:p|div|h[1-6]|li|ul|ol|blockquote|br|hr)\b[^>]*>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    // The ampersand entity is decoded last so an escaped entity such as
    // &amp;lt; stays the literal text &lt; instead of becoming markup.
    .replace(/&amp;/gi, '&')
    .replace(/\s+/g, ' ')
    .trim();
  return text;
}

function _richTextEditable(textarea) {
  const holder = textarea?.closest?.('.rich-text-editor');
  return holder?.querySelector?.('[contenteditable]') || null;
}

export function syncRichTextEditor(textarea) {
  if (!textarea) return '';
  if (_pendingRichText.has(textarea)) return _pendingRichText.get(textarea);
  const editable = _richTextEditable(textarea);
  if (editable) textarea.value = editable.innerHTML;
  return textarea.value || '';
}

export function syncRichTextEditors(root = document) {
  root
    ?.querySelectorAll?.('textarea[data-rich-text]')
    .forEach((textarea) => syncRichTextEditor(textarea));
}

export function refreshRichTextEditorStates(root = document) {
  root?.querySelectorAll?.('textarea[data-rich-text]').forEach((textarea) => {
    const holder = textarea.closest('.rich-text-editor');
    const editable = _richTextEditable(textarea);
    const readOnly = Boolean(textarea.disabled || textarea.readOnly);
    holder?.setAttribute('data-rich-text-readonly', readOnly ? '1' : '0');
    if (editable) {
      editable.setAttribute('contenteditable', readOnly ? 'false' : 'true');
      editable.setAttribute('aria-readonly', readOnly ? 'true' : 'false');
    }
    holder?.querySelectorAll?.('button, select, input').forEach((el) => {
      if (el.closest('[contenteditable]')) return;
      el.disabled = readOnly;
      el.tabIndex = readOnly ? -1 : 0;
    });
  });
}

// Wysi parses the content it is given unsafely: it wraps top-level text in
// paragraphs by assigning the text as HTML, so escaped markup in a saved value
// (or in pasted HTML) becomes live elements. It does this to the content it is
// given at the start, to pasted HTML, and to the editor's own content after
// every edit. Every editor therefore starts from an empty textarea, receives
// its content only through setRichTextEditorValue and the shared sanitiser,
// has pasted HTML sanitised here before Wysi's own paste handler can see it,
// keeps all top-level text inside paragraphs (when content is loaded, and
// before Wysi reads each edit), and tells Wysi to keep every tag the sanitiser
// allows, so none is unwrapped to the top level. This is the only place that
// starts Wysi.
//
// Wysi builds its editor once the document has loaded, so a value set before
// then waits in _pendingRichText, and the textarea stays empty until the
// editor exists.

function _applyPendingRichText() {
  for (const [textarea, value] of _pendingRichText) {
    if (!_richTextEditable(textarea)) continue;
    _pendingRichText.delete(textarea);
    setRichTextEditorValue(textarea, value);
    const holder = textarea.closest('.rich-text-editor');
    if (holder?.parentElement) refreshRichTextEditorStates(holder.parentElement);
  }
}

// Markup pasted or dropped into an editor is sanitised before the editor sees
// it. A drag that starts inside an editor moves the editor's own content,
// which was sanitised when it arrived, so its drop is left to the browser.
// Such a drag carries a token only this page holds, for one drop: a drop whose
// data lacks it, or whose source editor has left the page, is sanitised. A
// drag the browser cancelled without a dragend leaves a token no other drag
// can carry, so later drops are still sanitised.
const _RICH_TEXT_DRAG_TYPE = 'application/x-keen-rich-text-drag';
let _richTextDrag = null;

function _richTextDragStart(event) {
  _richTextDrag = null;
  const source = event.target?.closest?.('.rich-text-editor [contenteditable]');
  if (!source || !event.dataTransfer) return;
  const token = Array.from(window.crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');
  event.dataTransfer.setData(_RICH_TEXT_DRAG_TYPE, token);
  _richTextDrag = { token, source };
}

function _richTextDragEnd() {
  _richTextDrag = null;
}

// Whether a drop moves content within this page's editors; each drag's token
// serves one drop.
function _droppedFromRichText(event) {
  const drag = _richTextDrag;
  _richTextDrag = null;
  return Boolean(
    drag?.source.isConnected && event.dataTransfer.getData(_RICH_TEXT_DRAG_TYPE) === drag.token,
  );
}

// Places the caret where a drop landed, as the browser would have.
function _caretAtDrop(event) {
  const doc = event.target.ownerDocument;
  let range = doc.caretRangeFromPoint?.(event.clientX, event.clientY) || null;
  if (!range) {
    const position = doc.caretPositionFromPoint?.(event.clientX, event.clientY);
    if (position) {
      range = doc.createRange();
      range.setStart(position.offsetNode, position.offset);
    }
  }
  if (!range) return;
  const selection = doc.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
}

function _pasteIntoRichText(event) {
  const editable = event.target?.closest?.('.rich-text-editor [contenteditable]');
  const data = event.type === 'drop' ? event.dataTransfer : event.clipboardData;
  if (!editable || !data?.types?.includes?.('text/html')) return;
  if (event.type === 'drop' && _droppedFromRichText(event)) return;
  event.preventDefault();
  event.stopPropagation();
  if (event.type === 'drop') _caretAtDrop(event);
  const html = sanitizeRichTextHtml(data.getData('text/html'));
  if (html) document.execCommand('insertHTML', false, html);
  else document.execCommand('insertText', false, data.getData('text/plain'));
}

// Top-level elements Wysi leaves in place, with the other containers a
// paragraph cannot hold. Text and phrasing elements between them form runs
// that Wysi would re-parse as HTML, so each run is moved into a paragraph.
const _RICH_TEXT_CONTAINERS = new Set([
  'BLOCKQUOTE',
  'DIV',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'HR',
  'LI',
  'OL',
  'P',
  'PRE',
  'TABLE',
  'UL',
]);

function _inTopLevelRun(node) {
  if (node.nodeType === Node.TEXT_NODE) return true;
  return node.nodeType === Node.ELEMENT_NODE && !_RICH_TEXT_CONTAINERS.has(node.tagName);
}

// Moves each top-level run holding text or a phrasing element into a <p>,
// as nodes: nothing is parsed, so escaped markup stays text. Runs of only
// white space between blocks are left alone. Returns whether anything moved.
function _wrapTopLevelText(root) {
  const runs = [];
  let run = [];
  for (const node of Array.from(root.childNodes)) {
    if (_inTopLevelRun(node)) {
      run.push(node);
      continue;
    }
    runs.push(run);
    run = [];
  }
  runs.push(run);
  let moved = false;
  for (const nodes of runs) {
    const visible = nodes.some(
      (node) => node.nodeType === Node.ELEMENT_NODE || node.textContent.trim(),
    );
    if (!visible) continue;
    const paragraph = root.ownerDocument.createElement('p');
    nodes[0].before(paragraph);
    paragraph.append(...nodes);
    moved = true;
  }
  return moved;
}

// A selection boundary as a node and offset that survive _wrapTopLevelText:
// a boundary between the editable's children is held as the child after it.
function _selectionPoint(editable, node, offset) {
  if (node !== editable) return { node, offset };
  return { after: editable.childNodes[offset] || null };
}

function _restoreSelectionPoint(editable, point) {
  if (!('after' in point)) return [point.node, point.offset];
  const after = point.after;
  if (!after) return [editable, editable.childNodes.length];
  const parent = after.parentNode;
  return [parent, Array.prototype.indexOf.call(parent.childNodes, after)];
}

// Runs in the capturing phase at the document, before Wysi's bubbling input
// listener reads the editor's content and re-parses its top-level text.
function _keepRichTextInParagraphs(event) {
  const editable = event.target?.closest?.('.rich-text-editor [contenteditable]');
  if (!editable || event.isComposing) return;
  const selection = editable.ownerDocument.getSelection?.();
  const inside =
    selection?.rangeCount && editable.contains(selection.anchorNode)
      ? [
          _selectionPoint(editable, selection.anchorNode, selection.anchorOffset),
          _selectionPoint(editable, selection.focusNode, selection.focusOffset),
        ]
      : null;
  if (!_wrapTopLevelText(editable) || !inside) return;
  const [anchor, focus] = inside.map((point) => _restoreSelectionPoint(editable, point));
  selection.setBaseAndExtent(...anchor, ...focus);
}

// The elements Wysi 0.5.1 keeps for each tool (its toolset); it always keeps
// paragraphs and line breaks. When it reads the editor's content it unwraps
// every other element, which leaves that element's text at the top level,
// where it is re-parsed as HTML: escaped markup inside a saved <pre> would
// become elements in the page of whoever edits the record. So every tag the
// shared sanitiser can leave in an editor is one Wysi is told to keep: those
// its tools do not cover are named as custom tags, with the attributes the
// sanitiser allows.
const _WYSI_TOOL_TAGS = {
  format: ['h1', 'h2', 'h3', 'h4'],
  quote: ['blockquote'],
  bold: ['strong'],
  italic: ['em'],
  underline: ['u'],
  strike: ['s', 'strike'],
  ul: ['ul', 'li'],
  ol: ['ol', 'li'],
  link: ['a'],
  hr: ['hr'],
};

function _richTextCustomTags(tools) {
  const kept = new Set(['p', 'br', ...tools.flatMap((tool) => _WYSI_TOOL_TAGS[tool] || [])]);
  return [
    {
      tags: [...RICH_TEXT_ALLOWED_TAGS].filter((tag) => !kept.has(tag)),
      attributes: ['href', 'target', 'rel'],
    },
  ];
}

const _RICH_TEXT_TOOLS = [
  'format',
  '|',
  'bold',
  'italic',
  'underline',
  'strike',
  '|',
  'ul',
  'ol',
  '|',
  'link',
  'hr',
  'quote',
  '|',
  'removeFormat',
];

let _richTextPasteGuarded = false;

export function initRichTextEditors(root = document, opts = {}) {
  if (typeof window === 'undefined' || typeof window.Wysi !== 'function') return [];
  if (!_richTextPasteGuarded) {
    // Capturing at the document runs before Wysi's bubbling paste handler,
    // which stopping propagation here then skips.
    document.addEventListener('paste', _pasteIntoRichText, true);
    document.addEventListener('drop', _pasteIntoRichText, true);
    document.addEventListener('dragstart', _richTextDragStart, true);
    document.addEventListener('dragend', _richTextDragEnd, true);
    // Likewise before Wysi's bubbling input handler re-parses each edit.
    document.addEventListener('input', _keepRichTextInParagraphs, true);
    _richTextPasteGuarded = true;
  }
  const textareas = Array.from(root?.querySelectorAll?.('textarea[data-rich-text]') || []);
  const initialized = [];
  for (const textarea of textareas) {
    if (_richTextEditors.has(textarea)) continue;
    textarea.setAttribute('data-wysi-fallback', '1');
    const saved = textarea.value || '';
    textarea.value = '';
    const tools = opts.tools || _RICH_TEXT_TOOLS;
    try {
      window.Wysi({
        el: textarea,
        height: opts.height || Number(textarea.dataset.richTextHeight || 260),
        autoGrow: opts.autoGrow ?? true,
        autoHide: opts.autoHide ?? false,
        tools,
        customTags: _richTextCustomTags(tools),
        // Wysi reports its own re-parsed copy of the content; the form
        // keeps what the editor shows, through the shared sanitiser.
        onChange: () => {
          textarea.value = sanitizeRichTextHtml(_richTextEditable(textarea)?.innerHTML || '');
          opts.onChange?.(textarea, textarea.value);
        },
      });
      _richTextEditors.set(textarea, true);
      textarea.closest('.rich-text-editor')?.setAttribute('data-rich-text-ready', '1');
      setRichTextEditorValue(textarea, saved);
      if (document.readyState === 'loading') {
        // A listener of its own, registered after the one Wysi has just added,
        // so it runs once this editor exists.
        document.addEventListener('DOMContentLoaded', () => _applyPendingRichText(), {
          once: true,
        });
      }
      initialized.push(textarea);
    } catch (e) {
      _pendingRichText.delete(textarea);
      textarea.value = saved;
      console.warn('Failed to initialise rich text editor', e);
    }
  }
  refreshRichTextEditorStates(root);
  return initialized;
}

export function setRichTextEditorValue(textareaOrId, value) {
  const textarea =
    typeof textareaOrId === 'string' ? document.getElementById(textareaOrId) : textareaOrId;
  if (!textarea) return;
  const html = richTextEditorValue(value);
  const editable = _richTextEditable(textarea);
  if (_richTextEditors.has(textarea) && !editable) {
    _pendingRichText.set(textarea, html);
    textarea.value = '';
    return;
  }
  _pendingRichText.delete(textarea);
  textarea.value = html;
  if (editable) editable.innerHTML = html;
}

function _hexToRgb(hex) {
  const raw = String(hex).trim().replace(/^#/, '');
  const h =
    raw.length === 3
      ? raw
          .split('')
          .map((c) => c + c)
          .join('')
      : raw;
  if (!/^[0-9a-fA-F]{6}$/.test(h)) return null;
  const n = parseInt(h, 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

function _srgbToLinear(v) {
  const x = v / 255;
  return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
}

// W3C relative luminance (0..1) of an { r, g, b } colour with 0-255 channels.
export function relativeLuminance({ r, g, b }) {
  const R = _srgbToLinear(r);
  const G = _srgbToLinear(g);
  const B = _srgbToLinear(b);
  return 0.2126 * R + 0.7152 * G + 0.0722 * B;
}

// A CSS colour as { r, g, b, a } with 0-255 channels: rgb(), rgba() or hex,
// as computed styles and the API give them. Anything else is null.
export function parseRgbColour(value) {
  const raw = String(value).trim();
  const rgb = raw.match(/^rgba?\(([^)]+)\)$/i);
  if (rgb) {
    const [r, g, b, a = 1] = rgb[1].split(',').map((part) => Number.parseFloat(part));
    return [r, g, b, a].every(Number.isFinite) ? { r, g, b, a } : null;
  }
  const hex = _hexToRgb(raw);
  return hex ? { ...hex, a: 1 } : null;
}

// What a chart is drawn on: the first background, from `node` outwards, that
// is not see-through. With none, the page shows white.
export function chartCanvas(node) {
  for (let el = node; el && el !== document.documentElement; el = el.parentElement) {
    const bg = parseRgbColour(getComputedStyle(el).backgroundColor);
    if (bg && bg.a > 0.05) return bg;
  }
  return { r: 255, g: 255, b: 255, a: 1 };
}

// Whether a chart's canvas is dark, so its marks are lightened, not darkened.
export function isDarkCanvas(canvas) {
  return relativeLuminance(canvas) < 0.45;
}

// The theme's ink at `alpha`, for a neutral mark a chart colours in script,
// such as an "Other" segment or an empty cell.
export function chartInk(alpha) {
  const ink = _hexToRgb(
    getComputedStyle(document.documentElement).getPropertyValue('--keen-ink'),
  ) || { r: 31, g: 31, b: 42 };
  return `rgba(${ink.r},${ink.g},${ink.b},${alpha})`;
}

// The theme's accent as a chart on `node` draws it: on a dark canvas it is
// lightened the way --keen-chart-accent is, so lines and marks stay visible.
export function chartAccent(node) {
  const accent = parseRgbColour(
    getComputedStyle(document.documentElement).getPropertyValue('--bs-primary').trim(),
  ) || { r: 13, g: 110, b: 253 };
  if (!isDarkCanvas(chartCanvas(node))) return `rgb(${accent.r},${accent.g},${accent.b})`;
  const lift = (c) => Math.round(c * 0.55 + 255 * 0.45);
  return `rgb(${lift(accent.r)},${lift(accent.g)},${lift(accent.b)})`;
}

// A source's badge, the one every page shows: its label in its colour,
// linking to `href`. `meta` holds the source's label and colour as the API
// gives them; without it the badge shows the source's name in the default
// colour. The name is the badge's title when its label differs. A blank
// source has no badge: an empty fragment, which adds nothing where it goes.
export function sourceBadge(source, meta, href) {
  if (!source) return document.createDocumentFragment();
  const label = meta?.label || source;
  const badge = node('a', { class: 'badge badge-source', href }, label);
  if (label !== source) badge.title = source;
  const rgb = _hexToRgb(meta?.color);
  if (rgb) {
    badge.style.setProperty('--src-rgb', `${rgb.r},${rgb.g},${rgb.b}`);
    // A very light colour keeps dark text and a visible border.
    if (relativeLuminance(rgb) > 0.7) {
      badge.style.color = '#111827';
      badge.style.borderColor = 'rgba(0,0,0,0.14)';
    }
  }
  return badge;
}

// Returns a readable text colour for the given background.
export function idealTextColor(bgHex) {
  const rgb = _hexToRgb(bgHex);
  if (!rgb) return '#111827'; // slate-900
  const lum = relativeLuminance(rgb);
  // Threshold chosen to keep badges readable across our theme palette.
  return lum > 0.55 ? '#111827' : '#f8fafc'; // slate-900 / slate-50
}

export function userDisplayName(userOrName, fallback = '') {
  if (userOrName === null || userOrName === undefined) return String(fallback || '').trim();
  if (typeof userOrName === 'string' || typeof userOrName === 'number')
    return String(userOrName || fallback || '').trim();
  const user =
    userOrName.user && typeof userOrName.user === 'object' ? userOrName.user : userOrName;
  const fields = [
    user.username,
    user.name,
    user.display_name,
    user.full_name,
    user.email,
    user.label,
    user.display,
    user.changed_by_username,
    user.created_by_username,
    user.author_username,
    user.added_by_username,
  ];
  for (const field of fields) {
    const value = String(field || '').trim();
    if (value) return value;
  }
  return String(fallback || '').trim();
}

export function userPillHtml(
  userOrName,
  { empty = '-', className = '', title = '', prefix = '' } = {},
) {
  const label = userDisplayName(userOrName);
  if (!label) return `<span class="small-muted">${esc(empty || '-')}</span>`;
  const user = userOrName && typeof userOrName === 'object' ? userOrName.user || userOrName : null;
  const tip = String(title || user?.email || label).trim();
  const cls = ['badge', 'badge-soft', 'user-pill', className].filter(Boolean).join(' ');
  return `<span class="${esc(cls)}"${tip ? ` title="${esc(tip)}"` : ''}>${esc(prefix || '')}${esc(label)}</span>`;
}

export function userPillsHtml(items = [], opts = {}) {
  const rows = Array.isArray(items) ? items : items ? [items] : [];
  const html = rows
    .filter((item) => userDisplayName(item))
    .map((item) => userPillHtml(item, opts))
    .join('');
  if (!html) return `<span class="small-muted">${esc(opts.empty || '-')}</span>`;
  return `<span class="user-pill-list">${html}</span>`;
}

export const ACTIVE_AUDIT_STATUSES = new Set(['open', 'in_progress']);
export const LOCKED_AUDIT_STATUSES = new Set(['completed', 'archived']);

export function auditStatusValue(auditOrStatus = null) {
  const raw =
    auditOrStatus && typeof auditOrStatus === 'object' ? auditOrStatus.status : auditOrStatus;
  return String(raw || 'open')
    .trim()
    .toLowerCase();
}

export function isAuditActive(auditOrStatus = null) {
  return ACTIVE_AUDIT_STATUSES.has(auditStatusValue(auditOrStatus));
}

export function isAuditLocked(auditOrStatus = null) {
  return LOCKED_AUDIT_STATUSES.has(auditStatusValue(auditOrStatus));
}

export function auditStatusLabel(auditOrStatus = null) {
  const v = auditStatusValue(auditOrStatus);
  if (v === 'in_progress') return 'In progress';
  return v.replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase());
}

// Whether the account may open audits at all.
export function canViewAudits(me = null) {
  return Boolean(me?.can_view_audits || me?.can_manage_audits || me?.is_admin);
}

export function canSampleIntoAudit(me = null, entityType = '') {
  if (!featureEnabled(me, 'sampling')) return false;
  if ((!entityType || entityType === 'event') && !featureEnabled(me, 'event_sampling'))
    return false;
  if (!(me?.can_manage_audits || me?.can_admin_audits || me?.is_admin)) return false;
  if (me?.is_admin) return true;
  const type = String(entityType || '')
    .trim()
    .toLowerCase();
  if (type === 'isms_swot') return Boolean(me?.can_view_isms);
  if (type === 'story') return Boolean(me?.can_view_stories);
  if (type === 'event') return Boolean(me?.can_view_events);
  if (type === 'bookstack_section' || type.startsWith('isms')) return Boolean(me?.can_sample_isms);
  return true;
}

// The audit an auditor is gathering evidence for, remembered in this browser
// tab so each sampling dialog starts with it. A convenience only: the dialog
// still lists every audit the account can sample into.
// Without storage each dialog starts with the first audit.
export function rememberSamplingAudit(auditId) {
  storeForAccount('samplingAudit', String(auditId || ''));
}

// Selects the remembered audit in a list of audit choices when it is there.
export function preselectSamplingAudit(select) {
  const remembered = readForAccount('samplingAudit');
  if (remembered && [...select.options].some((option) => option.value === remembered))
    select.value = remembered;
}

export function canEditAuditForUser(me = null, audit = null) {
  if (!audit) return false;
  if (me?.is_admin || me?.can_admin_audits) return true;
  return Boolean(
    me?.can_manage_audits && me?.user_id && String(me.user_id) === String(audit.created_by_user_id),
  );
}

function _sampleCurrentRelativeUrl() {
  return `${window.location.pathname}${window.location.search}`;
}

function _ensureEntityAuditSampleModal() {
  let el = document.getElementById('entityAuditSampleModal');
  if (el) return el;
  const wrap = document.createElement('div');
  wrap.innerHTML = `
    <div class="modal fade" id="entityAuditSampleModal" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog modal-lg modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title" id="entityAuditSampleTitle">Sample item into audit</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
          </div>
          <div class="modal-body">
            <div id="entityAuditSampleStatus" class="alert alert-info" style="display:none;" role="status"></div>
            <div class="mb-3">
              <label class="form-label small-muted mb-1" for="entityAuditSampleSelect">Audit</label>
              <select id="entityAuditSampleSelect" class="form-select"></select>
              <div class="form-text">Only Open and In progress audits can receive sampled items. Start an Audit if none are available.</div>
            </div>
            <div class="mb-3">
              <label class="form-label small-muted mb-1" for="entityAuditSampleNotes">Audit notes for this sampled item</label>
              <textarea id="entityAuditSampleNotes" class="form-control" rows="4" placeholder="Why this item was sampled, what was verified, screenshots taken, etc."></textarea>
            </div>
            <div class="form-check">
              <input id="entityAuditSampleUseCurrentUrl" class="form-check-input" type="checkbox" checked>
              <label class="form-check-label" id="entityAuditSampleUseCurrentUrlLabel" for="entityAuditSampleUseCurrentUrl">Store the current page URL as the evidence reference</label>
            </div>
          </div>
          <div class="modal-footer">
            <a id="entityAuditSampleCreate" class="btn btn-outline-primary me-auto" href="/audit-wizard.html">Start an audit</a>
            <button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">Cancel</button>
            <button id="entityAuditSampleSubmit" type="button" class="btn btn-primary">Sample into audit</button>
          </div>
        </div>
      </div>
    </div>`;
  document.body.appendChild(wrap.firstElementChild);
  return document.getElementById('entityAuditSampleModal');
}

function _entityAuditSampleEls() {
  return {
    modal: _ensureEntityAuditSampleModal(),
    title: document.getElementById('entityAuditSampleTitle'),
    status: document.getElementById('entityAuditSampleStatus'),
    select: document.getElementById('entityAuditSampleSelect'),
    notes: document.getElementById('entityAuditSampleNotes'),
    useUrl: document.getElementById('entityAuditSampleUseCurrentUrl'),
    useUrlLabel: document.getElementById('entityAuditSampleUseCurrentUrlLabel'),
    create: document.getElementById('entityAuditSampleCreate'),
    submit: document.getElementById('entityAuditSampleSubmit'),
  };
}

function _sampleFramework(framework = '') {
  if (framework) return framework;
  return new URLSearchParams(window.location.search).get('framework');
}

function _sampleAuditsUrl(framework = '') {
  const fw = _sampleFramework(framework);
  const url = new URL('/api/v1/audits', window.location.origin);
  if (fw) url.searchParams.set('framework', fw);
  url.searchParams.set('limit', '500');
  return url.pathname + url.search;
}

function _sampleCreateAuditUrl(framework = '') {
  const fw = _sampleFramework(framework);
  const url = new URL('/audit-wizard.html', window.location.origin);
  if (fw) url.searchParams.set('framework', fw);
  return url.pathname + url.search;
}

// The one dialog that samples a record into an audit. An event is sampled by
// its id, as the audit keeps events apart from the other records it samples;
// every other record by its type and id.
export async function openAuditSampleModal({
  me = null,
  entityType = '',
  entityId = '',
  title = '',
  evidenceUrl = null,
  framework = '',
  statusEl = null,
  notesPlaceholder = '',
  onSampled = null,
} = {}) {
  if (!canSampleIntoAudit(me, entityType)) {
    toast(statusEl, 'audits.manage permission required.', 'danger');
    return;
  }
  const cleanEntityType = String(entityType || '').trim();
  const cleanEntityId = String(entityId || '').trim();
  if (!cleanEntityType || !cleanEntityId) {
    toast(statusEl, 'Save this item before sampling it into an audit.', 'warning');
    return;
  }
  const isEvent = cleanEntityType === 'event';
  const noun = isEvent ? 'event' : 'item';

  const els = _entityAuditSampleEls();
  if (els.title)
    els.title.textContent = title
      ? `Sample “${shorten(title, 120)}” into audit`
      : `Sample ${noun} into audit`;
  if (els.status) els.status.style.display = 'none';
  if (els.notes) {
    els.notes.value = '';
    els.notes.disabled = false;
    els.notes.placeholder =
      notesPlaceholder ||
      `Why this ${noun} was sampled, what was verified, screenshots taken, etc.`;
  }
  if (els.useUrl) {
    els.useUrl.checked = true;
    els.useUrl.disabled = false;
  }
  if (els.useUrlLabel)
    els.useUrlLabel.textContent = isEvent
      ? 'Store the event URL as the evidence reference'
      : 'Store the current page URL as the evidence reference';
  if (els.create) els.create.href = _sampleCreateAuditUrl(framework);
  if (els.submit) els.submit.disabled = false;
  if (els.select) {
    els.select.innerHTML = '<option value="">Loading audits</option>';
    try {
      const data = await apiGet(_sampleAuditsUrl(framework));
      const items = data.items.filter((a) => isAuditActive(a) && canEditAuditForUser(me, a));
      els.select.innerHTML =
        items
          .map((a) => {
            const dates = [a.start_date, a.end_date].filter(Boolean).join(' → ');
            const suffix = dates ? ` · ${dates}` : '';
            const statusSuffix =
              auditStatusValue(a) === 'in_progress' ? ' · In progress' : ' · Open';
            return `<option value="${esc(a.id)}">${esc(a.title || 'Audit')}${esc(suffix)}${esc(statusSuffix)}</option>`;
          })
          .join('') || '<option value="">No open or in-progress audits - start one first</option>';
      preselectSamplingAudit(els.select);
      const disabled = !items.length;
      if (els.submit) els.submit.disabled = disabled;
      if (els.notes) els.notes.disabled = disabled;
      if (els.useUrl) els.useUrl.disabled = disabled;
      if (disabled)
        toast(
          els.status,
          `No open or in-progress audits are available. Start an Audit first, then sample this ${noun} into it.`,
          'warning',
        );
    } catch (e) {
      els.select.innerHTML = '<option value="">Failed to load audits</option>';
      if (els.submit) els.submit.disabled = true;
      if (els.notes) els.notes.disabled = true;
      if (els.useUrl) els.useUrl.disabled = true;
      toast(els.status, `Failed to load audits: ${errorText(e)}`, 'danger');
    }
  }

  const submitHandler = async () => {
    const auditId = (els.select?.value || '').trim();
    if (!auditId) {
      toast(els.status, `Start an Audit first, then sample this ${noun} into it.`, 'warning');
      return;
    }
    const btn = document.getElementById('entityAuditSampleSubmit');
    const prev = btn.textContent;
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Sampling';
    }
    try {
      const body = {
        ...(isEvent
          ? { event_id: cleanEntityId }
          : { entity_type: cleanEntityType, entity_id: cleanEntityId }),
        evidence_url: els.useUrl?.checked ? evidenceUrl || _sampleCurrentRelativeUrl() : null,
        title: title || (isEvent ? 'Keen event evidence' : 'Keen item'),
        notes: els.notes?.value || '',
      };
      await apiPost(`/api/v1/audits/${encodeURIComponent(auditId)}/evidence`, body);
      rememberSamplingAudit(auditId);
      toast(
        statusEl,
        isEvent ? 'Evidence sampled into audit' : 'Item sampled into audit',
        'success',
      );
      if (window.bootstrap?.Modal && els.modal) {
        window.bootstrap.Modal.getOrCreateInstance(els.modal).hide();
      }
      if (typeof onSampled === 'function') await onSampled(auditId);
    } catch (e) {
      toast(els.status, `Failed: ${errorText(e)}`, 'danger');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prev;
      }
    }
  };

  if (els.submit) {
    els.submit.replaceWith(els.submit.cloneNode(true));
    const fresh = document.getElementById('entityAuditSampleSubmit');
    fresh?.addEventListener('click', submitHandler);
  }
  if (window.bootstrap?.Modal && els.modal) {
    window.bootstrap.Modal.getOrCreateInstance(els.modal).show();
  }
}

export function loadingSpinnerHtml(message = 'Loading data', { small = true } = {}) {
  const msg = esc(message || 'Loading data');
  const spinnerClass = small ? 'spinner-border spinner-border-sm' : 'spinner-border';
  return `<div class="loading-state d-flex gap-2 align-items-center justify-content-center text-center small-muted">
    <span class="${spinnerClass}" role="status" aria-hidden="true"></span>
    <span>${msg}</span>
  </div>`;
}

export function tableLoadingHtml(colspan = 1, message = 'Loading data') {
  const n = Math.max(1, parseInt(colspan, 10) || 1);
  return `<tr class="table-loading-row"><td colspan="${n}" class="p-4">${loadingSpinnerHtml(message, { small: true })}</td></tr>`;
}

export function showTableLoading(tbody, colspan = 1, message = 'Loading data') {
  if (!tbody) return;
  tbody.innerHTML = tableLoadingHtml(colspan, message);
}

export function showInlineLoading(el, message = 'Loading data') {
  if (!el) return;
  el.innerHTML = loadingSpinnerHtml(message, { small: true });
}

export function arrowLinkHtml(
  url,
  { className = 'btn btn-sm btn-outline-secondary', title = 'Open link' } = {},
) {
  const safe = safeExternalHref(url);
  if (!safe) return '';
  const label = title || 'Open link';
  return `<a class="${esc(className)}" href="${esc(safe)}" target="_blank" rel="noopener noreferrer" title="${esc(label)}" aria-label="${esc(label)}"><i class="bi bi-box-arrow-up-right" aria-hidden="true"></i></a>`;
}

/**
 * Validate a link before placing it into an href.
 *
 * Same-origin paths are allowed, but browsers read a backslash as "/" and drop
 * tabs and newlines while parsing, so "/" followed by either can leave Keen.
 * HTML escaping does not make a URL safe; use this before esc().
 */
export function safeExternalHref(url) {
  const raw = String(url ?? '').trim();
  if (!raw || raw.length > 2048) return '';
  if (/[\\\u0000-\u001f\u007f]/.test(raw)) return '';
  if (raw.startsWith('/')) return localPath(raw);
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
  } catch {
    // Fall through to blank.
  }
  return '';
}

export function safeAbsoluteHttpHref(url) {
  const raw = String(url || '').trim();
  if (!raw || raw.length > 2048) return '';
  // Upstream evidence links must be actual absolute web URLs.  Do not turn
  // payload values such as /home/miguel into same-origin Keen links.
  if (!/^https?:\/\//i.test(raw)) return '';
  try {
    const parsed = new URL(raw);
    const scheme = parsed.protocol.toLowerCase();
    if ((scheme === 'http:' || scheme === 'https:') && parsed.hostname) return raw;
  } catch {
    // Fall through to blank.
  }
  return '';
}

export function titledLinksHtml(
  items,
  {
    className = 'link-primary',
    title = 'Open link',
    empty = '',
    itemClass = 'd-inline-flex align-items-center gap-2 me-2 mb-1',
  } = {},
) {
  const rows = Array.isArray(items) ? items : items ? [items] : [];
  const links = rows
    .map((item, idx) => {
      const url = typeof item === 'string' ? item : item?.url || item?.href || item?.link;
      const safe = safeExternalHref(url);
      if (!safe) return '';
      const label = String(item.title || item.label || item.name || url).trim();
      const linkTitle = rows.length > 1 ? `${title} ${idx + 1}` : title;
      return `<span class="${esc(itemClass)}"><a class="${esc(className)} text-break" href="${esc(safe)}" target="_blank" rel="noopener noreferrer" title="${esc(linkTitle)}">${esc(label)}</a></span>`;
    })
    .filter(Boolean);
  if (!links.length) return empty;
  return `<div class="d-flex flex-wrap align-items-center gap-1">${links.join('')}</div>`;
}

export function upstreamLinkHtml(
  url,
  { className = 'btn btn-sm btn-outline-secondary', title = 'Open upstream link' } = {},
) {
  const safe = safeAbsoluteHttpHref(url);
  if (!safe) return '';
  return arrowLinkHtml(safe, { className, title });
}

// A page's tab for a name taken from the address. Only the map's own keys
// count, so a link such as ?tab=constructor gets the fallback rather than an
// inherited property.
export function lookupTab(tabs, name, fallback = null) {
  return (Object.hasOwn(tabs, name) && tabs[name]) || fallback;
}

// Fetch the framework catalog for the navigation's framework picker, the
// account page's default framework and the risk wizard.
export async function getFrameworkCatalog(cfgOverrides = null) {
  const cfg = getUiConfig(cfgOverrides);
  const ep = cfg?.framework?.endpoint || '/api/v1/frameworks';
  return apiGet(ep, cfgOverrides);
}

// The pager buttons above and below a paged list, marked with data-pager.
export function collectOffsetPagerButtons() {
  return {
    prev: [...document.querySelectorAll('[data-pager="prev"]')],
    next: [...document.querySelectorAll('[data-pager="next"]')],
  };
}

export function offsetPagerState({ total = 0, offset = 0, limit = 50 } = {}) {
  const safeTotal = Math.max(0, Number(total || 0));
  const safeLimit = Math.max(1, Number(limit || 50));
  const safeOffset = Math.max(0, Number(offset || 0));
  const start = safeTotal ? Math.min(safeOffset + 1, safeTotal) : 0;
  const end = Math.min(safeTotal, safeOffset + safeLimit);
  const prevOffset = Math.max(0, safeOffset - safeLimit);
  const nextOffset = safeOffset + safeLimit;
  return {
    total: safeTotal,
    limit: safeLimit,
    offset: safeOffset,
    start,
    end,
    prevOffset,
    nextOffset,
    prevDisabled: safeOffset <= 0,
    nextDisabled: nextOffset >= safeTotal,
  };
}

export function setOffsetPagerDisabled(pager, state = {}) {
  const s = offsetPagerState(state);
  const prev = Array.isArray(pager?.prev) ? pager.prev : [];
  const next = Array.isArray(pager?.next) ? pager.next : [];
  for (const btn of prev) btn.disabled = s.prevDisabled;
  for (const btn of next) btn.disabled = s.nextDisabled;
  return s;
}

export function wireOffsetPagerButtons(pager, onPage) {
  const prev = Array.isArray(pager?.prev) ? pager.prev : [];
  const next = Array.isArray(pager?.next) ? pager.next : [];
  for (const btn of prev) {
    btn.addEventListener('click', (ev) => {
      ev.preventDefault();
      if (btn.disabled) return;
      onPage?.('prev', btn, ev);
    });
  }
  for (const btn of next) {
    btn.addEventListener('click', (ev) => {
      ev.preventDefault();
      if (btn.disabled) return;
      onPage?.('next', btn, ev);
    });
  }
}

// A progress ring in the theme accent, described for screen readers. The
// caller's class sizes it.
export function progressRing(percent, label, className = '') {
  const clamped = Math.min(Math.max(Number(percent) || 0, 0), 100);
  const radius = 18;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference * (1 - clamped / 100);
  return (
    `<svg class="keen-ring ${esc(className)}" viewBox="0 0 44 44" role="img" aria-label="${esc(label)}">` +
    `<circle class="keen-ring-track" cx="22" cy="22" r="${radius}"/>` +
    `<circle class="keen-ring-value" cx="22" cy="22" r="${radius}" stroke-linecap="round" stroke-dasharray="${circumference.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}" transform="rotate(-90 22 22)"/></svg>`
  );
}

export function effectivenessMetricThresholdState(measure, entry) {
  if (!measure || !entry) return null;
  const op = String(measure.threshold_operator || '').trim();
  if (!['lt', 'lte', 'eq', 'gte', 'gt'].includes(op)) return null;
  if (entry.metric_value === null || entry.metric_value === undefined || entry.metric_value === '')
    return null;
  if (
    measure.target_value === null ||
    measure.target_value === undefined ||
    measure.target_value === ''
  )
    return null;
  const value = Number(entry.metric_value);
  const target = Number(measure.target_value);
  if (!Number.isFinite(value) || !Number.isFinite(target)) return null;
  let ok = false;
  if (op === 'lt') ok = value < target;
  if (op === 'lte') ok = value <= target;
  if (op === 'eq') ok = Math.abs(value - target) < 1e-9;
  if (op === 'gte') ok = value >= target;
  if (op === 'gt') ok = value > target;
  const symbol = { lt: '<', lte: '≤', eq: '=', gte: '≥', gt: '>' }[op];
  const unit = String(measure.target_unit || entry.metric_unit || '').trim();
  const targetText = `${symbol} ${target}${unit ? ` ${unit}` : ''}`;
  return {
    ok,
    state: ok ? 'ok' : 'bad',
    label: ok ? 'Meets target' : 'Outside target',
    title: `Metric value ${value}${unit ? ` ${unit}` : ''} ${ok ? 'satisfies' : 'does not satisfy'} target ${targetText}`,
  };
}

// A metric entry's value in words: as recorded for display, else its number,
// unit and qualitative value, else the fallback.
export function effectivenessMetricValueText(entry, fallback = 'Metric entry') {
  return (
    entry.value_display ||
    [entry.metric_value ?? '', entry.metric_unit || '', entry.qualitative_value || '']
      .filter(Boolean)
      .join(' ') ||
    fallback
  );
}

export function effectivenessMetricValueHtml(
  entry,
  measure,
  { href = '', fallback = 'Metric entry', className = '' } = {},
) {
  if (!entry) return `<span class="small-muted">${esc(fallback)}</span>`;
  const value = effectivenessMetricValueText(entry, fallback);
  const state = effectivenessMetricThresholdState(measure, entry);
  const baseClass = className || 'fw-semibold';
  if (!state) {
    return href
      ? `<a class="${esc(baseClass)}" href="${esc(href)}">${esc(value)}</a>`
      : `<span class="${esc(baseClass)}">${esc(value)}</span>`;
  }
  const cls = `eff-metric-value eff-metric-value-${state.state} ${baseClass}`;
  return href
    ? `<a class="${esc(cls)}" href="${esc(href)}" title="${esc(state.title)}">${esc(value)}</a>`
    : `<span class="${esc(cls)}" title="${esc(state.title)}">${esc(value)}</span>`;
}

export function effectivenessMetricThresholdBadgeHtml(measure, entry) {
  const state = effectivenessMetricThresholdState(measure, entry);
  if (!state) return '';
  return `<span class="eff-metric-threshold-label eff-metric-threshold-label-${esc(state.state)}" title="${esc(state.title)}">${esc(state.label)}</span>`;
}

function _changelogValueHtml(value) {
  if (value === null || value === undefined || value === '') {
    return '<span class="small-muted">-</span>';
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'object') {
    let text;
    try {
      text = JSON.stringify(value, null, 2);
    } catch {
      text = String(value);
    }
    if (text.length > 1200) text = text.slice(0, 1200) + '…';
    return `<pre class="small bg-light border rounded p-2 mb-0 changelog-json">${esc(text)}</pre>`;
  }
  const text = String(value);
  return `<span class="text-break">${esc(text.length > 1000 ? text.slice(0, 1000) + '…' : text)}</span>`;
}

export function entityChangelogHtml(items = [], { empty = 'No changelog entries yet.' } = {}) {
  const rows = Array.isArray(items) ? items : [];
  if (!rows.length) return `<div class="small-muted p-3">${esc(empty)}</div>`;
  return `<div class="list-group list-group-flush">
    ${rows
      .map((entry) => {
        const changes = Array.isArray(entry?.changes) ? entry.changes : [];
        const actor = entry?.changed_by_username || 'system';
        const action = String(entry?.action || '').replaceAll('_', ' ') || 'updated';
        const details = changes.length
          ? `<div class="table-responsive mt-2"><table class="table table-sm align-middle mb-0 changelog-diff-table"><thead><tr><th style="width:180px;">Field</th><th>Before</th><th>After</th></tr></thead><tbody>${changes.map((c) => `<tr><td class="fw-semibold">${esc(c?.label || c?.field)}</td><td>${_changelogValueHtml(c?.before)}</td><td>${_changelogValueHtml(c?.after)}</td></tr>`).join('')}</tbody></table></div>`
          : '<div class="small-muted mt-2">No field-level changes recorded.</div>';
        return `<div class="list-group-item">
        <div class="d-flex flex-wrap gap-2 justify-content-between align-items-start">
          <div>
            <div class="fw-semibold">${esc(entry?.summary || 'Entity changed')}</div>
            <div class="small-muted">${esc(fmtTs(entry?.changed_at))} · ${esc(actor)} · ${esc(action)}</div>
          </div>
          ${entry?.request_path ? `<span class="badge text-bg-light mono">${esc(entry.request_method || '')} ${esc(entry.request_path)}</span>` : ''}
        </div>
        ${details}
      </div>`;
      })
      .join('')}
  </div>`;
}

// Shows a record's changelog in its tab; a failure is reported in the tab.
export async function loadEntityChangelog(
  container,
  url,
  { empty = 'No changelog entries yet.', loading = 'Loading changelog' } = {},
) {
  if (!container) return null;
  container.innerHTML = loadingSpinnerHtml(loading, { small: true });
  try {
    const res = await apiGet(url);
    container.innerHTML = entityChangelogHtml(res?.items, { empty });
    return res;
  } catch {
    container.innerHTML = '<div class="text-danger p-3">Failed to load changelog.</div>';
    return null;
  }
}

// How far a control applies to a clause, as the control and clause pages show it.
// How far a control supports a clause, as a badge: an element, or its markup
// for the pages that still write table rows as text.
export function applicabilityPill(v) {
  if (v === 'partially_applicable')
    return node('span', { class: 'badge text-bg-warning' }, 'Partially applicable');
  if (v === 'applicable') return node('span', { class: 'badge badge-soft' }, 'Applicable');
  return node('span', { class: 'badge text-bg-light' }, 'Not applicable');
}

export function applicabilityBadge(v) {
  return applicabilityPill(v).outerHTML;
}

// A control's Justification column, as a Statement of Applicability reads:
// its justification while in scope, and why it is excluded once it is not.
export function controlJustificationText(control) {
  if (!control.in_scope && control.exclusion_reason) return control.exclusion_reason;
  return control.justification || '-';
}

// The entries of a comma-separated value, as filters arrive in an address.
export function splitList(value) {
  return String(value || '')
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean);
}

// Sets a comma-separated filter on a request, leaving it off when nothing is chosen.
export function setCsvParam(url, key, values) {
  const cleaned = Array.from(new Set(values.map((v) => String(v).trim()).filter(Boolean)));
  if (cleaned.length) url.searchParams.set(key, cleaned.join(','));
}

// Each source's label and colour by name, for source badges; empty when the
// account may not list sources.
export async function loadSourceLabels() {
  try {
    const data = await apiGet('/api/v1/sources');
    return Object.fromEntries(
      data.items.map((x) => {
        const source = String(x.source).trim();
        return [source, { source, label: x.label, color: x.color }];
      }),
    );
  } catch {
    return {};
  }
}

export function assetHref(id, framework) {
  return mosp.withFramework(`/isms-asset.html?id=${encodeURIComponent(id)}`, framework);
}

export function metricHref(id, framework) {
  return mosp.withFramework(
    `/isms-effectiveness-metric.html?id=${encodeURIComponent(id)}`,
    framework,
  );
}
