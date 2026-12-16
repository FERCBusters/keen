"""Who may call each Keen API operation.

Every HTTP operation the API serves appears here, keyed by method and route
pattern. A new route fails the inventory test (test_access_policy_inventory.py)
until it is given a rule, so each endpoint gets an explicit decision about its
permissions, and test_route_access_enforcement.py sends every operation
through the assembled application to check that each rule is enforced.

Rules:

- PUBLIC: no session; the route authenticates its own credentials or ceremony
  (services/api/app/security/route_policy.py lists the same operations).
- SIGNED_IN: any active account.
- ADMIN: administrators only. No combination of permissions grants access.
- any_of(...): an administrator, or an account holding any one of the permissions.
- all_of(...): an administrator, or an account holding all of the permissions.
- either({...}, {...}): an administrator, or an account holding every
  permission of at least one set.

A permission that implies others (IMPLIED_PERMISSIONS, resolved the same way by
services/api/mosp/security/permissions.py) counts as each permission it implies,
so every rule also admits the sets that hold its permissions that way.

Administrators pass every rule except PUBLIC, which does not depend on accounts.
Ownership and object visibility add to these rules for some operations; see
OBJECT_RULES. The enforcement test covers the permission gate of those
operations, and other tests cover their object rules.
"""

from __future__ import annotations

from dataclasses import dataclass

PERMISSIONS = (
    "events.read",
    "risk.read",
    "risk.manage",
    "isms.read",
    "isms.manage",
    "pestle.read",
    "pestle.manage",
    "audits.read",
    "audits.manage",
    "audits.admin",
    "incident.read",
    "incident.manage",
    "incident.delete",
    "anomaly.read",
    "anomaly.manage",
    "comment.create",
    "comment.delete",
    "stories.read",
    "stories.manage",
    "stories.admin",
    "quiz.read",
    "quiz.manage",
    "chat.use",
)


# Whoever samples evidence into an audit reads the events and ISMS records audits
# examine.
IMPLIED_PERMISSIONS = {
    "audits.manage": frozenset({"events.read", "isms.read"}),
    "audits.admin": frozenset({"events.read", "isms.read"}),
}


@dataclass(frozen=True)
class Rule:
    kind: str  # public, signed-in, admin, permissions, outside
    alternatives: tuple = ()  # frozensets of permission codes


def any_of(*codes):
    return Rule("permissions", tuple(frozenset([code]) for code in codes))


def all_of(*codes):
    return Rule("permissions", (frozenset(codes),))


def either(*sets):
    return Rule("permissions", tuple(frozenset(s) for s in sets))


PUBLIC = Rule("public")
SIGNED_IN = Rule("signed-in")
ADMIN = Rule("admin")
# Served routes the API schema omits, such as the API documentation; checked by
# the inventory test.
OUTSIDE = Rule("outside")

# risk.read and risk.manage extend to the ISMS and PESTLE(E) registers
# (SECURITY.md); audits.admin and audits.manage include audit reads.
EVENTS_READ = any_of("events.read")
RISK_READ = any_of("risk.read", "risk.manage")
RISK_MANAGE = any_of("risk.manage")
ISMS_READ = any_of("isms.read", "isms.manage", "risk.read", "risk.manage")
ISMS_MANAGE = any_of("isms.manage", "risk.manage")
PESTLE_READ = any_of("pestle.read", "pestle.manage", "risk.read", "risk.manage")
PESTLE_MANAGE = any_of("pestle.manage", "risk.manage")
AUDITS_READ = any_of("audits.read", "audits.manage", "audits.admin")
AUDITS_MANAGE = any_of("audits.manage", "audits.admin")
AUDITS_ADMIN = any_of("audits.admin")
# stories.manage and stories.admin include story reads; see OBJECT_RULES for
# the ownership rule that limits stories.manage to its holder's own stories.
STORIES_READ = any_of("stories.read", "stories.manage", "stories.admin")
STORIES_MANAGE = any_of("stories.manage", "stories.admin")
# incident.manage includes incident reads; the people named on an incident read
# it without either permission (OBJECT_RULES), so its reads are SIGNED_IN.
INCIDENT_MANAGE = any_of("incident.manage")
INCIDENT_DELETE = either(
    {"incident.delete", "incident.read"}, {"incident.delete", "incident.manage"}
)
# anomaly.manage includes anomaly reads.
ANOMALY_READ = any_of("anomaly.read", "anomaly.manage")
ANOMALY_MANAGE = any_of("anomaly.manage")
# quiz.manage includes quiz reads; a person sits the quizzes assigned to them
# without either permission (OBJECT_RULES).
QUIZ_READ = any_of("quiz.read", "quiz.manage")
QUIZ_MANAGE = any_of("quiz.manage")
# Keen chat, while KEEN_CHAT_ENABLED is set; otherwise its routes answer 404.
CHAT = any_of("chat.use")

AFFECTED_RULE = (
    "Naming a person, vendor or asset as affected needs ISMS read access, and "
    "adding a person or vendor by name needs ISMS manage access; links the "
    "record already holds can stay without either."
)

