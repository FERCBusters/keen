# Working on Keen

## Scope and structure

- Read the relevant code and tests before editing. Prefer small changes to the layer that owns the behavior, using existing helpers and services.
- Keep HTTP handlers focused on validation, authorization and responses. Shared security boundaries, sign-in, sessions, single sign-on, second factors and the permission mechanism live in MOSP (the shared backend of KEEN, OSPMAE and MIDENA, pinned by commit in `services/api/pyproject.toml`); KEEN-specific security policy lives in `services/api/app/security/` and KEEN's part in MOSP's flows in `app/mosp_hooks.py`. Put collection behavior in `ingest/`, and reusable domain operations in `services/`.
- Use the design system and shared UI helpers. Ask for the design system if you do not have that codebase to hand. Keep API authorization authoritative even when the UI hides an action.
- Preserve connection identity through credentials, inputs, cursors, caches, artifacts, events and mapping rules. Connection-local state must live inside `connection_scope`; process-global authentication caches are prohibited.
- Remove code only after checking all callers, configuration references and runtime entry points. Do not introduce compatibility machinery without a concrete supported use case.
- Before writing a helper, search for an existing one and reuse or extend it. Shared homes include `security/permissions.py` (Keen's permission catalogue and the checks that depend on it), `mosp.security.permissions` and `mosp.security.roles` (permission and role checks; `permission_refused` words every refusal for a missing permission), `mosp.security.rate_limit` (`address_window_allow` for every per-address limit), `storage/filenames.py` (download names and `attachment_media_type`), `services/record_files.py` (files kept with a record, such as an incident's or an asset's: storing, listing, downloading and removing them), `services/outside_links.py` (a record's titled links to outside pages), `mosp.core.email_address` (`single_mailbox`, and `mosp.services.text` `clean_email` for request values: every address Keen stores, reads from an identity provider or sends to), `mosp.api.forms` (`parse_form`, which `DomainRoute` installs as `request.form`), `api/dependencies/` (route guards, made with `mosp.api.guards` `permission_guard` and `guard_with`), `services/control_refs.py` (control and clause summaries, and `clause_by_id_or_ref`), `services/record_types.py` (each record type's names, model, feature, labels and page; never write a record page or a map of record types elsewhere), `services/entity_changelog.py` (`record_change`, the one way a change reaches a record's history, with the `ChangeContext` of the request that made it), `mosp.services.concurrency` (`require_version` and `stale`, the one check and refusal for an edit made from a version that has moved on), `mosp.services.text` `clean_rich_text` (for every stored rich-text field), `mosp.security.urls` (`checked_link` for every link a request stores, `shown_link` for a link drawn from text Keen did not check), `mosp.security.invisible` (`drawn` and `spaced`, for text Keen keeps from outside and shows), `core/references.py` `FRAMEWORK_SLUG` and `services/frameworks.py` `framework_parameter` (the form of a framework slug, and the framework a request names), `mosp.services.text`, `mosp.core.datetime_utils` (including `iso_or_none` and `iso_utc`, the ISO serialisers, which take dates, times and times of day), `mosp.security.encoding` (`digest`, `b64url` and `unb64url`), `mapping/rules.py` (`event_fields`, the one view of an event that rules match), `ingest/registry.py` (the source types: each `app/ingest/<source>.py` declares itself with `register(Source(...))`, and queues, run budgets, schedules, pause switches, connection fields and evidence definitions are read from there; never add a list of source names elsewhere), `ingest/common.py` (event storage), `ingest/cloud/base.py` and, in the UI, `app.js` (including `initRichTextEditors`, the only way to start a rich-text editor), `pages/record-files.js` and `pages/outside-links.js` (a record's files and outside links) and the shared `pages/*-common.js` modules. The kind of a risk has one home on each side: `services/risks.py` `risk_method` and `pages/risk-common.js` `methodOf`; a screen that lists register risks lists simple and CIA risks alike and labels each with `methodBadgeHtml`, and a record's own links are drawn by `pages/record-links-graph.js`. A second copy of a helper is a defect even when it starts out identical.
- Where a behaviour must be the same everywhere (validating an email address, starting an editor, parsing a request body, counting an allowance), give it one shared helper, route every caller through it, and add a contract test that refuses a hand-rolled copy and proves it would catch one. Consistency is a security property: the copy that drifts is the one that fails. Prefer extending a shared helper to adding a local variant, and remove the duplicates a change touches.
- Trust declared types. Read typed settings, ORM columns and values the code has just built directly, without `getattr`, `isinstance`, `or ""` or `bool()`/`int()` wrappers. Keep such guards where data is untrusted or genuinely optional: upstream responses, evidence, request payloads, connection-scoped collector settings and nullable columns.

## Security invariants

- All HTTP routes enter the main application's authentication, authorization, CSRF, body-limit and response-policy middleware. Public exceptions belong in `security/route_policy.py`, with exact methods and full route patterns and a test explaining the alternative authentication boundary. Never exempt a whole path prefix for convenience.
- New protected routes need explicit permission/ownership checks for their objects and regression tests against the assembled application. A route-only test with an injected administrator cannot establish authorization correctness.
- Preserve fresh session IDs after authentication, atomic session updates, logout revocation, database-backed authorization versions and MFA-version checks. Never turn a pending MFA challenge into an ordinary session or trust client-provided roles or user IDs.
- Treat SSO, local/LDAP MFA and trusted-proxy authentication as distinct authorities. Preserve issuer/audience/nonce/algorithm checks, browser-bound single-use state, PKCE, verified-email linking and factor-management reauthentication.
- Unsafe cookie-authenticated requests require CSRF and Origin checks. WebSockets need their own Origin, authentication, connection-limit and periodic-revalidation checks; HTTP middleware does not protect WebSockets automatically.
- Always validate HTTPS certificate chains and hostnames. Do not add `verify=False`, `CERT_NONE`, disabled hostname checks or a fallback after TLS verification fails. Custom trust stores must retain both validations.
- Use `ingest/http.py` for built-in HTTP collection and `integrations/transport.py` for custom integrations. Preserve DNS/address validation, IP pinning, original-host TLS verification, response limits, redirect restrictions and credential-origin boundaries. Review any additional network path explicitly.
- Never reuse credentials across connections. Store secrets through the encrypted credential layer or approved deployment secret references; exclude them from logs, exceptions, revision histories, artifacts and UI responses.
- Use bound SQL parameters and ORM expressions. Dynamic identifiers/orderings require fixed allowlists. Never evaluate configuration or evidence as Python, JavaScript, shell commands or templates.
- Route administrator-supplied regular expressions through `mosp.security.regex`, including file-managed configuration. Preserve its runtime timeout, input cap and bounded cache. Edit-time checks alone do not bound execution time.
- Compile every regular expression in the API through `mosp.security.regex`: `scan_pattern` for patterns written in code, kept at module level where the pattern is fixed so a rejected shape stops the application at import, and `compile_pattern` for administrator-supplied ones. `scan_pattern` refuses a greedy or lazy repeat of anything wider than one character beyond 1,024 repetitions in all, because Python's engine keeps state for each, and an unbounded repeat nested in another unless one of them is possessive. Write `*+`, `++` or `{m,n}+` where the repeated parts cannot match the same text, which leaves the matches unchanged. `tests/test_regex_boundary.py` enforces the boundary and measures redaction memory.
- Bound uploads, parsing, decompression, pagination and remote response sizes. Apply deadlines to expensive operations. A parsed document costs many times its size, so bound the input a parser accepts by the memory its costliest shape needs; `tests/test_parse_memory_budget.py` measures that against the worker limit.
- One collected record or one rule must never stop a collection run. Bound each value before costly work (`mosp.security.regex` reads a fixed window; `normalise_ingested_fields` clips every column), and contain a remaining failure to that record or rule. Every loop that writes collected events, in a collector, a custom API ingester or a cloud provider, iterates `ingest.common.RecordReader.each`: its `read` function turns one record into what is stored, without network or database work, and a record it cannot read is counted as one of the result's `invalid_records` while the next is read. Storing, upstream and time-limit failures stay in the loop body and fail the input with its cursor retained. Ingesters decode upstream JSON with `mosp.security.json_shape.decode_json`, so a value nested past the interpreter's limit becomes `[nested too deeply]` instead of leaving its whole page unreadable. The Keen Agent receivers (`services/ueu_evidence.py::persist`, `services/agents.py::persist_batch`) instead store a request whole or refuse it: the agent keeps refused evidence queued, and skipping an envelope would acknowledge evidence that is not stored and record a chain gap that blames the agent. `tests/test_record_containment.py` refuses a loop that writes events any other way, outside those two, a `read` function that touches the database, and an ingester that decodes upstream JSON with `json.loads` or `response.json()`. Close network clients and streams on both success and failure; avoid database transactions spanning idle WebSockets or unrelated network waits.
- Rich-text editors start only through `initRichTextEditors` and receive content only through `setRichTextEditorValue`: the vendored editor re-parses the text it is given as HTML, so it always starts empty, and pasted or dropped HTML is sanitised before it sees it. It re-parses its own top-level text after every edit too, so the helper keeps top-level text inside paragraphs, when content is loaded and in a capturing input listener before each edit reaches the editor, and it unwraps any element it was not told to keep, which puts that element's text at the top level, so the helper names every tag the sanitiser allows as one the editor keeps. `rich-text-editors.test.mjs` refuses any other caller of Wysi and records what the editor's re-parse creates.
- An email field holds exactly one mailbox. Accept addresses through `clean_email`/`single_mailbox`, and let the mailer name its single envelope recipient; `tests/test_email_addresses.py` refuses hand-rolled `@` checks.
- Treat evidence and stored text as untrusted. Use `textContent` or `esc()` for text, the shared sanitizer for rich HTML, scheme validation for links, and `navigation-security.js` for post-authentication destinations. HTML escaping alone does not make a URL safe.
- Keep scripts in external files and event handlers in JavaScript listeners. Preserve the supplied CSP; do not restore inline scripts, `eval`, `new Function`, or unsafe script policy exceptions to fix a UI regression.
- Serve uploaded active content as attachments. Keep local storage paths within their configured root and preserve download filename/header sanitization. Native preview processing needs resource limits and maintained dependencies.
- Fail closed on authentication or authorization uncertainty. Keep errors useful without disclosing credentials, private keys or upstream response bodies.
- When a change grants access through a relationship (an attendee list, a role's members, the account linked to a People record), review who can change that relationship and require the granted authority to change it. Authority that follows a People record's account is listed in `services.people.LINK_AUTHORITIES`; `tests/test_people_link_authority.py` fails when an access rule reads that link without an entry.
- Coroutines await only asynchronous calls. Hand database, Valkey, storage and broker work, and long Python work on a request body, to `run_in_threadpool` or `anyio.to_thread.run_sync`. JSON and form bodies are parsed off the loop by `DomainRoute`, so every route uses `app.api.routing.Router`. `tests/test_event_loop_blocking.py` checks every `async def`, middleware included, for calls on a database session, the calls in its `BLOCKING_CALLS` and helpers in the same module that make them; add a blocking helper from another module to that list.
- Recursive walks over requests, evidence or upstream data stop at `mosp.security.json_shape.MAX_DEPTH`, and request JSON is measured with `json_depth` before a model checks it. `tests/test_bounded_work.py` inventories every self-recursive function; give a new one a depth bound and an entry there.
- Parsers whose cost grows faster than their input, such as dateutil and backtracking regular expressions, read input bounded first to the length the value needs; prefer patterns that are linear by construction.
- Bound every outbound request by one deadline from connecting to its last byte, response headers included (`ingest.http.budget` and `budgeted`); a socket timeout restarts with every byte. Give each new source type a `KEEN_<SOURCE>_RUN_SECONDS` budget below its schedule interval, store progress as each input or page completes, and keep every worker task within the outer task limit.
- Machine credentials must not hold database connections waiting on their own work: lock the credential's own row `NOWAIT`, bound other waits with `agents.credentials.bounded_lock_wait`, and check a credential before locking the row it names.
- Where senders share client addresses (webhooks, agents, enrolment fleets), count refused requests in their own per-address allowance, so a sender without the credential cannot spend a genuine sender's allowance.
- A collector that keeps a listing's pages until it has them all reads them inside `app.ingest.http.retained_listing`, or reduces each page to the fields it needs before the next; `tests/test_retained_listings.py` finds every page-keeping loop.
- API paths built from identifiers reach only the route they name: the UI's API helpers in `app.js` refuse `.` and `..` segments, which the browser would resolve before sending, the supplied proxy forwards the target as sent, and the API refuses dot segments and encoded slashes outside `:path` parameters (`ENCODED_SLASH_ROUTES` in `security/request_policy.py`).

## Validation

- Help is hand-written HTML in `services/ui/public/help`, and Keen's copy is the source that keen.cloud mirrors. After editing a Help page run `bash build-help-index.sh`, which rebuilds `search-index.js` from the pages; `help-site.test.mjs` fails while the two differ. Never edit `search-index.js` by hand.
- Use `.github/workflows/tests.yml` and `tests.sh` as the authoritative test workflow. Run against a disposable PostgreSQL database and Valkey; the suite changes database contents. Never point tests at an operational installation.
- For focused local work, run the affected backend tests against the same disposable PostgreSQL database, as `TESTING.md` shows, and `bash tests-ui.sh`. Keen supports PostgreSQL only; the database contracts fail without one.
- Measure every time budget in a test with `tests.timing.measured`, which keeps collection of the rest of the test process out of the budget; `tests/test_time_budgets.py` refuses a bare clock.
- For security changes, add a reproducible negative test demonstrating the attack prerequisite and rejection. Test both permitted behavior and the boundary being protected, using synthetic credentials and local fixtures.
- Run the assembled-application contracts in `tests/test_security_design_contracts.py` after route, middleware, session or policy changes. Preserve the local TLS hostname verification regression.
- Test UI rendering and navigation with hostile strings as well as ordinary values. For CSP or vendor changes, verify actual vendor behavior and report any missing browser coverage.
- Update `pyproject.toml` and `poetry.lock` together for Python dependencies. Keep unrelated locked versions unchanged. Preserve pinned third-party Actions, image digests and design-system revisions. Pin a new third-party image with `python3 tools/docker_image_pins.py update`.
- Keep `poetry run ruff check ../..` and `poetry run ruff format --check ../..` (from `services/api`) clean; CI and the pre-commit hooks run both. Keep imports at the top of each module.
- Keep `poetry run mypy` (from `services/api`) free of findings. Make types visible to the checker with annotations and narrowing that the code can rely on; use `typing.cast` only where third-party type information is wrong or too loose, and `# type: ignore[code]` only with its reason on the same line.
- Validate the exact final working tree after formatter or lint fixes. Include a fresh-process application import and the lifespan tests; earlier results from a different tree do not validate the delivered code. Imported fixtures and public re-exports may be used indirectly: mark them explicitly and preserve their contracts.
- Report what passed, what failed and what could not run. Do not equate a focused run or a mocked UI suite with full PostgreSQL CI, production-browser validation or a penetration test.

## Security re-review whenever completing a round of work

Whenever completing a round of work, work through the required security review checklist in SECURITY.md, record evidence and untested limitations, and re-review the SECURITY.md and consider whether the changes you have implemented weaken in any way the security of Keen. Examples of security issues include but are not limited to:

- account takeover (session fixation/replay/confusion/race condition/concurrent revocation)
- privilege escalation or auth bypass
- SQL injection or other injection attacks
- XSS
- SSRF
- CSRF
- trivial DoS or reDoS
- open redirects
- MFA bypass when enabled
- memory leaks
- unbounded requests (size/lack of timeout etc)
- middleware being overlooked or bypassable due to insufficient route restriction/accidental hierarchy 'inclusion'
- lack of validation of HTTPS certs
- undesired following of redirects
- insufficient validation of OIDC parameters (e.g issuer, claims, state/nonce and others) as mandated per the OIDC spec
- one-time link/token replay attacks
- lack of credential isolation between common source ingester types where separate inputs are used (e.g when caching them)
- insufficient expiry of stale records
- sensitive data leaking into logs or output, including excessive exception traceback data
- inappropriate trusting of client-side request data
- insufficient redaction of sensitive values where redaction features are expected in Keen
- other cryptographic failures
- data integrity risks and/or other race conditions
- lack of appropriate rate-limiting

Fix each confirmed issue across its whole class. Name the property it violates, search the codebase for every path sharing that property (other callers, parsers, limits, routes and collectors of the same shape), fix them all, and enforce the property with a codebase-wide contract test that includes a check proving the test detects the original defect. `tests/test_address_allowances.py`, `tests/test_download_media_types.py`, `tests/test_regex_boundary.py` and the XML boundary test in `tests/test_security_xml.py` show the pattern. For a resource bound, test the costliest input shape at the largest size the boundary accepts and measure the resource against its budget; a test replaying the reported payload establishes only that payload.

Exercise confirmed issues with reproducible negative tests. Recheck the fixes themselves, explain remaining limitations, and distinguish exploitable findings from defense-in-depth improvements. SECURITY.md describes current behavior and realistic risks; keep findings and fix history out of it.

Be as comprehensive in any security review of your completed work as you possibly can, whilst also being realistic about viability of attack vectors.

## Documentation and delivery

- README describes current product capabilities and setup. SECURITY.md describes the current security model, realistic risks and reporting policy; never use it as a list of fixed vulnerabilities. Each of its areas separates guarantees, best-effort measures and accepted risks: add a guarantee only for a control the code enforces and a test checks, and keep mechanisms, limits and defaults in the design notes under `docs/security/`, which change with the code that implements them.
- Operator and user guidance belongs in Help. Avoid deployment-specific demo assumptions in general guidance.
- Write in present tense, without release-update narratives or developer handover instructions in user-facing documentation. Do not add cumulative Markdown change reports to the repository.
- When delivering an incremental patch, state its base, verify application against that base, and include new files. Use a text patch compatible with `patch -p1`; handle binary changes separately.
- Avoid contrastive-negation language.
- Write in Australian or British English.

## Backend architecture

- The request path is middleware → HTTP adapter → domain operation → persistence or integration. Middleware handles cross-cutting request policy; it is not a separate controller layer. Preserve the central middleware in `main.py` and the exact public-route policy.
- `app/api/routes/` owns HTTP adapters: route declarations, permission dependencies, request parsing, status codes, cookies, headers, redirects, streaming and WebSockets. Use `app.api.routing.Router` so expected domain failures have a consistent HTTP response. Protocol-specific route classes must extend `DomainRoute`. Shared HTTP dependencies belong in `app/api/dependencies/`.
- `app/services/` owns use cases: domain validation, object-level access checks, queries, mutations, audit records and transaction boundaries. Services must not import `app.api`, FastAPI or Starlette, or accept HTTP request/response objects. Pass validated values, the database session and authenticated actor explicitly. `ChangeContext` carries trusted request metadata when needed; adapters supply only the metadata needed, using `mosp.api.context.change_context` when actor or client metadata is required. Never populate the actor, roles or trusted client address from request payloads.
- Domain errors use `services.errors.DomainError` with a safe public message and optional response headers. Unexpected exceptions remain failures. Avoid catching broad exceptions merely to turn a failed write into success.
- Keep a cohesive feature in one service module. Use a feature package, such as `services/isms/` or `services/audits/`, when operations have distinct responsibilities. Shared schemas belong in `app/schemas.py`; feature-specific schemas may live with their domain. Avoid importing private helpers from HTTP adapters. Extract shared helpers to their actual owner.
- MOSP owns authentication, sessions, cryptography and reusable security primitives; `app/security/` owns KEEN's own security policies (its permission catalogue, request size classes, MCP tokens, hosted and demo rules); HTTP-aware authentication helpers are called at the adapter boundary. `app/db/` owns models and session setup, `app/storage/` owns artifact storage, and `app/ingest/` and `app/integrations/` own collection and upstream transport. Services may use SQLAlchemy directly; add another abstraction only when it serves a concrete responsibility.
- The domain operation owns its transaction. Shared mutation helpers should not commit independently. Preserve intentional multi-stage security transactions, row-lock ordering and revalidation. Adapters may release a preliminary authentication transaction before reading a bounded body; the operation must reauthenticate under the required locks before writing.
- Preserve synchronous/asynchronous execution, query counts, session lifetimes, pagination and lazy streaming when extracting code. A service call is an ordinary in-process call. Do not add threads, network hops or new sessions to implement a layer boundary. Use the narrow `Upload` adapter for lazy attachment reads and retain existing size limits.
- Test domain behaviour and assembled HTTP/security behaviour. Update mocks to patch the owning module. `test_service_boundaries.py` enforces inward dependencies and keeps ORM queries and mutations out of HTTP adapters; do not add compatibility re-exports to satisfy old test imports.

## Frontend source and domain boundaries

- Keep `bash lint-ui.sh --check` passing: insert HTML through `esc()`, the
  shared sanitiser or a listed escaping helper, and run `bash lint-ui.sh --prune`
  when a change removes a suppressed site. Never add entries to
  `services/ui/tests/eslint-suppressions.json` by hand.
- Exempt a ruff security rule only on the line concerned, as
  `# noqa: <rule>` with the reason beside it, and only where the code is safe.
- Keep first-party JavaScript and CSS formatted with `bash format-ui.sh --write`;
  verify with `bash format-ui.sh --check`. Install its pinned tools using
  `npm ci --prefix services/ui/tests`. Minification belongs in generated UI build
  output, never committed source. Do not reformat vendored code.
- Evidence export code belongs in `pages/evidence-export/`; give page-specific
  preferences and state to its factory explicitly. Preserve masking, cleanup,
  filename handling and export cancellation when changing it.
- Forgejo and Gitea share one collector, `ingest/gitea_compatible.py`, with
  their own source names, settings, cursors and evidence. Give a product its
  own code only where its API actually differs.
