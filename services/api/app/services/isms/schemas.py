"""ISMS schemas domain operations."""

from __future__ import annotations

import uuid
from datetime import date as date_type
from datetime import datetime
from datetime import time as time_type
from decimal import Decimal
from typing import Any, Literal

from mosp.security.urls import external_url as validate_external_url
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.outside_links import UrlPayload


class IsmsLinksPayload(BaseModel):
    controls: list[str] | None = None
    clauses: list[str] | None = None


class ObjectivePayload(IsmsLinksPayload):
    start_date: date_type | None = None
    requirement: str | None = Field(default=None, max_length=20000)
    goal: str | None = Field(default=None, max_length=20000)
    metric: str | None = Field(default=None, max_length=20000)
    completion_method: str | None = Field(default=None, max_length=12000)
    resource_requirements_text: str | None = Field(default=None, max_length=12000)
    resource_user_ids: list[uuid.UUID] | None = None
    owner_user_id: uuid.UUID | None = None
    completion_target_date: str | None = Field(default=None, max_length=64)
    evaluation_method: str | None = Field(default=None, max_length=12000)
    status: str | None = Field(default=None, max_length=32)


class DocumentPayload(IsmsLinksPayload):
    title: str | None = Field(default=None, max_length=256)
    document_type: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=20000)
    external_url: str | None = Field(default=None, max_length=2048)
    folder_id: uuid.UUID | None = None
    tags: list[str] | None = None
    content_html: str | None = Field(default=None, max_length=200000)
    expected_content_version: int | None = None
    owner_user_id: uuid.UUID | None = None
    review_due_on: date_type | None = None
    review_notice_days: int = Field(default=30, ge=0, le=365)

    _validate_url = field_validator("external_url")(validate_external_url)


class OrgNodePayload(IsmsLinksPayload):
    parent_id: uuid.UUID | None = None
    name: str | None = Field(default=None, max_length=256)
    node_type: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=20000)
    sort_order: int | None = None
    user_ids: list[uuid.UUID] | None = None
    relationship_type: str | None = Field(default="member", max_length=32)


# The most outside links one asset keeps.
MAX_ASSET_URLS = 50
# The outside pages one licence names.
MAX_LICENSE_URLS = 50
# The most units an asset, or one person's assignment, counts.
MAX_UNITS = 1_000_000


class AssetPayload(IsmsLinksPayload):
    asset: str | None = Field(default=None, max_length=256)
    category_id: uuid.UUID | None = None
    category_name: str | None = Field(default=None, max_length=128)
    subcategory_id: uuid.UUID | None = None
    subcategory_name: str | None = Field(default=None, max_length=128)
    license_id: uuid.UUID | None = None
    license_name: str | None = Field(default=None, max_length=256)
    owner_org_node_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=20000)
    status: Literal["active", "maintenance", "retired", "disposed"] | None = None
    manufacturer: str | None = Field(default=None, max_length=256)
    model: str | None = Field(default=None, max_length=256)
    era: str | None = Field(default=None, max_length=64)
    location_id: uuid.UUID | None = None
    vendor_id: uuid.UUID | None = None
    purchased_from: str | None = Field(default=None, max_length=256)
    purchase_date: date_type | None = None
    purchase_reference: str | None = Field(default=None, max_length=128)
    purchase_cost: Decimal | None = Field(
        default=None, ge=0, max_digits=14, decimal_places=2
    )
    purchase_currency: str | None = Field(default=None, max_length=3)
    warranty_expires_on: date_type | None = None
    # A null quantity leaves the asset out of stock counting.
    quantity: int | None = Field(default=None, ge=0, le=MAX_UNITS)
    low_stock_threshold: int | None = Field(default=None, ge=0, le=MAX_UNITS)
    # Outside pages about the asset; a list replaces the asset's links.
    links: list[UrlPayload] | None = Field(default=None, max_length=MAX_ASSET_URLS)


