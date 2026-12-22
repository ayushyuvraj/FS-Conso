"""FastAPI Router for Authentication, Company-Wise Personas, Users & Preview Mode."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from fs_conso.core.company_manager import company_manager
from fs_conso.core.rbac_catalog import get_catalog_payload
from fs_conso.core.rbac_manager import SESSION_COOKIE_NAME, SESSION_TTL_HOURS, rbac_manager
from fs_conso.models.rbac import AuthContext
from fs_conso.web.rbac_deps import (
    get_auth_context,
    get_optional_auth_context,
    require_master_controller,
    verify_same_origin,
)


router = APIRouter(tags=["rbac"])


def _is_secure_cookie(request: Optional[Request]) -> bool:
    override = os.getenv("COOKIE_SECURE", "").strip().lower()
    if override in ("1", "true", "yes"):
        return True
    if override in ("0", "false", "no"):
        return False
    if request is not None:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",", 1)[0].strip().lower()
        return proto == "https"
    return False


def _set_session_cookie(response: Response, cookie_val: str, request: Optional[Request] = None) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=cookie_val,
        httponly=True,
        secure=_is_secure_cookie(request),
        samesite="lax",
        path="/",
        max_age=SESSION_TTL_HOURS * 3600,
    )


def _get_session_proxy():
    from fs_conso.web import app as web_app
    return web_app.session


def _sync_workspace_scope_for_ctx(ctx: AuthContext) -> None:
    """Ensures the active workspace session never holds an unauthorized company/run."""
    ws = _get_session_proxy()
    if ctx.is_master_controller and not ctx.is_preview_active:
        return
    allowed = set(ctx.allowed_company_ids or [])
    if not allowed:
        ws.initialize_company(None, load_samples=False)
        ws.is_launcher_active = True
        return
    if not ws.active_company_id or ws.active_company_id not in allowed:
        target_cid = ctx.active_company_id if ctx.active_company_id in allowed else ctx.allowed_company_ids[0]
        ws.initialize_company(target_cid, load_samples=False)
        ws.is_launcher_active = True


def _serialize_auth_response(ctx: Optional[AuthContext]) -> Dict[str, Any]:
    initialized = rbac_manager.has_master_controller()
    if not ctx:
        return {
            "initialized": initialized,
            "authenticated": False,
            "user": None,
            "preview": None,
            "effective_permissions": {},
            "allowed_companies": [],
            "csrf_token": None,
        }

    all_comps = company_manager.list_companies()
    allowed_set = set(ctx.allowed_company_ids or [])
    visible_comps = [
        {"company_id": c["company_id"], "company_name": c["company_name"], "company_code": c["company_code"]}
        for c in all_comps
        if (ctx.is_master_controller and not ctx.is_preview_active) or c["company_id"] in allowed_set
    ]

    return {
        "initialized": initialized,
        "authenticated": True,
        "csrf_token": ctx.csrf_token,
        "user": {
            "user_id": ctx.user_id,
            "username": ctx.username,
            "email": ctx.email,
            "display_name": ctx.display_name,
            "is_master_controller": ctx.is_master_controller,
            "active_company_id": ctx.active_company_id,
            "active_persona_id": ctx.active_persona_id,
            "active_persona_name": ctx.active_persona_name,
            "avatar_updated_at": ctx.avatar_updated_at,
            "avatar_url": (f"/api/auth/avatar/{ctx.user_id}?v={ctx.avatar_updated_at}" if ctx.avatar_updated_at else None),
            "assignments": [a.model_dump() for a in ctx.assignments],
        },
        "preview": {
            "active": ctx.is_preview_active,
            "company_id": ctx.active_company_id if ctx.is_preview_active else None,
            "persona_id": ctx.active_persona_id if ctx.is_preview_active else None,
            "persona_name": ctx.active_persona_name if ctx.is_preview_active else None,
        },
        "effective_permissions": ctx.effective_permissions,
        "allowed_companies": visible_comps,
    }


# ------------------------------------------------------------------
# Request Payloads
# ------------------------------------------------------------------

class SetupMasterRequest(BaseModel):
    username: str
    password: str
    display_name: str = "Product Controller (CFO)"
    email: str = ""


class LoginRequest(BaseModel):
    identifier: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class CreatePersonaRequest(BaseModel):
    name: str
    description: str = ""
    preset_id: Optional[str] = "blank"
    permissions: Optional[Dict[str, bool]] = None


class UpdatePersonaRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    permissions: Optional[Dict[str, bool]] = None


class ClonePersonaRequest(BaseModel):
    target_company_id: str
    new_name: str


class UserAssignmentItem(BaseModel):
    company_id: str
    persona_id: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    display_name: str
    email: str = ""
    is_master_controller: bool = False
    assignments: List[UserAssignmentItem] = Field(default_factory=list)


class UpdateUserRequest(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    is_master_controller: Optional[bool] = None
    is_active: Optional[bool] = None
    assignments: Optional[List[UserAssignmentItem]] = None


class PreviewRequest(BaseModel):
    company_id: Optional[str] = None
    persona_id: Optional[str] = None
    clear: bool = False


# ------------------------------------------------------------------
# Public Auth Endpoints
# ------------------------------------------------------------------

@router.get("/api/auth/status")
async def auth_status(request: Request):
    ctx = get_optional_auth_context(request)
    if ctx:
        _sync_workspace_scope_for_ctx(ctx)
    return _serialize_auth_response(ctx)


@router.post("/api/auth/setup")
async def auth_setup_master(req: SetupMasterRequest, request: Request, response: Response):
    verify_same_origin(request)
    try:
        acct = await asyncio.to_thread(
            rbac_manager.setup_master_controller,
            username=req.username,
            password=req.password,
            display_name=req.display_name,
            email=req.email,
        )
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    _, _, cookie_val = await asyncio.to_thread(rbac_manager.authenticate_and_create_session, acct.username, req.password)
    _set_session_cookie(response, cookie_val, request=request)
    ctx = rbac_manager.resolve_auth_context(cookie_val)
    if ctx:
        _sync_workspace_scope_for_ctx(ctx)
    return _serialize_auth_response(ctx)


@router.post("/api/auth/login")
async def auth_login(req: LoginRequest, request: Request, response: Response):
    verify_same_origin(request)
    try:
        # Invalidate any prior session cookie cleanly (anti-fixation)
        old_sid = rbac_manager.verify_session_cookie(request.cookies.get(SESSION_COOKIE_NAME))
        if old_sid:
            rbac_manager.invalidate_session(old_sid)

        _, _, cookie_val = await asyncio.to_thread(rbac_manager.authenticate_and_create_session, req.identifier, req.password)
    except ValueError as ve:
        raise HTTPException(status_code=401, detail=str(ve))

    _set_session_cookie(response, cookie_val, request=request)
    ctx = rbac_manager.resolve_auth_context(cookie_val)
    if ctx:
        _sync_workspace_scope_for_ctx(ctx)
    return _serialize_auth_response(ctx)


@router.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    verify_same_origin(request)
    ctx = get_optional_auth_context(request)
    if ctx:
        rbac_manager.invalidate_session(ctx.session_id, actor_username=ctx.username)
        try:
            from fs_conso.web import app as web_app
            web_app.cleanup_ws_session(ctx.session_id)
        except Exception:
            pass
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"success": True}


@router.post("/api/auth/change-password")
async def auth_change_password(req: ChangePasswordRequest, ctx: AuthContext = Depends(get_auth_context)):
    try:
        await asyncio.to_thread(
            rbac_manager.change_own_password,
            ctx.user_id,
            req.current_password,
            req.new_password,
            keep_session_id=ctx.session_id,
        )
        return {"success": True, "message": "Password updated."}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/api/auth/avatar")
async def upload_own_avatar(
    request: Request,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(get_auth_context),
):
    content = await file.read()
    try:
        rbac_manager.set_user_avatar(ctx.user_id, content)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    updated_ctx = rbac_manager.resolve_auth_context(
        request.cookies.get(SESSION_COOKIE_NAME),
        requested_company_id=ctx.active_company_id,
    )
    return _serialize_auth_response(updated_ctx)


@router.delete("/api/auth/avatar")
async def delete_own_avatar(request: Request, ctx: AuthContext = Depends(get_auth_context)):
    try:
        rbac_manager.delete_user_avatar(ctx.user_id)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    updated_ctx = rbac_manager.resolve_auth_context(
        request.cookies.get(SESSION_COOKIE_NAME),
        requested_company_id=ctx.active_company_id,
    )
    return _serialize_auth_response(updated_ctx)


@router.get("/api/auth/avatar/{user_id}")
async def get_user_avatar(user_id: str, ctx: AuthContext = Depends(get_auth_context)):
    if ctx.user_id != user_id and not (ctx.is_master_controller and not ctx.is_preview_active):
        raise HTTPException(status_code=403, detail="Access denied.")
    resolved = rbac_manager.get_user_avatar_path(user_id)
    if not resolved:
        raise HTTPException(status_code=404, detail="Profile photo not found.")
    path, mime = resolved
    return FileResponse(
        path=str(path),
        media_type=mime,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ------------------------------------------------------------------
# CFO-Only RBAC Catalog, Company Personas, Users & Preview
# ------------------------------------------------------------------

@router.get("/api/rbac/catalog")
async def get_rbac_catalog(ctx: AuthContext = Depends(require_master_controller)):
    return get_catalog_payload()


@router.get("/api/rbac/companies/{company_id}/personas")
async def list_personas(company_id: str, ctx: AuthContext = Depends(require_master_controller)):
    try:
        personas = rbac_manager.list_company_personas(company_id)
        return {"company_id": company_id, "personas": [p.model_dump() for p in personas]}
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))


@router.post("/api/rbac/companies/{company_id}/personas")
async def create_persona(company_id: str, req: CreatePersonaRequest, ctx: AuthContext = Depends(require_master_controller)):
    try:
        persona = rbac_manager.create_company_persona(
            company_id=company_id,
            name=req.name,
            description=req.description,
            preset_id=req.preset_id,
            permissions=req.permissions,
            actor=ctx,
        )
        return {"success": True, "persona": persona.model_dump()}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.put("/api/rbac/companies/{company_id}/personas/{persona_id}")
async def update_persona(
    company_id: str,
    persona_id: str,
    req: UpdatePersonaRequest,
    ctx: AuthContext = Depends(require_master_controller),
):
    try:
        persona = rbac_manager.update_company_persona(
            company_id=company_id,
            persona_id=persona_id,
            name=req.name,
            description=req.description,
            permissions=req.permissions,
            actor=ctx,
        )
        return {"success": True, "persona": persona.model_dump()}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/api/rbac/companies/{company_id}/personas/{persona_id}/clone")
async def clone_persona(
    company_id: str,
    persona_id: str,
    req: ClonePersonaRequest,
    ctx: AuthContext = Depends(require_master_controller),
):
    try:
        cloned = rbac_manager.clone_company_persona(
            source_company_id=company_id,
            source_persona_id=persona_id,
            target_company_id=req.target_company_id,
            new_name=req.new_name,
            actor=ctx,
        )
        return {"success": True, "persona": cloned.model_dump()}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.delete("/api/rbac/companies/{company_id}/personas/{persona_id}")
async def delete_persona(
    company_id: str,
    persona_id: str,
    force: bool = Query(default=False),
    ctx: AuthContext = Depends(require_master_controller),
):
    try:
        detached = rbac_manager.delete_company_persona(
            company_id=company_id,
            persona_id=persona_id,
            force=force,
            actor=ctx,
        )
        return {"success": True, "detached_users": detached}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.get("/api/rbac/users")
async def list_rbac_users(ctx: AuthContext = Depends(require_master_controller)):
    return {"users": rbac_manager.list_users()}


@router.post("/api/rbac/users")
async def create_rbac_user(req: CreateUserRequest, ctx: AuthContext = Depends(require_master_controller)):
    try:
        user = rbac_manager.create_user(
            username=req.username,
            password=req.password,
            display_name=req.display_name,
            email=req.email,
            is_master_controller=req.is_master_controller,
            assignments=[a.model_dump() for a in req.assignments],
            actor=ctx,
        )
        return {"success": True, "user": user}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.put("/api/rbac/users/{user_id}")
async def update_rbac_user(user_id: str, req: UpdateUserRequest, ctx: AuthContext = Depends(require_master_controller)):
    try:
        user = rbac_manager.update_user(
            user_id=user_id,
            display_name=req.display_name,
            email=req.email,
            password=req.password,
            is_master_controller=req.is_master_controller,
            is_active=req.is_active,
            assignments=[a.model_dump() for a in req.assignments] if req.assignments is not None else None,
            actor=ctx,
        )
        return {"success": True, "user": user}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.delete("/api/rbac/users/{user_id}")
async def delete_rbac_user(user_id: str, ctx: AuthContext = Depends(require_master_controller)):
    try:
        rbac_manager.delete_user(user_id=user_id, actor=ctx)
        return {"success": True}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/api/rbac/preview")
async def toggle_preview_persona(
    req: PreviewRequest,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(get_auth_context),
):
    """Allows the Product Controller (CFO) to enter or exit live Preview as Persona mode."""
    if not ctx.is_master_controller:
        raise HTTPException(status_code=403, detail="Only the Product Controller (CFO) can preview personas.")

    if req.clear or not req.company_id or not req.persona_id:
        rec, cookie_val = rbac_manager.rotate_session_for_preview(
            old_session_id=ctx.session_id,
            user_id=ctx.user_id,
            preview_company_id=None,
            preview_persona_id=None,
        )
        try:
            from fs_conso.web import app as web_app
            web_app.cleanup_ws_session(ctx.session_id)
        except Exception:
            pass
        rbac_manager.record_audit_event(
            action="PREVIEW_STOP",
            actor_user_id=ctx.user_id,
            actor_username=ctx.username,
            target="cfo",
            details="Exited persona preview mode back to Product Controller (CFO).",
        )
    else:
        prof = company_manager.get_company(req.company_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Company '{req.company_id}' not found.")
        persona = rbac_manager.get_company_persona(prof.company_id, req.persona_id)
        if not persona:
            raise HTTPException(status_code=404, detail=f"Persona '{req.persona_id}' not found in {prof.company_name}.")
        rec, cookie_val = rbac_manager.rotate_session_for_preview(
            old_session_id=ctx.session_id,
            user_id=ctx.user_id,
            preview_company_id=prof.company_id,
            preview_persona_id=persona.persona_id,
        )
        try:
            from fs_conso.web import app as web_app
            web_app.cleanup_ws_session(ctx.session_id)
            web_app._get_or_create_ws_session(rec.session_id).initialize_company(prof.company_id, load_samples=False)
        except Exception:
            pass
        rbac_manager.record_audit_event(
            action="PREVIEW_START",
            actor_user_id=ctx.user_id,
            actor_username=ctx.username,
            target=f"{prof.company_id}:{persona.name}",
            company_id=prof.company_id,
            details=f"Started live preview as '{persona.name}' in '{prof.company_name}'.",
        )

    _set_session_cookie(response, cookie_val, request=request)
    new_ctx = rbac_manager.resolve_auth_context(cookie_val)
    if new_ctx:
        _sync_workspace_scope_for_ctx(new_ctx)
    return _serialize_auth_response(new_ctx)


@router.get("/api/rbac/audit-log")
async def get_rbac_audit_log(
    limit: int = Query(default=150, ge=1, le=500),
    action: Optional[str] = Query(default=None),
    ctx: AuthContext = Depends(require_master_controller),
):
    return {"events": rbac_manager.list_audit_events(limit=limit, action_filter=action)}