# Additional object rules. The enforcement test's probe account owns nothing,
# so these operations are checked with their permission gate only.
OBJECT_RULES = {
    "GET /v1/map": (
        "Each node is a record the caller can read with its feature switched on, "
        "and a link joins two such records."
    ),
    "GET /v1/map/neighbours": "As the Map: the record and its neighbours are those the caller can read.",
    "GET /v1/risks/{risk_id}": "Members of the risk's owning organisation role can read it.",
    "POST /v1/risks": AFFECTED_RULE,
    "POST /v1/risks/import": AFFECTED_RULE,
    "PATCH /v1/risks/{risk_id}": AFFECTED_RULE,
    "POST /v1/pestle/items": AFFECTED_RULE,
    "PATCH /v1/pestle/items/{item_id}": AFFECTED_RULE,
    "PATCH /v1/isms/org-nodes/{node_id}": (
        "Changing members of a role that owns risks needs risk.manage, and of a "
        "role a quiz is assigned to, quiz.manage."
    ),
    "DELETE /v1/isms/org-nodes/{node_id}": (
        "Deleting a role that owns risks needs risk.manage, and a role a quiz is "
        "assigned to, quiz.manage."
    ),
    "POST /v1/isms/people": (
        "Placing a person in a role a quiz is assigned to needs quiz.manage."
    ),
    "PATCH /v1/isms/people/{person_id}": (
        "Moving a person into or out of a role a quiz is assigned to, or changing "
        "the account of someone who sits or is assigned quizzes, needs quiz.manage; "
        "changing the account of someone named as an audit attendee needs "
        "audits.admin."
    ),
    "DELETE /v1/isms/people/{person_id}": (
        "Deleting someone who sits quizzes needs quiz.manage, and someone named "
        "as an audit attendee, audits.admin."
    ),
    "GET /v1/audits/scope-coverage": (
        "ISMS documents and their counts appear only for ISMS readers."
    ),
    "POST /v1/audits": "Scoping ISMS documents needs ISMS read access.",
    "PUT /v1/audits/{audit_id}/scope": (
        "audits.manage can change the scope of audits its holder created; scoping "
        "ISMS documents needs ISMS read access."
    ),
    "PATCH /v1/audits/{audit_id}/evidence/{evidence_id}": (
        "audits.manage can edit samples in audits its holder created."
    ),
    "DELETE /v1/audits/{audit_id}/evidence/{evidence_id}": (
        "audits.manage can remove samples from audits its holder created."
    ),
    "POST /v1/audits/{audit_id}/attendees": (
        "audits.manage can add attendees to audits its holder created."
    ),
    "DELETE /v1/audits/{audit_id}/attendees/{attendee_id}": (
        "audits.manage can remove attendees from audits its holder created."
    ),
    "POST /v1/audits/{audit_id}/findings": (
        "audits.manage can record findings in audits its holder created."
    ),
    "PATCH /v1/audits/{audit_id}/findings/{finding_id}": (
        "audits.manage can edit findings in audits its holder created."
    ),
    "DELETE /v1/audits/{audit_id}/findings/{finding_id}": (
        "audits.manage can delete findings from audits its holder created."
    ),
    "POST /v1/audits/scheduled": "Scoping ISMS documents needs ISMS read access.",
    "PATCH /v1/audits/{audit_id}": "audits.manage can edit audits its holder created.",
    "POST /v1/audits/{audit_id}/report": "audits.manage can upload reports to audits its holder created.",
    "POST /v1/audits/{audit_id}/evidence": (
        "audits.manage can sample into audits its holder created; sampling an event "
        "needs events.read and sampling a record needs read access to it."
    ),
    "PATCH /v1/audits/scheduled/{audit_id}": (
        "audits.manage can edit templates its holder created; scoping ISMS "
        "documents needs ISMS read access."
    ),
    "DELETE /v1/comments/{thread_id}": (
        "The thread's record must be readable by the account; the check uses an "
        "event's thread, so events.read applies."
    ),
    "POST /v1/comments/{thread_id}/posts": (
        "The thread's author and the record's responders reply: administrators, "
        "the managers of the record's area and the people tied to the record (a "
        "risk's owners, a story's author). The check uses an event's thread, "
        "which administrators answer."
    ),
    "POST /v1/comments/entities/{entity_type}/{entity_id}": (
        "The record must be readable by the account, as on its own page; the check "
        "uses a risk, so risk.read applies."
    ),
    "GET /v1/comments/entities/{entity_type}/{entity_id}": "As above, for reading threads.",
    "POST /v1/comments/entities/{entity_type}/{entity_id}/mark-seen": "As above.",
    "GET /v1/comments": (
        "Lists the threads the account follows on records it can read: those it "
        "started or posted in, and those on records it responds to."
    ),
    "GET /v1/comments/summary": "As above, counted.",
    "GET /v1/isms/bookstack-sections/{section_id}/snapshot": (
        "Audit readers can also download snapshots sampled into an audit."
    ),
    "GET /v1/statement-of-applicability": "Risk and PESTLE(E) sections follow their read permissions.",
    "GET /v1/stats/summary": "Evidence totals need events.read.",
    "GET /v1/stories/{story_id}": (
        "Each item is shown only when the account can read the referenced record; "
        "other items appear as placeholders without the record's identifier."
    ),
    "GET /v1/stories/related/{kind}/{entity_id}": (
        "The referenced record must be readable by the account, as on its own page."
    ),
    "PATCH /v1/stories/{story_id}": "stories.manage can edit stories its holder created.",
    "DELETE /v1/stories/{story_id}": "stories.manage can delete stories its holder created.",
    "POST /v1/stories/{story_id}/items": (
        "stories.manage can add to stories its holder created; each item needs read "
        "access to the referenced event or record."
    ),
    "PATCH /v1/stories/{story_id}/items/{item_id}": "As above, for the story's own items.",
    "DELETE /v1/stories/{story_id}/items/{item_id}": "As above.",
    "PUT /v1/stories/{story_id}/layout": "As above; positions and links name the story's own items.",
    "GET /v1/incidents": (
        "incident.read and incident.manage list every incident; anyone else lists "
        "the incidents that name them."
    ),
    "GET /v1/incidents/related/{kind}/{entity_id}": (
        "Needs read access to the record; lists the incidents the caller can read."
    ),
    "GET /v1/incidents/{incident_id}": (
        "incident.read or incident.manage, or being named on the incident."
    ),
    "GET /v1/incidents/{incident_id}/changelog": "As reading the incident.",
    "GET /v1/incidents/{incident_id}/revisions": "As reading the incident.",
    "GET /v1/incidents/{incident_id}/revisions/{version}": "As reading the incident.",
    "PATCH /v1/incidents/{incident_id}": (
        "Each event, story or record linked needs read access to it."
    ),
    "POST /v1/incidents/{incident_id}/records": "As above.",
    "GET /v1/incidents/{incident_id}/attachments/{attachment_id}/download": (
        "As reading the incident; the file must be one of that incident's."
    ),
    "DELETE /v1/incidents/{incident_id}/attachments/{attachment_id}": (
        "The file must be one of that incident's."
    ),
    "POST /v1/anomalies/{anomaly_id}/promote": (
        "A story also needs stories.manage, an incident incident.manage; events "
        "are sampled into it only for an author who may read them."
    ),
    "PUT /v1/anomalies/watches": (
        "Only a source Keen holds events from, or already watches."
    ),
    "GET /v1/stats/controls": "Evidence counts need events.read.",
    "GET /v1/quizzes/{quiz_id}": "quiz.read sees the questions without their answers.",
    "GET /v1/quizzes/{quiz_id}/results": (
        "quiz.read sees rounds that have closed with every response marked and at "
        "least three completed, without names, answers or option choices."
    ),
    "PUT /v1/quizzes/{quiz_id}/answers/{answer_id}/grade": (
        "A quiz manager cannot grade their own answers."
    ),
    "POST /v1/me/quizzes/rounds/{round_id}/attempt": (
        "The round must be assigned to the account's linked People record."
    ),
    "GET /v1/me/quizzes/attempts/{attempt_id}": (
        "The attempt must belong to the account's linked People record; scores and "
        "answers appear only as the quiz allows."
    ),
    "PUT /v1/me/quizzes/attempts/{attempt_id}/pages/{page}": (
        "As above, while the attempt is in progress and its round is open."
    ),
    "POST /v1/me/quizzes/attempts/{attempt_id}/submit": "As above.",
    "GET /v1/controls/{control_id}/evidence/summary": (
        "Diary entries count only when the account can see them, as in the evidence list."
    ),
    "GET /v1/isms/meetings/{meeting_id}": (
        "An account recorded on the meeting, directly or through its linked People "
        "record, reads it without isms.read; linked documents then appear by title only."
    ),
    "POST /v1/me/inbox/{item_id}/read": "The notification must belong to the account.",
    "POST /v1/me/inbox/records/{record_type}/{record_id}/read": (
        "Marks only the account's own notifications about the record, and only those "
        "it can open; the answer is how many it marked."
    ),
    "DELETE /v1/me/mcp/grants/{grant_id}": "The connection must belong to the account.",
    "POST /v1/me/mcp/consent": (
        "Grants only scopes the account's own permissions cover, within those the "
        "client requested: read scopes, change scopes while KEEN_MCP_WRITE_ENABLED "
        "is set, and the mapping-rules scope for administrators."
    ),
    "GET /v1/me/inbox": (
        "Each notification is shown only while the account can open its record."
    ),
    **{
        key: (
            "The conversation must belong to the account; anyone else, an "
            "administrator included, receives 404 (administrators read every "
            "conversation through the admin review routes). A proposed change is made "
            "through MCP as the account, within its permissions."
        )
        for key in (
            "GET /v1/chat/conversations/{conversation_id}",
            "DELETE /v1/chat/conversations/{conversation_id}",
            "POST /v1/chat/conversations/{conversation_id}/messages",
            "POST /v1/chat/conversations/{conversation_id}/changes/{message_id}",
            "POST /v1/chat/conversations/{conversation_id}/uploads",
            "DELETE /v1/chat/conversations/{conversation_id}/uploads/{upload_id}",
        )
    },
}

