"""Production-Hardened FastAPI backend server for the Consolidation Portal.

Connects the web frontend directly to the LangGraph consolidation agent.
Zero simulations: all operations execute real accounting and agent workflows.
"""

import asyncio
from collections import OrderedDict
import copy
import csv
from datetime import datetime
import io
import json
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from fs_conso.agent.graph import build_consolidation_graph
from fs_conso.agent.nodes import _log_event, elimination_node
from fs_conso.agent.state import ConsolidationState, AgentNodeTrace
from fs_conso.config import config
from fs_conso.core.coa_ingestor import DualEngineCOAIngestor
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.coa_format_reconciler import COAFormatReconciler
from fs_conso.core.format_ingestor import StatementFormatIngestor
from fs_conso.models.statement_format import StatementFormatBlueprint
from fs_conso.core.company_manager import company_manager
import pandas as pd
from fs_conso.core.file_classifier import FileClassifier, ClassifiedFile
from fs_conso.core.file_parser import FlexibleTBParser
from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.models.entity import EntityHierarchy
from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.lineage_tracker import LineageTracker
from fs_conso.core.loader import ConsoMasterLoader, get_active_profile, load_coa_for_company, load_entity_hierarchy_for_company, load_fx_rates_for_company, load_mappings_for_company
from fs_conso.core.sample_generator import generate_benchmark_dataset, load_benchmark_raw_tbs
from fs_conso.core.statement_builder import FinancialStatementBuilder, build_disclosure_nomenclature
from fs_conso.core.disclosure_manager import disclosure_manager
from fs_conso.core.note_ingestor import NoteIngestor, evaluate_grid_formulas, parse_cell_ref
from fs_conso.models.disclosure import DisclosureCell, MergedRange, NoteDisclosureTemplate, RunNoteDisclosureData
from fs_conso.core.cash_flow_engine import (
    analyze_non_tb_with_gemini,
    compute_cash_flow_statement,
    evaluate_cross_period_formula,
    evaluate_workbook_expression,
    parse_non_tb_workbook,
)
from fs_conso.core.cash_flow_template_manager import cash_flow_template_manager
from fs_conso.models.cash_flow import (
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
    NonTBWorkbook,
)
from fs_conso.core.equity_changes_engine import (
    compute_equity_changes_statement,
    evaluate_socie_expression,
    is_safe_socie_formula,
)
from fs_conso.core.equity_changes_template_manager import equity_changes_template_manager
from fs_conso.core.statement_checks_engine import evaluate_statement_checks
from fs_conso.models.equity_changes import (
    EquityChangesState,
    SocieCell,
    SocieCellLink,
    SociePartData,
    SociePartId,
    default_part_a,
    default_part_b,
)
from fs_conso.models.statement_checks import StatementCheckRule
from fs_conso.core.custom_disclosure_manager import custom_disclosure_manager
from fs_conso.core.custom_disclosure_engine import (
    build_slash_token_catalog,
    preview_formula_expression,
    resolve_custom_disclosures,
)
from fs_conso.core.date_parser import (
    evaluate_period_discrepancy,
    reset_date_format_pref,
    set_date_format_pref,
)
from fs_conso.core.unified_disclosure_registry import (
    UnifiedDisclosureRegistry,
    UnifiedSequenceEntry,
    normalize_note_number,
    parse_note_number_tuple,
    unified_disclosure_registry,
)
from fs_conso.models.custom_disclosure import CustomDisclosureNote
from fs_conso.core.journal_entry_engine import JournalEntryEngine
from fs_conso.core.step_registry import step_registry
from fs_conso.core.translator import FXTranslationEngine
from fs_conso.core.validator import TBValidator
from fs_conso.excel.ic_exception_report import ICExceptionReportWriter
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.core.run_manager import run_manager
from fs_conso.models.denomination import (
    Denomination,
    DENOMINATION_METADATA,
    normalize_denomination,
    get_denomination_factor,
    get_denomination_label,
    get_denomination_choices,
)
from fs_conso.core.rbac_manager import SESSION_COOKIE_NAME, rbac_manager
from fs_conso.web.rbac_deps import (
    _active_auth_ctx_var,
    _active_ws_session_var,
    assert_company_access,
    get_current_auth_ctx_var,
    is_public_path,
    resolve_route_permissions,
    verify_same_origin,
)

app = FastAPI(
    title="Enterprise Financial Consolidation Portal",
    version="1.0.0",
    docs_url=None,
    redoc_url=None
)

# 1. CORS Hardening (local dev + optional cloud origins)
ALLOWED_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]
for _env_origins in (os.getenv("ALLOWED_ORIGINS", ""), os.getenv("PUBLIC_ORIGIN", "")):
    for _item in _env_origins.split(","):
        _o = _item.strip().rstrip("/")
        if _o and _o not in ALLOWED_ORIGINS:
            ALLOWED_ORIGINS.append(_o)

_CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX", "").strip() or (
    r"^https://[a-z0-9.-]+\.run\.app$" if os.getenv("K_SERVICE") else None
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=_CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "X-Date-Format"],
)


@app.get("/healthz")
async def healthz():
    """Unauthenticated liveness check for Cloud Run / load balancers."""
    return {"status": "ok"}

# 2. Defense-in-Depth Security Headers + Fail-Closed RBAC Middleware
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    path = request.url.path
    method = request.method.upper()

    if method == "OPTIONS":
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    date_fmt_token = set_date_format_pref(
        request.headers.get("X-Date-Format") or request.cookies.get("fs_conso_date_format")
    )
    sid = rbac_manager.verify_session_cookie(cookie_val)
    ws_token = None
    auth_token = None
    ctx_probe = None
    if sid:
        rbac_manager.ensure_env_bootstrap()
        ctx_probe = rbac_manager.resolve_auth_context(cookie_val)
        if ctx_probe and ctx_probe.is_master_controller and not ctx_probe.is_preview_active:
            ws_mgr = _default_session
        else:
            ws_mgr = _get_or_create_ws_session(sid)
        ws_token = _active_ws_session_var.set(ws_mgr)

    try:
        if path.startswith("/api/") and not is_public_path(path):
            rbac_manager.ensure_env_bootstrap()
            active_cid = getattr(session, "active_company_id", None)
            if ctx_probe is not None and active_cid == ctx_probe.active_company_id:
                ctx = ctx_probe
            else:
                ctx = rbac_manager.resolve_auth_context(cookie_val, requested_company_id=active_cid)
            if ctx is not None:
                request.state.auth_ctx = ctx
            try:
                verify_same_origin(request)
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
            if not ctx:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required. Please sign in."},
                )

            auth_token = _active_auth_ctx_var.set(ctx)

            # Enforce company workspace containment per authenticated session
            if not (ctx.is_master_controller and not ctx.is_preview_active):
                allowed = ctx.allowed_company_ids or []
                if not allowed:
                    if session.active_company_id is not None:
                        session.initialize_company(None, load_samples=False)
                        session.is_launcher_active = True
                elif session.active_company_id not in allowed:
                    session.initialize_company(allowed[0], load_samples=False)
                    session.is_launcher_active = True

            required = resolve_route_permissions(method, path)
            if required is None:
                if not ctx.effective_permissions.get("rbac.manage", False):
                    rbac_manager.record_audit_event(
                        action="ACCESS_DENIED",
                        actor_user_id=ctx.user_id,
                        actor_username=ctx.username,
                        target=f"{method} {path}",
                        company_id=ctx.active_company_id,
                        details="Unmapped API route failed closed.",
                    )
                    return JSONResponse(status_code=403, content={"detail": "Permission denied."})
            elif required == ("__master_only_preview__",):
                if not ctx.is_master_controller:
                    rbac_manager.record_audit_event(
                        action="ACCESS_DENIED",
                        actor_user_id=ctx.user_id,
                        actor_username=ctx.username,
                        target=f"{method} {path}",
                        company_id=ctx.active_company_id,
                        details="Non-CFO attempted preview mode toggle.",
                    )
                    return JSONResponse(status_code=403, content={"detail": "Restricted to Product Controller (CFO)."})
            elif required != ("__authenticated__",):
                if not any(ctx.effective_permissions.get(k, False) for k in required):
                    rbac_manager.record_audit_event(
                        action="ACCESS_DENIED",
                        actor_user_id=ctx.user_id,
                        actor_username=ctx.username,
                        target=f"{method} {path} ({'|'.join(required)})",
                        company_id=ctx.active_company_id,
                        details=f"Denied under persona '{ctx.active_persona_name}'.",
                    )
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Permission denied under persona '{ctx.active_persona_name}'."},
                    )

        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response
    finally:
        reset_date_format_pref(date_fmt_token)
        if auth_token is not None:
            _active_auth_ctx_var.reset(auth_token)
        if ws_token is not None:
            _active_ws_session_var.reset(ws_token)

# Credential Redaction Helper
def sanitize_error_message(msg: str) -> str:
    """Prevents API key reflection in exception logs, client responses, and audit trails."""
    if not msg:
        return ""
    sanitized = re.sub(r"AIza[0-9A-Za-z_-]{15,}", "AIzaSy[REDACTED_API_KEY]", str(msg))
    sanitized = re.sub(r"(key|api_key|token)=([^&\s]+)", r"\1=[REDACTED]", sanitized, flags=re.IGNORECASE)
    sanitized = re.sub(r"(x-goog-api-key:\s*)([^\s]+)", r"\1[REDACTED]", sanitized, flags=re.IGNORECASE)
    return sanitized

# Global execution lock to prevent session race conditions
pipeline_lock = asyncio.Lock()

# In-memory session manager with clean multi-company reset capability
class SessionManager:
    def __init__(self):
        self.active_company_id: Optional[str] = None
        self.active_run_id: Optional[str] = None
        self.active_run_name: Optional[str] = None
        self.is_launcher_active: bool = True
        self.state: Optional[ConsolidationState] = None
        self.graph = build_consolidation_graph()
        self.is_running: bool = False
        self.current_stage: Optional[str] = None
        self.current_node: Optional[str] = None
        self.pending_approval_state: Optional[Dict[str, Any]] = None
        self.pending_classified_files: List[ClassifiedFile] = []
        self.pending_files_map: Dict[str, List[str]] = {}
        self.cached_file_bytes: Dict[str, bytes] = {}
        companies = company_manager.list_companies()
        if companies:
            self.initialize_company(companies[0]["company_id"], load_samples=False)
            self.is_launcher_active = True

    def initialize_company(self, company_id: Optional[str], load_samples: bool = False):
        self.pending_approval_state = None
        self.pending_classified_files = []
        self.pending_files_map = {}
        self.cached_file_bytes = {}
        if not company_id:
            self.active_company_id = None
            self.active_run_id = None
            self.active_run_name = None
            self.state = None
            self.is_running = False
            self.current_stage = None
            self.current_node = None
            return

        prof = company_manager.get_company(company_id)
        if not prof:
            companies = company_manager.list_companies()
            if not companies:
                self.active_company_id = None
                self.active_run_id = None
                self.active_run_name = None
                self.state = None
                self.is_running = False
                self.current_stage = None
                self.current_node = None
                return
            prof = company_manager.get_company(companies[0]["company_id"])

        prev_cid = self.active_company_id
        if prev_cid and prev_cid.lower() != prof.company_id.lower():
            self.active_run_id = None
            self.active_run_name = None

        self.active_company_id = prof.company_id
        coa_snap = prof.group_coa.model_copy(deep=True) if (getattr(prof, "group_coa", None) and prof.group_coa.items) else None
        bp_snap = (
            prof.statement_format_blueprint.model_copy(deep=True)
            if getattr(prof, "statement_format_blueprint", None) is not None
            else None
        )
        self.state = ConsolidationState(
            company_id=self.active_company_id,
            period=prof.current_period or "",
            coa_snapshot=coa_snap,
            format_blueprint_snapshot=bp_snap,
            rollup_total_placement=getattr(prof, "rollup_total_placement", "bottom") or "bottom",
            raw_tbs=[],
            current_step=1,
            completed_steps=[],
            is_blocked=False,
            error_message=None
        )
        self.is_running = False
        self.current_stage = None
        self.current_node = None

    def initialize_baseline(self):
        self.initialize_company(self.active_company_id, load_samples=False)

    def reset(self):
        """Completely restores pristine baseline state for active company."""
        self.initialize_company(self.active_company_id, load_samples=False)

_default_session = SessionManager()
_session_registry: "OrderedDict[str, SessionManager]" = OrderedDict()


def _get_or_create_ws_session(session_id: str) -> SessionManager:
    mgr = _session_registry.get(session_id)
    if mgr is None:
        mgr = SessionManager()
        _session_registry[session_id] = mgr
        while len(_session_registry) > 512:
            _session_registry.popitem(last=False)
    else:
        _session_registry.move_to_end(session_id)
    return mgr


def cleanup_ws_session(session_id: Optional[str]) -> None:
    if session_id:
        _session_registry.pop(session_id, None)


class _SessionProxy:
    """Transparently routes `session` attributes to the active authenticated session's SessionManager."""
    def _target(self) -> SessionManager:
        mgr = _active_ws_session_var.get()
        return mgr if mgr is not None else _default_session

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._target(), name, value)


session = _SessionProxy()

# Mount static files and templates
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_file = Path(__file__).parent / "templates" / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Template not found")
    return index_file.read_text(encoding="utf-8")

@app.get("/api/status")
async def get_status():
    """Returns portal state, active company info, API key status, and current step without secret leaks."""
    has_key = config.validate_api_key_strict()
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None

    if session.is_launcher_active or prof is None:
        ctx = get_current_auth_ctx_var()
        can_view_ai_settings = True if ctx is None else bool(ctx.effective_permissions.get("settings.ai_engine", False))
        return {
            "has_active_api_key": has_key,
            "masked_api_key": config.get_masked_api_key() if can_view_ai_settings else "[RESTRICTED]",
            "active_company_id": None,
            "active_company_code": None,
            "active_company_name": None,
            "active_company_has_logo": False,
            "active_company_logo_updated_at": None,
            "active_run_id": None,
            "active_run_name": None,
            "is_launcher_active": True,
            "current_period": None,
            "reporting_currency": None,
            "ai_confidence_threshold": config.ai_confidence_threshold,
            "ic_absolute_tolerance": config.ic_absolute_tolerance,
            "ic_percent_tolerance": config.ic_percent_tolerance,
            "all_entities": [],
            "uploaded_entities": [],
            "perimeter_entities": [],
            "missing_entities": [],
            "is_perimeter_complete": True,
            "missing_prerequisites": [],
            "hitl_pending_reviews": [],
            "current_step": 1,
            "completed_steps": [],
            "is_blocked": False,
            "is_finalized": session.state.is_finalized if session.state else False,
            "is_audit_locked": getattr(session.state, "is_audit_locked", False) if session.state else False,
            "audit_locked_by": getattr(session.state, "audit_locked_by", None) if session.state else None,
            "audit_locked_at": getattr(session.state, "audit_locked_at", None) if session.state else None,
            "audit_lock_comment": getattr(session.state, "audit_lock_comment", None) if session.state else None,
            "comment_count": len(getattr(session.state, "audit_comments", []) or []) if session.state else 0,
            "active_audit_version": getattr(session.state, "active_audit_version", 0) if session.state else 0,
            "current_draft_version": getattr(session.state, "current_draft_version", None) if session.state else None,
            "audit_versions": _summarize_audit_versions(session.state),
            "error_message": None,
            "teacher_score": 0.0,
            "total_agent_traces": 0,
            "is_running": False,
            "current_stage": None,
            "current_node": None,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "halted_node": None,
            "halted_stage": None,
            "remediation_items": [],
            "denomination": "units",
            "denomination_factor": 1.0,
            "denomination_label": "Units / Absolute Currency",
            "denomination_choices": get_denomination_choices(),
        }

    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    all_entity_codes = list(hierarchy.entities.keys()) if hierarchy.entities else []
    uploaded_entity_codes = [tb.entity_code for tb in session.state.raw_tbs] if session.state else []

    # Check for missing prerequisites
    missing_prereqs = []
    missing_tbs = [e for e in all_entity_codes if e not in uploaded_entity_codes]
    if missing_tbs:
        missing_prereqs.append(f"Missing Trial Balance for {len(missing_tbs)} active entities: {', '.join(missing_tbs[:3])}{'...' if len(missing_tbs)>3 else ''}")

    active_period = (session.state.period if session.state and session.state.period else prof.current_period) or None
    fx_table = prof.get_fx_table_for_period(active_period) if active_period else None
    missing_fx = FXTranslationEngine.check_missing_rates(list(hierarchy.entities.values()), fx_table, prof.reporting_currency)
    if missing_fx:
        missing_prereqs.append(f"Missing FX Rates{f' for {active_period}' if active_period else ''} ({', '.join(f'{f}->{t}' for f,t in missing_fx)})")

    perimeter_entities = []
    if hierarchy and hierarchy.entities:
        for ent in hierarchy.entities.values():
            perimeter_entities.append({
                "entity_code": ent.entity_code,
                "entity_name": ent.entity_name,
                "input_currency": ent.input_currency,
                "holding_percentage": ent.holding_percentage,
                "is_parent": ent.is_parent
            })
    else:
        perimeter_entities.append({
            "entity_code": prof.company_code or "P",
            "entity_name": prof.company_name or "Parent Company",
            "input_currency": prof.reporting_currency or "INR",
            "holding_percentage": 1.0,
            "is_parent": True
        })

    if session.state and not session.is_running:
        session.state.missing_prerequisites = missing_prereqs
        # Synchronize hitl_pending_reviews with mapping_decisions
        if session.state.mapping_decisions is not None:
            unmapped = [d for d in session.state.mapping_decisions if getattr(d, "needs_review", False)]
            if not unmapped:
                session.state.hitl_pending_reviews = []
            else:
                session.state.hitl_pending_reviews = [
                    {
                        "entity_code": getattr(d, "entity_code", ""),
                        "local_code": getattr(d, "local_code", ""),
                        "local_description": getattr(d, "local_description", ""),
                        "suggested_group_code": "" if getattr(d, "group_code", "") == "999999" else getattr(d, "group_code", ""),
                        "group_code": "" if getattr(d, "group_code", "") == "999999" else getattr(d, "group_code", ""),
                        "group_description": getattr(d, "group_description", "") if getattr(d, "group_code", "") != "999999" else "",
                        "confidence": getattr(d, "confidence", 0.0),
                        "reasoning": getattr(d, "reasoning", ""),
                        "method": getattr(d, "method", "AI_AGENT"),
                        "candidates": getattr(d, "candidates", [])
                    }
                    for d in unmapped
                ]

        # Strict generic gating: if any mapping decision needs review, step 2 and subsequent steps cannot be completed
        if session.state.mapping_decisions and any(getattr(d, "needs_review", False) for d in session.state.mapping_decisions):
            if any(s >= 2 for s in session.state.completed_steps) or session.state.current_step > 2:
                session.state.completed_steps = [s for s in session.state.completed_steps if s < 2]
                session.state.current_step = min(session.state.current_step, 2)
                session.state.is_blocked = True
                session.state.halted_node = "mapper"
                session.state.halted_stage = "Chart of Accounts Standardization"
        elif session.state.mapping_decisions and not any(getattr(d, "needs_review", False) for d in session.state.mapping_decisions):
            if session.state.halted_node == "mapper":
                session.state.is_blocked = False
                session.state.halted_node = None
                session.state.error_message = None

    active_logo_exists = company_manager.get_logo_path(prof.company_id) is not None
    ctx = get_current_auth_ctx_var()
    can_view_ai_settings = True if ctx is None else bool(ctx.effective_permissions.get("settings.ai_engine", False))

    return {
        "has_active_api_key": has_key,
        "masked_api_key": config.get_masked_api_key() if can_view_ai_settings else "[RESTRICTED]",
        "active_company_id": session.active_company_id,
        "active_company_code": prof.company_code or prof.company_id.upper(),
        "active_company_name": prof.company_name,
        "active_company_has_logo": active_logo_exists,
        "active_company_logo_updated_at": prof.logo_updated_at if active_logo_exists else None,
        "active_run_id": session.active_run_id,
        "active_run_name": session.active_run_name,
        "is_launcher_active": False,
        "current_period": active_period,
        "reporting_currency": prof.reporting_currency,
        "ai_confidence_threshold": config.ai_confidence_threshold,
        "ic_absolute_tolerance": config.ic_absolute_tolerance,
        "ic_percent_tolerance": config.ic_percent_tolerance,
        "perimeter_entities": perimeter_entities,
        "all_entities": all_entity_codes,
        "uploaded_entities": uploaded_entity_codes,
        "missing_entities": missing_tbs,
        "is_perimeter_complete": len(missing_tbs) == 0,
        "missing_prerequisites": missing_prereqs,

        "hitl_pending_reviews": session.state.hitl_pending_reviews if session.state else [],
        "current_step": session.state.current_step if session.state else 1,
        "completed_steps": session.state.completed_steps if session.state else [],
        "is_blocked": session.state.is_blocked if session.state else False,
        "is_finalized": session.state.is_finalized if session.state else False,
        "is_audit_locked": getattr(session.state, "is_audit_locked", False) if session.state else False,
        "audit_locked_by": getattr(session.state, "audit_locked_by", None) if session.state else None,
        "audit_locked_at": getattr(session.state, "audit_locked_at", None) if session.state else None,
        "audit_lock_comment": getattr(session.state, "audit_lock_comment", None) if session.state else None,
        "comment_count": len(getattr(session.state, "audit_comments", []) or []) if session.state else 0,
        "active_audit_version": getattr(session.state, "active_audit_version", 0) if session.state else 0,
        "current_draft_version": getattr(session.state, "current_draft_version", None) if session.state else None,
        "audit_versions": _summarize_audit_versions(session.state),
        "error_message": sanitize_error_message(session.state.error_message) if session.state and session.state.error_message else None,
        "teacher_score": session.state.teacher_score if session.state else 0.0,
        "total_agent_traces": len(session.state.agent_traces) if session.state else 0,
        "is_running": session.is_running,
        "current_stage": session.current_stage or (session.state.current_stage if session.state else None),
        "current_node": session.current_node or (session.state.current_node if session.state else None),
        "token_usage": session.state.token_usage if session.state else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "halted_node": session.state.halted_node if session.state else None,
        "halted_stage": session.state.halted_stage if session.state else None,
        "remediation_items": session.state.remediation_items if session.state else [],
        "denomination": getattr(session.state, "denomination", "units") if session.state else "units",
        "denomination_factor": getattr(session.state, "denomination_factor", 1.0) if session.state else 1.0,
        "denomination_label": get_denomination_label(getattr(session.state, "denomination", "units") if session.state else "units"),
        "denomination_choices": get_denomination_choices(),
    }

# 3. Input Validation Models with Strict Finite / Non-NaN Bounds
class SettingsUpdate(BaseModel):
    gemini_api_key: Optional[str] = None
    ai_confidence_threshold: Optional[float] = None
    ic_absolute_tolerance: Optional[float] = None
    ic_percent_tolerance: Optional[float] = None

    @field_validator("ai_confidence_threshold")
    @classmethod
    def validate_confidence(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return v
        if math.isnan(v) or math.isinf(v):
            raise ValueError("AI confidence threshold must be a finite number.")
        if not (0.0 <= v <= 1.0):
            raise ValueError("AI confidence threshold must be strictly between 0.0 and 1.0 (0% to 100%).")
        return round(v, 4)

    @field_validator("ic_absolute_tolerance")
    @classmethod
    def validate_abs_tolerance(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return v
        if math.isnan(v) or math.isinf(v):
            raise ValueError("Intercompany absolute tolerance must be a finite number.")
        if v < 0.0:
            raise ValueError("Intercompany absolute tolerance cannot be negative.")
        if v > 100_000_000.0:
            raise ValueError("Intercompany absolute tolerance cannot exceed ₹100,000,000 / $100M cap.")
        return round(v, 2)

    @field_validator("ic_percent_tolerance")
    @classmethod
    def validate_pct_tolerance(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return v
        if math.isnan(v) or math.isinf(v):
            raise ValueError("Intercompany percent tolerance must be a finite number.")
        if not (0.0 <= v <= 1.0):
            raise ValueError("Intercompany percent tolerance must be strictly between 0.0 and 1.0 (0% to 100%).")
        return round(v, 4)

    @field_validator("gemini_api_key")
    @classmethod
    def validate_api_key_str(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        cleaned = v.strip()
        if not cleaned:
            return None
        if any(c in cleaned for c in ["\r", "\n", "\0", "\t"]):
            raise ValueError("API Key contains invalid control characters.")
        return cleaned

@app.post("/api/settings")
async def update_settings(update: SettingsUpdate):
    ctx = get_current_auth_ctx_var()
    touches_ai = (
        update.gemini_api_key is not None
        or update.ai_confidence_threshold is not None
        or update.ic_absolute_tolerance is not None
        or update.ic_percent_tolerance is not None
    )
    if touches_ai and ctx is not None and not ctx.effective_permissions.get("settings.ai_engine", False):
        raise HTTPException(status_code=403, detail="Permission denied: AI & Matching Engine settings are disabled for your persona.")

    if update.gemini_api_key is not None:
        raw_val = update.gemini_api_key.strip().strip("'\"").strip()
        # Only overwrite if non-empty or if user explicitly wants to unset an unconfigured key
        if raw_val or not config.validate_api_key_strict():
            try:
                config.set_api_key_secure(raw_val)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

    if update.ai_confidence_threshold is not None:
        config.ai_confidence_threshold = update.ai_confidence_threshold
    if update.ic_absolute_tolerance is not None:
        config.ic_absolute_tolerance = update.ic_absolute_tolerance
    if update.ic_percent_tolerance is not None:
        config.ic_percent_tolerance = update.ic_percent_tolerance

    can_ai_settings = True if ctx is None else bool(ctx.effective_permissions.get("settings.ai_engine", False))
    return {
        "success": True,
        "has_active_api_key": config.validate_api_key_strict() if can_ai_settings else False,
        "masked_api_key": config.get_masked_api_key() if can_ai_settings else None,
        "ai_confidence_threshold": config.ai_confidence_threshold,
        "ic_absolute_tolerance": config.ic_absolute_tolerance,
        "ic_percent_tolerance": config.ic_percent_tolerance
    }

# 4. Safe State Recovery Endpoints
@app.post("/api/reset")
async def reset_portal_state():
    """Allows users to recover from corrupted states, unhandled exceptions, or bad uploads."""
    async with pipeline_lock:
        session.reset()
    return {"success": True, "message": "Portal state has been reset to clean baseline."}

def _invalidate_downstream_steps(state: ConsolidationState, from_step: int) -> None:
    """Clears completed_steps and derived outputs from `from_step` onward when an upstream step is modified."""
    if not state:
        return
    state.completed_steps = [s for s in (state.completed_steps or []) if s < from_step]
    if from_step <= 2:
        state.standardized_tbs = []
        state.mapping_decisions = []
        state.hitl_pending_reviews = []
    if from_step <= 3:
        state.translated_tbs = []
        state.ic_hitl_overrides = {}
        state.proceed_despite_exceptions = False
    if from_step <= 4:
        state.elimination_result = None
    if from_step <= 5:
        state.goodwill_schedule = None
    if from_step <= 6:
        state.consolidated_tb = None
        state.journal_entries = []
        state.audit_versions = {}
        state.active_audit_version = 0
        state.current_draft_version = None
    if from_step <= 7:
        state.financial_statements = {}
        state.output_excel_path = None
        state.is_finalized = False


def _summarize_audit_versions(state: Optional[ConsolidationState]) -> List[Dict[str, Any]]:
    """Returns lightweight metadata summaries + KPI version-bridge metrics for all versions on a run."""
    if not state or not getattr(state, "audit_versions", None):
        return []
    out: List[Dict[str, Any]] = []
    for k in sorted(state.audit_versions.keys(), key=lambda x: int(x) if str(x).isdigit() else 9999):
        snap = state.audit_versions[k]
        if not snap:
            continue
        sm = dict(getattr(snap, "summary_metrics", None) or {})
        if not sm and (getattr(snap, "financial_statements", None) or {}).get("balance_sheet"):
            fs_d = snap.financial_statements or {}
            sm = JournalEntryEngine.compute_statement_summary_metrics(
                fs_d.get("balance_sheet"), fs_d.get("profit_and_loss"), getattr(snap, "consolidated_tb", None)
            )
        out.append({
            "version_num": snap.version_num,
            "version_label": snap.version_label,
            "status": snap.status,
            "created_at": snap.created_at,
            "frozen_at": snap.frozen_at,
            "frozen_by": snap.frozen_by,
            "freeze_note": snap.freeze_note,
            "entry_count": snap.entry_count,
            "transactional_count": snap.transactional_count,
            "presentational_count": snap.presentational_count,
            "net_pnl_impact": snap.net_pnl_impact,
            "reclass_volume": snap.reclass_volume,
            "summary_metrics": sm,
            "health_checks": dict(getattr(snap, "health_checks", None) or {}),
        })
    return out


def _is_active_audit_version_frozen(state: Optional[ConsolidationState]) -> bool:
    """True when audit_versions exist and the currently selected version snapshot is FROZEN."""
    if not state or not getattr(state, "audit_versions", None):
        return False
    ver = str(getattr(state, "active_audit_version", 0))
    snap = state.audit_versions.get(ver)
    return bool(snap and snap.status == "FROZEN")


def _assert_audit_version_editable() -> None:
    """Blocks Step 6B/7 mutations when viewing a FROZEN audit version."""
    if _is_active_audit_version_frozen(session.state):
        raise HTTPException(
            status_code=403,
            detail="Viewing a frozen audit version. Switch to the active Draft version or start a new Post-Audit version to edit."
        )


def _sync_step7_to_active_draft(state: Optional[ConsolidationState]) -> None:
    """Mirrors live Step 7 Notes/CFS/SOCIE/Custom Disclosures into the active Draft version snapshot."""
    if not state or not getattr(state, "audit_versions", None):
        return
    av = str(getattr(state, "active_audit_version", 0))
    snap = state.audit_versions.get(av)
    if not snap or snap.status != "DRAFT":
        return
    snap.note_disclosures = copy.deepcopy(getattr(state, "note_disclosures", None) or {})
    snap.custom_disclosures = copy.deepcopy(getattr(state, "custom_disclosures", None) or [])
    snap.unified_note_sequence = copy.deepcopy(getattr(state, "unified_note_sequence", None) or [])
    snap.unified_sequence_initialized = bool(getattr(state, "unified_sequence_initialized", False))
    snap.cash_flow_statement = copy.deepcopy(getattr(state, "cash_flow_statement", None))
    snap.equity_changes_statement = copy.deepcopy(getattr(state, "equity_changes_statement", None))


def _compute_step6_health_checks_safe(state: Optional[ConsolidationState]) -> Dict[str, Any]:
    if not state or not getattr(state, "consolidated_tb", None):
        return {}
    try:
        bs_data, pl_data = _build_statements_for_state(state)
        return JournalEntryEngine.compute_post_audit_health_checks(
            conso_tb=state.consolidated_tb,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_out=getattr(state, "cash_flow_statement", None),
            note_disclosures=getattr(state, "note_disclosures", None),
        )
    except Exception:
        return {}


def _assert_run_not_finalized() -> None:
    """Blocks mutations when the active consolidation run is finalized or Audit-Locked."""
    if session.state and getattr(session.state, "is_audit_locked", False):
        raise HTTPException(
            status_code=403,
            detail="Run is permanently Audit-Locked. Financial figures cannot be modified; use Comments to record notes or Branch as New Revision for a separate draft."
        )
    if session.state and getattr(session.state, "is_finalized", False):
        raise HTTPException(
            status_code=400,
            detail="Consolidation run is finalized and locked. Click 'Unlock as New Version' on Step 7 to create an editable revision."
        )

@app.post("/api/reset-baseline")
async def reset_baseline():
    """Resets session state to the benchmark multi-entity model."""
    _assert_run_not_finalized()
    async with pipeline_lock:
        session.initialize_baseline()
    raw_tbs = session.state.raw_tbs if session.state else []
    return {
        "success": True,
        "message": "Reset to benchmark multi-entity conglomerate fixture.",
        "entity_count": len(raw_tbs),
        "entities": [tb.entity_code for tb in raw_tbs]
    }

# --- Multi-Company Profile Endpoints ---

class SubsidiaryPayload(BaseModel):
    entity_code: Optional[str] = None
    entity_name: str
    company_reg_number: Optional[str] = None
    country_of_inc: Optional[str] = None
    date_of_inc: Optional[str] = None
    input_currency: str
    ownership_pct: float
    acquisition_date: str

    @field_validator("entity_name")
    @classmethod
    def validate_entity_name(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Entity name is mandatory.")
        return cleaned

    @field_validator("input_currency")
    @classmethod
    def validate_entity_currency(cls, v: str) -> str:
        cleaned = (v or "").strip().upper()
        if not cleaned:
            raise ValueError("Entity currency is mandatory.")
        return cleaned

    @field_validator("ownership_pct")
    @classmethod
    def validate_ownership_pct(cls, v: float) -> float:
        if math.isnan(v) or math.isinf(v):
            raise ValueError("Ownership percentage must be a finite number.")
        if v <= 0.0 or v > 100.0:
            raise ValueError("Ownership percentage must be between 0.01% and 100.00%.")
        if abs(round(v, 2) - v) > 1e-6:
            raise ValueError("Ownership percentage supports up to 2 decimal places.")
        return round(v, 2)

    @field_validator("acquisition_date")
    @classmethod
    def validate_acquisition_date(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Acquisition date is mandatory.")
        return cleaned

class CompanyProfilePayload(BaseModel):
    company_name: str
    company_code: str
    reporting_currency: str
    number_of_subsidiaries: int = Field(0, ge=0, le=100)
    subsidiaries: List[SubsidiaryPayload] = Field(default_factory=list)
    website_domain: Optional[str] = None
    auto_fetch_logo: bool = True
    remove_logo: bool = False
    logo_data_url: Optional[str] = None
    rollup_total_placement: Optional[str] = None

class LogoSearchRequest(BaseModel):
    company_name: str = ""
    website_domain: Optional[str] = None

class CompanySwitchRequest(BaseModel):
    company_id: str

class CreateRunRequest(BaseModel):
    company_id: str
    run_date: str
    run_name: str
    denomination: Optional[str] = "units"

class ResumeRunRequest(BaseModel):
    run_id: str
    company_id: Optional[str] = None

@app.get("/api/companies")
async def list_companies():
    """Lists all available client company profiles scoped to active user permissions."""
    companies = company_manager.list_companies()
    ctx = get_current_auth_ctx_var()
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        companies = [c for c in companies if c.get("company_id") in allowed]
    return {"companies": companies, "active_company_id": session.active_company_id}

@app.get("/api/companies/coa-template")
async def download_coa_template():
    """Downloads a clean 2-sheet Excel template (Level 6..Level 0) for a company's Base Chart of Accounts."""
    content = COAParser.generate_template_bytes()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="Base_Chart_of_Accounts_Template.xlsx"',
            "Cache-Control": "no-cache",
        },
    )


@app.get("/api/companies/{company_id}/coa/download")
async def download_company_coa(company_id: str):
    """Exports a company profile's currently saved Base Chart of Accounts in exact round-trip 2-sheet Excel format."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    if not prof.group_coa or not prof.group_coa.items:
        raise HTTPException(status_code=404, detail="No Chart of Accounts has been saved for this company yet.")
    content = COAParser.generate_template_bytes(coa=prof.group_coa)
    safe_code = re.sub(r"[^A-Za-z0-9_-]+", "_", (prof.company_code or prof.company_id or "Company")).strip("_") or "Company"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_code}_Chart_of_Accounts.xlsx"',
            "Cache-Control": "no-cache",
        },
    )

@app.post("/api/companies/switch")
async def switch_company(req: CompanySwitchRequest):
    """Switches active company workspace."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.company_id)
    prof = company_manager.get_company(req.company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{req.company_id}' not found.")
    async with pipeline_lock:
        session.initialize_company(prof.company_id, load_samples=False)
    return {"success": True, "active_company_id": session.active_company_id}

@app.get("/api/runs")
async def list_consolidation_runs(company_id: Optional[str] = None):
    """Lists consolidation runs across companies or for a specific company."""
    ctx = get_current_auth_ctx_var()
    if company_id and ctx is not None:
        assert_company_access(ctx, company_id)
    runs = run_manager.list_runs(company_id)
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        runs = [r for r in runs if r.get("company_id") in allowed]
    return {"runs": runs, "active_run_id": session.active_run_id}

@app.post("/api/runs/create")
async def create_new_run(req: CreateRunRequest):
    """Creates a fresh consolidation run record with user-defined immutable naming and unique run_id code."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.company_id)
    prof = company_manager.get_company(req.company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{req.company_id}' not found.")
    norm_denom = normalize_denomination(req.denomination or "units")
    async with pipeline_lock:
        try:
            rec = run_manager.create_run(
                prof.company_id,
                req.run_date,
                denomination=norm_denom,
                run_name=req.run_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        session.active_company_id = prof.company_id
        session.active_run_id = rec["run_id"]
        session.active_run_name = rec["run_name"]
        session.is_launcher_active = False
        session.initialize_company(prof.company_id, load_samples=False)
        session.state.period = req.run_date
        session.state.denomination = norm_denom
        session.state.denomination_factor = get_denomination_factor(norm_denom)
        if prof.group_coa and prof.group_coa.items:
            session.state.coa_snapshot = prof.group_coa.model_copy(deep=True)
        if getattr(prof, "statement_format_blueprint", None) is not None:
            session.state.format_blueprint_snapshot = prof.statement_format_blueprint.model_copy(deep=True)
        session.state.rollup_total_placement = getattr(prof, "rollup_total_placement", "bottom") or "bottom"
        _get_or_init_unified_sequence(session.state, prof.company_id, persist=False)
        run_manager.save_run_state(prof.company_id, rec["run_id"], session.state)
    return {"success": True, "run": rec}

@app.post("/api/runs/denomination")
async def switch_run_denomination(payload: Dict[str, Any] = Body(...)):
    """Switches the presentation denomination of the active run and session state."""
    _assert_run_not_finalized()
    _assert_audit_version_editable()
    denom_key = payload.get("denomination", "units")
    norm_denom = normalize_denomination(denom_key)
    denom_factor = get_denomination_factor(norm_denom)
    denom_label = get_denomination_label(norm_denom)
    async with pipeline_lock:
        if session.state:
            session.state.denomination = norm_denom
            session.state.denomination_factor = denom_factor
            from fs_conso.core.note_tb_linker import hydrate_all_run_notes
            hydrate_all_run_notes(session.state.company_id, session.state)
        if session.active_company_id and session.active_run_id:
            run_manager.update_run_denomination(session.active_company_id, session.active_run_id, norm_denom)
    return {
        "success": True,
        "denomination": norm_denom,
        "denomination_factor": denom_factor,
        "denomination_label": denom_label
    }

def _normalize_resumed_state(state: ConsolidationState, rec: Optional[Dict[str, Any]] = None) -> ConsolidationState:
    """Validates and normalizes resumed run state against actual persisted step artifacts."""
    if rec:
        if not getattr(state, "period", None) and rec.get("run_date"):
            state.period = rec["run_date"]
        if not getattr(state, "company_id", None) and rec.get("company_id"):
            state.company_id = rec["company_id"]

    raw_completed = set(getattr(state, "completed_steps", None) or [])
    terminal_num = step_registry.get_terminal_step().step_number
    total_steps = step_registry.get_total_steps()

    # Fast-path for genuinely completed runs (all steps 1..N present + raw TBs + tallied consolidated_tb)
    ctb_check = getattr(state, "consolidated_tb", None)
    if (
        all(n in raw_completed for n in range(1, total_steps + 1))
        and getattr(state, "raw_tbs", None)
        and ctb_check is not None
        and getattr(ctb_check, "rows", None)
        and abs(getattr(ctb_check, "total_consolidated", 999.0)) < 0.05
    ):
        state.completed_steps = list(range(1, total_steps + 1))
        state.current_step = terminal_num
        state.is_blocked = False
        return state

    valid_completed: List[int] = []

    # Step 1: Ingestion (requires raw_tbs)
    if 1 in raw_completed and getattr(state, "raw_tbs", None):
        valid_completed.append(1)

    # Step 2: Mapping (requires Step 1 + standardized_tbs + mapping_decisions with zero pending reviews)
    if (
        1 in valid_completed
        and 2 in raw_completed
        and getattr(state, "standardized_tbs", None)
        and getattr(state, "mapping_decisions", None)
        and not any(getattr(d, "needs_review", False) for d in state.mapping_decisions)
    ):
        valid_completed.append(2)

    # Step 3: Translation (requires Step 2 + translated_tbs)
    if 2 in valid_completed and 3 in raw_completed and getattr(state, "translated_tbs", None):
        valid_completed.append(3)

    # Step 4: Eliminations (requires Step 3 + elimination_result without unresolved blockers)
    elim = getattr(state, "elimination_result", None)
    if (
        3 in valid_completed
        and 4 in raw_completed
        and elim is not None
        and getattr(elim, "unresolved_hitl_count", 0) == 0
        and (getattr(elim, "exception_count", 0) == 0 or getattr(state, "proceed_despite_exceptions", False) or 5 in raw_completed)
    ):
        valid_completed.append(4)

    # Step 5: Goodwill (requires Step 4 + goodwill_schedule + explicit confirmation when subsidiaries exist)
    gw = getattr(state, "goodwill_schedule", None)
    gw_has_subs = any(
        not getattr(d, "is_parent", False)
        for d in (getattr(gw, "data_by_entity", {}) or {}).values()
    ) if gw is not None else False
    if (
        4 in valid_completed
        and 5 in raw_completed
        and gw is not None
        and (
            getattr(gw, "is_completed", False)
            or 6 in raw_completed
            or not gw_has_subs
        )
    ):
        valid_completed.append(5)

    # Step 6: Consolidation (requires Step 5 + strictly tallied consolidated_tb)
    ctb = getattr(state, "consolidated_tb", None)
    if (
        5 in valid_completed
        and 6 in raw_completed
        and ctb is not None
        and abs(getattr(ctb, "total_consolidated", 999.0)) < 0.05
    ):
        valid_completed.append(6)

    # Step 7: Statements (requires Step 6 + consolidated_tb + statements/excel/terminal marker)
    if (
        6 in valid_completed
        and terminal_num in raw_completed
        and ctb is not None
        and (bool(getattr(state, "financial_statements", None)) or bool(getattr(state, "output_excel_path", None)) or terminal_num in raw_completed)
    ):
        valid_completed.append(terminal_num)

    state.completed_steps = valid_completed
    if step_registry.is_pipeline_complete(valid_completed):
        state.current_step = terminal_num
        state.is_blocked = False
    else:
        next_step = (max(valid_completed) + 1) if valid_completed else 1
        state.current_step = max(1, min(total_steps, next_step))
        # Incomplete runs cannot remain marked finalized
        if getattr(state, "is_finalized", False):
            state.is_finalized = False

    return state


@app.post("/api/runs/resume")
async def resume_consolidation_run(req: ResumeRunRequest):
    """Resumes an existing consolidation run and restores full execution state."""
    rec = run_manager.get_run(req.run_id, req.company_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Run '{req.run_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, rec.get("company_id"))
    async with pipeline_lock:
        company_id = rec["company_id"]
        prof = company_manager.get_company(company_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
        old_run_cc = str(rec.get("company_code") or "").strip()
        rec, rec_changed = run_manager.reconcile_run_with_company(rec, prof, persist=True)
        if rec_changed:
            rmap = {old_run_cc: prof.company_code} if (old_run_cc and prof.company_code and old_run_cc.upper() != prof.company_code.upper()) else None
            company_manager.reconcile_historical_mappings(prof.company_id, code_rename_map=rmap)
        else:
            company_manager.reconcile_historical_mappings(prof.company_id)
        session.active_company_id = prof.company_id
        session.active_run_id = rec["run_id"]
        session.active_run_name = rec["run_name"]
        session.is_launcher_active = False
        session.pending_approval_state = None
        
        state_dict = rec.get("state")
        if state_dict:
            try:
                session.state = ConsolidationState(**state_dict)
            except Exception:
                session.initialize_company(prof.company_id, load_samples=False)
                session.state.period = rec.get("run_date", "")
                session.state.current_step = rec.get("current_step", 1)
                session.state.completed_steps = rec.get("completed_steps", [])
        else:
            session.initialize_company(prof.company_id, load_samples=False)
            session.state.period = rec.get("run_date", "")
            session.state.current_step = rec.get("current_step", 1)
            session.state.completed_steps = rec.get("completed_steps", [])

        if session.state:
            session.state.denomination = rec.get("denomination", "units")
            session.state.denomination_factor = rec.get("denomination_factor", 1.0)
            session.state = _normalize_resumed_state(session.state, rec)

        target_step = session.state.current_step or 1
        is_done = step_registry.is_pipeline_complete(session.state.completed_steps)
        is_fin = bool(getattr(session.state, "is_finalized", False)) and is_done
        return {
            "success": True,
            "run_id": session.active_run_id,
            "run_name": session.active_run_name,
            "company_id": session.active_company_id,
            "company_name": prof.company_name,
            "run_date": rec.get("run_date", ""),
            "reporting_currency": prof.reporting_currency,
            "denomination": rec.get("denomination", "units"),
            "denomination_factor": rec.get("denomination_factor", 1.0),
            "denomination_label": rec.get("denomination_label", "Units"),
            "current_step": target_step,
            "completed_steps": session.state.completed_steps,
            "is_completed": is_done,
            "is_finalized": is_fin,
            "is_audit_locked": bool(getattr(session.state, "is_audit_locked", False)) and is_done,
            "audit_locked_by": getattr(session.state, "audit_locked_by", None),
            "audit_locked_at": getattr(session.state, "audit_locked_at", None),
            "audit_lock_comment": getattr(session.state, "audit_lock_comment", None),
            "comment_count": len(getattr(session.state, "audit_comments", []) or []),
        }

@app.post("/api/runs/launcher-mode")
async def enter_launcher_mode():
    """Puts session in fresh run launcher mode with cleared top bar."""
    session.is_launcher_active = True
    session.active_run_id = None
    session.active_run_name = None
    return {"success": True, "is_launcher_active": True}

@app.get("/api/pipeline/steps")
async def get_pipeline_steps():
    """Returns dynamic pipeline steps registry metadata and total count."""
    term = step_registry.get_terminal_step()
    return {
        "success": True,
        "steps": step_registry.get_steps_metadata(),
        "total_steps": step_registry.get_total_steps(),
        "terminal_step": {
            "step_number": term.step_number,
            "step_id": term.step_id,
            "name": term.name,
            "description": term.description,
            "is_terminal": term.is_terminal,
        }
    }

def _can_view_telemetry(ctx: Any) -> bool:
    """Only active KPMG Master Controllers (outside Persona Preview) or explicit audit.telemetry holders see model/token/cost telemetry."""
    if ctx is None:
        return True
    if getattr(ctx, "is_master_controller", False) and not getattr(ctx, "is_preview_active", False):
        return True
    perms = getattr(ctx, "effective_permissions", None) or {}
    return bool(perms.get("audit.telemetry"))


@app.get("/api/runs/{run_id}/details")
async def get_run_telemetry_details(run_id: str, company_id: Optional[str] = None):
    """Returns deep execution telemetry, step-by-step token and cost drill-down, and audit trail for a run."""
    rec = run_manager.get_run(run_id, company_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, rec.get("company_id"))
        if not _can_view_telemetry(ctx):
            raise HTTPException(status_code=403, detail="Telemetry drill-down requires KPMG Master or audit.telemetry permission.")

    state_dict = rec.get("state") or {}
    raw_traces = state_dict.get("agent_traces") or []
    audit_trail = state_dict.get("audit_trail") or []
    overall_tokens = state_dict.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    # Active model from run state or config fallback
    active_model = state_dict.get("active_model") or getattr(config, "gemini_model", None) or "gemini-1.5-flash"

    # Index traces by node_id (and keep list of Step 7 sub-traces for Code-vs-Agent telemetry)
    traces_by_node = {t.get("node_id"): t for t in raw_traces if isinstance(t, dict) and t.get("node_id")}
    step7_sub_traces = [
        t for t in raw_traces
        if isinstance(t, dict) and t.get("node_id") in (
            "socie_ingestor_code",
            "socie_ingestor_agent",
            "socie_evaluator",
            "socie_checks_engine",
            "note_ingestor",
            "cash_flow_non_tb_analyzer",
        )
    ]

    # Self-healing synthesis: Only synthesize mapper trace if Step 2 actually ran (mapping_decisions or step 2 completed)
    mapping_decisions = state_dict.get("mapping_decisions") or []
    comp_steps = rec.get("completed_steps") or []
    has_mapper_activity = bool(mapping_decisions) or (2 in comp_steps)
    if has_mapper_activity and ("mapper" not in traces_by_node or not (traces_by_node["mapper"].get("token_usage") or {}).get("total_tokens")):
        ai_calls = [
            {
                "local_code": d.get("local_code"),
                "description": d.get("local_description"),
                "group_code": d.get("group_code"),
                "confidence": d.get("confidence", 1.0),
                "reasoning": d.get("reasoning", "")
            }
            for d in mapping_decisions if isinstance(d, dict) and d.get("method") == "GEMINI_AI"
        ][:10]
        exact_count = len([d for d in mapping_decisions if isinstance(d, dict) and d.get("method") in ("HISTORICAL_RULE", "DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "ACCOUNTING_SYNONYM", "USER_APPROVED_RULE")])
        ai_count = len([d for d in mapping_decisions if isinstance(d, dict) and d.get("method") == "GEMINI_AI"])
        has_pending = any(isinstance(d, dict) and d.get("needs_review") for d in mapping_decisions)
        traces_by_node["mapper"] = {
            "node_id": "mapper",
            "agent_role": "COAMappingAgent",
            "status": "WARNING" if has_pending else "SUCCESS",
            "execution_time_ms": traces_by_node.get("mapper", {}).get("execution_time_ms", 0.0),
            "input_summary": {
                "raw_tbs_count": len(state_dict.get("raw_tbs") or []),
                "total_accounts_to_map": len(mapping_decisions),
                "confidence_threshold": getattr(config, "ai_confidence_threshold", 0.85)
            },
            "output_summary": {
                "exact_rule_matches": exact_count,
                "gemini_ai_inferred": ai_count,
                "flagged_for_review": len([d for d in mapping_decisions if isinstance(d, dict) and d.get("needs_review")])
            },
            "decisions_count": len(mapping_decisions),
            "token_usage": overall_tokens,
            "ai_calls": ai_calls,
            "details": f"Standardized {len(mapping_decisions)} GLs ({exact_count} exact, {ai_count} AI inferred)."
        }

    step_breakdowns = []
    total_prompt = 0
    total_comp = 0

    for step in step_registry.get_all_steps():
        trace = traces_by_node.get(step.node_id) or {}
        tok = dict(trace.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
        exec_ms = float(trace.get("execution_time_ms", 0.0) or 0.0)
        if step.step_id == "statements" and step7_sub_traces:
            for st_t in step7_sub_traces:
                st_tok = st_t.get("token_usage") or {}
                tok["prompt_tokens"] = tok.get("prompt_tokens", 0) + int(st_tok.get("prompt_tokens", 0) or 0)
                tok["completion_tokens"] = tok.get("completion_tokens", 0) + int(st_tok.get("completion_tokens", 0) or 0)
                tok["total_tokens"] = tok.get("total_tokens", 0) + int(st_tok.get("total_tokens", 0) or 0)
                exec_ms += float(st_t.get("execution_time_ms", 0.0) or 0.0)
        prompt_t = tok.get("prompt_tokens", 0)
        comp_t = tok.get("completion_tokens", 0)
        total_prompt += prompt_t
        total_comp += comp_t

        cost_info = step_registry.calculate_cost(prompt_t, comp_t, active_model)

        deterministic_items = []
        llm_items = []

        inp_sum = trace.get("input_summary") or {}
        out_sum = trace.get("output_summary") or {}
        ai_calls = trace.get("ai_calls") or []

        if step.step_id == "ingestion":
            valid_cnt = out_sum.get("valid_entities", inp_sum.get("entity_count", 0))
            tot_deb = out_sum.get("total_debits_validated", 0.0)
            deterministic_items.append(f"Ingested and validated {valid_cnt} entity trial balances (debit = credit equality verified).")
            if tot_deb > 0:
                deterministic_items.append(f"Total debits verified: ₹{tot_deb:,.2f}.")
            deterministic_items.append("Verified foreign currency exchange rates present for all perimeter entities.")
        elif step.step_id == "mapping":
            if "mapper" not in traces_by_node:
                deterministic_items.append("Step not yet executed.")
                llm_items.append("Pending execution.")
            else:
                exact_count = out_sum.get("exact_rule_matches", 0)
                ai_count = out_sum.get("gemini_ai_inferred", 0)
                if exact_count > 0:
                    deterministic_items.append(f"Deterministic resolution: {exact_count} GL accounts mapped via Direct Code Match, Synonym, or Approved Rules.")
                else:
                    deterministic_items.append("Evaluated Group COA master rules and Level 0 taxonomy.")
                if ai_count > 0 or ai_calls:
                    llm_items.append(f"AI Reasoning: {ai_count} ambiguous account(s) categorized using Gemini semantic judge.")
                    for call in ai_calls[:10]:
                        llm_items.append(f"[{call.get('local_code')}] {call.get('description')} -> {call.get('group_code')} (Confidence: {call.get('confidence', 0):.0%})")
                else:
                    llm_items.append("No ambiguous accounts required LLM inference; 100% resolved deterministically.")
        elif step.step_id == "translation":
            deterministic_items.append("Applied closing, average, and historical FX spot rates per Ind AS 21.")
            deterministic_items.append("Plugged Foreign Currency Translation Reserve (FCTR) to balance translated sheet.")
        elif step.step_id == "eliminations":
            matched = out_sum.get("matched_pairs", 0)
            warnings = out_sum.get("within_tolerance_warnings", 0)
            vouchers = out_sum.get("elimination_vouchers_created", 0)
            deterministic_items.append(f"Matched {matched} intercompany pair(s) across entities within dual tolerances.")
            if warnings > 0:
                deterministic_items.append(f"{warnings} pairs flagged with tolerance warnings.")
            deterministic_items.append(f"Auto-generated {vouchers} elimination vouchers.")
        elif step.step_id == "goodwill":
            tot_gw = out_sum.get("total_goodwill", 0.0)
            tot_cr = out_sum.get("total_capital_reserve", 0.0)
            deterministic_items.append("Summed Level 0 Share Capital from mapped subsidiary trial balances.")
            deterministic_items.append(f"Acquisition accounting: Goodwill = ₹{tot_gw:,.2f}, Capital Reserve = ₹{tot_cr:,.2f}.")
            llm_items.append("Parent investment account matching against subsidiary equity.")
        elif step.step_id == "consolidation":
            accts = out_sum.get("consolidated_accounts_count", 0)
            net_tot = out_sum.get("net_consolidated_total", 0.0)
            tallied = out_sum.get("is_strictly_tallied", True)
            deterministic_items.append(f"Matrix compilation: Aggregated {accts} Group COA lines across entities and eliminations.")
            deterministic_items.append(f"Tallied verification: Net Consolidated Total = {net_tot:.4f} ({'Strictly Balanced' if tallied else 'Imbalance Detected'}).")
        elif step.step_id == "statements":
            deterministic_items.append("Generated structured IND AS Balance Sheet and Statement of Profit and Loss.")
            deterministic_items.append("Generated Excel workbook with 100% dynamic cell formulas linking raw TBs -> translated -> eliminations -> consolidated.")
            for st_t in step7_sub_traces:
                nid = st_t.get("node_id")
                det = st_t.get("details") or ""
                st_tok = st_t.get("token_usage") or {}
                t_tot = int(st_tok.get("total_tokens", 0) or 0)
                if nid in ("socie_ingestor_code", "socie_evaluator", "socie_checks_engine"):
                    if det:
                        deterministic_items.append(f"[Code] {det}")
                elif nid == "socie_ingestor_agent":
                    if det:
                        llm_items.append(f"[AI Agent · {t_tot:,} tokens] {det}")
                elif nid in ("note_ingestor", "cash_flow_non_tb_analyzer"):
                    if t_tot > 0:
                        llm_items.append(f"[AI Agent · {t_tot:,} tokens] {det or st_t.get('agent_role')}")
                    elif det:
                        deterministic_items.append(f"[Code] {det}")

        status = trace.get("status") or ("SUCCESS" if step.step_number in rec.get("completed_steps", []) else "PENDING")

        step_breakdowns.append({
            "step_number": step.step_number,
            "step_id": step.step_id,
            "name": step.name,
            "agent_role": step.agent_role,
            "status": status,
            "execution_time_ms": round(exec_ms, 2),
            "token_usage": tok,
            "cost": cost_info,
            "cost_usd_formatted": cost_info.get("cost_usd_formatted", "$0.00"),
            "cost_inr_formatted": cost_info.get("cost_inr_formatted", "₹0.00"),
            "deterministic_summary": deterministic_items,
            "deterministic_decisions": deterministic_items,
            "llm_summary": llm_items,
            "llm_decisions": llm_items,
            "details": trace.get("details"),
        })

    # Total cost calculation
    total_cost_info = step_registry.calculate_cost(
        prompt_tokens=overall_tokens.get("prompt_tokens", total_prompt),
        completion_tokens=overall_tokens.get("completion_tokens", total_comp),
        model_name=active_model
    )
    total_cost_info["steps"] = step_breakdowns

    is_strictly_complete = step_registry.is_pipeline_complete(comp_steps)
    effective_finalized = bool(rec.get("is_finalized", False)) and is_strictly_complete
    effective_audit_locked = bool(rec.get("is_audit_locked", False) or state_dict.get("is_audit_locked", False)) and is_strictly_complete
    effective_status = "FINALIZED" if effective_finalized else ("COMPLETED" if is_strictly_complete else rec.get("status"))

    return {
        "success": True,
        "run_id": rec.get("run_id"),
        "run_name": rec.get("run_name"),
        "company_name": rec.get("company_name"),
        "company_code": rec.get("company_code"),
        "run_date": rec.get("run_date"),
        "status": effective_status,
        "is_completed": is_strictly_complete,
        "is_finalized": effective_finalized,
        "is_audit_locked": effective_audit_locked,
        "audit_locked_by": rec.get("audit_locked_by") or state_dict.get("audit_locked_by"),
        "audit_locked_at": rec.get("audit_locked_at") or state_dict.get("audit_locked_at"),
        "audit_lock_comment": rec.get("audit_lock_comment") or state_dict.get("audit_lock_comment"),
        "comment_count": len(state_dict.get("audit_comments", []) or []),
        "audit_comments": state_dict.get("audit_comments", []) or [],
        "current_step": rec.get("current_step", 1),
        "completed_steps": comp_steps,
        "model": active_model,
        "total_cost": total_cost_info,
        "telemetry": total_cost_info,
        "step_breakdowns": step_breakdowns,
        "step_breakdown": step_breakdowns,
        "teacher_score": state_dict.get("teacher_score", 100.0),
        "teacher_evaluation": state_dict.get("teacher_evaluation", {}),
        "audit_trail_count": len(audit_trail),
    }

def _read_and_parse_coa_upload(file_bytes: bytes, raw_filename: str):
    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded Chart of Accounts file is empty.")
    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"COA file exceeds maximum {MAX_FILE_SIZE // (1024*1024)}MB limit.")
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", (raw_filename or "coa.xlsx").replace("\\", "/").split("/")[-1])
    try:
        coa, telemetry = DualEngineCOAIngestor.ingest(file_bytes, safe_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse Chart of Accounts: {sanitize_error_message(str(exc))}")
    return coa, safe_name, telemetry


def _merge_coa_and_format_telemetry(
    coa_tel: Optional[Dict[str, Any]],
    fmt_tel: Optional[Dict[str, Any]],
    recon_rep: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Aggregates stepwise token usage, cost, latency, and stages across COA, Format, and Reconciliation agents."""
    parts = [t for t in (fmt_tel, coa_tel, recon_rep) if isinstance(t, dict) and t]
    if not parts:
        return None
    if len(parts) == 1 and coa_tel is parts[0]:
        return coa_tel

    stages: List[Dict[str, Any]] = []
    p_tok = 0
    c_tok = 0
    cost_usd = 0.0
    cost_inr = 0.0
    exec_ms = 0.0
    rerouted = False
    models_used: List[str] = []
    soft_warnings: List[str] = []
    gate_reasons: List[str] = []

    for part in parts:
        for st in (part.get("stages") or []):
            stages.append(st)
        tok = part.get("token_usage") or {}
        p_tok += int(tok.get("prompt_tokens", 0) or 0)
        c_tok += int(tok.get("completion_tokens", 0) or 0)
        cost_usd += float(part.get("cost_usd", 0.0) or 0.0)
        cost_inr += float(part.get("cost_inr", 0.0) or 0.0)
        exec_ms += float(part.get("execution_time_ms", 0.0) or 0.0)
        if part.get("rerouted_to_agent") or part.get("provenance") == "GEMINI_AI" or int(part.get("ai_l0_count", 0) or 0) > 0:
            rerouted = True
        m_name = part.get("model")
        if m_name and m_name != "Deterministic Rule Engine" and m_name not in models_used:
            models_used.append(str(m_name))
        for w in (part.get("soft_warnings") or []):
            if w and w not in soft_warnings:
                soft_warnings.append(w)
        for gr in (part.get("gate_reasons") or []):
            if gr and gr not in gate_reasons:
                gate_reasons.append(gr)
        ver = part.get("verification") or {}
        for iss in (ver.get("issues") or []):
            if iss and iss not in soft_warnings:
                soft_warnings.append(iss)

    tot_tok = p_tok + c_tok
    prov = "GEMINI_AI" if (rerouted or tot_tok > 0) else "DETERMINISTIC"
    return {
        "provenance": prov,
        "provenance_label": "AI Agent" if prov == "GEMINI_AI" else "Deterministic Match",
        "model": ", ".join(models_used) if models_used else "Deterministic Rule Engine",
        "rerouted_to_agent": prov == "GEMINI_AI",
        "gate_reasons": gate_reasons,
        "soft_warnings": soft_warnings,
        "bs_account_count": (coa_tel or {}).get("bs_account_count", 0),
        "pl_account_count": (coa_tel or {}).get("pl_account_count", 0),
        "execution_time_ms": round(exec_ms, 2),
        "token_usage": {
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "total_tokens": tot_tok,
        },
        "cost_usd": round(cost_usd, 6),
        "cost_inr": round(cost_inr, 4),
        "cost_usd_formatted": f"${cost_usd:.4f}" if cost_usd > 0 else "$0.00",
        "cost_inr_formatted": f"₹{cost_inr:.2f}" if cost_inr > 0 else "₹0.00",
        "stages": stages,
        "verification": (recon_rep or {}).get("verification") or (coa_tel or {}).get("verification") or {},
    }


def _build_coa_preview_response(
    coa: Any,
    filename: str,
    telemetry: Optional[Dict[str, Any]],
    preview_id: Optional[str] = None,
    extraction_method: Optional[str] = None,
    rollup_total_placement: str = "bottom",
    format_blueprint: Optional[StatementFormatBlueprint] = None,
    format_source_files: Optional[List[str]] = None,
    can_undo: bool = False,
    can_redo: bool = False,
) -> Dict[str, Any]:
    formats = FinancialStatementBuilder.build_coa_statement_formats(
        coa, rollup_total_placement=rollup_total_placement, format_blueprint=format_blueprint
    )
    is_two_sheet_file = bool(
        (telemetry and not telemetry.get("rerouted_to_agent", False) and telemetry.get("provenance") != "GEMINI_AI")
    )
    if telemetry is None:
        inferred_prov = extraction_method or (
            format_blueprint.extraction_method if format_blueprint else "DETERMINISTIC"
        )
        inferred_label = "AI Agent" if inferred_prov == "GEMINI_AI" else "Deterministic Match"
        tel = {
            "provenance": inferred_prov,
            "provenance_label": inferred_label,
            "rerouted_to_agent": inferred_prov == "GEMINI_AI",
            "is_standard_two_sheet": bool(filename.lower().endswith((".xlsx", ".xls")) and inferred_prov != "GEMINI_AI"),
            "gate_reasons": [],
            "execution_time_ms": 0.0,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "cost_usd_formatted": "$0.00",
            "cost_inr_formatted": "₹0.00",
            "stages": [],
        }
    else:
        tel = dict(telemetry)
        tel.setdefault("is_standard_two_sheet", is_two_sheet_file)
    merged_warnings: List[str] = []
    for w in list(tel.get("soft_warnings") or []) + list(formats.get("warnings", []) or []):
        if w and w not in merged_warnings:
            merged_warnings.append(w)

    matrix = COAFormatReconciler.build_hierarchy_matrix(format_blueprint, coa)
    recon = (format_blueprint.reconciliation_summary if format_blueprint else {}) or {}
    unmapped = list(recon.get("unmapped_l0_accounts") or [])
    l0_cnt = len(coa.get_level_0_items()) if coa else 0
    bs_cnt = tel.get("bs_account_count") or (
        len([r for r in (format_blueprint.bs_rows if format_blueprint else []) if r.row_kind == "line_item"])
        if format_blueprint
        else sum(1 for it in (coa.items.values() if coa else []) if it.fs_statement != "PL")
    )
    pl_cnt = tel.get("pl_account_count") or (
        len([r for r in (format_blueprint.pl_rows if format_blueprint else []) if r.row_kind == "line_item"])
        if format_blueprint
        else sum(1 for it in (coa.items.values() if coa else []) if it.fs_statement == "PL")
    )
    return {
        "success": True,
        "preview_id": preview_id,
        "filename": filename,
        "has_format_blueprint": bool(format_blueprint is not None),
        "format_source_files": list(format_source_files or (format_blueprint.source_files if format_blueprint else []) or []),
        "format_extraction_method": format_blueprint.extraction_method if format_blueprint else None,
        "provenance": tel.get("provenance", "DETERMINISTIC"),
        "provenance_label": tel.get("provenance_label", "Deterministic Match"),
        "is_standard_two_sheet": bool(tel.get("is_standard_two_sheet", is_two_sheet_file)),
        "gate_reasons": tel.get("gate_reasons") or [],
        "soft_warnings": tel.get("soft_warnings") or [],
        "verification": tel.get("verification") or {},
        "account_counts": {
            "total": len(coa.items) if coa else 0,
            "level_0": l0_cnt,
            "bs_accounts": bs_cnt,
            "pl_accounts": pl_cnt,
        },
        "balance_sheet_format": formats["balance_sheet"],
        "profit_and_loss_format": formats["profit_and_loss"],
        "hierarchy_matrix": matrix,
        "unmapped_l0_accounts": unmapped,
        "reconciliation_summary": {
            "deterministic_l0_count": recon.get("deterministic_l0_count", 0),
            "ai_l0_count": recon.get("ai_l0_count", 0),
            "unmapped_count": len(unmapped),
        },
        "can_undo": can_undo,
        "can_redo": can_redo,
        "warnings": merged_warnings,
    }


@app.post("/api/companies/coa/preview")
async def preview_uploaded_coa(
    coa_file: Optional[UploadFile] = File(None),
    format_files: List[UploadFile] = File(default=[]),
    company_id: Optional[str] = Form(None),
    rollup_total_placement: Optional[str] = Form(None),
):
    """Runs concurrent COA & Reference Format ingestion, reconciles L0s, and returns live preview + interactive matrix."""
    ctx = get_current_auth_ctx_var()
    user_scope = ctx.user_id if ctx else "global"
    if company_id and ctx is not None:
        assert_company_access(ctx, company_id)
    prof_for_preview = company_manager.get_company(company_id) if company_id else None
    placement = (
        rollup_total_placement.strip().lower()
        if rollup_total_placement and rollup_total_placement.strip().lower() in ("bottom", "top_inline")
        else (getattr(prof_for_preview, "rollup_total_placement", "bottom") if prof_for_preview else "bottom")
    )

    valid_format_uploads = [uf for uf in (format_files or []) if uf is not None and uf.filename]
    has_coa_upload = bool(coa_file is not None and coa_file.filename)
    has_fmt_upload = len(valid_format_uploads) > 0
    if not has_coa_upload and not has_fmt_upload:
        raise HTTPException(
            status_code=400,
            detail="Please upload a Base COA Excel/CSV file and/or Reference Statement Format file(s).",
        )

    coa_bytes = await coa_file.read() if has_coa_upload else b""
    fmt_pairs: List[Tuple[str, bytes]] = []
    for uf in valid_format_uploads:
        raw_b = await uf.read()
        fmt_pairs.append((uf.filename or "format.png", raw_b))

    async def _run_coa():
        if not has_coa_upload:
            return None
        return await asyncio.to_thread(_read_and_parse_coa_upload, coa_bytes, coa_file.filename or "coa.xlsx")

    async def _run_fmt():
        if not has_fmt_upload:
            return None
        try:
            return await asyncio.to_thread(StatementFormatIngestor.ingest_files, fmt_pairs)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Failed to parse Reference Format: {sanitize_error_message(str(exc))}")

    coa_res, fmt_res = await asyncio.gather(_run_coa(), _run_fmt())

    coa = coa_res[0] if coa_res else (
        prof_for_preview.group_coa.model_copy(deep=True)
        if prof_for_preview and getattr(prof_for_preview, "group_coa", None)
        else None
    )
    safe_name = coa_res[1] if coa_res else (prof_for_preview.coa_filename if prof_for_preview else "")
    coa_tel = coa_res[2] if coa_res else None

    bp = fmt_res[0] if fmt_res else (
        prof_for_preview.statement_format_blueprint.model_copy(deep=True)
        if prof_for_preview and getattr(prof_for_preview, "statement_format_blueprint", None) is not None
        else None
    )
    fmt_tel = fmt_res[1] if fmt_res else None
    fmt_names = list(bp.source_files or []) if bp is not None else []
    recon_rep: Optional[Dict[str, Any]] = None

    if bp is not None:
        try:
            bp, coa, recon_rep = await asyncio.to_thread(COAFormatReconciler.reconcile, bp, coa)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Failed to reconcile COA with Reference Format: {sanitize_error_message(str(exc))}")

    combined_tel = _merge_coa_and_format_telemetry(coa_tel, fmt_tel, recon_rep)
    if combined_tel is None:
        combined_tel = {
            "provenance": "DETERMINISTIC",
            "provenance_label": "Deterministic Match",
            "rerouted_to_agent": False,
            "execution_time_ms": 0.0,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "cost_usd": 0.0,
            "cost_inr": 0.0,
            "cost_usd_formatted": "$0.00",
            "cost_inr_formatted": "₹0.00",
            "stages": [],
        }

    eff_filename = safe_name or (fmt_names[0] if fmt_names else "Company_Format")
    preview_id = DualEngineCOAIngestor.store_preview(
        coa=coa,
        filename=eff_filename,
        provenance=combined_tel.get("provenance", "DETERMINISTIC"),
        telemetry=combined_tel,
        user_scope=user_scope,
        extra={
            "format_blueprint": bp,
            "format_source_files": fmt_names,
            "has_coa_upload": has_coa_upload,
            "has_fmt_upload": has_fmt_upload,
            "undo_stack": [],
            "redo_stack": [],
        },
    )
    if company_id and combined_tel.get("rerouted_to_agent"):
        prof = prof_for_preview
        if prof:
            ent_count = (
                len(prof.entity_hierarchy.entities)
                if prof.entity_hierarchy and getattr(prof.entity_hierarchy, "entities", None)
                else max(1, 1 + int(prof.number_of_subsidiaries or 0))
            )
            summary_min = {
                "company_id": prof.company_id,
                "company_code": prof.company_code or prof.company_id.upper(),
                "company_name": prof.company_name,
                "reporting_currency": prof.reporting_currency,
                "entity_count": ent_count,
                "coa_filename": eff_filename,
                "coa_account_count": len(coa.items) if coa else 0,
                "format_source_files": fmt_names,
            }
            desc_parts = []
            if has_coa_upload:
                desc_parts.append(f"COA '{safe_name}'")
            if has_fmt_upload:
                desc_parts.append(f"Format ({', '.join(fmt_names)})")
            _record_company_profile_audit_event(
                action="COA_AI_PREVIEW",
                summary=summary_min,
                ctx=ctx,
                coa_telemetry=combined_tel,
                changes=[f"Analyzed {' + '.join(desc_parts)} via AI Agent — pending save"],
                coa_changed=False,
                preview_id=preview_id,
            )
    return await asyncio.to_thread(
        _build_coa_preview_response,
        coa,
        eff_filename,
        combined_tel,
        preview_id=preview_id,
        rollup_total_placement=placement,
        format_blueprint=bp,
        format_source_files=fmt_names,
    )


@app.post("/api/companies/coa/preview/{preview_id}/mutate")
async def mutate_coa_preview(
    preview_id: str,
    body: Dict[str, Any] = Body(...),
):
    """Applies sub-20ms deterministic row, L0 reassignment, or Level column mutations on a scoped preview."""
    ctx = get_current_auth_ctx_var()
    user_scope = ctx.user_id if ctx else "global"
    cached = DualEngineCOAIngestor.peek_preview(preview_id, user_scope=user_scope)
    if not cached:
        raise HTTPException(status_code=404, detail="Preview session expired or unauthorized.")

    action = str(body.get("action") or "").strip()
    placement = str(body.get("rollup_total_placement") or "bottom").strip().lower()
    if placement not in ("bottom", "top_inline"):
        placement = "bottom"

    undo_stack: List[Tuple[Any, Any]] = cached.setdefault("undo_stack", [])
    redo_stack: List[Tuple[Any, Any]] = cached.setdefault("redo_stack", [])
    if action == "undo":
        if not undo_stack:
            raise HTTPException(status_code=400, detail="Nothing to undo.")
        cur_bp = cached.get("format_blueprint").model_copy(deep=True) if cached.get("format_blueprint") is not None else None
        cur_coa = cached.get("coa").model_copy(deep=True) if cached.get("coa") is not None else None
        prev_bp, prev_coa = undo_stack.pop()
        redo_stack.append((cur_bp, cur_coa))
        if len(redo_stack) > 30:
            redo_stack.pop(0)
        cached["format_blueprint"] = prev_bp
        cached["coa"] = prev_coa
    elif action == "redo":
        if not redo_stack:
            raise HTTPException(status_code=400, detail="Nothing to redo.")
        cur_bp = cached.get("format_blueprint").model_copy(deep=True) if cached.get("format_blueprint") is not None else None
        cur_coa = cached.get("coa").model_copy(deep=True) if cached.get("coa") is not None else None
        next_bp, next_coa = redo_stack.pop()
        undo_stack.append((cur_bp, cur_coa))
        if len(undo_stack) > 30:
            undo_stack.pop(0)
        cached["format_blueprint"] = next_bp
        cached["coa"] = next_coa
    else:
        snap_bp = cached.get("format_blueprint").model_copy(deep=True) if cached.get("format_blueprint") is not None else None
        snap_coa = cached.get("coa").model_copy(deep=True) if cached.get("coa") is not None else None
        try:
            new_bp, new_coa, _warns = COAFormatReconciler.mutate(
                cached.get("format_blueprint"),
                cached.get("coa"),
                action,
                body,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        undo_stack.append((snap_bp, snap_coa))
        if len(undo_stack) > 30:
            undo_stack.pop(0)
        redo_stack.clear()
        cached["format_blueprint"] = new_bp
        cached["coa"] = new_coa

    return _build_coa_preview_response(
        cached.get("coa"),
        cached.get("filename") or "Base Chart of Accounts",
        cached.get("telemetry"),
        preview_id=preview_id,
        rollup_total_placement=placement,
        format_blueprint=cached.get("format_blueprint"),
        format_source_files=cached.get("format_source_files"),
        can_undo=len(undo_stack) > 0,
        can_redo=len(redo_stack) > 0,
    )


@app.get("/api/companies/{company_id}/coa/preview")
async def get_company_coa_preview(company_id: str, rollup_total_placement: Optional[str] = None):
    """Returns the live Balance Sheet & Profit and Loss format preview + interactive matrix for an existing Company Profile."""
    ctx = get_current_auth_ctx_var()
    user_scope = ctx.user_id if ctx else "global"
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    placement = (
        rollup_total_placement.strip().lower()
        if rollup_total_placement and rollup_total_placement.strip().lower() in ("bottom", "top_inline")
        else getattr(prof, "rollup_total_placement", "bottom")
    )
    bp = getattr(prof, "statement_format_blueprint", None)
    if not prof.group_coa and bp is None:
        return {
            "success": True,
            "preview_id": None,
            "filename": prof.coa_filename or "",
            "has_format_blueprint": False,
            "format_source_files": [],
            "provenance": prof.coa_extraction_method or "DETERMINISTIC",
            "provenance_label": "AI Agent" if prof.coa_extraction_method == "GEMINI_AI" else "Deterministic Match",
            "is_standard_two_sheet": False,
            "gate_reasons": [],
            "account_counts": {"total": 0, "level_0": 0, "bs_accounts": 0, "pl_accounts": 0},
            "balance_sheet_format": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0},
            "profit_and_loss_format": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0},
            "hierarchy_matrix": {"max_level": 3, "level_headers": ["Level 3", "Level 2", "Level 1"], "rows": [], "leaf_targets": []},
            "unmapped_l0_accounts": [],
            "warnings": [],
            "rollup_total_placement": placement,
        }
    tel = getattr(prof, "format_telemetry", None) or prof.coa_telemetry
    eff_fn = prof.coa_filename or ((prof.format_source_files or [None])[0]) or "Base Chart of Accounts"
    # Seed a scoped preview session so user can interactively drag-and-drop edit an existing company profile right away
    preview_id = DualEngineCOAIngestor.store_preview(
        coa=prof.group_coa.model_copy(deep=True) if prof.group_coa else ChartOfAccounts(),
        filename=eff_fn,
        provenance=(tel or {}).get("provenance") or prof.coa_extraction_method or "DETERMINISTIC",
        telemetry=tel or {},
        user_scope=user_scope,
        extra={
            "format_blueprint": bp.model_copy(deep=True) if bp is not None else None,
            "format_source_files": list(getattr(prof, "format_source_files", None) or []),
            "has_coa_upload": False,
            "has_fmt_upload": False,
            "undo_stack": [],
            "redo_stack": [],
        },
    )
    return _build_coa_preview_response(
        prof.group_coa,
        eff_fn,
        tel,
        preview_id=preview_id,
        extraction_method=prof.coa_extraction_method,
        rollup_total_placement=placement,
        format_blueprint=bp,
        format_source_files=getattr(prof, "format_source_files", None),
    )


def _compute_coa_diff(old_coa: Any, new_coa: Any, old_filename: str, new_filename: str) -> Dict[str, Any]:
    """Computes structured before/after Chart of Accounts differences for audit trail persistence."""
    old_items = getattr(old_coa, "items", None) or {}
    new_items = getattr(new_coa, "items", None) or {}
    old_codes = set(old_items.keys())
    new_codes = set(new_items.keys())

    added_codes = sorted(new_codes - old_codes)
    removed_codes = sorted(old_codes - new_codes)
    modified_entries: List[str] = []
    for code in sorted(old_codes & new_codes):
        o = old_items[code]
        n = new_items[code]
        o_lvls = o.get_levels_map() if hasattr(o, "get_levels_map") else {}
        n_lvls = n.get_levels_map() if hasattr(n, "get_levels_map") else {}
        if (
            (o.account_name or "") != (n.account_name or "")
            or str(o.account_type) != str(n.account_type)
            or (o.fs_statement or "") != (n.fs_statement or "")
            or (o.rollup_operator or "+") != (n.rollup_operator or "+")
            or o_lvls != n_lvls
        ):
            modified_entries.append(f"{code}: {o.account_name} -> {n.account_name}")

    return {
        "previous_filename": old_filename or "None",
        "new_filename": new_filename or "Base COA",
        "previous_count": len(old_items),
        "new_count": len(new_items),
        "added_count": len(added_codes),
        "removed_count": len(removed_codes),
        "modified_count": len(modified_entries),
        "added_samples": [f"{c} - {new_items[c].account_name}" for c in added_codes[:12]],
        "removed_samples": [f"{c} - {old_items[c].account_name}" for c in removed_codes[:12]],
        "modified_samples": modified_entries[:12],
    }


def _extract_profile_subsidiaries_map(prof: Any) -> Dict[str, str]:
    eh = getattr(prof, "entity_hierarchy", None)
    if not eh or not getattr(eh, "entities", None):
        return {}
    p_code = getattr(eh, "parent_code", "Company_P")
    out: Dict[str, str] = {}
    for code, ent in eh.entities.items():
        if code == p_code:
            continue
        pct = round(float(getattr(ent, "holding_percentage", 1.0)) * 100.0, 2)
        out[code] = f"{getattr(ent, 'entity_name', code)} ({getattr(ent, 'input_currency', 'INR')}, {pct}%)"
    return out


def _compute_format_diff(
    old_bp: Optional[StatementFormatBlueprint],
    new_bp: Optional[StatementFormatBlueprint],
    old_files: Optional[List[str]] = None,
    new_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Computes structured before/after Reference Statement Format differences for Audit Ledger persistence."""
    old_all = (list(old_bp.bs_rows or []) + list(old_bp.pl_rows or [])) if old_bp else []
    new_all = (list(new_bp.bs_rows or []) + list(new_bp.pl_rows or [])) if new_bp else []
    old_titles = [f"{r.statement_type}:{r.title}" for r in old_all if r.title]
    new_titles = [f"{r.statement_type}:{r.title}" for r in new_all if r.title]
    old_set = set(old_titles)
    new_set = set(new_titles)
    added = [t for t in new_titles if t not in old_set]
    removed = [t for t in old_titles if t not in new_set]
    old_l0_map = {r.title: set(r.l0_codes or []) for r in old_all if r.title}
    new_l0_map = {r.title: set(r.l0_codes or []) for r in new_all if r.title}
    rebound = [
        f"{t} ({len(old_l0_map.get(t, set()))} -> {len(new_l0_map[t])} L0s)"
        for t in new_l0_map
        if t in old_l0_map and old_l0_map[t] != new_l0_map[t]
    ]
    return {
        "previous_files": list(old_files or (old_bp.source_files if old_bp else []) or []),
        "new_files": list(new_files or (new_bp.source_files if new_bp else []) or []),
        "previous_row_count": len(old_all),
        "new_row_count": len(new_all),
        "added_count": len(added),
        "removed_count": len(removed),
        "rebound_count": len(rebound),
        "added_samples": added[:10],
        "removed_samples": removed[:10],
        "rebound_samples": rebound[:10],
    }


def _record_company_profile_audit_event(
    *,
    action: str,
    summary: Dict[str, Any],
    ctx: Any,
    coa_telemetry: Optional[Dict[str, Any]] = None,
    changes: Optional[List[str]] = None,
    coa_changed: bool = False,
    coa_diff: Optional[Dict[str, Any]] = None,
    format_changed: bool = False,
    format_diff: Optional[Dict[str, Any]] = None,
    preview_id: Optional[str] = None,
    replace_preview_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Records a separate Company Profile creation/editing & COA/Format AI usage event into the Audit ledger."""
    actor_user = getattr(ctx, "username", None) or "system"
    actor_name = getattr(ctx, "display_name", None) or actor_user
    tel = coa_telemetry or {}
    tok = tel.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    has_coa_tel = bool(coa_telemetry)
    provenance = tel.get("provenance") if has_coa_tel else "METADATA_ONLY"
    provenance_label = tel.get("provenance_label") if has_coa_tel else "Profile Metadata"
    stages = tel.get("stages") or [
        {
            "node_id": "company_profile_manager",
            "agent_role": "CompanyProfileGovernance",
            "engine": "Deterministic Code",
            "status": "PASSED",
            "execution_time_ms": 0.0,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "cost_usd": 0.0,
            "cost_inr": 0.0,
            "cost_usd_formatted": "$0.00",
            "cost_inr_formatted": "₹0.00",
            "details": "; ".join(changes or [f"{action} saved deterministically."]),
        }
    ]
    if action == "COMPANY_CREATED":
        action_label = "Company Profile Created"
    elif action == "COA_AI_PREVIEW":
        action_label = "COA & Format AI Preview Analyzed" if summary.get("format_source_files") else "COA AI Preview Analyzed"
    else:
        if coa_changed and format_changed:
            action_label = "Company, COA & Format Updated"
        elif format_changed:
            action_label = "Company & Format Updated"
        elif coa_changed:
            action_label = "Company & COA Updated"
        else:
            action_label = "Company Profile Updated"
    event = {
        "action": action,
        "action_label": action_label,
        "coa_changed": bool(coa_changed),
        "coa_diff": coa_diff,
        "format_changed": bool(format_changed),
        "format_diff": format_diff,
        "format_source_files": list(summary.get("format_source_files") or []),
        "preview_id": preview_id,
        "company_id": summary.get("company_id"),
        "company_code": summary.get("company_code"),
        "company_name": summary.get("company_name"),
        "reporting_currency": summary.get("reporting_currency", "INR"),
        "entity_count": summary.get("entity_count", 1),
        "coa_filename": summary.get("coa_filename"),
        "coa_account_count": summary.get("coa_account_count", 0),
        "bs_account_count": tel.get("bs_account_count", 0),
        "pl_account_count": tel.get("pl_account_count", 0),
        "actor_username": actor_user,
        "actor_display_name": actor_name,
        "provenance": provenance,
        "provenance_label": provenance_label,
        "rerouted_to_agent": bool(tel.get("rerouted_to_agent", False)),
        "gate_reasons": tel.get("gate_reasons") or [],
        "model": tel.get("model") or "Deterministic Rule Engine",
        "execution_time_ms": float(tel.get("execution_time_ms", 0.0) or 0.0),
        "token_usage": {
            "prompt_tokens": int(tok.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(tok.get("completion_tokens", 0) or 0),
            "total_tokens": int(tok.get("total_tokens", 0) or 0),
        },
        "cost_usd": float(tel.get("cost_usd", 0.0) or 0.0),
        "cost_inr": float(tel.get("cost_inr", 0.0) or 0.0),
        "cost_usd_formatted": tel.get("cost_usd_formatted", "$0.00"),
        "cost_inr_formatted": tel.get("cost_inr_formatted", "₹0.00"),
        "stages": stages,
        "changes": changes or [],
        "status": "COMPLETED",
    }
    return company_manager.record_profile_audit_event(
        summary["company_id"],
        event,
        replace_preview_id=replace_preview_id,
    )


def _redact_company_audit_event_if_restricted(ev: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    """Redacts LLM model/token/cost metadata when viewer lacks telemetry privilege."""
    out = dict(ev)
    if _can_view_telemetry(ctx):
        return out
    out["model"] = "Protected"
    out["token_usage"] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    out["cost_usd"] = 0.0
    out["cost_inr"] = 0.0
    out["cost_usd_formatted"] = "Restricted"
    out["cost_inr_formatted"] = "Restricted"
    out["stages"] = []
    out["telemetry_redacted"] = True
    return out


@app.get("/api/audit/company-events")
async def list_company_profile_audit_events(company_id: Optional[str] = None):
    """Lists Company Profile creation/editing & COA AI usage audit events across accessible companies."""
    ctx = get_current_auth_ctx_var()
    if company_id and ctx is not None:
        assert_company_access(ctx, company_id)
    events = company_manager.list_profile_audit_events(company_id=company_id)
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        events = [e for e in events if e.get("company_id") in allowed]
    return {
        "success": True,
        "events": [_redact_company_audit_event_if_restricted(e, ctx) for e in events],
        "telemetry_visible": _can_view_telemetry(ctx),
    }


@app.get("/api/audit/company-events/{event_id}")
async def get_company_profile_audit_event_detail(event_id: str, company_id: Optional[str] = None):
    """Returns full telemetry breakdown for a single Company Profile creation/editing audit event."""
    ev = company_manager.get_profile_audit_event(event_id, company_id=company_id)
    if not ev:
        raise HTTPException(status_code=404, detail=f"Company audit event '{event_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, ev.get("company_id"))
        if not _can_view_telemetry(ctx):
            raise HTTPException(status_code=403, detail="Telemetry drill-down requires KPMG Master or audit.telemetry permission.")
    return {"success": True, "event": ev}

async def _apply_profile_logo_changes(
    summary: Dict[str, Any],
    payload: CompanyProfilePayload,
    logo_file: Optional[UploadFile],
    is_create: bool,
) -> Dict[str, Any]:
    """Applies manual upload, selected online candidate, removal, or default auto-fetch for a company logo."""
    from fs_conso.core.logo_manager import decode_logo_data_url, search_online_logos

    comp_id = summary["company_id"]
    if payload.remove_logo:
        return company_manager.delete_company_logo(comp_id)

    if logo_file is not None and logo_file.filename:
        logo_bytes = await logo_file.read()
        if len(logo_bytes) > 0:
            return company_manager.save_company_logo(
                comp_id,
                logo_bytes,
                source="upload",
                website_domain=payload.website_domain,
            )

    if payload.logo_data_url:
        png_bytes = decode_logo_data_url(payload.logo_data_url)
        return company_manager.save_company_logo(
            comp_id,
            png_bytes,
            source="online",
            website_domain=payload.website_domain,
        )

    should_autofetch = payload.auto_fetch_logo and (is_create or not summary.get("has_logo"))
    if should_autofetch and (payload.company_name.strip() or (payload.website_domain or "").strip()):
        try:
            candidates = await asyncio.to_thread(
                search_online_logos,
                payload.company_name,
                payload.website_domain,
                1,
            )
            if candidates:
                top = candidates[0]
                png_bytes = decode_logo_data_url(top["preview_data_url"])
                resolved_dom = payload.website_domain or top.get("domain")
                return company_manager.save_company_logo(
                    comp_id,
                    png_bytes,
                    source="online",
                    website_domain=resolved_dom if resolved_dom and resolved_dom != "wikipedia.org" else payload.website_domain,
                )
        except Exception:
            pass

    return summary

@app.post("/api/companies/logo-search")
async def search_company_logos_online(req: LogoSearchRequest):
    """Searches public online brand/logo sources and returns validated candidates for disambiguation."""
    from fs_conso.core.logo_manager import search_online_logos

    if not req.company_name.strip() and not (req.website_domain or "").strip():
        raise HTTPException(status_code=400, detail="Enter a Company Name or Website Domain to search for a logo.")
    try:
        candidates = await asyncio.to_thread(search_online_logos, req.company_name, req.website_domain, 5)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "candidates": candidates}

@app.get("/api/companies/{company_id}/logo")
async def get_company_logo(company_id: str):
    """Streams the stored company logo PNG with strict workspace containment."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    logo_path = company_manager.get_logo_path(company_id)
    if not logo_path:
        raise HTTPException(status_code=404, detail="Company logo not found.")
    return FileResponse(
        path=str(logo_path),
        media_type="image/png",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )

@app.post("/api/companies/{company_id}/logo")
async def upload_company_logo(company_id: str, logo_file: UploadFile = File(...)):
    """Uploads or replaces a company's logo manually."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    content = await logo_file.read()
    try:
        summary = company_manager.save_company_logo(company_id, content, source="upload")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "company": summary}

@app.delete("/api/companies/{company_id}/logo")
async def delete_company_logo_endpoint(company_id: str):
    """Deletes a company's stored logo."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    try:
        summary = company_manager.delete_company_logo(company_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": True, "company": summary}

@app.post("/api/companies/create")
async def create_company(
    profile_json: str = Form(...),
    coa_file: Optional[UploadFile] = File(None),
    format_files: List[UploadFile] = File(default=[]),
    coa_preview_id: Optional[str] = Form(None),
    logo_file: Optional[UploadFile] = File(None),
):
    """Creates a new company profile with parent metadata, N subsidiaries, Base COA and/or Reference Format, and optional logo."""
    ctx = get_current_auth_ctx_var()
    user_scope = ctx.user_id if ctx else "global"
    try:
        payload = CompanyProfilePayload(**json.loads(profile_json))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid profile payload: {sanitize_error_message(str(exc))}")

    if len(payload.subsidiaries) != payload.number_of_subsidiaries:
        raise HTTPException(
            status_code=400,
            detail=f"Expected {payload.number_of_subsidiaries} subsidiary record(s), received {len(payload.subsidiaries)}."
        )

    coa = None
    safe_coa_name = None
    coa_telemetry = None
    bp: Optional[StatementFormatBlueprint] = None
    fmt_names: List[str] = []
    cached = DualEngineCOAIngestor.peek_preview(coa_preview_id, user_scope=user_scope) if coa_preview_id else None
    valid_fmt_uploads = [uf for uf in (format_files or []) if uf is not None and uf.filename]

    if cached:
        coa = cached.get("coa")
        safe_coa_name = cached.get("filename")
        coa_telemetry = cached.get("telemetry")
        bp = cached.get("format_blueprint")
        fmt_names = list(cached.get("format_source_files") or (bp.source_files if bp else []) or [])
    else:
        has_coa = bool(coa_file is not None and coa_file.filename)
        has_fmt = len(valid_fmt_uploads) > 0
        if not has_coa and not has_fmt:
            raise HTTPException(status_code=400, detail="Upload a Base Chart of Accounts or Reference Statement Format to create a profile.")
        coa_tel_part = None
        fmt_tel_part = None
        recon_rep = None
        if has_coa:
            coa_bytes = await coa_file.read()
            coa, safe_coa_name, coa_tel_part = await asyncio.to_thread(
                _read_and_parse_coa_upload, coa_bytes, coa_file.filename or "coa.xlsx"
            )
        if has_fmt:
            fmt_pairs = [(uf.filename or "format.png", await uf.read()) for uf in valid_fmt_uploads]
            try:
                bp, fmt_tel_part = await asyncio.to_thread(StatementFormatIngestor.ingest_files, fmt_pairs)
                fmt_names = list(bp.source_files or [])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        if bp is not None:
            bp, coa, recon_rep = await asyncio.to_thread(COAFormatReconciler.reconcile, bp, coa)
        coa_telemetry = _merge_coa_and_format_telemetry(coa_tel_part, fmt_tel_part, recon_rep) or coa_tel_part

    try:
        summary = company_manager.create_or_update_profile(
            company_name=payload.company_name,
            company_code=payload.company_code,
            reporting_currency=payload.reporting_currency,
            subsidiaries=[s.model_dump() for s in payload.subsidiaries],
            coa=coa,
            coa_filename=safe_coa_name,
            website_domain=payload.website_domain,
            coa_extraction_method=(coa_telemetry or {}).get("provenance"),
            coa_telemetry=coa_telemetry,
            rollup_total_placement=payload.rollup_total_placement,
            format_blueprint=bp,
            format_source_files=fmt_names,
            format_extraction_method=(bp.extraction_method if bp else None),
            format_telemetry=coa_telemetry if bp is not None else None,
        )
        if cached and coa_preview_id:
            DualEngineCOAIngestor.pop_preview(coa_preview_id, user_scope=user_scope)
        summary = await _apply_profile_logo_changes(summary, payload, logo_file, is_create=True)
        audit_changes = [
            f"Created company profile '{summary.get('company_name')}' ({summary.get('company_code')}, {summary.get('reporting_currency')})",
            f"Configured {summary.get('number_of_subsidiaries', 0)} subsidiary entity(ies)",
        ]
        if safe_coa_name:
            audit_changes.append(
                f"Ingested Base COA '{safe_coa_name}' ({summary.get('coa_account_count', 0)} accounts) via {(coa_telemetry or {}).get('provenance_label', 'Deterministic Match')}"
            )
        if bp is not None:
            audit_changes.append(
                f"Ingested Reference Statement Format ({', '.join(fmt_names)}) — {len(bp.bs_rows)} BS rows, {len(bp.pl_rows)} P&L rows"
            )
        coa_diff_obj = _compute_coa_diff(None, coa, "", safe_coa_name or "") if coa is not None else None
        fmt_diff_obj = _compute_format_diff(None, bp, [], fmt_names) if bp is not None else None
        _record_company_profile_audit_event(
            action="COMPANY_CREATED",
            summary=summary,
            ctx=ctx,
            coa_telemetry=coa_telemetry,
            changes=audit_changes,
            coa_changed=(coa is not None),
            coa_diff=coa_diff_obj,
            format_changed=(bp is not None),
            format_diff=fmt_diff_obj,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with pipeline_lock:
        session.initialize_company(summary["company_id"], load_samples=False)
    return {"success": True, "company": summary}

@app.put("/api/companies/{company_id}")
async def update_company(
    company_id: str,
    profile_json: str = Form(...),
    coa_file: Optional[UploadFile] = File(None),
    format_files: List[UploadFile] = File(default=[]),
    coa_preview_id: Optional[str] = Form(None),
    logo_file: Optional[UploadFile] = File(None),
):
    """Updates an existing company profile, subsidiaries, logo, and optionally replaces its Base COA and/or Reference Format."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    user_scope = ctx.user_id if ctx else "global"
    try:
        payload = CompanyProfilePayload(**json.loads(profile_json))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid profile payload: {sanitize_error_message(str(exc))}")

    if len(payload.subsidiaries) != payload.number_of_subsidiaries:
        raise HTTPException(
            status_code=400,
            detail=f"Expected {payload.number_of_subsidiaries} subsidiary record(s), received {len(payload.subsidiaries)}."
        )

    existing_before = company_manager.get_company(company_id) or company_manager.get_company(payload.company_code)
    coa = None
    safe_coa_name = None
    coa_telemetry = None
    bp: Optional[StatementFormatBlueprint] = None
    fmt_names: Optional[List[str]] = None
    coa_updated = False
    fmt_updated = False

    cached = DualEngineCOAIngestor.peek_preview(coa_preview_id, user_scope=user_scope) if coa_preview_id else None
    valid_fmt_uploads = [uf for uf in (format_files or []) if uf is not None and uf.filename]
    has_direct_coa = bool(coa_file is not None and coa_file.filename)
    has_direct_fmt = len(valid_fmt_uploads) > 0

    if cached:
        coa = cached.get("coa")
        safe_coa_name = cached.get("filename")
        coa_telemetry = cached.get("telemetry")
        bp = cached.get("format_blueprint")
        fmt_names = list(cached.get("format_source_files") or (bp.source_files if bp else []) or [])
        coa_updated = bool(cached.get("has_coa_upload")) or (len(cached.get("undo_stack") or []) > 0) or (bp is not None and existing_before and coa is not None and len(getattr(coa, "items", {}) or {}) != len(getattr(existing_before.group_coa, "items", {}) or {}))
        fmt_updated = bool(cached.get("has_fmt_upload")) or (len(cached.get("undo_stack") or []) > 0 and bp is not None)
    elif has_direct_coa or has_direct_fmt:
        coa_tel_part = None
        fmt_tel_part = None
        recon_rep = None
        if has_direct_coa:
            coa_bytes = await coa_file.read()
            if len(coa_bytes) > 0:
                coa, safe_coa_name, coa_tel_part = await asyncio.to_thread(
                    _read_and_parse_coa_upload, coa_bytes, coa_file.filename
                )
                coa_updated = True
        else:
            coa = existing_before.group_coa.model_copy(deep=True) if (existing_before and existing_before.group_coa) else None
            safe_coa_name = existing_before.coa_filename if existing_before else None

        if has_direct_fmt:
            fmt_pairs = [(uf.filename or "format.png", await uf.read()) for uf in valid_fmt_uploads]
            try:
                bp, fmt_tel_part = await asyncio.to_thread(StatementFormatIngestor.ingest_files, fmt_pairs)
                fmt_names = list(bp.source_files or [])
                fmt_updated = True
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        else:
            bp = (
                existing_before.statement_format_blueprint.model_copy(deep=True)
                if (existing_before and getattr(existing_before, "statement_format_blueprint", None) is not None)
                else None
            )
            fmt_names = list(getattr(existing_before, "format_source_files", None) or []) if existing_before else None

        if bp is not None and (coa_updated or fmt_updated):
            bp, coa, recon_rep = await asyncio.to_thread(COAFormatReconciler.reconcile, bp, coa)
            coa_updated = True
        coa_telemetry = _merge_coa_and_format_telemetry(coa_tel_part, fmt_tel_part, recon_rep) or coa_tel_part

    try:
        summary = company_manager.create_or_update_profile(
            company_name=payload.company_name,
            company_code=payload.company_code,
            reporting_currency=payload.reporting_currency,
            subsidiaries=[s.model_dump() for s in payload.subsidiaries],
            coa=coa if (coa_updated or cached) else None,
            coa_filename=safe_coa_name if (coa_updated or cached) else None,
            existing_company_id=company_id,
            website_domain=payload.website_domain,
            coa_extraction_method=(coa_telemetry or {}).get("provenance") if (coa_updated and coa is not None) else None,
            coa_telemetry=coa_telemetry if (coa_updated and coa is not None) else None,
            rollup_total_placement=payload.rollup_total_placement,
            format_blueprint=bp if (fmt_updated or (cached and bp is not None)) else None,
            format_source_files=fmt_names if (fmt_updated or (cached and bp is not None)) else None,
            format_extraction_method=(bp.extraction_method if (fmt_updated and bp is not None) else None),
            format_telemetry=coa_telemetry if (fmt_updated and bp is not None) else None,
        )
        if cached and coa_preview_id:
            DualEngineCOAIngestor.pop_preview(coa_preview_id, user_scope=user_scope)
        summary = await _apply_profile_logo_changes(summary, payload, logo_file, is_create=False)
        audit_changes: List[str] = []
        coa_diff_obj: Optional[Dict[str, Any]] = None
        fmt_diff_obj: Optional[Dict[str, Any]] = None
        if existing_before:
            if (existing_before.company_name or "") != (summary.get("company_name") or ""):
                audit_changes.append(f"Renamed company '{existing_before.company_name}' -> '{summary.get('company_name')}'")
            if (existing_before.company_code or "") != (summary.get("company_code") or ""):
                audit_changes.append(f"Updated company code '{existing_before.company_code}' -> '{summary.get('company_code')}'")
            if (existing_before.reporting_currency or "") != (summary.get("reporting_currency") or ""):
                audit_changes.append(f"Updated reporting currency '{existing_before.reporting_currency}' -> '{summary.get('reporting_currency')}'")
            if existing_before.number_of_subsidiaries != summary.get("number_of_subsidiaries"):
                audit_changes.append(f"Updated subsidiaries count {existing_before.number_of_subsidiaries} -> {summary.get('number_of_subsidiaries')}")
            old_sub_names = _extract_profile_subsidiaries_map(existing_before)
            new_sub_names = {s.get("entity_code", ""): f"{s.get('entity_name', '')} ({s.get('input_currency', '')}, {round(float(s.get('ownership_pct', 0.0)), 2)}%)" for s in (summary.get("subsidiaries") or [])}
            for sc, desc in new_sub_names.items():
                if sc not in old_sub_names:
                    audit_changes.append(f"Added subsidiary {sc}: {desc}")
                elif old_sub_names[sc] != desc:
                    audit_changes.append(f"Modified subsidiary {sc}: {old_sub_names[sc]} -> {desc}")
            for sc in old_sub_names:
                if sc not in new_sub_names:
                    audit_changes.append(f"Removed subsidiary {sc}: {old_sub_names[sc]}")
        if coa_updated and coa is not None:
            old_coa = existing_before.group_coa if existing_before else None
            old_fname = (existing_before.coa_filename or "Base COA") if existing_before else ""
            coa_diff_obj = _compute_coa_diff(old_coa, coa, old_fname, safe_coa_name or "Base COA")
            audit_changes.append(
                f"Replaced Base COA '{coa_diff_obj['previous_filename']}' ({coa_diff_obj['previous_count']}) -> '{coa_diff_obj['new_filename']}' ({coa_diff_obj['new_count']}) "
                f"[+{coa_diff_obj['added_count']} added, -{coa_diff_obj['removed_count']} removed, ~{coa_diff_obj['modified_count']} modified] "
                f"via {(coa_telemetry or {}).get('provenance_label', 'Deterministic Match')}"
            )
        if fmt_updated and bp is not None:
            old_bp = getattr(existing_before, "statement_format_blueprint", None) if existing_before else None
            old_ff = list(getattr(existing_before, "format_source_files", None) or []) if existing_before else []
            fmt_diff_obj = _compute_format_diff(old_bp, bp, old_ff, fmt_names)
            audit_changes.append(
                f"Updated Statement Format ({', '.join(fmt_names or [])}) — "
                f"{fmt_diff_obj['new_row_count']} rows (+{fmt_diff_obj['added_count']}, -{fmt_diff_obj['removed_count']}, ~{fmt_diff_obj['rebound_count']} L0 bindings)"
            )
        if not audit_changes:
            audit_changes.append("Updated company profile metadata / subsidiary details (Base COA unchanged)")
        _record_company_profile_audit_event(
            action="COMPANY_UPDATED",
            summary=summary,
            ctx=ctx,
            coa_telemetry=coa_telemetry if (coa_updated or fmt_updated) else None,
            changes=audit_changes,
            coa_changed=bool(coa_updated),
            coa_diff=coa_diff_obj,
            format_changed=bool(fmt_updated),
            format_diff=fmt_diff_obj,
            replace_preview_id=coa_preview_id if cached else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if session.active_company_id and session.active_company_id.lower() in (company_id.lower(), summary["company_id"].lower()):
        async with pipeline_lock:
            active_run_id_prev = session.active_run_id
            active_run_name_prev = session.active_run_name
            was_launcher = session.is_launcher_active
            session.initialize_company(summary["company_id"], load_samples=False)
            if active_run_id_prev and not was_launcher:
                rec = run_manager.get_run(active_run_id_prev, summary["company_id"])
                if rec and rec.get("state"):
                    try:
                        session.active_run_id = rec["run_id"]
                        session.active_run_name = rec.get("run_name") or active_run_name_prev
                        session.is_launcher_active = False
                        resumed = _normalize_resumed_state(ConsolidationState(**rec["state"]), rec)
                        # Preserve historical coa_snapshot strictly; sync format_blueprint_snapshot on active unlocked runs when format changed
                        if fmt_updated and not getattr(resumed, "is_finalized", False) and not getattr(resumed, "is_audit_locked", False):
                            updated_prof = company_manager.get_company(summary["company_id"])
                            if updated_prof and getattr(updated_prof, "statement_format_blueprint", None) is not None:
                                resumed.format_blueprint_snapshot = updated_prof.statement_format_blueprint.model_copy(deep=True)
                                run_manager.save_run_state(summary["company_id"], rec["run_id"], resumed)
                        session.state = resumed
                    except Exception:
                        pass
    return {"success": True, "company": summary}

@app.delete("/api/companies/{company_id}")
async def delete_company(company_id: str):
    """Deletes a company profile workspace."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    canonical_cid = prof.company_id if prof else company_id
    deleted = company_manager.delete_company(company_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    rbac_manager.cleanup_deleted_company_bindings(canonical_cid)

    async with pipeline_lock:
        if session.active_company_id and session.active_company_id.lower() in (company_id.lower(), canonical_cid.lower()):
            remaining = company_manager.list_companies()
            if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
                allowed = set(ctx.allowed_company_ids or [])
                remaining = [r for r in remaining if r["company_id"] in allowed]
            next_id = remaining[0]["company_id"] if remaining else None
            session.initialize_company(next_id, load_samples=False)
    return {"success": True, "active_company_id": session.active_company_id}

@app.post("/api/companies/import-master")
async def import_master_workbook(
    file: UploadFile = File(...),
    company_id: str = Form(...),
    company_name: str = Form(...)
):
    """Imports master setup from a multi-tab Excel file (like Conso.xlsx)."""
    ctx = get_current_auth_ctx_var()
    existing_prof = company_manager.get_company(company_id)
    if existing_prof is not None:
        if ctx is not None:
            assert_company_access(ctx, existing_prof.company_id)
            if not ctx.effective_permissions.get("companies.edit", False):
                raise HTTPException(status_code=403, detail="Permission denied: overwriting an existing company requires 'companies.edit'.")
        else:
            raise HTTPException(status_code=409, detail=f"Company '{existing_prof.company_id}' already exists.")
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"File exceeds maximum size limit of {MAX_FILE_SIZE // (1024*1024)}MB.")

    safe_fn = re.sub(r"[^a-zA-Z0-9_.-]", "_", file.filename.split("/")[-1].split("\\")[-1])
    upload_dir = (config.inputs_dir / "uploads").resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    temp_path = upload_dir / f"master_{safe_fn}"
    if not temp_path.resolve().is_relative_to(upload_dir):
        raise HTTPException(status_code=400, detail="Invalid file path.")

    temp_path.write_bytes(content)

    prof = company_manager.import_master_workbook(
        conso_path=temp_path,
        company_id=company_id,
        company_name=company_name
    )
    async with pipeline_lock:
        session.initialize_company(prof.company_id, load_samples=False)
    return {"success": True, "company_id": prof.company_id, "entities_count": len(prof.entity_hierarchy.entities) if prof.entity_hierarchy else 0}

# --- Batch Upload & Agentic Ingestion ---

def build_perimeter_approval_state(
    classified_files: List[ClassifiedFile],
    files_map: Dict[str, List[str]],
    prof: Any,
    target_period: str
) -> Dict[str, Any]:
    """Constructs a unified, editable Perimeter Ingestion Approval payload."""
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    parent_code = hierarchy.parent_code or (prof.company_code or prof.company_id)
    parent_ent = hierarchy.get_entity(parent_code)
    parent_name = parent_ent.entity_name if parent_ent else (prof.company_name or parent_code)
    parent_curr = parent_ent.input_currency if parent_ent else prof.reporting_currency

    subsidiary_entities = [e for e in hierarchy.entities.values() if e.entity_code != parent_code]

    tb_map: Dict[str, ClassifiedFile] = {}
    fx_item: Optional[ClassifiedFile] = None
    unassigned_items: List[Dict[str, Any]] = []

    for cf in classified_files:
        if cf.file_type in ("CURRENT_TB", "PRIOR_TB") and cf.entity_code:
            code_upper = cf.entity_code.upper()
            if code_upper not in tb_map or cf.confidence > tb_map[code_upper].confidence:
                tb_map[code_upper] = cf
        elif cf.file_type == "FX_RATES":
            if not fx_item or cf.confidence > fx_item.confidence:
                fx_item = cf
        else:
            unassigned_items.append({
                "filename": cf.filename,
                "sheet_name": cf.sheet_name or "",
                "reasoning": cf.reasoning or "Unassigned extra sheet / document",
                "sample_rows": cf.sample_rows[:5]
            })

    # 1. Parent card
    parent_cf = tb_map.get(parent_code.upper())
    parent_matched = parent_cf is not None
    parent_cols = parent_cf.detected_columns if parent_cf else {
        "account_code": "Account Code", "account_description": "Description", "debit": "Debit", "credit": "Credit"
    }
    parent_scale = parent_cf.scale_multiplier if parent_cf else 1.0
    parent_curr_warn = FileClassifier.evaluate_currency_denomination_check(
        entity_currency=parent_curr,
        reporting_currency=prof.reporting_currency,
        detected_columns=parent_cols,
        scale_multiplier=parent_scale,
    ) if parent_matched else None
    parent_obj = {
        "entity_code": parent_code,
        "entity_name": parent_name,
        "is_parent": True,
        "currency": parent_curr,
        "holding_pct": 100.0,
        "matched": parent_matched,
        "filename": parent_cf.filename if parent_cf else "",
        "sheet_name": parent_cf.sheet_name if parent_cf else (files_map.get(parent_cf.filename, ["Sheet1"])[0] if parent_cf and files_map.get(parent_cf.filename) else ""),
        "detected_columns": parent_cols,
        "available_columns": [str(p.get("header") or "").strip() for p in (getattr(parent_cf, "column_profiles", None) or []) if p.get("header")] if parent_cf else [],
        "column_profiles": list(getattr(parent_cf, "column_profiles", None) or []) if parent_cf else [],
        "sample_rows": parent_cf.sample_rows if parent_cf else [],
        "confidence": parent_cf.confidence if parent_cf else 0.0,
        "classification_method": parent_cf.classification_method if parent_cf else "NONE",
        "ai_validated": bool(getattr(parent_cf, "ai_validated", False)) if parent_cf else False,
        "date_status": parent_cf.date_status if parent_cf else "MATCH",
        "detected_period": parent_cf.detected_period if parent_cf else target_period,
        "needs_review": parent_cf.needs_review if parent_cf else True,
        "reasoning": parent_cf.reasoning if parent_cf else "Trial balance not yet uploaded.",
        "denomination": parent_cf.denomination if parent_cf else "UNITS",
        "scale_multiplier": parent_scale,
        "scale_instruction": parent_cf.scale_instruction if parent_cf else "Reported in exact absolute currency (multiplier 1.0)",
        "ic_columns_present": parent_cf.ic_columns_present if parent_cf else False,
        "summary_row_labels": list(getattr(parent_cf, "summary_row_labels", []) or []) if parent_cf else [],
        "is_wide_matrix": getattr(parent_cf, "is_wide_matrix", None) if parent_cf else None,
        "dry_run_status": getattr(parent_cf, "dry_run_status", "SKIPPED") if parent_cf else "SKIPPED",
        "dry_run_summary": dict(getattr(parent_cf, "dry_run_summary", {}) or {}) if parent_cf else {},
        "warnings": list(getattr(parent_cf, "warnings", []) or []) if parent_cf else [],
        "currency_denom_warning": parent_curr_warn,
        "allow_indian_scale_override": False,
    }

    # 2. Subsidiaries cards
    subs_list = []
    for sub in subsidiary_entities:
        sub_cf = tb_map.get(sub.entity_code.upper())
        sub_matched = sub_cf is not None
        holding_pct = round(float(sub.holding_percentage or 1.0) * 100, 2)
        sub_curr = sub.input_currency or prof.reporting_currency
        sub_cols = sub_cf.detected_columns if sub_cf else {
            "account_code": "Account Code", "account_description": "Description", "debit": "Debit", "credit": "Credit"
        }
        sub_scale = sub_cf.scale_multiplier if sub_cf else 1.0
        sub_curr_warn = FileClassifier.evaluate_currency_denomination_check(
            entity_currency=sub_curr,
            reporting_currency=prof.reporting_currency,
            detected_columns=sub_cols,
            scale_multiplier=sub_scale,
        ) if sub_matched else None
        subs_list.append({
            "entity_code": sub.entity_code,
            "entity_name": sub.entity_name or sub.entity_code,
            "is_parent": False,
            "currency": sub_curr,
            "holding_pct": holding_pct,
            "matched": sub_matched,
            "filename": sub_cf.filename if sub_cf else "",
            "sheet_name": sub_cf.sheet_name if sub_cf else (files_map.get(sub_cf.filename, ["Sheet1"])[0] if sub_cf and files_map.get(sub_cf.filename) else ""),
            "detected_columns": sub_cols,
            "available_columns": [str(p.get("header") or "").strip() for p in (getattr(sub_cf, "column_profiles", None) or []) if p.get("header")] if sub_cf else [],
            "column_profiles": list(getattr(sub_cf, "column_profiles", None) or []) if sub_cf else [],
            "sample_rows": sub_cf.sample_rows if sub_cf else [],
            "confidence": sub_cf.confidence if sub_cf else 0.0,
            "classification_method": sub_cf.classification_method if sub_cf else "NONE",
            "ai_validated": bool(getattr(sub_cf, "ai_validated", False)) if sub_cf else False,
            "date_status": sub_cf.date_status if sub_cf else "MATCH",
            "detected_period": sub_cf.detected_period if sub_cf else target_period,
            "needs_review": sub_cf.needs_review if sub_cf else True,
            "reasoning": sub_cf.reasoning if sub_cf else f"Trial balance for '{sub.entity_name}' not yet uploaded.",
            "denomination": sub_cf.denomination if sub_cf else "UNITS",
            "scale_multiplier": sub_scale,
            "scale_instruction": sub_cf.scale_instruction if sub_cf else "Reported in exact absolute currency (multiplier 1.0)",
            "ic_columns_present": sub_cf.ic_columns_present if sub_cf else False,
            "summary_row_labels": list(getattr(sub_cf, "summary_row_labels", []) or []) if sub_cf else [],
            "is_wide_matrix": getattr(sub_cf, "is_wide_matrix", None) if sub_cf else None,
            "dry_run_status": getattr(sub_cf, "dry_run_status", "SKIPPED") if sub_cf else "SKIPPED",
            "dry_run_summary": dict(getattr(sub_cf, "dry_run_summary", {}) or {}) if sub_cf else {},
            "warnings": list(getattr(sub_cf, "warnings", []) or []) if sub_cf else [],
            "currency_denom_warning": sub_curr_warn,
            "allow_indian_scale_override": False,
        })

    # 3. FX Rates card (per-foreign-subsidiary applied rate matrix)
    existing_fx = prof.get_fx_table_for_period(target_period)
    rep_curr_u = (prof.reporting_currency or "INR").strip().upper()
    merged_fx_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if existing_fx:
        for e in existing_fx.entries:
            merged_fx_map[(e.from_currency.upper(), e.to_currency.upper())] = {
                "from_currency": e.from_currency.upper(),
                "to_currency": e.to_currency.upper(),
                "as_on_date": e.as_on_date,
                "closing_rate": e.closing_rate,
                "average_rate": e.average_rate,
                "historical_rate": e.historical_rate,
                "swap_rate": e.swap_rate,
                "source": "COMPANY_PROFILE",
            }
    if fx_item and getattr(fx_item, "fx_entries", None):
        for e in fx_item.fx_entries:
            fc = str(e.get("from_currency") or "").strip().upper()
            tc = str(e.get("to_currency") or rep_curr_u).strip().upper()
            if fc:
                merged_fx_map[(fc, tc)] = {
                    "from_currency": fc,
                    "to_currency": tc,
                    "as_on_date": e.get("as_on_date") or target_period,
                    "closing_rate": e.get("closing_rate"),
                    "average_rate": e.get("average_rate"),
                    "historical_rate": e.get("historical_rate"),
                    "swap_rate": e.get("swap_rate"),
                    "source": "UPLOADED_FILE",
                }
    elif fx_item and not getattr(fx_item, "fx_entries", None) and getattr(fx_item, "raw_data", None):
        try:
            parsed_fx = FlexibleTBParser.parse_fx_rates(
                file_path_or_bytes=fx_item.raw_data,
                filename=fx_item.filename,
                sheet_name=fx_item.sheet_name,
                reporting_currency=rep_curr_u,
                as_on_date=target_period,
                column_overrides=fx_item.detected_columns or None,
            )
            for e in parsed_fx.entries:
                merged_fx_map[(e.from_currency.upper(), e.to_currency.upper())] = {
                    "from_currency": e.from_currency.upper(),
                    "to_currency": e.to_currency.upper(),
                    "as_on_date": e.as_on_date,
                    "closing_rate": e.closing_rate,
                    "average_rate": e.average_rate,
                    "historical_rate": e.historical_rate,
                    "swap_rate": e.swap_rate,
                    "source": "UPLOADED_FILE",
                }
        except Exception:
            pass

    foreign_subsidiaries: List[Dict[str, Any]] = []
    for sub in subsidiary_entities:
        sub_curr = (sub.input_currency or rep_curr_u).strip().upper()
        if sub_curr == rep_curr_u:
            continue
        entry = merged_fx_map.get((sub_curr, rep_curr_u))
        c_r = entry.get("closing_rate") if entry else None
        a_r = entry.get("average_rate") if entry else None
        h_r = entry.get("historical_rate") if entry else None
        s_r = entry.get("swap_rate") if entry else None
        is_val = bool(
            c_r is not None and a_r is not None and h_r is not None
            and float(c_r) > 0 and float(a_r) > 0 and float(h_r) > 0
        )
        foreign_subsidiaries.append({
            "entity_code": sub.entity_code,
            "entity_name": sub.entity_name or sub.entity_code,
            "holding_pct": round(float(sub.holding_percentage or 1.0) * 100, 2),
            "base_currency": rep_curr_u,
            "subsidiary_currency": sub_curr,
            "closing_rate": c_r,
            "average_rate": a_r,
            "historical_rate": h_r,
            "swap_rate": s_r,
            "source": entry.get("source") if entry else "MISSING",
            "is_valid": is_val,
        })

    fx_rates_preview = list(merged_fx_map.values())
    if foreign_subsidiaries:
        fx_matched = all(r["is_valid"] for r in foreign_subsidiaries)
    else:
        fx_matched = True

    fx_obj = {
        "matched": fx_matched,
        "is_existing": existing_fx is not None and fx_item is None,
        "filename": fx_item.filename if fx_item else "",
        "sheet_name": fx_item.sheet_name if fx_item else "",
        "detected_columns": fx_item.detected_columns if fx_item else {
            "date": "as_on_date", "from_currency": "from_currency", "to_currency": "to_currency", "closing_rate": "closing_rate", "average_rate": "average_rate", "historical_rate": "historical_rate", "swap_rate": "swap_rate"
        },
        "available_columns": [str(p.get("header") or "").strip() for p in (getattr(fx_item, "column_profiles", None) or []) if p.get("header")] if fx_item else [],
        "column_profiles": list(getattr(fx_item, "column_profiles", None) or []) if fx_item else [],
        "sample_rows": fx_item.sample_rows if fx_item else [],
        "rates_preview": fx_rates_preview,
        "foreign_subsidiaries": foreign_subsidiaries,
        "confidence": fx_item.confidence if fx_item else (1.0 if fx_matched else 0.0),
        "classification_method": fx_item.classification_method if fx_item else ("EXISTING" if (existing_fx and fx_matched) else ("NONE" if foreign_subsidiaries else "IDENTITY")),
        "date_status": fx_item.date_status if fx_item else "MATCH",
        "detected_period": fx_item.detected_period if fx_item else target_period,
        "needs_review": not fx_matched,
        "reasoning": fx_item.reasoning if fx_item else ("Active FX table loaded from profile." if (existing_fx and fx_matched) else ("All entities share base currency." if not foreign_subsidiaries else "Exchange rates required for foreign subsidiaries."))
    }

    all_matched = parent_matched and all(s["matched"] for s in subs_list) and fx_matched
    missing_entities = []
    if not parent_matched:
        missing_entities.append({"entity_code": parent_code, "entity_name": parent_name, "is_parent": True})
    for s in subs_list:
        if not s["matched"]:
            missing_entities.append({"entity_code": s["entity_code"], "entity_name": s["entity_name"], "is_parent": False})

    return {
        "target_period": target_period,
        "reporting_currency": prof.reporting_currency,
        "parent": parent_obj,
        "subsidiaries": subs_list,
        "fx_rates": fx_obj,
        "unassigned_items": unassigned_items,
        "missing_entities": missing_entities,
        "files_map": files_map,
        "available_files_and_sheets": files_map,
        "is_ready_to_confirm": all_matched
    }

def _merge_classified_items(
    existing_items: List[ClassifiedFile],
    new_items: List[ClassifiedFile],
    *,
    explicit_target: Optional[str] = None,
) -> List[ClassifiedFile]:
    """Merges newly classified sheets/files into prior pending uploads without nullifying existing entities or FX."""
    new_fnames = {str(cf.filename or "").strip().lower() for cf in new_items if cf.filename}
    new_entities = {str(cf.entity_code or "").strip().upper() for cf in new_items if cf.entity_code and cf.file_type in ("CURRENT_TB", "PRIOR_TB")}
    has_new_fx = (explicit_target == "FX_RATES") or any(cf.file_type == "FX_RATES" for cf in new_items)
    if explicit_target and explicit_target != "FX_RATES":
        new_entities.add(explicit_target.upper())

    retained: List[ClassifiedFile] = []
    for cf in (existing_items or []):
        cf_fn = str(cf.filename or "").strip().lower()
        cf_ent = str(cf.entity_code or "").strip().upper()
        if cf.file_type == "FX_RATES" and has_new_fx:
            continue
        if cf.file_type in ("CURRENT_TB", "PRIOR_TB") and cf_ent and cf_ent in new_entities:
            continue
        if cf_fn and cf_fn in new_fnames:
            continue
        retained.append(cf)
    return retained + list(new_items or [])


def _synthetic_classified_from_state(state: Optional[ConsolidationState], cached_bytes: Dict[str, bytes]) -> List[ClassifiedFile]:
    """Builds ClassifiedFile items from currently committed session.state.raw_tbs for non-destructive edits."""
    out: List[ClassifiedFile] = []
    if not state or not state.raw_tbs:
        return out
    for tb in state.raw_tbs:
        cols = list(getattr(tb, "available_columns", None) or [])
        if not cols and tb.detected_columns:
            cols = list(dict.fromkeys(str(v).strip() for v in tb.detected_columns.values() if v and str(v).strip()))
        header_row = cols if cols else ["account_code", "account_description", "debit", "credit", "amount"]
        sample_rows = [header_row] + [
            [r.account_code, r.account_description, str(r.debit or ''), str(r.credit or ''), str(r.amount or '')]
            for r in tb.rows[:5]
        ]
        col_profs = [{"header": h} for h in cols] if cols else [{"header": h} for h in header_row]
        fn = tb.source_filename or f"{tb.entity_code}.xlsx"
        out.append(ClassifiedFile(
            filename=fn,
            sheet_name=getattr(tb, "source_sheet", None) or "Sheet1",
            file_type="CURRENT_TB",
            entity_code=tb.entity_code,
            entity_name=tb.entity_name,
            period=tb.period,
            currency=tb.currency,
            confidence=1.0,
            classification_method="DETERMINISTIC",
            reasoning="Ingested trial balance loaded from active session.",
            detected_columns=tb.detected_columns or {},
            column_profiles=col_profs,
            sample_rows=sample_rows,
            raw_data=cached_bytes.get(fn),
        ))
    return out


@app.post("/api/upload-batch")
async def upload_batch(
    files: List[UploadFile] = File(...),
    period: Optional[str] = Form(None),
    use_deterministic: bool = Form(True),
    use_ai: bool = Form(True),
    mode: str = Form("append"),
):
    """Accepts a batch of Excel/CSV files and classifies them, appending or replacing non-destructively."""
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found. Please create or select a Company Profile first.")
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    target_period = period or (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period

    upload_mode = (mode or "append").strip().lower()
    if upload_mode == "replace":
        session.pending_classified_files = []
        session.pending_files_map = {}

    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)

    files_data = []
    files_map: Dict[str, List[str]] = dict(session.pending_files_map or {})

    for f in files:
        b = await f.read()
        safe_n, _ = _validate_uploaded_file_bytes(f.filename or "upload.xlsx", b)
        files_data.append((safe_n, b))
        session.cached_file_bytes[safe_n] = b

        # Persist to tenant-scoped upload_dir
        safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(prof.company_id))
        tenant_dir = (upload_dir / safe_cid).resolve()
        tenant_dir.mkdir(parents=True, exist_ok=True)
        disk_path = (tenant_dir / safe_n).resolve()
        if not disk_path.is_relative_to(tenant_dir):
            raise HTTPException(status_code=400, detail="Invalid upload path.")
        disk_path.write_bytes(b)

        # Detect sheets (.xlsx via openpyxl, .xls via pandas fallback)
        if safe_n.lower().endswith((".xlsx", ".xls")):
            try:
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True, data_only=True)
                files_map[safe_n] = list(wb.sheetnames)
                wb.close()
            except Exception:
                try:
                    xl = pd.ExcelFile(io.BytesIO(b))
                    files_map[safe_n] = list(xl.sheet_names) or ["Sheet1"]
                except Exception:
                    files_map[safe_n] = ["Sheet1"]
        else:
            files_map[safe_n] = ["Sheet1"]

    classified_files = await asyncio.to_thread(
        FileClassifier.classify_batch,
        files=files_data,
        expected_period=target_period,
        known_entities=hierarchy,
        use_deterministic=use_deterministic,
        use_ai=use_ai,
        confidence_threshold=config.ai_confidence_threshold,
        reporting_currency=prof.reporting_currency,
    )

    if upload_mode == "replace":
        merged_classified = list(classified_files)
    else:
        base_existing = list(session.pending_classified_files or [])
        if not base_existing:
            base_existing = _synthetic_classified_from_state(session.state, session.cached_file_bytes)
        merged_classified = _merge_classified_items(base_existing, classified_files)

    session.pending_classified_files = merged_classified
    session.pending_files_map = files_map
    approval_state = build_perimeter_approval_state(merged_classified, files_map, prof, target_period)
    session.pending_approval_state = approval_state

    return {
        "success": True,
        "total_files": len(files),
        "approval_state": approval_state,
        "use_deterministic": use_deterministic,
        "use_ai": use_ai
    }

@app.get("/api/pipeline/ingestion-approval-state")
async def get_ingestion_approval_state():
    """Retrieves current Step 1 perimeter approval state."""
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found.")
    target_period = (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period

    if session.pending_approval_state:
        return {"success": True, "approval_state": session.pending_approval_state}

    files_map: Dict[str, List[str]] = dict(session.pending_files_map or {})
    for fn, fbytes in session.cached_file_bytes.items():
        if fn in files_map:
            continue
        if fn.lower().endswith((".xlsx", ".xls")):
            try:
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(fbytes), read_only=True, data_only=True)
                files_map[fn] = list(wb.sheetnames) or ["Sheet1"]
                wb.close()
            except Exception:
                files_map[fn] = ["Sheet1"]
        else:
            files_map[fn] = ["Sheet1"]

    synthetic_classified = _synthetic_classified_from_state(session.state, session.cached_file_bytes)
    state = build_perimeter_approval_state(synthetic_classified, files_map, prof, target_period)
    return {"success": True, "approval_state": state}

@app.post("/api/pipeline/single-entity-upload")
async def single_entity_upload(
    file: UploadFile = File(...),
    entity_code: str = Form(...),
    period: Optional[str] = Form(None),
    use_deterministic: bool = Form(True),
    use_ai: bool = Form(True)
):
    """Uploads and classifies a specific file designated for an individual entity or FX rates without clearing other uploads."""
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found.")
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    target_period = period or (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period

    norm_entity_code = (entity_code or "").strip()
    if norm_entity_code.lower() == "parent":
        norm_entity_code = hierarchy.parent_code or prof.company_code or prof.company_id
    if norm_entity_code.upper() == "FX_RATES":
        norm_entity_code = "FX_RATES"

    content = await file.read()
    safe_n, _ = _validate_uploaded_file_bytes(file.filename or "upload.xlsx", content)
    session.cached_file_bytes[safe_n] = content

    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(prof.company_id))
    tenant_dir = (upload_dir / safe_cid).resolve()
    tenant_dir.mkdir(parents=True, exist_ok=True)
    disk_path = (tenant_dir / safe_n).resolve()
    if not disk_path.is_relative_to(tenant_dir):
        raise HTTPException(status_code=400, detail="Invalid upload path.")
    disk_path.write_bytes(content)

    sheet_names = ["Sheet1"]
    if safe_n.lower().endswith((".xlsx", ".xls")):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheet_names = list(wb.sheetnames)
            wb.close()
        except Exception:
            try:
                xl = pd.ExcelFile(io.BytesIO(content))
                sheet_names = list(xl.sheet_names) or ["Sheet1"]
            except Exception:
                pass

    # Classify file
    classified_items = await asyncio.to_thread(
        FileClassifier.classify_batch,
        files=[(safe_n, content)],
        expected_period=target_period,
        known_entities=hierarchy,
        use_deterministic=use_deterministic,
        use_ai=use_ai,
        confidence_threshold=config.ai_confidence_threshold,
        reporting_currency=prof.reporting_currency,
    )

    # If entity_code is specified, ensure match and re-evaluate currency-aware denomination & dry-run
    if norm_entity_code != "FX_RATES":
        legal_ent = hierarchy.get_entity(norm_entity_code)
        ent_curr = legal_ent.input_currency if legal_ent else prof.reporting_currency
        for cf in classified_items:
            cf.entity_code = legal_ent.entity_code if legal_ent else norm_entity_code
            cf.entity_name = legal_ent.entity_name if legal_ent else norm_entity_code
            cf.currency = ent_curr
            cf.file_type = "CURRENT_TB"
            cf.confidence = max(cf.confidence, 0.95)
            d_name, d_mult, d_instr = FileClassifier._detect_denomination(
                cf.sample_rows, cf.sheet_name, cf.filename,
                detected_columns=cf.detected_columns,
                entity_currency=ent_curr,
                reporting_currency=prof.reporting_currency,
            )
            cf.denomination = d_name
            cf.scale_multiplier = d_mult
            cf.scale_instruction = d_instr
            dr_st, dr_sum, dr_warn = await asyncio.to_thread(
                FileClassifier._run_dry_run_invariants,
                file_bytes=content,
                filename=safe_n,
                sheet_name=cf.sheet_name,
                entity_code=cf.entity_code,
                entity_currency=ent_curr,
                reporting_currency=prof.reporting_currency,
                expected_period=target_period,
                detected_columns=cf.detected_columns,
                scale_multiplier=cf.scale_multiplier,
                summary_row_labels=cf.summary_row_labels,
                is_wide_matrix=cf.is_wide_matrix,
            )
            cf.dry_run_status = dr_st
            cf.dry_run_summary = dr_sum
            cf.warnings = dr_warn
            cf.needs_review = (dr_st == "FAIL") or (cf.date_status == "MISMATCH")
    else:
        for cf in classified_items:
            cf.file_type = "FX_RATES"
            cf.needs_review = (cf.date_status == "MISMATCH")
            cf.confidence = max(cf.confidence, 0.95)

    files_map = dict(
        session.pending_files_map
        or (session.pending_approval_state.get("files_map", {}) if session.pending_approval_state else {})
    )
    files_map[safe_n] = sheet_names

    base_existing = list(session.pending_classified_files or [])
    if not base_existing:
        base_existing = _synthetic_classified_from_state(session.state, session.cached_file_bytes)
    merged_classified = _merge_classified_items(
        base_existing,
        classified_items,
        explicit_target=norm_entity_code,
    )

    session.pending_classified_files = merged_classified
    session.pending_files_map = files_map
    approval_state = build_perimeter_approval_state(merged_classified, files_map, prof, target_period)
    session.pending_approval_state = approval_state

    return {"success": True, "approval_state": approval_state}

class EntityConfirmationItem(BaseModel):
    entity_code: str
    filename: str
    sheet_name: Optional[str] = None
    columns: Dict[str, str] = Field(default_factory=dict)
    scale_multiplier: float = 1.0
    denomination: Optional[str] = "UNITS"
    summary_row_labels: List[str] = Field(default_factory=list)
    is_wide_matrix: Optional[bool] = None
    allow_indian_scale_override: bool = False

class FXConfirmationItem(BaseModel):
    filename: Optional[str] = None
    sheet_name: Optional[str] = None
    columns: Dict[str, str] = Field(default_factory=dict)
    manual_rates: List[Dict[str, Any]] = Field(default_factory=list)

class ConfirmIngestionPayload(BaseModel):
    entities: List[EntityConfirmationItem]
    fx_rates: Optional[FXConfirmationItem] = None

class ReInspectMappingPayload(BaseModel):
    entity_code: str
    filename: str
    sheet_name: Optional[str] = None
    columns: Optional[Dict[str, str]] = None
    scale_multiplier: Optional[float] = None
    allow_indian_scale_override: bool = False
    summary_row_labels: List[str] = Field(default_factory=list)
    is_wide_matrix: Optional[bool] = None
    auto_redetect: bool = False

def _load_uploaded_file_bytes_for_company(prof: Any, fname: str) -> Optional[bytes]:
    if fname in session.cached_file_bytes:
        return session.cached_file_bytes[fname]
    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(prof.company_id))
    tenant_dir = (upload_dir / safe_cid).resolve()
    clean_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", Path(str(fname or "")).name)
    if not clean_name or clean_name in (".", ".."):
        return None
    scoped_path = (tenant_dir / clean_name).resolve()
    if scoped_path.is_relative_to(tenant_dir) and scoped_path.exists():
        return scoped_path.read_bytes()
    direct_path = (upload_dir / f"{prof.company_id}_{clean_name}").resolve()
    if direct_path.is_relative_to(upload_dir) and direct_path.exists():
        return direct_path.read_bytes()
    return None

@app.post("/api/pipeline/re-inspect-mapping")
async def re_inspect_mapping(payload: ReInspectMappingPayload):
    """Live dry-run re-inspection when the user edits File, Worksheet, Columns, or Scale in the Step 1 modal."""
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found.")
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    target_period = (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period

    file_bytes = _load_uploaded_file_bytes_for_company(prof, payload.filename)
    if not file_bytes:
        raise HTTPException(status_code=404, detail=f"Uploaded file '{payload.filename}' not found.")

    legal_ent = hierarchy.get_entity(payload.entity_code) if payload.entity_code.upper() != "FX_RATES" else None
    ent_curr = legal_ent.input_currency if legal_ent else prof.reporting_currency

    # Extract snapshot from target sheet
    top_rows: List[List[str]] = []
    col_profiles: List[Dict[str, Any]] = []
    if payload.filename.lower().endswith((".xlsx", ".xls")):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            s_name = payload.sheet_name if (payload.sheet_name and payload.sheet_name in wb.sheetnames) else wb.sheetnames[0]
            snap = FileClassifier._inspect_sheet_snapshot(wb, s_name)
            top_rows = snap["top_rows"]
            col_profiles = snap["column_profiles"]
            wb.close()
        except Exception:
            preview = FileClassifier._inspect_file_preview(file_bytes, payload.filename)
            top_rows = preview["sample_rows"]
            col_profiles = preview.get("column_profiles", [])
    else:
        preview = FileClassifier._inspect_file_preview(file_bytes, payload.filename)
        top_rows = preview["sample_rows"]
        col_profiles = preview.get("column_profiles", [])

    is_fx = payload.entity_code.upper() == "FX_RATES"
    det_cols = dict(payload.columns or {})
    if payload.auto_redetect or not det_cols:
        det_cols = FileClassifier._detect_columns_from_sample(
            top_rows,
            is_fx=is_fx,
            expected_period=target_period,
            entity_currency=ent_curr,
            column_profiles=col_profiles,
        )

    focused_date_text = FileClassifier._build_focused_date_text(
        payload.filename, payload.sheet_name, top_rows, col_profiles
    ) + " " + " ".join(str(v) for v in (det_cols or {}).values() if v)
    date_status, detected_period = FileClassifier._evaluate_date_discrepancy(focused_date_text, target_period)

    avail_cols = [str(p.get("header") or "").strip() for p in col_profiles if p.get("header")]
    if is_fx:
        rep_curr_u = (prof.reporting_currency or "INR").strip().upper()
        req_currs = sorted({
            str(e.input_currency or rep_curr_u).strip().upper()
            for e in hierarchy.entities.values()
            if str(e.input_currency or rep_curr_u).strip().upper() != rep_curr_u
        })
        fx_table, fx_method = await asyncio.to_thread(
            FlexibleTBParser.parse_fx_rates_with_ai,
            file_path_or_bytes=file_bytes,
            filename=payload.filename,
            sheet_name=payload.sheet_name,
            reporting_currency=rep_curr_u,
            as_on_date=target_period,
            column_overrides=None if payload.auto_redetect else (det_cols or None),
            use_ai=True,
            required_currencies=req_currs,
        )
        fx_map = {
            (e.from_currency.upper(), e.to_currency.upper()): {
                "from_currency": e.from_currency.upper(),
                "to_currency": e.to_currency.upper(),
                "as_on_date": e.as_on_date,
                "closing_rate": e.closing_rate,
                "average_rate": e.average_rate,
                "historical_rate": e.historical_rate,
                "swap_rate": e.swap_rate,
                "source": "UPLOADED_FILE",
            }
            for e in fx_table.entries
        }
        foreign_subs = []
        for sub in hierarchy.entities.values():
            if sub.entity_code == hierarchy.parent_code:
                continue
            sub_curr = (sub.input_currency or rep_curr_u).strip().upper()
            if sub_curr == rep_curr_u:
                continue
            ent = fx_map.get((sub_curr, rep_curr_u))
            c_r = ent.get("closing_rate") if ent else None
            a_r = ent.get("average_rate") if ent else None
            h_r = ent.get("historical_rate") if ent else None
            s_r = ent.get("swap_rate") if ent else None
            foreign_subs.append({
                "entity_code": sub.entity_code,
                "entity_name": sub.entity_name or sub.entity_code,
                "holding_pct": round(float(sub.holding_percentage or 1.0) * 100, 2),
                "base_currency": rep_curr_u,
                "subsidiary_currency": sub_curr,
                "closing_rate": c_r,
                "average_rate": a_r,
                "historical_rate": h_r,
                "swap_rate": s_r,
                "source": ent.get("source") if ent else "MISSING",
                "is_valid": bool(c_r and a_r and h_r and float(c_r) > 0 and float(a_r) > 0 and float(h_r) > 0),
            })
        return {
            "success": True,
            "sample_rows": top_rows[:8],
            "detected_columns": det_cols,
            "available_columns": avail_cols,
            "column_profiles": col_profiles,
            "rates_preview": list(fx_map.values()),
            "foreign_subsidiaries": foreign_subs,
            "classification_method": fx_method,
            "date_status": date_status,
            "detected_period": detected_period,
            "dry_run_status": "PASS" if (not foreign_subs or all(r["is_valid"] for r in foreign_subs)) else "FAIL",
            "dry_run_summary": {},
            "warnings": [],
            "currency_denom_warning": None,
        }

    # Preserve explicit scale override if user edited Scale directly; re-evaluate only on auto_redetect
    d_name, d_mult, d_instr = FileClassifier._detect_denomination(
        top_rows,
        payload.sheet_name,
        payload.filename,
        detected_columns=det_cols,
        entity_currency=ent_curr,
        reporting_currency=prof.reporting_currency,
    )
    eff_scale = float(payload.scale_multiplier) if (payload.scale_multiplier is not None and not payload.auto_redetect) else d_mult
    if payload.auto_redetect or payload.scale_multiplier is None:
        eff_instr = d_instr
        eff_denom = d_name
    else:
        eff_denom, _, eff_instr = FileClassifier._scale_metadata_from_denomination("UNITS", eff_scale)
        for cand_d, cand_m in (("TEN_CRORES", 1e8), ("CRORES", 1e7), ("LAKHS", 1e5), ("MILLIONS", 1e6), ("THOUSANDS", 1e3), ("HUNDREDS", 100.0)):
            if abs(eff_scale - cand_m) < 0.1:
                eff_denom, _, eff_instr = FileClassifier._scale_metadata_from_denomination(cand_d, eff_scale)
                break

    curr_warn = FileClassifier.evaluate_currency_denomination_check(
        entity_currency=ent_curr,
        reporting_currency=prof.reporting_currency,
        detected_columns=det_cols,
        scale_multiplier=eff_scale,
    )
    if curr_warn and payload.allow_indian_scale_override and "Denomination Mismatch" in curr_warn:
        curr_warn = None

    dr_status, dr_summary, dr_warnings = await asyncio.to_thread(
        FileClassifier._run_dry_run_invariants,
        file_bytes=file_bytes,
        filename=payload.filename,
        sheet_name=payload.sheet_name,
        entity_code=payload.entity_code,
        entity_currency=ent_curr,
        reporting_currency=prof.reporting_currency,
        expected_period=target_period,
        detected_columns=det_cols,
        scale_multiplier=eff_scale,
        summary_row_labels=payload.summary_row_labels,
        is_wide_matrix=payload.is_wide_matrix,
    )
    if payload.allow_indian_scale_override:
        dr_warnings = [w for w in dr_warnings if "Denomination Mismatch" not in w]

    return {
        "success": True,
        "sample_rows": top_rows[:5],
        "detected_columns": det_cols,
        "available_columns": avail_cols,
        "column_profiles": col_profiles,
        "denomination": eff_denom,
        "scale_multiplier": eff_scale,
        "scale_instruction": eff_instr,
        "date_status": date_status,
        "detected_period": detected_period,
        "dry_run_status": dr_status,
        "dry_run_summary": dr_summary,
        "warnings": dr_warnings,
        "currency_denom_warning": curr_warn,
    }

@app.post("/api/pipeline/confirm-ingestion")
async def confirm_ingestion(payload: ConfirmIngestionPayload):
    """Final human approval of Step 1 Ingestion: parses and commits TBs & FX rates, locks Step 1."""
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found.")
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    target_period = (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period
    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(prof.company_id))
    tenant_dir = (upload_dir / safe_cid).resolve()

    def get_file_bytes(fname: str) -> Optional[bytes]:
        if fname in session.cached_file_bytes:
            return session.cached_file_bytes[fname]
        clean_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", Path(str(fname or "")).name)
        if not clean_name or clean_name in (".", ".."):
            return None
        scoped_path = (tenant_dir / clean_name).resolve()
        if scoped_path.is_relative_to(tenant_dir) and scoped_path.exists():
            return scoped_path.read_bytes()
        direct_path = (upload_dir / f"{prof.company_id}_{clean_name}").resolve()
        if direct_path.is_relative_to(upload_dir) and direct_path.exists():
            return direct_path.read_bytes()
        return None

    ingested_tbs = []
    async with pipeline_lock:
        # Stage all parsed TBs into a temporary map first so failed validation never corrupts committed state
        staged_raw_tbs = list(session.state.raw_tbs or [])
        for ent_item in payload.entities:
            file_bytes = get_file_bytes(ent_item.filename)
            if not file_bytes:
                raise HTTPException(status_code=400, detail=f"Source file '{ent_item.filename}' for entity '{ent_item.entity_code}' not found.")

            # Strict Period Validation: verify that mapped columns do not cover a different reporting period
            if target_period:
                mapped_cols_str = " ".join(str(v) for v in ent_item.columns.values() if v)
                if mapped_cols_str.strip():
                    col_date_st, col_det_period = evaluate_period_discrepancy(mapped_cols_str, target_period)
                    if col_date_st == "MISMATCH":
                        raise HTTPException(
                            status_code=400,
                            detail=f"Cannot ingest entity '{ent_item.entity_code}': The mapped column '{mapped_cols_str}' pertains to period '{col_det_period}', but the active consolidation run cutoff is {target_period}. Data belongs to a different reporting period."
                        )

            legal_ent = hierarchy.get_entity(ent_item.entity_code)
            ent_name = legal_ent.entity_name if legal_ent else ent_item.entity_code
            ent_curr = legal_ent.input_currency if legal_ent else prof.reporting_currency

            # Strict Foreign-Currency Column & Denomination Gate
            curr_denom_issue = FileClassifier.evaluate_currency_denomination_check(
                entity_currency=ent_curr,
                reporting_currency=prof.reporting_currency,
                detected_columns=ent_item.columns,
                scale_multiplier=ent_item.scale_multiplier,
            )
            if curr_denom_issue:
                is_denom_only = curr_denom_issue.startswith("Denomination Mismatch:")
                if not (is_denom_only and ent_item.allow_indian_scale_override):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cannot close Step 1: [{ent_item.entity_code}] {curr_denom_issue}"
                    )

            raw_tb = await asyncio.to_thread(
                FlexibleTBParser.parse_file,
                file_path_or_bytes=file_bytes,
                filename=ent_item.filename,
                entity_code=ent_item.entity_code,
                period=target_period,
                currency=ent_curr,
                entity_name=ent_name,
                column_overrides=ent_item.columns,
                sheet_name=ent_item.sheet_name,
                scale_multiplier=ent_item.scale_multiplier,
                extra_summary_labels=ent_item.summary_row_labels,
                allow_wide_matrix=ent_item.is_wide_matrix,
            )

            # Resolve IC counterparty entity codes deterministically against perimeter
            perimeter_list = list(hierarchy.entities.keys()) if hierarchy and hierarchy.entities else [ent_item.entity_code]
            for r in raw_tb.rows:
                if r.ic_flag == "Y" and r.ic_counterparty:
                    r.ic_counterparty_code = IntercompanyEliminationEngine._resolve_entity_code(
                        r.ic_counterparty, raw_tb.entity_code, hierarchy, perimeter_list
                    )

            # Insert or replace in staged list
            replaced = False
            for idx, existing in enumerate(staged_raw_tbs):
                if existing.entity_code.upper() == raw_tb.entity_code.upper():
                    staged_raw_tbs[idx] = raw_tb
                    replaced = True
                    break
            if not replaced:
                staged_raw_tbs.append(raw_tb)
            ingested_tbs.append(ent_item.entity_code)

        # Parse FX Rates from uploaded file and/or apply inline manual overrides
        staged_fx_table = prof.get_fx_table_for_period(target_period) or FXRateTable()
        if payload.fx_rates:
            fx_table = FXRateTable(entries=[e.model_copy(deep=True) for e in staged_fx_table.entries])
            if payload.fx_rates.filename:
                fx_bytes = get_file_bytes(payload.fx_rates.filename)
                if fx_bytes:
                    rep_curr_u = (prof.reporting_currency or "INR").strip().upper()
                    req_currs = sorted({
                        str(e.input_currency or rep_curr_u).strip().upper()
                        for e in hierarchy.entities.values()
                        if str(e.input_currency or rep_curr_u).strip().upper() != rep_curr_u
                    })
                    fx_table, _ = await asyncio.to_thread(
                        FlexibleTBParser.parse_fx_rates_with_ai,
                        file_path_or_bytes=fx_bytes,
                        filename=payload.fx_rates.filename,
                        sheet_name=payload.fx_rates.sheet_name,
                        reporting_currency=rep_curr_u,
                        as_on_date=target_period,
                        column_overrides=payload.fx_rates.columns or None,
                        use_ai=True,
                        required_currencies=req_currs,
                    )
            if payload.fx_rates.manual_rates:
                for mr in payload.fx_rates.manual_rates:
                    fc = str(mr.get("from_currency") or mr.get("subsidiary_currency") or "").strip().upper()
                    tc = str(mr.get("to_currency") or mr.get("base_currency") or prof.reporting_currency or "INR").strip().upper()
                    try:
                        c_r = float(mr.get("closing_rate"))
                        a_r = float(mr.get("average_rate"))
                        h_r = float(mr.get("historical_rate"))
                        s_r = float(mr["swap_rate"]) if mr.get("swap_rate") not in (None, "") else None
                        if fc and c_r > 0 and a_r > 0 and h_r > 0:
                            fx_table.add_rate(FXRateEntry(
                                from_currency=fc,
                                to_currency=tc,
                                as_on_date=target_period,
                                closing_rate=c_r,
                                average_rate=a_r,
                                historical_rate=h_r,
                                swap_rate=s_r,
                            ))
                    except (TypeError, ValueError):
                        pass
            staged_fx_table = fx_table

        # Verification 1: Check that all perimeter entities have ingested TBs
        all_perimeter_codes = set(hierarchy.entities.keys()) if hierarchy.entities else {prof.company_code or prof.company_id}
        ingested_codes = {tb.entity_code.upper() for tb in staged_raw_tbs}
        missing_codes = [c for c in all_perimeter_codes if c.upper() not in ingested_codes]

        if missing_codes:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot close Step 1: Missing trial balances for perimeter entities: {', '.join(missing_codes)}."
            )

        # Verification 2: Validate every ingested TB (non-empty, debit==credit, no blank cells, valid numeric)
        val_results = []
        tb_blocking_errors = []
        for raw_tb in staged_raw_tbs:
            v_res = TBValidator.validate(raw_tb, expected_period=target_period, expected_entity=raw_tb.entity_code)
            val_results.append(v_res)
            if not v_res.is_valid:
                for err in v_res.errors:
                    if err.severity == "BLOCKING":
                        tb_blocking_errors.append(f"[{raw_tb.entity_code}] {err.message}")

        if tb_blocking_errors:
            raise HTTPException(
                status_code=400,
                detail="Cannot close Step 1: " + "; ".join(tb_blocking_errors[:6])
            )

        # Verification 3: Verify FX table exists and has positive Closing, Average, and Historical rates
        fx_issues = TBValidator.validate_fx_rates(list(hierarchy.entities.values()), staged_fx_table, prof.reporting_currency)
        if fx_issues:
            raise HTTPException(
                status_code=400,
                detail="Cannot close Step 1: " + " ".join(fx_issues)
            )

        # Commit atomically once all verifications pass
        session.state.raw_tbs = staged_raw_tbs
        session.state.validation_results = val_results
        if payload.fx_rates and staged_fx_table.entries:
            prof.set_fx_table_for_period(target_period, staged_fx_table)
            company_manager.save_company(prof)

        # Mark Step 1 completed and advance to Step 2
        _invalidate_downstream_steps(session.state, 2)
        if 1 not in session.state.completed_steps:
            session.state.completed_steps.append(1)
        session.state.current_step = 2
        session.state.is_blocked = False

        session.state.audit_trail.append({
            "node_id": "Ingestion",
            "event": "STEP_1_CONFIRMED",
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "details": f"User confirmed Step 1 Ingestion for all {len(session.state.raw_tbs)} entities. Step 1 locked, Step 2 unlocked."
        })

        if session.active_company_id and session.active_run_id and session.state:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {
        "success": True,
        "message": "Step 1 Ingestion successfully confirmed and locked. Step 2 unlocked.",
        "completed_steps": session.state.completed_steps,
        "current_step": session.state.current_step
    }

@app.post("/api/pipeline/run-mapping")
async def run_coa_mapping():
    """Runs the COA mapping engine on all ingested trial balances."""
    _assert_run_not_finalized()
    async with pipeline_lock:
        if not session.state or not session.state.raw_tbs:
            raise HTTPException(status_code=400, detail="No ingested trial balances available to map.")
        from fs_conso.agent.nodes import mapper_node
        from fs_conso.core.mapper import COAMappingEngine
        from fs_conso.config import config
        config.reload_environment()
        COAMappingEngine.clear_cache()
        session.state.active_model = getattr(config, "gemini_model", None) or "gemini-1.5-flash"
        _invalidate_downstream_steps(session.state, 2)
        session.state.is_blocked = False
        session.state.error_message = ""
        session.state.ai_mapping_error = None
        session.state = await asyncio.to_thread(mapper_node, session.state)
        if session.active_company_id and session.active_run_id and session.state:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
    return {
        "success": True,
        "total_mapped": len(session.state.mapping_decisions),
        "pending_reviews": len(session.state.hitl_pending_reviews)
    }

# --- Human-in-the-Loop Mapping Confirmation Endpoint ---

class IngestionMappingOverride(BaseModel):
    filename: str
    entity_code: str
    account_code: Optional[str] = None
    account_description: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    amount: Optional[str] = None

class ConfirmMappingsPayload(BaseModel):
    overrides: List[IngestionMappingOverride]

@app.post("/api/confirm-ingestion-mappings")
async def confirm_ingestion_mappings(payload: ConfirmMappingsPayload):
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    if prof is None:
        raise HTTPException(status_code=400, detail="No active Company Profile found.")
    hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
    target_period = (session.state.period if session.state and session.state.period else None) or prof.current_period or config.current_period

    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(prof.company_id))
    tenant_dir = (upload_dir / safe_cid).resolve()
    re_ingested = []

    async with pipeline_lock:
        for ov in payload.overrides:
            legal_ent = hierarchy.get_entity(ov.entity_code) if ov.entity_code else None
            ent_name = legal_ent.entity_name if legal_ent else ov.entity_code
            ent_curr = legal_ent.input_currency if legal_ent else prof.reporting_currency

            file_bytes = None
            if ov.filename in session.cached_file_bytes:
                file_bytes = session.cached_file_bytes[ov.filename]
            else:
                clean_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", Path(str(ov.filename or "")).name)
                if clean_name and clean_name not in (".", ".."):
                    scoped_path = (tenant_dir / clean_name).resolve()
                    if scoped_path.is_relative_to(tenant_dir) and scoped_path.exists():
                        file_bytes = scoped_path.read_bytes()
                    else:
                        direct_path = (upload_dir / f"{prof.company_id}_{clean_name}").resolve()
                        if direct_path.is_relative_to(upload_dir) and direct_path.exists():
                            file_bytes = direct_path.read_bytes()

            col_overrides = {
                "account_code": ov.account_code,
                "account_description": ov.account_description,
                "debit": ov.debit,
                "credit": ov.credit,
                "amount": ov.amount,
            }
            col_overrides = {k: v for k, v in col_overrides.items() if v}

            if file_bytes:
                raw_tb = FlexibleTBParser.parse_file(
                    file_path_or_bytes=file_bytes,
                    filename=ov.filename,
                    entity_code=ov.entity_code,
                    period=target_period,
                    currency=ent_curr,
                    entity_name=ent_name,
                    column_overrides=col_overrides
                )
                replaced = False
                for i, existing in enumerate(session.state.raw_tbs):
                    if existing.entity_code == raw_tb.entity_code:
                        session.state.raw_tbs[i] = raw_tb
                        replaced = True
                        break
                if not replaced:
                    session.state.raw_tbs.append(raw_tb)
                re_ingested.append(ov.entity_code)

        if session.active_company_id and session.active_run_id and session.state:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {"success": True, "re_ingested": re_ingested}

# --- Human-in-the-Loop (HITL) Workbench Endpoints ---

class HITLResolveRequest(BaseModel):
    entity_code: str
    local_code: str
    group_code: str
    reasoning: Optional[str] = "User approved in HITL workbench"

class HITLBatchResolveRequest(BaseModel):
    entity_code: Optional[str] = None
    reasoning: Optional[str] = "Batch approved by auditor"

@app.get("/api/hitl/pending")
async def get_hitl_pending():
    """Returns items needing Human-in-the-Loop review & learning memory suggestions."""
    reviews = session.state.hitl_pending_reviews if session.state else []
    return {"pending_reviews": reviews, "threshold": config.ai_confidence_threshold}

@app.post("/api/hitl/resolve")
async def resolve_hitl_item(req: HITLResolveRequest):
    """Applies human review decision and commits it into Learning Memory."""
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id)
    resolved_item = prof.group_coa.get_item(req.group_code) if (prof and prof.group_coa) else None
    if resolved_item and not resolved_item.is_level_0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot map to '{req.group_code}' ({resolved_item.account_name}) because it is a higher-level rollup header. Universal consolidation rules require selecting Level 0 leaf accounts only."
        )

    resolved_prov_origin = "MANUAL"
    resolved_local_desc = ""
    async with pipeline_lock:
        if session.state:
            for d in session.state.mapping_decisions:
                # Match entity_code (case-insensitive) and local_code
                ent_match = not req.entity_code or not d.entity_code or (d.entity_code.upper() == req.entity_code.upper())
                if ent_match and d.local_code == req.local_code:
                    prev_origin = getattr(d, "provenance_origin", None) or d.method
                    if prev_origin == "UNMAPPED_EXCEPTION" or d.group_code == "999999":
                        d.provenance_origin = "MANUAL"
                    elif prev_origin in ("DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "GEMINI_AI"):
                        d.provenance_origin = prev_origin
                    else:
                        d.provenance_origin = "MANUAL"
                    resolved_prov_origin = d.provenance_origin
                    resolved_local_desc = getattr(d, "local_description", "") or resolved_local_desc
                    d.group_code = req.group_code
                    if resolved_item:
                        d.group_description = resolved_item.account_name
                        d.level_0_code = resolved_item.account_code
                        d.level_0_name = resolved_item.level_0_account or resolved_item.account_name
                    d.method = "USER_APPROVED_RULE"
                    d.confidence = 1.0
                    d.needs_review = False
                    d.is_ambiguous = False
                    d.from_prior_run = False
                    d.reasoning = req.reasoning

            if not resolved_local_desc and session.state.raw_tbs:
                req_ent_up = (req.entity_code or "").strip().upper()
                req_loc_s = str(req.local_code or "").strip()
                for _tb in session.state.raw_tbs:
                    if not req_ent_up or (_tb.entity_code or "").strip().upper() == req_ent_up:
                        for _r in _tb.rows:
                            if (_r.account_code or "").strip() == req_loc_s:
                                resolved_local_desc = (_r.account_description or "").strip()
                                break
                        if resolved_local_desc:
                            break

            # Also update in-memory mapping engine cache
            from fs_conso.core.mapper import COAMappingEngine
            comp_scope = (session.active_company_id or "").strip().lower() or "__default__"
            with COAMappingEngine._cache_lock:
                COAMappingEngine._global_decision_cache[(comp_scope, "ENTITY", req.entity_code, req.local_code)] = {
                    "group_code": req.group_code,
                    "confidence": 1.0,
                    "method": "USER_APPROVED_RULE",
                    "provenance_origin": resolved_prov_origin,
                    "reasoning": req.reasoning,
                    "candidates": [{
                        "group_account_code": resolved_item.account_code if resolved_item else req.group_code,
                        "group_account_name": resolved_item.account_name if resolved_item else req.group_code,
                        "level_0_account": (resolved_item.level_0_account or resolved_item.account_name) if resolved_item else req.group_code,
                        "confidence": 1.0,
                        "reasoning": req.reasoning,
                    }],
                    "is_ambiguous": False,
                    "from_prior_run": False,
                }

            # Also synchronize standardized_tbs if already created
            if session.state.standardized_tbs:
                for std_tb in session.state.standardized_tbs:
                    if not req.entity_code or std_tb.entity_code.upper() == req.entity_code.upper():
                        for row in std_tb.rows:
                            if row.local_account_code == req.local_code:
                                row.account_code = req.group_code
                                if resolved_item:
                                    row.account_description = resolved_item.account_name

            req_ent = (req.entity_code or "").strip().upper()
            req_loc = str(req.local_code or "").strip()
            session.state.hitl_pending_reviews = [
                r for r in session.state.hitl_pending_reviews
                if not ((not req_ent or not r.get("entity_code") or str(r.get("entity_code")).strip().upper() == req_ent) and str(r.get("local_code", "")).strip() == req_loc)
            ]
            if not session.state.hitl_pending_reviews and not any(d.needs_review for d in session.state.mapping_decisions):
                session.state.halted_node = None
                session.state.is_blocked = False
                session.state.error_message = None
                session.state.remediation_items = []
                _invalidate_downstream_steps(session.state, 3)
                if 2 not in session.state.completed_steps:
                    session.state.completed_steps.append(2)
                session.state.current_step = max(session.state.current_step, 3)
            else:
                _invalidate_downstream_steps(session.state, 3)

            if session.active_company_id and session.active_run_id and session.state:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    if prof:
        prof.add_mapping(
            req.entity_code,
            req.local_code,
            req.group_code,
            local_description=resolved_local_desc,
            provenance_origin=resolved_prov_origin,
        )
        company_manager.save_company(prof)

    return {
        "success": True,
        "message": f"Mapping for '{req.local_code}' saved to learning memory.",
        "resolved_code": req.group_code,
        "resolved_name": resolved_item.account_name if resolved_item else req.group_code,
        "level_0_name": (resolved_item.level_0_account or resolved_item.account_name) if resolved_item else req.group_code,
        "provenance_origin": resolved_prov_origin,
    }

@app.post("/api/hitl/batch-resolve")
async def batch_resolve_hitl(req: HITLBatchResolveRequest):
    """Batch approves all candidate-assigned mappings for an entity or all entities."""
    _assert_run_not_finalized()
    prof = company_manager.get_company(session.active_company_id)
    resolved_count = 0

    from fs_conso.core.mapper import COAMappingEngine
    comp_scope = (session.active_company_id or "").strip().lower() or "__default__"

    async with pipeline_lock:
        if session.state:
            ent_upper = req.entity_code.strip().upper() if req.entity_code else None
            resolved_keys = set()
            for d in session.state.mapping_decisions:
                # Filter by entity if provided
                if ent_upper and d.entity_code and d.entity_code.strip().upper() != ent_upper:
                    continue
                # Only approve items that have an assigned Level 0 code and are not unmapped exceptions
                if d.needs_review and d.group_code and d.group_code != "999999":
                    prev_origin = getattr(d, "provenance_origin", None) or d.method
                    d.provenance_origin = prev_origin if prev_origin in ("DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "GEMINI_AI") else "MANUAL"
                    d.needs_review = False
                    d.is_ambiguous = False
                    d.confidence = 1.0
                    d.method = "USER_APPROVED_RULE"
                    d.reasoning = req.reasoning or "Batch approved by auditor"
                    resolved_count += 1
                    resolved_keys.add(((d.entity_code or "").strip().upper(), str(d.local_code or "").strip()))

                    # Synchronize standardized_tbs
                    if session.state.standardized_tbs:
                        for std_tb in session.state.standardized_tbs:
                            if not d.entity_code or std_tb.entity_code.strip().upper() == d.entity_code.strip().upper():
                                for row in std_tb.rows:
                                    if (row.local_account_code or "").strip() == str(d.local_code or "").strip():
                                        row.account_code = d.group_code
                                        if d.group_description:
                                            row.account_description = d.group_description

                    if prof and d.entity_code:
                        prof.add_mapping(
                            d.entity_code,
                            d.local_code,
                            d.group_code,
                            local_description=getattr(d, "local_description", "") or "",
                            provenance_origin=d.provenance_origin,
                        )
                    if d.entity_code:
                        with COAMappingEngine._cache_lock:
                            COAMappingEngine._global_decision_cache[(comp_scope, "ENTITY", d.entity_code, d.local_code)] = {
                                "group_code": d.group_code,
                                "confidence": 1.0,
                                "method": "USER_APPROVED_RULE",
                                "provenance_origin": d.provenance_origin,
                                "reasoning": d.reasoning,
                                "candidates": [dict(c) for c in (d.candidates or [])],
                                "is_ambiguous": False,
                            }

            if prof and resolved_count > 0:
                company_manager.save_company(prof)

            # Synchronize hitl_pending_reviews list without dropping unresolved 999999 exceptions
            session.state.hitl_pending_reviews = [
                r for r in session.state.hitl_pending_reviews
                if ((r.get("entity_code") or "").strip().upper(), str(r.get("local_code") or "").strip()) not in resolved_keys
            ]

            # Unblock step 2 if all reviews resolved
            if not any(d.needs_review for d in session.state.mapping_decisions):
                session.state.halted_node = None
                session.state.is_blocked = False
                session.state.error_message = None
                session.state.remediation_items = []
                _invalidate_downstream_steps(session.state, 3)
                if 2 not in session.state.completed_steps:
                    session.state.completed_steps.append(2)
                session.state.current_step = max(session.state.current_step, 3)
            elif resolved_count > 0:
                _invalidate_downstream_steps(session.state, 3)

            if session.active_company_id and session.active_run_id and session.state:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    remaining_reviews = sum(1 for d in session.state.mapping_decisions if d.needs_review) if session.state else 0
    return {
        "success": True,
        "resolved_count": resolved_count,
        "remaining_count": remaining_reviews,
        "message": f"Successfully approved {resolved_count} accounts."
    }

# 5. Production-Hardened File Upload Endpoint
MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB cap
CHUNK_SIZE = 1024 * 1024          # 1 MB chunk buffer
ALLOWED_EXTENSIONS = {".xlsx", ".xls", ".csv"}
RESERVED_DEVICE_NAMES = {
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4",
    "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3"
}


def _validate_uploaded_file_bytes(raw_filename: str, content: bytes) -> tuple[str, str]:
    """Sanitizes upload filename and enforces extension, size, and magic-byte signature checks."""
    if ".." in raw_filename or "/" in raw_filename or "\\" in raw_filename or "\x00" in raw_filename:
        raise HTTPException(status_code=400, detail="Invalid filename: Directory traversal characters detected.")

    safe_name = raw_filename.replace("\\", "/").split("/")[-1]
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", safe_name)
    ext = Path(safe_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Only .xlsx, .xls, and .csv are allowed."
        )

    stem = Path(safe_name).stem.upper()
    if stem in RESERVED_DEVICE_NAMES:
        safe_name = f"upload_{safe_name}"

    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"File '{safe_name}' exceeds maximum allowed size cap of {MAX_FILE_SIZE // (1024 * 1024)}MB."
        )

    if ext == ".xlsx" and not content.startswith(b"PK\x03\x04"):
        raise HTTPException(status_code=400, detail="File signature mismatch: Not a valid .xlsx spreadsheet.")
    if ext == ".xls" and not content.startswith(b"\xD0\xCF\x11\xE0"):
        raise HTTPException(status_code=400, detail="File signature mismatch: Not a valid legacy .xls workbook.")
    if ext == ".csv":
        if content.startswith(b"MZ") or content.startswith(b"\x7fELF"):
            raise HTTPException(status_code=400, detail="Security violation: Executable payload detected.")
        if b"\x00" in content[:4096]:
            raise HTTPException(status_code=400, detail="Invalid CSV format: Binary null bytes detected.")

    return safe_name, ext


@app.post("/api/upload-tb")
async def upload_trial_balance(
    file: UploadFile = File(...),
    entity_code: str = Form(...),
    period: Optional[str] = Form(None),
    currency: Optional[str] = Form("INR")
):
    """Secure file upload with path traversal defense, magic byte checks, and stream size capping."""
    _assert_run_not_finalized()
    raw_filename = file.filename or "unknown.xlsx"

    # Streaming Chunk Inspection (Max 25MB)
    total_bytes = 0
    content = bytearray()
    while True:
        chunk = await file.read(CHUNK_SIZE)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size cap of {MAX_FILE_SIZE / (1024 * 1024):.0f}MB."
            )
        content.extend(chunk)

    safe_name, _ = _validate_uploaded_file_bytes(raw_filename, bytes(content))

    # D. Ingestion & Accounting Validation
    target_period = (period or config.current_period).strip()
    target_entity = re.sub(r"[^a-zA-Z0-9_-]", "", entity_code.strip().upper())
    if not target_entity:
        raise HTTPException(status_code=400, detail="Invalid entity code provided.")
    target_currency = (currency or config.reporting_currency).strip().upper()

    try:
        raw_tb = FlexibleTBParser.parse_file(
            file_path_or_bytes=bytes(content),
            filename=safe_name,
            entity_code=target_entity,
            period=target_period,
            currency=target_currency
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse trial balance: {sanitize_error_message(str(exc))}")

    # Validate parsed trial balance
    val_res = TBValidator.validate(raw_tb, expected_period=target_period, expected_entity=target_entity)

    # Save copy to tenant-scoped inputs/uploads
    upload_dir = (config.project_root / "inputs" / "uploads").resolve()
    safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(session.active_company_id or target_entity))
    tenant_dir = (upload_dir / safe_cid).resolve()
    tenant_dir.mkdir(parents=True, exist_ok=True)
    save_dest = (tenant_dir / f"{target_entity}_{safe_name}").resolve()
    if not save_dest.is_relative_to(tenant_dir):
        raise HTTPException(status_code=400, detail="Invalid destination path.")
    save_dest.write_bytes(bytes(content))

    # Synchronize into session
    async with pipeline_lock:
        if not session.state:
            if not session.active_company_id:
                raise HTTPException(status_code=400, detail="No active Company Profile found. Please create a Company Profile first.")
            session.initialize_company(session.active_company_id, load_samples=False)
        replaced = False
        for i, existing in enumerate(session.state.raw_tbs):
            if existing.entity_code.strip().upper() == target_entity:
                session.state.raw_tbs[i] = raw_tb
                replaced = True
                break
        if not replaced:
            session.state.raw_tbs.append(raw_tb)

        _invalidate_downstream_steps(session.state, 1)
        session.state.current_step = 1
        session.state.completed_steps = []
        if session.active_company_id and session.active_run_id and session.state:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
        session.state.is_blocked = False
        session.state.error_message = None

    return {
        "success": True,
        "message": f"Successfully ingested {len(raw_tb.rows)} rows for '{target_entity}'.",
        "entity_code": target_entity,
        "row_count": len(raw_tb.rows),
        "total_debit": raw_tb.total_debit,
        "total_credit": raw_tb.total_credit,
        "is_tallied": abs(raw_tb.total_signed_amount or (raw_tb.total_debit - raw_tb.total_credit)) < 0.01,
        "validation_result": val_res.dict(),
        "total_entities": len(session.state.raw_tbs)
    }

# 6. Fault-Tolerant Pipeline Invocation
class PipelineRunRequest(BaseModel):
    proceed_despite_exceptions: Optional[bool] = None

@app.post("/api/run-pipeline")
async def run_pipeline(payload: Optional[PipelineRunRequest] = None):
    """Executes the full multi-agent LangGraph consolidation pipeline with fault recovery."""
    _assert_run_not_finalized()
    if not config.validate_api_key_strict():
        raise HTTPException(
            status_code=403,
            detail="MANDATORY GATE ERROR: Active Google Gemini API Key required to run the consolidation engine. Click Settings (top right) to configure."
        )

    async with pipeline_lock:
        _assert_run_not_finalized()
        if not session.active_company_id:
            raise HTTPException(status_code=400, detail="No active Company Profile found. Please create a Company Profile first.")
        if not session.state:
            session.initialize_company(session.active_company_id, load_samples=False)

        session.state.company_id = session.active_company_id
        if payload and payload.proceed_despite_exceptions is not None:
            session.state.proceed_despite_exceptions = payload.proceed_despite_exceptions
        prof = company_manager.get_company(session.active_company_id)
        if prof and not session.state.period:
            session.state.period = prof.current_period or config.current_period

        # Perimeter Completeness Gate: Validate that trial balances exist for all perimeter entities
        hierarchy = prof.entity_hierarchy or EntityHierarchy(parent_code=prof.company_code or prof.company_id)
        if hierarchy and hierarchy.entities:
            uploaded_codes = {tb.entity_code.strip().upper() for tb in session.state.raw_tbs}
            missing_entities = [
                f"{ent.entity_name} ({ent.entity_code})"
                for ent in hierarchy.entities.values()
                if ent.entity_code.strip().upper() not in uploaded_codes
            ]
            if missing_entities:
                raise HTTPException(
                    status_code=400,
                    detail=f"Perimeter Incomplete: Missing trial balance submissions for {len(missing_entities)} entity/entities: {', '.join(missing_entities)}. Please upload all perimeter trial balances before running consolidation."
                )

        # Clear prior transient block and flag active run
        from fs_conso.core.coa_resolver import COATargetResolver
        from fs_conso.core.mapper import COAMappingEngine
        COATargetResolver.clear_cache()
        if 2 not in (session.state.completed_steps or []):
            COAMappingEngine.clear_cache()
        session.state.active_model = getattr(config, "gemini_model", None) or "gemini-1.5-flash"
        session.state.is_blocked = False
        session.state.error_message = None
        session.is_running = True
        session.current_stage = "Initiating multi-agent consolidation..."
        session.current_node = "validator"

        try:
            # Execute synchronous LangGraph engine in worker threadpool to keep event loop responsive
            result = await asyncio.to_thread(session.graph.invoke, session.state)
            session.state = ConsolidationState(**result)
            if session.state.is_blocked:
                session.current_stage = f"Halted at {session.state.halted_node or 'Gate'}: {session.state.error_message or 'Action required.'}"
                session.current_node = session.state.halted_node
            else:
                session.current_stage = "Consolidation complete."
                session.current_node = None
        except Exception as exc:
            err_msg = sanitize_error_message(str(exc))
            session.state.is_blocked = True
            session.state.error_message = f"Agent Execution Error: {err_msg}"
            session.state.halted_node = session.current_node or "pipeline"
            session.state.halted_stage = session.current_stage or "Execution Failure"
            session.state.remediation_items = [
                f"Execution failed at {session.state.halted_node}: {err_msg}",
                "Check that GEMINI_API_KEY is configured with valid quota.",
                "Verify trial balance input sheets are clean and balanced.",
                "Click 'Reset to Baseline' to restore standard multi-entity benchmark."
            ]
            session.current_stage = f"Execution failed: {err_msg}"
            session.current_node = None
            raise HTTPException(status_code=500, detail=f"Consolidation pipeline failed: {err_msg}")
        finally:
            if session.active_company_id and session.active_run_id and session.state:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
            session.is_running = False

    return {
        "success": not session.state.is_blocked,
        "current_step": session.state.current_step,
        "completed_steps": session.state.completed_steps,
        "teacher_score": session.state.teacher_score,
        "teacher_evaluation": session.state.teacher_evaluation,
        "error_message": session.state.error_message,
        "token_usage": session.state.token_usage,
        "halted_node": session.state.halted_node,
        "halted_stage": session.state.halted_stage,
        "remediation_items": session.state.remediation_items,
        "audit_trail_count": len(session.state.audit_trail),
        "output_file": session.state.output_excel_path
    }

@app.post("/api/pipeline/remap")
async def remap_trial_balances(force_fresh_ai: bool = False):
    """Re-executes the COA Mapping Agent on active trial balances while preserving persisted user & COA-cached decisions."""
    _assert_run_not_finalized()
    async with pipeline_lock:
        if not session.state or not session.state.raw_tbs:
            raise HTTPException(status_code=400, detail="No ingested trial balances available to map.")
        from fs_conso.agent.nodes import mapper_node
        from fs_conso.core.mapper import COAMappingEngine
        from fs_conso.config import config
        config.reload_environment()
        COAMappingEngine.clear_cache()
        if force_fresh_ai and session.active_company_id:
            company_manager.save_step2_ai_cache(session.active_company_id, {})
        session.state.active_model = getattr(config, "gemini_model", None) or "gemini-1.5-flash"
        _invalidate_downstream_steps(session.state, 2)
        session.state.is_blocked = False
        session.state.error_message = ""
        session.state.ai_mapping_error = None
        session.state = await asyncio.to_thread(mapper_node, session.state)
        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
        return {
            "success": True,
            "mapping_decisions_count": len(session.state.mapping_decisions),
            "ai_mapping_error": session.state.ai_mapping_error,
            "is_blocked": session.state.is_blocked,
            "error_message": session.state.error_message
        }

@app.post("/api/pipeline/eliminations/override")
async def toggle_eliminations_override(req: Dict[str, Any] = Body(...)):
    """Toggles the 'proceed despite exceptions' flag on the active run state."""
    _assert_run_not_finalized()
    async with pipeline_lock:
        if not session.state:
            if session.active_company_id:
                session.initialize_company(session.active_company_id)
            else:
                companies = company_manager.list_companies()
                cid = companies[0]["company_id"] if companies else "c2"
                session.initialize_company(cid)
        flag = bool(req.get("proceed_despite_exceptions", False))
        if session.state:
            session.state.proceed_despite_exceptions = flag
            _invalidate_downstream_steps(session.state, 5)
            if session.active_company_id and session.active_run_id:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
        return {"success": True, "proceed_despite_exceptions": flag}


class ICEliminationHITLRequest(BaseModel):
    row_id: str
    counterparty_row_id: str


@app.post("/api/pipeline/eliminations/resolve-hitl")
async def resolve_ic_elimination_hitl(req: ICEliminationHITLRequest):
    """Stores an auditor's Step 4 HITL counter-entry dropdown selection and re-evaluates Step 4."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation session found.")

    async with pipeline_lock:
        _assert_run_not_finalized()
        if not hasattr(session.state, "ic_hitl_overrides") or session.state.ic_hitl_overrides is None:
            session.state.ic_hitl_overrides = {}
        if not req.counterparty_row_id or req.counterparty_row_id == "__CLEAR__":
            session.state.ic_hitl_overrides.pop(req.row_id, None)
        else:
            session.state.ic_hitl_overrides[req.row_id] = req.counterparty_row_id
        _invalidate_downstream_steps(session.state, 5)
        session.state.is_blocked = False
        session.state.error_message = None

        updated = await asyncio.to_thread(elimination_node, session.state)
        session.state = updated
        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    elim = session.state.elimination_result
    return {
        "success": True,
        "eliminations": elim.model_dump() if (elim and hasattr(elim, "model_dump")) else (elim.dict() if elim else None),
        "is_blocked": session.state.is_blocked,
        "current_step": session.state.current_step,
        "completed_steps": session.state.completed_steps,
        "error_message": session.state.error_message,
    }


@app.get("/api/pipeline/eliminations/exception-report")
async def download_ic_exception_report():
    """Generates and streams the Intercompany Elimination Exception Report (.xlsx) in the reference matrix format."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run found.")

    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    hierarchy = prof.entity_hierarchy if prof else None
    rep_curr = (prof.reporting_currency if prof else None) or (hierarchy.reporting_currency if hierarchy else None) or config.reporting_currency or "INR"
    company_name = (prof.company_name if prof else None) or session.active_company_id or "Consolidated Group"
    period = (session.state.period if session.state else None) or config.current_period
    denom_key = getattr(session.state, "denomination", "units")
    denom_factor = getattr(session.state, "denomination_factor", 1.0) or 1.0
    denom_label = get_denomination_label(denom_key)

    logo_path = company_manager.get_logo_path(prof.company_id) if prof else None
    xlsx_bytes = ICExceptionReportWriter.build_bytes(
        elimination_result=session.state.elimination_result,
        hierarchy=hierarchy,
        company_name=company_name,
        period=period,
        reporting_currency=rep_curr,
        denomination_label=denom_label,
        denomination_factor=denom_factor,
        logo_path=logo_path,
    )
    safe_period = re.sub(r"[^a-zA-Z0-9_-]", "_", str(period))
    fname = f"Intercompany_Elimination_Exception_Report_{safe_period}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )

@app.post("/api/pipeline/finalize")
async def finalize_pipeline():
    """Finalizes and locks the consolidation run, freezing all steps against further modifications."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run to finalize.")
    
    async with pipeline_lock:
        non_terminal_nums = [s.step_number for s in step_registry.get_all_steps() if not s.is_terminal]
        completed = set(session.state.completed_steps or [])
        missing_steps = [n for n in non_terminal_nums if n not in completed]
        if missing_steps or session.state.is_blocked or not session.state.raw_tbs or not session.state.consolidated_tb:
            raise HTTPException(
                status_code=400,
                detail="Cannot finalize consolidation run: All pipeline steps through Consolidation must be completed with generated financial statements before finalizing."
            )
        from fs_conso.core.note_tb_linker import hydrate_all_run_notes
        if session.state.company_id:
            hydrate_all_run_notes(session.state.company_id, session.state)
        session.state.custom_disclosures = _resolve_custom_disclosures_for_export(session.state)
        # Auto-freeze any open Post-Audit Draft version before locking the run
        if getattr(session.state, "current_draft_version", None) is not None:
            comp_id = session.state.company_id or session.active_company_id
            coa_f = load_coa_for_company(comp_id) if comp_id else None
            hier_f = load_entity_hierarchy_for_company(comp_id) if comp_id else None
            prof_f = company_manager.get_company(comp_id) if comp_id else None
            JournalEntryEngine.freeze_active_version(
                state=session.state,
                author="Run Finalization",
                note="Auto-frozen upon Finish & Lock Run.",
                coa=coa_f,
                hierarchy=hier_f,
                company_profile=prof_f,
            )
        session.state.is_finalized = True
        terminal_num = step_registry.get_terminal_step().step_number
        if terminal_num not in session.state.completed_steps:
            session.state.completed_steps.append(terminal_num)
        session.state.current_step = terminal_num
        total_steps = step_registry.get_total_steps()
        session.state.audit_trail.append({
            "timestamp": datetime.now().isoformat(),
            "action": "FINALIZE_RUN",
            "details": f"Consolidation run was officially finalized and locked by the user. All {total_steps} steps frozen."
        })
        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
    
    return {
        "success": True,
        "is_finalized": True,
        "run_id": session.active_run_id,
        "message": "Consolidation run has been finalized and locked. Editing is now frozen across all steps."
    }

@app.post("/api/pipeline/unlock")
async def unlock_pipeline():
    """Unlocks a finalized consolidation run for audit adjustments by branching into a new revision version."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run to unlock.")
    
    async with pipeline_lock:
        if session.active_company_id and session.active_run_id:
            try:
                rev = run_manager.create_revision(session.active_run_id, session.active_company_id)
                session.active_run_id = rev["run_id"]
                session.active_run_name = rev["run_name"]
                session.state = ConsolidationState(**rev["state"])
                # Automatically open next Post-Audit Draft (v2.0, v3.0, ...) when unlocking a versioned run
                if getattr(session.state, "audit_versions", None) and getattr(session.state, "current_draft_version", None) is None:
                    comp_id = session.state.company_id or session.active_company_id
                    JournalEntryEngine.start_next_version(
                        state=session.state,
                        coa=load_coa_for_company(comp_id) if comp_id else None,
                        hierarchy=load_entity_hierarchy_for_company(comp_id) if comp_id else None,
                        company_profile=company_manager.get_company(comp_id) if comp_id else None,
                    )
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
                return {
                    "success": True,
                    "is_finalized": False,
                    "run_id": rev["run_id"],
                    "run_name": rev["run_name"],
                    "version": rev["version"],
                    "parent_run_id": rev["parent_run_id"],
                    "message": f"Created revision {rev['run_id']} (v{rev['version']}). Consolidation run is now open for editing."
                }
            except Exception as e:
                if getattr(session.state, "is_audit_locked", False):
                    raise HTTPException(status_code=403, detail=f"Cannot unlock Audit-Locked run in place: {str(e)}")
                session.state.is_finalized = False
                session.state.audit_trail.append({
                    "timestamp": datetime.now().isoformat(),
                    "action": "UNLOCK_RUN",
                    "details": f"Consolidation run was unlocked for editing: {str(e)}"
                })
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
                return {
                    "success": True,
                    "is_finalized": False,
                    "run_id": session.active_run_id,
                    "message": "Consolidation run has been unlocked for editing."
                }
        else:
            if getattr(session.state, "is_audit_locked", False):
                raise HTTPException(status_code=403, detail="Audit-Locked runs cannot be unlocked in place.")
            session.state.is_finalized = False
            return {
                "success": True,
                "is_finalized": False,
                "message": "Consolidation run has been unlocked for editing."
            }


class AuditLockRunRequest(BaseModel):
    auditor_name: str
    comment: str


class AddRunCommentRequest(BaseModel):
    author: str = "Auditor"
    message: str
    context: str = "AUDIT"


@app.post("/api/runs/{run_id}/audit-lock")
async def audit_lock_run_endpoint(run_id: str, req: AuditLockRunRequest):
    """Applies permanent Audit Lock sign-off seal on a completed run as an official period baseline."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        _rec = run_manager.get_run(run_id)
        if not _rec:
            raise HTTPException(status_code=404, detail=f"Consolidation run '{run_id}' not found.")
        assert_company_access(ctx, _rec.get("company_id"))
    async with pipeline_lock:
        comp_id = session.active_company_id if session.active_run_id == run_id else None
        if session.active_run_id == run_id and session.state:
            from fs_conso.core.note_tb_linker import hydrate_all_run_notes
            cid_hyd = session.state.company_id or session.active_company_id
            if cid_hyd:
                hydrate_all_run_notes(cid_hyd, session.state)
        if session.active_run_id == run_id and session.state and getattr(session.state, "current_draft_version", None) is not None:
            cid = session.state.company_id or session.active_company_id
            JournalEntryEngine.freeze_active_version(
                state=session.state,
                author=req.auditor_name or "Statutory Auditor",
                note=req.comment or "Auto-frozen upon Audit Seal sign-off.",
                coa=load_coa_for_company(cid) if cid else None,
                hierarchy=load_entity_hierarchy_for_company(cid) if cid else None,
                company_profile=company_manager.get_company(cid) if cid else None,
            )
            if cid:
                run_manager.save_run_state(cid, run_id, session.state)
        try:
            updated_rec = run_manager.audit_lock_run(
                run_id=run_id,
                auditor_name=req.auditor_name,
                comment=req.comment,
                company_id=comp_id,
            )
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg)

        if session.active_run_id == run_id and session.state:
            st = updated_rec.get("state") or {}
            if not getattr(session.state, "custom_disclosures", None):
                session.state.custom_disclosures = _resolve_custom_disclosures_for_export(session.state)
            session.state.is_finalized = True
            session.state.is_audit_locked = True
            session.state.audit_locked_by = updated_rec.get("audit_locked_by")
            session.state.audit_locked_at = updated_rec.get("audit_locked_at")
            session.state.audit_lock_comment = updated_rec.get("audit_lock_comment")
            session.state.audit_comments = st.get("audit_comments", [])
            session.state.audit_trail = st.get("audit_trail", session.state.audit_trail)

        return {
            "success": True,
            "run_id": run_id,
            "is_finalized": True,
            "is_audit_locked": True,
            "audit_locked_by": updated_rec.get("audit_locked_by"),
            "audit_locked_at": updated_rec.get("audit_locked_at"),
            "audit_lock_comment": updated_rec.get("audit_lock_comment"),
            "comment_count": updated_rec.get("comment_count", 0),
        }


@app.get("/api/runs/{run_id}/comments")
async def get_run_comments_endpoint(run_id: str):
    """Returns review comments & Audit Lock metadata for any consolidation run."""
    rec = run_manager.get_run(run_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Consolidation run '{run_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, rec.get("company_id"))
    st = rec.get("state") or {}
    return {
        "success": True,
        "run_id": rec.get("run_id", run_id),
        "run_name": rec.get("run_name", run_id),
        "run_date": rec.get("run_date", ""),
        "is_finalized": bool(rec.get("is_finalized", False)),
        "is_audit_locked": bool(rec.get("is_audit_locked", False) or st.get("is_audit_locked", False)),
        "audit_locked_by": rec.get("audit_locked_by") or st.get("audit_locked_by"),
        "audit_locked_at": rec.get("audit_locked_at") or st.get("audit_locked_at"),
        "audit_lock_comment": rec.get("audit_lock_comment") or st.get("audit_lock_comment"),
        "comments": st.get("audit_comments", []) or [],
    }


@app.post("/api/runs/{run_id}/comments")
async def add_run_comment_endpoint(run_id: str, req: AddRunCommentRequest):
    """Appends an immutable review comment to any run (including finalized and Audit-Locked runs)."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        _rec = run_manager.get_run(run_id)
        if not _rec:
            raise HTTPException(status_code=404, detail=f"Consolidation run '{run_id}' not found.")
        assert_company_access(ctx, _rec.get("company_id"))
    async with pipeline_lock:
        comp_id = session.active_company_id if session.active_run_id == run_id else None
        try:
            comment_obj, updated_rec = run_manager.add_run_comment(
                run_id=run_id,
                author=req.author,
                message=req.message,
                context=req.context,
                company_id=comp_id,
            )
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg)

        if session.active_run_id == run_id and session.state:
            st = updated_rec.get("state") or {}
            session.state.audit_comments = st.get("audit_comments", [])

        return {
            "success": True,
            "run_id": run_id,
            "comment": comment_obj,
            "comments": (updated_rec.get("state") or {}).get("audit_comments", []),
            "comment_count": updated_rec.get("comment_count", 0),
        }


def _list_company_baseline_runs(
    company_id: str,
    exclude_run_id: Optional[str] = None,
    include_non_sealed: bool = True,
) -> List[Dict[str, Any]]:
    """Lists same-company completed runs eligible as Prior Baselines, Audit-Locked runs first."""
    all_runs = run_manager.list_runs(company_id)
    out: List[Dict[str, Any]] = []
    for r in all_runs:
        rid = r.get("run_id")
        if exclude_run_id and rid == exclude_run_id:
            continue
        if not r.get("is_completed"):
            continue
        is_sealed = bool(r.get("is_audit_locked"))
        if not include_non_sealed and not is_sealed:
            continue
        out.append({
            "run_id": rid,
            "run_name": r.get("run_name"),
            "run_date": r.get("run_date"),
            "reporting_currency": r.get("reporting_currency", "INR"),
            "denomination": r.get("denomination", "units"),
            "is_audit_locked": is_sealed,
            "is_finalized": bool(r.get("is_finalized")),
            "audit_locked_by": r.get("audit_locked_by"),
            "audit_locked_at": r.get("audit_locked_at"),
            "audit_lock_comment": r.get("audit_lock_comment"),
            "created_at": r.get("created_at", ""),
        })
    # Sort Audit-Locked baselines first, then chronologically newest first
    out.sort(key=lambda x: (1 if x["is_audit_locked"] else 0, x.get("run_date") or "", x.get("created_at") or ""), reverse=True)
    return out


@app.get("/api/companies/{company_id}/baseline-runs")
async def get_company_baseline_runs(
    company_id: str,
    exclude_run_id: Optional[str] = None,
    include_non_sealed: bool = False,
):
    """Returns prior completed runs for a company (Audit-Locked first) for Cash Flow period comparisons."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    runs = _list_company_baseline_runs(
        prof.company_id,
        exclude_run_id=exclude_run_id,
        include_non_sealed=include_non_sealed,
    )
    return {"success": True, "company_id": prof.company_id, "runs": runs}

@app.get("/api/pipeline-data")
async def get_pipeline_data():
    """Returns detailed financial matrices for the active step view with redacted errors."""
    if not session.state:
        return {
            "current_step": 1,
            "completed_steps": [],
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "halted_node": None,
            "halted_stage": None,
            "remediation_items": [],
            "raw_tbs": [],
            "validation_results": [],
            "mapping_decisions": [],
            "translated_tbs": [],
            "eliminations": None,
            "consolidated_tb": None,
            "audit_trail": [],
            "teacher_evaluation": {},
            "agent_traces": [],
            "denomination": "units",
            "denomination_factor": 1.0,
            "denomination_label": "Units / Absolute Currency",
            "denomination_choices": get_denomination_choices(),
        }

    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    hierarchy = prof.entity_hierarchy if prof else None
    st = session.state

    level_0_choices = []
    active_coa_for_choices = (
        st.coa_snapshot
        if (getattr(st, "coa_snapshot", None) and getattr(st.coa_snapshot, "items", None))
        else (prof.group_coa if prof else None)
    )
    if active_coa_for_choices and active_coa_for_choices.items:
        for it in sorted(active_coa_for_choices.get_level_0_items(), key=lambda x: str(x.account_code)):
            l0_name = it.level_0_account or it.account_name
            level_0_choices.append({
                "account_code": it.account_code,
                "account_name": it.account_name,
                "level_0_account": l0_name,
                "label": f"{it.account_code} - {l0_name}"
            })

    perimeter_entities = []
    if hierarchy and hierarchy.entities:
        for ent in hierarchy.entities.values():
            perimeter_entities.append({
                "entity_code": ent.entity_code,
                "entity_name": ent.entity_name,
                "input_currency": ent.input_currency,
                "holding_percentage": ent.holding_percentage,
                "is_parent": ent.is_parent
            })
    elif prof:
        perimeter_entities.append({
            "entity_code": prof.company_code or "P",
            "entity_name": prof.company_name or "Parent Company",
            "input_currency": prof.reporting_currency or "INR",
            "holding_percentage": 1.0,
            "is_parent": True
        })

    # Ensure legacy mapping decisions have entity_code and amount populated if missing (without invoking mapper_node)
    if st.mapping_decisions and st.raw_tbs:
        code_to_entity = {}
        code_to_amount = {}
        for tb in st.raw_tbs:
            for r in tb.rows:
                code_to_entity[r.account_code] = tb.entity_code
                amt = abs(float(getattr(r, "amount", 0.0) or getattr(r, "source_amount", 0.0) or (getattr(r, "debit", 0.0) - getattr(r, "credit", 0.0)) or 0.0))
                code_to_amount[r.account_code] = amt
        for d in st.mapping_decisions:
            src_code = getattr(d, "local_code", None) or getattr(d, "source_account_code", None)
            if getattr(d, "entity_code", None) is None and src_code and src_code in code_to_entity:
                d.entity_code = code_to_entity[src_code]
            if getattr(d, "amount", None) is None and src_code and src_code in code_to_amount:
                d.amount = code_to_amount[src_code]

    # Strict generic gating: if any mapping decision needs review, step 2 and subsequent steps cannot be completed
    if st.mapping_decisions and any(getattr(d, "needs_review", False) for d in st.mapping_decisions):
        if any(s >= 2 for s in st.completed_steps) or st.current_step > 2 or not st.is_blocked:
            st.completed_steps = [s for s in st.completed_steps if s < 2]
            st.current_step = min(st.current_step, 2)
            st.is_blocked = True
            st.halted_node = "mapper"
            st.halted_stage = "Chart of Accounts Standardization"
            session.state = st
            if session.active_company_id and session.active_run_id:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, st)

    safe_mapping_decisions = []
    for d in st.mapping_decisions:
        d_dict = d.model_dump() if hasattr(d, "model_dump") else d.dict()
        if d_dict.get("reasoning"):
            d_dict["reasoning"] = sanitize_error_message(d_dict["reasoning"])
        safe_mapping_decisions.append(d_dict)

    gw_sched_out = None
    if getattr(st, "goodwill_schedule", None):
        coa_pd = _resolve_state_coa(st, session.active_company_id)
        if coa_pd and not getattr(st, "is_finalized", False):
            GoodwillEngine.sync_coa_targets(st.goodwill_schedule, coa_pd)
        gw_recalc = GoodwillEngine.recalculate_schedule(st.goodwill_schedule)
        gw_sched_out = gw_recalc.model_dump() if hasattr(gw_recalc, "model_dump") else gw_recalc.dict()

    if st.translated_tbs and not getattr(st, "is_finalized", False):
        coa_fctr_pd = _resolve_state_coa(st, session.active_company_id)
        if coa_fctr_pd:
            from fs_conso.core.coa_resolver import COATargetResolver
            fctr_tm = ((getattr(st.goodwill_schedule, "target_mappings", None) or {}).get("fctr") if getattr(st, "goodwill_schedule", None) else None)
            if fctr_tm and fctr_tm.user_overridden:
                COATargetResolver.reconcile_translated_fctr_codes(st.translated_tbs, coa_fctr_pd, target_code=fctr_tm.code, target_name=fctr_tm.name, allow_custom_override=True)
            else:
                COATargetResolver.reconcile_translated_fctr_codes(st.translated_tbs, coa_fctr_pd)

    return {
        "current_step": st.current_step,
        "completed_steps": st.completed_steps,
        "token_usage": st.token_usage,
        "halted_node": st.halted_node,
        "halted_stage": st.halted_stage,
        "remediation_items": st.remediation_items,
        "proceed_despite_exceptions": getattr(st, "proceed_despite_exceptions", False),
        "ai_mapping_error": getattr(st, "ai_mapping_error", None),
        "ai_confidence_threshold": float(getattr(config, "ai_confidence_threshold", 0.85) or 0.85),
        "perimeter_entities": perimeter_entities,
        "level_0_choices": level_0_choices,
        "raw_tbs": [
            {
                "entity_code": tb.entity_code,
                "entity_name": getattr(tb, "entity_name", None) or (hierarchy.get_entity(tb.entity_code).entity_name if 'hierarchy' in locals() and hierarchy and hierarchy.get_entity(tb.entity_code) else tb.entity_code),
                "period": tb.period,
                "currency": tb.currency,
                "row_count": len(tb.rows),
                "total_debit": tb.total_debit,
                "total_credit": tb.total_credit,
                "signed_sum": tb.total_signed_amount or round(tb.total_debit - tb.total_credit, 2),
                "is_tallied": abs(tb.total_signed_amount or (tb.total_debit - tb.total_credit)) < 0.01,
                "detected_columns": getattr(tb, "detected_columns", {}),
                "detection_trace": getattr(tb, "detection_trace", ""),
                "ic_columns_present": getattr(tb, "ic_columns_present", False),
                "ic_flag_column_found": getattr(tb, "ic_flag_column_found", False),
                "ic_counterparty_column_found": getattr(tb, "ic_counterparty_column_found", False),
                "rows": [r.model_dump() for r in tb.rows]
            }
            for tb in st.raw_tbs
        ],
        "validation_results": [r.model_dump() for r in st.validation_results],
        "mapping_decisions": safe_mapping_decisions,
        "translated_tbs": [
            {
                "entity_code": tb.entity_code,
                "currency": getattr(tb, "source_currency", None) or (tb.rows[0].source_currency if tb.rows else "INR"),
                "source_currency": getattr(tb, "source_currency", None) or (tb.rows[0].source_currency if tb.rows else "INR"),
                "reporting_currency": tb.reporting_currency or "INR",
                "total_translated": tb.total_translated,
                "has_fctr": tb.fctr_row is not None,
                "fctr_amount": tb.fctr_row.translated_amount if tb.fctr_row else 0.0,
                "rows": [r.model_dump() for r in tb.rows]
            }
            for tb in st.translated_tbs
        ],
        "eliminations": st.elimination_result.model_dump() if (st.elimination_result and hasattr(st.elimination_result, "model_dump")) else (st.elimination_result.dict() if st.elimination_result else None),
        "goodwill_schedule": gw_sched_out,
        "consolidated_tb": {
            "period": st.consolidated_tb.period,
            "currency": st.consolidated_tb.currency,
            "entity_codes": st.consolidated_tb.entity_codes,
            "parent_entity_code": getattr(st.consolidated_tb, "parent_entity_code", None) or (hierarchy.parent_code if 'hierarchy' in locals() and hierarchy else None),
            "subsidiary_codes": getattr(st.consolidated_tb, "subsidiary_codes", []) or [e for e in st.consolidated_tb.entity_codes if e != (getattr(st.consolidated_tb, "parent_entity_code", None) or (hierarchy.parent_code if 'hierarchy' in locals() and hierarchy else None))],
            "total_consolidated": st.consolidated_tb.total_consolidated,
            "rows": [r.model_dump() for r in st.consolidated_tb.rows]
        } if st.consolidated_tb else None,
        "audit_trail": [
            {**ev, "details": sanitize_error_message(ev.get("details", ""))}
            for ev in st.audit_trail
        ],
        "teacher_evaluation": st.teacher_evaluation,
        "agent_traces": [t.dict() for t in st.agent_traces] if _can_view_telemetry(get_current_auth_ctx_var()) else [],
        "denomination": getattr(st, "denomination", "units"),
        "denomination_factor": getattr(st, "denomination_factor", 1.0),
        "denomination_label": get_denomination_label(getattr(st, "denomination", "units")),
        "denomination_choices": get_denomination_choices(),
        "active_audit_version": getattr(st, "active_audit_version", 0),
        "current_draft_version": getattr(st, "current_draft_version", None),
        "is_viewing_frozen": _is_active_audit_version_frozen(st),
        "audit_versions": _summarize_audit_versions(st),
        "health_checks": _compute_step6_health_checks_safe(st),
        "journal_entries": [
            (je.model_dump() if hasattr(je, "model_dump") else je.dict())
            for je in (getattr(st, "journal_entries", None) or [])
        ],
    }


# ============================================================================
# Step 5: Goodwill on Consolidation (Ind AS 103 / IFRS 3) Endpoints
# ============================================================================

class GoodwillUpdatePayload(BaseModel):
    share_capital_l0_codes: Dict[str, str] = Field(default_factory=dict)
    retained_earnings_l0_codes: Dict[str, str] = Field(default_factory=dict)
    retained_earnings: Dict[str, float] = Field(default_factory=dict)
    retained_earnings_remarks: Dict[str, str] = Field(default_factory=dict)
    investments: Dict[str, float] = Field(default_factory=dict)
    investment_accounts: Dict[str, str] = Field(default_factory=dict)
    investment_row_keys: Dict[str, str] = Field(default_factory=dict)
    investment_local_codes: Dict[str, str] = Field(default_factory=dict)
    investment_account_names: Dict[str, str] = Field(default_factory=dict)
    investment_local_descriptions: Dict[str, str] = Field(default_factory=dict)
    investment_remarks: Dict[str, str] = Field(default_factory=dict)
    adjustments: List[Dict[str, Any]] = Field(default_factory=list)
    target_overrides: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class TargetMappingUpdatePayload(BaseModel):
    concept: str = Field(..., description="goodwill | capital_reserve | retained_earnings | nci_equity | fctr")
    mode: str = Field("SELECT", description="SELECT | ADD_NEW | EDIT_DESC | APPROVE")
    account_code: Optional[str] = None
    description: Optional[str] = None
    approved: Optional[bool] = None
    refresh_step6: bool = True

class GoodwillAddAdjustmentPayload(BaseModel):
    name: Optional[str] = "Fair Value Adjustment"
    remarks: Optional[str] = ""

class GoodwillDeleteAdjustmentPayload(BaseModel):
    id: str

@app.get("/api/pipeline/goodwill")
async def get_goodwill_schedule():
    """Returns the GoodwillSchedule, entity details, Level 0 options, and parent TB investment accounts."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation session.")

    prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
    from fs_conso.core.goodwill_engine import GoodwillEngine

    async with pipeline_lock:
        if session.state.goodwill_schedule is None:
            session.state.goodwill_schedule = GoodwillEngine.initialize_schedule(
                company_id=session.active_company_id or "company-p",
                period=session.state.period or (prof.current_period if prof else "31-Mar-2024"),
                state=session.state,
                company_profile=prof
            )
            if session.active_company_id and session.active_run_id:
                run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)
        else:
            coa_gw = _resolve_state_coa(session.state, session.active_company_id)
            if coa_gw:
                GoodwillEngine.sync_coa_targets(session.state.goodwill_schedule, coa_gw)
            session.state.goodwill_schedule = GoodwillEngine.recalculate_schedule(session.state.goodwill_schedule)

    sched = session.state.goodwill_schedule
    # Robustly resolve parent code from schedule, hierarchy, profile, or first TB
    parent_code = (
        (sched.parent_entity_code if sched.parent_entity_code not in ("Company_P", "Parent") else None)
        or (prof.entity_hierarchy.parent_code if prof and getattr(prof, "entity_hierarchy", None) and prof.entity_hierarchy.parent_code else None)
        or (getattr(prof, "company_code", None) if prof else None)
        or (session.state.raw_tbs[0].entity_code if session.state and session.state.raw_tbs else "Parent")
    )

    # Sync schedule parent code if it was outdated
    if sched.parent_entity_code != parent_code:
        sched.parent_entity_code = parent_code

    # Extract parent TB accounts for manual selection / HITL
    parent_tb_accounts = []
    parent_norm = parent_code.strip().upper()
    parent_slug = parent_norm.replace("_", "").replace("-", "")

    parent_tb = None
    tbs = session.state.translated_tbs or session.state.raw_tbs or []
    for tb in tbs:
        ent = (getattr(tb, "entity_code", "") or "").strip().upper()
        if ent == parent_norm or ent.replace("_", "").replace("-", "") == parent_slug:
            parent_tb = tb
            break
    if not parent_tb and tbs:
        parent_tb = tbs[0]

    if parent_tb:
        for idx, r in enumerate(parent_tb.rows):
            code = str(getattr(r, "account_code", "") or getattr(r, "local_account_code", "")).strip()
            local_code = str(getattr(r, "local_account_code", "") or "").strip()
            group_desc = str(getattr(r, "account_description", None) or getattr(r, "account_name", code)).strip()
            local_desc = str(getattr(r, "local_description", None) or "").strip()
            raw_amt = next(
                (
                    v for v in (
                        getattr(r, "translated_amount", None),
                        getattr(r, "source_amount", None),
                        getattr(r, "amount", None),
                        getattr(r, "debit", None),
                    )
                    if v is not None
                ),
                0.0,
            )
            amt = abs(float(raw_amt))
            cat = getattr(r, "category", "Asset")
            parent_tb_accounts.append({
                "row_key": f"{idx}::{code}::{local_code}",
                "code": code,
                "local_code": local_code,
                "description": group_desc,
                "local_description": local_desc,
                "amount": amt,
                "category": cat,
            })

    return {
        "success": True,
        "schedule": sched.model_dump() if hasattr(sched, "model_dump") else sched.dict(),
        "parent_tb_accounts": parent_tb_accounts,
        "is_completed": sched.is_completed,
        "completed_steps": session.state.completed_steps,
        "ai_confidence_threshold": float(getattr(config, "ai_confidence_threshold", 0.85) or 0.85),
    }

@app.post("/api/pipeline/goodwill/update")
async def update_goodwill_schedule(payload: GoodwillUpdatePayload):
    """Updates manual inputs, adjustments, selected Level 0 codes, and recalculates Goodwill."""
    _assert_run_not_finalized()
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation session.")

    from fs_conso.core.goodwill_engine import GoodwillEngine
    from fs_conso.models.goodwill import GoodwillAdjustmentItem

    async with pipeline_lock:
        sched = session.state.goodwill_schedule
        if not sched:
            prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
            sched = GoodwillEngine.initialize_schedule(
                company_id=session.active_company_id or "company-p",
                period=session.state.period or "31-Mar-2024",
                state=session.state,
                company_profile=prof
            )

        # 1. Update Share Capital for entities with newly selected L0 code
        for ent_code, l0_code in payload.share_capital_l0_codes.items():
            if ent_code in sched.data_by_entity:
                d = sched.data_by_entity[ent_code]
                d.share_capital_l0_code = l0_code
                amt, name = GoodwillEngine.calculate_share_capital_from_l0(
                    ent_code, l0_code, session.state, sched.reporting_currency
                )
                d.share_capital_amount = amt
                d.share_capital_l0_name = name

        # 2. Update Retained Earnings
        coa_gw = _resolve_state_coa(session.state, session.active_company_id)
        for ent_code, re_l0 in payload.retained_earnings_l0_codes.items():
            if ent_code in sched.data_by_entity and re_l0:
                re_code_clean = str(re_l0).strip()
                sched.data_by_entity[ent_code].retained_earnings_l0_code = re_code_clean
                it_re = coa_gw.get_item(re_code_clean) if coa_gw else None
                sched.data_by_entity[ent_code].retained_earnings_l0_name = (
                    (it_re.level_0_account or it_re.account_name) if it_re else re_code_clean
                )
        for ent_code, amt in payload.retained_earnings.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].retained_earnings_amount = float(amt or 0.0)
        for ent_code, rem in payload.retained_earnings_remarks.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].retained_earnings_remarks = rem or ""

        # 3. Update Investments
        for ent_code, amt in payload.investments.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_amount = float(amt or 0.0)
        for ent_code, acc in payload.investment_accounts.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_account_code = acc or ""
        for ent_code, rk in payload.investment_row_keys.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_row_key = rk or None
        for ent_code, lc in payload.investment_local_codes.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_local_code = lc or None
        for ent_code, nm in payload.investment_account_names.items():
            if ent_code in sched.data_by_entity and nm:
                sched.data_by_entity[ent_code].investment_account_name = nm
        for ent_code, ld in payload.investment_local_descriptions.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_local_description = ld or None
        for ent_code, rem in payload.investment_remarks.items():
            if ent_code in sched.data_by_entity:
                sched.data_by_entity[ent_code].investment_remarks = rem or ""

        # 4. Update Adjustments
        if payload.adjustments:
            def_adj_code = getattr(sched, "adjustment_l0_code", None)
            def_adj_name = getattr(sched, "adjustment_l0_name", None)
            new_adjs = []
            for a in payload.adjustments:
                new_adjs.append(GoodwillAdjustmentItem(
                    id=str(a.get("id", f"adj-{len(new_adjs)+1}")),
                    name=str(a.get("name", "Adjustment")),
                    amounts_by_entity={k: float(v or 0.0) for k, v in a.get("amounts_by_entity", {}).items()},
                    remarks=str(a.get("remarks", "")),
                    target_l0_code=a.get("target_l0_code") or def_adj_code,
                    target_l0_name=a.get("target_l0_name") or def_adj_name,
                ))
            sched.adjustments = new_adjs

        # 5. Apply any Step 5 Consolidation Target Mapper overrides
        if payload.target_overrides:
            from fs_conso.models.goodwill import TargetMappingEntry
            tm = dict(getattr(sched, "target_mappings", None) or {})
            c_map_attrs = {
                "goodwill": ("goodwill_l0_code", "goodwill_l0_name", "goodwill_l0_is_synthetic", "goodwill_resolution_method"),
                "capital_reserve": ("capital_reserve_l0_code", "capital_reserve_l0_name", "capital_reserve_l0_is_synthetic", "capital_reserve_resolution_method"),
                "retained_earnings": ("retained_earnings_l0_code", "retained_earnings_l0_name", "retained_earnings_l0_is_synthetic", "retained_earnings_resolution_method"),
                "nci_equity": ("nci_equity_l0_code", "nci_equity_l0_name", "nci_equity_l0_is_synthetic", "nci_equity_resolution_method"),
                "fctr": ("fctr_l0_code", "fctr_l0_name", "fctr_l0_is_synthetic", "fctr_resolution_method"),
                "adjustment": ("adjustment_l0_code", "adjustment_l0_name", "adjustment_l0_is_synthetic", "adjustment_resolution_method"),
            }
            for c_key, ov in payload.target_overrides.items():
                if c_key not in c_map_attrs or not isinstance(ov, dict):
                    continue
                cur = tm.get(c_key)
                c_attr, n_attr, s_attr, m_attr = c_map_attrs[c_key]
                new_code = str(ov.get("code") or (cur.code if cur else getattr(sched, c_attr, ""))).strip()
                new_name = str(ov.get("name") or (cur.name if cur else getattr(sched, n_attr, new_code))).strip()
                new_syn = bool(ov.get("is_custom_new_line", cur.is_custom_new_line if cur else False))
                new_app = bool(ov.get("approved", cur.approved if cur else True))
                new_method = str(ov.get("resolution_method") or (cur.resolution_method if cur else getattr(sched, m_attr, "DETERMINISTIC")))
                new_conf = float(ov.get("confidence", cur.confidence if cur else 1.0))
                new_entry = TargetMappingEntry(
                    code=new_code,
                    name=new_name,
                    classification=str(ov.get("classification") or (cur.classification if cur else ("Asset" if c_key in ("goodwill", "adjustment") else "Equity"))),
                    statement_type="BS",
                    is_custom_new_line=new_syn,
                    resolution_method=new_method,
                    confidence=new_conf,
                    reasoning=str(ov.get("reasoning") or (cur.reasoning if cur else "")),
                    candidates=list(cur.candidates if cur else []),
                    needs_review=False if new_app else bool(cur.needs_review if cur else False),
                    approved=new_app,
                    user_overridden=True,
                )
                tm[c_key] = new_entry
                setattr(sched, c_attr, new_entry.code)
                setattr(sched, n_attr, new_entry.name)
                setattr(sched, s_attr, new_entry.is_custom_new_line)
                setattr(sched, m_attr, new_entry.resolution_method)
                if c_key == "adjustment":
                    for adj_it in (sched.adjustments or []):
                        adj_it.target_l0_code = new_entry.code
                        adj_it.target_l0_name = new_entry.name
            sched.target_mappings = tm

        # 6. Recalculate
        sched = GoodwillEngine.recalculate_schedule(sched)
        session.state.goodwill_schedule = sched
        _invalidate_downstream_steps(session.state, 6)

        if session.active_company_id:
            prof_gw = company_manager.get_company(session.active_company_id)
            if prof_gw:
                prof_gw.step5_mapping_memory = GoodwillEngine.extract_memory_from_schedule(
                    sched, getattr(prof_gw, "step5_mapping_memory", None) or {}
                )
                company_manager.save_company(prof_gw)

        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {
        "success": True,
        "schedule": sched.model_dump() if hasattr(sched, "model_dump") else sched.dict()
    }


@app.post("/api/pipeline/targets/update")
async def update_consolidation_target_mapping(payload: TargetMappingUpdatePayload):
    """Updates, approves, remaps, or creates '+ Add New Line Item' targets across Step 5 & Step 6."""
    _assert_run_not_finalized()
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation session.")

    concept = str(payload.concept or "").strip().lower()
    c_map_attrs = {
        "goodwill": ("goodwill_l0_code", "goodwill_l0_name", "goodwill_l0_is_synthetic", "goodwill_resolution_method"),
        "capital_reserve": ("capital_reserve_l0_code", "capital_reserve_l0_name", "capital_reserve_l0_is_synthetic", "capital_reserve_resolution_method"),
        "retained_earnings": ("retained_earnings_l0_code", "retained_earnings_l0_name", "retained_earnings_l0_is_synthetic", "retained_earnings_resolution_method"),
        "nci_equity": ("nci_equity_l0_code", "nci_equity_l0_name", "nci_equity_l0_is_synthetic", "nci_equity_resolution_method"),
        "fctr": ("fctr_l0_code", "fctr_l0_name", "fctr_l0_is_synthetic", "fctr_resolution_method"),
        "adjustment": ("adjustment_l0_code", "adjustment_l0_name", "adjustment_l0_is_synthetic", "adjustment_resolution_method"),
    }
    if concept not in c_map_attrs:
        raise HTTPException(status_code=400, detail=f"Unsupported target concept: {concept}")

    from fs_conso.core.coa_resolver import COATargetResolver
    from fs_conso.core.goodwill_engine import GoodwillEngine
    from fs_conso.models.goodwill import TargetMappingEntry

    async with pipeline_lock:
        prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
        if session.state.goodwill_schedule is None:
            session.state.goodwill_schedule = GoodwillEngine.initialize_schedule(
                company_id=session.active_company_id or "company-p",
                period=session.state.period or (prof.current_period if prof else "31-Mar-2024"),
                state=session.state,
                company_profile=prof,
            )
        coa = _resolve_state_coa(session.state, session.active_company_id)
        sched = session.state.goodwill_schedule
        if coa:
            GoodwillEngine.sync_coa_targets(sched, coa)

        tm = dict(getattr(sched, "target_mappings", None) or {})
        cur = tm.get(concept)
        c_attr, n_attr, s_attr, m_attr = c_map_attrs[concept]
        mode = str(payload.mode or "SELECT").strip().upper()

        if mode == "ADD_NEW":
            existing_codes = []
            if session.state.consolidated_tb and getattr(session.state.consolidated_tb, "rows", None):
                existing_codes.extend(str(r.account_code or "").strip() for r in session.state.consolidated_tb.rows)
            for k_other, v_other in tm.items():
                if k_other != concept and getattr(v_other, "code", None):
                    existing_codes.append(str(v_other.code).strip())
            sug = await asyncio.to_thread(
                COATargetResolver.suggest_custom_line_item, concept, coa, existing_codes, True
            )
            custom_desc = (payload.description or "").strip() or sug.name
            is_app = bool(payload.approved) if payload.approved is not None else True
            entry = TargetMappingEntry(
                code=sug.code,
                name=custom_desc,
                classification=sug.classification,
                statement_type=sug.statement_type,
                is_custom_new_line=True,
                resolution_method=sug.resolution_method,
                confidence=float(sug.confidence or 0.9),
                reasoning=sug.reasoning,
                candidates=list(cur.candidates if cur else []),
                needs_review=not is_app,
                approved=is_app,
                user_overridden=True,
            )
        elif mode == "EDIT_DESC":
            custom_desc = (payload.description or "").strip()
            if not custom_desc:
                raise HTTPException(status_code=400, detail="Line item description cannot be empty.")
            cur_code = str(payload.account_code or (cur.code if cur else getattr(sched, c_attr, ""))).strip()
            entry = TargetMappingEntry(
                code=cur_code,
                name=custom_desc,
                classification=(cur.classification if cur else ("Asset" if concept == "goodwill" else "Equity")),
                statement_type=(cur.statement_type if cur else "BS"),
                is_custom_new_line=bool(cur.is_custom_new_line if cur else True),
                resolution_method=(cur.resolution_method if cur else "SYNTHETIC"),
                confidence=float(cur.confidence if cur else 1.0),
                reasoning=(cur.reasoning if cur else "User-edited target description."),
                candidates=list(cur.candidates if cur else []),
                needs_review=False,
                approved=True,
                user_overridden=True,
            )
        elif mode == "APPROVE":
            cur_code = str((cur.code if cur else getattr(sched, c_attr, ""))).strip()
            cur_name = str((payload.description or "").strip() or (cur.name if cur else getattr(sched, n_attr, cur_code)))
            entry = TargetMappingEntry(
                code=cur_code,
                name=cur_name,
                classification=(cur.classification if cur else ("Asset" if concept == "goodwill" else "Equity")),
                statement_type=(cur.statement_type if cur else "BS"),
                is_custom_new_line=bool(cur.is_custom_new_line if cur else False),
                resolution_method=(cur.resolution_method if cur else "DETERMINISTIC"),
                confidence=float(cur.confidence if cur else 1.0),
                reasoning=(cur.reasoning if cur else "Approved by auditor."),
                candidates=list(cur.candidates if cur else []),
                needs_review=False,
                approved=True,
                user_overridden=bool(cur.user_overridden if cur else True),
            )
        else:  # SELECT
            sel_code = str(payload.account_code or "").strip()
            if not sel_code:
                raise HTTPException(status_code=400, detail="account_code is required for SELECT mode.")
            it = coa.get_item(sel_code) if (coa and getattr(coa, "items", None)) else None
            sel_name = (payload.description or "").strip() or (
                (it.level_0_account or it.account_name) if it else sel_code
            )
            if not it and session.state.consolidated_tb:
                ctb_match = next((r for r in session.state.consolidated_tb.rows if str(r.account_code or "").strip() == sel_code), None)
                if ctb_match:
                    sel_name = ctb_match.account_description or sel_name
            cls_str = (it.account_type.value if (it and hasattr(it.account_type, "value")) else (cur.classification if cur else ("Asset" if concept == "goodwill" else "Equity")))
            entry = TargetMappingEntry(
                code=sel_code,
                name=sel_name,
                classification=str(cls_str),
                statement_type=(it.fs_statement if it else "BS"),
                is_custom_new_line=False,
                resolution_method="DETERMINISTIC",
                confidence=1.0,
                reasoning=f"Mapped to Consolidated TB / Group COA account {sel_code} ({sel_name}).",
                candidates=list(cur.candidates if cur else []),
                needs_review=False,
                approved=True,
                user_overridden=True,
            )

        tm[concept] = entry
        sched.target_mappings = tm
        setattr(sched, c_attr, entry.code)
        setattr(sched, n_attr, entry.name)
        setattr(sched, s_attr, entry.is_custom_new_line)
        setattr(sched, m_attr, entry.resolution_method)

        if concept == "adjustment":
            for adj_it in (sched.adjustments or []):
                adj_it.target_l0_code = entry.code
                adj_it.target_l0_name = entry.name

        if concept == "fctr" and session.state.translated_tbs:
            COATargetResolver.reconcile_translated_fctr_codes(
                session.state.translated_tbs,
                coa,
                target_code=entry.code,
                target_name=entry.name,
                allow_custom_override=True,
            )

        sched = GoodwillEngine.recalculate_schedule(sched)
        session.state.goodwill_schedule = sched

        if session.active_company_id:
            prof_tm = company_manager.get_company(session.active_company_id)
            if prof_tm:
                prof_tm.step5_mapping_memory = GoodwillEngine.extract_memory_from_schedule(
                    sched, getattr(prof_tm, "step5_mapping_memory", None) or {}
                )
                company_manager.save_company(prof_tm)

        if payload.refresh_step6 and session.state.consolidated_tb is not None:
            from fs_conso.agent.nodes import aggregator_node
            session.state.completed_steps = [s for s in session.state.completed_steps if s < 6]
            session.state = await asyncio.to_thread(aggregator_node, session.state)
            if 6 in session.state.completed_steps and getattr(session.state, "journal_entries", None):
                from fs_conso.core.journal_entry_engine import JournalEntryEngine
                JournalEntryEngine.recompute_all_audit_adjustments(session.state, coa=coa)
        else:
            _invalidate_downstream_steps(session.state, 6)

        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {
        "success": True,
        "concept": concept,
        "target_mapping": entry.model_dump(),
        "schedule": sched.model_dump() if hasattr(sched, "model_dump") else sched.dict(),
        "consolidated_tb": (
            session.state.consolidated_tb.model_dump()
            if (session.state.consolidated_tb and hasattr(session.state.consolidated_tb, "model_dump"))
            else None
        ),
    }

@app.post("/api/pipeline/goodwill/add-adjustment")
async def add_goodwill_adjustment(payload: GoodwillAddAdjustmentPayload):
    """Adds a new dynamic adjustment row (capped at 100 rows)."""
    _assert_run_not_finalized()
    if not session.state or not session.state.goodwill_schedule:
        raise HTTPException(status_code=400, detail="Goodwill schedule not initialized.")

    sched = session.state.goodwill_schedule
    if len(sched.adjustments) >= 100:
        raise HTTPException(status_code=400, detail="Maximum 100 adjustment rows reached.")

    from fs_conso.models.goodwill import GoodwillAdjustmentItem
    from fs_conso.core.goodwill_engine import GoodwillEngine

    new_id = f"adj-{len(sched.adjustments) + 1}-{int(datetime.now().timestamp())}"
    sched.adjustments.append(GoodwillAdjustmentItem(
        id=new_id,
        name=payload.name or f"Adjustment {len(sched.adjustments) + 1}",
        amounts_by_entity={e: 0.0 for e in sched.entities},
        remarks=payload.remarks or "",
        target_l0_code=getattr(sched, "adjustment_l0_code", None),
        target_l0_name=getattr(sched, "adjustment_l0_name", None),
    ))
    sched = GoodwillEngine.recalculate_schedule(sched)
    session.state.goodwill_schedule = sched
    _invalidate_downstream_steps(session.state, 6)

    if session.active_company_id and session.active_run_id:
        run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {"success": True, "schedule": sched.model_dump() if hasattr(sched, "model_dump") else sched.dict()}

@app.post("/api/pipeline/goodwill/delete-adjustment")
async def delete_goodwill_adjustment(payload: GoodwillDeleteAdjustmentPayload):
    """Removes a dynamic adjustment row by ID."""
    _assert_run_not_finalized()
    if not session.state or not session.state.goodwill_schedule:
        raise HTTPException(status_code=400, detail="Goodwill schedule not initialized.")

    from fs_conso.core.goodwill_engine import GoodwillEngine

    sched = session.state.goodwill_schedule
    sched.adjustments = [a for a in sched.adjustments if a.id != payload.id]
    sched = GoodwillEngine.recalculate_schedule(sched)
    session.state.goodwill_schedule = sched
    _invalidate_downstream_steps(session.state, 6)

    if session.active_company_id and session.active_run_id:
        run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {"success": True, "schedule": sched.model_dump() if hasattr(sched, "model_dump") else sched.dict()}

@app.post("/api/pipeline/goodwill/confirm")
async def confirm_goodwill_schedule():
    """Confirms Step 5 Goodwill calculations, advances to Step 6, and feeds into Consolidated TB."""
    _assert_run_not_finalized()
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation session.")

    from fs_conso.core.goodwill_engine import GoodwillEngine
    from fs_conso.agent.nodes import aggregator_node

    async with pipeline_lock:
        if not session.state.goodwill_schedule:
            prof = company_manager.get_company(session.active_company_id) if session.active_company_id else None
            session.state.goodwill_schedule = GoodwillEngine.initialize_schedule(
                company_id=session.active_company_id or "company-p",
                period=session.state.period or "31-Mar-2024",
                state=session.state,
                company_profile=prof
            )

        sched = session.state.goodwill_schedule
        coa_gw = _resolve_state_coa(session.state, session.active_company_id)
        if coa_gw:
            GoodwillEngine.sync_coa_targets(sched, coa_gw)
        sched = GoodwillEngine.recalculate_schedule(sched)
        sched.is_completed = True
        for d in sched.data_by_entity.values():
            d.needs_hitl = False
        session.state.goodwill_schedule = sched
        session.state.is_blocked = False
        session.state.error_message = None
        session.state.halted_node = None
        session.state.halted_stage = None
        session.state.remediation_items = []

        if session.active_company_id:
            prof_cf = company_manager.get_company(session.active_company_id)
            if prof_cf:
                prof_cf.step5_mapping_memory = GoodwillEngine.extract_memory_from_schedule(
                    sched, getattr(prof_cf, "step5_mapping_memory", None) or {}
                )
                company_manager.save_company(prof_cf)

        if 5 not in session.state.completed_steps:
            session.state.completed_steps.append(5)
        session.state.current_step = max(session.state.current_step, 6)

        # Trigger downstream aggregation and deliverable generation if Step 4 Eliminations are complete
        if 4 in session.state.completed_steps and session.state.elimination_result:
            try:
                from fs_conso.agent.nodes import excel_builder_node
                from fs_conso.agent.auditor_node import auditor_node
                def _run_step5_downstream(st_in):
                    st_out = aggregator_node(st_in)
                    if not st_out.is_blocked and 6 in st_out.completed_steps:
                        st_out = excel_builder_node(st_out)
                        st_out = auditor_node(st_out)
                    return st_out
                session.state = await asyncio.to_thread(_run_step5_downstream, session.state)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning(f"Downstream execution after Goodwill confirm failed: {exc}")

        if session.active_company_id and session.active_run_id:
            run_manager.save_run_state(session.active_company_id, session.active_run_id, session.state)

    return {
        "success": True,
        "completed_steps": session.state.completed_steps,
        "current_step": session.state.current_step,
        "total_goodwill": sched.total_goodwill,
        "total_capital_reserve": sched.total_capital_reserve
    }


@app.get("/api/agent-traces")
async def get_agent_traces():
    """Returns real LangGraph runtime execution traces with node latencies and sanitized state deltas."""
    if not session.state or not _can_view_telemetry(get_current_auth_ctx_var()):
        return {"traces": [], "total_nodes_executed": 0, "total_latency_ms": 0.0}
    sanitized_traces = []
    for t in session.state.agent_traces:
        td = t.dict()
        td["input_summary"] = sanitize_error_message(td.get("input_summary", ""))
        td["output_summary"] = sanitize_error_message(td.get("output_summary", ""))
        td["details"] = sanitize_error_message(td.get("details", ""))
        td["token_usage"] = t.token_usage
        sanitized_traces.append(td)
    return {
        "traces": sanitized_traces,
        "total_nodes_executed": len(sanitized_traces),
        "total_latency_ms": round(sum(t.execution_time_ms for t in session.state.agent_traces), 2)
    }

def _is_legacy_locked_run(state: Optional[ConsolidationState]) -> bool:
    """True when a run is finalized/audit-locked and was created before unified sequencing (must stay 100% intact)."""
    if not state:
        return False
    is_locked = bool(getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False) or _is_active_audit_version_frozen(state))
    has_seq = bool(getattr(state, "unified_sequence_initialized", False) or getattr(state, "unified_note_sequence", None))
    return is_locked and not has_seq


def _get_or_init_unified_sequence(
    state: Optional[ConsolidationState],
    company_id: Optional[str],
    persist: bool = True,
) -> Optional[List[UnifiedSequenceEntry]]:
    """Returns the unified Disclosures + Notes sequence for active/draft runs, leaving locked legacy runs untouched."""
    if not company_id:
        return None
    if state and _is_legacy_locked_run(state):
        return None

    coa = _resolve_state_coa(state, company_id)
    coa_catalog = FinancialStatementBuilder.build_coa_note_catalog(coa)
    templates_map = {t.line_item_tag: t for t in disclosure_manager.list_company_disclosures(company_id)}
    custom_notes = custom_disclosure_manager.list_notes(company_id)

    is_locked = bool(
        state and (getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False) or _is_active_audit_version_frozen(state))
    )
    if state and is_locked and getattr(state, "unified_note_sequence", None):
        return [UnifiedSequenceEntry(**e) for e in state.unified_note_sequence]

    already_init = bool(state and getattr(state, "unified_sequence_initialized", False))
    existing_raw = list(getattr(state, "unified_note_sequence", None) or []) if already_init else None
    saved_tpl = None if already_init else unified_disclosure_registry.load_company_template(company_id)

    seq = UnifiedDisclosureRegistry.bootstrap_sequence(
        custom_notes=custom_notes,
        note_catalog=coa_catalog,
        existing_templates_map=templates_map,
        saved_company_template=saved_tpl,
        existing_run_sequence=existing_raw,
    )

    if state and not is_locked:
        serialized = [e.model_dump(mode="json") for e in seq]
        changed = (not already_init) or (serialized != (getattr(state, "unified_note_sequence", None) or []))
        state.unified_note_sequence = serialized
        state.unified_sequence_initialized = True
        # Keep existing run_disc note_numbers aligned with unified sequence
        note_override_map = {
            e.line_item_tag: e.note_number
            for e in seq
            if e.item_kind == "STATEMENT_NOTE" and e.line_item_tag
        }
        for tag, rdisc in (state.note_disclosures or {}).items():
            if isinstance(rdisc, dict) and tag in note_override_map:
                rdisc["note_number"] = note_override_map[tag]
        if changed and persist:
            _sync_step7_to_active_draft(state)
            if session.active_run_id and state.company_id == session.active_company_id:
                run_manager.save_run_state(company_id, session.active_run_id, state)

    return seq


def _get_note_number_overrides(state: Optional[ConsolidationState], company_id: Optional[str]) -> Optional[Dict[str, str]]:
    """Builds `{line_item_tag: note_number}` from unified sequence (returns None for legacy locked runs)."""
    seq = _get_or_init_unified_sequence(state, company_id, persist=True)
    if seq is None:
        return None
    overrides: Dict[str, str] = {}
    for e in seq:
        if e.item_kind == "STATEMENT_NOTE" and e.line_item_tag:
            overrides[e.line_item_tag] = e.note_number
            if e.coa_code:
                overrides.setdefault(f"COA_{e.coa_code}", e.note_number)
    return overrides


def _resolve_note_meta_for_company(
    company_id: str,
    tag: str,
    state: Optional[ConsolidationState] = None,
) -> Optional[Dict[str, Any]]:
    """Resolves Note metadata preserving canonical nomenclature, with fallback to dynamic Company COA L1 tags."""
    canonical = FinancialStatementBuilder.get_note_catalog_map().get(tag)
    if canonical:
        meta = dict(canonical)
    else:
        coa = _resolve_state_coa(state, company_id) if company_id else None
        coa_catalog = FinancialStatementBuilder.build_coa_note_catalog(coa)
        meta = next((dict(m) for m in coa_catalog if m.get("line_item_tag") == tag), None)
    if not meta:
        return None
    overrides = _get_note_number_overrides(state, company_id)
    if overrides and tag in overrides:
        meta["note_number"] = overrides[tag]
    return meta


def _resolve_state_coa(state: Optional[ConsolidationState], company_id: Optional[str] = None):
    """Returns a run's isolated COA snapshot if present, else resolves the current company Base COA."""
    if state is not None:
        snap = getattr(state, "coa_snapshot", None)
        if snap is not None and getattr(snap, "items", None):
            return snap
    cid = company_id or (getattr(state, "company_id", None) if state else None)
    return _resolve_company_coa(cid) if cid else None


def _resolve_state_format_blueprint(
    state: Optional[ConsolidationState], company_id: Optional[str] = None
) -> Optional[StatementFormatBlueprint]:
    """Returns a run's isolated Format Blueprint snapshot if present (preserving locked/prior runs), else company blueprint."""
    if state is not None:
        snap = getattr(state, "format_blueprint_snapshot", None)
        if snap is not None:
            return snap
        if getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False):
            return None
    cid = company_id or (getattr(state, "company_id", None) if state else None)
    if cid:
        prof = company_manager.get_company(cid)
        if prof is not None:
            return getattr(prof, "statement_format_blueprint", None)
    return None


def _resolve_rollup_placement(state: Optional[ConsolidationState] = None, company_id: Optional[str] = None) -> str:
    if state is not None and getattr(state, "rollup_total_placement", None) in ("bottom", "top_inline"):
        return state.rollup_total_placement
    cid = company_id or (getattr(state, "company_id", None) if state else None)
    if cid:
        prof = company_manager.get_company(cid)
        if prof and getattr(prof, "rollup_total_placement", None) in ("bottom", "top_inline"):
            return prof.rollup_total_placement
    return "bottom"


def _build_statements_for_state(state: Optional[ConsolidationState]):
    """Builds COA-driven Balance Sheet and P&L for a ConsolidationState (cached by state revision)."""
    if not state or not state.consolidated_tb:
        return None, None
    coa = _resolve_state_coa(state)
    bp = _resolve_state_format_blueprint(state)
    hierarchy = load_entity_hierarchy_for_company(state.company_id) if getattr(state, "company_id", None) else None
    overrides = _get_note_number_overrides(state, state.company_id) if getattr(state, "company_id", None) else None
    legacy_mode = _is_legacy_locked_run(state)
    placement = _resolve_rollup_placement(state)
    ctb = state.consolidated_tb
    cache_key = (
        id(ctb),
        len(ctb.rows or []),
        round(sum(float(getattr(r, "consolidated_total", 0.0) or 0.0) for r in (ctb.rows or [])), 4),
        getattr(state, "active_audit_version", 0),
        len(getattr(state, "journal_entries", None) or []),
        legacy_mode,
        placement,
        id(coa),
        getattr(coa, "_mutation_seq", 0) if coa is not None else 0,
        getattr(bp, "blueprint_id", None) if bp is not None else None,
        getattr(bp, "updated_at", None) if bp is not None else None,
        tuple(sorted((overrides or {}).items())),
    )
    cached = getattr(state, "_stmt_build_cache", None)
    if cached is not None and cached[0] == cache_key:
        return cached[1]
    bs = FinancialStatementBuilder.build_balance_sheet(
        ctb, coa=coa, entity_hierarchy=hierarchy, note_number_overrides=overrides, legacy_note_mode=legacy_mode, rollup_total_placement=placement, format_blueprint=bp
    )
    pl = FinancialStatementBuilder.build_profit_and_loss(
        ctb, coa=coa, entity_hierarchy=hierarchy, note_number_overrides=overrides, rollup_total_placement=placement, format_blueprint=bp
    )
    try:
        object.__setattr__(state, "_stmt_build_cache", (cache_key, (bs, pl)))
    except Exception:
        pass
    return bs, pl


@app.get("/api/financial-statements")
async def get_financial_statements():
    """Returns structured IND AS Consolidated Balance Sheet & P&L matrices, or COA Format Preview before consolidation."""
    if session.state and session.state.consolidated_tb:
        bs, pl = _build_statements_for_state(session.state)
        base_ctx = _resolve_cfs_prior_baseline(
            session.state,
            session.state.company_id,
            exclude_run_id=session.active_run_id,
        )
        baseline_meta = {
            "has_baseline": bool(base_ctx.get("prior_run_id")),
            "prior_run_id": base_ctx.get("prior_run_id"),
            "prior_run_name": base_ctx.get("prior_run_name"),
            "prior_run_period": base_ctx.get("prior_run_period"),
            "prior_run_locked": bool(base_ctx.get("prior_run_locked", False)),
            "explicit_none": not bool(base_ctx.get("prior_run_id")),
        }
        return {
            "success": True,
            "is_format_preview": False,
            "period": session.state.consolidated_tb.period,
            "currency": session.state.consolidated_tb.currency,
            "balance_sheet": bs,
            "profit_and_loss": pl,
            "prior_baseline": baseline_meta,
            "baseline_runs": _list_company_baseline_runs(
                session.state.company_id,
                exclude_run_id=session.active_run_id,
                include_non_sealed=True,
            ),
        }

    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        return {
            "success": False,
            "is_format_preview": False,
            "message": "Select a company or run consolidation to view statements.",
            "balance_sheet": None,
            "profit_and_loss": None
        }

    coa = _resolve_state_coa(session.state, comp_id)
    bp = _resolve_state_format_blueprint(session.state, comp_id)
    overrides = _get_note_number_overrides(session.state, comp_id)
    placement = _resolve_rollup_placement(session.state, comp_id)
    coa_formats = FinancialStatementBuilder.build_coa_statement_formats(
        coa, note_number_overrides=overrides, rollup_total_placement=placement, format_blueprint=bp
    )
    return {
        "success": True,
        "is_format_preview": True,
        "has_coa": coa_formats["has_coa"],
        "has_cash_flow": True,
        "company_id": comp_id,
        "period": session.state.period if session.state else "",
        "currency": config.reporting_currency,
        "balance_sheet": coa_formats["balance_sheet"],
        "profit_and_loss": coa_formats["profit_and_loss"],
    }

@app.get("/api/lineage")
async def get_cell_lineage_empty():
    """Handles lineage requests with empty query gracefully."""
    return {
        "success": False,
        "found": False,
        "query": "",
        "message": "Query parameter required to trace lineage. Example: /api/lineage/Cash"
    }

@app.get("/api/lineage/{query:path}")
async def get_cell_lineage(query: str):
    """Traces cell formula lineage backward from Statement line to Raw Client TB."""
    if not session.state:
        return {"success": False, "found": False, "query": query, "message": "No active consolidation run."}
    return LineageTracker.trace_account(query, session.state)

def sanitize_csv_cell(val: Any) -> str:
    """Neutralizes formula injection characters (=, +, -, @, |, %, \\t, \\r) including leading whitespace."""
    if val is None:
        return ""
    s = str(val)
    s_clean = s.lstrip()
    if s_clean and s_clean[0] in ("=", "+", "-", "@", "|", "%", "\t", "\r"):
        return f"'{s}"
    return s

@app.get("/api/audit-trail/export")
async def export_audit_trail(format: str = "json"):
    """Exports full audit trail and agent traces as downloadable JSON or CSV with formula defense."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No consolidation run data available to export.")

    audit_data = [
        {**ev, "details": sanitize_error_message(ev.get("details", ""))}
        for ev in session.state.audit_trail
    ]

    sanitized_traces = []
    for t in session.state.agent_traces:
        td = t.dict()
        td["input_summary"] = sanitize_error_message(td.get("input_summary", ""))
        td["output_summary"] = sanitize_error_message(td.get("output_summary", ""))
        td["details"] = sanitize_error_message(td.get("details", ""))
        td["token_usage"] = t.token_usage
        sanitized_traces.append(td)

    if format.lower() == "csv":
        import codecs
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["timestamp", "stage", "agent", "action", "status", "details"])
        writer.writeheader()
        for row in audit_data:
            writer.writerow({
                "timestamp": sanitize_csv_cell(row.get("timestamp", "")),
                "stage": sanitize_csv_cell(row.get("stage", "")),
                "agent": sanitize_csv_cell(row.get("agent", "")),
                "action": sanitize_csv_cell(row.get("action", "")),
                "status": sanitize_csv_cell(row.get("status", "")),
                "details": sanitize_csv_cell(row.get("details", ""))
            })
        csv_bytes = codecs.BOM_UTF8 + output.getvalue().encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="Consolidation_Audit_Trail.csv"',
                "Cache-Control": "no-cache, no-store, must-revalidate"
            }
        )
    else:
        json_str = json.dumps({
            "period": config.current_period,
            "reporting_currency": config.reporting_currency,
            "teacher_score": session.state.teacher_score,
            "teacher_evaluation": session.state.teacher_evaluation,
            "audit_trail": audit_data,
            "agent_traces": sanitized_traces
        }, indent=2)
        return Response(
            content=json_str.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="Consolidation_Audit_Trail.json"',
                "Cache-Control": "no-cache, no-store, must-revalidate"
            }
        )

@app.get("/api/export-excel")
async def export_excel():
    """Downloads the generated 100% formula-linked Excel deliverable with strict path containment."""
    async with pipeline_lock:
        safe_run_slug = re.sub(r"[^a-zA-Z0-9_.-]", "_", session.active_run_id) if session.active_run_id else ""
        active_ver = int(getattr(session.state, "active_audit_version", 0) or 0) if session.state else 0
        ver_slug = f"_PostAudit_v{active_ver}_0" if (active_ver >= 1 and getattr(session.state, "journal_entries", None)) else ""
        ver_dl = f"_PostAudit_v{active_ver}.0" if ver_slug else ""
        out_filename = (
            f"{safe_run_slug}{ver_slug}_Consolidated_Financial_Statements.xlsx"
            if safe_run_slug
            else f"Consolidated_Financial_Statements{ver_slug}.xlsx"
        )
        excel_path = (config.outputs_dir / out_filename).resolve()

        if not excel_path.is_relative_to(config.outputs_dir.resolve()):
            raise HTTPException(status_code=403, detail="Access denied: Path traversal attempt detected.")

        if session.state and session.state.consolidated_tb:
            try:
                from fs_conso.excel.report_writer import ExcelReportWriter
                coa = _resolve_state_coa(session.state, session.state.company_id)
                hierarchy = load_entity_hierarchy_for_company(session.state.company_id)
                fx_table = load_fx_rates_for_company(session.state.company_id, session.state.period)
                prof = company_manager.get_company(session.state.company_id)
                logo_path = company_manager.get_logo_path(session.state.company_id)
                writer = ExcelReportWriter(
                    coa,
                    hierarchy,
                    fx_table,
                    company_name=prof.company_name if prof else None,
                    logo_path=logo_path,
                    denomination=getattr(session.state, "denomination", "units") or "units",
                    denomination_factor=getattr(session.state, "denomination_factor", 1.0) or 1.0,
                    as_on_date=session.state.period,
                    run_name=session.active_run_name,
                    rollup_total_placement=_resolve_rollup_placement(session.state, session.state.company_id),
                    format_blueprint=_resolve_state_format_blueprint(session.state, session.state.company_id),
                )
                def _build_and_write_excel():
                    merged_disclosures = _collect_merged_disclosures(session.state)
                    custom_disclosures_payload = _resolve_custom_disclosures_for_export(session.state)
                    cf_payload = _resolve_cash_flow_for_export(session.state)
                    socie_payload = _resolve_equity_changes_for_export(session.state)
                    export_note_overrides = _get_note_number_overrides(session.state, session.state.company_id)
                    export_seq_objs = _get_or_init_unified_sequence(session.state, session.state.company_id, persist=False) or []
                    export_unified_seq = [e.model_dump(mode="json") for e in export_seq_objs]
                    export_jes = []
                    export_ver_label = None
                    export_versions = []
                    if active_ver >= 1 and getattr(session.state, "journal_entries", None):
                        export_jes = [
                            je for je in session.state.journal_entries
                            if int(getattr(je, "version", 1)) <= active_ver
                        ]
                        export_ver_label = f"Post-Audit v{active_ver}.0"
                        export_versions = list((getattr(session.state, "audit_versions", None) or {}).values())
                    bs_pre, pl_pre = _build_statements_for_state(session.state)
                    writer.write_workbook(
                        output_path=excel_path,
                        raw_tbs=session.state.raw_tbs,
                        translated_tbs=session.state.translated_tbs,
                        elimination_result=session.state.elimination_result,
                        consolidated_tb=session.state.consolidated_tb,
                        audit_log=session.state.audit_trail,
                        note_disclosures=merged_disclosures,
                        custom_disclosures=custom_disclosures_payload,
                        cash_flow_statement=cf_payload,
                        non_tb_workbooks=getattr(session.state, "non_tb_workbooks", None),
                        equity_changes_statement=socie_payload,
                        mapping_decisions=session.state.mapping_decisions,
                        goodwill_schedule=session.state.goodwill_schedule,
                        journal_entries=export_jes,
                        audit_version_label=export_ver_label,
                        audit_versions=export_versions,
                        note_number_overrides=export_note_overrides,
                        unified_note_sequence=export_unified_seq,
                        prior_baseline_ctx=resolve_active_step7_baseline(
                            session.state, session.state.company_id, exclude_run_id=session.active_run_id
                        ),
                        precomputed_bs=bs_pre,
                        precomputed_pl=pl_pre,
                    )
                await asyncio.to_thread(_build_and_write_excel)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to generate Excel workbook: {sanitize_error_message(str(exc))}",
                )
        else:
            if session.state and session.state.raw_tbs and config.validate_api_key_strict() and not getattr(session.state, "is_finalized", False):
                result = await asyncio.to_thread(session.graph.invoke, session.state)
                session.state = ConsolidationState(**result)
            if not session.state or not session.state.consolidated_tb or not excel_path.exists():
                raise HTTPException(status_code=400, detail="Excel report not generated yet for this run. Run consolidation pipeline first.")

        dl_filename = f"Consolidated_Financial_Statements{ver_dl}.xlsx"
        return FileResponse(
            path=str(excel_path),
            filename=dl_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )


# ---------------------------------------------------------------------------
# Step 7 IND AS Note Disclosures & Reusable Company Report Formats Endpoints
# ---------------------------------------------------------------------------

class SaveNoteDisclosureRequest(BaseModel):
    rows: List[List[Dict[str, Any]]]
    merges: List[Dict[str, int]] = Field(default_factory=list)
    col_widths: List[int] = Field(default_factory=list)
    total_cell_ref: Optional[str] = None
    save_to_company_template: bool = True
    source_type: Optional[str] = None
    source_filename: Optional[str] = None
    extraction_method: Optional[str] = None


class CopyNoteDisclosureRequest(BaseModel):
    source_company_id: str
    source_tag: str
    target_tag: str
    include_values: bool = False


def _extract_statement_values_by_tag(state: Optional[ConsolidationState]) -> Dict[str, float]:
    """Returns Consolidated Net values keyed by line_item_tag for live Note reconciliation."""
    if not state or not state.consolidated_tb:
        return {}
    vals: Dict[str, float] = {}
    bs, pl = _build_statements_for_state(state)
    for row in (bs.get("rows") or []) + (pl.get("rows") or []):
        tag = row.get("tag")
        if tag and not row.get("is_header") and row.get("note"):
            v = (row.get("values") or {}).get("consolidated_net")
            if v is not None:
                vals[tag] = float(v)
    return vals


def _compute_note_total(rows: List[List[DisclosureCell]], total_cell_ref: Optional[str]) -> Optional[float]:
    if not total_cell_ref or not rows:
        return None
    ref = parse_cell_ref(total_cell_ref)
    if not ref:
        return None
    r_idx, c_idx = ref
    if r_idx >= len(rows) or c_idx >= len(rows[r_idx]):
        return None
    cell = rows[r_idx][c_idx]
    return cell.computed_value


def _collect_merged_disclosures(state: Optional[ConsolidationState]) -> List[Dict[str, Any]]:
    if not state:
        return []
    from fs_conso.core.note_tb_linker import hydrate_note_tb_links
    overrides = _get_note_number_overrides(state, state.company_id) if getattr(state, "company_id", None) else None
    merged: List[Dict[str, Any]] = []
    seen = set()
    for tag, run_disc in (state.note_disclosures or {}).items():
        if isinstance(run_disc, dict) and run_disc.get("rows"):
            item = dict(run_disc)
            parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_disc["rows"]]
            hyd, _ = hydrate_note_tb_links(parsed, state)
            item["rows"] = [[c.model_dump(mode="json") for c in r] for r in evaluate_grid_formulas(hyd)]
            if overrides and tag in overrides:
                item["note_number"] = overrides[tag]
            merged.append(item)
            seen.add(tag)
    for tpl in disclosure_manager.list_company_disclosures(state.company_id):
        if tpl.line_item_tag not in seen and tpl.rows:
            cloned = [[c.model_copy(deep=True) for c in r] for r in tpl.rows]
            hyd_t, _ = hydrate_note_tb_links(cloned, state)
            hyd_t = evaluate_grid_formulas(hyd_t)
            item = tpl.model_dump(mode="json")
            item["rows"] = [[c.model_dump(mode="json") for c in r] for r in hyd_t]
            if overrides and tpl.line_item_tag in overrides:
                item["note_number"] = overrides[tpl.line_item_tag]
            merged.append(item)
    return merged


def _build_note_response_payload(
    company_id: str,
    tag: str,
    state: Optional[ConsolidationState],
    stmt_values: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    meta = _resolve_note_meta_for_company(company_id, tag, state)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown Step 7 Note tag '{tag}'.")

    prof = company_manager.get_company(company_id)
    company_code = (prof.company_code if prof else company_id).strip() or company_id.upper()
    nomenclature = build_disclosure_nomenclature(
        company_code=company_code,
        section_path=meta["section_path"],
        line_item_title=meta["line_item_title"],
    )

    tpl = disclosure_manager.get_disclosure(company_id, tag)
    run_disc = (state.note_disclosures or {}).get(tag) if state else None

    rows: List[List[DisclosureCell]] = []
    merges: List[MergedRange] = []
    col_widths: List[int] = []
    total_cell_ref: Optional[str] = None
    source_type = "MANUAL"
    source_filename = None
    extraction_method = "MANUAL"
    copied_from = tpl.copied_from if tpl else None
    updated_at = None
    status = "UNCONFIGURED"

    if run_disc and isinstance(run_disc, dict) and run_disc.get("rows"):
        rows = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_disc["rows"]]
        merges = [MergedRange(**m) if isinstance(m, dict) else m for m in (run_disc.get("merges") or [])]
        col_widths = run_disc.get("col_widths") or []
        total_cell_ref = run_disc.get("total_cell_ref")
        source_type = run_disc.get("source_type", tpl.source_type if tpl else "MANUAL")
        source_filename = run_disc.get("source_filename", tpl.source_filename if tpl else None)
        extraction_method = run_disc.get("extraction_method", tpl.extraction_method if tpl else "MANUAL")
        updated_at = run_disc.get("updated_at")
        if state is not None:
            from fs_conso.core.note_tb_linker import hydrate_note_tb_links
            rows, _ = hydrate_note_tb_links(rows, state)
        rows = evaluate_grid_formulas(rows)
        has_any_number = any(
            c.data_type == "number" or (c.data_type == "formula" and c.computed_value not in (None, 0.0))
            for r in rows for c in r if not c.is_header
        )
        status = "FILLED" if has_any_number else "TEMPLATE_ATTACHED"
    elif tpl and tpl.rows:
        rows = [[c.model_copy(deep=True) for c in r] for r in tpl.rows]
        merges = [m.model_copy(deep=True) for m in tpl.merges]
        col_widths = list(tpl.col_widths)
        total_cell_ref = tpl.total_cell_ref
        source_type = tpl.source_type
        source_filename = tpl.source_filename
        extraction_method = tpl.extraction_method
        updated_at = tpl.updated_at
        hyd_cnt = 0
        if state is not None:
            from fs_conso.core.note_tb_linker import hydrate_note_tb_links
            rows, hyd_cnt = hydrate_note_tb_links(rows, state)
        rows = evaluate_grid_formulas(rows)
        status = "FILLED" if hyd_cnt > 0 else "TEMPLATE_ATTACHED"

    stmt_map = stmt_values if stmt_values is not None else _extract_statement_values_by_tag(state)
    statement_value = stmt_map.get(tag)
    note_total = _compute_note_total(rows, total_cell_ref)
    reconciliation_diff = (
        round(abs(note_total - statement_value), 2)
        if (note_total is not None and statement_value is not None)
        else None
    )

    return {
        "success": True,
        "company_id": prof.company_id if prof else company_id,
        "company_code": company_code,
        "line_item_tag": tag,
        "line_item_title": meta["line_item_title"],
        "note_number": meta["note_number"],
        "statement_type": meta["statement_type"],
        "section_path": meta["section_path"],
        "nomenclature": nomenclature,
        "status": status,
        "has_company_template": bool(tpl and tpl.rows),
        "has_run_data": bool(run_disc and run_disc.get("rows")),
        "rows": [[c.model_dump(mode="json") for c in r] for r in rows],
        "merges": [m.model_dump(mode="json") for m in merges],
        "col_widths": col_widths,
        "total_cell_ref": total_cell_ref,
        "statement_value": statement_value,
        "note_total": note_total,
        "reconciliation_diff": reconciliation_diff,
        "source_type": source_type,
        "source_filename": source_filename,
        "extraction_method": extraction_method,
        "copied_from": copied_from,
        "updated_at": updated_at,
        "is_finalized": bool(state.is_finalized) if state else False,
    }


def _extract_tb_link_kwargs(c: Dict[str, Any], allow_link: bool = True) -> Dict[str, Any]:
    if not allow_link or not isinstance(c, dict):
        return {}
    st = c.get("source_type")
    sc = (c.get("source_code") or "").strip() if isinstance(c.get("source_code"), str) else ""
    if st in ("CTB", "TTB", "RTB") and sc:
        return {
            "source_type": st,
            "source_entity_code": (c.get("source_entity_code") or "").strip() or None,
            "source_code": sc,
            "source_label": (c.get("source_label") or "").strip() or None,
            "source_field": (c.get("source_field") or "").strip() or None,
            "source_sign": c.get("source_sign") if c.get("source_sign") in ("natural", "negate", "abs") else "natural",
            "is_overridden": bool(c.get("is_overridden", False)),
        }
    return {"is_overridden": bool(c.get("is_overridden", False))}


def _parse_grid_payload(rows_raw: List[List[Dict[str, Any]]], merges_raw: List[Dict[str, int]]):
    rows: List[List[DisclosureCell]] = []
    for r in (rows_raw or [])[:250]:
        row_cells: List[DisclosureCell] = []
        for c in (r or [])[:35]:
            val = c.get("value")
            lk = _extract_tb_link_kwargs(c, allow_link=True)
            if isinstance(val, str):
                s = val.strip()
                if s == "":
                    row_cells.append(DisclosureCell(
                        value=None, data_type="blank",
                        is_header=bool(c.get("is_header", False)),
                        is_total=bool(c.get("is_total", False)),
                        bold=bool(c.get("bold", False)),
                        align=c.get("align") if c.get("align") in ("left", "center", "right") else "left",
                        **lk,
                    ))
                    continue
                if s.startswith("="):
                    from fs_conso.core.note_ingestor import is_safe_formula
                    if is_safe_formula(s):
                        row_cells.append(DisclosureCell(
                            value=s, data_type="formula",
                            number_format=c.get("number_format") or "#,##0.00",
                            is_header=bool(c.get("is_header", False)),
                            is_total=bool(c.get("is_total", False)),
                            bold=bool(c.get("bold", False)),
                            align="right",
                        ))
                    else:
                        row_cells.append(DisclosureCell(
                            value=f"'{s}", data_type="text",
                            is_header=bool(c.get("is_header", False)),
                            is_total=bool(c.get("is_total", False)),
                            bold=bool(c.get("bold", False)),
                        ))
                    continue
                from fs_conso.core.note_ingestor import _parse_numeric_string, _looks_like_year_or_header_number
                is_hdr = bool(c.get("is_header", False))
                num = None if (is_hdr or _looks_like_year_or_header_number(s)) else _parse_numeric_string(s)
                if num is not None:
                    row_cells.append(DisclosureCell(
                        value=num, computed_value=num, data_type="number",
                        number_format=c.get("number_format") or "#,##0.00",
                        is_header=is_hdr,
                        is_total=bool(c.get("is_total", False)),
                        bold=bool(c.get("bold", False)),
                        align="right",
                        **lk,
                    ))
                else:
                    row_cells.append(DisclosureCell(
                        value=s, data_type="text",
                        is_header=is_hdr,
                        is_total=bool(c.get("is_total", False)),
                        bold=bool(c.get("bold", False)),
                        align=c.get("align") if c.get("align") in ("left", "center", "right") else "left",
                    ))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                row_cells.append(DisclosureCell(
                    value=float(val), computed_value=float(val), data_type="number",
                    number_format=c.get("number_format") or "#,##0.00",
                    is_header=bool(c.get("is_header", False)),
                    is_total=bool(c.get("is_total", False)),
                    bold=bool(c.get("bold", False)),
                    align="right",
                    **lk,
                ))
            else:
                row_cells.append(DisclosureCell(
                    value=None, data_type="blank",
                    is_header=bool(c.get("is_header", False)),
                    is_total=bool(c.get("is_total", False)),
                    bold=bool(c.get("bold", False)),
                    align=c.get("align") if c.get("align") in ("left", "center", "right") else "left",
                    **lk,
                ))
        rows.append(row_cells)

    rows = evaluate_grid_formulas(rows)
    merges: List[MergedRange] = []
    max_r = len(rows) - 1
    max_c = max((len(r) for r in rows), default=1) - 1
    for m in (merges_raw or []):
        try:
            sr = max(0, int(m["start_row"]))
            sc = max(0, int(m["start_col"]))
            er = min(max_r, int(m["end_row"]))
            ec = min(max_c, int(m["end_col"]))
            if (er > sr or ec > sc) and sr <= er and sc <= ec:
                merges.append(MergedRange(start_row=sr, start_col=sc, end_row=er, end_col=ec))
        except Exception:
            continue
    return rows, merges


@app.get("/api/step7/notes")
async def list_step7_notes():
    """Returns status summary for all Step 7 Balance Sheet & P&L Note slots (COA-driven + unified numbers)."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    stmt_vals = _extract_statement_values_by_tag(session.state)
    coa = _resolve_state_coa(session.state, company_id)
    catalog = FinancialStatementBuilder.build_coa_note_catalog(coa)
    overrides = _get_note_number_overrides(session.state, company_id)
    templates_map = {t.line_item_tag: t for t in disclosure_manager.list_company_disclosures(company_id)}
    run_notes = (session.state.note_disclosures if session.state else {}) or {}

    prof = company_manager.get_company(company_id)
    company_code = (prof.company_code if prof else company_id).strip() or company_id.upper()

    items = []
    for meta in catalog:
        tag = meta["line_item_tag"]
        note_num = overrides.get(tag, meta["note_number"]) if overrides else meta["note_number"]
        tpl = templates_map.get(tag)
        run_d = run_notes.get(tag)
        status = "UNCONFIGURED"
        note_total = None
        if run_d and isinstance(run_d, dict) and run_d.get("rows"):
            parsed_rows = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
            parsed_rows = evaluate_grid_formulas(parsed_rows)
            note_total = _compute_note_total(parsed_rows, run_d.get("total_cell_ref"))
            has_num = any(
                c.data_type == "number" or (c.data_type == "formula" and c.computed_value not in (None, 0.0))
                for r in parsed_rows for c in r if not c.is_header
            )
            status = "FILLED" if has_num else "TEMPLATE_ATTACHED"
        elif tpl and tpl.rows:
            status = "TEMPLATE_ATTACHED"

        items.append({
            "line_item_tag": tag,
            "note_number": note_num,
            "line_item_title": meta["line_item_title"],
            "statement_type": meta["statement_type"],
            "coa_code": meta.get("coa_code") or "",
            "section_path": meta["section_path"],
            "nomenclature": build_disclosure_nomenclature(company_code, meta["section_path"], meta["line_item_title"]),
            "status": status,
            "has_company_template": bool(tpl and tpl.rows),
            "has_run_data": bool(run_d and isinstance(run_d, dict) and run_d.get("rows")),
            "statement_value": stmt_vals.get(tag),
            "note_total": note_total,
            "source_type": (run_d or {}).get("source_type") or (tpl.source_type if tpl else None),
            "extraction_method": (run_d or {}).get("extraction_method") or (tpl.extraction_method if tpl else None),
            "updated_at": (run_d or {}).get("updated_at") or (tpl.updated_at if tpl else None),
        })

    return {"success": True, "company_id": company_id, "notes": items}


@app.get("/api/step7/notes/{line_item_tag}")
async def get_step7_note(line_item_tag: str):
    """Fetches the resolved Note disclosure grid (run numbers or company template) for Step 7."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    return _build_note_response_payload(company_id, line_item_tag, session.state)


async def _collect_uploaded_file_pairs(
    file: Optional[UploadFile],
    files: Optional[List[UploadFile]],
) -> List[tuple]:
    """Collects (bytes, filename) pairs from either single `file` or multi `files` UploadFile fields."""
    collected: List[tuple] = []
    for uf in (files or []):
        if uf is not None and uf.filename:
            raw = await uf.read()
            if raw:
                collected.append((raw, uf.filename))
    if not collected and file is not None:
        raw = await file.read()
        if raw:
            collected.append((raw, file.filename or "upload"))
    return collected


@app.post("/api/step7/notes/{line_item_tag}/ingest")
async def ingest_step7_note(
    line_item_tag: str,
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    sheet_name: Optional[str] = Form(None),
    mode: str = Form("keep_numbers"),
    ingest_action: str = Form("replace"),
):
    """Ingests 1..N Excel, CSV, PDF, or Image/Photo files (replace or append/stitch) into a Note disclosure schedule."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    meta = _resolve_note_meta_for_company(company_id, line_item_tag, session.state)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown Step 7 Note tag '{line_item_tag}'.")

    if session.state and session.state.is_audit_locked and mode != "format_only":
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and session.state.is_finalized and mode != "format_only":
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to ingest run numbers.")
    if mode != "format_only":
        _assert_audit_version_editable()
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    file_pairs = await _collect_uploaded_file_pairs(file, files)
    if not file_pairs:
        raise HTTPException(status_code=400, detail="Please upload at least one Excel, CSV, PDF, or Image file.")

    existing_rows = None
    existing_merges = None
    if (ingest_action or "replace").strip().lower() == "append":
        cur_payload = _build_note_response_payload(prof.company_id, line_item_tag, session.state)
        raw_r = cur_payload.get("rows") or []
        raw_m = cur_payload.get("merges") or []
        if raw_r:
            existing_rows = [[DisclosureCell(**c) for c in r] for r in raw_r]
            existing_merges = [MergedRange(**m) for m in raw_m]

    try:
        parsed = NoteIngestor.ingest_multiple_and_stitch(
            files=file_pairs,
            note_number=meta["note_number"],
            line_item_title=meta["line_item_title"],
            sheet_name=sheet_name,
            mode=mode,
            ingest_action=ingest_action,
            existing_rows=existing_rows,
            existing_merges=existing_merges,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to parse uploaded Note file: {sanitize_error_message(str(exc))}")

    company_code = prof.company_code or prof.company_id.upper()
    nomenclature = build_disclosure_nomenclature(company_code, meta["section_path"], meta["line_item_title"])

    # Always save reusable format template (stripped of run-specific numeric inputs) to Company Profile
    tpl = NoteDisclosureTemplate(
        disclosure_id="",
        nomenclature=nomenclature,
        company_id=prof.company_id,
        company_code=company_code,
        statement_type=meta["statement_type"],
        section_path=meta["section_path"],
        line_item_tag=line_item_tag,
        line_item_title=meta["line_item_title"],
        note_number=meta["note_number"],
        col_widths=parsed["col_widths"],
        rows=parsed["rows"],
        merges=parsed["merges"],
        total_cell_ref=parsed["total_cell_ref"],
        source_type=parsed["source_type"],
        source_filename=parsed["source_filename"],
        extraction_method=parsed["extraction_method"],
    )
    disclosure_manager.save_disclosure(prof.company_id, tpl, strip_numbers_in_template=True)

    # Save active grid into current run if not finalized
    if session.state and not session.state.is_finalized:
        run_data = RunNoteDisclosureData(
            line_item_tag=line_item_tag,
            note_number=meta["note_number"],
            nomenclature=nomenclature,
            rows=parsed["rows"],
            merges=parsed["merges"],
            col_widths=parsed["col_widths"],
            total_cell_ref=parsed["total_cell_ref"],
            source_type=parsed["source_type"],
            source_filename=parsed["source_filename"],
            extraction_method=parsed["extraction_method"],
        )
        session.state.note_disclosures[line_item_tag] = run_data.model_dump(mode="json")

        # Telemetry trace for Audit Ledger
        tok = parsed.get("token_usage") or {}
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        session.state.agent_traces.append(AgentNodeTrace(
            node_id="note_ingestor",
            agent_role="DisclosureIngestorAgent",
            status="SUCCESS",
            start_time=now_ts,
            end_time=now_ts,
            execution_time_ms=parsed.get("latency_ms", 0.0),
            input_summary={"file": parsed["source_filename"], "note": meta["note_number"], "mode": parsed["mode"]},
            output_summary={"method": parsed["extraction_method"], "nomenclature": nomenclature},
            decisions_count=len(parsed["rows"]),
            token_usage={
                "prompt_tokens": int(tok.get("prompt_tokens", 0)),
                "completion_tokens": int(tok.get("completion_tokens", 0)),
                "total_tokens": int(tok.get("total_tokens", 0)),
            },
            state_mutations=["note_disclosures"],
            details=parsed.get("reasoning"),
        ))
        _sync_step7_to_active_draft(session.state)
        if session.active_run_id:
            run_manager.save_run_state(prof.company_id, session.active_run_id, session.state)

    payload = _build_note_response_payload(prof.company_id, line_item_tag, session.state)
    payload["available_sheets"] = parsed.get("available_sheets", [])
    payload["selected_sheet"] = parsed.get("selected_sheet")
    payload["reasoning"] = parsed.get("reasoning", "")
    payload["token_usage"] = parsed.get("token_usage", {})
    return payload


@app.post("/api/step7/notes/{line_item_tag}/save")
async def save_step7_note(line_item_tag: str, req: SaveNoteDisclosureRequest):
    """Saves inbuilt Excel edits to the active Run and optionally updates the Company Profile format template."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    meta = _resolve_note_meta_for_company(company_id, line_item_tag, session.state)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown Step 7 Note tag '{line_item_tag}'.")
    if session.state and session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to edit Note values.")
    _assert_audit_version_editable()
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    rows, merges = _parse_grid_payload(req.rows, req.merges)
    company_code = prof.company_code or prof.company_id.upper()
    nomenclature = build_disclosure_nomenclature(company_code, meta["section_path"], meta["line_item_title"])

    existing_tpl = disclosure_manager.get_disclosure(prof.company_id, line_item_tag)
    existing_run = (session.state.note_disclosures or {}).get(line_item_tag) if session.state else None

    src_type = req.source_type or (existing_run or {}).get("source_type") or (existing_tpl.source_type if existing_tpl else "MANUAL")
    src_file = req.source_filename or (existing_run or {}).get("source_filename") or (existing_tpl.source_filename if existing_tpl else None)
    ext_method = req.extraction_method or (existing_run or {}).get("extraction_method") or (existing_tpl.extraction_method if existing_tpl else "MANUAL")

    has_tb_links = any(
        getattr(cell, "source_type", None) in ("CTB", "TTB", "RTB") and getattr(cell, "source_code", None)
        for r in rows for cell in r
    )
    if session.state is not None and has_tb_links:
        from fs_conso.core.note_tb_linker import hydrate_note_tb_links
        rows, _ = hydrate_note_tb_links(rows, session.state)
        rows = evaluate_grid_formulas(rows)

    if req.save_to_company_template or has_tb_links:
        tpl = NoteDisclosureTemplate(
            disclosure_id="",
            nomenclature=nomenclature,
            company_id=prof.company_id,
            company_code=company_code,
            statement_type=meta["statement_type"],
            section_path=meta["section_path"],
            line_item_tag=line_item_tag,
            line_item_title=meta["line_item_title"],
            note_number=meta["note_number"],
            col_widths=req.col_widths or ([220] + [130] * max(0, (len(rows[0]) - 1 if rows else 0))),
            rows=rows,
            merges=merges,
            total_cell_ref=req.total_cell_ref,
            source_type=src_type,
            source_filename=src_file,
            extraction_method=ext_method,
            copied_from=existing_tpl.copied_from if existing_tpl else None,
        )
        disclosure_manager.save_disclosure(prof.company_id, tpl, strip_numbers_in_template=True)

    if session.state:
        run_data = RunNoteDisclosureData(
            line_item_tag=line_item_tag,
            note_number=meta["note_number"],
            nomenclature=nomenclature,
            rows=rows,
            merges=merges,
            col_widths=req.col_widths or ([220] + [130] * max(0, (len(rows[0]) - 1 if rows else 0))),
            total_cell_ref=req.total_cell_ref,
            source_type=src_type,
            source_filename=src_file,
            extraction_method=ext_method,
        )
        session.state.note_disclosures[line_item_tag] = run_data.model_dump(mode="json")
        _sync_step7_to_active_draft(session.state)
        if session.active_run_id:
            run_manager.save_run_state(prof.company_id, session.active_run_id, session.state)

    return _build_note_response_payload(prof.company_id, line_item_tag, session.state)


@app.post("/api/step7/notes/copy-from-company")
async def copy_note_from_company(req: CopyNoteDisclosureRequest):
    """Clones a saved Note format from another company into the active company & target Note slot."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.source_company_id)
        assert_company_access(ctx, company_id)
    if session.state and session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to attach formats.")
    _assert_audit_version_editable()

    try:
        cloned_tpl = disclosure_manager.copy_disclosure(
            source_company_id=req.source_company_id,
            source_tag=req.source_tag,
            target_company_id=company_id,
            target_tag=req.target_tag,
            include_values=req.include_values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if session.state:
        run_data = RunNoteDisclosureData(
            line_item_tag=req.target_tag,
            note_number=cloned_tpl.note_number,
            nomenclature=cloned_tpl.nomenclature,
            rows=cloned_tpl.rows,
            merges=cloned_tpl.merges,
            col_widths=cloned_tpl.col_widths,
            total_cell_ref=cloned_tpl.total_cell_ref,
            source_type="COPIED",
            source_filename=cloned_tpl.source_filename,
            extraction_method=cloned_tpl.extraction_method,
        )
        session.state.note_disclosures[req.target_tag] = run_data.model_dump(mode="json")
        _sync_step7_to_active_draft(session.state)
        if session.active_run_id:
            run_manager.save_run_state(company_id, session.active_run_id, session.state)

    return _build_note_response_payload(company_id, req.target_tag, session.state)


def _prepare_single_note_export(
    target_company_id: str,
    line_item_tag: str,
    mode: str = "with_numbers",
    draft_payload: Optional[Dict[str, Any]] = None,
) -> Tuple[Path, str]:
    state_for_company = (
        session.state
        if (session.state and session.state.company_id.lower() == target_company_id.lower())
        else None
    )
    payload = _build_note_response_payload(target_company_id, line_item_tag, state_for_company)
    if draft_payload and isinstance(draft_payload.get("rows"), list) and draft_payload["rows"]:
        rows, merges = _parse_grid_payload(draft_payload["rows"], draft_payload.get("merges") or [])
        if state_for_company is not None:
            from fs_conso.core.note_tb_linker import hydrate_note_tb_links
            rows, _ = hydrate_note_tb_links(rows, state_for_company)
        rows = evaluate_grid_formulas(rows)
        payload["rows"] = [
            [c.model_dump(mode="json") if hasattr(c, "model_dump") else c for c in r]
            for r in rows
        ]
        payload["merges"] = [m.model_dump(mode="json") for m in merges]
        if draft_payload.get("col_widths"):
            payload["col_widths"] = draft_payload["col_widths"]
        if draft_payload.get("total_cell_ref") is not None:
            payload["total_cell_ref"] = draft_payload["total_cell_ref"]

    if not payload.get("rows"):
        raise HTTPException(status_code=404, detail="No format or data attached to this Note yet.")

    export_mode = "format_only" if str(mode or "").strip().lower() == "format_only" else "with_numbers"
    if export_mode == "format_only":
        from fs_conso.core.disclosure_manager import strip_numeric_data_cells
        parsed_rows = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in payload["rows"]]
        stripped_rows = strip_numeric_data_cells(parsed_rows)
        payload = dict(payload)
        payload["rows"] = [[c.model_dump(mode="json") for c in r] for r in stripped_rows]

    from fs_conso.excel.report_writer import ExcelReportWriter
    coa = _resolve_state_coa(state_for_company, target_company_id)
    hierarchy = load_entity_hierarchy_for_company(target_company_id)
    fx_table = load_fx_rates_for_company(target_company_id, state_for_company.period if state_for_company else None)
    prof = company_manager.get_company(target_company_id)
    logo_path = company_manager.get_logo_path(target_company_id)
    writer = ExcelReportWriter(
        coa,
        hierarchy,
        fx_table,
        company_name=prof.company_name if prof else None,
        logo_path=logo_path,
        rollup_total_placement=_resolve_rollup_placement(state_for_company, target_company_id),
    )

    safe_nomenclature = re.sub(r"[^A-Za-z0-9_.-]+", "_", payload["nomenclature"]).strip("_") or f"Note_{payload['note_number']}"
    suffix = "_Format_Only" if export_mode == "format_only" else "_With_Numbers"
    fname = f"{safe_nomenclature}{suffix}.xlsx"
    tmp_path = (config.outputs_dir / fname).resolve()
    if not tmp_path.is_relative_to(config.outputs_dir.resolve()):
        raise HTTPException(status_code=403, detail="Invalid export path.")

    writer.write_single_note_workbook(tmp_path, payload)
    return tmp_path, fname


@app.get("/api/step7/notes/{line_item_tag}/export-xlsx")
async def export_single_note_xlsx(
    line_item_tag: str,
    company_id: Optional[str] = None,
    mode: str = "with_numbers",
):
    """Downloads an individual Note disclosure schedule as a formatted .xlsx (with_numbers | format_only)."""
    target_company_id = company_id or session.active_company_id or (session.state.company_id if session.state else "company-p")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, target_company_id)
    tmp_path, fname = _prepare_single_note_export(target_company_id, line_item_tag, mode=mode)
    return FileResponse(
        path=str(tmp_path),
        filename=fname,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.post("/api/step7/notes/{line_item_tag}/export-xlsx")
async def export_single_note_xlsx_post(
    line_item_tag: str,
    payload: Dict[str, Any] = Body(default={}),
):
    """Downloads an individual Note disclosure (including unsaved editor edits) in 'with_numbers' or 'format_only' mode."""
    target_company_id = (
        payload.get("company_id")
        or session.active_company_id
        or (session.state.company_id if session.state else "company-p")
    )
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, target_company_id)
    mode = str(payload.get("mode") or "with_numbers")
    tmp_path, fname = _prepare_single_note_export(target_company_id, line_item_tag, mode=mode, draft_payload=payload)
    return FileResponse(
        path=str(tmp_path),
        filename=fname,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/api/step7/tb-lookup")
async def step7_tb_lookup(
    kind: str = "CTB",
    entity_code: Optional[str] = None,
    q: str = "",
):
    """Searches accounts in Consolidated TB (CTB), Translated TB (TTB), or Step 1 Raw TB (RTB) for Note cell linking."""
    if not session.state:
        return {"success": True, "kind": kind.upper(), "entities": [], "items": [], "denomination_factor": 1.0}
    from fs_conso.core.note_tb_linker import lookup_tb_accounts
    res = lookup_tb_accounts(session.state, tb_kind=kind, entity_code=entity_code, query=q)
    return {"success": True, **res}


@app.post("/api/step7/notes/{line_item_tag}/refresh-tb")
async def refresh_step7_note_tb_links(line_item_tag: str):
    """Re-hydrates TB-linked cells in a Note from the active run's Trial Balances."""
    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run loaded.")
    payload = _build_note_response_payload(company_id, line_item_tag, session.state)
    return payload


@app.get("/api/disclosures/catalog")
async def list_global_disclosures_catalog(exclude_company_id: Optional[str] = None):
    """Lists all saved disclosures across companies for cross-company reuse."""
    items = disclosure_manager.list_all_disclosures_catalog(exclude_company_id=exclude_company_id)
    ctx = get_current_auth_ctx_var()
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        items = [it for it in items if it.get("company_id") in allowed]
    return {"success": True, "disclosures": items, "note_catalog": FinancialStatementBuilder.get_note_catalog()}


@app.get("/api/companies/{company_id}/disclosures")
async def list_company_disclosures_endpoint(company_id: str):
    """Lists all saved Report Formats / Disclosures for a given Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    templates = disclosure_manager.list_company_disclosures(prof.company_id)
    coa = _resolve_company_coa(prof.company_id)
    return {
        "success": True,
        "company_id": prof.company_id,
        "company_code": prof.company_code,
        "company_name": prof.company_name,
        "disclosures": [
            {
                **t.model_dump(mode="json", exclude={"rows"}),
                "row_count": len(t.rows),
                "col_count": max((len(r) for r in t.rows), default=0),
            }
            for t in templates
        ],
        "note_catalog": FinancialStatementBuilder.build_coa_note_catalog(coa),
    }


@app.get("/api/companies/{company_id}/disclosures/{line_item_tag}")
async def get_company_disclosure_endpoint(company_id: str, line_item_tag: str):
    """Retrieves a specific saved Report Format template from a Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    tpl = disclosure_manager.get_disclosure(prof.company_id, line_item_tag)
    if not tpl:
        raise HTTPException(status_code=404, detail=f"Report format '{line_item_tag}' not found for '{prof.company_name}'.")
    return {"success": True, "disclosure": tpl.model_dump(mode="json")}


@app.post("/api/companies/{company_id}/disclosures/{line_item_tag}/ingest")
async def ingest_company_disclosure_endpoint(
    company_id: str,
    line_item_tag: str,
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    sheet_name: Optional[str] = Form(None),
    ingest_action: str = Form("replace"),
):
    """Uploads, appends, or replaces a reusable Report Format directly on a Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    meta = _resolve_note_meta_for_company(prof.company_id, line_item_tag, None)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown Step 7 Note tag '{line_item_tag}'.")

    file_pairs = await _collect_uploaded_file_pairs(file, files)
    if not file_pairs:
        raise HTTPException(status_code=400, detail="Please upload at least one file.")

    existing_rows = None
    existing_merges = None
    if (ingest_action or "replace").strip().lower() == "append":
        cur_tpl = disclosure_manager.get_disclosure(prof.company_id, line_item_tag)
        if cur_tpl and cur_tpl.rows:
            existing_rows = cur_tpl.rows
            existing_merges = cur_tpl.merges

    try:
        parsed = NoteIngestor.ingest_multiple_and_stitch(
            files=file_pairs,
            note_number=meta["note_number"],
            line_item_title=meta["line_item_title"],
            sheet_name=sheet_name,
            mode="format_only",
            ingest_action=ingest_action,
            existing_rows=existing_rows,
            existing_merges=existing_merges,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    company_code = prof.company_code or prof.company_id.upper()
    nomenclature = build_disclosure_nomenclature(company_code, meta["section_path"], meta["line_item_title"])
    tpl = NoteDisclosureTemplate(
        disclosure_id="",
        nomenclature=nomenclature,
        company_id=prof.company_id,
        company_code=company_code,
        statement_type=meta["statement_type"],
        section_path=meta["section_path"],
        line_item_tag=line_item_tag,
        line_item_title=meta["line_item_title"],
        note_number=meta["note_number"],
        col_widths=parsed["col_widths"],
        rows=parsed["rows"],
        merges=parsed["merges"],
        total_cell_ref=parsed["total_cell_ref"],
        source_type=parsed["source_type"],
        source_filename=parsed["source_filename"],
        extraction_method=parsed["extraction_method"],
    )
    saved = disclosure_manager.save_disclosure(prof.company_id, tpl, strip_numbers_in_template=True)
    return {"success": True, "disclosure": saved.model_dump(mode="json"), "reasoning": parsed.get("reasoning", "")}


@app.post("/api/companies/{company_id}/disclosures/{line_item_tag}/save")
async def save_company_disclosure_endpoint(company_id: str, line_item_tag: str, req: SaveNoteDisclosureRequest):
    """Saves template edits directly to a Company Profile Report Format."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    meta = _resolve_note_meta_for_company(prof.company_id, line_item_tag, None)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown Step 7 Note tag '{line_item_tag}'.")

    rows, merges = _parse_grid_payload(req.rows, req.merges)
    company_code = prof.company_code or prof.company_id.upper()
    nomenclature = build_disclosure_nomenclature(company_code, meta["section_path"], meta["line_item_title"])
    existing_tpl = disclosure_manager.get_disclosure(prof.company_id, line_item_tag)
    tpl = NoteDisclosureTemplate(
        disclosure_id="",
        nomenclature=nomenclature,
        company_id=prof.company_id,
        company_code=company_code,
        statement_type=meta["statement_type"],
        section_path=meta["section_path"],
        line_item_tag=line_item_tag,
        line_item_title=meta["line_item_title"],
        note_number=meta["note_number"],
        col_widths=req.col_widths or ([220] + [130] * max(0, (len(rows[0]) - 1 if rows else 0))),
        rows=rows,
        merges=merges,
        total_cell_ref=req.total_cell_ref,
        source_type=req.source_type or (existing_tpl.source_type if existing_tpl else "MANUAL"),
        source_filename=req.source_filename or (existing_tpl.source_filename if existing_tpl else None),
        extraction_method=req.extraction_method or (existing_tpl.extraction_method if existing_tpl else "MANUAL"),
        copied_from=existing_tpl.copied_from if existing_tpl else None,
    )
    saved = disclosure_manager.save_disclosure(prof.company_id, tpl, strip_numbers_in_template=True)
    return {"success": True, "disclosure": saved.model_dump(mode="json")}


@app.delete("/api/companies/{company_id}/disclosures/{line_item_tag}")
async def delete_company_disclosure_endpoint(company_id: str, line_item_tag: str):
    """Removes a saved Report Format from a Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    ok = disclosure_manager.delete_disclosure(company_id, line_item_tag)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Report format '{line_item_tag}' not found.")
    return {"success": True}


from fs_conso.web.multi_period_routes import router as multi_period_router
app.include_router(multi_period_router)

from fs_conso.web.dashboard_routes import router as dashboard_router
app.include_router(dashboard_router)

from fs_conso.web.copilot_routes import router as copilot_router
app.include_router(copilot_router)

from fs_conso.web.rbac_routes import router as rbac_router
app.include_router(rbac_router)


# ---------------------------------------------------------------------------
# Step 7 Cash Flow Statement & Non-TB Multi-Sheet Workbook Endpoints
# ---------------------------------------------------------------------------

class SaveCashFlowRequest(BaseModel):
    items: List[Dict[str, Any]] = Field(default_factory=list)
    opening_cash: Dict[str, Any] = Field(default_factory=dict)
    prior_run_id: Optional[str] = None


class EvaluatePeriodFormulaRequest(BaseModel):
    prior_run_id: Optional[str] = None
    formula: str = ""


class EvaluateCashFlowFormulaRequest(BaseModel):
    mode: str = "NON_TB"  # "NON_TB" | "SCHEDULE"
    workbook_id: Optional[str] = None
    sheet_name: Optional[str] = None
    schedule_tag: Optional[str] = None
    formula: str = ""
    source_denomination: Optional[str] = None


def _collect_note_grids_map(company_id: str, state: Optional[ConsolidationState]) -> Dict[str, List[List[DisclosureCell]]]:
    """Collects evaluated 2D cell grids for all Step 7 Notes (run data overrides company templates)."""
    from fs_conso.core.note_tb_linker import hydrate_note_tb_links
    grids: Dict[str, List[List[DisclosureCell]]] = {}
    for tpl in disclosure_manager.list_company_disclosures(company_id):
        if tpl.rows:
            cloned = [[c.model_copy(deep=True) for c in r] for r in tpl.rows]
            hyd, _ = hydrate_note_tb_links(cloned, state)
            grids[tpl.line_item_tag] = evaluate_grid_formulas(hyd)
    if state and state.note_disclosures:
        for tag, run_d in state.note_disclosures.items():
            if isinstance(run_d, dict) and run_d.get("rows"):
                parsed_rows = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
                hyd_r, _ = hydrate_note_tb_links(parsed_rows, state)
                grids[tag] = evaluate_grid_formulas(hyd_r)
    return grids


def _parse_workbooks_map(state: Optional[ConsolidationState]) -> Dict[str, NonTBWorkbook]:
    out: Dict[str, NonTBWorkbook] = {}
    if not state or not getattr(state, "non_tb_workbooks", None):
        return out
    for wid, raw_wb in state.non_tb_workbooks.items():
        try:
            out[wid] = NonTBWorkbook(**raw_wb) if isinstance(raw_wb, dict) else raw_wb
        except Exception:
            continue
    return out


def _template_uses_period_rules(cf_state: CashFlowStatementState) -> bool:
    for it in (cf_state.items or []):
        if (it.period_comparison or "CURRENT") != "CURRENT" or it.source_type in ("PERIOD_FORMULA", "PRIOR_CLOSING_CASH"):
            return True
    op = cf_state.opening_cash
    if op and ((op.period_comparison or "CURRENT") != "CURRENT" or op.source_type in ("PERIOD_FORMULA", "PRIOR_CLOSING_CASH")):
        return True
    return False


def _load_prior_baseline_data(
    company_id: str,
    prior_run_id: Optional[str],
) -> Dict[str, Any]:
    """Loads consolidated statements & Cash Flow closing state for a prior baseline run in the same company."""
    empty = {
        "prior_bs_data": None,
        "prior_pl_data": None,
        "prior_cf_state": None,
        "prior_socie_state": None,
        "prior_run_id": None,
        "prior_run_name": None,
        "prior_run_period": None,
        "prior_run_locked": False,
        "prior_bs_items": [],
        "prior_pl_items": [],
        "error": None,
    }
    pid = (prior_run_id or "").strip()
    if not pid:
        return empty

    rec = run_manager.get_run(pid, company_id)
    if not rec:
        empty["error"] = f"Prior baseline run '{pid}' not found."
        empty["prior_run_id"] = pid
        return empty

    if str(rec.get("company_id") or "").lower() != str(company_id or "").lower():
        empty["error"] = "Cross-company prior baseline access denied."
        empty["prior_run_id"] = pid
        return empty

    st_dict = rec.get("state") or {}
    raw_tb = st_dict.get("consolidated_tb")
    if not raw_tb:
        empty["error"] = f"Prior run '{rec.get('run_name', pid)}' has no Consolidated Trial Balance yet."
        empty["prior_run_id"] = pid
        empty["prior_run_name"] = rec.get("run_name")
        empty["prior_run_period"] = rec.get("run_date")
        empty["prior_run_locked"] = bool(rec.get("is_audit_locked") or st_dict.get("is_audit_locked"))
        return empty

    try:
        from fs_conso.core.aggregator import ConsolidatedTrialBalance
        conso_tb = ConsolidatedTrialBalance(**raw_tb) if isinstance(raw_tb, dict) else raw_tb
        p_cid = rec.get("company_id") or st_dict.get("company_id")
        p_coa = _resolve_company_coa(p_cid) if p_cid else None
        p_hier = load_entity_hierarchy_for_company(p_cid) if p_cid else None
        p_bs = FinancialStatementBuilder.build_balance_sheet(conso_tb, coa=p_coa, entity_hierarchy=p_hier)
        p_pl = FinancialStatementBuilder.build_profit_and_loss(conso_tb, coa=p_coa, entity_hierarchy=p_hier)
    except Exception as exc:
        empty["error"] = f"Unable to load statements from prior run '{pid}': {str(exc)}"
        empty["prior_run_id"] = pid
        return empty

    p_cf_raw = st_dict.get("cash_flow_statement") or {}
    p_cf_state: Optional[CashFlowStatementState] = None
    if p_cf_raw:
        try:
            p_cf_state = CashFlowStatementState(**p_cf_raw)
        except Exception:
            p_cf_state = None

    p_bs_items = _extract_live_statement_selector_items(p_bs)
    p_pl_items = _extract_live_statement_selector_items(p_pl)
    p_denom = normalize_denomination(st_dict.get("denomination") or rec.get("denomination") or "units")
    p_factor = get_denomination_factor(p_denom) or 1.0
    p_note_grids: Dict[str, List[List[DisclosureCell]]] = {}
    for tpl in disclosure_manager.list_company_disclosures(company_id):
        if tpl.rows:
            p_note_grids[tpl.line_item_tag] = evaluate_grid_formulas([[c.model_copy(deep=True) for c in r] for r in tpl.rows])
    for tag, run_d in (st_dict.get("note_disclosures") or {}).items():
        if isinstance(run_d, dict) and run_d.get("rows"):
            try:
                parsed_rows = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
                p_note_grids[tag] = evaluate_grid_formulas(parsed_rows)
            except Exception:
                continue

    return {
        "prior_bs_data": p_bs,
        "prior_pl_data": p_pl,
        "prior_cf_state": p_cf_state,
        "prior_socie_state": (
            EquityChangesState(**(st_dict.get("equity_changes_statement") or {}))
            if (st_dict.get("equity_changes_statement") or {}).get("initialized")
            else None
        ),
        "prior_note_grids": p_note_grids,
        "prior_run_factor": p_factor,
        "prior_run_id": rec.get("run_id", pid),
        "prior_run_name": rec.get("run_name", pid),
        "prior_run_period": rec.get("run_date") or st_dict.get("period") or "",
        "prior_run_locked": bool(rec.get("is_audit_locked") or st_dict.get("is_audit_locked")),
        "prior_bs_items": p_bs_items,
        "prior_pl_items": p_pl_items,
        "error": None,
    }


def _resolve_cfs_prior_baseline(
    state: Optional[ConsolidationState],
    company_id: str,
    exclude_run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolves strictly the baseline selected in the Cash Flow Statement tab (Prior Baseline Run)."""
    if not state or not company_id:
        return _load_prior_baseline_data(company_id, None)
    raw_cf = getattr(state, "cash_flow_statement", None) or {}
    cfs_prior_id: Optional[str] = None
    if isinstance(raw_cf, dict) and (raw_cf.get("initialized") or raw_cf.get("items") or "prior_run_id" in raw_cf):
        val = (raw_cf.get("prior_run_id") or "").strip()
        cfs_prior_id = val or None
    elif not getattr(state, "step7_baseline_explicit_none", False):
        tpl_state = cash_flow_template_manager.instantiate_run_state(company_id)
        if tpl_state:
            val = (tpl_state.prior_run_id or "").strip()
            cfs_prior_id = val or None
            if not cfs_prior_id and _template_uses_period_rules(tpl_state):
                locked_baselines = _list_company_baseline_runs(
                    company_id,
                    exclude_run_id=exclude_run_id,
                    include_non_sealed=False,
                )
                if locked_baselines:
                    cfs_prior_id = locked_baselines[0]["run_id"]
    return _load_prior_baseline_data(company_id, cfs_prior_id)


def resolve_active_step7_baseline(
    state: Optional[ConsolidationState],
    company_id: str,
    exclude_run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Automatically resolves the Step 7 Prior Baseline (Explicit None -> State -> CFS -> SOCIE -> latest Audit-Locked run)."""
    prior_id = None
    if state:
        if getattr(state, "step7_baseline_explicit_none", False):
            return _load_prior_baseline_data(company_id, None)
        if getattr(state, "step7_prior_run_id", None):
            prior_id = str(state.step7_prior_run_id).strip()
        if not prior_id:
            cf_raw = getattr(state, "cash_flow_statement", None) or {}
            if isinstance(cf_raw, dict) and cf_raw.get("prior_run_id"):
                prior_id = str(cf_raw.get("prior_run_id")).strip()
        if not prior_id:
            socie_raw = getattr(state, "equity_changes_statement", None) or {}
            if isinstance(socie_raw, dict) and socie_raw.get("prior_run_id"):
                prior_id = str(socie_raw.get("prior_run_id")).strip()
    if not prior_id:
        locked = _list_company_baseline_runs(
            company_id,
            exclude_run_id=exclude_run_id,
            include_non_sealed=False,
        )
        if locked:
            prior_id = locked[0]["run_id"]
    return _load_prior_baseline_data(company_id, prior_id)


def _apply_step7_baseline_sync(
    state: ConsolidationState,
    raw_prior_id: Optional[str],
    sync_cfs: bool = True,
) -> Optional[str]:
    """Syncs Step 7 baseline selection consistently across state, CFS, and SOCIE, honoring explicit '-- None --' clear."""
    if raw_prior_id is None:
        return getattr(state, "step7_prior_run_id", None)
    cleaned = str(raw_prior_id).strip()
    if cleaned in ("", "__NONE__"):
        if sync_cfs:
            state.step7_prior_run_id = None
            state.step7_baseline_explicit_none = True
            if isinstance(getattr(state, "cash_flow_statement", None), dict) and state.cash_flow_statement:
                state.cash_flow_statement["prior_run_id"] = None
                state.cash_flow_statement["prior_run_name"] = None
                state.cash_flow_statement["prior_run_period"] = None
        if isinstance(getattr(state, "equity_changes_statement", None), dict) and state.equity_changes_statement:
            state.equity_changes_statement["prior_run_id"] = None
            state.equity_changes_statement["prior_run_name"] = None
            state.equity_changes_statement["prior_run_period"] = None
        return None
    if sync_cfs:
        state.step7_prior_run_id = cleaned
        state.step7_baseline_explicit_none = False
    return cleaned


@app.get("/api/step7/baseline")
async def get_step7_baseline():
    """Returns active Step 7 Baseline metadata and candidate prior runs."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        return {"success": False, "prior_baseline": {"has_baseline": False}, "baseline_runs": []}
    ctx = resolve_active_step7_baseline(session.state, comp_id, exclude_run_id=session.active_run_id)
    return {
        "success": True,
        "prior_baseline": {
            "has_baseline": bool(ctx.get("prior_run_id")),
            "prior_run_id": ctx.get("prior_run_id"),
            "prior_run_name": ctx.get("prior_run_name"),
            "prior_run_period": ctx.get("prior_run_period"),
            "prior_run_locked": bool(ctx.get("prior_run_locked", False)),
            "explicit_none": bool(getattr(session.state, "step7_baseline_explicit_none", False)) if session.state else False,
        },
        "baseline_runs": _list_company_baseline_runs(
            comp_id,
            exclude_run_id=session.active_run_id,
            include_non_sealed=True,
        ),
    }


@app.post("/api/step7/baseline")
async def set_step7_baseline(payload: Dict[str, Any] = Body(...)):
    """Explicitly sets or clears the Step 7 Prior Baseline run across BS, PL, CFS, SOCIE, and Disclosures."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    _assert_audit_version_editable()
    raw_id = payload.get("prior_run_id")
    if payload.get("explicit_none") or raw_id is None or raw_id == "":
        raw_id = "__NONE__"
    sel_id = _apply_step7_baseline_sync(session.state, str(raw_id))
    prior_ctx = _load_prior_baseline_data(session.state.company_id, sel_id)
    if sel_id and prior_ctx.get("error"):
        raise HTTPException(status_code=400, detail=prior_ctx["error"])
    # Sync baseline onto initialized CFS / SOCIE states if present
    for attr in ("cash_flow_statement", "equity_changes_statement"):
        st_d = getattr(session.state, attr, None)
        if isinstance(st_d, dict) and st_d:
            st_d["prior_run_id"] = prior_ctx.get("prior_run_id")
            st_d["prior_run_name"] = prior_ctx.get("prior_run_name")
            st_d["prior_run_period"] = prior_ctx.get("prior_run_period")
            st_d["prior_run_locked"] = bool(prior_ctx.get("prior_run_locked", False))
    _sync_step7_to_active_draft(session.state)
    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)
    return {
        "success": True,
        "prior_baseline": {
            "has_baseline": bool(prior_ctx.get("prior_run_id")),
            "prior_run_id": prior_ctx.get("prior_run_id"),
            "prior_run_name": prior_ctx.get("prior_run_name"),
            "prior_run_period": prior_ctx.get("prior_run_period"),
            "prior_run_locked": bool(prior_ctx.get("prior_run_locked", False)),
            "explicit_none": bool(session.state.step7_baseline_explicit_none),
        },
    }


def _extract_live_statement_selector_items(stmt_data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not stmt_data:
        return []
    return [
        {
            "tag": r["tag"],
            "title": r["title"],
            "note": r.get("note") or "",
            "is_total": bool(r.get("is_total")),
            "value": float((r.get("values") or {}).get("consolidated_net", 0.0)),
        }
        for r in (stmt_data.get("rows") or [])
        if r.get("tag") and (not r.get("is_header") or r.get("is_total"))
    ]


def _ensure_cash_flow_initialized(state: Optional[ConsolidationState], persist: bool = True) -> bool:
    """Auto-instantiates the company's saved Cash Flow format into an uninitialized non-finalized run.

    When the saved template contains period-over-period rules, auto-selects the latest Audit-Locked run.
    Returns True if a template was newly instantiated during this call.
    """
    if not state:
        return False
    raw_cf = getattr(state, "cash_flow_statement", None) or {}
    if raw_cf.get("initialized") or raw_cf.get("items"):
        return False
    if getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False):
        return False

    tpl_state = cash_flow_template_manager.instantiate_run_state(state.company_id)
    if not tpl_state:
        return False

    if not tpl_state.prior_run_id and _template_uses_period_rules(tpl_state):
        locked_baselines = _list_company_baseline_runs(
            state.company_id,
            exclude_run_id=session.active_run_id,
            include_non_sealed=False,
        )
        if locked_baselines:
            tpl_state.prior_run_id = locked_baselines[0]["run_id"]
            tpl_state.prior_run_name = locked_baselines[0]["run_name"]
            tpl_state.prior_run_period = locked_baselines[0]["run_date"]
            tpl_state.prior_run_locked = True

    state.cash_flow_statement = tpl_state.model_dump(mode="json")
    if persist and session.active_run_id:
        run_manager.save_run_state(state.company_id, session.active_run_id, state)
    return True


def _resolve_cash_flow_for_export(state: ConsolidationState) -> Dict[str, Any]:
    """Resolves Cash Flow state (auto-hydrating company template & prior baseline if present) for Excel export."""
    bs_data, pl_data = _build_statements_for_state(state)
    workbooks = _parse_workbooks_map(state)
    note_grids = _collect_note_grids_map(state.company_id, state)
    run_denom = getattr(state, "denomination", "units") or "units"

    raw_cf = getattr(state, "cash_flow_statement", None) or {}
    if not raw_cf.get("initialized") and not raw_cf.get("items"):
        tpl_state = cash_flow_template_manager.instantiate_run_state(state.company_id)
        cf_state = tpl_state or CashFlowStatementState()
        if not cf_state.prior_run_id and _template_uses_period_rules(cf_state):
            locked_baselines = _list_company_baseline_runs(state.company_id, include_non_sealed=False)
            if locked_baselines:
                cf_state.prior_run_id = locked_baselines[0]["run_id"]
    else:
        cf_state = CashFlowStatementState(**raw_cf)

    prior_ctx = _load_prior_baseline_data(state.company_id, cf_state.prior_run_id)
    if prior_ctx["prior_run_id"]:
        cf_state.prior_run_name = prior_ctx["prior_run_name"]
        cf_state.prior_run_period = prior_ctx["prior_run_period"]
        cf_state.prior_run_locked = prior_ctx["prior_run_locked"]

    computed = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=bs_data,
        pl_data=pl_data,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cash_flow_state=prior_ctx["prior_cf_state"],
    )
    return computed.model_dump(mode="json")


def _extract_coa_selector_items(coa_stmt: Dict[str, Any], stmt_type: str) -> List[Dict[str, Any]]:
    """Extracts selectable BS/P&L items from COA-derived format rows for Format Preview Cash Flow linking."""
    items: List[Dict[str, Any]] = []
    seen_tags = set()
    for r in (coa_stmt.get("rows") or []):
        tag = r.get("tag")
        if not tag or (r.get("is_header") and not r.get("is_total")):
            continue
        if tag in seen_tags:
            continue
        seen_tags.add(tag)
        items.append({
            "tag": tag,
            "title": r["title"],
            "note": r.get("note") or "",
            "is_total": bool(r.get("is_total")),
            "value": 0.0,
        })
    if stmt_type == "PL":
        for extra_tag, extra_title in (("PBT", "Profit Before Tax (PBT)"), ("PAT", "Profit for the Period (PAT)")):
            if extra_tag not in seen_tags:
                items.append({"tag": extra_tag, "title": extra_title, "note": "", "is_total": True, "value": 0.0})
    return items


def _build_cash_flow_payload(
    state: Optional[ConsolidationState],
    auto_hydrated_now: bool = False,
    auto_saved_company_template: bool = False,
) -> Dict[str, Any]:
    comp_id = (state.company_id if state else None) or session.active_company_id
    if not state and not comp_id:
        return {
            "success": False,
            "message": "No active company or run selected.",
        }

    is_preview = not (state and state.consolidated_tb)
    if not is_preview:
        bs_data, pl_data = _build_statements_for_state(state)
        bs_items = _extract_live_statement_selector_items(bs_data)
        pl_items = _extract_live_statement_selector_items(pl_data)
    else:
        bs_data = None
        pl_data = None
        coa = _resolve_company_coa(comp_id)
        coa_formats = FinancialStatementBuilder.build_coa_statement_formats(coa)
        bs_items = _extract_coa_selector_items(coa_formats["balance_sheet"], "BS")
        pl_items = _extract_coa_selector_items(coa_formats["profit_and_loss"], "PL")

    workbooks = _parse_workbooks_map(state)
    note_grids = _collect_note_grids_map(comp_id, state)

    raw_cf = (getattr(state, "cash_flow_statement", None) or {}) if state else {}
    if raw_cf:
        cf_state = CashFlowStatementState(**raw_cf)
    elif not state:
        cf_state = cash_flow_template_manager.instantiate_run_state(comp_id) or CashFlowStatementState()
    else:
        cf_state = CashFlowStatementState()

    prior_ctx = _load_prior_baseline_data(comp_id, cf_state.prior_run_id)
    if prior_ctx["prior_run_id"]:
        cf_state.prior_run_name = prior_ctx["prior_run_name"]
        cf_state.prior_run_period = prior_ctx["prior_run_period"]
        cf_state.prior_run_locked = prior_ctx["prior_run_locked"]

    run_denom = (getattr(state, "denomination", "units") if state else "units") or "units"
    computed_cf = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=bs_data,
        pl_data=pl_data,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cash_flow_state=prior_ctx["prior_cf_state"],
    )
    company_tpl = cash_flow_template_manager.get_template(comp_id)
    baseline_runs = _list_company_baseline_runs(
        comp_id,
        exclude_run_id=session.active_run_id,
        include_non_sealed=True,
    )

    wb_summaries = [
        {
            "workbook_id": wb.workbook_id,
            "filename": wb.filename,
            "uploaded_at": wb.uploaded_at,
            "sheet_names": wb.sheet_names,
        }
        for wb in workbooks.values()
    ]

    return {
        "success": True,
        "is_format_preview": is_preview,
        "cash_flow": computed_cf.model_dump(mode="json"),
        "bs_items": bs_items,
        "pl_items": pl_items,
        "prior_bs_items": prior_ctx["prior_bs_items"],
        "prior_pl_items": prior_ctx["prior_pl_items"],
        "prior_run_error": prior_ctx["error"],
        "baseline_runs": baseline_runs,
        "workbooks": wb_summaries,
        "run_denomination": normalize_denomination(run_denom),
        "is_finalized": bool(getattr(state, "is_finalized", False)) if state else False,
        "is_audit_locked": bool(getattr(state, "is_audit_locked", False)) if state else False,
        "audit_locked_by": getattr(state, "audit_locked_by", None) if state else None,
        "audit_locked_at": getattr(state, "audit_locked_at", None) if state else None,
        "audit_lock_comment": getattr(state, "audit_lock_comment", None) if state else None,
        "comment_count": len(getattr(state, "audit_comments", []) or []) if state else 0,
        "has_company_template": company_tpl is not None,
        "company_template_updated_at": company_tpl.updated_at if company_tpl else None,
        "auto_hydrated_now": auto_hydrated_now,
        "auto_saved_company_template": auto_saved_company_template,
    }


@app.get("/api/step7/cash-flow")
async def get_step7_cash_flow():
    """Returns the evaluated Step 7 Cash Flow Statement, auto-loading company format on fresh runs."""
    hydrated = _ensure_cash_flow_initialized(session.state, persist=True)
    return _build_cash_flow_payload(session.state, auto_hydrated_now=hydrated)


@app.put("/api/step7/cash-flow")
async def save_step7_cash_flow(req: SaveCashFlowRequest):
    """Persists Cash Flow Statement line hierarchy, source links, drag-and-drop order, and opening cash."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed. Branch as New Revision to edit Cash Flow.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to edit Cash Flow.")
    if _is_active_audit_version_frozen(session.state):
        raise HTTPException(status_code=403, detail="Viewing a frozen audit version. Switch to the active Draft version or start a new Post-Audit version to edit Cash Flow.")

    items: List[CashFlowLineItem] = []
    for idx, raw_it in enumerate(req.items):
        d = dict(raw_it)
        d.setdefault("order", idx)
        items.append(CashFlowLineItem(**d))

    prev_cf = getattr(session.state, "cash_flow_statement", None) or {}
    if req.prior_run_id is not None:
        selected_prior_id = _apply_step7_baseline_sync(session.state, req.prior_run_id)
    elif getattr(session.state, "step7_baseline_explicit_none", False):
        selected_prior_id = None
    else:
        selected_prior_id = prev_cf.get("prior_run_id") or getattr(session.state, "step7_prior_run_id", None)
    prior_ctx = _load_prior_baseline_data(session.state.company_id, selected_prior_id)
    if selected_prior_id and prior_ctx["error"]:
        raise HTTPException(status_code=400, detail=prior_ctx["error"])

    opening_cfg = CashFlowOpeningConfig(**(req.opening_cash or {}))
    cf_state = CashFlowStatementState(
        items=items,
        opening_cash=opening_cfg,
        prior_run_id=prior_ctx["prior_run_id"],
        prior_run_name=prior_ctx["prior_run_name"],
        prior_run_period=prior_ctx["prior_run_period"],
        prior_run_locked=prior_ctx["prior_run_locked"],
        initialized=True,
        loaded_from_template=bool(prev_cf.get("loaded_from_template", False)),
        updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )

    bs_data, pl_data = _build_statements_for_state(session.state)
    workbooks = _parse_workbooks_map(session.state)
    note_grids = _collect_note_grids_map(session.state.company_id, session.state)
    run_denom = getattr(session.state, "denomination", "units") or "units"

    computed_cf = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=bs_data,
        pl_data=pl_data,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cash_flow_state=prior_ctx["prior_cf_state"],
    )
    session.state.cash_flow_statement = computed_cf.model_dump(mode="json")
    _av = str(getattr(session.state, "active_audit_version", 0))
    if getattr(session.state, "audit_versions", None) and _av in session.state.audit_versions and session.state.audit_versions[_av].status == "DRAFT":
        session.state.audit_versions[_av].cash_flow_statement = copy.deepcopy(session.state.cash_flow_statement)

    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)

    # First-Time Auto-Save: if company has no Cash Flow template yet and items exist, save initial blueprint
    auto_saved_tpl = False
    if len(computed_cf.items) > 0 and cash_flow_template_manager.get_template(session.state.company_id) is None:
        try:
            if company_manager.get_company(session.state.company_id):
                cash_flow_template_manager.save_template(
                    company_id=session.state.company_id,
                    cf_state=computed_cf,
                    source_run_id=session.active_run_id,
                )
                auto_saved_tpl = True
        except Exception:
            auto_saved_tpl = False

    return _build_cash_flow_payload(session.state, auto_saved_company_template=auto_saved_tpl)


@app.post("/api/step7/cash-flow/evaluate-period-formula")
async def evaluate_step7_period_formula(req: EvaluatePeriodFormulaRequest):
    """Safely evaluates a cross-period arithmetic formula against the active run and selected Prior Baseline run."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company or run selected.")

    cur_bs, cur_pl = _build_statements_for_state(session.state)

    if cur_bs is None and cur_pl is None:
        return {"success": False, "is_preview": True, "error": "Formula syntax looks ready; numeric evaluation will run once consolidated statements are generated."}

    prior_ctx = _load_prior_baseline_data(comp_id, req.prior_run_id)
    if req.prior_run_id and prior_ctx["error"]:
        return {"success": False, "error": prior_ctx["error"]}

    val, err = evaluate_cross_period_formula(
        expr=req.formula,
        cur_bs=cur_bs,
        cur_pl=cur_pl,
        prev_bs=prior_ctx["prior_bs_data"],
        prev_pl=prior_ctx["prior_pl_data"],
    )
    if err or val is None:
        return {"success": False, "error": err or "Invalid period formula."}

    run_denom = normalize_denomination(getattr(session.state, "denomination", "units") if session.state else "units")
    run_factor = get_denomination_factor(run_denom)
    display_val = round(val / run_factor, 2) if run_factor else val
    return {
        "success": True,
        "base_value": round(val, 2),
        "display_value": display_val,
        "run_denomination": run_denom,
    }


@app.post("/api/step7/cash-flow/template/save")
async def save_company_cash_flow_template():
    """Explicitly saves/updates the Company Profile's master Cash Flow format from the active run."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    raw_cf = getattr(session.state, "cash_flow_statement", None) or {}
    cf_state = CashFlowStatementState(**raw_cf) if raw_cf else CashFlowStatementState()
    if not cf_state.items:
        raise HTTPException(status_code=400, detail="Add at least one Cash Flow line item before saving as the Company Format.")

    tpl = cash_flow_template_manager.save_template(
        company_id=session.state.company_id,
        cf_state=cf_state,
        source_run_id=session.active_run_id,
    )
    return {
        "success": True,
        "company_id": tpl.company_id,
        "item_count": len(tpl.items),
        "updated_at": tpl.updated_at,
    }


@app.post("/api/step7/cash-flow/template/reload")
async def reload_company_cash_flow_template():
    """Reloads the Company Profile's saved Cash Flow format into the active run with this run's figures."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to reload the format.")
    _assert_audit_version_editable()

    tpl_state = cash_flow_template_manager.instantiate_run_state(session.state.company_id)
    if not tpl_state:
        raise HTTPException(status_code=404, detail="No saved Cash Flow format found for this Company Profile.")

    session.state.cash_flow_statement = tpl_state.model_dump(mode="json")
    _sync_step7_to_active_draft(session.state)
    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)

    return _build_cash_flow_payload(session.state, auto_hydrated_now=True)


def _resolve_company_coa(company_id: str):
    prof = company_manager.get_company(company_id)
    if prof and prof.group_coa and prof.group_coa.items:
        return prof.group_coa
    return load_coa_for_company(company_id)


def _build_company_statement_formats_payload(company_id: str) -> Dict[str, Any]:
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    coa = _resolve_company_coa(prof.company_id)
    placement = getattr(prof, "rollup_total_placement", "bottom") or "bottom"
    coa_formats = FinancialStatementBuilder.build_coa_statement_formats(coa, rollup_total_placement=placement)
    bs_items = _extract_coa_selector_items(coa_formats["balance_sheet"], "BS")
    pl_items = _extract_coa_selector_items(coa_formats["profit_and_loss"], "PL")

    tpl = cash_flow_template_manager.get_template(prof.company_id)
    cf_state = (
        CashFlowStatementState(
            items=[it.model_copy(deep=True) for it in tpl.items],
            opening_cash=tpl.opening_cash.model_copy(deep=True),
            initialized=True,
            loaded_from_template=True,
            updated_at=tpl.updated_at,
        )
        if tpl
        else CashFlowStatementState(initialized=True)
    )
    note_grids = _collect_note_grids_map(prof.company_id, None)
    computed_cf = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=None,
        pl_data=None,
        workbooks={},
        note_grids=note_grids,
        run_denomination="units",
    )

    notes_status = {}
    saved_discs = {d.line_item_tag: d for d in disclosure_manager.list_company_disclosures(prof.company_id)}
    for meta in FinancialStatementBuilder.get_note_catalog():
        tag = meta["line_item_tag"]
        d = saved_discs.get(tag)
        notes_status[tag] = {
            "line_item_tag": tag,
            "note_number": meta["note_number"],
            "line_item_title": meta["line_item_title"],
            "status": "TEMPLATE_ATTACHED" if (d and d.rows) else "UNCONFIGURED",
        }

    socie_tpl = equity_changes_template_manager.get_template(prof.company_id)
    socie_state = (
        EquityChangesState(
            part_a=socie_tpl.part_a.model_copy(deep=True),
            part_b=socie_tpl.part_b.model_copy(deep=True),
            checks=[c.model_copy(deep=True) for c in (socie_tpl.checks or [])],
            initialized=True,
            loaded_from_template=True,
            updated_at=socie_tpl.updated_at,
        )
        if socie_tpl
        else EquityChangesState(initialized=True)
    )
    computed_socie = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=None,
        pl_data=None,
        cf_state=None,
        workbooks={},
        note_grids=note_grids,
        run_denomination="units",
    )

    return {
        "success": True,
        "company_id": prof.company_id,
        "company_code": (prof.company_code or prof.company_id.upper()).strip(),
        "company_name": prof.company_name,
        "reporting_currency": prof.reporting_currency,
        "rollup_total_placement": placement,
        "has_coa": coa_formats["has_coa"],
        "balance_sheet": coa_formats["balance_sheet"],
        "profit_and_loss": coa_formats["profit_and_loss"],
        "cash_flow": computed_cf.model_dump(mode="json"),
        "equity_changes": computed_socie.model_dump(mode="json"),
        "bs_items": bs_items,
        "pl_items": pl_items,
        "notes_status": notes_status,
        "has_cash_flow_template": tpl is not None,
        "cash_flow_updated_at": tpl.updated_at if tpl else None,
        "has_socie_template": socie_tpl is not None,
        "socie_updated_at": socie_tpl.updated_at if socie_tpl else None,
    }


@app.get("/api/companies/{company_id}/statement-formats")
async def get_company_statement_formats(company_id: str):
    """Returns COA-derived BS & P&L formats and the saved Cash Flow format for a Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    return _build_company_statement_formats_payload(company_id)


@app.put("/api/companies/{company_id}/statement-formats/rollup-placement")
async def update_company_rollup_placement(company_id: str, payload: Dict[str, Any] = Body(...)):
    """Updates a company's statement rollup total placement ('bottom' | 'top_inline') for newly created runs & preview."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    val = str(payload.get("rollup_total_placement") or "bottom").strip().lower()
    if val not in ("bottom", "top_inline"):
        raise HTTPException(status_code=400, detail="rollup_total_placement must be 'bottom' or 'top_inline'.")
    prof.rollup_total_placement = val
    company_manager.save_company(prof)
    return _build_company_statement_formats_payload(prof.company_id)


@app.put("/api/companies/{company_id}/statement-formats/cash-flow")
async def save_company_statement_formats_cash_flow(company_id: str, req: SaveCashFlowRequest):
    """Saves/updates the Company Profile's reusable Cash Flow format directly from Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    items: List[CashFlowLineItem] = []
    for idx, raw_it in enumerate(req.items):
        d = dict(raw_it)
        d.setdefault("order", idx)
        items.append(CashFlowLineItem(**d))

    opening_cfg = CashFlowOpeningConfig(**(req.opening_cash or {}))
    cf_state = CashFlowStatementState(
        items=items,
        opening_cash=opening_cfg,
        initialized=True,
        updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    computed_cf = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=None,
        pl_data=None,
        workbooks={},
        note_grids={},
        run_denomination="units",
    )
    cash_flow_template_manager.save_template(
        company_id=prof.company_id,
        cf_state=computed_cf,
        source_run_id=None,
    )
    return _build_company_statement_formats_payload(prof.company_id)


@app.delete("/api/companies/{company_id}/cash-flow-template")
async def delete_company_cash_flow_template(company_id: str):
    """Deletes a Company Profile's saved Cash Flow format template."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    ok = cash_flow_template_manager.delete_template(company_id)
    if not ok:
        raise HTTPException(status_code=404, detail="No saved Cash Flow format found for this company.")
    return {"success": True}


@app.post("/api/step7/cash-flow/non-tb/upload")
async def upload_cash_flow_non_tb_workbook(
    file: UploadFile = File(...),
    line_title: str = Form(""),
    section: str = Form("CFO"),
    hint_sheet: str = Form(""),
    hint_formula: str = Form(""),
):
    """Parses all sheets of an uploaded Non-TB Excel/CSV workbook and deploys Gemini AI (plus optional template hints) to pre-populate Sheet, Cell, and Denomination."""
    if not session.state:
        raise HTTPException(status_code=400, detail="Start or select a consolidation run before uploading a Non-TB workbook.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to upload Non-TB workbooks.")
    _assert_audit_version_editable()

    raw_bytes = await file.read()
    try:
        workbook = parse_non_tb_workbook(raw_bytes, file.filename or "non_tb.xlsx")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to parse Non-TB workbook: {sanitize_error_message(str(exc))}")

    run_denom = getattr(session.state, "denomination", "units") or "units"

    # Check if template hint (sheet + formula) resolves cleanly on the new run's uploaded workbook
    template_hint_matched = False
    matched_sheet = None
    if hint_sheet.strip() and hint_formula.strip():
        sheet_grids = {s: sh.rows for s, sh in workbook.sheets.items()}
        for sname in workbook.sheet_names:
            if sname.strip().lower() == hint_sheet.strip().lower():
                matched_sheet = sname
                break
        if matched_sheet:
            val, err = evaluate_workbook_expression(sheet_grids, hint_formula.strip(), default_sheet=matched_sheet)
            if err is None and val is not None:
                template_hint_matched = True

    ai_suggestion, token_usage, latency_ms = analyze_non_tb_with_gemini(
        workbook=workbook,
        line_title=line_title,
        section=section,
        default_denomination=run_denom,
    )

    session.state.non_tb_workbooks[workbook.workbook_id] = workbook.model_dump(mode="json")

    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    session.state.agent_traces.append(AgentNodeTrace(
        node_id="cash_flow_non_tb_analyzer",
        agent_role="CashFlowNonTBAnalyzerAgent",
        status="SUCCESS" if (ai_suggestion.ai_available or template_hint_matched) else "WARNING",
        start_time=now_ts,
        end_time=now_ts,
        execution_time_ms=latency_ms,
        input_summary={"filename": workbook.filename, "sheets": workbook.sheet_names, "line_title": line_title},
        output_summary={
            "sheet_name": matched_sheet if template_hint_matched else ai_suggestion.sheet_name,
            "cell_formula": hint_formula.strip() if template_hint_matched else ai_suggestion.cell_formula,
            "denomination": ai_suggestion.denomination,
            "template_hint_matched": template_hint_matched,
            "confidence": ai_suggestion.confidence,
        },
        decisions_count=1,
        token_usage=token_usage,
        state_mutations=["non_tb_workbooks"],
        details=ai_suggestion.reasoning,
    ))
    if session.state.token_usage:
        session.state.token_usage["prompt_tokens"] = session.state.token_usage.get("prompt_tokens", 0) + token_usage.get("prompt_tokens", 0)
        session.state.token_usage["completion_tokens"] = session.state.token_usage.get("completion_tokens", 0) + token_usage.get("completion_tokens", 0)
        session.state.token_usage["total_tokens"] = session.state.token_usage.get("total_tokens", 0) + token_usage.get("total_tokens", 0)

    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)

    return {
        "success": True,
        "workbook": workbook.model_dump(mode="json"),
        "ai_suggestion": ai_suggestion.model_dump(mode="json"),
        "template_hint_matched": template_hint_matched,
        "matched_sheet": matched_sheet,
        "matched_formula": hint_formula.strip() if template_hint_matched else None,
        "token_usage": token_usage,
        "latency_ms": latency_ms,
    }


@app.get("/api/step7/cash-flow/non-tb/{workbook_id}")
async def get_cash_flow_non_tb_workbook(workbook_id: str):
    """Returns a cached Non-TB multi-sheet workbook for the interactive grid picker modal."""
    if not session.state:
        raise HTTPException(status_code=404, detail="No active run.")
    workbooks = _parse_workbooks_map(session.state)
    wb = workbooks.get(workbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail=f"Non-TB workbook '{workbook_id}' not found in this run.")
    return {"success": True, "workbook": wb.model_dump(mode="json")}


@app.post("/api/step7/cash-flow/evaluate-formula")
async def evaluate_cash_flow_formula(req: EvaluateCashFlowFormulaRequest):
    """Evaluates an intra-sheet or cross-sheet arithmetic formula for Non-TB or Step 7 Schedule picking."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run.")

    run_denom = normalize_denomination(getattr(session.state, "denomination", "units") or "units")
    src_denom = normalize_denomination(req.source_denomination or run_denom)
    run_factor = get_denomination_factor(run_denom)
    src_factor = get_denomination_factor(src_denom)

    mode = (req.mode or "NON_TB").strip().upper()
    if mode == "SCHEDULE":
        if not req.schedule_tag:
            return {"success": False, "error": "Select a Step 7 Schedule note first."}
        note_grids = _collect_note_grids_map(session.state.company_id, session.state)
        rows = note_grids.get(req.schedule_tag)
        if not rows:
            return {"success": False, "error": f"No saved grid available for Schedule '{req.schedule_tag}'."}
        raw_val, err = evaluate_workbook_expression({req.schedule_tag: rows}, req.formula, default_sheet=req.schedule_tag)
    else:
        if not req.workbook_id:
            return {"success": False, "error": "Upload or select a Non-TB Excel workbook first."}
        workbooks = _parse_workbooks_map(session.state)
        wb = workbooks.get(req.workbook_id)
        if not wb:
            return {"success": False, "error": "Uploaded Non-TB workbook not found."}
        sheet_grids = {s: sh.rows for s, sh in wb.sheets.items()}
        raw_val, err = evaluate_workbook_expression(sheet_grids, req.formula, default_sheet=req.sheet_name)

    if err or raw_val is None:
        return {"success": False, "error": err or "Invalid formula."}

    base_val = round(raw_val * src_factor, 2)
    display_val = round(base_val / run_factor, 2) if run_factor else base_val
    return {
        "success": True,
        "raw_value": round(raw_val, 4),
        "base_value": base_val,
        "display_value": display_val,
        "source_denomination": src_denom,
        "run_denomination": run_denom,
    }


# ---------------------------------------------------------------------------
# Step 7 Consolidated Statement of Changes in Equity (SOCIE) & Checks Endpoints
# ---------------------------------------------------------------------------

_socie_upload_cache: Dict[str, Dict[str, Any]] = {}


def _normalize_socie_part_id(part_id: str) -> SociePartId:
    p = (part_id or "").strip().upper()
    if p in ("PART_A", "EQUITY_CAPITAL", "A"):
        return "PART_A"
    if p in ("PART_B", "OTHER_EQUITY", "B"):
        return "PART_B"
    raise HTTPException(status_code=400, detail=f"Invalid SOCIE part '{part_id}'. Expected PART_A or PART_B.")


def _parse_socie_grid_payload(rows_raw: List[List[Dict[str, Any]]], merges_raw: List[Dict[str, int]]):
    from fs_conso.core.note_ingestor import _looks_like_year_or_header_number, _parse_numeric_string

    rows: List[List[SocieCell]] = []
    for r in (rows_raw or [])[:250]:
        row_cells: List[SocieCell] = []
        for c in (r or [])[:35]:
            val = c.get("value")
            is_hdr = bool(c.get("is_header", False))
            is_tot = bool(c.get("is_total", False))
            is_bold = bool(c.get("bold", False))
            align = c.get("align") if c.get("align") in ("left", "center", "right") else "left"
            nfmt = c.get("number_format") or "#,##0.00"
            raw_link = c.get("link")
            parsed_link: Optional[SocieCellLink] = None
            if isinstance(raw_link, dict) and raw_link.get("source_type"):
                try:
                    parsed_link = SocieCellLink(**raw_link)
                except Exception:
                    parsed_link = None

            if isinstance(val, str):
                s = val.strip()
                if s == "" and parsed_link is None:
                    row_cells.append(SocieCell(
                        value=None, data_type="blank",
                        is_header=is_hdr, is_total=is_tot, bold=is_bold, align=align,
                    ))
                    continue
                if s.startswith("=") or parsed_link is not None:
                    if s.startswith("=") and not is_safe_socie_formula(s):
                        row_cells.append(SocieCell(
                            value=f"'{s}", data_type="text",
                            is_header=is_hdr, is_total=is_tot, bold=is_bold, align="left",
                        ))
                    else:
                        row_cells.append(SocieCell(
                            value=s or None, data_type="formula", number_format=nfmt,
                            is_header=is_hdr, is_total=is_tot, bold=is_bold, align="right",
                            link=parsed_link,
                        ))
                    continue
                num = None if (is_hdr or _looks_like_year_or_header_number(s)) else _parse_numeric_string(s)
                if num is not None:
                    row_cells.append(SocieCell(
                        value=num, computed_value=num, data_type="number", number_format=nfmt,
                        is_header=is_hdr, is_total=is_tot, bold=is_bold, align="right",
                    ))
                else:
                    row_cells.append(SocieCell(
                        value=s, data_type="text",
                        is_header=is_hdr, is_total=is_tot, bold=is_bold, align=align,
                    ))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                row_cells.append(SocieCell(
                    value=float(val), computed_value=float(val), data_type="number", number_format=nfmt,
                    is_header=is_hdr, is_total=is_tot, bold=is_bold, align="right",
                    link=parsed_link,
                ))
            else:
                row_cells.append(SocieCell(
                    value=None, data_type="formula" if parsed_link else "blank",
                    is_header=is_hdr, is_total=is_tot, bold=is_bold,
                    align="right" if parsed_link else align,
                    link=parsed_link,
                ))
        rows.append(row_cells)

    merges: List[MergedRange] = []
    max_r = max(len(rows) - 1, 0)
    max_c = max(max((len(r) for r in rows), default=1) - 1, 0)
    for m in (merges_raw or []):
        try:
            sr = max(0, int(m["start_row"]))
            sc = max(0, int(m["start_col"]))
            er = min(max_r, int(m["end_row"]))
            ec = min(max_c, int(m["end_col"]))
            if (er > sr or ec > sc) and sr <= er and sc <= ec:
                merges.append(MergedRange(start_row=sr, start_col=sc, end_row=er, end_col=ec))
        except Exception:
            continue
    return rows, merges


def _socie_template_uses_period_rules(socie_state: EquityChangesState) -> bool:
    for part in (socie_state.part_a, socie_state.part_b):
        for r in (part.rows or []):
            for c in r:
                if c.link and (c.link.period_comparison or "CURRENT") != "CURRENT":
                    return True
                if c.link and c.link.source_type == "PERIOD_FORMULA":
                    return True
                if isinstance(c.value, str) and "PREV[" in c.value.upper():
                    return True
    for chk in (socie_state.checks or []):
        if chk.reference_type == "PRIOR_BASELINE" or (chk.reference_formula and "PREV[" in chk.reference_formula.upper()):
            return True
    return False


def _ensure_equity_changes_initialized(state: Optional[ConsolidationState], persist: bool = True) -> bool:
    """Auto-instantiates the company's saved SOCIE format into an uninitialized non-finalized run."""
    if not state:
        return False
    raw_socie = getattr(state, "equity_changes_statement", None) or {}
    if raw_socie.get("initialized") or (raw_socie.get("part_a") or {}).get("rows") or (raw_socie.get("part_b") or {}).get("rows"):
        return False
    if getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False):
        return False

    tpl_state = equity_changes_template_manager.instantiate_run_state(state.company_id)
    if not tpl_state:
        return False

    if not tpl_state.prior_run_id and _socie_template_uses_period_rules(tpl_state):
        locked_baselines = _list_company_baseline_runs(
            state.company_id,
            exclude_run_id=session.active_run_id,
            include_non_sealed=False,
        )
        if locked_baselines:
            tpl_state.prior_run_id = locked_baselines[0]["run_id"]
            tpl_state.prior_run_name = locked_baselines[0]["run_name"]
            tpl_state.prior_run_period = locked_baselines[0]["run_date"]
            tpl_state.prior_run_locked = True

    state.equity_changes_statement = tpl_state.model_dump(mode="json")
    if persist and session.active_run_id:
        run_manager.save_run_state(state.company_id, session.active_run_id, state)
    return True


def _resolve_equity_changes_for_export(state: ConsolidationState) -> Optional[Dict[str, Any]]:
    """Resolves SOCIE state for Excel export if initialized on the run or Company Profile."""
    raw_socie = getattr(state, "equity_changes_statement", None) or {}
    if not raw_socie.get("initialized") and not (raw_socie.get("part_a") or {}).get("rows") and not (raw_socie.get("part_b") or {}).get("rows"):
        tpl_state = equity_changes_template_manager.instantiate_run_state(state.company_id)
        if not tpl_state or (not tpl_state.part_a.rows and not tpl_state.part_b.rows):
            return None
        socie_state = tpl_state
    else:
        socie_state = EquityChangesState(**raw_socie)
        if not socie_state.part_a.rows and not socie_state.part_b.rows:
            return None

    bs_data, pl_data = _build_statements_for_state(state)
    cf_payload = _resolve_cash_flow_for_export(state)
    cf_state = CashFlowStatementState(**cf_payload) if cf_payload else None
    workbooks = _parse_workbooks_map(state)
    note_grids = _collect_note_grids_map(state.company_id, state)
    run_denom = getattr(state, "denomination", "units") or "units"

    prior_ctx = _load_prior_baseline_data(state.company_id, socie_state.prior_run_id)
    computed = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )
    return computed.model_dump(mode="json")


def _build_socie_payload(
    state: Optional[ConsolidationState],
    auto_hydrated_now: bool = False,
    auto_saved_company_template: bool = False,
) -> Dict[str, Any]:
    comp_id = (state.company_id if state else None) or session.active_company_id
    if not state and not comp_id:
        return {"success": False, "message": "No active company or run selected."}

    is_preview = not (state and state.consolidated_tb)
    entities: List[str] = []
    if not is_preview:
        bs_data, pl_data = _build_statements_for_state(state)
        bs_items = _extract_live_statement_selector_items(bs_data)
        pl_items = _extract_live_statement_selector_items(pl_data)
        entities = list(getattr(state.consolidated_tb, "entity_codes", []) or [])
    else:
        bs_data = None
        pl_data = None
        coa = _resolve_company_coa(comp_id)
        coa_formats = FinancialStatementBuilder.build_coa_statement_formats(coa)
        bs_items = _extract_coa_selector_items(coa_formats["balance_sheet"], "BS")
        pl_items = _extract_coa_selector_items(coa_formats["profit_and_loss"], "PL")

    workbooks = _parse_workbooks_map(state)
    note_grids = _collect_note_grids_map(comp_id, state)
    run_denom = (getattr(state, "denomination", "units") if state else "units") or "units"

    raw_cf = (getattr(state, "cash_flow_statement", None) or {}) if state else {}
    cf_state = CashFlowStatementState(**raw_cf) if raw_cf else None

    raw_socie = (getattr(state, "equity_changes_statement", None) or {}) if state else {}
    if raw_socie:
        socie_state = EquityChangesState(**raw_socie)
    elif not state:
        socie_state = equity_changes_template_manager.instantiate_run_state(comp_id) or EquityChangesState()
    else:
        socie_state = EquityChangesState()

    prior_ctx = _load_prior_baseline_data(comp_id, socie_state.prior_run_id)
    if prior_ctx["prior_run_id"]:
        socie_state.prior_run_name = prior_ctx["prior_run_name"]
        socie_state.prior_run_period = prior_ctx["prior_run_period"]
        socie_state.prior_run_locked = prior_ctx["prior_run_locked"]

    computed_socie = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )

    company_tpl = equity_changes_template_manager.get_template(comp_id)
    baseline_runs = _list_company_baseline_runs(
        comp_id,
        exclude_run_id=session.active_run_id,
        include_non_sealed=True,
    )
    wb_summaries = [
        {
            "workbook_id": wb.workbook_id,
            "filename": wb.filename,
            "uploaded_at": wb.uploaded_at,
            "sheet_names": wb.sheet_names,
        }
        for wb in workbooks.values()
    ]
    notes_catalog = FinancialStatementBuilder.get_note_catalog()
    cfs_items = [
        {"tag": "CFO_TOTAL", "title": "Net Cash from Operating Activities (CFO)"},
        {"tag": "CFI_TOTAL", "title": "Net Cash from Investing Activities (CFI)"},
        {"tag": "CFF_TOTAL", "title": "Net Cash from Financing Activities (CFF)"},
        {"tag": "NET_CASH_FLOW", "title": "Net Increase / (Decrease) in Cash"},
        {"tag": "OPENING_CASH", "title": "Opening Cash & Cash Equivalents"},
        {"tag": "CLOSING_CASH", "title": "Closing Cash & Cash Equivalents"},
    ]

    run_key = session.active_run_id or comp_id
    return {
        "success": True,
        "is_format_preview": is_preview,
        "equity_changes": computed_socie.model_dump(mode="json"),
        "bs_items": bs_items,
        "pl_items": pl_items,
        "cfs_items": cfs_items,
        "notes_catalog": notes_catalog,
        "entities": entities,
        "prior_bs_items": prior_ctx["prior_bs_items"],
        "prior_pl_items": prior_ctx["prior_pl_items"],
        "prior_run_error": prior_ctx["error"],
        "baseline_runs": baseline_runs,
        "workbooks": wb_summaries,
        "run_denomination": normalize_denomination(run_denom),
        "is_finalized": bool(getattr(state, "is_finalized", False)) if state else False,
        "is_audit_locked": bool(getattr(state, "is_audit_locked", False)) if state else False,
        "has_company_template": company_tpl is not None,
        "company_template_updated_at": company_tpl.updated_at if company_tpl else None,
        "has_cached_upload": {
            "PART_A": f"{run_key}:PART_A" in _socie_upload_cache,
            "PART_B": f"{run_key}:PART_B" in _socie_upload_cache,
        },
        "auto_hydrated_now": auto_hydrated_now,
        "auto_saved_company_template": auto_saved_company_template,
    }


class SaveSociePartPayload(BaseModel):
    rows: List[List[Dict[str, Any]]] = []
    merges: List[Dict[str, int]] = []
    col_widths: List[int] = []
    source_type: str = "MANUAL"
    source_filename: Optional[str] = None
    extraction_method: str = "MANUAL"
    rerouted_to_agent: bool = False
    quality_gate_reasons: List[str] = []
    copied_from: Optional[str] = None


class SaveSocieRequest(BaseModel):
    part_a: SaveSociePartPayload
    part_b: SaveSociePartPayload
    prior_run_id: Optional[str] = None
    checks: List[Dict[str, Any]] = []
    save_as_company_template: bool = True


class CopySociePartRequest(BaseModel):
    source_company_id: str
    source_part_id: str
    include_values: bool = False


class EvaluateSocieChecksRequest(BaseModel):
    part_a: Optional[SaveSociePartPayload] = None
    part_b: Optional[SaveSociePartPayload] = None
    prior_run_id: Optional[str] = None
    checks: List[Dict[str, Any]] = []


class EvaluateSocieExpressionRequest(BaseModel):
    formula: str
    active_part: str = "PART_A"
    prior_run_id: Optional[str] = None
    part_a: Optional[SaveSociePartPayload] = None
    part_b: Optional[SaveSociePartPayload] = None


@app.get("/api/step7/equity-changes")
async def get_step7_equity_changes():
    """Returns evaluated SOCIE (Part A & Part B), dynamic links, and Check results for Step 7."""
    hydrated = _ensure_equity_changes_initialized(session.state, persist=True)
    return _build_socie_payload(session.state, auto_hydrated_now=hydrated)


@app.put("/api/step7/equity-changes")
@app.post("/api/step7/equity-changes/save")
async def save_step7_equity_changes(req: SaveSocieRequest):
    """Saves SOCIE Part A & Part B grids, dynamic cell links, Prior Baseline, and multi-rule Checks."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed. Branch as New Revision to edit SOCIE.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to edit SOCIE.")
    if _is_active_audit_version_frozen(session.state):
        raise HTTPException(status_code=403, detail="Viewing a frozen audit version. Switch to the active Draft version or start a new Post-Audit version to edit SOCIE.")

    t0 = time.perf_counter()
    rows_a, merges_a = _parse_socie_grid_payload(req.part_a.rows, req.part_a.merges)
    rows_b, merges_b = _parse_socie_grid_payload(req.part_b.rows, req.part_b.merges)

    prev_socie = getattr(session.state, "equity_changes_statement", None) or {}
    if req.prior_run_id is not None:
        selected_prior_id = _apply_step7_baseline_sync(session.state, req.prior_run_id, sync_cfs=False)
    elif getattr(session.state, "step7_baseline_explicit_none", False):
        selected_prior_id = None
    else:
        selected_prior_id = prev_socie.get("prior_run_id") or getattr(session.state, "step7_prior_run_id", None)
    prior_ctx = _load_prior_baseline_data(session.state.company_id, selected_prior_id)
    if selected_prior_id and prior_ctx["error"]:
        raise HTTPException(status_code=400, detail=prior_ctx["error"])

    parsed_checks: List[StatementCheckRule] = []
    for raw_chk in (req.checks or []):
        try:
            parsed_checks.append(StatementCheckRule(**raw_chk))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid check rule payload: {exc}")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    socie_state = EquityChangesState(
        part_a=SociePartData(
            part_id="PART_A",
            title="A. Equity Share Capital",
            rows=rows_a,
            merges=merges_a,
            col_widths=req.part_a.col_widths or [220] + [130] * max(0, (max((len(r) for r in rows_a), default=1) - 1)),
            source_type=req.part_a.source_type,
            source_filename=req.part_a.source_filename,
            extraction_method=req.part_a.extraction_method,
            rerouted_to_agent=req.part_a.rerouted_to_agent,
            quality_gate_reasons=req.part_a.quality_gate_reasons,
            copied_from=req.part_a.copied_from,
            updated_at=now_str,
        ),
        part_b=SociePartData(
            part_id="PART_B",
            title="B. Other Equity",
            rows=rows_b,
            merges=merges_b,
            col_widths=req.part_b.col_widths or [220] + [130] * max(0, (max((len(r) for r in rows_b), default=1) - 1)),
            source_type=req.part_b.source_type,
            source_filename=req.part_b.source_filename,
            extraction_method=req.part_b.extraction_method,
            rerouted_to_agent=req.part_b.rerouted_to_agent,
            quality_gate_reasons=req.part_b.quality_gate_reasons,
            copied_from=req.part_b.copied_from,
            updated_at=now_str,
        ),
        prior_run_id=prior_ctx["prior_run_id"],
        prior_run_name=prior_ctx["prior_run_name"],
        prior_run_period=prior_ctx["prior_run_period"],
        prior_run_locked=prior_ctx["prior_run_locked"],
        checks=parsed_checks,
        initialized=True,
        loaded_from_template=bool(prev_socie.get("loaded_from_template", False)),
        updated_at=now_str,
    )

    bs_data, pl_data = _build_statements_for_state(session.state)
    raw_cf = getattr(session.state, "cash_flow_statement", None) or {}
    cf_state = CashFlowStatementState(**raw_cf) if raw_cf else None
    workbooks = _parse_workbooks_map(session.state)
    note_grids = _collect_note_grids_map(session.state.company_id, session.state)
    run_denom = getattr(session.state, "denomination", "units") or "units"

    computed = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )
    session.state.equity_changes_statement = computed.model_dump(mode="json")
    _av = str(getattr(session.state, "active_audit_version", 0))
    if getattr(session.state, "audit_versions", None) and _av in session.state.audit_versions and session.state.audit_versions[_av].status == "DRAFT":
        session.state.audit_versions[_av].equity_changes_statement = copy.deepcopy(session.state.equity_changes_statement)

    # Telemetry: record deterministic formula/link evaluation & check evaluation separately
    link_count = sum(
        1 for p in (computed.part_a, computed.part_b) for r in p.rows for c in r
        if c.link is not None or (isinstance(c.value, str) and c.value.strip().startswith("="))
    )
    passed_cnt = sum(1 for r in computed.check_results if r.passed)
    failed_cnt = len(computed.check_results) - passed_cnt
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    # Replace previous evaluator/checks summary trace so Audit stays concise and accurate
    session.state.agent_traces = [
        t for t in (session.state.agent_traces or [])
        if t.node_id not in ("socie_evaluator", "socie_checks_engine")
    ]
    session.state.agent_traces.append(AgentNodeTrace(
        node_id="socie_evaluator",
        agent_role="DeterministicSocieEngine",
        status="SUCCESS",
        start_time=now_ts,
        end_time=now_ts,
        execution_time_ms=elapsed_ms,
        input_summary={"part_a_rows": len(computed.part_a.rows), "part_b_rows": len(computed.part_b.rows)},
        output_summary={"dynamic_links_and_formulas": link_count},
        decisions_count=link_count,
        token_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        state_mutations=["equity_changes_statement"],
        details=f"Evaluated SOCIE Part A ({len(computed.part_a.rows)} rows) & Part B ({len(computed.part_b.rows)} rows) with {link_count} formula/cell-link bindings deterministically.",
    ))
    if computed.check_results:
        session.state.agent_traces.append(AgentNodeTrace(
            node_id="socie_checks_engine",
            agent_role="DeterministicChecksEngine",
            status="WARNING" if failed_cnt > 0 else "SUCCESS",
            start_time=now_ts,
            end_time=now_ts,
            execution_time_ms=0.0,
            input_summary={"rules_count": len(computed.checks)},
            output_summary={"passed": passed_cnt, "failed": failed_cnt},
            decisions_count=len(computed.check_results),
            token_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            state_mutations=["equity_changes_statement.check_results"],
            details=f"Evaluated {len(computed.check_results)} SOCIE check rule(s) via Code ({passed_cnt} passed, {failed_cnt} highlighted in red).",
        ))

    auto_saved_tpl = False
    if req.save_as_company_template and (computed.part_a.rows or computed.part_b.rows):
        try:
            if company_manager.get_company(session.state.company_id):
                equity_changes_template_manager.save_template(
                    company_id=session.state.company_id,
                    socie_state=computed,
                    source_run_id=session.active_run_id,
                    strip_numbers=True,
                )
                auto_saved_tpl = True
        except Exception:
            auto_saved_tpl = False

    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)

    return _build_socie_payload(session.state, auto_saved_company_template=auto_saved_tpl)


@app.post("/api/step7/equity-changes/{part_id}/ingest")
async def ingest_step7_socie_part(
    part_id: str,
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    sheet_name: Optional[str] = Form(None),
    mode: str = Form("keep_numbers"),
    ingest_action: str = Form("replace"),
    force_ai_agent: bool = Form(False),
    use_cached_file: bool = Form(False),
):
    """Ingests 1..N Excel/CSV/PDF/Image files (replace or append/stitch) for SOCIE Part A or Part B."""
    pid = _normalize_socie_part_id(part_id)
    part_title = "A. Equity Share Capital" if pid == "PART_A" else "B. Other Equity"
    fmt_only = (mode or "keep_numbers").strip().lower() == "format_only"
    action = (ingest_action or "replace").strip().lower()

    if session.state and session.state.is_audit_locked and not fmt_only:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and session.state.is_finalized and not fmt_only:
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock a revision version to ingest run numbers.")
    if not fmt_only:
        _assert_audit_version_editable()

    company_id = session.active_company_id or (session.state.company_id if session.state else "company-p")
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    run_key = session.active_run_id or prof.company_id
    cache_key = f"{run_key}:{pid}"

    if use_cached_file and cache_key in _socie_upload_cache:
        cached = _socie_upload_cache[cache_key]
        file_pairs = cached.get("files") or [(cached["bytes"], cached["filename"])]
    else:
        file_pairs = await _collect_uploaded_file_pairs(file, files)
        if not file_pairs:
            raise HTTPException(status_code=400, detail="Please upload a file (.xlsx, .xls, .csv, .pdf, .png, .jpg) first.")
        if len(_socie_upload_cache) > 24:
            _socie_upload_cache.clear()
        _socie_upload_cache[cache_key] = {
            "files": file_pairs,
            "bytes": file_pairs[0][0],
            "filename": file_pairs[0][1],
        }

    existing_rows = None
    existing_merges = None
    if action == "append" and session.state:
        raw_socie_cur = getattr(session.state, "equity_changes_statement", None) or {}
        cur_part_dict = raw_socie_cur.get("part_a" if pid == "PART_A" else "part_b") or {}
        if cur_part_dict.get("rows"):
            existing_rows = [[DisclosureCell(**{k: v for k, v in c.items() if k in DisclosureCell.model_fields}) for c in r] for r in cur_part_dict["rows"]]
            existing_merges = [MergedRange(**m) for m in (cur_part_dict.get("merges") or [])]

    try:
        parsed = NoteIngestor.ingest_multiple_and_stitch(
            files=file_pairs,
            note_number="SOCIE",
            line_item_title=f"Statement of Changes in Equity — {part_title}",
            sheet_name=sheet_name,
            mode=mode,
            ingest_action=action,
            existing_rows=existing_rows,
            existing_merges=existing_merges,
            enable_quality_gate=True,
            force_ai_agent=force_ai_agent,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to parse uploaded SOCIE file: {sanitize_error_message(str(exc))}")

    socie_rows: List[List[SocieCell]] = [
        [SocieCell(**c.model_dump(mode="json")) for c in r]
        for r in parsed["rows"]
    ]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    new_part = SociePartData(
        part_id=pid,
        title=part_title,
        rows=socie_rows,
        merges=parsed["merges"],
        col_widths=parsed["col_widths"],
        source_type=parsed["source_type"],
        source_filename=parsed["source_filename"],
        extraction_method=parsed["extraction_method"],
        rerouted_to_agent=bool(parsed.get("rerouted_to_agent", False)),
        quality_gate_reasons=list(parsed.get("quality_gate_reasons") or []),
        updated_at=now_str,
    )

    if session.state:
        raw_socie = getattr(session.state, "equity_changes_statement", None) or {}
        socie_state = EquityChangesState(**raw_socie) if raw_socie else EquityChangesState()
        if pid == "PART_A":
            socie_state.part_a = new_part
        else:
            socie_state.part_b = new_part
        socie_state.initialized = True
        socie_state.updated_at = now_str

        # Save stripped template onto Company Profile
        try:
            equity_changes_template_manager.save_template(
                company_id=prof.company_id,
                socie_state=socie_state,
                source_run_id=session.active_run_id,
                strip_numbers=True,
            )
        except Exception:
            pass

        # Recompute links & checks
        bs_data, pl_data = _build_statements_for_state(session.state)
        raw_cf = getattr(session.state, "cash_flow_statement", None) or {}
        cf_state = CashFlowStatementState(**raw_cf) if raw_cf else None
        workbooks = _parse_workbooks_map(session.state)
        note_grids = _collect_note_grids_map(prof.company_id, session.state)
        prior_ctx = _load_prior_baseline_data(prof.company_id, socie_state.prior_run_id)
        computed = compute_equity_changes_statement(
            socie_state=socie_state,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=getattr(session.state, "denomination", "units") or "units",
            prev_bs_data=prior_ctx["prior_bs_data"],
            prev_pl_data=prior_ctx["prior_pl_data"],
            prev_cf_state=prior_ctx["prior_cf_state"],
            prev_socie_state=prior_ctx.get("prior_socie_state"),
        )
        session.state.equity_changes_statement = computed.model_dump(mode="json")
        _sync_step7_to_active_draft(session.state)

        # Strict Code vs AI Agent Audit & Telemetry logging
        tok = parsed.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        gate_reasons = list(parsed.get("quality_gate_reasons") or [])
        rerouted = bool(parsed.get("rerouted_to_agent", False))

        if parsed["extraction_method"] == "DETERMINISTIC":
            session.state.agent_traces.append(AgentNodeTrace(
                node_id="socie_ingestor_code",
                agent_role="DeterministicScheduleParser",
                status="SUCCESS",
                start_time=now_ts,
                end_time=now_ts,
                execution_time_ms=parsed.get("latency_ms", 0.0),
                input_summary={"part": pid, "file": parsed["source_filename"], "mode": parsed["mode"]},
                output_summary={"method": "DETERMINISTIC", "rows": len(socie_rows)},
                decisions_count=len(socie_rows),
                token_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                state_mutations=["equity_changes_statement"],
                details=f"SOCIE {part_title} ingested deterministically from {parsed['source_filename']} ({len(socie_rows)} rows, Quality Gate PASSED).",
            ))
        else:
            if rerouted and gate_reasons:
                session.state.agent_traces.append(AgentNodeTrace(
                    node_id="socie_ingestor_code",
                    agent_role="DeterministicQualityGate",
                    status="WARNING",
                    start_time=now_ts,
                    end_time=now_ts,
                    execution_time_ms=0.0,
                    input_summary={"part": pid, "file": parsed["source_filename"]},
                    output_summary={"quality_gate_passed": False, "rerouted_to_agent": True, "reasons": gate_reasons},
                    decisions_count=len(gate_reasons),
                    token_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    state_mutations=[],
                    details=f"Quality Gate rejected deterministic {parsed['source_type']} parse ({'; '.join(gate_reasons)}) -> auto-rerouted to AI Vision Agent.",
                ))
            session.state.agent_traces.append(AgentNodeTrace(
                node_id="socie_ingestor_agent",
                agent_role="MultimodalVisionAgent",
                status="SUCCESS",
                start_time=now_ts,
                end_time=now_ts,
                execution_time_ms=parsed.get("latency_ms", 0.0),
                input_summary={"part": pid, "file": parsed["source_filename"], "mode": parsed["mode"], "auto_rerouted": rerouted},
                output_summary={"method": "GEMINI_AI", "model": parsed.get("model_used"), "rows": len(socie_rows)},
                decisions_count=len(socie_rows),
                token_usage={
                    "prompt_tokens": int(tok.get("prompt_tokens", 0)),
                    "completion_tokens": int(tok.get("completion_tokens", 0)),
                    "total_tokens": int(tok.get("total_tokens", 0)),
                },
                state_mutations=["equity_changes_statement"],
                details=f"Gemini Multimodal Vision extracted SOCIE {part_title} from {parsed['source_filename']} ({len(socie_rows)} rows).",
            ))
            if session.state.token_usage:
                session.state.token_usage["prompt_tokens"] = session.state.token_usage.get("prompt_tokens", 0) + int(tok.get("prompt_tokens", 0))
                session.state.token_usage["completion_tokens"] = session.state.token_usage.get("completion_tokens", 0) + int(tok.get("completion_tokens", 0))
                session.state.token_usage["total_tokens"] = session.state.token_usage.get("total_tokens", 0) + int(tok.get("total_tokens", 0))

        session.state.audit_trail.append({
            "timestamp": now_str,
            "node": "SOCIE_INGEST",
            "part_id": pid,
            "filename": parsed["source_filename"],
            "source_type": parsed["source_type"],
            "handled_by": "CODE_DETERMINISTIC" if parsed["extraction_method"] == "DETERMINISTIC" else "AI_AGENT_GEMINI",
            "rerouted_from_deterministic": rerouted,
            "quality_gate_reasons": gate_reasons,
            "token_usage": tok,
        })

        if session.active_run_id:
            run_manager.save_run_state(prof.company_id, session.active_run_id, session.state)

    payload = _build_socie_payload(session.state)
    payload["available_sheets"] = parsed.get("available_sheets", [])
    payload["selected_sheet"] = parsed.get("selected_sheet")
    payload["reasoning"] = parsed.get("reasoning", "")
    payload["token_usage"] = parsed.get("token_usage", {})
    payload["rerouted_to_agent"] = bool(parsed.get("rerouted_to_agent", False))
    payload["quality_gate_reasons"] = list(parsed.get("quality_gate_reasons") or [])
    payload["ingested_part_id"] = pid
    return payload


@app.get("/api/step7/equity-changes/catalog")
async def list_socie_copy_catalog():
    """Lists saved SOCIE Part A / Part B formats across other Company Profiles for cloning."""
    comp_id = session.active_company_id or (session.state.company_id if session.state else None)
    items = equity_changes_template_manager.list_all_socie_catalog(exclude_company_id=comp_id)
    ctx = get_current_auth_ctx_var()
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        items = [it for it in items if it.get("company_id") in allowed]
    return {"success": True, "catalog": items}


@app.post("/api/step7/equity-changes/{part_id}/copy-from-company")
async def copy_socie_part_from_company(part_id: str, req: CopySociePartRequest):
    """Clones a saved SOCIE Part A or Part B layout (and its checks) from another Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.source_company_id)
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked.")
    _assert_audit_version_editable()

    target_pid = _normalize_socie_part_id(part_id)
    src_pid = _normalize_socie_part_id(req.source_part_id)
    try:
        cloned = equity_changes_template_manager.clone_part_from_company(
            source_company_id=req.source_company_id,
            source_part_id=src_pid,
            target_company_id=session.state.company_id,
            target_part_id=target_pid,
            include_values=req.include_values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    raw_socie = getattr(session.state, "equity_changes_statement", None) or {}
    socie_state = EquityChangesState(**raw_socie) if raw_socie else EquityChangesState()
    if target_pid == "PART_A":
        socie_state.part_a = cloned["part"]
    else:
        socie_state.part_b = cloned["part"]
    # Replace checks belonging to target_pid with cloned checks if source had any
    if cloned["checks"]:
        kept = [c for c in (socie_state.checks or []) if (c.part_id or "PART_A") != target_pid]
        socie_state.checks = kept + cloned["checks"]
    socie_state.initialized = True
    socie_state.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    bs_data, pl_data = _build_statements_for_state(session.state)
    raw_cf = getattr(session.state, "cash_flow_statement", None) or {}
    cf_state = CashFlowStatementState(**raw_cf) if raw_cf else None
    workbooks = _parse_workbooks_map(session.state)
    note_grids = _collect_note_grids_map(session.state.company_id, session.state)
    prior_ctx = _load_prior_baseline_data(session.state.company_id, socie_state.prior_run_id)

    computed = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=getattr(session.state, "denomination", "units") or "units",
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )
    session.state.equity_changes_statement = computed.model_dump(mode="json")
    _av = str(getattr(session.state, "active_audit_version", 0))
    if getattr(session.state, "audit_versions", None) and _av in session.state.audit_versions and session.state.audit_versions[_av].status == "DRAFT":
        session.state.audit_versions[_av].equity_changes_statement = copy.deepcopy(session.state.equity_changes_statement)
    try:
        equity_changes_template_manager.save_template(
            company_id=session.state.company_id,
            socie_state=computed,
            source_run_id=session.active_run_id,
            strip_numbers=True,
        )
    except Exception:
        pass
    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)

    return _build_socie_payload(session.state)


@app.post("/api/step7/equity-changes/evaluate-expression")
async def evaluate_socie_expression_endpoint(req: EvaluateSocieExpressionRequest):
    """Evaluates a live SOCIE formula or cell-link preview without mutating run state."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company or run selected.")

    cur_bs, cur_pl = _build_statements_for_state(session.state)
    raw_cf = (getattr(session.state, "cash_flow_statement", None) or {}) if session.state else {}
    cur_cfs = CashFlowStatementState(**raw_cf) if raw_cf else None
    workbooks = _parse_workbooks_map(session.state)
    note_grids = _collect_note_grids_map(comp_id, session.state)
    run_denom = (getattr(session.state, "denomination", "units") if session.state else "units") or "units"

    raw_socie = (getattr(session.state, "equity_changes_statement", None) or {}) if session.state else {}
    socie_state = EquityChangesState(**raw_socie) if raw_socie else EquityChangesState()
    if req.part_a:
        ra, ma = _parse_socie_grid_payload(req.part_a.rows, req.part_a.merges)
        socie_state.part_a = SociePartData(part_id="PART_A", title="A. Equity Share Capital", rows=ra, merges=ma)
    if req.part_b:
        rb, mb = _parse_socie_grid_payload(req.part_b.rows, req.part_b.merges)
        socie_state.part_b = SociePartData(part_id="PART_B", title="B. Other Equity", rows=rb, merges=mb)

    prior_id = req.prior_run_id if req.prior_run_id is not None else socie_state.prior_run_id
    prior_ctx = _load_prior_baseline_data(comp_id, prior_id)
    if prior_id and prior_ctx["error"]:
        return {"success": False, "error": prior_ctx["error"]}

    # Pre-resolve Part A & Part B grids so intra/cross-part cell refs resolve accurately
    computed_socie = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=cur_bs,
        pl_data=cur_pl,
        cf_state=cur_cfs,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )
    active_p = _normalize_socie_part_id(req.active_part)
    val, err = evaluate_socie_expression(
        expr=req.formula,
        active_part=active_p,
        part_a=computed_socie.part_a,
        part_b=computed_socie.part_b,
        cur_bs=cur_bs,
        cur_pl=cur_pl,
        cur_cfs=cur_cfs,
        prev_bs=prior_ctx["prior_bs_data"],
        prev_pl=prior_ctx["prior_pl_data"],
        prev_cfs=prior_ctx["prior_cf_state"],
        prev_socie=prior_ctx.get("prior_socie_state"),
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
    )
    if err or val is None:
        return {"success": False, "error": err or "Unable to evaluate formula."}
    return {"success": True, "value": round(val, 2), "run_denomination": normalize_denomination(run_denom)}


@app.post("/api/step7/equity-changes/checks/evaluate")
async def evaluate_socie_checks_endpoint(req: EvaluateSocieChecksRequest):
    """Evaluates SOCIE Check rules in real time without blocking or saving."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company or run selected.")

    cur_bs, cur_pl = _build_statements_for_state(session.state)
    raw_cf = (getattr(session.state, "cash_flow_statement", None) or {}) if session.state else {}
    cur_cfs = CashFlowStatementState(**raw_cf) if raw_cf else None
    workbooks = _parse_workbooks_map(session.state)
    note_grids = _collect_note_grids_map(comp_id, session.state)
    run_denom = (getattr(session.state, "denomination", "units") if session.state else "units") or "units"

    raw_socie = (getattr(session.state, "equity_changes_statement", None) or {}) if session.state else {}
    socie_state = EquityChangesState(**raw_socie) if raw_socie else EquityChangesState()
    if req.part_a:
        ra, ma = _parse_socie_grid_payload(req.part_a.rows, req.part_a.merges)
        socie_state.part_a = SociePartData(part_id="PART_A", title="A. Equity Share Capital", rows=ra, merges=ma)
    if req.part_b:
        rb, mb = _parse_socie_grid_payload(req.part_b.rows, req.part_b.merges)
        socie_state.part_b = SociePartData(part_id="PART_B", title="B. Other Equity", rows=rb, merges=mb)
    socie_state.checks = [StatementCheckRule(**c) for c in (req.checks or [])]

    prior_id = req.prior_run_id if req.prior_run_id is not None else socie_state.prior_run_id
    prior_ctx = _load_prior_baseline_data(comp_id, prior_id)
    computed = compute_equity_changes_statement(
        socie_state=socie_state,
        bs_data=cur_bs,
        pl_data=cur_pl,
        cf_state=cur_cfs,
        workbooks=workbooks,
        note_grids=note_grids,
        run_denomination=run_denom,
        prev_bs_data=prior_ctx["prior_bs_data"],
        prev_pl_data=prior_ctx["prior_pl_data"],
        prev_cf_state=prior_ctx["prior_cf_state"],
        prev_socie_state=prior_ctx.get("prior_socie_state"),
    )
    return {
        "success": True,
        "check_results": [r.model_dump(mode="json") for r in computed.check_results],
    }


@app.get("/api/step7/equity-changes/{part_id}/export-xlsx")
async def export_step7_socie_part_xlsx(part_id: str):
    """Exports Part A or Part B of SOCIE as a standalone formatted Excel workbook."""
    import io
    import openpyxl
    from fastapi.responses import StreamingResponse
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from fs_conso.excel.formula_builder import escape_csv_formula_injection

    pid = _normalize_socie_part_id(part_id)
    payload = _build_socie_payload(session.state)
    eq = payload.get("equity_changes") or {}
    part = eq.get("part_a" if pid == "PART_A" else "part_b") or {}
    rows = part.get("rows") or []
    if not rows:
        raise HTTPException(status_code=404, detail=f"No spreadsheet data available for SOCIE {pid}.")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Equity_Share_Capital" if pid == "PART_A" else "Other_Equity"

    thin = Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB"),
    )
    fill_hdr = PatternFill(start_color="00338D", end_color="00338D", fill_type="solid")
    fill_tot = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

    for r_idx, row in enumerate(rows, start=1):
        for c_idx, cell in enumerate(row, start=1):
            val = cell.get("value")
            dtype = cell.get("data_type", "blank")
            # Emit computed numeric value in standalone export if formula contains cross-sheet CUR[...]/PREV[...] token
            if dtype == "formula" and isinstance(val, str):
                if any(tok in val.upper() for tok in ("CUR[", "PREV[", "NOTE[", "NONTB[", "PART_A!", "PART_B!")):
                    val_out = cell.get("computed_value") if cell.get("computed_value") is not None else 0.0
                else:
                    val_out = val
            elif dtype == "number":
                val_out = cell.get("computed_value") if cell.get("computed_value") is not None else val
            elif isinstance(val, str):
                val_out = escape_csv_formula_injection(val)
            else:
                val_out = val

            xc = ws.cell(row=r_idx, column=c_idx, value=val_out)
            is_hdr = bool(cell.get("is_header"))
            is_tot = bool(cell.get("is_total"))
            is_bold = bool(cell.get("bold") or is_hdr or is_tot)
            xc.font = Font(name="Calibri", size=11, bold=is_bold, color="FFFFFF" if is_hdr else "0F172A")
            if is_hdr:
                xc.fill = fill_hdr
            elif is_tot:
                xc.fill = fill_tot
            xc.border = thin
            xc.alignment = Alignment(horizontal=cell.get("align") or ("center" if is_hdr else "left"), vertical="center", wrap_text=True)
            if isinstance(val_out, (int, float)) or (isinstance(val_out, str) and val_out.startswith("=")):
                xc.number_format = cell.get("number_format") or "#,##0.00"

    for m in (part.get("merges") or []):
        try:
            ws.merge_cells(
                start_row=int(m["start_row"]) + 1,
                start_column=int(m["start_col"]) + 1,
                end_row=int(m["end_row"]) + 1,
                end_column=int(m["end_col"]) + 1,
            )
        except Exception:
            continue

    for c_idx, px in enumerate(part.get("col_widths") or [], start=1):
        ws.column_dimensions[get_column_letter(c_idx)].width = max(12, min(48, round(px / 7.5)))

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    buf.seek(0)
    fname = f"SOCIE_{pid}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/step7/equity-changes/template/save")
async def save_company_socie_template():
    """Explicitly saves the active run's SOCIE Part A & Part B layouts and checks to Company Profile."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    raw_socie = getattr(session.state, "equity_changes_statement", None) or {}
    socie_state = EquityChangesState(**raw_socie) if raw_socie else EquityChangesState()
    if not socie_state.part_a.rows and not socie_state.part_b.rows:
        raise HTTPException(status_code=400, detail="Create or ingest Part A or Part B before saving as the Company Format.")
    tpl = equity_changes_template_manager.save_template(
        company_id=session.state.company_id,
        socie_state=socie_state,
        source_run_id=session.active_run_id,
        strip_numbers=True,
    )
    return {"success": True, "company_id": tpl.company_id, "updated_at": tpl.updated_at}


@app.post("/api/step7/equity-changes/template/reload")
async def reload_company_socie_template():
    """Reloads the Company Profile's saved SOCIE format and checks into the active run."""
    if not session.state:
        raise HTTPException(status_code=400, detail="No active consolidation run available.")
    if session.state.is_audit_locked:
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state.is_finalized:
        raise HTTPException(status_code=403, detail="Run is finalized and locked.")
    _assert_audit_version_editable()

    tpl_state = equity_changes_template_manager.instantiate_run_state(session.state.company_id)
    if not tpl_state:
        raise HTTPException(status_code=404, detail="No saved SOCIE format found for this Company Profile.")
    session.state.equity_changes_statement = tpl_state.model_dump(mode="json")
    _sync_step7_to_active_draft(session.state)
    if session.active_run_id:
        run_manager.save_run_state(session.state.company_id, session.active_run_id, session.state)
    return _build_socie_payload(session.state, auto_hydrated_now=True)


@app.put("/api/companies/{company_id}/statement-formats/equity-changes")
async def save_company_statement_formats_socie(company_id: str, req: SaveSocieRequest):
    """Saves/updates the Company Profile's reusable SOCIE format directly from Company Profile."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")

    rows_a, merges_a = _parse_socie_grid_payload(req.part_a.rows, req.part_a.merges)
    rows_b, merges_b = _parse_socie_grid_payload(req.part_b.rows, req.part_b.merges)
    parsed_checks = [StatementCheckRule(**c) for c in (req.checks or [])]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    socie_state = EquityChangesState(
        part_a=SociePartData(
            part_id="PART_A", title="A. Equity Share Capital",
            rows=rows_a, merges=merges_a, col_widths=req.part_a.col_widths,
            source_type=req.part_a.source_type, source_filename=req.part_a.source_filename,
            extraction_method=req.part_a.extraction_method, updated_at=now_str,
        ),
        part_b=SociePartData(
            part_id="PART_B", title="B. Other Equity",
            rows=rows_b, merges=merges_b, col_widths=req.part_b.col_widths,
            source_type=req.part_b.source_type, source_filename=req.part_b.source_filename,
            extraction_method=req.part_b.extraction_method, updated_at=now_str,
        ),
        checks=parsed_checks,
        initialized=True,
        updated_at=now_str,
    )
    equity_changes_template_manager.save_template(
        company_id=prof.company_id,
        socie_state=socie_state,
        source_run_id=None,
        strip_numbers=True,
    )
    return _build_company_statement_formats_payload(prof.company_id)


# ---------------------------------------------------------------------------
# Step 7 Custom Narrative & Dynamic-Linked Disclosures Endpoints
# ---------------------------------------------------------------------------


class SaveCustomDisclosureRequest(BaseModel):
    note_id: Optional[str] = None
    note_number: str = ""
    order_index: int = 0
    header_segments: List[Dict[str, Any]] = Field(default_factory=list)
    blocks: List[Dict[str, Any]] = Field(default_factory=list)


class ReorderCustomDisclosuresRequest(BaseModel):
    ordered_note_ids: List[str] = Field(default_factory=list)


class UnifiedSequenceReorderRequest(BaseModel):
    entry_id: Optional[str] = None
    direction: Optional[Any] = None  # -1 | 1 | "up" | "down"
    target_entry_id: Optional[str] = None
    position: str = "after"  # "before" | "after"
    ordered_entry_ids: List[str] = Field(default_factory=list)


class UnifiedSequenceRenumberRequest(BaseModel):
    entry_id: str
    note_number: str


class CopyCustomDisclosureRequest(BaseModel):
    source_company_id: str
    source_note_id: str


def _resolve_custom_disclosure_context(state: Optional[ConsolidationState], company_id: str) -> Dict[str, Any]:
    prof = company_manager.get_company(company_id)
    is_preview = not (state and state.consolidated_tb)
    if not is_preview and state:
        bs_data, pl_data = _build_statements_for_state(state)
    else:
        coa = _resolve_state_coa(state, company_id)
        overrides = _get_note_number_overrides(state, company_id)
        coa_formats = FinancialStatementBuilder.build_coa_statement_formats(coa, note_number_overrides=overrides)
        bs_data = coa_formats["balance_sheet"]
        pl_data = coa_formats["profit_and_loss"]

    raw_cf = (getattr(state, "cash_flow_statement", None) or {}) if state else {}
    cf_state = CashFlowStatementState(**raw_cf) if raw_cf else None

    raw_socie = (getattr(state, "equity_changes_statement", None) or {}) if state else {}
    socie_state = EquityChangesState(**raw_socie) if raw_socie else None

    note_grids = _collect_note_grids_map(company_id, state)
    run_denom = (getattr(state, "denomination", "units") if state else "units") or "units"
    period = (state.period if state else None) or (prof.current_period if prof else None) or config.current_period
    run_name = session.active_run_name or period
    prior_ctx = resolve_active_step7_baseline(state, company_id, exclude_run_id=session.active_run_id)
    return {
        "company_profile": prof,
        "period": period,
        "run_name": run_name,
        "denomination": run_denom,
        "bs_data": bs_data,
        "pl_data": pl_data,
        "cf_state": cf_state,
        "socie_state": socie_state,
        "note_grids": note_grids,
        "prior_ctx": prior_ctx,
        "is_preview": is_preview,
        "tb_state": state,
    }


def _resolve_custom_disclosures_for_export(state: ConsolidationState) -> List[Dict[str, Any]]:
    """Returns resolved custom disclosure notes for Excel export or run snapshotting."""
    is_locked = bool(getattr(state, "is_finalized", False) or getattr(state, "is_audit_locked", False))
    existing_snap = getattr(state, "custom_disclosures", None) or []
    if is_locked and existing_snap:
        return list(existing_snap)

    templates = custom_disclosure_manager.list_notes(state.company_id)
    if not templates:
        return list(existing_snap) if is_locked else []

    seq = _get_or_init_unified_sequence(state, state.company_id, persist=False)
    seq_by_nid = {e.note_id: e for e in (seq or []) if e.item_kind == "DISCLOSURE" and e.note_id}

    ctx = _resolve_custom_disclosure_context(state, state.company_id)
    resolved = resolve_custom_disclosures(
        notes=templates,
        company_profile=ctx["company_profile"],
        period=ctx["period"],
        run_name=ctx["run_name"],
        denomination=ctx["denomination"],
        bs_data=ctx["bs_data"],
        pl_data=ctx["pl_data"],
        cf_state=ctx["cf_state"],
        socie_state=ctx["socie_state"],
        note_grids=ctx["note_grids"],
        is_preview=ctx["is_preview"],
        prior_ctx=ctx["prior_ctx"],
        tb_state=ctx.get("tb_state"),
    )
    if seq_by_nid:
        for n in resolved:
            if n.note_id in seq_by_nid:
                n.note_number = seq_by_nid[n.note_id].note_number
                n.order_index = seq_by_nid[n.note_id].order_index
        resolved.sort(key=lambda n: (parse_note_number_tuple(n.note_number), n.order_index))
    return [n.model_dump(mode="json") for n in resolved]


def _build_custom_disclosures_payload(state: Optional[ConsolidationState], company_id: str) -> Dict[str, Any]:
    is_finalized = bool(state and getattr(state, "is_finalized", False))
    is_audit_locked = bool(state and getattr(state, "is_audit_locked", False))
    is_version_frozen = _is_active_audit_version_frozen(state)
    is_locked = is_finalized or is_audit_locked or is_version_frozen

    seq = _get_or_init_unified_sequence(state, company_id, persist=not is_locked)
    ctx = _resolve_custom_disclosure_context(state, company_id)

    if is_locked and state and getattr(state, "custom_disclosures", None):
        notes_out = [CustomDisclosureNote(**n) for n in (state.custom_disclosures or [])]
    else:
        templates = custom_disclosure_manager.list_notes(company_id)
        notes_out = resolve_custom_disclosures(
            notes=templates,
            company_profile=ctx["company_profile"],
            period=ctx["period"],
            run_name=ctx["run_name"],
            denomination=ctx["denomination"],
            bs_data=ctx["bs_data"],
            pl_data=ctx["pl_data"],
            cf_state=ctx["cf_state"],
            socie_state=ctx["socie_state"],
            note_grids=ctx["note_grids"],
            is_preview=ctx["is_preview"],
            prior_ctx=ctx["prior_ctx"],
            tb_state=ctx.get("tb_state"),
        )
        if seq is not None:
            seq_by_nid = {e.note_id: e for e in seq if e.item_kind == "DISCLOSURE" and e.note_id}
            for n in notes_out:
                if n.note_id in seq_by_nid:
                    n.note_number = seq_by_nid[n.note_id].note_number
                    n.order_index = seq_by_nid[n.note_id].order_index
            notes_out.sort(key=lambda n: (parse_note_number_tuple(n.note_number), n.order_index))
        if state and not is_locked:
            state.custom_disclosures = [n.model_dump(mode="json") for n in notes_out]

    coa = _resolve_company_coa(company_id)
    note_catalog_raw = FinancialStatementBuilder.build_coa_note_catalog(coa)
    templates_map = {t.line_item_tag: t for t in disclosure_manager.list_company_disclosures(company_id)}
    overrides = {e.line_item_tag: e.note_number for e in (seq or []) if e.item_kind == "STATEMENT_NOTE" and e.line_item_tag}
    note_catalog = []
    for meta in note_catalog_raw:
        tag = meta["line_item_tag"]
        tpl = templates_map.get(tag)
        note_catalog.append({
            **meta,
            "note_number": overrides.get(tag, meta["note_number"]),
            "total_cell_ref": tpl.total_cell_ref if tpl else "",
            "status": "TEMPLATE_ATTACHED" if tpl else "UNCONFIGURED",
        })

    # For legacy locked runs, synthesize a read-only unified list for display without altering historical numbers
    if seq is None:
        legacy_items: List[UnifiedSequenceEntry] = []
        for idx, n in enumerate(notes_out):
            legacy_items.append(UnifiedSequenceEntry(
                entry_id=f"disc:{n.note_id}",
                item_kind="DISCLOSURE",
                note_number=str(n.note_number or (idx + 1)),
                order_index=idx,
                note_id=n.note_id,
                title=n.title_plain or "Untitled Disclosure Note",
                status="CUSTOM",
                has_template=True,
            ))
        bs_rows = (ctx.get("bs_data") or {}).get("rows") or []
        pl_rows = (ctx.get("pl_data") or {}).get("rows") or []
        seen_legacy_tags: set = set()
        for st_type, rlist in (("BS", bs_rows), ("PL", pl_rows)):
            for r in rlist:
                if r.get("is_header") or r.get("is_total") or r.get("is_pat_link"):
                    continue
                tg = str(r.get("tag") or "").strip()
                if not tg or tg in seen_legacy_tags:
                    continue
                seen_legacy_tags.add(tg)
                legacy_items.append(UnifiedSequenceEntry(
                    entry_id=f"note:{tg}",
                    item_kind="STATEMENT_NOTE",
                    note_number=str(r.get("note") or ""),
                    order_index=len(legacy_items),
                    line_item_tag=tg,
                    statement_type=st_type,
                    coa_code=str(r.get("coa_code") or ""),
                    title=r.get("title") or tg,
                    section_path=list(r.get("section_path") or []),
                    status="TEMPLATE_ATTACHED" if tg in templates_map else "UNCONFIGURED",
                    has_template=tg in templates_map,
                ))
        sequence_items_out = [e.model_dump(mode="json") for e in legacy_items]
    else:
        sequence_items_out = [e.model_dump(mode="json") for e in seq]

    catalog = build_slash_token_catalog(
        company_profile=ctx["company_profile"],
        period=ctx["period"],
        run_name=ctx["run_name"],
        denomination=ctx["denomination"],
        bs_data=ctx["bs_data"],
        pl_data=ctx["pl_data"],
        cf_state=ctx["cf_state"],
        socie_state=ctx["socie_state"],
        note_catalog=note_catalog,
        is_preview=ctx["is_preview"],
        prior_ctx=ctx["prior_ctx"],
        tb_state=ctx.get("tb_state"),
        note_grids=ctx["note_grids"],
    )

    has_company_template = bool(unified_disclosure_registry.load_company_template(company_id))
    return {
        "success": True,
        "company_id": company_id,
        "is_preview": ctx["is_preview"],
        "is_finalized": is_finalized,
        "is_audit_locked": is_audit_locked,
        "is_locked": is_locked,
        "has_company_template": has_company_template,
        "notes": [n.model_dump(mode="json") for n in notes_out],
        "sequence_items": sequence_items_out,
        "catalog": catalog,
        "prior_baseline": catalog.get("prior_baseline", {}),
    }


@app.get("/api/step7/custom-disclosures")
async def get_step7_custom_disclosures():
    """Returns all company custom Disclosure Notes (live-resolved for active run) and the `/` token catalog."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        return {"success": False, "message": "Select a company profile first.", "notes": [], "catalog": {}}
    return _build_custom_disclosures_payload(session.state, comp_id)


@app.post("/api/step7/custom-disclosures")
async def save_step7_custom_disclosure(req: SaveCustomDisclosureRequest):
    """Creates or updates a custom Disclosure Note, validating unique numbering across Disclosures & Notes."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and getattr(session.state, "is_audit_locked", False):
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and getattr(session.state, "is_finalized", False):
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock as a new revision to edit disclosures.")
    _assert_audit_version_editable()

    note_id = req.note_id or f"disc_{uuid.uuid4().hex[:10]}"
    entry_id = f"disc:{note_id}"
    was_initialized = bool(session.state and getattr(session.state, "unified_sequence_initialized", False))
    seq = _get_or_init_unified_sequence(session.state, comp_id, persist=False) if was_initialized else None
    assigned_number = (req.note_number or "").strip()

    if seq is not None:
        existing_entry = next((e for e in seq if e.entry_id == entry_id), None)
        if not assigned_number:
            assigned_number = existing_entry.note_number if existing_entry else UnifiedDisclosureRegistry.next_top_level_number(seq)
        try:
            if existing_entry:
                if normalize_note_number(assigned_number) != normalize_note_number(existing_entry.note_number):
                    seq = UnifiedDisclosureRegistry.renumber_entry(seq, entry_id, assigned_number, cascade_children=True)
            else:
                norm_num = UnifiedDisclosureRegistry.validate_unique_number(seq, entry_id, assigned_number)
                assigned_number = norm_num
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    note_payload = CustomDisclosureNote(
        note_id=note_id,
        company_id=comp_id,
        note_number=assigned_number,
        order_index=req.order_index,
        header_segments=req.header_segments,
        blocks=req.blocks,
    )
    saved = custom_disclosure_manager.save_note(comp_id, note_payload)

    if session.state and not was_initialized:
        # Bootstrap sequence now that the newly created custom note exists, assigning zero collisions
        seq = _get_or_init_unified_sequence(session.state, comp_id, persist=False)

    if seq is not None and session.state:
        existing_entry = next((e for e in seq if e.entry_id == entry_id), None)
        if existing_entry:
            existing_entry.title = saved.title_plain
        else:
            seq.append(UnifiedSequenceEntry(
                entry_id=entry_id,
                item_kind="DISCLOSURE",
                note_number=assigned_number or "1",
                note_id=saved.note_id,
                title=saved.title_plain,
                status="CUSTOM",
                has_template=True,
            ))
        seq = UnifiedDisclosureRegistry.sort_entries(seq)
        session.state.unified_note_sequence = [e.model_dump(mode="json") for e in seq]
        session.state.unified_sequence_initialized = True

    payload = _build_custom_disclosures_payload(session.state, comp_id)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    resolved_saved = next((n for n in payload["notes"] if n["note_id"] == saved.note_id), saved.model_dump(mode="json"))
    bs_data, pl_data = _build_statements_for_state(session.state) if (session.state and session.state.consolidated_tb) else (None, None)
    return {**payload, "saved_note": resolved_saved, "balance_sheet": bs_data, "profit_and_loss": pl_data}


@app.get("/api/step7/custom-disclosures/{note_id}/export-xlsx")
async def export_custom_disclosure_xlsx(
    note_id: str,
    mode: str = "with_numbers",
):
    """Exports an individual Custom Narrative Disclosure to standalone .xlsx ('with_numbers' | 'format_only')."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    payload = _build_custom_disclosures_payload(session.state, comp_id)
    notes_list = payload.get("notes") or []
    disc = next((n for n in notes_list if n.get("note_id") == note_id), None)
    if not disc:
        raise HTTPException(status_code=404, detail=f"Custom disclosure '{note_id}' not found.")

    export_mode = "format_only" if str(mode or "").strip().lower() == "format_only" else "with_numbers"
    from fs_conso.excel.report_writer import ExcelReportWriter
    coa = _resolve_state_coa(session.state, comp_id)
    hierarchy = load_entity_hierarchy_for_company(comp_id)
    fx_table = load_fx_rates_for_company(comp_id, session.state.period if session.state else None)
    prof = company_manager.get_company(comp_id)
    logo_path = company_manager.get_logo_path(comp_id)
    writer = ExcelReportWriter(
        coa,
        hierarchy,
        fx_table,
        company_name=prof.company_name if prof else None,
        logo_path=logo_path,
        rollup_total_placement=_resolve_rollup_placement(session.state, comp_id),
    )

    safe_title = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(disc.get("title_plain") or note_id)).strip("_") or note_id
    suffix = "_Format_Only" if export_mode == "format_only" else "_With_Numbers"
    fname = f"Disclosure_{safe_title}{suffix}.xlsx"
    tmp_path = (config.outputs_dir / fname).resolve()
    if not tmp_path.is_relative_to(config.outputs_dir.resolve()):
        raise HTTPException(status_code=403, detail="Invalid export path.")

    writer.write_single_custom_disclosure_workbook(tmp_path, disc, mode=export_mode)
    return FileResponse(
        path=str(tmp_path),
        filename=fname,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.delete("/api/step7/custom-disclosures/{note_id}")
async def delete_step7_custom_disclosure(note_id: str):
    """Deletes a custom Disclosure Note from the Company Profile and unfinalized run."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and getattr(session.state, "is_audit_locked", False):
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and getattr(session.state, "is_finalized", False):
        raise HTTPException(status_code=403, detail="Run is finalized and locked.")
    _assert_audit_version_editable()

    deleted = custom_disclosure_manager.delete_note(comp_id, note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Disclosure note '{note_id}' not found.")
    if session.state and getattr(session.state, "unified_note_sequence", None):
        target_eid = f"disc:{note_id}"
        session.state.unified_note_sequence = [
            e for e in session.state.unified_note_sequence if e.get("entry_id") != target_eid
        ]
    payload = _build_custom_disclosures_payload(session.state, comp_id)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    bs_data, pl_data = _build_statements_for_state(session.state) if (session.state and session.state.consolidated_tb) else (None, None)
    return {**payload, "balance_sheet": bs_data, "profit_and_loss": pl_data}


@app.post("/api/step7/custom-disclosures/reorder")
async def reorder_step7_custom_disclosures(req: ReorderCustomDisclosuresRequest):
    """Reorders custom Disclosure Notes for the active company."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and (getattr(session.state, "is_audit_locked", False) or getattr(session.state, "is_finalized", False)):
        raise HTTPException(status_code=403, detail="Run is locked.")
    _assert_audit_version_editable()

    custom_disclosure_manager.reorder_notes(comp_id, req.ordered_note_ids)
    payload = _build_custom_disclosures_payload(session.state, comp_id)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    return payload


@app.post("/api/step7/unified-sequence/reorder")
async def reorder_step7_unified_sequence(req: UnifiedSequenceReorderRequest):
    """Moves an item up/down or applies an ordered sequence across Disclosures & Notes and syncs BS/P&L live."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and getattr(session.state, "is_audit_locked", False):
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and getattr(session.state, "is_finalized", False):
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock as a new revision to resequence notes.")
    _assert_audit_version_editable()

    seq = _get_or_init_unified_sequence(session.state, comp_id, persist=False)
    if seq is None:
        raise HTTPException(status_code=403, detail="Run is locked.")

    try:
        if req.entry_id and req.target_entry_id:
            updated = UnifiedDisclosureRegistry.move_to_target(
                seq, req.entry_id, req.target_entry_id, position=req.position or "after"
            )
        elif req.entry_id and req.direction is not None:
            dir_val = -1 if str(req.direction).lower() in ("-1", "up") else (1 if str(req.direction).lower() in ("1", "down") else int(req.direction))
            updated = UnifiedDisclosureRegistry.move_entry(seq, req.entry_id, dir_val)
        elif req.ordered_entry_ids:
            updated = UnifiedDisclosureRegistry.reorder_all_top_level(seq, req.ordered_entry_ids)
        else:
            raise ValueError("Specify entry_id with target_entry_id, direction, or ordered_entry_ids.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if session.state:
        session.state.unified_note_sequence = [e.model_dump(mode="json") for e in updated]
        session.state.unified_sequence_initialized = True
    payload = _build_custom_disclosures_payload(session.state, comp_id)
    bs_data, pl_data = _build_statements_for_state(session.state) if (session.state and session.state.consolidated_tb) else (None, None)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    return {**payload, "balance_sheet": bs_data, "profit_and_loss": pl_data}


@app.post("/api/step7/unified-sequence/renumber")
async def renumber_step7_unified_entry(req: UnifiedSequenceRenumberRequest):
    """Assigns a custom hierarchical number (e.g. '1.1', '3') with duplicate rejection and live BS/P&L sync."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and getattr(session.state, "is_audit_locked", False):
        raise HTTPException(status_code=403, detail="Run is Audit-Locked and permanently sealed.")
    if session.state and getattr(session.state, "is_finalized", False):
        raise HTTPException(status_code=403, detail="Run is finalized and locked. Unlock as a new revision to edit note numbers.")
    _assert_audit_version_editable()

    seq = _get_or_init_unified_sequence(session.state, comp_id, persist=False)
    if seq is None:
        raise HTTPException(status_code=403, detail="Run is locked.")

    try:
        updated = UnifiedDisclosureRegistry.renumber_entry(seq, req.entry_id, req.note_number, cascade_children=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if session.state:
        session.state.unified_note_sequence = [e.model_dump(mode="json") for e in updated]
        session.state.unified_sequence_initialized = True
    payload = _build_custom_disclosures_payload(session.state, comp_id)
    bs_data, pl_data = _build_statements_for_state(session.state) if (session.state and session.state.consolidated_tb) else (None, None)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    return {**payload, "balance_sheet": bs_data, "profit_and_loss": pl_data}


@app.post("/api/step7/unified-sequence/save-template")
async def save_step7_unified_sequence_template():
    """Saves the active run's unified sequence & hierarchical numbers as the Company Template for all future runs."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    seq = _get_or_init_unified_sequence(session.state, comp_id, persist=False)
    if not seq:
        raise HTTPException(status_code=400, detail="No unified disclosure sequence available to save.")

    ctx = get_current_auth_ctx_var()
    actor = (ctx.username if ctx else "") or "admin"
    saved = unified_disclosure_registry.save_company_template(comp_id, seq, saved_by=actor)
    return {
        "success": True,
        "has_company_template": True,
        "updated_at": saved.get("updated_at"),
        "entry_count": len(saved.get("entries") or []),
        "message": "Unified Note & Disclosure sequence saved as Company Template. New runs going forward will auto-apply this layout while existing/prior runs stay intact.",
    }


@app.get("/api/step7/custom-disclosures/catalog")
async def list_custom_disclosures_cross_company_catalog():
    """Lists custom Disclosure Notes saved across other companies for cloning."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    catalog = custom_disclosure_manager.list_catalog(exclude_company_id=comp_id)
    ctx = get_current_auth_ctx_var()
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        catalog = [it for it in catalog if it.get("company_id") in allowed]
    return {
        "success": True,
        "catalog": catalog,
    }


@app.post("/api/step7/custom-disclosures/copy")
async def copy_step7_custom_disclosure(req: CopyCustomDisclosureRequest):
    """Clones a custom Disclosure Note from another company profile into the active company."""
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.source_company_id)
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    if session.state and (getattr(session.state, "is_audit_locked", False) or getattr(session.state, "is_finalized", False)):
        raise HTTPException(status_code=403, detail="Run is locked.")
    _assert_audit_version_editable()

    try:
        copied = custom_disclosure_manager.copy_note(
            source_company_id=req.source_company_id,
            source_note_id=req.source_note_id,
            target_company_id=comp_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    payload = _build_custom_disclosures_payload(session.state, comp_id)
    _sync_step7_to_active_draft(session.state)
    if session.state and session.active_run_id:
        run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    copied_resolved = next((n for n in payload["notes"] if n["note_id"] == copied.note_id), copied.model_dump(mode="json"))
    return {**payload, "copied_note": copied_resolved}


class AnalyzeCustomDisclosureRequest(BaseModel):
    prompt: str = ""
    response_format: str = "auto"  # "auto" | "bullets_2_3" | "paragraph" | "single_sentence"
    note_id: Optional[str] = None
    note_draft: Optional[Dict[str, Any]] = None
    target_context: Optional[str] = None
    include_live_tokens: bool = True


class PreviewDisclosureFormulaRequest(BaseModel):
    formula_expr: str = ""
    formula_bindings: Dict[str, Any] = Field(default_factory=dict)
    value_format: str = "number"
    decimals: int = 2
    show_currency: bool = False
    use_denomination: bool = True
    table_cell_map: Optional[Dict[str, float]] = None


class GenerateDisclosureFormulaRequest(BaseModel):
    instruction: str = ""
    note_id: Optional[str] = None
    table_cell_map: Optional[Dict[str, float]] = None


@app.post("/api/step7/custom-disclosures/analyze")
async def analyze_step7_custom_disclosure(req: AnalyzeCustomDisclosureRequest):
    """On-demand strictly read-only LLM Reasoning Agent for Step 7 Disclosures."""
    from fs_conso.core.disclosure_reasoning_agent import DisclosureReasoningAgent
    from fs_conso.agent.state import AgentNodeTrace

    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")

    ctx_data = _resolve_custom_disclosure_context(session.state, comp_id)
    prof = ctx_data.get("company_profile")
    company_name = (prof.company_name if prof else None) or comp_id.upper()
    rep_curr = (prof.reporting_currency if prof else None) or "INR"

    active_note_dict = req.note_draft
    if active_note_dict is None and req.note_id:
        templates = custom_disclosure_manager.list_notes(comp_id)
        found = next((n for n in templates if n.note_id == req.note_id), None)
        if found:
            resolved_one = resolve_custom_disclosures(
                notes=[found],
                company_profile=prof,
                period=ctx_data["period"],
                run_name=ctx_data["run_name"],
                denomination=ctx_data["denomination"],
                bs_data=ctx_data["bs_data"],
                pl_data=ctx_data["pl_data"],
                cf_state=ctx_data["cf_state"],
                socie_state=ctx_data["socie_state"],
                note_grids=ctx_data["note_grids"],
                is_preview=ctx_data["is_preview"],
                prior_ctx=ctx_data["prior_ctx"],
            )
            active_note_dict = resolved_one[0].model_dump(mode="json") if resolved_one else None

    packet = DisclosureReasoningAgent.build_context_packet(
        company_name=company_name,
        reporting_currency=rep_curr,
        denomination=ctx_data["denomination"],
        current_run_id=session.active_run_id,
        current_run_name=ctx_data["run_name"],
        current_period=ctx_data["period"],
        bs_data=ctx_data["bs_data"],
        pl_data=ctx_data["pl_data"],
        cf_state=ctx_data["cf_state"],
        note_grids=ctx_data["note_grids"],
        journal_entries=getattr(session.state, "journal_entries", None) if session.state else None,
        prior_ctx=ctx_data["prior_ctx"],
        active_note=active_note_dict,
        target_context=req.target_context,
    )

    result = await DisclosureReasoningAgent.analyze(
        prompt=req.prompt,
        response_format=req.response_format,
        context_packet=packet,
        include_live_tokens=bool(req.include_live_tokens),
    )

    # Record internal AgentNodeTrace & token usage without touching any financial figures
    tok = result.get("token_usage") or {}
    if session.state and tok.get("total_tokens"):
        try:
            session.state.agent_traces.append(
                AgentNodeTrace(
                    node_id="disclosure_reasoning_agent",
                    agent_role="DisclosureReasoningAgent",
                    status="SUCCESS" if result.get("in_scope", True) else "WARNING",
                    execution_time_ms=float(result.get("execution_time_ms") or 0.0),
                    input_summary={"note_id": req.note_id, "response_format": req.response_format},
                    output_summary={"bullets_count": len(result.get("bullets") or []), "in_scope": result.get("in_scope", True)},
                    decisions_count=len(result.get("bullets") or []),
                    token_usage=tok,
                    details="Read-only Disclosure Reasoning Agent variance analysis.",
                )
            )
            tu = session.state.token_usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            tu["prompt_tokens"] = int(tu.get("prompt_tokens", 0)) + int(tok.get("prompt_tokens", 0))
            tu["completion_tokens"] = int(tu.get("completion_tokens", 0)) + int(tok.get("completion_tokens", 0))
            tu["total_tokens"] = int(tu.get("total_tokens", 0)) + int(tok.get("total_tokens", 0))
            session.state.token_usage = tu
            if session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
        except Exception:
            pass

    can_see_tel = _can_view_telemetry(get_current_auth_ctx_var())
    resp_out = {
        "success": bool(result.get("success")),
        "ai_status": result.get("ai_status"),
        "in_scope": result.get("in_scope", True),
        "bullets": result.get("bullets") or [],
        "narrative": result.get("narrative") or "",
        "cited_metrics": result.get("cited_metrics") or [],
        "suggested_blocks": result.get("suggested_blocks") or [],
        "has_live_tokens": bool(result.get("has_live_tokens", False)),
        "prior_baseline": result.get("prior_baseline") or {},
        "error": result.get("error"),
    }
    if can_see_tel and result.get("token_usage"):
        resp_out["telemetry"] = {
            "model_name": result.get("model_name"),
            "token_usage": result.get("token_usage"),
            "cost": result.get("cost"),
            "execution_time_ms": result.get("execution_time_ms"),
        }
    return resp_out


@app.post("/api/step7/custom-disclosures/preview-formula")
async def preview_step7_custom_disclosure_formula(req: PreviewDisclosureFormulaRequest):
    """Deterministically evaluates a draft disclosure `=` formula for live preview before insertion."""
    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")
    ctx = _resolve_custom_disclosure_context(session.state, comp_id)
    res = preview_formula_expression(
        formula_expr=req.formula_expr,
        formula_bindings=req.formula_bindings,
        company_profile=ctx["company_profile"],
        period=ctx["period"],
        denomination=ctx["denomination"],
        bs_data=ctx["bs_data"],
        pl_data=ctx["pl_data"],
        cf_state=ctx["cf_state"],
        socie_state=ctx["socie_state"],
        note_grids=ctx["note_grids"],
        is_preview=ctx["is_preview"],
        prior_ctx=ctx["prior_ctx"],
        table_cell_map=req.table_cell_map,
        tb_state=ctx.get("tb_state"),
        value_format=req.value_format or "number",
        decimals=max(0, min(6, int(req.decimals if req.decimals is not None else 2))),
        show_currency=bool(req.show_currency),
        use_denomination=bool(req.use_denomination),
    )
    return res


@app.post("/api/step7/custom-disclosures/generate-formula")
async def generate_step7_custom_disclosure_formula(req: GenerateDisclosureFormulaRequest):
    """Generates a grounded disclosure FORMULA_EXPR from natural language strictly via Gemini + deterministic preview."""
    from fs_conso.core.disclosure_reasoning_agent import DisclosureReasoningAgent
    from fs_conso.agent.state import AgentNodeTrace

    comp_id = (session.state.company_id if session.state else None) or session.active_company_id
    if not comp_id:
        raise HTTPException(status_code=400, detail="No active company selected.")

    ctx = _resolve_custom_disclosure_context(session.state, comp_id)
    coa = _resolve_state_coa(session.state, comp_id)
    note_catalog_raw = FinancialStatementBuilder.build_coa_note_catalog(coa)
    templates_map = {t.line_item_tag: t for t in disclosure_manager.list_company_disclosures(comp_id)}
    note_catalog = [
        {
            **m,
            "total_cell_ref": (templates_map[m["line_item_tag"]].total_cell_ref if m["line_item_tag"] in templates_map else ""),
        }
        for m in note_catalog_raw
    ]
    catalog = build_slash_token_catalog(
        company_profile=ctx["company_profile"],
        period=ctx["period"],
        run_name=ctx["run_name"],
        denomination=ctx["denomination"],
        bs_data=ctx["bs_data"],
        pl_data=ctx["pl_data"],
        cf_state=ctx["cf_state"],
        socie_state=ctx["socie_state"],
        note_catalog=note_catalog,
        is_preview=ctx["is_preview"],
        prior_ctx=ctx["prior_ctx"],
        tb_state=ctx.get("tb_state"),
        note_grids=ctx["note_grids"],
    )

    ai_res = await DisclosureReasoningAgent.generate_formula(
        instruction=req.instruction,
        catalog=catalog,
        table_cell_map=req.table_cell_map,
    )

    tok = ai_res.get("token_usage") or {}
    if session.state and tok.get("total_tokens"):
        try:
            session.state.agent_traces.append(
                AgentNodeTrace(
                    node_id="disclosure_formula_architect",
                    agent_role="DisclosureReasoningAgent",
                    status="SUCCESS" if ai_res.get("in_scope", True) else "WARNING",
                    execution_time_ms=float(ai_res.get("execution_time_ms") or 0.0),
                    input_summary={"note_id": req.note_id, "instruction_len": len(req.instruction or "")},
                    output_summary={"formula_expr": ai_res.get("formula_expr", ""), "bindings_count": len(ai_res.get("formula_bindings") or {})},
                    decisions_count=len(ai_res.get("formula_bindings") or {}),
                    token_usage=tok,
                    details="Read-only Disclosure Formula Architect generation.",
                )
            )
            tu = session.state.token_usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            tu["prompt_tokens"] = int(tu.get("prompt_tokens", 0)) + int(tok.get("prompt_tokens", 0))
            tu["completion_tokens"] = int(tu.get("completion_tokens", 0)) + int(tok.get("completion_tokens", 0))
            tu["total_tokens"] = int(tu.get("total_tokens", 0)) + int(tok.get("total_tokens", 0))
            session.state.token_usage = tu
            if session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
        except Exception:
            pass

    if not ai_res.get("success"):
        return ai_res

    preview = preview_formula_expression(
        formula_expr=ai_res.get("formula_expr", ""),
        formula_bindings=ai_res.get("formula_bindings") or {},
        company_profile=ctx["company_profile"],
        period=ctx["period"],
        denomination=ctx["denomination"],
        bs_data=ctx["bs_data"],
        pl_data=ctx["pl_data"],
        cf_state=ctx["cf_state"],
        socie_state=ctx["socie_state"],
        note_grids=ctx["note_grids"],
        is_preview=ctx["is_preview"],
        prior_ctx=ctx["prior_ctx"],
        table_cell_map=req.table_cell_map,
        tb_state=ctx.get("tb_state"),
        value_format=ai_res.get("value_format", "number"),
        decimals=int(ai_res.get("decimals", 2)),
        show_currency=bool(ai_res.get("show_currency", False)),
        use_denomination=True,
    )
    can_see_tel = _can_view_telemetry(get_current_auth_ctx_var())
    out = {
        **ai_res,
        "preview": preview,
    }
    if not can_see_tel:
        out.pop("model_name", None)
        out.pop("token_usage", None)
        out.pop("cost", None)
        out.pop("execution_time_ms", None)
    return out


# ============================================================================
# Step 6B: Audit Journal Entries & Pre-Audit / Post-Audit Version Control
# ============================================================================

class JournalEntryPayload(BaseModel):
    entry_type: str = "TRANSACTIONAL"
    entity_scope: str = "GROUP"
    entry_date: Optional[str] = ""
    created_by: str = ""
    audit_ref: Optional[str] = ""
    rationale: str = ""
    # Transactional 1-row shorthand OR multi-line split lines
    debit_account_code: Optional[str] = None
    debit_amount: Optional[float] = None
    credit_account_code: Optional[str] = None
    credit_amount: Optional[float] = None
    lines: Optional[List[Dict[str, Any]]] = None
    # Presentational Move Out Of -> Move Into (1-to-1, 1-to-many SPLIT, or many-to-1 CONSOLIDATE)
    source_account_code: Optional[str] = None
    source_lines: Optional[List[Dict[str, Any]]] = None
    target_account_code: Optional[str] = None
    target_lines: Optional[List[Dict[str, Any]]] = None
    move_mode: Optional[str] = "PARTIAL"
    amount: Optional[float] = None

    @field_validator("debit_amount", "credit_amount", "amount", mode="before")
    @classmethod
    def _validate_finite_amount(cls, v: Any) -> Any:
        if v is None or v == "":
            return None if v == "" else v
        fv = float(v)
        if not math.isfinite(fv) or abs(fv) > 1e15:
            raise ValueError("Amount must be finite and within bounds (<= 1e15).")
        return fv

    @field_validator("lines", "target_lines", "source_lines", mode="before")
    @classmethod
    def _validate_finite_line_amounts(cls, v: Any) -> Any:
        if not v:
            return v
        if not isinstance(v, list):
            raise ValueError("Lines payload must be a list.")
        for item in v:
            if not isinstance(item, dict):
                raise ValueError("Each line item must be an object.")
            for k in ("debit", "credit", "amount", "actual_debit", "actual_credit"):
                if item.get(k) not in (None, ""):
                    fv = float(item[k])
                    if not math.isfinite(fv) or abs(fv) > 1e15:
                        raise ValueError(f"Line field '{k}' must be finite and within bounds.")
        return v


class ReverseJournalEntryPayload(BaseModel):
    created_by: str = "Auditor"
    rationale: Optional[str] = ""
    reverse_mode: Literal["FULL", "PARTIAL"] = "FULL"
    reversal_mode: Optional[Literal["FULL", "PARTIAL"]] = None
    partial_amount: Optional[float] = None

    @field_validator("partial_amount", mode="before")
    @classmethod
    def _validate_partial_amt(cls, v: Any) -> Any:
        if v is None or v == "":
            return None
        fv = float(v)
        if not math.isfinite(fv) or abs(fv) > 1e15:
            raise ValueError("Partial reversal amount must be finite and within bounds.")
        return fv


class FreezeAuditVersionPayload(BaseModel):
    frozen_by: str = "Auditor"
    freeze_note: Optional[str] = ""


class SelectAuditVersionPayload(BaseModel):
    version_num: int


def _step6_context_objects():
    if not session.state or not session.state.consolidated_tb:
        raise HTTPException(status_code=400, detail="Run Step 6 Consolidated Trial Balance first before managing journal entries.")
    comp_id = session.state.company_id or session.active_company_id
    coa = load_coa_for_company(comp_id)
    hierarchy = load_entity_hierarchy_for_company(comp_id)
    prof = company_manager.get_company(comp_id) if comp_id else None
    valid_entities = list(getattr(session.state.consolidated_tb, "entity_codes", []) or [])
    return comp_id, coa, hierarchy, prof, valid_entities


def _step6_response_payload(comp_id: str, coa: Any, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = session.state
    ctb = st.consolidated_tb
    hierarchy = load_entity_hierarchy_for_company(comp_id) if comp_id else None
    prof = company_manager.get_company(comp_id) if comp_id else None
    # For COA dropdown balances, read active version's consolidated TB
    coa_options = JournalEntryEngine.build_coa_account_options(coa, ctb, entity_scope="GROUP")
    entity_tb_accounts, entity_currencies, entity_fx_rates, rep_curr = JournalEntryEngine.build_entity_tb_account_options(
        state=st, coa=coa, hierarchy=hierarchy, company_profile=prof
    )
    # Also compute per-entity balances per code for dynamic scope switching in UI
    ent_codes = list(getattr(ctb, "entity_codes", []) or [])
    bal_by_scope: Dict[str, Dict[str, float]] = {"GROUP": {}}
    for ec in ent_codes:
        bal_by_scope[ec] = {}
    if ctb and ctb.rows:
        for r in ctb.rows:
            code = str(r.account_code or "").strip()
            bal_by_scope["GROUP"][code] = round(float(r.consolidated_total or 0.0), 2)
            for ec in ent_codes:
                b = float((r.entity_balances or {}).get(ec, 0.0) or 0.0)
                el = float((r.entity_eliminations or {}).get(ec, 0.0) or 0.0)
                je_b = float((getattr(r, "entity_journal_adjustments", None) or {}).get(ec, 0.0) or 0.0)
                bal_by_scope[ec][code] = round(b + el + je_b, 2)

    draft_ver = getattr(st, "current_draft_version", None)
    is_run_locked = bool(getattr(st, "is_finalized", False) or getattr(st, "is_audit_locked", False))
    entries_out = []
    for je in (getattr(st, "journal_entries", None) or []):
        d = je.model_dump() if hasattr(je, "model_dump") else je.dict()
        non_fctr = [ln for ln in (je.lines or []) if not getattr(ln, "is_fctr_plug", False)]
        orig_mag = round(
            float(getattr(je, "actual_total_debit", 0.0) or 0.0)
            if float(getattr(je, "actual_total_debit", 0.0) or 0.0) > 0
            else sum(float(l.debit or 0.0) for l in non_fctr),
            2,
        )
        rev_cum = round(float(getattr(je, "reversed_amount_total", 0.0) or 0.0), 2)
        rem_rev = round(max(0.0, orig_mag - rev_cum), 2)
        d["original_magnitude"] = orig_mag
        d["remaining_reversible_amount"] = rem_rev
        d["is_locked"] = (je.status != "DRAFT") or (draft_ver is None) or (int(je.version) != int(draft_ver)) or is_run_locked
        d["can_reverse"] = (
            (not is_run_locked)
            and (je.status != "DRAFT")
            and (not je.reversed_by_entry_id)
            and (rem_rev > 0.01)
            and (draft_ver is None or int(je.version) < int(draft_ver))
        )
        entries_out.append(d)

    payload = {
        "success": True,
        "coa_accounts": coa_options,
        "entity_tb_accounts": entity_tb_accounts,
        "entity_currencies": entity_currencies,
        "entity_fx_rates": entity_fx_rates,
        "reporting_currency": rep_curr,
        "balances_by_scope": bal_by_scope,
        "entities": ent_codes,
        "active_audit_version": getattr(st, "active_audit_version", 0),
        "current_draft_version": draft_ver,
        "is_viewing_frozen": _is_active_audit_version_frozen(st),
        "is_run_locked": is_run_locked,
        "versions": _summarize_audit_versions(st),
        "health_checks": _compute_step6_health_checks_safe(st),
        "entries": entries_out,
    }
    if extra:
        payload.update(extra)
    return payload


@app.get("/api/step6/journal-entries")
async def get_step6_journal_entries():
    """Returns Step 6B COA rollup accounts, version history, and audit journal entries."""
    comp_id, coa, _h, _p, _ents = _step6_context_objects()
    return _step6_response_payload(comp_id, coa)


@app.post("/api/step6/journal-entries/validate")
async def validate_step6_journal_entry(req: JournalEntryPayload):
    """Performs live real-time accounting & audit validation checks on a journal entry draft."""
    _comp_id, coa, hierarchy, prof, valid_entities = _step6_context_objects()
    res = JournalEntryEngine.validate_and_build_entry(
        payload=req.model_dump(),
        coa=coa,
        consolidated_tb=session.state.consolidated_tb,
        valid_entities=valid_entities,
        require_author_and_rationale=True,
        state=session.state,
        hierarchy=hierarchy,
        company_profile=prof,
    )
    return {
        "success": True,
        "valid": res["valid"],
        "errors": res["errors"],
        "warnings": res["warnings"],
        "checks": res["checks"],
        "presentational_meta": res["presentational_meta"],
        "actual_currency": res.get("actual_currency", ""),
        "reporting_currency": res.get("reporting_currency", ""),
        "actual_total_debit": res.get("actual_total_debit", 0.0),
        "actual_total_credit": res.get("actual_total_credit", 0.0),
        "fctr_amount": res.get("fctr_amount", 0.0),
        "total_debit": res["total_debit"],
        "total_credit": res["total_credit"],
    }


@app.post("/api/step6/journal-entries")
async def create_step6_journal_entry(req: JournalEntryPayload):
    """Creates a Transactional or Presentational journal entry, auto-locking Pre-Audit on first entry."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            je, snap = JournalEntryEngine.add_journal_entry(
                state=session.state,
                payload=req.model_dump(),
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
                valid_entities=valid_entities,
            )
            _log_event(
                session.state,
                "Audit Journal Entry",
                "Step6BJournalEngine",
                f"Posted {je.entry_type} {je.entry_id} (v{je.version}.0)",
                "PASSED",
                f"By {je.created_by} | Scope: {je.entity_scope} | Rationale: {je.rationale}",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(
        comp_id,
        coa,
        extra={"entry": je.model_dump(), "version_snapshot": snap.version_label},
    )


@app.put("/api/step6/journal-entries/{entry_id}")
async def update_step6_journal_entry(entry_id: str, req: JournalEntryPayload):
    """Updates a draft journal entry in the active editable Post-Audit version."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            je, snap = JournalEntryEngine.update_journal_entry(
                state=session.state,
                entry_id=entry_id,
                payload=req.model_dump(),
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
                valid_entities=valid_entities,
            )
            _log_event(
                session.state,
                "Audit Journal Entry",
                "Step6BJournalEngine",
                f"Updated {je.entry_id} (v{je.version}.0)",
                "PASSED",
                f"By {je.created_by} | Rationale: {je.rationale}",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"entry": je.model_dump()})


@app.delete("/api/step6/journal-entries/{entry_id}")
async def delete_step6_journal_entry(entry_id: str):
    """Deletes a draft journal entry from the active editable Post-Audit version."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            JournalEntryEngine.delete_journal_entry(
                state=session.state,
                entry_id=entry_id,
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
            )
            _log_event(
                session.state,
                "Audit Journal Entry",
                "Step6BJournalEngine",
                f"Deleted draft entry {entry_id}",
                "PASSED",
                "Removed draft entry and recomputed Post-Audit Consolidated TB & Statements.",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa)


@app.post("/api/step6/journal-entries/{entry_id}/reverse")
async def reverse_step6_journal_entry(entry_id: str, req: ReverseJournalEntryPayload):
    """Posts a 1-click mirror reversal in the active Draft version for a locked prior-version entry."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            rev_je, _snap = JournalEntryEngine.reverse_journal_entry(
                state=session.state,
                entry_id=entry_id,
                author=req.created_by,
                rationale=req.rationale or "",
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
                reverse_mode=(req.reversal_mode or req.reverse_mode),
                partial_amount=req.partial_amount,
            )
            _log_event(
                session.state,
                "Audit Journal Entry",
                "Step6BJournalEngine",
                f"Reversed {entry_id} via {rev_je.entry_id} (v{rev_je.version}.0)",
                "PASSED",
                f"By {rev_je.created_by} | Rationale: {rev_je.rationale}",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"entry": rev_je.model_dump()})


@app.post("/api/step6/versions/freeze")
async def freeze_step6_audit_version(req: FreezeAuditVersionPayload):
    """Freezes the current Post-Audit Draft version (TB + all 5 Step 7 tabs) immutably."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            snap = JournalEntryEngine.freeze_active_version(
                state=session.state,
                author=req.frozen_by,
                note=req.freeze_note or "",
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
            )
            _log_event(
                session.state,
                "Version Control",
                "Step6BVersionController",
                f"Froze {snap.version_label}",
                "PASSED",
                f"Frozen by {snap.frozen_by}: {snap.freeze_note}",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"frozen_version": snap.version_num})


@app.post("/api/step6/versions/new")
async def create_next_step6_audit_version():
    """Starts the next Post-Audit Draft version (v2.0, v3.0, ...) preserving prior entries as locked history."""
    _assert_run_not_finalized()
    comp_id, coa, hierarchy, prof, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            snap = JournalEntryEngine.start_next_version(
                state=session.state,
                coa=coa,
                hierarchy=hierarchy,
                company_profile=prof,
            )
            _log_event(
                session.state,
                "Version Control",
                "Step6BVersionController",
                f"Opened {snap.version_label} (Draft)",
                "PASSED",
                "Carries prior frozen entries as locked history.",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"new_version": snap.version_num})


@app.post("/api/step6/versions/select")
async def select_step6_audit_version(req: SelectAuditVersionPayload):
    """Switches the active view across Step 6A and all 5 Step 7 tabs to Pre-Audit or any Post-Audit version."""
    comp_id, coa, _h, _p, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            snap = JournalEntryEngine.apply_version_to_state_view(session.state, int(req.version_num))
            is_sealed = bool(getattr(session.state, "is_finalized", False) or getattr(session.state, "is_audit_locked", False))
            if comp_id and session.active_run_id and not is_sealed:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"selected_version": snap.version_num})


@app.post("/api/step6/versions/discard-draft")
async def discard_step6_draft_version():
    """Discards all un-frozen Draft journal entries and reverts cleanly to the latest Frozen version."""
    _assert_run_not_finalized()
    comp_id, coa, _h, _p, _valid_entities = _step6_context_objects()
    try:
        async with pipeline_lock:
            snap = JournalEntryEngine.discard_draft_version(session.state, coa=coa)
            _log_event(
                session.state,
                "Version Control",
                "Step6BVersionController",
                f"Discarded Draft and reverted to {snap.version_label}",
                "PASSED",
                "Unfrozen draft entries cleared; active view restored to latest frozen version.",
                "DETERMINISTIC",
            )
            if comp_id and session.active_run_id:
                run_manager.save_run_state(comp_id, session.active_run_id, session.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _step6_response_payload(comp_id, coa, extra={"selected_version": snap.version_num})


@app.get("/api/step6/row-lineage/{account_code}")
async def get_step6_row_lineage(account_code: str):
    """Returns full Step 2 -> Step 3 -> Step 4 -> Step 5 -> Step 6B lineage breakdown for one Consolidated TB account."""
    comp_id, coa, _h, _p, _valid_entities = _step6_context_objects()
    try:
        lineage = JournalEntryEngine.build_row_lineage_breakdown(session.state, coa, account_code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": True, **lineage}


@app.get("/api/step6/compare")
async def compare_step6_audit_version(against: int = 0):
    """Returns baseline figures from a target audit version (e.g. 0=Pre-Audit, 1=v1.0) for side-by-side comparison."""
    from fs_conso.core.aggregator import ConsolidatedTrialBalance

    _comp_id, coa, hierarchy, _prof, _valid = _step6_context_objects()
    if _comp_id:
        coa = _resolve_company_coa(_comp_id)
    st = session.state
    snap = (getattr(st, "audit_versions", None) or {}).get(str(int(against)))
    if not snap:
        raise HTTPException(status_code=404, detail=f"Version {against} snapshot not found on this run.")

    tb_by_code: Dict[str, float] = {}
    ctb = getattr(snap, "consolidated_tb", None)
    ctb_rows = ctb.get("rows") if isinstance(ctb, dict) else getattr(ctb, "rows", None)
    if ctb_rows:
        for r in ctb_rows:
            code = str(r.get("account_code") if isinstance(r, dict) else getattr(r, "account_code", "") or "").strip()
            tot = float((r.get("consolidated_total") if isinstance(r, dict) else getattr(r, "consolidated_total", 0.0)) or 0.0)
            if code:
                tb_by_code[code] = tot

    def _stmt_map(stmt: Optional[Dict[str, Any]]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for r in ((stmt or {}).get("rows") or []):
            vals = r.get("values") or {}
            key = str(r.get("tag") or r.get("coa_code") or r.get("title") or "").strip()
            if key:
                out[key] = float(vals.get("consolidated_net", vals.get("Consolidated Net", 0.0)) or 0.0)
        return out

    # Rebuild BS/PL dynamically with the same active COA + EntityHierarchy as Step 7 so historical baselines compare apples-to-apples
    bs_stmt = None
    pl_stmt = None
    if ctb is not None:
        try:
            ctb_obj = ConsolidatedTrialBalance(**ctb) if isinstance(ctb, dict) else ctb
            bs_stmt = FinancialStatementBuilder.build_balance_sheet(ctb_obj, coa=coa, entity_hierarchy=hierarchy)
            pl_stmt = FinancialStatementBuilder.build_profit_and_loss(ctb_obj, coa=coa, entity_hierarchy=hierarchy)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning(f"Step 6 compare statement rebuild failed for v{against}: {exc}")
            bs_stmt = None
            pl_stmt = None
    fs = getattr(snap, "financial_statements", None) or {}
    return {
        "success": True,
        "against_version": int(snap.version_num),
        "against_label": snap.version_label,
        "tb_by_code": tb_by_code,
        "bs_by_tag": _stmt_map(bs_stmt if bs_stmt is not None else fs.get("balance_sheet")),
        "pl_by_tag": _stmt_map(pl_stmt if pl_stmt is not None else fs.get("profit_and_loss")),
    }
