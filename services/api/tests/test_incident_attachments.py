"""Files attached to incidents, through the assembled application.

An incident takes attachments under the rules evidence comments follow (the
shared ``app.services.attachments``): at most ten files a request, each up to
40 MiB, each of the type its content shows. incident.manage attaches and
removes files; everyone who reads the incident, the people named on it
included, downloads them as attachments with a passive media type. Removing a
file or deleting the incident queues the stored object for the retention
worker, which keeps an object while any record references it.
"""

import dataclasses
import hashlib
import uuid

import pytest
from app.api.routes import incidents as routes
from app.db.models import EntityChangelog, IncidentAttachment, IncidentPerson
from app.services import attachments, record_files
from app.services import incidents as service
from app.services.evidence_retention import object_referenced
from mosp.services import features
from sqlalchemy import text

from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe
from tests.test_incidents_api import FW, MANAGER
from tests.test_incidents_api import world as world  # noqa: F401 - fixture

PDF = b"%PDF-1.7\nsynthetic incident report"
PNG = b"\x89PNG\r\n\x1a\nsynthetic screenshot"
PAGE = b"<script>alert(document.cookie)</script>"
INVALID = "Invalid file type: file content does not match declared content-type"


@pytest.fixture
def files(world, keen, tmp_path):  # noqa: F811 - fixtures imported above
    manager = world.client(*MANAGER)
    incident = world.create(manager)
    base = f"/v1/incidents/{incident['id']}"

    def attach(client, *parts, incident_id=None):
        path = f"/v1/incidents/{incident_id or incident['id']}/attachments"
        return client.post(
            f"{path}?framework={FW}",
            files=[("attachments", part) for part in parts],
            headers=unsafe(client),
        )

    def stored():
        root = tmp_path / "incidents"
        return (
            sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []
        )

    def rows():
        world.db.expire_all()
        return world.db.query(IncidentAttachment).all()

    def queued():
        world.db.expire_all()
        return [
            uri
            for (uri,) in world.db.execute(
                text("SELECT storage_uri FROM evidence_object_cleanup ORDER BY id")
            )
        ]

    return type(
        "Files",
        (),
        {
            "manager": manager,
            "incident": incident,
            "base": base,
            "attach": staticmethod(attach),
            "stored": staticmethod(stored),
            "rows": staticmethod(rows),
            "queued": staticmethod(queued),
        },
    )


def test_managers_attach_files_that_readers_download(world, files):
    hostile = "../<i>report\u202egpj.html"
    added = files.attach(
        files.manager,
        ("report.pdf", PDF, "application/pdf"),
        ("screen.png", PNG, "image/png"),
        (hostile, PAGE, "text/html"),
    )
    assert added.status_code == 200, added.text
    incident = added.json()
    # Attaching changes no field a save names, so the version stays.
    assert incident["version"] == files.incident["version"]
    listed = incident["attachments"]
    # The name is kept as data: its last path part, without the override that
    # would reverse how its end reads.
    # Files attached together are listed by name.
    assert [(a["filename"], a["content_type"], a["size_bytes"]) for a in listed] == [
        ("<i>reportgpj.html", "text/html", len(PAGE)),
        ("report.pdf", "application/pdf", len(PDF)),
        ("screen.png", "image/png", len(PNG)),
    ]
    assert {a["uploaded_by"] for a in listed} == {files.manager.account.username}
    assert len(files.stored()) == 3
    page, report = listed[0], listed[1]
    assert page["download_url"] == (
        f"/api/v1/incidents/{incident['id']}/attachments/{page['id']}/download"
    )

    reader = world.client("incident.read")
    assert [a["id"] for a in reader.get(files.base).json()["attachments"]] == [
        a["id"] for a in listed
    ]
    download = reader.get(f"{files.base}/attachments/{page['id']}/download")
    assert download.status_code == 200
    assert download.content == PAGE
    # Markup an uploader declared is saved, never shown as a same-origin page.
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-disposition"] == (
        'attachment; filename="<i>reportgpj.html"; '
        "filename*=UTF-8''%3Ci%3Ereportgpj.html"
    )
    assert download.headers["x-attachment-sha256"] == hashlib.sha256(PAGE).hexdigest()
    pdf = reader.get(f"{files.base}/attachments/{report['id']}/download")
    assert (pdf.headers["content-type"], pdf.content) == ("application/pdf", PDF)

    (state,) = [
        row.after_state
        for row in world.db.query(EntityChangelog).filter_by(
            entity_type="incident", action="attachments_added"
        )
    ]
    assert sorted(state["attachments"]) == [a["filename"] for a in listed]


