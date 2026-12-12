// Links from a record to outside pages, each with a title: an incident's
// supplier status page, an asset's support ticket. One list to show them and
// one editor of rows to change them, shared by every page that keeps them.
import { node, safeExternalHref } from '/app.js';

// The record's links as a list, each opening in a new tab; an address that is
// not http(s) opens nothing.
export function linkList(links) {
  if (!links.length) return node('span', { class: 'small-muted' }, 'No links recorded.');
  return node(
    'ul',
    { class: 'mb-0' },
    ...links.map((link) =>
      node(
        'li',
        {},
        node(
          'a',
          {
            href: safeExternalHref(link.url) || '#',
            target: '_blank',
            rel: 'noopener noreferrer',
          },
          link.title || link.url,
        ),
      ),
    ),
  );
}

// One editable row of the editor in ``host``.
export function addLinkRow(host, title = '', url = '') {
  const row = node(
    'div',
    { class: 'row g-2 align-items-start', 'data-link-row': '' },
    node(
      'div',
      { class: 'col-12 col-lg-5' },
      node('input', {
        class: 'form-control form-control-sm',
        'data-link-title': '',
        'aria-label': 'Link title',
        placeholder: 'Link title',
        maxlength: '256',
      }),
    ),
    node(
      'div',
      { class: 'col-12 col-lg-6' },
      node('input', {
        class: 'form-control form-control-sm',
        'data-link-url': '',
        'aria-label': 'Link address',
        type: 'url',
        placeholder: 'https://',
        maxlength: '2048',
      }),
    ),
    node(
      'div',
      { class: 'col-12 col-lg-1 text-lg-end' },
      node(
        'button',
        { class: 'btn btn-sm btn-outline-danger', type: 'button', 'data-remove-link': '' },
        'Remove',
      ),
    ),
  );
  row.querySelector('[data-link-title]').value = title;
  row.querySelector('[data-link-url]').value = url;
  host.append(row);
}

// Fill the editor with the record's links, or one empty row when it has none,
// and let each row's Remove button take its row away.
export function editLinks(host, links) {
  host.replaceChildren();
  for (const link of links) addLinkRow(host, link.title, link.url);
  if (!links.length) addLinkRow(host);
  host.onclick = (ev) => {
    ev.target.closest('[data-remove-link]')?.closest('[data-link-row]').remove();
  };
}

// The links the editor holds, leaving out empty rows; a row with a title but
// no address is refused.
export function formLinks(host) {
  return [...host.querySelectorAll('[data-link-row]')]
    .map((row) => ({
      title: row.querySelector('[data-link-title]').value.trim(),
      url: row.querySelector('[data-link-url]').value.trim(),
    }))
    .filter((link) => link.title || link.url)
    .map((link) => {
      if (!link.url) throw new Error('Each link needs an address.');
      return link;
    });
}
