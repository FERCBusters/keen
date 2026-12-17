# Availability and resource bounds: design notes

How Keen implements the [availability guarantees in SECURITY.md](../../SECURITY.md#availability-and-resource-bounds): request, collection, pattern and query bounds.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## Requests

### Body size

Request bodies are bounded before parsing, including chunked bodies:

- 40 MiB in general. This bounds a request of comment or incident attachments as a whole.
- 100 MiB for ISMS document files and audit final reports. These are hashed and stored from the request's temporary file in bounded chunks.

The application parses at most 2 MiB of JSON from a request, whatever content type it declares, or 40 MiB from an administration request under `/v1/admin/`. Webhooks and agents read their bodies under their own limits.

A request's body, up to its route's limit, is read before its credentials are checked. nginx's `client_max_body_size` and connection limits therefore also bound what unauthenticated clients can send.

### Slow clients

The supplied nginx reads a request's whole header within its 60-second default, and buffers the body before passing it on. The API reads any body within 30 seconds. A client that sends its headers or body a byte at a time therefore holds no API worker.

### Keeping the event loop free

Each API process serves every request from one event loop.

- JSON is decoded in a worker thread. Python's decoder holds the interpreter lock while it runs, so a large document can still pause the process briefly.
- Multipart and URL-encoded forms, whether a handler or a declared file parameter reads them, are spooled to a temporary file and parsed in a worker thread.
- The authentication and audit-trail middleware, webhook and metric deliveries, question posts, diary entries, imports and sign-in callbacks do their database, Valkey, storage and broker work in the thread pool. A slow query or a large delivery then holds up only its own request.
- A contract test refuses a coroutine that does such work itself.

### JSON shape

- JSON request bodies must be standard JSON, nested no deeper than 64 levels. Non-finite numbers are rejected.
- MCP requests to `/v1/mcp` are the exception. The MCP SDK decodes them, within the limits the MCP notes describe (a value count and a body size, checked before the bearer).
- Outside the administration namespace, a JSON body holds at most 20,000 values. FastAPI checks a body against its route's model on the event loop, at a cost for each value and for each error it finds. The costliest accepted body takes a small fraction of a second.
- A signed effectiveness-metric submission is held to the same 20,000 values, and refused with 413 beyond them, since every later reader of the result pays for each one.

**NUL characters.** PostgreSQL cannot store them. Request paths and query strings containing them are rejected. JSON request text, question form text and collected evidence store them as U+FFFD replacement characters, so one such record cannot halt a collection run.

Validation errors name the invalid fields without echoing submitted values.

## Collected data

### Nesting

Collected structures are walked at most 64 levels deep, so no record exhausts the interpreter's recursion limit or stops its collection run.

- A JSON log line nested more deeply is stored as text.
- A deeper JSON artifact is redacted and masked as text.
- The deeper parts of other collected payloads are stored as `[nested too deeply]`.

Upstream responses are decoded without the interpreter's nesting limit. A page holding a value nested deeper than 64 levels is read with that value's deeper parts as `[nested too deeply]`, so one such value cannot leave the rest of its page unreadable.

### One bad record cannot stop a run

Every loop that writes collected events (in a collector, a custom API ingester or a cloud provider) reads each record through one reader that does no network or database work.

- A record whose shape or values cannot be read is left out, and counted as `invalid_records` in its run's result.
- The records after it are stored, and the cursor moves past it.
- Upstream, storage and time-limit failures still stop the input, with its cursor retained.

**Keen Agent requests are different.** They are verified and stored whole, or refused. The agent keeps refused evidence queued and reports itself blocked. Skipping one envelope would acknowledge evidence Keen never stored, and leave a gap in the agent's chain that would read as the agent's own deletion.

### Values the database cannot hold

- Collected labels longer than their event columns are clipped after redaction and masking.
- A summary is kept to its first 32,768 characters, within what its search index accepts. The whole text stays in the payload and artifact.

No collected value is therefore refused by the database, and none can halt a collection run.

- Every view of an event encodes its payload and pointer value by value on the API's event loop. So a collected record of more than 100,000 values (the bound Keen decodes outside JSON to) keeps a `payload_omitted` marker as its payload, and only its artifact keeps it whole.
- A pointer member copied from upstream that holds more than 1,000 values is replaced by a marker, while the collector's own locator keys are kept.
- NUL characters and lone surrogates, which PostgreSQL text cannot hold, are stored as replacement characters.
- NaN and infinite numbers, which JSON parsers accept and JSONB refuses, are stored as their text.
- The same holds for the record a custom API measurement keeps beside its event (which keeps at most 20,000 values), and for the samples a preview keeps.

### Custom API records

A custom API record whose values its definition cannot use is left out and counted in its run's result. This covers:

- a missing or empty identifier or summary,
- an unreadable or future timestamp,
- a link that is not HTTP or HTTPS, or is longer than 2,048 characters,
- an out-of-range value, and
- a detail path its values would steer.

The cursor moves only past stored records. The rest of the run is kept, and a future-dated record is read again once its time arrives.

### Dates

Feeds and the other collectors store a record with the date its source gives it.

- A collection cursor is never set later than the present. A record dated ahead therefore cannot carry the cursor past what its source publishes afterwards.
- Evidence retention counts every event from the earlier of its own date and the time Keen collected it. A future-dated record neither holds a place among the newest events nor outlasts an age limit.
- Feed dates longer than 64 characters are not parsed, since the date parser's time grows with the square of its input.
- Custom API `Link` headers are read in time linear in their length.

### Feeds

RSS, Atom and Git activity feeds are refused when their document type declaration has an internal subset (where entities and default attribute values are declared). A parsed feed therefore holds no more text than its response. A declaration naming an external DTD is accepted, and that DTD is never fetched.

A feed that declares a namespace name longer than 96 bytes (as UTF-8, or as the parsed tree stores it) is also refused. A parsed tree repeats the name in each distinct element and attribute name that uses it.

A parsed tree costs many times its text whatever the document's shape. Feed documents over 2 MiB, measured in the bytes of their UTF-8, are refused before parsing. The costliest accepted document, and the costliest JSON within the collection response limit, parse within the HTTP worker's memory limit with room for its baseline. Tests measure both against the limit Compose sets.

### 1Password and Bitwarden

Collection reads each response within 8 MiB, and keeps no page beyond the one it is storing.

- Each page is stored and committed, with the position or paging value that follows it, before the next is requested.
- A 1Password stream continues from the position saved with its last page.
- A Bitwarden cursor moves to the end of a time window only once every page of that window is stored.
- A run that fails or is stopped therefore keeps its pages and skips nothing.

**Refused with an error for that stream:** a page holding more events than were asked for, a paging value that repeats, and one that is not printable text of at most 4,096 characters.

**Records that cannot hold up the others.**

- An entry that is not an object is left out, and counted in the run's result.
- An event without a readable time is dated when it was collected.
- Upstream codes become part of an action only when they are short plain names.

A position or paging value the service no longer accepts is replaced once, by reading again from the newest stored event, or from the window's first page. Events read twice are stored once.

### Cloudflare

Audit-log collection reads each response within the same 8 MiB. It reads the log in time windows as Bitwarden's is read, sharing its collector loop.

- Each page is stored and committed with the paging value that follows it.
- The cursor moves to a window's end only once every page of it is stored.
- A page without entries ends its window.
- An answer that does not report success, a page of more than 1,000 entries, and a paging value that repeats are refused with an error, and keep the cursor.
- Cloudflare gives each entry an identifier, so an entry read twice is stored once.

Entries name their actor and the address they acted from. They are stored as Cloudflare lists them, subject to Keen's redaction and masking, with two further limits:

- The actor column never falls back to an API token's name, which redaction withholds from the stored entry.
- A resource whose product or type, or whose request's path up to any query, is named like a sensitive key (an API token, a tunnel's token, a Worker's secret) has its request and response withheld. Those can hold the secret itself under ordinary names.

### Mosyle

Collection reads each response within the same 8 MiB, and keeps no page beyond the one it is storing. Administrator action logs are read in time windows.

- Each page is stored and committed with the number of the page that follows.
- The cursor moves to a window's end (never later than the present) only once every page of it is stored.
- A page ends its window when it holds no logs, or when it is shorter than the page size Mosyle states and the count of logs Mosyle states reaches no further page. Otherwise the next page is asked for.

**Refused with an error, keeping the cursor:** an answer that is not an object holding a list of logs, and a page of more than 5,000 logs. An unreadable answer therefore never counts as an empty page. A window claiming more than 1,000 pages is refused with an error that names the setting to lower.

**Individual entries.**

- An entry that is not an object is left out and counted.
- A log's date and time, which Mosyle writes without a time zone, is taken as UTC. A log without a readable time is dated when it was collected.
- An action name is built from the plain words in the first 64 characters of Mosyle's own.
- Mosyle gives a log no identifier, so its content tells it apart, and a log read twice is stored once.

### Git forges and BookStack

GitHub, Gitea and Forgejo activity listings, and BookStack page listings, keep their pages until they have them all.

- They read them within one allowance of 16 MiB of upstream data (the collection response limit). Tests measure the costliest kept pages against the same limit.
- A listing that would keep more is refused with an error for that input.
- A listing read inside another draws on what that one has left.
- When Gitea or Forgejo activity since the cursor exceeds the allowance, the collector reads it a day at a time instead, storing and committing each day with the cursor before the next. It fails only at a day that alone exceeds it.
- GitLab stores and commits project activity a page at a time.
- Repository and project discovery keeps only the names and identifiers it uses.
- A page holding more items than requested is refused.
- Gitea and Forgejo activity paging stops at the first page older than the cursor.
- A BookStack input that names several books holds every book's listing for the run, each read within its own allowance.

Cloud posture collectors keep the inventory a provider's management API returns, within their page limits, without this allowance.

## Regular expressions

### Shape check

Every regular expression the API runs compiles in `mosp.security.regex`. A pattern written in Keen's code passes a shape check as it compiles (at import, for a fixed pattern), so the API does not start with one that fails.

- A greedy or lazy repeat of a group, capture or alternatives holds state for at most 1,024 repetitions in all, since Python's engine keeps state for each one.
- An unbounded repeat inside another repeat is possessive, unless the outer one is.

Matching memory therefore does not grow with the text, and nested repeats cannot backtrack exponentially. The request and collection size limits bound the remaining polynomial time. Redacting and masking megabytes of quoted evidence takes a few copies of the text, which tests measure at 4 MiB. Field patterns that request schemas declare meet the same check.

### Mapping rules

- Patterns are limited to 512 characters.
- Matching reads at most the first 4,096 characters of each value.
- Each match is limited to 25 ms of processor time.
- The compiled-pattern cache holds at most 256 entries.

Within that window an ordinary pattern uses a small fraction of its time, so evidence of any length is stored and mapped. A pattern that still exhausts its time on an event is the rule's own problem: that rule does not match the event, the event is stored, every other rule still applies, and the API log names the rule without any event content.

A rule's exact conditions on connection, collector and source are checked before its patterns, so its patterns never read events from other sources.

**Timing.** A match keeps Python's interpreter lock while it runs, so other threads' Python work is not charged to its time limit. A match ended by other threads' native work, before using 25 ms of its own thread's time, is tried again, up to three attempts in all.

**Rejected outright:** unsafe repetition, backreferences, and expanded mode (the `x` flag, under which Python reads some quantifiers as text).

These limits also apply to file-managed mapping patterns and BookStack configurable selectors. Fixed BookStack HTML-preview patterns use 25 ms substitution timeouts and a 65,536-character preview input cap. A timeout omits the optional preview.

Per-match limits do not establish a total CPU budget across many events and rules.

### Event filters

Event-filter regular expressions match in PostgreSQL. They meet the same pattern checks. Back-references (a backslash followed by a digit) and lookahead or lookbehind are also refused. On PostgreSQL, every event list, facet, export, volume chart and source graph that applies them stops each statement after 5 seconds.

## Queries and exports

- Event volume charts reject windows needing more than 5,000 buckets, before querying.
- An event export reads at most 50,000 events, in pages ordered by time and identifier, and stops after 60 seconds.
- A count that outlasts that time is an error response.
- An export stopped after its response has started ends with an `Export incomplete` line, or closing members in JSON.

## Anomaly detection

**Scheduling.** Detection runs hourly on the default worker queue, one pass at a time. A PostgreSQL advisory lock holds the pass, and a second pass does not wait for it. The task's time limit is 30 minutes.

**Scope.** A pass watches at most 500 sources with events in the last 16 weeks, those judged longest ago first, so sources past the limit take their turn on later passes. It judges each source from one grouped query of its hourly counts over those weeks, so its cost follows the number of sources and hours, not events.

- A source's history starts at its oldest event that retention may delete, found by one ordered read of the source and timestamp index that stops at the first such event.
- A source judges at most 24 past hours in one pass, however long detection was stopped.

**Failures.** Each statement of a pass stops after 60 seconds. Each source's judgement is committed as it is made. A source whose query reaches the limit is rolled back alone and judged on the next pass, while the others are judged. Any other database failure fails the pass.

**Announcements.** Each anomaly records when it was announced as opened, and as correlated.

- A pass first announces any anomaly an earlier pass committed but did not announce, so a pass stopped part-way loses no notification.
- An anomaly settled before its announcement tells nobody.
- Webhook deliveries are queued only after the announcement is committed.

**Source insights** read the same hourly counts over the window and the 16 weeks before it, at most 421 days of hours for a source. They compare at most the 50 longest silences with nearby weeks, and keep their answer for the aggregate cache period.

**Clean-up.** Open and dismissed anomalies are deleted, with their notifications and comment threads, once no source of theirs holds an event from before its change ended. One made into a story or an incident is kept.

## Audit trail

The request audit trail:

- omits reads of the public status, sign-in methods and agent server-key documents,
- records requests made without a signed-in account or a verified machine credential, whatever their status. Refusals and credential-free successes, such as signing out, are recorded alike.
- records at most 60 of those a minute from each client address, counting an IPv6 /64 network as one address, and none while Valkey is unavailable,
- keeps the first 256 characters of a longer request path, and
- deletes records older than `KEEN_AUDIT_LOG_RETENTION_DAYS` (400 days by default, 0 keeps them).

A client using many IPv4 addresses or IPv6 networks can add that many records from each.

Requests whose agent key, webhook secret, measure signature or enrolment credential verified are each recorded, within that credential's own allowances.

## Limits of these controls

These controls address resource abuse by individual requests. Sustained or distributed traffic needs deployment-level connection limits, quotas, worker capacity, monitoring and network rate limiting.

Expensive reports, broad collection jobs and large authorised datasets consume resources. PDF resource limits reduce parser exposure. Maintain the native parser and isolate the application processes. Keen does not claim complete protection against denial of service, dependency defects, or every memory or resource leak.

A Keen installation serves one organisation. Its signed-in accounts are that organisation's staff, contractors or trusted external auditors. The bounds above keep any one request from monopolising an API process. A signed-in account can still load the API by sending many requests, as a machine credential can within its allowances.

Keen does not rate-limit ordinary authenticated use. Sustained load from a signed-in account is an operational matter for administrators, who can deactivate the account.
