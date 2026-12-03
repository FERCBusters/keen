"""Indexes for the cleanup of MCP tokens.

Cleanup runs on every public OAuth request: it clears the salts of used
refresh tokens past their grace period and removes lapsed tokens nobody used.
A used refresh token stays for as long as its grant, so a grant refreshed
often holds many. These partial indexes let cleanup read only the rows it
changes, instead of every token.

Revision ID: 0065_mcp_token_cleanup
Revises: 0064_chat_read_with
"""

from alembic import op

revision = "0065_mcp_token_cleanup"
down_revision = "0064_chat_read_with"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "CREATE INDEX ix_mcp_tokens_salted_used_at ON mcp_tokens (used_at) "
        "WHERE rotation_salt IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_mcp_tokens_unused_expires_at ON mcp_tokens (expires_at) "
        "WHERE used_at IS NULL"
    )


def downgrade():
    op.execute("DROP INDEX ix_mcp_tokens_unused_expires_at")
    op.execute("DROP INDEX ix_mcp_tokens_salted_used_at")
