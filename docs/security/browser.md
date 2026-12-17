# Browser boundaries: design notes

How Keen implements the [browser guarantees in SECURITY.md](../../SECURITY.md#browser-boundaries): CSRF, rendering, proxy paths and downloads.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## CSRF and Origin

Cookie-authenticated writes require a matching CSRF cookie and header token. They reject any browser Origin other than `KEEN_PUBLIC_BASE_URL`. The request's Host and forwarded headers play no part in that check.

- The CSRF cookie is `__Host-keen_csrf` where cookies are Secure and no cookie domain is set. Keen then reads the token from no other cookie name. The UI reads that cookie first, and the configured name otherwise.
- Sign-in stores the token in the session, and a write must carry that session's token. Another account's token, or a cookie set by anything other than Keen, proves nothing.
- A signed-in browser without the CSRF cookie receives its session's token again with its next authenticated response.
- A browser authenticated by the trusted proxy has no Keen session. It receives a fresh random token, checked against its cookie alone.
- Sign-out runs before authentication, and checks the cookie, header and Origin.
- MFA ceremonies require `KEEN_PUBLIC_BASE_URL` as their Origin, and its host is the WebAuthn relying-party ID.

## Rendering, links and navigation

### Rich text

Plain text is escaped before HTML insertion. Rich text is reduced to a formatting allowlist on the server, and sanitised again when rendered.

Every rich-text editor starts through one shared helper. This matters because the vendored editor parses the content it is given unsafely: it turns escaped markup back into elements, and does the same to its own top-level text after every edit. So the helper ensures that:

- the editor always starts empty, and receives saved content only through the shared sanitiser,
- pasted or dropped HTML is sanitised before the editor's own handling sees it, and
- all top-level text is kept inside paragraphs as content loads, and before the editor reads each edit.

A drag of the editor's own content is left to the browser. The drag carries a one-use token only the page holds. A drop without it, or from an editor that has left the page, is sanitised.

**Comparing revisions.** A document's text, an incident's notes and a meeting's minutes are compared in one shared panel (`pages/text-revisions.js`), which reads each revision as plain text.

- Stored HTML passes the shared sanitiser and is parsed in an inert template.
- Only its text is compared, with Markdown-style markers for headings, lists and formatting (`richTextDiffText`).
- The design system's diff (`renderTextDiff`, `diffWords`) writes every line, word and label as text. The framework comparison escapes each piece it marks.
- No compared text is ever parsed as HTML or rendered as Markdown.

### Links and destinations

Links and post-login destinations are validated separately from HTML escaping. Same-origin link paths exclude backslashes and control characters, which browsers would otherwise resolve to another host.

A path the URL parser writes out again (a post-login destination, or a link carrying the selected framework) is checked again. Resolved dot segments (`/.//host`) can leave it beginning with `//`. SSO sign-in destinations and saved-search URLs also exclude dot segments, including percent-encoded ones.

**Stored links pass one check.** This covers every link a person or source stores (evidence, upstream guidance, diary, incident and document links, vendor websites, and webhook and integration source links), and every link drawn from imported guidance or an event's evidence. Each must be:

- an HTTP or HTTPS address with a host and no credentials, or
- where a Keen page is accepted, a same-site path without dot segments or encoded separators.

Backslashes, control characters and characters drawn as something else are refused anywhere in it. Upstream guidance links are absolute HTTP(S) addresses. A diary link may also be a `mailto:` address.

### Navigation search

The navigation bar's search dialog runs in the browser and sends no request of its own. It lists:

- the pages the drawn navigation links to, leaving out links inside hidden or feature-hidden elements,
- the person's saved shortcuts, at the addresses the shortcuts menu opens, and
- a search of Events, for accounts whose `/me` reports `can_view_events`.

A page result keeps its address only when it resolves to a path on Keen that does not begin with `//`. Results are written as text. A query reaches the Events address only as an encoded query value. The dialog is a convenience: each page's API checks its own permissions.

### Script policy

The supplied nginx policy restricts scripts to the installation's own origin, and blocks inline scripts, string evaluation and embedded objects. Inline styles remain allowed for the UI.

### Cached navigation

Each signed-in page carries the version of the account's navigation. This is a digest of the account (`/me`, which includes its permissions and switched-on features) and the framework list, from the API's page check (`/v1/auth/page`). nginx writes it into the page only in the digest's own form. The digest reaches only the signed-in person, who can read what it is a digest of.

- A browser tab keeps the navigation it last drew, with that version, in sessionStorage.
- A page draws it at once only when the versions match. Otherwise it waits for the account's shell (`/v1/me/shell`), and keeps feature-dependent elements hidden until it knows them.
- A permission or feature change therefore reaches the next page served. The API checks every request, whatever the navigation shows.
- Counts and saved searches are never kept.
- Signing out, and any page for the signed out, forgets the kept navigation.

## Request paths through the proxy

**Leading `//`.** The supplied nginx redirects a request whose path begins with `//` to `/` before choosing a location. Otherwise nginx would merge such a path into one it serves, while the browser keeps `//host` as the page's path.

- A request whose path begins with `//api/` gets 404, so an API client whose base URL ends in `/` sees an error and keeps its request method.
- A front proxy that rewrites the path hands nginx the merged path instead. So every Keen page outside Help replaces itself with `/` when its path begins with `//`, and the front proxy forwards the request URI unchanged.

**API targets.** Pages build API paths from record identifiers and query values, and send them with the page's session and CSRF token. So:

- The supplied nginx forwards an API request's target exactly as the browser sent it, less the `/api` prefix. It refuses a target that only normalises to `/api/`.
- The API refuses a target with a `.` or `..` segment, or with an encoded slash or backslash outside a route's `:path` parameter. An encoded `../` inside an identifier therefore cannot reach another route.
- The browser resolves `.` and `..` segments, encoded or not, before a request leaves. The UI's API helpers therefore refuse a path containing one.
- A front proxy must likewise forward API targets without decoding them or resolving their dot segments.

## Downloads, exports and caching

**CSV exports** neutralise formula-like text before it reaches spreadsheet cells. This applies at the start of a value, and after each semicolon or tab inside it, where a spreadsheet that takes that character as its column separator would start a cell.

**Downloads.**

- Filenames are encoded and stripped of header control characters.
- Downloads are served as attachments with `nosniff`.
- They keep their recorded media type only when a browser displays or saves it without interpreting it: PDF, PNG, JPEG, GIF and WebP images, office documents, plain text, CSV and JSON.
- Any other type, such as script, style sheet or markup, is served as `application/octet-stream`. An uploaded file therefore cannot act as same-origin script or style, whatever its uploader declared.

**Previews and caching.**

- PDF previews are rendered in a resource-limited child process, and cached in memory with per-process byte and entry limits.
- Masked text downloads have a 20 MiB input limit.
- Application responses use a no-store cache policy.
