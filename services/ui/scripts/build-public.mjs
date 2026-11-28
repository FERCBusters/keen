// Builds the site the UI image serves, from public/ into dist/.
//
// Keen's own JavaScript becomes two minified modules: keen-sign-in-<hash>.js
// for the pages people use before they are signed in, and keen-<hash>.js for
// every other page. The sign-in pages ask the browser to fetch the larger one
// in the background, so it is usually ready when the person reaches Home.
// Keen's own stylesheets become one minified keen-<hash>.css. These names
// change with their content, so nginx lets browsers keep the files; the HTML,
// which names them, is never cached. The design system and the other vendored
// packages stay the separate files they are, with their own cache rules.
//
// Text files are also written gzip-compressed (<file>.gz) for nginx's
// gzip_static, so they are compressed once here rather than on every request.
//
// Each page names the modules it ran as module scripts, in document order, on
// the bundle's <script data-keen-entries> tag. Every module in the bundle is
// initialised lazily, so a page runs only its own modules and what they import,
// once each, as the separate module scripts did.
//
// Help pages keep their own scripts and stylesheets, minified file by file:
// they are a standalone site that keen.cloud mirrors.
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { build, transform } from 'esbuild';

const root = process.cwd();
const sourceDir = path.join(root, 'public');
const distDir = path.join(root, 'dist');
fs.rmSync(distDir, { recursive: true, force: true });
fs.cpSync(sourceDir, distDir, { recursive: true });

// Keen's own stylesheets, in cascade order. styles.css imported the design
// system's stylesheet first; pages now link it ahead of the bundle instead, so
// the browser fetches both at once.
const KEEN_STYLES = ['styles.css', 'planning.css', 'admin-workspace.css'];
const DESIGN_SYSTEM_IMPORT = "@import url('/vendor/mosp-design-system/styles.css');";
const DESIGN_SYSTEM_STYLES = '/vendor/mosp-design-system/styles.css';
// Keen's own classic scripts. Each runs as one more entry of its page.
const CLASSIC_ENTRIES = ['demo-notice.js'];
// The pages people open before signing in (nginx serves them without a
// session). They load the small bundle; every other page loads the app bundle.
const SIGN_IN_PAGES = ['login.html', 'mfa.html', 'sso-email.html'];
const BUNDLE_NAME = /^keen-(?:sign-in-)?[0-9a-f]{16}\.(?:js|css)$/;
// Compressed copies are kept only for text files worth compressing.
const COMPRESSIBLE = /\.(?:html|js|css|svg|json|txt)$/;
const MIN_COMPRESS_BYTES = 1024;

function fail(message) {
  throw new Error(`build-public: ${message}`);
}
const relative = (file) => path.relative(distDir, file).replaceAll('\\', '/');
const contentName = (prefix, ext, text) =>
  `${prefix}-${crypto.createHash('sha256').update(text).digest('hex').slice(0, 16)}.${ext}`;
const attribute = (tag, name) => tag.match(new RegExp(`\\s${name}="([^"]*)"`))?.[1];
const isVendor = (url) => url.startsWith('/vendor/');
const isOwn = (url) => url.startsWith('/') && !url.startsWith('//') && !isVendor(url);

function walk(dir, files = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, files);
    else files.push(p);
  }
  return files;
}

// --- Read each page's scripts and stylesheets --------------------------------

const pages = fs
  .readdirSync(distDir)
  .filter((f) => f.endsWith('.html'))
  .map((f) => {
    const file = path.join(distDir, f);
    const html = fs.readFileSync(file, 'utf8');
    const entries = [];
    const scripts = [];
    for (const m of html.matchAll(/<script\b[^>]*>\s*<\/script>/g)) {
      const tag = m[0];
      const src = attribute(tag, 'src');
      if (src === undefined) fail(`${f}: a script without a double-quoted src`);
      const ordered = /\s(?:type="module"|defer|async)\b/.test(tag);
      if (isVendor(src)) {
        // A vendored script that waits for the document would change its order
        // against the bundle, which runs where the first module script did.
        if (ordered) fail(`${f}: vendored script ${src} is deferred, async or a module`);
        continue;
      }
      if (!isOwn(src) || src.includes('?') || src.includes('#'))
        fail(`${f}: unexpected script ${src}`);
      const name = src.slice(1);
      const module = /\stype="module"/.test(tag);
      if (!module && !(CLASSIC_ENTRIES.includes(name) && /\sdefer\b/.test(tag)))
        fail(`${f}: ${src} is a classic script that the bundle does not cover`);
      if (/\sasync\b/.test(tag)) fail(`${f}: ${src} is async, which the bundle cannot keep`);
      if (!/^[a-z0-9][a-z0-9/._-]*\.js$/.test(name) || !fs.existsSync(path.join(distDir, name)))
        fail(`${f}: ${src} is not a Keen module`);
      entries.push(name);
      scripts.push({ start: m.index, end: m.index + tag.length, module });
    }
    const styles = [];
    let vendorAfterOwn = false;
    for (const m of html.matchAll(/<link\b[^>]*>/g)) {
      const tag = m[0];
      if (!/\srel="stylesheet"/.test(tag)) continue;
      const href = attribute(tag, 'href');
      if (href === undefined) fail(`${f}: a stylesheet without a double-quoted href`);
      if (isVendor(href)) {
        if (styles.length) vendorAfterOwn = true;
        continue;
      }
      if (!KEEN_STYLES.includes(href.slice(1))) fail(`${f}: unexpected stylesheet ${href}`);
      styles.push({ start: m.index, end: m.index + tag.length });
    }
    // The bundle is linked where Keen's first stylesheet was: a vendored one
    // after it would move ahead of Keen's rules.
    if (vendorAfterOwn) fail(`${f}: a vendored stylesheet follows one of Keen's`);
    return { f, file, html, entries, scripts, styles };
  });

