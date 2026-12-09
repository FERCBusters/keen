"""Anomalies: changes in a source's rhythm, held for a person to review.

Detection watches each source's hourly event counts and opens an anomaly when
a source spikes, goes quiet or its collection keeps failing, adding other
sources whose change starts at about the same time. An anomaly records each
source's part (its kind, its hours, the events seen and usually seen), how a
reviewer settled it (dismissed as a false positive or as expected, or made
into a story or an incident) and who settled it.

Each source's watch holds its sensitivity, an optional mute and the last hour
detection judged. The inbox gains two kinds: an anomaly opened, and sources
that do not usually move together joined one.

anomaly.read reads anomalies; anomaly.manage reads, settles and tunes them,
and its holders are told when one opens. The Internal auditors starting group,
which reaches every permission, gains anomaly.manage, and the External
auditors group, which reads every record, gains anomaly.read, each while its
description is still the one earlier migrations left.

Revision ID: 0071_anomalies
Revises: 0070_incident_attachments
"""

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0071_anomalies"
down_revision = "0070_incident_attachments"
branch_labels = None
depends_on = None

PERMISSIONS = (
    (
        "anomaly.read",
        "View anomalies: the sources whose rhythm changed, when, and the events "
        "seen and usually seen.",
    ),
    (
        "anomaly.manage",
        "View and settle anomalies (dismiss them, or make them into a story or "
        "an incident), tune each source's watch, and be told when one opens.",
    ),
)
# The inbox kinds that tell people about anomalies, and the kinds before them.
INBOX_KINDS = ("anomaly_opened", "anomaly_correlated")
EARLIER_KINDS = "'audit_started','quiz_round','meeting_minutes','measure_outside'"
# Each starting group gains a permission while its description is the one the
# earlier migrations left, and takes a description that names it.
ADDITIONS = {
    "Internal auditors": ("anomaly.manage",),
    "External auditors": ("anomaly.read",),
}
DESCRIPTIONS = {
    "Internal auditors": (
        "Manage the ISMS, risks and PESTLE(E); read evidence; raise and delete "
        "incidents and comments; manage every audit, story and quiz. No "
        "administrator rights.",
        "Manage the ISMS, risks and PESTLE(E); read evidence; raise and delete "
        "incidents and comments; manage every audit, story, quiz and anomaly. No "
        "administrator rights.",
    ),
    "External auditors": (
        "Create and run their own audits; read evidence, ISMS records, risks, "
        "PESTLE(E), stories, incidents and anonymised quiz results; comment on the "
        "records they read. Change no record.",
        "Create and run their own audits; read evidence, ISMS records, risks, "
        "PESTLE(E), stories, incidents, anomalies and anonymised quiz results; "
        "comment on the records they read. Change no record.",
    ),
}


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _refresh_members(bind, group_id):
    bind.execute(
        sa.text(
            "UPDATE users SET authz_version = authz_version + 1 WHERE id IN "
            "(SELECT user_id FROM user_groups WHERE group_id = :id)"
        ),
        {"id": group_id},
    )


def _refresh_holders(bind, code):
    """Holders of ``code``, directly or through a group, reread their access."""
    bind.execute(
        sa.text("""
        UPDATE users SET authz_version = authz_version + 1
        WHERE id IN (
            SELECT up.user_id FROM user_permissions up
            JOIN permissions p ON p.id = up.permission_id WHERE p.code = :code
            UNION
            SELECT ug.user_id FROM user_groups ug
            JOIN group_permissions gp ON gp.group_id = ug.group_id
            JOIN permissions p ON p.id = gp.permission_id WHERE p.code = :code
        )
    """),
        {"code": code},
    )


def _group(bind, name, description):
    return bind.execute(
        sa.text("SELECT id FROM groups WHERE name = :name AND description = :d"),
        {"name": name, "d": description},
    ).scalar()


