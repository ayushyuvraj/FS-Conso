"""Domain models for Step 7 IND AS Note Disclosures & Reusable Company Report Formats."""

from datetime import datetime
from typing import Any, List, Literal, Optional
from pydantic import BaseModel, Field


class DisclosureCell(BaseModel):
    """Represents a single cell inside an inbuilt spreadsheet Note disclosure grid."""
    value: Any = None
    computed_value: Optional[float] = None
    data_type: Literal["text", "number", "formula", "blank"] = "blank"
    number_format: Optional[str] = None
    is_header: bool = False
    is_total: bool = False
    bold: bool = False
    align: Literal["left", "center", "right"] = "left"
    is_overridden: bool = Field(False, description="True if manually edited in active run, overriding TB link")
    error: Optional[str] = Field(None, description="Evaluation or TB link error message")
    source_type: Optional[Literal["CTB", "TTB", "RTB"]] = Field(None, description="Linked TB source: CTB, TTB, or RTB")
    source_entity_code: Optional[str] = Field(None, description="Entity code for TTB/RTB or entity CTB column")
    source_code: Optional[str] = Field(None, description="Linked Group L0 or Local GL account code")
    source_label: Optional[str] = Field(None, description="Human-readable TB account description")
    source_field: Optional[str] = Field(None, description="TB value field (consolidated_total, total_entities, eliminations, entity)")
    source_sign: Literal["natural", "negate", "abs"] = Field("natural", description="Sign convention applied to TB value")


class MergedRange(BaseModel):
    """0-indexed rectangular cell merge span (inclusive)."""
    start_row: int = Field(..., ge=0)
    start_col: int = Field(..., ge=0)
    end_row: int = Field(..., ge=0)
    end_col: int = Field(..., ge=0)


class NoteDisclosureTemplate(BaseModel):
    """Company-level reusable Note disclosure format (headers, rows, columns, formulas, merges).

    Stored per Company Profile so future runs inherit the format automatically and other companies
    can copy the layout under their own canonical nomenclature.
    """
    disclosure_id: str
    nomenclature: str
    company_id: str
    company_code: str
    statement_type: Literal["BS", "PL"] = "BS"
    section_path: List[str] = Field(default_factory=list)
    line_item_tag: str
    line_item_title: str
    note_number: str = ""
    col_widths: List[int] = Field(default_factory=list)
    rows: List[List[DisclosureCell]] = Field(default_factory=list)
    merges: List[MergedRange] = Field(default_factory=list)
    total_cell_ref: Optional[str] = None
    source_type: str = "MANUAL"  # EXCEL, CSV, PDF, IMAGE, COPIED, MANUAL
    source_filename: Optional[str] = None
    extraction_method: str = "MANUAL"  # DETERMINISTIC, GEMINI_AI, HYBRID, MANUAL
    copied_from: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class RunNoteDisclosureData(BaseModel):
    """Run-level filled numbers and formulas for a specific consolidation run's Note disclosure."""
    line_item_tag: str
    note_number: str = ""
    nomenclature: str = ""
    rows: List[List[DisclosureCell]] = Field(default_factory=list)
    merges: List[MergedRange] = Field(default_factory=list)
    col_widths: List[int] = Field(default_factory=list)
    total_cell_ref: Optional[str] = None
    source_type: str = "MANUAL"
    source_filename: Optional[str] = None
    extraction_method: str = "MANUAL"
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
