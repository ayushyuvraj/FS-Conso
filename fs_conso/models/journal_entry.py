"""Domain models for Step 6B Audit Journal Entries and Pre-Audit / Post-Audit Versioning."""

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


JournalEntryType = Literal["TRANSACTIONAL", "PRESENTATIONAL"]
JournalEntryStatus = Literal["DRAFT", "FROZEN", "REVERSED"]
AuditVersionStatus = Literal["DRAFT", "FROZEN"]


class JournalEntryLine(BaseModel):
    """An individual debit or credit line inside an audit journal entry."""
    account_code: str
    account_description: str = ""
    coa_rollup_path: str = ""
    fs_statement: str = "BS"
    account_type: str = "Asset"
    debit: float = 0.0
    credit: float = 0.0
    signed_amount: float = 0.0  # Base/reporting currency: Positive (+debit), Negative (-credit)
    # Unit-level Step 1 TB & native-currency FX fields (backward-compatible defaults)
    local_account_code: Optional[str] = None
    local_description: str = ""
    actual_currency: str = ""
    actual_debit: float = 0.0
    actual_credit: float = 0.0
    actual_signed_amount: float = 0.0
    fx_rate: float = 1.0
    fx_rate_type: str = "Identity"
    is_fctr_plug: bool = False


class JournalEntry(BaseModel):
    """A single audit journal entry (Transactional or Presentational) captured with full provenance."""
    entry_id: str
    entry_type: JournalEntryType = "TRANSACTIONAL"
    version: int = 1
    status: JournalEntryStatus = "DRAFT"
    entity_scope: str = "GROUP"  # "GROUP" or specific entity code
    entry_date: str = ""
    created_by: str = "Auditor"
    created_at: str = ""
    updated_at: Optional[str] = None
    audit_ref: str = ""
    rationale: str = ""
    reverses_entry_id: Optional[str] = None
    reversed_by_entry_id: Optional[str] = None
    reversed_in_version: Optional[int] = None
    reversed_amount_total: float = 0.0
    partial_reversals: List[Dict[str, Any]] = Field(default_factory=list)
    actual_currency: str = ""
    reporting_currency: str = ""
    actual_total_debit: float = 0.0
    actual_total_credit: float = 0.0
    fctr_amount: float = 0.0
    lines: List[JournalEntryLine] = Field(default_factory=list)
    presentational_meta: Optional[Dict[str, Any]] = None
    validation_summary: Dict[str, Any] = Field(default_factory=dict)

    @property
    def total_debit(self) -> float:
        return round(sum(float(l.debit or 0.0) for l in self.lines), 2)

    @property
    def total_credit(self) -> float:
        return round(sum(float(l.credit or 0.0) for l in self.lines), 2)

    @property
    def net_balance(self) -> float:
        return round(sum(float(l.signed_amount or 0.0) for l in self.lines), 2)


class ConsolidationVersionSnapshot(BaseModel):
    """Immutable or draft snapshot of Step 6 Consolidated TB and all 5 Step 7 Statement tabs."""
    version_num: int  # 0 = Pre-Audit, 1 = Post-Audit v1.0, 2 = Post-Audit v2.0, ...
    version_label: str  # "Pre-Audit", "Post-Audit v1.0", ...
    status: AuditVersionStatus = "FROZEN"
    created_at: str = ""
    frozen_at: Optional[str] = None
    frozen_by: Optional[str] = None
    freeze_note: Optional[str] = None
    consolidated_tb: Optional[Dict[str, Any]] = None
    financial_statements: Dict[str, Any] = Field(default_factory=dict)
    cash_flow_statement: Dict[str, Any] = Field(default_factory=dict)
    equity_changes_statement: Dict[str, Any] = Field(default_factory=dict)
    note_disclosures: Dict[str, Any] = Field(default_factory=dict)
    custom_disclosures: List[Dict[str, Any]] = Field(default_factory=list)
    unified_note_sequence: List[Dict[str, Any]] = Field(default_factory=list)
    unified_sequence_initialized: bool = False
    entry_count: int = 0
    transactional_count: int = 0
    presentational_count: int = 0
    net_pnl_impact: float = 0.0
    reclass_volume: float = 0.0
    summary_metrics: Dict[str, float] = Field(default_factory=dict)
    health_checks: Dict[str, Any] = Field(default_factory=dict)
