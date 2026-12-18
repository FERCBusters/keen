# Working on Keen

## Scope and structure

- Read the relevant code and tests before editing. Prefer small changes to the layer that owns the behaviour, using existing helpers and services.
- Keep HTTP handlers focused on validation, authorisation and responses.
- MOSP is the shared backend of KEEN, OSPMAE and MIDENA, pinned by commit in `services/api/pyproject.toml`. Shared security boundaries, sign-in, sessions, single sign-on, second factors and the permission mechanism live there.
  - KEEN-specific security policy lives in `services/api/app/security/`.
  - KEEN's part in MOSP's flows lives in `app/mosp_hooks.py`.
  - Collection behaviour goes in `ingest/`, and reusable domain operations in `services/`.
- Use the design system and shared UI helpers. Ask for the design system if you do not have that codebase to hand. Keep API authorisation authoritative even when the UI hides an action.
- Preserve connection identity through credentials, inputs, cursors, caches, artifacts, events and mapping rules. Connection-local state must live inside `connection_scope`. Process-global authentication caches are prohibited.
- Remove code only after checking all callers, configuration references and runtime entry points. Do not introduce compatibility machinery without a concrete supported use case.
- Trust declared types. Read typed settings, ORM columns and values the code has just built directly, without `getattr`, `isinstance`, `or ""` or `bool()`/`int()` wrappers. Keep such guards where data is untrusted or genuinely optional: upstream responses, evidence, request payloads, connection-scoped collector settings and nullable columns.

### One helper per behaviour

Before writing a helper, search for an existing one and reuse or extend it. A second copy of a helper is a defect, even when it starts out identical.

Where a behaviour must be the same everywhere (validating an email address, starting an editor, parsing a request body, counting an allowance):

- give it one shared helper,
- route every caller through it, and
- add a contract test that refuses a hand-rolled copy, and proves it would catch one.

Consistency is a security property: the copy that drifts is the one that fails. Prefer extending a shared helper to adding a local variant, and remove the duplicates a change touches.

### Shared helpers

**Security and permissions**

- `security/permissions.py`: Keen's permission catalogue, and the checks that depend on it.
- `mosp.security.permissions` and `mosp.security.roles`: permission and role checks. `permission_refused` words every refusal for a missing permission.
- `mosp.security.rate_limit`: `address_window_allow`, for every per-address limit.
- `api/dependencies/`: route guards, made with `mosp.api.guards` `permission_guard` and `guard_with`.
- `services/disclosure.py`: each answer's plan of the records its fields carry, `Reader`, and each kind's reading rule, declared by its owning module with `reads_kinds`.
- `mosp.security.urls`: `checked_link` for every link a request stores, and `shown_link` for a link drawn from text Keen did not check.
- `mosp.security.invisible`: `drawn` and `spaced`, for text Keen keeps from outside and shows.
- `mosp.security.encoding`: `digest`, `b64url` and `unb64url`.

**Requests, text and time**

- `mosp.api.forms`: `parse_form`, which `DomainRoute` installs as `request.form`.
- `mosp.core.email_address` `single_mailbox`, and `mosp.services.text` `clean_email` for request values: every address Keen stores, reads from an identity provider or sends to.
- `mosp.services.text`, including `clean_rich_text` for every stored rich-text field.
- `mosp.core.datetime_utils`, including `iso_or_none` and `iso_utc`, the ISO serialisers, which take dates, times and times of day.
- `mosp.services.concurrency`: `require_version` and `stale`, the one check and refusal for an edit made from a version that has moved on.

**Records**

- `services/record_types.py`: each record type's names, model, feature, labels and page. Never write a record page or a map of record types elsewhere.
- `services/entity_changelog.py`: `record_change`, the one way a change reaches a record's history, with the `ChangeContext` of the request that made it.
- `services/record_files.py`: files kept with a record, such as an incident's, an asset's or a licence's (storing, listing, downloading and removing them).
- `services/outside_links.py`: a record's titled links to outside pages.
- `storage/filenames.py`: download names and `attachment_media_type`.
- `services/control_refs.py`: control and clause summaries, and `clause_by_id_or_ref`.
- `core/references.py` `FRAMEWORK_SLUG` and `services/frameworks.py` `framework_parameter`: the form of a framework slug, and the framework a request names.
- The kind of a risk has one home on each side: `services/risks.py` `risk_method` and `pages/risk-common.js` `methodOf`. A screen that lists register risks lists simple and CIA risks alike, and labels each with `methodBadgeHtml`.

