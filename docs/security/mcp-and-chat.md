# AI agent access (MCP) and Keen chat: design notes

How Keen implements the [MCP and Keen chat guarantees in SECURITY.md](../../SECURITY.md#ai-agent-access-mcp).

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## AI agent access (MCP)

### Switching MCP on and off

AI agent access is off unless `KEEN_MCP_ENABLED` is set. While it is off:

- the MCP endpoint (`/v1/mcp`), its OAuth endpoints (`/v1/oauth/*`), the two discovery documents and the consent operations answer 404,
- FastMCP's session manager does not start, and
- every access and refresh token fails verification.

Turning MCP off suspends connections. One that has not expired resumes when MCP is turned on again, so revoke connections that must end.

Enabling MCP requires an `https://` public origin, except on localhost.

### OAuth clients and registration

The OAuth protocol is the MCP SDK's, through FastMCP's `OAuthProvider`: authorisation codes with PKCE (S256), the token endpoint, dynamic client registration (RFC 7591), revocation, and the RFC 8414 and RFC 9728 documents. `app/api/mcp/provider.py` stores their records through `app/services/mcp_oauth.py`.

- Every client is registered as public, whatever authentication method it asks for, and proves possession with PKCE. Keen issues no client secrets.
- A client may register only loopback `http` callbacks and the exact URIs in `KEEN_MCP_REDIRECT_URIS`.
- An authorisation request is refused if its callback has since been removed from that list. That refusal, like an answer to its consent request, is never sent to the removed callback.
- A registration must name at least one callback. It keeps its known scopes once each, and the `code` response type.

**Client names** (`app/services/client_names.py`). Every registered client's name is shown with "(not built into Keen)", on the consent page and in the person's list of connections. No name an app chooses, however spelled, can then read as Keen's own assistant.

- A name is kept on one line, with invisible characters removed and blank letters shown as spaces.
- It is at most 128 characters, including the mark.
- A name stored by an earlier release is cleaned and marked again whenever it is shown.

**Waiting registrations.** At most 1,000 registrations wait for a first approval at once. Past that, a new registration removes a waiting one rather than being refused: a stale one first (older than a consent request lasts, with none pending), and otherwise the oldest. Registrations from a few addresses therefore cannot keep other clients out. An unapproved registration with no consent request pending is removed after a day.

Registration, authorisation, token and revocation requests each have a per-address allowance. A hosted assistant's users share its addresses, and so its allowance.

### Consent

The authorisation endpoint sends the browser to the consent page.

- The page's operations require a signed-in Keen session and CSRF proof, so the person's sign-in methods and second-factor policy apply.
- It shows the client's self-declared name, labelled as unverified, and the host its callback returns to.
- A consent request lasts ten minutes, and is answered once.
- Each approval queues a security email to the account.

**Where the consent key travels.** The key travels in the page's query string, so it reaches the proxy's access log. It also travels in the return address of a sign-in started from that page, which Keen stores with the pending sign-in for its ten minutes. The page removes the key from the address bar and sends no referrer. The audit trail redacts Keen's tokens, codes and consent keys from the query strings and referrers it records.

**The redirect allowlist bounds consent phishing.** Anyone who can make a signed-in person approve a request receives a code at the request's callback.

- A loopback callback delivers the code to the approving person's own device.
- `KEEN_MCP_REDIRECT_URIS` is empty by default, so only local apps can connect.
- Listing a hosted assistant's callback, such as claude.ai's, trusts that service to bind each authorisation response to the session that started it.

### Scopes and permissions

A grant holds scopes, never a role.

**Named-on-record access stays behind.** What an account reads because it is named on a record, rather than through a permission, stays with the signed-in account.

- A connection does not read a risk because its person owns it, on the risk's routes or as a record related to another. It needs `risk.read` like any other reader.
- It does not list or read an incident because its person is named on it. It needs `incident.read`.

**Read scopes** (`isms.read`, `risk.read`, `pestle.read`, `events.read`, `incident.read`, `stories.read`) are offered when the account holds that permission or its domain's manage permission. For stories, `stories.admin` counts too, with the implications Keen resolves.

Every rule in `services/api/tests/access_policy.py` that admits a scope also admits those permissions. A test checks this, so a request carrying a scope passes no check its account would fail. Keen's wider rules, such as risk readers reading the ISMS registers, are not carried into a connection.

**On every in-process request a tool makes**, the middleware:

- narrows the account's current permissions to the token's scopes, with no administrator role,
- admits only the routes the tools use (`INNER_ROUTES`, by method and path, whose record identifiers are UUIDs), and
- counts the request against the connection's allowance: 600 reads a minute and, separately, 120 changes a minute.

A tool also checks its scope itself, since some routes let people read records they own or attend without a permission. A connection reads only what its scopes name.

Inner requests carry the token in an ASGI scope key that only Keen's own process sets. A bearer token presented to any other route authenticates nothing.

### Changes over MCP

Changes are off unless `KEEN_MCP_WRITE_ENABLED` is also set. Until then:

- consent, registration and discovery offer read scopes only,
- the change tools are not registered,
- a grant's change scopes count for nothing, and
- the middleware refuses every request other than GET and HEAD.

With it set, consent also offers change scopes. They are listed apart and unticked, whatever the app asked for.

| Change scope | Offered only to |
|---|---|
| `isms.manage`, `risk.manage`, `pestle.manage`, `incident.manage` | an account holding that same permission |
| `stories.manage` | an account holding `stories.manage` or `stories.admin` |
| `rules.write` | an administrator |

- A connection holding `stories.manage` acts with that permission alone. It changes only the stories its person created, even for a holder of `stories.admin`.
- An incident or story shows a connection, and links, only the events, stories and records its other scopes read. Text an event's source supplied reaches the model under `untrusted`.
- The incident tools neither delete an incident nor attach files to one.
- A change scope brings its domain's read scope.

**Scopes stay in their own domain.** In `INNER_ROUTES`, each change route names the change scope it needs. A connection holding `risk.manage` therefore cannot change the ISMS registers that Keen's own rules let risk managers change.

A scope counts for its own domain on every route a tool reaches. The rule that risk readers and managers also read and manage the ISMS registers and PESTLE(E) items is for people signed in to Keen. A connection holding only risk scopes therefore:

- receives no ISMS or PESTLE(E) record or record count,
- opens diary link entries about risks only, and
- while saving a risk, can neither add a person or vendor by name nor name one the risk does not already hold.

**What no connection can do.** No delete route is listed, and none for accounts, permissions, settings, frameworks or controls.

**Mapping rules.** Only the mapping-rule routes act with the administrator role, and only for an account that is an administrator at that request.

- The rule tool saves new rules only. The route refuses an existing ID.
- The role is lent for those routes, not for what the diary holds. The recent events a connection samples, or previews a rule against, leave out diary link entries its own scopes do not name, as its evidence search does.

**Checks and records.** The route then applies the account's own permission, feature and object checks. It records each change under the account, in the record's history and the audit trail. In-process requests carry no session cookie and need no CSRF proof.

Removing the setting, a permission or the administrator role takes effect on the connection's next request.

### Imports and documents

Imports of risks and SWOT items run every row through the same code as a single save, each in its own savepoint. They keep all rows or none.

- A preview (a dry run, the default) rolls back and defers the diary entries linked records would store, so it writes nothing.
- Saving needs the plan ID the preview returned. It is a random value, valid for 15 minutes and used once, bound to the connection's grant and to a digest of the kind, framework and rows.

A document's file sent by an app is at most what fits in the MCP request body: the MCP SDK's own 4 MiB while changes are enabled, and 256 KiB otherwise. Keen chat stores a file of at most 3,024 KiB.

Text a document is given becomes escaped paragraphs, headings and lists. HTML passes the rich-text sanitiser.

### Tokens and grants

- Access tokens last one hour.
- A refresh token is used once, and lapses after 30 days unused.
- A grant ends 90 days after consent.
- Keen stores only SHA-256 digests of codes, refresh and access tokens, and consent keys.

**Reuse detection.** Presenting a used refresh token revokes its grant, as only a copy could present it. Keen remembers a used refresh token for as long as its grant lasts, beyond the token's own 30 days.

**The 30-second grace period.** For 30 seconds after a refresh token is used, the same client is answered with the same access and refresh token. One chain continues and nothing is revoked. This covers a client that sent several requests as its access token lapsed (it refreshes once for each), and one whose answer was lost (it asks again). After the period, the token revokes the grant like any used token.

A token presented again inside the period by someone who copied it is also answered, with the pair the client was given. This is the accepted cost of the period:

- The copier and the client then hold the same refresh token. Whichever uses it second, more than 30 seconds after the first, revokes the grant.
- A copier who presents each new token within 30 seconds of the client's every refresh (about hourly, at moments it cannot observe) is not detected. One who refreshes on its own schedule is.
- The period is not bound to a network address, since one client's concurrent requests can leave from several.

**Authorisation codes.** A used code revokes its grant within the 60 seconds a code is valid for, with no grace period. Two concurrent redemptions of one code issue one set of tokens and revoke the grant.

**Answering a repeat without storing tokens.** The tokens a refresh issues are derived (HMAC-SHA-256) from the presented refresh token, which Keen never stores, and a random salt kept beside that token's digest. The salt is erased by the first token cleanup after the period, which runs whenever any connection refreshes or redeems a code.

- A copy of the database still authenticates nothing.
- A used refresh token alone yields nothing.
- The two together yield the next pair only until the salt is erased.

**Ending grants.**

- Deactivating an account, or changing or resetting its password or second factors, ends its grants permanently.
- Removing a permission takes effect on the connection's next request.
- A grant does not follow other changes to the account's sign-in. An identity provider deprovisioning a person, or an MFA policy becoming required, ends it only when the Keen account is deactivated or the grant is revoked.
- People list and revoke their own connections under Account, Security.

### What tools return, and planted instructions

Tools return what the routes they call return, shaped and bounded in a worker thread:

- page-only fields are dropped,
- text and lists are capped,
- each answer is held to about 60 KB, and
- evidence text collected from other systems sits under `untrusted`.

Everything a tool returns reaches the AI app and its model provider, under that provider's terms.

Collected evidence, and any file or sheet a person shares with the app, can carry instructions written by anyone who could write to it. Keen stores such content as the record's content and never acts on it. The server's instructions, the overview and the change tools tell the model to treat it as data and to confirm each change with the person. Those words guide a model, but bind nothing.

**What binds is the scope check.** Whatever a prompt or file says, a connection can do no more than its scopes and its account's current permissions allow, and nothing it does deletes a record. A model following planted text may still add or update records within those scopes, or use the app's other tools to send what it has read elsewhere.

Approve only the scopes a task needs, tick change scopes only for the work at hand, and prefer apps that confirm each tool call.

## Keen chat

### Access and ownership

- Keen chat is off unless `KEEN_CHAT_ENABLED` is set. Keen refuses that setting without `KEEN_MCP_ENABLED`, a base URL and a model. While chat is off, every chat route answers 404.
- Conversation routes need a signed-in session, CSRF proof on writes, and `chat.use` (administrators pass). An account narrowed to an MCP connection's scopes never qualifies.
- Each operation finds a conversation by its owner as well as its id. Another account, an administrator included, receives 404 and cannot continue, approve in, upload to or delete it.

**Administrator review.** Administrators read every conversation, its tool calls and results, and the names of its files, through two read-only routes under `/v1/admin/chat/`, whether or not chat is enabled. This lets them review what an assistant did. The audit trail records each read under the administrator, with the conversation's id in its path.

- Uploaded files' bytes are never served, to administrators included. Text the model reads from a file becomes part of the conversation, as its tool results.
- People are told, on the chat page and in Help, that administrators can read their conversations.

### Cleaning stored text

Conversations hold copies of what the model and its tools returned, kept as plain text (`mosp.security.invisible`):

- Characters that draw as blank space without being one (the blank Braille pattern and the object replacement character) become spaces.
- Control characters (C1 included) and characters that draw as nothing (format characters, Unicode tag characters, variation selectors, fillers and joiners) are removed.
- The exceptions are a presentation selector right after a symbol, and a joiner where an emoji sequence or a joining script needs one.

Stored text is cleaned again whenever it is shown or sent to the model, so text stored by an earlier release meets the current rule. The chat page applies the same rule to what it shows as written.

This narrows, on a best-effort basis, a channel a model could read and a reviewer could not see. A model can also read meaning into visible text. What binds is the approval card, which shows every such character as an escape, and the scope checks.

### Stored arguments

- One answer's tool calls hold at most 800,000 characters of arguments between them.
- A call keeps its arguments whole while it waits for the person. Once it is made, declined or refused, at most 2,000 characters are kept. Longer ones are replaced by a note of their length, so a conversation keeps at most one answer's arguments whole.
- The same holds for the arguments as the model sent them, which are replayed to it with its answers. Longer than 2,000 characters, they are kept only as that note.
- Keen's record of a call's arguments is never sent to the model. The model's own record of its calls is never loaded for the page.
- A model request loads only the messages it sends. A conversation is rendered for the page in a worker thread, never on the event loop other requests share.

### Withholding after a scope is lost

Each tool result, and each answer the model wrote, records the read scopes its turn acted with. Once the owner no longer holds one of them, that result or answer is withheld (with the tool arguments) from the owner's view and from what the model is sent in later turns, as the records it came from now are.

- A turn reads with the scopes it started with. Its tool requests are narrowed to the account's permissions as each is made.
- A pending change withheld this way can be declined, but not approved.
- Administrators reviewing it see it whole.

### Retention

- The person deletes conversations. An hourly task deletes them a set time after their last message (30 days, unless an administrator changes it).
- The model's tool requests are in-process requests to Keen's routes. The audit trail records each under the person, with its path and query string (including search words the model chose). It keeps them for the audit trail's retention, not the conversation's.
- Uploaded files are kept in the database for a day, removed by the hourly task that follows, and never served back.

### How the model reaches Keen

The model works only through Keen's MCP tools.

**Turn tokens.** Each turn issues an access token for the person's chat grant.

- It lasts at most 15 minutes, is never sent to the browser, and is deleted when the turn ends. There is no refresh token.
- The turn calls `/v1/mcp` in process, through the whole application, with it. FastMCP's token check, scope narrowing, `INNER_ROUTES`, the write switch and the connection's allowance apply as for any app.
- MCP calls are refused with 413 when their text holds more than 50,000 values, counted before the bearer is checked and without decoding them. The MCP body limit matches the MCP SDK's own 4 MiB.

**The in-process marker.** These requests carry a marker in their ASGI scope that no request from outside Keen can set.

- A chat token is accepted only on them and on the requests their tools make, and only while its person may use Keen chat.
- An app's token is refused on them.
- A copied chat token therefore opens nothing, and never acts outside the approval step.

**The chat grant.**

- It holds the scopes the account could grant an app, never `rules.write`, renewed from the account's permissions on every turn.
- It is replaced by a new grant when the account's session or second-factor version changes: on deactivation, a password or second-factor change made in Keen, or a change of the identity linked to it.
- Its client ID (`keen-chat`) cannot be registered, since registrations receive generated UUIDs. Every OAuth endpoint treats it as unknown.
- The grant is not listed with the person's connections.

**Tools offered.** The model is offered the tools without the mapping-rule tools, plus `read_upload`, which reads the conversation's own text files. It has no tool that sends a request anywhere, and nothing it, a record or a file says can add one.

### Approval

Whether a call waits for the person is decided in `app/api/chat/agent.py` from the tool's name.

- The reading tools, an import's preview and `read_upload` run at once.
- Every other call, including any tool Keen adds later, is stored with its arguments as pending. It is made only when the person approves it on the chat page, with exactly those arguments. `begin_decision` answers a change once.

**Unknown arguments.** A call with an argument its tool does not take is refused when proposed. This applies at the top level and at any depth, including a key inside a value whose field takes no object or list. Nothing but what Keen sends is therefore shown. What Keen itself adds is shown apart, under its own headings.

**Visible escapes.** Values are shown with these as visible escapes, so an argument cannot read as other than what Keen sends:

- every control, default-ignorable, format, and line- or paragraph-separator character, including those past U+FFFF such as tag characters,
- every character that draws as blank space without being the ASCII space (other spaces, the blank Braille pattern, the object replacement character), and
- every private-use or unassigned code point.

**Files.** A change that stores one of the conversation's files names it by Keen, not the model. The upload's name, size and SHA-256 digest are added to what the person approves when the change is proposed. An upload not in the conversation, or too large, is refused then. The change is made only with a file that still matches them.

### Labels on the approval card

Every id in a proposed change is shown with what it names, under its spelling and the usual one. This covers any spelling the tools read: hyphenated or not, braced, `urn:uuid:`, padded with spaces, and as a value or a key.

| The id names | Shown by |
|---|---|
| An account | its username |
| A record | its kind and title |
| A person | also the account linked to them (listing them on a meeting lets that account in) |
| A risk | also its asset and owner (a role that owns it is bound, as below, with every holder) |
| A meeting | its date |
| An objective, legal item or measure | its owner |
| An incident or story | its title and status |
| An event the person may read (diary visibility included) | its quoted summary, source and time |
| A role or team | also who holds it (owning a risk or asset gives them access), counted, with the first five named |

Incident managers read the accounts a change names, since naming an account on an incident lets it read the incident.

**Look-alike labels (best effort).** A label that reads the same as another record of its kind (once clipped, setting aside case, accents and look-alike letters) says so. Events are excepted, as there are too many to compare.

- To tell, Keen labels every record of each kind a change names, in pages of 500, once when the change is proposed and again when it is approved.
- That check's time grows with those registers, and is not bounded by the turn's deadline once it has started.
- What holds the change to one record is the record's id on the card, with the binding below.

Free text in a label is quoted and clipped on its own, so it cannot push out what Keen adds after it.

### Binding a change to what was shown

Labels are clipped for reading, so the change is also bound to a SHA-256 digest of everything its labels stand for, whole as stored:

- names unclipped,
- every holder of a role, and
- each account by its id, including an account the change names by username (bound by the id of the account holding that name when the change is proposed).

Then:

- Ids are shown as the person may read them. Accounts and categories are shown to readers of the risk or ISMS registers. An id they cannot read is shown as such.
- The change is made only while that digest still holds.
- A change naming more than 1,000 ids, or ids in more than 1,000 spellings, is not offered.
- A change waiting more than a day is no longer approved, since it was proposed against the records as they were.
- An approved change reads as made only once Keen has its result. If the turn ends first, it says that no result was recorded.
- A new message declines a change still waiting.

**What a steered model can do.** A model following planted text can read what the account can read, and propose changes, which the person sees before anything happens. Reading is what a person's own question would allow, and the provider receives it. A change the person approves is made as the person's, within their permissions, and recorded under their account with the client `keen-chat`.

### The model provider

The model is a third party the operator chooses, possibly hostile. Keen sends it the conversation, the person's files as the model reads them, and every tool result, under the provider's terms.

**Reading answers.** The model's answers are read through the collectors' HTTP boundary (`app.ingest.http`):

- HTTPS with verified certificates and pinned addresses,
- loopback and link-local destinations refused (and, when `KEEN_INGESTION_ALLOWED_CIDRS` is set, private ones outside it),
- no redirects, no proxy environment and no cookies,
- one deadline, and 16 MiB.

**Decoding.** Answers are decoded with `decode_json` only when they hold no more than mosp's 100,000 values, counting the answer and every call's arguments together. Each call's arguments are counted before they are decoded, since string escapes hide their structure from the answer's count. Without this, a provider answer could cost hundreds of MiB in the API process.

**Tool calls** are reduced to text and well-formed calls:

- at most eight a request,
- names of letters, digits and underscores, and
- arguments that are a JSON object of at most 400,000 characters.

Errors name the failure without the provider's body or the API key. The key is sent only to the configured base URL.

**Storing and showing output.** Text the model wrote, and every tool result, is stored with control and bidirectional-override characters removed, and what PostgreSQL cannot hold (NUL, lone surrogates, non-finite numbers in arguments) replaced. It is clipped. The page sets it with `textContent`, links included as text, under the page's CSP. A model cannot make the page fetch or run anything.

### Time and resource limits

**Each turn:**

- Asks the model at most six times, and stops after five minutes. No model request, tool call or proposed change starts after then.
- No longer waits for a call still running (in-process tool requests have no time limit of their own). The turn's connection still closes only once that request ends, and the turn's ten-minute lease lapses meanwhile if it runs that long. By then the turn has nothing left to do but end its own token and lease.
- Shows a change Keen stopped waiting for as approved with no result recorded.
- Holds no database transaction while it waits for a model slot, the model or a tool. The wait for a slot and the model's whole request end with the turn's time, which counts from its start.
- Ends only its own lease.

No database transaction spans a request to the model or a tool.

**Concurrency:**

- A conversation runs one turn at a time, under a lease. A person runs at most two at once.
- A process makes at most eight model requests at once, in threads of their own. Slow model answers therefore never hold the threads that other requests' database work runs in.
- Requests that count what a person holds against a limit (conversations, running turns, uploads) take a lock on that person first, so requests sent together cannot both pass.

**Sizes and allowances:**

- A conversation holds at most 600 messages and five files. A person holds at most 100 conversations and 20 files.
- Messages are at most 8,000 characters, and files 4 MiB.
- The routes take 64 KiB bodies, and uploads 4 MiB.
- Each person has a daily allowance of messages and of the tokens the model reports. These fail closed without Valkey.
