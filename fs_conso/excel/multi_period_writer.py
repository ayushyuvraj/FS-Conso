"""100% Formula-Driven Multi-Period Financial Statements Excel Exporter.

Generates KPMG-styled Multi_Period_Financial_Statements.xlsx containing:
1. Comparative_Balance_Sheet (live =SUM, cross-section totals, balance check, & variance formulas)
2. Comparative_Profit_and_Loss (live =SUM, PBT, PAT, & variance formulas)
3. Sources_&_Reconciliation (audit metadata for Runs, Uploads, Scale Normalizations & HITL decisions)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from fs_conso.excel.formula_builder import escape_csv_formula_injection
from fs_conso.excel.logo_helper import apply_company_header_banner


class MultiPeriodExcelWriter:
    """Writes formula-linked comparative Balance Sheet and Profit & Loss workbooks."""

    def __init__(self, company_name: Optional[str] = None, logo_path: Optional[Path] = None) -> None:
        self.company_name = company_name
        self.logo_path = logo_path
        self.kpmg_navy = "001D48"
        self.kpmg_blue = "00338D"
        self.kpmg_light = "F4F5F7"
        self.kpmg_sub = "EFF6FF"
        self.border_color = "D1D5DB"

        self.font_title = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
        self.font_subtitle = Font(name="Calibri", size=10, italic=True, color="475569")
        self.font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        self.font_section = Font(name="Calibri", size=11, bold=True, color=self.kpmg_navy)
        self.font_bold = Font(name="Calibri", size=11, bold=True, color="0F172A")
        self.font_regular = Font(name="Calibri", size=11, color="0F172A")
        self.font_muted = Font(name="Calibri", size=11, color="64748B")
        self.font_formula = Font(name="Calibri", size=11, bold=True, color=self.kpmg_navy)

        self.fill_navy = PatternFill(start_color=self.kpmg_navy, end_color=self.kpmg_navy, fill_type="solid")
        self.fill_blue = PatternFill(start_color=self.kpmg_blue, end_color=self.kpmg_blue, fill_type="solid")
        self.fill_subtle = PatternFill(start_color=self.kpmg_light, end_color=self.kpmg_light, fill_type="solid")
        self.fill_total = PatternFill(start_color=self.kpmg_sub, end_color=self.kpmg_sub, fill_type="solid")

        self.thin_border = Border(
            left=Side(style="thin", color=self.border_color),
            right=Side(style="thin", color=self.border_color),
            top=Side(style="thin", color=self.border_color),
            bottom=Side(style="thin", color=self.border_color),
        )
        self.double_bottom_border = Border(
            top=Side(style="thin", color=self.kpmg_border_color if hasattr(self, "kpmg_border_color") else self.border_color),
            bottom=Side(style="double", color=self.kpmg_navy),
        )

    def write_workbook(self, output_path: Path, built_payload: Dict[str, Any]) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        wb.remove(wb.active)

        comp = built_payload.get("comparison") or {}
        bs_data = built_payload.get("balance_sheet") or {}
        pl_data = built_payload.get("profit_and_loss") or {}

        self._write_statement_sheet(
            wb=wb,
            sheet_title="Comparative_Balance_Sheet",
            banner_title=f"{comp.get('company_name', 'Group')} — Comparative Consolidated Balance Sheet",
            stmt_data=bs_data,
            built_payload=built_payload,
            is_bs=True,
        )
        self._write_statement_sheet(
            wb=wb,
            sheet_title="Comparative_Profit_and_Loss",
            banner_title=f"{comp.get('company_name', 'Group')} — Comparative Statement of Profit and Loss",
            stmt_data=pl_data,
            built_payload=built_payload,
            is_bs=False,
        )
        self._write_sources_sheet(wb=wb, built_payload=built_payload)

        wb.save(output_path)
        wb.close()
        return output_path

    def _write_statement_sheet(
        self,
        wb: openpyxl.Workbook,
        sheet_title: str,
        banner_title: str,
        stmt_data: Dict[str, Any],
        built_payload: Dict[str, Any],
        is_bs: bool,
    ) -> None:
        ws = wb.create_sheet(title=sheet_title)
        ws.views.sheetView[0].showGridLines = True

        comp = built_payload.get("comparison") or {}
        hide_zeros = bool(comp.get("hide_zero_rows", False))
        currency = comp.get("reporting_currency", "INR")
        denom_label = built_payload.get("denomination_label", "Units")
        denom_suffix = f" ({currency} in {denom_label})" if denom_label and denom_label.lower() != "units" else f" ({currency})"

        period_cols: List[Dict[str, Any]] = stmt_data.get("columns") or []
        var_cols: List[Dict[str, Any]] = stmt_data.get("variance_columns") or []
        rows: List[Dict[str, Any]] = stmt_data.get("rows") or []

        total_excel_cols = 2 + len(period_cols) + (len(var_cols) * 2)
        total_excel_cols = max(total_excel_cols, 3)
        last_col_letter = get_column_letter(total_excel_cols)

        apply_company_header_banner(
            ws,
            title=f"{banner_title}{denom_suffix}",
            last_col_letter=last_col_letter,
            company_name=self.company_name or comp.get("company_name"),
            logo_path=self.logo_path,
            horizontal_align="left",
        )

        ws.merge_cells(f"A2:{last_col_letter}2")
        ws["A2"] = escape_csv_formula_injection(
            f"Comparison: {comp.get('title', '')}  |  Entity Scope: {built_payload.get('effective_entity_scope', 'CONSOLIDATED_NET')}  |  Order: {comp.get('sort_order', 'DESC')}"
        )
        ws["A2"].font = self.font_subtitle
        ws.row_dimensions[2].height = 18

        # Headers on row 4
        hdr_row = 4
        ws.cell(row=hdr_row, column=1, value="Line Item")
        ws.cell(row=hdr_row, column=2, value="Note")

        col_idx_by_period_id: Dict[str, int] = {}
        cur_col = 3
        for pc in period_cols:
            col_idx_by_period_id[pc["column_id"]] = cur_col
            sub_tag = pc.get("source_summary") or pc.get("source_type", "")
            hdr_text = f"{pc.get('label', '')}\n[{sub_tag}]"
            ws.cell(row=hdr_row, column=cur_col, value=escape_csv_formula_injection(hdr_text))
            cur_col += 1

        var_col_pairs: List[Dict[str, Any]] = []
        for vc in var_cols:
            amt_col = cur_col
            pct_col = cur_col + 1
            ws.cell(row=hdr_row, column=amt_col, value=escape_csv_formula_injection(f"Change\n({vc['target_label']} - {vc['base_label']})"))
            ws.cell(row=hdr_row, column=pct_col, value=escape_csv_formula_injection("Change %"))
            var_col_pairs.append({
                "amt_col": amt_col,
                "pct_col": pct_col,
                "target_col": col_idx_by_period_id.get(vc["target_col_id"]),
                "base_col": col_idx_by_period_id.get(vc["base_col_id"]),
                "target_avail": next((p["statement_available"] for p in period_cols if p["column_id"] == vc["target_col_id"]), False),
                "base_avail": next((p["statement_available"] for p in period_cols if p["column_id"] == vc["base_col_id"]), False),
            })
            cur_col += 2

        for c_i in range(1, total_excel_cols + 1):
            cell = ws.cell(row=hdr_row, column=c_i)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(
                horizontal="left" if c_i == 1 else "center",
                vertical="center",
                wrap_text=True,
            )
            cell.border = self.thin_border
        ws.row_dimensions[hdr_row].height = 30

        # Track detail row indices per section and total row indices for 100% live Excel formulas
        section_row_ranges: Dict[str, List[int]] = {}
        tag_to_row: Dict[str, int] = {}

        curr_row = 5
        for r in rows:
            is_header = bool(r.get("is_header"))
            is_total = bool(r.get("is_total"))
            if hide_zeros and r.get("all_zero") and not is_header and not is_total:
                continue

            tag = r.get("tag") or ""
            sec_key = r.get("section_key") or ""
            title_txt = r.get("title") or ""

            if is_header and not is_total:
                ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(title_txt)).font = self.font_section
                for c_i in range(1, total_excel_cols + 1):
                    ws.cell(row=curr_row, column=c_i).fill = self.fill_subtle
                    ws.cell(row=curr_row, column=c_i).border = self.thin_border
                curr_row += 1
                continue

            if not is_header and not is_total:
                section_row_ranges.setdefault(sec_key, []).append(curr_row)

            tag_to_row[tag] = curr_row

            label_cell = ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(title_txt))
            label_cell.font = self.font_bold if is_total else self.font_regular
            label_cell.alignment = Alignment(horizontal="left", vertical="center", indent=0 if is_total else 1)

            note_val = r.get("note") or ""
            note_cell = ws.cell(
                row=curr_row,
                column=2,
                value=int(note_val) if str(note_val).isdigit() else escape_csv_formula_injection(str(note_val)),
            )
            note_cell.alignment = Alignment(horizontal="center", vertical="center")
            note_cell.font = self.font_bold if is_total else self.font_muted

            is_grand_total = tag in ("TOTAL_ASSETS", "TOTAL_EQUITY_LIAB", "PAT")
            row_border = self.double_bottom_border if is_grand_total else self.thin_border

            if is_total:
                label_cell.fill = self.fill_total
                note_cell.fill = self.fill_total
            label_cell.border = row_border
            note_cell.border = row_border

            for pc in period_cols:
                cid = pc["column_id"]
                c_idx = col_idx_by_period_id[cid]
                c_let = get_column_letter(c_idx)
                cell = ws.cell(row=curr_row, column=c_idx)
                cell.border = row_border
                if is_total:
                    cell.fill = self.fill_total

                if not pc.get("statement_available", True):
                    cell.value = "—"
                    cell.font = self.font_muted
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    continue

                if is_total:
                    cell.font = self.font_formula
                    cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                    cell.value = self._build_total_formula(
                        tag=tag,
                        col_letter=c_let,
                        section_row_ranges=section_row_ranges,
                        tag_to_row=tag_to_row,
                        is_bs=is_bs,
                    )
                else:
                    num_val = (r.get("values") or {}).get(cid)
                    cell.value = float(num_val) if num_val is not None else 0.0
                    cell.font = self.font_muted if abs(float(cell.value)) < 0.005 else self.font_regular
                    cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                    cell.alignment = Alignment(horizontal="right", vertical="center")

            # Variance Columns (live Excel formulas!)
            for vp in var_col_pairs:
                amt_cell = ws.cell(row=curr_row, column=vp["amt_col"])
                pct_cell = ws.cell(row=curr_row, column=vp["pct_col"])
                amt_cell.border = row_border
                pct_cell.border = row_border
                if is_total:
                    amt_cell.fill = self.fill_total
                    pct_cell.fill = self.fill_total

                if not (vp["target_avail"] and vp["base_avail"] and vp["target_col"] and vp["base_col"]):
                    amt_cell.value = "—"
                    pct_cell.value = "—"
                    amt_cell.font = self.font_muted
                    pct_cell.font = self.font_muted
                    amt_cell.alignment = Alignment(horizontal="right", vertical="center")
                    pct_cell.alignment = Alignment(horizontal="right", vertical="center")
                    continue

                t_let = get_column_letter(vp["target_col"])
                b_let = get_column_letter(vp["base_col"])
                amt_cell.value = f"={t_let}{curr_row}-{b_let}{curr_row}"
                amt_cell.number_format = "+#,##0.00;(#,##0.00);\"0.00\""
                amt_cell.font = self.font_formula if is_total else self.font_regular

                pct_cell.value = f'=IF(ABS({b_let}{curr_row})>0.001, ({t_let}{curr_row}-{b_let}{curr_row})/ABS({b_let}{curr_row}), 0)'
                pct_cell.number_format = "+0.0%;(0.0%);\"—\""
                pct_cell.font = self.font_formula if is_total else self.font_regular

            curr_row += 1

        # Add Balance Check verification footer on Comparative Balance Sheet
        if is_bs and "TOTAL_ASSETS" in tag_to_row and "TOTAL_EQUITY_LIAB" in tag_to_row:
            curr_row += 1
            ws.cell(row=curr_row, column=1, value="Balance Verification (Assets - Equity & Liabilities)").font = self.font_bold
            ws.cell(row=curr_row, column=1).border = self.thin_border
            ws.cell(row=curr_row, column=2, value="Check").alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2).border = self.thin_border
            r_a = tag_to_row["TOTAL_ASSETS"]
            r_l = tag_to_row["TOTAL_EQUITY_LIAB"]
            for pc in period_cols:
                c_idx = col_idx_by_period_id[pc["column_id"]]
                c_let = get_column_letter(c_idx)
                chk = ws.cell(row=curr_row, column=c_idx)
                chk.border = self.thin_border
                if pc.get("statement_available", True):
                    chk.value = f"={c_let}{r_a}-{c_let}{r_l}"
                    chk.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                    chk.font = self.font_formula
                else:
                    chk.value = "—"
                    chk.font = self.font_muted
                    chk.alignment = Alignment(horizontal="right")

        ws.freeze_panes = "C5"
        self._auto_fit(ws)

    @staticmethod
    def _build_total_formula(
        tag: str,
        col_letter: str,
        section_row_ranges: Dict[str, List[int]],
        tag_to_row: Dict[str, int],
        is_bs: bool,
    ) -> str:
        def _sum_sec(sec_key: str) -> str:
            r_list = section_row_ranges.get(sec_key) or []
            if not r_list:
                return "=0"
            if len(r_list) == 1:
                return f"={col_letter}{r_list[0]}"
            return f"=SUM({col_letter}{min(r_list)}:{col_letter}{max(r_list)})"

        if is_bs:
            if tag == "SUM_NCA":
                return _sum_sec("H_NCA")
            if tag == "SUM_CA":
                return _sum_sec("H_CA")
            if tag == "TOTAL_ASSETS":
                r_nca = tag_to_row.get("SUM_NCA")
                r_ca = tag_to_row.get("SUM_CA")
                return f"={col_letter}{r_nca}+{col_letter}{r_ca}" if (r_nca and r_ca) else "=0"
            if tag == "SUM_EQUITY":
                return _sum_sec("H_EQUITY")
            if tag == "SUM_NCL":
                return _sum_sec("H_NCL")
            if tag == "SUM_CL":
                return _sum_sec("H_CL")
            if tag == "TOTAL_LIAB":
                r_ncl = tag_to_row.get("SUM_NCL")
                r_cl = tag_to_row.get("SUM_CL")
                return f"={col_letter}{r_ncl}+{col_letter}{r_cl}" if (r_ncl and r_cl) else "=0"
            if tag == "TOTAL_EQUITY_LIAB":
                r_eq = tag_to_row.get("SUM_EQUITY")
                r_liab = tag_to_row.get("TOTAL_LIAB")
                return f"={col_letter}{r_eq}+{col_letter}{r_liab}" if (r_eq and r_liab) else "=0"
        else:
            if tag == "TOTAL_INCOME":
                return _sum_sec("H_INC")
            if tag == "TOTAL_EXP":
                return _sum_sec("H_EXP")
            if tag == "PBT":
                r_inc = tag_to_row.get("TOTAL_INCOME")
                r_exp = tag_to_row.get("TOTAL_EXP")
                return f"={col_letter}{r_inc}-{col_letter}{r_exp}" if (r_inc and r_exp) else "=0"
            if tag == "PAT":
                r_pbt = tag_to_row.get("PBT")
                tax_rows = section_row_ranges.get("H_TAX") or []
                if not r_pbt:
                    return "=0"
                if not tax_rows:
                    return f"={col_letter}{r_pbt}"
                if len(tax_rows) == 1:
                    return f"={col_letter}{r_pbt}-{col_letter}{tax_rows[0]}"
                return f"={col_letter}{r_pbt}-SUM({col_letter}{min(tax_rows)}:{col_letter}{max(tax_rows)})"
        return "=0"

    def _write_sources_sheet(self, wb: openpyxl.Workbook, built_payload: Dict[str, Any]) -> None:
        ws = wb.create_sheet(title="Sources_&_Reconciliation")
        ws.views.sheetView[0].showGridLines = True
        comp = built_payload.get("comparison") or {}

        apply_company_header_banner(
            ws,
            title="Period Sources, Scale Normalizations & HITL Reconciliation Audit Log",
            last_col_letter="F",
            company_name=self.company_name or comp.get("company_name"),
            logo_path=self.logo_path,
            horizontal_align="left",
        )

        headers = ["Period Label", "Source Type", "Source File / Run ID", "Scale Normalization", "BS / P&L Status", "Details"]
        for c_i, h in enumerate(headers, start=1):
            c = ws.cell(row=3, column=c_i, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = self.thin_border
        ws.row_dimensions[3].height = 24

        curr_row = 4
        for p in (comp.get("periods") or []):
            src_type = p.get("source_type", "RUN")
            if src_type == "RUN":
                src_ref = p.get("run_id") or p.get("run_name") or "—"
                scale_txt = "Units (Native Run)"
                status_txt = f"Run Status: {p.get('run_status', 'COMPLETED')}"
                details_txt = "Read-only Consolidation Run snapshot (unmodified)."
            else:
                bs_d = p.get("bs_data")
                pl_d = p.get("pl_data")
                files = [d.get("source_filename") for d in (bs_d, pl_d) if d and d.get("source_filename")]
                scales = [d.get("source_scale") for d in (bs_d, pl_d) if d and d.get("source_scale")]
                src_ref = ", ".join(dict.fromkeys(files)) or "Manual Upload"
                scale_txt = ", ".join(dict.fromkeys(scales)) or "units"
                parts = []
                parts.append("BS: Uploaded" if bs_d else "BS: Not uploaded")
                parts.append("P&L: Uploaded" if pl_d else "P&L: Not uploaded")
                status_txt = " | ".join(parts)
                warn_msgs = []
                for d_lbl, d_obj in (("BS", bs_d), ("P&L", pl_d)):
                    if d_obj and d_obj.get("has_reconciliation_warning"):
                        warn_msgs.append(f"{d_lbl} variance: {d_obj.get('reconciliation_variance', 0):.2f}")
                details_txt = "; ".join(warn_msgs) if warn_msgs else "All extracted lines reconciled cleanly."

            vals = [
                p.get("label", ""),
                src_type,
                src_ref,
                scale_txt,
                status_txt,
                details_txt,
            ]
            for c_i, val in enumerate(vals, start=1):
                cell = ws.cell(row=curr_row, column=c_i, value=escape_csv_formula_injection(str(val)))
                cell.font = self.font_regular
                cell.border = self.thin_border
            curr_row += 1

        # Add HITL resolution log if any uploaded lines exist
        curr_row += 2
        ws.merge_cells(f"A{curr_row}:F{curr_row}")
        ws.cell(row=curr_row, column=1, value="Line-Level Reconciliation Decisions (Uploaded Periods)").font = self.font_section
        curr_row += 1

        hitl_headers = ["Period", "Statement", "Uploaded Line Item", "Matched / Target Line", "Provenance / Status", "Resolution Action"]
        for c_i, h in enumerate(hitl_headers, start=1):
            c = ws.cell(row=curr_row, column=c_i, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.border = self.thin_border
        curr_row += 1

        for p in (comp.get("periods") or []):
            if p.get("source_type") != "UPLOADED":
                continue
            for st_lbl, d_obj in (("Balance Sheet", p.get("bs_data")), ("Profit & Loss", p.get("pl_data"))):
                if not d_obj:
                    continue
                for ln in (d_obj.get("lines") or []):
                    vals = [
                        p.get("label", ""),
                        st_lbl,
                        ln.get("raw_title", ""),
                        ln.get("custom_title") or ln.get("matched_title") or ln.get("target_line_tag") or "—",
                        f"{ln.get('match_method', '')} ({ln.get('status', '')})",
                        f"{ln.get('resolution_action', '')} -> {ln.get('target_section_key', '')}",
                    ]
                    for c_i, val in enumerate(vals, start=1):
                        cell = ws.cell(row=curr_row, column=c_i, value=escape_csv_formula_injection(str(val)))
                        cell.font = self.font_regular
                        cell.border = self.thin_border
                    curr_row += 1

        self._auto_fit(ws)

    @staticmethod
    def _auto_fit(ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            max_len = 0
            for cell in col:
                if cell.row in (1, 2):
                    continue
                v = str(cell.value or "")
                if v.startswith("="):
                    max_len = max(max_len, 16)
                else:
                    for line in v.splitlines():
                        max_len = max(max_len, len(line))
            ws.column_dimensions[col_letter].width = max(12, min(48, max_len + 4))
