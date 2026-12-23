"""Pydantic v2 models, governed widget catalog, and WCAG-validated theming for Enterprise Dashboards."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

MAX_DASHBOARDS_PER_SCOPE = 25
MAX_WIDGETS_PER_DASHBOARD = 24
MIN_WCAG_AA_RATIO = 4.5

DashboardScope = Literal["COMPANY", "PORTFOLIO"]
DashboardPersona = Literal["CFO", "CONTROLLER", "AUDIT", "PORTFOLIO", "CUSTOM"]
ThemePresetId = Literal["kpmg_light", "kpmg_obsidian", "client_brand", "boardroom_print", "custom"]
ChartPaletteId = Literal["corporate_blue", "patina_gold", "cvd_safe", "monochrome"]

WidgetType = Literal[
    "command_hero_strip",
    "stage_cost_roi_card",
    "audit_deliverables_card",
    "consolidation_adjustments_card",
    "kpi_strip_financials",
    "kpi_strip_close",
    "financial_highlights_card",
    "single_kpi_tile",
    "pipeline_stage_funnel",
    "exceptions_alerts_panel",
    "revenue_pat_trend",
    "bs_composition_donut",
    "subsidiary_contribution_table",
    "entity_close_matrix",
    "fctr_currency_breakdown",
    "ic_elimination_summary",
    "pre_post_audit_bridge",
    "audit_readiness_card",
    "mapping_provenance_split",
    "ai_telemetry_cost_card",
    "ai_executive_brief",
    "portfolio_kpis",
    "portfolio_clients_table",
    "custom_note_card",
]


def _relative_luminance(hex_color: str) -> float:
    """Computes W3C relative luminance for a validated #RRGGBB hex color."""
    clean = str(hex_color).strip().lstrip("#")
    r = int(clean[0:2], 16) / 255.0
    g = int(clean[2:4], 16) / 255.0
    b = int(clean[4:6], 16) / 255.0

    def _chan(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def compute_wcag_contrast_ratio(hex_a: str, hex_b: str) -> float:
    """Returns WCAG 2.1 contrast ratio (1.0 to 21.0) between two #RRGGBB colors."""
    if not _HEX_COLOR_RE.match(str(hex_a or "")) or not _HEX_COLOR_RE.match(str(hex_b or "")):
        return 1.0
    lum_a = _relative_luminance(hex_a)
    lum_b = _relative_luminance(hex_b)
    bright = max(lum_a, lum_b)
    dark = min(lum_a, lum_b)
    return round((bright + 0.05) / (dark + 0.05), 2)


def _validate_hex(val: str, field_name: str) -> str:
    clean = str(val or "").strip()
    if not _HEX_COLOR_RE.match(clean):
        raise ValueError(f"Invalid hex color for '{field_name}': must match #RRGGBB.")
    return clean.upper()


def _sanitize_label(val: Any, max_len: int, field_name: str, allow_empty: bool = False) -> str:
    raw = str(val if val is not None else "")
    cleaned = _CTRL_CHAR_RE.sub("", raw).strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"'{field_name}' cannot be empty.")
    if cleaned and cleaned[0] in ("=", "+", "@"):
        raise ValueError(f"'{field_name}' cannot start with a formula-injection character ('{cleaned[0]}').")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


class DashboardThemeConfig(BaseModel):
    """Strict token-based per-dashboard color scheme (zero raw CSS injection)."""

    model_config = ConfigDict(extra="forbid")

    preset_id: ThemePresetId = "kpmg_light"
    mode: Literal["light", "dark"] = "light"
    canvas_bg: str = "#F8FAFC"
    card_bg: str = "#FFFFFF"
    text_primary: str = "#0F172A"
    text_muted: str = "#64748B"
    primary_accent: str = "#00338D"
    secondary_accent: str = "#0091DA"
    border_color: str = "#E2E8F0"
    chart_palette: ChartPaletteId = "corporate_blue"

    @field_validator(
        "canvas_bg",
        "card_bg",
        "text_primary",
        "text_muted",
        "primary_accent",
        "secondary_accent",
        "border_color",
    )
    @classmethod
    def _check_hex_color(cls, v: str, info: Any) -> str:
        return _validate_hex(v, info.field_name)

    @model_validator(mode="after")
    def _check_wcag_aa(self) -> "DashboardThemeConfig":
        ratio_card = compute_wcag_contrast_ratio(self.card_bg, self.text_primary)
        ratio_canvas = compute_wcag_contrast_ratio(self.canvas_bg, self.text_primary)
        if ratio_card < MIN_WCAG_AA_RATIO:
            raise ValueError(
                f"Primary text contrast on card surface is {ratio_card:.2f}:1, below WCAG AA ({MIN_WCAG_AA_RATIO}:1)."
            )
        if ratio_canvas < MIN_WCAG_AA_RATIO:
            raise ValueError(
                f"Primary text contrast on canvas background is {ratio_canvas:.2f}:1, below WCAG AA ({MIN_WCAG_AA_RATIO}:1)."
            )
        return self


