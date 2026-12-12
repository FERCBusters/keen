"""Every attachment is checked by one shared helper.

Posts on evidence threads, incidents and assets take attachments under one
set of rules: how many files, how large, and whether each file's content is
of the type it declares (``app.services.attachments``). Records that keep
files of their own hand their uploads to the shared store
(``app.services.record_files.store``), which checks them with that helper. A module that read uploaded
files itself, or kept its own list of file signatures, would drift from those
rules, and the copy that drifts is the one that admits a file the others
refuse. These contracts refuse such a module anywhere in the API, and prove
they would find one.
"""

from __future__ import annotations

import ast
import io
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.services import attachments
from mosp.api.uploads import upload_inputs
from mosp.services.errors import DomainError
from starlette.datastructures import UploadFile

from tests.source_tree import API

HOME = "services/attachments.py"
# The names only the shared helper may define.
SHARED_NAMES = {"valid_file_magic", "MAX_ATTACHMENTS", "MAX_ATTACHMENT_BYTES"}


def _imports_upload(tree: ast.AST) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "mosp.services.uploads"
        and any(alias.name == "Upload" for alias in node.names)
        for node in ast.walk(tree)
    )


def _shared_store(call: ast.Call) -> bool:
    """A call of ``record_files.store``, which checks what it is handed."""
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "store"
        and getattr(func.value, "id", None) == "record_files"
    )


def _offences(tree: ast.AST, label: str, *, adapter: bool = False) -> set[str]:
    """Where a module checks or reads uploaded files without the shared helper.

    An HTTP adapter hands uploads on to an operation, which must check them.
    """
    found = set()
    handles_uploads = _imports_upload(tree)
    uses_helper = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in SHARED_NAMES:
            found.add(f"{label}:{node.lineno} defines {node.name}")
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in SHARED_NAMES:
                    found.add(f"{label}:{node.lineno} defines {target.id}")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, bytes)
            and node.value.startswith(b"%PDF")
        ):
            found.add(f"{label}:{node.lineno} keeps file signatures")
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            uses_helper |= name == "checked_attachments" or _shared_store(node)
            # An Upload is read through its ``read`` callable.
            if handles_uploads and name == "read":
                found.add(f"{label}:{node.lineno} reads an upload itself")
    if handles_uploads and not uses_helper and not adapter:
        found.add(f"{label} takes uploads without checked_attachments")
    return found


def test_the_detector_finds_a_hand_rolled_check():
    hand_rolled = (
        "from mosp.services.uploads import Upload\n"
        "def store(files: list[Upload]):\n"
        "    for upload in files:\n"
        "        data = upload.read(10)\n"
        "        if data.startswith(b'%PDF-'):\n"
        "            keep(data)\n"
    )
    assert _offences(ast.parse(hand_rolled), "bad") == {
        "bad:4 reads an upload itself",
        "bad:5 keeps file signatures",
        "bad takes uploads without checked_attachments",
    }
    copied = "MAX_ATTACHMENT_BYTES = 1\ndef valid_file_magic(data):\n    return True\n"
    assert _offences(ast.parse(copied), "copy") == {
        "copy:1 defines MAX_ATTACHMENT_BYTES",
        "copy:2 defines valid_file_magic",
    }
    shared = (
        "from mosp.services.uploads import Upload\n"
        "def store(files: list[Upload]):\n"
        "    with checked_attachments(files, prefix='x', noun='File') as staged:\n"
        "        keep(staged)\n"
    )
    assert _offences(ast.parse(shared), "good") == set()
    handed_on = (
        "from mosp.services.uploads import Upload\n"
        "def attach(files: list[Upload]):\n"
        "    return record_files.store(db, FILES, owner, files)\n"
    )
    assert _offences(ast.parse(handed_on), "kept") == set()
    # Another module's store is no shared check.
    elsewhere = handed_on.replace("record_files.store", "boxes.store")
    assert _offences(ast.parse(elsewhere), "boxes") == {
        "boxes takes uploads without checked_attachments"
    }
    # An adapter passes uploads on, but never reads one itself.
    assert _offences(ast.parse(hand_rolled), "route", adapter=True) == {
        "route:4 reads an upload itself",
        "route:5 keeps file signatures",
    }


def test_no_module_checks_or_reads_attachments_but_the_shared_helper():
    app = API / "app"
    offences: set[str] = set()
    takers = set()
    for path in sorted(app.rglob("*.py")):
        label = path.relative_to(app).as_posix()
        if label == HOME:
            continue
        tree = ast.parse(path.read_text())
        adapter = label.startswith("api/")
        offences |= _offences(tree, label, adapter=adapter)
        if _imports_upload(tree) and not adapter:
            takers.add(label)
    assert sorted(offences) == []
    # The record kinds that take attachments today: a new one joins the check.
    assert takers == {
        "services/comments/threads.py",
        "services/incidents.py",
        "services/isms/assets.py",
        "services/isms/licenses.py",
        "services/record_files.py",
    }


def _upload(name: str, data: bytes, content_type: str):
    return SimpleNamespace(
        filename=name, content_type=content_type, read=Mock(return_value=data)
    )


def test_every_file_is_checked_before_the_block_runs():
    files = [
        _upload("good.pdf", b"%PDF-1.7 fixture", "application/pdf"),
        _upload("bad.png", b"%PDF-1.7 fixture", "image/png"),
    ]
    entered = Mock()
    with pytest.raises(DomainError) as refused:
        with attachments.checked_attachments(files, prefix="t_", noun="File"):
            entered()
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        attachments.INVALID_TYPE,
    )
    entered.assert_not_called()


def test_a_large_file_is_read_only_one_byte_past_the_limit(monkeypatch):
    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", 16)
    stream = io.BytesIO(b"%PDF-1.7\n" + b"x" * 400)
    files = upload_inputs([UploadFile(stream, filename="large.pdf")])
    with pytest.raises(DomainError) as refused:
        with attachments.checked_attachments(files, prefix="t_", noun="Big file"):
            pass  # pragma: no cover - the check refuses the file first
    assert (refused.value.status_code, refused.value.detail) == (
        413,
        "Big file is too large",
    )
    assert stream.tell() == 17


def test_checked_copies_are_removed_however_the_block_ends():
    seen: list[Path] = []
    files = [
        _upload("a.txt", b"first file", "text/plain"),
        _upload("empty.txt", b"", "text/plain"),
        _upload("b.csv", b"a,b\n1,2\n", "text/csv"),
    ]
    with pytest.raises(RuntimeError):
        with attachments.checked_attachments(files, prefix="t_", noun="File") as kept:
            seen = [file.path for file in kept]
            assert [(f.filename, f.path.read_bytes()) for f in kept] == [
                ("a.txt", b"first file"),
                ("b.csv", b"a,b\n1,2\n"),
            ]
            raise RuntimeError(str(uuid.uuid4()))
    assert seen and not any(path.exists() for path in seen)


def test_more_files_than_allowed_are_refused_before_any_is_read():
    files = [_upload("a.txt", b"text", "text/plain")] * (
        attachments.MAX_ATTACHMENTS + 1
    )
    with pytest.raises(DomainError) as refused:
        with attachments.checked_attachments(files, prefix="t_", noun="File"):
            pass  # pragma: no cover - refused first
    assert refused.value.status_code == 400
    files[0].read.assert_not_called()
