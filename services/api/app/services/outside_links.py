"""Links from a record to outside pages, each with a title: an incident's
supplier status page, an asset's support ticket.

Each kind of record keeps its links in a table of its own, whose rows name the
record, the link's title and address, and its position in the list. A save
names the whole list, which replaces the record's links. Every address passes
the shared check for links a request stores (``mosp.security.urls``).
"""

from __future__ import annotations

import uuid
from typing import Any

from mosp.security.urls import external_url as validate_external_url
from mosp.services.text import clean_text
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.core.record_reference import reference


class UrlPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field("", max_length=256)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def _checked(cls, value: str) -> str:
        # The shared check answers None for a blank address.
        checked = validate_external_url(value)
        if not checked:
            raise ValueError("A link needs an address")
        return checked


def links_of(
    db: Session, model: Any, owner: str, owner_id: uuid.UUID, *, limit: int
) -> list[Any]:
    """The record's links, in the order they were saved."""
    return (
        db.query(model)
        .filter(getattr(model, owner) == owner_id)
        .order_by(model.position, model.id)
        .limit(limit)
        .all()
    )


def described(
    db: Session, model: Any, owner: str, owner_id: uuid.UUID, *, limit: int
) -> list[dict[str, Any]]:
    """The record's links as its page shows them."""
    return [
        reference(link, "title", "url")
        for link in links_of(db, model, owner, owner_id, limit=limit)
    ]


def replace_links(
    db: Session, model: Any, owner: str, owner_id: uuid.UUID, links: list[UrlPayload]
) -> None:
    """Make ``links`` the record's links, in their order."""
    db.query(model).filter(getattr(model, owner) == owner_id).delete(
        synchronize_session=False
    )
    for position, link in enumerate(links):
        db.add(
            model(
                **{owner: owner_id},
                title=clean_text(
                    link.title, max_len=256, single_line=True, label="link title"
                ),
                url=link.url,
                position=position,
            )
        )
    db.flush()
