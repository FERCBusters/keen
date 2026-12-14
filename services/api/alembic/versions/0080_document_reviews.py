"""Policies and processes gain an owner and a review date; revisions record restores.

A document may name the account that owns it and the date by which it is
reviewed. The owner is told from a number of days before that date, 30 unless
set, through the inbox, which gains the kind for it; the date the owner was
last told of is kept so each date is told once. A revision records the
earlier version whose text it restored, when it was a restore.

Downgrading removes the columns and the notifications of the new kind.

Revision ID: 0080_document_reviews
Revises: 0079_event_connection_search
"""

from alembic import op

revision = "0080_document_reviews"
down_revision = "0079_event_connection_search"
branch_labels = None
depends_on = None

EARLIER_KINDS = (
    "'audit_started','quiz_round','meeting_minutes','measure_outside',"
    "'anomaly_opened','anomaly_correlated','license_expiring','asset_stock_low'"
)


def _inbox_kinds(kinds: str) -> None:
    op.drop_constraint("ck_inbox_items_kind", "inbox_items", type_="check")
    op.create_check_constraint(
        "ck_inbox_items_kind", "inbox_items", f"kind IN ({kinds})"
    )


def upgrade():
    op.execute("""
        ALTER TABLE isms_documents
            ADD COLUMN owner_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            ADD COLUMN review_due_on date,
            ADD COLUMN review_notice_days integer NOT NULL DEFAULT 30,
            ADD COLUMN review_notified_for date,
            ADD CONSTRAINT ck_isms_documents_review_notice_days
                CHECK (review_notice_days BETWEEN 0 AND 365)
    """)
    op.create_index(
        "ix_isms_documents_owner_user_id", "isms_documents", ["owner_user_id"]
    )
    op.create_index(
        "ix_isms_documents_review_due_on", "isms_documents", ["review_due_on"]
    )
    op.execute(
        "ALTER TABLE isms_document_revisions ADD COLUMN restored_from_version integer"
    )
    _inbox_kinds(f"{EARLIER_KINDS},'document_review'")


def downgrade():
    op.execute("DELETE FROM inbox_items WHERE kind = 'document_review'")
    _inbox_kinds(EARLIER_KINDS)
    op.drop_column("isms_document_revisions", "restored_from_version")
    op.drop_index("ix_isms_documents_review_due_on", table_name="isms_documents")
    op.drop_index("ix_isms_documents_owner_user_id", table_name="isms_documents")
    op.execute("""
        ALTER TABLE isms_documents
            DROP CONSTRAINT ck_isms_documents_review_notice_days,
            DROP COLUMN review_notified_for,
            DROP COLUMN review_notice_days,
            DROP COLUMN review_due_on,
            DROP COLUMN owner_user_id
    """)
