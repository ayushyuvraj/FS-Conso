"""Intercompany elimination models supporting N x N scaling and IC-flag group pairing."""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class EliminationStatus(str, Enum):
    MATCHED = "MATCHED"                    # Net difference == 0.00 -> "Matched"
    TOLERANCE_WARNING = "TOLERANCE_MATCH"  # |diff| <= tolerance -> "Tolerance Match"
    EXCEPTION = "EXCEPTION"                # |diff| > tolerance or missing counter-entry -> "Exception"


class IntercompanyRecord(BaseModel):
    """Raw intercompany transaction record from TB dimensions or uploaded IC schedule."""
    entity_code: str
    counterparty_code: str
    account_code: str
    account_description: str = ""
    amount: float
    currency: str = "INR"
    reference_doc: Optional[str] = None
    transaction_date: Optional[str] = None


class EliminationCandidate(BaseModel):
    """Probable counterparty row candidate for HITL selection in Step 4."""
    row_id: str
    entity_code: str
    account_code: str
    local_account_code: Optional[str] = None
    account_type: str = "Asset"
    account_description: str
    amount: float
    score: float = 0.0
    reason: str = ""


class EliminationPair(BaseModel):
    """A reciprocal relationship between two entities for a given transaction (IC Group)."""
    pair_id: str = ""
    ic_group_id: str = ""
    row_id: str = ""
    entity_code: str
    entity_account_type: str = "Asset"
    account_code: str
    local_account_code: Optional[str] = None
    account_description: str
    counterparty_code: str
    counterparty_row_id: Optional[str] = None
    counterparty_account_type: str = "Liability"
    counterparty_account_code: Optional[str] = None
    counterparty_local_account_code: Optional[str] = None
    counterparty_account_description: Optional[str] = None
    entity_amount: float
    counterparty_amount: float
    currency: str = "INR"
    net_variance: float = 0.0
    variance_percentage: float = 0.0
    status: EliminationStatus = EliminationStatus.MATCHED

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_legacy_status(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip().upper() == "TOLERANCE_WARNING":
            return EliminationStatus.TOLERANCE_WARNING
        return v
    needs_hitl: bool = False
    match_method: str = "DETERMINISTIC"  # DETERMINISTIC, GEMINI_AI, HITL_SELECTED, UNMATCHED
    reasoning: str = ""
    candidates: List[EliminationCandidate] = Field(default_factory=list)
    has_counter_entry: bool = True

    def model_post_init(self, __context) -> None:
        if self.net_variance == 0.0 and (self.entity_amount != 0.0 or self.counterparty_amount != 0.0):
            self.net_variance = round(self.entity_amount + self.counterparty_amount, 2)
            base = max(abs(self.entity_amount), abs(self.counterparty_amount))
            self.variance_percentage = round(abs(self.net_variance) / base, 4) if base != 0.0 else 0.0

    def evaluate_status(self, abs_tolerance: float, pct_tolerance: float) -> EliminationStatus:
        self.net_variance = round(self.entity_amount + self.counterparty_amount, 2)
        base = max(abs(self.entity_amount), abs(self.counterparty_amount))
        self.variance_percentage = round(abs(self.net_variance) / base, 4) if base != 0.0 else 0.0
        if self.needs_hitl or not self.has_counter_entry:
            self.status = EliminationStatus.EXCEPTION
            return self.status
        if abs(self.net_variance) < 0.01:
            self.status = EliminationStatus.MATCHED
        elif abs(self.net_variance) <= abs_tolerance or self.variance_percentage <= pct_tolerance:
            self.status = EliminationStatus.TOLERANCE_WARNING
        else:
            self.status = EliminationStatus.EXCEPTION
        return self.status


class EliminationVoucher(BaseModel):
    """An elimination journal entry that adjusts consolidated figures.

    Contains individual entity allocations so that separate elimination columns
    (e.g., Company P1 Elim, Company P2 Elim) can be generated in financial statements.
    """
    voucher_id: str
    entity_code: str
    counterparty_code: str
    debit_account: str
    credit_account: str
    eliminated_amount: float
    variance_amount: float = 0.0
    status: EliminationStatus = EliminationStatus.MATCHED

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_legacy_status(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip().upper() == "TOLERANCE_WARNING":
            return EliminationStatus.TOLERANCE_WARNING
        return v
    source_cells: List[str] = Field(default_factory=list)
    # Entity-specific elimination allocations: { "Company_S1": -100000.0, "Company_S2": 100000.0 }
    entity_allocations: Dict[str, float] = Field(default_factory=dict)


class IntercompanyEliminationResult(BaseModel):
    """Aggregated results of the intercompany elimination engine."""
    pairs: List[EliminationPair] = Field(default_factory=list)
    vouchers: List[EliminationVoucher] = Field(default_factory=list)
    matched_count: int = 0
    tolerance_warning_count: int = 0
    exception_count: int = 0
    unresolved_hitl_count: int = 0
    reporting_currency: str = "INR"
    total_eliminated: float = 0.0
    total_uneliminated_variance: float = 0.0
    # N x N matrix data: matrix[entity_code][counterparty_code] = net_amount
    matrix: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    exception_matrix_rows: List[Dict[str, Any]] = Field(default_factory=list)