def _create_tables():
    op.execute("""
        CREATE TABLE anomaly_watches (
            source varchar(64) PRIMARY KEY,
            sensitivity varchar(8) NOT NULL DEFAULT 'normal',
            muted_until timestamp,
            evaluated_through timestamp,
            updated_at timestamp NOT NULL,
            updated_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            CONSTRAINT ck_anomaly_watches_sensitivity
                CHECK (sensitivity IN ('low','normal','high'))
        )
    """)
    op.execute("""
        CREATE TABLE anomalies (
            id uuid PRIMARY KEY,
            direction varchar(8) NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'open',
            started_at timestamp NOT NULL,
            ended_at timestamp,
            detected_at timestamp NOT NULL,
            updated_at timestamp NOT NULL,
            correlated boolean NOT NULL DEFAULT false,
            broad boolean NOT NULL DEFAULT false,
            dismissal varchar(16),
            note text NOT NULL DEFAULT '',
            decided_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            decided_at timestamp,
            story_id uuid REFERENCES stories(id) ON DELETE SET NULL,
            incident_id uuid REFERENCES incidents(id) ON DELETE SET NULL,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_anomalies_direction CHECK (direction IN ('spike','drop')),
            CONSTRAINT ck_anomalies_status
                CHECK (status IN ('open','dismissed','promoted')),
            CONSTRAINT ck_anomalies_dismissal CHECK (
                dismissal IS NULL OR dismissal IN ('false_positive','expected'))
        )
    """)
    for column in ("status", "detected_at", "story_id", "incident_id"):
        op.create_index(f"ix_anomalies_{column}", "anomalies", [column])
    op.execute("""
        CREATE TABLE anomaly_members (
            id uuid PRIMARY KEY,
            anomaly_id uuid NOT NULL REFERENCES anomalies(id) ON DELETE CASCADE,
            source varchar(64) NOT NULL,
            kind varchar(24) NOT NULL,
            started_at timestamp NOT NULL,
            ended_at timestamp,
            observed_events integer NOT NULL DEFAULT 0,
            expected_events double precision NOT NULL DEFAULT 0,
            score double precision NOT NULL DEFAULT 0,
            normal_hours integer NOT NULL DEFAULT 0,
            usually_together boolean NOT NULL DEFAULT false,
            CONSTRAINT ck_anomaly_members_kind
                CHECK (kind IN ('spike','quiet','collection_failing'))
        )
    """)
    op.create_index("ix_anomaly_members_anomaly_id", "anomaly_members", ["anomaly_id"])
    op.create_index(
        "ix_anomaly_members_source", "anomaly_members", ["source", "started_at"]
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_anomaly_members_continuing ON anomaly_members "
        "(source, (kind = 'spike')) WHERE ended_at IS NULL"
    )


def _inbox_kinds(kinds: str) -> None:
    op.drop_constraint("ck_inbox_items_kind", "inbox_items", type_="check")
    op.create_check_constraint(
        "ck_inbox_items_kind", "inbox_items", f"kind IN ({kinds})"
    )


def upgrade():
    bind = op.get_bind()
    _create_tables()
    _inbox_kinds(EARLIER_KINDS + "," + ",".join(f"'{kind}'" for kind in INBOX_KINDS))
    for code, description in PERMISSIONS:
        bind.execute(
            sa.text("""
            INSERT INTO permissions (id, code, description, created_at)
            SELECT :id, :code, :d, :now
            WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = :code)
        """),
            {"id": uuid.uuid4(), "code": code, "d": description, "now": _now()},
        )
    for name, codes in ADDITIONS.items():
        before, after = DESCRIPTIONS[name]
        group_id = _group(bind, name, before)
        if group_id is None:
            continue
        for code in codes:
            bind.execute(
                sa.text(
                    "INSERT INTO group_permissions (group_id, permission_id) "
                    "SELECT :id, p.id FROM permissions p WHERE p.code = :code "
                    "ON CONFLICT DO NOTHING"
                ),
                {"id": group_id, "code": code},
            )
        bind.execute(
            sa.text("UPDATE groups SET description = :d WHERE id = :id"),
            {"d": after, "id": group_id},
        )
        _refresh_members(bind, group_id)


def downgrade():
    bind = op.get_bind()
    for name in ADDITIONS:
        before, after = DESCRIPTIONS[name]
        group_id = _group(bind, name, after)
        if group_id is not None:
            bind.execute(
                sa.text("UPDATE groups SET description = :d WHERE id = :id"),
                {"d": before, "id": group_id},
            )
    for code, _ in PERMISSIONS:
        _refresh_holders(bind, code)
        bind.execute(
            sa.text("DELETE FROM permissions WHERE code = :code"), {"code": code}
        )
    # Notifications about anomalies go with them.
    bind.execute(
        sa.text("DELETE FROM inbox_items WHERE kind IN :kinds").bindparams(
            sa.bindparam("kinds", expanding=True)
        ),
        {"kinds": list(INBOX_KINDS)},
    )
    _inbox_kinds(EARLIER_KINDS)
    for table in ("anomaly_members", "anomalies", "anomaly_watches"):
        op.drop_table(table)
