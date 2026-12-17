"""Groups and permissions: the permission catalogue, groups, their members
and what they grant."""

from __future__ import annotations

import uuid

from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.security.auth import ROLE_ADMIN, ROLE_NORMAL
from mosp.security.permissions import (
    bump_authz_versions,
    normalize_group_description,
    normalize_group_name,
    normalize_permission_codes,
)
from mosp.security.roles import (
    count_effective_admins,
    lock_admin_changes,
    normalize_role,
)
from mosp.services.errors import DomainError
from sqlalchemy import distinct, func
from sqlalchemy.orm import Session

from app.db.models import Group, Permission, User, group_permissions, user_groups
from app.schemas import (
    GroupCreatePayload,
    GroupDetailOut,
    GroupMembersPayload,
    GroupOut,
    GroupPermissionsPayload,
    GroupUpdatePayload,
    PermissionCreatePayload,
    PermissionOut,
)


def _group_member_ids(db: Session, group_id: uuid.UUID) -> list[uuid.UUID]:
    return [
        uid
        for (uid,) in db.query(user_groups.c.user_id)
        .filter(user_groups.c.group_id == group_id)
        .all()
    ]


def admin_list_permissions(*, user, db: Session) -> list[PermissionOut]:
    perms = db.query(Permission).order_by(Permission.code.asc()).all()
    return [
        PermissionOut(
            id=p.id,
            code=p.code,
            description=p.description,
            created_at=p.created_at,
        )
        for p in perms
    ]


def admin_create_permission(
    *, payload: PermissionCreatePayload, user, db: Session
) -> PermissionOut:
    code = (payload.code or "").strip()
    if not code:
        raise DomainError(status_code=400, detail="Permission code is required")
    if any(ch.isspace() for ch in code):
        raise DomainError(
            status_code=400, detail="Permission code cannot contain whitespace"
        )
    if code == "*":
        # A permission snapshot holds "*" for an administrator, so an account
        # granted a permission of that name would pass every permission check.
        raise DomainError(status_code=400, detail='The permission code "*" is reserved')

    existing = db.query(Permission).filter(Permission.code == code).one_or_none()
    if existing:
        raise DomainError(status_code=400, detail="Permission code already exists")

    p = Permission(code=code, description=(payload.description or None))
    db.add(p)
    db.commit()
    db.refresh(p)
    return PermissionOut(
        id=p.id, code=p.code, description=p.description, created_at=p.created_at
    )


def admin_list_groups(*, user, db: Session) -> list[GroupOut]:
    rows = (
        db.query(
            Group,
            func.count(distinct(user_groups.c.user_id)).label("member_count"),
            func.count(distinct(group_permissions.c.permission_id)).label(
                "permission_count"
            ),
        )
        .outerjoin(user_groups, user_groups.c.group_id == Group.id)
        .outerjoin(group_permissions, group_permissions.c.group_id == Group.id)
        .group_by(Group.id)
        .order_by(Group.name.asc())
        .all()
    )

    out: list[GroupOut] = []
    for g, member_count, perm_count in rows:
        out.append(
            GroupOut(
                id=g.id,
                name=g.name,
                description=g.description,
                role=g.role,
                created_at=g.created_at,
                member_count=int(member_count or 0),
                permission_count=int(perm_count or 0),
            )
        )
    return out


def admin_create_group(*, payload: GroupCreatePayload, user, db: Session) -> GroupOut:
    name = normalize_group_name(payload.name)
    if not name:
        raise DomainError(status_code=400, detail="Group name is required")

    if db.query(Group.id).filter(Group.name == name).first():
        raise DomainError(status_code=400, detail="Group name already exists")

    role = normalize_role(payload.role)
    if role == "inherit":
        # Only users can inherit.
        role = None
    if payload.role is not None and (payload.role or "").strip() and role is None:
        raise DomainError(
            status_code=400, detail="group role must be 'admin', 'normal', or blank"
        )

    g = Group(
        name=name,
        description=normalize_group_description(payload.description),
        role=(
            ROLE_ADMIN
            if role == ROLE_ADMIN
            else (ROLE_NORMAL if role == ROLE_NORMAL else None)
        ),
    )
    db.add(g)
    db.commit()
    db.refresh(g)
    return GroupOut(
        id=g.id,
        name=g.name,
        description=g.description,
        role=g.role,
        created_at=g.created_at,
        member_count=0,
        permission_count=0,
    )


def admin_get_group(*, group_id: str, user, db: Session) -> GroupDetailOut:
    gid = _try_uuid(group_id)
    if not gid:
        raise DomainError(status_code=400, detail="group_id must be a UUID")

    g = db.query(Group).filter(Group.id == gid).one_or_none()
    if not g:
        raise DomainError(status_code=404, detail="Group not found")

    user_ids = [
        uid
        for (uid,) in db.query(user_groups.c.user_id)
        .filter(user_groups.c.group_id == gid)
        .all()
    ]
    perm_codes = [
        code
        for (code,) in (
            db.query(Permission.code)
            .join(group_permissions, Permission.id == group_permissions.c.permission_id)
            .filter(group_permissions.c.group_id == gid)
            .order_by(Permission.code.asc())
            .all()
        )
    ]

    return GroupDetailOut(
        id=g.id,
        name=g.name,
        description=g.description,
        role=g.role,
        created_at=g.created_at,
        user_ids=user_ids,
        permission_codes=perm_codes,
    )


