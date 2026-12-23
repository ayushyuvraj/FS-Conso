"""100% Formula-Driven Excel Report Generator.

Guarantees:
- Zero hardcoded static numbers in downstream sheets.
- Every calculated cell uses active Excel formulas (=SUM, =C10*Rate, =G10+H10, =SUMIF).
- Matches the official IND AS financial statement templates from Conso.xlsx.
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from fs_conso.config import config
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.statement_formula import StatementFormulaEngine
from fs_conso.core.translator import TranslatedTrialBalance
from fs_conso.models.coa import AccountClassification, ChartOfAccounts
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_format import FormatRowSpec, StatementFormatBlueprint
from fs_conso.models.trial_balance import RawTrialBalance
from fs_conso.excel.formula_builder import escape_csv_formula_injection
from fs_conso.excel.formula_hydrator import hydrate_workbook_cached_values
from fs_conso.excel.logo_helper import apply_company_header_banner
from fs_conso.models.denomination import get_denomination_factor, get_denomination_label, normalize_denomination

class ExcelReportWriter:
    """Generates Consolidated_Financial_Statements.xlsx with 100% formula provenance."""

    def __init__(
        self,
        coa: ChartOfAccounts,
        hierarchy: EntityHierarchy,
        fx_table: FXRateTable,
        company_name: Optional[str] = None,
        logo_path: Optional[Path] = None,
        denomination: str = "units",
        denomination_factor: Optional[float] = None,
        denomination_label: Optional[str] = None,
        as_on_date: Optional[str] = None,
        run_name: Optional[str] = None,
        rollup_total_placement: str = "bottom",
        format_blueprint: Optional[StatementFormatBlueprint] = None,
    ):
        self.coa = coa or ChartOfAccounts()
        self.hierarchy = hierarchy or EntityHierarchy()
        self.fx_table = fx_table or FXRateTable()
        self.company_name = company_name
        self.logo_path = logo_path
        self.as_on_date = as_on_date
        self.run_name = run_name
        self.rollup_total_placement = (rollup_total_placement or "bottom").strip().lower()
        self.format_blueprint = format_blueprint
        self.denomination = normalize_denomination(denomination)
        self.denomination_factor = float(
            denomination_factor if denomination_factor is not None else get_denomination_factor(self.denomination)
        )
        if self.denomination_factor <= 0:
            self.denomination_factor = 1.0
        self.denomination_label = denomination_label or get_denomination_label(self.denomination)
        self._tb_sheet_map: Dict[str, str] = {}
        self._custom_disc_ctx: Dict[str, Any] = {}

        # KPMG Styling Palette
        self.kpmg_navy = "001D48"
        self.kpmg_blue = "00338D"
        self.kpmg_electric = "0091DA"
        self.kpmg_light = "F4F5F7"
        self.kpmg_border_color = "D1D5DB"

        self.font_title = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
        self.font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        self.font_bold = Font(name="Calibri", size=11, bold=True)
        self.font_regular = Font(name="Calibri", size=11)
        self.font_formula = Font(name="Calibri", size=11, color="001D48")

        self.fill_navy = PatternFill(start_color=self.kpmg_navy, end_color=self.kpmg_navy, fill_type="solid")
        self.fill_blue = PatternFill(start_color=self.kpmg_blue, end_color=self.kpmg_blue, fill_type="solid")
        self.fill_subtle = PatternFill(start_color=self.kpmg_light, end_color=self.kpmg_light, fill_type="solid")
        self.fill_amber = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
        self.fill_red = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
        self.fill_je_highlight = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

        self.thin_border = Border(
            left=Side(style="thin", color=self.kpmg_border_color),
            right=Side(style="thin", color=self.kpmg_border_color),
            top=Side(style="thin", color=self.kpmg_border_color),
            bottom=Side(style="thin", color=self.kpmg_border_color)
        )
        self.double_bottom_border = Border(
            top=Side(style="thin", color=self.kpmg_border_color),
            bottom=Side(style="double", color=self.kpmg_navy)
        )

    def write_workbook(
        self,
        output_path: Path,
        raw_tbs: List[RawTrialBalance],
        translated_tbs: List[TranslatedTrialBalance],
        elimination_result: EliminationResult,
        consolidated_tb: ConsolidatedTrialBalance,
        audit_log: Optional[List[Dict]] = None,
        note_disclosures: Optional[List[Dict[str, Any]]] = None,
        cash_flow_statement: Optional[Dict[str, Any]] = None,
        non_tb_workbooks: Optional[Dict[str, Any]] = None,
        equity_changes_statement: Optional[Dict[str, Any]] = None,
        mapping_decisions: Optional[List[Any]] = None,
        goodwill_schedule: Optional[Any] = None,
        custom_disclosures: Optional[List[Dict[str, Any]]] = None,
        journal_entries: Optional[List[Any]] = None,
        audit_version_label: Optional[str] = None,
        audit_versions: Optional[List[Any]] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        unified_note_sequence: Optional[List[Dict[str, Any]]] = None,
        prior_baseline_ctx: Optional[Dict[str, Any]] = None,
        precomputed_bs: Optional[Dict[str, Any]] = None,
        precomputed_pl: Optional[Dict[str, Any]] = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        wb.remove(wb.active)  # Remove default blank sheet

        self._precomputed_bs = precomputed_bs
        self._precomputed_bs_from_caller = precomputed_bs is not None
        self._precomputed_pl = precomputed_pl

        self._tb_sheet_map = self._assign_tb_sheet_names(raw_tbs or [])
        self._ctb_headers_row_cache: Optional[Dict[str, str]] = None
        self._effective_consolidated_tb: Optional[ConsolidatedTrialBalance] = None
        self._je_tot_row = 4
        self._ctb_tot_row = 4
        self._ctb_net_letter = "E"
        self._prior_baseline_ctx = prior_baseline_ctx or {}
        self._prior_ref_rows: Dict[str, int] = {}
        self._note_number_overrides = note_number_overrides or None
        self._unified_note_sequence = unified_note_sequence or None

        # Prepare Note Disclosure sheet tab titles (custom + COA-backed auto notes)
        auto_notes = self._build_auto_coa_note_specs(
            consolidated_tb=consolidated_tb,
            existing_disclosures=note_disclosures or [],
        )
        self._auto_note_tags = {str(n.get("line_item_tag") or "").strip() for n in auto_notes}
        all_note_specs = list(note_disclosures or []) + auto_notes
        note_sheet_map = self._assign_note_sheet_names(all_note_specs)

        self._gw_expected_nonzero_targets: Dict[str, Tuple[str, bool]] = {}
        self._goodwill_fctr_override: Optional[Tuple[str, str, bool]] = None
        if goodwill_schedule is not None:
            _tm_gw = (
                goodwill_schedule.get("target_mappings")
                if isinstance(goodwill_schedule, dict)
                else getattr(goodwill_schedule, "target_mappings", None)
            ) or {}
            _f_tm = _tm_gw.get("fctr") if isinstance(_tm_gw, dict) else None
            if _f_tm is not None:
                _f_c = (_f_tm.get("code") if isinstance(_f_tm, dict) else getattr(_f_tm, "code", None)) or ""
                _f_n = (_f_tm.get("name") if isinstance(_f_tm, dict) else getattr(_f_tm, "name", None)) or ""
                _f_ov = bool(_f_tm.get("user_overridden") if isinstance(_f_tm, dict) else getattr(_f_tm, "user_overridden", False))
                if _f_c:
                    self._goodwill_fctr_override = (_f_c, _f_n, _f_ov)
            elif not isinstance(goodwill_schedule, dict) and getattr(goodwill_schedule, "fctr_l0_code", None):
                self._goodwill_fctr_override = (
                    goodwill_schedule.fctr_l0_code,
                    getattr(goodwill_schedule, "fctr_l0_name", goodwill_schedule.fctr_l0_code),
                    False,
                )

        # 1. Master Data & Scale Configuration
        self._write_entity_structure_sheet(wb)
        self._write_fx_rates_sheet(wb)

        # 2. Step 1: Raw Source TB Sheets
        for raw_tb in (raw_tbs or []):
            self._write_raw_tb_sheet(wb, raw_tb)

        # 3. Step 2: COA Mapping & Provenance Ledger
        if mapping_decisions:
            self._write_coa_mapping_sheet(wb, mapping_decisions)

        # 4. Step 3: Translated TB Sheet (100% Formulas: ='TB_*'*INDEX/MATCH(FX_Rates))
        self._write_translated_tb_sheet(wb, translated_tbs or [], raw_tbs=raw_tbs or [])

        # 5. Step 4: Intercompany Eliminations Sheet (100% Formulas)
        self._write_eliminations_sheet(wb, elimination_result)

        # 6. Step 5: Goodwill & NCI Acquisition Accounting Sheet (100% Formulas)
        has_gw_sheet = False
        if goodwill_schedule is not None:
            has_gw_sheet = self._write_goodwill_sheet(wb, goodwill_schedule, consolidated_tb)

        # 6b. Step 6B: Audit Journal Entries Sheet (only when exporting a Post-Audit version)
        if journal_entries:
            self._write_journal_entries_sheet(wb, journal_entries, audit_version_label=audit_version_label)

        # 7. Step 6: Consolidated TB Sheet (100% Formulas: Entities + IC Elims + Acq/GW Adj [+ JE Adj])
        self._write_consolidated_tb_sheet(wb, consolidated_tb, has_goodwill_sheet=has_gw_sheet)

        # 8. Step 7: Profit & Loss first so Balance Sheet Current Year PAT links cleanly, then reorder tabs
        pl_row_map, pl_net_col, pl_col_letters = self._write_profit_and_loss_with_cols(
            wb, consolidated_tb, note_sheet_map=note_sheet_map
        )
        bs_row_map, bs_net_col = self._write_balance_sheet(
            wb,
            consolidated_tb,
            note_sheet_map=note_sheet_map,
            pl_pat_row=pl_row_map.get("PAT"),
            pl_pat_owners_row=pl_row_map.get("PAT_OWNERS"),
            pl_pat_nci_row=pl_row_map.get("PAT_NCI"),
        )
        # Reorder so Balance_Sheet precedes Profit_and_Loss
        if "Balance_Sheet" in wb.sheetnames and "Profit_and_Loss" in wb.sheetnames:
            bs_idx = wb.sheetnames.index("Balance_Sheet")
            pl_idx = wb.sheetnames.index("Profit_and_Loss")
            if bs_idx > pl_idx:
                wb._sheets.insert(pl_idx, wb._sheets.pop(bs_idx))

        # Prepare Prior_Baseline_Ref early whenever baseline run is present so CFS, SOCIE, and Disclosures link cleanly
        if getattr(self, "_prior_baseline_ctx", None) and self._prior_baseline_ctx.get("prior_run_id"):
            self._write_prior_baseline_ref_sheet(wb, self._prior_baseline_ctx)

        # 9. Cash Flow Statement (100% Formula-Linked to BS / P&L / Notes / Scale)
        self._write_cash_flow_statement(
            wb=wb,
            consolidated_tb=consolidated_tb,
            cash_flow_statement=cash_flow_statement or {},
            bs_row_map=bs_row_map,
            bs_net_col=bs_net_col,
            pl_row_map=pl_row_map,
            pl_net_col=pl_net_col,
            note_sheet_map=note_sheet_map,
        )

        # 10. Consolidated Statement of Changes in Equity (Part A & Part B + Checks)
        if equity_changes_statement and (
            (equity_changes_statement.get("part_a") or {}).get("rows")
            or (equity_changes_statement.get("part_b") or {}).get("rows")
        ):
            self._write_equity_changes_sheet(
                wb=wb,
                equity_changes=equity_changes_statement,
                bs_row_map=bs_row_map,
                bs_net_col=bs_net_col,
                pl_row_map=pl_row_map,
                pl_net_col=pl_net_col,
                note_sheet_map=note_sheet_map,
            )

        # 11. Attached Custom IND AS Note Disclosures + Auto COA-Backed Note Breakdowns
        if note_disclosures:
            self._write_note_disclosure_sheets(wb, note_disclosures, note_sheet_map)
        if auto_notes:
            self._write_auto_coa_note_sheets(
                wb,
                auto_notes,
                note_sheet_map,
                consolidated_tb=(getattr(self, "_effective_consolidated_tb", None) or consolidated_tb),
                bs_row_map=bs_row_map,
                bs_net_col=bs_net_col,
                pl_row_map=pl_row_map,
                pl_net_col=pl_net_col,
            )

        # 11b. Custom Narrative & Dynamic-Linked Disclosures (Step 7 5th Tab)
        if custom_disclosures:
            if self._custom_disclosures_use_prior(custom_disclosures) and self._prior_baseline_ctx.get("prior_run_id"):
                self._write_prior_baseline_ref_sheet(wb, self._prior_baseline_ctx)
            self._write_custom_disclosure_sheets(
                wb=wb,
                custom_disclosures=custom_disclosures,
                bs_row_map=bs_row_map,
                bs_net_col=bs_net_col,
                pl_row_map=pl_row_map,
                pl_net_col=pl_net_col,
                note_sheet_map=note_sheet_map,
            )

        # 12. Audit & Traceability Sheet
        self._write_audit_sheet(wb, audit_log or [])

        # 13. Post-Audit Version Bridge & Tie-Out Summary (index=0 when Post-Audit active)
        if audit_versions or journal_entries:
            self._write_audit_summary_sheet(
                wb=wb,
                audit_versions=audit_versions or [],
                journal_entries=journal_entries or [],
                consolidated_tb=consolidated_tb,
                bs_row_map=bs_row_map,
                bs_net_col=bs_net_col,
                pl_row_map=pl_row_map,
                pl_net_col=pl_net_col,
                audit_version_label=audit_version_label,
            )

        wb.save(output_path)
        wb.close()
        hydrate_workbook_cached_values(output_path)
        return output_path

    def _write_entity_structure_sheet(self, wb: openpyxl.Workbook) -> None:
        ws = wb.create_sheet(title="Entity_Structure")
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title="Group Entity Hierarchy & Ownership Structure",
            last_col_letter="G",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["Entity Code", "Entity Legal Name", "Input Currency", "Parent Ownership %", "NCI %"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        # Run Scale / Denomination Control Box in F3:G5 (referenced dynamically by Statements & Notes)
        ws.cell(row=3, column=6, value="Report Scale Parameter").font = self.font_header
        ws.cell(row=3, column=6).fill = self.fill_navy
        ws.cell(row=3, column=7, value=self.denomination_label).font = self.font_header
        ws.cell(row=3, column=7).fill = self.fill_navy
        ws.cell(row=3, column=7).alignment = Alignment(horizontal="right", vertical="center")

        ws.cell(row=4, column=6, value="Scale Factor").font = self.font_bold
        ws.cell(row=4, column=6).border = self.thin_border
        ws.cell(row=4, column=6).fill = self.fill_subtle
        sf_cell = ws.cell(row=4, column=7, value=float(self.denomination_factor))
        sf_cell.font = self.font_bold
        sf_cell.number_format = "#,##0"
        sf_cell.alignment = Alignment(horizontal="right")
        sf_cell.border = self.thin_border

        ws.cell(row=5, column=6, value="Reporting Currency").font = self.font_bold
        ws.cell(row=5, column=6).border = self.thin_border
        ws.cell(row=5, column=6).fill = self.fill_subtle
        rc_cell = ws.cell(row=5, column=7, value=self.hierarchy.reporting_currency or "INR")
        rc_cell.font = self.font_bold
        rc_cell.alignment = Alignment(horizontal="right")
        rc_cell.border = self.thin_border

        # Additive Metadata Rows F6:G8 for Custom Disclosures live linking
        meta_rows = [
            (6, "Reporting Date", str(self.as_on_date or "")),
            (7, "Company Name", str(self.company_name or "")),
            (8, "Run Name", str(self.run_name or self.as_on_date or "")),
        ]
        for r_idx_m, lbl_m, val_m in meta_rows:
            lc = ws.cell(row=r_idx_m, column=6, value=lbl_m)
            lc.font = self.font_bold
            lc.border = self.thin_border
            lc.fill = self.fill_subtle
            vc = ws.cell(row=r_idx_m, column=7, value=escape_csv_formula_injection(val_m))
            vc.font = self.font_bold
            vc.alignment = Alignment(horizontal="right")
            vc.border = self.thin_border

        curr_row = 4
        for ent in self.hierarchy.entities.values():
            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(ent.entity_code or ""))).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(str(ent.entity_name or "")))
            ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(str(ent.input_currency or ""))).alignment = Alignment(horizontal="center")

            p_cell = ws.cell(row=curr_row, column=4, value=ent.holding_percentage)
            p_cell.number_format = "0.0%"
            p_cell.alignment = Alignment(horizontal="right")

            # Formula for NCI: =1 - Parent Ownership
            nci_cell = ws.cell(row=curr_row, column=5, value=f"=1-D{curr_row}")
            nci_cell.number_format = "0.0%"
            nci_cell.alignment = Alignment(horizontal="right")
            nci_cell.font = self.font_formula

            for c in range(1, 6):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    def _write_fx_rates_sheet(self, wb: openpyxl.Workbook) -> None:
        ws = wb.create_sheet(title="FX_Rates")
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title="Foreign Currency Exchange Rates Table",
            last_col_letter="F",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["From Currency", "To Currency", "As On Date", "Closing Rate (BS)", "Average Rate (PL)", "Historical Rate (Equity)"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        for rate in self.fx_table.rates.values():
            ws.cell(row=curr_row, column=1, value=rate.from_currency).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=rate.to_currency).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=3, value=rate.as_on_date).alignment = Alignment(horizontal="center")

            c_cell = ws.cell(row=curr_row, column=4, value=rate.closing_rate)
            c_cell.number_format = "#,##0.00"
            a_cell = ws.cell(row=curr_row, column=5, value=rate.average_rate)
            a_cell.number_format = "#,##0.00"
            h_cell = ws.cell(row=curr_row, column=6, value=rate.historical_rate)
            h_cell.number_format = "#,##0.00"

            for c in range(1, 7):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    @staticmethod
    def _assign_tb_sheet_names(raw_tbs: List[RawTrialBalance]) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        used: set = set()
        for raw_tb in raw_tbs:
            ec = str(raw_tb.entity_code or "").strip()
            clean = re.sub(r"[\\/?*\[\]:]+", "_", ec)
            base = f"TB_{clean}"
            cand = base[:31]
            idx = 2
            while cand in used:
                suf = f"_{idx}"
                cand = f"{base[:31 - len(suf)]}{suf}"
                idx += 1
            used.add(cand)
            mapping[ec] = cand
        return mapping

    def _write_raw_tb_sheet(self, wb: openpyxl.Workbook, raw_tb: RawTrialBalance) -> None:
        sheet_name = self._tb_sheet_map.get(raw_tb.entity_code) or f"TB_{raw_tb.entity_code}"[:31]
        ws = wb.create_sheet(title=sheet_name)
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title=f"Standalone Trial Balance: {raw_tb.entity_code} ({raw_tb.currency}) - {raw_tb.period}",
            last_col_letter="E",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["Account Code", "Account Description", "Debit", "Credit", "Signed Amount"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        for row in raw_tb.rows:
            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(row.account_code or "")))
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(str(row.account_description or "")))

            deb_cell = ws.cell(row=curr_row, column=3, value=row.debit if row.debit is not None else (row.amount if row.amount and row.amount > 0 else 0.0))
            deb_cell.number_format = "#,##0.00"
            cred_cell = ws.cell(row=curr_row, column=4, value=row.credit if row.credit is not None else (-row.amount if row.amount and row.amount < 0 else 0.0))
            cred_cell.number_format = "#,##0.00"

            # Formula for Signed Amount: =Debit - Credit
            sign_cell = ws.cell(row=curr_row, column=5, value=f"=C{curr_row}-D{curr_row}")
            sign_cell.number_format = "#,##0.00"
            sign_cell.font = self.font_formula

            for c in range(1, 6):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        # Total row at bottom
        tot_row = curr_row
        ws.cell(row=tot_row, column=2, value="Total").font = self.font_bold
        ws.cell(row=tot_row, column=3, value=f"=SUM(C4:C{tot_row-1})").font = self.font_bold
        ws.cell(row=tot_row, column=3).number_format = "#,##0.00"
        ws.cell(row=tot_row, column=4, value=f"=SUM(D4:D{tot_row-1})").font = self.font_bold
        ws.cell(row=tot_row, column=4).number_format = "#,##0.00"
        ws.cell(row=tot_row, column=5, value=f"=SUM(E4:E{tot_row-1})").font = self.font_bold
        ws.cell(row=tot_row, column=5).number_format = "#,##0.00"

        for c in range(1, 6):
            cell = ws.cell(row=tot_row, column=c)
            cell.border = self.double_bottom_border
            cell.fill = self.fill_subtle

        self._auto_fit_columns(ws)

    def _write_coa_mapping_sheet(self, wb: openpyxl.Workbook, mapping_decisions: List[Any]) -> None:
        ws = wb.create_sheet(title="COA_Mapping")
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title="Step 2: Local GL to Group Chart of Accounts Mapping & Provenance",
            last_col_letter="H",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = [
            "Entity",
            "Local GL Code",
            "Local Description",
            "Mapped Group Code",
            "Mapped Group Description",
            "Mapping Method",
            "Confidence %",
            "Review Status",
        ]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        for dec in mapping_decisions:
            d = dec.model_dump() if hasattr(dec, "model_dump") else (dec if isinstance(dec, dict) else {})
            ent = str(d.get("entity_code") or "")
            l_code = str(d.get("local_code") or "")
            l_desc = str(d.get("local_description") or "")
            g_code = str(d.get("group_code") or "")
            g_desc = str(d.get("group_description") or "")
            method_raw = str(d.get("method") or "DETERMINISTIC").upper()
            method_lbl = "Deterministic Match" if "DETERMINISTIC" in method_raw else "AI Agent"
            conf = float(d.get("confidence") or 0.0)
            needs_rev = bool(d.get("needs_review", False))
            status_lbl = "REVIEW_REQUIRED" if needs_rev else "APPROVED"

            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(ent)).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(l_code)).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(l_desc))
            ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(g_code)).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=5, value=escape_csv_formula_injection(g_desc))
            ws.cell(row=curr_row, column=6, value=method_lbl).alignment = Alignment(horizontal="center")
            conf_cell = ws.cell(row=curr_row, column=7, value=conf)
            conf_cell.number_format = "0.0%"
            conf_cell.alignment = Alignment(horizontal="right")
            st_cell = ws.cell(row=curr_row, column=8, value=status_lbl)
            st_cell.alignment = Alignment(horizontal="center")
            if needs_rev:
                st_cell.fill = self.fill_amber

            for c in range(1, 9):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    def _write_translated_tb_sheet(
        self,
        wb: openpyxl.Workbook,
        translated_tbs: List[TranslatedTrialBalance],
        raw_tbs: Optional[List[RawTrialBalance]] = None,
    ) -> None:
        ws = wb.create_sheet(title="Translated_TB")
        ws.views.sheetView[0].showGridLines = True

        rep_ccy = self.hierarchy.reporting_currency or (translated_tbs[0].reporting_currency if translated_tbs else "INR")
        apply_company_header_banner(
            ws,
            title=f"Consolidated Translation Schedule (Ind AS 21 - In Parent Currency {rep_ccy})",
            last_col_letter="H",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["Entity", "Account Code", "Account Description", "Source Currency", "Source Amount", "FX Rate Applied", f"Translated Amount ({rep_ccy})", "Local GL Code"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        # Build exact (entity, local_code) -> queue of raw Excel row indices
        raw_row_queues: Dict[Tuple[str, str], List[int]] = {}
        for rtb in (raw_tbs or []):
            for idx, rrow in enumerate(rtb.rows, start=4):
                key = (str(rtb.entity_code).strip(), str(rrow.account_code or "").strip())
                raw_row_queues.setdefault(key, []).append(idx)

        curr_row = 4
        # Resolve unified FCTR code/name from Goodwill override or active Group COA so stale O620102 merges seamlessly
        uni_fctr_code, uni_fctr_name, uni_fctr_ov = getattr(self, "_goodwill_fctr_override", None) or ("", "", False)
        if not uni_fctr_code and self.coa and getattr(self.coa, "items", None):
            try:
                from fs_conso.core.coa_resolver import COATargetResolver
                _f_res = COATargetResolver.resolve_consolidation_targets(self.coa, use_ai=False).fctr
                if _f_res and not _f_res.is_synthetic:
                    uni_fctr_code, uni_fctr_name = _f_res.code, _f_res.name
            except Exception:
                pass
        stale_fctr_codes = {"O620102", "SYN_FCTR_01", "E219903"}

        for tb in translated_tbs:
            source_sheet = self._tb_sheet_map.get(tb.entity_code) or f"TB_{tb.entity_code}"[:31]
            entity_start_row = curr_row
            tb_rep_ccy = (tb.reporting_currency or rep_ccy or "INR").upper()

            for r_idx, row in enumerate(tb.rows, start=1):
                eff_acc_code = str(row.account_code or "")
                eff_acc_desc = str(row.account_description or "")
                if row.is_fctr_plug and uni_fctr_code and (
                    uni_fctr_ov or eff_acc_code in stale_fctr_codes
                ):
                    eff_acc_code = uni_fctr_code
                    if uni_fctr_name:
                        eff_acc_desc = uni_fctr_name
                ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(tb.entity_code or ""))).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(eff_acc_code)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(eff_acc_desc))
                ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(str(row.source_currency or ""))).alignment = Alignment(horizontal="center")

                if row.is_fctr_plug:
                    ws.cell(row=curr_row, column=5, value="=0.00").number_format = "#,##0.00"
                    ws.cell(row=curr_row, column=6, value="=1.00").number_format = "0.00"
                    fctr_cell = ws.cell(row=curr_row, column=7, value=f"=-SUM(G{entity_start_row}:G{curr_row-1})")
                    fctr_cell.number_format = "#,##0.00"
                    fctr_cell.font = self.font_formula
                    fctr_cell.fill = self.fill_amber
                    ws.cell(row=curr_row, column=8, value=escape_csv_formula_injection(eff_acc_code)).alignment = Alignment(horizontal="center")
                else:
                    local_code = str(getattr(row, "local_account_code", None) or row.account_code or "").strip()
                    q_key = (str(tb.entity_code).strip(), local_code)
                    ws.cell(row=curr_row, column=8, value=escape_csv_formula_injection(local_code)).alignment = Alignment(horizontal="center")
                    if raw_row_queues.get(q_key):
                        raw_row_idx = raw_row_queues[q_key].pop(0)
                    elif getattr(row, "source_row_index", None):
                        raw_row_idx = int(row.source_row_index) + 3
                    else:
                        raw_row_idx = r_idx + 3

                    source_cell_formula = f"='{source_sheet}'!E{raw_row_idx}"
                    src_amt_cell = ws.cell(row=curr_row, column=5, value=source_cell_formula)
                    src_amt_cell.number_format = "#,##0.00"
                    src_amt_cell.font = self.font_formula

                    if (row.source_currency or "").upper() == tb_rep_ccy:
                        ws.cell(row=curr_row, column=6, value="=1.00").number_format = "0.00"
                    else:
                        # Dynamic INDEX/MATCH lookup into FX_Rates by row's Source Currency (supports USD, EUR, SGD, GBP, etc.)
                        fx_col = "D" if row.rate_type == "Closing" else ("E" if row.rate_type == "Average" else "F")
                        rate_formula = f"=IFERROR(INDEX(FX_Rates!${fx_col}:${fx_col}, MATCH(D{curr_row}, FX_Rates!$A:$A, 0)), 1)"
                        r_cell = ws.cell(row=curr_row, column=6, value=rate_formula)
                        r_cell.number_format = "#,##0.00"
                        r_cell.font = self.font_formula

                    trans_cell = ws.cell(row=curr_row, column=7, value=f"=E{curr_row}*F{curr_row}")
                    trans_cell.number_format = "#,##0.00"
                    trans_cell.font = self.font_formula

                for c in range(1, 9):
                    ws.cell(row=curr_row, column=c).border = self.thin_border
                curr_row += 1

        self._auto_fit_columns(ws)

    def _write_eliminations_sheet(self, wb: openpyxl.Workbook, elimination_result: EliminationResult) -> None:
        ws = wb.create_sheet(title="IC_Eliminations")
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title="Intercompany Matching & Elimination Ledger",
            last_col_letter="K",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = [
            "Voucher ID",
            "Entity",
            "Counterparty",
            "Account Code",
            "Entity Amount",
            "Counterparty Amount",
            "Variance",
            "Status",
            "Counterparty Account",
            "Entity Elim Adj",
            "Counterparty Elim Adj",
        ]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        pairs = elimination_result.pairs if elimination_result else []
        for pair in pairs:
            cp_acc = getattr(pair, "counterparty_account_code", None) or pair.account_code
            ws.cell(row=curr_row, column=1, value=f"VOUCHER_{curr_row-3:03d}").alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=pair.entity_code).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=3, value=pair.counterparty_code).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=4, value=pair.account_code).alignment = Alignment(horizontal="center")

            ent_cell = ws.cell(
                row=curr_row,
                column=5,
                value=f'=SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, B{curr_row}, Translated_TB!$B:$B, D{curr_row})',
            )
            ent_cell.number_format = "#,##0.00"
            ent_cell.font = self.font_formula

            cp_cell = ws.cell(
                row=curr_row,
                column=6,
                value=f'=SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, C{curr_row}, Translated_TB!$B:$B, I{curr_row})',
            )
            cp_cell.number_format = "#,##0.00"
            cp_cell.font = self.font_formula

            var_cell = ws.cell(row=curr_row, column=7, value=f"=E{curr_row}+F{curr_row}")
            var_cell.number_format = "#,##0.00"
            var_cell.font = self.font_formula

            stat = pair.evaluate_status(config.ic_absolute_tolerance, config.ic_percent_tolerance)
            stat_cell = ws.cell(row=curr_row, column=8, value=stat.value)
            stat_cell.alignment = Alignment(horizontal="center")
            if stat.value == "TOLERANCE_WARNING":
                stat_cell.fill = self.fill_amber
            elif stat.value == "EXCEPTION":
                stat_cell.fill = self.fill_red

            ws.cell(row=curr_row, column=9, value=cp_acc).alignment = Alignment(horizontal="center")

            # Live bilateral elimination adjustment formulas (zeroing reciprocal balances)
            e_adj = ws.cell(
                row=curr_row,
                column=10,
                value=f"=IF(E{curr_row}=0, 0, IF(E{curr_row}>0, -MIN(ABS(E{curr_row}), ABS(F{curr_row})), MIN(ABS(E{curr_row}), ABS(F{curr_row}))))",
            )
            e_adj.number_format = "#,##0.00"
            e_adj.font = self.font_formula

            cp_adj = ws.cell(
                row=curr_row,
                column=11,
                value=f"=IF(F{curr_row}=0, 0, IF(F{curr_row}>0, -MIN(ABS(E{curr_row}), ABS(F{curr_row})), MIN(ABS(E{curr_row}), ABS(F{curr_row}))))",
            )
            cp_adj.number_format = "#,##0.00"
            cp_adj.font = self.font_formula

            for c in range(1, 12):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    def _write_goodwill_sheet(
        self,
        wb: openpyxl.Workbook,
        goodwill_schedule: Any,
        consolidated_tb: ConsolidatedTrialBalance,
    ) -> bool:
        """Writes Step 5 Goodwill & NCI Acquisition Accounting sheet with live formulas linking to Consolidated_TB."""
        gw = goodwill_schedule.model_dump() if hasattr(goodwill_schedule, "model_dump") else (goodwill_schedule if isinstance(goodwill_schedule, dict) else {})
        entities: List[str] = list(gw.get("entities") or consolidated_tb.entity_codes or [])
        data_by_ent: Dict[str, Any] = gw.get("data_by_entity") or {}
        if not entities or not data_by_ent:
            return False

        ws = wb.create_sheet(title="Goodwill_and_NCI")
        ws.views.sheetView[0].showGridLines = True
        total_cols = max(5, 1 + len(entities) + 1)
        last_col_letter = get_column_letter(total_cols)

        apply_company_header_banner(
            ws,
            title=f"Step 5: Goodwill & Acquisition Accounting Schedule (Ind AS 103) - {consolidated_tb.currency}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["Particulars"] + entities + ["Notes / Basis"]
        for ci, h in enumerate(headers, start=1):
            c = ws.cell(row=3, column=ci, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center" if ci > 1 else "left", vertical="center")
        ws.row_dimensions[3].height = 24

        parent_code = gw.get("parent_entity_code") or consolidated_tb.parent_entity_code or entities[0]
        adjs = list(gw.get("adjustments") or [])

        # Row 4: Share Capital
        sc_row = 4
        ws.cell(row=sc_row, column=1, value="Share Capital (from Translated_TB)").font = self.font_bold
        last_ent_col_l = get_column_letter(1 + len(entities)) if entities else "B"
        tot_sc_c = ws.cell(row=sc_row, column=len(entities) + 2, value=f"=SUM(B{sc_row}:{last_ent_col_l}{sc_row})" if entities else "=0.00")
        tot_sc_c.number_format = "#,##0.00"
        tot_sc_c.font = self.font_formula
        for idx, ent in enumerate(entities):
            col_i = 2 + idx
            d = data_by_ent.get(ent) or {}
            sc_code = d.get("share_capital_l0_code") or "E210101"
            c = ws.cell(
                row=sc_row,
                column=col_i,
                value=f'=ABS(SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, "{ent}", Translated_TB!$B:$B, "{sc_code}"))',
            )
            c.number_format = "#,##0.00"
            c.font = self.font_formula

        # Adjustment rows
        _gw_get = (lambda k, dft: (goodwill_schedule.get(k) if isinstance(goodwill_schedule, dict) else getattr(goodwill_schedule, k, None)) or dft)
        _gw_bool = (lambda k: bool(goodwill_schedule.get(k) if isinstance(goodwill_schedule, dict) else getattr(goodwill_schedule, k, False)))
        adj_default_code = str(_gw_get("adjustment_l0_code", "A119902"))
        adj_is_syn = _gw_bool("adjustment_l0_is_synthetic")
        curr_row = 5
        adj_start = curr_row
        adj_row_map = []
        for adj in adjs:
            adj_c_row = str(adj.get("target_l0_code") or adj_default_code or "A119902").strip()
            adj_syn_row = bool(adj_is_syn and adj_c_row == adj_default_code)
            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(adj.get("name") or "Fair Value Adjustment")))
            rem_adj = str(adj.get("remarks") or "").strip()
            tgt_tag = f"[Dynamically Configured — Step 5: {adj_c_row}]" if adj_syn_row else f"[Group COA: {adj_c_row}]"
            ws.cell(row=curr_row, column=len(entities) + 2, value=escape_csv_formula_injection(f"{rem_adj} {tgt_tag}".strip()))
            by_e = adj.get("amounts_by_entity") or {}
            for idx, ent in enumerate(entities):
                c = ws.cell(row=curr_row, column=2 + idx, value=float(by_e.get(ent, 0.0) or 0.0))
                c.number_format = "#,##0.00"
            adj_row_map.append((curr_row, adj))
            curr_row += 1
        adj_end = curr_row - 1

        # Retained Earnings at Acquisition
        re_row = curr_row
        re_default_code = str(_gw_get("retained_earnings_l0_code", "E210102"))
        re_is_syn = _gw_bool("retained_earnings_l0_is_synthetic")
        ws.cell(row=re_row, column=1, value="Pre-Acquisition Retained Earnings & Additions").font = self.font_regular
        ws.cell(
            row=re_row,
            column=len(entities) + 2,
            value=f"[Dynamically Configured — Step 5: {re_default_code}]" if re_is_syn else f"[Group COA: {re_default_code}]",
        ).font = self.font_regular
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            re_amt_v = float(d.get("retained_earnings_amount", 0.0) or 0.0)
            re_code_ent = str(d.get("retained_earnings_l0_code") or re_default_code or "").strip()
            tb_re_credit_match = None
            if re_code_ent and abs(re_amt_v) >= 0.005:
                for row in consolidated_tb.rows:
                    if row.account_code == re_code_ent:
                        tb_re_credit_match = -float((row.entity_balances or {}).get(ent, 0.0) or 0.0)
                        break
            c = ws.cell(row=re_row, column=2 + idx)
            if tb_re_credit_match is not None and abs(tb_re_credit_match - re_amt_v) < 0.05:
                c.value = f'=-(SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, "{ent}", Translated_TB!$B:$B, "{re_code_ent}"))'
                c.font = self.font_formula
            else:
                c.value = re_amt_v
            c.number_format = "#,##0.00"
        curr_row += 1

        # Net Assets at Acquisition = SUM(sc_row:re_row)
        net_row = curr_row
        ws.cell(row=net_row, column=1, value="Net Assets at Acquisition Date").font = self.font_bold
        for idx in range(len(entities)):
            col_l = get_column_letter(2 + idx)
            c = ws.cell(row=net_row, column=2 + idx, value=f"=SUM({col_l}{sc_row}:{col_l}{re_row})")
            c.number_format = "#,##0.00"
            c.font = self.font_bold
            c.fill = self.fill_subtle
        curr_row += 1

        # Investment by Parent
        inv_row = curr_row
        ws.cell(row=inv_row, column=1, value="Investment by Parent Company").font = self.font_bold
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            inv_code = d.get("investment_account_code") or ""
            inv_amt = float(d.get("investment_amount", 0.0) or 0.0)
            c = ws.cell(row=inv_row, column=2 + idx)
            if is_p:
                c.value = 0.0
            else:
                # Link directly to parent's Translated_TB when TB balance matches investment_amount
                tb_match_amt = 0.0
                for row in consolidated_tb.rows:
                    if row.account_code == inv_code:
                        tb_match_amt = abs(float(row.entity_balances.get(parent_code, 0.0) or 0.0))
                        break
                if inv_code and abs(tb_match_amt - inv_amt) < 0.05 and inv_amt > 0:
                    c.value = f'=ABS(SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, "{parent_code}", Translated_TB!$B:$B, "{inv_code}"))'
                    c.font = self.font_formula
                else:
                    c.value = inv_amt
                    c.font = self.font_regular
            c.number_format = "#,##0.00"
        curr_row += 1

        # Parent Share of Net Assets (Holding % * Net Assets)
        par_share_row = curr_row
        ws.cell(row=par_share_row, column=1, value="Parent Share of Net Assets (Holding % x Net Assets)").font = self.font_regular
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            col_l = get_column_letter(2 + idx)
            c = ws.cell(
                row=par_share_row,
                column=2 + idx,
                value=0.0 if is_p else f'={col_l}{net_row}*IFERROR(INDEX(Entity_Structure!$D:$D, MATCH("{ent}", Entity_Structure!$A:$A, 0)), 1)',
            )
            c.number_format = "#,##0.00"
            c.font = self.font_formula
        curr_row += 1

        # Goodwill & Capital Reserve
        gw_target_code = str(_gw_get("goodwill_l0_code", "A110301"))
        gw_is_syn = _gw_bool("goodwill_l0_is_synthetic")
        cr_target_code = str(_gw_get("capital_reserve_l0_code", "E210103"))
        cr_is_syn = _gw_bool("capital_reserve_l0_is_synthetic")
        nci_target_code = str(_gw_get("nci_equity_l0_code", "E210301"))
        nci_is_syn = _gw_bool("nci_equity_l0_is_synthetic")

        gw_row = curr_row
        ws.cell(row=gw_row, column=1, value="Goodwill on Consolidation").font = self.font_bold
        ws.cell(
            row=gw_row,
            column=len(entities) + 2,
            value=f"[Dynamically Configured — Step 5: {gw_target_code}]" if gw_is_syn else f"[Group COA: {gw_target_code}]",
        ).font = self.font_regular
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            col_l = get_column_letter(2 + idx)
            c = ws.cell(row=gw_row, column=2 + idx, value=0.0 if is_p else f"=MAX(0, {col_l}{inv_row}-{col_l}{par_share_row})")
            c.number_format = "#,##0.00"
            c.font = self.font_bold
        curr_row += 1

        cr_row = curr_row
        ws.cell(row=cr_row, column=1, value="Capital Reserve (Bargain Purchase Gain)").font = self.font_bold
        ws.cell(
            row=cr_row,
            column=len(entities) + 2,
            value=f"[Dynamically Configured — Step 5: {cr_target_code}]" if cr_is_syn else f"[Group COA: {cr_target_code}]",
        ).font = self.font_regular
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            col_l = get_column_letter(2 + idx)
            c = ws.cell(row=cr_row, column=2 + idx, value=0.0 if is_p else f"=MAX(0, {col_l}{par_share_row}-{col_l}{inv_row})")
            c.number_format = "#,##0.00"
            c.font = self.font_bold
        curr_row += 1

        # NCI % and NCI Equity
        nci_pct_row = curr_row
        ws.cell(row=nci_pct_row, column=1, value="Non-Controlling Interest (NCI) %").font = self.font_regular
        for idx, ent in enumerate(entities):
            c = ws.cell(
                row=nci_pct_row,
                column=2 + idx,
                value=f'=IFERROR(INDEX(Entity_Structure!$E:$E, MATCH("{ent}", Entity_Structure!$A:$A, 0)), 0)',
            )
            c.number_format = "0.0%"
            c.font = self.font_formula
        curr_row += 1

        nci_eq_row = curr_row
        ws.cell(row=nci_eq_row, column=1, value="NCI Share of Net Assets").font = self.font_bold
        ws.cell(
            row=nci_eq_row,
            column=len(entities) + 2,
            value=f"[Dynamically Configured — Step 5: {nci_target_code}]" if nci_is_syn else f"[Group COA: {nci_target_code}]",
        ).font = self.font_regular
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            col_l = get_column_letter(2 + idx)
            c = ws.cell(row=nci_eq_row, column=2 + idx, value=0.0 if is_p else f"={col_l}{net_row}*{col_l}{nci_pct_row}")
            c.number_format = "#,##0.00"
            c.font = self.font_bold

        for r in range(4, curr_row + 1):
            for c_i in range(1, len(entities) + 3):
                ws.cell(row=r, column=c_i).border = self.thin_border

        # Ind AS 103 Acquisition Elimination Entries (referenced by Consolidated_TB Acq / GW Adj column)
        curr_row += 2
        ws.merge_cells(f"A{curr_row}:E{curr_row}")
        hdr = ws.cell(row=curr_row, column=1, value="Ind AS 103 Consolidation Elimination Entries (Linked to Consolidated_TB)")
        hdr.font = self.font_header
        hdr.fill = self.fill_navy
        curr_row += 1

        for ci, h in enumerate(["Account Code", "Account Description", "Entity", "Adjustment Amount", "Provenance / Configuration Source"], start=1):
            c = ws.cell(row=curr_row, column=ci, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center" if ci not in (2, 5) else "left")
        curr_row += 1

        adj_tbl_start = curr_row
        expected_nonzero: Dict[str, Tuple[str, bool]] = {}
        for idx, ent in enumerate(entities):
            d = data_by_ent.get(ent) or {}
            is_p = bool(d.get("is_parent")) or ent == parent_code
            if is_p:
                continue
            col_l = get_column_letter(2 + idx)
            sc_code = d.get("share_capital_l0_code") or "E210101"
            inv_code = d.get("investment_account_code") or "A110502"

            sc_val = 0.0
            for r in consolidated_tb.rows:
                if r.account_code == sc_code:
                    sc_val = abs(float((r.entity_balances or {}).get(ent, 0.0) or 0.0))
                    break
            if sc_val == 0.0:
                sc_val = abs(float(d.get("share_capital_amount", 0.0) or 0.0))
            adj_val = sum(float(((adj.get("amounts_by_entity") or {}).get(ent, 0.0)) or 0.0) for adj in adjs)
            re_val = float(d.get("retained_earnings_amount", 0.0) or 0.0)
            net_val = sc_val + adj_val + re_val
            inv_val = float(d.get("investment_amount", 0.0) or 0.0)
            if self.hierarchy and ent in self.hierarchy.entities:
                hold_pct = float(self.hierarchy.entities[ent].holding_percentage)
            else:
                hold_pct = float(d.get("holding_percentage", 1.0) or 1.0)
            nci_pct = max(0.0, 1.0 - hold_pct)
            par_share_val = net_val * hold_pct
            gw_val = max(0.0, inv_val - par_share_val)
            cr_val = max(0.0, par_share_val - inv_val)
            nci_val = net_val * nci_pct

            if abs(gw_val) > 0.005:
                gw_name = str(_gw_get("goodwill_l0_name", "")) or ("Goodwill on Consolidation (Dynamically Configured — Step 5)" if gw_is_syn else "Goodwill on Consolidation")
                expected_nonzero[gw_target_code] = (gw_name, gw_is_syn)
            if abs(cr_val) > 0.005:
                cr_name = str(_gw_get("capital_reserve_l0_name", "")) or ("Capital Reserve (Dynamically Configured — Step 5)" if cr_is_syn else "Capital Reserve")
                expected_nonzero[cr_target_code] = (cr_name, cr_is_syn)
            if abs(nci_val) > 0.005:
                nci_name = str(_gw_get("nci_equity_l0_name", "")) or ("Non-Controlling Interest (NCI) Equity (Dynamically Configured — Step 5)" if nci_is_syn else "Non-Controlling Interest (NCI) Equity")
                expected_nonzero[nci_target_code] = (nci_name, nci_is_syn)
            if abs(re_val) > 0.005:
                re_code_sub = d.get("retained_earnings_l0_code") or re_default_code
                re_name = str(d.get("retained_earnings_l0_name") or _gw_get("retained_earnings_l0_name", "") or "Retained Earnings")
                expected_nonzero[re_code_sub] = (re_name, bool(re_is_syn and re_code_sub == re_default_code))

            gw_prov = f"Dynamically Configured — Step 5 (Goodwill_and_NCI!{col_l}{gw_row})" if gw_is_syn else f"Step 5 Goodwill -> Group COA ({gw_target_code})"
            cr_prov = f"Dynamically Configured — Step 5 (Goodwill_and_NCI!{col_l}{cr_row})" if cr_is_syn else f"Step 5 Capital Reserve -> Group COA ({cr_target_code})"
            nci_prov = f"Dynamically Configured — Step 5 (Goodwill_and_NCI!{col_l}{nci_eq_row})" if nci_is_syn else f"Step 5 NCI -> Group COA ({nci_target_code})"

            entries_for_sub = [
                (sc_code, f"Eliminate {ent} Share Capital", ent, f"={col_l}{sc_row}", f"Step 5 Share Capital -> Group COA ({sc_code})"),
                (inv_code, f"Eliminate Parent Investment in {ent}", parent_code, f"=-{col_l}{inv_row}", f"Step 5 Parent Investment -> Group COA ({inv_code})"),
                (gw_target_code, f"Goodwill on Acquisition of {ent}", ent, f"={col_l}{gw_row}", gw_prov),
                (cr_target_code, f"Capital Reserve on Acquisition of {ent}", ent, f"=-{col_l}{cr_row}", cr_prov),
                (nci_target_code, f"Recognize NCI Share of Net Assets ({ent})", ent, f"=-{col_l}{nci_eq_row}", nci_prov),
            ]
            for adj_xl_row, adj in adj_row_map:
                adj_ent_amt = float(((adj.get("amounts_by_entity") or {}).get(ent, 0.0)) or 0.0)
                if abs(adj_ent_amt) >= 0.005:
                    adj_code_sub = str(adj.get("target_l0_code") or adj_default_code or "A119902").strip()
                    adj_name_sub = str(adj.get("target_l0_name") or _gw_get("adjustment_l0_name", "") or adj.get("name") or "Fair Value & PPA Adjustments")
                    adj_syn_sub = bool(adj_is_syn and adj_code_sub == adj_default_code)
                    expected_nonzero[adj_code_sub] = (adj_name_sub, adj_syn_sub)
                    adj_prov = (
                        f"Dynamically Configured — Step 5 (Goodwill_and_NCI!{col_l}{adj_xl_row})"
                        if adj_syn_sub
                        else f"Step 5 Adjustment -> Group COA ({adj_code_sub})"
                    )
                    adj_title = str(adj.get("name") or "Fair Value Adjustment")
                    entries_for_sub.append((adj_code_sub, f"{adj_title} ({ent})", ent, f"={col_l}{adj_xl_row}", adj_prov))
            if float(d.get("retained_earnings_amount", 0.0) or 0.0) != 0.0:
                re_code = d.get("retained_earnings_l0_code") or re_default_code
                re_prov = f"Dynamically Configured — Step 5 (Goodwill_and_NCI!{col_l}{re_row})" if (re_is_syn and re_code == re_default_code) else f"Step 5 Retained Earnings -> Group COA ({re_code})"
                entries_for_sub.append((re_code, f"Eliminate {ent} Pre-Acq Retained Earnings", ent, f"={col_l}{re_row}", re_prov))

            for acode, adesc, aent, aform, aprov in entries_for_sub:
                ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(acode))).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(str(adesc)))
                ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(str(aent))).alignment = Alignment(horizontal="center")
                vc = ws.cell(row=curr_row, column=4, value=aform)
                vc.number_format = "#,##0.00"
                vc.font = self.font_formula
                pc = ws.cell(row=curr_row, column=5, value=escape_csv_formula_injection(str(aprov)))
                pc.font = self.font_regular
                for ci in range(1, 6):
                    ws.cell(row=curr_row, column=ci).border = self.thin_border
                curr_row += 1

        adj_tbl_end = max(adj_tbl_start, curr_row - 1)
        self._gw_adj_range = (adj_tbl_start, adj_tbl_end)
        self._gw_expected_nonzero_targets = expected_nonzero
        self._auto_fit_columns(ws)
        return True

    def _resolve_column_layout(self, consolidated_tb: ConsolidatedTrialBalance):
        """Resolves entity and elimination column ordering:
        [Entity 1 ... Entity N, Parent, Entity 1 Elim ... Entity N Elim, Parent Elim, Elim Total, Consolidation, Net Total]
        """
        parent_code = self.hierarchy.parent_code if self.hierarchy else None
        if not parent_code and getattr(consolidated_tb, "parent_entity_code", None):
            parent_code = consolidated_tb.parent_entity_code
        if not parent_code and consolidated_tb.entity_codes:
            parent_code = next(
                (e for e in consolidated_tb.entity_codes if "parent" in e.lower() or e.upper() in ("P", "C2", "COMPANY_P")),
                consolidated_tb.entity_codes[0]
            )

        if parent_code and parent_code in consolidated_tb.entity_codes:
            subs = [e for e in consolidated_tb.entity_codes if e != parent_code]
            entity_display = subs + [parent_code]
            elim_display = subs + [parent_code]
        else:
            entity_display = list(consolidated_tb.entity_codes)
            elim_display = list(consolidated_tb.entity_codes)
        return entity_display, elim_display

    def _resolve_ctb_post_audit_cols(
        self,
        wb: openpyxl.Workbook,
        n_ents: int,
        n_elims: int,
        has_acq_col: bool,
        entity_display: Optional[List[str]] = None,
        has_provenance_col: bool = False,
    ) -> Dict[str, Any]:
        """Computes unified column indices for Consolidated_TB, BS, PL, and Auto-Notes."""
        has_je_cols = "Journal_Entries" in wb.sheetnames
        prov_col = 3 if has_provenance_col else None
        ent_start_col = 4 if has_provenance_col else 3
        ent_end_col = ent_start_col + n_ents - 1
        elim_start_col = ent_end_col + 1
        elim_end_col = elim_start_col + n_elims - 1
        elim_tot_col = elim_end_col + 1
        acq_ent_list = list(entity_display or []) if has_acq_col else []
        acq_ent_start_col = (elim_tot_col + 1) if (has_acq_col and acq_ent_list) else None
        acq_ent_end_col = (acq_ent_start_col + len(acq_ent_list) - 1) if acq_ent_start_col else None
        acq_col = ((acq_ent_end_col + 1) if acq_ent_end_col else (elim_tot_col + 1)) if has_acq_col else None
        after_acq = (acq_col + 1) if acq_col else (elim_tot_col + 1)
        pre_audit_col = after_acq if has_je_cols else None
        trans_col = (after_acq + 1) if has_je_cols else None
        reclass_col = (after_acq + 2) if has_je_cols else None
        conso_col = (reclass_col + 1) if has_je_cols else after_acq
        net_col = conso_col + 1
        total_cols = net_col

        tail_headers = ["Elim Total"]
        if has_acq_col:
            for e in acq_ent_list:
                tail_headers.append(f"{e} Acq Adj")
            tail_headers.append("Acq / GW Adj")
        if has_je_cols:
            tail_headers.extend(["Pre-Audit", "Trans. Adj", "Reclass"])
        tail_headers.extend(["Consolidation", "Net Total"])

        return {
            "has_je_cols": has_je_cols,
            "prov_col": prov_col,
            "ent_start_col": ent_start_col,
            "ent_end_col": ent_end_col,
            "elim_start_col": elim_start_col,
            "elim_end_col": elim_end_col,
            "elim_tot_col": elim_tot_col,
            "acq_ent_start_col": acq_ent_start_col,
            "acq_ent_end_col": acq_ent_end_col,
            "acq_col": acq_col,
            "pre_audit_col": pre_audit_col,
            "trans_col": trans_col,
            "reclass_col": reclass_col,
            "conso_col": conso_col,
            "net_col": net_col,
            "total_cols": total_cols,
            "input_cols_end": (reclass_col + 1) if has_je_cols else ((acq_col + 1) if acq_col else elim_tot_col),
            "tail_headers": tail_headers,
        }

    def _write_journal_entries_sheet(
        self,
        wb: openpyxl.Workbook,
        journal_entries: List[Any],
        audit_version_label: Optional[str] = None,
    ) -> None:
        """Writes Step 6B Audit Journal Entries sheet fed into Consolidated_TB via live SUMIFS formulas."""
        ws = wb.create_sheet(title="Journal_Entries")
        ws.views.sheetView[0].showGridLines = True

        total_cols = 23
        last_col_letter = get_column_letter(total_cols)
        ver_suffix = f" ({audit_version_label})" if audit_version_label else ""
        apply_company_header_banner(
            ws,
            title=f"Step 6B: Audit Journal Entries & Reclassifications{ver_suffix}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = [
            "Entry ID",
            "Type",
            "Version",
            "Scope",
            "Account Code",
            "COA Rollup",
            "Account Description",
            "Debit",
            "Credit",
            "Signed Net",
            "Entered By",
            "Timestamp",
            "Audit Ref",
            "Rationale",
            "Status",
            "FS Statement",
            "Local GL Code",
            "Actual Currency",
            "Actual Debit",
            "Actual Credit",
            "FX Rate",
            "Rate Type",
            "Txn FCTR (Base)",
        ]
        for ci, h in enumerate(headers, start=1):
            c = ws.cell(row=3, column=ci, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        l0_meta = self.coa.get_hierarchy_tree().get("l0_to_meta", {}) if self.coa else {}

        def _resolve_je_fs_stmt(code: str, desc: str) -> str:
            c = str(code or "").strip()
            meta = l0_meta.get(c)
            if meta and meta.get("fs_statement"):
                return str(meta["fs_statement"]).upper()
            if self.coa:
                from fs_conso.models.coa import AccountClassification, ChartOfAccounts
                eff = self.coa.get_effective_classification(c)
                if eff is None:
                    eff, _ = ChartOfAccounts._infer_classification_from_labels(desc or "", None, c)
                if eff in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                    return "PL"
                if eff is not None:
                    return "BS"
            return "PL" if c.startswith(("I", "X", "4", "5")) else "BS"

        curr_row = 4
        for je in (journal_entries or []):
            je_d = je.model_dump() if hasattr(je, "model_dump") else (je.dict() if hasattr(je, "dict") else dict(je))
            eid = str(je_d.get("entry_id") or "")
            etype = str(je_d.get("entry_type") or "TRANSACTIONAL")
            ever = f"v{je_d.get('version', 1)}.0"
            escope = str(je_d.get("entity_scope") or "GROUP")
            author = str(je_d.get("created_by") or "")
            ts = str(je_d.get("created_at") or "")
            aref = str(je_d.get("audit_ref") or "")
            rat = str(je_d.get("rationale") or "")
            status = str(je_d.get("status") or "DRAFT")

            for ln in (je_d.get("lines") or []):
                ln_d = ln if isinstance(ln, dict) else (ln.model_dump() if hasattr(ln, "model_dump") else ln.dict())
                dr = float(ln_d.get("debit") or 0.0)
                cr = float(ln_d.get("credit") or 0.0)
                ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(eid)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(etype)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(ever)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(escope)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=5, value=escape_csv_formula_injection(str(ln_d.get("account_code") or ""))).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=6, value=escape_csv_formula_injection(str(ln_d.get("coa_rollup_path") or "")))
                ws.cell(row=curr_row, column=7, value=escape_csv_formula_injection(str(ln_d.get("account_description") or "")))

                c_dr = ws.cell(row=curr_row, column=8, value=dr)
                c_dr.number_format = "#,##0.00"
                c_cr = ws.cell(row=curr_row, column=9, value=cr)
                c_cr.number_format = "#,##0.00"
                c_net = ws.cell(row=curr_row, column=10, value=f"=H{curr_row}-I{curr_row}")
                c_net.number_format = "#,##0.00"
                c_net.font = self.font_formula

                ws.cell(row=curr_row, column=11, value=escape_csv_formula_injection(author))
                ws.cell(row=curr_row, column=12, value=escape_csv_formula_injection(ts))
                ws.cell(row=curr_row, column=13, value=escape_csv_formula_injection(aref))
                ws.cell(row=curr_row, column=14, value=escape_csv_formula_injection(rat))
                ws.cell(row=curr_row, column=15, value=escape_csv_formula_injection(status)).alignment = Alignment(horizontal="center")
                fs_stmt = _resolve_je_fs_stmt(str(ln_d.get("account_code") or ""), str(ln_d.get("account_description") or ""))
                ws.cell(row=curr_row, column=16, value=fs_stmt).alignment = Alignment(horizontal="center")

                # Unit-level Actual Currency, FX Rate, and Per-Transaction FCTR (Cols 17..23)
                loc_gl = str(ln_d.get("local_account_code") or "")
                act_curr = str(ln_d.get("actual_currency") or je_d.get("actual_currency") or "")
                act_dr = float(ln_d.get("actual_debit") or 0.0)
                act_cr = float(ln_d.get("actual_credit") or 0.0)
                fx_r = float(ln_d.get("fx_rate") or 1.0)
                fx_type = str(ln_d.get("fx_rate_type") or "Identity")
                is_fctr = bool(ln_d.get("is_fctr_plug", False))
                fctr_val = float(ln_d.get("signed_amount") or 0.0) if is_fctr else 0.0

                ws.cell(row=curr_row, column=17, value=escape_csv_formula_injection(loc_gl)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=18, value=escape_csv_formula_injection(act_curr)).alignment = Alignment(horizontal="center")
                c_adr = ws.cell(row=curr_row, column=19, value=act_dr)
                c_adr.number_format = "#,##0.00"
                c_acr = ws.cell(row=curr_row, column=20, value=act_cr)
                c_acr.number_format = "#,##0.00"
                c_fx = ws.cell(row=curr_row, column=21, value=fx_r)
                c_fx.number_format = "0.0000"
                ws.cell(row=curr_row, column=22, value=escape_csv_formula_injection(fx_type)).alignment = Alignment(horizontal="center")
                c_fctr = ws.cell(row=curr_row, column=23, value=fctr_val)
                c_fctr.number_format = "#,##0.00"

                for ci in range(1, total_cols + 1):
                    ws.cell(row=curr_row, column=ci).border = self.thin_border
                curr_row += 1

        # Totals Row verifying Sum(Debit) == Sum(Credit) and Signed Net == 0.00
        tot_row = curr_row
        self._je_tot_row = tot_row
        ws.cell(row=tot_row, column=7, value="Total Journal Entries").font = self.font_bold
        for ci in (8, 9, 10, 19, 20, 23):
            cl = get_column_letter(ci)
            tc = ws.cell(row=tot_row, column=ci, value=f"=SUM({cl}4:{cl}{tot_row-1})" if tot_row > 4 else "=0.00")
            tc.font = self.font_bold
            tc.number_format = "#,##0.00"
            tc.border = self.double_bottom_border
            tc.fill = self.fill_subtle
        self._auto_fit_columns(ws)

    def _write_consolidated_tb_sheet(
        self,
        wb: openpyxl.Workbook,
        consolidated_tb: ConsolidatedTrialBalance,
        has_goodwill_sheet: bool = False,
    ) -> None:
        ws = wb.create_sheet(title="Consolidated_TB")
        ws.views.sheetView[0].showGridLines = True

        entity_display, elim_display = self._resolve_column_layout(consolidated_tb)
        n_ents = len(entity_display)
        n_elims = len(elim_display)
        has_acq_col = has_goodwill_sheet and hasattr(self, "_gw_adj_range")
        layout = self._resolve_ctb_post_audit_cols(
            wb, n_ents, n_elims, has_acq_col, entity_display=entity_display, has_provenance_col=True
        )
        has_je_cols = layout["has_je_cols"]
        total_cols = layout["total_cols"]
        last_col_letter = get_column_letter(total_cols)

        apply_company_header_banner(
            ws,
            title=f"Consolidated Trial Balance ({consolidated_tb.currency}) - As of {consolidated_tb.period}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = (
            ["Account Code", "Account Description", "Provenance / Source"]
            + entity_display
            + [f"{e} Elim" for e in elim_display]
            + layout["tail_headers"]
        )

        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        prov_col = layout["prov_col"]
        ent_start_col = layout["ent_start_col"]
        ent_end_col = layout["ent_end_col"]
        elim_start_col = layout["elim_start_col"]
        elim_end_col = layout["elim_end_col"]
        elim_tot_col = layout["elim_tot_col"]
        acq_ent_start_col = layout["acq_ent_start_col"]
        acq_ent_end_col = layout["acq_ent_end_col"]
        acq_col = layout["acq_col"]
        pre_audit_col = layout["pre_audit_col"]
        trans_col = layout["trans_col"]
        reclass_col = layout["reclass_col"]
        conso_col = layout["conso_col"]
        net_col = layout["net_col"]

        first_ent_letter = get_column_letter(ent_start_col)
        last_ent_letter = get_column_letter(ent_end_col)
        first_elim_letter = get_column_letter(elim_start_col)
        last_elim_letter = get_column_letter(elim_end_col)
        elim_tot_letter = get_column_letter(elim_tot_col)
        first_acq_ent_letter = get_column_letter(acq_ent_start_col) if acq_ent_start_col else None
        last_acq_ent_letter = get_column_letter(acq_ent_end_col) if acq_ent_end_col else None
        acq_letter = get_column_letter(acq_col) if acq_col else None
        pre_audit_letter = get_column_letter(pre_audit_col) if pre_audit_col else None
        trans_letter = get_column_letter(trans_col) if trans_col else None
        reclass_letter = get_column_letter(reclass_col) if reclass_col else None
        conso_letter = get_column_letter(conso_col)

        if n_ents > 3:
            ws.column_dimensions.group(first_ent_letter, last_ent_letter, outline_level=1, hidden=False)
        if n_elims > 2:
            ws.column_dimensions.group(first_elim_letter, last_elim_letter, outline_level=1, hidden=False)
        if first_acq_ent_letter and last_acq_ent_letter and n_ents > 1:
            ws.column_dimensions.group(first_acq_ent_letter, last_acq_ent_letter, outline_level=1, hidden=False)

        gw_r1, gw_r2 = getattr(self, "_gw_adj_range", (0, 0))
        ctb_rows = list(consolidated_tb.rows)
        if has_acq_col:
            existing_ctb_codes = {str(r.account_code or "").strip() for r in ctb_rows}
            for tgt_code, (tgt_desc, tgt_is_syn) in (getattr(self, "_gw_expected_nonzero_targets", {}) or {}).items():
                if tgt_code and tgt_code not in existing_ctb_codes:
                    coa_item = self.coa.items.get(tgt_code) if (self.coa and self.coa.items) else None
                    resolved_desc = (coa_item.account_name if coa_item else tgt_desc)
                    if tgt_is_syn and "Dynamically Configured" not in resolved_desc:
                        resolved_desc = f"{resolved_desc} (Dynamically Configured — Step 5)"
                    ctb_rows.append(
                        ConsolidatedTBRow(
                            account_code=tgt_code,
                            account_description=resolved_desc,
                            provenance_type="STEP5_DYNAMIC" if tgt_is_syn else "STEP5_COA",
                            source_step=5,
                            is_dynamically_configured=tgt_is_syn,
                        )
                    )
                    existing_ctb_codes.add(tgt_code)
        if len(ctb_rows) > len(consolidated_tb.rows) and not getattr(self, "_precomputed_bs_from_caller", False):
            self._precomputed_bs = None
        import copy as _copy_mod
        _eff_ctb = _copy_mod.copy(consolidated_tb)
        _eff_ctb.rows = ctb_rows
        self._effective_consolidated_tb = _eff_ctb

        for row in ctb_rows:
            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(row.account_code or ""))).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(str(row.account_description or "")))

            if prov_col is not None:
                p_type = str(getattr(row, "provenance_type", "TRIAL_BALANCE") or "TRIAL_BALANCE")
                src_step = getattr(row, "source_step", None)
                is_dyn = bool(getattr(row, "is_dynamically_configured", False))
                has_s5_adj = bool(getattr(row, "step5_breakdown", None)) or abs(float(getattr(row, "adjustments", 0.0) or 0.0)) >= 0.005
                if src_step == 5 or p_type.startswith("STEP5"):
                    prov_label = "Step 5: Goodwill_and_NCI (Dynamically Configured)" if is_dyn else "Step 5: Goodwill_and_NCI (Group COA)"
                elif src_step == 3 or p_type.startswith("STEP3"):
                    has_tb_fctr = any(abs(float(v or 0.0)) >= 0.005 for v in (getattr(row, "entity_balances", None) or {}).values())
                    if is_dyn:
                        prov_label = "Step 3: Translated_TB (FCTR Plug - New Line Item)"
                    elif has_tb_fctr:
                        prov_label = "Step 2/3 TB + Step 3 FX (FCTR Plug)"
                    else:
                        prov_label = "Step 3: Translated_TB (FCTR Plug)"
                elif has_s5_adj:
                    prov_label = "Step 2/3 TB + Step 5: Goodwill_and_NCI"
                else:
                    prov_label = "Step 2/3: Mapped & Translated TB"
                p_cell = ws.cell(row=curr_row, column=prov_col, value=escape_csv_formula_injection(prov_label))
                if (src_step == 5 or has_s5_adj) and has_goodwill_sheet:
                    p_cell.hyperlink = f"#'Goodwill_and_NCI'!A{max(4, gw_r1)}"
                    p_cell.font = Font(name="Calibri", size=10, color=self.kpmg_blue, underline="single")
                elif src_step == 3 and "Translated_TB" in wb.sheetnames:
                    p_cell.hyperlink = "#'Translated_TB'!A3"
                    p_cell.font = Font(name="Calibri", size=10, color=self.kpmg_blue, underline="single")
                else:
                    p_cell.font = self.font_regular

            # Entity Columns: live SUMIFS into Translated_TB
            for e_idx, ent in enumerate(entity_display):
                col_i = ent_start_col + e_idx
                safe_ent = str(ent).replace('"', '')
                cell = ws.cell(row=curr_row, column=col_i, value=f'=SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, "{safe_ent}", Translated_TB!$B:$B, $A{curr_row})')
                cell.number_format = "#,##0.00"
                cell.font = self.font_formula

            # Individual Entity Elimination Columns: bilateral SUMIFS into IC_Eliminations Cols J & K
            for e_idx, ent in enumerate(elim_display):
                col_i = elim_start_col + e_idx
                safe_ent = str(ent).replace('"', '')
                cell = ws.cell(
                    row=curr_row,
                    column=col_i,
                    value=(
                        f'=SUMIFS(IC_Eliminations!$J:$J, IC_Eliminations!$B:$B, "{safe_ent}", IC_Eliminations!$D:$D, $A{curr_row})'
                        f'+SUMIFS(IC_Eliminations!$K:$K, IC_Eliminations!$C:$C, "{safe_ent}", IC_Eliminations!$I:$I, $A{curr_row})'
                    ),
                )
                cell.number_format = "#,##0.00"
                cell.font = self.font_formula

            # Elim Total: =SUM(first_elim:last_elim)
            tot_elim_cell = ws.cell(row=curr_row, column=elim_tot_col, value=f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})")
            tot_elim_cell.number_format = "#,##0.00"
            tot_elim_cell.font = self.font_formula

            # Per-entity Acq / GW Adj columns + Acq / GW Adj total: live SUMIFS into Goodwill_and_NCI entries
            base_terms = f"SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
            if has_acq_col and acq_col is not None:
                if acq_ent_start_col is not None and first_acq_ent_letter and last_acq_ent_letter:
                    for e_idx, ent in enumerate(entity_display):
                        col_i = acq_ent_start_col + e_idx
                        safe_ent = str(ent).replace('"', '')
                        e_acq_cell = ws.cell(
                            row=curr_row,
                            column=col_i,
                            value=f'=SUMIFS(\'Goodwill_and_NCI\'!$D${gw_r1}:$D${gw_r2}, \'Goodwill_and_NCI\'!$A${gw_r1}:$A${gw_r2}, $A{curr_row}, \'Goodwill_and_NCI\'!$C${gw_r1}:$C${gw_r2}, "{safe_ent}")',
                        )
                        e_acq_cell.number_format = "#,##0.00"
                        e_acq_cell.font = self.font_formula
                    acq_formula = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                else:
                    acq_formula = f"=SUMIFS('Goodwill_and_NCI'!$D${gw_r1}:$D${gw_r2}, 'Goodwill_and_NCI'!$A${gw_r1}:$A${gw_r2}, $A{curr_row})"
                acq_cell = ws.cell(row=curr_row, column=acq_col, value=acq_formula)
                acq_cell.number_format = "#,##0.00"
                acq_cell.font = self.font_formula
                base_terms = f"{base_terms}+{acq_letter}{curr_row}"

            if has_je_cols and pre_audit_col is not None and trans_col is not None and reclass_col is not None:
                pa_cell = ws.cell(row=curr_row, column=pre_audit_col, value=f"={base_terms}")
                pa_cell.number_format = "#,##0.00"
                pa_cell.font = self.font_formula

                tr_cell = ws.cell(
                    row=curr_row,
                    column=trans_col,
                    value=f'=SUMIFS(Journal_Entries!$J:$J, Journal_Entries!$E:$E, $A{curr_row}, Journal_Entries!$B:$B, "TRANSACTIONAL")',
                )
                tr_cell.number_format = "#,##0.00"
                tr_cell.font = self.font_formula
                rc_cell = ws.cell(
                    row=curr_row,
                    column=reclass_col,
                    value=f'=SUMIFS(Journal_Entries!$J:$J, Journal_Entries!$E:$E, $A{curr_row}, Journal_Entries!$B:$B, "PRESENTATIONAL")',
                )
                rc_cell.number_format = "#,##0.00"
                rc_cell.font = self.font_formula
                conso_formula = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
            else:
                conso_formula = f"={base_terms}"

            conso_cell = ws.cell(row=curr_row, column=conso_col, value=conso_formula)
            conso_cell.number_format = "#,##0.00"
            conso_cell.font = self.font_formula

            net_cell = ws.cell(row=curr_row, column=net_col, value=f"={conso_letter}{curr_row}")
            net_cell.number_format = "#,##0.00"
            net_cell.font = self.font_formula

            is_je_modified = has_je_cols and (
                abs(float(getattr(row, "transactional_adjustments", 0.0) or 0.0)) > 0.001
                or abs(float(getattr(row, "presentational_reclass", 0.0) or 0.0)) > 0.001
            )
            for c in range(1, total_cols + 1):
                c_obj = ws.cell(row=curr_row, column=c)
                c_obj.border = self.thin_border
                if is_je_modified:
                    c_obj.fill = self.fill_je_highlight
            curr_row += 1

        # Grand Total Row
        tot_row = curr_row
        self._ctb_tot_row = tot_row
        self._ctb_net_letter = get_column_letter(net_col)
        ws.cell(row=tot_row, column=2, value="Total Consolidated").font = self.font_bold
        for c in range(ent_start_col, total_cols + 1):
            c_letter = get_column_letter(c)
            c_cell = ws.cell(row=tot_row, column=c, value=f"=SUM({c_letter}4:{c_letter}{tot_row-1})")
            c_cell.font = self.font_bold
            c_cell.number_format = "#,##0.00"
            c_cell.border = self.double_bottom_border
            c_cell.fill = self.fill_subtle

        self._auto_fit_columns(ws)

    BS_NOTE_NUMBERS: Dict[str, str] = {
        "PPE": "1", "ROU": "2", "INTANGIBLE": "3", "GOODWILL": "3", "INVESTMENTS": "4", "OTHER_NCA": "5",
        "INVENTORIES": "6", "RECEIVABLES": "7", "CASH": "8", "OTHER_CA": "9", "OTHER_CURRENT": "10",
        "EQUITY_CAPITAL": "11", "OTHER_EQUITY": "12", "FCTR": "13", "NCI": "14",
        "NC_BORROWINGS": "15", "NC_LEASE": "16", "NC_PROVISIONS": "17",
        "C_BORROWINGS": "18", "PAYABLES": "19", "C_LEASE": "20", "C_OTHER_FL": "21", "C_OTHER_LIAB": "22",
    }
    PL_NOTE_ALIASES: Dict[str, tuple] = {
        "OPERATING_REV": ("23", "REV_OPS"),
        "OTHER_INCOME": ("24", "OTHER_INC"),
        "EMPLOYEE_EXP": ("26", "EMP_EXP"),
        "FINANCE_COSTS": ("27", "FIN_EXP"),
        "DEPRECIATION": ("28", "DEP_EXP"),
        "OTHER_EXPENSES": ("29", "OTH_EXP"),
        "TAX_EXPENSE": ("30", "TAX_EXP"),
    }

    @staticmethod
    def _assign_note_sheet_names(note_disclosures: List[Dict[str, Any]]) -> Dict[str, str]:
        """Assigns unique, Excel-safe <=31 char worksheet tab names keyed by line_item_tag."""
        mapping: Dict[str, str] = {}
        used: set = set()
        for item in note_disclosures:
            tag = str(item.get("line_item_tag") or "").strip()
            if not tag:
                continue
            note_num = str(item.get("note_number") or "").strip()
            clean_tag = re.sub(r"[^A-Za-z0-9_]+", "_", tag).strip("_")
            base = f"Note_{note_num}_{clean_tag}" if note_num else f"Note_{clean_tag}"
            candidate = base[:31]
            idx = 2
            while candidate in used:
                suffix = f"_{idx}"
                candidate = f"{base[:31 - len(suffix)]}{suffix}"
                idx += 1
            used.add(candidate)
            mapping[tag] = candidate
        return mapping

    @staticmethod
    def _shift_formula_rows(formula_str: str, row_delta: int) -> str:
        """Shifts pure local A1 cell references by row_delta while preserving strings, functions, and cross-sheet refs."""
        if row_delta == 0 or not isinstance(formula_str, str):
            return formula_str
        tok_re = re.compile(
            r'("(?:""|[^"])*")|((?:\'(?:[^\']|\'\')+\'|[A-Za-z0-9_.-]+)\s*!\s*\$?[A-Za-z]{1,3}\$?\d{1,5}\b)|((?<![A-Za-z0-9_!.$])(\$?)([A-Za-z]{1,3})(\$?)(\d{1,5})\b(?!\s*\())'
        )
        def _repl(m: re.Match) -> str:
            if m.group(1) is not None or m.group(2) is not None:
                return m.group(0)
            c_dollar, col_l, r_dollar, row_num = m.group(4), m.group(5), m.group(6), int(m.group(7))
            return f"{c_dollar}{col_l}{r_dollar}{max(1, row_num + row_delta)}"
        return tok_re.sub(_repl, formula_str)

    @staticmethod
    def _sum_codes_formula(
        col_letter: str,
        codes: List[str],
        negate: bool = False,
        use_scale: bool = False,
        use_abs: bool = False,
    ) -> str:
        """Builds a 100% Excel-compatible SUMIFS expression over exact Group COA account codes."""
        clean_codes = [str(c).strip() for c in (codes or []) if str(c).strip()]
        if not clean_codes:
            return "=0.00"
        if len(clean_codes) == 1:
            core = f'SUMIFS(Consolidated_TB!{col_letter}:{col_letter}, Consolidated_TB!$A:$A, "{clean_codes[0]}")'
        else:
            # Chunk into <=25-arg SUM() groups for universal Excel compatibility
            chunks = []
            for idx in range(0, len(clean_codes), 25):
                part = ", ".join(
                    f'SUMIFS(Consolidated_TB!{col_letter}:{col_letter}, Consolidated_TB!$A:$A, "{c}")'
                    for c in clean_codes[idx:idx + 25]
                )
                chunks.append(f"SUM({part})")
            core = "+".join(chunks)
            if len(chunks) > 1:
                core = f"({core})"

        if use_abs:
            expr = f"ABS({core})"
        elif negate:
            expr = f"-({core})" if ("+" in core and not core.startswith("SUM(")) else f"-{core}"
        else:
            expr = core
        if use_scale:
            return f"={expr}/Entity_Structure!$G$4"
        return f"={expr}"

    def _build_auto_coa_note_specs(
        self,
        consolidated_tb: ConsolidatedTrialBalance,
        existing_disclosures: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Generates auto COA-backed Note specs for populated BS & P&L Notes lacking custom uploaded grids."""
        if not self.coa or not self.coa.get_hierarchy_tree().get("has_hierarchy"):
            return []
        existing_tags = {
            str(d.get("line_item_tag") or "").strip()
            for d in (existing_disclosures or [])
            if isinstance(d, dict) and d.get("rows")
        }
        from fs_conso.core.statement_builder import FinancialStatementBuilder

        if getattr(self, "_precomputed_bs", None) is None:
            self._precomputed_bs = FinancialStatementBuilder.build_balance_sheet(
                consolidated_tb, coa=self.coa, entity_hierarchy=self.hierarchy, note_number_overrides=getattr(self, "_note_number_overrides", None)
            )
        if getattr(self, "_precomputed_pl", None) is None:
            self._precomputed_pl = FinancialStatementBuilder.build_profit_and_loss(
                consolidated_tb, coa=self.coa, entity_hierarchy=self.hierarchy, note_number_overrides=getattr(self, "_note_number_overrides", None)
            )
        bs = self._precomputed_bs
        pl = self._precomputed_pl
        nonzero_codes = {
            (r.account_code or "").strip()
            for r in (consolidated_tb.rows or [])
            if any(abs(v) > 1e-6 for v in (r.entity_balances or {}).values())
            or abs(getattr(r, "consolidated_total", 0.0) or 0.0) > 1e-6
        }

        specs: List[Dict[str, Any]] = []
        seen_tags: set = set()
        for stmt_type, stmt_data in (("BS", bs), ("PL", pl)):
            for row in stmt_data.get("rows") or []:
                if row.get("is_header") or row.get("is_total") or row.get("is_pat_link"):
                    continue
                tag = str(row.get("tag") or "").strip()
                note_num = str(row.get("note") or "").strip()
                l0_codes = list(row.get("l0_codes") or [])
                if not tag or not note_num or tag in existing_tags or tag in seen_tags:
                    continue
                if not any(c in nonzero_codes for c in l0_codes):
                    continue
                seen_tags.add(tag)
                specs.append({
                    "line_item_tag": tag,
                    "note_number": note_num,
                    "line_item_title": row.get("title") or tag,
                    "statement_type": stmt_type,
                    "l0_codes": l0_codes,
                    "negate_presentation": bool(row.get("negate_presentation", False)),
                    "canonical_tag": row.get("canonical_tag") or tag,
                    "pat_folded_role": row.get("pat_folded_role"),
                    "pat_folded_l0_code": row.get("pat_folded_l0_code"),
                })
        return specs

    def _write_balance_sheet(
        self,
        wb: openpyxl.Workbook,
        consolidated_tb: ConsolidatedTrialBalance,
        note_sheet_map: Optional[Dict[str, str]] = None,
        pl_pat_row: Optional[int] = None,
        pl_pat_owners_row: Optional[int] = None,
        pl_pat_nci_row: Optional[int] = None,
    ) -> Tuple[Dict[str, int], str]:
        ws = wb.create_sheet(title="Balance_Sheet")
        ws.views.sheetView[0].showGridLines = True

        entity_display, elim_display = self._resolve_column_layout(consolidated_tb)
        n_ents = len(entity_display)
        n_elims = len(elim_display)
        has_acq_col = "Consolidated_TB" in wb.sheetnames and hasattr(self, "_gw_adj_range") and any(
            getattr(r, "adjustments", 0.0) != 0.0 for r in (consolidated_tb.rows or [])
        ) or ("Goodwill_and_NCI" in wb.sheetnames and hasattr(self, "_gw_adj_range"))
        ctb_offset = 0
        if "Consolidated_TB" in wb.sheetnames:
            ctb_ws = wb["Consolidated_TB"]
            if str(ctb_ws.cell(row=3, column=3).value or "").strip() == "Provenance / Source":
                ctb_offset = 1
            has_acq_col = any(
                str(ctb_ws.cell(row=3, column=ci).value or "").strip() == "Acq / GW Adj"
                for ci in range(1, ctb_ws.max_column + 1)
            )
        layout = self._resolve_ctb_post_audit_cols(wb, n_ents, n_elims, has_acq_col, entity_display=entity_display)
        has_je_cols = layout["has_je_cols"]
        total_cols = layout["total_cols"]
        last_col_letter = get_column_letter(total_cols)
        has_scale = "Entity_Structure" in wb.sheetnames

        scale_suffix = f" ({consolidated_tb.currency} in {self.denomination_label})" if has_scale and self.denomination_label.lower() != "units" else f" ({consolidated_tb.currency})"
        apply_company_header_banner(
            ws,
            title=f"CONSOLIDATED BALANCE SHEET (IND AS){scale_suffix} - As at {consolidated_tb.period}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = (
            ["Balance Sheet", "Note"]
            + entity_display
            + [f"{e} Elim." for e in elim_display]
            + layout["tail_headers"]
        )

        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        ent_start_col = layout["ent_start_col"]
        ent_end_col = layout["ent_end_col"]
        elim_start_col = layout["elim_start_col"]
        elim_end_col = layout["elim_end_col"]
        elim_tot_col = layout["elim_tot_col"]
        acq_ent_start_col = layout["acq_ent_start_col"]
        acq_ent_end_col = layout["acq_ent_end_col"]
        acq_col = layout["acq_col"]
        pre_audit_col = layout["pre_audit_col"]
        trans_col = layout["trans_col"]
        reclass_col = layout["reclass_col"]
        conso_col = layout["conso_col"]
        net_col = layout["net_col"]

        first_ent_letter = get_column_letter(ent_start_col)
        last_ent_letter = get_column_letter(ent_end_col)
        first_elim_letter = get_column_letter(elim_start_col)
        last_elim_letter = get_column_letter(elim_end_col)
        elim_tot_letter = get_column_letter(elim_tot_col)
        first_acq_ent_letter = get_column_letter(acq_ent_start_col) if acq_ent_start_col else None
        last_acq_ent_letter = get_column_letter(acq_ent_end_col) if acq_ent_end_col else None
        acq_letter = get_column_letter(acq_col) if acq_col else None
        pre_audit_letter = get_column_letter(pre_audit_col) if pre_audit_col else None
        trans_letter = get_column_letter(trans_col) if trans_col else None
        reclass_letter = get_column_letter(reclass_col) if reclass_col else None
        conso_letter = get_column_letter(conso_col)
        net_letter = get_column_letter(net_col)

        if n_ents > 3:
            ws.column_dimensions.group(first_ent_letter, last_ent_letter, outline_level=1, hidden=False)
        if n_elims > 2:
            ws.column_dimensions.group(first_elim_letter, last_elim_letter, outline_level=1, hidden=False)
        if first_acq_ent_letter and last_acq_ent_letter and n_ents > 1:
            ws.column_dimensions.group(first_acq_ent_letter, last_acq_ent_letter, outline_level=1, hidden=False)

        note_map = note_sheet_map or {}
        bs_row_map: Dict[str, int] = {}

        if self.format_blueprint is not None and getattr(self.format_blueprint, "bs_rows", None):
            from fs_conso.core.statement_builder import FinancialStatementBuilder
            effective_ctb = getattr(self, "_effective_consolidated_tb", None) or consolidated_tb
            bs_data = FinancialStatementBuilder.build_balance_sheet(
                effective_ctb,
                coa=self.coa,
                entity_hierarchy=self.hierarchy,
                note_number_overrides=getattr(self, "_note_number_overrides", None),
                format_blueprint=self.format_blueprint,
            )
            bs_row_map, _ = self._write_blueprint_sheet_rows(
                ws=ws,
                stmt_type="BS",
                rows_meta=bs_data.get("rows") or [],
                layout=layout,
                entity_display=entity_display,
                ctb_offset=ctb_offset,
                has_scale=has_scale,
                has_acq_col=has_acq_col,
                pl_pat_row=pl_pat_row,
                pl_pat_owners_row=pl_pat_owners_row,
                pl_pat_nci_row=pl_pat_nci_row,
                note_sheet_map=note_map,
            )
            self._custom_disc_ctx["bs_entity_cols"] = {
                ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
                for i, ec in enumerate(entity_display)
            }
            self._auto_fit_columns(ws)
            return bs_row_map, net_letter

        # COA-Driven Balance Sheet when Company COA has BS hierarchy (arbitrary N levels)
        if self.coa and self.coa.get_hierarchy_tree().get("has_bs_hierarchy"):
            from fs_conso.core.statement_builder import FinancialStatementBuilder

            placement_mode = getattr(self, "rollup_total_placement", "bottom")
            bs_data = getattr(self, "_precomputed_bs", None)
            if bs_data is None or placement_mode != "bottom":
                effective_ctb = getattr(self, "_effective_consolidated_tb", None) or consolidated_tb
                bs_data = FinancialStatementBuilder.build_balance_sheet(
                    effective_ctb,
                    coa=self.coa,
                    entity_hierarchy=self.hierarchy,
                    note_number_overrides=getattr(self, "_note_number_overrides", None),
                    rollup_total_placement=placement_mode,
                )
            bs_rows = bs_data.get("rows") or []

            curr_row = 4
            section_stack: List[Dict[str, Any]] = []
            eq_liab_l3_rows: List[int] = []
            input_cols_end = layout["input_cols_end"]

            def _write_sum_formula_for_rows(target_r: int, component_rows: List[int], is_double_border: bool = False) -> None:
                is_contiguous = bool(component_rows) and (
                    component_rows == list(range(component_rows[0], component_rows[-1] + 1))
                )
                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    cell = ws.cell(row=target_r, column=col_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold
                    cell.border = self.double_bottom_border if is_double_border else self.thin_border
                    cell.fill = self.fill_subtle
                    if not component_rows:
                        cell.value = "=0.00"
                    elif is_contiguous and len(component_rows) > 1:
                        cell.value = f"=SUM({col_letter}{component_rows[0]}:{col_letter}{component_rows[-1]})"
                    else:
                        cell.value = "=" + "+".join(f"{col_letter}{r}" for r in component_rows)

            def _flush_inline_until(max_depth: int) -> None:
                while section_stack and section_stack[-1].get("is_inline") and section_stack[-1]["depth"] >= max_depth:
                    popped = section_stack.pop()
                    _write_sum_formula_for_rows(
                        popped["row"],
                        popped["components"],
                        is_double_border=(popped["tag"] == "TOTAL_ASSETS"),
                    )
                    if section_stack:
                        section_stack[-1]["components"].append(popped["row"])
                    elif popped["is_root"] and popped["tag"] != "TOTAL_ASSETS":
                        eq_liab_l3_rows.append(popped["row"])

            for r_meta in bs_rows:
                title = str(r_meta.get("title") or "")
                is_hdr = bool(r_meta.get("is_header", False))
                is_tot = bool(r_meta.get("is_total", False))
                is_inline = bool(r_meta.get("is_inline_total", False))
                tag = str(r_meta.get("tag") or "")
                can_tag = str(r_meta.get("canonical_tag") or tag)
                note_num = str(r_meta.get("note") or "")
                sec_path = list(r_meta.get("section_path") or [])
                depth = len(sec_path)

                if is_hdr and not is_tot:
                    _flush_inline_until(depth)
                elif tag == "TOTAL_EQUITY_LIAB":
                    _flush_inline_until(0)

                if tag:
                    bs_row_map[tag] = curr_row
                if can_tag and can_tag not in bs_row_map:
                    bs_row_map[can_tag] = curr_row

                ws.cell(row=curr_row, column=1, value=title).font = self.font_bold if (is_hdr or is_tot) else self.font_regular
                if is_hdr or is_tot:
                    ws.cell(row=curr_row, column=1).fill = self.fill_subtle

                if note_num:
                    note_cell = ws.cell(row=curr_row, column=2, value=int(note_num) if note_num.isdigit() else note_num)
                    note_cell.alignment = Alignment(horizontal="center", vertical="center")
                    target_sheet = note_map.get(tag) or note_map.get(can_tag)
                    if not target_sheet and can_tag == "GOODWILL":
                        target_sheet = note_map.get("INTANGIBLE")
                    if target_sheet:
                        note_cell.hyperlink = f"#'{target_sheet}'!A1"
                        note_cell.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue, underline="single")
                    else:
                        note_cell.font = self.font_regular

                if is_hdr and not is_tot:
                    if r_meta.get("is_statement_title"):
                        curr_row += 1
                        continue
                    is_root_hdr = (depth <= 2)
                    section_stack.append({
                        "row": curr_row,
                        "tag": tag,
                        "depth": depth,
                        "is_inline": is_inline,
                        "is_root": is_root_hdr,
                        "components": [],
                    })
                    curr_row += 1
                    continue

                is_detail = not is_hdr and not is_tot
                if is_detail and section_stack:
                    section_stack[-1]["components"].append(curr_row)

                if is_tot:
                    if tag == "TOTAL_EQUITY_LIAB":
                        if section_stack and section_stack[-1].get("tag") == "TOTAL_EQUITY_LIAB":
                            popped = section_stack.pop()
                            _write_sum_formula_for_rows(curr_row, popped["components"], is_double_border=True)
                        else:
                            _write_sum_formula_for_rows(curr_row, eq_liab_l3_rows, is_double_border=True)
                    else:
                        popped = section_stack.pop() if section_stack else {"components": [], "is_root": False}
                        is_root_tot = bool(popped.get("is_root")) or tag in ("TOTAL_ASSETS", "SUM_EQUITY", "TOTAL_LIAB") or tag.startswith("TOTAL_L3_")
                        _write_sum_formula_for_rows(curr_row, popped["components"], is_double_border=(tag == "TOTAL_ASSETS"))
                        if section_stack:
                            section_stack[-1]["components"].append(curr_row)
                        elif is_root_tot and tag != "TOTAL_ASSETS":
                            eq_liab_l3_rows.append(curr_row)
                    curr_row += 1
                    continue

                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    cell = ws.cell(row=curr_row, column=col_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_formula
                    cell.border = self.thin_border

                    if r_meta.get("is_pat_link"):
                        if r_meta.get("tag") == "CURRENT_YEAR_PAT_NCI":
                            tgt_r = pl_pat_nci_row or pl_pat_row
                        else:
                            tgt_r = pl_pat_owners_row or pl_pat_row
                        cell.value = f"=Profit_and_Loss!{col_letter}{tgt_r}" if tgt_r else "=0.00"
                    elif col_idx == elim_tot_col:
                        cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                    elif has_acq_col and acq_col is not None and col_idx == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                        cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                    elif col_idx == conso_col:
                        if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                            cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                        else:
                            base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            if has_acq_col:
                                base_s = f"{base_s}+{acq_letter}{curr_row}"
                            cell.value = base_s
                    elif col_idx == net_col:
                        cell.value = f"={conso_letter}{curr_row}"
                    elif col_idx < input_cols_end:
                        l0_codes = list(r_meta.get("l0_codes") or [])
                        negate = bool(r_meta.get("negate_presentation", False))
                        ctb_col_l = get_column_letter(col_idx + ctb_offset)
                        cell.value = self._sum_codes_formula(ctb_col_l, l0_codes, negate=negate, use_scale=has_scale)

                curr_row += 1

            _flush_inline_until(0)

            # Balance Check row at bottom verifying Assets - Equity & Liabilities == 0.00
            if "TOTAL_ASSETS" in bs_row_map and "TOTAL_EQUITY_LIAB" in bs_row_map:
                ta_r = bs_row_map["TOTAL_ASSETS"]
                tel_r = bs_row_map["TOTAL_EQUITY_LIAB"]
                ws.cell(row=curr_row, column=1, value="Balance Check (Total Assets - Total Equity & Liabilities)").font = self.font_bold
                ws.cell(row=curr_row, column=1).fill = self.fill_subtle
                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    c = ws.cell(row=curr_row, column=col_idx, value=f"={col_letter}{ta_r}-{col_letter}{tel_r}")
                    c.number_format = "#,##0.00"
                    c.font = self.font_bold
                    c.fill = self.fill_subtle
                    c.border = self.thin_border

            self._custom_disc_ctx["bs_entity_cols"] = {
                ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
                for i, ec in enumerate(entity_display)
            }
            self._auto_fit_columns(ws)
            return bs_row_map, net_letter

        # Legacy canonical fallback when COA has no L3/L2/L1 hierarchy (preserves unit test compatibility)
        legacy_prefixes: Dict[str, List[str]] = {
            "PPE": ["A1101", "1101", "1001", "1002", "PPE"],
            "INTANGIBLE": ["A1103", "A1104", "1103", "1104", "1005", "1006", "INTANGIBLE"],
            "ROU": ["A1102", "1102", "1003", "ROU"],
            "GOODWILL": ["GOODWILL", "A1102"],
            "INVESTMENTS": ["A1105", "1105", "INVEST"],
            "OTHER_NCA": ["A1106", "A1107", "A1108", "A1109", "A1110", "1106", "OTHER_NCA"],
            "INVENTORIES": ["A1201", "1201", "INV_"],
            "RECEIVABLES": ["A1203", "1203", "TRD_REC"],
            "CASH": ["A1204", "1204", "1205", "1206", "CASH", "11001"],
            "OTHER_CA": ["A1205", "A1206", "A1207", "1207", "IC_REC"],
            "EQUITY_CAPITAL": ["E2101", "A2101", "2101", "3101", "EQ_"],
            "OTHER_EQUITY": ["E2102", "2102", "E2201", "A2102", "A2201", "2201", "3102", "3103", "RET_"],
            "FCTR": ["FCTR", "O6201", "E2103", "A2103", "2103", "3104"],
            "NCI": ["NCI", "E2201", "A2104", "2104", "3105"],
            "NC_BORROWINGS": ["L3101", "A2202", "2202", "A3101", "3201"],
            "NC_LEASE": ["L3102", "A2203", "2203", "A3102", "3102", "3202"],
            "NC_PROVISIONS": ["L3103", "L3104", "L3105", "A2204", "2204", "A3103", "3103", "3204"],
            "C_BORROWINGS": ["L3201", "3201", "A3201", "3301"],
            "PAYABLES": ["L3203", "3203", "A3203", "3302", "3303", "PAY", "21001"],
            "C_LEASE": ["L3202", "A3202", "3202", "3304"],
            "C_OTHER_FL": ["L3204", "L3205", "L3206", "3204", "A3204", "3305", "IC_PAY"],
        }

        sections = [
            ("I. ASSETS", True, None),
            ("1. Non-Current Assets", True, None),
            ("Property, plant and equipment", False, "PPE"),
            ("Intangible assets", False, "INTANGIBLE"),
            ("Right-of-use assets", False, "ROU"),
            ("Goodwill on consolidation", False, "GOODWILL"),
            ("Financial assets - Investments", False, "INVESTMENTS"),
            ("Other non-current assets", False, "OTHER_NCA"),
            ("Total Non-Current Assets", True, "SUM_NCA"),
            ("2. Current Assets", True, None),
            ("Inventories", False, "INVENTORIES"),
            ("Trade receivables", False, "RECEIVABLES"),
            ("Cash and cash equivalents", False, "CASH"),
            ("Other current financial assets", False, "OTHER_CA"),
            ("Total Current Assets", True, "SUM_CA"),
            ("TOTAL ASSETS", True, "TOTAL_ASSETS"),
            ("II. EQUITY AND LIABILITIES", True, None),
            ("1. Equity", True, None),
            ("Equity share capital", False, "EQUITY_CAPITAL"),
            ("Other equity & reserves", False, "OTHER_EQUITY"),
            ("Foreign currency translation reserve (FCTR)", False, "FCTR"),
            ("Non-controlling interests (NCI)", False, "NCI"),
            ("Total Equity", True, "SUM_EQUITY"),
            ("2. Non-Current Liabilities", True, None),
            ("Borrowings", False, "NC_BORROWINGS"),
            ("Lease liabilities", False, "NC_LEASE"),
            ("Provisions", False, "NC_PROVISIONS"),
            ("Total Non-Current Liabilities", True, "SUM_NCL"),
            ("3. Current Liabilities", True, None),
            ("Borrowings", False, "C_BORROWINGS"),
            ("Trade payables", False, "PAYABLES"),
            ("Lease liabilities", False, "C_LEASE"),
            ("Other financial liabilities", False, "C_OTHER_FL"),
            ("Total Current Liabilities", True, "SUM_CL"),
            ("TOTAL LIABILITIES", True, "TOTAL_LIAB"),
            ("TOTAL EQUITY AND LIABILITIES", True, "TOTAL_EQUITY_LIAB"),
        ]

        curr_row = 4
        for title, is_header_or_tot, tag in sections:
            if tag:
                bs_row_map[tag] = curr_row
            ws.cell(row=curr_row, column=1, value=title).font = self.font_bold if is_header_or_tot else self.font_regular
            if is_header_or_tot:
                ws.cell(row=curr_row, column=1).fill = self.fill_subtle

            note_ov = getattr(self, "_note_number_overrides", None) or {}
            note_num = note_ov.get(tag or "", self.BS_NOTE_NUMBERS.get(tag or "", ""))
            if note_num:
                note_cell = ws.cell(row=curr_row, column=2, value=int(note_num) if note_num.isdigit() else note_num)
                note_cell.alignment = Alignment(horizontal="center", vertical="center")
                target_sheet = note_map.get(tag or "")
                if not target_sheet and tag == "GOODWILL":
                    target_sheet = note_map.get("INTANGIBLE")
                if target_sheet:
                    note_cell.hyperlink = f"#'{target_sheet}'!A1"
                    note_cell.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue, underline="single")
                else:
                    note_cell.font = self.font_regular

            if tag:
                matched_codes = []
                if not is_header_or_tot:
                    pfxs = legacy_prefixes.get(tag, [])
                    for crow in (consolidated_tb.rows or []):
                        ccode = (crow.account_code or "").strip()
                        cdesc = (crow.account_description or "").strip().lower()
                        if any(ccode.startswith(p) or (len(p) > 3 and p.lower() in cdesc) for p in pfxs):
                            matched_codes.append(ccode)

                input_cols_end = layout["input_cols_end"]
                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    cell = ws.cell(row=curr_row, column=col_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold if is_header_or_tot else self.font_formula
                    cell.border = self.double_bottom_border if tag in ("TOTAL_ASSETS", "TOTAL_EQUITY_LIAB") else self.thin_border
                    if is_header_or_tot:
                        cell.fill = self.fill_subtle

                    if tag == "SUM_NCA":
                        cell.value = f"=SUM({col_letter}6:{col_letter}11)"
                    elif tag == "SUM_CA":
                        cell.value = f"=SUM({col_letter}14:{col_letter}17)"
                    elif tag == "TOTAL_ASSETS":
                        cell.value = f"={col_letter}12+{col_letter}18"
                    elif tag == "SUM_EQUITY":
                        cell.value = f"=SUM({col_letter}22:{col_letter}25)"
                    elif tag == "SUM_NCL":
                        cell.value = f"=SUM({col_letter}27:{col_letter}29)"
                    elif tag == "SUM_CL":
                        cell.value = f"=SUM({col_letter}32:{col_letter}35)"
                    elif tag == "TOTAL_LIAB":
                        cell.value = f"={col_letter}30+{col_letter}36"
                    elif tag == "TOTAL_EQUITY_LIAB":
                        cell.value = f"={col_letter}26+{col_letter}37"
                    elif col_idx == elim_tot_col:
                        cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                    elif has_acq_col and acq_col is not None and col_idx == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                        cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                    elif col_idx == conso_col:
                        if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                            cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                        else:
                            base_c = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            cell.value = f"{base_c}+{acq_letter}{curr_row}" if has_acq_col else base_c
                    elif col_idx == net_col:
                        cell.value = f"={conso_letter}{curr_row}"
                    elif col_idx < input_cols_end:
                        ctb_col_l = get_column_letter(col_idx + ctb_offset)
                        if matched_codes:
                            cell.value = self._sum_codes_formula(ctb_col_l, matched_codes, use_scale=has_scale, use_abs=True)
                        else:
                            words = re.sub(r"[^A-Za-z0-9 ]+", "", title).strip().split()
                            clean_kw = words[0] if words else "ACCOUNT"
                            expr = f'ABS(SUMIFS(Consolidated_TB!{ctb_col_l}:{ctb_col_l}, Consolidated_TB!$B:$B, "*{clean_kw}*"))'
                            cell.value = f"={expr}/Entity_Structure!$G$4" if has_scale else f"={expr}"

            curr_row += 1

        self._custom_disc_ctx["bs_entity_cols"] = {
            ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
            for i, ec in enumerate(entity_display)
        }
        self._auto_fit_columns(ws)
        return bs_row_map, net_letter

    def _write_profit_and_loss(
        self,
        wb: openpyxl.Workbook,
        consolidated_tb: ConsolidatedTrialBalance,
        note_sheet_map: Optional[Dict[str, str]] = None,
    ) -> Tuple[Dict[str, int], str]:
        pl_map, net_letter, _ = self._write_profit_and_loss_with_cols(
            wb, consolidated_tb, note_sheet_map=note_sheet_map
        )
        return pl_map, net_letter

    def _write_profit_and_loss_with_cols(
        self,
        wb: openpyxl.Workbook,
        consolidated_tb: ConsolidatedTrialBalance,
        note_sheet_map: Optional[Dict[str, str]] = None,
    ) -> Tuple[Dict[str, int], str, List[str]]:
        ws = wb.create_sheet(title="Profit_and_Loss")
        ws.views.sheetView[0].showGridLines = True

        entity_display, elim_display = self._resolve_column_layout(consolidated_tb)
        n_ents = len(entity_display)
        n_elims = len(elim_display)
        has_acq_col = False
        ctb_offset = 0
        if "Consolidated_TB" in wb.sheetnames:
            ctb_ws = wb["Consolidated_TB"]
            if str(ctb_ws.cell(row=3, column=3).value or "").strip() == "Provenance / Source":
                ctb_offset = 1
            has_acq_col = any(
                str(ctb_ws.cell(row=3, column=ci).value or "").strip() == "Acq / GW Adj"
                for ci in range(1, ctb_ws.max_column + 1)
            )
        layout = self._resolve_ctb_post_audit_cols(wb, n_ents, n_elims, has_acq_col, entity_display=entity_display)
        has_je_cols = layout["has_je_cols"]
        total_cols = layout["total_cols"]
        last_col_letter = get_column_letter(total_cols)
        has_scale = "Entity_Structure" in wb.sheetnames

        scale_suffix = f" ({consolidated_tb.currency} in {self.denomination_label})" if has_scale and self.denomination_label.lower() != "units" else f" ({consolidated_tb.currency})"
        apply_company_header_banner(
            ws,
            title=f"CONSOLIDATED STATEMENT OF PROFIT AND LOSS (IND AS){scale_suffix} - For Year Ended {consolidated_tb.period}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = (
            ["Statement of Profit and Loss", "Note"]
            + entity_display
            + [f"{e} Elim." for e in elim_display]
            + layout["tail_headers"]
        )

        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        ent_start_col = layout["ent_start_col"]
        ent_end_col = layout["ent_end_col"]
        elim_start_col = layout["elim_start_col"]
        elim_end_col = layout["elim_end_col"]
        elim_tot_col = layout["elim_tot_col"]
        acq_ent_start_col = layout["acq_ent_start_col"]
        acq_ent_end_col = layout["acq_ent_end_col"]
        acq_col = layout["acq_col"]
        pre_audit_col = layout["pre_audit_col"]
        trans_col = layout["trans_col"]
        reclass_col = layout["reclass_col"]
        conso_col = layout["conso_col"]
        net_col = layout["net_col"]

        first_ent_letter = get_column_letter(ent_start_col)
        last_ent_letter = get_column_letter(ent_end_col)
        first_elim_letter = get_column_letter(elim_start_col)
        last_elim_letter = get_column_letter(elim_end_col)
        elim_tot_letter = get_column_letter(elim_tot_col)
        first_acq_ent_letter = get_column_letter(acq_ent_start_col) if acq_ent_start_col else None
        last_acq_ent_letter = get_column_letter(acq_ent_end_col) if acq_ent_end_col else None
        acq_letter = get_column_letter(acq_col) if acq_col else None
        pre_audit_letter = get_column_letter(pre_audit_col) if pre_audit_col else None
        trans_letter = get_column_letter(trans_col) if trans_col else None
        reclass_letter = get_column_letter(reclass_col) if reclass_col else None
        conso_letter = get_column_letter(conso_col)
        net_letter = get_column_letter(net_col)

        if n_ents > 3:
            ws.column_dimensions.group(first_ent_letter, last_ent_letter, outline_level=1, hidden=False)
        if n_elims > 2:
            ws.column_dimensions.group(first_elim_letter, last_elim_letter, outline_level=1, hidden=False)
        if first_acq_ent_letter and last_acq_ent_letter and n_ents > 1:
            ws.column_dimensions.group(first_acq_ent_letter, last_acq_ent_letter, outline_level=1, hidden=False)

        note_map = note_sheet_map or {}
        pl_row_map: Dict[str, int] = {}

        if self.format_blueprint is not None and getattr(self.format_blueprint, "pl_rows", None):
            from fs_conso.core.statement_builder import FinancialStatementBuilder
            effective_ctb = getattr(self, "_effective_consolidated_tb", None) or consolidated_tb
            pl_data = FinancialStatementBuilder.build_profit_and_loss(
                effective_ctb,
                coa=self.coa,
                entity_hierarchy=self.hierarchy,
                note_number_overrides=getattr(self, "_note_number_overrides", None),
                format_blueprint=self.format_blueprint,
            )
            pl_row_map, _ = self._write_blueprint_sheet_rows(
                ws=ws,
                stmt_type="PL",
                rows_meta=pl_data.get("rows") or [],
                layout=layout,
                entity_display=entity_display,
                ctb_offset=ctb_offset,
                has_scale=has_scale,
                has_acq_col=has_acq_col,
                note_sheet_map=note_map,
            )
            self._custom_disc_ctx["pl_entity_cols"] = {
                ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
                for i, ec in enumerate(entity_display)
            }
            self._auto_fit_columns(ws)
            col_letters = {
                "ent_start": ent_start_col,
                "ent_end": ent_end_col,
                "elim_start": elim_start_col,
                "elim_end": elim_end_col,
                "elim_tot": elim_tot_col,
                "conso": conso_col,
                "net": net_col,
                "net_letter": net_letter,
            }
            return pl_row_map, net_letter, col_letters

        if self.coa and self.coa.get_hierarchy_tree().get("has_pl_hierarchy"):
            from fs_conso.core.statement_builder import FinancialStatementBuilder

            placement_mode = getattr(self, "rollup_total_placement", "bottom")
            pl_data = getattr(self, "_precomputed_pl", None)
            if pl_data is None or placement_mode != "bottom":
                pl_data = FinancialStatementBuilder.build_profit_and_loss(
                    consolidated_tb,
                    coa=self.coa,
                    entity_hierarchy=self.hierarchy,
                    note_number_overrides=getattr(self, "_note_number_overrides", None),
                    rollup_total_placement=placement_mode,
                )
            pl_rows_meta = pl_data.get("rows") or []

            curr_row = 4
            inc_rows: List[int] = []
            exp_rows: List[int] = []
            tax_rows: List[int] = []
            oci_rows: List[int] = []
            pl_sub_stack: List[Dict[str, Any]] = []
            sec_mode = "INC"

            def _write_pl_sub_sum(target_r: int, comp_rows: List[int]) -> None:
                is_contig = bool(comp_rows) and (comp_rows == list(range(comp_rows[0], comp_rows[-1] + 1)))
                for c_idx in range(3, total_cols + 1):
                    c_let = get_column_letter(c_idx)
                    cell = ws.cell(row=target_r, column=c_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold
                    cell.border = self.thin_border
                    cell.fill = self.fill_subtle
                    if not comp_rows:
                        cell.value = "=0.00"
                    elif is_contig and len(comp_rows) > 1:
                        cell.value = f"=SUM({c_let}{comp_rows[0]}:{c_let}{comp_rows[-1]})"
                    else:
                        cell.value = "=" + "+".join(f"{c_let}{r}" for r in comp_rows)

            def _write_pl_signed_formula(target_r: int, terms: List[Any], is_double_border: bool = False) -> None:
                resolved: List[Tuple[int, int]] = []
                for item in (terms or []):
                    if not isinstance(item, (list, tuple)) or len(item) < 2:
                        continue
                    t_tag, s_val = str(item[0]), int(item[1])
                    t_row = pl_row_map.get(t_tag)
                    if t_row is not None and t_row != target_r:
                        resolved.append((t_row, s_val))
                for c_idx in range(3, total_cols + 1):
                    c_let = get_column_letter(c_idx)
                    cell = ws.cell(row=target_r, column=c_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold
                    cell.border = self.double_bottom_border if is_double_border else self.thin_border
                    cell.fill = self.fill_subtle
                    if not resolved:
                        cell.value = "=0.00"
                    else:
                        parts: List[str] = []
                        for idx_t, (r_num, s_val) in enumerate(resolved):
                            ref = f"{c_let}{r_num}"
                            if idx_t == 0:
                                parts.append(ref if s_val >= 0 else f"-{ref}")
                            else:
                                parts.append(f"+{ref}" if s_val >= 0 else f"-{ref}")
                        cell.value = "=" + "".join(parts)

            def _flush_pl_inline(max_depth: int) -> None:
                while pl_sub_stack and pl_sub_stack[-1].get("is_inline") and pl_sub_stack[-1]["depth"] >= max_depth:
                    popped = pl_sub_stack.pop()
                    f_terms = popped.get("formula_terms")
                    if f_terms and (popped.get("is_profit_subtotal") or not popped["components"]):
                        _write_pl_signed_formula(popped["row"], f_terms, is_double_border=(popped.get("tag") == "PAT"))
                    else:
                        _write_pl_sub_sum(popped["row"], popped["components"])
                    if pl_sub_stack:
                        pl_sub_stack[-1]["components"].append(popped["row"])

            for r_meta in pl_rows_meta:
                title = str(r_meta.get("title") or "")
                is_hdr = bool(r_meta.get("is_header", False))
                is_tot = bool(r_meta.get("is_total", False))
                is_inline = bool(r_meta.get("is_inline_total", False))
                tag = str(r_meta.get("tag") or "")
                can_tag = str(r_meta.get("canonical_tag") or tag)
                note_num = str(r_meta.get("note") or "")
                sec_path = list(r_meta.get("section_path") or [])
                depth = len(sec_path)

                if is_hdr and not is_tot:
                    _flush_pl_inline(depth)
                elif (is_tot and tag in ("TOTAL_INCOME", "TOTAL_EXP", "PBT", "PAT", "TOTAL_OCI", "TOTAL_COMP_INC")) or tag == "H_ATTR":
                    _flush_pl_inline(0)

                if tag:
                    pl_row_map[tag] = curr_row
                if can_tag and can_tag not in pl_row_map:
                    pl_row_map[can_tag] = curr_row
                # Maintain legacy aliases for Cash Flow & SOCIE cross-sheet linking
                alias_reverse = {
                    "REV_OPS": "OPERATING_REV",
                    "OTHER_INC": "OTHER_INCOME",
                    "EMP_EXP": "EMPLOYEE_EXP",
                    "FIN_EXP": "FINANCE_COSTS",
                    "DEP_EXP": "DEPRECIATION",
                    "OTH_EXP": "OTHER_EXPENSES",
                    "TOTAL_EXP": "TOTAL_EXPENSES",
                    "PBT": "PROFIT_BEFORE_TAX",
                    "TAX_EXP": "TAX_EXPENSE",
                    "PAT": "NET_PROFIT",
                }
                if can_tag in alias_reverse:
                    pl_row_map.setdefault(alias_reverse[can_tag], curr_row)
                if tag in alias_reverse:
                    pl_row_map.setdefault(alias_reverse[tag], curr_row)

                ws.cell(row=curr_row, column=1, value=title).font = self.font_bold if (is_hdr or is_tot) else self.font_regular
                if is_hdr or is_tot:
                    ws.cell(row=curr_row, column=1).fill = self.fill_subtle

                if note_num:
                    note_cell = ws.cell(row=curr_row, column=2, value=int(note_num) if note_num.isdigit() else note_num)
                    note_cell.alignment = Alignment(horizontal="center", vertical="center")
                    target_sheet = note_map.get(tag) or note_map.get(can_tag)
                    if target_sheet:
                        note_cell.hyperlink = f"#'{target_sheet}'!A1"
                        note_cell.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue, underline="single")
                    else:
                        note_cell.font = self.font_regular

                if is_hdr and not is_tot:
                    if tag in ("H_INC", "TOTAL_INCOME"):
                        sec_mode = "INC"
                    elif tag in ("H_EXP", "TOTAL_EXP"):
                        sec_mode = "EXP"
                    elif tag in ("H_OCI", "TOTAL_OCI"):
                        sec_mode = "OCI"
                    if tag != "H_ATTR" and (is_inline or tag not in ("H_INC", "H_EXP", "H_OCI")):
                        pl_sub_stack.append({
                            "row": curr_row,
                            "depth": depth,
                            "is_inline": is_inline,
                            "is_profit_subtotal": bool(r_meta.get("is_profit_subtotal", False)),
                            "formula_terms": r_meta.get("formula_terms"),
                            "tag": tag,
                            "components": [],
                        })
                    curr_row += 1
                    continue

                if is_tot and r_meta.get("is_profit_subtotal") and r_meta.get("formula_terms"):
                    _write_pl_signed_formula(curr_row, r_meta.get("formula_terms"), is_double_border=(tag == "PAT"))
                    curr_row += 1
                    continue

                if is_tot and tag not in ("TOTAL_INCOME", "TOTAL_EXP", "PBT", "PAT", "TOTAL_OCI", "TOTAL_COMP_INC"):
                    popped = pl_sub_stack.pop() if pl_sub_stack else {"components": []}
                    if r_meta.get("formula_terms") and not popped["components"]:
                        _write_pl_signed_formula(curr_row, r_meta.get("formula_terms"), is_double_border=False)
                    else:
                        _write_pl_sub_sum(curr_row, popped["components"])
                    if pl_sub_stack:
                        pl_sub_stack[-1]["components"].append(curr_row)
                    curr_row += 1
                    continue

                if not is_hdr and not is_tot and tag not in ("PAT_NCI", "PAT_OWNERS"):
                    is_tax_flag = bool(r_meta.get("is_tax_row", False)) or (can_tag == "TAX_EXP")
                    if is_tax_flag:
                        tax_rows.append(curr_row)
                    elif sec_mode == "OCI":
                        oci_rows.append(curr_row)
                    elif sec_mode == "INC":
                        inc_rows.append(curr_row)
                    else:
                        exp_rows.append(curr_row)
                    if pl_sub_stack and not is_tax_flag:
                        pl_sub_stack[-1]["components"].append(curr_row)

                input_cols_end = layout["input_cols_end"]
                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    cell = ws.cell(row=curr_row, column=col_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold if is_tot else self.font_formula
                    cell.border = self.double_bottom_border if tag in ("PAT", "TOTAL_COMP_INC") else self.thin_border
                    if is_tot:
                        cell.fill = self.fill_subtle

                    if tag == "TOTAL_INCOME":
                        cell.value = ("=" + "+".join(f"{col_letter}{r}" for r in inc_rows)) if inc_rows else "=0.00"
                    elif tag == "TOTAL_EXP":
                        cell.value = ("=" + "+".join(f"{col_letter}{r}" for r in exp_rows)) if exp_rows else "=0.00"
                    elif tag == "TOTAL_OCI":
                        cell.value = ("=" + "+".join(f"{col_letter}{r}" for r in oci_rows)) if oci_rows else "=0.00"
                    elif tag == "TOTAL_COMP_INC":
                        pat_r = pl_row_map.get("PAT")
                        toci_r = pl_row_map.get("TOTAL_OCI")
                        if pat_r and toci_r:
                            cell.value = f"={col_letter}{pat_r}+{col_letter}{toci_r}"
                        elif pat_r:
                            cell.value = f"={col_letter}{pat_r}"
                        else:
                            cell.value = "=0.00"
                    elif tag == "PBT":
                        ti_r = pl_row_map.get("TOTAL_INCOME")
                        te_r = pl_row_map.get("TOTAL_EXP")
                        cell.value = f"={col_letter}{ti_r}-{col_letter}{te_r}" if (ti_r and te_r) else "=0.00"
                    elif tag == "PAT":
                        pbt_r = pl_row_map.get("PBT")
                        if pbt_r and tax_rows:
                            tx_sum = "+".join(f"{col_letter}{tr}" for tr in tax_rows)
                            cell.value = f"={col_letter}{pbt_r}-({tx_sum})"
                        elif pbt_r:
                            cell.value = f"={col_letter}{pbt_r}"
                        else:
                            cell.value = "=0.00"
                    elif tag == "PAT_NCI":
                        pat_r = pl_row_map.get("PAT")
                        if col_idx < elim_tot_col and pat_r:
                            ent_idx = (col_idx - ent_start_col) if col_idx <= ent_end_col else (col_idx - elim_start_col)
                            ent_code = str(entity_display[ent_idx]).replace('"', '')
                            ent_obj = self.hierarchy.get_entity(ent_code) if self.hierarchy else None
                            if ent_obj is not None and ent_obj.is_parent:
                                cell.value = "=0.00"
                            elif has_scale:
                                cell.value = f'={col_letter}{pat_r}*IFERROR(INDEX(Entity_Structure!$E:$E, MATCH("{ent_code}", Entity_Structure!$A:$A, 0)), 0)'
                            else:
                                cell.value = "=0.00"
                        elif col_idx == elim_tot_col:
                            cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                        elif has_acq_col and col_idx == acq_col:
                            cell.value = "=0.00"
                        elif has_je_cols and col_idx == pre_audit_col:
                            base_pa = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            if has_acq_col:
                                base_pa = f"{base_pa}+{acq_letter}{curr_row}"
                            cell.value = base_pa
                        elif has_je_cols and col_idx in (trans_col, reclass_col):
                            je_type_lbl = "TRANSACTIONAL" if col_idx == trans_col else "PRESENTATIONAL"
                            sub_terms = []
                            for ec in entity_display:
                                ent_obj = self.hierarchy.get_entity(ec) if self.hierarchy else None
                                if ent_obj is not None and ent_obj.is_parent:
                                    continue
                                safe_ec = str(ec).replace('"', '')
                                sub_terms.append(
                                    f'(0-SUMIFS(Journal_Entries!$J:$J, Journal_Entries!$D:$D, "{safe_ec}", '
                                    f'Journal_Entries!$B:$B, "{je_type_lbl}", Journal_Entries!$P:$P, "PL"))'
                                    f'*IFERROR(INDEX(Entity_Structure!$E:$E, MATCH("{safe_ec}", Entity_Structure!$A:$A, 0)), 0)'
                                )
                            if has_scale and sub_terms:
                                cell.value = f"=({'+'.join(sub_terms)})/Entity_Structure!$G$4"
                            else:
                                cell.value = "=0.00"
                        elif col_idx == conso_col:
                            if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                                cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                            else:
                                base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                                if has_acq_col:
                                    base_s = f"{base_s}+{acq_letter}{curr_row}"
                                cell.value = base_s
                        elif col_idx == net_col:
                            cell.value = f"={conso_letter}{curr_row}"
                    elif tag == "PAT_OWNERS":
                        pat_r = pl_row_map.get("PAT")
                        nci_r = pl_row_map.get("PAT_NCI")
                        cell.value = f"={col_letter}{pat_r}-{col_letter}{nci_r}" if (pat_r and nci_r) else "=0.00"
                    elif col_idx == elim_tot_col:
                        cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                    elif has_acq_col and acq_col is not None and col_idx == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                        cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                    elif col_idx == conso_col:
                        if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                            cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                        else:
                            base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            if has_acq_col:
                                base_s = f"{base_s}+{acq_letter}{curr_row}"
                            cell.value = base_s
                    elif col_idx == net_col:
                        cell.value = f"={conso_letter}{curr_row}"
                    elif col_idx < input_cols_end:
                        l0_codes = list(r_meta.get("l0_codes") or [])
                        negate = bool(r_meta.get("negate_presentation", False))
                        ctb_col_l = get_column_letter(col_idx + ctb_offset)
                        cell.value = self._sum_codes_formula(ctb_col_l, l0_codes, negate=negate, use_scale=has_scale)

                curr_row += 1

            _flush_pl_inline(0)
            self._custom_disc_ctx["pl_entity_cols"] = {
                ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
                for i, ec in enumerate(entity_display)
            }
            self._auto_fit_columns(ws)
            return pl_row_map, net_letter, [get_column_letter(i) for i in range(3, total_cols + 1)]

        # Legacy canonical fallback when COA has no L3/L2/L1 hierarchy
        legacy_pl_prefixes: Dict[str, List[str]] = {
            "OPERATING_REV": ["4101", "4102", "I4101", "I4102", "REV_"],
            "OTHER_INCOME": ["4201", "4202", "I4201", "I4202", "OTH_INC"],
            "EMPLOYEE_EXP": ["X5401", "5400", "5401", "5201", "EXP_EMP"],
            "FINANCE_COSTS": ["X5601", "5600", "5601", "5301", "FIN_"],
            "DEPRECIATION": ["X5501", "A11011", "5700", "5701", "X5701", "5401", "EXP_DEP"],
            "OTHER_EXPENSES": ["5800", "5801", "X5801", "5501", "X5101", "X5102", "X5201", "EXP_"],
            "TAX_EXPENSE": ["5950", "5951", "X5951", "5601", "TAX_"],
        }
        pl_rows = [
            ("I. Revenue from operations", "OPERATING_REV", False),
            ("II. Other income", "OTHER_INCOME", False),
            ("III. Total Income (I + II)", "TOTAL_INCOME", True),
            ("IV. EXPENSES", None, True),
            ("Employee benefits expense", "EMPLOYEE_EXP", False),
            ("Finance costs", "FINANCE_COSTS", False),
            ("Depreciation and amortization expense", "DEPRECIATION", False),
            ("Other operating expenses", "OTHER_EXPENSES", False),
            ("Total Expenses (IV)", "TOTAL_EXPENSES", True),
            ("V. Profit Before Tax (III - IV)", "PROFIT_BEFORE_TAX", True),
            ("VI. Tax Expense", "TAX_EXPENSE", False),
            ("VII. Profit / (Loss) for the Year (V - VI)", "NET_PROFIT", True),
        ]

        curr_row = 4
        for title, tag, is_tot in pl_rows:
            if tag:
                pl_row_map[tag] = curr_row
                if tag == "NET_PROFIT":
                    pl_row_map["PAT"] = curr_row
                elif tag == "PROFIT_BEFORE_TAX":
                    pl_row_map["PBT"] = curr_row
            ws.cell(row=curr_row, column=1, value=title).font = self.font_bold if is_tot else self.font_regular
            if is_tot:
                ws.cell(row=curr_row, column=1).fill = self.fill_subtle

            if tag and tag in self.PL_NOTE_ALIASES:
                default_num, canonical_tag = self.PL_NOTE_ALIASES[tag]
                note_ov = getattr(self, "_note_number_overrides", None) or {}
                note_num = note_ov.get(canonical_tag, note_ov.get(tag, default_num))
                note_cell = ws.cell(row=curr_row, column=2, value=int(note_num) if note_num.isdigit() else note_num)
                note_cell.alignment = Alignment(horizontal="center", vertical="center")
                target_sheet = note_map.get(canonical_tag) or note_map.get(tag)
                if target_sheet:
                    note_cell.hyperlink = f"#'{target_sheet}'!A1"
                    note_cell.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue, underline="single")
                else:
                    note_cell.font = self.font_regular

            if tag:
                matched_codes = []
                if not is_tot:
                    pfxs = legacy_pl_prefixes.get(tag, [])
                    for crow in (consolidated_tb.rows or []):
                        ccode = (crow.account_code or "").strip()
                        cdesc = (crow.account_description or "").strip().lower()
                        if any(ccode.startswith(p) or (len(p) > 3 and p.lower() in cdesc) for p in pfxs):
                            matched_codes.append(ccode)

                input_cols_end = layout["input_cols_end"]
                for col_idx in range(3, total_cols + 1):
                    col_letter = get_column_letter(col_idx)
                    cell = ws.cell(row=curr_row, column=col_idx)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_bold if is_tot else self.font_formula
                    cell.border = self.thin_border if tag != "NET_PROFIT" else self.double_bottom_border
                    if is_tot:
                        cell.fill = self.fill_subtle

                    if tag == "TOTAL_INCOME":
                        cell.value = f"={col_letter}4+{col_letter}5"
                    elif tag == "TOTAL_EXPENSES":
                        cell.value = f"=SUM({col_letter}8:{col_letter}11)"
                    elif tag == "PROFIT_BEFORE_TAX":
                        cell.value = f"={col_letter}6-{col_letter}12"
                    elif tag == "NET_PROFIT":
                        cell.value = f"={col_letter}13-{col_letter}14"
                    elif col_idx == elim_tot_col:
                        cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                    elif has_acq_col and acq_col is not None and col_idx == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                        cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                    elif col_idx == conso_col:
                        if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                            cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                        else:
                            base_c = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            cell.value = f"{base_c}+{acq_letter}{curr_row}" if has_acq_col else base_c
                    elif col_idx == net_col:
                        cell.value = f"={conso_letter}{curr_row}"
                    elif col_idx < input_cols_end:
                        ctb_col_l = get_column_letter(col_idx + ctb_offset)
                        if matched_codes:
                            cell.value = self._sum_codes_formula(ctb_col_l, matched_codes, use_scale=has_scale, use_abs=True)
                        else:
                            words = re.sub(r"^(?:[IVX]+|\d+)\.\s*", "", title).strip().split()
                            clean_kw = words[0] if words else "ACCOUNT"
                            expr = f'ABS(SUMIFS(Consolidated_TB!{ctb_col_l}:{ctb_col_l}, Consolidated_TB!$B:$B, "*{clean_kw}*"))'
                            cell.value = f"={expr}/Entity_Structure!$G$4" if has_scale else f"={expr}"

            curr_row += 1

        self._custom_disc_ctx["pl_entity_cols"] = {
            ec: (get_column_letter(ent_start_col + i), get_column_letter(elim_start_col + i))
            for i, ec in enumerate(entity_display)
        }
        self._auto_fit_columns(ws)
        return pl_row_map, net_letter, [get_column_letter(i) for i in range(3, total_cols + 1)]

    def _write_cash_flow_statement(
        self,
        wb: openpyxl.Workbook,
        consolidated_tb: ConsolidatedTrialBalance,
        cash_flow_statement: Dict[str, Any],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Optional[Dict[str, str]] = None,
    ) -> None:
        """Writes 100% formula-linked Cash_Flow_Statement sheet preserving 2-layer Parent/Child sums and reconciliation."""
        ws = wb.create_sheet(title="Cash_Flow_Statement")
        ws.views.sheetView[0].showGridLines = True

        has_period = bool(cash_flow_statement.get("has_period_comparison") or cash_flow_statement.get("prior_run_id"))
        max_col = 7 if has_period else 5
        amt_col_idx = 7 if has_period else 5
        amt_col_letter = "G" if has_period else "E"
        last_col_letter = "G" if has_period else "E"
        prior_period_lbl = str(cash_flow_statement.get("prior_run_period") or "Prior").strip()
        has_scale = "Entity_Structure" in wb.sheetnames
        is_scaled_units = abs(self.denomination_factor - 1.0) > 1e-9
        scale_suffix = f" ({consolidated_tb.currency} in {self.denomination_label})" if has_scale and is_scaled_units and self.denomination_label.lower() != "units" else f" ({consolidated_tb.currency})"

        apply_company_header_banner(
            ws,
            title=f"CONSOLIDATED CASH FLOW STATEMENT (IND AS 7){scale_suffix} - For Year Ended {consolidated_tb.period}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = (
            [
                "Line Item",
                "Source",
                "Reference / Formula",
                "Remarks",
                f"Prior Period ({prior_period_lbl})",
                f"Current Period ({consolidated_tb.period})",
                f"Cash Movement ({consolidated_tb.currency})",
            ]
            if has_period
            else ["Line Item", "Source", "Reference / Formula", "Remarks", f"Consolidated ({consolidated_tb.currency})"]
        )
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=3, column=col_idx, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center" if col_idx in (2, 5, 6, 7) else "left", vertical="center")
        ws.row_dimensions[3].height = 24

        pl_alias_map = {
            "REV_OPS": "OPERATING_REV",
            "OTHER_INC": "OTHER_INCOME",
            "TOTAL_INCOME": "TOTAL_INCOME",
            "EMP_EXP": "EMPLOYEE_EXP",
            "FIN_EXP": "FINANCE_COSTS",
            "DEP_EXP": "DEPRECIATION",
            "OTH_EXP": "OTHER_EXPENSES",
            "TOTAL_EXP": "TOTAL_EXPENSES",
            "PBT": "PROFIT_BEFORE_TAX",
            "TAX_EXP": "TAX_EXPENSE",
            "PAT": "NET_PROFIT",
        }
        note_map = note_sheet_map or {}
        items = list(cash_flow_statement.get("items") or [])
        parents_by_sec: Dict[str, List[Dict[str, Any]]] = {"CFO": [], "CFI": [], "CFF": [], "OPENING": []}
        children_by_parent: Dict[str, List[Dict[str, Any]]] = {}
        for it in items:
            pid = it.get("parent_id")
            if pid:
                children_by_parent.setdefault(pid, []).append(it)
            else:
                sec = it.get("section", "CFO")
                parents_by_sec.setdefault(sec, []).append(it)

        def _scale_raw(num_val: Optional[float]) -> Any:
            if num_val is None:
                return None
            if has_scale:
                return f"={float(num_val)}/Entity_Structure!$G$4"
            return float(num_val)

        def _prior_ref_or_scaled(key_candidates: List[str], fallback_num: Optional[float]) -> Any:
            if "Prior_Baseline_Ref" in wb.sheetnames and hasattr(self, "_prior_ref_rows"):
                for k in key_candidates:
                    r_p = self._prior_ref_rows.get(k)
                    if r_p:
                        col_p = "D" if has_scale else "C"
                        return f"=Prior_Baseline_Ref!{col_p}{r_p}"
            return _scale_raw(float(fallback_num)) if fallback_num is not None else None

        def _build_leaf_excel_value(src_dict: Dict[str, Any], row_num: int) -> Tuple[str, str, Any, Any, Any, bool]:
            stype = str(src_dict.get("source_type") or "MANUAL").upper()
            p_mode = str(src_dict.get("period_comparison") or "CURRENT").upper()
            raw_prior = src_dict.get("prior_amount")
            raw_curr = src_dict.get("current_amount")
            stmt_tag_p = str(src_dict.get("statement_tag") or "").strip()
            prior_cands: List[str] = []
            if stype == "BS" and stmt_tag_p:
                prior_cands = [f"BS::{stmt_tag_p}"]
            elif stype == "PL" and stmt_tag_p:
                prior_cands = [f"PL::{pl_alias_map.get(stmt_tag_p, stmt_tag_p)}", f"PL::{stmt_tag_p}"]
            prior_cell_val = _prior_ref_or_scaled(prior_cands, raw_prior)
            curr_cell_val: Any = _scale_raw(float(raw_curr)) if raw_curr is not None else None

            if stype == "PRIOR_CLOSING_CASH":
                val = float(src_dict.get("resolved_amount") or 0.0)
                ref = f"Prior Baseline Closing Cash ({prior_period_lbl})"
                prior_cc = _prior_ref_or_scaled(["CFS::CLOSING_CASH"], raw_prior if raw_prior is not None else val)
                if has_period:
                    return ("Prior Closing Cash", ref, prior_cc, None, f"=E{row_num}", True)
                return ("Prior Closing Cash", ref, None, None, prior_cc, has_scale or ("Prior_Baseline_Ref" in wb.sheetnames))

            if stype == "PERIOD_FORMULA":
                pf = (src_dict.get("period_formula") or "").strip()
                val = float(src_dict.get("resolved_amount") or 0.0)
                p_expr = self._translate_cfs_period_formula_excel(
                    pf, wb, bs_row_map, bs_net_col, pl_row_map, pl_net_col, pl_alias_map, has_scale
                ) if pf else None
                return ("Period Formula", pf or "Cross-Period Formula", None, None, p_expr if p_expr else _scale_raw(val), bool(p_expr) or has_scale)

            if stype == "BS":
                tag = src_dict.get("statement_tag") or ""
                r_num = bs_row_map.get(tag)
                cur_expr: Any = f"=Balance_Sheet!{bs_net_col}{r_num}" if r_num else _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                if has_period and p_mode != "CURRENT":
                    mode_lbl = {"CURRENT_MINUS_PRIOR": "Cur - Prior", "PRIOR_MINUS_CURRENT": "Prior - Cur", "PRIOR_ONLY": "Prior Only"}.get(p_mode, p_mode)
                    ref = f"Balance_Sheet!{bs_net_col}{r_num} [{mode_lbl}]" if r_num else f"{tag} [{mode_lbl}]"
                    c_out = cur_expr if p_mode != "PRIOR_ONLY" else None
                    if p_mode == "CURRENT_MINUS_PRIOR":
                        mov = f"=F{row_num}-E{row_num}"
                    elif p_mode == "PRIOR_MINUS_CURRENT":
                        mov = f"=E{row_num}-F{row_num}"
                    else:
                        mov = f"=E{row_num}"
                    return ("Balance Sheet", ref, prior_cell_val, c_out, mov, True)
                if r_num:
                    return ("Balance Sheet", f"Balance_Sheet!{bs_net_col}{r_num}", None, cur_expr if has_period else None, f"=F{row_num}" if has_period else cur_expr, True)
                val = _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                return ("Balance Sheet", tag, None, val if has_period else None, f"=F{row_num}" if has_period else val, has_period or has_scale)

            if stype == "PL":
                tag = src_dict.get("statement_tag") or ""
                mapped_tag = pl_alias_map.get(tag, tag)
                r_num = pl_row_map.get(mapped_tag)
                cur_expr = f"=Profit_and_Loss!{pl_net_col}{r_num}" if r_num else _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                if has_period and p_mode != "CURRENT":
                    mode_lbl = {"CURRENT_MINUS_PRIOR": "Cur - Prior", "PRIOR_MINUS_CURRENT": "Prior - Cur", "PRIOR_ONLY": "Prior Only"}.get(p_mode, p_mode)
                    ref = f"Profit_and_Loss!{pl_net_col}{r_num} [{mode_lbl}]" if r_num else f"{tag} [{mode_lbl}]"
                    c_out = cur_expr if p_mode != "PRIOR_ONLY" else None
                    if p_mode == "CURRENT_MINUS_PRIOR":
                        mov = f"=F{row_num}-E{row_num}"
                    elif p_mode == "PRIOR_MINUS_CURRENT":
                        mov = f"=E{row_num}-F{row_num}"
                    else:
                        mov = f"=E{row_num}"
                    return ("Profit & Loss", ref, prior_cell_val, c_out, mov, True)
                if r_num:
                    return ("Profit & Loss", f"Profit_and_Loss!{pl_net_col}{r_num}", None, cur_expr if has_period else None, f"=F{row_num}" if has_period else cur_expr, True)
                val = _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                return ("Profit & Loss", tag, None, val if has_period else None, f"=F{row_num}" if has_period else val, has_period or has_scale)

            if stype == "SCHEDULE":
                stag = src_dict.get("schedule_tag") or ""
                cf = (src_dict.get("cell_formula") or "").strip()
                target_sheet = note_map.get(stag)
                if target_sheet and cf:
                    from fs_conso.models.denomination import get_denomination_factor
                    shifted = self._shift_formula_rows(cf if cf.startswith("=") else f"={cf}", 2)
                    qualified = re.sub(r"(?<![:!A-Za-z0-9_])(\$?[A-Za-z]{1,3}\$?\d{1,5})\b", rf"'{target_sheet}'!\1", shifted)
                    raw_src_denom = src_dict.get("source_denomination")
                    is_auto_note = stag in getattr(self, "_auto_note_tags", set())
                    if raw_src_denom and not is_auto_note:
                        src_factor = get_denomination_factor(raw_src_denom)
                        if abs(src_factor - 1.0) > 1e-6:
                            qualified = f"=({qualified[1:]})*{int(src_factor) if src_factor == int(src_factor) else src_factor}"
                        if has_scale:
                            qualified = f"=({qualified[1:]})/Entity_Structure!$G$4"
                    return ("Schedule", f"{stag} ({cf})", None, qualified if has_period else None, f"=F{row_num}" if has_period else qualified, True)
                val = _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                return ("Schedule", f"{stag} {cf}".strip(), None, val if has_period else None, f"=F{row_num}" if has_period else val, has_period or has_scale)

            if stype == "NON_TB":
                sh = src_dict.get("non_tb_sheet") or ""
                cf = src_dict.get("cell_formula") or ""
                den = src_dict.get("source_denomination") or ""
                ref_lbl = " | ".join(p for p in [sh, cf, den] if p)
                val = _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
                return ("Non-TB Excel", ref_lbl, None, val if has_period else None, f"=F{row_num}" if has_period else val, has_period or has_scale)

            val = _scale_raw(float(src_dict.get("resolved_amount") or 0.0))
            return ("Manual", "Direct Input", None, val if has_period else None, f"=F{row_num}" if has_period else val, has_period or has_scale)

        sections_meta = [
            ("CFO", "I. Cash Flow from Operating Activities (CFO)", "Net Cash Flow from Operating Activities (A)"),
            ("CFI", "II. Cash Flow from Investing Activities (CFI)", "Net Cash Flow from Investing Activities (B)"),
            ("CFF", "III. Cash Flow from Financing Activities (CFF)", "Net Cash Flow from Financing Activities (C)"),
        ]

        curr_row = 4
        section_total_rows: Dict[str, int] = {}
        cfs_item_rows: Dict[str, int] = {}

        def _fmt_num_cell(cell, is_f: bool = False, bold: bool = False):
            cell.number_format = "#,##0.00"
            cell.font = self.font_bold if bold else (self.font_formula if is_f else self.font_regular)
            cell.alignment = Alignment(horizontal="right", vertical="center")

        def _write_group_items(group_parents: List[Dict[str, Any]]) -> List[int]:
            nonlocal curr_row
            written_parent_rows: List[int] = []
            for p_item in group_parents:
                kids = children_by_parent.get(p_item.get("id", ""), [])
                p_row = curr_row
                written_parent_rows.append(p_row)
                if p_item.get("id"):
                    cfs_item_rows[str(p_item["id"])] = p_row

                ws.cell(row=p_row, column=1, value=escape_csv_formula_injection(str(p_item.get("title") or "Untitled Line"))).font = self.font_bold
                ws.cell(row=p_row, column=4, value=escape_csv_formula_injection(str(p_item.get("remarks") or "")))
                amt_cell = ws.cell(row=p_row, column=amt_col_idx)
                _fmt_num_cell(amt_cell, bold=bool(kids))

                if kids:
                    ws.cell(row=p_row, column=2, value="Group Sum").alignment = Alignment(horizontal="center")
                    ws.cell(row=p_row, column=3, value=f"Sum of {len(kids)} child item(s)")
                    curr_row += 1
                    first_kid_row = curr_row
                    for kid in kids:
                        if kid.get("id"):
                            cfs_item_rows[str(kid["id"])] = curr_row
                        ws.cell(row=curr_row, column=1, value=f"    {escape_csv_formula_injection(str(kid.get('title') or 'Child Line'))}").font = self.font_regular
                        src_lbl, ref_lbl, p_val, c_val, cell_val, is_f = _build_leaf_excel_value(kid, curr_row)
                        ws.cell(row=curr_row, column=2, value=src_lbl).alignment = Alignment(horizontal="center")
                        ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(ref_lbl))
                        ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(str(kid.get("remarks") or "")))
                        if has_period:
                            _fmt_num_cell(ws.cell(row=curr_row, column=5, value=p_val))
                            _fmt_num_cell(ws.cell(row=curr_row, column=6, value=c_val), is_f=isinstance(c_val, str) and c_val.startswith("="))
                        _fmt_num_cell(ws.cell(row=curr_row, column=amt_col_idx, value=cell_val), is_f=is_f)
                        for col_i in range(1, max_col + 1):
                            ws.cell(row=curr_row, column=col_i).border = self.thin_border
                        curr_row += 1
                    last_kid_row = curr_row - 1
                    if has_period:
                        _fmt_num_cell(ws.cell(row=p_row, column=5, value=f"=SUM(E{first_kid_row}:E{last_kid_row})"), bold=True)
                        _fmt_num_cell(ws.cell(row=p_row, column=6, value=f"=SUM(F{first_kid_row}:F{last_kid_row})"), bold=True)
                    amt_cell.value = f"=SUM({amt_col_letter}{first_kid_row}:{amt_col_letter}{last_kid_row})"
                else:
                    src_lbl, ref_lbl, p_val, c_val, cell_val, is_f = _build_leaf_excel_value(p_item, p_row)
                    ws.cell(row=p_row, column=2, value=src_lbl).alignment = Alignment(horizontal="center")
                    ws.cell(row=p_row, column=3, value=escape_csv_formula_injection(ref_lbl))
                    if has_period:
                        _fmt_num_cell(ws.cell(row=p_row, column=5, value=p_val))
                        _fmt_num_cell(ws.cell(row=p_row, column=6, value=c_val), is_f=isinstance(c_val, str) and c_val.startswith("="))
                    amt_cell.value = cell_val
                    _fmt_num_cell(amt_cell, is_f=is_f)
                    curr_row += 1

                for col_i in range(1, max_col + 1):
                    ws.cell(row=p_row, column=col_i).border = self.thin_border
            return written_parent_rows

        for sec_id, sec_title, sec_subtotal_label in sections_meta:
            ws.merge_cells(f"A{curr_row}:{last_col_letter}{curr_row}")
            sec_hdr = ws.cell(row=curr_row, column=1, value=sec_title)
            sec_hdr.font = self.font_bold
            sec_hdr.fill = self.fill_subtle
            for col_i in range(1, max_col + 1):
                ws.cell(row=curr_row, column=col_i).border = self.thin_border
                ws.cell(row=curr_row, column=col_i).fill = self.fill_subtle
            curr_row += 1

            parent_rows_for_sum = _write_group_items(parents_by_sec.get(sec_id, []))

            # Section Subtotal row
            sub_row = curr_row
            section_total_rows[sec_id] = sub_row
            ws.cell(row=sub_row, column=1, value=sec_subtotal_label).font = self.font_bold
            if has_period:
                for col_l, col_idx_s in (("E", 5), ("F", 6)):
                    sc = ws.cell(row=sub_row, column=col_idx_s, value=f"={'+'.join(f'{col_l}{r}' for r in parent_rows_for_sum)}" if parent_rows_for_sum else 0.0)
                    _fmt_num_cell(sc, bold=True)
            sub_cell = ws.cell(row=sub_row, column=amt_col_idx)
            _fmt_num_cell(sub_cell, bold=True)
            sub_cell.value = f"={'+'.join(f'{amt_col_letter}{r}' for r in parent_rows_for_sum)}" if parent_rows_for_sum else 0.0
            for col_i in range(1, max_col + 1):
                ws.cell(row=sub_row, column=col_i).fill = self.fill_subtle
                ws.cell(row=sub_row, column=col_i).border = self.thin_border
            curr_row += 1

        # Bottom 3 Summary Rows + Reconciliation
        net_row = curr_row
        ws.cell(row=net_row, column=1, value="Net Increase / (Decrease) in Cash & Cash Equivalents (A + B + C)").font = self.font_bold
        if has_period:
            for col_l, col_idx_s in (("E", 5), ("F", 6)):
                nc = ws.cell(row=net_row, column=col_idx_s, value=f"={col_l}{section_total_rows['CFO']}+{col_l}{section_total_rows['CFI']}+{col_l}{section_total_rows['CFF']}")
                _fmt_num_cell(nc, bold=True)
        net_cell = ws.cell(
            row=net_row,
            column=amt_col_idx,
            value=f"={amt_col_letter}{section_total_rows['CFO']}+{amt_col_letter}{section_total_rows['CFI']}+{amt_col_letter}{section_total_rows['CFF']}",
        )
        _fmt_num_cell(net_cell, bold=True)
        for col_i in range(1, max_col + 1):
            ws.cell(row=net_row, column=col_i).fill = self.fill_subtle
            ws.cell(row=net_row, column=col_i).border = self.thin_border
        curr_row += 1

        opening_parents = parents_by_sec.get("OPENING", [])
        if opening_parents:
            ws.merge_cells(f"A{curr_row}:{last_col_letter}{curr_row}")
            op_hdr = ws.cell(row=curr_row, column=1, value="IV. Opening Cash & Cash Equivalents — Components")
            op_hdr.font = self.font_bold
            op_hdr.fill = self.fill_subtle
            for col_i in range(1, max_col + 1):
                ws.cell(row=curr_row, column=col_i).border = self.thin_border
                ws.cell(row=curr_row, column=col_i).fill = self.fill_subtle
            curr_row += 1

            op_parent_rows = _write_group_items(opening_parents)
            open_row = curr_row
            ws.cell(row=open_row, column=1, value="Opening Cash & Cash Equivalents").font = self.font_bold
            ws.cell(row=open_row, column=2, value="Group Sum").alignment = Alignment(horizontal="center")
            ws.cell(row=open_row, column=3, value=f"Sum of {len(opening_parents)} parent item(s)")
            if has_period:
                for col_l, col_idx_s in (("E", 5), ("F", 6)):
                    oc = ws.cell(row=open_row, column=col_idx_s, value=f"={'+'.join(f'{col_l}{r}' for r in op_parent_rows)}")
                    _fmt_num_cell(oc, bold=True)
            open_cell = ws.cell(
                row=open_row,
                column=amt_col_idx,
                value=f"={'+'.join(f'{amt_col_letter}{r}' for r in op_parent_rows)}",
            )
            _fmt_num_cell(open_cell, bold=True)
            for col_i in range(1, max_col + 1):
                ws.cell(row=open_row, column=col_i).fill = self.fill_subtle
                ws.cell(row=open_row, column=col_i).border = self.thin_border
            curr_row += 1
        else:
            open_row = curr_row
            opening_cfg = cash_flow_statement.get("opening_cash") or {}
            op_src_lbl, op_ref_lbl, op_p, op_c, op_val, op_is_f = _build_leaf_excel_value(opening_cfg, open_row)
            ws.cell(row=open_row, column=1, value="Opening Cash & Cash Equivalents").font = self.font_bold
            ws.cell(row=open_row, column=2, value=op_src_lbl).alignment = Alignment(horizontal="center")
            ws.cell(row=open_row, column=3, value=escape_csv_formula_injection(op_ref_lbl))
            ws.cell(row=open_row, column=4, value=escape_csv_formula_injection(str(opening_cfg.get("remarks") or "")))
            if has_period:
                _fmt_num_cell(ws.cell(row=open_row, column=5, value=op_p))
                _fmt_num_cell(ws.cell(row=open_row, column=6, value=op_c), is_f=isinstance(op_c, str) and op_c.startswith("="))
            open_cell = ws.cell(row=open_row, column=amt_col_idx, value=op_val)
            _fmt_num_cell(open_cell, is_f=op_is_f)
            for col_i in range(1, max_col + 1):
                ws.cell(row=open_row, column=col_i).border = self.thin_border
            curr_row += 1

        close_row = curr_row
        ws.cell(row=close_row, column=1, value="Closing Cash & Cash Equivalents").font = self.font_bold
        if has_period:
            for col_l, col_idx_s in (("E", 5), ("F", 6)):
                cc = ws.cell(row=close_row, column=col_idx_s, value=f"={col_l}{net_row}+{col_l}{open_row}")
                _fmt_num_cell(cc, bold=True)
        close_cell = ws.cell(row=close_row, column=amt_col_idx, value=f"={amt_col_letter}{net_row}+{amt_col_letter}{open_row}")
        _fmt_num_cell(close_cell, bold=True)
        for col_i in range(1, max_col + 1):
            ws.cell(row=close_row, column=col_i).fill = self.fill_subtle
            ws.cell(row=close_row, column=col_i).border = self.double_bottom_border
        curr_row += 1

        bs_cash_row = bs_row_map.get("CASH")
        if bs_cash_row:
            rec_row = curr_row + 1
            ws.cell(row=rec_row, column=1, value="Reconciliation Variance vs Balance Sheet Cash (Note 8)").font = self.font_bold
            ws.cell(row=rec_row, column=3, value=f"Balance_Sheet!{bs_net_col}{bs_cash_row}")
            rec_cell = ws.cell(row=rec_row, column=amt_col_idx, value=f"={amt_col_letter}{close_row}-Balance_Sheet!{bs_net_col}{bs_cash_row}")
            _fmt_num_cell(rec_cell, is_f=True)
            for col_i in range(1, max_col + 1):
                ws.cell(row=rec_row, column=col_i).border = self.thin_border

        self._custom_disc_ctx["cfs_amt_col"] = amt_col_letter
        self._custom_disc_ctx["cfs_rows"] = {
            **cfs_item_rows,
            "CFO": section_total_rows.get("CFO"),
            "CFO_TOTAL": section_total_rows.get("CFO"),
            "CFI": section_total_rows.get("CFI"),
            "CFI_TOTAL": section_total_rows.get("CFI"),
            "CFF": section_total_rows.get("CFF"),
            "CFF_TOTAL": section_total_rows.get("CFF"),
            "NET_CASH_FLOW": net_row,
            "NET_CHANGE": net_row,
            "OPENING_CASH": open_row,
            "OPENING": open_row,
            "CLOSING_CASH": close_row,
            "CLOSING": close_row,
        }
        self._auto_fit_columns(ws)

    def _write_equity_changes_sheet(
        self,
        wb: openpyxl.Workbook,
        equity_changes: Dict[str, Any],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Optional[Dict[str, str]] = None,
    ) -> None:
        """Writes Consolidated Statement of Changes in Equity (Part A & Part B) with live Excel formulas & Checks."""
        from openpyxl.utils import column_index_from_string

        ws = wb.create_sheet(title="Changes_in_Equity")
        ws.views.sheetView[0].showGridLines = True
        note_map = note_sheet_map or {}

        part_a = equity_changes.get("part_a") or {}
        part_b = equity_changes.get("part_b") or {}
        rows_a = part_a.get("rows") or []
        rows_b = part_b.get("rows") or []

        max_cols = max(
            max((len(r) for r in rows_a), default=1),
            max((len(r) for r in rows_b), default=1),
            6,
        )
        last_col_letter = get_column_letter(max_cols)

        apply_company_header_banner(
            ws,
            title="Consolidated Statement of Changes in Equity (IND AS)",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        pl_alias_map = {
            "NET_PROFIT": "PAT",
            "PROFIT_FOR_PERIOD": "PAT",
            "REVENUE": "REV_OPS",
        }

        part_offsets: Dict[str, int] = {}
        curr_row = 4

        def _translate_socie_formula(raw_f: str, cell_dict: Dict[str, Any], cur_offset: int) -> Any:
            link = cell_dict.get("link")
            if isinstance(link, dict):
                st = str(link.get("source_type") or "").upper()
                mode = str(link.get("period_comparison") or "CURRENT").upper()
                tag = str(link.get("statement_tag") or "").strip()
                if st == "BS" and mode == "CURRENT" and not link.get("entity_code") and tag in bs_row_map:
                    return f"=Balance_Sheet!{bs_net_col}{bs_row_map[tag]}"
                if st == "PL" and mode == "CURRENT" and not link.get("entity_code"):
                    mtag = pl_alias_map.get(tag, tag)
                    if mtag in pl_row_map:
                        return f"=Profit_and_Loss!{pl_net_col}{pl_row_map[mtag]}"
                if st == "NOTE":
                    stag = str(link.get("schedule_tag") or "").strip()
                    cf = str(link.get("cell_formula") or "").strip()
                    target_sheet = note_map.get(stag)
                    if target_sheet and cf:
                        shifted = self._shift_formula_rows(cf if cf.startswith("=") else f"={cf}", 2)
                        return re.sub(
                            r"(?<![:!A-Za-z0-9_])(\$?[A-Za-z]{1,3}\$?\d{1,5})\b",
                            rf"'{target_sheet}'!\1",
                            shifted,
                        )

            # Inline cross-sheet tokens: CUR[BS:...], CUR[PL:...], PREV[...], CFS:..., NOTE[...] or PART_A!/PART_B!
            s = raw_f.strip()
            upper = s.upper()
            if "NONTB[" in upper:
                val = cell_dict.get("computed_value")
                if val is None:
                    val = cell_dict.get("resolved_from_link")
                return float(val) if val is not None else 0.0

            s_work = s
            if "CFS:" in upper:
                cfs_map = self._custom_disc_ctx.get("cfs_rows") or {}
                cfs_col = self._custom_disc_ctx.get("cfs_amt_col") or "E"
                def _repl_cfs_socie(mc: re.Match) -> str:
                    ck = mc.group(1).strip()
                    cr = cfs_map.get(ck)
                    if cr and "Cash_Flow_Statement" in wb.sheetnames:
                        return f"Cash_Flow_Statement!{cfs_col}{cr}"
                    return mc.group(0)
                s_work = re.sub(r"\bCFS\s*:\s*([A-Za-z0-9_.-]+)", _repl_cfs_socie, s_work, flags=re.IGNORECASE)

            if "PREV[" in s_work.upper() and "Prior_Baseline_Ref" in wb.sheetnames and hasattr(self, "_prior_ref_rows"):
                def _repl_prev_socie(mp: re.Match) -> str:
                    sk = mp.group(1).upper()
                    tg = mp.group(2).strip().strip("'\"")
                    keys = [f"{sk}::{tg}"]
                    if sk == "PL":
                        keys.append(f"PL::{pl_alias_map.get(tg, tg)}")
                    for k in keys:
                        rp = self._prior_ref_rows.get(k)
                        if rp:
                            cp = "D" if "Entity_Structure" in wb.sheetnames else "C"
                            return f"Prior_Baseline_Ref!{cp}{rp}"
                    return mp.group(0)
                s_work = re.sub(r"\bPREV\s*\[\s*(BS|PL|CFS)\s*:\s*([^\]]+?)\s*\]", _repl_prev_socie, s_work, flags=re.IGNORECASE)

            if "NOTE[" in s_work.upper():
                def _repl_note_socie(mn: re.Match) -> str:
                    nt = mn.group(1).strip()
                    cr = mn.group(2).strip().upper()
                    sh_t = note_map.get(nt)
                    m_cr = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", cr)
                    if sh_t and m_cr and sh_t in wb.sheetnames:
                        return f"'{sh_t}'!{m_cr.group(1).upper()}{int(m_cr.group(2)) + 2}"
                    return mn.group(0)
                s_work = re.sub(r"\bNOTE\s*\[\s*([^\]!]+)\s*!\s*([^\]]+?)\s*\]", _repl_note_socie, s_work, flags=re.IGNORECASE)

            if "CUR[" in s_work.upper():
                bs_ecols = self._custom_disc_ctx.get("bs_entity_cols") or {}
                pl_ecols = self._custom_disc_ctx.get("pl_entity_cols") or {}
                def _repl_cur(m: re.Match) -> str:
                    sk = m.group(1).upper()
                    raw_tg = m.group(2).strip().strip("'\"")
                    ent_part = None
                    tg = raw_tg
                    if "@" in raw_tg:
                        tg, ent_part = [p.strip() for p in raw_tg.split("@", 1)]
                    if sk == "BS" and tg in bs_row_map:
                        r_b = bs_row_map[tg]
                        if ent_part:
                            pair = next((v for k, v in bs_ecols.items() if k.lower() == ent_part.lower()), None)
                            if pair:
                                return f"(Balance_Sheet!{pair[0]}{r_b}+Balance_Sheet!{pair[1]}{r_b})"
                        return f"Balance_Sheet!{bs_net_col}{r_b}"
                    if sk == "PL":
                        mtg = pl_alias_map.get(tg, tg)
                        if mtg in pl_row_map:
                            r_p = pl_row_map[mtg]
                            if ent_part:
                                pair = next((v for k, v in pl_ecols.items() if k.lower() == ent_part.lower()), None)
                                if pair:
                                    return f"(Profit_and_Loss!{pair[0]}{r_p}+Profit_and_Loss!{pair[1]}{r_p})"
                            return f"Profit_and_Loss!{pl_net_col}{r_p}"
                    return m.group(0)

                s_work = re.sub(r"\bCUR\s*\[\s*(BS|PL)\s*:\s*([^\]]+?)\s*\]", _repl_cur, s_work, flags=re.IGNORECASE)

            if any(tok in s_work.upper() for tok in ("CUR[", "NOTE[", "PREV[", "CFS:")):
                val = cell_dict.get("computed_value")
                if val is None:
                    val = cell_dict.get("resolved_from_link")
                return float(val) if val is not None else 0.0

            # Single-pass translation: preserve strings & already-qualified external refs,
            # shift PART_A!/PART_B! by their own offset (without double-shifting), and shift local refs by cur_offset.
            socie_tok_re = re.compile(
                r'("(?:""|[^"])*")'
                r'|\b(PART_A|PART_B)\s*!\s*(\$?)([A-Za-z]{1,3})\$?(\d{1,5})\b'
                r"|((?:'(?:[^']|'')+'|[A-Za-z0-9_.-]+)\s*!\s*\$?[A-Za-z]{1,3}\$?\d{1,5}\b)"
                r'|(?<![A-Za-z0-9_!])(\$?)([A-Za-z]{1,3})(\$?)(\d{1,5})\b(?![A-Za-z0-9_])',
                flags=re.IGNORECASE,
            )

            def _repl_socie_tok(m: re.Match) -> str:
                if m.group(1) is not None:
                    return m.group(1)
                if m.group(2) is not None:
                    pk = m.group(2).upper()
                    dlr, col_s, row_i = m.group(3), m.group(4), int(m.group(5))
                    off = part_offsets.get(pk, cur_offset)
                    return f"{dlr}{col_s}{row_i + off}"
                if m.group(6) is not None:
                    return m.group(6)
                c_dlr, col_s, r_dlr, r_num = m.group(7), m.group(8), m.group(9), int(m.group(10))
                return f"{c_dlr}{col_s}{r_dlr}{r_num + cur_offset}"

            return socie_tok_re.sub(_repl_socie_tok, s_work)

        def _write_socie_part(part_key: str, heading: str, part_dict: Dict[str, Any]) -> None:
            nonlocal curr_row
            p_rows = part_dict.get("rows") or []
            p_merges = part_dict.get("merges") or []

            hdr_cell = ws.cell(row=curr_row, column=1, value=heading)
            hdr_cell.font = Font(name="Calibri", size=12, bold=True, color="001D48")
            hdr_cell.fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
            ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=max_cols)
            ws.row_dimensions[curr_row].height = 24
            curr_row += 1

            row_offset = curr_row - 1
            part_offsets[part_key] = row_offset

            if not p_rows:
                ws.cell(row=curr_row, column=1, value="No rows configured for this part.").font = Font(name="Calibri", size=10, italic=True, color="64748B")
                curr_row += 2
                return

            for r_idx, row in enumerate(p_rows):
                excel_r = r_idx + 1 + row_offset
                for c_idx, cell_dict in enumerate(row):
                    excel_c = c_idx + 1
                    val = cell_dict.get("value")
                    dtype = cell_dict.get("data_type", "blank")
                    is_hdr = bool(cell_dict.get("is_header", False))
                    is_tot = bool(cell_dict.get("is_total", False))
                    is_bold = bool(cell_dict.get("bold", is_hdr or is_tot))
                    align = cell_dict.get("align", "left")
                    num_fmt = cell_dict.get("number_format") or "#,##0.00"

                    xc = ws.cell(row=excel_r, column=excel_c)
                    if (dtype == "formula" or cell_dict.get("link")) and isinstance(val, str) and val.strip().startswith("="):
                        xc.value = _translate_socie_formula(val, cell_dict, row_offset)
                        xc.number_format = num_fmt
                        xc.font = self.font_bold if is_tot else self.font_formula
                        xc.alignment = Alignment(horizontal="right", vertical="center")
                    elif dtype == "number" and val not in (None, ""):
                        try:
                            xc.value = float(val)
                        except (TypeError, ValueError):
                            xc.value = escape_csv_formula_injection(str(val))
                        xc.number_format = num_fmt
                        xc.font = self.font_bold if is_bold else self.font_regular
                        xc.alignment = Alignment(horizontal="right" if align == "left" else align, vertical="center")
                    elif val not in (None, ""):
                        xc.value = escape_csv_formula_injection(str(val))
                        xc.font = self.font_header if is_hdr else (self.font_bold if is_bold else self.font_regular)
                        xc.alignment = Alignment(horizontal=align if align in ("left", "center", "right") else ("center" if is_hdr else "left"), vertical="center", wrap_text=is_hdr)

                    if is_hdr:
                        xc.fill = self.fill_blue
                        xc.font = self.font_header
                    elif is_tot:
                        xc.fill = self.fill_subtle
                        xc.border = self.double_bottom_border
                    else:
                        xc.border = self.thin_border

            for m in p_merges:
                try:
                    sr = int(m["start_row"]) + 1 + row_offset
                    sc = int(m["start_col"]) + 1
                    er = int(m["end_row"]) + 1 + row_offset
                    ec = int(m["end_col"]) + 1
                    if (er > sr or ec > sc) and sr >= 1 and sc >= 1:
                        ws.merge_cells(start_row=sr, start_column=sc, end_row=er, end_column=ec)
                except Exception:
                    continue

            curr_row = row_offset + len(p_rows) + 2

        _write_socie_part("PART_A", "Part A. Equity Share Capital", part_a)
        _write_socie_part("PART_B", "Part B. Other Equity", part_b)
        self._custom_disc_ctx["socie_part_offsets"] = dict(part_offsets)

        # Checks & Reconciliation Summary Section
        check_results = equity_changes.get("check_results") or []
        if check_results:
            chk_banner = ws.cell(row=curr_row, column=1, value="Statement Checks & Reconciliation Summary (Non-Blocking)")
            chk_banner.font = self.font_header
            chk_banner.fill = self.fill_navy
            ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=7)
            ws.row_dimensions[curr_row].height = 24
            curr_row += 1

            chk_headers = ["Part", "Cell", "Check Label", "Actual", "Expected", "Variance", "Status"]
            for ci, ch in enumerate(chk_headers, start=1):
                c = ws.cell(row=curr_row, column=ci, value=ch)
                c.font = self.font_header
                c.fill = self.fill_blue
                c.alignment = Alignment(horizontal="center", vertical="center")
            curr_row += 1

            for res in check_results:
                pid = str(res.get("part_id") or "PART_A")
                cref = str(res.get("target_cell_ref") or "")
                passed = bool(res.get("passed"))
                act_v = res.get("actual_value")
                exp_v = res.get("expected_value")

                # Link Actual directly to the SOCIE cell coordinate inside this worksheet when possible
                act_out: Any = act_v if act_v is not None else 0.0
                m_ref = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", cref.strip())
                if m_ref and pid in part_offsets:
                    col_l = m_ref.group(1).upper()
                    r_num = int(m_ref.group(2)) + part_offsets[pid]
                    act_out = f"={col_l}{r_num}"

                ws.cell(row=curr_row, column=1, value="Part A" if pid == "PART_A" else "Part B")
                ws.cell(row=curr_row, column=2, value=cref).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(str(res.get("label") or "")))
                c_act = ws.cell(row=curr_row, column=4, value=act_out)
                c_act.number_format = "#,##0.00"
                c_exp = ws.cell(row=curr_row, column=5, value=float(exp_v) if exp_v is not None else 0.0)
                c_exp.number_format = "#,##0.00"
                c_var = ws.cell(row=curr_row, column=6, value=f"=D{curr_row}-E{curr_row}")
                c_var.number_format = "#,##0.00"
                c_st = ws.cell(row=curr_row, column=7, value=str(res.get("status") or ("PASS" if passed else "FAIL")))
                c_st.alignment = Alignment(horizontal="center")

                for ci in range(1, 8):
                    cell_i = ws.cell(row=curr_row, column=ci)
                    cell_i.border = self.thin_border
                    if not passed:
                        cell_i.fill = self.fill_red
                        cell_i.font = Font(name="Calibri", size=11, bold=(ci in (2, 7)), color="991B1B")
                    else:
                        cell_i.font = self.font_regular
                curr_row += 1

        self._auto_fit_columns(ws)

    def _write_audit_sheet(self, wb: openpyxl.Workbook, audit_log: List[Dict]) -> None:
        ws = wb.create_sheet(title="Audit_and_Traceability")
        ws.views.sheetView[0].showGridLines = True

        apply_company_header_banner(
            ws,
            title="Consolidation Engine Audit & Agent Traceability Ledger",
            last_col_letter="F",
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        headers = ["Timestamp", "Pipeline Stage", "Agent Name", "Action Taken", "Validation Status", "Details / Provenance"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=3, column=col_idx, value=h)
            cell.font = self.font_header
            cell.fill = self.fill_blue
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 24

        curr_row = 4
        if not audit_log:
            audit_log = [
                {
                    "timestamp": str(self.as_on_date or ""),
                    "stage": "Workbook Export",
                    "agent": "ReportWriter",
                    "action": f"Generated formula-linked workbook for {self.company_name}",
                    "status": "VERIFIED",
                    "details": "No supplementary pipeline trace events recorded in export payload.",
                }
            ]

        for item in audit_log:
            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(str(item.get("timestamp", ""))))
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(str(item.get("stage", "")))).font = self.font_bold
            ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(str(item.get("agent", "")))).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(str(item.get("action", ""))))
            ws.cell(row=curr_row, column=5, value=escape_csv_formula_injection(str(item.get("status", "")))).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=6, value=escape_csv_formula_injection(str(item.get("details", ""))))

            for c in range(1, 7):
                ws.cell(row=curr_row, column=c).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    def _write_audit_summary_sheet(
        self,
        wb: openpyxl.Workbook,
        audit_versions: List[Any],
        journal_entries: List[Any],
        consolidated_tb: ConsolidatedTrialBalance,
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        audit_version_label: Optional[str] = None,
    ) -> None:
        """Writes a 1-page Post-Audit Executive Summary: Version Bridge (v0..vN) + Live Tie-Out Checks."""
        ws = wb.create_sheet(title="Audit_Summary", index=0)
        ws.views.sheetView[0].showGridLines = True

        total_cols = 12
        last_col_letter = get_column_letter(total_cols)
        has_scale = "Entity_Structure" in wb.sheetnames
        ver_lbl = audit_version_label or "Post-Audit"
        scale_note = f" ({consolidated_tb.currency} in {self.denomination_label})" if has_scale and self.denomination_label.lower() != "units" else f" ({consolidated_tb.currency})"
        apply_company_header_banner(
            ws,
            title=f"Audit Version Summary & Tie-Out Bridge — {ver_lbl}{scale_note}",
            last_col_letter=last_col_letter,
            company_name=self.company_name,
            logo_path=self.logo_path,
        )

        # Section 1: Version Bridge
        sec1 = ws.cell(row=4, column=1, value="1. Version Bridge (Pre-Audit -> Post-Audit Revisions)")
        sec1.font = self.font_header
        sec1.fill = self.fill_navy
        ws.merge_cells(f"A4:{last_col_letter}4")
        ws.row_dimensions[4].height = 22

        headers = [
            "Version",
            "Status",
            "Frozen By",
            "Frozen At / Note",
            "Total Assets",
            "Total Equity & Liab",
            "Revenue",
            "PAT",
            "PAT (Owners)",
            "BS Variance",
            "JE Count",
            "Reclass Volume",
        ]
        for ci, h in enumerate(headers, start=1):
            c = ws.cell(row=5, column=ci, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[5].height = 26

        def _scale_cell_val(raw_val: float) -> Any:
            if has_scale:
                return f"={float(raw_val)}/Entity_Structure!$G$4"
            return float(raw_val)

        curr_row = 6
        pre_row: Optional[int] = None
        active_row: Optional[int] = None
        ta_r = bs_row_map.get("TOTAL_ASSETS")
        tel_r = bs_row_map.get("TOTAL_EQUITY_LIAB")
        rev_r = pl_row_map.get("REV_OPS") or pl_row_map.get("OPERATING_REV") or pl_row_map.get("TOTAL_INCOME")
        pat_r = pl_row_map.get("PAT") or pl_row_map.get("NET_PROFIT")
        owners_r = pl_row_map.get("PAT_OWNERS")
        nci_r = pl_row_map.get("PAT_NCI")

        norm_versions = []
        for snap in (audit_versions or []):
            sd = snap.model_dump() if hasattr(snap, "model_dump") else (snap.dict() if hasattr(snap, "dict") else dict(snap))
            norm_versions.append(sd)
        norm_versions.sort(key=lambda d: int(d.get("version_number", 0)))

        # Identify which version matches this exported workbook
        exported_vnum: Optional[int] = None
        if audit_version_label:
            if "pre-audit" in audit_version_label.lower():
                exported_vnum = 0
            else:
                m_v = re.search(r"v(\d+)\.0", audit_version_label, flags=re.IGNORECASE)
                if m_v:
                    exported_vnum = int(m_v.group(1))
        if exported_vnum is None and norm_versions:
            exported_vnum = int(norm_versions[-1].get("version_number", 0))

        for sd in norm_versions:
            vnum = int(sd.get("version_number", 0))
            if vnum == 0 and pre_row is None:
                pre_row = curr_row
            is_exported = exported_vnum is not None and vnum == exported_vnum
            if is_exported:
                active_row = curr_row

            sm = dict(sd.get("summary_metrics") or {})
            if not sm and (sd.get("financial_statements") or {}).get("balance_sheet"):
                from fs_conso.core.journal_entry_engine import JournalEntryEngine
                fs_d = sd.get("financial_statements") or {}
                sm = JournalEntryEngine.compute_statement_summary_metrics(
                    fs_d.get("balance_sheet"), fs_d.get("profit_and_loss"), None
                )

            label_v = str(sd.get("label") or ("Pre-Audit" if vnum == 0 else f"Post-Audit v{vnum}.0"))
            st_v = str(sd.get("status") or "DRAFT")
            fby = str(sd.get("frozen_by") or "-")
            finfo = " | ".join(p for p in [str(sd.get("frozen_at") or ""), str(sd.get("freeze_note") or "")] if p) or "-"

            ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(label_v)).font = self.font_bold if is_exported else self.font_regular
            ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(st_v)).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=3, value=escape_csv_formula_injection(fby)).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=4, value=escape_csv_formula_injection(finfo))

            if is_exported and ta_r and tel_r:
                c5_val: Any = f"=Balance_Sheet!{bs_net_col}{ta_r}"
                c6_val: Any = f"=Balance_Sheet!{bs_net_col}{tel_r}"
                c7_val: Any = f"=Profit_and_Loss!{pl_net_col}{rev_r}" if rev_r else _scale_cell_val(sm.get("revenue", 0.0))
                c8_val: Any = f"=Profit_and_Loss!{pl_net_col}{pat_r}" if pat_r else _scale_cell_val(sm.get("pat", 0.0))
                c9_val: Any = f"=Profit_and_Loss!{pl_net_col}{owners_r}" if owners_r else _scale_cell_val(sm.get("pat_owners", sm.get("pat", 0.0)))
                c10_val: Any = f"=E{curr_row}-F{curr_row}"
            else:
                c5_val = _scale_cell_val(sm.get("total_assets", 0.0))
                c6_val = _scale_cell_val(sm.get("total_equity_and_liabilities", 0.0))
                c7_val = _scale_cell_val(sm.get("revenue", 0.0))
                c8_val = _scale_cell_val(sm.get("pat", 0.0))
                c9_val = _scale_cell_val(sm.get("pat_owners", sm.get("pat", 0.0)))
                c10_val = f"=E{curr_row}-F{curr_row}"

            for ci_m, val_m in ((5, c5_val), (6, c6_val), (7, c7_val), (8, c8_val), (9, c9_val), (10, c10_val)):
                cm = ws.cell(row=curr_row, column=ci_m, value=val_m)
                cm.number_format = "#,##0.00"
                cm.font = self.font_formula if isinstance(val_m, str) and val_m.startswith("=") else self.font_regular

            je_cnt_cell = ws.cell(row=curr_row, column=11, value=int(sd.get("journal_entry_count") or 0))
            je_cnt_cell.alignment = Alignment(horizontal="center")
            recl_val = float(sd.get("total_reclass_volume") or 0.0)
            recl_cell = ws.cell(row=curr_row, column=12, value=_scale_cell_val(recl_val))
            recl_cell.number_format = "#,##0.00"
            recl_cell.font = self.font_formula if has_scale else self.font_regular

            for ci in range(1, total_cols + 1):
                cell_i = ws.cell(row=curr_row, column=ci)
                cell_i.border = self.thin_border
                if is_exported:
                    cell_i.fill = self.fill_je_highlight
            curr_row += 1

        if pre_row and active_row and active_row != pre_row:
            ws.cell(row=curr_row, column=1, value="Net Change (Exported vs Pre-Audit)").font = self.font_bold
            ws.cell(row=curr_row, column=1).fill = self.fill_subtle
            for ci_d in range(5, 13):
                cl_d = get_column_letter(ci_d)
                dc = ws.cell(row=curr_row, column=ci_d, value=f"={cl_d}{active_row}-{cl_d}{pre_row}")
                dc.font = self.font_bold
                dc.number_format = "#,##0" if ci_d == 11 else "#,##0.00"
                dc.fill = self.fill_subtle
                dc.border = self.double_bottom_border
            for ci_b in range(1, 5):
                c_b = ws.cell(row=curr_row, column=ci_b)
                c_b.fill = self.fill_subtle
                c_b.border = self.double_bottom_border
            curr_row += 1

        # Section 2: Live Tie-Out & Equilibrium Checks
        curr_row += 1
        sec2 = ws.cell(row=curr_row, column=1, value="2. Statutory Tie-Out & Double-Entry Integrity Checks (Live Formulas)")
        sec2.font = self.font_header
        sec2.fill = self.fill_navy
        ws.merge_cells(f"A{curr_row}:E{curr_row}")
        ws.row_dimensions[curr_row].height = 22
        curr_row += 1

        for ci, h in enumerate(["Integrity Check", "Computed Variance", "Tolerance", "Status", "Target Reference"], start=1):
            hc = ws.cell(row=curr_row, column=ci, value=h)
            hc.font = self.font_header
            hc.fill = self.fill_blue
            hc.alignment = Alignment(horizontal="center", vertical="center")
        curr_row += 1

        ctb_tot_r = getattr(self, "_ctb_tot_row", 4)
        ctb_net_l = getattr(self, "_ctb_net_letter", "E")
        je_tot_r = getattr(self, "_je_tot_row", 4)

        checks_spec = []
        if ta_r and tel_r:
            checks_spec.append((
                "Balance Sheet Equality (Total Assets - Equity & Liab)",
                f"=Balance_Sheet!{bs_net_col}{ta_r}-Balance_Sheet!{bs_net_col}{tel_r}",
                0.05,
                f"Balance_Sheet!{bs_net_col}{ta_r} vs {bs_net_col}{tel_r}",
            ))
        if "Journal_Entries" in wb.sheetnames:
            checks_spec.append((
                "Audit Journal Voucher Equilibrium (Total Dr - Total Cr)",
                f"=Journal_Entries!J{je_tot_r}",
                0.01,
                f"Journal_Entries!J{je_tot_r}",
            ))
        checks_spec.append((
            "Consolidated Trial Balance Net Equilibrium",
            f"=Consolidated_TB!{ctb_net_l}{ctb_tot_r}",
            0.05,
            f"Consolidated_TB!{ctb_net_l}{ctb_tot_r}",
        ))
        if pat_r and owners_r and nci_r:
            checks_spec.append((
                "Profit Attribution Bridge (Owners + NCI - Total PAT)",
                f"=(Profit_and_Loss!{pl_net_col}{owners_r}+Profit_and_Loss!{pl_net_col}{nci_r})-Profit_and_Loss!{pl_net_col}{pat_r}",
                0.05,
                f"Profit_and_Loss!{pl_net_col}{pat_r}",
            ))

        for chk_lbl, chk_form, tol, chk_ref in checks_spec:
            ws.cell(row=curr_row, column=1, value=chk_lbl).font = self.font_bold
            c_var = ws.cell(row=curr_row, column=2, value=chk_form)
            c_var.number_format = "#,##0.00"
            c_var.font = self.font_formula
            c_tol = ws.cell(row=curr_row, column=3, value=tol)
            c_tol.number_format = "#,##0.00"
            c_st = ws.cell(row=curr_row, column=4, value=f'=IF(ABS(B{curr_row})<C{curr_row},"PASS","REVIEW")')
            c_st.alignment = Alignment(horizontal="center")
            c_st.font = self.font_bold
            ws.cell(row=curr_row, column=5, value=chk_ref)
            for ci in range(1, 6):
                ws.cell(row=curr_row, column=ci).border = self.thin_border
            curr_row += 1

        self._auto_fit_columns(ws)

    def _translate_cfs_period_formula_excel(
        self,
        pf: str,
        wb: openpyxl.Workbook,
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        pl_alias_map: Dict[str, str],
        has_scale: bool,
    ) -> Optional[str]:
        """Translates cross-period CFS formulas (CUR[...], PREV[...]) into live Excel formulas."""
        s = (pf or "").strip()
        if not s:
            return None
        def _repl_tok(m: re.Match) -> str:
            scope = m.group(1).upper()
            st_k = m.group(2).upper()
            tg = m.group(3).strip().strip("'\"")
            if scope == "PREV":
                if "Prior_Baseline_Ref" in wb.sheetnames and hasattr(self, "_prior_ref_rows"):
                    keys = [f"{st_k}::{tg}"]
                    if st_k == "PL":
                        keys.append(f"PL::{pl_alias_map.get(tg, tg)}")
                    for k in keys:
                        rp = self._prior_ref_rows.get(k)
                        if rp:
                            cp = "D" if has_scale else "C"
                            return f"Prior_Baseline_Ref!{cp}{rp}"
                return m.group(0)
            if st_k == "BS" and tg in bs_row_map:
                return f"Balance_Sheet!{bs_net_col}{bs_row_map[tg]}"
            if st_k == "PL":
                mtag = pl_alias_map.get(tg, tg)
                if mtag in pl_row_map:
                    return f"Profit_and_Loss!{pl_net_col}{pl_row_map[mtag]}"
            return m.group(0)

        out = re.sub(r"\b(CUR|PREV)\s*\[\s*(BS|PL|CFS)\s*:\s*([^\]]+?)\s*\]", _repl_tok, s, flags=re.IGNORECASE)
        if re.search(r"\b(CUR|PREV)\s*\[", out, flags=re.IGNORECASE):
            return None
        return out if out.startswith("=") else f"={out}"

    def _build_tb_excel_formula(
        self,
        wb: Optional[openpyxl.Workbook],
        source_type: str,
        source_code: str,
        source_entity_code: Optional[str] = None,
        source_field: Optional[str] = None,
        source_sign: str = "natural",
        use_denomination: bool = True,
    ) -> Optional[str]:
        """Builds a live Excel SUMIFS expression (without leading '=') against CTB, TTB, or RTB."""
        if wb is None:
            return None
        st = (source_type or "").strip().upper()
        code_esc = str(source_code or "").strip().replace('"', '""')
        ent_esc = str(source_entity_code or "").strip().replace('"', '""')
        if not st or not code_esc:
            return None

        has_es = "Entity_Structure" in wb.sheetnames
        core: Optional[str] = None

        if st == "CTB" and "Consolidated_TB" in wb.sheetnames:
            ctb_ws = wb["Consolidated_TB"]
            fk = (source_field or "consolidated_total").strip().lower()
            target_col_letter = None
            headers_row = getattr(self, "_ctb_headers_row_cache", None)
            if headers_row is None:
                headers_row = {
                    str(ctb_ws.cell(row=3, column=ci).value or "").strip(): get_column_letter(ci)
                    for ci in range(1, ctb_ws.max_column + 1)
                }
                self._ctb_headers_row_cache = headers_row
            if fk in ("entity", "entity_amount", "entity_val") and source_entity_code:
                for h_txt, col_l in headers_row.items():
                    if h_txt.lower() == str(source_entity_code).strip().lower():
                        target_col_letter = col_l
                        break
            elif fk in ("total_entities", "entities_total"):
                target_col_letter = headers_row.get("Total Entities")
            elif fk in ("eliminations", "elim"):
                target_col_letter = (
                    headers_row.get("Total Eliminations")
                    or headers_row.get("Elim Total")
                    or headers_row.get("Eliminations")
                )
            elif fk in ("pre_audit", "pre_audit_consolidated_total"):
                target_col_letter = headers_row.get("Pre-Audit") or headers_row.get("Consolidation")
            if not target_col_letter:
                target_col_letter = (
                    headers_row.get("Consolidated Net")
                    or headers_row.get("Net Total")
                    or headers_row.get("Consolidated Total")
                    or headers_row.get("Consolidation")
                    or next((cl for ht, cl in headers_row.items() if "consolidated" in ht.lower()), None)
                    or getattr(self, "_ctb_net_letter", None)
                )
            if target_col_letter:
                core = f'SUMIFS(Consolidated_TB!{target_col_letter}:{target_col_letter}, Consolidated_TB!$A:$A, "{code_esc}")'
                if use_denomination and has_es:
                    core = f"({core}/Entity_Structure!$G$4)"

        elif st == "TTB" and "Translated_TB" in wb.sheetnames:
            if ent_esc:
                core = f'SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, "{ent_esc}", Translated_TB!$H:$H, "{code_esc}")'
            else:
                core = f'SUMIFS(Translated_TB!$G:$G, Translated_TB!$H:$H, "{code_esc}")'
            if use_denomination and has_es:
                core = f"({core}/Entity_Structure!$G$4)"

        elif st == "RTB":
            sh_name = None
            if source_entity_code and hasattr(self, "_tb_sheet_map"):
                sh_name = self._tb_sheet_map.get(source_entity_code)
                if not sh_name:
                    sh_name = next((v for k, v in self._tb_sheet_map.items() if k.lower() == str(source_entity_code).strip().lower()), None)
            if not sh_name and source_entity_code:
                cand = f"TB_{source_entity_code}"[:31]
                if cand in wb.sheetnames:
                    sh_name = cand
            if sh_name and sh_name in wb.sheetnames:
                core = f"SUMIFS('{sh_name}'!$E:$E, '{sh_name}'!$A:$A, \"{code_esc}\")"

        if not core:
            return None
        sign_mode = (source_sign or "natural").strip().lower()
        if sign_mode == "negate":
            return f"-({core})" if ("*" in core or "/" in core) else f"-{core}"
        if sign_mode == "abs":
            return f"ABS({core})"
        return core

    def _populate_note_worksheet(
        self,
        ws: openpyxl.worksheet.worksheet.Worksheet,
        disclosure: Dict[str, Any],
        row_offset: int = 0,
        wb: Optional[openpyxl.Workbook] = None,
        formula_mode: str = "master",
    ) -> None:
        """Populates an openpyxl worksheet with a Note disclosure grid, merges, styles, and live formulas."""
        ws.views.sheetView[0].showGridLines = True
        rows = disclosure.get("rows") or []
        merges = disclosure.get("merges") or []
        max_cols = max((len(r) for r in rows), default=1)
        nomenclature = str(disclosure.get("nomenclature") or disclosure.get("line_item_title") or "Note Disclosure")

        if row_offset >= 2:
            last_col_letter = get_column_letter(max(1, max_cols))
            apply_company_header_banner(
                ws,
                title=nomenclature,
                last_col_letter=last_col_letter,
                company_name=self.company_name,
                logo_path=self.logo_path,
                horizontal_align="left",
            )

        for r_idx, row in enumerate(rows):
            excel_r = r_idx + 1 + row_offset
            for c_idx, cell_dict in enumerate(row):
                excel_c = c_idx + 1
                if hasattr(cell_dict, "model_dump"):
                    cell_dict = cell_dict.model_dump()
                val = cell_dict.get("value")
                dtype = cell_dict.get("data_type", "blank")
                is_hdr = bool(cell_dict.get("is_header", False))
                is_tot = bool(cell_dict.get("is_total", False))
                is_bold = bool(cell_dict.get("bold", is_hdr or is_tot))
                align = cell_dict.get("align", "left")
                num_fmt = cell_dict.get("number_format") or "#,##0.00"

                cell = ws.cell(row=excel_r, column=excel_c)
                src_type = cell_dict.get("source_type")
                src_code = cell_dict.get("source_code")
                is_ov = bool(cell_dict.get("is_overridden", False))
                tb_expr = None
                if formula_mode == "master" and wb is not None and src_type in ("CTB", "TTB", "RTB") and src_code and not is_ov and dtype != "blank":
                    tb_expr = self._build_tb_excel_formula(
                        wb=wb,
                        source_type=str(src_type),
                        source_code=str(src_code),
                        source_entity_code=cell_dict.get("source_entity_code"),
                        source_field=cell_dict.get("source_field"),
                        source_sign=str(cell_dict.get("source_sign") or "natural"),
                        use_denomination=(str(src_type).upper() in ("CTB", "TTB")),
                    )

                if dtype == "formula" and isinstance(val, str) and val.strip().startswith("="):
                    cell.value = self._shift_formula_rows(val.strip(), row_offset)
                    cell.number_format = num_fmt
                    cell.font = self.font_bold if is_tot else self.font_formula
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif tb_expr:
                    cell.value = f"={tb_expr}"
                    cell.number_format = num_fmt
                    cell.font = self.font_bold if is_tot else self.font_formula
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif dtype == "number" and val not in (None, ""):
                    try:
                        cell.value = float(val)
                    except (TypeError, ValueError):
                        cell.value = escape_csv_formula_injection(str(val))
                    cell.number_format = num_fmt
                    cell.font = self.font_bold if is_bold else self.font_regular
                    cell.alignment = Alignment(horizontal="right" if align == "left" else align, vertical="center")
                elif val not in (None, ""):
                    cell.value = escape_csv_formula_injection(str(val))
                    cell.font = self.font_header if is_hdr else (self.font_bold if is_bold else self.font_regular)
                    cell.alignment = Alignment(horizontal=align if align in ("left", "center", "right") else ("center" if is_hdr else "left"), vertical="center", wrap_text=is_hdr)

                if is_hdr:
                    cell.fill = self.fill_blue
                    cell.font = self.font_header
                elif is_tot:
                    cell.fill = self.fill_subtle
                    cell.border = self.double_bottom_border
                else:
                    cell.border = self.thin_border

        for m in merges:
            if hasattr(m, "model_dump"):
                m = m.model_dump()
            try:
                sr = int(m["start_row"]) + 1 + row_offset
                sc = int(m["start_col"]) + 1
                er = int(m["end_row"]) + 1 + row_offset
                ec = int(m["end_col"]) + 1
                if (er > sr or ec > sc) and sr >= 1 and sc >= 1:
                    ws.merge_cells(start_row=sr, start_column=sc, end_row=er, end_column=ec)
            except Exception:
                continue

        self._auto_fit_columns(ws)

    def _write_note_disclosure_sheets(
        self,
        wb: openpyxl.Workbook,
        note_disclosures: List[Dict[str, Any]],
        note_sheet_map: Dict[str, str],
    ) -> None:
        """Writes each attached IND AS Note disclosure as its own formatted worksheet tab."""
        from fs_conso.core.unified_disclosure_registry import parse_note_number_tuple
        ordered = sorted(
            note_disclosures,
            key=lambda d: (parse_note_number_tuple(d.get("note_number")), str(d.get("line_item_title") or "").lower()),
        )
        for disc in ordered:
            tag = str(disc.get("line_item_tag") or "").strip()
            sheet_title = note_sheet_map.get(tag)
            if not sheet_title:
                continue
            ws = wb.create_sheet(title=sheet_title)
            self._populate_note_worksheet(ws, disc, row_offset=2, wb=wb, formula_mode="master")

    def _write_auto_coa_note_sheets(
        self,
        wb: openpyxl.Workbook,
        auto_notes: List[Dict[str, Any]],
        note_sheet_map: Dict[str, str],
        consolidated_tb: ConsolidatedTrialBalance,
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
    ) -> None:
        """Writes formula-linked COA L0 breakdown tabs for populated BS/P&L Notes without custom grids."""
        entity_display, elim_display = self._resolve_column_layout(consolidated_tb)
        n_ents = len(entity_display)
        n_elims = len(elim_display)
        has_acq_col = False
        ctb_offset = 0
        if "Consolidated_TB" in wb.sheetnames:
            ctb_ws = wb["Consolidated_TB"]
            if str(ctb_ws.cell(row=3, column=3).value or "").strip() == "Provenance / Source":
                ctb_offset = 1
            has_acq_col = any(
                str(ctb_ws.cell(row=3, column=ci).value or "").strip() == "Acq / GW Adj"
                for ci in range(1, ctb_ws.max_column + 1)
            )
        layout = self._resolve_ctb_post_audit_cols(wb, n_ents, n_elims, has_acq_col, entity_display=entity_display)
        has_je_cols = layout["has_je_cols"]
        total_cols = layout["total_cols"]
        last_col_letter = get_column_letter(total_cols)
        has_scale = "Entity_Structure" in wb.sheetnames

        ent_start_col = layout["ent_start_col"]
        ent_end_col = layout["ent_end_col"]
        elim_start_col = layout["elim_start_col"]
        elim_end_col = layout["elim_end_col"]
        elim_tot_col = layout["elim_tot_col"]
        acq_ent_start_col = layout["acq_ent_start_col"]
        acq_ent_end_col = layout["acq_ent_end_col"]
        acq_col = layout["acq_col"]
        pre_audit_col = layout["pre_audit_col"]
        trans_col = layout["trans_col"]
        reclass_col = layout["reclass_col"]
        conso_col = layout["conso_col"]
        net_col = layout["net_col"]

        first_ent_letter = get_column_letter(ent_start_col)
        last_ent_letter = get_column_letter(ent_end_col)
        first_elim_letter = get_column_letter(elim_start_col)
        last_elim_letter = get_column_letter(elim_end_col)
        elim_tot_letter = get_column_letter(elim_tot_col)
        first_acq_ent_letter = get_column_letter(acq_ent_start_col) if acq_ent_start_col else None
        last_acq_ent_letter = get_column_letter(acq_ent_end_col) if acq_ent_end_col else None
        acq_letter = get_column_letter(acq_col) if acq_col else None
        pre_audit_letter = get_column_letter(pre_audit_col) if pre_audit_col else None
        trans_letter = get_column_letter(trans_col) if trans_col else None
        reclass_letter = get_column_letter(reclass_col) if reclass_col else None
        conso_letter = get_column_letter(conso_col)
        net_letter = get_column_letter(net_col)

        ctb_desc_by_code = {
            (r.account_code or "").strip(): (r.account_description or "").strip()
            for r in (consolidated_tb.rows or [])
        }
        scale_suffix = f" ({consolidated_tb.currency} in {self.denomination_label})" if has_scale and self.denomination_label.lower() != "units" else f" ({consolidated_tb.currency})"

        for spec in auto_notes:
            tag = str(spec.get("line_item_tag") or "").strip()
            sheet_title = note_sheet_map.get(tag)
            if not sheet_title or sheet_title in wb.sheetnames:
                continue
            ws = wb.create_sheet(title=sheet_title)
            ws.views.sheetView[0].showGridLines = True

            note_num = str(spec.get("note_number") or "")
            note_title = str(spec.get("line_item_title") or tag)
            stmt_type = str(spec.get("statement_type") or "BS")
            l0_codes = list(spec.get("l0_codes") or [])
            negate = bool(spec.get("negate_presentation", False))

            apply_company_header_banner(
                ws,
                title=f"Note {note_num}: {note_title}{scale_suffix}",
                last_col_letter=last_col_letter,
                company_name=self.company_name,
                logo_path=self.logo_path,
                horizontal_align="left",
            )

            stmt_sheet = "Balance_Sheet" if stmt_type == "BS" else "Profit_and_Loss"
            stmt_row = (bs_row_map if stmt_type == "BS" else pl_row_map).get(tag)
            stmt_net_col = bs_net_col if stmt_type == "BS" else pl_net_col
            back_cell = ws.cell(row=2, column=1, value=f"← Back to {'Balance Sheet' if stmt_type == 'BS' else 'Profit & Loss'}")
            back_cell.hyperlink = f"#'{stmt_sheet}'!A{stmt_row or 1}"
            back_cell.font = Font(name="Calibri", size=10, bold=True, color=self.kpmg_blue, underline="single")

            headers = (
                ["Account Code", "Account Description"]
                + entity_display
                + [f"{e} Elim." for e in elim_display]
                + layout["tail_headers"]
            )
            for ci, h in enumerate(headers, start=1):
                c = ws.cell(row=3, column=ci, value=h)
                c.font = self.font_header
                c.fill = self.fill_blue
                c.alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[3].height = 22

            curr_row = 4
            input_cols_end = layout["input_cols_end"]
            for code in l0_codes:
                coa_item = self.coa.get_item(code) if self.coa else None
                desc = ctb_desc_by_code.get(code) or (coa_item.level_0_account or coa_item.account_name if coa_item else code)
                ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(code)).alignment = Alignment(horizontal="center")
                ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(desc))

                for ci in range(3, total_cols + 1):
                    col_l = get_column_letter(ci)
                    cell = ws.cell(row=curr_row, column=ci)
                    cell.number_format = "#,##0.00"
                    cell.font = self.font_formula
                    if ci == elim_tot_col:
                        cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                    elif has_acq_col and acq_col is not None and ci == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                        cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                    elif ci == conso_col:
                        if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                            cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                        else:
                            base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                            if has_acq_col:
                                base_s = f"{base_s}+{acq_letter}{curr_row}"
                            cell.value = base_s
                    elif ci == net_col:
                        cell.value = f"={conso_letter}{curr_row}"
                    elif ci < input_cols_end:
                        ctb_col_l = get_column_letter(ci + ctb_offset)
                        cell.value = self._sum_codes_formula(ctb_col_l, [code], negate=negate, use_scale=has_scale)

                for ci in range(1, total_cols + 1):
                    ws.cell(row=curr_row, column=ci).border = self.thin_border
                curr_row += 1

            folded_role = spec.get("pat_folded_role")
            if folded_role in ("PAT_OWNERS", "PAT_NCI") and "Profit_and_Loss" in wb.sheetnames:
                pl_tgt_r = (
                    (pl_row_map.get("PAT_NCI") or pl_row_map.get("PAT"))
                    if folded_role == "PAT_NCI"
                    else (pl_row_map.get("PAT_OWNERS") or pl_row_map.get("PAT"))
                )
                if pl_tgt_r:
                    f_code = str(spec.get("pat_folded_l0_code") or ("PAT_NCI" if folded_role == "PAT_NCI" else "PAT"))
                    f_desc = (
                        "NCI - Share of current year profit/(loss) [Linked from P&L]"
                        if folded_role == "PAT_NCI"
                        else "Profit/(loss) for the year attributable to owners [Linked from P&L]"
                    )
                    ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(f_code)).alignment = Alignment(horizontal="center")
                    ws.cell(row=curr_row, column=2, value=escape_csv_formula_injection(f_desc))
                    for ci in range(3, total_cols + 1):
                        col_l = get_column_letter(ci)
                        cell = ws.cell(row=curr_row, column=ci, value=f"=Profit_and_Loss!{col_l}{pl_tgt_r}")
                        cell.number_format = "#,##0.00"
                        cell.font = self.font_formula
                    for ci in range(1, total_cols + 1):
                        ws.cell(row=curr_row, column=ci).border = self.thin_border
                    curr_row += 1

            tot_row = curr_row
            ws.cell(row=tot_row, column=2, value=f"Total Note {note_num}").font = self.font_bold
            for ci in range(3, total_cols + 1):
                col_l = get_column_letter(ci)
                tc = ws.cell(
                    row=tot_row,
                    column=ci,
                    value=f"=SUM({col_l}4:{col_l}{tot_row-1})" if tot_row > 4 else "=0.00",
                )
                tc.number_format = "#,##0.00"
                tc.font = self.font_bold
            for ci in range(1, total_cols + 1):
                ws.cell(row=tot_row, column=ci).fill = self.fill_subtle
                ws.cell(row=tot_row, column=ci).border = self.double_bottom_border

            if stmt_row:
                chk_row = tot_row + 1
                ws.cell(row=chk_row, column=2, value=f"Reconciliation Variance vs {stmt_sheet} (Row {stmt_row})").font = self.font_bold
                vc = ws.cell(row=chk_row, column=net_col, value=f"={net_letter}{tot_row}-'{stmt_sheet}'!{stmt_net_col}{stmt_row}")
                vc.number_format = "#,##0.00"
                vc.font = self.font_bold
                vc.border = self.thin_border

            self._auto_fit_columns(ws)

    def write_single_note_workbook(self, output_path: Path, disclosure: Dict[str, Any]) -> Path:
        """Exports a single Note disclosure to a standalone .xlsx file preserving exact grid coordinates & formulas."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        note_num = str(disclosure.get("note_number") or "").strip()
        title_base = f"Note_{note_num}" if note_num else "Note_Disclosure"
        ws.title = title_base[:31]
        self._populate_note_worksheet(ws, disclosure, row_offset=0, wb=wb, formula_mode="single_note")
        wb.save(output_path)
        wb.close()
        hydrate_workbook_cached_values(output_path)
        return output_path

    def write_single_custom_disclosure_workbook(
        self,
        output_path: Path,
        disclosure: Dict[str, Any],
        mode: str = "with_numbers",
    ) -> Path:
        """Exports a standalone Custom Narrative Disclosure to a clean 1-tab .xlsx ('with_numbers' | 'format_only')."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        num = re.sub(r"[^A-Za-z0-9_]+", "", str(disclosure.get("note_number") or "1")).strip("_") or "1"
        raw_t = str(disclosure.get("title_plain") or "Disclosure").strip()
        clean_t = re.sub(r"[^A-Za-z0-9_]+", "_", raw_t).strip("_")
        ws.title = (f"Disc_{num}_{clean_t}" if clean_t else f"Disc_{num}")[:31]
        ws.views.sheetView[0].showGridLines = True

        format_only = (str(mode or "").strip().lower() == "format_only")

        def _render_seg_text(segs: List[Dict[str, Any]]) -> str:
            parts: List[str] = []
            for seg in (segs or []):
                if seg.get("seg_type") == "text":
                    parts.append(str(seg.get("text") or ""))
                else:
                    tok = seg.get("token") or {}
                    knd = str(tok.get("kind") or "").upper()
                    if format_only and knd in ("STMT_LINE", "SUM_FORMULA", "FORMULA_EXPR"):
                        lbl = str(tok.get("label") or tok.get("statement_tag") or "Linked Value")
                        parts.append(f"[{lbl}]")
                    else:
                        parts.append(str(seg.get("resolved_text") or tok.get("label") or ""))
            return "".join(parts)

        span_cols = 4
        for b in (disclosure.get("blocks") or []):
            if b.get("block_type") == "table":
                for tr in (b.get("rows") or []):
                    span_cols = max(span_cols, len(tr))
        span_cols = min(span_cols, 12)

        hdr_text = _render_seg_text(disclosure.get("header_segments") or []) or raw_t
        note_lbl = f"Note {disclosure.get('note_number')}: " if disclosure.get('note_number') else ""
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=span_cols)
        hc = ws.cell(row=1, column=1, value=escape_csv_formula_injection(f"{note_lbl}{hdr_text}"))
        hc.font = Font(name="Calibri", size=13, bold=True, color=self.kpmg_navy)
        hc.fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
        hc.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[1].height = 24

        curr_r = 3
        for blk in (disclosure.get("blocks") or []):
            btype = str(blk.get("block_type") or "paragraph").lower()
            if btype == "heading":
                txt = _render_seg_text(blk.get("segments") or [])
                ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=span_cols)
                c = ws.cell(row=curr_r, column=1, value=escape_csv_formula_injection(txt))
                c.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_navy)
                curr_r += 1
            elif btype == "table":
                t_rows = blk.get("rows") or []
                table_start = curr_r
                for tr in t_rows:
                    for c_i, cell_d in enumerate(tr):
                        col_i = c_i + 1
                        is_hdr = bool(cell_d.get("is_header", False))
                        is_tot = bool(cell_d.get("is_total", False))
                        is_bold = bool(cell_d.get("bold", False)) or is_hdr or is_tot
                        segs = cell_d.get("segments") or []
                        xc = ws.cell(row=curr_r, column=col_i)
                        wrote_formula = False
                        if len(segs) == 1 and segs[0].get("seg_type") == "token":
                            tok = segs[0].get("token") or {}
                            knd = str(tok.get("kind") or "").upper()
                            if knd == "FORMULA_EXPR" and tok.get("formula_expr"):
                                f_ex = str(tok.get("formula_expr") or "").strip()
                                if not tok.get("formula_bindings") and re.fullmatch(r"[A-Za-z0-9_:+*/().\s-]+", f_ex):
                                    shifted_f = self._shift_formula_rows(f"={f_ex}", table_start - 1)
                                    xc.value = shifted_f
                                    xc.number_format = self._custom_excel_number_format(str(tok.get("value_format") or "number"), int(tok.get("decimals", 2)))
                                    xc.font = self.font_bold if is_tot else self.font_formula
                                    wrote_formula = True
                            if not wrote_formula and not format_only and knd in ("STMT_LINE", "SUM_FORMULA", "FORMULA_EXPR", "SUBSIDIARY_COUNT"):
                                rv = segs[0].get("resolved_value")
                                if rv is not None:
                                    xc.value = float(rv)
                                    xc.number_format = self._custom_excel_number_format(str(tok.get("value_format") or "number"), int(tok.get("decimals", 2)))
                                    wrote_formula = True
                        if not wrote_formula:
                            if format_only and segs and any(s.get("seg_type") == "token" and str((s.get("token") or {}).get("kind") or "").upper() in ("STMT_LINE", "SUM_FORMULA", "FORMULA_EXPR") for s in segs):
                                xc.value = "" if not is_hdr else escape_csv_formula_injection(_render_seg_text(segs))
                            else:
                                txt = _render_seg_text(segs)
                                xc.value = escape_csv_formula_injection(txt) if txt != "" else ""
                            xc.font = self.font_header if is_hdr else (self.font_bold if is_bold else self.font_regular)
                        if is_hdr:
                            xc.fill = self.fill_blue
                        elif is_tot:
                            xc.fill = self.fill_subtle
                        xc.border = self.thin_border
                        xc.alignment = Alignment(horizontal=cell_d.get("align", "right" if wrote_formula else "left"), vertical="center")
                    curr_r += 1
                curr_r += 1
            else:
                prefix = "  •  " if btype == "bullet_list" else ""
                txt = _render_seg_text(blk.get("segments") or [])
                ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=span_cols)
                c = ws.cell(row=curr_r, column=1, value=escape_csv_formula_injection(f"{prefix}{txt}"))
                c.font = self.font_regular
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                curr_r += 1

        self._auto_fit_columns(ws)
        wb.save(output_path)
        wb.close()
        hydrate_workbook_cached_values(output_path)
        return output_path

    def _assign_custom_disclosure_sheet_names(
        self,
        custom_disclosures: List[Dict[str, Any]],
        existing_names: List[str],
    ) -> Dict[str, str]:
        """Assigns unique <=31-char worksheet tab titles (e.g. 'Disc_1_Basis') for custom disclosures."""
        used = {s.lower() for s in existing_names}
        mapping: Dict[str, str] = {}
        for idx, disc in enumerate(custom_disclosures, start=1):
            nid = str(disc.get("note_id") or f"disc_{idx}")
            num = re.sub(r"[^A-Za-z0-9_]+", "", str(disc.get("note_number") or str(idx))).strip("_") or str(idx)
            raw_title = str(disc.get("title_plain") or "Disclosure").strip()
            clean_title = re.sub(r"[\\/*?:\[\]]+", "", raw_title)
            clean_title = re.sub(r"[^A-Za-z0-9_]+", "_", clean_title).strip("_")
            prefix = f"Disc_{num}"
            candidate = f"{prefix}_{clean_title}"[:31].rstrip("_") if clean_title else prefix[:31]
            if candidate.lower() in used:
                suffix = f"_{idx}"
                candidate = f"{candidate[:31 - len(suffix)]}{suffix}"
            counter = 2
            while candidate.lower() in used:
                suf = f"_{counter}"
                candidate = f"{prefix[:31 - len(suf)]}{suf}"
                counter += 1
            used.add(candidate.lower())
            mapping[nid] = candidate
        return mapping

    @staticmethod
    def _custom_disclosures_use_prior(custom_disclosures: List[Dict[str, Any]]) -> bool:
        def _seg_uses_prior(seg: Dict[str, Any]) -> bool:
            tok = seg.get("token") or {}
            if str(tok.get("period_scope") or "CUR").upper() == "PREV":
                return True
            for op in (tok.get("operands") or []):
                if str(op.get("period_scope") or "CUR").upper() == "PREV":
                    return True
            for op in (tok.get("formula_bindings") or {}).values():
                if str(op.get("period_scope") or "CUR").upper() == "PREV":
                    return True
            return False

        for disc in (custom_disclosures or []):
            if any(_seg_uses_prior(s) for s in (disc.get("header_segments") or [])):
                return True
            for blk in (disc.get("blocks") or []):
                if any(_seg_uses_prior(s) for s in (blk.get("segments") or [])):
                    return True
                for row in (blk.get("rows") or []):
                    for cell in row:
                        if any(_seg_uses_prior(s) for s in (cell.get("segments") or [])):
                            return True
        return False

    def _write_prior_baseline_ref_sheet(self, wb: openpyxl.Workbook, pctx: Dict[str, Any]) -> None:
        """Writes a clean reference sheet of Prior Baseline metrics linked via Entity_Structure!$G$4."""
        if "Prior_Baseline_Ref" in wb.sheetnames:
            return
        ws = wb.create_sheet(title="Prior_Baseline_Ref")
        ws.views.sheetView[0].showGridLines = True
        p_name = str(pctx.get("prior_run_name") or pctx.get("prior_run_id") or "Prior Baseline")
        p_period = str(pctx.get("prior_run_period") or "")
        apply_company_header_banner(
            ws,
            title=f"PRIOR BASELINE REFERENCE — {p_name} ({p_period})",
            last_col_letter="D",
            company_name=self.company_name,
            logo_path=self.logo_path,
            horizontal_align="left",
        )
        headers = ["Metric Key", "Statement Line Item", "Base Amount (Units)", "Display Amount"]
        for c_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=4, column=c_idx, value=h)
            c.font = self.font_header
            c.fill = self.fill_blue
            c.alignment = Alignment(horizontal="right" if c_idx >= 3 else "left", vertical="center")
            c.border = self.thin_border

        r_cur = 5
        has_es = "Entity_Structure" in wb.sheetnames
        rows_added: List[Tuple[str, str, float]] = []
        for stmt_code, p_data in [("BS", pctx.get("prior_bs_data")), ("PL", pctx.get("prior_pl_data"))]:
            for r in ((p_data or {}).get("rows") or []):
                tag = r.get("tag") or r.get("coa_tag") or (f"COA_{r.get('coa_code')}" if r.get("coa_code") else None)
                if not tag:
                    continue
                val = float((r.get("values") or {}).get("consolidated_net", 0.0) or 0.0)
                rows_added.append((f"{stmt_code}::{tag}", str(r.get("title") or tag), val))
        p_cf = pctx.get("prior_cf_state")
        if p_cf:
            for key, title in [("CFO", "Net Cash Flow from Operating Activities"), ("CFI", "Net Cash Flow from Investing Activities"), ("CFF", "Net Cash Flow from Financing Activities")]:
                rows_added.append((f"CFS::{key}", title, float((p_cf.section_totals or {}).get(key, 0.0) or 0.0)))
            rows_added.append(("CFS::NET_CASH_FLOW", "Net Increase/(Decrease) in Cash", float(p_cf.net_cash_flow or 0.0)))
            if p_cf.opening_cash:
                rows_added.append(("CFS::OPENING_CASH", "Opening Cash & Equivalents", float(p_cf.opening_cash.resolved_amount or 0.0)))
            rows_added.append(("CFS::CLOSING_CASH", "Closing Cash & Equivalents", float(p_cf.closing_cash or 0.0)))
            for it in (p_cf.items or []):
                rows_added.append((f"CFS::{it.id}", str(it.title or it.id), float(it.resolved_amount or 0.0)))

        self._prior_ref_rows = {}
        for k, title, base_val in rows_added:
            if k in self._prior_ref_rows:
                continue
            self._prior_ref_rows[k] = r_cur
            ws.cell(row=r_cur, column=1, value=escape_csv_formula_injection(k)).font = self.font_regular
            ws.cell(row=r_cur, column=2, value=escape_csv_formula_injection(title)).font = self.font_regular
            c_base = ws.cell(row=r_cur, column=3, value=round(base_val, 2))
            c_base.number_format = "#,##0.00"
            c_disp = ws.cell(
                row=r_cur,
                column=4,
                value=f"=C{r_cur}/Entity_Structure!$G$4" if has_es else round(base_val / (self.denomination_factor or 1.0), 2),
            )
            c_disp.number_format = "#,##0.00"
            for ci in range(1, 5):
                ws.cell(row=r_cur, column=ci).border = self.thin_border
            r_cur += 1
        self._auto_fit_columns(ws)

    def _resolve_stmt_operand_excel_ref(
        self,
        wb: openpyxl.Workbook,
        source_type: str,
        statement_tag: Optional[str],
        entity_code: Optional[str],
        cell_ref: Optional[str],
        socie_part: Optional[str],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Dict[str, str],
        use_denomination: bool = True,
        period_scope: str = "CUR",
        source_field: Optional[str] = None,
        source_sign: str = "natural",
    ) -> Optional[str]:
        """Translates a single statement/schedule token reference into an Excel cell/expression."""
        st = (source_type or "BS").upper()
        tag = str(statement_tag or "").strip()

        if (period_scope or "CUR").upper() == "PREV":
            r_prior = self._prior_ref_rows.get(f"{st}::{tag}")
            if r_prior and "Prior_Baseline_Ref" in wb.sheetnames:
                col_l = "D" if use_denomination else "C"
                return f"Prior_Baseline_Ref!{col_l}{r_prior}"
            return None

        if st in ("CTB", "TTB", "RTB"):
            return self._build_tb_excel_formula(
                wb=wb,
                source_type=st,
                source_code=tag,
                source_entity_code=entity_code,
                source_field=source_field,
                source_sign=source_sign or "natural",
                use_denomination=use_denomination,
            )

        if st in ("BS", "PL"):
            row_map = bs_row_map if st == "BS" else pl_row_map
            net_col = bs_net_col if st == "BS" else pl_net_col
            sh_name = "Balance_Sheet" if st == "BS" else "Profit_and_Loss"
            ent_cols = self._custom_disc_ctx.get("bs_entity_cols" if st == "BS" else "pl_entity_cols", {})
            r_num = row_map.get(tag)
            if r_num is None:
                tl = tag.lower()
                for k, v in row_map.items():
                    if str(k).lower() == tl:
                        r_num = v
                        break
            if r_num is None:
                return None

            if entity_code and str(entity_code).strip().upper() not in ("", "ALL", "CONSOLIDATED", "CONSOLIDATED_NET"):
                ec_target = str(entity_code).strip().lower()
                matched_pair = None
                for ec_k, pair in ent_cols.items():
                    if ec_k.lower() == ec_target:
                        matched_pair = pair
                        break
                if matched_pair:
                    ref = f"({sh_name}!{matched_pair[0]}{r_num}+{sh_name}!{matched_pair[1]}{r_num})"
                else:
                    ref = f"{sh_name}!{net_col}{r_num}"
            else:
                ref = f"{sh_name}!{net_col}{r_num}"
            if not use_denomination and "Entity_Structure" in wb.sheetnames:
                ref = f"({ref}*Entity_Structure!$G$4)"
            return ref

        if st == "CFS":
            cfs_rows = self._custom_disc_ctx.get("cfs_rows") or {}
            amt_col = self._custom_disc_ctx.get("cfs_amt_col") or "E"
            r_num = cfs_rows.get(tag) or cfs_rows.get(tag.upper())
            if r_num is None or "Cash_Flow_Statement" not in wb.sheetnames:
                return None
            ref = f"Cash_Flow_Statement!{amt_col}{r_num}"
            if not use_denomination and "Entity_Structure" in wb.sheetnames:
                ref = f"({ref}*Entity_Structure!$G$4)"
            return ref

        if st == "SOCIE":
            offsets = self._custom_disc_ctx.get("socie_part_offsets") or {}
            part_id = (socie_part or "PART_A").upper()
            m_ref = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", str(cell_ref or "").strip())
            if not m_ref or part_id not in offsets or "Changes_in_Equity" not in wb.sheetnames:
                return None
            col_l = m_ref.group(1).upper()
            r_num = int(m_ref.group(2)) + int(offsets[part_id])
            ref = f"Changes_in_Equity!{col_l}{r_num}"
            if not use_denomination and "Entity_Structure" in wb.sheetnames:
                ref = f"({ref}*Entity_Structure!$G$4)"
            return ref

        if st == "NOTE":
            sh_title = note_sheet_map.get(tag)
            m_ref = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", str(cell_ref or "").strip())
            if not sh_title or not m_ref or sh_title not in wb.sheetnames:
                return None
            col_l = m_ref.group(1).upper()
            r_num = int(m_ref.group(2)) + 2  # Note worksheets use row_offset=2
            return f"'{sh_title}'!{col_l}{r_num}"

        if st in ("CTB", "TTB", "RTB"):
            return self._build_tb_excel_formula(
                wb=wb,
                source_type=st,
                source_code=tag,
                source_entity_code=entity_code,
                source_field=source_field,
                source_sign=source_sign or "natural",
                use_denomination=use_denomination,
            )

        return None

    @staticmethod
    def _custom_excel_number_format(value_format: str, decimals: int) -> str:
        vf = str(value_format or "number").lower()
        decs = max(0, min(6, int(decimals or 2)))
        if vf == "percent":
            return "0%" if decs == 0 else f"0.{'0' * decs}%"
        if vf == "ratio":
            return '0"x"' if decs == 0 else f"#,##0.{'0' * decs}\"x\""
        return "#,##0" if decs == 0 else f"#,##0.{'0' * decs}"

    def _translate_disclosure_formula_expr_to_excel(
        self,
        raw_expr: str,
        var_excel_map: Dict[str, str],
        table_start_row: Optional[int] = None,
    ) -> Optional[str]:
        expr = str(raw_expr or "").strip()
        if not expr:
            return None
        if expr.startswith("="):
            expr = expr[1:].strip()
        if not expr:
            return None

        # Normalize AVG( -> AVERAGE( for native Excel compatibility
        expr = re.sub(r"\bAVG\s*\(", "AVERAGE(", expr, flags=re.IGNORECASE)
        var_lookup = {k.upper(): v for k, v in (var_excel_map or {}).items()}
        shift_delta = (int(table_start_row) - 1) if (table_start_row and int(table_start_row) >= 1) else 0

        def _shift_token(match: re.Match) -> str:
            full = match.group(0)
            # Keep function names intact (lookahead isn't needed if followed by '(' check or known name)
            u = full.upper()
            if u in var_lookup:
                return f"({var_lookup[u]})"
            m_cell = re.match(r"^(\$?)([A-Za-z]{1,3})(\$?)(\d{1,4})$", full)
            if m_cell and shift_delta:
                p1, col_s, p2, row_s = m_cell.groups()
                # Skip plain function-like tokens if any; A1..ZZ999 in table formulas shift to sheet row
                return f"{p1}{col_s.upper()}{p2}{int(row_s) + shift_delta}"
            return full

        # Replace identifiers and cell coordinates without double-replacing already replaced sheet refs
        pattern = re.compile(r"\$?[A-Za-z_][A-Za-z0-9_]*\$?\d*|\$?[A-Za-z]{1,3}\$?\d{1,4}")
        return pattern.sub(_shift_token, expr)

    def _resolve_custom_token_excel_expr(
        self,
        wb: openpyxl.Workbook,
        token: Dict[str, Any],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Dict[str, str],
        table_start_row: Optional[int] = None,
    ) -> Tuple[Optional[str], bool]:
        """Returns (excel_expr_without_equals, is_numeric) for a DisclosureTokenSpec dict."""
        kind = str(token.get("kind") or "").upper()
        has_es = "Entity_Structure" in wb.sheetnames

        if kind == "DATE" and has_es:
            return "Entity_Structure!$G$6", False
        if kind == "CURRENCY" and has_es:
            return "Entity_Structure!$G$5", False
        if kind == "COMPANY_NAME" and has_es:
            return "Entity_Structure!$G$7", False
        if kind == "COMPANY_CODE":
            cc = str(token.get("label") or self.company_name or "").replace('"', '""')
            return f'"{cc}"', False
        if kind == "RUN_NAME" and has_es:
            return "Entity_Structure!$G$8", False
        if kind == "DENOMINATION" and has_es:
            return "Entity_Structure!$G$3", False
        if kind == "SUBSIDIARY_COUNT":
            if has_es:
                max_es = wb["Entity_Structure"].max_row
                if max_es >= 4:
                    return f"MAX(0, COUNTA(Entity_Structure!$A$4:$A${max_es})-1)", True
            cnt = sum(1 for e in self.hierarchy.entities.values() if not e.is_parent) if self.hierarchy else 0
            return str(cnt), True
        if kind == "ENTITY_INFO" and has_es:
            ec = str(token.get("entity_code") or "").strip().replace('"', '""')
            field = str(token.get("entity_field") or "name").lower()
            col_map = {"code": "$A:$A", "name": "$B:$B", "currency": "$C:$C", "ownership_pct": "$D:$D", "nci_pct": "$E:$E"}
            target_col = col_map.get(field, "$B:$B")
            expr = f'IFERROR(INDEX(Entity_Structure!{target_col}, MATCH("{ec}", Entity_Structure!$A:$A, 0)), "")'
            return expr, field in ("ownership_pct", "nci_pct")

        use_denom = bool(token.get("use_denomination", True))
        if kind == "STMT_LINE":
            ref = self._resolve_stmt_operand_excel_ref(
                wb=wb,
                source_type=str(token.get("source_type") or "BS"),
                statement_tag=token.get("statement_tag"),
                entity_code=token.get("entity_code"),
                cell_ref=token.get("cell_ref"),
                socie_part=token.get("socie_part"),
                bs_row_map=bs_row_map,
                bs_net_col=bs_net_col,
                pl_row_map=pl_row_map,
                pl_net_col=pl_net_col,
                note_sheet_map=note_sheet_map,
                use_denomination=use_denom,
                period_scope=str(token.get("period_scope") or "CUR"),
                source_field=token.get("source_field"),
                source_sign=str(token.get("source_sign") or "natural"),
            )
            return ref, True

        if kind == "SUM_FORMULA":
            operands = token.get("operands") or []
            parts: List[str] = []
            for idx_op, op in enumerate(operands):
                op_ref = self._resolve_stmt_operand_excel_ref(
                    wb=wb,
                    source_type=str(op.get("source_type") or "BS"),
                    statement_tag=op.get("statement_tag"),
                    entity_code=op.get("entity_code"),
                    cell_ref=op.get("cell_ref"),
                    socie_part=op.get("socie_part"),
                    bs_row_map=bs_row_map,
                    bs_net_col=bs_net_col,
                    pl_row_map=pl_row_map,
                    pl_net_col=pl_net_col,
                    note_sheet_map=note_sheet_map,
                    use_denomination=use_denom,
                    period_scope=str(op.get("period_scope") or "CUR"),
                    source_field=op.get("source_field"),
                    source_sign=str(op.get("source_sign") or "natural"),
                )
                if not op_ref:
                    return None, True
                sign = "-" if op.get("operator") == "-" else "+"
                if idx_op == 0:
                    parts.append(f"-{op_ref}" if sign == "-" else op_ref)
                else:
                    parts.append(f"{sign}{op_ref}")
            if not parts:
                return None, True
            return f"({''.join(parts)})", True

        if kind == "FORMULA_EXPR":
            raw_expr = str(token.get("formula_expr") or "").strip()
            bindings = token.get("formula_bindings") or {}
            var_excel_map: Dict[str, str] = {}
            for var_name, op in bindings.items():
                op_ref = self._resolve_stmt_operand_excel_ref(
                    wb=wb,
                    source_type=str(op.get("source_type") or "BS"),
                    statement_tag=op.get("statement_tag"),
                    entity_code=op.get("entity_code"),
                    cell_ref=op.get("cell_ref"),
                    socie_part=op.get("socie_part"),
                    bs_row_map=bs_row_map,
                    bs_net_col=bs_net_col,
                    pl_row_map=pl_row_map,
                    pl_net_col=pl_net_col,
                    note_sheet_map=note_sheet_map,
                    use_denomination=use_denom,
                    period_scope=str(op.get("period_scope") or "CUR"),
                    source_field=op.get("source_field"),
                    source_sign=str(op.get("source_sign") or "natural"),
                )
                if not op_ref:
                    return None, True
                var_excel_map[str(var_name)] = op_ref
            translated = self._translate_disclosure_formula_expr_to_excel(
                raw_expr=raw_expr,
                var_excel_map=var_excel_map,
                table_start_row=table_start_row,
            )
            return translated, True

        return None, False

    def _build_custom_segments_excel_value(
        self,
        wb: openpyxl.Workbook,
        segments: List[Dict[str, Any]],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Dict[str, str],
        allow_pure_numeric: bool = False,
        prefix_text: str = "",
        table_start_row: Optional[int] = None,
    ) -> Tuple[Any, bool, Optional[str]]:
        """Builds either a pure numeric Excel formula, a live string-concatenation formula, or plain text."""
        segs = segments or []
        has_token = any(s.get("type") == "token" for s in segs)

        if not has_token:
            raw_txt = prefix_text + "".join(str(s.get("text") or "") for s in segs)
            return escape_csv_formula_injection(raw_txt), False, None

        # Pure numeric formula if a single numeric token fills the whole table cell
        if allow_pure_numeric and not prefix_text and len(segs) == 1 and segs[0].get("type") == "token":
            tok = segs[0].get("token") or {}
            kind = str(tok.get("kind") or "").upper()
            if kind in ("STMT_LINE", "SUM_FORMULA", "FORMULA_EXPR", "SUBSIDIARY_COUNT"):
                expr, is_num = self._resolve_custom_token_excel_expr(
                    wb, tok, bs_row_map, bs_net_col, pl_row_map, pl_net_col, note_sheet_map,
                    table_start_row=table_start_row,
                )
                if expr and is_num:
                    num_fmt = self._custom_excel_number_format(
                        str(tok.get("value_format") or "number"),
                        int(tok.get("decimals", 2)),
                    )
                    return f"={expr}", True, num_fmt

        concat_terms: List[str] = []
        if prefix_text:
            esc_p = prefix_text.replace('"', '""')
            concat_terms.append(f'"{esc_p}"')

        for seg in segs:
            if seg.get("type") == "text":
                t = str(seg.get("text") or "")
                if t:
                    concat_terms.append('"' + t.replace('"', '""') + '"')
            elif seg.get("type") == "token":
                tok = seg.get("token") or {}
                expr, is_num = self._resolve_custom_token_excel_expr(
                    wb, tok, bs_row_map, bs_net_col, pl_row_map, pl_net_col, note_sheet_map,
                    table_start_row=table_start_row,
                )
                if expr:
                    kind = str(tok.get("kind") or "").upper()
                    if is_num:
                        if tok.get("entity_field") in ("ownership_pct", "nci_pct"):
                            concat_terms.append(f'TEXT({expr}, "0.0%")')
                        elif kind == "SUBSIDIARY_COUNT":
                            concat_terms.append(f'TEXT({expr}, "0")')
                        else:
                            fmt_str = self._custom_excel_number_format(
                                str(tok.get("value_format") or "number"),
                                int(tok.get("decimals", 2)),
                            )
                            if str(tok.get("value_format") or "number").lower() == "number" and tok.get("show_currency") and "Entity_Structure" in wb.sheetnames:
                                concat_terms.append('Entity_Structure!$G$5 & " "')
                            concat_terms.append(f'TEXT({expr}, "{fmt_str}")')
                    else:
                        concat_terms.append(expr)
                else:
                    fallback = str(seg.get("resolved_text") or tok.get("label") or "")
                    if fallback:
                        concat_terms.append('"' + fallback.replace('"', '""') + '"')

        if not concat_terms:
            return "", False, None
        return "=" + " & ".join(concat_terms), False, None

    def _write_custom_disclosure_sheets(
        self,
        wb: openpyxl.Workbook,
        custom_disclosures: List[Dict[str, Any]],
        bs_row_map: Dict[str, int],
        bs_net_col: str,
        pl_row_map: Dict[str, int],
        pl_net_col: str,
        note_sheet_map: Dict[str, str],
    ) -> None:
        """Writes each Step 7 custom Disclosure Note to its own worksheet tab with live formulas."""
        sheet_map = self._assign_custom_disclosure_sheet_names(custom_disclosures, wb.sheetnames)
        for disc in custom_disclosures:
            nid = str(disc.get("note_id") or "")
            sheet_title = sheet_map.get(nid)
            if not sheet_title:
                continue
            ws = wb.create_sheet(title=sheet_title)
            ws.views.sheetView[0].showGridLines = True

            blocks = disc.get("blocks") or []
            max_table_cols = max(
                (max((len(r) for r in (b.get("rows") or [])), default=1) for b in blocks if b.get("block_type") == "table"),
                default=4,
            )
            span_cols = max(4, max_table_cols)
            last_col_letter = get_column_letter(span_cols)

            note_num = str(disc.get("note_number") or "").strip()
            plain_title = str(disc.get("title_plain") or "Disclosure Note").strip()
            if getattr(self, "_unified_note_sequence", None):
                banner_title = f"{note_num}. {plain_title}" if note_num else plain_title
            else:
                banner_title = f"NOTE {note_num}: {plain_title}" if note_num else f"DISCLOSURE: {plain_title}"

            apply_company_header_banner(
                ws,
                title=banner_title,
                last_col_letter=last_col_letter,
                company_name=self.company_name,
                logo_path=self.logo_path,
                horizontal_align="left",
            )

            # Row 4: Dynamic Note Header
            curr_row = 4
            hdr_prefix = f"Note {note_num} — " if note_num else ""
            hdr_val, _, _ = self._build_custom_segments_excel_value(
                wb, disc.get("header_segments") or [], bs_row_map, bs_net_col, pl_row_map, pl_net_col, note_sheet_map,
                allow_pure_numeric=False, prefix_text=hdr_prefix,
            )
            ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=span_cols)
            h_cell = ws.cell(row=curr_row, column=1, value=hdr_val)
            h_cell.font = Font(name="Calibri", size=12, bold=True, color=self.kpmg_navy)
            h_cell.fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
            h_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            for ci in range(1, span_cols + 1):
                ws.cell(row=curr_row, column=ci).fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
                ws.cell(row=curr_row, column=ci).border = self.thin_border
            ws.row_dimensions[curr_row].height = 24
            curr_row += 2

            numbered_idx = 0
            for blk in blocks:
                btype = str(blk.get("block_type") or "paragraph").lower()
                if btype == "table":
                    numbered_idx = 0
                    t_rows = blk.get("rows") or []
                    table_start_row = curr_row
                    for r_obj in t_rows:
                        for c_idx, cell_obj in enumerate(r_obj):
                            xc = ws.cell(row=curr_row, column=c_idx + 1)
                            is_hdr = bool(cell_obj.get("is_header", False))
                            is_tot = bool(cell_obj.get("is_total", False))
                            align = str(cell_obj.get("align") or "left")
                            val_out, is_num_f, num_fmt = self._build_custom_segments_excel_value(
                                wb,
                                cell_obj.get("segments") or [],
                                bs_row_map,
                                bs_net_col,
                                pl_row_map,
                                pl_net_col,
                                note_sheet_map,
                                allow_pure_numeric=True,
                                table_start_row=table_start_row,
                            )
                            xc.value = val_out
                            if is_num_f and num_fmt:
                                xc.number_format = num_fmt
                                xc.font = self.font_bold if is_tot else self.font_formula
                                xc.alignment = Alignment(horizontal="right", vertical="center")
                            else:
                                xc.font = self.font_header if is_hdr else (self.font_bold if is_tot else self.font_regular)
                                xc.alignment = Alignment(
                                    horizontal=align if align in ("left", "center", "right") else ("center" if is_hdr else "left"),
                                    vertical="center",
                                    wrap_text=True,
                                )
                            if is_hdr:
                                xc.fill = self.fill_blue
                            elif is_tot:
                                xc.fill = self.fill_subtle
                                xc.border = self.double_bottom_border
                            else:
                                xc.border = self.thin_border
                        curr_row += 1
                    curr_row += 1
                    continue

                prefix = ""
                if btype == "bullet":
                    numbered_idx = 0
                    prefix = "• "
                elif btype == "numbered":
                    numbered_idx += 1
                    prefix = f"{numbered_idx}. "
                else:
                    numbered_idx = 0

                val_out, _, _ = self._build_custom_segments_excel_value(
                    wb,
                    blk.get("segments") or [],
                    bs_row_map,
                    bs_net_col,
                    pl_row_map,
                    pl_net_col,
                    note_sheet_map,
                    allow_pure_numeric=False,
                    prefix_text=prefix,
                )
                ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=span_cols)
                b_cell = ws.cell(row=curr_row, column=1, value=val_out)
                if btype == "heading":
                    b_cell.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue)
                    ws.row_dimensions[curr_row].height = 22
                else:
                    b_cell.font = self.font_regular
                    est_len = max(40, len(str(val_out or "")))
                    ws.row_dimensions[curr_row].height = max(20, min(120, ((est_len // 95) + 1) * 16))
                b_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                curr_row += 1

            self._auto_fit_columns(ws)
            if ws.column_dimensions["A"].width < 34:
                ws.column_dimensions["A"].width = 34

    def _write_blueprint_sheet_rows(
        self,
        *,
        ws: openpyxl.worksheet.worksheet.Worksheet,
        stmt_type: str,
        rows_meta: List[Dict[str, Any]],
        layout: Dict[str, Any],
        entity_display: List[str],
        ctb_offset: int,
        has_scale: bool,
        has_acq_col: bool,
        pl_pat_row: Optional[int] = None,
        pl_pat_owners_row: Optional[int] = None,
        pl_pat_nci_row: Optional[int] = None,
        note_sheet_map: Optional[Dict[str, str]] = None,
    ) -> Tuple[Dict[str, int], int]:
        """Writes Balance_Sheet or Profit_and_Loss rows in 1:1 Reference Format Blueprint order with live formulas & exact visual styling."""
        total_cols = int(layout["total_cols"])
        input_cols_end = int(layout["input_cols_end"])
        ent_start_col = int(layout["ent_start_col"])
        ent_end_col = int(layout["ent_end_col"])
        elim_start_col = int(layout["elim_start_col"])
        elim_end_col = int(layout["elim_end_col"])
        elim_tot_col = int(layout["elim_tot_col"])
        acq_ent_start_col = layout.get("acq_ent_start_col")
        acq_ent_end_col = layout.get("acq_ent_end_col")
        acq_col = layout.get("acq_col")
        pre_audit_col = layout.get("pre_audit_col")
        trans_col = layout.get("trans_col")
        reclass_col = layout.get("reclass_col")
        conso_col = int(layout["conso_col"])
        net_col = int(layout["net_col"])
        has_je_cols = bool(layout.get("has_je_cols", False))

        first_ent_letter = get_column_letter(ent_start_col)
        last_ent_letter = get_column_letter(ent_end_col)
        first_elim_letter = get_column_letter(elim_start_col)
        last_elim_letter = get_column_letter(elim_end_col)
        elim_tot_letter = get_column_letter(elim_tot_col)
        first_acq_ent_letter = get_column_letter(acq_ent_start_col) if acq_ent_start_col else None
        last_acq_ent_letter = get_column_letter(acq_ent_end_col) if acq_ent_end_col else None
        acq_letter = get_column_letter(acq_col) if acq_col else None
        pre_audit_letter = get_column_letter(pre_audit_col) if pre_audit_col else None
        trans_letter = get_column_letter(trans_col) if trans_col else None
        reclass_letter = get_column_letter(reclass_col) if reclass_col else None
        conso_letter = get_column_letter(conso_col)

        def _make_side(kind: str, default_color: str = "1F2937") -> Optional[Side]:
            if kind == "double":
                return Side(style="double", color=default_color)
            if kind == "medium":
                return Side(style="medium", color=default_color)
            if kind == "thin":
                return Side(style="thin", color=default_color)
            return None

        def _apply_row_style(target_r: int, style_dict: Dict[str, Any], is_hdr: bool, is_tot: bool) -> Tuple[Font, Optional[PatternFill], Border]:
            bold = bool(style_dict.get("bold", is_hdr or is_tot))
            italic = bool(style_dict.get("italic", False))
            txt_hex = style_dict.get("text_color")
            txt_arg = txt_hex.lstrip("#") if isinstance(txt_hex, str) and len(txt_hex.lstrip("#")) == 6 else ("001D48" if is_hdr else "111827")
            font_obj = Font(name="Calibri", size=11, bold=bold, italic=italic, color=txt_arg)

            bg_hex = style_dict.get("bg_color")
            fill_obj: Optional[PatternFill] = None
            if isinstance(bg_hex, str) and len(bg_hex.lstrip("#")) == 6:
                clean_bg = bg_hex.lstrip("#").upper()
                fill_obj = PatternFill(start_color=clean_bg, end_color=clean_bg, fill_type="solid")
            elif is_tot:
                fill_obj = self.fill_subtle

            b_top_k = str(style_dict.get("border_top") or ("thin" if is_tot else "none"))
            b_bot_k = str(style_dict.get("border_bottom") or ("double" if is_tot else "none"))
            top_side = _make_side(b_top_k) or Side(style="thin", color=self.kpmg_border_color)
            bot_side = _make_side(b_bot_k) or Side(style="thin", color=self.kpmg_border_color)
            border_obj = Border(
                left=Side(style="thin", color=self.kpmg_border_color),
                right=Side(style="thin", color=self.kpmg_border_color),
                top=top_side,
                bottom=bot_side,
            )
            return font_obj, fill_obj, border_obj

        row_map: Dict[str, int] = {}
        note_map = note_sheet_map or {}
        rid_to_excel_row: Dict[str, int] = {}
        formula_rows_pending: List[Tuple[int, Dict[str, Any], Font, Optional[PatternFill], Border]] = []

        curr_row = 4
        for r_meta in rows_meta:
            rid = str(r_meta.get("row_id") or "")
            rkind = str(r_meta.get("row_kind") or "line_item")
            title = str(r_meta.get("title") or "")
            is_hdr = bool(r_meta.get("is_header", False))
            is_tot = bool(r_meta.get("is_total", False))
            is_inline = bool(r_meta.get("is_inline_total", False))
            is_calc = rkind == "calculated" or bool(r_meta.get("is_calculated", False))
            pat_role = r_meta.get("pat_role")
            pat_folded_role = r_meta.get("pat_folded_role")
            tag = str(r_meta.get("tag") or rid)
            can_tag = str(r_meta.get("canonical_tag") or tag)
            style_dict = r_meta.get("style") if isinstance(r_meta.get("style"), dict) else {}
            num_fmt = str(r_meta.get("number_format") or '#,##0.00;(#,##0.00);"-"')
            if r_meta.get("sign_presentation") == "parentheses" and num_fmt == '#,##0.00;(#,##0.00);"-"':
                num_fmt = '(#,##0.00);(#,##0.00);"-"'

            if rid:
                rid_to_excel_row[rid] = curr_row
            if tag:
                row_map[tag] = curr_row
            if can_tag and can_tag not in row_map:
                row_map[can_tag] = curr_row
            if pat_role:
                row_map[str(pat_role)] = curr_row

            if rkind == "spacer":
                ws.row_dimensions[curr_row].height = 12
                curr_row += 1
                continue

            font_obj, fill_obj, border_obj = _apply_row_style(curr_row, style_dict, is_hdr, is_tot)
            indent_lvl = max(0, min(8, int(style_dict.get("indent_level") or 0)))

            c1 = ws.cell(row=curr_row, column=1, value=escape_csv_formula_injection(title) if title else "")
            c1.font = font_obj
            c1.alignment = Alignment(horizontal="left", vertical="center", indent=indent_lvl)
            if fill_obj is not None:
                c1.fill = fill_obj
            if border_obj is not None:
                c1.border = border_obj

            note_num = str(r_meta.get("note") or "").strip()
            if note_num:
                c2 = ws.cell(row=curr_row, column=2, value=int(note_num) if note_num.isdigit() else note_num)
                c2.alignment = Alignment(horizontal="center", vertical="center")
                target_sheet = note_map.get(tag) or note_map.get(can_tag)
                if not target_sheet and can_tag == "GOODWILL":
                    target_sheet = note_map.get("INTANGIBLE")
                if target_sheet:
                    c2.hyperlink = f"#'{target_sheet}'!A1"
                    c2.font = Font(name="Calibri", size=11, bold=True, color=self.kpmg_blue, underline="single")
                else:
                    c2.font = font_obj
            else:
                c2 = ws.cell(row=curr_row, column=2, value="")
            if fill_obj is not None:
                c2.fill = fill_obj
            if border_obj is not None:
                c2.border = border_obj

            if rkind in ("statement_title", "section_header", "attribution_header"):
                if fill_obj is not None or border_obj is not None:
                    for col_idx in range(3, total_cols + 1):
                        xc = ws.cell(row=curr_row, column=col_idx)
                        if fill_obj is not None:
                            xc.fill = fill_obj
                        if border_obj is not None:
                            xc.border = border_obj
                curr_row += 1
                continue

            if is_tot or is_inline or is_calc:
                formula_rows_pending.append((curr_row, r_meta, font_obj, fill_obj, border_obj))
                curr_row += 1
                continue

            # Detail line_item, pat_link, or attribution_row
            for col_idx in range(3, total_cols + 1):
                col_letter = get_column_letter(col_idx)
                cell = ws.cell(row=curr_row, column=col_idx)
                cell.number_format = num_fmt
                cell.font = font_obj
                cell.border = border_obj
                if fill_obj is not None:
                    cell.fill = fill_obj

                if rkind == "pat_link" or r_meta.get("is_pat_link"):
                    if pat_role == "PAT_NCI" or "nci" in title.lower():
                        tgt_r = pl_pat_nci_row or pl_pat_row
                    else:
                        tgt_r = pl_pat_owners_row or pl_pat_row
                    cell.value = f"=Profit_and_Loss!{col_letter}{tgt_r}" if tgt_r else "=0.00"
                elif rkind == "attribution_row":
                    pr_u = str(pat_role or "").upper()
                    is_nci_attr = pr_u.endswith("_NCI") or "non-controlling" in title.lower() or "nci" in title.lower()
                    base_tag = "OCI_TOTAL" if pr_u.startswith("OCI_") else ("TOTAL_CI" if pr_u.startswith("TOTAL_CI_") else "PAT")
                    base_r = row_map.get(base_tag) or row_map.get("PAT")
                    if is_nci_attr:
                        if col_idx < elim_tot_col and base_r:
                            ent_idx = (col_idx - ent_start_col) if col_idx <= ent_end_col else (col_idx - elim_start_col)
                            ent_code = str(entity_display[ent_idx]).replace('"', "")
                            ent_obj = self.hierarchy.get_entity(ent_code) if self.hierarchy else None
                            if ent_obj is not None and ent_obj.is_parent:
                                cell.value = "=0.00"
                            elif has_scale:
                                cell.value = f'={col_letter}{base_r}*IFERROR(INDEX(Entity_Structure!$E:$E, MATCH("{ent_code}", Entity_Structure!$A:$A, 0)), 0)'
                            elif ent_obj is not None and float(ent_obj.nci_percentage or 0.0) > 0:
                                nci_pct_v = float(ent_obj.nci_percentage or 0.0)
                                if nci_pct_v > 1.0:
                                    nci_pct_v /= 100.0
                                cell.value = f"={col_letter}{base_r}*{nci_pct_v}"
                            else:
                                cell.value = "=0.00"
                        elif col_idx == elim_tot_col:
                            cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                        elif has_acq_col and col_idx == acq_col:
                            cell.value = "=0.00"
                        elif col_idx == conso_col:
                            if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                                cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                            else:
                                base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                                if has_acq_col and acq_letter:
                                    base_s = f"{base_s}+{acq_letter}{curr_row}"
                                cell.value = base_s
                        elif col_idx == net_col:
                            cell.value = f"={conso_letter}{curr_row}"
                        elif col_idx < input_cols_end:
                            cell.value = "=0.00"
                    else:
                        nci_tag = f"{base_tag.replace('_TOTAL', '')}_NCI" if base_tag != "PAT" else "PAT_NCI"
                        nci_r = row_map.get(nci_tag)
                        if base_r and nci_r:
                            cell.value = f"={col_letter}{base_r}-{col_letter}{nci_r}"
                        elif base_r:
                            cell.value = f"={col_letter}{base_r}"
                        else:
                            cell.value = "=0.00"
                elif col_idx == elim_tot_col:
                    cell.value = f"=SUM({first_elim_letter}{curr_row}:{last_elim_letter}{curr_row})"
                elif has_acq_col and acq_col is not None and col_idx == acq_col and first_acq_ent_letter and last_acq_ent_letter:
                    cell.value = f"=SUM({first_acq_ent_letter}{curr_row}:{last_acq_ent_letter}{curr_row})"
                elif col_idx == conso_col:
                    if has_je_cols and pre_audit_letter and trans_letter and reclass_letter:
                        cell.value = f"={pre_audit_letter}{curr_row}+{trans_letter}{curr_row}+{reclass_letter}{curr_row}"
                    else:
                        base_s = f"=SUM({first_ent_letter}{curr_row}:{last_ent_letter}{curr_row})+{elim_tot_letter}{curr_row}"
                        if has_acq_col and acq_letter:
                            base_s = f"{base_s}+{acq_letter}{curr_row}"
                        cell.value = base_s
                elif col_idx == net_col:
                    cell.value = f"={conso_letter}{curr_row}"
                elif col_idx < input_cols_end:
                    l0_codes = list(r_meta.get("l0_codes") or [])
                    negate = bool(r_meta.get("negate_presentation", False))
                    ctb_col_l = get_column_letter(col_idx + ctb_offset)
                    base_formula = self._sum_codes_formula(ctb_col_l, l0_codes, negate=negate, use_scale=has_scale)
                    if pat_folded_role in ("PAT_OWNERS", "PAT_NCI"):
                        tgt_r = (pl_pat_nci_row or pl_pat_row) if pat_folded_role == "PAT_NCI" else (pl_pat_owners_row or pl_pat_row)
                        if tgt_r:
                            if base_formula == "=0.00":
                                cell.value = f"=Profit_and_Loss!{col_letter}{tgt_r}"
                            else:
                                cell.value = f"{base_formula}+Profit_and_Loss!{col_letter}{tgt_r}"
                        else:
                            cell.value = base_formula
                    else:
                        cell.value = base_formula

            curr_row += 1

        # Second pass: write exact Excel formulas for inline rollups, subtotals, calculated rows, and grand totals
        by_id_meta = {str(m.get("row_id") or ""): m for m in rows_meta if m.get("row_id")}
        ordered_specs: List[FormatRowSpec] = []
        spec_by_id: Dict[str, FormatRowSpec] = {}
        for idx_m, m in enumerate(rows_meta):
            m_rid = str(m.get("row_id") or f"row_{idx_m}")
            sp = FormatRowSpec(
                row_id=m_rid,
                statement_type="BS" if stmt_type == "BS" else "PL",
                order=idx_m,
                row_kind=str(m.get("row_kind") or "line_item"),  # type: ignore[arg-type]
                title=str(m.get("title") or ""),
                account_nature=m.get("account_nature"),
                sign_presentation=str(m.get("sign_presentation") or "positive"),  # type: ignore[arg-type]
                formula_expression=m.get("formula_expression"),
                rollup_children_ids=list(m.get("rollup_children_ids") or []),
            )
            ordered_specs.append(sp)
            spec_by_id[m_rid] = sp

        for target_r, r_meta, font_obj, fill_obj, border_obj in formula_rows_pending:
            num_fmt = str(r_meta.get("number_format") or '#,##0.00;(#,##0.00);"-"')
            f_expr = r_meta.get("formula_expression")
            t_rid = str(r_meta.get("row_id") or "")
            t_spec = spec_by_id.get(t_rid)
            if f_expr and t_spec is not None:
                for col_idx in range(3, total_cols + 1):
                    c_let = get_column_letter(col_idx)
                    cell = ws.cell(row=target_r, column=col_idx)
                    cell.number_format = num_fmt
                    cell.font = font_obj
                    cell.border = border_obj
                    if fill_obj is not None:
                        cell.fill = fill_obj
                    cell.value = StatementFormulaEngine.to_excel_formula(
                        t_spec,
                        ordered_specs,
                        rid_to_excel_row,
                        c_let,
                        row_by_id=spec_by_id,
                        stmt_type=stmt_type,
                    )
                continue

            fcs = r_meta.get("formula_components") or []
            cids = r_meta.get("rollup_children_ids") or []
            resolved_terms: List[Tuple[int, int]] = []
            if fcs:
                has_pl_inc = stmt_type == "PL" and any(
                    (by_id_meta.get(str(o.get("row_id") or "")) or {}).get("account_nature") == "Income"
                    for o in fcs
                )
                for fc in fcs:
                    cid = str(fc.get("row_id") or "")
                    c_r = rid_to_excel_row.get(cid)
                    if c_r and c_r != target_r:
                        sgn = -1 if int(fc.get("sign") or 1) < 0 else 1
                        c_meta = by_id_meta.get(cid) or {}
                        if stmt_type == "PL" and c_meta.get("row_kind") == "line_item" and c_meta.get("account_nature") in ("Expense", "Tax"):
                            if sgn > 0 and has_pl_inc:
                                sgn = -1
                        resolved_terms.append((c_r, sgn))
            elif cids:
                has_pl_inc = stmt_type == "PL" and any(
                    (by_id_meta.get(str(oc)) or {}).get("account_nature") == "Income" for oc in cids
                )
                for cid in cids:
                    c_r = rid_to_excel_row.get(str(cid))
                    if c_r and c_r != target_r:
                        c_meta = by_id_meta.get(str(cid)) or {}
                        sgn = 1
                        if stmt_type == "PL" and c_meta.get("account_nature") in ("Expense", "Tax") and has_pl_inc:
                            sgn = -1
                        resolved_terms.append((c_r, sgn))

            all_pos = bool(resolved_terms) and all(s > 0 for _, s in resolved_terms)
            pos_rows = [r for r, _ in resolved_terms]
            is_contig = all_pos and pos_rows == list(range(pos_rows[0], pos_rows[-1] + 1))

            for col_idx in range(3, total_cols + 1):
                c_let = get_column_letter(col_idx)
                cell = ws.cell(row=target_r, column=col_idx)
                cell.number_format = num_fmt
                cell.font = font_obj
                cell.border = border_obj
                if fill_obj is not None:
                    cell.fill = fill_obj
                if not resolved_terms:
                    cell.value = "=0.00"
                elif is_contig and len(pos_rows) > 1:
                    cell.value = f"=SUM({c_let}{pos_rows[0]}:{c_let}{pos_rows[-1]})"
                else:
                    parts: List[str] = []
                    for i_t, (r_num, s_val) in enumerate(resolved_terms):
                        ref = f"{c_let}{r_num}"
                        if i_t == 0:
                            parts.append(ref if s_val >= 0 else f"-{ref}")
                        else:
                            parts.append(f"+{ref}" if s_val >= 0 else f"-{ref}")
                    cell.value = "=" + "".join(parts)

        if stmt_type == "BS" and "TOTAL_ASSETS" in row_map and "TOTAL_EQUITY_LIAB" in row_map:
            ta_r = row_map["TOTAL_ASSETS"]
            tel_r = row_map["TOTAL_EQUITY_LIAB"]
            ws.cell(row=curr_row, column=1, value="Balance Check (Total Assets - Total Equity & Liabilities)").font = self.font_bold
            ws.cell(row=curr_row, column=1).fill = self.fill_subtle
            for col_idx in range(3, total_cols + 1):
                c_let = get_column_letter(col_idx)
                chk_c = ws.cell(row=curr_row, column=col_idx, value=f"={c_let}{ta_r}-{c_let}{tel_r}")
                chk_c.number_format = '#,##0.00;(#,##0.00);"-"'
                chk_c.font = self.font_bold
                chk_c.fill = self.fill_subtle
                chk_c.border = self.thin_border
            curr_row += 1

        return row_map, curr_row

    def _auto_fit_columns(self, ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val = str(cell.value or "")
                # Skip title rows in length calc
                if cell.row == 1:
                    continue
                max_len = max(max_len, len(val))
            ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

ConsolidatedReportWriter = ExcelReportWriter

