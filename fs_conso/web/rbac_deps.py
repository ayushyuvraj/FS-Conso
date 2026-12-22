"""FastAPI Authorization Dependencies, CSRF/Origin Guard & Per-Session Isolation."""

from __future__ import annotations

from contextvars import ContextVar
import hmac
import os
import sys
from typing import Any, Callable, Optional, Set
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, status

from fs_conso.core.company_manager import company_manager
from fs_conso.core.rbac_manager import SESSION_COOKIE_NAME, rbac_manager
from fs_conso.core.step_registry import step_registry
from fs_conso.models.rbac import AuthContext


_ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_ALLOWED_LOCAL_NETLOCS = {"127.0.0.1:8000", "localhost:8000", "127.0.0.1", "localhost", "[::1]:8000", "::1", "testserver"}
_MUTATING_METHODS = {"POST", "PUT", "DELETE", "PATCH"}


def _parse_configured_hosts_and_netlocs() -> tuple[Set[str], Set[str]]:
    """Parses optional ALLOWED_HOSTS and PUBLIC_ORIGIN env vars for cloud deployments."""
    hosts: Set[str] = set()
    netlocs: Set[str] = set()
    for raw_env in (os.getenv("ALLOWED_HOSTS", ""), os.getenv("PUBLIC_ORIGIN", "")):
        for item in raw_env.split(","):
            val = item.strip().lower()
            if not val:
                continue
            if "://" in val:
                parsed = urlparse(val)
                if parsed.hostname:
                    hosts.add(parsed.hostname.lower())
                if parsed.netloc:
                    netlocs.add(parsed.netloc.lower())
            else:
                netlocs.add(val)
                hosts.add(val.split(":", 1)[0].strip("[]"))
    return hosts, netlocs


def _extract_effective_host(request: Request) -> tuple[str, str]:
    """Returns (hostname, netloc) from X-Forwarded-Host or Host header."""
    raw_host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or ""
    ).split(",", 1)[0].strip().lower()
    if not raw_host:
        return "", ""
    parsed = urlparse(f"http://{raw_host}")
    return (parsed.hostname or "").lower(), raw_host

# ContextVar holding the active per-auth-session workspace SessionManager during a request
_active_ws_session_var: ContextVar[Any] = ContextVar("active_ws_session", default=None)
_active_auth_ctx_var: ContextVar[Optional[AuthContext]] = ContextVar("active_auth_ctx", default=None)


def get_current_auth_ctx_var() -> Optional[AuthContext]:
    return _active_auth_ctx_var.get()


def verify_same_origin(request: Request) -> None:
    """Blocks cross-site / cross-port mutating requests and rejects tampered CSRF tokens."""
    if request.method.upper() not in _MUTATING_METHODS:
        return
    sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site mutating requests are forbidden.")

    req_host_hdr = (request.headers.get("host") or "").strip().lower()
    cfg_hosts, cfg_netlocs = _parse_configured_hosts_and_netlocs()
    allowed_hosts = set(_ALLOWED_LOCAL_HOSTS) | cfg_hosts
    allowed_netlocs = set(_ALLOWED_LOCAL_NETLOCS) | cfg_netlocs
    if req_host_hdr:
        allowed_netlocs.add(req_host_hdr)

    trust_proxy_host = bool(os.getenv("K_SERVICE")) or (
        os.getenv("FS_CONSO_TRUST_PROXY_HOST", "").strip().lower() in ("1", "true", "yes")
    )
    eff_host, eff_netloc = _extract_effective_host(request)
    if trust_proxy_host and eff_host:
        allowed_hosts.add(eff_host)
        allowed_netlocs.add(eff_netloc)

    has_origin_or_referer = False
    for hdr in ("origin", "referer"):
        raw = (request.headers.get(hdr) or "").strip()
        if not raw:
            continue
        has_origin_or_referer = True
        if raw.lower() == "null":
            raise HTTPException(status_code=403, detail="Null origin is not permitted.")
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower()
        netloc = (parsed.netloc or "").lower()
        if scheme not in ("http", "https") or not host:
            raise HTTPException(status_code=403, detail="Invalid request origin.")
        if host not in allowed_hosts:
            raise HTTPException(status_code=403, detail="Origin not permitted.")
        if parsed.port is not None and netloc not in allowed_netlocs:
            raise HTTPException(status_code=403, detail="Cross-port origin is not permitted.")

    # Reject browser-initiated mutating requests missing both Origin/Referer unless same-origin Sec-Fetch
    if not has_origin_or_referer and request.headers.get("sec-fetch-mode") and sec_fetch not in ("same-origin", "none"):
        raise HTTPException(status_code=403, detail="Missing same-origin metadata.")

    csrf_hdr = request.headers.get("x-csrf-token")
    if csrf_hdr is not None:
        ctx = getattr(request.state, "auth_ctx", None)
        if ctx is None:
            cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
            ctx = rbac_manager.resolve_auth_context(cookie_val) if cookie_val else None
        if ctx and not hmac.compare_digest(str(csrf_hdr), str(ctx.csrf_token or "")):
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")


