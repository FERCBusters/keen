"""HTTP adapters for ISMS assets, their licences, locations, people and files."""

from __future__ import annotations

import uuid

from fastapi import Depends, Request, Response
from fastapi.responses import StreamingResponse
from mosp.api.routing import Router
from mosp.api.uploads import upload_inputs
from mosp.services.context import ChangeContext
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.dependencies.guards import require_isms_manage, require_isms_read
from app.core.config import settings
from app.db.session import get_db
from app.services.isms import assets as service
from app.services.isms import licenses
from app.services.isms.schemas import (
    AssetAssignmentPayload,
    AssetCategoryPayload,
    AssetLocationPayload,
    AssetPayload,
    AssetSubcategoryPayload,
    LicensePayload,
)
from app.storage.filenames import attachment_media_type

router = Router()


@router.get("/v1/isms/asset-categories")
def list_asset_categories(
    user=Depends(require_isms_read), db: Session = Depends(get_db)
):
    return service.list_asset_categories(user=user, db=db)


@router.post("/v1/isms/asset-categories")
def create_asset_category(
    payload: AssetCategoryPayload,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.create_asset_category(payload=payload, user=user, db=db)


@router.post("/v1/isms/asset-subcategories")
def create_asset_subcategory(
    payload: AssetSubcategoryPayload,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.create_asset_subcategory(payload=payload, user=user, db=db)


@router.get("/v1/isms/licenses")
def list_licenses(
    q: str = "",
    term: str = "",
    framework: str = settings.default_framework_slug,
    limit: int = 500,
    offset: int = 0,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return licenses.list_licenses(
        q=q,
        term=term,
        framework=framework,
        limit=limit,
        offset=offset,
        user=user,
        db=db,
    )


@router.post("/v1/isms/licenses")
def create_license(
    payload: LicensePayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return licenses.create_license(
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.get("/v1/isms/licenses/{license_id}")
def get_license(
    license_id: str,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return licenses.get_license(license_id=license_id, user=user, db=db)


@router.patch("/v1/isms/licenses/{license_id}")
def update_license(
    license_id: str,
    payload: LicensePayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return licenses.update_license(
        license_id=license_id,
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.delete("/v1/isms/licenses/{license_id}")
def delete_license(
    license_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return licenses.delete_license(
        license_id=license_id,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.post("/v1/isms/licenses/{license_id}/code")
def reveal_license_code(
    license_id: str,
    request: Request,
    response: Response,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    """The licence's code, for an ISMS manager; nothing keeps a copy."""
    response.headers["Cache-Control"] = "no-store"
    return licenses.reveal_code(
        license_id=license_id,
        context=ChangeContext(method=request.method, path=request.url.path),
        user=user,
        db=db,
    )


@router.post("/v1/isms/licenses/{license_id}/attachments")
async def add_license_attachments(
    license_id: str,
    request: Request,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    """Keep the form's ``attachments`` files with the licence."""
    # The guard has refused anyone but an ISMS manager before the form is read.
    form = await request.form()
    files = upload_inputs(form.getlist("attachments"))
    context = ChangeContext(method=request.method, path=request.url.path)
    # Reading, checking and storing the files runs in the thread pool.
    return await run_in_threadpool(
        lambda: licenses.add_attachments(
            license_id=license_id, files=files, user=user, db=db, context=context
        )
    )


@router.get("/v1/isms/licenses/{license_id}/attachments/{attachment_id}/download")
def download_license_attachment(
    license_id: str,
    attachment_id: str,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    result = licenses.download_attachment(
        license_id=license_id, attachment_id=attachment_id, user=user, db=db
    )
    return StreamingResponse(
        result.content,
        media_type=attachment_media_type(result.content_type),
        headers=result.attributes,
    )


@router.delete("/v1/isms/licenses/{license_id}/attachments/{attachment_id}")
def remove_license_attachment(
    license_id: str,
    attachment_id: str,
    request: Request,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return licenses.remove_attachment(
        license_id=license_id,
        attachment_id=attachment_id,
        user=user,
        db=db,
        context=ChangeContext(method=request.method, path=request.url.path),
    )


@router.get("/v1/isms/asset-locations")
def list_asset_locations(
    user=Depends(require_isms_read), db: Session = Depends(get_db)
):
    return service.list_asset_locations(user=user, db=db)


@router.post("/v1/isms/asset-locations")
def create_asset_location(
    payload: AssetLocationPayload,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.create_asset_location(payload=payload, user=user, db=db)


@router.patch("/v1/isms/asset-locations/{location_id}")
def update_asset_location(
    location_id: str,
    payload: AssetLocationPayload,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.update_asset_location(
        location_id=location_id, payload=payload, user=user, db=db
    )


@router.delete("/v1/isms/asset-locations/{location_id}")
def delete_asset_location(
    location_id: str,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.delete_asset_location(location_id=location_id, user=user, db=db)


@router.post("/v1/isms/assets")
def create_asset(
    payload: AssetPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.create_asset(
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.get("/v1/isms/assets")
def list_assets(
    q: str = "",
    framework: str = settings.default_framework_slug,
    category_id: str = "",
    subcategory_id: str = "",
    status: str = "",
    location_id: str = "",
    limit: int = 500,
    offset: int = 0,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return service.list_assets(
        q=q,
        framework=framework,
        category_id=category_id,
        subcategory_id=subcategory_id,
        status=status,
        location_id=location_id,
        limit=limit,
        offset=offset,
        user=user,
        db=db,
    )


@router.get("/v1/isms/assets/{asset_id}")
def get_asset(
    asset_id: str,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return service.get_asset(asset_id=asset_id, framework=framework, user=user, db=db)


@router.patch("/v1/isms/assets/{asset_id}")
def update_asset(
    asset_id: str,
    payload: AssetPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.update_asset(
        asset_id=asset_id,
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.delete("/v1/isms/assets/{asset_id}")
def delete_asset(
    asset_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.delete_asset(
        asset_id=asset_id,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.put("/v1/isms/assets/{asset_id}/assignments/{person_id}")
def assign_asset(
    asset_id: str,
    person_id: uuid.UUID,
    payload: AssetAssignmentPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.assign(
        asset_id=asset_id,
        person_id=person_id,
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.delete("/v1/isms/assets/{asset_id}/assignments/{person_id}")
def unassign_asset(
    asset_id: str,
    person_id: uuid.UUID,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.unassign(
        asset_id=asset_id,
        person_id=person_id,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.post("/v1/isms/assets/{asset_id}/attachments")
async def add_asset_attachments(
    asset_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    """Keep the form's ``attachments`` files with the asset."""
    # The guard has refused anyone but an ISMS manager before the form is read.
    form = await request.form()
    files = upload_inputs(form.getlist("attachments"))
    context = ChangeContext(method=request.method, path=request.url.path)
    # Reading, checking and storing the files runs in the thread pool.
    return await run_in_threadpool(
        lambda: service.add_attachments(
            asset_id=asset_id,
            files=files,
            framework=framework,
            user=user,
            db=db,
            context=context,
        )
    )


@router.get("/v1/isms/assets/{asset_id}/attachments/{attachment_id}/download")
def download_asset_attachment(
    asset_id: str,
    attachment_id: str,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    result = service.download_attachment(
        asset_id=asset_id, attachment_id=attachment_id, user=user, db=db
    )
    return StreamingResponse(
        result.content,
        media_type=attachment_media_type(result.content_type),
        headers=result.attributes,
    )


@router.delete("/v1/isms/assets/{asset_id}/attachments/{attachment_id}")
def remove_asset_attachment(
    asset_id: str,
    attachment_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.remove_attachment(
        asset_id=asset_id,
        attachment_id=attachment_id,
        framework=framework,
        user=user,
        db=db,
        context=ChangeContext(method=request.method, path=request.url.path),
    )
