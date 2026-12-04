"""Incidents: a working record for each incident, kept in Keen.

An incident had been an event's marker that an outside system was told of it
through a webhook. An incident is now Keen's own record: a title, a status
(new, in progress, pending review, waiting or resolved), rich-text notes, the
Keen accounts working on it as its coordinator, subject-matter experts and
others, the events and stories it gathers, the documents, assets and risks it
relates to, the controls and clauses of each framework it bears on, and links
to outside pages.

Each event marker becomes an incident with that event, its title, its text as
the notes, its author and its time; the markers' table goes.

incident.create becomes incident.manage, keeping its grants: it creates
incidents and edits any of them. incident.delete deletes them, and
incident.read reads them. The External auditors starting group, while it is
still the one earlier migrations left, reads incidents as it reads stories.
"""

import html
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0069_incidents"
down_revision = "0068_comments"
branch_labels = None
depends_on = None

STATUSES = "'new','in_progress','pending_review','waiting','resolved'"

# Old code, new code, new description, old description.
PERMISSIONS = (
    (
        "incident.create",
        "incident.manage",
        "Create incidents and edit any incident.",
        "Can create an external incident from an event when the incident webhook "
        "is configured.",
    ),
)
DELETE_DESCRIPTIONS = (
    "Delete incidents you can read.",
    "Delete event incident records",
)
READ = ("incident.read", "View incidents.")

# The starting group that gains incident.read.
GROUP = "External auditors"
ADDED = (READ[0],)
GROUP_BEFORE = (
    "Create and run their own audits; read evidence, ISMS records, risks, "
    "PESTLE(E), stories and anonymised quiz results; comment on the records "
    "they read. Change no record."
)
GROUP_AFTER = (
    "Create and run their own audits; read evidence, ISMS records, risks, "
    "PESTLE(E), stories, incidents and anonymised quiz results; comment on the "
    "records they read. Change no record."
)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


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


def _rename(bind, source, target, description):
    _refresh_holders(bind, source)
    params = {"source": source, "target": target, "d": description}
    existing = bind.execute(
        sa.text("SELECT id FROM permissions WHERE code = :target"), params
    ).scalar()
    if existing is None:
        bind.execute(
            sa.text(
                "UPDATE permissions SET code = :target, description = :d "
                "WHERE code = :source"
            ),
            params,
        )
        return
    # The installation already has the new code: its grants join it.
    for table, owner in (
        ("user_permissions", "user_id"),
        ("group_permissions", "group_id"),
    ):
        bind.execute(
            sa.text(f"""
            INSERT INTO {table} ({owner}, permission_id)
            SELECT g.{owner}, :target_id FROM {table} g
            JOIN permissions p ON p.id = g.permission_id
            WHERE p.code = :source
            ON CONFLICT DO NOTHING
        """),
            {**params, "target_id": existing},
        )
    bind.execute(sa.text("DELETE FROM permissions WHERE code = :source"), params)


def _describe(bind, code, description):
    bind.execute(
        sa.text("UPDATE permissions SET description = :d WHERE code = :code"),
        {"code": code, "d": description},
    )


def _add_permission(bind, code, description):
    bind.execute(
        sa.text("""
        INSERT INTO permissions (id, code, description, created_at)
        SELECT :id, :code, :d, :now
        WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = :code)
    """),
        {"id": uuid.uuid4(), "code": code, "d": description, "now": _now()},
    )


def _starting_group(bind, description):
    return bind.execute(
        sa.text("SELECT id FROM groups WHERE name = :name AND description = :d"),
        {"name": GROUP, "d": description},
    ).scalar()


def _refresh_members(bind, group_id):
    bind.execute(
        sa.text(
            "UPDATE users SET authz_version = authz_version + 1 WHERE id IN "
            "(SELECT user_id FROM user_groups WHERE group_id = :id)"
        ),
        {"id": group_id},
    )