**Collection**

- `ingest/registry.py`: the source types. Each `app/ingest/<source>.py` declares itself with `register(Source(...))`. Queues, run budgets, schedules, pause switches, connection fields and evidence definitions are read from there. Never add a list of source names elsewhere.
- `ingest/common.py`: event storage.
- `ingest/links.py`: `upstream_page`, the link to the page upstream that shows a collected record. A collector keeps it as its pointer's `url`, which the Events list's Links column opens. `tests/test_upstream_links.py` refuses a pointer link built by hand.
- `ingest/cloud/base.py`.
- `mapping/rules.py`: `event_fields`, the one view of an event that rules match.

**UI**

- `app.js`, including `initRichTextEditors`, the only way to start a rich-text editor.
- `pages/record-files.js` and `pages/outside-links.js`: a record's files and outside links.
- `pages/asset-fields.js`: the lists and checks an asset is described with, in the wizard and on its page.
- The shared `pages/*-common.js` modules, `pages/license-common.js` among them (a licence's page, term and form).
- `pages/record-links-graph.js`: draws a record's own links.
- Chart colours, so a chart reads in light and dark themes alike: in CSS, accent marks take `--keen-chart-accent` and neutral ones the theme's ink; in script, `chartAccent`, `chartInk`, and `chartCanvas` with `isDarkCanvas` for colours worked out against what the chart is drawn on. Never give a chart a fixed light canvas, track or label colour, except in an export, whose page is white.

## Security invariants

### Routes and authorisation

- All HTTP routes enter the main application's authentication, authorisation, CSRF, body-limit and response-policy middleware.
- Public exceptions belong in `security/route_policy.py`, with exact methods and full route patterns, and a test explaining the alternative authentication boundary. Never exempt a whole path prefix for convenience.
- New protected routes need explicit permission and ownership checks for their objects, and regression tests against the assembled application. A route-only test with an injected administrator cannot establish authorisation correctness.
- Fail closed on authentication or authorisation uncertainty. Keep errors useful without disclosing credentials, private keys or upstream response bodies.
- API paths built from identifiers reach only the route they name:
  - the UI's API helpers in `app.js` refuse `.` and `..` segments, which the browser would resolve before sending,
  - the supplied proxy forwards the target as sent, and
  - the API refuses dot segments and encoded slashes outside `:path` parameters (`ENCODED_SLASH_ROUTES` in `security/request_policy.py`).

### Sessions and authentication

- Preserve fresh session IDs after authentication, atomic session updates, logout revocation, database-backed authorisation versions and MFA-version checks.
- Never turn a pending MFA challenge into an ordinary session, or trust client-provided roles or user IDs.
- Treat SSO, local and LDAP MFA, and trusted-proxy authentication as distinct authorities. Preserve issuer, audience, nonce and algorithm checks, browser-bound single-use state, PKCE, verified-email linking and factor-management reauthentication.
- Unsafe cookie-authenticated requests require CSRF and Origin checks.
- WebSockets need their own Origin, authentication, connection-limit and periodic-revalidation checks. HTTP middleware does not protect WebSockets automatically.

### Disclosure and relationships

- An answer that names or copies another record declares the field in its plan in `services/disclosure.py`, built with the request's reader (`Reader(db, user)`). A stored history uses `EVERYTHING` and its entity type's history plan.
  - Never mask a field with a flag passed by hand.
  - Never store another record's name or details in a field its own readers see (a context, a drafted note). Keep the other record's id, and resolve it for each reader.
  - `tests/test_disclosure.py` refuses an unclassified field and a `readable` flag.
  - `tests/test_record_disclosure.py` reads every route as an account named on records, as each permission and as each MCP scope. Seed any new kind of record or relationship there.
- When a change grants access through a relationship (an attendee list, a role's members, the account linked to a People record), review who can change that relationship, and require the granted authority to change it. Authority that follows a People record's account is listed in `services.people.LINK_AUTHORITIES`. `tests/test_people_link_authority.py` fails when an access rule reads that link without an entry.

### Outbound connections and credentials

- Always validate HTTPS certificate chains and hostnames. Never add `verify=False`, `CERT_NONE`, disabled hostname checks, or a fallback after TLS verification fails. Custom trust stores must keep both validations.
- Use `ingest/http.py` for built-in HTTP collection, and `integrations/transport.py` for custom integrations.
  - Decide which addresses a source may have only through `ingest/addresses.py`. `tests/test_outbound_addresses.py` refuses another.
  - Keep every client the boundary builds free of a cookie jar.
  - Preserve DNS and address validation, IP pinning, original-host TLS verification, response limits, redirect restrictions and credential-origin boundaries.
  - Review any additional network path explicitly.
- Bound every outbound request by one deadline from connecting to its last byte, response headers included (`ingest.http.budget` and `budgeted`). A socket timeout restarts with every byte.
- Never reuse credentials across connections. Store secrets through the encrypted credential layer or approved deployment secret references. Keep them out of logs, exceptions, revision histories, artifacts and UI responses.
- Machine credentials must not hold database connections waiting on their own work. Lock the credential's own row `NOWAIT`, bound other waits with `agents.credentials.bounded_lock_wait`, and check a credential before locking the row it names.
- Where senders share client addresses (webhooks, agents, enrolment fleets), count refused requests in their own per-address allowance. A sender without the credential then cannot spend a genuine sender's allowance.

### Injection and untrusted content

- Use bound SQL parameters and ORM expressions. Dynamic identifiers and orderings require fixed allowlists. Never evaluate configuration or evidence as Python, JavaScript, shell commands or templates.
- Treat evidence and stored text as untrusted. Use `textContent` or `esc()` for text, the shared sanitiser for rich HTML, scheme validation for links, and `navigation-security.js` for post-authentication destinations. HTML escaping alone does not make a URL safe.
- Keep scripts in external files, and event handlers in JavaScript listeners. Preserve the supplied CSP. Never restore inline scripts, `eval`, `new Function` or unsafe script-policy exceptions to fix a UI regression.
- Serve uploaded active content as attachments. Keep local storage paths within their configured root, and preserve download filename and header sanitisation. Native preview processing needs resource limits and maintained dependencies.
- An email field holds exactly one mailbox. Accept addresses through `clean_email` or `single_mailbox`, and let the mailer name its single envelope recipient. `tests/test_email_addresses.py` refuses hand-rolled `@` checks.

**Rich-text editors.** Start them only through `initRichTextEditors`, and give them content only through `setRichTextEditorValue`.

- The vendored editor re-parses the text it is given as HTML. So it always starts empty, and pasted or dropped HTML is sanitised before it sees it.
- It also re-parses its own top-level text after every edit. So the helper keeps top-level text inside paragraphs, both when content is loaded and in a capturing input listener before each edit reaches the editor.
- It unwraps any element it was not told to keep, which puts that element's text at the top level. So the helper names every tag the sanitiser allows as one the editor keeps.
- `rich-text-editors.test.mjs` refuses any other caller of Wysi, and records what the editor's re-parse creates.

### Regular expressions

- Route administrator-supplied regular expressions through `mosp.security.regex`, including file-managed configuration. Preserve its runtime timeout, input cap and bounded cache. Edit-time checks alone do not bound execution time.
- Compile every regular expression in the API through `mosp.security.regex`:
  - `scan_pattern` for patterns written in code. Keep a fixed pattern at module level, so a rejected shape stops the application at import.
  - `compile_pattern` for administrator-supplied ones.
- `scan_pattern` refuses:
  - a greedy or lazy repeat of anything wider than one character beyond 1,024 repetitions in all, because Python's engine keeps state for each, and
  - an unbounded repeat nested in another, unless one of them is possessive.
- Write `*+`, `++` or `{m,n}+` where the repeated parts cannot match the same text. This leaves the matches unchanged.
- `tests/test_regex_boundary.py` enforces the boundary and measures redaction memory.

### Bounded work

- Bound uploads, parsing, decompression, pagination and remote response sizes. Apply deadlines to expensive operations.
- A parsed document costs many times its size. Bound the input a parser accepts by the memory its costliest shape needs. `tests/test_parse_memory_budget.py` measures that against the worker limit.
- Parsers whose cost grows faster than their input (such as dateutil and backtracking regular expressions) read input bounded first to the length the value needs. Prefer patterns that are linear by construction.
- Recursive walks over requests, evidence or upstream data stop at `mosp.security.json_shape.MAX_DEPTH`. Request JSON is measured with `json_depth` before a model checks it. `tests/test_bounded_work.py` inventories every recursive function, whether it calls itself or another function of its module that calls it again. Give a new one a depth bound and an entry there.
- Give each new source type a `KEEN_<SOURCE>_RUN_SECONDS` budget below its schedule interval. Store progress as each input or page completes, and keep every worker task within the outer task limit.
- A collector that keeps a listing's pages until it has them all reads them inside `app.ingest.http.retained_listing`, or reduces each page to the fields it needs before the next. `tests/test_retained_listings.py` finds every page-keeping loop.
- Close network clients and streams on both success and failure. Avoid database transactions spanning idle WebSockets or unrelated network waits.

### One record cannot stop a collection run

One collected record or one rule must never stop a collection run.

- Bound each value before costly work. `mosp.security.regex` reads a fixed window, and `normalise_ingested_fields` clips every column. Contain any remaining failure to that record or rule.
- Every loop that writes collected events (in a collector, a custom API ingester or a cloud provider) iterates `ingest.common.RecordReader.each`.
  - Its `read` function turns one record into what is stored, without network or database work.
  - A record it cannot read is counted as one of the result's `invalid_records`, and the next is read.
  - Storing, upstream and time-limit failures stay in the loop body, and fail the input with its cursor retained.
- Ingesters decode upstream JSON with `mosp.security.json_shape.decode_json`, so a value nested past the interpreter's limit becomes `[nested too deeply]` instead of leaving its whole page unreadable.
- The Keen Agent receivers (`services/ueu_evidence.py::persist`, `services/agents.py::persist_batch`) instead store a request whole or refuse it. The agent keeps refused evidence queued. Skipping an envelope would acknowledge evidence that is not stored, and record a chain gap that blames the agent.
- `tests/test_record_containment.py` refuses:
  - a loop that writes events any other way, outside those two receivers,
  - a `read` function that touches the database, and
  - an ingester that decodes upstream JSON with `json.loads` or `response.json()`.

### The event loop

- Coroutines await only asynchronous calls. Hand database, Valkey, storage and broker work, and long Python work on a request body, to `run_in_threadpool` or `anyio.to_thread.run_sync`.
- JSON and form bodies are parsed off the loop by `DomainRoute`, so every route uses `app.api.routing.Router`.
- `tests/test_event_loop_blocking.py` checks every `async def`, middleware included, for calls on a database session, the calls in its `BLOCKING_CALLS`, and helpers in the same module that make them. Add a blocking helper from another module to that list.

## Validation

### Help pages

Help is hand-written HTML in `services/ui/public/help`. Keen's copy is the source that keen.cloud mirrors.

- Each page holds its own words between `<!-- content -->` and `<!-- /content -->`.
- `contents.json` lists the handbooks, their chapters and each chapter's pages.
- After editing a page or the contents, run `bash build-help-index.sh`. It rebuilds every page's frame (head, sidebar, chapter cards and Previous/Next links) and `generated-pages.json` from `contents.json`, then `search-index.js` from the pages.
- `help-site.test.mjs` fails while any of them differ. Never edit a page's frame, `generated-pages.json` or `search-index.js` by hand.

### Running tests

- `.github/workflows/tests.yml` and `tests.sh` are the authoritative test workflow. Run against a disposable PostgreSQL database and Valkey, since the suite changes database contents. Never point tests at an operational installation.
- For focused local work, run the affected backend tests against the same disposable PostgreSQL database, as `TESTING.md` shows, and `bash tests-ui.sh`. Keen supports PostgreSQL only, and the database contracts fail without one.
- Measure every time budget in a test with `tests.timing.measured`, which keeps collection of the rest of the test process out of the budget. `tests/test_time_budgets.py` refuses a bare clock.

### Security tests

- For security changes, add a reproducible negative test showing the attack prerequisite and its rejection. Test both the permitted behaviour and the boundary being protected, using synthetic credentials and local fixtures.
- Run the assembled-application contracts in `tests/test_security_design_contracts.py` after route, middleware, session or policy changes. Preserve the local TLS hostname verification regression.
- Test UI rendering and navigation with hostile strings as well as ordinary values. For CSP or vendor changes, verify actual vendor behaviour, and report any missing browser coverage.

### Dependencies and linting

- Update `pyproject.toml` and `poetry.lock` together for Python dependencies. Keep unrelated locked versions unchanged.
- Preserve pinned third-party Actions, image digests and design-system revisions. Pin a new third-party image with `python3 tools/docker_image_pins.py update`.
- Keep `poetry run ruff check ../..` and `poetry run ruff format --check ../..` (from `services/api`) clean. CI and the pre-commit hooks run both. Keep imports at the top of each module.
- Keep `poetry run mypy` (from `services/api`) free of findings. Make types visible to the checker with annotations and narrowing the code can rely on. Use `typing.cast` only where third-party type information is wrong or too loose, and `# type: ignore[code]` only with its reason on the same line.

### Validating and reporting

- Validate the exact final working tree after formatter or lint fixes. Include a fresh-process application import and the lifespan tests. Earlier results from a different tree do not validate the delivered code.
- Imported fixtures and public re-exports may be used indirectly. Mark them explicitly and preserve their contracts.
- Report what passed, what failed and what could not run. Never equate a focused run or a mocked UI suite with full PostgreSQL CI, production-browser validation or a penetration test.

## Security re-review whenever completing a round of work

Whenever you complete a round of work:

1. Work through the required security review checklist in SECURITY.md.
2. Record evidence and untested limitations.
3. Re-review SECURITY.md, and consider whether your changes weaken the security of Keen in any way.

Security issues include, but are not limited to:

- account takeover (session fixation, replay, confusion, race conditions, concurrent revocation)
- privilege escalation or auth bypass
- SQL injection or other injection attacks
- XSS
- SSRF
- CSRF
- trivial DoS or ReDoS
- open redirects
- MFA bypass when enabled
- memory leaks
- unbounded requests (size, lack of timeout and so on)
- middleware being overlooked or bypassable, due to insufficient route restriction or accidental hierarchy "inclusion"
- lack of validation of HTTPS certificates
- undesired following of redirects
- insufficient validation of OIDC parameters (such as issuer, claims, state and nonce) as the OIDC spec mandates
- one-time link or token replay attacks
- lack of credential isolation between common source ingester types where separate inputs are used (for example, when caching them)
- insufficient expiry of stale records
- sensitive data leaking into logs or output, including excessive exception traceback data
- inappropriate trust in client-side request data
- insufficient redaction of sensitive values where redaction features are expected in Keen
- other cryptographic failures
- data integrity risks and other race conditions
- lack of appropriate rate-limiting

### Fix the whole class

Fix each confirmed issue across its whole class:

1. Name the property it violates.
2. Search the codebase for every path sharing that property: other callers, parsers, limits, routes and collectors of the same shape.
3. Fix them all.
4. Enforce the property with a codebase-wide contract test, including a check that proves the test detects the original defect.

`tests/test_address_allowances.py`, `tests/test_download_media_types.py`, `tests/test_regex_boundary.py` and the XML boundary test in `tests/test_security_xml.py` show the pattern.

For a resource bound, test the costliest input shape at the largest size the boundary accepts, and measure the resource against its budget. A test replaying the reported payload establishes only that payload.

Exercise confirmed issues with reproducible negative tests. Recheck the fixes themselves, explain remaining limitations, and distinguish exploitable findings from defence-in-depth improvements. SECURITY.md describes current behaviour and realistic risks. Keep findings and fix history out of it.

Be as comprehensive in any security review of your completed work as you possibly can, while staying realistic about the viability of attack vectors.

## Documentation and delivery

- README describes current product capabilities and setup.
- SECURITY.md describes the current security model, realistic risks and reporting policy. Never use it as a list of fixed vulnerabilities.
  - Each of its areas separates guarantees, best-effort measures and accepted risks.
  - Add a guarantee only for a control the code enforces and a test checks.
  - Keep mechanisms, limits and defaults in the design notes under `docs/security/`, which change with the code that implements them.
- Operator and user guidance belongs in Help. Avoid deployment-specific demo assumptions in general guidance.
- Write in present tense, without release-update narratives or developer handover instructions in user-facing documentation. Do not add cumulative Markdown change reports to the repository.
- When delivering an incremental patch, state its base, verify it applies against that base, and include new files. Use a text patch compatible with `patch -p1`. Handle binary changes separately.
- Avoid contrastive-negation language.
- Write in Australian or British English.

## Writing Help

- Help is read by busy people. Write short sentences, and give each new point a sentence of its own. Keep semicolons out of prose: split the clauses into sentences, or into a list.
- Keep paragraphs to one to three sentences. Use `ol.steps` for a procedure, a list for a set of items, a table for reference values, and `dl.terms` for definitions.
- Give each page one task or idea, in roughly 150 to 600 words. When a page grows past that, split it into another page of the same chapter, and add that page to `contents.json`.
- A chapter's first page introduces the chapter in a `.lead` and a few sentences. The build lists its other pages beneath as cards.
- Put detail most readers can skip in a `details.more` panel whose summary begins "Going deeper:".
- Use `callout-note` for something to keep in mind, `callout-caution` for something that can go wrong or lose data, and `callout-tip` for a worked example.
- Start a list item or table cell with the action or the fact. Name interface labels exactly, in `<strong>`. Put configuration names, paths and values in `<code>`.
- Give every `h2` and `h3` an `id`. When a section moves, keep its `id` and update every link to it, including `context-help.js`, its tests, and links from application pages. `help-site.test.mjs` fails on a link to a missing page or heading.
- Title pages and chapters in sentence case, after the task they cover.

## Backend architecture

### Layers

The request path is middleware → HTTP adapter → domain operation → persistence or integration.

- **Middleware** handles cross-cutting request policy. It is not a separate controller layer. Preserve the central middleware in `main.py` and the exact public-route policy.
- **`app/api/routes/`** owns HTTP adapters: route declarations, permission dependencies, request parsing, status codes, cookies, headers, redirects, streaming and WebSockets.
  - Use `app.api.routing.Router`, so expected domain failures have a consistent HTTP response.
  - Protocol-specific route classes must extend `DomainRoute`.
  - Shared HTTP dependencies belong in `app/api/dependencies/`.
- **`app/services/`** owns use cases: domain validation, object-level access checks, queries, changes, audit records and transaction boundaries.
  - Services must not import `app.api`, FastAPI or Starlette, or accept HTTP request or response objects.
  - Pass validated values, the database session and the authenticated actor explicitly.
  - `ChangeContext` carries trusted request metadata when needed. Adapters supply only the metadata needed, using `mosp.api.context.change_context` when actor or client metadata is required.
  - Never populate the actor, roles or trusted client address from request payloads.
- **MOSP** owns authentication, sessions, cryptography and reusable security primitives.
- **`app/security/`** owns KEEN's own security policies: its permission catalogue, request size classes, MCP tokens, and hosted and demo rules. HTTP-aware authentication helpers are called at the adapter boundary.
- **`app/db/`** owns models and session setup. **`app/storage/`** owns artifact storage. **`app/ingest/`** and **`app/integrations/`** own collection and upstream transport.
- Services may use SQLAlchemy directly. Add another abstraction only when it serves a concrete responsibility.

### Errors and modules

- Domain errors use `services.errors.DomainError`, with a safe public message and optional response headers. Unexpected exceptions remain failures. Avoid catching broad exceptions merely to turn a failed write into success.
- Keep a cohesive feature in one service module. Use a feature package, such as `services/isms/` or `services/audits/`, when operations have distinct responsibilities.
- Shared schemas belong in `app/schemas.py`. Feature-specific schemas may live with their domain.
- Avoid importing private helpers from HTTP adapters. Extract shared helpers to their actual owner.

### Transactions and execution

- The domain operation owns its transaction. Shared mutation helpers should not commit independently.
- Preserve intentional multi-stage security transactions, row-lock ordering and revalidation.
- Adapters may release a preliminary authentication transaction before reading a bounded body. The operation must then reauthenticate under the required locks before writing.
- Preserve synchronous and asynchronous execution, query counts, session lifetimes, pagination and lazy streaming when extracting code.
- A service call is an ordinary in-process call. Do not add threads, network hops or new sessions to implement a layer boundary.
- Use the narrow `Upload` adapter for lazy attachment reads, and keep existing size limits.

### Tests

Test domain behaviour, and assembled HTTP and security behaviour. Update mocks to patch the owning module. `test_service_boundaries.py` enforces inward dependencies, and keeps ORM queries and changes out of HTTP adapters. Do not add compatibility re-exports to satisfy old test imports.

## Frontend source and domain boundaries

- Keep `bash lint-ui.sh --check` passing. Insert HTML through `esc()`, the shared sanitiser or a listed escaping helper. Run `bash lint-ui.sh --prune` when a change removes a suppressed site. Never add entries to `services/ui/tests/eslint-suppressions.json` by hand.
- Exempt a ruff security rule only on the line concerned, as `# noqa: <rule>` with the reason beside it, and only where the code is safe.
- Keep first-party JavaScript and CSS formatted with `bash format-ui.sh --write`, and verify with `bash format-ui.sh --check`. Install its pinned tools with `npm ci --prefix services/ui/tests`.
- Minification belongs in generated UI build output, never committed source. Do not reformat vendored code.
- Evidence export code belongs in `pages/evidence-export/`. Give page-specific preferences and state to its factory explicitly. Preserve masking, cleanup, filename handling and export cancellation when changing it.
- Forgejo and Gitea share one collector, `ingest/gitea_compatible.py`, with their own source names, settings, cursors and evidence. Give a product its own code only where its API actually differs.
