from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from ..auth.dependencies import current_session
from ..auth.sessions import Session
from ..config import get_settings
from ..core.errors import AppError, NotPermitted
from .profile import Branding, ClientProfile, Colors, load_profile, save_profile

router = APIRouter(tags=["client profile"])

LOGO_TYPES = {
    "image/png": ".png",
    "image/svg+xml": ".svg",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
}
MAX_LOGO_BYTES = 2 * 1024 * 1024


class AssetNotFound(AppError):
    status_code = 404
    code = "not_found"


class BadBrandingRequest(AppError):
    status_code = 400
    code = "bad_branding_request"


class BrandingUpdate(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=120)
    app_title: str | None = Field(default=None, min_length=1, max_length=80)
    app_subtitle: str | None = Field(default=None, min_length=1, max_length=160)
    mark_text: str | None = Field(default=None, min_length=1, max_length=8)
    brand: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    brand_dark: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    brand_light: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    brand_soft: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


def require_admin(session: Annotated[Session, Depends(current_session)]) -> Session:
    if "ADMIN" not in session.principal.roles:
        raise NotPermitted("Only an administrator can change branding.")
    return session


def _reload_profile(request: Request) -> ClientProfile:
    folder = get_settings().client_profile.resolve()
    profile = load_profile(folder)
    request.app.state.profile = profile
    return profile


@router.get("/config/client")
async def client_config(request: Request) -> dict[str, object]:
    """Branding, country and role labels for the frontend; public, so it can show before login."""
    return request.app.state.profile.public()


@router.put("/config/client/branding")
async def update_branding(
    request: Request,
    body: BrandingUpdate,
    _: Session = Depends(require_admin),
) -> dict[str, object]:
    """Update org name / titles / colors in clients/<client>/client.json (no DB)."""
    folder = get_settings().client_profile.resolve()
    current = load_profile(folder)
    colors = current.branding.colors
    branding = Branding(
        app_title=body.app_title or current.branding.app_title,
        app_subtitle=body.app_subtitle or current.branding.app_subtitle,
        mark_text=body.mark_text or current.branding.mark_text,
        logo=current.branding.logo,
        colors=Colors(
            brand=body.brand or colors.brand,
            brand_dark=body.brand_dark or colors.brand_dark,
            brand_light=body.brand_light or colors.brand_light,
            brand_soft=body.brand_soft or colors.brand_soft,
        ),
    )
    updated = ClientProfile(
        name=body.name or current.name,
        country_code=current.country_code,
        branding=branding,
        identity=current.identity,
        roles=current.roles,
    )
    save_profile(folder, updated)
    return _reload_profile(request).public()


@router.post("/config/client/logo")
async def upload_logo(
    request: Request,
    file: UploadFile = File(...),
    _: Session = Depends(require_admin),
) -> dict[str, object]:
    """Replace the profile logo file and point branding.logo at it (also used by the loader)."""
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    ext = LOGO_TYPES.get(content_type)
    if not ext:
        # Fall back to filename suffix when browsers send odd types for SVG.
        suffix = Path(file.filename or "").suffix.lower()
        if suffix in {".png", ".svg", ".jpg", ".jpeg"}:
            ext = ".jpg" if suffix == ".jpeg" else suffix
        else:
            raise BadBrandingRequest("Upload a PNG, JPG, or SVG logo.")
    data = await file.read()
    if not data:
        raise BadBrandingRequest("The logo file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise BadBrandingRequest("Logo must be 2 MB or smaller.")

    folder = get_settings().client_profile.resolve()
    current = load_profile(folder)
    safe_name = f"custom-logo{ext}"
    dest = folder / safe_name
    dest.write_bytes(data)

    branding = Branding(
        app_title=current.branding.app_title,
        app_subtitle=current.branding.app_subtitle,
        mark_text=current.branding.mark_text,
        logo=safe_name,
        colors=current.branding.colors,
    )
    updated = ClientProfile(
        name=current.name,
        country_code=current.country_code,
        branding=branding,
        identity=current.identity,
        roles=current.roles,
    )
    save_profile(folder, updated)
    return _reload_profile(request).public()


@router.get("/client-assets/{name}")
async def client_asset(name: str) -> FileResponse:
    folder = get_settings().client_profile.resolve()
    # Prevent path traversal: only a simple filename.
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise AssetNotFound("The requested item could not be found.")
    path = (folder / name).resolve()
    # Only files directly in the profile folder, and never the identity configuration.
    if path.parent != folder or not path.is_file() or path.suffix not in {".png", ".svg", ".jpg", ".jpeg"}:
        raise AssetNotFound("The requested item could not be found.")
    return FileResponse(path)
