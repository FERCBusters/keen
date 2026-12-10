"""Input rules shared by audit, finding, sample and schedule operations.

Evidence links stay on web schemes or same-origin paths, report text is
sanitised before storage, schedule settings are checked, and completed audits
refuse changes until reopened. Auditor and attendee emails pass through
clean_email, whose rules test_email_addresses.py holds.
"""

import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.services.audits import validation as v
from app.services.frameworks import framework_parameter
from app.services.rich_text import clean_rich_text
from mosp.services.errors import DomainError
from mosp.services.text import clean_text


def refused(call, *args, **kwargs):
    with pytest.raises(DomainError) as error:
        call(*args, **kwargs)
    return error.value.status_code, error.value.detail


@pytest.mark.parametrize(
    "url",
    [
        "/event.html?id=7",
        "/risk.html?id=1#notes",
        "https://evidence.example/report.pdf",
        "HTTP://evidence.example/x",
    ],
)
def test_web_and_same_origin_evidence_links_are_kept(url):
    assert v.clean_url(f"  {url}  ") == url


@pytest.mark.parametrize(
    "url",
    [
        "x" * 2049,
        "/\\evil.example/x",
        "/\tevil.example/x",
        "https://evidence.example/a\nb",
        "javascript:alert(1)",
        "DATA:text/html,<b>x</b>",
        "vbscript:msgbox(1)",
        "//evil.example/x",
        "/.//evil.example/x",
        "ftp://files.example/report",
        "https:///no-host",
        "https://user:secret@evidence.example/report",
        "report.pdf",
        "http://[::1/report",
    ],
)
def test_other_evidence_links_are_refused(url):
    assert refused(v.clean_url, url) == (
        400,
        "evidence_url must be http(s) or a same-origin path",
    )


def test_blank_links_mean_no_link():
    assert v.clean_url("   ") is None and v.clean_url(None) is None


def test_event_ids_come_only_from_event_page_links():
    event = uuid.uuid4()

    assert v.event_id_from_url(f"/event.html?id={event}") == event
    assert v.event_id_from_url(f"https://keen.example/event.html?id={event}") == event
    for url in (
        f"/risk.html?id={event}",
        f"/isms-document.html?id={event}",
        "/event.html?id=not-a-uuid",
        "/event.html",
        f"http://[::1/event.html?id={event}",
        None,
    ):
        assert v.event_id_from_url(url) is None, url


def test_audit_types_outside_the_supported_set_are_refused():
    assert refused(v.clean_audit_type, "surveillance") == (400, "Invalid audit_type")


def test_framework_slugs_are_checked_and_default_to_the_deployment(monkeypatch):
    monkeypatch.setattr(settings, "default_framework_slug", "iso_27001_2022")

    assert framework_parameter(None) == "iso_27001_2022"
    assert framework_parameter(" KEEN-AF:1.0 ") == "KEEN-AF:1.0"
    for slug in ("iso 27001", "x" * 65, "fw;drop"):
        assert refused(framework_parameter, slug) == (400, "Invalid framework")
    monkeypatch.setattr(settings, "default_framework_slug", "")
    assert refused(framework_parameter, "") == (400, "framework is required")


def test_report_text_is_sanitised_and_bounded_after_sanitising():
    cleaned = clean_rich_text(
        '<p onclick="steal()">Summary</p><script>alert(1)</script>',
        max_len=200,
        label="executive_summary",
    )

    assert "Summary" in cleaned and "script" not in cleaned and "onclick" not in cleaned
    assert refused(clean_rich_text, "x" * 11, max_len=10, label="notes") == (
        400,
        "notes is too long",
    )
    assert refused(clean_text, " ", max_len=10, required=True, label="title") == (
        400,
        "title is required",
    )


@pytest.mark.parametrize("status", ["completed", "archived", " Completed "])
def test_completed_audits_refuse_changes_until_reopened(status):
    audit = SimpleNamespace(status=status)

    code, detail = refused(v.require_mutable_audit, audit, action="sampled")

    assert code == 409
    assert detail.startswith(
        f"This audit is {status.strip().lower()} and cannot be sampled."
    )


def test_open_audits_accept_changes_and_dates_must_run_forwards():
    v.require_mutable_audit(SimpleNamespace(status="in_progress"))
    v.require_mutable_audit(SimpleNamespace(status=None))
    v.validate_dates(date(2026, 1, 1), date(2026, 1, 1))
    assert refused(v.validate_dates, date(2026, 1, 2), date(2026, 1, 1)) == (
        400,
        "end_date cannot be before start_date",
    )
    assert refused(v.clean_status, "pending", v.FINDING_STATUSES, default="open") == (
        400,
        "Invalid status",
    )
    assert v.clean_status(None, v.FINDING_STATUSES, default="open") == "open"
