from __future__ import annotations

from mosp.api.routes.account import router as account_router
from mosp.api.routes.auth import router as auth_router
from mosp.api.routes.features import router as features_router
from mosp.api.routes.mfa import router as mfa_router
from mosp.api.routes.sso_emails import router as sso_emails_router
from mosp.api.routing import Router

from .admin import router as admin_router
from .affected import router as affected_router
from .agents import router as agents_router
from .anomalies import router as anomalies_router
from .artifacts import router as artifacts_router
from .assurance import router as assurance_router
from .audits import router as audits_router
from .bookstack_sections import router as bookstack_sections_router
from .chat import router as chat_router
from .clauses import router as clauses_router
from .comments import router as comments_router
from .control_links import router as control_links_router
from .controls import router as controls_router
from .events import router as events_router
from .evidence_retention import router as evidence_retention_router
from .frameworks import router as frameworks_router
from .graph import router as graph_router
from .home import router as home_router
from .inbox import router as inbox_router
from .incidents import router as incidents_router
from .integrations import router as integrations_router
from .isms import router as isms_router
from .managed_configurations import router as managed_configurations_router
from .map import router as map_router
from .mcp import router as mcp_router
from .me import router as me_router
from .page_gate import router as page_gate_router
from .pestle import router as pestle_router
from .quizzes import router as quizzes_router
from .risk_register import router as risk_register_router
from .risks import router as risks_router
from .soa import router as soa_router
from .source_connections import router as source_connections_router
from .sources import router as sources_router
from .stats import router as stats_router
from .stories import router as stories_router
from .ueu import router as ueu_router
from .users import router as users_router
from .webhooks import router as webhooks_router

OPENAPI_TAGS = [
    {"name": "Auth", "description": "Authentication and session endpoints."},
    {
        "name": "Me",
        "description": "Current-user profile, password, and preference endpoints.",
    },
    {"name": "Users", "description": "User administration endpoints."},
    {"name": "Admin", "description": "Administrative and audit endpoints."},
    {"name": "Webhooks", "description": "Inbound webhook endpoints."},
    {"name": "Controls", "description": "Source controls and connector settings."},
    {"name": "Clauses", "description": "Framework clauses and control applicability."},
    {
        "name": "Frameworks",
        "description": "Compliance framework catalogue and metadata.",
    },
    {"name": "Events", "description": "Event and timeline endpoints."},
    {
        "name": "Comments",
        "description": "Discussion threads on records, and each person's comment notifications.",
    },
    {
        "name": "Risks",
        "description": "Risk register (simple and CIA risks), categories and risk mappings to controls and clauses.",
    },
    {
        "name": "PESTLE(E)",
        "description": "PESTLE(E) impact items and their relevance to clauses and controls.",
    },
    {
        "name": "Affected records",
        "description": "People, vendors and assets a risk or PESTLE(E) item can name as affected.",
    },
    {
        "name": "Artifacts",
        "description": "Artifact listing/detail/rendering endpoints.",
    },
    {
        "name": "Sources",
        "description": "Source registry and source metadata endpoints.",
    },
    {
        "name": "ISMS",
        "description": "ISMS objectives, documents, organisation chart, assets, meetings and Statement of Applicability.",
    },
    {
        "name": "Assurance",
        "description": "People, vendor and personnel assurance records.",
    },
    {
        "name": "Statement of Applicability",
        "description": "Read-only SoA summary across controls, clauses, risks, PESTLE(E) and ISMS.",
    },
    {
        "name": "Quizzes",
        "description": "Quizzes, their rounds, results and grading, and each person's own quizzes.",
    },
    {
        "name": "Stories",
        "description": "Curated sets of events, records and notes with a timeline and flow chart.",
    },
    {
        "name": "Incidents",
        "description": "Incidents: notes, people, status, and the events, stories "
        "and records each gathers.",
    },
    {"name": "Stats", "description": "Aggregate statistics and counts."},
    {
        "name": "UEU",
        "description": "Universal Evidence Utility event catalogues KEEN holds.",
    },
    {"name": "Graph", "description": "Graph/topology endpoints."},
    {
        "name": "Map",
        "description": "Records and the relationships between them, as one graph.",
    },
    {
        "name": "MCP",
        "description": "AI agent access over the Model Context Protocol: the MCP "
        "endpoint, its OAuth endpoints, consent and each person's connections.",
    },
    {
        "name": "Chat",
        "description": "Keen chat: each person's conversations with the "
        "configured language model, their uploads and change approvals.",
    },
]

router = Router()

# Keep URL paths stable by including subrouters with no prefix.
router.include_router(auth_router, tags=["Auth"])
router.include_router(audits_router, tags=["Audits"])
router.include_router(me_router, tags=["Me"])
router.include_router(page_gate_router, tags=["Auth"])
router.include_router(inbox_router, tags=["Me"])
router.include_router(users_router, tags=["Users"])
router.include_router(admin_router, tags=["Admin"])
router.include_router(webhooks_router, tags=["Webhooks"])
router.include_router(controls_router, tags=["Controls"])
router.include_router(control_links_router, tags=["Controls"])
router.include_router(clauses_router, tags=["Clauses"])
router.include_router(frameworks_router, tags=["Frameworks"])
router.include_router(managed_configurations_router, tags=["Admin"])
router.include_router(events_router, tags=["Events"])
router.include_router(comments_router, tags=["Comments"])
router.include_router(pestle_router, tags=["PESTLE(E)"])
router.include_router(affected_router, tags=["Affected records"])
router.include_router(isms_router, tags=["ISMS"])
router.include_router(assurance_router, tags=["Assurance"])
router.include_router(bookstack_sections_router, tags=["ISMS"])
router.include_router(risk_register_router, tags=["Risks"])
router.include_router(risks_router, tags=["Risks"])
router.include_router(artifacts_router, tags=["Artifacts"])
router.include_router(sources_router, tags=["Sources"])
router.include_router(soa_router, tags=["Statement of Applicability"])
router.include_router(stories_router, tags=["Stories"])
router.include_router(incidents_router, tags=["Incidents"])
router.include_router(anomalies_router, tags=["Anomalies"])
router.include_router(quizzes_router, tags=["Quizzes"])
router.include_router(stats_router, tags=["Stats"])
router.include_router(graph_router, tags=["Graph"])
router.include_router(map_router, tags=["Map"])
router.include_router(integrations_router, tags=["Admin"])
router.include_router(agents_router, tags=["Keen Agent"])
router.include_router(evidence_retention_router, tags=["Admin"])
router.include_router(mfa_router, tags=["Auth"])
router.include_router(home_router, tags=["Home"])
router.include_router(account_router, tags=["Me"])
router.include_router(sso_emails_router, tags=["Me"])
router.include_router(source_connections_router, tags=["Admin"])
router.include_router(features_router, tags=["Admin"])
router.include_router(ueu_router, tags=["UEU"])
router.include_router(mcp_router, tags=["MCP"])
router.include_router(chat_router, tags=["Chat"])
