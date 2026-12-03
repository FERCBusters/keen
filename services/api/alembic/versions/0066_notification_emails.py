"""An outbox of its own for notification email.

Notification email shared mosp's security_notifications outbox, which sends
waiting mail oldest first, each recipient in turn. That keeps one recipient's
backlog from delaying anyone else's mail, but one change that notifies many
people put a message for each of them ahead of every later verification link
and security alert. Notification email now waits in notification_emails,
delivered by a task of its own. Mail already queued in the shared outbox is
left there and sent as before.

Revision ID: 0066_notification_emails
Revises: 0065_mcp_token_cleanup
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0066_notification_emails"
down_revision = "0065_mcp_token_cleanup"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_emails",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(100), nullable=True),
    )
    op.create_index(
        "ix_notification_emails_pending",
        "notification_emails",
        ["status", "next_attempt_at"],
    )
    op.create_index(
        "ix_notification_emails_user_status",
        "notification_emails",
        ["user_id", "status"],
    )


def downgrade():
    # Waiting notification mail is dropped with its outbox: it was only a copy
    # of what each person's Keen inbox still lists.
    op.drop_table("notification_emails")
