"""Shared Excel Header & Company Logo Embedding Helper."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string
from PIL import Image as PILImage

from fs_conso.excel.formula_builder import escape_csv_formula_injection


KPMG_NAVY = "001D48"
HEADER_BG = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=13, bold=True, color=KPMG_NAVY)
HEADER_BORDER = Border(
    bottom=Side(style="medium", color=KPMG_NAVY),
)


def apply_company_header_banner(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    title: str,
    last_col_letter: str,
    company_name: Optional[str] = None,
    logo_path: Optional[Path] = None,
    horizontal_align: str = "center",
    row_num: int = 1,
) -> None:
    """Renders a white-backed executive title banner with optional embedded company logo on row 1."""
    clean_company = str(company_name or "").strip()
    clean_title = str(title or "").strip()
    if clean_company and clean_company.lower() not in clean_title.lower():
        banner_text = f"{clean_company} — {clean_title}"
    else:
        banner_text = clean_title

    ws.merge_cells(f"A{row_num}:{last_col_letter}{row_num}")
    cell = ws[f"A{row_num}"]
    cell.value = escape_csv_formula_injection(banner_text)
    cell.font = HEADER_FONT
    cell.fill = HEADER_BG

    has_logo = False
    if logo_path is not None:
        try:
            lp = Path(logo_path)
            if lp.exists() and lp.is_file():
                with PILImage.open(lp) as pil_img:
                    pil_img = pil_img.convert("RGBA")
                    pil_img.thumbnail((110, 36), PILImage.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")
                    buf.seek(0)
                    xl_img = OpenpyxlImage(buf)
                    xl_img.width = pil_img.size[0]
                    xl_img.height = pil_img.size[1]
                    ws.add_image(xl_img, f"A{row_num}")
                    has_logo = True
        except Exception:
            has_logo = False

    if horizontal_align == "left":
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=7 if has_logo else 1)
    else:
        cell.alignment = Alignment(horizontal="center", vertical="center", indent=2 if has_logo else 0)

    max_col_idx = column_index_from_string(last_col_letter)
    for col_idx in range(1, max_col_idx + 1):
        c = ws.cell(row=row_num, column=col_idx)
        c.fill = HEADER_BG
        c.border = HEADER_BORDER

    ws.row_dimensions[row_num].height = 42 if has_logo else 34
