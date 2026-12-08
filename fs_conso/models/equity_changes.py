"""Domain models for Step 7 Consolidated Statement of Changes in Equity (Part A & Part B)."""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from fs_conso.models.disclosure import DisclosureCell, MergedRange
from fs_conso.models.statement_checks import StatementCheckResult, StatementCheckRule


SociePartId = Literal["PART_A", "PART_B"]
SocieLinkSourceType = Literal[
    "BS",
    "PL",
    "CFS",
    "NOTE",
    "NON_TB",
    "SOCIE_PART",
    "PERIOD_FORMULA",
]
SocieComparisonMode = Literal[
    "CURRENT",
    "CURRENT_MINUS_PRIOR",
    "PRIOR_MINUS_CURRENT",
    "PRIOR_ONLY",
]


class SocieCellLink(BaseModel):
    """Dynamic source binding attached to a SOCIE cell so numbers flow automatically."""

    source_type: SocieLinkSourceType = "BS"
    statement_tag: Optional[str] = None        # For BS / PL / CFS ("CLOSING_CASH", "NET_CASH_FLOW", etc.)
    entity_code: Optional[str] = None          # None = Consolidated Net; else specific entity column
    period_comparison: SocieComparisonMode = "CURRENT"
    schedule_tag: Optional[str] = None         # For NOTE (Step 7 Note tag)
    non_tb_workbook_id: Optional[str] = None   # For NON_TB
    non_tb_sheet: Optional[str] = None         # For NON_TB
    target_part_id: Optional[SociePartId] = None  # For SOCIE_PART cross-part ref
    cell_formula: Optional[str] = None         # A1 cell ref or expression inside NOTE / NON_TB / SOCIE_PART
    source_denomination: Optional[str] = None  # Scale of external NON_TB / NOTE source
    period_formula: Optional[str] = None       # Custom expression like =CUR[PL:PAT] - PREV[BS:FCTR]


class SocieCell(DisclosureCell):
    """Single spreadsheet cell in SOCIE Part A or Part B supporting dynamic cross-statement links."""

    link: Optional[SocieCellLink] = None
    resolved_from_link: Optional[float] = None
    link_error: Optional[str] = None


class SociePartData(BaseModel):
    """Grid, formatting, provenance, and quality-gate metadata for Part A or Part B of SOCIE."""

    part_id: SociePartId
    title: str
    rows: List[List[SocieCell]] = Field(default_factory=list)
    merges: List[MergedRange] = Field(default_factory=list)
    col_widths: List[int] = Field(default_factory=list)
    source_type: str = "MANUAL"          # EXCEL, CSV, PDF, IMAGE, COPIED, MANUAL
    source_filename: Optional[str] = None
    extraction_method: str = "MANUAL"    # DETERMINISTIC, GEMINI_AI, MANUAL, COPIED
    rerouted_to_agent: bool = False
    quality_gate_reasons: List[str] = Field(default_factory=list)
    copied_from: Optional[str] = None
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


def default_part_a() -> SociePartData:
    return SociePartData(part_id="PART_A", title="A. Equity Share Capital")


def default_part_b() -> SociePartData:
    return SociePartData(part_id="PART_B", title="B. Other Equity")


class EquityChangesState(BaseModel):
    """Complete run-level state for Step 7 Consolidated Statement of Changes in Equity."""

    part_a: SociePartData = Field(default_factory=default_part_a)
    part_b: SociePartData = Field(default_factory=default_part_b)
    prior_run_id: Optional[str] = None
    prior_run_name: Optional[str] = None
    prior_run_period: Optional[str] = None
    prior_run_locked: bool = False
    checks: List[StatementCheckRule] = Field(default_factory=list)
    check_results: List[StatementCheckResult] = Field(default_factory=list)
    initialized: bool = False
    loaded_from_template: bool = False
    updated_at: Optional[str] = None


class CompanySocieTemplate(BaseModel):
    """Company-level reusable SOCIE format (Part A & Part B layouts, formulas, cell links, and checks)."""

    company_id: str
    company_code: str = ""
    part_a: SociePartData = Field(default_factory=default_part_a)
    part_b: SociePartData = Field(default_factory=default_part_b)
    checks: List[StatementCheckRule] = Field(default_factory=list)
    source_run_id: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
