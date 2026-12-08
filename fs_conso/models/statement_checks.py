"""Statement-agnostic domain models for multi-rule financial statement reconciliation & checks."""

from typing import Literal, Optional
from pydantic import BaseModel, Field


CheckOperator = Literal["==", "!=", ">", ">=", "<", "<="]
CheckReferenceType = Literal[
    "BS",
    "PL",
    "CFS",
    "SOCIE_CELL",
    "PRIOR_BASELINE",
    "FORMULA",
    "CONSTANT",
]
StatementKind = Literal["SOCIE", "BS", "PL", "CFS"]


class StatementCheckRule(BaseModel):
    """Single user-configured reconciliation or validation rule attached to a cell or line item."""

    check_id: str
    statement: StatementKind = "SOCIE"
    part_id: Optional[str] = None  # e.g. "PART_A" or "PART_B" for SOCIE
    target_cell_ref: str           # A1 coordinate (e.g. "E8") or line tag for BS/PL/CFS
    target_label: str = ""
    label: str = ""                # Human-readable check name
    operator: CheckOperator = "=="
    reference_type: CheckReferenceType = "BS"
    reference_tag: Optional[str] = None         # BS/PL/CFS tag (e.g. "EQUITY_CAPITAL", "PAT", "CLOSING_CASH")
    reference_entity: Optional[str] = None      # Optional entity code; None = Consolidated Net
    reference_part_id: Optional[str] = None     # For SOCIE_CELL ("PART_A" / "PART_B")
    reference_cell_ref: Optional[str] = None    # For SOCIE_CELL / PRIOR_BASELINE SOCIE
    reference_formula: Optional[str] = None     # For FORMULA or PRIOR_BASELINE expressions
    constant_value: Optional[float] = None      # For CONSTANT
    tolerance: float = Field(default=0.05, ge=0.0)
    persist_to_company: bool = True


class StatementCheckResult(BaseModel):
    """Evaluated outcome for a single StatementCheckRule."""

    check_id: str
    statement: StatementKind = "SOCIE"
    part_id: Optional[str] = None
    target_cell_ref: str
    target_label: str = ""
    label: str = ""
    operator: CheckOperator = "=="
    actual_value: Optional[float] = None
    expected_value: Optional[float] = None
    variance: Optional[float] = None
    tolerance: float = 0.05
    passed: bool = False
    status: Literal["PASS", "FAIL", "ERROR"] = "FAIL"
    message: str = ""
