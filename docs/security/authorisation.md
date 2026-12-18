# Authorisation: design notes

How Keen implements the [authorisation guarantees in SECURITY.md](../../SECURITY.md#authorisation): permissions, records named on other records, notifications and feature availability.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## Enforcement

- Authentication is applied centrally. Public HTTP exceptions are listed by method and complete route pattern.
- The API documentation and OpenAPI schema require a signed-in session.
- Agent and webhook endpoints validate their own credentials. MFA endpoints validate their pending ceremony.

Protected writes have a default administrator gate, with explicit permission-controlled or self-service exceptions. Routes also enforce the permissions and object ownership their data needs. UI visibility is a convenience. The backend enforces authorisation.

The audit trail is for administrators only, as is the rest of the administration namespace. No permission grants it. The audit trail means the request records and the entity changelog, which spans every register's change history.

**Locked rows are read afresh** (`app/db/session.py`). A request may read a record to check access, then lock it to change it. Under the lock, it checks the record's version against the version last committed, after flushing its own changes to rows of that kind.

## What a record shows of the records it carries

A record often names others:

- a risk names the people, vendors and assets it affects,
- an asset names its vendor, its licence and the people holding it,
- a meeting names the documents it links and the People records on it.

An account can read the record without reading those others, in two ways:

- by holding the record's own permission alone (a PESTLE(E) reader, an ISMS reader who reads no risks, an MCP connection whose scope stands in for no other domain), or
- by being named on it (a risk's owner, an asset's owning role, a meeting's attendee).

### Disclosure plans

Each answer that carries other records, or that an account reads by being named on its record, has a plan in `app/services/disclosure.py`. The plan names the kind of record the answer describes, every field it holds, and the kinds of record each field carries.

- A reader is shown the fields whose kinds it reads.
- A field carrying a kind it does not read is shown empty, or in the narrower form the plan names as a deliberate disclosure.
- A field the plan does not name reaches only readers of the record's whole register and of every kind the plan names. A field added without a decision is therefore withheld from readers it could reach unintentionally.
- A change history passes through its entity type's history plan the same way, including history recorded before a field was classified.

Each kind's reading rule is declared once, by the module that owns the kind (`reads_kinds`). It is the same register-level rule the kind's own routes use. A reader asks each rule at most once per answer, from the account's permission snapshot, so plans add no queries.

### Plans in force

- **Risks and PESTLE(E) items.** Affected records are shown to readers of People, Vendors and Assets, in the answer, the Statement of Applicability and their histories.
- **Assets.** The vendor, licence (with the licence's term among its reasons for attention) and the people it is assigned to are shown to their readers. How many risks name the asset is shown to risk readers. Its owning role thus sees its own fields and its stock on My assets.
- **Meetings.** Documents are shown by title and People records by name to the people recorded on the meeting, without the addresses ISMS managers keep for them. The name and address a meeting keeps of a since-deleted People record are treated as the record's.
- **Audits.** Attendees are shown to the audit's readers by name. Their addresses, and the account a People record attends through, are shown only to readers of the People register, who include everyone who edits audits.
- **Objectives and legal register items.** As their owners read them on their own account pages, they show their own fields, the accounts they name and their catalogue references.
- **Organisation roles.** As members read their role on their own account page (`/v1/me/isms-role`), it shows its own fields and the name and type of each role above it. It shows none of the people in any role.
- **Quiz assignment.** Quiz managers assign People records and roles by name, without addresses or positions.
- **Keen Mitigator.** It answers the risk reader who runs it with the people, vendors and assets it suggests, and the PESTLE(E) items it matched, only when that reader reads those registers. The risks' asset picker lists the asset register only to readers of assets, licences and the organisation chart. A session's risk access stands in for those registers, so this binds only a reader whose access stands in for no other register.

### Tests

- `tests/test_disclosure.py` holds each plan to the answers Keen serves. Every field is classified, and every classification names a field.
- `tests/test_record_disclosure.py` creates records of every kind, related in the ways the API offers, each text carrying a marker naming its record. It reads every route as an account named on records, as each permission alone, and as MCP connections holding one read scope each. A marker from a record its reader does not read is a finding, unless the test lists it as a deliberate disclosure with its reason.

## Audits and People records

- Audit managers create and edit audits and scheduled templates they created.
- `audits.admin` permits editing other users' audits, and deleting audits or scheduled templates.
- Whoever samples evidence into an audit is an auditor, so `audits.manage` and `audits.admin` each include `events.read` and `isms.read`. These are resolved with the account's other permissions and its permission snapshot.
- Sampling any other record, such as a risk, PESTLE(E) item, interested party or story, still requires read access to it.

Scoping ISMS documents into an audit or scheduled template requires ISMS read access, checked before any document is looked up. Scope coverage lists ISMS documents and their counts only for ISMS readers.

An audit's readers see the following without read access to the underlying records:

- its samples, including a sampled event's summary fields, and each sample's title, subtitle (a short line such as a risk's threat or a story's summary) and supported controls,
- the controls of the events a sampled story holds when it is read, and
- its scoped documents and SWOT items.

### Attendees and linked accounts

An account named as an audit's attendee, directly or through its linked People record, reads that audit and finds it among its audits.

A People record attends audits and sits quizzes through whichever account is linked to it. The audit's attendee list and person pickers, and a quiz's audience picker, therefore show that account to the people adding the person.

Whoever moves a People record's account moves what the record carries. So:

- changing the account linked to someone named as an audit attendee, or deleting that person, requires `audits.admin`, and
- the same change for someone who sits quizzes requires `quiz.manage`.

Every access rule that reads a People record's account is listed with the permission that guards moving it.

**Mail follows the account the same way.** A person with a Keen account is mailed about their quiz rounds and the audits they attend at the address that account has when the mail is sent, unless an audit's editor typed in another for them. They are never mailed at their People record's email, which ISMS and risk managers keep without holding the quiz or audit permissions.

A person without an account sits no quizzes, and is mailed about an audit at their People record's email.

## Evidence, controls and aggregates

Event records and their aggregates (statistics, volume charts and source graphs) require `events.read`.

- Control lists omit evidence counts for other accounts.
- Effectiveness-measure forms list the evidence sources events name only to `events.read` holders. Other ISMS readers see the sources measures already name.
- A source named when a measure or result is saved is checked against the list the saving account's form shows. A collected source outside that list is answered exactly as a source that does not exist.
- A signed submission's secret carries no permission to read events, so its source is checked against the sources measures already name.
- A result saved without a source, by anyone who cannot read events, takes its measure's source as stored, whether or not events still carry it.

A control's requirement standing counts its linked policies and its measures' latest results only for accounts with ISMS read access, and evidence only for those with `events.read`.

Only administrators choose a control's or clause's owners, from active accounts. Each change enters the control's or clause's changelog. Owners' usernames are shown to everyone who can open the control or clause. An account's My controls lists only what it owns itself.

## Diary link entries

Saving an ISMS record or a risk with framework links records an automatic diary entry, within the authority of the already authorised save. The entry holds the record type, its linked control and clause references, and a record-UUID link.

A Risk Ledger import records the same entry for each risk it links to a control. The entry is a Keen record outside the importing connection's scope, so it carries no connection identity.

- Entries about risks are visible to users who can read or manage risks.
- Entries about other ISMS records are visible to users with ISMS read access.
- Administrators keep diary editing rights.
- The entries never enter evidence retention purges.

Statistics (event totals, controls with evidence, per-control evidence counts and latest-evidence dates) can count entries a reader cannot open. Any `events.read` user can therefore infer that a record was linked to a control, and roughly when.

Event and evidence lists, exports, facets, source counters, graphs and volume charts include only entries the reader can open. The same rules govern each entry's artifacts and questions.

**Caching.** Event lists and facets, source lists, graphs and a control's evidence summary are cached for the aggregate cache lifetime (60 seconds by default). The cache is kept per account and per authority it acts with: its own session's permissions, or the scopes of one of its MCP connections. An answer cached for one is never served to another. A permission change reaches these answers at once.

## Mapping rules

**Insights** are for administrators only. They count rule matches and source events without event content. They are cached for the same lifetime, per saved version of the rules. On PostgreSQL each of their queries stops after 15 seconds.

**Suggested rules** are for administrators only.

- A background job reads at most the latest 1,000 events of each source from the last 30 days, and never diary entries.
- One run proceeds at a time. On PostgreSQL each of its queries stops after 30 seconds.
- A suggestion stores the source and activity names, the proposed rule, its candidate controls with the catalogue words and concepts that matched, and the identifiers of up to five sample events.
- It stores no event summaries or payloads. Those are read when an administrator lists suggestions, so retention removes them with their events.
- Nothing is mapped until an administrator creates the rule, which is validated and saved like any other rule change.

**Built-in rules.** An upgrade adds Keen's built-in mapping rules for its own cloud, workstation and server evidence, once. They sit beside the installation's rules, as a recorded revision of them with no account named. Administrators edit, disable or delete them like any other rule. They map only evidence collected afterwards, unless an administrator applies them to earlier evidence.

## Risks and organisation roles

Membership of an organisation role that owns risks grants read access to those risks. Changing that role's members, or deleting it, therefore requires `risk.manage`.

Choosing a role as a risk's owner, or as a quiz's audience, gives the role's current members that access, whoever set its membership. Review a role's members when choosing it.

## Who a risk or factor affects

A risk or PESTLE(E) item names the people, vendors / 3rd parties and assets it affects through links it owns. Deleting the risk, the factor or the named record deletes the link.

- Naming a record the risk or factor does not already name requires ISMS read access and that record's feature.
- Adding a person or vendor by name from the picker requires ISMS manage access, as adding it in its own register does.
- Links a risk or factor already holds stay for anyone who may edit it. An editor without ISMS read access can change other fields without losing them.
- The picker's list of people, vendors and assets requires ISMS read access.
- A reader who may not read People, Vendors and Assets is shown none of them: not on the record, in lists, through MCP, or in its change history (which leaves out changes to what it affects). Examples are a risk's owner without a permission, and a PESTLE(E)-only reader.
- A reader who may read People, Vendors and Assets sees the names of the named records, with a short description (a person's position, a vendor's description or website, an asset's category). Naming a record is a deliberate disclosure to them. Opening the record itself keeps its own authority.

A risk's own asset (the one it is recorded against), with its category, and the account or role that owns the risk are part of the risk, shown to everyone who reads it.

### Keen Mitigator

The Mitigator suggests people, vendors and assets an issue may affect, to the risk reader who runs it. The ones they choose become the risk's affected links.

A risk keeps only the questionnaire's own fields as its Mitigator context (answers, weights, signals and suggested controls). It writes no suggested record into the note it drafts, since every reader of the risk, its owners included, sees both.

Migration 0077 removes the suggestions the Mitigator kept before this from:

- stored contexts,
- the "Possibly affected:" line of notes it drafted (and the rationale of a PESTLE(E) factor drafted the same way), and
- their change histories.

A person's own words are left as written. A context still holding other fields is shown only through the questionnaire's fields. Its history's changes to the context are shown only to readers of People, Vendors and Assets.

## Legal register

The legal register is an ISMS register. `isms.read` reads it and `isms.manage` changes it, through routes under the ISMS prefix. Risk readers and managers stand in as for the other ISMS registers.

**Relationships.** An item relates to documents, assets, risks and SWOT items through links it owns.

- A link to a SWOT item is the same row from either end. The SWOT item reads it, and `isms.manage` makes or removes it from either record, within both records' relationship limits.
- A save that names an item's relationships replaces them. This is how an MCP connection sets them. It removes only relationships to records the caller can read, so one to a record they cannot see stays.
- A SWOT item's relationships are saved by the same rule. An MCP connection reads one SWOT item in full (`get_swot_item`, `isms.read`) so it can keep relationships it does not mean to change.
- Relating an item to a record requires read access to that record and its feature.
- Each related record is resolved with the reader's own access whenever the item is shown. An ISMS reader without risk access sees neither a related risk nor its title.
- An item's history records the kind of record a relationship named, never the record.
- The CSV export leaves related records out, since the file is read without those checks.

**Owners.** An item's owner reads the items they own on their own account page (`/v1/me/isms-legal-items`), with or without `isms.read`, but without related records, controls or assessments. Owning the item is what shows it, as for the objectives and assets an account is named on. The list is withdrawn with the feature.

The Statement of Applicability lists items linked to the framework only for accounts that can read the ISMS, while the register is switched on. The register's list from a document, asset, risk or SWOT item page uses the same filtered route, so it shows only what its reader could open from the register.

**Links and reminders.**

- An item's link to the text of a law is stored only as an HTTP or HTTPS address without credentials, and the page opens it only as such.
- An in-scope item's owner is told of each next assessment date once, through the inbox, from the item's notice before it (`services/review_dates.py`, below).
- The notification, and any email it brings, is shown only to accounts with ISMS read access, which the item's page needs. An owner without it keeps reading the item on their account page alone.
- The daily reminder run that tells owners runs on the default worker queue. Account security mail and notification mail are sent from a queue and worker of their own (`keen-mail-worker`), so no reminder run or other internal job delays a verification link or security alert.

## Map

The Map (`GET /v1/map` and `GET /v1/map/neighbours`) is open to every signed-in account and holds no data of its own.

### What a node shows

Each node is a record the caller could read on its own page, decided by the same rules:

| Kind | Who sees it |
|---|---|
| Catalogue controls and clauses | Everyone |
| Risks | Risk readers, and each risk's owner |
| PESTLE(E) items | Their readers |
| ISMS records, people and vendors | ISMS readers |
| Meetings | ISMS readers, and the people recorded on them |
| Stories | Story readers |
| Incidents | Incident readers, and the people named on each (by the condition the Incidents list selects with) |
| Audits | Audit readers and attendees |
| Quizzes | Quiz readers |
| Anomalies | Anomaly readers. Never an MCP connection |

- Who a quiz is assigned to is linked only for quiz managers, as a person's page names their quizzes only to them. That table is not read for anyone else.
- A kind whose feature is switched off is left out.
- A link is returned only when both its records are, so a relationship to a withheld record is not disclosed.
- A record the caller cannot read is reported as not available, like one that does not exist.
- Sources (named by an anomaly or supplying evidence) are added only for accounts with `events.read`. Their event counts use the same query and diary visibility as the Visualisations graphs.
- An anomaly is named by its direction and the sources that changed, as its own page names it, for anomaly readers without `events.read` too. Those sources are read as its relationships, within the allowances below, and only for anomalies the reader sees.
- Names and details are returned as data and written by the page as text.

### Bounds

Each request reads a bounded number of rows:

- at most 2,000 records of a kind, reading only the identifier and the two fields a node shows, never a record's body,
- 20,000 rows of one kind of relationship, and
- 60,000 relationships in all, evidence included.

The answer is marked as partial when a bound is met.

Further limits on what is read:

- A table that joins a kind of record the reader does not see is not read.
- An audit's or incident's relationships are read only for the audits and incidents the reader sees, each relationship row selected by that condition on the incident it names.
- What a risk or PESTLE(E) item affects is read only for those the reader sees.
- The allowance is spent on the catalogue's and risks' relationships before the tables that are read whole.
- An account's own risks are selected in the database.
- A record that is not the caller's is refused before any relationship is read.

**Evidence counts.** The count of events behind the evidence a reader asks for is the Visualisations page's count over the framework's mapped events.

- The database gives each of its statements 20 seconds. A count that runs out is left off the Map with a note.
- It returns the 20,000 source–control pairs with the most events and no more (for one control, only that control's pairs), with one total per source.
- Evidence for a control the Map does not hold is set aside before the allowance is applied, and the controls are not read again for it.
- The Visualisations pages' own requests are unchanged by this.

### Graph endpoints and request allowances

`GET /v1/graph/control_source` and `GET /v1/graph/clause_source` count events for anyone with `events.read`.

- They are neither limited in pairs nor timed, unless their filter is a regular expression.
- They have no per-account request allowance.
- Their answers are held for the aggregate cache period. This does not bound the work: a reader who varies the dates or filters is counted afresh each time.

This is accepted so a large installation's charts are not cut short. It is also the position for Keen's other counts and searches of events. Keen sets request allowances on its sign-in and credential routes, agents and MCP connections, and none on those. An installation that needs one sets it at its reverse proxy.

`GET /v1/graph/clause_control` and `GET /v1/graph/risk_control` read the catalogue and risk register, not events, and are bounded by their size.

The Map has no per-account request allowance. What one request reads is bounded as above, like an ordinary page.

## Stories

Stories are containers for events, risks, ISMS records and notes.

- `stories.read` views them and their comments.
- `stories.manage` creates stories, and edits or deletes its holder's own.
- `stories.admin` edits or deletes any story.

Adding an item requires read access to the referenced record. Each item is shown only to readers who can read that record themselves. Other items appear as placeholders without the record's identifier, label or note.

A story's title, summary, notes and shape are therefore visible to every story reader, while its restricted content is not. A legal register item in a story follows the same rule: adding or seeing it needs ISMS read access and the legal register switched on.

**Event ranges** stand for the events of a window of time, under the Events filters they keep.

- Adding or seeing one needs `events.read` and the evidence feature, as an event does. Other readers see a placeholder without its window, filters, label or note.
- Its count is each reader's own: the Events list's total for them, diary visibility included. It is cached with that total, per reader scope.
- Filters are checked as the Events list checks them when the range is added. A range filtered by a regular expression is never counted when its story is read, so reading a story runs no pattern scan.
- A story holds up to 20 ranges, which bounds the counts each read makes.

**Assigned controls and clauses** belong to the story.

- Only an account that may edit the story changes them.
- Each must exist in the framework named. At most 200 of each are held per framework.
- The change is recorded in the story's changelog.
- Every story reader sees them, as catalogue references are readable by every signed-in account.
- A control's or clause's page lists the stories assigned to it only for accounts holding `stories.read`, through the same endpoint and checks as a record's Stories tab.

## Incidents

Incidents are containers too.

- `incident.read` reads every incident.
- `incident.manage` reads them, and creates and edits any of them.
- `incident.delete` deletes an incident its holder can read.

Every write under `/v1/incidents` passes a route gate needing `incident.manage` or `incident.delete`. Each operation then checks its own permission: deleting needs `incident.delete` with read access, and every other write needs `incident.manage`.

**People named on an incident** (its coordinator, subject-matter experts and other participants) read that incident, its changelog, and its place in record pages' incident lists, without a permission. Their access stops on the save that takes them off it. Only `incident.manage`, which already reads every incident, names them. Each must be an active account holding one role.

An incident nobody may read answers as one that does not exist.

**Links.**

- Linking an event needs `events.read`, the evidence feature and the event's diary visibility. A story needs `stories.read` and the stories feature. A document, asset or risk needs the same read access as its own page.
- Each linked record is shown only to readers who can read it. An event or story they cannot read appears as a placeholder without its identifier or title. A document, asset or risk they cannot read is left out.
- A save keeps the links its author cannot see, whatever it names, so an editor cannot remove what they cannot read.
- A record's own page lists the incidents that include it only after its reader's access to the record is confirmed, so the list never confirms a record they cannot see.
- Controls and clauses are assigned per framework, as for a story.

**Changelog and content.**

- The changelog keeps an incident's own fields, its people's names, its outside links, and counts of its events, stories and related records, never their titles.
- Notes are rich text kept through the shared sanitiser. Links pass the same URL check as other stored links.
- An incident holds at most 500 events, 100 stories, 200 related records, 100 people in each list and 50 links.

### Incident files

- Files are read and downloaded by the incident's readers, the people named on it included, from `/v1/incidents/{incident_id}/attachments/{attachment_id}/download`. It answers 404 alike for a missing file, another incident's file, and an incident the caller cannot read.
- Attaching and removing files needs `incident.manage`. The attachment route checks this before it reads the form, after the route gate every write under `/v1/incidents` passes.
- Files are checked and stored before the incident's row is locked, so no edit of the incident waits on storage. The count is then read under the lock, so an incident keeps at most 100 files however many requests arrive together. Objects stored for a refused or failed request are queued for deletion.
- Attaching changes no field a save names, and leaves the incident's version unchanged. Deleting an incident at the version its deleter read therefore also deletes files attached since.
- The changelog records each file added or removed, by name.
- A file's name is kept as its last path part, without control or format characters. It is used for the download only through the shared `Content-Disposition` encoding.

### MCP and retention

What an account reads because it is named on an incident stays with the signed-in account. An MCP connection, whose account is narrowed to its scopes (`scope_limited`), lists and reads incidents only with `incident.read`, as for a risk's owner.

Evidence retention and the evidence purge keep an event while an incident gathers it, as they keep audit samples. Deleting an event by other means, or deleting a story the incident links, removes it from the incident.

## Anomalies

Anomalies describe a change in a source's rhythm: the sources, when the change started and ended, and the events seen against those usually seen.

- `anomaly.read` reads anomalies and each source's watch. A source's insights show its watch only to an account that reads anomalies.
- `anomaly.manage` reads them, and also:
  - settles them, one at a time, or (for open anomalies whose change has ended) several listed together with one dismissal and note, each at the version its reviewer read, or none,
  - reopens a dismissed one, and
  - changes a watch's sensitivity or mute.
- Every write under `/v1/anomalies` passes a route gate needing `anomaly.manage`, and each operation checks it again.

**Making a story or incident from an anomaly.** Making a story also needs `stories.manage`, and making an incident needs `incident.manage`. These are checked by the same builders the Stories and Incidents routes use, in the transaction that settles the anomaly. A refusal leaves the anomaly open and creates nothing.

- The events sampled into that story or incident are only those its author can read, by the rule a story's items use. An author without `events.read` samples none.
- An anomaly's view names its story or incident by title only for a reader who can open it, and otherwise shows it as withheld.

**MCP.** An MCP connection reads and settles no anomaly. No tool reaches these routes, and the service refuses a connection whatever its account holds.

**What reading an anomaly discloses.**

- An anomaly says whether Keen still holds the events it covered. It uses the same existence check over the source and timestamp index that removes open and dismissed anomalies once their events are deleted. It reveals no event.
- Reading an anomaly does not need `events.read`. An `anomaly.read` holder learns source names and hourly event counts, as the evidence statistics are accepted to disclose counts.
- The diary, which people write, is never watched.

**Notifications and review.**

- Active administrators and `anomaly.manage` holders are told, through the inbox below, when an anomaly opens and when sources that do not usually move together join one.
- Settling records on the anomaly who did it and when.
- Each dismissal, reopening and record made from it is kept in the anomaly's changelog, which reads as the anomaly does. A changelog entry notes that a story or incident was made, without naming it.
- Each change takes the anomaly's row lock and checks the version its author read, so two reviewers cannot settle one anomaly twice.
- Only a dismissed anomaly reopens. One made into a story or an incident stays settled.
- Home's Needs attention lists open anomalies, by title and detection time, only to accounts that read anomalies while the feature is on.
- A watch can be created only for a source Keen holds events from or already watches.

## Quizzes

Quizzes keep each person's answers with the people who run them.

- `quiz.manage` writes, schedules and grades quizzes, assigns people, accounts and organisation roles, and sees each person's answers and scores.
- Account provisioning creates a uniquely linked People record. Assigning an older account without one creates it in the same transaction.
- `quiz.read` sees quizzes, their questions (without answer keys or explanations, options in alphabetical order) and the audience size. It sees results only for rounds that have closed with every response graded and at least three completed, without names, answers or the options people chose.

Readers who know who sat a small round can still narrow down its members' scores from its average. A grade changed after a round closes shows as a change in its recorded average. A recorded round stays closed, so no one can compare its average before and after a latecomer.

**Sitting a quiz.**

- A person sits only the rounds they take part in, as the People record linked to their account. Answers go in only from the account that started the attempt.
- The people in an organisation role a quiz is assigned to sit its rounds. So `quiz.manage` is needed to change that role's members, move a person into or out of it, change the account of someone in it, or delete it. It is also needed to move the account of a People record that is assigned a quiz or has quiz rounds.
- An attempt in progress carries no answer key.

**Scores and review.**

- A person sees their own score only when the quiz shows scores.
- They review their answers beside the right ones only as the quiz allows, while they have no other round of the quiz left to sit, and until a later round opens. Once a review closes, the attempt returns no questions or answers.
- Written answers are graded without names. A quiz manager cannot grade their own answers.
- Saving a page or handing in share-locks the round, and closing a round row-locks it. A round's recorded average therefore covers exactly the attempts handed in before it closed.
- That average reaches the quiz's effectiveness measure, and through it the controls the quiz tests, only once the round closes under the conditions above.

## Comments

Comment threads name their record by type and identifier. For each type, `app/services/comments/targets.py` holds who reads the record and who answers for it, twice: once as a rule on a loaded record, and once as a SQL condition for lists and counts. A contract test keeps the two in step.

A thread, its posts, its attachments, and its record's reference and title reach only accounts that can read the record by the record's own rules:

- diary visibility for evidence,
- risk readers and each risk's owners for risks,
- PESTLE(E) readers, story readers and anomaly readers for their own records, and
- ISMS readers for ISMS records, plus the people recorded on a meeting.

The Comments page, My comments, the bell's count and outbound webhooks apply the same rules, with both the record's feature and the Comments switch on. An unknown type, a malformed identifier, a missing record and one the caller cannot read are all refused alike.

**Permissions.**

- Starting a thread needs `comment.create` and read access to the record.
- A reply needs no permission. It comes from the thread's author, or from someone who answers for the record: an administrator, a holder of the managing permission for the record's area (`risk.manage`, `pestle.manage`, `stories.admin`, `anomaly.manage`, `isms.manage`), a risk's owner, or a story's author who may edit it.
- Deleting a thread needs `comment.delete` and read access to the record.

**Limits.**

- A record holds at most 100 threads, and a thread 100 posts.
- A post holds at most 10,000 characters.
- Only posts on evidence take attachments: at most 10, of up to 40 MiB each, checked by content.
- Threads on one record are started one at a time, under a lock on the record's row.

Deleting a record deletes its threads, posts, attachments and read marks through a statement-level database trigger on the record's table. No code path that deletes a record can leave its comments behind.

Each account's unread count covers threads it answers for or took part in that have changed since it last looked. Opening a record's Comments tab marks that record's threads as seen. The Comments page marks them all.

## Revisions of rich text

These keep every version through one implementation (`services/text_revisions.py`):

- a policy or process's text written in Keen,
- an incident's notes, and
- a meeting's agenda, minutes and notes.

`tests/test_text_revisions.py` refuses a revision written, or kept text or its version changed, any other way.

- A record's revisions are read by those who read its change history: ISMS readers for documents and meetings, and an incident's readers (the accounts named on it included) for incidents.
- Restoring one needs the permission that edits the record (`isms.manage` or `incident.manage`). The restore route passes the same route gates as the record's other writes.
- A restore takes the record's row lock, as a save does, and names the text version its restorer read. One made from a page another save has moved on from is refused. An incident's own version rises too, so an edit opened before the restore cannot undo it.
- The restored text passes the same cleaning a save gives new text, sanitiser and length limit included. It is saved as a new revision naming the version it restored, so nothing is lost.
- A meeting's minutes restored after they were cleared tell its attendees, as a save would.
- An incident's changelog counts its notes and records their version, never their text. A revision's own answer carries the text, to the record's readers only.

## Notifications, mail and meetings

### Quiz and audit mail

Quiz invitations and reminders, and reminders to audit attendees:

- go only to people whose account is active,
- carry a title, dates and a link, and
- go to each recipient at most once. Each is claimed before sending, so overlapping workers never send twice, and none holds a database transaction open while the mail server answers.

Requests queue quiz invitations for the worker. Email subjects keep to one line.

**Addresses.** Every stored email address is exactly one mailbox, never a list, display name or comment. This holds whether it was typed into an account, a People record or an audit attendee, or read from an identity provider or directory. Each message names its one recipient as the SMTP envelope recipient.

An attendee row keeps an address of its own only when:

- one is typed in for it, or
- it names a person without an account. It then keeps their People record's email as it was when the person was added.

Otherwise, an attendee with an account (named directly or through a People record) is mailed at the account's current address. A changed address therefore reaches every audit and scheduled template it attends.

Deleting the account or record removes the row's address, so scheduled-audit mail and reminders to it end, as they do when the account is deactivated. An attendee typed in with an address is mailed until the row is removed.

### The inbox

Each account has an inbox of notifications. It is told when:

- an audit it attends has started,
- it was asked to sit a quiz round,
- minutes were added for a meeting it attended,
- the latest result of an effectiveness measure it owns fell outside the threshold,
- a licence of an asset whose owning role it holds is within its notice or past its end,
- the stock of such an asset fell to its low-stock threshold,
- a policy or process it owns is within its review notice or past its review date,
- a legal register item it owns is within its notice or past its next assessment date, or
- an anomaly opened or became correlated.

Who is shown each kind:

- **Measure, licence and stock:** only accounts with ISMS read access while the asset register is on (for measures, while theirs is).
- **Document review and legal assessment:** only accounts with ISMS read access while documents, or the legal register, are on.
- **Anomaly:** only accounts that read anomalies while the feature is on.

Owning a document grants no access to it. An ISMS manager may name any active account as owner. An owner without ISMS read access holds the notification unread and unshown until it can open the document.

**Dated reminders.** Licence, legal register and document dates share one implementation (`services/review_dates.py`).

- Each date is told once to the owners its record names.
- It is never told to the account whose save made it due, unless the daily run finds that account is the only owner.
- Moving the date, the owners, or a legal register item's scope withdraws what was told.

**Reading and marking.**

- Unread counts and marking as read (one notification, all of them, or those about a record the account has just opened) cover only notifications the account can open. Any other stays unread and uncounted until it can.
- A record's page marks its notifications as read once the record has loaded, however the account reached it. The request names the record's type and identifier, marks only the account's own notifications, and answers only how many it marked.
- Each notification's record is looked up by its key, so an inbox costs what its own notifications do, however many records of each kind the installation holds.

**Recipients and storage.**

- A notification goes to the attendee's or participant's own account, or the account linked to their People record. It never goes to the account that made the change, and goes once per record.
- It stores only the kind, the record's identifier and who acted. Titles and links are read when the inbox is shown.
- A notification is shown only while its feature is on and the account can open the record.

### Notification email

Each account chooses whether notifications appear in Keen, arrive by email, or both.

An email is queued only when mail is configured, the account has an address, and it can open the record when the notification is made. It carries the record's title, its date, who acted and a link.

**Outboxes.** Notification email has a background outbox of its own, apart from account security email, and is sent by a task of its own. However many people one change notifies, a verification link or security alert never waits behind their mail.

- Both outboxes keep no message text (subject included) once a message is sent or has failed.
- Both delete every message 30 days after it was queued, whether or not mail is still configured.
- Mail for an account deactivated or deleted since it was queued, and notification mail for an address the account no longer has, is failed rather than sent. A failed message cannot be requeued.
- They send oldest first, taking each recipient in turn, so one recipient's waiting mail never delays anyone else's.

**Per-account limit.** At most ten notification emails wait for one account. They are counted under one lock that requests queuing notification mail take in turn, so requests notifying the account together cannot pass the limit. A further notification stays in Keen, unread.

**Email-only accounts.** A notification whose email is queued is kept as read. One whose email is not queued stays unread. An email that later fails or is not delivered leaves its notification read.

An account can read and mark only its own notifications. Read notifications are deleted after 90 days, and unread ones after a year.

### Meetings

An account recorded on an ISMS meeting (as an attendee or with apologies, directly or through its linked People record) can read that meeting without `isms.read`, as listed under its meetings. Linked ISMS documents then appear by title only.

- A meeting names each document it links to once, by title and type. It never carries the document's content, which is read on the document itself.
- A meeting holds at most 200 links.
- Without `isms.read`, a request for any other meeting, or for one that does not exist, is refused alike.
- The meeting's change history, the revisions of its minutes and the meetings list stay with ISMS readers.

## Assets, their people and licence codes

Holding an asset, as a person it is assigned to, grants nothing. Assignments name People records, and only ISMS managers change them, from the asset's page or the People register.

- Every change locks the asset's row. The units assigned to people never pass the quantity of an asset counted in stock, and the quantity never falls below them.
- KEEN's own link from an enrolled workstation to its person is never refused, and shows any excess as over-allocated.
- Low-stock and licence notifications go to the accounts holding the asset's owner role (as My assets lists its owners), never to the account that made the change.
- Each is told once for each fall in stock and each licence end date. The notifications are withdrawn when the stock recovers or the end date changes.

**Licence codes.**

- A licence code is encrypted with `KEEN_INTEGRATION_SECRET_KEY` before it is stored. A save that carries one is refused while the key is unset.
- Every licence answer carries only whether a code is recorded.
- The code is read through its own `POST` route, guarded by `isms.manage` and answered with `Cache-Control: no-store`. Each read is recorded in the licence's change history under the account that read it.
- A code sealed under an earlier key is refused as unreadable rather than guessed at.
- MCP's licence changes hide the code field, and no MCP route reads it.

A licence's page, files and links are read with ISMS read access like an asset's, and changed only by ISMS managers. Its comments follow the ISMS comment rules.

Files kept with an asset are read and downloaded with ISMS read access, and added and removed with `isms.manage`. They go through the shared record files that incidents use (`app/services/record_files.py`), under the shared attachment checks.

## Workstation and cloud posture

Workstation agent assignments are administrator-managed. An agent key supplies evidence only for its authenticated identity. Payload fields cannot select the associated Person.

Posture summaries require both ISMS read access (including its risk-permission equivalents) and `events.read`, with the People and Evidence features enabled.

**Latest-evidence index.**

- A bounded index keeps up to 128 provider/scope streams per agent. It references the retained events with cascading deletion, and uses event observation time with a 24-hour freshness window.
- Revoked or expired credentials cannot contribute completed targets.
- Only envelopes that name one of Keen's catalogues reach the summary.
- Changing an assignment clears its current index and its posture risk links, and excludes reports observed before that assignment, while preserving raw evidence. The risks stay in the register, but a risk recorded for the previous holder no longer marks the device's checks as accepted.

**Device reports** are signed assertions by the key holder. A signature establishes which enrolled key produced a report and that it is unchanged. A compromised device can still sign false reports.

Registered collector names identify devices. Operators issue a separate credential per device. Account-to-Person provisioning reuses only the unique account ID association, and never claims an existing unlinked Person by name or email.

### Recording risks from posture checks

Recording a risk from a posture check also requires `risk.manage` and the Risk management features. The workstation must belong to the Person named in the request. The risk, its workstation asset and its posture link are written in one transaction.

- A recorded risk can mark a check as accepted only while its treatment is Accept, it is not closed, and its review date has not passed.
- A closed risk marks a failing check, or a listed subject, as treated only when the failure began before the risk closed.

**Dating failures.** Keen dates each failure by its own clock when it first reads it, and keeps the date through results it could not read.

- A failing reading stored before Keen kept these dates is dated from when Keen received it.
- A workstation failure judged against an organisation target is dated no earlier than the target's last change.
- Device and vendor timestamps therefore cannot place a failure before a closure. The API and worker hosts' clocks are compared, so a deployment keeps them synchronised.
- These need attention again: a subject or scope that starts failing later, a check that fails for more resources than before, and a result that passes and then fails again.

Closing or reopening a risk requires `risk.manage`. Acceptance and treatment never change the stored evidence.

Risk titles on posture results are shown only to risk readers. Whether a linked risk is accepted, closed or treats the result is shown to everyone who can see the result.

### Vendors and cloud posture

Person and Vendor detail reads keep ISMS read authority and feature gates.

- Cloud posture on a Vendor page requires ISMS read access and `events.read`, with the Vendors and Evidence features enabled. It shows only providers linked to that Vendor.
- Recording a risk from a cloud check also requires `risk.manage` and the Risk management features. The provider, scope, check and listed subject must match the latest stored result for that Vendor's provider.
- Requesting a refresh (from the Vendor page or from Admin's ingest runners) requires an administrator session with CSRF and Origin checks. Keen queues an expiring refresh and activity read per enabled, unpaused provider. It accepts one request per provider every two minutes, from either place.

Named quiz assignments and results on a Person page also require `quiz.manage`. `quiz.read` alone remains a cohort-results permission. The summary excludes questions, answers and grading material.

## Installation feature availability

Administrator-only feature settings supplement existing permissions. Disabled features reject their operational API routes, including for administrators.

Each feature also has a deployment setting, `KEEN_FEATURE_<KEY>` (`app.core.config`), on by default and read when Keen starts. If the deployment turns one off, that feature and those under it stay off for everyone, whatever the stored settings say. The admin settings show it as turned off by the deployment, and a save that turns it on is refused (409) with a message naming the setting.

Settings use revision-checked database writes. Guarded requests check the authoritative revision before reusing a cached configuration. Feature caches contain no user authority or credentials.

Existing records, historical audit material and retention protections remain intact. Availability settings are not per-user confidentiality boundaries, and shared references can remain visible through other enabled features. Authentication, account security and administration remain available. Requests and jobs already admitted can finish.
