"""Domain models for Multi-Period Balance Sheet & Profit and Loss Comparisons.

Supports combining 2..N consolidation runs and/or manually uploaded period statements
with read-only run immutability, HITL conflict reconciliation, and partial uploads.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


PeriodSourceType = Literal["RUN", "UPLOADED"]
StatementKind = Literal["BS", "PL"]
SortOrder = Literal["DESC", "ASC"]
VarianceMode = Literal["NONE", "PAIRWISE", "ADJACENT"]
MatchMethod = Literal["DETERMINISTIC", "AI_AGENT", "UNMAPPED"]
LineReconcileStatus = Literal["MATCHED", "SECTION_CONFLICT", "NEW_LINE"]
ConflictResolutionAction = Literal[
    "ALIGN_CANONICAL_SECTION",
    "ALIGN_UPLOADED_SECTION",
    "DISPLAY_SEPARATELY",
    "MAP_TO_EXISTING",
    "INCLUDE_NEW_LINE",
    "IGNORE",
]


# Canonical IND AS Section Metadata (shared across ingestor, builder, Excel writer, UI)
BS_SECTION_META: Dict[str, Dict[str, Any]] = {
    "H_NCA": {
        "label": "Non-Current Assets",
        "display_title": "1. Non-Current Assets",
        "parent_group": "I. ASSETS",
        "subtotal_tag": "SUM_NCA",
        "nature": "ASSET",
    },
    "H_CA": {
        "label": "Current Assets",
        "display_title": "2. Current Assets",
        "parent_group": "I. ASSETS",
        "subtotal_tag": "SUM_CA",
        "nature": "ASSET",
    },
    "H_EQUITY": {
        "label": "Equity",
        "display_title": "1. Equity",
        "parent_group": "II. EQUITY AND LIABILITIES",
        "subtotal_tag": "SUM_EQUITY",
        "nature": "EQUITY",
    },
    "H_NCL": {
        "label": "Non-Current Liabilities",
        "display_title": "2. Non-Current Liabilities",
        "parent_group": "II. EQUITY AND LIABILITIES",
        "subtotal_tag": "SUM_NCL",
        "nature": "LIABILITY",
    },
    "H_CL": {
        "label": "Current Liabilities",
        "display_title": "3. Current Liabilities",
        "parent_group": "II. EQUITY AND LIABILITIES",
        "subtotal_tag": "SUM_CL",
        "nature": "LIABILITY",
    },
}

PL_SECTION_META: Dict[str, Dict[str, Any]] = {
    "H_INC": {
        "label": "Income",
        "display_title": "I. INCOME",
        "parent_group": "Income",
        "subtotal_tag": "TOTAL_INCOME",
        "nature": "INCOME",
    },
    "H_EXP": {
        "label": "Expenses",
        "display_title": "II. EXPENSES",
        "parent_group": "Expenses",
        "subtotal_tag": "TOTAL_EXP",
        "nature": "EXPENSE",
    },
    "H_TAX": {
        "label": "Tax Expense",
        "display_title": "IV. Tax Expense",
        "parent_group": "Tax",
        "subtotal_tag": "PAT",
        "nature": "EXPENSE",
    },
    "H_ATTR": {
        "label": "Attributable To",
        "display_title": "VI. ATTRIBUTABLE TO:",
        "parent_group": "Attributable",
        "subtotal_tag": None,
        "nature": "ATTRIBUTABLE",
    },
}


class UploadedStatementLine(BaseModel):
    """A single parsed detail line from a manually uploaded Balance Sheet or P&L."""

    line_id: str
    raw_title: str
    raw_section_hint: str = ""
    amount_raw: float = 0.0
    amount_normalized: float = 0.0  # Scaled to base Units

    # Two-Path matching metadata (strictly DETERMINISTIC or AI_AGENT, or UNMAPPED)
    matched_tag: Optional[str] = None
    matched_title: Optional[str] = None
    match_method: MatchMethod = "UNMAPPED"
    confidence: float = 0.0
    reasoning: str = ""

    # Reconciliation classification & human resolution
    status: LineReconcileStatus = "NEW_LINE"
    canonical_section_key: Optional[str] = None
    uploaded_section_key: Optional[str] = None
    resolution_action: ConflictResolutionAction = "INCLUDE_NEW_LINE"
    target_section_key: str = "H_CA"
    target_line_tag: Optional[str] = None
    custom_title: Optional[str] = None


class UploadedStatementData(BaseModel):
    """Parsed & reconciled BS or P&L dataset for a single uploaded period column."""

    statement_type: StatementKind
    period_label: str
    cutoff_date: str = ""
    source_filename: str = "upload"
    source_type: str = "EXCEL"  # EXCEL, CSV, PDF, IMAGE
    extraction_method: str = "DETERMINISTIC"  # DETERMINISTIC, GEMINI_AI
    source_scale: str = "units"
    scale_factor: float = 1.0
    reported_totals: Dict[str, float] = Field(default_factory=dict)
    reported_totals_raw: Dict[str, float] = Field(default_factory=dict)
    lines: List[UploadedStatementLine] = Field(default_factory=list)
    token_usage: Dict[str, int] = Field(
        default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    )
    has_reconciliation_warning: bool = False
    reconciliation_variance: float = 0.0
    uploaded_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class PeriodColumn(BaseModel):
    """One chronological period column inside a Multi-Period Comparison."""

    column_id: str
    source_type: PeriodSourceType
    label: str
    cutoff_date: str = ""  # Normalized YYYY-MM-DD when parseable for chronological sort
    display_order: int = 0

    # When source_type == "RUN" (read-only reference, never mutates the run)
    run_id: Optional[str] = None
    run_name: Optional[str] = None
    run_version: Optional[int] = None
    run_status: Optional[str] = None

    # When source_type == "UPLOADED" (supports independent BS and/or P&L uploads)
    bs_data: Optional[UploadedStatementData] = None
    pl_data: Optional[UploadedStatementData] = None

    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class MultiPeriodComparison(BaseModel):
    """Persisted multi-period comparison workspace saved separately per company."""

    comparison_id: str
    company_id: str
    company_name: str
    company_code: str
    reporting_currency: str = "INR"
    title: str

    # View & analytical configuration
    sort_order: SortOrder = "DESC"
    variance_mode: VarianceMode = "NONE"
    variance_base_col_id: Optional[str] = None
    variance_target_col_id: Optional[str] = None
    entity_scope: str = "CONSOLIDATED_NET"
    denomination: str = "units"
    hide_zero_rows: bool = False
    show_trend_sparklines: bool = False

    # Columns (2..N periods) and comparison-scoped section alignments (never alters source runs)
    periods: List[PeriodColumn] = Field(default_factory=list)
    section_overrides: Dict[str, str] = Field(default_factory=dict)

    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
