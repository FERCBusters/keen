"""Files people attach to records: one set of checks for every kind of record.

Posts on evidence threads and incidents take attachments under the same rules:
at most ``MAX_ATTACHMENTS`` files in one request, each at most
``MAX_ATTACHMENT_BYTES``, whose content must be of the type it declares
(``valid_file_magic``). Every file in a request is read and checked before any
is stored, each written to a private temporary directory as it is read, so a
batch is never held in memory together and one refused file stores none.
Each caller stores the checked files where its records keep them.

``tests/test_attachment_checks.py`` refuses a module that reads uploaded files
or checks their types any other way.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from mosp.services.errors import DomainError
from mosp.services.uploads import Upload

MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 40 * 1024 * 1024
INVALID_TYPE = "Invalid file type: file content does not match declared content-type"


@dataclass(frozen=True)
class Checked:
    """One uploaded file that passed the checks, waiting on disk to be stored."""

    path: Path
    filename: str
    content_type: str


@contextmanager
def checked_attachments(
    files: list[Upload], *, prefix: str, noun: str
) -> Iterator[list[Checked]]:
    """The files of one request, each checked, while the caller stores them.

    Empty parts are left out. A file over the size limit is refused with 413
    as ``noun`` ("Comment attachment"), and one whose content does not match
    its declared type with 400, before anything is stored. The checked copies
    are removed when the block ends, however it ends.
    """
    if len(files) > MAX_ATTACHMENTS:
        raise DomainError(400, f"At most {MAX_ATTACHMENTS} attachments are allowed")
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        staged: list[Checked] = []
        for index, upload in enumerate(files):
            # One byte past the limit shows a file is too large without
            # reading the rest of it.
            data = upload.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise DomainError(413, f"{noun} is too large")
            if not data:
                continue
            if not valid_file_magic(data, upload.content_type, upload.filename):
                raise DomainError(400, INVALID_TYPE)
            path = Path(temporary) / str(index)
            path.write_bytes(data)
            staged.append(Checked(path, upload.filename, upload.content_type))
            del data
        yield staged


# Each allowed type with its leading bytes, or None for text checked as UTF-8.
_SIGNATURES: tuple[tuple[bytes | None, frozenset[str], frozenset[str]], ...] = (
    (b"%PDF-", frozenset({"application/pdf"}), frozenset({".pdf"})),
    (b"\x89PNG\r\n\x1a\n", frozenset({"image/png"}), frozenset({".png"})),
    (
        b"\xff\xd8\xff",
        frozenset({"image/jpeg", "image/jpg"}),
        frozenset({".jpg", ".jpeg"}),
    ),
    (b"GIF87a", frozenset({"image/gif"}), frozenset({".gif"})),
    (b"GIF89a", frozenset({"image/gif"}), frozenset({".gif"})),
    (
        b"PK\x03\x04",
        frozenset(
            {
                "application/zip",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            }
        ),
        frozenset({".zip", ".docx", ".xlsx", ".pptx"}),
    ),
    (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
        frozenset(
            {
                "application/msword",
                "application/vnd.ms-word.document.82",
                "application/vnd.ms-excel",
            }
        ),
        frozenset({".doc", ".xls"}),
    ),
    (
        None,
        frozenset({"text/plain", "text/csv", "text/xml", "application/json"}),
        frozenset({".txt", ".csv", ".xml", ".json", ".yml", ".yaml"}),
    ),
    (None, frozenset({"text/html"}), frozenset({".html", ".htm"})),
)


def valid_file_magic(data: bytes, content_type: str, filename: str) -> bool:
    """Whether a file's content is of the type it declares.

    A file declared only as ``application/octet-stream`` (or with no type) is
    judged by its extension instead. Text types need UTF-8 text, or an
    extension of the type.
    """
    if len(data) < 4:
        return False
    ext = os.path.splitext(filename)[1].lower()

    def matches(magic: bytes | None, exts: frozenset[str]) -> bool:
        if magic is not None:
            return data.startswith(magic)
        try:
            data[:1024].decode("utf-8")
            return True
        except UnicodeDecodeError:
            return ext in exts

    if any(
        content_type in types and matches(magic, exts)
        for magic, types, exts in _SIGNATURES
    ):
        return True
    if content_type in ("", "application/octet-stream"):
        return any(
            ext in exts and (magic is None or data.startswith(magic))
            for magic, _types, exts in _SIGNATURES
        )
    return False
