"""Asset management: stock, people who hold assets, procurement and licence terms.

An asset gains a lifecycle status, its manufacturer, model and era (the range
or year it belongs to), the location it is held at, where and when it was
bought, at what cost and under which order, its warranty end, and a count of
units with a low-stock threshold. An asset left uncounted keeps a null
quantity. Each person an asset is assigned to holds a number of its units,
from a date, with a note such as serial numbers.

Locations are a list of their own, like licences, that assets are held at.
Assets keep links to outside pages, each with a title, and files such as
purchase orders and receipts, stored as incident attachments are.

A licence gains its term (start and end dates), whether it renews itself,
how many days before its end its assets' owners are told, and an optional
licence code, kept encrypted. The inbox gains two kinds: a licence nearing or
past its end, and an asset whose stock fell to its threshold.

Downgrading removes the new tables and columns, the notifications of the new
kinds, and queues the attachments' stored objects for the retention worker,
which deletes each one that nothing else references.

Revision ID: 0075_asset_management
Revises: 0074_anomaly_mute_forever
"""

import sqlalchemy as sa
from alembic import op

revision = "0075_asset_management"
down_revision = "0074_anomaly_mute_forever"
branch_labels = None
depends_on = None

EARLIER_KINDS = (
    "'audit_started','quiz_round','meeting_minutes','measure_outside',"
    "'anomaly_opened','anomaly_correlated'"
)
INBOX_KINDS = ("license_expiring", "asset_stock_low")


def _inbox_kinds(kinds: str) -> None:
    op.drop_constraint("ck_inbox_items_kind", "inbox_items", type_="check")
    op.create_check_constraint(
        "ck_inbox_items_kind", "inbox_items", f"kind IN ({kinds})"
    )


def upgrade():
    op.execute("""
        CREATE TABLE isms_asset_locations (
            id uuid PRIMARY KEY,
            name varchar(256) NOT NULL UNIQUE,
            description text NOT NULL DEFAULT '',
            created_at timestamp NOT NULL,
            updated_at timestamp NOT NULL
        )
    """)
    op.execute("""
        ALTER TABLE risk_assets
            ADD COLUMN status varchar(16) NOT NULL DEFAULT 'active',
            ADD COLUMN manufacturer varchar(256) NOT NULL DEFAULT '',
            ADD COLUMN model varchar(256) NOT NULL DEFAULT '',
            ADD COLUMN era varchar(64) NOT NULL DEFAULT '',
            ADD COLUMN location_id uuid
                REFERENCES isms_asset_locations(id) ON DELETE SET NULL,
            ADD COLUMN purchased_from varchar(256) NOT NULL DEFAULT '',
            ADD COLUMN purchase_date date,
            ADD COLUMN purchase_reference varchar(128) NOT NULL DEFAULT '',
            ADD COLUMN purchase_cost numeric(14, 2),
            ADD COLUMN purchase_currency varchar(3) NOT NULL DEFAULT '',
            ADD COLUMN warranty_expires_on date,
            ADD COLUMN quantity integer,
            ADD COLUMN low_stock_threshold integer,
            ADD COLUMN stock_alerted_at timestamp,
            ADD CONSTRAINT ck_risk_assets_status
                CHECK (status IN ('active','maintenance','retired','disposed')),
            ADD CONSTRAINT ck_risk_assets_purchase_cost CHECK (purchase_cost >= 0),
            ADD CONSTRAINT ck_risk_assets_quantity CHECK (quantity >= 0),
            ADD CONSTRAINT ck_risk_assets_low_stock_threshold
                CHECK (low_stock_threshold IS NULL
                    OR (low_stock_threshold >= 0 AND quantity IS NOT NULL))
    """)
    op.create_index("ix_risk_assets_location_id", "risk_assets", ["location_id"])
    op.execute("""
        ALTER TABLE isms_person_assets
            ADD COLUMN quantity integer NOT NULL DEFAULT 1,
            ADD COLUMN assigned_on date,
            ADD COLUMN notes varchar(512) NOT NULL DEFAULT '',
            ADD CONSTRAINT ck_isms_person_assets_quantity CHECK (quantity >= 1)
    """)
    op.execute("""
        ALTER TABLE isms_licenses
            ADD COLUMN code_encrypted text NOT NULL DEFAULT '',
            ADD COLUMN starts_on date,
            ADD COLUMN ends_on date,
            ADD COLUMN auto_renews boolean NOT NULL DEFAULT false,
            ADD COLUMN renewal_notice_days integer NOT NULL DEFAULT 30,
            ADD COLUMN expiry_notified_for date,
            ADD CONSTRAINT ck_isms_licenses_term CHECK (ends_on >= starts_on),
            ADD CONSTRAINT ck_isms_licenses_renewal_notice_days
                CHECK (renewal_notice_days BETWEEN 0 AND 365)
    """)
    op.execute("""
        CREATE TABLE isms_asset_urls (
            id uuid PRIMARY KEY,
            asset_id uuid NOT NULL REFERENCES risk_assets(id) ON DELETE CASCADE,
            title varchar(256) NOT NULL DEFAULT '',
            url varchar(2048) NOT NULL,
            position integer NOT NULL DEFAULT 0
        )
    """)
    op.create_index("ix_isms_asset_urls_asset_id", "isms_asset_urls", ["asset_id"])
    op.execute("""
        CREATE TABLE isms_asset_attachments (
            id uuid PRIMARY KEY,
            asset_id uuid NOT NULL REFERENCES risk_assets(id) ON DELETE CASCADE,
            filename varchar(255) NOT NULL,
            content_type varchar(128) NOT NULL,
            size_bytes integer NOT NULL,
            sha256 varchar(64) NOT NULL,
            storage_uri varchar(512) NOT NULL,
            uploaded_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            uploaded_at timestamp NOT NULL
        )
    """)
    for column in ("asset_id", "storage_uri", "uploaded_by_user_id"):
        op.create_index(
            f"ix_isms_asset_attachments_{column}", "isms_asset_attachments", [column]
        )
    _inbox_kinds(EARLIER_KINDS + "," + ",".join(f"'{kind}'" for kind in INBOX_KINDS))