def get_optional_auth_context(request: Request) -> Optional[AuthContext]:
    """Resolves AuthContext from signed HttpOnly cookie without raising."""
    cached = getattr(request.state, "auth_ctx", None)
    if cached is not None:
        _active_auth_ctx_var.set(cached)
        return cached
    rbac_manager.ensure_env_bootstrap()
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    ws = _active_ws_session_var.get()
    active_cid = getattr(ws, "active_company_id", None) if ws is not None else None
    ctx = rbac_manager.resolve_auth_context(cookie_val, requested_company_id=active_cid)
    request.state.auth_ctx = ctx
    _active_auth_ctx_var.set(ctx)
    return ctx


def get_auth_context(request: Request) -> AuthContext:
    """Fail-closed dependency requiring a valid authenticated session."""
    verify_same_origin(request)
    ctx = get_optional_auth_context(request)
    if not ctx:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
        )
    return ctx


def _active_company_mgr():
    web_app = sys.modules.get("fs_conso.web.app")
    if web_app is not None and hasattr(web_app, "company_manager"):
        return web_app.company_manager
    return company_manager


def assert_company_access(ctx: AuthContext, company_id: Optional[str]) -> str:
    """Verifies that the active persona/user is authorized to access `company_id`."""
    if not company_id:
        raise HTTPException(status_code=400, detail="company_id is required.")
    prof = _active_company_mgr().get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company '{company_id}' not found.")
    if ctx.is_master_controller and not ctx.is_preview_active:
        return prof.company_id
    if prof.company_id not in ctx.allowed_company_ids:
        rbac_manager.record_audit_event(
            action="ACCESS_DENIED",
            actor_user_id=ctx.user_id,
            actor_username=ctx.username,
            target=f"company:{prof.company_id}",
            company_id=prof.company_id,
            details=f"Denied access to unassigned company '{prof.company_id}'.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: your persona is not assigned to company '{prof.company_name}'.",
        )
    return prof.company_id


