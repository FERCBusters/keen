# Outbound connections and collection: design notes

How Keen implements the [outbound and collection guarantees in SECURITY.md](../../SECURITY.md#outbound-connections-and-collection): outbound requests, collectors, credentials and IMAP.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## TLS

HTTPS connections validate the certificate chain and server hostname. Keen has no supported option to disable HTTPS certificate verification. For private certificates, install a suitable trusted CA. Resolve TLS failures through the trust configuration or the upstream certificate.

Ingestion CIDR allowlists never disable TLS. Trusted-proxy CIDRs govern inbound proxy identity, and do not affect outgoing encryption.

Internal database, broker and application hops use their deployment-configured transports. A claim about upstream TLS does not cover them.

## Destinations and request time

### Transport and deadlines

Built-in HTTP collectors validate destination addresses and pin connections to the validated addresses, while preserving TLS hostname verification. In that transport:

- redirects and ambient proxies are disabled,
- clients keep no cookie a response sets, so state one endpoint sets never reaches another of its domain, and
- each request has one 120-second wall-clock budget, from connecting to its last body byte. Every TLS handshake, read and write waits at most for what remains, so an upstream that sends headers or body a byte at a time cannot extend it.

Custom API requests apply the same bound to their 20-second timeout.

Every request on those paths, and every identity-provider request, has one deadline from connecting to its last byte, response headers included.

Cloud SDK, LDAP and SMTP connections use their libraries' transports, and time out each socket operation instead. Collection and mail sending run in worker tasks whose limits bound them as a whole. LDAP sign-in waits on a directory the operator runs.

### Address rules

These are refused whatever networks are allowed:

- loopback, link-local, multicast, unspecified and reserved addresses,
- 0.0.0.0/8, which names the host's own network, and
- an IPv6 address that carries one of them for delivery (IPv4-mapped, 6to4 or Teredo).

One rule, `app.ingest.addresses`, decides this for built-in, custom API and IMAP collection alike. A contract test refuses any other module that classifies an address.

Private destinations are every address that is not global, shared address space included.

- `KEEN_INGESTION_ALLOWED_CIDRS` restricts the private destinations built-in collectors reach. An empty setting permits them all, apart from prohibited addresses.
- Custom API collection (`KEEN_INTEGRATION_PRIVATE_CIDRS`) and IMAP reach a private address only within networks named for them.

### Custom API collectors

- They also require an operator-managed host and port allowlist, and explicit private-network CIDRs. In the allowlist, `host` permits HTTPS port 443, and `host:port` permits that explicit port.
- Their definitions are declarative. They do not execute supplied Python, shell commands or templates.

AWS and Google collectors use their respective SDK transports.

## Credentials stay with their connection

Upstream credentials and cached authentication state belong to the selected connection.

### Paginated feeds

- GitHub audit-log collection follows upstream pagination links only within the configured API origin and base path, so its token stays with that API. It refuses dot segments, percent-encoded or not, and links still encoded after 16 decodings.
- Feeds read with a connection's credentials (Forgejo, Gitea, GitHub and RSS) are read only within the connection's base URL (its origin and, below that, its path), by the same rule.
- A GitHub Enterprise feed sits under the web root that its API's `/api/v3` path names. A GHE.com tenant's feeds sit on its own host, the API's host without `api.`.

### Collectors with fixed destinations

**1Password** event collection sends its bearer token to 1Password's four Events API servers alone. Any other server is refused when the connection is saved, and again before a run opens a client.

**Bitwarden** event collection signs in on each run.

- The organisation's client secret is sent to the connection's identity endpoint alone, in the request body.
- The access token returned is sent to its API endpoint alone, and is not kept after the run.
- Neither credential is a default header of the client, and the client keeps no cookies. A request to one endpoint therefore carries nothing of the other's.

**Cloudflare** audit-log collection sends its API token to Cloudflare's API server alone, `api.cloudflare.com`. This is fixed in the collector, and no setting or connection field names another.

- The account ID, a segment of every request's path, is accepted only as 32 lowercase hexadecimal characters. This is checked when a connection is saved, and again before a run opens a client.
- The token is the one credential, sent as a bearer token. The client keeps no cookies and follows no redirects.
- A token holding only the account permission Account Settings Read can read the audit log and change nothing.

**Mosyle** collection sends requests to Mosyle's API server alone, `businessapi.mosyle.com`. This is fixed in the collector, and no setting or connection field names another. Each run signs in.

- The administrator's password is sent to the sign-in alone, in the request body.
- The bearer token Mosyle returns in a response header is accepted only as printable token characters. It is sent with the access token to that server alone, and is not kept after the run.
- Neither token is a default header of the client, and the client keeps no cookies. The cookie the sign-in sets for every Mosyle host is therefore never sent back.
- A bearer token Mosyle stops accepting is renewed by one further sign-in in the run, so a run sends the password at most twice.
- The administrator account's own permissions bound what its password could do elsewhere in Mosyle. Use an account kept for Keen, with the least access that reads logs.

### Write-only credentials

Saved credentials are write-only. Changing a connection's endpoint, identity endpoint, origin, authentication mode or credential header requires its credentials to be supplied again.

For custom API connections, the same rule applies to any change to:

- the base URL's scheme, host, port or path,
- the credential header or query parameter name, and
- the OAuth token path.

**Path traversal.** Custom API request, detail and OAuth token paths cannot contain `.` or `..` segments, whether percent-encoded, behind encoded slashes or backslashes, or with `;` parameters. A detail request whose substituted record value forms one is refused. The credential therefore stays under the base path.

- A path still percent-encoded after 16 decodings counts as one. This keeps each check to a bounded number of passes.
- Detail paths are filled in one pass over their text.
- Next-page links may lead anywhere on the connection's origin.

### Cursors and connection changes

A collector's place in an upstream listing belongs to the connection whose API gave it.

- A custom API collector published, or rolled back, to a revision on another connection starts that connection from its beginning.
- A preview of a draft on another connection sends no saved cursor.
- A saved source connection is removed only between its runs, under the run lock its runs hold.
- A run reads each connection again once it holds that lock. It collects with the connection as then configured, and skips one removed since the run began.

## MIDENA diagrams

Policy and process documents can show diagrams from one MIDENA installation the operator names.

**Configuration.**

- `KEEN_MIDENA_BASE_URL` is HTTPS only, without credentials, query or fragment.
- `KEEN_MIDENA_API_TOKEN` is an API token a MIDENA administrator issued. MIDENA accepts tokens only while its deployment turns them on.
- The token reads as one MIDENA account, only lists and opens diagrams, and is sent only to that origin, as a bearer header.

**Transport.** Keen reaches MIDENA through the collectors' HTTP boundary (`app.ingest.http`):

- the destination is resolved, validated against `KEEN_INGESTION_ALLOWED_CIDRS` and pinned,
- the certificate is verified for the configured hostname,
- there are no redirects, no proxy environment and no cookies kept, and
- there is one deadline, and a 16 MiB answer limit.

**Who does what.** Only ISMS managers search MIDENA, or add, refresh or remove a diagram. ISMS readers see what a document shows.

**MIDENA's answers are untrusted.**

- They are decoded with `decode_json`, and each value is clipped to its column.
- MIDENA's response bodies stay out of errors.
- The drawing (at most 3 MiB) is rebuilt by MOSP's allowlist SVG sanitiser before it is stored with its SHA-256 checksum.
- The browser shows it only as an image (a `data:` URL in `<img>`), which runs no script whatever the markup holds.

**Storage.**

- No database transaction spans a request to MIDENA.
- The document's row lock serialises captures.
- A document shows each diagram once, and at most 20.
- A document keeps showing the version it captured while MIDENA is unreachable, the token is refused, or the diagram is deleted.
- Each version shown is recorded in the document's change history.

## Outbound notifications

Outbound notification webhooks use the built-in validated, pinned HTTPS transport and its private-network restrictions.

**Comment notifications** for Slack, Google Chat and Teams carry the comment's text, usernames, and the record's reference and title (and, for evidence, the event's summary) as text.

- Slack's markup characters are escaped.
- The link and mention brackets the other services read become look-alike characters.
- Untrusted text therefore cannot form labelled links or mentions. A bare URL in that text can still appear as a link, as each service shows URLs typed into ordinary messages.

**Signing.** With a signing secret, each delivery carries `X-Keen-Timestamp` and `X-Keen-Signature: v1=<hex>`. This is an HMAC-SHA256 over the timestamp and exact body, in the signed-submission scheme. A receiver that applies a five-minute window and refuses repeated signatures can reject replays.

**Links** in outbound messages and emails take their host from `KEEN_PUBLIC_BASE_URL`, which every Keen process requires at start-up. Request headers therefore cannot point a posted link at another site.

**Anomaly notifications** go to their own operator-managed URL lists (`KEEN_ANOMALY_WEBHOOK_*`), through the same fan-out, transport and signing as comment notifications.

- They are sent when an anomaly opens, when sources that do not usually move together join it, and when it ends while still open for review. An anomaly whose change ended stays open until a person settles it.
- The message holds the anomaly's title, its start, its end and duration once it has ended, each source's name and counts, and a link to the anomaly. It never holds an event's content.
- Source names are evidence data, and are neutralised for each chat service as comment text is.
- A delivery is queued after detection commits. It sends nothing when the anomaly has since been settled, or is going again after its end was announced.
- A failed delivery is logged without its URL and reported in the task's result. It is never retried in a loop.

**Operator-configured endpoints.** SSO, SMTP and storage endpoints have separate transport paths and trust requirements. SMTP authentication requires STARTTLS or implicit TLS. Apply network egress policy to constrain the destinations available to the whole deployment.

## Secrets and redaction

**Encryption at rest.**

- Credentials saved for integrations, and licence codes, are encrypted with `KEEN_INTEGRATION_SECRET_KEY`.
- TOTP uses its separate MFA encryption key.
- These keys live outside the database, and must be protected and backed up.
- Encryption protects a database copy without its keys. A running application with the keys can decrypt the credentials it needs.

**Redaction.**

- The shared ingestion path redacts recognised secret keys in structured payloads and text artifacts, and applies secret redaction to event summary fields.
- Effectiveness-metric submissions get the same redaction, and optional event-data masking, in their stored text fields and payload copy.
- The audit trail omits authorisation codes and state from sign-in callbacks.
- URL userinfo and recognised secret query and fragment parameters are removed from displayed URLs.

**Withheld values.** Administrator listings of collection inputs, including deployment-managed connection inputs, withhold:

- values under credential names, including qualified names such as `X-Api-Key`, `Private-Token`, `Ocp-Apim-Subscription-Key` and `X-Functions-Key`, and
- every RSS feed's custom headers and credentials.

Collection uses the stored values.

**Diagnostics.**

- Collector diagnostics use bounded, generic messages.
- SQLAlchemy error output omits bound parameter values.
- An agent batch that fails to persist is logged with its digest, the sending identity and the error class alone.

**Source type names.** A source type's name is a key of each event's provenance and of its run results. No source type therefore has a name that redaction takes for a secret's. The 1Password source is named `op_events` for that reason, and a contract test checks every source type's name.

**Limits of redaction.** Redaction is best effort. Arbitrary prose, unknown key names, secrets embedded in URL paths, and binary artifacts may keep sensitive information. Configure additional sensitive keys where needed. Avoid placing secrets in event content, labels, URLs or definition fields that appear in evidence and exports.

## Provider diagnostics and logging

Provider diagnostics are treated as untrusted data.

- Built-in HTTP collection suppresses HTTPX request logging.
- Google Workspace suppresses the SDK HTTP and discovery loggers that emit response bodies and request URLs.
- Forgejo and Gitea status diagnostics include only the numeric status code.
- A directory sign-in that cannot be answered logs Keen's own fixed reason, or only the exception type of an LDAP library or network failure. DNs, bind values and server diagnostics stay out of the log.
- A failed email is logged by the record it was for and the error's class, without the recipient's address, the mail server's answer or a traceback.
- A contract test lists every place that logs a traceback, and why its traceback holds nothing a log must not.

Other library wire and debug logging must stay disabled, since it can expose headers, tokens and response bodies. Recheck emitting logger names and actual dependency behaviour during upgrades. Parent-logger filters do not filter descendant records.

These controls do not stop an upstream placing credentials it knows into ordinary evidence under unrecognised keys. Sensitive-key redaction is not a general secret-content detector. Deployment operators can access process memory, environment secrets and encryption keys, so restrict diagnostic tooling, core dumps and access to logs accordingly.

## Links to upstream pages

A collected event may keep the address of the page upstream that shows it, which the Events list's Links column opens. Collecting never requests that page.

- Collectors build the address with `app.ingest.links.upstream_page`, from the connection's own web address and identifiers in the record. Each part is percent-encoded. A part holding an empty or dot segment, or an address outside the connection's, makes no link.
- Values that name a page (a repository, login, commit, issue number or AWS region) are read against fixed patterns first. A GitHub audit log search names only values that match its patterns.
- A CloudWatch Logs link names the AWS console only for a region of AWS's commercial partition.
- A link an upstream supplies itself (a feed entry, a Jenkins build, a custom API source's mapped field) is kept as supplied.
- Every kept link passes the stored-link check before it is drawn, as [browser.md](browser.md) describes. Redaction and masking apply to it as to the rest of the pointer.

## Collection outcomes

After a scheduled or manual run of every connection of a polled source, Keen notes in Valkey, for seven days, whether any connection or input collected. A run of one connection notes nothing.

Source insights and anomaly detection read the note to tell a failing collector from a quiet source. While Valkey is unavailable they read no note, and so treat the source as collecting. The note holds the outcome only, never an error message or an upstream answer.

## Worker resource separation

### Queues

- Background HTTP collection uses the `ingest-http` queue and a dedicated worker. Scheduled built-in collectors, named HTTP connections, custom API runs and Admin Ingest runners use this queue.
- Admin runners enqueue expiring jobs after enablement and pause checks, and keep administrator and CSRF enforcement.
- Internal jobs keep `celery`. IMAP keeps `imap`.
- Queue routing separates capacity only. Every queue shares the same broker authorisation and tenancy, and workers share the deployment's database and storage credentials.
- Existing queued jobs keep their original queue, and must be drained during an upgrade.
- Interactive catalogue lookups and inbound agent and webhook requests remain API operations.

### HTTP worker limits

The supplied HTTP worker defaults to one process, prefetch multiplier one, recycling after 100 tasks, 768 MiB memory, one CPU and 128 PIDs.

**Run budgets.**

- Each source type's scheduled run ends within its own budget, set below the interval between its runs.
- `KEEN_<SOURCE>_RUN_SECONDS` adjusts it for a source whose legitimate runs take longer, such as Loki during a large log spike.
- `KEEN_COLLECTION_RUN_MAX_SECONDS` (55 minutes by default) caps every budget, and bounds a manual run of one connection.
- Collectors store and commit each input, page, chunk or day as they go. A run stopped at its budget keeps what it collected, and the next run continues from its cursor.

**Holding locks briefly.** Loki, CloudWatch Logs and Elasticsearch commit each line or document as it is stored. A Loki chunk stores at most the lines its query asked for. The rows and locks that storing evidence shares with webhook, agent and other deliveries are therefore held for one record at a time.

- An Elasticsearch document whose timestamp field holds no single valid date is left out and counted in the run's result. The documents around it are stored.
- Removing a connection waits at most five seconds for evidence being stored, and is otherwise refused with an answer to retry, so no delivery queues behind it.

### Scheduling fairness

Scheduled collections wait their turn for the HTTP worker in the order they were queued. Sources that fall due together run one after another. A slow or hostile source delays the others by its own run, without displacing them.

- A queued run of a source that has started a run since it was queued has nothing left to collect, and ends at once. At most one effective run of each source waits behind a slow one.
- A run that its time limit ends keeps its turn. A source whose every run reaches its limit therefore cannot run each queued copy in full. What it left is collected by its next scheduled run.
- A run still waiting after a day (as while the worker is stopped) is dropped. The source's next run collects from its cursor.
- A custom API collector likewise keeps its queued run in place until the worker reaches it, and queues no other meanwhile. One whose job was dropped unstarted is ended as cancelled. Only a run that started, and failed or ran for ten minutes, counts towards the three failures that pause a custom API collector.

### Task time limits

- Risk Ledger's budget sits above the longest per-connection run it accepts, 30 minutes.
- Cloud posture tasks keep soft and hard limits of 25 and 30 minutes.
- Custom API runs keep 140 and 160 seconds.
- Every other worker task ends within 55 minutes. Long internal work, such as a rule backfill, runs as a series of short tasks.

**A soft limit ends the task wherever it is**, whatever its handlers catch. The worker records each task's deadline as it starts. Once it has passed, every further SQL statement, outbound request and email is refused with the limit again. No handler can carry the task on, or record the limit as a collection, delivery or deletion failure.

Only cleanup runs past it: releasing locks and claims, marking a cancelled run, queueing stored objects for retention, and rolling back. Tests start every registered task past its deadline. They also place the deadline at each statement and request of a collection, mail delivery, retention and custom API run in turn.

Google Workspace and AWS SDK requests keep per-socket timeouts, which these task limits bound. Runtime bounds in transports remain necessary. Container limits alone provide neither transaction recovery nor reliable health reporting.

### Container privileges

- The Python API, workers and beat drop all Linux capabilities and set `no-new-privileges`. They keep the non-root image user and the default container seccomp policy.
- No added capability is needed for ordinary TCP clients or the API's port 8080.
- Writable data volumes remain necessary.
- Database, cache and nginx images have different startup ownership needs, and do not inherit this capability policy.
- Hosted tenant provisioning applies the same worker separation, and includes the HTTP worker in monitoring.

## CloudWatch and Google Workspace

**CloudWatch**

- Rejects a non-HTTPS SDK service endpoint, including environment and shared-configuration endpoint overrides, before issuing collection requests.
- Keeps the SDK's certificate-chain and hostname verification, including when a custom CA bundle is configured.
- AWS credential discovery can use the platform's link-local instance or container metadata service. This is a separate, operator-controlled bootstrap trust boundary.

**Google Workspace**

- Validates the service-account token URI before constructing credentials, including file and base64 inputs.
- Google token refresh and Reports requests share an explicitly certificate-validating transport, with hostname checks, a 30-second socket timeout, redirects disabled and no environment proxy.
- Plain HTTP requests are rejected before network access.

## Cloud posture

### Credentials

Cloud posture reads each provider with deployment-environment credentials that belong to that provider alone.

- AWS posture uses its own `AWS_POSTURE_*` names, so its keys are never the ones CloudWatch collection reads implicitly.
- Left blank, posture uses the host's own role alone (a web identity, task role or instance profile). It never uses the `AWS_*` keys, credential files or profiles that CloudWatch collection reads.
- CloudWatch collection can use that same host role, so grant it only what both need.

### AWS

- Rejects non-HTTPS SDK endpoints.
- Applies 10-second connect and 30-second read timeouts, with bounded retries.
- Assumes each account's role with an external ID, for 15 minutes.
- Confirms the account through STS before reading.

### Read bounds

Reads are bounded: up to 100 accounts, 40 regions, 50 pages per EC2 or RDS listing, a 16 MiB credential report, 5,000 Security Hub findings, and 1,000 activity entries per read. A listing that would be incomplete makes the check Not established.

### Activity windows

Activity is read in windows of up to six hours. The cursor passes only windows read in full.

- A window that holds more than a read keeps is halved and read again, down to a minute.
- The narrower width is kept until a window of that width reads in full. This holds from one run to the next, and also when a run stops while narrowing.

**Gaps are part of the evidence.** A window that cannot be read in full is stored as far as it was read, and recorded as an `activity_gap` event that says why. The causes are:

- a minute that still holds more than a read keeps,
- an Azure subscription listed in `KEEN_AZURE_SUBSCRIPTIONS` that Keen cannot read (named in the event). Without that list, a subscription that drops out of Keen's view is not reported.
- a DigitalOcean or Linode listing that runs from the present and holds more than one read lists, which a narrower window would not change.

A span older than a day (or than the poll interval and an hour, where that is longer) that no run read is recorded as a gap without being read.

**Fairness between providers.**

- Each provider's run starts no read after three minutes, so a busy one leaves time for the others.
- Each activity run starts one provider further along than the last.
- A posture refresh records its attempt before reading. A provider whose read stops the worker (at its memory or time limit) therefore does not come first in every run and hold back the providers after it.
- Sustained volume or a dense burst can leave a provider's activity up to a day behind the present. The Vendor page then says how far it has been read.
- AWS reads each account in turn on one page budget. A gap recorded for AWS can therefore cover the accounts after a busy one, and the event does not name the account.

### Microsoft

Microsoft posture uses the built-in HTTP client.

- Each session is bound to one origin. A paging link to another origin is refused before the token is sent.
- A throttled request is retried once, after at most ten seconds.
- The client credentials' tokens last for one read.
- Azure must confirm that each subscription belongs to the configured tenant.

### Google

Google posture uses a certificate-validating, HTTPS-only transport with a 30-second timeout, and redirects and environment proxies disabled.

- A service-account key over 64 KiB, or one whose token endpoint is not HTTPS, is refused unread.
- Each client holds only the scopes its read needs.
- A Workspace user listing that spans customers is refused.

### Akamai Cloud (Linode), DigitalOcean and Scaleway

These use the built-in HTTP client, each bound to its provider's API origin, with its token or secret key in a request header.

- Listings are requested by page number or page token. Links in responses are never followed.
- A listing longer than its page limit makes its check Not established.
- Per-resource reads (security group rules, policies, database and cluster access lists) are capped at 200 each.
- DigitalOcean's custom scopes and Scaleway's read-only permission sets keep those credentials read-only. Linode's read-only token scopes do the same, though its user and sign-in listings need a token created by an unrestricted user.
- Scaleway activity drops request bodies and telephone numbers before an entry is stored.

### Results and assets

- Failures are stored as fixed reason codes. Exception text is never logged or shown.
- Collection runs before any database write, so no transaction waits on a provider.
- The latest results, including identity names and email addresses, are kept in Keen's own table, and removed after 30 days without a refresh.
- Check results and activity entries are ordinary events, subject to redaction, masking and retention.
- Each scope a provider reports (up to 100 a run) is an asset in the Cloud services category. It is named from the provider's own label, and kept until an administrator removes it.
- Keen never changes an existing asset, so a provider cannot rename or move one an administrator has edited. The asset names it adds are text, which the asset register shows as text.

## IMAP mail collection

### Connections and transport

- IMAP is disabled by default, and unavailable in demo mode.
- Each named connection selects one account and folder.
- Passwords use the existing encrypted credential store, or approved file-managed secret references.
- A host, port or username change requires saved credentials to be supplied again. The credential destination check uses the same parsed host and port, and exact quoted username, as collection. Username whitespace and trailing slashes remain significant.

The transport:

- uses implicit TLS, with certificate-chain and original-hostname validation,
- pins a validated resolved address,
- rejects loopback, link-local, multicast and reserved destinations, and
- requires explicit `KEEN_INGESTION_ALLOWED_CIDRS` for private addresses.

There is no plaintext, STARTTLS fallback, redirect or referral, proxy or compression mode.

### Worker isolation

The supplied Compose `imap` profile runs a dedicated, single-concurrency queue worker with container CPU, memory and PID limits.

**Scheduling.**

- Scheduled connection order rotates each five-minute period, so the same later connections do not repeatedly lose their jobs to expiry under sustained load.
- Each connection has a server-validated interval of 5–1,440 minutes, in five-minute steps, defaulting to five minutes.
- Poll admission time is persisted under the existing connection run lock before network work. Scheduled and manual runs, including failed attempts, respect it. Failure backoff can extend the wait.
- The dispatcher checks every five minutes, so actual polling is rounded to a later dispatch, and depends on queue capacity.
- The administrator-only, CSRF-protected Ingest runners action queues an expiring dispatcher. HTTP requests perform no IMAP network work.
- Runtime enablement, demo restrictions and pause state are checked before dispatch, and again by collection.

**The poll subprocess.** Each poll does its network work in a short-lived subprocess with:

- a minimal environment (Python encoding, executable search path and sensitive-key redaction settings),
- closed inherited file descriptors,
- a 256 MiB address-space limit, eight CPU seconds and 32 file descriptors, and
- core dumps disabled.

Its time limits are layered:

- The initial alarm expires after 50 seconds.
- Collection resets the alarm to a 45-second wall-clock budget, followed by a five-second serialisation and output budget.
- The parent kills and reaps the subprocess after 55 seconds.
- Socket operations also have timeouts within the collection deadline.
- The independent alarm bounds slow-drip responses that keep buffered reads active.
- Celery adds 65- and 75-second soft and hard task limits.

These boundaries isolate blocked DNS, TLS, server responses and MIME processing from ordinary ingestion capacity. They are resource controls only. A compromised Python runtime keeps the worker's operating-system privileges.

### Response limits

**Per poll:** 4 MiB and 2,048 lines, 32 KiB per line, and at most 1 MiB per literal. Server-declared literals are checked before reading.

**Literal allowance.**

- It is zero during greeting, authentication and metadata commands.
- Each explicit BODY.PEEK request permits exactly one literal, including an empty one. The allowance is cleared on success or failure.
- Unsolicited and extra literals are rejected before their payload is read.

**Messages per poll.** Each poll searches at most 100 UID positions and imports at most ten messages. Collection also measures each item's escaped JSON representation against a 5 MiB output budget, reserving envelope space, and returns a resumable batch when necessary. The final serialisation and parent process keep independent size checks.

**Headers and MIME.**

- Selected headers have a 16 KiB wire limit and a 200-line limit.
- MIME metadata has nesting, token and part-count limits.
- Partial `BODY.PEEK` requests select one inline plaintext body, or an HTML body when plaintext is absent.
- Attachment and named parts, and attached-message subtrees, are excluded.
- Multipart/related traverses only its identified root body, excluding sibling resources. An unresolved root is omitted.
- Malformed MIME parameters and dispositions fail closed.

**FETCH validation.**

- UID, body section, zero offset and declared size are bound to the same literal.
- Metadata UIDs must be top-level fields.
- Contradictory UIDVALIDITY or UIDNEXT response values are rejected. Identical repeats are permitted.
- HTML stays a string in a JSON artifact. It is never parsed, rendered or followed.

### Bodies and redaction

- Body collection is off by default. When enabled, it defaults to 4,000 characters, with a maximum of 65,536.
- Transfer decoding uses fixed encodings and a small charset allowlist.
- Headers-only polling neither requests nor parses BODYSTRUCTURE.

**Undecodable bodies.** Unsupported body charsets, and invalid or unsupported transfer encodings, omit the body. Headers are kept with a fixed omission reason, and the cursor can advance. No raw undecoded body is kept. UID, section and size failures, and transport failures, still stop the poll.

**Hostile messages.** Any outside sender chooses a message's headers and MIME structure.

- A message whose selected headers or structure exceed these bounds, or cannot be parsed, is stored by its UID alone, with a fixed omission reason. The mail after it is read.
- The address headers are read as plain text and masked whole, never parsed into addresses.

**Poison messages.** A message's own data can end the run in a way no session survives: a response line or literal over its bound, metadata that cannot be read, or the worker's CPU time running out while reading it.

- Such a message is named by UID in the run's error, after the mail before it in that run is stored.
- Once three runs in a row have ended at it, it is stored by its UID alone with that reason, and passed. This holds however many such messages there are.
- Such a run is retried at the usual interval, not backed off.
- A timeout, a lost connection, a server's refusal of a command, or a worker stopped by its wall-clock limit counts towards no message, and is backed off as any failed poll.

**Redaction and masking.**

- Sensitive-key redaction runs before character truncation, and again through shared persistence. Existing privacy masking applies.
- The `From`, `To` and any other address header values are always replaced whole with `[MASKED_EMAIL]`, whether or not optional event-data masking is enabled. This happens before the character limit and at the persistence boundary, so neither an address nor a display name in them is stored.
- Indexed event actor and system labels are capped to their database column lengths after redaction and masking. The bounded mail headers remain in the payload and artifact.
- Unterminated quoted values for recognised sensitive keys are redacted through the end of the available input, including whitespace and a trailing escape.
- Recognised redaction keys are best effort, particularly for incomplete wire data and arbitrary prose.

### Mailbox state and failures

- `EXAMINE` and `BODY.PEEK` preserve server-side read flags. Collection never writes flags, expunges or deletes mail.
- The first poll establishes the current UID baseline, avoiding an automatic historical import.
- Cursors, deduplication and artifacts are scoped to the connection, endpoint, account, folder and UIDVALIDITY.
- A changed UIDVALIDITY pauses collection until an administrator creates a reviewed replacement connection.
- Failures preserve progress and impose exponential backoff.

A hostile server can misrepresent mail, attachment metadata, sizes or UIDs. Evidence provenance remains subject to review. Operators control mailbox access, evidence retention and disk capacity. Per-poll limits do not cap lifetime storage.

### Future IMAP work

Future IMAP work must keep actual-transport tests for:

- TLS chain, hostname and expiry, and credential ordering,
- DNS rebinding and private-address restrictions,
- literal limits before allocation,
- slow and dripping responses, process termination and queue isolation,
- MIME depth, part and decoding bounds, and poison-message recovery,
- unsupported-charset omission before redaction,
- runner authorisation and CSRF, and dispatch-time pause checks,
- attachment exclusion,
- HTML-as-text behaviour,
- custom redaction, and truncation inside quoted secrets,
- related MIME root selection and malformed dispositions,
- same-response UID, section, offset and size binding, contradictory mailbox metadata, and single-request literal allowances,
- server header projection into PostgreSQL column bounds after masking,
- escaped-Unicode output budgets and resumable batches,
- exact account identity in credential-change guards,
- read-only and PEEK commands, and
- cursor reset, replay, concurrent polling and storage failures.

OAuth, custom trust stores, historical imports, additional encodings or mailbox mutations require separate security review. Maintain Python and OpenSSL, and exercise the supplied queue and container limits under PostgreSQL and Valkey integration tests before deployment.