def downgrade():
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM inbox_items WHERE kind IN :kinds").bindparams(
            sa.bindparam("kinds", expanding=True)
        ),
        {"kinds": list(INBOX_KINDS)},
    )
    _inbox_kinds(EARLIER_KINDS)
    # The objects outlive their rows only until the retention worker runs.
    bind.execute(
        sa.text("""
        INSERT INTO evidence_object_cleanup (storage_uri, next_attempt_at)
        SELECT storage_uri, now() AT TIME ZONE 'utc' FROM isms_asset_attachments
        ON CONFLICT (storage_uri) DO NOTHING
    """)
    )
    op.drop_table("isms_asset_attachments")
    op.drop_table("isms_asset_urls")
    op.execute("""
        ALTER TABLE isms_licenses
            DROP CONSTRAINT ck_isms_licenses_renewal_notice_days,
            DROP CONSTRAINT ck_isms_licenses_term,
            DROP COLUMN expiry_notified_for,
            DROP COLUMN renewal_notice_days,
            DROP COLUMN auto_renews,
            DROP COLUMN ends_on,
            DROP COLUMN starts_on,
            DROP COLUMN code_encrypted
    """)
    op.execute("""
        ALTER TABLE isms_person_assets
            DROP CONSTRAINT ck_isms_person_assets_quantity,
            DROP COLUMN notes,
            DROP COLUMN assigned_on,
            DROP COLUMN quantity
    """)
    op.drop_index("ix_risk_assets_location_id", table_name="risk_assets")
    op.execute("""
        ALTER TABLE risk_assets
            DROP CONSTRAINT ck_risk_assets_low_stock_threshold,
            DROP CONSTRAINT ck_risk_assets_quantity,
            DROP CONSTRAINT ck_risk_assets_purchase_cost,
            DROP CONSTRAINT ck_risk_assets_status,
            DROP COLUMN stock_alerted_at,
            DROP COLUMN low_stock_threshold,
            DROP COLUMN quantity,
            DROP COLUMN warranty_expires_on,
            DROP COLUMN purchase_currency,
            DROP COLUMN purchase_cost,
            DROP COLUMN purchase_reference,
            DROP COLUMN purchase_date,
            DROP COLUMN purchased_from,
            DROP COLUMN location_id,
            DROP COLUMN era,
            DROP COLUMN model,
            DROP COLUMN manufacturer,
            DROP COLUMN status
    """)
    op.drop_table("isms_asset_locations")