THEME_PRESETS: Dict[str, Dict[str, Any]] = {
    "kpmg_light": {
        "id": "kpmg_light",
        "name": "KPMG Executive White",
        "description": "Seamless portal-matched KPMG Royal Navy & Electric Blue on crisp white.",
        "theme": DashboardThemeConfig(
            preset_id="kpmg_light",
            mode="light",
            canvas_bg="#FFFFFF",
            card_bg="#FFFFFF",
            text_primary="#0F172A",
            text_muted="#64748B",
            primary_accent="#00338D",
            secondary_accent="#0091DA",
            border_color="#E2E8F0",
            chart_palette="corporate_blue",
        ).model_dump(),
    },
    "kpmg_obsidian": {
        "id": "kpmg_obsidian",
        "name": "KPMG Obsidian Dark",
        "description": "Dark-first CFO boardroom mode with crisp high-contrast lacquer surfaces.",
        "theme": DashboardThemeConfig(
            preset_id="kpmg_obsidian",
            mode="dark",
            canvas_bg="#0B0F17",
            card_bg="#111827",
            text_primary="#F8FAFC",
            text_muted="#94A3B8",
            primary_accent="#38BDF8",
            secondary_accent="#D4AF37",
            border_color="#1F2937",
            chart_palette="patina_gold",
        ).model_dump(),
    },
    "client_brand": {
        "id": "client_brand",
        "name": "Patina & Kinpaku Luxury",
        "description": "Warm editorial ivory surface with Verdigris Patina & Kinpaku Gold.",
        "theme": DashboardThemeConfig(
            preset_id="client_brand",
            mode="light",
            canvas_bg="#FAFAF7",
            card_bg="#FFFFFF",
            text_primary="#0C233C",
            text_muted="#475569",
            primary_accent="#0D9488",
            secondary_accent="#B45309",
            border_color="#E5E7EB",
            chart_palette="patina_gold",
        ).model_dump(),
    },
    "boardroom_print": {
        "id": "boardroom_print",
        "name": "Boardroom Monochrome",
        "description": "High-contrast slate & ink palette tuned for statutory packs and CVD safety.",
        "theme": DashboardThemeConfig(
            preset_id="boardroom_print",
            mode="light",
            canvas_bg="#FFFFFF",
            card_bg="#F8FAFC",
            text_primary="#020617",
            text_muted="#475569",
            primary_accent="#1E293B",
            secondary_accent="#0369A1",
            border_color="#CBD5E1",
            chart_palette="cvd_safe",
        ).model_dump(),
    },
}