def require_permission(perm_key: str) -> Callable[[AuthContext], AuthContext]:
    """FastAPI dependency factory enforcing a specific permission key."""
    def _checker(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
        if not ctx.effective_permissions.get(perm_key, False):
            rbac_manager.record_audit_event(
                action="ACCESS_DENIED",
                actor_user_id=ctx.user_id,
                actor_username=ctx.username,
                target=perm_key,
                company_id=ctx.active_company_id,
                details=f"Missing required permission '{perm_key}' under persona '{ctx.active_persona_name}'.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: '{perm_key}' is disabled for persona '{ctx.active_persona_name}'.",
            )
        return ctx

    return _checker


def require_any_permission(*perm_keys: str) -> Callable[[AuthContext], AuthContext]:
    """FastAPI dependency factory requiring at least one of the listed permission keys."""
    def _checker(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
        if any(ctx.effective_permissions.get(k, False) for k in perm_keys):
            return ctx
        rbac_manager.record_audit_event(
            action="ACCESS_DENIED",
            actor_user_id=ctx.user_id,
            actor_username=ctx.username,
            target="|".join(perm_keys),
            company_id=ctx.active_company_id,
            details=f"Missing any of required permissions {list(perm_keys)} under persona '{ctx.active_persona_name}'.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission denied under persona '{ctx.active_persona_name}'.",
        )

    return _checker


def require_master_controller(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    """Strictly restricts endpoint to the Product Controller (CFO) when not in Preview mode."""
    if not (ctx.is_master_controller and not ctx.is_preview_active):
        rbac_manager.record_audit_event(
            action="ACCESS_DENIED",
            actor_user_id=ctx.user_id,
            actor_username=ctx.username,
            target="rbac.manage",
            company_id=ctx.active_company_id,
            details="Non-CFO or active preview session attempted Master Controller RBAC action.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Restricted to Product Controller (CFO) mode.",
        )
    return ctx


_PUBLIC_PATHS = {
    "/",
    "/healthz",
    "/favicon.ico",
    "/api/auth/status",
    "/api/auth/setup",
    "/api/auth/login",
    "/api/auth/logout",
}


def is_public_path(path: str) -> bool:
    return path in _PUBLIC_PATHS or path.startswith("/static/")


def resolve_route_permissions(method: str, path: str) -> Optional[tuple]:
    """Maps (HTTP method, path) -> tuple of acceptable permission keys (ANY match passes).
    Returns ('__authenticated__',) for routes open to any signed-in user,
    or None for unknown routes (which fail closed to rbac.manage).
    """
    m = method.upper()
    p = path.rstrip("/") or "/"

    if p.startswith("/api/auth/"):
        return ("__authenticated__",)
    if p == "/api/rbac/preview":
        return ("__master_only_preview__",)
    if p.startswith("/api/rbac/"):
        return ("rbac.manage",)

    if p in ("/api/status", "/api/pipeline/steps"):
        return ("__authenticated__",)
    if p == "/api/settings" and m == "POST":
        return ("settings.general", "settings.ai_engine")
    if p == "/api/reset":
        return ("pipeline.run_lifecycle",)
    if p == "/api/reset-baseline":
        return ("pipeline.step_1.reset",)

    # Companies
    if p == "/api/companies" and m == "GET":
        return ("companies.view", "pipeline.view", "dashboards.view", "audit.view", "multi_period.view")
    if p == "/api/companies/coa-template":
        return ("companies.create", "companies.edit")
    if p == "/api/companies/coa/preview":
        return ("companies.create", "companies.edit")
    if p.startswith("/api/companies/coa/preview/") and p.endswith("/mutate") and m == "POST":
        return ("companies.create", "companies.edit", "companies.formats")
    if p == "/api/companies/switch":
        return ("companies.view", "pipeline.view", "dashboards.view", "audit.view", "multi_period.view")
    if p == "/api/companies/logo-search":
        return ("companies.create", "companies.edit")
    if p in ("/api/companies/create", "/api/companies/import-master"):
        return ("companies.create",)
    if p.startswith("/api/companies/"):
        parts = p.split("/")
        if len(parts) == 4:
            if m == "PUT":
                return ("companies.edit",)
            if m == "DELETE":
                return ("companies.delete",)
        if len(parts) >= 5:
            sub = parts[4]
            if sub == "coa" and len(parts) >= 6 and parts[5] in ("preview", "download") and m == "GET":
                return ("companies.view", "companies.edit")
            if sub == "logo":
                return ("companies.view", "pipeline.view", "dashboards.view", "audit.view", "multi_period.view") if m == "GET" else ("companies.edit",)
            if sub == "baseline-runs":
                return ("pipeline.step_7.view", "pipeline.step_7.edit_statements", "companies.view")
            if sub == "disclosures":
                return ("companies.disclosures", "companies.view", "pipeline.step_7.view") if m == "GET" else ("companies.disclosures",)
            if sub == "statement-formats":
                return ("companies.formats", "companies.view") if m == "GET" else ("companies.formats",)
            if sub == "cash-flow-template" and m == "DELETE":
                return ("companies.formats",)

    if p == "/api/disclosures/catalog":
        return ("companies.disclosures", "pipeline.step_7.edit_statements")

    # Runs & Audit
    if p == "/api/runs" and m == "GET":
        return ("audit.view", "pipeline.view", "dashboards.view", "multi_period.view")
    if p == "/api/audit/company-events" and m == "GET":
        return ("audit.view", "companies.view", "pipeline.view")
    if p.startswith("/api/audit/company-events/") and m == "GET":
        return ("audit.telemetry", "audit.view")
    if p in ("/api/runs/create", "/api/runs/denomination", "/api/runs/launcher-mode"):
        return ("pipeline.run_lifecycle",)
    if p == "/api/runs/resume":
        return ("pipeline.run_lifecycle", "audit.resume")
    if p.startswith("/api/runs/"):
        if p.endswith("/details"):
            return ("audit.telemetry",)
        if p.endswith("/audit-lock"):
            return ("audit.lock",)
        if p.endswith("/comments"):
            return ("audit.comments", "audit.view", "pipeline.step_7.view") if m == "GET" else ("audit.comments",)

    # Pipeline Steps 1..5
    if p in ("/api/upload-batch", "/api/pipeline/single-entity-upload", "/api/upload-tb"):
        return ("pipeline.step_1.upload",)
    if p == "/api/pipeline/ingestion-approval-state":
        return ("pipeline.step_1.view", "pipeline.step_1.review_approve")
    if p in ("/api/pipeline/confirm-ingestion", "/api/confirm-ingestion-mappings"):
        return ("pipeline.step_1.review_approve",)
    if p == "/api/pipeline/re-inspect-mapping":
        return ("pipeline.step_1.review_approve", "pipeline.step_1.upload")
    if p == "/api/run-pipeline":
        return ("pipeline.step_1.consolidate",)
    if p in ("/api/pipeline/run-mapping", "/api/pipeline/remap"):
        return ("pipeline.step_2.run_ai",)
    if p == "/api/hitl/pending":
        return ("pipeline.step_2.view", "pipeline.step_2.resolve_single", "pipeline.step_2.batch_approve")
    if p == "/api/hitl/resolve":
        return ("pipeline.step_2.resolve_single",)
    if p == "/api/hitl/batch-resolve":
        return ("pipeline.step_2.batch_approve",)
    if p in ("/api/pipeline/eliminations/override", "/api/pipeline/eliminations/resolve-hitl"):
        return ("pipeline.step_4.override",)
    if p == "/api/pipeline/eliminations/exception-report":
        return ("pipeline.step_4.export",)
    if p == "/api/pipeline/goodwill":
        return ("pipeline.step_5.view", "pipeline.step_5.edit")
    if p in ("/api/pipeline/goodwill/update", "/api/pipeline/goodwill/add-adjustment", "/api/pipeline/goodwill/delete-adjustment"):
        return ("pipeline.step_5.edit",)
    if p == "/api/pipeline/targets/update":
        return ("pipeline.step_5.edit", "pipeline.step_6.journal_entries")
    if p == "/api/pipeline/goodwill/confirm":
        return ("pipeline.step_5.confirm",)
    if p in ("/api/pipeline/finalize", "/api/pipeline/unlock"):
        return ("pipeline.step_7.finalize",)
    if p == "/api/pipeline-data":
        return ("pipeline.view",) + tuple(
            f"pipeline.step_{s.step_number}.view" for s in step_registry.get_all_steps()
        )
    if p == "/api/agent-traces":
        return ("audit.telemetry", "audit.view", "pipeline.view")
    if p == "/api/financial-statements":
        return ("pipeline.step_7.view", "pipeline.step_6.view")
    if p == "/api/lineage" or p.startswith("/api/lineage/"):
        return ("pipeline.step_7.view", "pipeline.step_6.view")
    if p == "/api/audit-trail/export":
        return ("audit.export",)
    if p == "/api/export-excel":
        return ("pipeline.step_7.export",)

    # Step 6 JEs & Versions
    if p.startswith("/api/step6/"):
        if p == "/api/step6/journal-entries":
            return ("pipeline.step_6.view",) if m == "GET" else ("pipeline.step_6.journal_entries",)
        if p == "/api/step6/compare" or p.startswith("/api/step6/row-lineage/"):
            return ("pipeline.step_6.view",)
        if p.startswith("/api/step6/journal-entries"):
            return ("pipeline.step_6.journal_entries",)
        if p.startswith("/api/step6/versions/"):
            return ("pipeline.step_6.versions",)

    # Step 7 Notes / CFS / SOCIE / Custom Disclosures
    if p.startswith("/api/step7/"):
        if p.endswith("/export-xlsx"):
            return ("pipeline.step_7.export",)
        if p == "/api/step7/tb-lookup":
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements")
        if p == "/api/step7/baseline":
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements") if m == "GET" else ("pipeline.step_7.edit_statements",)
        if p.startswith("/api/step7/notes"):
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements") if m == "GET" else ("pipeline.step_7.edit_statements",)
        if p.startswith("/api/step7/cash-flow"):
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements") if m == "GET" else ("pipeline.step_7.edit_statements",)
        if p.startswith("/api/step7/equity-changes"):
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements") if m == "GET" else ("pipeline.step_7.edit_statements",)
        if p in (
            "/api/step7/custom-disclosures/analyze",
            "/api/step7/custom-disclosures/preview-formula",
        ):
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements")
        if p.startswith("/api/step7/custom-disclosures"):
            return ("pipeline.step_7.view", "pipeline.step_7.edit_statements") if m == "GET" else ("pipeline.step_7.edit_statements",)

    # Dashboards
    if p.startswith("/api/dashboards"):
        if p == "/api/dashboards/ai-brief":
            return ("dashboards.ai_brief",)
        if m == "GET":
            return ("dashboards.view",)
        if m == "DELETE":
            return ("dashboards.delete",)
        return ("dashboards.manage",)

    # Multi-Period
    if p.startswith("/api/multi-period"):
        if p.endswith("/export-excel"):
            return ("multi_period.export",)
        if p.endswith("/upload-preview") or p.endswith("/commit-upload"):
            return ("multi_period.upload",)
        if p.endswith("/reconcile"):
            return ("multi_period.view", "multi_period.create_edit")
        if m == "GET":
            return ("multi_period.view",)
        if m == "DELETE":
            return ("multi_period.delete",)
        return ("multi_period.create_edit",)

    # Ambient Copilot
    if p.startswith("/api/copilot"):
        return ("settings.copilot",)

    return None
