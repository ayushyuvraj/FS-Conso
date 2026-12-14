"""FastAPI Router for Enterprise Dashboards (Certified Presets + N Custom Dashboards).

Strictly read-only toward source Consolidation Runs; persists dashboard layouts and
validated color schemes inside inputs/workspaces/<company_id>/dashboards/ and
inputs/portfolio_dashboards/.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from fs_conso.core.company_manager import company_manager
from fs_conso.core.dashboard_manager import dashboard_manager
from fs_conso.core.dashboard_metrics import dashboard_metrics_engine
from fs_conso.web.rbac_deps import assert_company_access, get_current_auth_ctx_var
from fs_conso.models.dashboard import (
    AIBriefRequest,
    CloneDashboardRequest,
    CreateDashboardRequest,
    DashboardScope,
    PinDashboardRequest,
    THEME_PRESETS,
    UpdateDashboardRequest,
    WIDGET_CATALOG,
)


router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])


def _redact_secrets(msg: str) -> str:
    if not msg:
        return ""
    out = re.sub(r"AIza[A-Za-z0-9_-]{15,60}", "[REDACTED_KEY]", str(msg))
    out = re.sub(r"(key|api_key|token)=([^&\s]+)", r"\1=[REDACTED]", out, flags=re.IGNORECASE)
    return out


class _EmptyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


@router.get("")
def list_dashboards(
    company_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Lists Portfolio dashboards + Company-scoped dashboards, catalogs, and theme presets."""
    try:
        ctx = get_current_auth_ctx_var()
        can_portfolio = True if ctx is None else bool(ctx.effective_permissions.get("dashboards.portfolio", False))
        portfolio_list = [d.model_dump() for d in dashboard_manager.list_dashboards("PORTFOLIO", None)] if can_portfolio else []
        company_list = []
        resolved_company_id = None
        if company_id:
            if ctx is not None:
                assert_company_access(ctx, company_id)
            prof = company_manager.get_company(company_id)
            if not prof:
                raise HTTPException(status_code=404, detail=f"Company '{company_id}' not found.")
            resolved_company_id = prof.company_id
            company_list = [d.model_dump() for d in dashboard_manager.list_dashboards("COMPANY", prof.company_id)]

        pinned_company = next((d["dashboard_id"] for d in company_list if d.get("is_pinned")), None)
        pinned_portfolio = next((d["dashboard_id"] for d in portfolio_list if d.get("is_pinned")), None)

        return {
            "company_id": resolved_company_id,
            "dashboards": company_list,
            "portfolio_dashboards": portfolio_list,
            "pinned_dashboard_id": pinned_company or (company_list[0]["dashboard_id"] if company_list else None),
            "pinned_portfolio_id": pinned_portfolio or (portfolio_list[0]["dashboard_id"] if portfolio_list else None),
            "widget_catalog": WIDGET_CATALOG,
            "theme_presets": list(THEME_PRESETS.values()),
        }
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.get("/data")
def get_dashboard_data(
    scope: DashboardScope = Query(default="COMPANY"),
    company_id: Optional[str] = Query(default=None),
    run_id: Optional[str] = Query(default=None),
    audit_version: Optional[int] = Query(default=None),
    entity_scope: str = Query(default="ALL"),
    denomination: str = Query(default="units"),
    client_safe_mode: bool = Query(default=False),
) -> Dict[str, Any]:
    """Single-roundtrip governed metrics payload for Company or Portfolio dashboards."""
    try:
        ctx = get_current_auth_ctx_var()
        if scope == "PORTFOLIO":
            if ctx is not None and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio dashboard view is disabled for your persona.")
            allowed_cids = None
            if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
                allowed_cids = list(ctx.allowed_company_ids or [])
            return dashboard_metrics_engine.build_portfolio_dashboard_data(
                client_safe_mode=client_safe_mode,
                allowed_company_ids=allowed_cids,
            )

        if not company_id:
            return {
                "scope": "COMPANY",
                "company_found": False,
                "notice": "No company selected. Create a company profile or switch to Firm Portfolio.",
                "entities": [],
                "runs": [],
                "client_safe_mode": client_safe_mode,
            }

        if ctx is not None:
            assert_company_access(ctx, company_id)
        return dashboard_metrics_engine.build_company_dashboard_data(
            company_id=company_id,
            run_id=run_id,
            audit_version=audit_version,
            entity_scope=entity_scope,
            denomination=denomination,
            client_safe_mode=client_safe_mode,
        )
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.post("")
def create_dashboard(req: CreateDashboardRequest) -> Dict[str, Any]:
    """Creates a new custom dashboard (blank or seeded from a template)."""
    try:
        ctx = get_current_auth_ctx_var()
        if ctx is not None:
            if req.scope == "PORTFOLIO" and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio scope is disabled.")
            if req.scope == "COMPANY" and req.company_id:
                assert_company_access(ctx, req.company_id)
        dash = dashboard_manager.create_dashboard(req)
        return {"status": "ok", "dashboard": dash.model_dump()}
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.put("/{dashboard_id}")
def update_dashboard(
    dashboard_id: str,
    req: UpdateDashboardRequest,
    scope: DashboardScope = Query(default="COMPANY"),
    company_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Updates layout, widgets, title, or validated theme of a custom dashboard."""
    try:
        resolved_cid = req.company_id or company_id
        ctx = get_current_auth_ctx_var()
        if ctx is not None:
            if scope == "PORTFOLIO" and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio scope is disabled.")
            if scope == "COMPANY" and resolved_cid:
                assert_company_access(ctx, resolved_cid)
        dash = dashboard_manager.update_dashboard(scope, resolved_cid, dashboard_id, req)
        return {"status": "ok", "dashboard": dash.model_dump()}
    except HTTPException:
        raise
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.delete("/{dashboard_id}")
def delete_dashboard(
    dashboard_id: str,
    scope: DashboardScope = Query(default="COMPANY"),
    company_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Deletes a custom (non-certified) dashboard."""
    try:
        ctx = get_current_auth_ctx_var()
        if ctx is not None:
            if scope == "PORTFOLIO" and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio scope is disabled.")
            if scope == "COMPANY" and company_id:
                assert_company_access(ctx, company_id)
        dashboard_manager.delete_dashboard(scope, company_id, dashboard_id)
        return {"status": "ok", "deleted_id": dashboard_id}
    except HTTPException:
        raise
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.post("/{dashboard_id}/clone")
def clone_dashboard(
    dashboard_id: str,
    req: Optional[CloneDashboardRequest] = None,
    scope: DashboardScope = Query(default="COMPANY"),
    company_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Clones any certified or custom dashboard into an editable custom dashboard."""
    try:
        body = req or CloneDashboardRequest()
        resolved_cid = body.company_id or company_id
        ctx = get_current_auth_ctx_var()
        if ctx is not None:
            if scope == "PORTFOLIO" and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio scope is disabled.")
            if scope == "COMPANY" and resolved_cid:
                assert_company_access(ctx, resolved_cid)
        cloned = dashboard_manager.clone_dashboard(scope, resolved_cid, dashboard_id, body)
        return {"status": "ok", "dashboard": cloned.model_dump()}
    except HTTPException:
        raise
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.post("/{dashboard_id}/pin")
def pin_dashboard(
    dashboard_id: str,
    req: Optional[PinDashboardRequest] = None,
    scope: DashboardScope = Query(default="COMPANY"),
    company_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Pins a dashboard as the default landing target for its scope."""
    try:
        eff_scope = req.scope if req else scope
        eff_cid = (req.company_id if req and req.company_id else company_id)
        ctx = get_current_auth_ctx_var()
        if ctx is not None:
            if eff_scope == "PORTFOLIO" and not ctx.effective_permissions.get("dashboards.portfolio", False):
                raise HTTPException(status_code=403, detail="Permission denied: Portfolio scope is disabled.")
            if eff_scope == "COMPANY" and eff_cid:
                assert_company_access(ctx, eff_cid)
        pinned = dashboard_manager.pin_dashboard(eff_scope, eff_cid, dashboard_id)
        return {"status": "ok", "dashboard": pinned.model_dump()}
    except HTTPException:
        raise
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=_redact_secrets(str(ve)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_redact_secrets(str(exc)))


@router.post("/ai-brief")
def generate_ai_brief(req: AIBriefRequest) -> Dict[str, Any]:
    """Generates an on-demand Gemini Executive Brief; explicitly reports OFFLINE if unavailable."""
    if req.scope != "COMPANY" or not req.company_id:
        return {
            "status": "ERROR",
            "model": None,
            "summary": "",
            "bullets": [],
            "error": "AI Executive Brief requires a selected Company workspace.",
        }
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.company_id)
    return dashboard_metrics_engine.generate_ai_executive_brief(
        company_id=req.company_id,
        run_id=req.run_id,
        audit_version=req.audit_version,
        entity_scope=req.entity_scope,
        denomination=req.denomination,
        client_safe_mode=req.client_safe_mode,
    )

