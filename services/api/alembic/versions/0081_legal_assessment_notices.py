"""Legal register owners are told of assessments through their notifications.

An item's owner was emailed a reminder, with a calendar file, a configured
number of days before its next assessment. The owner is now told through the
inbox, as a document's owner is of a review, so their notification setting
decides whether they are also emailed. Each item keeps how many days before
its next assessment its owner is told, 30 unless set, and the date the owner
was last told of. An item whose owner was reminded of its current next
assessment date counts as told of it, so upgrading tells nobody twice.

Downgrading restores the reminder mark, removes the columns and the
notifications of the new kind.

Revision ID: 0081_legal_assessment_notices
Revises: 0080_document_reviews
"""

from alembic import op

revision = "0081_legal_assessment_notices"
down_revision = "0080_document_reviews"
branch_labels = None
depends_on = None

EARLIER_KINDS = (
    "'audit_started','quiz_round','meeting_minutes','measure_outside',"
    "'anomaly_opened','anomaly_correlated','license_expiring','asset_stock_low',"
    "'document_review'"
)


def _inbox_kinds(kinds: str) -> None:
    op.drop_constraint("ck_inbox_items_kind", "inbox_items", type_="check")
    op.create_check_constraint(
        "ck_inbox_items_kind", "inbox_items", f"kind IN ({kinds})"
    )


def upgrade():
    op.execute("""
        ALTER TABLE isms_legal_items
            ADD COLUMN assessment_notice_days integer NOT NULL DEFAULT 30,
            ADD COLUMN assessment_notified_for date,
            ADD CONSTRAINT ck_legal_item_notice_days
                CHECK (assessment_notice_days BETWEEN 0 AND 365)
    """)
    op.execute("""
        UPDATE isms_legal_items SET assessment_notified_for = next_assessment_date
        WHERE reminded_at IS NOT NULL
    """)
    op.drop_column("isms_legal_items", "reminded_at")
    _inbox_kinds(f"{EARLIER_KINDS},'legal_assessment'")


def downgrade():
    op.execute("DELETE FROM inbox_items WHERE kind = 'legal_assessment'")
    _inbox_kinds(EARLIER_KINDS)
    op.execute("ALTER TABLE isms_legal_items ADD COLUMN reminded_at timestamp")
    op.execute("""
        UPDATE isms_legal_items SET reminded_at = now() AT TIME ZONE 'UTC'
        WHERE assessment_notified_for IS NOT NULL
          AND assessment_notified_for = next_assessment_date
    """)
    op.execute("""
        ALTER TABLE isms_legal_items
            DROP CONSTRAINT ck_legal_item_notice_days,
            DROP COLUMN assessment_notified_for,
            DROP COLUMN assessment_notice_days
    """)
