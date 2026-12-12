import { lookupTab, node, withFramework } from '/app.js';

// Each record as a pill, linking to its page where it has one; a dash when
// there are none. Every list of controls, clauses and the like is drawn here.
export function badgeNodes(items, labelKey = 'ref', urlFn = null) {
  const arr = Array.isArray(items) ? items : [];
  if (!arr.length) return [node('span', { class: 'small-muted' }, '-')];
  return arr.map((it) => {
    const label = String(it[labelKey]);
    const title = String(it?.title || it?.name || label);
    const href = urlFn ? urlFn(it) : '';
    if (href)
      return node(
        'a',
        { class: 'badge badge-soft text-decoration-none me-1 mb-1', href, title },
        label,
      );
    return node('span', { class: 'badge badge-soft me-1 mb-1', title }, label);
  });
}

// The same pills as markup, for the tables that are still written as text.
export function badgeList(items, labelKey = 'ref', urlFn = null) {
  return badgeNodes(items, labelKey, urlFn)
    .map((el) => el.outerHTML)
    .join('');
}

// Control links open the tab that lists the record: Requirements (the
// control's default tab, `tab: ''`) for policies, processes and measures, and
// Related items for other records.
function controlHref(framework, tab) {
  return (c) =>
    withFramework(
      `/control.html?id=${encodeURIComponent(c.id)}${tab ? `&tab=${tab}` : ''}`,
      c.framework || framework,
    );
}

function clauseHref(framework) {
  return (c) =>
    withFramework(
      `/clause.html?id=${encodeURIComponent(c.id)}&tab=related`,
      c.framework || framework,
    );
}

export function controlBadges(items, framework, { tab = 'items' } = {}) {
  return badgeList(items, 'ref', controlHref(framework, tab));
}

export function controlBadgeNodes(items, framework, { tab = 'items' } = {}) {
  return badgeNodes(items, 'ref', controlHref(framework, tab));
}

// Controls linked to an effectiveness measure, opening each control's default tab.
export function effectivenessControlBadges(items, framework) {
  const arr = Array.isArray(items) ? items : [];
  if (!arr.length) return '<span class="small-muted">No controls linked.</span>';
  return controlBadges(arr, framework, { tab: '' });
}

export function clauseBadges(items, framework) {
  return badgeList(items, 'ref', clauseHref(framework));
}

export function clauseBadgeNodes(items, framework) {
  return badgeNodes(items, 'ref', clauseHref(framework));
}

export function activateTabFromHashOrQuery(params, map, defaultKey = '') {
  const key = String(
    params.get('tab') || window.location.hash.replace(/^#/, '') || defaultKey || '',
  ).toLowerCase();
  const target = lookupTab(map, key);
  if (target && window.bootstrap?.Tab) window.bootstrap.Tab.getOrCreateInstance(target).show();
}