def admin_update_group(
    *, group_id: str, payload: GroupUpdatePayload, user, db: Session
) -> GroupDetailOut:
    gid = _try_uuid(group_id)
    if not gid:
        raise DomainError(status_code=400, detail="group_id must be a UUID")

    lock_admin_changes(db)

    g = db.query(Group).filter(Group.id == gid).one_or_none()
    if not g:
        raise DomainError(status_code=404, detail="Group not found")
    affected_user_ids = _group_member_ids(db, gid)

    if payload.name is not None:
        name = normalize_group_name(payload.name)
        if not name:
            raise DomainError(status_code=400, detail="Group name is required")
        existing = (
            db.query(Group.id).filter(Group.name == name, Group.id != gid).first()
        )
        if existing:
            raise DomainError(status_code=400, detail="Group name already exists")
        g.name = name

    if payload.description is not None:
        g.description = normalize_group_description(payload.description)

    if payload.role is not None:
        raw = (payload.role or "").strip()
        if not raw:
            # Allow clearing the group role.
            new_role = None
        else:
            nr = normalize_role(raw)
            if nr not in (ROLE_ADMIN, ROLE_NORMAL):
                raise DomainError(
                    status_code=400,
                    detail="group role must be 'admin', 'normal', or blank",
                )
            new_role = nr

        was_admin = (g.role or "") == ROLE_ADMIN
        g.role = new_role
        db.flush()
        if was_admin and new_role != ROLE_ADMIN and count_effective_admins(db) == 0:
            db.rollback()
            raise DomainError(400, "Cannot remove the last effective admin")

    db.add(g)
    bump_authz_versions(db, affected_user_ids)
    db.commit()
    db.refresh(g)
    return admin_get_group(group_id=str(gid), user=user, db=db)


def admin_delete_group(*, group_id: str, user, db: Session) -> dict:
    gid = _try_uuid(group_id)
    if not gid:
        raise DomainError(status_code=400, detail="group_id must be a UUID")

    lock_admin_changes(db)

    g = db.query(Group).filter(Group.id == gid).one_or_none()
    if not g:
        raise DomainError(status_code=404, detail="Group not found")

    affected_user_ids = _group_member_ids(db, gid)

    was_admin = (g.role or "") == ROLE_ADMIN
    db.delete(g)
    db.flush()
    if was_admin and count_effective_admins(db) == 0:
        db.rollback()
        raise DomainError(400, "Cannot remove the last effective admin")
    bump_authz_versions(db, affected_user_ids)
    db.commit()
    return {"ok": True}


def admin_set_group_members(
    *, group_id: str, payload: GroupMembersPayload, user, db: Session
) -> GroupDetailOut:
    gid = _try_uuid(group_id)
    if not gid:
        raise DomainError(status_code=400, detail="group_id must be a UUID")

    lock_admin_changes(db)

    g = db.query(Group).filter(Group.id == gid).one_or_none()
    if not g:
        raise DomainError(status_code=404, detail="Group not found")

    ids = sorted(set(payload.user_ids or []))
    if ids:
        found = {uid for (uid,) in db.query(User.id).filter(User.id.in_(ids)).all()}
        missing = [str(uid) for uid in ids if uid not in found]
        if missing:
            raise DomainError(status_code=400, detail={"missing_user_ids": missing})

    old_user_ids = _group_member_ids(db, gid)

    db.execute(user_groups.delete().where(user_groups.c.group_id == gid))
    if ids:
        rows = [{"user_id": uid, "group_id": gid} for uid in ids]
        db.execute(user_groups.insert(), rows)

    db.flush()
    if (g.role or "") == ROLE_ADMIN and count_effective_admins(db) == 0:
        db.rollback()
        raise DomainError(400, "Cannot remove the last effective admin")

    bump_authz_versions(db, set(old_user_ids) | set(ids))
    db.commit()
    return admin_get_group(group_id=str(gid), user=user, db=db)


def admin_set_group_permissions(
    *, group_id: str, payload: GroupPermissionsPayload, user, db: Session
) -> GroupDetailOut:
    gid = _try_uuid(group_id)
    if not gid:
        raise DomainError(status_code=400, detail="group_id must be a UUID")

    # Membership changes take the same lock, so the members whose permission
    # snapshots this change invalidates are read after any change in progress.
    lock_admin_changes(db)

    g = db.query(Group).filter(Group.id == gid).one_or_none()
    if not g:
        raise DomainError(status_code=404, detail="Group not found")
    affected_user_ids = _group_member_ids(db, gid)

    codes = normalize_permission_codes(payload.permission_codes or [])
    perm_ids: list[uuid.UUID] = []

    if codes:
        perms = db.query(Permission).filter(Permission.code.in_(codes)).all()
        by_code = {p.code: p for p in perms}
        missing = [c for c in codes if c not in by_code]
        if missing:
            raise DomainError(
                status_code=400, detail={"missing_permission_codes": missing}
            )
        perm_ids = [by_code[c].id for c in codes]

    db.execute(group_permissions.delete().where(group_permissions.c.group_id == gid))
    if perm_ids:
        rows = [{"group_id": gid, "permission_id": pid} for pid in perm_ids]
        db.execute(group_permissions.insert(), rows)

    bump_authz_versions(db, affected_user_ids)
    db.commit()
    return admin_get_group(group_id=str(gid), user=user, db=db)