OUTSIDE_SCHEMA = {
    "GET /openapi.json",
    "GET /docs",
    "GET /docs/oauth2-redirect",
    "GET /redoc",
    "GET /v1/openapi.json",
    "GET /v1/docs",
    "GET /v1/docs/oauth2-redirect",
    "GET /v1/redoc",
}

POLICY = {
    **{key: OUTSIDE for key in OUTSIDE_SCHEMA},
    # --- Public: credentials or ceremonies checked by the route itself ----------
    "GET /health": PUBLIC,
    "GET /v1/auth/methods": PUBLIC,
    "GET /v1/auth/logout": PUBLIC,
    "POST /v1/auth/logout": PUBLIC,
    "POST /v1/auth/login": PUBLIC,
    "GET /v1/auth/oidc/start": PUBLIC,
    "GET /v1/auth/oidc/callback": PUBLIC,
    "GET /v1/auth/oidc/logout": PUBLIC,
    "POST /v1/auth/oidc/logout": PUBLIC,
    "GET /v1/auth/sso/{provider_key}/start": PUBLIC,
    "GET /v1/auth/sso/{provider_key}/callback": PUBLIC,
    "POST /v1/auth/mfa/manage/start": PUBLIC,
    "POST /v1/auth/mfa/state": PUBLIC,
    "POST /v1/auth/mfa/verify-code": PUBLIC,
    "POST /v1/auth/mfa/totp/start": PUBLIC,
    "POST /v1/auth/mfa/totp/confirm": PUBLIC,
    "POST /v1/auth/mfa/webauthn/options": PUBLIC,
    "POST /v1/auth/mfa/webauthn/verify": PUBLIC,
    "POST /v1/auth/mfa/webauthn/register-options": PUBLIC,
    "POST /v1/auth/mfa/webauthn/register": PUBLIC,
    "POST /v1/auth/mfa/remove": PUBLIC,
    "POST /v1/auth/mfa/recovery/regenerate": PUBLIC,
    "POST /v1/auth/mfa/finish": PUBLIC,
    "POST /v1/auth/mfa/cancel": PUBLIC,
    "POST /v1/otlp/logs": PUBLIC,
    "POST /v1/agents/heartbeat": PUBLIC,
    "POST /v1/agents/enroll": PUBLIC,
    # Keen's public keys for agents: identity and signed encryption key.
    "GET /v1/agents/server-key": PUBLIC,
    "POST /v1/agents/renew": PUBLIC,
    "POST /v1/webhooks/{provider}/{event_type}": PUBLIC,
    "POST /v1/webhooks/connections/{connection_id}/{provider}/{event_type}": PUBLIC,
    "POST /v1/webhooks/isms/effectiveness-metrics/{metric_key}": PUBLIC,
    # AI agent access (MCP): OAuth discovery, the SDK's OAuth endpoints, which
    # check PKCE, codes and tokens themselves, and the MCP endpoint, which admits
    # only a current access token. Each answers 404 while MCP is off.
    "GET /.well-known/oauth-protected-resource/api/v1/mcp": PUBLIC,
    "GET /.well-known/oauth-authorization-server/api/v1/oauth": PUBLIC,
    "GET /v1/oauth/authorize": PUBLIC,
    "POST /v1/oauth/token": PUBLIC,
    "POST /v1/oauth/register": PUBLIC,
    "POST /v1/oauth/revoke": PUBLIC,
    "GET /v1/mcp": PUBLIC,
    "POST /v1/mcp": PUBLIC,
    "DELETE /v1/mcp": PUBLIC,
    # --- Session checks used by nginx before serving pages -------------------------
    "GET /v1/auth/check": SIGNED_IN,
    "GET /v1/auth/check-admin": ADMIN,
    "GET /v1/auth/page": SIGNED_IN,
    "GET /v1/auth/page-admin": ADMIN,
    # --- Administration ------------------------------------------------------------
    "GET /v1/admin/adapter-settings/{adapter}": ADMIN,
    "PUT /v1/admin/adapter-settings/{adapter}": ADMIN,
    "GET /v1/admin/agent-enrollment-profiles": ADMIN,
    "POST /v1/admin/agent-enrollment-profiles": ADMIN,
    "POST /v1/admin/agent-enrollment-profiles/{ident}/{action}": ADMIN,
    "GET /v1/admin/agents": ADMIN,
    "POST /v1/admin/agents": ADMIN,
    "PATCH /v1/admin/agents/{agent_id}": ADMIN,
    "POST /v1/admin/agents/{agent_id}/revoke": ADMIN,
    "POST /v1/admin/agents/{agent_id}/rotate": ADMIN,
    "PATCH /v1/admin/agents/{agent_id}/evidence": ADMIN,
    "GET /v1/admin/audit": ADMIN,
    "GET /v1/admin/bookstack/catalog": ADMIN,
    "PATCH /v1/admin/clauses/{clause_id}/controls": ADMIN,
    "PATCH /v1/admin/clauses/{clause_id}/evidence-urls": ADMIN,
    "PUT /v1/admin/clauses/{clause_id}/owners": ADMIN,
    "PATCH /v1/admin/clauses/{clause_id}/upstream-url": ADMIN,
    "POST /v1/admin/control-suggestions": ADMIN,
    "PATCH /v1/admin/controls/{control_id}/clauses": ADMIN,
    "PUT /v1/admin/controls/{control_id}/owners": ADMIN,
    "PATCH /v1/admin/controls/{control_id}/upstream-url": ADMIN,
    "POST /v1/admin/diary": ADMIN,
    "PATCH /v1/admin/diary/{event_id}": ADMIN,
    "GET /v1/admin/entity-changelog": ADMIN,
    "GET /v1/admin/evidence-connections/{key}/removal": ADMIN,
    "POST /v1/admin/evidence-connections/{key}/remove": ADMIN,
    "GET /v1/admin/evidence-definitions": ADMIN,
    "PUT /v1/admin/evidence-definitions/{rule_id}": ADMIN,
    "GET /v1/admin/evidence-event-samples": ADMIN,
    "GET /v1/admin/evidence-retention": ADMIN,
    "PUT /v1/admin/evidence-retention": ADMIN,
    "POST /v1/admin/evidence-retention/cancel": ADMIN,
    "POST /v1/admin/evidence-retention/preview": ADMIN,
    "POST /v1/admin/evidence-retention/preview-all": ADMIN,
    "POST /v1/admin/evidence-retention/purge": ADMIN,
    "POST /v1/admin/evidence-retention/retry-storage": ADMIN,
    "GET /v1/admin/framework-selection": ADMIN,
    "PUT /v1/admin/framework-selection": ADMIN,
    "GET /v1/admin/frameworks/{slug}/nodes": ADMIN,
    "DELETE /v1/admin/frameworks/{slug}/nodes/{kind}/{ref}": ADMIN,
    "PUT /v1/admin/frameworks/{slug}/nodes/{kind}/{ref}": ADMIN,
    "GET /v1/admin/groups": ADMIN,
    "POST /v1/admin/groups": ADMIN,
    "DELETE /v1/admin/groups/{group_id}": ADMIN,
    "GET /v1/admin/groups/{group_id}": ADMIN,
    "PATCH /v1/admin/groups/{group_id}": ADMIN,
    "PUT /v1/admin/groups/{group_id}/members": ADMIN,
    "PUT /v1/admin/groups/{group_id}/permissions": ADMIN,
    "POST /v1/admin/ingest/cloud/{provider}/run": ADMIN,
    "POST /v1/admin/ingest/{source}/run": ADMIN,
    "POST /v1/admin/ingest/loki/reset": ADMIN,
    "GET /v1/admin/ingest/status": ADMIN,
    "GET /v1/admin/integrations": ADMIN,
    "POST /v1/admin/integrations/collectors": ADMIN,
    "PUT /v1/admin/integrations/collectors/{key}": ADMIN,
    "GET /v1/admin/integrations/collectors/{key}/revisions": ADMIN,
    "POST /v1/admin/integrations/collectors/{key}/{action}": ADMIN,
    "POST /v1/admin/integrations/connections": ADMIN,
    "PUT /v1/admin/integrations/connections/{key}": ADMIN,
    "POST /v1/admin/integrations/preview-sample": ADMIN,
    "GET /v1/admin/integrations/runs/{key}": ADMIN,
    "GET /v1/admin/managed-configurations": ADMIN,
    "GET /v1/admin/managed-configurations/{name}": ADMIN,
    "PUT /v1/admin/managed-configurations/{name}": ADMIN,
    "GET /v1/admin/mapping-rules": ADMIN,
    "GET /v1/admin/mapping-rules/export.yaml": ADMIN,
    "GET /v1/admin/mapping-rules/insights": ADMIN,
    "POST /v1/admin/mapping-rules/preview": ADMIN,
    "DELETE /v1/admin/mapping-rules/{rule_id}": ADMIN,
    "PUT /v1/admin/mapping-rules/{rule_id}": ADMIN,
    "POST /v1/admin/mapping-rules/{rule_id}/backfill": ADMIN,
    "GET /v1/admin/mapping-rules/{rule_id}/revisions": ADMIN,
    "POST /v1/admin/mapping-rules/{rule_id}/revisions/{revision}/restore": ADMIN,
    "GET /v1/admin/features": ADMIN,
    "PUT /v1/admin/features": ADMIN,
    "GET /v1/admin/permissions": ADMIN,
    "POST /v1/admin/permissions": ADMIN,
    "POST /v1/admin/remap/run": ADMIN,
    "GET /v1/admin/rule-backfills": ADMIN,
    "GET /v1/admin/rule-backfills/{job_id}": ADMIN,
    "POST /v1/admin/rule-backfills/{job_id}/cancel": ADMIN,
    "GET /v1/admin/rule-suggestions": ADMIN,
    "GET /v1/admin/rule-suggestions/summary": ADMIN,
    "POST /v1/admin/rule-suggestions/refresh": ADMIN,
    "POST /v1/admin/rule-suggestions/{suggestion_id}/apply": ADMIN,
    "POST /v1/admin/rule-suggestions/{suggestion_id}/status": ADMIN,
    "GET /v1/admin/source-catalogue": ADMIN,
    "GET /v1/admin/source-connections": ADMIN,
    "POST /v1/admin/source-connections": ADMIN,
    "DELETE /v1/admin/source-connections/{key}": ADMIN,
    "PUT /v1/admin/source-connections/{key}": ADMIN,
    "POST /v1/admin/source-connections/{key}/run": ADMIN,
    "PUT /v1/admin/sources/{source}/ingestion-state": ADMIN,
    "GET /v1/users": ADMIN,
    "POST /v1/users": ADMIN,
    "DELETE /v1/users/{user_id}": ADMIN,
    "PATCH /v1/users/{user_id}": ADMIN,
    "GET /v1/users/{user_id}/access": ADMIN,
    "PUT /v1/users/{user_id}/access": ADMIN,
    "POST /v1/users/{user_id}/password": ADMIN,
    # --- Audits --------------------------------------------------------------------
    "GET /v1/audits": AUDITS_READ,
    "POST /v1/audits": AUDITS_MANAGE,
    "GET /v1/audits/by-event/{event_id}": either(
        {"audits.read", "events.read"},
        {"audits.manage", "events.read"},
        {"audits.admin", "events.read"},
    ),
    "GET /v1/audits/scheduled": AUDITS_READ,
    "POST /v1/audits/scheduled": AUDITS_MANAGE,
    "DELETE /v1/audits/scheduled/{audit_id}": AUDITS_ADMIN,
    "PATCH /v1/audits/scheduled/{audit_id}": AUDITS_ADMIN,
    "GET /v1/audits/scope-coverage": AUDITS_READ,
    "GET /v1/audits/users": AUDITS_MANAGE,
    "DELETE /v1/audits/{audit_id}": AUDITS_ADMIN,
    "GET /v1/audits/{audit_id}": AUDITS_READ,
    "PATCH /v1/audits/{audit_id}": AUDITS_ADMIN,
    "POST /v1/audits/{audit_id}/attendees": AUDITS_ADMIN,
    "DELETE /v1/audits/{audit_id}/attendees/{attendee_id}": AUDITS_ADMIN,
    "POST /v1/audits/{audit_id}/evidence": all_of("audits.admin", "events.read"),
    "DELETE /v1/audits/{audit_id}/evidence/{evidence_id}": AUDITS_ADMIN,
    "PATCH /v1/audits/{audit_id}/evidence/{evidence_id}": AUDITS_ADMIN,
    "POST /v1/audits/{audit_id}/findings": AUDITS_ADMIN,
    "DELETE /v1/audits/{audit_id}/findings/{finding_id}": AUDITS_ADMIN,
    "PATCH /v1/audits/{audit_id}/findings/{finding_id}": AUDITS_ADMIN,
    "GET /v1/audits/{audit_id}/report": AUDITS_READ,
    "POST /v1/audits/{audit_id}/report": AUDITS_ADMIN,
    "PUT /v1/audits/{audit_id}/scope": AUDITS_ADMIN,
    "GET /v1/audits/{audit_id}/scope-map": AUDITS_READ,
    # --- Events and evidence -------------------------------------------------------
    "GET /v1/events": EVENTS_READ,
    "GET /v1/events/export": EVENTS_READ,
    "GET /v1/events/facets": EVENTS_READ,
    "GET /v1/events/{event_id}": EVENTS_READ,
    "GET /v1/events/{event_id}/control-suggestions": EVENTS_READ,
    # --- Frameworks, controls and other reads --------------------------------------
    "GET /v1/artifacts/{artifact_id}/download": EVENTS_READ,
    "GET /v1/artifacts/{artifact_id}/preview": EVENTS_READ,
    "GET /v1/charts/event_volume_timeseries": EVENTS_READ,
    "GET /v1/ueu/catalogues": SIGNED_IN,
    "GET /v1/ueu/catalogues/{catalogue_id}/{version}": SIGNED_IN,
    "GET /v1/clauses": SIGNED_IN,
    "GET /v1/clauses/{clause_id}/changelog": SIGNED_IN,
    "GET /v1/clauses/{clause_id}/controls": SIGNED_IN,
    "GET /v1/clauses/{clause_id}/isms": ISMS_READ,
    "GET /v1/clauses/{clause_id}/pestle": PESTLE_READ,
    "GET /v1/clauses/{clause_id}/risks": RISK_READ,
    "GET /v1/controls/{control_id}/pestle": PESTLE_READ,
    "GET /v1/controls": SIGNED_IN,
    "GET /v1/controls/{control_id}": SIGNED_IN,
    "GET /v1/controls/{control_id}/changelog": SIGNED_IN,
    "GET /v1/controls/{control_id}/effectiveness-measures": ISMS_READ,
    "GET /v1/controls/{control_id}/evidence/summary": EVENTS_READ,
    "GET /v1/controls/{control_id}/isms": ISMS_READ,
    "GET /v1/isms/control-requirements": ISMS_READ,
    "GET /v1/controls/{control_id}/risks": RISK_READ,
    "GET /v1/controls/{target_id}/cross-framework": SIGNED_IN,
    "POST /v1/controls/{target_id}/cross-framework": ADMIN,
    "DELETE /v1/controls/{target_id}/cross-framework/{link_id}": ADMIN,
    "GET /v1/frameworks": SIGNED_IN,
    "POST /v1/frameworks": ADMIN,
    "GET /v1/graph/clause_control": SIGNED_IN,
    "GET /v1/graph/clause_source": EVENTS_READ,
    "GET /v1/graph/control_source": EVENTS_READ,
    "GET /v1/graph/risk_control": RISK_READ,
    "GET /v1/map": SIGNED_IN,
    "GET /v1/map/neighbours": SIGNED_IN,
    "GET /v1/home": SIGNED_IN,
    "GET /v1/sources": EVENTS_READ,
    "GET /v1/sources/meta": EVENTS_READ,
    "GET /v1/sources/{source_name}/effectiveness-measures": ISMS_READ,
    "GET /v1/sources/{source_name}/insights": EVENTS_READ,
    "GET /v1/statement-of-applicability": SIGNED_IN,
    "GET /v1/stats/controls": SIGNED_IN,
    "GET /v1/stories": STORIES_READ,
    "POST /v1/stories": STORIES_MANAGE,
    "GET /v1/stories/choices/{kind}": STORIES_MANAGE,
    "GET /v1/stories/related/{kind}/{entity_id}": STORIES_READ,
    "GET /v1/stories/{story_id}": STORIES_READ,
    "PATCH /v1/stories/{story_id}": STORIES_MANAGE,
    "DELETE /v1/stories/{story_id}": STORIES_MANAGE,
    "GET /v1/stories/{story_id}/changelog": STORIES_READ,
    "POST /v1/stories/{story_id}/items": STORIES_MANAGE,
    "PATCH /v1/stories/{story_id}/items/{item_id}": STORIES_MANAGE,
    "DELETE /v1/stories/{story_id}/items/{item_id}": STORIES_MANAGE,
    "PUT /v1/stories/{story_id}/layout": STORIES_MANAGE,
    "GET /v1/incidents": SIGNED_IN,
    "POST /v1/incidents": INCIDENT_MANAGE,
    "GET /v1/incidents/meta": INCIDENT_MANAGE,
    "GET /v1/incidents/choices/{kind}": INCIDENT_MANAGE,
    "GET /v1/incidents/related/{kind}/{entity_id}": SIGNED_IN,
    "GET /v1/incidents/{incident_id}": SIGNED_IN,
    "PATCH /v1/incidents/{incident_id}": INCIDENT_MANAGE,
    "DELETE /v1/incidents/{incident_id}": INCIDENT_DELETE,
    "GET /v1/incidents/{incident_id}/changelog": SIGNED_IN,
    "GET /v1/incidents/{incident_id}/revisions": SIGNED_IN,
    "GET /v1/incidents/{incident_id}/revisions/{version}": SIGNED_IN,
    "POST /v1/incidents/{incident_id}/revisions/{version}/restore": INCIDENT_MANAGE,
    "POST /v1/incidents/{incident_id}/records": INCIDENT_MANAGE,
    "POST /v1/incidents/{incident_id}/attachments": INCIDENT_MANAGE,
    "GET /v1/incidents/{incident_id}/attachments/{attachment_id}/download": SIGNED_IN,
    "DELETE /v1/incidents/{incident_id}/attachments/{attachment_id}": INCIDENT_MANAGE,
    "GET /v1/anomalies": ANOMALY_READ,
    "GET /v1/anomalies/watches": ANOMALY_READ,
    "PUT /v1/anomalies/watches": ANOMALY_MANAGE,
    "POST /v1/anomalies/dismiss-ended": ANOMALY_MANAGE,
    "GET /v1/anomalies/{anomaly_id}": ANOMALY_READ,
    "GET /v1/anomalies/{anomaly_id}/changelog": ANOMALY_READ,
    "POST /v1/anomalies/{anomaly_id}/dismiss": ANOMALY_MANAGE,
    "POST /v1/anomalies/{anomaly_id}/reopen": ANOMALY_MANAGE,
    "POST /v1/anomalies/{anomaly_id}/promote": ANOMALY_MANAGE,
    "GET /v1/stats/summary": SIGNED_IN,
    # --- Quizzes -------------------------------------------------------------------
    "GET /v1/quizzes": QUIZ_READ,
    "POST /v1/quizzes": QUIZ_MANAGE,
    "GET /v1/quizzes/calendar": QUIZ_READ,
    "GET /v1/quizzes/assignees": QUIZ_MANAGE,
    "GET /v1/quizzes/{quiz_id}": QUIZ_READ,
    "PATCH /v1/quizzes/{quiz_id}": QUIZ_MANAGE,
    "DELETE /v1/quizzes/{quiz_id}": QUIZ_MANAGE,
    "PUT /v1/quizzes/{quiz_id}/questions": QUIZ_MANAGE,
    "PUT /v1/quizzes/{quiz_id}/audience": QUIZ_MANAGE,
    "POST /v1/quizzes/{quiz_id}/rounds": QUIZ_MANAGE,
    "PATCH /v1/quizzes/{quiz_id}/rounds/{round_id}": QUIZ_MANAGE,
    "DELETE /v1/quizzes/{quiz_id}/rounds/{round_id}": QUIZ_MANAGE,
    "GET /v1/quizzes/{quiz_id}/results": QUIZ_READ,
    "GET /v1/quizzes/{quiz_id}/attempts/{attempt_id}": QUIZ_MANAGE,
    "GET /v1/quizzes/{quiz_id}/grading": QUIZ_MANAGE,
    "PUT /v1/quizzes/{quiz_id}/answers/{answer_id}/grade": QUIZ_MANAGE,
    # --- ISMS ----------------------------------------------------------------------
    "GET /v1/isms/access-control-matrix": ISMS_READ,
    "POST /v1/isms/access-control-matrix": ISMS_MANAGE,
    "DELETE /v1/isms/access-control-matrix/{entry_id}": ISMS_MANAGE,
    "GET /v1/isms/access-control-matrix/{entry_id}": ISMS_READ,
    "PATCH /v1/isms/access-control-matrix/{entry_id}": ISMS_MANAGE,
    "GET /v1/isms/asset-categories": ISMS_READ,
    "POST /v1/isms/asset-categories": ISMS_MANAGE,
    "GET /v1/isms/asset-locations": ISMS_READ,
    "POST /v1/isms/asset-locations": ISMS_MANAGE,
    "DELETE /v1/isms/asset-locations/{location_id}": ISMS_MANAGE,
    "PATCH /v1/isms/asset-locations/{location_id}": ISMS_MANAGE,
    "POST /v1/isms/asset-subcategories": ISMS_MANAGE,
    "GET /v1/isms/assets": ISMS_READ,
    "POST /v1/isms/assets": ISMS_MANAGE,
    "DELETE /v1/isms/assets/{asset_id}": ISMS_MANAGE,
    "GET /v1/isms/assets/{asset_id}": ISMS_READ,
    "PATCH /v1/isms/assets/{asset_id}": ISMS_MANAGE,
    "DELETE /v1/isms/assets/{asset_id}/assignments/{person_id}": ISMS_MANAGE,
    "PUT /v1/isms/assets/{asset_id}/assignments/{person_id}": ISMS_MANAGE,
    "POST /v1/isms/assets/{asset_id}/attachments": ISMS_MANAGE,
    "DELETE /v1/isms/assets/{asset_id}/attachments/{attachment_id}": ISMS_MANAGE,
    "GET /v1/isms/assets/{asset_id}/attachments/{attachment_id}/download": ISMS_READ,
    "GET /v1/isms/assurance/meta": ISMS_READ,
    "GET /v1/isms/bookstack-catalog": ISMS_MANAGE,
    "GET /v1/isms/bookstack-sections": ISMS_READ,
    "POST /v1/isms/bookstack-sections": ISMS_MANAGE,
    "PATCH /v1/isms/bookstack-sections/{section_id}": ISMS_MANAGE,
    "GET /v1/isms/bookstack-sections/{section_id}/snapshot": any_of(
        "isms.read", "isms.manage"
    ),
    "GET /v1/isms/document-folders": ISMS_READ,
    "POST /v1/isms/document-folders": ISMS_MANAGE,
    "DELETE /v1/isms/document-folders/{folder_id}": ISMS_MANAGE,
    "PATCH /v1/isms/document-folders/{folder_id}": ISMS_MANAGE,
    "GET /v1/isms/documents": ISMS_READ,
    "POST /v1/isms/documents": ISMS_MANAGE,
    "DELETE /v1/isms/documents/{document_id}": ISMS_MANAGE,
    "GET /v1/isms/documents/{document_id}": ISMS_READ,
    "PATCH /v1/isms/documents/{document_id}": ISMS_MANAGE,
    "GET /v1/isms/documents/{document_id}/file": ISMS_READ,
    "POST /v1/isms/documents/{document_id}/file": ISMS_MANAGE,
    "GET /v1/isms/documents/{document_id}/revisions": ISMS_READ,
    "GET /v1/isms/documents/{document_id}/revisions/{version}": ISMS_READ,
    "POST /v1/isms/documents/{document_id}/revisions/{version}/restore": ISMS_MANAGE,
    "GET /v1/isms/documents/{document_id}/diagrams": ISMS_READ,
    "POST /v1/isms/documents/{document_id}/diagrams": ISMS_MANAGE,
    "GET /v1/isms/documents/{document_id}/diagrams/{diagram_id}": ISMS_READ,
    "DELETE /v1/isms/documents/{document_id}/diagrams/{diagram_id}": ISMS_MANAGE,
    "POST /v1/isms/documents/{document_id}/diagrams/{diagram_id}/refresh": ISMS_MANAGE,
    "GET /v1/isms/midena-diagrams": ISMS_MANAGE,
    "GET /v1/isms/effectiveness-measures": ISMS_READ,
    "POST /v1/isms/effectiveness-measures": ISMS_MANAGE,
    "DELETE /v1/isms/effectiveness-measures/{measure_id}": ISMS_MANAGE,
    "GET /v1/isms/effectiveness-measures/{measure_id}": ISMS_READ,
    "PATCH /v1/isms/effectiveness-measures/{measure_id}": ISMS_MANAGE,
    "GET /v1/isms/effectiveness-measures/{measure_id}/metrics": ISMS_READ,
    "POST /v1/isms/effectiveness-measures/{measure_id}/metrics": ISMS_MANAGE,
    "DELETE /v1/isms/effectiveness-measures/{measure_id}/submission-secret": ISMS_MANAGE,
    "POST /v1/isms/effectiveness-measures/{measure_id}/submission-secret": ISMS_MANAGE,
    "DELETE /v1/isms/effectiveness-metrics/{entry_id}": ISMS_MANAGE,
    "GET /v1/isms/effectiveness-metrics/{entry_id}": ISMS_READ,
    "PATCH /v1/isms/effectiveness-metrics/{entry_id}": ISMS_MANAGE,
    "GET /v1/isms/licenses": ISMS_READ,
    "POST /v1/isms/licenses": ISMS_MANAGE,
    "DELETE /v1/isms/licenses/{license_id}": ISMS_MANAGE,
    "GET /v1/isms/licenses/{license_id}": ISMS_READ,
    "PATCH /v1/isms/licenses/{license_id}": ISMS_MANAGE,
    "POST /v1/isms/licenses/{license_id}/attachments": ISMS_MANAGE,
    "DELETE /v1/isms/licenses/{license_id}/attachments/{attachment_id}": ISMS_MANAGE,
    "GET /v1/isms/licenses/{license_id}/attachments/{attachment_id}/download": (
        ISMS_READ
    ),
    "POST /v1/isms/licenses/{license_id}/code": ISMS_MANAGE,
    "GET /v1/isms/meetings": ISMS_READ,
    "POST /v1/isms/meetings": ISMS_MANAGE,
    "DELETE /v1/isms/meetings/{meeting_id}": ISMS_MANAGE,
    "GET /v1/isms/meetings/{meeting_id}": ISMS_READ,
    "PATCH /v1/isms/meetings/{meeting_id}": ISMS_MANAGE,
    "GET /v1/isms/meetings/{meeting_id}/revisions": ISMS_READ,
    "GET /v1/isms/meetings/{meeting_id}/revisions/{version}": ISMS_READ,
    "POST /v1/isms/meetings/{meeting_id}/revisions/{version}/restore": ISMS_MANAGE,
    "GET /v1/isms/meta": ISMS_READ,
    "GET /v1/isms/legal-register": ISMS_READ,
    "POST /v1/isms/legal-register": ISMS_MANAGE,
    "GET /v1/isms/legal-register/meta": ISMS_READ,
    "GET /v1/isms/legal-register/export.csv": ISMS_READ,
    "GET /v1/isms/legal-register/choices/{target_type}": ISMS_READ,
    "POST /v1/isms/legal-register/categories": ISMS_MANAGE,
    "PATCH /v1/isms/legal-register/categories/{category_id}": ISMS_MANAGE,
    "DELETE /v1/isms/legal-register/categories/{category_id}": ISMS_MANAGE,
    "GET /v1/isms/legal-register/{item_id}": ISMS_READ,
    "PATCH /v1/isms/legal-register/{item_id}": ISMS_MANAGE,
    "DELETE /v1/isms/legal-register/{item_id}": ISMS_MANAGE,
    "POST /v1/isms/legal-register/{item_id}/links": ISMS_MANAGE,
    "DELETE /v1/isms/legal-register/{item_id}/links/{target_type}/{target_id}": ISMS_MANAGE,
    "POST /v1/isms/legal-register/{item_id}/assessments": ISMS_MANAGE,
    "DELETE /v1/isms/legal-register/{item_id}/assessments/{assessment_id}": ISMS_MANAGE,
    "GET /v1/isms/swot": ISMS_READ,
    "POST /v1/isms/swot": ISMS_MANAGE,
    "POST /v1/isms/swot/import": ISMS_MANAGE,
    "GET /v1/isms/swot-choices/{target_type}": ISMS_READ,
    "GET /v1/isms/swot/{item_id}": ISMS_READ,
    "PATCH /v1/isms/swot/{item_id}": ISMS_MANAGE,
    "DELETE /v1/isms/swot/{item_id}": ISMS_MANAGE,
    "POST /v1/isms/swot/{item_id}/links": ISMS_MANAGE,
    "DELETE /v1/isms/swot/{item_id}/links/{target_type}/{target_id}": ISMS_MANAGE,
    "GET /v1/isms/objectives": ISMS_READ,
    "POST /v1/isms/objectives": ISMS_MANAGE,
    "DELETE /v1/isms/objectives/{objective_id}": ISMS_MANAGE,
    "GET /v1/isms/objectives/{objective_id}": ISMS_READ,
    "PATCH /v1/isms/objectives/{objective_id}": ISMS_MANAGE,
    "GET /v1/isms/org-nodes": ISMS_READ,
    "POST /v1/isms/org-nodes": ISMS_MANAGE,
    "DELETE /v1/isms/org-nodes/{node_id}": ISMS_MANAGE,
    "PATCH /v1/isms/org-nodes/{node_id}": ISMS_MANAGE,
    "GET /v1/isms/people": ISMS_READ,
    "GET /v1/isms/people/{person_id}": ISMS_READ,
    "GET /v1/isms/vendors/{vendor_id}": ISMS_READ,
    "GET /v1/isms/vendors/{vendor_id}/cloud-posture": Rule(
        "permissions", tuple(p | {"events.read"} for p in ISMS_READ.alternatives)
    ),
    "POST /v1/isms/vendors/{vendor_id}/cloud-posture/refresh": ADMIN,
    "POST /v1/isms/vendors/{vendor_id}/cloud-posture/risks": all_of(
        "events.read", "risk.manage"
    ),
    "GET /v1/isms/people/{person_id}/quizzes": Rule(
        "permissions", tuple(p | {"quiz.manage"} for p in ISMS_READ.alternatives)
    ),
    "GET /v1/isms/people/{person_id}/workstation-posture": Rule(
        "permissions", tuple(p | {"events.read"} for p in ISMS_READ.alternatives)
    ),
    "POST /v1/isms/people/{person_id}/workstation-posture/risks": all_of(
        "events.read", "risk.manage"
    ),
    "POST /v1/isms/people": ISMS_MANAGE,
    "DELETE /v1/isms/people/{person_id}": ISMS_MANAGE,
    "PATCH /v1/isms/people/{person_id}": ISMS_MANAGE,
    "POST /v1/isms/people/{person_id}/assurances": ISMS_MANAGE,
    "DELETE /v1/isms/people/{person_id}/assurances/{assurance_id}": ISMS_MANAGE,
    "PATCH /v1/isms/people/{person_id}/assurances/{assurance_id}": ISMS_MANAGE,
    "GET /v1/isms/summary": ISMS_READ,
    "GET /v1/isms/vendors": ISMS_READ,
    "POST /v1/isms/vendors": ISMS_MANAGE,
    "DELETE /v1/isms/vendors/{vendor_id}": ISMS_MANAGE,
    "PATCH /v1/isms/vendors/{vendor_id}": ISMS_MANAGE,
    "GET /v1/isms/{entity_type}/{entity_id}/changelog": ISMS_READ,
    # --- Who and what risks and PESTLE(E) items affect ---------------------------
    "GET /v1/affected/options": ISMS_READ,
    # --- PESTLE(E) -----------------------------------------------------------------
    "GET /v1/pestle/items": PESTLE_READ,
    "POST /v1/pestle/items": PESTLE_MANAGE,
    "DELETE /v1/pestle/items/{item_id}": PESTLE_MANAGE,
    "GET /v1/pestle/items/{item_id}": PESTLE_READ,
    "PATCH /v1/pestle/items/{item_id}": PESTLE_MANAGE,
    "GET /v1/pestle/items/{item_id}/changelog": PESTLE_READ,
    "GET /v1/pestle/items/{item_id}/clauses": PESTLE_READ,
    "PATCH /v1/pestle/items/{item_id}/clauses": PESTLE_MANAGE,
    "GET /v1/pestle/items/{item_id}/controls": PESTLE_READ,
    "PATCH /v1/pestle/items/{item_id}/controls": PESTLE_MANAGE,
    "GET /v1/pestle/meta": PESTLE_READ,
    "GET /v1/pestle/visualisations": PESTLE_READ,
    # --- Comments ------------------------------------------------------------------
    "GET /v1/comments": SIGNED_IN,
    "GET /v1/comments/summary": SIGNED_IN,
    "POST /v1/comments/mark-all-seen": SIGNED_IN,
    "GET /v1/comments/entities/{entity_type}/{entity_id}": RISK_READ,
    "POST /v1/comments/entities/{entity_type}/{entity_id}": either(
        {"comment.create", "risk.read"}, {"comment.create", "risk.manage"}
    ),
    "POST /v1/comments/entities/{entity_type}/{entity_id}/mark-seen": RISK_READ,
    "DELETE /v1/comments/{thread_id}": all_of("comment.delete", "events.read"),
    "POST /v1/comments/{thread_id}/posts": ADMIN,
    # --- Risks ---------------------------------------------------------------------
    "GET /v1/risks": RISK_READ,
    "POST /v1/risks": RISK_MANAGE,
    "POST /v1/risks/import": RISK_MANAGE,
    "GET /v1/risks/assets": RISK_READ,
    "GET /v1/risks/categories": RISK_READ,
    "GET /v1/risks/controls-without-risks": RISK_READ,
    "GET /v1/risks/library": RISK_READ,
    "POST /v1/risks/library": RISK_MANAGE,
    "DELETE /v1/risks/library/{item_id}": RISK_MANAGE,
    "POST /v1/risks/mitigator/analyse": RISK_MANAGE,
    "GET /v1/risks/register/export.csv": RISK_READ,
    "GET /v1/risks/register/heatmap": RISK_READ,
    "POST /v1/risks/register/import.csv": RISK_MANAGE,
    "PATCH /v1/risks/register/settings": RISK_MANAGE,
    "GET /v1/risks/users": RISK_MANAGE,
    "DELETE /v1/risks/{risk_id}": RISK_MANAGE,
    "GET /v1/risks/{risk_id}": RISK_READ,
    "PATCH /v1/risks/{risk_id}": RISK_MANAGE,
    "GET /v1/risks/{risk_id}/changelog": RISK_READ,
    "GET /v1/risks/{risk_id}/controls": RISK_READ,
    "PATCH /v1/risks/{risk_id}/register": RISK_MANAGE,
    # --- The signed-in user's own data ---------------------------------------------
    "GET /v1/me": SIGNED_IN,
    "GET /v1/me/audits": SIGNED_IN,
    "GET /v1/me/controls": SIGNED_IN,
    "GET /v1/me/inbox": SIGNED_IN,
    "POST /v1/me/inbox/read-all": SIGNED_IN,
    "GET /v1/me/inbox/summary": SIGNED_IN,
    "POST /v1/me/inbox/{item_id}/read": SIGNED_IN,
    "POST /v1/me/inbox/records/{record_type}/{record_id}/read": SIGNED_IN,
    "GET /v1/me/mcp": SIGNED_IN,
    "POST /v1/me/mcp/consent/view": SIGNED_IN,
    "POST /v1/me/mcp/consent": SIGNED_IN,
    "DELETE /v1/me/mcp/grants/{grant_id}": SIGNED_IN,
    # --- Keen chat: the account's own conversations ---------------------------------
    "GET /v1/chat/conversations": CHAT,
    "POST /v1/chat/conversations": CHAT,
    "GET /v1/chat/conversations/{conversation_id}": CHAT,
    "DELETE /v1/chat/conversations/{conversation_id}": CHAT,
    "POST /v1/chat/conversations/{conversation_id}/messages": CHAT,
    "POST /v1/chat/conversations/{conversation_id}/changes/{message_id}": CHAT,
    "POST /v1/chat/conversations/{conversation_id}/uploads": CHAT,
    "DELETE /v1/chat/conversations/{conversation_id}/uploads/{upload_id}": CHAT,
    "GET /v1/admin/chat-retention": ADMIN,
    "GET /v1/admin/chat/conversations": ADMIN,
    "GET /v1/admin/chat/conversations/{conversation_id}": ADMIN,
    "PUT /v1/admin/chat-retention": ADMIN,
    "GET /v1/me/isms-assets": SIGNED_IN,
    "GET /v1/me/isms-legal-items": SIGNED_IN,
    "GET /v1/me/isms-meetings": SIGNED_IN,
    "GET /v1/me/isms-objectives": SIGNED_IN,
    "GET /v1/me/isms-role": SIGNED_IN,
    "GET /v1/me/mfa": SIGNED_IN,
    "POST /v1/me/password": SIGNED_IN,
    "GET /v1/me/preferences": SIGNED_IN,
    "PATCH /v1/me/preferences": SIGNED_IN,
    "GET /v1/me/quizzes": SIGNED_IN,
    "POST /v1/me/quizzes/rounds/{round_id}/attempt": SIGNED_IN,
    "GET /v1/me/quizzes/attempts/{attempt_id}": SIGNED_IN,
    "PUT /v1/me/quizzes/attempts/{attempt_id}/pages/{page}": SIGNED_IN,
    "POST /v1/me/quizzes/attempts/{attempt_id}/submit": SIGNED_IN,
    "GET /v1/me/risks": SIGNED_IN,
    "GET /v1/me/saved-searches": SIGNED_IN,
    "POST /v1/me/saved-searches": SIGNED_IN,
    "DELETE /v1/me/saved-searches/{saved_search_id}": SIGNED_IN,
    "GET /v1/me/shell": SIGNED_IN,
    "GET /v1/me/sso-emails": SIGNED_IN,
    "POST /v1/me/sso-emails/confirm": SIGNED_IN,
    "POST /v1/me/sso-emails/remove": SIGNED_IN,
    "POST /v1/me/sso-emails/request": SIGNED_IN,
    "GET /v1/me/sso-identities": SIGNED_IN,
    "POST /v1/me/sso-identities/remove": SIGNED_IN,
}


