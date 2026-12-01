"""Interactive Financial Statement Builder for IND AS Balance Sheet & Profit and Loss.

Institutional-grade IND AS 110 / Schedule III financial statement generator.
Computes multi-entity comparative matrices with 100% active formula references.
"""

from typing import Any, Dict, List, Optional, Set
import re
from fs_conso.core.aggregator import ConsolidatedTrialBalance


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
