"""Company-Specific Financial Statement Format Blueprint Domain Models.

Captures exact row sequence, hierarchy levels, mixed inline/bottom rollup placement,
custom intermediate subtotals, sign/parentheses conventions, L0 GL code bindings,
and row-level visual styling extracted from Image / PDF / Word (.docx) references.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def sanitize_hex_color(val: Optional[str]) -> Optional[str]:
    """Validates and normalizes a 6-digit hex color string; rejects unsafe CSS values."""
    if not val:
        return None
    s = str(val).strip()
    if not s:
        return None
    if not s.startswith("#") and re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        s = f"#{s}"
    if _HEX_COLOR_RE.match(s):
        return s.upper()
    return None


class FormatRowStyle(BaseModel):
    """Exact visual presentation styling for a statement row."""

    bold: bool = False
    italic: bool = False
    text_color: Optional[str] = None
    bg_color: Optional[str] = None
    indent_level: int = Field(0, ge=0, le=8)
    border_top: Literal["none", "thin", "medium", "double"] = "none"
    border_bottom: Literal["none", "thin", "medium", "double"] = "none"
    font_size_role: Literal["title", "section", "normal", "total", "grand_total"] = "normal"

    @field_validator("text_color", "bg_color", mode="before")
    @classmethod
    def _clean_color(cls, v: Any) -> Optional[str]:
        return sanitize_hex_color(v)


class FormatRowFormulaComponent(BaseModel):
    """Signed row reference used in custom intermediate subtotals and grand totals."""

    row_id: str
    sign: Literal[1, -1] = 1


RowKindLiteral = Literal[
    "statement_title",
    "section_header",
    "inline_rollup_header",
    "line_item",
    "subtotal",
    "grand_total",
    "calculated",
    "spacer",
    "pat_link",
    "attribution_header",
    "attribution_row",
]

AccountNatureLiteral = Literal["Asset", "Liability", "Equity", "Income", "Expense", "OCI", "Tax"]


class FormatRowSpec(BaseModel):
    """A single ordered row inside a company's Balance Sheet or Profit & Loss blueprint."""

    row_id: str
    statement_type: Literal["BS", "PL"]
    order: int = 0
    row_kind: RowKindLiteral = "line_item"
    title: str = ""
    level: int = Field(1, ge=1, le=12)
    section_path: List[str] = Field(default_factory=list)
    account_nature: Optional[AccountNatureLiteral] = None
    l0_codes: List[str] = Field(default_factory=list)
    rollup_children_ids: List[str] = Field(default_factory=list)
    formula_components: List[FormatRowFormulaComponent] = Field(default_factory=list)
    formula_expression: Optional[str] = None
    sign_presentation: Literal["positive", "parentheses", "negated"] = "positive"
    number_format: str = '#,##0.00;(#,##0.00);"-"'
    style: FormatRowStyle = Field(default_factory=FormatRowStyle)
    is_custom_subtotal: bool = False
    pat_role: Optional[Literal["PAT", "PAT_OWNERS", "PAT_NCI", "PBT", "TOTAL_INCOME", "TOTAL_EXP", "TOTAL_OCI", "TOTAL_COMP_INC"]] = None


class StatementFormatBlueprint(BaseModel):
    """Complete company-specific BS and P&L format blueprint + L0 GL bindings."""

    blueprint_id: str
    source_files: List[str] = Field(default_factory=list)
    extraction_method: Literal["DETERMINISTIC", "GEMINI_AI", "HYBRID"] = "GEMINI_AI"
    bs_title: str = "Balance Sheet"
    pl_title: str = "Statement of Profit and Loss"
    bs_rows: List[FormatRowSpec] = Field(default_factory=list)
    pl_rows: List[FormatRowSpec] = Field(default_factory=list)
    level_headers: List[str] = Field(default_factory=list)
    reconciliation_summary: Dict[str, Any] = Field(default_factory=dict)
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def get_rows(self, stmt_type: Literal["BS", "PL"]) -> List[FormatRowSpec]:
        return self.bs_rows if stmt_type == "BS" else self.pl_rows

    def get_leaf_rows(self, stmt_type: Optional[Literal["BS", "PL"]] = None) -> List[FormatRowSpec]:
        rows: List[FormatRowSpec] = []
        if stmt_type in (None, "BS"):
            rows.extend(r for r in self.bs_rows if r.row_kind == "line_item")
        if stmt_type in (None, "PL"):
            rows.extend(r for r in self.pl_rows if r.row_kind == "line_item")
        return rows

    def max_level(self) -> int:
        all_rows = list(self.bs_rows or []) + list(self.pl_rows or [])
        row_max = max((int(r.level or 1) for r in all_rows if r.row_kind != "spacer"), default=3)
        hdr_len = len(self.level_headers or [])
        return max(row_max, hdr_len, 3)