def _create_tables():
    op.execute(f"""
        CREATE TABLE incidents (
            id uuid PRIMARY KEY,
            title varchar(256) NOT NULL,
            status varchar(24) NOT NULL DEFAULT 'new',
            notes text NOT NULL DEFAULT '',
            version integer NOT NULL DEFAULT 1,
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamp NOT NULL,
            updated_at timestamp NOT NULL,
            CONSTRAINT ck_incidents_status CHECK (status IN ({STATUSES}))
        )
    """)
    for column in ("status", "updated_at", "created_by_user_id"):
        op.create_index(f"ix_incidents_{column}", "incidents", [column])
    op.execute("""
        CREATE TABLE incident_people (
            incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role varchar(16) NOT NULL,
            PRIMARY KEY (incident_id, user_id),
            CONSTRAINT ck_incident_people_role
                CHECK (role IN ('coordinator','sme','other'))
        )
    """)
    op.create_index("ix_incident_people_user_id", "incident_people", ["user_id"])
    op.create_index(
        "uq_incident_people_coordinator",
        "incident_people",
        ["incident_id"],
        unique=True,
        postgresql_where=sa.text("role = 'coordinator'"),
    )
    for table, column, parent in (
        ("incident_events", "event_id", "events"),
        ("incident_stories", "story_id", "stories"),
    ):
        op.execute(f"""
            CREATE TABLE {table} (
                incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
                {column} uuid NOT NULL REFERENCES {parent}(id) ON DELETE CASCADE,
                PRIMARY KEY (incident_id, {column})
            )
        """)
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.execute("""
        CREATE TABLE incident_links (
            incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            target_type varchar(24) NOT NULL,
            target_id uuid NOT NULL,
            PRIMARY KEY (incident_id, target_type, target_id),
            CONSTRAINT ck_incident_link_type
                CHECK (target_type IN ('document','asset','risk'))
        )
    """)
    op.create_index(
        "ix_incident_link_target", "incident_links", ["target_type", "target_id"]
    )
    for table, column, parent in (
        ("incident_control_links", "control_item_id", "control_items"),
        ("incident_clause_links", "clause_id", "framework_clauses"),
    ):
        op.execute(f"""
            CREATE TABLE {table} (
                incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
                {column} uuid NOT NULL REFERENCES {parent}(id) ON DELETE CASCADE,
                framework_slug varchar(64) NOT NULL,
                PRIMARY KEY (incident_id, {column})
            )
        """)
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.execute("""
        CREATE TABLE incident_urls (
            id uuid PRIMARY KEY,
            incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            title varchar(256) NOT NULL DEFAULT '',
            url varchar(2048) NOT NULL,
            position integer NOT NULL DEFAULT 0
        )
    """)
    op.create_index("ix_incident_urls_incident_id", "incident_urls", ["incident_id"])


def _notes(text):
    """An event marker's plain text as the notes' paragraphs."""
    paragraphs = [part.strip() for part in (text or "").split("\n\n")]
    return "".join(
        f"<p>{html.escape(part).replace(chr(10), '<br>')}</p>"
        for part in paragraphs
        if part
    )


def _carry_markers(bind):
    markers = bind.execute(
        sa.text(
            "SELECT event_id, title, text, created_by_user_id, created_at "
            "FROM event_incidents ORDER BY created_at, id"
        )
    ).all()
    for event_id, title, text, author, created in markers:
        incident_id = uuid.uuid4()
        bind.execute(
            sa.text("""
            INSERT INTO incidents (id, title, status, notes, version,
                                   created_by_user_id, created_at, updated_at)
            VALUES (:id, :title, 'new', :notes, 1, :author, :at, :at)
        """),
            {
                "id": incident_id,
                "title": title,
                "notes": _notes(text),
                "author": author,
                "at": created,
            },
        )
        bind.execute(
            sa.text(
                "INSERT INTO incident_events (incident_id, event_id) "
                "VALUES (:id, :event_id)"
            ),
            {"id": incident_id, "event_id": event_id},
        )


def upgrade():
    bind = op.get_bind()
    _create_tables()
    _carry_markers(bind)
    op.drop_table("event_incidents")

    for old, new, description, _ in PERMISSIONS:
        _rename(bind, old, new, description)
    _describe(bind, "incident.delete", DELETE_DESCRIPTIONS[0])
    _add_permission(bind, *READ)
    group_id = _starting_group(bind, GROUP_BEFORE)
    if group_id is not None:
        bind.execute(
            sa.text(
                "INSERT INTO group_permissions (group_id, permission_id) "
                "SELECT :id, p.id FROM permissions p WHERE p.code = :code "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": group_id, "code": ADDED[0]},
        )
        bind.execute(
            sa.text("UPDATE groups SET description = :d WHERE id = :id"),
            {"d": GROUP_AFTER, "id": group_id},
        )
        _refresh_members(bind, group_id)


def downgrade():
    bind = op.get_bind()
    group_id = _starting_group(bind, GROUP_AFTER)
    if group_id is not None:
        bind.execute(
            sa.text("UPDATE groups SET description = :d WHERE id = :id"),
            {"d": GROUP_BEFORE, "id": group_id},
        )
        _refresh_members(bind, group_id)
    _refresh_holders(bind, READ[0])
    bind.execute(
        sa.text("DELETE FROM permissions WHERE code = :code"), {"code": READ[0]}
    )
    _describe(bind, "incident.delete", DELETE_DESCRIPTIONS[1])
    for old, new, _, description in PERMISSIONS:
        _rename(bind, new, old, description)

    op.execute("""
        CREATE TABLE event_incidents (
            id uuid PRIMARY KEY,
            event_id uuid NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            title varchar(256) NOT NULL,
            text text NOT NULL,
            event_url varchar(2048) NOT NULL,
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            webhook_status_code integer,
            created_at timestamp NOT NULL,
            metadata jsonb NOT NULL
        )
    """)
    for column in ("event_id", "created_by_user_id", "created_at"):
        op.create_index(f"ix_event_incidents_{column}", "event_incidents", [column])
    # Incidents are Keen's own records; an outside system was never told of
    # them, so none becomes an event's marker.
    for table in (
        "incident_urls",
        "incident_clause_links",
        "incident_control_links",
        "incident_links",
        "incident_stories",
        "incident_events",
        "incident_people",
        "incidents",
    ):
        op.drop_table(table)
