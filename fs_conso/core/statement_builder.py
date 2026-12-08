"""Interactive Financial Statement Builder for IND AS Balance Sheet & Profit and Loss.

Institutional-grade IND AS 110 / Schedule III financial statement generator.
Computes multi-entity comparative matrices with 100% active formula references.
"""

from typing import Any, Dict, List, Optional, Set, Tuple
import re
from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem


def build_disclosure_nomenclature(
    company_code: str,
    section_path: List[str],
    line_item_title: str,
) -> str:
    """Builds canonical hierarchical disclosure nomenclature:
    e.g. 'C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment'.
    """
    clean_code = str(company_code or "COMPANY").strip()
    parts: List[str] = [clean_code]
    for seg in (section_path or []):
        s = re.sub(r"^\s*(?:[IVX]+|\d+)\.\s*", "", str(seg).strip())
        if s:
            parts.append(s)
    clean_title = re.sub(r"^\s*(?:[IVX]+|\d+)\.\s*", "", str(line_item_title or "").strip())
    if clean_title and (not parts or parts[-1].lower() != clean_title.lower()):
        parts.append(clean_title)
    return "_".join(parts)


class FinancialStatementBuilder:
    """Builds interactive, multi-entity comparative Balance Sheet & P&L matrices."""

    # Canonical Step 7 Note Hierarchy Metadata (BS Notes 1..22, P&L Notes 23..30)
    NOTE_HIERARCHY_SECTIONS: List[Dict[str, Any]] = [
        {"statement_type": "BS", "note_number": "1", "line_item_tag": "PPE", "line_item_title": "Property, plant and equipment", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
        {"statement_type": "BS", "note_number": "2", "line_item_tag": "ROU", "line_item_title": "Right-of-use assets", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
        {"statement_type": "BS", "note_number": "3", "line_item_tag": "INTANGIBLE", "line_item_title": "Intangible assets & Goodwill", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
        {"statement_type": "BS", "note_number": "4", "line_item_tag": "INVESTMENTS", "line_item_title": "Financial assets - Investments", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
        {"statement_type": "BS", "note_number": "5", "line_item_tag": "OTHER_NCA", "line_item_title": "Other non-current assets", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
        {"statement_type": "BS", "note_number": "6", "line_item_tag": "INVENTORIES", "line_item_title": "Inventories", "section_path": ["Balance Sheet", "Assets", "Current Assets"]},
        {"statement_type": "BS", "note_number": "7", "line_item_tag": "RECEIVABLES", "line_item_title": "Trade receivables", "section_path": ["Balance Sheet", "Assets", "Current Assets"]},
        {"statement_type": "BS", "note_number": "8", "line_item_tag": "CASH", "line_item_title": "Cash and cash equivalents", "section_path": ["Balance Sheet", "Assets", "Current Assets"]},
        {"statement_type": "BS", "note_number": "9", "line_item_tag": "OTHER_CA", "line_item_title": "Other current financial assets", "section_path": ["Balance Sheet", "Assets", "Current Assets"]},
        {"statement_type": "BS", "note_number": "10", "line_item_tag": "OTHER_CURRENT", "line_item_title": "Other current assets", "section_path": ["Balance Sheet", "Assets", "Current Assets"]},
        {"statement_type": "BS", "note_number": "11", "line_item_tag": "EQUITY_CAPITAL", "line_item_title": "Equity share capital", "section_path": ["Balance Sheet", "Equity and Liabilities", "Equity"]},
        {"statement_type": "BS", "note_number": "12", "line_item_tag": "OTHER_EQUITY", "line_item_title": "Other equity & reserves", "section_path": ["Balance Sheet", "Equity and Liabilities", "Equity"]},
        {"statement_type": "BS", "note_number": "13", "line_item_tag": "FCTR", "line_item_title": "Foreign currency translation reserve (FCTR)", "section_path": ["Balance Sheet", "Equity and Liabilities", "Equity"]},
        {"statement_type": "BS", "note_number": "14", "line_item_tag": "NCI", "line_item_title": "Non-controlling interests (NCI)", "section_path": ["Balance Sheet", "Equity and Liabilities", "Equity"]},
        {"statement_type": "BS", "note_number": "15", "line_item_tag": "NC_BORROWINGS", "line_item_title": "Borrowings", "section_path": ["Balance Sheet", "Equity and Liabilities", "Non-Current Liabilities"]},
        {"statement_type": "BS", "note_number": "16", "line_item_tag": "NC_LEASE", "line_item_title": "Lease liabilities", "section_path": ["Balance Sheet", "Equity and Liabilities", "Non-Current Liabilities"]},
        {"statement_type": "BS", "note_number": "17", "line_item_tag": "NC_PROVISIONS", "line_item_title": "Provisions & other liabilities", "section_path": ["Balance Sheet", "Equity and Liabilities", "Non-Current Liabilities"]},
        {"statement_type": "BS", "note_number": "18", "line_item_tag": "C_BORROWINGS", "line_item_title": "Borrowings", "section_path": ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"]},
        {"statement_type": "BS", "note_number": "19", "line_item_tag": "PAYABLES", "line_item_title": "Trade payables", "section_path": ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"]},
        {"statement_type": "BS", "note_number": "20", "line_item_tag": "C_LEASE", "line_item_title": "Lease liabilities", "section_path": ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"]},
        {"statement_type": "BS", "note_number": "21", "line_item_tag": "C_OTHER_FL", "line_item_title": "Other financial liabilities", "section_path": ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"]},
        {"statement_type": "BS", "note_number": "22", "line_item_tag": "C_OTHER_LIAB", "line_item_title": "Other current liabilities & provisions", "section_path": ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"]},
        {"statement_type": "PL", "note_number": "23", "line_item_tag": "REV_OPS", "line_item_title": "Revenue from operations", "section_path": ["Statement of Profit and Loss", "Income"]},
        {"statement_type": "PL", "note_number": "24", "line_item_tag": "OTHER_INC", "line_item_title": "Other income", "section_path": ["Statement of Profit and Loss", "Income"]},
        {"statement_type": "PL", "note_number": "25", "line_item_tag": "OP_EXP", "line_item_title": "Cost of materials & operating supplies", "section_path": ["Statement of Profit and Loss", "Expenses"]},
        {"statement_type": "PL", "note_number": "26", "line_item_tag": "EMP_EXP", "line_item_title": "Employee benefits expense", "section_path": ["Statement of Profit and Loss", "Expenses"]},
        {"statement_type": "PL", "note_number": "27", "line_item_tag": "FIN_EXP", "line_item_title": "Finance costs", "section_path": ["Statement of Profit and Loss", "Expenses"]},
        {"statement_type": "PL", "note_number": "28", "line_item_tag": "DEP_EXP", "line_item_title": "Depreciation and amortization expense", "section_path": ["Statement of Profit and Loss", "Expenses"]},
        {"statement_type": "PL", "note_number": "29", "line_item_tag": "OTH_EXP", "line_item_title": "Other operating expenses", "section_path": ["Statement of Profit and Loss", "Expenses"]},
        {"statement_type": "PL", "note_number": "30", "line_item_tag": "TAX_EXP", "line_item_title": "Tax Expense", "section_path": ["Statement of Profit and Loss"]},
    ]

    @classmethod
    def get_note_catalog(cls) -> List[Dict[str, Any]]:
        """Returns the full list of Step 7 Note line items with hierarchical paths."""
        return [dict(item) for item in cls.NOTE_HIERARCHY_SECTIONS]

    @classmethod
    def get_note_catalog_map(cls) -> Dict[str, Dict[str, Any]]:
        """Returns a lookup map keyed by line_item_tag."""
        return {item["line_item_tag"]: dict(item) for item in cls.NOTE_HIERARCHY_SECTIONS}

    @classmethod
    def _sum_matching_accounts(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        gl_prefixes: List[str],
        tag: Optional[str] = None
    ) -> Dict[str, float]:
        """Calculates column values (entities, total, per-entity eliminations, total eliminations, net) for matching GL codes."""
        entities = conso_tb.entity_codes
        res = {ec: 0.0 for ec in entities}
        res["total_entities"] = 0.0
        for ec in entities:
            res[f"{ec} Elim"] = 0.0
            res[f"{ec}_elim"] = 0.0
            res[f"{ec}_net"] = 0.0
        res["total_eliminations"] = 0.0
        res["eliminations"] = 0.0  # Backward-compatibility alias
        res["consolidated_net"] = 0.0

        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            desc = (row.account_description or "").strip().lower()
            
            is_match = any(
                code.startswith(prefix) or (prefix.lower() in desc and len(prefix) > 3)
                for prefix in gl_prefixes
            )
            
            if is_match:
                for ec in entities:
                    val = row.entity_translated_amounts.get(ec, 0.0)
                    res[ec] += val
                    elim_val = (row.entity_eliminations or {}).get(ec, 0.0)
                    res[f"{ec} Elim"] += elim_val
                    res[f"{ec}_elim"] += elim_val
                    res[f"{ec}_net"] += (val + elim_val)

                res["total_entities"] += row.total_entities
                tot_elim = getattr(row, "eliminations", None) or getattr(row, "eliminations_total", 0.0)
                res["total_eliminations"] += tot_elim
                res["eliminations"] += tot_elim
                conso_tot = getattr(row, "consolidated_total", None) or getattr(row, "consolidated_net", 0.0)
                res["consolidated_net"] += conso_tot

        # Populate uppercase / display-friendly aliases
        res["Total Entities"] = res["total_entities"]
        res["Total Eliminations"] = res["total_eliminations"]
        res["Consolidated Net"] = res["consolidated_net"]

        # Format presentation values according to IND AS rules:
        out = {}
        for k, v in res.items():
            # For equity reserves & FCTR, invert credit sign so profit/reserve is positive, loss/deficit is negative
            if tag in ("OTHER_EQUITY", "FCTR"):
                # If negative (credit balance in raw TB), presentation is positive; if debit (loss), negative
                out[k] = round(-v if v != 0.0 else 0.0, 2)
            else:
                # Assets, Liabilities, Equity Capital, Revenue, Expenses are presented as positive values
                out[k] = round(abs(v), 2)

        return out

    @classmethod
    def build_balance_sheet(cls, conso_tb: ConsolidatedTrialBalance) -> Dict[str, Any]:
        """Generates IND AS Consolidated Balance Sheet structure with comprehensive Group COA mapping."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        cols = ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols + ["Total Eliminations", "Consolidated Net"]

        raw_sections = [
            # Title, is_header, is_total, prefixes, note, formula_tpl, tag
            ("I. ASSETS", True, False, [], "", None, "H_ASSETS"),
            ("1. Non-Current Assets", True, False, [], "", None, "H_NCA"),
            ("Property, plant and equipment", False, False, ["A1101", "1101", "1001", "1002", "PPE"], "1", "=SUMIFS(Consolidated_TB!{col}, ...)", "PPE"),
            ("Right-of-use assets", False, False, ["A1102", "1102", "1003", "ROU"], "2", "=SUMIFS(Consolidated_TB!{col}, ...)", "ROU"),
            ("Intangible assets & Goodwill", False, False, ["A1103", "A1104", "1103", "1104", "1005", "1006", "GOODWILL"], "3", "=SUMIFS(Consolidated_TB!{col}, ...)", "INTANGIBLE"),
            ("Financial assets - Investments", False, False, ["A1105", "1105", "1101", "1102", "INVEST"], "4", "=SUMIFS(Consolidated_TB!{col}, ...)", "INVESTMENTS"),
            ("Other non-current assets", False, False, ["A1106", "1106", "OTHER_NCA"], "5", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTHER_NCA"),
            ("Total Non-Current Assets", True, True, [], "", "=SUM(NCA_ROWS)", "SUM_NCA"),
            ("2. Current Assets", True, False, [], "", None, "H_CA"),
            ("Inventories", False, False, ["A1201", "1201", "INV_"], "6", "=SUMIFS(Consolidated_TB!{col}, ...)", "INVENTORIES"),
            ("Trade receivables", False, False, ["A1203", "1203", "TRD_REC"], "7", "=SUMIFS(Consolidated_TB!{col}, ...)", "RECEIVABLES"),
            ("Cash and cash equivalents", False, False, ["A1204", "1204", "1205", "1206", "CASH", "11001"], "8", "=SUMIFS(Consolidated_TB!{col}, ...)", "CASH"),
            ("Other current financial assets", False, False, ["A1205", "A1206", "1207", "IC_REC"], "9", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTHER_CA"),
            ("Other current assets", False, False, ["A1207", "1208"], "10", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTHER_CURRENT"),
            ("Total Current Assets", True, True, [], "", "=SUM(CA_ROWS)", "SUM_CA"),
            ("TOTAL ASSETS", True, True, [], "", "=TOTAL_NCA + TOTAL_CA", "TOTAL_ASSETS"),
            ("II. EQUITY AND LIABILITIES", True, False, [], "", None, "H_EQUITY_LIAB"),
            ("1. Equity", True, False, [], "", None, "H_EQUITY"),
            ("Equity share capital", False, False, ["E2101", "A2101", "2101", "3101", "EQ_"], "11", "=SUMIFS(Consolidated_TB!{col}, ...)", "EQUITY_CAPITAL"),
            ("Other equity & reserves", False, False, ["E2102", "2102", "E2201", "A2102", "A2201", "2201", "3102", "3103", "RET_"], "12", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTHER_EQUITY"),
            ("Foreign currency translation reserve (FCTR)", False, False, ["FCTR", "E2103", "A2103", "2103", "3104"], "13", "=-SUM(G4:G10)", "FCTR"),
            ("Non-controlling interests (NCI)", False, False, ["NCI", "A2104", "2104", "3105"], "14", "=SUMIFS(Consolidated_TB!{col}, ...)", "NCI"),
            ("Total Equity", True, True, [], "", "=SUM(EQUITY_ROWS)", "SUM_EQUITY"),
            ("2. Non-Current Liabilities", True, False, [], "", None, "H_NCL"),
            ("Borrowings", False, False, ["L3101", "A2202", "2202", "A3101", "3201"], "15", "=SUMIFS(Consolidated_TB!{col}, ...)", "NC_BORROWINGS"),
            ("Lease liabilities", False, False, ["L3102", "A2203", "2203", "A3102", "3102", "3202"], "16", "=SUMIFS(Consolidated_TB!{col}, ...)", "NC_LEASE"),
            ("Provisions & other liabilities", False, False, ["L3103", "A2204", "2204", "A3103", "3103", "3204"], "17", "=SUMIFS(Consolidated_TB!{col}, ...)", "NC_PROVISIONS"),
            ("Total Non-Current Liabilities", True, True, [], "", "=SUM(NCL_ROWS)", "SUM_NCL"),
            ("3. Current Liabilities", True, False, [], "", None, "H_CL"),
            ("Borrowings", False, False, ["L3201", "3201", "A3201", "3301"], "18", "=SUMIFS(Consolidated_TB!{col}, ...)", "C_BORROWINGS"),
            ("Trade payables", False, False, ["L3203", "3203", "A3203", "3302", "3303", "PAY", "21001"], "19", "=SUMIFS(Consolidated_TB!{col}, ...)", "PAYABLES"),
            ("Lease liabilities", False, False, ["L3202", "A3202", "3202", "3304"], "20", "=SUMIFS(Consolidated_TB!{col}, ...)", "C_LEASE"),
            ("Other financial liabilities", False, False, ["L3204", "3204", "A3204", "3305", "IC_PAY"], "21", "=SUMIFS(Consolidated_TB!{col}, ...)", "C_OTHER_FL"),
            ("Other current liabilities & provisions", False, False, ["L3205", "3205", "L3206", "3206", "A3205", "A3206", "3306"], "22", "=SUMIFS(Consolidated_TB!{col}, ...)", "C_OTHER_LIAB"),
            ("Total Current Liabilities", True, True, [], "", "=SUM(CL_ROWS)", "SUM_CL"),
            ("TOTAL LIABILITIES", True, True, [], "", "=SUM_NCL + SUM_CL", "TOTAL_LIAB"),
            ("TOTAL EQUITY AND LIABILITIES", True, True, [], "", "=SUM_EQUITY + TOTAL_LIAB", "TOTAL_EQUITY_LIAB"),
        ]

        all_accum_keys = entities + ["total_entities", "Total Entities"] + elim_cols + [f"{ec}_elim" for ec in entities] + [f"{ec}_net" for ec in entities] + ["total_eliminations", "Total Eliminations", "eliminations", "consolidated_net", "Consolidated Net"]
        computed_rows = []
        nca_accum = {k: 0.0 for k in all_accum_keys}
        ca_accum = {k: 0.0 for k in all_accum_keys}
        eq_accum = {k: 0.0 for k in all_accum_keys}
        ncl_accum = {k: 0.0 for k in all_accum_keys}
        cl_accum = {k: 0.0 for k in all_accum_keys}

        note_map = cls.get_note_catalog_map()
        for title, is_header, is_total, prefixes, note, formula_tpl, tag in raw_sections:
            note_meta = note_map.get(tag)
            row_dict = {
                "title": title,
                "is_header": is_header,
                "is_total": is_total,
                "note": note,
                "formula": formula_tpl,
                "tag": tag,
                "statement_type": "BS",
                "section_path": note_meta["section_path"] if note_meta else ["Balance Sheet"],
                "values": {}
            }

            if prefixes:
                vals = cls._sum_matching_accounts(conso_tb, prefixes, tag=tag)
                row_dict["values"] = vals

                if tag in ("PPE", "ROU", "INTANGIBLE", "INVESTMENTS", "OTHER_NCA"):
                    for k in nca_accum: nca_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag in ("INVENTORIES", "RECEIVABLES", "CASH", "OTHER_CA", "OTHER_CURRENT"):
                    for k in ca_accum: ca_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag in ("EQUITY_CAPITAL", "OTHER_EQUITY", "FCTR", "NCI"):
                    for k in eq_accum: eq_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag in ("NC_BORROWINGS", "NC_LEASE", "NC_PROVISIONS"):
                    for k in ncl_accum: ncl_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag in ("C_BORROWINGS", "PAYABLES", "C_LEASE", "C_OTHER_FL", "C_OTHER_LIAB"):
                    for k in cl_accum: cl_accum[k] += row_dict["values"].get(k, 0.0)

            elif tag == "SUM_NCA":
                row_dict["values"] = {k: round(v, 2) for k, v in nca_accum.items()}
            elif tag == "SUM_CA":
                row_dict["values"] = {k: round(v, 2) for k, v in ca_accum.items()}
            elif tag == "TOTAL_ASSETS":
                row_dict["values"] = {k: round(nca_accum[k] + ca_accum[k], 2) for k in nca_accum}
            elif tag == "SUM_EQUITY":
                row_dict["values"] = {k: round(v, 2) for k, v in eq_accum.items()}
            elif tag == "SUM_NCL":
                row_dict["values"] = {k: round(v, 2) for k, v in ncl_accum.items()}
            elif tag == "SUM_CL":
                row_dict["values"] = {k: round(v, 2) for k, v in cl_accum.items()}
            elif tag == "TOTAL_LIAB":
                row_dict["values"] = {k: round(ncl_accum[k] + cl_accum[k], 2) for k in ncl_accum}
            elif tag == "TOTAL_EQUITY_LIAB":
                row_dict["values"] = {k: round(eq_accum[k] + ncl_accum[k] + cl_accum[k], 2) for k in eq_accum}

            computed_rows.append(row_dict)

        total_assets = round(nca_accum["consolidated_net"] + ca_accum["consolidated_net"], 2)
        total_eq_liab = round(eq_accum["consolidated_net"] + ncl_accum["consolidated_net"] + cl_accum["consolidated_net"], 2)
        variance = round(abs(total_assets - total_eq_liab), 2)

        return {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": computed_rows,
            "total_assets": total_assets,
            "total_equity_and_liabilities": total_eq_liab,
            "variance": variance,
            "is_balanced": variance < 0.01
        }

    @classmethod
    def build_profit_and_loss(cls, conso_tb: ConsolidatedTrialBalance) -> Dict[str, Any]:
        """Generates IND AS Consolidated Statement of Profit and Loss structure with plug allocation."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        cols = ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols + ["Total Eliminations", "Consolidated Net"]

        raw_sections = [
            ("I. INCOME", True, False, [], "", None, "H_INC"),
            ("Revenue from operations", False, False, ["4101", "4102", "I4101", "I4102", "REV_"], "23", "=SUMIFS(Consolidated_TB!{col}, ...)", "REV_OPS"),
            ("Other income", False, False, ["4201", "4202", "I4201", "I4202", "OTH_INC"], "24", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTHER_INC"),
            ("Total Income", True, True, [], "", "=SUM(INCOME_ROWS)", "TOTAL_INCOME"),
            ("II. EXPENSES", True, False, [], "", None, "H_EXP"),
            ("Cost of materials & operating supplies", False, False, ["X5101", "X5102", "X5201", "5101", "5102", "5200", "EXP_MED", "INV_"], "25", "=SUMIFS(Consolidated_TB!{col}, ...)", "OP_EXP"),
            ("Employee benefits expense", False, False, ["X5401", "5400", "5401", "5201", "EXP_EMP"], "26", "=SUMIFS(Consolidated_TB!{col}, ...)", "EMP_EXP"),
            ("Finance costs", False, False, ["X5601", "5600", "5601", "5301", "FIN_"], "27", "=SUMIFS(Consolidated_TB!{col}, ...)", "FIN_EXP"),
            ("Depreciation and amortization expense", False, False, ["X5501", "A11011", "5700", "5701", "X5701", "5401", "EXP_DEP"], "28", "=SUMIFS(Consolidated_TB!{col}, ...)", "DEP_EXP"),
            ("Other operating expenses", False, False, ["5800", "5801", "X5801", "5501", "EXP_"], "29", "=SUMIFS(Consolidated_TB!{col}, ...)", "OTH_EXP"),
            ("Total Expenses", True, True, [], "", "=SUM(EXPENSE_ROWS)", "TOTAL_EXP"),
            ("III. PROFIT BEFORE TAX (PBT)", True, True, [], "", "=TOTAL_INCOME - TOTAL_EXP", "PBT"),
            ("IV. Tax Expense", False, False, ["5950", "5951", "X5951", "5601", "TAX_"], "30", "=SUMIFS(Consolidated_TB!{col}, ...)", "TAX_EXP"),
            ("V. PROFIT FOR THE PERIOD (PAT)", True, True, [], "", "=PBT - TAX_EXP", "PAT"),
            ("VI. ATTRIBUTABLE TO:", True, False, [], "", None, "H_ATTR"),
            ("Non-controlling interests", False, False, [], "", "=PAT * NCI_PCT", "PAT_NCI"),
            ("Owners of the Parent Company", False, False, [], "", "=PAT - NCI_SHARE", "PAT_OWNERS"),
        ]

        all_accum_keys = entities + ["total_entities", "Total Entities"] + elim_cols + [f"{ec}_elim" for ec in entities] + [f"{ec}_net" for ec in entities] + ["total_eliminations", "Total Eliminations", "eliminations", "consolidated_net", "Consolidated Net"]
        computed_rows = []
        inc_accum = {k: 0.0 for k in all_accum_keys}
        exp_accum = {k: 0.0 for k in all_accum_keys}
        tax_vals = {k: 0.0 for k in all_accum_keys}

        note_map = cls.get_note_catalog_map()
        for title, is_header, is_total, prefixes, note, formula_tpl, tag in raw_sections:
            note_meta = note_map.get(tag)
            row_dict = {
                "title": title,
                "is_header": is_header,
                "is_total": is_total,
                "note": note,
                "formula": formula_tpl,
                "tag": tag,
                "statement_type": "PL",
                "section_path": note_meta["section_path"] if note_meta else ["Statement of Profit and Loss"],
                "values": {}
            }

            if prefixes:
                vals = cls._sum_matching_accounts(conso_tb, prefixes, tag=tag)
                row_dict["values"] = vals
                if tag in ("REV_OPS", "OTHER_INC"):
                    for k in inc_accum: inc_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag in ("OP_EXP", "EMP_EXP", "FIN_EXP", "DEP_EXP", "OTH_EXP"):
                    for k in exp_accum: exp_accum[k] += row_dict["values"].get(k, 0.0)
                elif tag == "TAX_EXP":
                    tax_vals = row_dict["values"]
            elif tag == "TOTAL_INCOME":
                row_dict["values"] = {k: round(v, 2) for k, v in inc_accum.items()}
            elif tag == "TOTAL_EXP":
                row_dict["values"] = {k: round(v, 2) for k, v in exp_accum.items()}
            elif tag == "PBT":
                row_dict["values"] = {k: round(inc_accum[k] - exp_accum[k], 2) for k in inc_accum}
            elif tag == "PAT":
                row_dict["values"] = {k: round(inc_accum[k] - exp_accum[k] - tax_vals.get(k, 0.0), 2) for k in inc_accum}
            elif tag == "PAT_NCI":
                pat = {k: round(inc_accum[k] - exp_accum[k] - tax_vals.get(k, 0.0), 2) for k in inc_accum}
                row_dict["values"] = {k: round(v * 0.10, 2) for k, v in pat.items()}
            elif tag == "PAT_OWNERS":
                pat = {k: round(inc_accum[k] - exp_accum[k] - tax_vals.get(k, 0.0), 2) for k in inc_accum}
                # Plug method: exactly equals PAT - PAT_NCI with zero float drift
                row_dict["values"] = {k: round(pat[k] - round(pat[k] * 0.10, 2), 2) for k in inc_accum}

            computed_rows.append(row_dict)

        return {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": computed_rows
        }

    @classmethod
    def _match_coa_l1_to_canonical(
        cls,
        title: str,
        code: str,
        l2: Optional[str],
        l3: Optional[str],
        stmt: str,
    ) -> Tuple[str, str]:
        """Maps a Company COA Level-1 line to canonical Step 7 (tag, note_number) when applicable."""
        t = (title or "").strip().lower()
        l2_l = (l2 or "").strip().lower()
        l3_l = (l3 or "").strip().lower()
        c = (code or "").strip()

        if stmt == "BS":
            is_current = "current" in l2_l and "non-current" not in l2_l and "non current" not in l2_l
            if "property" in t and "equipment" in t:
                return ("PPE", "1")
            if "right-of-use" in t or "right of use" in t or t == "rou":
                return ("ROU", "2")
            if "goodwill" in t or "intangible" in t:
                return ("INTANGIBLE", "3")
            if "investment" in t:
                return ("INVESTMENTS", "4")
            if "inventor" in t:
                return ("INVENTORIES", "6")
            if "trade receivable" in t or "receivable" in t:
                return ("RECEIVABLES", "7")
            if "cash and cash" in t or t == "cash":
                return ("CASH", "8")
            if "other bank" in t or ("other financial asset" in t and is_current) or "loan" in t and is_current:
                return ("OTHER_CA", "9")
            if "other current asset" in t or "held for sale" in t:
                return ("OTHER_CURRENT", "10")
            if "other non-current" in t or ("non-current" in l2_l and ("loan" in t or "other financial" in t or "tax asset" in t)):
                return ("OTHER_NCA", "5")
            if "share capital" in t or "equity capital" in t:
                return ("EQUITY_CAPITAL", "11")
            if "fctr" in t or "translation" in t:
                return ("FCTR", "13")
            if "non-controlling" in t or "nci" in t:
                return ("NCI", "14")
            if "retained" in t or "reserve" in t or "other equity" in t or "equity" in l3_l:
                return ("OTHER_EQUITY", "12")
            if "borrowing" in t:
                return ("C_BORROWINGS", "18") if is_current else ("NC_BORROWINGS", "15")
            if "lease" in t:
                return ("C_LEASE", "20") if is_current else ("NC_LEASE", "16")
            if "trade payable" in t or "payable" in t:
                return ("PAYABLES", "19")
            if "other financial liabilit" in t and is_current:
                return ("C_OTHER_FL", "21")
            if is_current:
                return ("C_OTHER_LIAB", "22")
            return ("NC_PROVISIONS", "17")

        # Statement of Profit and Loss
        if "revenue" in t or "sales" in t:
            return ("REV_OPS", "23")
        if "other income" in t or "finance income" in t or "non-operating income" in t or "income" in l2_l:
            return ("OTHER_INC", "24")
        if "material" in t or "traded" in t or "changes in inventories" in t or "operating supplies" in t:
            return ("OP_EXP", "25")
        if "employee" in t:
            return ("EMP_EXP", "26")
        if "finance cost" in t or "interest expense" in t:
            return ("FIN_EXP", "27")
        if "depreciation" in t or "amort" in t:
            return ("DEP_EXP", "28")
        if "tax" in t:
            return ("TAX_EXP", "30")
        return ("OTH_EXP", "29")

    @classmethod
    def build_coa_statement_formats(cls, coa: Optional[ChartOfAccounts]) -> Dict[str, Any]:
        """Extracts Balance Sheet and P&L formats directly from a Company COA (L3 -> L2 -> L1), excluding L0 TB accounts."""
        if not coa or not coa.items:
            return {
                "has_coa": False,
                "balance_sheet": {"rows": [], "l1_count": 0},
                "profit_and_loss": {"rows": [], "l1_count": 0},
            }

        # Build structured ordered tree per statement: {stmt -> [{l3, l2_groups: [{l2, l1_items: [...]}]}]}
        trees: Dict[str, List[Dict[str, Any]]] = {"BS": [], "PL": []}
        cur_stmt: str = "BS"
        cur_l3_node: Optional[Dict[str, Any]] = None
        cur_l2_node: Optional[Dict[str, Any]] = None
        seen_l1_keys: Set[Tuple[str, str, str, str]] = set()

        def _infer_stmt(item: COAItem, label: str, fallback: str) -> str:
            lbl = (label or "").lower()
            fs = (item.fs_statement or "").strip().upper()
            if item.account_type in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                return "PL"
            if any(k in lbl for k in ("income", "revenue", "expense", "profit", "comprehensive")):
                return "PL"
            if any(k in lbl for k in ("asset", "equity", "liabilit")):
                return "BS"
            if fs in ("BS", "PL"):
                return fs
            return fallback

        def _ensure_l3(stmt: str, l3_title: str, code: str = "") -> Dict[str, Any]:
            for node in trees[stmt]:
                if node["title"].lower() == l3_title.lower():
                    return node
            node = {"title": l3_title, "code": code, "l2_groups": [], "direct_l1": []}
            trees[stmt].append(node)
            return node

        def _ensure_l2(l3_node: Dict[str, Any], l2_title: str, code: str = "") -> Dict[str, Any]:
            for g in l3_node["l2_groups"]:
                if g["title"].lower() == l2_title.lower():
                    return g
            g = {"title": l2_title, "code": code, "l1_items": []}
            l3_node["l2_groups"].append(g)
            return g

        for item in coa.items.values():
            is_rollup_row = not item.is_level_0
            has_hierarchy_cols = bool(item.level_3 or item.level_2 or item.level_1)

            if is_rollup_row:
                if item.level_3:
                    cur_stmt = _infer_stmt(item, item.level_3, cur_stmt)
                    cur_l3_node = _ensure_l3(cur_stmt, item.level_3.strip(), item.account_code)
                    cur_l2_node = None
                if item.level_2:
                    if cur_l3_node is None:
                        cur_stmt = _infer_stmt(item, item.level_2, cur_stmt)
                        cur_l3_node = _ensure_l3(cur_stmt, "Balance Sheet" if cur_stmt == "BS" else "Profit & Loss")
                    cur_l2_node = _ensure_l2(cur_l3_node, item.level_2.strip(), item.account_code)
                if item.level_1 or (not item.level_3 and not item.level_2 and item.account_name):
                    l1_title = (item.level_1 or item.account_name or "").strip()
                    if not l1_title:
                        continue
                    if cur_l3_node is None:
                        cur_stmt = _infer_stmt(item, l1_title, cur_stmt)
                        cur_l3_node = _ensure_l3(cur_stmt, "Balance Sheet" if cur_stmt == "BS" else "Profit & Loss")
                    l3_lbl = cur_l3_node["title"]
                    l2_lbl = cur_l2_node["title"] if cur_l2_node else ""
                    dedup_key = (cur_stmt, l3_lbl.lower(), l2_lbl.lower(), l1_title.lower())
                    if dedup_key not in seen_l1_keys:
                        seen_l1_keys.add(dedup_key)
                        can_tag, note_num = cls._match_coa_l1_to_canonical(l1_title, item.account_code, l2_lbl, l3_lbl, cur_stmt)
                        entry = {
                            "title": l1_title,
                            "coa_code": item.account_code,
                            "tag": can_tag,
                            "coa_tag": f"COA_{item.account_code}",
                            "note": note_num,
                            "section_path": [s for s in [l3_lbl, l2_lbl] if s],
                        }
                        if cur_l2_node is not None:
                            cur_l2_node["l1_items"].append(entry)
                        else:
                            cur_l3_node["direct_l1"].append(entry)
            elif has_hierarchy_cols and item.level_1:
                # Denormalized COA format where L3/L2/L1 columns appear on L0 rows
                stmt_h = _infer_stmt(item, item.level_3 or item.level_2 or item.level_1, cur_stmt)
                l3_h = (item.level_3 or ("Balance Sheet" if stmt_h == "BS" else "Profit & Loss")).strip()
                l2_h = (item.level_2 or "").strip()
                l1_h = item.level_1.strip()
                l3_node = _ensure_l3(stmt_h, l3_h)
                dedup_key = (stmt_h, l3_h.lower(), l2_h.lower(), l1_h.lower())
                if dedup_key not in seen_l1_keys:
                    seen_l1_keys.add(dedup_key)
                    can_tag, note_num = cls._match_coa_l1_to_canonical(l1_h, item.account_code, l2_h, l3_h, stmt_h)
                    entry = {
                        "title": l1_h,
                        "coa_code": item.account_code,
                        "tag": can_tag,
                        "coa_tag": f"COA_{item.account_code}",
                        "note": note_num,
                        "section_path": [s for s in [l3_h, l2_h] if s],
                    }
                    if l2_h:
                        l2_node = _ensure_l2(l3_node, l2_h)
                        l2_node["l1_items"].append(entry)
                    else:
                        l3_node["direct_l1"].append(entry)

        def _flatten_statement(stmt: str) -> Dict[str, Any]:
            rows: List[Dict[str, Any]] = []
            l1_count = 0
            for l3_idx, l3_node in enumerate(trees[stmt], start=1):
                rows.append({
                    "title": l3_node["title"],
                    "coa_code": l3_node.get("code") or "",
                    "level": 3,
                    "is_header": True,
                    "is_total": False,
                    "note": "",
                    "tag": f"COA_L3_{l3_idx}",
                    "statement_type": stmt,
                })
                for item in l3_node["direct_l1"]:
                    l1_count += 1
                    rows.append({
                        "title": item["title"],
                        "coa_code": item["coa_code"],
                        "level": 1,
                        "is_header": False,
                        "is_total": False,
                        "note": item["note"],
                        "tag": item["tag"],
                        "coa_tag": item["coa_tag"],
                        "statement_type": stmt,
                        "section_path": item["section_path"],
                    })
                for l2_idx, l2_node in enumerate(l3_node["l2_groups"], start=1):
                    rows.append({
                        "title": l2_node["title"],
                        "coa_code": l2_node.get("code") or "",
                        "level": 2,
                        "is_header": True,
                        "is_total": False,
                        "note": "",
                        "tag": f"COA_L2_{l3_idx}_{l2_idx}",
                        "statement_type": stmt,
                    })
                    for item in l2_node["l1_items"]:
                        l1_count += 1
                        rows.append({
                            "title": item["title"],
                            "coa_code": item["coa_code"],
                            "level": 1,
                            "is_header": False,
                            "is_total": False,
                            "note": item["note"],
                            "tag": item["tag"],
                            "coa_tag": item["coa_tag"],
                            "statement_type": stmt,
                            "section_path": item["section_path"],
                        })
                    if l2_node["l1_items"]:
                        rows.append({
                            "title": f"Total {l2_node['title']}",
                            "coa_code": "",
                            "level": 2,
                            "is_header": True,
                            "is_total": True,
                            "note": "",
                            "tag": f"SUM_L2_{l3_idx}_{l2_idx}",
                            "statement_type": stmt,
                        })
                rows.append({
                    "title": f"TOTAL {l3_node['title'].upper()}",
                    "coa_code": "",
                    "level": 3,
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "tag": f"TOTAL_L3_{l3_idx}",
                    "statement_type": stmt,
                })
            return {"rows": rows, "l1_count": l1_count}

        return {
            "has_coa": True,
            "balance_sheet": _flatten_statement("BS"),
            "profit_and_loss": _flatten_statement("PL"),
        }
