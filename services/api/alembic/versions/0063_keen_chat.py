"""Keen chat: conversations, their messages and uploads, and their retention.

A conversation belongs to the person who started it, and holds the messages
the model reads in order: the person's, the model's with the tool calls it
made, and each tool call's result, where a change waits as pending until the
person approves or declines it. Uploaded files last a day at most. Chat
settings hold how long conversations are kept after their last message,
30 days unless an administrator changes it. The chat.use permission arrives
with the tables, and the Internal auditors starting group, which reaches every
permission, gains it where it is still as 0049 made it. Keen chat stays off
until an operator enables it.

Revision ID: 0063_keen_chat
Revises: 0062_attendee_mail_account
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0063_keen_chat"
down_revision = "0062_attendee_mail_account"
branch_labels = None
depends_on = None

PERMISSION = (
    "chat.use",
    "Use Keen chat: ask the configured language model about the records this "
    "account can read, and approve the changes it proposes within this "
    "account's own permissions.",
)
# The starting group that reaches every permission (0049_default_groups),
# found by its name and its description as that migration wrote it.
GROUP = "Internal auditors"
DESCRIPTION = (
    "Manage the ISMS, risks and PESTLE(E); read evidence; raise and delete "
    "incidents and questions; manage every audit, story and quiz. No "
    "administrator rights."
)
ADDED = ("chat.use",)


def _starting_group(bind):
    return bind.execute(
        sa.text("SELECT id FROM groups WHERE name = :name AND description = :d"),
        {"name": GROUP, "d": DESCRIPTION},
    ).scalar()


def _refresh_members(bind, group_id):
    bind.execute(
        sa.text(
            "UPDATE users SET authz_version = authz_version + 1 WHERE id IN "
            "(SELECT user_id FROM user_groups WHERE group_id = :id)"
        ),
        {"id": group_id},
    )


def upgrade():
    op.execute("""CREATE TABLE chat_settings (
        id integer PRIMARY KEY,
        retention_days integer,
        updated_at timestamp NOT NULL,
        updated_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
        CONSTRAINT ck_chat_settings_singleton CHECK (id = 1),
        CONSTRAINT ck_chat_settings_retention_days CHECK (
            retention_days IS NULL
            OR (retention_days >= 1 AND retention_days <= 3650))
    )""")
    op.execute(
        "INSERT INTO chat_settings (id, retention_days, updated_at) "
        "VALUES (1, 30, CURRENT_TIMESTAMP)"
    )
    op.execute("""CREATE TABLE chat_conversations (
        id uuid PRIMARY KEY,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title varchar(120) NOT NULL DEFAULT '',
        created_at timestamp NOT NULL,
        updated_at timestamp NOT NULL,
        busy_until timestamp
    )""")
    op.execute(
        "CREATE INDEX ix_chat_conversations_user_updated "
        "ON chat_conversations (user_id, updated_at)"
    )
    op.execute(
        "CREATE INDEX ix_chat_conversations_updated ON chat_conversations (updated_at)"
    )
    op.execute("""CREATE TABLE chat_messages (
        id uuid PRIMARY KEY,
        conversation_id uuid NOT NULL
            REFERENCES chat_conversations(id) ON DELETE CASCADE,
        position integer NOT NULL,
        role varchar(16) NOT NULL,
        content text NOT NULL DEFAULT '',
        tool_calls jsonb,
        tool_call_id varchar(64),
        tool_name varchar(64),
        tool_arguments jsonb,
        status varchar(16),
        created_at timestamp NOT NULL,
        CONSTRAINT uq_chat_messages_position UNIQUE (conversation_id, position),
        CONSTRAINT ck_chat_messages_role CHECK (role IN ('user','assistant','tool')),
        CONSTRAINT ck_chat_messages_status CHECK (
            status IS NULL
            OR status IN ('done','failed','pending','approved','made','declined'))
    )""")
    op.execute("""CREATE TABLE chat_uploads (
        id uuid PRIMARY KEY,
        conversation_id uuid NOT NULL
            REFERENCES chat_conversations(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        filename varchar(255) NOT NULL,
        size integer NOT NULL,
        data bytea NOT NULL,
        text text,
        created_at timestamp NOT NULL,
        expires_at timestamp NOT NULL
    )""")
    op.execute(
        "CREATE INDEX ix_chat_uploads_conversation_id ON chat_uploads (conversation_id)"
    )
    op.execute("CREATE INDEX ix_chat_uploads_user ON chat_uploads (user_id)")
    op.execute("CREATE INDEX ix_chat_uploads_expires_at ON chat_uploads (expires_at)")
    code, description = PERMISSION
    op.execute(
        sa.text("""
        INSERT INTO permissions (id, code, description, created_at)
        SELECT :id, :code, :description, CURRENT_TIMESTAMP
        WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = :code)
    """).bindparams(id=str(uuid.uuid4()), code=code, description=description)
    )
    bind = op.get_bind()
    group_id = _starting_group(bind)
    if group_id is not None:
        bind.execute(
            sa.text(
                "INSERT INTO group_permissions (group_id, permission_id) "
                "SELECT :id, p.id FROM permissions p WHERE p.code = ANY(:codes) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": group_id, "codes": list(ADDED)},
        )
        _refresh_members(bind, group_id)


def downgrade():
    bind = op.get_bind()
    # Every holder, directly or through any group, found before the
    # assignments go with the permission, so no session keeps it.
    bind.execute(
        sa.text("""
        UPDATE users SET authz_version = authz_version + 1
        WHERE id IN (
            SELECT up.user_id FROM user_permissions up
            JOIN permissions p ON p.id = up.permission_id
            WHERE p.code = :code
            UNION
            SELECT ug.user_id FROM user_groups ug
            JOIN group_permissions gp ON gp.group_id = ug.group_id
            JOIN permissions p ON p.id = gp.permission_id
            WHERE p.code = :code
        )
    """),
        {"code": PERMISSION[0]},
    )
    # Keen chat's own client, with its grants and tokens, goes with it.
    op.execute("DELETE FROM mcp_clients WHERE client_id = 'keen-chat'")
    op.execute(
        sa.text("DELETE FROM permissions WHERE code = :code").bindparams(
            code=PERMISSION[0]
        )
    )
    for table in (
        "chat_uploads",
        "chat_messages",
        "chat_conversations",
        "chat_settings",
    ):
        op.execute(f"DROP TABLE {table}")