def test_the_people_named_read_the_files_and_no_one_else_does(world, files):
    added = files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    (attachment,) = added.json()["attachments"]
    path = f"{files.base}/attachments/{attachment['id']}/download"
    named = world.client()
    world.db.add(
        IncidentPerson(
            incident_id=uuid.UUID(files.incident["id"]),
            user_id=named.account.id,
            role="other",
        )
    )
    world.db.commit()
    assert named.get(path).content == PDF
    # Everyone else is refused alike, whether or not the file exists.
    outsider = world.client("events.read", "stories.read")
    for client, target in (
        (outsider, path),
        (named, f"{files.base}/attachments/{uuid.uuid4()}/download"),
        (named, f"{files.base}/attachments/not-a-uuid/download"),
    ):
        refused = client.get(target)
        assert refused.status_code == 404, target
    assert world.keen.client().get(path).status_code == 401
    # A file is reached only through its own incident.
    other = world.create(files.manager, title="Another incident")
    wrong = files.manager.get(
        f"/v1/incidents/{other['id']}/attachments/{attachment['id']}/download"
    )
    assert (wrong.status_code, wrong.json()["detail"]) == (404, "Attachment not found")


def test_only_incident_managers_attach_or_remove_files(world, files, monkeypatch):
    added = files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    (attachment,) = added.json()["attachments"]
    one = f"{files.base}/attachments/{attachment['id']}?framework={FW}"
    handled = []
    reader = world.client("incident.read")
    with monkeypatch.context() as patch:
        patch.setattr(
            routes, "upload_inputs", lambda parts: handled.append(parts) or []
        )
        # The route policy refuses the reader before the form is read.
        refused = files.attach(reader, ("more.pdf", PDF, "application/pdf"))
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "incident.manage or incident.delete permission required",
    )
    assert handled == []
    assert reader.delete(one, headers=unsafe(reader)).status_code == 403
    deleter = world.client("incident.read", "incident.delete")
    with monkeypatch.context() as patch:
        patch.setattr(
            routes, "upload_inputs", lambda parts: handled.append(parts) or []
        )
        # incident.delete passes the route policy's gate; the route refuses
        # it before the form is read.
        attached = files.attach(deleter, ("more.pdf", PDF, "application/pdf"))
    assert handled == []
    for refused in (attached, deleter.delete(one, headers=unsafe(deleter))):
        assert (refused.status_code, refused.json()["detail"]) == (
            403,
            "incident.manage permission required",
        )
    # A write needs CSRF proof, and an account.
    no_token = files.manager.post(
        f"{files.base}/attachments",
        files=[("attachments", ("more.pdf", PDF, "application/pdf"))],
        headers={"Origin": "https://keen.example"},
    )
    assert no_token.status_code == 403
    anonymous = world.keen.client().post(
        f"{files.base}/attachments",
        files=[("attachments", ("more.pdf", PDF, "application/pdf"))],
    )
    assert anonymous.status_code in (401, 403)
    assert len(files.rows()) == 1 and len(files.stored()) == 1


@pytest.mark.parametrize(
    "parts,status,detail",
    [
        ([("report.pdf", b"MZ not a PDF", "application/pdf")], 400, INVALID),
        # The whole batch is checked before any file is written.
        (
            [("report.pdf", PDF, "application/pdf"), ("photo.png", PDF, "image/png")],
            400,
            INVALID,
        ),
        ([("tool.exe", b"MZ\x90\x00 rest", "application/x-msdownload")], 400, INVALID),
        (
            [("report.pdf", PDF, "application/pdf")] * 11,
            400,
            "At most 10 attachments are allowed",
        ),
        ([("empty.txt", b"", "text/plain")], 400, "Choose a file to attach"),
    ],
    ids=["mismatched", "one-bad-in-a-batch", "executable", "too-many", "empty"],
)
def test_refused_files_store_nothing(world, files, parts, status, detail):
    refused = files.attach(files.manager, *parts)
    assert (refused.status_code, refused.json()["detail"]) == (status, detail)
    assert files.rows() == [] and files.stored() == []