class WidgetOptions(BaseModel):
    """Typed per-widget configuration options (strict extra=forbid prevents prototype pollution)."""

    model_config = ConfigDict(extra="forbid")

    metric_key: Optional[str] = None
    entity_filter: Optional[str] = None
    row_limit: int = Field(default=10, ge=1, le=100)
    show_delta: bool = True
    markdown_body: str = Field(default="", max_length=1500)
    hide_in_client_safe: bool = False

    @field_validator("metric_key", "entity_filter")
    @classmethod
    def _clean_short_opt(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = _CTRL_CHAR_RE.sub("", str(v)).strip()
        return cleaned[:64] if cleaned else None

    @field_validator("markdown_body")
    @classmethod
    def _clean_markdown(cls, v: str) -> str:
        return _CTRL_CHAR_RE.sub("", str(v or "")).strip()[:1500]


class DashboardWidgetConfig(BaseModel):
    """Single tile placed on the 12-column Bento grid."""

    model_config = ConfigDict(extra="forbid")

    widget_id: str
    widget_type: WidgetType
    title: str = Field(min_length=1, max_length=80)
    subtitle: str = Field(default="", max_length=120)
    x: int = Field(default=0, ge=0, le=11)
    y: int = Field(default=0, ge=0, le=200)
    w: int = Field(default=6, ge=3, le=12)
    h: int = Field(default=2, ge=1, le=5)
    options: WidgetOptions = Field(default_factory=WidgetOptions)

    @field_validator("widget_id")
    @classmethod
    def _check_widget_id(cls, v: str) -> str:
        clean = str(v or "").strip()
        if not _SAFE_ID_RE.match(clean):
            raise ValueError(f"Invalid widget_id '{v}'.")
        return clean

    @field_validator("title")
    @classmethod
    def _check_title(cls, v: str) -> str:
        return _sanitize_label(v, 80, "widget.title")

    @field_validator("subtitle")
    @classmethod
    def _check_subtitle(cls, v: str) -> str:
        return _sanitize_label(v, 120, "widget.subtitle", allow_empty=True)

    @model_validator(mode="after")
    def _clamp_grid_width(self) -> "DashboardWidgetConfig":
        if self.x + self.w > 12:
            self.w = max(3, 12 - self.x)
        return self


class DashboardDefinition(BaseModel):
    """Serializable per-company or portfolio dashboard specification."""

    model_config = ConfigDict(extra="forbid")

    dashboard_id: str
    scope: DashboardScope = "COMPANY"
    company_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    persona: DashboardPersona = "CUSTOM"
    is_certified: bool = False
    is_pinned: bool = False
    order_index: int = Field(default=0, ge=0, le=1000)
    theme: DashboardThemeConfig = Field(default_factory=DashboardThemeConfig)
    widgets: List[DashboardWidgetConfig] = Field(default_factory=list, max_length=MAX_WIDGETS_PER_DASHBOARD)
    schema_version: int = 1
    created_at: str = ""
    updated_at: str = ""

    @field_validator("dashboard_id")
    @classmethod
    def _check_dash_id(cls, v: str) -> str:
        clean = str(v or "").strip()
        if not _SAFE_ID_RE.match(clean):
            raise ValueError(f"Invalid dashboard_id '{v}'.")
        return clean

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _sanitize_label(v, 60, "name")

    @field_validator("description")
    @classmethod
    def _check_desc(cls, v: str) -> str:
        return _sanitize_label(v, 200, "description", allow_empty=True)

    @model_validator(mode="after")
    def _validate_scope_company(self) -> "DashboardDefinition":
        if self.scope == "COMPANY" and not str(self.company_id or "").strip():
            raise ValueError("company_id is required for COMPANY-scoped dashboards.")
        if self.scope == "PORTFOLIO":
            self.company_id = None
        return self


class CreateDashboardRequest(BaseModel):
    """Payload for creating a new custom dashboard."""

    model_config = ConfigDict(extra="forbid")

    scope: DashboardScope = "COMPANY"
    company_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    template_id: Optional[str] = None
    theme: Optional[DashboardThemeConfig] = None
    widgets: Optional[List[DashboardWidgetConfig]] = Field(default=None, max_length=MAX_WIDGETS_PER_DASHBOARD)
    pin_as_default: bool = False

    @field_validator("name")
    @classmethod
    def _check_req_name(cls, v: str) -> str:
        return _sanitize_label(v, 60, "name")

    @field_validator("description")
    @classmethod
    def _check_req_desc(cls, v: str) -> str:
        return _sanitize_label(v, 200, "description", allow_empty=True)


class UpdateDashboardRequest(BaseModel):
    """Payload for updating a custom (non-certified) dashboard."""

    model_config = ConfigDict(extra="forbid")

    company_id: Optional[str] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    description: Optional[str] = Field(default=None, max_length=200)
    theme: Optional[DashboardThemeConfig] = None
    widgets: Optional[List[DashboardWidgetConfig]] = Field(default=None, max_length=MAX_WIDGETS_PER_DASHBOARD)

    @field_validator("name")
    @classmethod
    def _check_upd_name(cls, v: Optional[str]) -> Optional[str]:
        return _sanitize_label(v, 60, "name") if v is not None else None

    @field_validator("description")
    @classmethod
    def _check_upd_desc(cls, v: Optional[str]) -> Optional[str]:
        return _sanitize_label(v, 200, "description", allow_empty=True) if v is not None else None


class CloneDashboardRequest(BaseModel):
    """Payload for cloning a certified or custom dashboard."""

    model_config = ConfigDict(extra="forbid")

    company_id: Optional[str] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def _check_clone_name(cls, v: Optional[str]) -> Optional[str]:
        return _sanitize_label(v, 60, "name") if v is not None else None


class PinDashboardRequest(BaseModel):
    """Payload for pinning a dashboard as the landing default."""

    model_config = ConfigDict(extra="forbid")

    scope: DashboardScope = "COMPANY"
    company_id: Optional[str] = None


class AIBriefRequest(BaseModel):
    """Payload for generating an on-demand Gemini Executive Brief."""

    model_config = ConfigDict(extra="forbid")

    scope: DashboardScope = "COMPANY"
    company_id: Optional[str] = None
    run_id: Optional[str] = None
    audit_version: int = 0
    entity_scope: str = "ALL"
    denomination: str = "units"
    client_safe_mode: bool = False


# Governed Widget Catalog (categorized by analytical intent)
WIDGET_CATALOG: List[Dict[str, Any]] = [
    # Executive Financials
    {
        "widget_type": "kpi_strip_financials",
        "category": "Executive Financials",
        "title": "Financial Highlights Strip",
        "description": "Consolidated Revenue, PBT, PAT (Owners & NCI), Total Assets, Liabilities & Equity, and Cash.",
        "default_w": 12,
        "default_h": 2,
        "min_w": 6,
        "min_h": 1,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "financial_highlights_card",
        "category": "Executive Financials",
        "title": "Financial Highlights — Compact",
        "description": "Compact Revenue & PAT highlights paired with Total Assets, Liabilities & Equity summary.",
        "default_w": 4,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "single_kpi_tile",
        "category": "Executive Financials",
        "title": "Single Metric KPI Tile",
        "description": "Focused North-Star KPI card (Revenue, PAT, Assets, Cash, Entities, or AI Cost).",
        "default_w": 3,
        "default_h": 1,
        "min_w": 3,
        "min_h": 1,
        "scopes": ["COMPANY"],
        "client_safe": True,
        "configurable_metrics": [
            {"key": "revenue", "label": "Consolidated Revenue"},
            {"key": "pbt", "label": "Profit Before Tax (PBT)"},
            {"key": "pat", "label": "Net Profit (PAT)"},
            {"key": "pat_owners", "label": "PAT — Owners"},
            {"key": "pat_nci", "label": "PAT — NCI"},
            {"key": "total_assets", "label": "Total Assets"},
            {"key": "total_equity", "label": "Total Equity"},
            {"key": "total_liabilities", "label": "Total Liabilities"},
            {"key": "cash", "label": "Cash & Equivalents"},
            {"key": "completion_pct", "label": "Close Completion %"},
            {"key": "teacher_score", "label": "Audit Quality Score"},
        ],
    },
    {
        "widget_type": "revenue_pat_trend",
        "category": "Executive Financials",
        "title": "Revenue & PAT Trend",
        "description": "Multi-period dual-axis SVG bar & line trajectory across saved runs and uploaded periods.",
        "default_w": 7,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "bs_composition_donut",
        "category": "Executive Financials",
        "title": "Balance Sheet Structure",
        "description": "Visual composition of Assets vs. Equity & Liabilities with balance-check tie-out indicator.",
        "default_w": 5,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "subsidiary_contribution_table",
        "category": "Executive Financials",
        "title": "Subsidiary Financial Contribution",
        "description": "Ownership %, Revenue, PAT, % Group Share bar, and status. Click any row to cross-filter.",
        "default_w": 12,
        "default_h": 3,
        "min_w": 6,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    # Close & Pipeline Operations
    {
        "widget_type": "command_hero_strip",
        "category": "Close & Pipeline Operations",
        "title": "Executive Command Hero Strip",
        "description": "Unified CFO + Controller strip: Revenue, PAT, Balance Sheet Tie-Out, Perimeter Close, Audit Score & Run Spend/Speed.",
        "default_w": 12,
        "default_h": 1,
        "min_w": 6,
        "min_h": 1,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "kpi_strip_close",
        "category": "Close & Pipeline Operations",
        "title": "Close Readiness Strip",
        "description": "Total Entities, Consolidated/Done count, Pending/Blocked count, and overall progress bar.",
        "default_w": 12,
        "default_h": 1,
        "min_w": 6,
        "min_h": 1,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "pipeline_stage_funnel",
        "category": "Close & Pipeline Operations",
        "title": "Consolidation Stage Progress",
        "description": "Dynamic StepRegistry stage funnel (1..N steps) with completion state and direct step links.",
        "default_w": 8,
        "default_h": 2,
        "min_w": 6,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "exceptions_alerts_panel",
        "category": "Close & Pipeline Operations",
        "title": "Exceptions & Actionable Blockers",
        "description": "Live counts for Unmapped GLs, Unreconciled IC Balances, Missing TBs, Balance Errors & Goodwill HITL.",
        "default_w": 4,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "entity_close_matrix",
        "category": "Close & Pipeline Operations",
        "title": "Entity Close Matrix",
        "description": "Per-subsidiary currency, TB tally status, mapping completion %, FCTR plug, and IC exceptions.",
        "default_w": 8,
        "default_h": 3,
        "min_w": 6,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    # Accounting, FX & Eliminations
    {
        "widget_type": "fctr_currency_breakdown",
        "category": "Accounting, FX & Eliminations",
        "title": "FX Translation & FCTR Reserve",
        "description": "Foreign currency entities, exchange rates applied, and O620102 FCTR plugs under Ind AS 21.",
        "default_w": 6,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "ic_elimination_summary",
        "category": "Accounting, FX & Eliminations",
        "title": "Intercompany Elimination Health",
        "description": "Matched vs. Tolerance vs. Exception IC pairs, eliminated volume, and uneliminated variance.",
        "default_w": 6,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "pre_post_audit_bridge",
        "category": "Accounting, FX & Eliminations",
        "title": "Pre-Audit vs. Post-Audit Bridge",
        "description": "Step 6B journal entries summary: Transactional adjustments, Presentational reclasses & net P&L delta.",
        "default_w": 6,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "consolidation_adjustments_card",
        "category": "Accounting, FX & Eliminations",
        "title": "Consolidation Adjustments & IC Health",
        "description": "Combined Ind AS 110 IC Eliminations, Ind AS 103 Goodwill/Capital Reserve/NCI, and conditional Ind AS 21 FCTR.",
        "default_w": 4,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    # Audit & AI Observability
    {
        "widget_type": "stage_cost_roi_card",
        "category": "Audit & AI Observability",
        "title": "Stage Cost, Speed & Automation ROI",
        "description": "2-path mapping split, touchless close rate, and dynamic per-stage latency, token & USD/INR spend.",
        "default_w": 7,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "audit_deliverables_card",
        "category": "Audit & AI Observability",
        "title": "Audit Readiness & Statutory Pack",
        "description": "StrictTeacher quality pillars, Pre/Post-Audit JE impact, Audit Seal, and Step 7 deliverable pack status.",
        "default_w": 5,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "audit_readiness_card",
        "category": "Audit & AI Observability",
        "title": "Audit Readiness & Quality Pillars",
        "description": "StrictTeacherAuditor score (0–100 across 4 pillars), Audit Lock seal, and review comments.",
        "default_w": 6,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "mapping_provenance_split",
        "category": "Audit & AI Observability",
        "title": "COA Mapping Provenance (2-Path)",
        "description": "Strict 2-path breakdown: Deterministic Match vs. AI Agent vs. Unmapped Exception.",
        "default_w": 6,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": False,
    },
    {
        "widget_type": "ai_telemetry_cost_card",
        "category": "Audit & AI Observability",
        "title": "AI Token & Cost Telemetry",
        "description": "Gemini model, prompt/completion tokens, USD & INR cost attribution, and per-step latency (Internal).",
        "default_w": 6,
        "default_h": 3,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": False,
    },
    # Portfolio & Narrative
    {
        "widget_type": "portfolio_kpis",
        "category": "Portfolio & Narrative",
        "title": "Portfolio Engagement KPIs",
        "description": "Firm-wide clients, total runs, open close blockers, Audit-Locked runs, and aggregate AI cost.",
        "default_w": 12,
        "default_h": 1,
        "min_w": 6,
        "min_h": 1,
        "scopes": ["PORTFOLIO"],
        "client_safe": False,
    },
    {
        "widget_type": "portfolio_clients_table",
        "category": "Portfolio & Narrative",
        "title": "Client Engagements Directory",
        "description": "Live status matrix across all client workspaces with 1-click drill-in to each company.",
        "default_w": 12,
        "default_h": 4,
        "min_w": 6,
        "min_h": 2,
        "scopes": ["PORTFOLIO"],
        "client_safe": False,
    },
    {
        "widget_type": "ai_executive_brief",
        "category": "Portfolio & Narrative",
        "title": "AI Executive Brief (On-Demand)",
        "description": "On-demand Gemini synthesis over verified run metrics; explicitly reports offline if unavailable.",
        "default_w": 6,
        "default_h": 2,
        "min_w": 4,
        "min_h": 2,
        "scopes": ["COMPANY"],
        "client_safe": True,
    },
    {
        "widget_type": "custom_note_card",
        "category": "Portfolio & Narrative",
        "title": "Custom Callout / Commentary",
        "description": "Editable executive commentary or closing checklist note card.",
        "default_w": 4,
        "default_h": 2,
        "min_w": 3,
        "min_h": 1,
        "scopes": ["COMPANY", "PORTFOLIO"],
        "client_safe": True,
    },
]
