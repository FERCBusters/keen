# Evidence storage, supply chain and deployment: design notes

How Keen implements the [evidence storage guarantees in SECURITY.md](../../SECURITY.md#evidence-storage-and-integrity), and those for images and deployment.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## Evidence storage and integrity

### Objects and checksums

Artifacts have recorded SHA-256 checksums and backend-specific storage controls.

- Each attempt to store an object writes under its own key. Local and hosted storage refuse to replace an existing object.
- Objects written by a transaction that does not commit are queued for the retention worker. It waits an hour, then deletes an object only when no record references it.
- An object can remain unreferenced, until an operator removes it, when its process is killed after storing it, or when the database is unavailable as its transaction ends.

Checksums support integrity verification. Immutability and retention guarantees depend on storage permissions, versioning and retention configuration. Someone controlling both records and storage can alter the evidence and its recorded checksum.

### Where files live

- Files attached to comments stay with their comment threads. Only comments on evidence take attachments.
- Files kept with an incident, an asset or a licence stay with that record, in a table of its own. They are stored, listed, downloaded and removed through one module (`app/services/record_files.py`).
- Event views and evidence exports present only collected evidence artifacts.

### Attachment checks

Every kind of attachment passes one set of checks (`app/services/attachments.py`):

- at most 10 files a request, each up to 40 MiB,
- each read at most one byte past the limit,
- each refused unless its leading bytes (or, for text, its encoding or extension) match the type it declares, and
- every file of a request checked before any is stored.

`tests/test_attachment_checks.py` refuses a module that reads uploads, or keeps file signatures, of its own.

### Removal

Removing an incident's, an asset's or a licence's file, or the record itself, queues its object for the retention worker. The worker's reference check covers every table that names stored objects, incident, asset and licence attachments included. `tests/test_stored_object_references.py` refuses a column that names stored objects without joining that check.

## Images and build supply chain

### Pinned images

The Dockerfiles, the Compose file, and the CI and release workflows pin third-party images by multi-platform index digest. This includes the BuildKit and emulator images that build releases. A moved or replaced upstream tag therefore changes what Keen builds, tests or deploys only when a commit changes the digest.

The Compose file names Keen's own images by release tag. Operators can pin them by digest through `KEEN_API_IMAGE` and `KEEN_UI_IMAGE`.

### Digest updates

A scheduled workflow proposes digest commits as pull requests through a GitHub App. It first checks that each new index matches its digest and serves the release platforms. It never approves or merges them.

- It cannot judge whether upstream content is trustworthy. A maintainer checks the version change and upstream release notes before merging.
- A branch rule requiring an approving review keeps that decision with a person.
- The workflow parses registry responses before the App token exists, and accepts only well-formed digests, versions and dates from them.
- CI for an update branch runs the proposed CI images before review, with the secrets available to CI.

### Actions and dependencies

Workflows pin third-party Actions by commit. Python and npm dependencies follow their lock files.

**Git-hosted npm dependencies.** npm skips the lockfile's integrity check for a dependency fetched from a git host (today, the MOSP design system and the Wysi editor). It fetches such a dependency as a tarball that nothing checks against its pinned commit. So the UI image:

- installs without running any dependency's install scripts,
- compares each such package's fetched tree with the commit and SHA-256 tree digest recorded when it was reviewed (`services/ui/scripts/reviewed-git-packages.json`), before running its code, and again before copying its files, and
- stops on any difference, on a git dependency never reviewed, on a new pin not yet recorded, or without the lockfile.

After reviewing a new pin, run `npm run vendor:record` in `services/ui` to record it.

**Distribution packages** installed during image builds come from the distribution's signed repositories at build time, and follow those repositories' updates.

## Deployment responsibilities and diagnostic tracing

These are stated once, in SECURITY.md's [Deployment responsibilities](../../SECURITY.md#deployment-responsibilities) section, including its diagnostic tracing subsection. They cover HTTPS and cookie settings, required Compose secrets, keeping backing services private, maintenance, and the data that `KEEN_SQL_TRACE` and `tools/keen-perf-trace.sh` expose.