class AssetLocationPayload(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    description: str | None = Field(default=None, max_length=12000)


class AssetAssignmentPayload(BaseModel):
    """The units of an asset one person holds, from a date, with a note."""

    model_config = ConfigDict(extra="forbid")
    quantity: int = Field(default=1, ge=1, le=MAX_UNITS)
    assigned_on: date_type | None = None
    notes: str = Field(default="", max_length=512)


class AssetCategoryPayload(BaseModel):
    name: str | None = Field(default=None, max_length=128)


class AssetSubcategoryPayload(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    category_id: uuid.UUID | None = None
    category_name: str | None = Field(default=None, max_length=128)


class LicensePayload(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    description: str | None = Field(default=None, max_length=12000)
    # A new licence code; "" removes the recorded one, and leaving it out
    # keeps it. Keen never sends a code back except to reveal it.
    code: str | None = Field(default=None, max_length=4096)
    starts_on: date_type | None = None
    ends_on: date_type | None = None
    auto_renews: bool | None = None
    renewal_notice_days: int | None = Field(default=None, ge=0, le=365)
    # Outside pages about the licence; a list replaces the licence's links.
    links: list[UrlPayload] | None = Field(default=None, max_length=MAX_LICENSE_URLS)


class AccessControlMatrixPayload(BaseModel):
    task_action: str | None = Field(default=None, max_length=20000)
    service_asset_id: uuid.UUID | None = None
    # One access row can apply to several organisation-chart roles.
    role_org_node_ids: list[uuid.UUID] | None = None
    notes: str | None = Field(default=None, max_length=12000)


class EffectivenessMeasurePayload(IsmsLinksPayload):
    summary: str | None = Field(default=None, max_length=20000)
    description: str | None = Field(default=None, max_length=40000)
    metric_key: str | None = Field(default=None, max_length=128)
    source_type: str | None = Field(default=None, max_length=64)
    target_value: float | None = None
    target_unit: str | None = Field(default=None, max_length=64)
    threshold_operator: str | None = Field(default=None, max_length=16)
    owner_user_id: uuid.UUID | None = None
    frequency: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=12000)


class EffectivenessMetricEntryPayload(BaseModel):
    recorded_at: datetime | None = None
    period_start: date_type | None = None
    period_end: date_type | None = None
    metric_value: float | None = None
    metric_unit: str | None = Field(default=None, max_length=64)
    qualitative_value: str | None = Field(default=None, max_length=20000)
    source_type: str | None = Field(default=None, max_length=64)
    source_title: str | None = Field(default=None, max_length=256)
    source_url: str | None = Field(default=None, max_length=2048)
    source_reference: str | None = Field(default=None, max_length=256)
    source_event_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=12000)
    raw_payload: dict[str, Any] | None = None

    _validate_url = field_validator("source_url")(validate_external_url)


MEETING_LINKS = 200


class MeetingLinkPayload(BaseModel):
    link_type: str = Field(default="external_url", max_length=32)
    document_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=256)
    url: str | None = Field(default=None, max_length=2048)

    _validate_url = field_validator("url")(validate_external_url)


class MeetingPayload(IsmsLinksPayload):
    title: str | None = Field(default=None, max_length=256)
    date: date_type | None = None
    start_time: time_type | None = None
    end_time: time_type | None = None
    attendee_user_ids: list[uuid.UUID] | None = None
    apology_user_ids: list[uuid.UUID] | None = None
    attendee_person_ids: list[uuid.UUID] | None = None
    apology_person_ids: list[uuid.UUID] | None = None
    links: list[MeetingLinkPayload] | None = Field(
        default=None, max_length=MEETING_LINKS
    )
    agenda_minutes_notes: str | None = Field(default=None, max_length=50000)
    # The minutes_version the editor opened; when given, a save of the
    # agenda, minutes and notes made from a version another save has moved
    # on from is refused.
    expected_minutes_version: int | None = None


class DocumentFolderPayload(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    parent_id: uuid.UUID | None = None
