"""Every record that names a stored object keeps it from the cleanup worker.

Objects queued for deletion (a replaced file, a removed attachment, an object
a rolled-back request stored) are deleted only while no record references
them (``evidence_retention.object_referenced``). A table that stored object
URIs without joining that check would have its objects deleted under it
whenever another path queued the same object, so every column holding one is
checked here, and the check is shown to find a column left out.
"""

import inspect

from app.db.session import Base
from app.services import evidence_retention

# The cleanup queue names the objects it deletes.
QUEUE = "evidence_object_cleanup"


def _uri_columns(metadata) -> set[tuple[str, str]]:
    return {
        (table.name, column.name)
        for table in metadata.tables.values()
        for column in table.columns
        if table.name != QUEUE
        and (column.name == "storage_uri" or column.name.endswith("_storage_uri"))
    }


def _unchecked(columns: set[tuple[str, str]], source: str) -> list[str]:
    return sorted(
        f"{table}.{column}"
        for table, column in columns
        if f"FROM {table} WHERE {column}=:uri" not in source
    )


SOURCE = inspect.getsource(evidence_retention.object_referenced)


def test_the_detector_finds_a_table_the_cleanup_check_leaves_out():
    columns = {("incident_attachments", "storage_uri")}
    assert _unchecked(columns, SOURCE) == []
    left_out = SOURCE.replace(
        "UNION ALL SELECT 1 FROM incident_attachments WHERE storage_uri=:uri", ""
    )
    assert _unchecked(columns, left_out) == ["incident_attachments.storage_uri"]


def test_every_stored_object_column_keeps_its_objects():
    columns = _uri_columns(Base.metadata)
    assert {
        ("artifacts", "storage_uri"),
        ("audits", "final_report_storage_uri"),
        ("incident_attachments", "storage_uri"),
        ("isms_asset_attachments", "storage_uri"),
        ("isms_license_attachments", "storage_uri"),
    } <= columns
    assert _unchecked(columns, SOURCE) == []
