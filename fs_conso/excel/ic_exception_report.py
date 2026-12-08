"""Intercompany Elimination Exception Report Excel Writer.

Generates a matrix-layout Excel workbook matching the institutional format:
- Sheet 1 (IC_Exception_Report):
  - Col A: Account codes
  - Col B: Account Description
  - Col C: Counter Party (top header) / Entity (sub-header)
  - Cols D..: All perimeter entities as Counterparty columns
  - Upper half + diagonal shaded dark gray (#808080)
  - Lower triangle cells show corresponding delta/variance amounts (red bold when non-zero)
- Sheet 2 (Exception_Details):
  - Full two-row IC Group breakdown in the parent company's translated reporting currency.
"""

import io
from pathlib import Path
from typing import Any, Dict, List, Optional
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.excel.formula_builder import escape_csv_formula_injection
from fs_conso.excel.logo_helper import apply_company_header_banner
from fs_conso.models.elimination import EliminationStatus, IntercompanyEliminationResult
from fs_conso.models.entity import EntityHierarchy


class ICExceptionReportWriter:
    """Builds the Intercompany Elimination Exception Report (.xlsx)."""

    SHADE_FILL = PatternFill(start_color="808080", end_color="808080", fill_type="solid")
    HEADER_FILL = PatternFill(start_color="001D48", end_color="001D48", fill_type="solid")
    SUBHEADER_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    ALT_ROW_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    WHITE_FILL = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")

    FONT_TITLE = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    FONT_META = Font(name="Calibri", size=10, italic=True, color="334155")
    FONT_HEADER = Font(name="Calibri", size=10, bold=True, color="0F172A")
    FONT_REGULAR = Font(name="Calibri", size=10, color="0F172A")
    FONT_DELTA_RED = Font(name="Calibri", size=10, bold=True, color="C00000")
    FONT_DELTA_ZERO = Font(name="Calibri", size=10, color="047857")

    THIN_BORDER = Border(
        left=Side(style="thin", color="94A3B8"),
        right=Side(style="thin", color="94A3B8"),
        top=Side(style="thin", color="94A3B8"),
        bottom=Side(style="thin", color="94A3B8"),
    )

    @classmethod
    def build_bytes(
        cls,
        elimination_result: Optional[IntercompanyEliminationResult],
        hierarchy: Optional[EntityHierarchy] = None,
        company_name: str = "Consolidated Group",
        period: str = "31-Mar-2024",
        reporting_currency: str = "INR",
        denomination_label: str = "Units",
        denomination_factor: float = 1.0,
        logo_path: Optional[Path] = None,
    ) -> bytes:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "IC_Exception_Report"

        # 1. Resolve ordered perimeter entities (Parent first, then Subsidiaries)
        pairs = elimination_result.pairs if elimination_result else []
        extra_codes: List[str] = []
        for p in pairs:
            if p.entity_code:
                extra_codes.append(p.entity_code)
            if p.counterparty_code and p.counterparty_code != "UNSPECIFIED":
                extra_codes.append(p.counterparty_code)

        entity_codes = IntercompanyEliminationEngine.ordered_perimeter_codes(hierarchy=hierarchy, extra_codes=extra_codes)
        entity_labels: Dict[str, str] = {}
        for code in entity_codes:
            ent = hierarchy.get_entity(code) if hierarchy else None
            entity_labels[code] = (ent.entity_name if ent and ent.entity_name else code)

        if not entity_codes:
            entity_codes = ["Parent"]
            entity_labels["Parent"] = "Parent"

        ent_idx_map = {code: i for i, code in enumerate(entity_codes)}
        n_ents = len(entity_codes)
        total_cols = 3 + n_ents
        denom = denomination_factor if denomination_factor and denomination_factor > 0 else 1.0

        # Title & Metadata rows
        last_col_letter = get_column_letter(total_cols)
        apply_company_header_banner(
            ws,
            title="Intercompany Elimination Exception Report",
            last_col_letter=last_col_letter,
            company_name=company_name,
            logo_path=logo_path,
            horizontal_align="left",
        )

        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
        meta_txt = f"Entity Group: {company_name}  |  Period: {period}  |  Base Currency: {reporting_currency}  |  Scale: {denomination_label}"
        m_cell = ws.cell(2, 1, escape_csv_formula_injection(meta_txt))
        m_cell.font = cls.FONT_META
        ws.row_dimensions[2].height = 18

        # Row 4-5: Two-row Matrix Header matching reference screenshot
        ws.cell(4, 1, "")
        ws.cell(4, 2, "")
        ws.cell(4, 3, "Counter Party")
        ws.cell(5, 1, "Account codes")
        ws.cell(5, 2, "Account Description")
        ws.cell(5, 3, "Entity")

        for col_i in range(1, 4):
            for r_i in (4, 5):
                c = ws.cell(r_i, col_i)
                c.font = cls.FONT_HEADER
                c.fill = cls.SUBHEADER_FILL
                c.border = cls.THIN_BORDER
                c.alignment = Alignment(horizontal="left", vertical="center")

        for j, cp_code in enumerate(entity_codes):
            col_num = 4 + j
            lbl = entity_labels.get(cp_code, cp_code)
            c4 = ws.cell(4, col_num, escape_csv_formula_injection(lbl))
            c5 = ws.cell(5, col_num, escape_csv_formula_injection(cp_code))
            for c in (c4, c5):
                c.font = cls.FONT_HEADER
                c.fill = cls.SUBHEADER_FILL
                c.border = cls.THIN_BORDER
                c.alignment = Alignment(horizontal="center", vertical="center")

        # 2. Build matrix rows keyed by (Entity, Account Code, Account Description) or baseline entity list
        row_entries: List[Dict[str, Any]] = []
        # Map (row_ent_code, acc_code, acc_desc) -> {cp_code: delta_sum}
        grouped: Dict[tuple, Dict[str, float]] = {}

        for p in pairs:
            idx_a = ent_idx_map.get(p.entity_code, -1)
            idx_b = ent_idx_map.get(p.counterparty_code, -1)
            if idx_a >= 0 and idx_b >= 0 and idx_b > idx_a:
                row_ent = p.counterparty_code
                col_cp = p.entity_code
                acc_code = p.counterparty_local_account_code or p.counterparty_account_code or p.local_account_code or p.account_code
                acc_desc = p.counterparty_account_description or p.account_description
            else:
                row_ent = p.entity_code
                col_cp = p.counterparty_code if p.counterparty_code in ent_idx_map else None
                acc_code = p.local_account_code or p.account_code
                acc_desc = p.account_description

            key = (ent_idx_map.get(row_ent, 999), row_ent, str(acc_code or ""), str(acc_desc or ""))
            if key not in grouped:
                grouped[key] = {}
            if col_cp:
                grouped[key][col_cp] = round(grouped[key].get(col_cp, 0.0) + float(p.net_variance), 2)

        if grouped:
            for key in sorted(grouped.keys()):
                _, row_ent, acc_code, acc_desc = key
                row_entries.append({
                    "entity_code": row_ent,
                    "account_code": acc_code,
                    "account_description": acc_desc,
                    "deltas": grouped[key],
                })
        else:
            # Clean empty baseline matrix across all entities
            for code in entity_codes:
                row_entries.append({
                    "entity_code": code,
                    "account_code": "",
                    "account_description": "",
                    "deltas": {},
                })

        # 3. Write matrix rows with dark-gray shaded upper half + diagonal
        cur_row = 6
        for entry in row_entries:
            ent_code = entry["entity_code"]
            row_ent_idx = ent_idx_map.get(ent_code, 0)
            ent_label = entity_labels.get(ent_code, ent_code)

            c_acc = ws.cell(cur_row, 1, escape_csv_formula_injection(entry["account_code"]))
            c_desc = ws.cell(cur_row, 2, escape_csv_formula_injection(entry["account_description"]))
            c_ent = ws.cell(cur_row, 3, escape_csv_formula_injection(ent_label))
            for c in (c_acc, c_desc, c_ent):
                c.font = cls.FONT_REGULAR
                c.border = cls.THIN_BORDER
                c.alignment = Alignment(horizontal="left", vertical="center")

            for j, cp_code in enumerate(entity_codes):
                col_num = 4 + j
                cell = ws.cell(cur_row, col_num)
                cell.border = cls.THIN_BORDER
                if j >= row_ent_idx:
                    # Upper half + diagonal blackened/shaded dark gray
                    cell.fill = cls.SHADE_FILL
                else:
                    cell.fill = cls.WHITE_FILL
                    raw_delta = entry["deltas"].get(cp_code)
                    if raw_delta is not None:
                        scaled_delta = round(raw_delta / denom, 2)
                        cell.value = scaled_delta
                        cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                        cell.font = cls.FONT_DELTA_RED if abs(scaled_delta) >= 0.01 else cls.FONT_DELTA_ZERO
            cur_row += 1

        # Auto-size columns cleanly
        ws.column_dimensions["A"].width = 16
        ws.column_dimensions["B"].width = 30
        ws.column_dimensions["C"].width = 24
        for j in range(n_ents):
            ws.column_dimensions[get_column_letter(4 + j)].width = 18

        # 4. Sheet 2: Exception_Details (Two-row IC Group audit view)
        ws2 = wb.create_sheet(title="Exception_Details")
        headers2 = [
            "IC Group", "Entity", "Account Type", "Account Code", "Description",
            "IC Flag", "Counterparty", f"Amount ({reporting_currency})", "Delta", "Status", "Reasoning"
        ]
        ws2.append(headers2)
        for col_i in range(1, len(headers2) + 1):
            hc = ws2.cell(1, col_i)
            hc.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            hc.fill = cls.HEADER_FILL
            hc.border = cls.THIN_BORDER

        status_labels = {
            EliminationStatus.MATCHED.value: "Matched",
            EliminationStatus.TOLERANCE_WARNING.value: "Tolerance Match",
            EliminationStatus.EXCEPTION.value: "Exception",
        }

        r_idx = 2
        for pair in pairs:
            st_label = status_labels.get(pair.status.value, str(pair.status.value))
            ent_amt_scaled = round(pair.entity_amount / denom, 2)
            cp_amt_scaled = round(pair.counterparty_amount / denom, 2)
            delta_scaled = round(pair.net_variance / denom, 2)

            # Row 1: Entity side
            ws2.append([
                escape_csv_formula_injection(pair.ic_group_id),
                escape_csv_formula_injection(pair.entity_code),
                escape_csv_formula_injection(pair.entity_account_type),
                escape_csv_formula_injection(pair.local_account_code or pair.account_code),
                escape_csv_formula_injection(pair.account_description),
                "Y",
                escape_csv_formula_injection(pair.counterparty_code),
                ent_amt_scaled,
                delta_scaled,
                st_label,
                escape_csv_formula_injection(pair.reasoning),
            ])
            # Row 2: Counterparty side (if counter-entry exists)
            if pair.has_counter_entry:
                ws2.append([
                    escape_csv_formula_injection(pair.ic_group_id),
                    escape_csv_formula_injection(pair.counterparty_code),
                    escape_csv_formula_injection(pair.counterparty_account_type),
                    escape_csv_formula_injection(pair.counterparty_local_account_code or pair.counterparty_account_code or ""),
                    escape_csv_formula_injection(pair.counterparty_account_description or ""),
                    "Y",
                    escape_csv_formula_injection(pair.entity_code),
                    cp_amt_scaled,
                    "",
                    st_label,
                    "",
                ])
                rows_written = [r_idx, r_idx + 1]
                r_idx += 2
            else:
                rows_written = [r_idx]
                r_idx += 1

            for rr in rows_written:
                for cc in range(1, len(headers2) + 1):
                    cell = ws2.cell(rr, cc)
                    cell.border = cls.THIN_BORDER
                    if cc in (8, 9) and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                    if cc == 9 and isinstance(cell.value, (int, float)) and abs(cell.value) >= 0.01:
                        cell.font = cls.FONT_DELTA_RED

        for col_i, w in enumerate([13, 16, 13, 15, 30, 9, 16, 18, 15, 16, 42], start=1):
            ws2.column_dimensions[get_column_letter(col_i)].width = w

        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()
