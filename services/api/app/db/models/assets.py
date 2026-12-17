"""The asset matrix: assets, their categories, locations, links and files,
and the licences assets use."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.common import sql_values
from app.db.session import Base

# An asset's lifecycle statuses, in the order they are offered.
ASSET_STATUSES = ("active", "maintenance", "retired", "disposed")


class RiskCategory(Base):
    __tablename__ = "risk_categories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # This is now the asset category used by the risk register, e.g. I.T or Data.
    name: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset_subcategories = relationship(
        "RiskAssetSubcategory",
        back_populates="category",
        cascade="all, delete-orphan",
        order_by="RiskAssetSubcategory.name",
    )
    assets = relationship("RiskAsset", back_populates="category")


class RiskAssetSubcategory(Base):
    __tablename__ = "risk_asset_subcategories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_categories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    category = relationship("RiskCategory", back_populates="asset_subcategories")
    assets = relationship("RiskAsset", back_populates="subcategory")

    __table_args__ = (
        UniqueConstraint(
            "category_id",
            "name",
            name="uq_risk_asset_subcategories_category_name",
        ),
    )


class RiskAsset(Base):
    __tablename__ = "risk_assets"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("risk_categories.id"), nullable=False, index=True
    )
    subcategory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_asset_subcategories.id"),
        nullable=False,
        index=True,
    )
    license: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    license_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_vendors.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner_org_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Where the asset is in its life: in use, away for maintenance, retired
    # from use, or disposed of. Only active assets raise stock and licence
    # notifications.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    manufacturer: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # The range or year the model belongs to, such as "2023" or "M3".
    era: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_asset_locations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    purchased_from: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    purchase_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, default=""
    )
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    purchase_currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default=""
    )
    warranty_expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The units held, or None for an asset not counted in stock; the units
    # assigned to people are their IsmsPersonAsset quantities.
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    low_stock_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When the owners were told the stock fell to its threshold; cleared once
    # it recovers, so the next fall is told again.
    stock_alerted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    category = relationship("RiskCategory", back_populates="assets")
    subcategory = relationship("RiskAssetSubcategory", back_populates="assets")
    license_entity = relationship("IsmsLicense", back_populates="assets")
    vendor = relationship("IsmsVendor", back_populates="assets")
    location = relationship("IsmsAssetLocation", back_populates="assets")
    owner_org_node = relationship("IsmsOrgNode", foreign_keys=[owner_org_node_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    risks = relationship("Risk", back_populates="asset")

    __table_args__ = (
        UniqueConstraint(
            "name",
            "category_id",
            "subcategory_id",
            name="uq_risk_assets_name_category_subcategory",
        ),
        CheckConstraint(
            f"status IN ({sql_values(ASSET_STATUSES)})", name="ck_risk_assets_status"
        ),
        CheckConstraint("purchase_cost >= 0", name="ck_risk_assets_purchase_cost"),
        CheckConstraint("quantity >= 0", name="ck_risk_assets_quantity"),
        CheckConstraint(
            "low_stock_threshold IS NULL"
            " OR (low_stock_threshold >= 0 AND quantity IS NOT NULL)",
            name="ck_risk_assets_low_stock_threshold",
        ),
    )


class IsmsAssetLocation(Base):
    """A place assets are held at, such as an office or a store room."""

    __tablename__ = "isms_asset_locations"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    assets = relationship("RiskAsset", back_populates="location")


class IsmsAssetUrl(Base):
    """An outside page about an asset, such as a supplier's support ticket."""

    __tablename__ = "isms_asset_urls"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class IsmsAssetAttachment(Base):
    """A file kept with an asset, such as a purchase order or a receipt; it
    is read and downloaded with ISMS read access."""

    __tablename__ = "isms_asset_attachments"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Retention's cleanup asks whether a record still references an object.
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class IsmsLicense(Base):
    __tablename__ = "isms_licenses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(
        String(256), nullable=False, unique=True, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The licence code or key, encrypted with KEEN_INTEGRATION_SECRET_KEY; ""
    # when none is recorded. Only ISMS managers read it, one request at a time.
    code_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    auto_renews: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # How many days before ends_on its assets' owners are told.
    renewal_notice_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30
    )
    # The end date the owners were told about; a new end date is told again.
    expiry_notified_for: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    created_by = relationship("User", foreign_keys=[created_by_user_id])
    assets = relationship("RiskAsset", back_populates="license_entity")

    __table_args__ = (
        CheckConstraint("ends_on >= starts_on", name="ck_isms_licenses_term"),
        CheckConstraint(
            "renewal_notice_days BETWEEN 0 AND 365",
            name="ck_isms_licenses_renewal_notice_days",
        ),
    )


class IsmsLicenseUrl(Base):
    """An outside page about a licence, such as the supplier's portal."""

    __tablename__ = "isms_license_urls"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class IsmsLicenseAttachment(Base):
    """A file kept with a licence, such as its contract or certificate; it is
    read and downloaded with ISMS read access."""

    __tablename__ = "isms_license_attachments"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Retention's cleanup asks whether a record still references an object.
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
