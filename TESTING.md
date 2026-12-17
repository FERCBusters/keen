# Testing Keen

Run the suite from a checkout, using a disposable PostgreSQL database and a Valkey service. Never use production services or production credentials for CI.

## Local entry point

Install Python 3.11 or later, Poetry 2.x, Node.js 20.19 or later, and the API and test dependencies:

```sh
cd services/api
poetry install --with dev --no-root
cd ../..
npm ci --prefix services/ui/tests --ignore-scripts
export KEEN_TEST_DATABASE_URL='postgresql+psycopg2://keen_test:keen_test@localhost:5432/keen_test'
export KEEN_REDIS_URL='redis://localhost:6379/0'
bash tests.sh
```

The database user must be allowed to create and drop schemas in this disposable database.

`tests.sh`:

- sets the integration-test database variables and waits for PostgreSQL,
- runs all API tests with pytest, which discovers both pytest functions and unittest classes,
- rejects skipped tests,
- runs the frontend DOM suite, and
- checks first-party UI JavaScript syntax.

It returns nonzero on any failure, and writes JUnit XML to `test-results/pytest.xml`.

**How the database is used.** Tests run serially, and every database test runs on PostgreSQL.

- Suites use randomly named schemas, verify their selected schema, and drop it afterwards.
- Tests whose code commits its own work share one migrated schema through the `postgres_engine` fixture, which removes what each test stored.
- Stand-in databases are only for collectors whose subject is the upstream service.

**No external services needed.** The Keen Agent wire-format fixture is committed under `services/api/tests/fixtures`, so there is no need to check out the separate agent repository. Adapter tests use fixtures and mocks, and need no real Forgejo, Redmine, Auth0, SMTP or AWS credentials. MFA tests use synthetic keys and mocked delivery.

## Frontend behaviour and coverage

Run frontend tests on their own with `bash tests-ui.sh`, after installing the locked dependencies above. `npm test --prefix services/ui` runs the same tests without collecting coverage.

Test dependencies live under `services/ui/tests`, so they add no DOM emulation or coverage packages to the production bundle. Their `package.json` overrides the `glob` and `minimatch` that c8's `test-exclude` asks for, because no `test-exclude` release yet accepts the patched majors. Remove the override once one does.

**What the suite covers.** It exercises, among other things:

- mapping-editor draft creation and reset, against the actual admin HTML,
- current-event versus other-sample field groups, and sample changes,
- structured field boundaries,
- filter pill interactions, pagination and status formatting, and
- rich-text sanitisation.

The DOM harness imports complete local modules, and replaces the external design-system and API boundary with controlled responses. These DOM integration tests run in jsdom. Real-browser end-to-end behaviour is outside their scope.

**Reports.**

- `test-results/frontend.xml` holds JUnit results.
- Frontend HTML and LCOV reports live in `test-results/frontend-coverage/`.
- Coverage includes every first-party script under `services/ui/public`, the Help site's among them. Vendor code is excluded.
- The VM-module flag used by the harness can emit a Node experimental warning.

## Backend contracts and coverage

Further contracts cover authentication and session boundaries, authorisation, CSRF, trusted proxies, rate limits, caching, OTLP and agent payloads, structured mapping conditions, collector configuration, redaction, webhook replay protection, event filtering, exports and facets, and cross-framework control links. External services use controlled fakes, so no live provider credentials are needed.

### Focused runs

For a focused run, point the suite's database variables at the same disposable PostgreSQL database, and name the tests:

```sh
cd services/api
url='postgresql+psycopg2://keen_test:keen_test@localhost:5432/keen_test'
KEEN_DATABASE_URL="$url" KEEN_CONTRACT_TEST_DATABASE_URL="$url" \
  KEEN_RETENTION_TEST_DATABASE_URL="$url" KEEN_MFA_TEST_DATABASE_URL="$url" \
  KEEN_HOME_TEST_DATABASE_URL="$url" KEEN_REDIS_URL='redis://localhost:6379/0' \
  KEEN_BOOTSTRAP_ADMIN_USERNAME=test KEEN_BOOTSTRAP_ADMIN_PASSWORD=test-only-synthetic-passphrase \
  AWS_EC2_METADATA_DISABLED=true \
  poetry run pytest tests/test_features.py -q
```

Keen requires `KEEN_PUBLIC_BASE_URL` at start-up. The suite sets it to the test client's origin, `http://testserver`, unless the environment provides one.

A focused run is not the release gate. Keen supports PostgreSQL only, and the database contracts run there against the migrated release schema.

- A test whose database variable is unset fails, and names the variable.
- Each module gets a random schema, and each test a rolled-back transaction. Route commits use savepoints.
- Migration, retention and concurrency tests use their own PostgreSQL fixtures.

### Coverage

The full runner writes backend HTML, JSON and XML coverage under `test-results/`, and frontend reports alongside them. Both suites run even if backend tests fail.

Coverage measures the whole application, including modules a change leaves untouched. A change that leaves its behaviour untested fails the run:

- Every statement and branch of the API is tested. `tests.sh` requires that of pytest's combined statement and branch coverage.
- Every statement, branch and function of the first-party UI is tested. `tests-ui.sh` requires that of c8's coverage.

Use the HTML reports to find uncovered behaviour, then add assertions that exercise it through the page or API.

### Meaningful assertions

