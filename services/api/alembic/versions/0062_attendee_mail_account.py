"""Audit mail to an attendee with an account follows that account's address.

An attendee row kept a copy of the address of the account it named, directly
or through a People record, and of the People record's email. Mail went to the
copy, so it reached an address the account no longer had, or one the People
register chose. Mail now reads the account's address when it is sent, and a
row keeps an address only when one was typed in for it or its person has no
account. The copies are cleared: a row's address that equals its account's
current address, or its People record's email, was copied, not typed in.

Revision ID: 0062_attendee_mail_account
Revises: 0061_mcp_refresh_grace
"""

from alembic import op

revision = "0062_attendee_mail_account"
down_revision = "0061_mcp_refresh_grace"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        UPDATE audit_attendees AS a SET email = NULL
        FROM users AS u
        WHERE a.email IS NOT NULL
          AND u.id = COALESCE(
                a.user_id,
                (SELECT p.user_id FROM isms_people AS p WHERE p.id = a.person_id)
              )
          AND (
                lower(a.email) = lower(u.email)
             OR lower(a.email) = lower(u.username)
             OR lower(a.email) = (
                  SELECT lower(p.email) FROM isms_people AS p
                  WHERE p.id = a.person_id
                )
          )
        """
    )


def downgrade():
    # Mail reads a cleared row's address from its account, as it did before
    # whenever a row held none.
    pass
