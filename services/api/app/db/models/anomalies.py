"""Anomalies: how each source is watched, the spikes and drops found, and
the sources that make each one up."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.common import sql_values
from app.db.session import Base

ANOMALY_DIRECTIONS = ("spike", "drop")
ANOMALY_STATUSES = ("open", "dismissed", "promoted")
ANOMALY_DISMISSALS = ("false_positive", "expected")
# A spike is a burst of events; a drop is a source that went quiet or whose
# collection is failing.
ANOMALY_KINDS = ("spike", "quiet", "collection_failing")
ANOMALY_SENSITIVITIES = ("low", "normal", "high")


class AnomalyWatch(Base):
    """How Keen watches one source for anomalies, and how far it has looked.

    An administrator or a holder of anomaly.manage sets the sensitivity and
    may mute a source until a time or until someone unmutes it; detection
    records the last hour it judged. A source without a row is watched at
    normal sensitivity.
    """

    __tablename__ = "anomaly_watches"
    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    sensitivity: Mapped[str] = mapped_column(
        String(8), nullable=False, default="normal"
    )
    muted_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    muted_forever: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evaluated_through: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (
        CheckConstraint(
            f"sensitivity IN ({sql_values(ANOMALY_SENSITIVITIES)})",
            name="ck_anomaly_watches_sensitivity",
        ),
        CheckConstraint(
            "NOT (muted_forever AND muted_until IS NOT NULL)",
            name="ck_anomaly_watches_one_mute",
        ),
    )


class Anomaly(Base):
    """A change in one or more sources' rhythm, for a person to review.

    Detection opens one when a source spikes or goes quiet, and adds other
    sources whose change starts at about the same time. A reviewer dismisses
    it, or turns it into a story or an incident, which Keen creates only then.
    """

    __tablename__ = "anomalies"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # When every source's change ended; None while one continues.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    # Two or more sources changed together that do not usually move together.
    correlated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Most of the sources Keen watches changed at once.
    broad: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dismissal: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    story_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # When the anomaly's opening, and its becoming correlated, were announced;
    # None until then, so a pass that ends early leaves them to the next.
    opened_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    correlated_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    # When its end was announced; None while it continues, so it is told
    # again if it ends after a source rejoins it.
    ended_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (
        CheckConstraint(
            f"direction IN ({sql_values(ANOMALY_DIRECTIONS)})",
            name="ck_anomalies_direction",
        ),
        CheckConstraint(
            f"status IN ({sql_values(ANOMALY_STATUSES)})",
            name="ck_anomalies_status",
        ),
        CheckConstraint(
            f"dismissal IS NULL OR dismissal IN ({sql_values(ANOMALY_DISMISSALS)})",
            name="ck_anomalies_dismissal",
        ),
    )


class AnomalyMember(Base):
    """One source's part in an anomaly: what changed, when, and by how much."""

    __tablename__ = "anomaly_members"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    anomaly_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("anomalies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Events seen and usually seen over the member's hours: for a spike, in
    # its busy hours; for a drop, in the same span of nearby weeks.
    observed_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_events: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    # Hours in a row back to normal; a spike ends after a few.
    normal_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The source's hourly counts usually rise and fall with another member's.
    usually_together: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    __table_args__ = (
        CheckConstraint(
            f"kind IN ({sql_values(ANOMALY_KINDS)})", name="ck_anomaly_members_kind"
        ),
        # A source has one continuing spike and one continuing drop at most.
        Index(
            "uq_anomaly_members_continuing",
            "source",
            sql_text("(kind = 'spike')"),
            unique=True,
            postgresql_where=sql_text("ended_at IS NULL"),
        ),
        Index("ix_anomaly_members_source", "source", "started_at"),
    )