// --- JavaScript --------------------------------------------------------------

for (const name of SIGN_IN_PAGES)
  if (!pages.some((p) => p.f === name && p.entries.length))
    fail(`${name} is a sign-in page without Keen modules; update SIGN_IN_PAGES`);
const isSignIn = (page) => SIGN_IN_PAGES.includes(page.f);

// Modules name one another by their path on the site; the design system and
// other vendored files stay their own requests.
const sitePaths = {
  name: 'site-paths',
  setup(b) {
    b.onResolve({ filter: /^\/vendor\// }, (a) => ({ path: a.path, external: true }));
    b.onResolve({ filter: /^\// }, (a) =>
      a.path.startsWith('//') ? undefined : { path: path.join(distDir, a.path) },
    );
  },
};

// One module holding every entry of `group`, each initialised only when a page
// names it.
async function bundle(prefix, group) {
  const entries = [...new Set(group.flatMap((p) => p.entries))].sort();
  const contents = `const entries = {
${entries.map((e) => `  ${JSON.stringify(e)}: () => import(${JSON.stringify('/' + e)}),`).join('\n')}
};
// The page's modules, in document order. Each starts as its module script did,
// without waiting for those before it to finish.
for (const name of document.querySelector('script[data-keen-entries]').dataset.keenEntries.split(' ')) {
  if (!Object.hasOwn(entries, name)) throw new Error(\`Keen has no module \${name}\`);
  entries[name]();
}
`;
  const result = await build({
    stdin: { contents, resolveDir: distDir, sourcefile: `${prefix}-entries.js`, loader: 'js' },
    bundle: true,
    format: 'esm',
    platform: 'browser',
    minify: true,
    splitting: false,
    sourcemap: false,
    legalComments: 'eof',
    write: false,
    metafile: true,
    logOverride: { 'unsupported-dynamic-import': 'error' },
    plugins: [sitePaths],
  });
  const js = result.outputFiles[0].text;
  const [output] = Object.values(result.metafile.outputs);
  for (const imp of output.imports) {
    // Everything of Keen's own is inside: only static imports of vendored files remain.
    if (!imp.external || !isVendor(imp.path) || imp.kind !== 'import-statement')
      fail(`${prefix} still loads ${imp.path} (${imp.kind})`);
  }
  // The content security policy refuses code built from strings.
  if (/\beval\(|\bnew Function\(/.test(js)) fail(`${prefix} evaluates code from strings`);
  // An import() that esbuild could not follow would ask for a file that is gone.
  if (/\bimport\(/.test(js)) fail(`${prefix} still imports a module at run time`);
  const name = contentName(prefix, 'js', js);
  fs.writeFileSync(path.join(distDir, name), js);
  const files = Object.keys(result.metafile.inputs)
    .map((input) => path.resolve(root, input))
    // The generated entry is listed as if it were a file beside the pages.
    .filter((file) => file.startsWith(distDir + path.sep) && fs.existsSync(file));
  return { name, js, files, pages: group.filter((p) => p.entries.length).length };
}

const app = await bundle(
  'keen',
  pages.filter((p) => !isSignIn(p)),
);
const signIn = await bundle('keen-sign-in', pages.filter(isSignIn));
const bundledFiles = [...new Set([...app.files, ...signIn.files])];

// --- CSS ---------------------------------------------------------------------

const ownCss = KEEN_STYLES.map((name, i) => {
  const text = fs.readFileSync(path.join(distDir, name), 'utf8');
  if (i > 0) return text;
  if (!text.trimStart().startsWith(DESIGN_SYSTEM_IMPORT))
    fail(`styles.css no longer begins with ${DESIGN_SYSTEM_IMPORT}`);
  return text.trimStart().slice(DESIGN_SYSTEM_IMPORT.length);
}).join('\n');
const { code: css } = await transform(ownCss, {
  loader: 'css',
  minify: true,
  legalComments: 'eof',
});
if (/@import\b/.test(css)) fail('a Keen stylesheet imports another; link it from the pages');
const cssName = contentName('keen', 'css', css);
fs.writeFileSync(path.join(distDir, cssName), css);

// --- Pages -------------------------------------------------------------------

for (const page of pages) {
  const edits = [];
  if (page.scripts.length) {
    // The single module script runs where the first of the page's own did. A
    // sign-in page also fetches the app bundle at low priority for the page
    // that follows signing in.
    const first = page.scripts.find((s) => s.module) || page.scripts[0];
    const own = isSignIn(page) ? signIn : app;
    // Module scripts are fetched in CORS mode; the prefetch matches, so the
    // browser can use its copy.
    const prefetch = isSignIn(page) ? `<link rel="prefetch" href="/${app.name}" crossorigin/>` : '';
    for (const s of page.scripts)
      edits.push({
        ...s,
        text:
          s === first
            ? `<script type="module" src="/${own.name}" data-keen-entries="${page.entries.join(' ')}"></script>${prefetch}`
            : '',
      });
  }
  page.styles.forEach((s, i) =>
    edits.push({
      ...s,
      text: i
        ? ''
        : `<link rel="stylesheet" href="${DESIGN_SYSTEM_STYLES}"/><link rel="stylesheet" href="/${cssName}"/>`,
    }),
  );
  let html = page.html;
  for (const e of edits.sort((a, b) => b.start - a.start))
    html = html.slice(0, e.start) + e.text + html.slice(e.end);
  fs.writeFileSync(page.file, html);
}

// --- Remove what the bundles replace, and check nothing still names it -------

const removed = new Set([
  ...bundledFiles,
  ...KEEN_STYLES.map((name) => path.join(distDir, name)),
  ...CLASSIC_ENTRIES.map((name) => path.join(distDir, name)),
]);
for (const file of removed) fs.rmSync(file);
// Directories the modules leave empty go too.
for (const dir of [...new Set([...removed].map((f) => path.dirname(f)))].sort().reverse())
  if (dir !== distDir && fs.existsSync(dir) && !fs.readdirSync(dir).length) fs.rmdirSync(dir);

const remaining = walk(distDir);
for (const file of remaining.filter((f) => f.endsWith('.html'))) {
  const html = fs.readFileSync(file, 'utf8');
  for (const m of html.matchAll(/\s(?:src|href)="([^"#?]+\.(?:js|css))(?:[?#][^"]*)?"/g)) {
    const url = m[1];
    if (/^[a-z][a-z0-9+.-]*:|^\/\//i.test(url)) continue;
    const target = url.startsWith('/')
      ? path.join(distDir, url)
      : path.join(path.dirname(file), url);
    if (!fs.existsSync(target))
      fail(`${relative(file)} loads ${url}, which the build does not produce`);
  }
}

// --- Minify the files served as they are -------------------------------------

function minifiedInPlace(file) {
  const rel = relative(file);
  if (!/\.(js|css)$/.test(rel)) return false;
  if (rel.startsWith('vendor/')) return false;
  if (/\.min\.(js|css)$/.test(rel)) return false;
  return !BUNDLE_NAME.test(rel);
}
const individual = remaining.filter(minifiedInPlace);
for (const file of individual) {
  await build({
    entryPoints: [file],
    outfile: file,
    minify: true,
    sourcemap: false,
    allowOverwrite: true,
    bundle: false,
    ...(file.endsWith('.js') ? { format: 'esm' } : {}),
    platform: 'browser',
    legalComments: 'eof',
  });
}

// --- Compressed copies for gzip_static ----------------------------------------

let compressed = 0;
for (const file of walk(distDir)) {
  if (!COMPRESSIBLE.test(file)) continue;
  const data = fs.readFileSync(file);
  if (data.length < MIN_COMPRESS_BYTES) continue;
  const gz = zlib.gzipSync(data, { level: zlib.constants.Z_BEST_COMPRESSION });
  if (gz.length >= data.length) continue;
  fs.writeFileSync(`${file}.gz`, gz);
  compressed++;
}

const kb = (text) => `${(Buffer.byteLength(text) / 1024).toFixed(0)} KB`;
const gzkb = (text) => `${(zlib.gzipSync(text, { level: 9 }).length / 1024).toFixed(0)} KB gzip`;
console.log(
  [
    `Bundled ${bundledFiles.length} modules:`,
    `  ${app.name} for ${app.pages} pages (${kb(app.js)}, ${gzkb(app.js)})`,
    `  ${signIn.name} for ${signIn.pages} sign-in pages (${kb(signIn.js)}, ${gzkb(signIn.js)})`,
    `Bundled ${KEEN_STYLES.length} stylesheets into ${cssName} (${kb(css)}, ${gzkb(css)})`,
    `Minified ${individual.length} other files under dist/ (excluding public/vendor/); wrote ${compressed} gzip copies`,
  ].join('\n'),
);
