"""Domain models for Step 7 Custom Narrative & Dynamic-Linked Disclosures."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
import uuid
from pydantic import BaseModel, Field


TokenKind = Literal[
    "DATE",
    "CURRENCY",
    "COMPANY_NAME",
    "COMPANY_CODE",
    "RUN_NAME",
    "DENOMINATION",
    "SUBSIDIARY_COUNT",
    "ENTITY_INFO",
    "STMT_LINE",
    "SUM_FORMULA",
    "FORMULA_EXPR",
]

StatementSourceType = Literal["BS", "PL", "CFS", "SOCIE", "NOTE", "CTB", "TTB", "RTB"]


class DisclosureTokenOperand(BaseModel):
    """One operand inside a multi-item /sum formula token."""
    operand_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    operator: Literal["+", "-"] = "+"
    source_type: StatementSourceType = "BS"
    statement_tag: str
    entity_code: Optional[str] = None
    cell_ref: Optional[str] = None
    socie_part: Optional[Literal["PART_A", "PART_B"]] = None
    period_scope: Literal["CUR", "PREV"] = "CUR"
    source_field: Optional[str] = None
    source_sign: Literal["natural", "negate", "abs"] = "natural"
    source_field: Optional[str] = None
    source_sign: Literal["natural", "negate", "abs"] = "natural"
    label: str = ""


class DisclosureTokenSpec(BaseModel):
    """Structured metadata for a Notion-style `/` dynamic token inserted in a Note Header or Content."""
    token_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    kind: TokenKind
    label: str = ""
    source_type: Optional[StatementSourceType] = None
    statement_tag: Optional[str] = None
    entity_code: Optional[str] = None
    entity_field: Optional[Literal["name", "currency", "ownership_pct", "nci_pct", "code"]] = None
    cell_ref: Optional[str] = None
    socie_part: Optional[Literal["PART_A", "PART_B"]] = None
    period_scope: Literal["CUR", "PREV"] = "CUR"
    source_field: Optional[str] = None
    source_sign: Literal["natural", "negate", "abs"] = "natural"
    operands: List[DisclosureTokenOperand] = Field(default_factory=list)
    formula_expr: str = ""
    formula_bindings: Dict[str, DisclosureTokenOperand] = Field(default_factory=dict)
    value_format: Literal["number", "percent", "ratio"] = "number"
    use_denomination: bool = True
    show_currency: bool = False
    decimals: int = Field(2, ge=0, le=6)


class InlineSegment(BaseModel):
    """A single prose span or dynamic `/` token chip within a Header, Block, or Table Cell."""
    type: Literal["text", "token"] = "text"
    text: Optional[str] = None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    token: Optional[DisclosureTokenSpec] = None
    resolved_text: Optional[str] = None
    resolved_value: Optional[float] = None
    is_preview: bool = False
    resolve_error: Optional[str] = None


class DisclosureTableCell(BaseModel):
    """Represents a cell in an embedded Disclosure summary table."""
    segments: List[InlineSegment] = Field(default_factory=list)
    is_header: bool = False
    is_total: bool = False
    align: Literal["left", "center", "right"] = "left"


class DisclosureBlock(BaseModel):
    """One block inside a custom Disclosure Note (paragraph, heading, list item, or table)."""
    block_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    block_type: Literal["paragraph", "heading", "bullet", "numbered", "table"] = "paragraph"
    segments: List[InlineSegment] = Field(default_factory=list)
    rows: List[List[DisclosureTableCell]] = Field(default_factory=list)


class CustomDisclosureNote(BaseModel):
    """Company-specific reusable Narrative & Dynamic-Linked Disclosure Note."""
    note_id: str = Field(default_factory=lambda: f"disc_{uuid.uuid4().hex[:10]}")
    company_id: str = ""
    note_number: str = ""
    order_index: int = 0
    title_plain: str = ""
    header_segments: List[InlineSegment] = Field(default_factory=list)
    blocks: List[DisclosureBlock] = Field(default_factory=list)
    copied_from: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
