"""Keen chat: the read scopes each tool result was read with.

A conversation keeps copies of what its tools read. Each result now records
the read scopes the turn acted with, so that once its owner no longer holds
one of them, the result is withheld from the owner and from the model, as the
record it was read from now is.

Revision ID: 0064_chat_read_with
Revises: 0063_keen_chat
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0064_chat_read_with"
down_revision = "0063_keen_chat"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_messages", sa.Column("read_with", JSONB(), nullable=True))


def downgrade():
    op.drop_column("chat_messages", "read_with")
