"""Domain models for Step 7 Interactive Cash Flow Statement and Non-TB Workbooks."""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from fs_conso.models.disclosure import DisclosureCell, MergedRange


CashFlowSourceType = Literal[
    "BS",
    "PL",
    "NON_TB",
    "SCHEDULE",
    "MANUAL",
    "PERIOD_FORMULA",
    "PRIOR_CLOSING_CASH",
]
CashFlowComparisonMode = Literal[
    "CURRENT",
    "CURRENT_MINUS_PRIOR",
    "PRIOR_MINUS_CURRENT",
    "PRIOR_ONLY",
]
CashFlowSectionId = Literal["CFO", "CFI", "CFF", "OPENING"]


class CashFlowAISuggestion(BaseModel):
    """Gemini AI pre-populated suggestion for a Non-TB Cash Flow mapping."""
    sheet_name: Optional[str] = None
    cell_formula: Optional[str] = None
    denomination: str = "units"
    reasoning: str = ""
    confidence: float = 0.0
    ai_available: bool = True
    model_used: Optional[str] = None


class CashFlowLineItem(BaseModel):
    """Represents a single Parent or Child line item in the Cash Flow Statement."""
    id: str
    section: CashFlowSectionId = "CFO"
    parent_id: Optional[str] = None  # None = top-level Parent row; non-None = Child row
    order: int = 0
    title: str = ""
    source_type: CashFlowSourceType = "BS"

    # Source-specific references
    statement_tag: Optional[str] = None         # For BS / PL
    non_tb_workbook_id: Optional[str] = None    # For NON_TB
    non_tb_sheet: Optional[str] = None          # For NON_TB
    schedule_tag: Optional[str] = None          # For SCHEDULE (Step 7 Note tag)
    cell_formula: Optional[str] = None          # Cell ref or arithmetic formula
    source_denomination: Optional[str] = None   # Scale of source sheet/schedule
    manual_amount: Optional[float] = None       # Direct numeric entry (in run denomination)

    # Period-over-Period delta & custom cross-period arithmetic
    period_comparison: CashFlowComparisonMode = "CURRENT"
    period_formula: Optional[str] = None        # e.g. "=(CUR[BS:TRADE_REC] - PREV[BS:TRADE_REC])"
    prior_amount: Optional[float] = None        # Prior baseline amount (base reporting units)
    current_amount: Optional[float] = None      # Active run amount (base reporting units)

    # Resolved / computed state (stored in base reporting units)
    raw_extracted_amount: Optional[float] = None
    resolved_amount: float = 0.0
    has_children: bool = False
    resolution_error: Optional[str] = None

    remarks: str = ""
    ai_suggestion: Optional[CashFlowAISuggestion] = None


class CashFlowOpeningConfig(BaseModel):
    """Configuration for Opening Cash & Cash Equivalents (supports all 4 sources + manual)."""
    source_type: CashFlowSourceType = "MANUAL"
    statement_tag: Optional[str] = None
    non_tb_workbook_id: Optional[str] = None
    non_tb_sheet: Optional[str] = None
    schedule_tag: Optional[str] = None
    cell_formula: Optional[str] = None
    source_denomination: Optional[str] = None
    manual_amount: Optional[float] = 0.0
    period_comparison: CashFlowComparisonMode = "CURRENT"
    period_formula: Optional[str] = None
    prior_amount: Optional[float] = None
    current_amount: Optional[float] = None
    raw_extracted_amount: Optional[float] = None
    resolved_amount: float = 0.0
    resolution_error: Optional[str] = None
    remarks: str = ""
    ai_suggestion: Optional[CashFlowAISuggestion] = None


class NonTBWorkbookSheet(BaseModel):
    """Single parsed worksheet stored inside a Non-TB Workbook."""
    sheet_name: str
    rows: List[List[DisclosureCell]] = Field(default_factory=list)
    merges: List[MergedRange] = Field(default_factory=list)
    col_widths: List[int] = Field(default_factory=list)


class NonTBWorkbook(BaseModel):
    """Uploaded multi-sheet Excel/CSV workbook cached in a Run for Non-TB Cash Flow linking."""
    workbook_id: str
    filename: str
    uploaded_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    sheet_names: List[str] = Field(default_factory=list)
    sheets: Dict[str, NonTBWorkbookSheet] = Field(default_factory=dict)


class CashFlowStatementState(BaseModel):
    """Complete persisted state of the Step 7 Cash Flow Statement for a consolidation run."""
    items: List[CashFlowLineItem] = Field(default_factory=list)
    opening_cash: CashFlowOpeningConfig = Field(default_factory=CashFlowOpeningConfig)
    section_totals: Dict[str, float] = Field(
        default_factory=lambda: {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    )
    net_cash_flow: float = 0.0
    closing_cash: float = 0.0
    bs_cash_balance: float = 0.0
    cash_variance: float = 0.0
    prior_run_id: Optional[str] = None
    prior_run_name: Optional[str] = None
    prior_run_period: Optional[str] = None
    prior_run_locked: bool = False
    has_period_comparison: bool = False
    prior_section_totals: Dict[str, float] = Field(
        default_factory=lambda: {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    )
    prior_net_cash_flow: float = 0.0
    prior_closing_cash: float = 0.0
    current_section_totals: Dict[str, float] = Field(
        default_factory=lambda: {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    )
    current_net_cash_flow: float = 0.0
    current_closing_cash: float = 0.0
    initialized: bool = False
    loaded_from_template: bool = False
    updated_at: Optional[str] = None


class CompanyCashFlowTemplate(BaseModel):
    """Company-level reusable Cash Flow Statement format (stripped of run-specific values & remarks)."""
    company_id: str
    company_code: str = ""
    items: List[CashFlowLineItem] = Field(default_factory=list)
    opening_cash: CashFlowOpeningConfig = Field(default_factory=CashFlowOpeningConfig)
    source_run_id: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