def _with_implications(rule):
    """The rule with every permission set that holds an alternative through
    IMPLIED_PERMISSIONS, keeping only the smallest sets."""
    if rule.kind != "permissions":
        return rule
    found = list(dict.fromkeys(rule.alternatives))
    for alternative in found:  # variants join the list and are expanded in turn
        for holder, implied in IMPLIED_PERMISSIONS.items():
            covered = alternative & implied
            variant = (alternative - covered) | {holder}
            if covered and variant not in found:
                found.append(variant)
    smallest = tuple(a for a in found if not any(other < a for other in found))
    return Rule(rule.kind, smallest)


POLICY = {key: _with_implications(rule) for key, rule in POLICY.items()}


# Who reads each kind of record by permission, keyed as record_types names
# them. tests/test_record_disclosure.py holds every answer to this: a record
# of a kind its reader does not read appears nowhere, apart from the
# deliberate disclosures that test lists with their reasons.
ISMS_KINDS = (
    "person",
    "vendor",
    "asset",
    "license",
    "document",
    "objective",
    "meeting",
    "org_node",
    "swot",
    "legal_item",
    "effectiveness_measure",
    "effectiveness_metric",
    "access_control_matrix",
)
KIND_READERS = {
    kind: _with_implications(rule)
    for kind, rule in {
        **{kind: ISMS_READ for kind in ISMS_KINDS},
        "risk": RISK_READ,
        "pestle_item": PESTLE_READ,
        "event": EVENTS_READ,
        "story": STORIES_READ,
        "incident": any_of("incident.read", "incident.manage"),
        "audit": AUDITS_READ,
        "anomaly": ANOMALY_READ,
        "quiz": QUIZ_READ,
    }.items()
}
# An MCP connection reads with its scopes alone, each for its own domain:
# risk.read stands in for no ISMS or PESTLE(E) permission there (SECURITY.md).
CONNECTION_KIND_READERS = {
    **{kind: any_of("isms.read") for kind in ISMS_KINDS},
    "risk": any_of("risk.read"),
    "pestle_item": any_of("pestle.read"),
    "event": any_of("events.read"),
    "story": any_of("stories.read"),
    "incident": any_of("incident.read"),
}
# Being named on a record lets an account read that record without a
# permission (SECURITY.md), and nothing more: the kind it reads.
NAMED_READERS = {
    "risk owner": "risk",
    "member of a role that owns a risk": "risk",
    "meeting attendee": "meeting",
    "meeting attendee through a People record": "meeting",
    "audit attendee": "audit",
    "incident coordinator, expert or participant": "incident",
    "objective owner": "objective",
    "member of an asset's owning role": "asset",
    "legal item owner": "legal_item",
    "quiz participant": "quiz",
}


def kinds_read(codes, readers=None):
    """The kinds of record an account holding ``codes`` reads."""
    return frozenset(
        kind
        for kind, rule in (readers or KIND_READERS).items()
        if any(alternative <= frozenset(codes) for alternative in rule.alternatives)
    )
