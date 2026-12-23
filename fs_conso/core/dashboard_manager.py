"""Per-Company & Portfolio Dashboard Persistence Manager with Certified Preset Seeding.

Enforces strict workspace isolation (zero cross-company fallback scans), atomic file writes,
certified preset protection, pinning invariants, and safe cloning/creation.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.models.dashboard import (
    CloneDashboardRequest,
    CreateDashboardRequest,
    DashboardDefinition,
    DashboardScope,
    DashboardThemeConfig,
    DashboardWidgetConfig,
    MAX_DASHBOARDS_PER_SCOPE,
    THEME_PRESETS,
    UpdateDashboardRequest,
)


_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_DASH_LOCK = threading.Lock()


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


def _preset_theme(preset_key: str) -> DashboardThemeConfig:
    raw = (THEME_PRESETS.get(preset_key) or THEME_PRESETS["kpmg_light"])["theme"]
    return DashboardThemeConfig(**copy.deepcopy(raw))


def _build_company_presets(company_id: str) -> List[DashboardDefinition]:
    now = _now_str()
    return [
        DashboardDefinition(
            dashboard_id="preset_conso_overview",
            scope="COMPANY",
            company_id=company_id,
            name="Group Consolidation Overview",
            description="Unified close status, 7-stage funnel, financial highlights, trends, exceptions & subsidiary contribution.",
            persona="CFO",
            is_certified=True,
            is_pinned=False,
            order_index=1,
            schema_version=6,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_ov_close",
                    widget_type="kpi_strip_close",
                    title="Consolidation Perimeter & Completion",
                    subtitle="Entity readiness & pipeline progress",
                    x=0, y=0, w=12, h=1,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ov_funnel",
                    widget_type="pipeline_stage_funnel",
                    title="Consolidation Process — Stage Progress",
                    subtitle="Dynamic StepRegistry execution funnel",
                    x=0, y=1, w=8, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ov_fin",
                    widget_type="financial_highlights_card",
                    title="Financial Highlights — Consolidated",
                    subtitle="Revenue, PAT, Assets, Liabilities & Equity",
                    x=8, y=1, w=4, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ov_trend",
                    widget_type="revenue_pat_trend",
                    title="Revenue & PAT Trend",
                    subtitle="Trajectory across completed consolidation runs",
                    x=0, y=3, w=8, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ov_exc",
                    widget_type="exceptions_alerts_panel",
                    title="Exceptions & Alerts",
                    subtitle="Click any item to jump directly to resolution",
                    x=8, y=3, w=4, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ov_subs",
                    widget_type="subsidiary_contribution_table",
                    title="Subsidiaries — Financial Contribution",
                    subtitle="Ownership, Revenue, PAT, % Group Share & Status (Click row to cross-filter)",
                    x=0, y=6, w=12, h=3,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
        DashboardDefinition(
            dashboard_id="preset_cfo_executive",
            scope="COMPANY",
            company_id=company_id,
            name="Group CFO Executive",
            description="Consolidated financial performance, multi-period trajectory, subsidiary share, and AI brief.",
            persona="CFO",
            is_certified=True,
            is_pinned=False,
            order_index=2,
            schema_version=6,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_cfo_kpis",
                    widget_type="kpi_strip_financials",
                    title="Financial Highlights — Consolidated",
                    subtitle="Primary statement figures & period deltas",
                    x=0, y=0, w=12, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_cfo_trend",
                    widget_type="revenue_pat_trend",
                    title="Revenue & Net Profit (PAT) Trend",
                    subtitle="Trajectory across completed consolidation runs",
                    x=0, y=2, w=7, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_cfo_bs",
                    widget_type="bs_composition_donut",
                    title="Balance Sheet Structure",
                    subtitle="Assets vs. Equity & Liabilities tie-out",
                    x=7, y=2, w=5, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_cfo_subs",
                    widget_type="subsidiary_contribution_table",
                    title="Subsidiary Financial Contribution",
                    subtitle="Click any row to cross-filter dashboard",
                    x=0, y=5, w=8, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_cfo_ai",
                    widget_type="ai_executive_brief",
                    title="AI Executive Brief",
                    subtitle="On-demand Gemini synthesis over verified run metrics",
                    x=8, y=5, w=4, h=3,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
        DashboardDefinition(
            dashboard_id="preset_close_controller",
            scope="COMPANY",
            company_id=company_id,
            name="Command Center",
            description="Executive CFO & Controller cockpit: Financial tie-out, pipeline funnel, stage spend/ROI, audit readiness & entity matrix.",
            persona="CONTROLLER",
            is_certified=True,
            is_pinned=True,
            order_index=0,
            schema_version=6,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_ctrl_hero",
                    widget_type="command_hero_strip",
                    title="Executive Financial & Close Command",
                    subtitle="Consolidated tie-out, perimeter completion, audit seal & run unit economics",
                    x=0, y=0, w=12, h=1,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_funnel",
                    widget_type="pipeline_stage_funnel",
                    title="Consolidation Stage Progress",
                    subtitle="Dynamic StepRegistry pipeline gates (Click any stage to inspect)",
                    x=0, y=1, w=8, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_exc",
                    widget_type="exceptions_alerts_panel",
                    title="Exceptions & Materiality Risk",
                    subtitle="Actionable close blockers & monetary exposure at risk",
                    x=8, y=1, w=4, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_cost_roi",
                    widget_type="stage_cost_roi_card",
                    title="Stage Spend, Speed & Automation ROI",
                    subtitle="2-path provenance, touchless close % & per-stage cost attribution",
                    x=0, y=3, w=7, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_audit_deliv",
                    widget_type="audit_deliverables_card",
                    title="Audit Readiness & Statutory Pack",
                    subtitle="StrictTeacher verification, Pre/Post-Audit impact & Step 7 deliverables",
                    x=7, y=3, w=5, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_matrix",
                    widget_type="entity_close_matrix",
                    title="Entity Financial & Close Matrix",
                    subtitle="Revenue, PAT, % share, TB, mapping, FCTR & IC status (Click row to filter)",
                    x=0, y=6, w=8, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_ctrl_adj",
                    widget_type="consolidation_adjustments_card",
                    title="Consolidation Adjustments & IC Health",
                    subtitle="Ind AS 110 eliminations, Ind AS 103 goodwill/NCI & Ind AS 21 FX",
                    x=8, y=6, w=4, h=3,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
        DashboardDefinition(
            dashboard_id="preset_finance_controller",
            scope="COMPANY",
            company_id=company_id,
            name="Finance Controller",
            description="Classic operational close tracker: entity readiness, pipeline funnel, blockers, FX FCTR, and IC matching.",
            persona="CONTROLLER",
            is_certified=True,
            is_pinned=False,
            order_index=3,
            schema_version=6,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_fc_kpis",
                    widget_type="kpi_strip_close",
                    title="Close Readiness Overview",
                    subtitle="Entity perimeter & pipeline completion",
                    x=0, y=0, w=12, h=1,
                ),
                DashboardWidgetConfig(
                    widget_id="w_fc_funnel",
                    widget_type="pipeline_stage_funnel",
                    title="Consolidation Stage Progress",
                    subtitle="Dynamic StepRegistry pipeline gates",
                    x=0, y=1, w=8, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_fc_exc",
                    widget_type="exceptions_alerts_panel",
                    title="Exceptions & Blockers",
                    subtitle="Click any item to jump straight to resolution",
                    x=8, y=1, w=4, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_fc_matrix",
                    widget_type="entity_close_matrix",
                    title="Entity Close Matrix",
                    subtitle="Per-entity TB, mapping, FCTR & IC status",
                    x=0, y=3, w=8, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_fc_ic",
                    widget_type="ic_elimination_summary",
                    title="Intercompany Elimination Health",
                    subtitle="Matched vs. tolerance vs. exception pairs",
                    x=0, y=6, w=6, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_fc_fx",
                    widget_type="fctr_currency_breakdown",
                    title="Ind AS 21 Translation & FCTR",
                    subtitle="Foreign currency entities & O620102 reserve",
                    x=6, y=6, w=6, h=2,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
        DashboardDefinition(
            dashboard_id="preset_audit_telemetry",
            scope="COMPANY",
            company_id=company_id,
            name="Audit, Governance & AI Telemetry",
            description="StrictTeacher quality pillars, Pre/Post-Audit JE bridge, 2-path provenance & token cost.",
            persona="AUDIT",
            is_certified=True,
            is_pinned=False,
            order_index=4,
            schema_version=6,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_aud_score",
                    widget_type="audit_readiness_card",
                    title="Audit Readiness & Quality Pillars",
                    subtitle="StrictTeacherAuditor 100-pt verification & seal",
                    x=0, y=0, w=6, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_aud_tel",
                    widget_type="ai_telemetry_cost_card",
                    title="AI Token & Cost Telemetry",
                    subtitle="Internal model consumption, USD/INR cost & latency",
                    x=6, y=0, w=6, h=3,
                ),
                DashboardWidgetConfig(
                    widget_id="w_aud_prov",
                    widget_type="mapping_provenance_split",
                    title="COA Mapping Provenance (2-Path)",
                    subtitle="Deterministic Match vs. AI Agent vs. Unmapped",
                    x=0, y=3, w=6, h=2,
                ),
                DashboardWidgetConfig(
                    widget_id="w_aud_je",
                    widget_type="pre_post_audit_bridge",
                    title="Pre-Audit vs. Post-Audit Bridge",
                    subtitle="Step 6B journal adjustments & reclassifications",
                    x=6, y=3, w=6, h=2,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
    ]


def _build_portfolio_presets() -> List[DashboardDefinition]:
    now = _now_str()
    return [
        DashboardDefinition(
            dashboard_id="preset_portfolio_overview",
            scope="PORTFOLIO",
            company_id=None,
            name="Firm Engagement Portfolio",
            description="Cross-client engagement status, active blockers, audit locks, and aggregate AI telemetry.",
            persona="PORTFOLIO",
            is_certified=True,
            is_pinned=True,
            order_index=0,
            theme=_preset_theme("kpmg_light"),
            widgets=[
                DashboardWidgetConfig(
                    widget_id="w_port_kpis",
                    widget_type="portfolio_kpis",
                    title="Firm Engagement KPIs",
                    subtitle="All client workspaces at a glance",
                    x=0, y=0, w=12, h=1,
                ),
                DashboardWidgetConfig(
                    widget_id="w_port_tbl",
                    widget_type="portfolio_clients_table",
                    title="Client Engagements Directory",
                    subtitle="Click any client row to inspect its dashboards",
                    x=0, y=1, w=12, h=4,
                ),
            ],
            created_at=now,
            updated_at=now,
        ),
    ]


class DashboardManager:
    """Manages per-company and portfolio dashboard definitions on disk."""

    def __init__(
        self,
        company_mgr: Optional[CompanyManager] = None,
        portfolio_dir: Optional[Path] = None,
    ):
        self.company_manager = company_mgr or default_company_manager
        self._portfolio_dir_override = portfolio_dir

    @staticmethod
    def _validate_id(raw_id: str, label: str = "dashboard_id") -> str:
        clean = str(raw_id or "").strip()
        if not clean or ".." in clean or not _SAFE_ID_RE.match(clean):
            raise ValueError(f"Invalid {label} '{raw_id}'.")
        return clean

    def _portfolio_dir(self) -> Path:
        pdir = (
            self._portfolio_dir_override
            if self._portfolio_dir_override is not None
            else (self.company_manager.workspaces_dir.parent / "portfolio_dashboards")
        ).resolve()
        pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    def _company_dashboards_dir(self, company_id: str) -> tuple[str, Path]:
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")
        cdir = self.company_manager._company_dir(prof.company_id).resolve()
        ddir = (cdir / "dashboards").resolve()
        if not ddir.is_relative_to(cdir):
            raise ValueError("Directory traversal detected in dashboards path.")
        ddir.mkdir(parents=True, exist_ok=True)
        return prof.company_id, ddir

    def _scope_dir(self, scope: DashboardScope, company_id: Optional[str]) -> tuple[Optional[str], Path]:
        if scope == "PORTFOLIO":
            return None, self._portfolio_dir()
        if not company_id:
            raise ValueError("company_id is required for COMPANY dashboard scope.")
        return self._company_dashboards_dir(company_id)

    def _dashboard_file(self, scope: DashboardScope, company_id: Optional[str], dashboard_id: str) -> tuple[Optional[str], Path]:
        clean_id = self._validate_id(dashboard_id)
        resolved_cid, base_dir = self._scope_dir(scope, company_id)
        target = (base_dir / f"{clean_id}.json").resolve()
        if not target.is_relative_to(base_dir):
            raise ValueError("Directory traversal detected in dashboard file path.")
        return resolved_cid, target

    def _ensure_presets_seeded(self, scope: DashboardScope, company_id: Optional[str]) -> None:
        resolved_cid, base_dir = self._scope_dir(scope, company_id)
        presets = _build_portfolio_presets() if scope == "PORTFOLIO" else _build_company_presets(resolved_cid or "")
        existing_files = list(base_dir.glob("*.json"))
        has_any_pinned = False
        has_custom_pinned = False
        for ef in existing_files:
            try:
                raw = json.loads(ef.read_text(encoding="utf-8"))
                if raw.get("is_pinned"):
                    has_any_pinned = True
                    if not raw.get("is_certified"):
                        has_custom_pinned = True
            except Exception:
                continue

        for p in presets:
            p.schema_version = 6
            target = base_dir / f"{p.dashboard_id}.json"
            if not target.exists():
                if has_any_pinned and p.is_pinned:
                    p.is_pinned = False
                _atomic_write_json(target, p.model_dump())
            else:
                try:
                    existing_raw = json.loads(target.read_text(encoding="utf-8"))
                    if existing_raw.get("is_certified") and int(existing_raw.get("schema_version", 1)) < 6:
                        if has_custom_pinned:
                            p.is_pinned = False
                        _atomic_write_json(target, p.model_dump())
                except Exception:
                    pass

    def list_dashboards(self, scope: DashboardScope, company_id: Optional[str] = None) -> List[DashboardDefinition]:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            _, base_dir = self._scope_dir(scope, company_id)
            out: List[DashboardDefinition] = []
            for f in base_dir.glob("*.json"):
                try:
                    raw = json.loads(f.read_text(encoding="utf-8"))
                    dash = DashboardDefinition(**raw)
                    out.append(dash)
                except Exception:
                    continue
            out.sort(key=lambda d: (0 if d.is_certified else 1, d.order_index, d.name.lower()))
            return out

    def get_dashboard(self, scope: DashboardScope, company_id: Optional[str], dashboard_id: str) -> Optional[DashboardDefinition]:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            resolved_cid, target = self._dashboard_file(scope, company_id, dashboard_id)
            if not target.exists():
                return None
            raw = json.loads(target.read_text(encoding="utf-8"))
            dash = DashboardDefinition(**raw)
            if scope == "COMPANY" and str(dash.company_id or "").lower() != str(resolved_cid or "").lower():
                return None
            return dash

    def create_dashboard(self, req: CreateDashboardRequest) -> DashboardDefinition:
        with _DASH_LOCK:
            self._ensure_presets_seeded(req.scope, req.company_id)
            resolved_cid, base_dir = self._scope_dir(req.scope, req.company_id)

            existing = []
            for f in base_dir.glob("*.json"):
                try:
                    existing.append(DashboardDefinition(**json.loads(f.read_text(encoding="utf-8"))))
                except Exception:
                    continue

            custom_count = sum(1 for d in existing if not d.is_certified)
            if custom_count >= MAX_DASHBOARDS_PER_SCOPE:
                raise ValueError(f"Maximum limit of {MAX_DASHBOARDS_PER_SCOPE} custom dashboards reached for this scope.")

            widgets: List[DashboardWidgetConfig] = list(req.widgets or [])
            theme = req.theme or _preset_theme("kpmg_light")

            if req.template_id:
                tmpl_id = self._validate_id(req.template_id, "template_id")
                tmpl_file = (base_dir / f"{tmpl_id}.json").resolve()
                if tmpl_file.is_relative_to(base_dir) and tmpl_file.exists():
                    tmpl = DashboardDefinition(**json.loads(tmpl_file.read_text(encoding="utf-8")))
                    if not widgets:
                        widgets = [DashboardWidgetConfig(**w.model_dump()) for w in tmpl.widgets]
                    if req.theme is None:
                        theme = DashboardThemeConfig(**tmpl.theme.model_dump())

            dash_id = f"dash_{uuid.uuid4().hex[:10]}"
            now = _now_str()
            next_order = (max((d.order_index for d in existing), default=-1) + 1)

            if req.pin_as_default:
                for d in existing:
                    if d.is_pinned:
                        d.is_pinned = False
                        _atomic_write_json(base_dir / f"{d.dashboard_id}.json", d.model_dump())

            new_dash = DashboardDefinition(
                dashboard_id=dash_id,
                scope=req.scope,
                company_id=resolved_cid,
                name=req.name,
                description=req.description,
                persona="CUSTOM",
                is_certified=False,
                is_pinned=req.pin_as_default,
                order_index=next_order,
                theme=theme,
                widgets=widgets,
                created_at=now,
                updated_at=now,
            )
            _atomic_write_json(base_dir / f"{dash_id}.json", new_dash.model_dump())
            return new_dash

    def update_dashboard(
        self,
        scope: DashboardScope,
        company_id: Optional[str],
        dashboard_id: str,
        req: UpdateDashboardRequest,
    ) -> DashboardDefinition:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            _, target = self._dashboard_file(scope, company_id, dashboard_id)
            if not target.exists():
                raise FileNotFoundError(f"Dashboard '{dashboard_id}' not found.")
            dash = DashboardDefinition(**json.loads(target.read_text(encoding="utf-8")))
            if dash.is_certified:
                raise PermissionError("Certified preset dashboards cannot be modified directly. Clone it to customize.")

            if req.name is not None:
                dash.name = req.name
            if req.description is not None:
                dash.description = req.description
            if req.theme is not None:
                dash.theme = req.theme
            if req.widgets is not None:
                dash.widgets = req.widgets
            dash.updated_at = _now_str()

            validated = DashboardDefinition(**dash.model_dump())
            _atomic_write_json(target, validated.model_dump())
            return validated

    def delete_dashboard(self, scope: DashboardScope, company_id: Optional[str], dashboard_id: str) -> None:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            _, base_dir = self._scope_dir(scope, company_id)
            _, target = self._dashboard_file(scope, company_id, dashboard_id)
            if not target.exists():
                raise FileNotFoundError(f"Dashboard '{dashboard_id}' not found.")
            dash = DashboardDefinition(**json.loads(target.read_text(encoding="utf-8")))
            if dash.is_certified:
                raise PermissionError("Certified preset dashboards cannot be deleted.")
            was_pinned = dash.is_pinned
            target.unlink(missing_ok=True)

            if was_pinned:
                # Restore pin to first remaining preset/dashboard
                remaining = []
                for f in base_dir.glob("*.json"):
                    try:
                        remaining.append(DashboardDefinition(**json.loads(f.read_text(encoding="utf-8"))))
                    except Exception:
                        continue
                remaining.sort(key=lambda d: (0 if d.is_certified else 1, d.order_index))
                if remaining:
                    remaining[0].is_pinned = True
                    _atomic_write_json(base_dir / f"{remaining[0].dashboard_id}.json", remaining[0].model_dump())

    def clone_dashboard(
        self,
        scope: DashboardScope,
        company_id: Optional[str],
        dashboard_id: str,
        req: CloneDashboardRequest,
    ) -> DashboardDefinition:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            resolved_cid, base_dir = self._scope_dir(scope, company_id)
            _, src_file = self._dashboard_file(scope, company_id, dashboard_id)
            if not src_file.exists():
                raise FileNotFoundError(f"Dashboard '{dashboard_id}' not found.")

            src = DashboardDefinition(**json.loads(src_file.read_text(encoding="utf-8")))
            existing = []
            for f in base_dir.glob("*.json"):
                try:
                    existing.append(DashboardDefinition(**json.loads(f.read_text(encoding="utf-8"))))
                except Exception:
                    continue
            custom_count = sum(1 for d in existing if not d.is_certified)
            if custom_count >= MAX_DASHBOARDS_PER_SCOPE:
                raise ValueError(f"Maximum limit of {MAX_DASHBOARDS_PER_SCOPE} custom dashboards reached for this scope.")

            clone_name = (req.name or f"{src.name} (Custom)").strip()[:60]
            new_id = f"dash_{uuid.uuid4().hex[:10]}"
            now = _now_str()
            next_order = (max((d.order_index for d in existing), default=-1) + 1)

            cloned_widgets = []
            for idx, w in enumerate(src.widgets):
                wd = w.model_dump()
                wd["widget_id"] = f"{w.widget_id[:36]}_{idx}_{uuid.uuid4().hex[:4]}"
                cloned_widgets.append(DashboardWidgetConfig(**wd))

            cloned = DashboardDefinition(
                dashboard_id=new_id,
                scope=src.scope,
                company_id=resolved_cid,
                name=clone_name,
                description=src.description,
                persona="CUSTOM",
                is_certified=False,
                is_pinned=False,
                order_index=next_order,
                theme=DashboardThemeConfig(**src.theme.model_dump()),
                widgets=cloned_widgets,
                created_at=now,
                updated_at=now,
            )
            _atomic_write_json(base_dir / f"{new_id}.json", cloned.model_dump())
            return cloned

    def pin_dashboard(self, scope: DashboardScope, company_id: Optional[str], dashboard_id: str) -> DashboardDefinition:
        with _DASH_LOCK:
            self._ensure_presets_seeded(scope, company_id)
            _, base_dir = self._scope_dir(scope, company_id)
            _, target = self._dashboard_file(scope, company_id, dashboard_id)
            if not target.exists():
                raise FileNotFoundError(f"Dashboard '{dashboard_id}' not found.")

            pinned_dash: Optional[DashboardDefinition] = None
            for f in base_dir.glob("*.json"):
                try:
                    d = DashboardDefinition(**json.loads(f.read_text(encoding="utf-8")))
                except Exception:
                    continue
                should_pin = (d.dashboard_id == dashboard_id)
                if d.is_pinned != should_pin:
                    d.is_pinned = should_pin
                    _atomic_write_json(f, d.model_dump())
                if should_pin:
                    pinned_dash = d

            if not pinned_dash:
                raise FileNotFoundError(f"Dashboard '{dashboard_id}' not found.")
            return pinned_dash


dashboard_manager = DashboardManager()

