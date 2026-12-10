"""Final-report validation, storage and audit metadata."""

import os
import uuid
from typing import BinaryIO

from mosp.core.datetime_utils import utc_now_naive as utcnow
from mosp.services.errors import DomainError
from mosp.services.uploads import upload_size
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import track_unpublished_object
from app.security.request_policy import MAX_FILE_UPLOAD
from app.services import evidence_retention
from app.services.audits.access import editable_audit_or_404
from app.services.audits.serializers import report_dict
from app.services.audits.validation import require_mutable_audit
from app.storage.filenames import kept_filename, safe_download_ext
from app.storage.s3 import put_file

MAX_REPORT_BYTES = MAX_FILE_UPLOAD


def save_final_report(
    *,
    audit_id: str,
    db: Session,
    user: User,
    filename: str | None,
    content_type: str | None,
    content: BinaryIO,
):
    # The edit lock makes a concurrent replacement or deletion retire this
    # report in turn.
    a = editable_audit_or_404(db, user, audit_id)
    require_mutable_audit(a)
    filename = kept_filename(filename, "audit-report")
    content_type = content_type or "application/octet-stream"
    size = upload_size(content)
    if not size:
        raise DomainError(status_code=400, detail="Uploaded file is empty")
    if size > MAX_REPORT_BYTES:
        raise DomainError(status_code=413, detail="Final report is too large")
    ext = safe_download_ext(os.path.splitext(filename)[1])
    key = f"audit-reports/{a.id}/{uuid.uuid4()}{ext}"
    stored = put_file(key, content, content_type)
    track_unpublished_object(db, stored.uri)

    evidence_retention.queue_object(
        db, a.final_report_storage_uri
    )  # replaced report is unreachable
    now = utcnow()
    a.final_report_storage_uri = stored.uri
    a.final_report_filename = filename or "audit-report"
    a.final_report_content_type = content_type
    a.final_report_sha256 = stored.sha256
    a.final_report_size_bytes = stored.size_bytes
    a.final_report_uploaded_at = now
    a.final_report_uploaded_by_user_id = user.id
    a.updated_at = now
    db.add(a)
    db.commit()
    db.refresh(a)
    return {"ok": True, "final_report": report_dict(a)}
