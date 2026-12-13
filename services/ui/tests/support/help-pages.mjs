// Builds the frame of every Help page from public/help/contents.json, so the
// handbooks' navigation cannot drift from their contents.
//
// contents.json lists each handbook's chapters in order, and each chapter's
// first page followed by the pages after it. A page's own words sit between
// <!-- content --> and <!-- /content -->. Everything around them is written
// here: the head, the sidebar (the handbooks, the current handbook's chapters,
// the current chapter's pages and the page's own headings), the chapter and
// page numbers, the cards for a handbook's chapters or a chapter's pages, and
// the Previous and Next links.
//
//   bash build-help-index.sh
//
// rewrites the pages and generated-pages.json; help-site.test.mjs fails when a
// page on disk is not what this produces.
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const helpRoot = new URL('../../public/help/', import.meta.url);
const read = (name) => readFile(new URL(name, helpRoot), 'utf8');
const START = '<!-- content -->';
const END = '<!-- /content -->';
// The documentation's own front page, written by hand.
const HOME = 'index.html';

export async function contents() {
  return JSON.parse(await read('contents.json'));
}

const escape = (text) =>
  text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// The words a page holds, between its markers.
export function ownWords(html, name) {
  const start = html.indexOf(START);
  const end = html.indexOf(END);
  if (start < 0 || end < start) throw new Error(`${name} has no ${START} … ${END}`);
  return html.slice(start + START.length, end).trim();
}

// Every page in reading order, each with its place in its handbook.
export function pagesOf(books) {
  const pages = [];
  for (const book of books) {
    pages.push({ book, file: book.page, title: book.title });
    book.chapters.forEach((chapter, c) => {
      const files = [{ page: chapter.page, title: chapter.title }, ...(chapter.pages || [])];
      files.forEach((entry, p) =>
        pages.push({
          book,
          chapter,
          number: c + 1,
          file: entry.page,
          title: entry.title,
          place: p + 1,
          of: files.length,
        }),
      );
    });
  }
  return pages;
}

function headings(words) {
  const { document } = new JSDOM(`<main>${words}</main>`).window;
  return [...document.querySelectorAll('main h2[id], main h3[id]')].map((heading) => ({
    id: heading.id,
    title: heading.textContent.replace(/\s+/g, ' ').trim(),
  }));
}

function link(href, text, current) {
  return `<a${current ? ` aria-current="${current}"` : ''} href="${href}">${escape(text)}</a>`;
}

function sidebar(books, page, words) {
  const lines = [
    '<label for="search">Search all handbooks</label>',
    '<input id="search" placeholder="Mapping, audit, LDAP" type="search"/>',
    '<div aria-live="polite" id="results" role="status"></div>',
    '<nav aria-label="Handbooks">',
    ...books.map((book) => link(book.page, book.title, book === page.book && 'true')),
    '</nav>',
    '<details class="chapter-menu" open="">',
    '<summary>Chapters</summary>',
    '<nav aria-label="Chapters">',
  ];
  page.book.chapters.forEach((chapter, c) => {
    lines.push(
      link(chapter.page, `${c + 1}. ${chapter.title}`, chapter.page === page.file && 'page'),
    );
    if (chapter === page.chapter && chapter.pages?.length) {
      lines.push('<div class="chapter-pages">');
      for (const entry of chapter.pages)
        lines.push(link(entry.page, entry.title, entry.page === page.file && 'page'));
      lines.push('</div>');
    }
  });
  lines.push('</nav>', '</details>');
  const own = headings(words);
  if (own.length > 1)
    lines.push(
      '<nav aria-label="On this page">',
      ...own.map((heading) => link(`#${heading.id}`, heading.title)),
      '</nav>',
    );
  return lines.join('\n');
}

function cards(label, entries) {
  return [
    `<nav aria-label="${label}" class="cards chapter-cards">`,
    ...entries.map(
      ([href, small, title]) =>
        `<a href="${href}"><small>${escape(small)}</small><h2>${escape(title)}</h2></a>`,
    ),
    '</nav>',
  ].join('\n');
}

function pager(previous, next) {
  const links = [];
  if (previous)
    links.push(
      previous.chapter
        ? `<a href="${previous.file}" rel="prev">← Previous: ${escape(previous.title)}</a>`
        : `<a href="${previous.file}">← Handbook contents</a>`,
    );
  if (next) links.push(`<a href="${next.file}" rel="next">Next: ${escape(next.title)} →</a>`);
  return `<nav aria-label="Chapter pagination" class="chapter-pagination">${links.join('')}</nav>`;
}

// The whole page `page` is, given its own words.
export function frame(books, pages, page, words) {
  const at = pages.indexOf(page);
  const sameBook = (other) => other && other.book === page.book;
  const main = [
    `<p class="eyebrow">${escape(page.book.title)}</p>`,
    `<h1>${escape(page.title)}</h1>`,
  ];
  if (page.chapter) {
    const chapters = page.book.chapters.length;
    const where = page.of > 1 ? ` · page ${page.place} of ${page.of}` : '';
    main.push(`<p class="edition">Chapter ${page.number} of ${chapters}${where}</p>`);
  }
  main.push(START, words, END);
  if (!page.chapter)
    main.push(
      cards(
        'Chapters',
        page.book.chapters.map((chapter, c) => [chapter.page, `Chapter ${c + 1}`, chapter.title]),
      ),
    );
  else if (page.place === 1 && page.of > 1)
    main.push(
      cards(
        'In this chapter',
        page.chapter.pages.map((entry, p) => [entry.page, `Page ${p + 2}`, entry.title]),
      ),
    );
  if (page.chapter)
    main.push(
      pager(sameBook(pages[at - 1]) && pages[at - 1], sameBook(pages[at + 1]) && pages[at + 1]),
    );
  return [
    '<!DOCTYPE html>',
    '<html lang="en-GB">',
    '<head>',
    '<meta charset="utf-8"/>',
    '<meta content="width=device-width,initial-scale=1" name="viewport"/>',
    `<title>${escape(page.title)} - Keen documentation</title>`,
    '<link href="design-tokens.css" rel="stylesheet"/>',
    '<link href="docs.css" rel="stylesheet"/>',
    '<script src="docs-theme.js"></script>',
    '<script defer="" src="search-index.js"></script>',
    '<script defer="" src="docs.js"></script>',
    '</head>',
    '<body>',
    '<a class="skip" href="#content">Skip to content</a>',
    '<header><a href="index.html">Keen documentation</a><div class="header-actions"><button aria-label="Switch colour mode" id="docs-theme-toggle" type="button">Colour mode</button><a href="/">Open Keen ↗</a></div></header>',
    '<div class="layout">',
    '<aside>',
    sidebar(books, page, words),
    '</aside>',
    '<main id="content">',
    ...main,
    '</main>',
    '</div>',
    '</body>',
    '</html>',
    '',
  ].join('\n');
}

// Each Help page as the contents frame it, and the list of every page.
export async function buildHelpPages() {
  const books = await contents();
  const pages = pagesOf(books);
  const built = new Map();
  for (const page of pages) {
    if (built.has(page.file)) throw new Error(`${page.file} is listed twice`);
    built.set(page.file, frame(books, pages, page, ownWords(await read(page.file), page.file)));
  }
  const names = [HOME, ...built.keys()].sort();
  built.set('generated-pages.json', JSON.stringify(names, null, 2) + '\n');
  return built;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const built = await buildHelpPages();
  for (const [name, text] of built) await writeFile(new URL(name, helpRoot), text);
  console.log(`Wrote ${built.size - 1} Help pages.`);
}