def test_size_limits_are_inclusive_and_shared_with_comments(world, files, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", len(PDF) - 1)
    large = files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    assert (large.status_code, large.json()["detail"]) == (
        413,
        "Incident attachment is too large",
    )
    assert files.rows() == [] and files.stored() == []
    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", len(PDF))
    ten = files.attach(files.manager, *[("report.pdf", PDF, "application/pdf")] * 10)
    assert ten.status_code == 200, ten.text
    assert len(files.rows()) == 10


def test_an_incident_holds_a_bounded_number_of_files(world, files, monkeypatch):
    monkeypatch.setattr(service, "FILES", dataclasses.replace(service.FILES, limit=2))
    assert files.attach(files.manager, ("a.pdf", PDF, "application/pdf")).status_code
    refused = files.attach(
        files.manager,
        ("b.pdf", PDF, "application/pdf"),
        ("c.pdf", PDF, "application/pdf"),
    )
    assert (refused.status_code, refused.json()["detail"]) == (
        400,
        "An incident holds up to 2 files",
    )
    # The refused files were stored before the count was read under the
    # incident's lock, and are queued for deletion.
    assert len(files.rows()) == 1 and len(files.stored()) == 3
    assert len(files.queued()) == 2


def test_files_reach_only_an_incident_that_exists(world, files):
    missing = files.attach(
        files.manager,
        ("a.pdf", PDF, "application/pdf"),
        incident_id=str(uuid.uuid4()),
    )
    assert (missing.status_code, missing.json()["detail"]) == (
        404,
        "Incident not found",
    )
    malformed = files.attach(
        files.manager, ("a.pdf", PDF, "application/pdf"), incident_id="not-a-uuid"
    )
    assert malformed.status_code == 400
    assert files.rows() == [] and files.stored() == []


def test_removing_a_file_queues_its_object(world, files):
    added = files.attach(
        files.manager,
        ("report.pdf", PDF, "application/pdf"),
        ("screen.png", PNG, "image/png"),
    ).json()["attachments"]
    uris = {row.id: row.storage_uri for row in files.rows()}
    first, second = (uris[uuid.UUID(a["id"])] for a in added)
    assert object_referenced(world.db, first)
    gone = files.manager.delete(
        f"{files.base}/attachments/{added[0]['id']}?framework={FW}",
        headers=unsafe(files.manager),
    )
    assert gone.status_code == 200, gone.text
    assert [a["id"] for a in gone.json()["attachments"]] == [added[1]["id"]]
    assert files.queued() == [first]
    assert not object_referenced(world.db, first)
    download = files.manager.get(f"{files.base}/attachments/{added[0]['id']}/download")
    assert download.status_code == 404
    again = files.manager.delete(
        f"{files.base}/attachments/{added[0]['id']}", headers=unsafe(files.manager)
    )
    assert again.status_code == 404
    (state,) = [
        row.before_state
        for row in world.db.query(EntityChangelog).filter_by(
            entity_type="incident", action="attachment_removed"
        )
    ]
    assert state["attachment"] == "report.pdf"
    # Deleting the incident queues the rest.
    deleter = world.client("incident.read", "incident.delete")
    removed = deleter.delete(
        f"{files.base}?expected_version={files.incident['version']}",
        headers=unsafe(deleter),
    )
    assert removed.status_code == 200, removed.text
    assert files.queued() == [first, second]
    assert files.rows() == []
    assert not object_referenced(world.db, second)


def test_a_storage_failure_names_no_location(world, files, monkeypatch):
    files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    (row,) = files.rows()

    def unavailable(bucket, key):
        raise OSError(f"cannot open {bucket}/{key} with secret-token")

    monkeypatch.setattr(record_files, "get_object_stream", unavailable)
    failed = files.manager.get(f"{files.base}/attachments/{row.id}/download")
    assert (failed.status_code, failed.json()) == (
        502,
        {"detail": "Failed to fetch the attachment from storage"},
    )


def test_a_failed_save_leaves_its_objects_for_cleanup(world, files, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("changelog unavailable")

    monkeypatch.setattr(service, "record_change", broken)
    failed = files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    assert failed.status_code == 500
    assert files.rows() == []
    # The object stored for the rolled-back request is queued for deletion.
    (written,) = files.stored()
    assert any(uri.endswith(written.name) for uri in files.queued())


def test_the_feature_switch_closes_attachments(world, files):
    files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    (row,) = files.rows()
    features.update(world.db, world.keen.user(role="admin"), 0, {"incidents": False})
    for response in (
        files.manager.get(f"{files.base}/attachments/{row.id}/download"),
        files.attach(files.manager, ("report.pdf", PDF, "application/pdf")),
    ):
        assert response.status_code == 404
    assert len(files.rows()) == 1


def test_an_incident_deleted_while_files_are_stored_takes_none(
    world, files, monkeypatch
):
    """Files are stored before the incident is locked; the incident is read
    again under the lock, and what was stored for the refused request is
    queued for deletion."""
    store = record_files.put_file

    def storing(*args, **kwargs):
        stored = store(*args, **kwargs)
        world.db.execute(
            text("DELETE FROM incidents WHERE id = :id"),
            {"id": uuid.UUID(files.incident["id"])},
        )
        world.db.commit()
        return stored

    monkeypatch.setattr(record_files, "put_file", storing)
    refused = files.attach(files.manager, ("report.pdf", PDF, "application/pdf"))
    assert (refused.status_code, refused.json()["detail"]) == (
        404,
        "Incident not found",
    )
    assert files.rows() == []
    (written,) = files.stored()
    assert any(uri.endswith(written.name) for uri in files.queued())
