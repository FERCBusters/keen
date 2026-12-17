"""Column sets and helpers several kinds of record share: the recurring
schedule audits and quizzes keep, and SQL lists for check constraints."""

from __future__ import annotations

from datetime import date

from sqlalchemy import CheckConstraint, Date, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

SCHEDULE_RECURRENCE_VALUES = "'once','weekly','monthly','quarterly','yearly'"
SCHEDULE_DATE_RULE_VALUES = (
    "'exact','first_weekday_of_month','first_monday_of_month',"
    "'first_tuesday_of_month','first_wednesday_of_month',"
    "'first_thursday_of_month','first_friday_of_month'"
)


class ScheduleColumns:
    """The recurring schedule a record keeps; app.services.schedules reads it.

    The record's ``start_date`` is the first run; exact monthly, quarterly and
    yearly runs keep its day of the month.
    """

    schedule_recurrence: Mapped[str] = mapped_column(
        String(32), nullable=False, default="once"
    )
    schedule_interval: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    schedule_date_rule: Mapped[str] = mapped_column(
        String(32), nullable=False, default="exact"
    )
    schedule_anchor_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schedule_next_run_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, index=True
    )
    schedule_until_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    schedule_last_run_date: Mapped[date | None] = mapped_column(Date, nullable=True)


def schedule_constraints(table: str) -> tuple[CheckConstraint, ...]:
    """Check constraints for a table with the ScheduleColumns."""
    return (
        CheckConstraint(
            f"schedule_recurrence in ({SCHEDULE_RECURRENCE_VALUES})",
            name=f"ck_{table}_schedule_recurrence",
        ),
        CheckConstraint(
            f"schedule_date_rule in ({SCHEDULE_DATE_RULE_VALUES})",
            name=f"ck_{table}_schedule_date_rule",
        ),
        CheckConstraint(
            "schedule_anchor_month is null or (schedule_anchor_month >= 1 and schedule_anchor_month <= 12)",
            name=f"ck_{table}_schedule_anchor_month",
        ),
        CheckConstraint(
            "schedule_interval >= 1",
            name=f"ck_{table}_schedule_interval",
        ),
    )


def sql_values(values: tuple[str, ...]) -> str:
    """The values, quoted, as the list of a check constraint's ``IN``."""
    return ",".join(f"'{value}'" for value in values)
