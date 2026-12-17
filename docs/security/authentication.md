# Authentication: design notes

How Keen implements the [authentication guarantees in SECURITY.md](../../SECURITY.md#authentication): sessions, passwords, second factors, single sign-on and client addresses.

These notes explain mechanisms, current defaults and their reasons, so reviewers can find the enforcing code. They are not promises. SECURITY.md states what Keen guarantees, does on a best-effort basis, and accepts. Numbers here are current defaults or limits, and may change without changing a guarantee.

## Sessions

**Identifiers.** Browser sessions use random, server-generated identifiers. Valkey keys each session by the SHA-256 digest of its identifier. The store, its snapshot file and a client holding its password therefore see no identifier a browser could present.

**Cookies.** The browser receives an HttpOnly session cookie. Where cookies are Secure and no cookie domain is set, the session, CSRF and pending second-factor cookies take the `__Host-` prefix. A browser accepts such a cookie only from the installation's own host over HTTPS, so a sibling subdomain can neither set nor shadow it.

A browser applies that rule to the exact cookie name. So a cookie whose name carries any byte outside printable ASCII is dropped from the request before anything reads it. Otherwise the web framework would strip such a byte as white space and read the cookie under the plain name.

**Sign-in and sign-out.**

- Successful authentication issues a fresh identifier.
- CSRF-protected POST logout deletes the current server-side session. If the store cannot confirm the deletion, sign-out returns a retryable error and leaves the browser's cookies in place for the retry.
- GET logout links open the account page without changing authentication state.

**Permission snapshots** are checked against a database-backed authorisation version, and inactive accounts are rejected. Group membership and group permission changes are serialised, so each invalidates the snapshots of the members it affects.

**Deactivation.** Deactivating an account advances its database-backed session version. This invalidates previously issued sessions across all authentication methods, even after reactivation.

Every session (SSO, local password or directory password) is issued with the account's active state and session version read together under the account's row lock. A deactivation during sign-in therefore issues no session. In-flight requests can finish, and later authentication checks reject the old sessions.

**Expiry.** Expiry is rolling, and every session also ends a fixed time after sign-in (30 days by default), however recently it was used and whatever its method. Operators configure both durations.

A session does not follow later changes at a directory or identity provider. A person removed there keeps an existing Keen session until it lapses or an administrator deactivates the Keen account. A session opened through a provider ends while that provider is disabled in Keen's settings.

While Valkey is unavailable no session can be read, so authenticated requests are answered 503 with a `Retry-After`, naming no account.

## Passwords and sign-in limits

### Storage and strength

Local passwords are stored as salted PBKDF2-HMAC-SHA256 hashes of 600,000 iterations. A hash stored with fewer iterations costs the same work to check, whether or not the password matches. It is replaced at the account's next correct password. A pending second-factor ceremony or SSO email link made against the previous hash ends with it.

A new password, including the bootstrap administrator's, needs `KEEN_PASSWORD_MIN_LENGTH` characters:

- 15 by default, the length NIST SP 800-63B-4 asks of a password that can be an account's only factor,
- as few as eight only with `KEEN_MFA_POLICY=all`.

It may hold any characters, up to the 1,024 the sign-in form accepts. It is refused when it:

- repeats a few characters,
- follows a keyboard or counting sequence,
- is a commonly used password, with or without digits and punctuation around it, or
- contains the account's username.

The built-in list is short. A long passphrase and a second factor remain the protection against a password breached elsewhere.

### Usernames

A blank username is refused before any work.

Usernames are compared for throttling after compatibility normalisation, case folding, removing invisible characters and collapsing spaces. Every such spelling of a name shares one throttle.

A new account's username holds no control, format or line-break character (a directory name holding one is given a generated name). An account whose username compares equal to an existing account's is not created. The names these limits are keyed by therefore stay distinct.

An installation may hold local accounts that already share a compared name, from before that rule. Each is keyed with its own account when its username is typed exactly. Neither holder is then recognised for the other, and a correct sign-in to one leaves the other's count in place. Other spellings of the name share the compared name's key and sign in to neither.

### Sign-in policy

Password sign-in follows one policy, shared with OSPMAE. It is built on the OWASP device-cookie protocol and NIST SP 800-63B-4 section 3.2.2: no more than 100 consecutive failures, waits that grow towards that limit, and signals that keep the account holder signing in.

**Recognised browsers.** A browser that has given an account's correct password holds a device cookie for that account.

- It is HttpOnly, Secure and `SameSite=Strict`, named `__Host-keen_device` where cookies are Secure and no cookie domain is set.
- It is valid for 90 days and replaced at each correct password. Valkey holds only its SHA-256 digest, and an account keeps its 20 newest.
- Its attempts for that username and sign-in method skip the per-address allowance and the account's throttle. They draw on their own allowance: five wrong passwords in a row end its recognition.
- Each attempt is counted before its password is checked, so attempts sent together share the five. An attempt beyond them is treated as any other browser's.

**Other browsers** draw on a per-address allowance and on the account's throttle.

- The per-address allowance is `KEEN_LOGIN_RATE_LIMIT_PER_IP` in `KEEN_LOGIN_RATE_LIMIT_WINDOW_SECONDS` (30 in five minutes by default), counting an IPv6 /64 network as one address.
- The first five consecutive failures are free. Each later attempt opens a wait of 30 seconds before the next attempt is heard, doubling with each further failure up to an hour.
- After 100 consecutive failures, other browsers are refused until a correct password from a recognised browser, or an administrator's password reset.
- Failures are forgotten 30 days after the last one.
- The throttle is keyed by a digest of the sign-in method and the compared username, whether or not an account has it. Its answers therefore do not show which accounts exist. A local account and a directory account of one name each have their own count and their own recognised browsers.

**Refusals.** A held attempt is answered 429 with a `Retry-After`, and never reaches password verification.

**LDAP directories.**

- Each password tried against a directory entry, from a browser not recognised for the account linked to that entry, also draws on a throttle of the same shape for that entry. The spellings a directory treats as one name share it. A browser recognised for one entry is not recognised for another that the application compares as the same name. A held entry is answered as a wrong password.
- Where `KEEN_LDAP_GROUP_FILTER` requires a directory group, the service account reads membership before the user's password is sent. Someone outside the groups is answered as a wrong password, draws on no entry throttle, and has no account created. A group search the directory cannot answer makes directory sign-in unavailable.
- A directory password travels as the bytes typed, without preparation by the LDAP library. The directory judges every password, and none is refused before it.
- A sign-in bind refused for the entry's own state (a locked, expired, disabled or password-less account) is answered as a wrong password and its code logged. This covers result codes 19, 32, 48, 50 and 53 as well as 49. Any other failure makes directory sign-in unavailable.

**Recovery.**

- A correct password ends the account's count.
- A password change or an administrator's reset ends every browser's recognition for the account. A reset also clears the account's throttle.
- A sign-in issues its session, or starts its second-factor ceremony, only while the account still has the password and versions its password check read. A password change, reset, second-factor change, ending of sessions or deactivation that commits while the password is being checked ends that sign-in too.

### Accepted risk

Someone who knows a username can make sign-in from browsers that have never signed in to that account wait up to an hour between attempts. After 100 consecutive failures they can refuse those browsers until recovery. The account holder's recognised browsers keep signing in throughout, and an administrator can reset the password.

An attacker without a device cookie gets at most 100 consecutive password guesses per account. One holding a stolen device cookie gets five more before it lapses. A correct password ends the count, and also restarts that budget.

Keen accepts both. Reports that sign-in from a new browser can be delayed by someone else's failures, or that the stated guess budget exists, describe this policy. Multi-factor authentication covers a guessed password.

### Other limits

Every per-address limit counts an IPv6 /64 network as one address. This covers sign-in, password changes, starting second-factor management, SSO starts, webhooks, agent credential failures, agent enrolment and the request audit trail.

- Each sign-in attempt within the throttle is audited with its method and outcome, including a right password whose second factor cannot start. A refused attempt names the account only when its username matches one.
- Current-password confirmation for password changes is limited per address and per account (`KEEN_PASSWORD_CHANGE_RATE_LIMIT_PER_ACCOUNT`).
- Sign-in throttling and the other authentication rate limits fail closed when Valkey is unavailable.
- Local password and MFA changes invalidate local and LDAP sessions through the account's security version.

## Second factors

Local and LDAP login support TOTP, WebAuthn security keys and passkeys, and recovery codes. A pending MFA ceremony has its own short-lived credential, which grants access only to that ceremony.

**Wrong codes.** Wrong TOTP and recovery codes are counted per account, across sign-ins.

- The fifth within an hour ends the ceremony. The account then accepts no code for an hour, and its owner is emailed.
- The owner is also emailed whenever a recovery code is used.
- A failed security-key assertion consumes its own challenge and does not count towards that limit. A security key still completes sign-in while codes are refused.

**Step allowances.** Each step of a ceremony counts against the account's own allowance, 15 in any five minutes. Starting factor management, which checks the password, also counts against the address's allowance, and only once the account admits it. No account can therefore use up another's steps behind the same address.

**Managing factors.** Account security changes require reauthentication. An existing factor must be verified before managing enabled MFA.

- TOTP secrets are encrypted.
- Recovery codes are hashed and single-use.
- WebAuthn checks the expected origin, relying-party ID and challenge.

Keen uses WebAuthn as a second factor alongside a password. Hardware authenticators may rely on user presence, without a PIN or biometric check.

Keen's local MFA policy applies to local and LDAP authentication. When using SSO, configure equivalent MFA at the identity provider. When using trusted remote-user authentication, configure it at the authenticating proxy. Those are separate authentication authorities.

## Single sign-on and account linking

### OIDC

- Signatures are validated using the configured asymmetric algorithm policy. Identity-token claims, issuer, audience and nonce are checked.
- The configured client ID is the only trusted audience. Tokens naming additional audiences are rejected.
- Identity-provider HTTP responses are limited to 1 MiB and a 20-second request budget, with redirects and compression disabled.
- Login state is expiring, single-use and bound to the initiating browser. Exchanges use PKCE.
- A provider's signing keys are kept for an hour. A token naming a key the kept set lacks (as after a key rotation) has the set read again, at most once a minute per provider.

Each provider's redirect URI is configured explicitly and must be on `KEEN_PUBLIC_BASE_URL`. Keen never derives a callback address from the request. GitHub sign-in uses its configured OAuth endpoints.

### Linking

Automatic linking to an existing account requires both Keen mailbox verification and provider verification of the email address.

A provider's allowed email domains apply to every sign-in, including identities linked earlier. The provider's current verified email must be in one of them.

**Adding and removing addresses.**

- Users add a linking address from a recently authenticated session, and confirm it with the single-use link mailed to it. They must do so within 30 minutes, while signed in to the same account, and before its password or second factors change.
- Removing an address also needs a recently authenticated session.
- A request to verify an address gets the same answer whether or not another account uses it. Only a free address is sent a link, through the security-email outbox.

**Linked identities.**

- The account holder is emailed whenever an identity is linked.
- They see linked identities beside the addresses, and can remove any that is not the account's only way to sign in.
- Removing one also removes the address it was linked through, and ends every session of the account.
- An operator's MFA reset of an account that can sign in without SSO removes its identities and addresses as well.

## Trusted remote-user authentication

Trusted remote-user authentication is an explicit deployment option. The authenticating proxy must remove client-supplied identity headers, inject its own verified identity, and be the only route to the API.

Keen accepts a single identity header only from a direct peer in `KEEN_REMOTE_USER_TRUSTED_CIDRS`, checked on every request. That list has no default, and Keen does not start in this mode without it.

It is separate from `KEEN_SECURITY_TRUSTED_PROXY_CIDRS`, the hops trusted to forward client addresses. That list's Compose default includes the network gateway, through which every process on the Docker host connects. A hop trusted for addresses names no account.

Where the supplied nginx is the listed peer, its forwarded identity headers are trusted. nginx blanks the default `REMOTE_USER` header. An installation that names another header (`KEEN_REMOTE_USER_HEADER_NAME`) relies on its authenticating proxy removing client-supplied copies of that header on every route, since nginx passes it on.

The supplied server disables Uvicorn proxy-header rewriting, so the peer stays the actual socket peer. Custom ASGI launches must also disable that rewriting. Native OIDC takes precedence over remote-user headers.

## Client addresses

Audit records, sign-in rate limits and agent enrolment network restrictions use the client address. It follows `X-Forwarded-For` (every field line, in order) back from the socket peer, only while each hop is in `KEEN_SECURITY_TRUSTED_PROXY_CIDRS`. Entries beyond the first untrusted or unparseable hop cannot change the recorded address.

The supplied Compose file pins its network. While the setting is unset or empty there, it trusts the keen-ui container and the network gateway, where connections to the host's published port arrive. Anything running on the Docker host can therefore supply forwarded addresses. Deployments without Compose set it to their own proxies.

While the API's own setting is empty, every client behind a proxy shares the proxy's address for these purposes and for per-address rate limits. One client's failed sign-ins can then block everyone's. The API logs a warning, once per process, when a peer on a private address sends `X-Forwarded-For`.
