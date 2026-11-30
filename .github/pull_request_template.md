<!--
Thanks for contributing to Keen!

Fixing a vulnerability that isn't public yet? Please report it privately first:
https://github.com/FERCBusters/keen/security/advisories/new
-->

## What this changes

<!-- What does this pull request do, and why? Link the issue or discussion it comes from. -->

Closes #

## How it was tested

<!-- The tests you added or changed, and anything you checked by hand. For UI changes, add screenshots in the Ink theme. -->

## Checklist

- [ ] `pre-commit run --all-files` passes (ruff, formatting, UI lint and mypy).
- [ ] `bash tests.sh` passes against a disposable PostgreSQL database and Valkey, with backend and UI coverage still at 100%.
- [ ] New behaviour has tests that make real assertions, including the negative case for anything security-related.
- [ ] Database changes come with an Alembic migration.
- [ ] Help pages are updated where behaviour changed, and `bash build-help-index.sh` has been run.
- [ ] No credentials, personal data or real customer evidence appear in code, fixtures, screenshots or logs.

### Security

<!-- Tick what applies. AGENTS.md and SECURITY.md describe the rules behind these. -->

- [ ] This change doesn't touch authentication, authorisation, sessions, routes, ingesters, outbound requests or the handling of untrusted data.
- [ ] Or it does, and I've worked through the review checklist in SECURITY.md. Notes are below.

<!-- Security notes: what could an attacker do with this change, and what stops them? -->