Each test asserts the outcome of the condition it reaches, so deleting or inverting that condition fails it. The outcome may be a status and message, a value, the rows kept or changed, or what was sent or logged.

- Fakes stand in only at boundaries such as network peers, Valkey, storage and the clock, to produce the failure a branch handles.
- Code that cannot run is removed.
- A guard on untrusted input or authorisation that no route reaches yet is tested by calling it directly.
- The API and the UI carry no coverage exclusions, such as `# pragma: no cover` or `c8 ignore` comments, and a change adds none.

### Time budgets

A test that holds work to a time budget measures it with `tests.timing.measured`.

Late in a run, a full garbage collection walks every object the test process holds. It takes longer than many budgets allow, and runs in whichever piece of work falls due for one. `measured` freezes the objects that exist as the timed block starts, so the block pays only for collecting what it allocates. `tests/test_time_budgets.py` refuses a budget timed with a bare clock.

## Python types

mypy checks `services/api/app` with the settings in `services/api/pyproject.toml`, including the pydantic plugin. The application has no findings.

Run it from `services/api` with `poetry run mypy`. CI and the pre-commit hooks run the same check, and any finding fails them.

## Tracing slow pages

`tools/keen-perf-trace.sh` records which pages and actions run which database queries on a Compose installation.

1. Run it from the directory Keen is started from.
2. Use Keen in a browser, typing short notes to mark each step.
3. End the trace with Enter on an empty line, or Ctrl-C.

Set `DURATION` to run it unattended.

**While it runs:**

- PostgreSQL logs every statement with its duration, and the plan of any statement slower than `SLOW_MS` (50 ms by default).
- The API and workers run with `KEEN_SQL_TRACE` on. Each statement then starts with a comment naming its API call and page, or its worker task.
- Plans time each step, which adds a little to every statement, so compare durations within a trace.

**Safety.**

- The script recreates those services from the Compose files they were started with. It refuses to start if those files, their settings or the image build have changed since.
- It switches both settings off when the trace ends, including after Ctrl-C, a lost terminal or an error. It puts back any of those PostgreSQL settings made earlier with `ALTER SYSTEM`.
- If it is killed outright, running it again reports what is still switched on, and how to switch it off.

**The report.** `tools/keen_perf_report.py` writes the summary in `report.txt`:

- page visits in order, with each API call's time,
- the time spent outside PostgreSQL,
- queries repeated within one call,
- the slowest statements with their plans, and
- lock waits, temporary files and table scans.

The capture directory and its `.tar.gz` also hold the raw logs. PostgreSQL logs statements with their values, so check `postgres.log`, and the plans and error messages in `report.txt`, before sharing a capture.

## Readable frontend source

**Formatting.** Install the pinned frontend tools with `npm ci --prefix services/ui/tests`. Run `bash format-ui.sh --write` to format first-party JavaScript and CSS, and `bash format-ui.sh --check` to check it. Pre-commit uses the same formatter for staged files. CI checks all first-party source, build scripts and UI tests. Generated files, dependencies and vendored code are excluded.

**HTML insertion lint.** `bash lint-ui.sh` checks first-party JavaScript for HTML inserted without `esc()`, the shared rich-text sanitiser, or the other escaping helpers listed in `services/ui/tests/eslint.config.js`. Pre-commit and CI run it too.

- Insertion sites that predate the check are counted per file in `services/ui/tests/eslint-suppressions.json`. New code adds none.
- When a change removes or escapes one of them, the check asks for `bash lint-ui.sh --prune`, which shrinks the list.
- Leave the list otherwise unedited.

**Python security lint.** `poetry run ruff check ../..` includes a set of security rules, listed in `ruff.toml`. They cover evaluated code or data, unsafe parsers and loaders, disabled TLS, shell commands, SQL assembled from strings, weak hashes and non-cryptographic random numbers. A line that is nonetheless safe carries `# noqa: <rule>` with the reason beside it.

**Build output.** The UI build writes minified JavaScript and CSS into `services/ui/dist/`. The files under `services/ui/public/` remain readable source. The Docker image serves the generated `dist/` directory.

## Security checks of the assembled application

Several backend tests check security through the assembled application, with its production middleware, real sign-in, CSRF and session storage:

- **`test_route_access_enforcement.py`** replays `tests/access_policy.py`. One account, with its permissions changed between groups of requests, sends every read with each permission set the rule admits, and every operation with the largest permission sets the rule refuses. Writes are never sent with a set that should be admitted.
- **`test_request_fuzzing.py`** sends every read hostile query and path values, and other parameters naming real records. It sends a few writes wrong JSON types and malformed bodies. Nothing may fail with a server error, take long enough to suggest injected work, or reflect markup into an HTML page.
- **Races on single-use and counted state** hold a row lock in one PostgreSQL transaction, and check that a second request waits for it and then sees the first's work. This covers the enrolment limit in `test_agent_enrollment_refusals.py`, and second-factor codes and challenges in MOSP's `tests/test_local_mfa.py`.

**Not tested automatically**, since only a deployment shows them:

- the headers and Content Security Policy nginx sends, as a real browser sees them,
- redirects and path handling through the proxy, and
- downloads from the deployed storage backend.

`services/ui/tests/nginx-security-policy.test.mjs` reads the nginx configuration, and the jsdom tests render hostile text, but neither is a browser or the proxy. Check these by hand on an installation you control whenever the UI build, the nginx configuration or the Content Security Policy changes.
