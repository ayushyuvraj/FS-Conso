"""Interactive Financial Statement Builder for IND AS Balance Sheet & Profit and Loss.

Institutional-grade IND AS 110 / Schedule III financial statement generator.
Computes multi-entity comparative matrices with 100% active formula references.
"""

from typing import Any, Dict, List, Optional, Set, Tuple
import re
from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.core.statement_formula import StatementFormulaEngine
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.statement_format import FormatRowSpec, StatementFormatBlueprint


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
        {"statement_type": "BS", "note_number": "1A", "line_item_tag": "CWIP", "line_item_title": "Capital work-in-progress", "section_path": ["Balance Sheet", "Assets", "Non-Current Assets"]},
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

    @staticmethod
    def _resolve_note_number(
        tag_out: str,
        coa_code: str,
        default_note: str,
        note_number_overrides: Optional[Dict[str, str]],
    ) -> str:
        """Resolves note number from explicit sequence overrides when provided, else default_note."""
        if not note_number_overrides:
            return default_note
        for key in (tag_out, f"COA_{coa_code}" if coa_code else "", coa_code):
            if key and key in note_number_overrides:
                return str(note_number_overrides[key] or "")
        return default_note

    @classmethod
    def build_coa_note_catalog(cls, coa: Optional[ChartOfAccounts]) -> List[Dict[str, Any]]:
        """Returns every distinct BS & P&L statement line item in the Company COA (falling back to NOTE_HIERARCHY_SECTIONS if flat)."""
        if not coa:
            return cls.get_note_catalog()
        tree = coa.get_hierarchy_tree()
        if not tree.get("has_hierarchy"):
            return cls.get_note_catalog()
        formats = cls.build_coa_statement_formats(coa)
        catalog: List[Dict[str, Any]] = []
        seen_tags: Set[str] = set()
        for stmt_key, fmt_key in (("BS", "balance_sheet"), ("PL", "profit_and_loss")):
            rows = (formats.get(fmt_key) or {}).get("rows") or []
            for r in rows:
                if r.get("is_header") or r.get("is_total") or r.get("is_pat_link"):
                    continue
                tag = str(r.get("tag") or "").strip()
                if not tag or tag in seen_tags:
                    continue
                seen_tags.add(tag)
                catalog.append({
                    "statement_type": stmt_key,
                    "note_number": str(r.get("note") or ""),
                    "line_item_tag": tag,
                    "coa_code": str(r.get("coa_code") or ""),
                    "line_item_title": r.get("title") or tag,
                    "section_path": list(r.get("section_path") or ([stmt_key])),
                })
        return catalog or cls.get_note_catalog()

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
        res["pre_audit_net"] = 0.0
        res["transactional_adjustments"] = 0.0
        res["presentational_reclass"] = 0.0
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
                    ent_je = float((getattr(row, "entity_journal_adjustments", None) or {}).get(ec, 0.0) or 0.0)
                    res[f"{ec} Elim"] += elim_val
                    res[f"{ec}_elim"] += elim_val
                    res[f"{ec}_net"] += (val + elim_val + ent_je)

                res["total_entities"] += row.total_entities
                tot_elim = float(getattr(row, "eliminations", None) or getattr(row, "eliminations_total", 0.0) or 0.0)
                adj_val = float(getattr(row, "adjustments", 0.0) or 0.0)
                res["total_eliminations"] += (tot_elim + adj_val)
                res["eliminations"] += (tot_elim + adj_val)
                conso_tot = float(getattr(row, "consolidated_total", None) or getattr(row, "consolidated_net", 0.0) or 0.0)
                pre_raw = getattr(row, "pre_audit_consolidated_total", None)
                res["pre_audit_net"] += float(pre_raw if pre_raw is not None else conso_tot)
                res["transactional_adjustments"] += float(getattr(row, "transactional_adjustments", 0.0) or 0.0)
                res["presentational_reclass"] += float(getattr(row, "presentational_reclass", 0.0) or 0.0)
                res["consolidated_net"] += conso_tot

        # Populate uppercase / display-friendly aliases
        res["Total Entities"] = res["total_entities"]
        res["Total Eliminations"] = res["total_eliminations"]
        res["Pre-Audit"] = res["pre_audit_net"]
        res["Trans. Adj"] = res["transactional_adjustments"]
        res["Reclass"] = res["presentational_reclass"]
        res["Consolidated Net"] = res["consolidated_net"]

        # Format presentation values according to IND AS rules:
        credit_tags = {
            "EQUITY_CAPITAL", "OTHER_EQUITY", "FCTR", "NCI",
            "NC_BORROWINGS", "NC_LEASE", "NC_PROVISIONS",
            "C_BORROWINGS", "PAYABLES", "C_LEASE", "C_OTHER_FL",
            "OPERATING_REV", "OTHER_INCOME",
        }
        je_keys = {
            "transactional_adjustments", "Trans. Adj",
            "presentational_reclass", "Reclass",
        }
        out = {}
        for k, v in res.items():
            if k in je_keys:
                signed_je = -v if tag in credit_tags else v
                out[k] = round(signed_je if signed_je != 0.0 else 0.0, 2)
            elif tag in ("OTHER_EQUITY", "FCTR"):
                out[k] = round(-v if v != 0.0 else 0.0, 2)
            else:
                out[k] = round(abs(v), 2)
        if "Consolidated Net" in out and "Trans. Adj" in out and "Reclass" in out:
            out["Pre-Audit"] = round(out["Consolidated Net"] - out["Trans. Adj"] - out["Reclass"], 2)
            out["pre_audit_net"] = out["Pre-Audit"]

        return out

    @staticmethod
    def _build_tb_row_index(conso_tb: ConsolidatedTrialBalance) -> Dict[str, List[Any]]:
        idx: Dict[str, List[Any]] = {}
        for row in (conso_tb.rows or []):
            code = (row.account_code or "").strip()
            idx.setdefault(code, []).append(row)
        return idx

    @classmethod
    def _sum_exact_codes(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        target_codes: Set[str],
        negate: bool = False,
        row_index: Optional[Dict[str, List[Any]]] = None,
    ) -> Dict[str, float]:
        """Sums Consolidated_TB rows strictly matching exact Group COA codes with signed IND AS presentation."""
        entities = conso_tb.entity_codes
        res: Dict[str, float] = {ec: 0.0 for ec in entities}
        res["total_entities"] = 0.0
        for ec in entities:
            res[f"{ec} Elim"] = 0.0
            res[f"{ec}_elim"] = 0.0
            res[f"{ec}_net"] = 0.0
        res["total_eliminations"] = 0.0
        res["eliminations"] = 0.0
        res["pre_audit_net"] = 0.0
        res["transactional_adjustments"] = 0.0
        res["presentational_reclass"] = 0.0
        res["consolidated_net"] = 0.0

        sign = -1.0 if negate else 1.0
        if row_index is not None:
            matched_rows = []
            for tc in target_codes:
                matched_rows.extend(row_index.get((tc or "").strip(), ()))
        else:
            matched_rows = [
                row for row in conso_tb.rows
                if (row.account_code or "").strip() in target_codes
            ]
        for row in matched_rows:
            for ec in entities:
                val = float(row.entity_translated_amounts.get(ec, 0.0) or 0.0) * sign
                elim_val = float((row.entity_eliminations or {}).get(ec, 0.0) or 0.0) * sign
                ent_je = float((getattr(row, "entity_journal_adjustments", None) or {}).get(ec, 0.0) or 0.0) * sign
                res[ec] += val
                res[f"{ec} Elim"] += elim_val
                res[f"{ec}_elim"] += elim_val
                res[f"{ec}_net"] += (val + elim_val + ent_je)

            res["total_entities"] += float(row.total_entities or 0.0) * sign
            tot_elim = float(getattr(row, "eliminations", 0.0) or 0.0) * sign
            adj_val = float(getattr(row, "adjustments", 0.0) or 0.0) * sign
            je_trans = float(getattr(row, "transactional_adjustments", 0.0) or 0.0) * sign
            je_reclass = float(getattr(row, "presentational_reclass", 0.0) or 0.0) * sign
            conso_tot = float(getattr(row, "consolidated_total", 0.0) or 0.0) * sign
            pre_raw = getattr(row, "pre_audit_consolidated_total", None)
            pre_tot = float(pre_raw * sign if pre_raw is not None else conso_tot)
            res["total_eliminations"] += (tot_elim + adj_val)
            res["eliminations"] += (tot_elim + adj_val)
            res["pre_audit_net"] += pre_tot
            res["transactional_adjustments"] += je_trans
            res["presentational_reclass"] += je_reclass
            res["consolidated_net"] += conso_tot

        out = {k: round(v, 2) for k, v in res.items()}
        out["Total Entities"] = out["total_entities"]
        out["Total Eliminations"] = out["total_eliminations"]
        out["Pre-Audit"] = out["pre_audit_net"]
        out["Trans. Adj"] = out["transactional_adjustments"]
        out["Reclass"] = out["presentational_reclass"]
        out["Consolidated Net"] = out["consolidated_net"]
        return out

    @staticmethod
    def _empty_accum(entities: List[str]) -> Dict[str, float]:
        keys = (
            list(entities)
            + ["total_entities", "Total Entities"]
            + [f"{ec} Elim" for ec in entities]
            + [f"{ec}_elim" for ec in entities]
            + [f"{ec}_net" for ec in entities]
            + [
                "total_eliminations", "Total Eliminations", "eliminations",
                "pre_audit_net", "Pre-Audit",
                "transactional_adjustments", "Trans. Adj",
                "presentational_reclass", "Reclass",
                "consolidated_net", "Consolidated Net",
            ]
        )
        return {k: 0.0 for k in keys}

    @staticmethod
    def _add_accum(acc: Dict[str, float], vals: Dict[str, float], sign: float = 1.0) -> None:
        for k in acc:
            acc[k] += float(vals.get(k, 0.0) or 0.0) * sign

    @classmethod
    def _compute_coa_pat_vals(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: ChartOfAccounts,
    ) -> Dict[str, float]:
        """Computes net Profit / (Loss) for the period directly from all PL accounts in Consolidated_TB."""
        tree = coa._get_hierarchy_tree_cached()
        l0_meta = tree.get("l0_to_meta", {})
        pl_codes: Set[str] = set()
        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            meta = l0_meta.get(code)
            if meta:
                if meta.get("fs_statement") == "PL":
                    pl_codes.add(code)
            else:
                eff = coa.get_effective_classification(code)
                if eff is None:
                    eff, _ = ChartOfAccounts._infer_classification_from_labels(row.account_description or "", None, code)
                if eff in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                    pl_codes.add(code)
        # In Consolidated_TB, Income is negative (-) and Expense is positive (+), so PAT = -sum(PL)
        return cls._sum_exact_codes(conso_tb, pl_codes, negate=True, row_index=cls._build_tb_row_index(conso_tb))

    @staticmethod
    def _has_post_audit_columns(conso_tb: ConsolidatedTrialBalance) -> bool:
        return any(
            getattr(r, "pre_audit_consolidated_total", None) is not None
            or abs(float(getattr(r, "transactional_adjustments", 0.0) or 0.0)) > 0.001
            or abs(float(getattr(r, "presentational_reclass", 0.0) or 0.0)) > 0.001
            for r in (conso_tb.rows or [])
        )

    @classmethod
    def _unique_row_tag(
        cls,
        can_tag: str,
        coa_code: str,
        used_canonical_tags: Set[str],
        used_tags_out: Set[str],
        counter_ref: List[int],
    ) -> str:
        if can_tag not in used_canonical_tags and can_tag not in used_tags_out:
            used_canonical_tags.add(can_tag)
            used_tags_out.add(can_tag)
            return can_tag
        used_canonical_tags.add(can_tag)
        base = f"COA_{coa_code}" if coa_code else f"COA_{can_tag}"
        cand = base
        while cand in used_tags_out:
            counter_ref[0] += 1
            cand = f"{base}_{counter_ref[0]}"
        used_tags_out.add(cand)
        return cand

    @classmethod
    def _compute_coa_pat_ownership_vals(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: ChartOfAccounts,
        entity_hierarchy: Optional[EntityHierarchy] = None,
    ) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
        """Computes total PAT and splits it cleanly into Owners' share vs NCI share across all columns."""
        pat_total = cls._compute_coa_pat_vals(conso_tb, coa)
        entities = conso_tb.entity_codes
        pat_nci = cls._empty_accum(entities)

        has_partial_nci = False
        nci_pct_by_ent: Dict[str, float] = {}
        if entity_hierarchy and getattr(entity_hierarchy, "entities", None):
            for ec in entities:
                le = entity_hierarchy.get_entity(ec)
                if le and not le.is_parent:
                    pct = float(getattr(le, "nci_percentage", 0.0) or 0.0)
                    if pct > 1.0:
                        pct /= 100.0
                    pct = max(0.0, min(1.0, pct))
                    if pct > 0.0001:
                        has_partial_nci = True
                    nci_pct_by_ent[ec] = pct
                else:
                    nci_pct_by_ent[ec] = 0.0

        if has_partial_nci:
            tot_ent_nci = 0.0
            tot_elim_nci = 0.0
            for ec in entities:
                pct = nci_pct_by_ent.get(ec, 0.0)
                if pct <= 0.0001:
                    continue
                val_ec = round(float(pat_total.get(ec, 0.0) or 0.0) * pct, 2)
                val_elim = round(float(pat_total.get(f"{ec} Elim", 0.0) or 0.0) * pct, 2)
                pat_nci[ec] = val_ec
                pat_nci[f"{ec} Elim"] = val_elim
                pat_nci[f"{ec}_elim"] = val_elim
                pat_nci[f"{ec}_net"] = round(val_ec + val_elim, 2)
                tot_ent_nci += val_ec
                tot_elim_nci += val_elim

            tot_ent_nci = round(tot_ent_nci, 2)
            tot_elim_nci = round(tot_elim_nci, 2)
            conso_nci = round(tot_ent_nci + tot_elim_nci, 2)
            pat_base_pre = float(pat_total.get("pre_audit_net", 0.0) or 0.0)
            pat_base_net = float(pat_total.get("consolidated_net", 0.0) or 0.0)
            trans_diff = round(float(pat_total.get("transactional_adjustments", 0.0) or 0.0), 2)
            reclass_diff = round(float(pat_total.get("presentational_reclass", 0.0) or 0.0), 2)
            eff_nci_ratio = (conso_nci / pat_base_pre) if abs(pat_base_pre) > 0.01 else 0.0
            nci_trans = round(trans_diff * eff_nci_ratio, 2) if abs(trans_diff) > 0.005 else 0.0
            nci_reclass = round(reclass_diff * eff_nci_ratio, 2) if abs(reclass_diff) > 0.005 else 0.0
            pat_nci["total_entities"] = tot_ent_nci
            pat_nci["Total Entities"] = tot_ent_nci
            pat_nci["total_eliminations"] = tot_elim_nci
            pat_nci["Total Eliminations"] = tot_elim_nci
            pat_nci["eliminations"] = tot_elim_nci
            pat_nci["pre_audit_net"] = conso_nci
            pat_nci["Pre-Audit"] = conso_nci
            pat_nci["transactional_adjustments"] = nci_trans
            pat_nci["Trans. Adj"] = nci_trans
            pat_nci["presentational_reclass"] = nci_reclass
            pat_nci["Reclass"] = nci_reclass
            pat_nci["consolidated_net"] = round(conso_nci + nci_trans + nci_reclass, 2)
            pat_nci["Consolidated Net"] = pat_nci["consolidated_net"]
            if abs(pat_base_net) < 0.005 and abs(pat_base_pre) < 0.005:
                pat_nci = cls._empty_accum(entities)

        pat_owners: Dict[str, float] = {}
        for k, tot_v in pat_total.items():
            pat_owners[k] = round(float(tot_v or 0.0) - float(pat_nci.get(k, 0.0) or 0.0), 2)
        return pat_total, pat_owners, pat_nci

    @staticmethod
    def _format_total_title(title: str, is_root: bool = False, is_profit_subtotal: bool = False) -> str:
        clean = (title or "").strip()
        if is_profit_subtotal:
            return clean
        if clean.lower().startswith("total "):
            return clean.upper() if is_root else clean
        return f"TOTAL {clean.upper()}" if is_root else f"Total {clean}"

    @staticmethod
    def _is_pl_profit_subtotal_title(title: str) -> bool:
        tl = (title or "").strip().lower()
        if "attributable to" in tl:
            return False
        return any(
            k in tl
            for k in (
                "profit for the year",
                "profit / (loss)",
                "profit/(loss)",
                "profit after tax",
                "profit before tax",
                "profit before ",
                "loss for the",
                "total comprehensive income",
            )
        )

    @classmethod
    def _subtree_mixes_income_and_expense(cls, node: Dict[str, Any]) -> bool:
        has_inc = False
        has_exp = False

        def _scan(nd: Dict[str, Any]) -> None:
            nonlocal has_inc, has_exp
            tl = (nd.get("title") or "").strip().lower()
            at = str(nd.get("account_type") or "")
            if not (nd.get("children") or []):
                if at == "Income" or (("income" in tl or "revenue" in tl) and "tax" not in tl and "comprehensive" not in tl):
                    has_inc = True
                elif at == "Expense" or "expense" in tl or "cost" in tl or "tax" in tl:
                    has_exp = True
            else:
                if ("income" in tl or "revenue" in tl) and "tax" not in tl and "comprehensive" not in tl and not cls._is_pl_profit_subtotal_title(tl):
                    has_inc = True
                elif ("expense" in tl or "tax" in tl) and not cls._is_pl_profit_subtotal_title(tl):
                    has_exp = True
                for ch in (nd.get("children") or []):
                    _scan(ch)

        for c in (node.get("children") or []):
            _scan(c)
        return has_inc and has_exp

    @classmethod
    def _classify_pl_node_role(cls, node: Dict[str, Any]) -> str:
        tl = (node.get("title") or "").strip().lower()
        cls_str = str(node.get("account_type") or "")
        children = node.get("children") or []
        if "comprehensive" in tl or bool(re.search(r"\boci\b", tl)) or cls_str == "OCI":
            return "OCI"
        if children and cls._subtree_mixes_income_and_expense(node):
            return "PROFIT_SUBTOTAL"
        if cls._is_income_tax_l1(tl) or ("tax" in tl and "before tax" not in tl and "after tax" not in tl):
            return "TAX"
        if ("income" in tl or "revenue" in tl or cls_str == "Income") and "tax" not in tl and "share of" not in tl and not cls._is_pl_profit_subtotal_title(tl):
            return "INCOME"
        return "EXPENSE"

    @classmethod
    def _build_coa_driven_balance_sheet(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: ChartOfAccounts,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
        rollup_total_placement: str = "bottom",
        entity_hierarchy: Optional[EntityHierarchy] = None,
    ) -> Dict[str, Any]:
        """Builds a 100% COA-driven IND AS Consolidated Balance Sheet across arbitrary N hierarchy levels."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

        tree = coa.get_hierarchy_tree()
        bs_tree = tree.get("nlevel_BS") or []
        l0_meta = tree.get("l0_to_meta", {})
        row_index = cls._build_tb_row_index(conso_tb)

        def _collect_l0s(nodes: List[Dict[str, Any]], out: Set[str]) -> None:
            for nd in nodes:
                out.update(nd.get("direct_l0_codes") or [])
                _collect_l0s(nd.get("children") or [], out)

        def _collect_leaf_nodes(nodes: List[Dict[str, Any]], out: List[Dict[str, Any]]) -> None:
            for nd in nodes:
                if not (nd.get("children") or []):
                    out.append(nd)
                else:
                    _collect_leaf_nodes(nd.get("children") or [], out)

        assigned_codes: Set[str] = set()
        _collect_l0s(bs_tree, assigned_codes)

        # Slot any unassigned BS/OCI Consolidated_TB accounts (e.g. Capital Reserve E210103, FCTR O620102)
        unassigned_rows: List[Tuple[str, str, str]] = []
        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            if code in assigned_codes:
                continue
            meta = l0_meta.get(code)
            if meta and meta.get("fs_statement") == "PL":
                continue
            eff = coa.get_effective_classification(code)
            if eff is None:
                eff, _ = ChartOfAccounts._infer_classification_from_labels(row.account_description or "", None, code)
            if eff in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                continue
            c_key = eff.value if eff else "Equity"
            unassigned_rows.append((code, (row.account_description or "").strip(), c_key))

        def _is_nci_label(text: str) -> bool:
            tl = (text or "").lower()
            if "attributable to owners" in tl or "other equity" in tl:
                return False
            return (
                "non-controlling" in tl
                or "non controlling" in tl
                or "minority interest" in tl
                or bool(re.search(r"\bnci\b", tl))
            )

        leaf_nodes_by_top: Dict[int, List[Dict[str, Any]]] = {}
        for top_nd in bs_tree:
            lnodes: List[Dict[str, Any]] = []
            _collect_leaf_nodes([top_nd], lnodes)
            leaf_nodes_by_top[id(top_nd)] = lnodes

        def _attach_unassigned_bs(code: str, desc: str, cls_key: str) -> None:
            desc_l = desc.lower()
            code_l = code.lower()
            is_nci_acct = _is_nci_label(desc_l)
            best_target = None
            best_score = -1000
            for top_nd in bs_tree:
                top_title_l = top_nd["title"].lower()
                if top_nd.get("account_type") != cls_key and cls_key.lower() not in top_title_l and not (
                    cls_key == "Equity" and ("comprehensive" in top_title_l or bool(re.search(r"\boci\b", top_title_l)))
                ):
                    continue
                leaf_nodes = leaf_nodes_by_top.get(id(top_nd), [])
                for x in leaf_nodes:
                    score = 0
                    xt = x["title"].lower()
                    xc = str(x.get("code") or "").lower()
                    target_is_nci = _is_nci_label(xt) or _is_nci_label(top_title_l)
                    if target_is_nci != is_nci_acct:
                        score -= 100
                    l0s = x.get("direct_l0_codes") or []
                    if any(lc.lower().startswith(code_l) or code_l.startswith(lc.lower()[:5]) for lc in l0s if len(lc) >= 4):
                        score += 10
                    if xc and len(code_l) >= 5 and (xc.startswith(code_l[:4]) or xc.startswith(code_l[1:5])):
                        score += 8
                    if desc_l and (desc_l in xt or xt in desc_l or any(w in xt for w in desc_l.split() if len(w) > 3)):
                        score += 6
                    if any(k in xt for k in ("other reserve", "other equity", "other non-current", "other current", "other")):
                        score += 1
                    if score > best_score:
                        best_score = score
                        best_target = x
            if best_target is not None and code not in best_target["direct_l0_codes"]:
                best_target["direct_l0_codes"].append(code)

        for u_code, u_desc, u_cls in unassigned_rows:
            _attach_unassigned_bs(u_code, u_desc, u_cls)

        pat_vals, pat_owners_vals, pat_nci_vals = cls._compute_coa_pat_ownership_vals(
            conso_tb, coa, entity_hierarchy=entity_hierarchy
        )
        has_nonzero_nci_pat = any(abs(float(v or 0.0)) >= 0.005 for v in pat_nci_vals.values())
        computed_rows: List[Dict[str, Any]] = []
        used_canonical_tags: Set[str] = set()
        used_tags_out: Set[str] = set()
        tag_counter = [0]
        l3_totals_by_type: Dict[str, Dict[str, float]] = {
            "Asset": cls._empty_accum(entities),
            "Equity": cls._empty_accum(entities),
            "Liability": cls._empty_accum(entities),
        }
        pat_injected = False
        pat_nci_injected = False
        is_top_inline = (rollup_total_placement == "top_inline")

        def _classify_bs_node(title: str, cls_str: str, parent_bucket: str, children: List[Dict[str, Any]]) -> str:
            tl = (title or "").lower().strip()
            # Detect whole-statement wrapper (e.g. "Statement of Financial Position" containing both Assets & Eq/Liab)
            if ("statement of financial position" in tl or tl == "balance sheet") and children:
                return "STATEMENT_ROOT"
            if "equity" in tl and "liabilit" in tl:
                return "EQUITY_AND_LIAB"
            # When already inside a concrete Asset/Equity/Liability section, preserve parent accounting nature
            if parent_bucket in ("Asset", "Equity", "Liability"):
                return parent_bucket
            if (
                ("equity" in tl and "liabilit" not in tl and "equity accounted" not in tl and "equity instrument" not in tl)
                or "comprehensive" in tl
                or bool(re.search(r"\boci\b", tl))
            ):
                return "Equity"
            if "liabilit" in tl:
                return "Liability"
            if "asset" in tl:
                return "Asset"
            if cls_str in ("Equity", "Liability", "Asset"):
                return cls_str
            return "Asset"

        def _make_leaf_row(node: Dict[str, Any], top_cls: str, ancestors: List[str]) -> Tuple[Dict[str, Any], Dict[str, float]]:
            l3_title = ancestors[0] if ancestors else node["title"]
            l2_title = ancestors[-1] if len(ancestors) >= 2 else (ancestors[0] if len(ancestors) == 1 else "")
            node_code = str(node.get("code") or "")
            can_tag, default_note = cls._match_coa_l1_to_canonical(
                node["title"], node_code, l2_title, l3_title, "BS", legacy_note_mode=legacy_note_mode
            )
            tag_out = cls._unique_row_tag(can_tag, node_code, used_canonical_tags, used_tags_out, tag_counter)
            note_num = cls._resolve_note_number(tag_out, node_code, default_note, note_number_overrides)
            negate = top_cls in ("Liability", "Equity")
            codes = list(node.get("direct_l0_codes") or [])
            vals = cls._sum_exact_codes(conso_tb, set(codes), negate=negate, row_index=row_index)
            row_dict = {
                "title": node["title"],
                "coa_code": node_code,
                "level": node.get("level", 1),
                "l0_codes": codes,
                "negate_presentation": negate,
                "is_header": False,
                "is_total": False,
                "note": note_num,
                "formula": "=SUMIFS(Consolidated_TB!{col}, ...)",
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": "BS",
                "section_path": ["Balance Sheet"] + list(ancestors),
                "values": vals,
            }
            return row_dict, vals

        def _inject_pat_row(target_accum: Dict[str, float], section_ancestors: List[str]) -> None:
            nonlocal pat_injected
            if pat_injected:
                return
            pat_injected = True
            computed_rows.append({
                "title": "Current Year Profit / (Loss)",
                "coa_code": "",
                "l0_codes": [],
                "is_pat_link": True,
                "is_header": False,
                "is_total": False,
                "note": "",
                "formula": "=Profit_and_Loss!PAT",
                "tag": "CURRENT_YEAR_PAT",
                "statement_type": "BS",
                "section_path": ["Balance Sheet"] + list(section_ancestors),
                "values": dict(pat_owners_vals),
            })
            cls._add_accum(target_accum, pat_owners_vals)
            cls._add_accum(l3_totals_by_type["Equity"], pat_owners_vals)

        def _inject_pat_nci_row(target_accum: Dict[str, float], section_ancestors: List[str]) -> None:
            nonlocal pat_nci_injected
            if pat_nci_injected or not has_nonzero_nci_pat:
                return
            pat_nci_injected = True
            computed_rows.append({
                "title": "Current Year Profit / (Loss) - NCI",
                "coa_code": "",
                "l0_codes": [],
                "is_pat_link": True,
                "is_header": False,
                "is_total": False,
                "note": "",
                "formula": "=Profit_and_Loss!PAT_NCI",
                "tag": "CURRENT_YEAR_PAT_NCI",
                "statement_type": "BS",
                "section_path": ["Balance Sheet"] + list(section_ancestors),
                "values": dict(pat_nci_vals),
            })
            cls._add_accum(target_accum, pat_nci_vals)
            cls._add_accum(l3_totals_by_type["Equity"], pat_nci_vals)

        def _walk_bs_node(
            node: Dict[str, Any],
            ancestors: List[str],
            parent_bucket: str,
            path_idx: str,
            is_root: bool = False,
            in_nci_section: bool = False,
        ) -> Dict[str, float]:
            children = node.get("children") or []
            direct_l0 = node.get("direct_l0_codes") or []
            title = node["title"]
            title_low = title.lower()
            lvl = int(node.get("level") or 1)
            cls_hint = str(node.get("account_type") or "")
            cur_bucket = _classify_bs_node(title, cls_hint, parent_bucket, children)
            effective_leaf_cls = cur_bucket if cur_bucket in ("Asset", "Equity", "Liability") else (
                parent_bucket if parent_bucket in ("Asset", "Equity", "Liability") else (
                    cls_hint if cls_hint in ("Asset", "Equity", "Liability") else "Asset"
                )
            )
            cur_in_nci = in_nci_section or _is_nci_label(title)

            if not children:
                r_dict, vals = _make_leaf_row(node, effective_leaf_cls, ancestors)
                computed_rows.append(r_dict)
                cls._add_accum(l3_totals_by_type[effective_leaf_cls], vals)
                acc = cls._empty_accum(entities)
                cls._add_accum(acc, vals)
                if (
                    effective_leaf_cls == "Equity"
                    and not cur_in_nci
                    and not pat_injected
                    and ("retained" in title_low or "surplus" in title_low or "accumulated profit" in title_low)
                ):
                    _inject_pat_row(acc, ancestors)
                return acc

            hdr_tag = f"H_L{lvl}_{path_idx}"
            # Whole-statement wrapper (e.g. "Statement of Financial Position") emits only its structural heading row
            if cur_bucket == "STATEMENT_ROOT":
                computed_rows.append({
                    "title": title,
                    "coa_code": node.get("code") or "",
                    "level": lvl,
                    "is_header": True,
                    "is_total": False,
                    "is_inline_total": False,
                    "is_statement_title": True,
                    "note": "",
                    "formula": None,
                    "tag": hdr_tag,
                    "statement_type": "BS",
                    "section_path": ["Balance Sheet"] + list(ancestors) + [title],
                    "values": {},
                })
                node_accum = cls._empty_accum(entities)
                for c_idx, ch in enumerate(children, start=1):
                    ch_acc = _walk_bs_node(ch, ancestors + [title], cur_bucket, f"{path_idx}_{c_idx}", is_root=True, in_nci_section=cur_in_nci)
                    cls._add_accum(node_accum, ch_acc)
                return node_accum

            tl_low = title.lower()
            # In bottom-total mode, avoid duplicating "Total Assets" above "ASSETS" (or "TOTAL TOTAL ASSETS")
            if (
                not is_top_inline
                and not direct_l0
                and tl_low.startswith("total ")
                and len(children) == 1
                and "asset" in tl_low
                and "asset" in (children[0].get("title") or "").lower()
            ):
                return _walk_bs_node(children[0], ancestors, parent_bucket, f"{path_idx}_1", is_root=is_root, in_nci_section=cur_in_nci)

            is_subtotal_wrapper_bs = (not is_top_inline) and (not direct_l0) and tl_low.startswith("total ") and cur_bucket == "EQUITY_AND_LIAB"
            is_top_equity_sec = (cur_bucket == "Equity" and parent_bucket != "Equity")
            is_top_asset_sec = (cur_bucket == "Asset" and parent_bucket != "Asset")
            is_top_liab_sec = (
                cur_bucket == "Liability"
                and parent_bucket != "Liability"
                and "non-current" not in tl_low
                and "non current" not in tl_low
                and "current liabilit" not in tl_low
            )

            if cur_bucket == "EQUITY_AND_LIAB" and "TOTAL_EQUITY_LIAB" not in used_tags_out:
                root_tot_tag = "TOTAL_EQUITY_LIAB"
            elif (is_root or is_top_asset_sec) and cur_bucket == "Asset" and "TOTAL_ASSETS" not in used_tags_out:
                root_tot_tag = "TOTAL_ASSETS"
            elif (is_root or is_top_liab_sec) and cur_bucket == "Liability" and "TOTAL_LIAB" not in used_tags_out:
                root_tot_tag = "TOTAL_LIAB"
            elif (is_root or is_top_equity_sec) and cur_bucket == "Equity" and "SUM_EQUITY" not in used_tags_out:
                root_tot_tag = "SUM_EQUITY"
            elif "non-current assets" in tl_low or "non current assets" in tl_low:
                root_tot_tag = "SUM_NCA"
            elif "current assets" in tl_low:
                root_tot_tag = "SUM_CA"
            elif "non-current liabilities" in tl_low or "non current liabilities" in tl_low:
                root_tot_tag = "SUM_NCL"
            elif "current liabilities" in tl_low:
                root_tot_tag = "SUM_CL"
            else:
                root_tot_tag = f"SUM_L{lvl}_{path_idx}_" + re.sub(r"[^A-Z0-9]+", "_", title.upper()).strip("_")

            # Reserve tag immediately so nested children cannot claim the same canonical total tag
            used_tags_out.add(root_tot_tag)

            hdr_row: Dict[str, Any] = {
                "title": title,
                "coa_code": node.get("code") or "",
                "level": lvl,
                "is_header": True,
                "is_total": False,
                "is_inline_total": is_top_inline,
                "note": "",
                "formula": "=SUM(CHILDREN)" if is_top_inline else None,
                "tag": root_tot_tag if is_top_inline else hdr_tag,
                "statement_type": "BS",
                "section_path": ["Balance Sheet"] + list(ancestors) + [title],
                "values": {},
            }
            if not is_subtotal_wrapper_bs:
                computed_rows.append(hdr_row)

            node_accum = cls._empty_accum(entities)
            if direct_l0:
                d_row, d_vals = _make_leaf_row(
                    {
                        "title": title,
                        "code": node.get("code") or "",
                        "level": lvl,
                        "direct_l0_codes": direct_l0,
                    },
                    effective_leaf_cls,
                    ancestors + [title],
                )
                computed_rows.append(d_row)
                cls._add_accum(l3_totals_by_type[effective_leaf_cls], d_vals)
                cls._add_accum(node_accum, d_vals)

            for c_idx, ch in enumerate(children, start=1):
                ch_acc = _walk_bs_node(ch, ancestors + [title], cur_bucket, f"{path_idx}_{c_idx}", is_root=is_subtotal_wrapper_bs, in_nci_section=cur_in_nci)
                cls._add_accum(node_accum, ch_acc)

            if (
                cur_bucket == "Equity"
                and not cur_in_nci
                and not pat_injected
                and ("other equity" in tl_low or "reserves and surplus" in tl_low or "retained earning" in tl_low)
            ):
                _inject_pat_row(node_accum, ancestors + [title])

            if cur_in_nci and not in_nci_section and not pat_nci_injected and has_nonzero_nci_pat:
                _inject_pat_nci_row(node_accum, ancestors + [title])

            if is_top_equity_sec:
                if not cur_in_nci and not pat_injected:
                    _inject_pat_row(node_accum, ancestors + [title])
                if not pat_nci_injected and has_nonzero_nci_pat:
                    nci_sec_title = "Non-controlling interests"
                    nci_sec_path = ["Balance Sheet"] + list(ancestors) + [title]
                    nci_hdr = {
                        "title": nci_sec_title,
                        "level": max(1, (lvl or 2) - 1),
                        "is_header": True,
                        "is_total": False,
                        "note": "",
                        "formula": "",
                        "tag": "NCI",
                        "statement_type": "BS",
                        "section_path": nci_sec_path,
                        "values": None,
                    }
                    computed_rows.append(nci_hdr)
                    nci_sub_accum = cls._empty_accum(entities)
                    _inject_pat_nci_row(nci_sub_accum, list(ancestors) + [title, nci_sec_title])
                    cls._add_accum(node_accum, nci_sub_accum)
                    rounded_nci = {k: round(v, 2) for k, v in nci_sub_accum.items()}
                    if is_top_inline:
                        nci_hdr["values"] = rounded_nci
                    else:
                        computed_rows.append({
                            "title": f"Total {nci_sec_title}",
                            "level": max(1, (lvl or 2) - 1),
                            "is_header": True,
                            "is_total": True,
                            "note": "",
                            "formula": "=SUM(SECTION_ROWS)",
                            "tag": "TOTAL_NCI",
                            "statement_type": "BS",
                            "section_path": nci_sec_path + [nci_sec_title],
                            "values": rounded_nci,
                        })

            rounded_acc = {k: round(v, 2) for k, v in node_accum.items()}
            if is_top_inline:
                hdr_row["values"] = rounded_acc
            else:
                tot_title = (
                    "TOTAL EQUITY AND LIABILITIES"
                    if root_tot_tag == "TOTAL_EQUITY_LIAB"
                    else cls._format_total_title(title, is_root=(is_root or root_tot_tag in ("TOTAL_ASSETS", "SUM_EQUITY", "TOTAL_LIAB")))
                )
                computed_rows.append({
                    "title": tot_title,
                    "level": lvl,
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(SECTION_ROWS)",
                    "tag": root_tot_tag,
                    "statement_type": "BS",
                    "section_path": ["Balance Sheet"] + list(ancestors) + [title],
                    "values": rounded_acc,
                })
            return node_accum

        for r_idx, root_nd in enumerate(bs_tree, start=1):
            _walk_bs_node(root_nd, [], "", str(r_idx), is_root=True)

        total_eq_liab_vals = cls._empty_accum(entities)
        cls._add_accum(total_eq_liab_vals, l3_totals_by_type["Equity"])
        cls._add_accum(total_eq_liab_vals, l3_totals_by_type["Liability"])
        if "TOTAL_EQUITY_LIAB" not in used_tags_out:
            computed_rows.append({
                "title": "TOTAL EQUITY AND LIABILITIES",
                "is_header": True,
                "is_total": True,
                "note": "",
                "formula": "=TOTAL_EQUITY + TOTAL_LIAB",
                "tag": "TOTAL_EQUITY_LIAB",
                "statement_type": "BS",
                "section_path": ["Balance Sheet"],
                "values": {k: round(v, 2) for k, v in total_eq_liab_vals.items()},
            })

        ta_row = next((r for r in computed_rows if r.get("tag") == "TOTAL_ASSETS"), None)
        tel_row = next((r for r in computed_rows if r.get("tag") == "TOTAL_EQUITY_LIAB"), None)
        total_assets = round(
            float((ta_row.get("values") or {}).get("consolidated_net", 0.0) or 0.0)
            if ta_row is not None
            else l3_totals_by_type["Asset"]["consolidated_net"],
            2,
        )
        total_eq_liab = round(
            float((tel_row.get("values") or {}).get("consolidated_net", 0.0) or 0.0)
            if tel_row is not None
            else total_eq_liab_vals["consolidated_net"],
            2,
        )
        variance = round(abs(total_assets - total_eq_liab), 2)
        return {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": computed_rows,
            "total_assets": total_assets,
            "total_equity_and_liabilities": total_eq_liab,
            "variance": variance,
            "is_balanced": variance < 0.05,
            "is_coa_driven": True,
            "rollup_total_placement": rollup_total_placement,
        }

    @classmethod
    def build_balance_sheet(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: Optional[ChartOfAccounts] = None,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
        rollup_total_placement: str = "bottom",
        format_blueprint: Optional[StatementFormatBlueprint] = None,
    ) -> Dict[str, Any]:
        """Generates IND AS Consolidated Balance Sheet structure (Blueprint-driven or COA-driven)."""
        if format_blueprint is not None and getattr(format_blueprint, "bs_rows", None):
            return cls._build_blueprint_driven_statement(
                conso_tb,
                coa,
                format_blueprint,
                stmt_type="BS",
                entity_hierarchy=entity_hierarchy,
                note_number_overrides=note_number_overrides,
                legacy_note_mode=legacy_note_mode,
            )
        tree = coa.get_hierarchy_tree() if coa is not None else {}
        if coa is not None and tree.get("has_bs_hierarchy"):
            return cls._build_coa_driven_balance_sheet(
                conso_tb,
                coa,
                note_number_overrides=note_number_overrides,
                legacy_note_mode=legacy_note_mode,
                rollup_total_placement=rollup_total_placement,
                entity_hierarchy=entity_hierarchy,
            )
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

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
            resolved_note = cls._resolve_note_number(tag, "", note, note_number_overrides)
            row_dict = {
                "title": title,
                "is_header": is_header,
                "is_total": is_total,
                "note": "" if is_header else resolved_note,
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

    @staticmethod
    def _is_income_tax_l1(l1_title: str, l2_title: str = "") -> bool:
        t = (l1_title or "").strip().lower()
        l2 = (l2_title or "").strip().lower()
        if "tax" not in t:
            return False
        if any(k in t for k in ("income tax", "current tax", "deferred tax", "tax expense", "provision for tax")):
            return True
        if any(k in t for k in ("rates", "property", "municipal", "gst", "vat", "indirect", "stamp", "excise", "customs")):
            return False
        if any(k in l2 for k in ("operating", "admin", "other expense")):
            return False
        return True

    @classmethod
    def _compute_nci_attribution(
        cls,
        pat: Dict[str, float],
        entities: List[str],
        entity_hierarchy: Optional[EntityHierarchy] = None,
        conso_tb: Optional[ConsolidatedTrialBalance] = None,
        coa: Optional[ChartOfAccounts] = None,
    ) -> Tuple[Dict[str, float], Dict[str, float]]:
        """Computes exact PAT attribution to NCI and Owners of the Parent using EntityHierarchy NCI%."""
        nci_vals = cls._empty_accum(entities)
        owners_vals = cls._empty_accum(entities)

        # Compute entity-scoped P&L JE splits by Transactional vs Presentational for NCI
        ent_nci_trans = 0.0
        ent_nci_reclass = 0.0
        if conso_tb is not None and entity_hierarchy is not None:
            l0_meta = coa._get_hierarchy_tree_cached().get("l0_to_meta", {}) if coa else {}
            for row in (conso_tb.rows or []):
                code = (row.account_code or "").strip()
                meta = l0_meta.get(code)
                is_pl = False
                if meta:
                    is_pl = meta.get("fs_statement") == "PL"
                elif coa:
                    eff = coa.get_effective_classification(code)
                    if eff is None:
                        eff, _ = ChartOfAccounts._infer_classification_from_labels(row.account_description or "", None, code)
                    is_pl = eff in (AccountClassification.INCOME, AccountClassification.EXPENSE)
                else:
                    is_pl = code.startswith(("I", "X"))
                if not is_pl:
                    continue
                for ref in (getattr(row, "journal_entry_refs", None) or []):
                    sc = str(ref.get("entity_scope") or "GROUP")
                    if sc == "GROUP":
                        continue
                    ent = entity_hierarchy.get_entity(sc)
                    if ent is None or ent.is_parent:
                        continue
                    nci_pct = float(ent.nci_percentage or 0.0)
                    if nci_pct <= 0:
                        continue
                    # In Consolidated_TB, profit impact is -signed_amount
                    profit_delta = -float(ref.get("signed_amount") or 0.0)
                    if ref.get("entry_type") == "PRESENTATIONAL":
                        ent_nci_reclass += profit_delta * nci_pct
                    else:
                        ent_nci_trans += profit_delta * nci_pct

        tot_nci_entities = 0.0
        tot_nci_elim = 0.0
        tot_nci_net = 0.0
        for ec in entities:
            nci_pct = 0.0
            if entity_hierarchy is not None:
                ent = entity_hierarchy.get_entity(ec)
                if ent is not None and not ent.is_parent:
                    nci_pct = float(ent.nci_percentage or 0.0)
            ec_pat = float(pat.get(ec, 0.0) or 0.0)
            ec_elim_pat = float(pat.get(f"{ec} Elim", 0.0) or 0.0)
            ec_net_pat = float(pat.get(f"{ec}_net", ec_pat + ec_elim_pat) or 0.0)
            ec_nci = round(ec_pat * nci_pct, 2)
            ec_elim_nci = round(ec_elim_pat * nci_pct, 2)
            ec_net_nci = round(ec_net_pat * nci_pct, 2)
            nci_vals[ec] = ec_nci
            nci_vals[f"{ec} Elim"] = ec_elim_nci
            nci_vals[f"{ec}_elim"] = ec_elim_nci
            nci_vals[f"{ec}_net"] = ec_net_nci
            tot_nci_entities += ec_nci
            tot_nci_elim += ec_elim_nci
            tot_nci_net += ec_net_nci

            owners_vals[ec] = round(ec_pat - ec_nci, 2)
            owners_vals[f"{ec} Elim"] = round(ec_elim_pat - ec_elim_nci, 2)
            owners_vals[f"{ec}_elim"] = owners_vals[f"{ec} Elim"]
            owners_vals[f"{ec}_net"] = round(ec_net_pat - ec_net_nci, 2)

        nci_vals["total_entities"] = round(tot_nci_entities, 2)
        nci_vals["Total Entities"] = nci_vals["total_entities"]
        nci_vals["total_eliminations"] = round(tot_nci_elim, 2)
        nci_vals["eliminations"] = nci_vals["total_eliminations"]
        nci_vals["Total Eliminations"] = nci_vals["total_eliminations"]
        nci_vals["transactional_adjustments"] = round(ent_nci_trans, 2)
        nci_vals["Trans. Adj"] = nci_vals["transactional_adjustments"]
        nci_vals["presentational_reclass"] = round(ent_nci_reclass, 2)
        nci_vals["Reclass"] = nci_vals["presentational_reclass"]
        nci_vals["consolidated_net"] = round(tot_nci_net, 2)
        nci_vals["Consolidated Net"] = nci_vals["consolidated_net"]
        nci_vals["pre_audit_net"] = round(nci_vals["consolidated_net"] - nci_vals["transactional_adjustments"] - nci_vals["presentational_reclass"], 2)
        nci_vals["Pre-Audit"] = nci_vals["pre_audit_net"]

        for k in (
            "total_entities", "Total Entities",
            "total_eliminations", "eliminations", "Total Eliminations",
            "pre_audit_net", "Pre-Audit",
            "transactional_adjustments", "Trans. Adj",
            "presentational_reclass", "Reclass",
            "consolidated_net", "Consolidated Net",
        ):
            owners_vals[k] = round(float(pat.get(k, 0.0) or 0.0) - nci_vals[k], 2)

        return nci_vals, owners_vals

    @classmethod
    def _build_coa_driven_profit_and_loss(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: ChartOfAccounts,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        rollup_total_placement: str = "bottom",
    ) -> Dict[str, Any]:
        """Builds a 100% COA-driven IND AS Consolidated Statement of Profit & Loss supporting N-level hierarchies."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

        tree = coa.get_hierarchy_tree()
        pl_tree = tree.get("nlevel_PL") or []
        row_index = cls._build_tb_row_index(conso_tb)
        is_top_inline = (rollup_total_placement == "top_inline")

        # Slot any unassigned PL Consolidated_TB accounts onto matching leaf nodes
        assigned_codes: Set[str] = set()

        def _collect_pl_leaves(nodes: List[Dict[str, Any]], out: List[Dict[str, Any]], in_oci: bool = False) -> None:
            for nd in nodes:
                tl = (nd.get("title") or "").lower()
                nd_oci = in_oci or ("comprehensive" in tl) or bool(re.search(r"\boci\b", tl))
                assigned_codes.update(nd.get("direct_l0_codes") or [])
                if not nd.get("children") or nd.get("direct_l0_codes"):
                    out.append({"node": nd, "is_oci": nd_oci})
                _collect_pl_leaves(nd.get("children") or [], out, nd_oci)

        def _is_income_root(title: str) -> bool:
            tl = (title or "").lower()
            return ("income" in tl or "revenue" in tl) and "tax" not in tl and "comprehensive" not in tl and not re.search(r"\boci\b", tl)

        def _is_oci_root(title: str, cls_str: str = "") -> bool:
            tl = (title or "").lower()
            return "comprehensive" in tl or bool(re.search(r"\boci\b", tl)) or cls_str == "OCI"

        for root_nd in pl_tree:
            root_leaves: List[Dict[str, Any]] = []
            _collect_pl_leaves([root_nd], root_leaves, _is_oci_root(root_nd["title"], root_nd.get("account_type", "")))
            root_nd["_cached_leaves"] = root_leaves

        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            if code in assigned_codes:
                continue
            eff = coa.get_effective_classification(code)
            desc_l = (row.account_description or "").strip().lower()
            is_oci_row = ("comprehensive" in desc_l) or bool(re.search(r"\boci\b", desc_l))
            if eff is None:
                eff, _ = ChartOfAccounts._infer_classification_from_labels(row.account_description or "", None, code)
            if eff not in (AccountClassification.INCOME, AccountClassification.EXPENSE) and not is_oci_row:
                continue
            code_l = code.lower()
            best_target = None
            best_score = -1
            for root_nd in pl_tree:
                r_title = root_nd["title"]
                r_cls = root_nd.get("account_type", "")
                r_is_oci = _is_oci_root(r_title, r_cls)
                r_is_inc = _is_income_root(r_title)
                if is_oci_row and not r_is_oci:
                    continue
                if eff == AccountClassification.INCOME and not is_oci_row and (not r_is_inc or r_is_oci):
                    continue
                if eff == AccountClassification.EXPENSE and not is_oci_row and (r_is_inc or r_is_oci):
                    continue
                for lf in root_nd.get("_cached_leaves", []):
                    nd = lf["node"]
                    score = 0
                    xt = nd["title"].lower()
                    xc = str(nd.get("code") or "").lower()
                    if any(lc.lower().startswith(code_l) or code_l.startswith(lc.lower()[:5]) or code_l in lc.lower() for lc in nd.get("direct_l0_codes", []) if len(lc) >= 4):
                        score += 10
                    if xc and len(code_l) >= 4 and xc.startswith(code_l[:4]):
                        score += 8
                    if desc_l and (desc_l in xt or xt in desc_l or any(w in xt for w in desc_l.split() if len(w) > 4)):
                        score += 6
                    if score > best_score:
                        best_score = score
                        best_target = nd
            if best_target is not None and code not in best_target["direct_l0_codes"]:
                best_target["direct_l0_codes"].append(code)
                assigned_codes.add(code)

        for root_nd in pl_tree:
            root_nd.pop("_cached_leaves", None)

        computed_rows: List[Dict[str, Any]] = []
        used_canonical_tags: Set[str] = set()
        used_tags_out: Set[str] = set()
        tag_counter: List[int] = [0]
        inc_accum = cls._empty_accum(entities)
        exp_accum = cls._empty_accum(entities)
        tax_accum = cls._empty_accum(entities)
        oci_accum = cls._empty_accum(entities)

        def _make_pl_leaf_row(
            node: Dict[str, Any],
            ancestors: List[str],
            negate_pres: bool,
            is_tax: bool = False,
        ) -> Tuple[Dict[str, Any], Dict[str, float]]:
            l3_title = ancestors[0] if ancestors else node["title"]
            l2_title = ancestors[-1] if len(ancestors) >= 2 else (ancestors[0] if len(ancestors) == 1 else "")
            node_code = str(node.get("code") or "")
            can_tag, default_note = cls._match_coa_l1_to_canonical(node["title"], node_code, l2_title, l3_title, "PL")
            if is_tax:
                can_tag = "TAX_EXP"
            tag_out = cls._unique_row_tag(can_tag, node_code, used_canonical_tags, used_tags_out, tag_counter)
            note_num = cls._resolve_note_number(tag_out, node_code, default_note, note_number_overrides)
            codes = list(node.get("direct_l0_codes") or [])
            vals = cls._sum_exact_codes(conso_tb, set(codes), negate=negate_pres, row_index=row_index)
            row_dict = {
                "title": node["title"],
                "coa_code": node_code,
                "level": int(node.get("level") or 1),
                "l0_codes": codes,
                "negate_presentation": negate_pres,
                "is_tax_row": is_tax,
                "is_header": False,
                "is_total": False,
                "note": note_num,
                "formula": "=SUMIFS(Consolidated_TB!{col}, ...)",
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"] + list(ancestors),
                "values": vals,
            }
            return row_dict, vals

        tax_rows_deferred: List[Tuple[Dict[str, Any], Dict[str, float]]] = []
        oci_roots: List[Dict[str, Any]] = []
        non_oci_roots: List[Dict[str, Any]] = []
        for rn in pl_tree:
            if _is_oci_root(rn["title"], rn.get("account_type", "")):
                oci_roots.append(rn)
            else:
                non_oci_roots.append(rn)

        def _has_profit_wrapper(nodes: List[Dict[str, Any]]) -> bool:
            for nd in nodes:
                if cls._classify_pl_node_role(nd) == "PROFIT_SUBTOTAL":
                    return True
                if _has_profit_wrapper(nd.get("children") or []):
                    return True
            return False

        def _collect_subtree_l0s(nd: Dict[str, Any], out: Set[str]) -> None:
            out.update(nd.get("direct_l0_codes") or [])
            for ch in (nd.get("children") or []):
                _collect_subtree_l0s(ch, out)

        has_explicit_profit_wrappers = _has_profit_wrapper(non_oci_roots)

        if has_explicit_profit_wrappers:
            captured_pbt_vals: Optional[Dict[str, float]] = None
            captured_pat_vals: Optional[Dict[str, float]] = None

            def _walk_structured_pl(
                node: Dict[str, Any],
                ancestors: List[str],
                parent_role: str,
                path_idx: str,
                is_root: bool = False,
            ) -> Tuple[str, Dict[str, float], str]:
                nonlocal captured_pbt_vals, captured_pat_vals
                children = node.get("children") or []
                direct_l0 = node.get("direct_l0_codes") or []
                title = node["title"]
                tl = title.lower()
                lvl = int(node.get("level") or 1)
                node_code = str(node.get("code") or "")
                role = cls._classify_pl_node_role(node)
                if not children and parent_role in ("INCOME", "EXPENSE", "TAX", "OCI"):
                    # Inherit section role for leaves unless explicitly Tax under Expense
                    if parent_role == "EXPENSE" and cls._is_income_tax_l1(title, l2_title=(ancestors[-1] if ancestors else "")):
                        role = "TAX"
                    elif role != "TAX":
                        role = parent_role

                if not children:
                    is_tax = (role == "TAX")
                    negate_pres = (role in ("INCOME", "OCI"))
                    r_dict, vals = _make_pl_leaf_row(node, ancestors, negate_pres, is_tax=is_tax)
                    computed_rows.append(r_dict)
                    if role == "INCOME":
                        cls._add_accum(inc_accum, vals)
                    elif role == "TAX":
                        cls._add_accum(tax_accum, vals)
                    elif role == "OCI":
                        cls._add_accum(oci_accum, vals)
                    else:
                        cls._add_accum(exp_accum, vals)
                    return r_dict["tag"], vals, role

                subtree_l0s: Set[str] = set()
                _collect_subtree_l0s(node, subtree_l0s)

                if role == "PROFIT_SUBTOTAL":
                    if ("profit before tax" in tl or node_code.upper() == "PBT") and "PBT" not in used_tags_out:
                        sub_tag = "PBT"
                    elif ("profit for the year" in tl or "profit after tax" in tl or node_code.upper() in ("P&L", "PAT")) and "PAT" not in used_tags_out:
                        sub_tag = "PAT"
                    else:
                        sub_tag = f"SUM_PL_L{lvl}_{path_idx}_" + re.sub(r"[^A-Z0-9]+", "_", title.upper()).strip("_")
                    used_tags_out.add(sub_tag)
                    sub_vals = cls._sum_exact_codes(conso_tb, subtree_l0s, negate=True, row_index=row_index)
                    rounded_sub = {k: round(v, 2) for k, v in sub_vals.items()}
                    if sub_tag == "PBT":
                        captured_pbt_vals = rounded_sub
                    elif sub_tag == "PAT":
                        captured_pat_vals = rounded_sub

                    hdr_row: Dict[str, Any] = {
                        "title": title,
                        "coa_code": node_code,
                        "level": lvl,
                        "is_header": True,
                        "is_total": False,
                        "is_inline_total": is_top_inline,
                        "is_profit_subtotal": True,
                        "note": "",
                        "formula": "=SUM(CHILDREN)" if is_top_inline else None,
                        "tag": sub_tag,
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                        "values": rounded_sub if is_top_inline else {},
                    }
                    if is_top_inline:
                        computed_rows.append(hdr_row)

                    formula_terms: List[List[Any]] = []
                    if direct_l0:
                        d_row, _d_vals = _make_pl_leaf_row(
                            {"title": title, "code": node_code, "level": lvl, "direct_l0_codes": direct_l0},
                            ancestors + [title],
                            negate_pres=True,
                            is_tax=False,
                        )
                        computed_rows.append(d_row)
                        formula_terms.append([d_row["tag"], 1])

                    for c_idx, ch in enumerate(children, start=1):
                        ch_tag, _ch_vals, ch_role = _walk_structured_pl(
                            ch, ancestors + [title], role, f"{path_idx}_{c_idx}", is_root=False
                        )
                        term_sign = 1 if ch_role in ("INCOME", "OCI", "PROFIT_SUBTOTAL") else -1
                        formula_terms.append([ch_tag, term_sign])

                    if is_top_inline:
                        hdr_row["formula_terms"] = formula_terms
                    else:
                        computed_rows.append({
                            "title": cls._format_total_title(title, is_root=is_root, is_profit_subtotal=True),
                            "coa_code": node_code,
                            "level": lvl,
                            "is_header": True,
                            "is_total": True,
                            "is_inline_total": False,
                            "is_profit_subtotal": True,
                            "note": "",
                            "formula": "=SIGNED_SUM",
                            "formula_terms": formula_terms,
                            "tag": sub_tag,
                            "statement_type": "PL",
                            "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                            "values": rounded_sub,
                        })
                    return sub_tag, rounded_sub, role

                # Standard INCOME / EXPENSE / TAX / OCI group node
                if role == "INCOME" and "TOTAL_INCOME" not in used_tags_out:
                    tot_tag = "TOTAL_INCOME"
                elif role == "EXPENSE" and "TOTAL_EXP" not in used_tags_out:
                    tot_tag = "TOTAL_EXP"
                elif role == "TAX" and "TOTAL_TAX" not in used_tags_out:
                    tot_tag = "TOTAL_TAX"
                elif role == "OCI" and "TOTAL_OCI" not in used_tags_out:
                    tot_tag = "TOTAL_OCI"
                else:
                    tot_tag = f"SUM_PL_L{lvl}_{path_idx}_" + re.sub(r"[^A-Z0-9]+", "_", title.upper()).strip("_")
                used_tags_out.add(tot_tag)

                hdr_tag = f"H_PL_L{lvl}_{path_idx}"
                if role == "INCOME" and "H_INC" not in used_tags_out:
                    hdr_tag = "H_INC"
                    used_tags_out.add("H_INC")
                elif role == "EXPENSE" and "H_EXP" not in used_tags_out:
                    hdr_tag = "H_EXP"
                    used_tags_out.add("H_EXP")
                elif role == "OCI" and "H_OCI" not in used_tags_out:
                    hdr_tag = "H_OCI"
                    used_tags_out.add("H_OCI")

                negate_sec = role in ("INCOME", "OCI")
                sec_vals = cls._sum_exact_codes(conso_tb, subtree_l0s, negate=negate_sec, row_index=row_index)
                rounded_sec = {k: round(v, 2) for k, v in sec_vals.items()}

                hdr_row = {
                    "title": title,
                    "coa_code": node_code,
                    "level": lvl,
                    "is_header": True,
                    "is_total": False,
                    "is_inline_total": is_top_inline,
                    "note": "",
                    "formula": "=SUM(CHILDREN)" if is_top_inline else None,
                    "tag": tot_tag if is_top_inline else hdr_tag,
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                    "values": rounded_sec if is_top_inline else {},
                }
                computed_rows.append(hdr_row)

                formula_terms = []
                if direct_l0:
                    d_row, _d_vals = _make_pl_leaf_row(
                        {"title": title, "code": node_code, "level": lvl, "direct_l0_codes": direct_l0},
                        ancestors + [title],
                        negate_pres=negate_sec,
                        is_tax=(role == "TAX"),
                    )
                    computed_rows.append(d_row)
                    formula_terms.append([d_row["tag"], 1])

                for c_idx, ch in enumerate(children, start=1):
                    ch_tag, _ch_vals, _ch_role = _walk_structured_pl(
                        ch, ancestors + [title], role, f"{path_idx}_{c_idx}", is_root=False
                    )
                    formula_terms.append([ch_tag, 1])

                if is_top_inline:
                    hdr_row["formula_terms"] = formula_terms
                else:
                    computed_rows.append({
                        "title": cls._format_total_title(title, is_root=(is_root or tot_tag in ("TOTAL_INCOME", "TOTAL_EXP", "TOTAL_OCI"))),
                        "coa_code": "",
                        "level": lvl,
                        "is_header": True,
                        "is_total": True,
                        "is_inline_total": False,
                        "note": "",
                        "formula": "=SUM(SECTION_ROWS)",
                        "formula_terms": formula_terms,
                        "tag": tot_tag,
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                        "values": rounded_sec,
                    })
                return tot_tag, rounded_sec, role

            for r_idx, root_nd in enumerate(non_oci_roots, start=1):
                _walk_structured_pl(root_nd, [], "", str(r_idx), is_root=True)

            if captured_pat_vals is not None:
                pat_vals = dict(captured_pat_vals)
            elif captured_pbt_vals is not None:
                pat_vals = {k: round(captured_pbt_vals[k] - tax_accum[k], 2) for k in captured_pbt_vals}
                computed_rows.append({
                    "title": "Profit / (Loss) for the Period (PAT)",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=PBT - TAX_EXP",
                    "tag": "PAT",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"],
                    "values": pat_vals,
                })
            else:
                pat_vals = {k: round(inc_accum[k] - exp_accum[k] - tax_accum[k], 2) for k in inc_accum}
                computed_rows.append({
                    "title": "Profit / (Loss) for the Period (PAT)",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=PBT - TAX_EXP",
                    "tag": "PAT",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"],
                    "values": pat_vals,
                })

            nci_vals, owners_vals = cls._compute_nci_attribution(pat_vals, entities, entity_hierarchy, conso_tb=conso_tb, coa=coa)
            computed_rows.append({
                "title": "ATTRIBUTABLE TO:",
                "is_header": True,
                "is_total": False,
                "note": "",
                "formula": None,
                "tag": "H_ATTR",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"],
                "values": {},
            })
            computed_rows.append({
                "title": "Non-controlling interests",
                "is_header": False,
                "is_total": False,
                "note": "",
                "formula": "=PAT * NCI_PCT",
                "tag": "PAT_NCI",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"],
                "values": nci_vals,
            })
            computed_rows.append({
                "title": "Owners of the Parent Company",
                "is_header": False,
                "is_total": False,
                "note": "",
                "formula": "=PAT - NCI_SHARE",
                "tag": "PAT_OWNERS",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"],
                "values": owners_vals,
            })

            for o_idx, o_root in enumerate(oci_roots, start=1):
                _walk_structured_pl(o_root, [], "OCI", f"OCI_{o_idx}", is_root=True)
            if oci_roots:
                if "TOTAL_OCI" not in used_tags_out:
                    computed_rows.append({
                        "title": "Total Other Comprehensive Income",
                        "is_header": True,
                        "is_total": True,
                        "note": "",
                        "formula": "=SUM(OCI_ROWS)",
                        "tag": "TOTAL_OCI",
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss"],
                        "values": {k: round(v, 2) for k, v in oci_accum.items()},
                    })
                tci_vals = {k: round(pat_vals[k] + oci_accum[k], 2) for k in pat_vals}
                computed_rows.append({
                    "title": "Total Comprehensive Income for the Period",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=PAT + TOTAL_OCI",
                    "tag": "TOTAL_COMP_INC",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"],
                    "values": tci_vals,
                })

            return {
                "period": conso_tb.period,
                "currency": conso_tb.currency,
                "columns": cols,
                "rows": computed_rows,
                "is_coa_driven": True,
                "rollup_total_placement": rollup_total_placement,
            }

        def _walk_pl_node(
            node: Dict[str, Any],
            ancestors: List[str],
            is_income_sec: bool,
            is_tax_sec: bool,
            negate_pres: bool,
            path_idx: str,
            is_root: bool = False,
            defer_tax: bool = True,
        ) -> Dict[str, float]:
            children = node.get("children") or []
            direct_l0 = node.get("direct_l0_codes") or []
            title = node["title"]
            lvl = int(node.get("level") or 1)
            l2_lbl = ancestors[-1] if ancestors else ""

            if not children:
                is_tax = defer_tax and (is_tax_sec or ((not is_income_sec) and cls._is_income_tax_l1(title, l2_title=l2_lbl)))
                r_dict, vals = _make_pl_leaf_row(node, ancestors, negate_pres, is_tax=is_tax)
                if is_tax:
                    tax_rows_deferred.append((r_dict, vals))
                    return cls._empty_accum(entities)
                computed_rows.append(r_dict)
                acc = cls._empty_accum(entities)
                cls._add_accum(acc, vals)
                return acc

            if is_root:
                hdr_tag = "H_INC" if is_income_sec else ("H_OCI" if not defer_tax else "H_EXP")
                tot_tag = "TOTAL_INCOME" if is_income_sec else ("TOTAL_OCI" if not defer_tax else ("TOTAL_TAX" if is_tax_sec else "TOTAL_EXP"))
            else:
                hdr_tag = f"H_PL_L{lvl}_{path_idx}"
                tot_tag = f"SUM_PL_L{lvl}_{path_idx}_" + re.sub(r"[^A-Z0-9]+", "_", title.upper()).strip("_")

            use_inline = is_top_inline
            hdr_row: Dict[str, Any] = {
                "title": title,
                "coa_code": node.get("code") or "",
                "level": lvl,
                "is_header": True,
                "is_total": False,
                "is_inline_total": use_inline,
                "note": "",
                "formula": "=SUM(CHILDREN)" if use_inline else None,
                "tag": tot_tag if use_inline else hdr_tag,
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                "values": {},
            }
            computed_rows.append(hdr_row)
            hdr_insert_idx = len(computed_rows) - 1

            node_accum = cls._empty_accum(entities)
            if direct_l0:
                is_tax = defer_tax and (is_tax_sec or ((not is_income_sec) and cls._is_income_tax_l1(title, l2_title=l2_lbl)))
                d_row, d_vals = _make_pl_leaf_row(
                    {"title": title, "code": node.get("code") or "", "level": lvl, "direct_l0_codes": direct_l0},
                    ancestors + [title],
                    negate_pres,
                    is_tax=is_tax,
                )
                if is_tax:
                    tax_rows_deferred.append((d_row, d_vals))
                else:
                    computed_rows.append(d_row)
                    cls._add_accum(node_accum, d_vals)

            for c_idx, ch in enumerate(children, start=1):
                ch_acc = _walk_pl_node(
                    ch,
                    ancestors + [title],
                    is_income_sec,
                    is_tax_sec or ("tax" in ch["title"].lower() and not is_income_sec),
                    negate_pres,
                    f"{path_idx}_{c_idx}",
                    is_root=False,
                    defer_tax=defer_tax,
                )
                cls._add_accum(node_accum, ch_acc)

            # Suppress non-root header if it contained only deferred tax rows
            if not is_root and len(computed_rows) == hdr_insert_idx + 1:
                computed_rows.pop(hdr_insert_idx)
                return node_accum

            rounded_acc = {k: round(v, 2) for k, v in node_accum.items()}
            if use_inline:
                hdr_row["values"] = rounded_acc
            elif not is_root:
                computed_rows.append({
                    "title": cls._format_total_title(title, is_root=False),
                    "level": lvl,
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(SECTION_ROWS)",
                    "tag": tot_tag,
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"] + list(ancestors) + [title],
                    "values": rounded_acc,
                })
            return node_accum

        has_emitted_pbt = False
        for r_idx, root_nd in enumerate(non_oci_roots, start=1):
            r_title = root_nd["title"]
            is_inc = _is_income_root(r_title)
            is_tax_root = (not is_inc) and ("tax" in r_title.lower())
            r_acc = _walk_pl_node(
                root_nd, [], is_inc, is_tax_root, negate_pres=is_inc, path_idx=str(r_idx), is_root=True, defer_tax=True
            )
            if is_inc:
                cls._add_accum(inc_accum, r_acc)
                if not is_top_inline:
                    computed_rows.append({
                        "title": "Total Income",
                        "is_header": True,
                        "is_total": True,
                        "note": "",
                        "formula": "=SUM(INCOME_ROWS)",
                        "tag": "TOTAL_INCOME",
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss", r_title],
                        "values": {k: round(v, 2) for k, v in inc_accum.items()},
                    })
            elif is_tax_root:
                if computed_rows and computed_rows[-1].get("is_header") and not computed_rows[-1].get("is_total"):
                    computed_rows.pop()
            else:
                cls._add_accum(exp_accum, r_acc)
                if not is_top_inline:
                    computed_rows.append({
                        "title": "Total Expenses",
                        "is_header": True,
                        "is_total": True,
                        "note": "",
                        "formula": "=SUM(EXPENSE_ROWS)",
                        "tag": "TOTAL_EXP",
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss", r_title],
                        "values": {k: round(v, 2) for k, v in exp_accum.items()},
                    })
                if not has_emitted_pbt:
                    has_emitted_pbt = True
                    pbt_vals = {k: round(inc_accum[k] - exp_accum[k], 2) for k in inc_accum}
                    computed_rows.append({
                        "title": "Profit Before Tax (PBT)",
                        "is_header": True,
                        "is_total": True,
                        "note": "",
                        "formula": "=TOTAL_INCOME - TOTAL_EXP",
                        "tag": "PBT",
                        "statement_type": "PL",
                        "section_path": ["Statement of Profit and Loss"],
                        "values": pbt_vals,
                    })

        if not has_emitted_pbt:
            pbt_vals = {k: round(inc_accum[k] - exp_accum[k], 2) for k in inc_accum}
            computed_rows.append({
                "title": "Profit Before Tax (PBT)",
                "is_header": True,
                "is_total": True,
                "note": "",
                "formula": "=TOTAL_INCOME - TOTAL_EXP",
                "tag": "PBT",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"],
                "values": pbt_vals,
            })

        for tr, tv in tax_rows_deferred:
            computed_rows.append(tr)
            cls._add_accum(tax_accum, tv)

        pat_vals = {k: round(inc_accum[k] - exp_accum[k] - tax_accum[k], 2) for k in inc_accum}
        computed_rows.append({
            "title": "Profit / (Loss) for the Period (PAT)",
            "is_header": True,
            "is_total": True,
            "note": "",
            "formula": "=PBT - TAX_EXP",
            "tag": "PAT",
            "statement_type": "PL",
            "section_path": ["Statement of Profit and Loss"],
            "values": pat_vals,
        })

        nci_vals, owners_vals = cls._compute_nci_attribution(pat_vals, entities, entity_hierarchy, conso_tb=conso_tb, coa=coa)
        computed_rows.append({
            "title": "ATTRIBUTABLE TO:",
            "is_header": True,
            "is_total": False,
            "note": "",
            "formula": None,
            "tag": "H_ATTR",
            "statement_type": "PL",
            "section_path": ["Statement of Profit and Loss"],
            "values": {},
        })
        computed_rows.append({
            "title": "Non-controlling interests",
            "is_header": False,
            "is_total": False,
            "note": "",
            "formula": "=PAT * NCI_PCT",
            "tag": "PAT_NCI",
            "statement_type": "PL",
            "section_path": ["Statement of Profit and Loss"],
            "values": nci_vals,
        })
        computed_rows.append({
            "title": "Owners of the Parent Company",
            "is_header": False,
            "is_total": False,
            "note": "",
            "formula": "=PAT - NCI_SHARE",
            "tag": "PAT_OWNERS",
            "statement_type": "PL",
            "section_path": ["Statement of Profit and Loss"],
            "values": owners_vals,
        })

        # Render OCI sections strictly if they were uploaded on the Profit & Loss COA sheet
        for o_idx, o_root in enumerate(oci_roots, start=1):
            o_acc = _walk_pl_node(
                o_root, [], False, False, negate_pres=True, path_idx=f"OCI_{o_idx}", is_root=True, defer_tax=False
            )
            cls._add_accum(oci_accum, o_acc)
        if oci_roots:
            if not is_top_inline:
                computed_rows.append({
                    "title": "Total Other Comprehensive Income",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(OCI_ROWS)",
                    "tag": "TOTAL_OCI",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss"],
                    "values": {k: round(v, 2) for k, v in oci_accum.items()},
                })
            tci_vals = {k: round(pat_vals[k] + oci_accum[k], 2) for k in pat_vals}
            computed_rows.append({
                "title": "Total Comprehensive Income for the Period",
                "is_header": True,
                "is_total": True,
                "note": "",
                "formula": "=PAT + TOTAL_OCI",
                "tag": "TOTAL_COMP_INC",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss"],
                "values": tci_vals,
            })

        return {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": computed_rows,
            "is_coa_driven": True,
            "rollup_total_placement": rollup_total_placement,
        }

    @classmethod
    def build_profit_and_loss(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: Optional[ChartOfAccounts] = None,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        rollup_total_placement: str = "bottom",
        format_blueprint: Optional[StatementFormatBlueprint] = None,
    ) -> Dict[str, Any]:
        """Generates IND AS Consolidated Statement of Profit and Loss structure."""
        if format_blueprint is not None and getattr(format_blueprint, "pl_rows", None):
            return cls._build_blueprint_driven_statement(
                conso_tb,
                coa,
                format_blueprint,
                stmt_type="PL",
                entity_hierarchy=entity_hierarchy,
                note_number_overrides=note_number_overrides,
            )
        tree = coa.get_hierarchy_tree() if coa is not None else {}
        if coa is not None and tree.get("has_pl_hierarchy"):
            return cls._build_coa_driven_profit_and_loss(
                conso_tb,
                coa,
                entity_hierarchy=entity_hierarchy,
                note_number_overrides=note_number_overrides,
                rollup_total_placement=rollup_total_placement,
            )
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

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
            resolved_note = cls._resolve_note_number(tag, "", note, note_number_overrides)
            row_dict = {
                "title": title,
                "is_header": is_header,
                "is_total": is_total,
                "note": "" if is_header else resolved_note,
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
                nci_vals, _ = cls._compute_nci_attribution(pat, entities, entity_hierarchy, conso_tb=conso_tb, coa=coa)
                row_dict["values"] = nci_vals
            elif tag == "PAT_OWNERS":
                pat = {k: round(inc_accum[k] - exp_accum[k] - tax_vals.get(k, 0.0), 2) for k in inc_accum}
                _, owners_vals = cls._compute_nci_attribution(pat, entities, entity_hierarchy, conso_tb=conso_tb, coa=coa)
                row_dict["values"] = owners_vals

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
        legacy_note_mode: bool = False,
    ) -> Tuple[str, str]:
        """Maps a Company COA Level-1 line to canonical Step 7 (tag, note_number) when applicable."""
        t = (title or "").strip().lower()
        l2_l = (l2 or "").strip().lower()
        l3_l = (l3 or "").strip().lower()
        c = (code or "").strip()

        if stmt == "BS":
            is_current = "current" in l2_l and "non-current" not in l2_l and "non current" not in l2_l
            if not legacy_note_mode and ("capital work" in t or "cwip" in t or "work-in-progress" in t or "work in progress" in t):
                return ("CWIP", "1A")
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
            if "other non-current" in t or (
                ("non-current" in l2_l or "non current" in l2_l)
                and "liabilit" not in l2_l and "liabilit" not in l3_l and "liabilit" not in t
                and ("loan" in t or "other financial" in t or "tax asset" in t)
            ):
                return ("OTHER_NCA", "5")
            if "share capital" in t or "equity capital" in t:
                return ("EQUITY_CAPITAL", "11")
            if "fctr" in t or "translation" in t:
                return ("FCTR", "13")
            if "non-controlling" in t or "nci" in t:
                return ("NCI", "14")
            l3_is_pure_eq = (
                ("equity" in l3_l and "liabilit" not in l3_l and "liabilit" not in l2_l)
                or "comprehensive" in l3_l
                or bool(re.search(r"\boci\b", l3_l))
            )
            if "retained" in t or "reserve" in t or "other equity" in t or l3_is_pure_eq:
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
        if "tax" in t and ("income tax" in t or "deferred tax" in t or "current tax" in t or t.strip() == "tax" or "tax expense" in t):
            return ("TAX_EXP", "30")
        if "revenue" in t or "sales" in t:
            return ("REV_OPS", "23")
        if "other income" in t or "finance income" in t or "non-operating income" in t or ("income" in l2_l and "tax" not in t and "tax" not in l2_l):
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
    def build_coa_statement_formats(
        cls,
        coa: Optional[ChartOfAccounts],
        note_number_overrides: Optional[Dict[str, str]] = None,
        rollup_total_placement: str = "bottom",
        format_blueprint: Optional[StatementFormatBlueprint] = None,
    ) -> Dict[str, Any]:
        """Extracts Balance Sheet and P&L formats from a Reference Format Blueprint or Company COA."""
        if format_blueprint is not None and (
            getattr(format_blueprint, "bs_rows", None) or getattr(format_blueprint, "pl_rows", None)
        ):
            bs_fmt = cls._build_blueprint_format_preview(
                format_blueprint, "BS", coa=coa, note_number_overrides=note_number_overrides
            )
            pl_fmt = cls._build_blueprint_format_preview(
                format_blueprint, "PL", coa=coa, note_number_overrides=note_number_overrides
            )
            warnings: List[str] = []
            if not bs_fmt["rows"]:
                warnings.append("No Balance Sheet lines detected in Reference Statement Format.")
            if not pl_fmt["rows"]:
                warnings.append("No Profit & Loss lines detected in Reference Statement Format.")
            return {
                "has_coa": bool((coa and coa.items) or bs_fmt["rows"] or pl_fmt["rows"]),
                "has_format_blueprint": True,
                "balance_sheet": bs_fmt,
                "profit_and_loss": pl_fmt,
                "warnings": warnings,
                "rollup_total_placement": rollup_total_placement,
            }
        if not coa or not coa.items:
            return {
                "has_coa": False,
                "balance_sheet": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0, "max_level": 0, "levels_present": [], "level_counts": {}},
                "profit_and_loss": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0, "max_level": 0, "levels_present": [], "level_counts": {}},
                "warnings": [],
                "rollup_total_placement": rollup_total_placement,
            }

        tree = coa.get_hierarchy_tree()
        nlevel_trees: Dict[str, List[Dict[str, Any]]] = {
            "BS": list(tree.get("nlevel_BS") or []),
            "PL": list(tree.get("nlevel_PL") or []),
        }
        is_top_inline = (rollup_total_placement == "top_inline")

        # Fallback for flat COAs without explicit hierarchy headers: group L0s cleanly by BS/PL & AccountType
        if not tree.get("has_hierarchy"):
            by_stmt: Dict[str, Dict[str, List[COAItem]]] = {"BS": {}, "PL": {}}
            for item in coa.items.values():
                if not item.is_level_0:
                    continue
                st_key = "PL" if ((item.fs_statement or "").upper() == "PL" or item.account_type in (AccountClassification.INCOME, AccountClassification.EXPENSE)) else "BS"
                grp = item.account_type.value
                by_stmt[st_key].setdefault(grp, []).append(item)
            for st_key in ("BS", "PL"):
                for grp, items_list in by_stmt[st_key].items():
                    children = [
                        {
                            "level": 1,
                            "title": it.account_name,
                            "code": it.account_code,
                            "account_type": grp,
                            "children": [],
                            "direct_l0_codes": [it.account_code],
                        }
                        for it in items_list
                    ]
                    nlevel_trees[st_key].append({
                        "level": 3,
                        "title": grp,
                        "code": "",
                        "account_type": grp,
                        "children": children,
                        "direct_l0_codes": [],
                    })

        def _flatten_statement(stmt: str) -> Dict[str, Any]:
            rows: List[Dict[str, Any]] = []
            level_counts: Dict[int, int] = {}
            l0_seen: Set[str] = set()
            used_canonical_tags: Set[str] = set()
            used_tags_out: Set[str] = set()
            tag_counter: List[int] = [0]

            def _bump_lvl(lvl_num: int) -> None:
                level_counts[lvl_num] = level_counts.get(lvl_num, 0) + 1

            def _append_leaf(nd: Dict[str, Any], ancestors: List[str]) -> None:
                lvl_num = int(nd.get("level") or 1)
                _bump_lvl(lvl_num)
                l3_title = ancestors[0] if ancestors else nd["title"]
                l2_title = ancestors[-1] if len(ancestors) >= 2 else (ancestors[0] if len(ancestors) == 1 else "")
                nd_code = str(nd.get("code") or "")
                can_tag, default_note = cls._match_coa_l1_to_canonical(nd["title"], nd_code, l2_title, l3_title, stmt)
                tag_out = cls._unique_row_tag(can_tag, nd_code, used_canonical_tags, used_tags_out, tag_counter)
                note_num = cls._resolve_note_number(tag_out, nd_code, default_note, note_number_overrides)
                l0s = list(nd.get("direct_l0_codes") or [])
                l0_seen.update(l0s)
                rows.append({
                    "title": nd["title"],
                    "coa_code": nd_code,
                    "level": lvl_num,
                    "is_header": False,
                    "is_total": False,
                    "is_inline_total": False,
                    "note": note_num,
                    "tag": tag_out,
                    "canonical_tag": can_tag,
                    "coa_tag": f"COA_{nd_code}" if nd_code else tag_out,
                    "statement_type": stmt,
                    "section_path": list(ancestors),
                    "l0_codes": l0s,
                    "l0_count": len(l0s),
                })

            def _walk_fmt(nd: Dict[str, Any], ancestors: List[str], path_idx: str, is_root: bool = False) -> None:
                children = nd.get("children") or []
                direct_l0 = nd.get("direct_l0_codes") or []
                lvl_num = int(nd.get("level") or 1)
                title = nd["title"]
                tl_low = title.strip().lower()

                if not children:
                    _append_leaf(nd, ancestors)
                    return

                # In bottom-total mode, avoid duplicating "Total Assets" above "ASSETS"
                if (
                    stmt == "BS"
                    and not is_top_inline
                    and not direct_l0
                    and tl_low.startswith("total ")
                    and len(children) == 1
                    and "asset" in tl_low
                    and "asset" in (children[0].get("title") or "").lower()
                ):
                    _walk_fmt(children[0], ancestors, f"{path_idx}_1", is_root=is_root)
                    return

                is_pl_profit_sub = (stmt == "PL") and (cls._classify_pl_node_role(nd) == "PROFIT_SUBTOTAL")
                is_bs_eq_liab_wrap = (stmt == "BS") and tl_low.startswith("total ") and ("equity" in tl_low and "liabilit" in tl_low)
                suppress_bottom_hdr = (not is_top_inline) and (not direct_l0) and (is_pl_profit_sub or is_bs_eq_liab_wrap)

                _bump_lvl(lvl_num)
                hdr_tag = f"COA_L{lvl_num}_{stmt}_{path_idx}"
                if not suppress_bottom_hdr:
                    rows.append({
                        "title": title,
                        "coa_code": nd.get("code") or "",
                        "level": lvl_num,
                        "is_header": True,
                        "is_total": False,
                        "is_inline_total": is_top_inline,
                        "is_profit_subtotal": is_pl_profit_sub,
                        "note": "",
                        "tag": hdr_tag,
                        "statement_type": stmt,
                        "section_path": list(ancestors) + [title],
                        "l0_count": 0,
                    })

                if direct_l0:
                    _append_leaf(
                        {"title": title, "code": nd.get("code") or "", "level": lvl_num, "direct_l0_codes": direct_l0},
                        ancestors + [title],
                    )

                for c_idx, ch in enumerate(children, start=1):
                    _walk_fmt(ch, ancestors + [title], f"{path_idx}_{c_idx}", is_root=suppress_bottom_hdr)

                if not is_top_inline:
                    rows.append({
                        "title": cls._format_total_title(title, is_root=(is_root or is_bs_eq_liab_wrap), is_profit_subtotal=is_pl_profit_sub),
                        "coa_code": nd.get("code") or "" if is_pl_profit_sub else "",
                        "level": lvl_num,
                        "is_header": True,
                        "is_total": True,
                        "is_inline_total": False,
                        "is_profit_subtotal": is_pl_profit_sub,
                        "note": "",
                        "tag": f"TOTAL_L{lvl_num}_{stmt}_{path_idx}",
                        "statement_type": stmt,
                        "section_path": list(ancestors) + [title],
                        "l0_count": 0,
                    })

            for r_idx, root_nd in enumerate(nlevel_trees[stmt], start=1):
                _walk_fmt(root_nd, [], str(r_idx), is_root=True)

            for r_pos, row_d in enumerate(rows, start=1):
                row_d["row_ref"] = f"R{r_pos}"
                row_d.setdefault("sign_presentation", "positive")
                row_d.setdefault("is_calculated", False)

            levels_present = sorted(level_counts.keys(), reverse=True)
            max_lvl = max(levels_present) if levels_present else 0
            return {
                "rows": rows,
                "l1_count": level_counts.get(1, 0),
                "l2_count": level_counts.get(2, 0),
                "l3_count": level_counts.get(3, 0),
                "l0_count": len(l0_seen),
                "max_level": max_lvl,
                "levels_present": levels_present,
                "level_counts": {str(k): v for k, v in level_counts.items()},
                "rollup_total_placement": rollup_total_placement,
            }

        bs_fmt = _flatten_statement("BS")
        pl_fmt = _flatten_statement("PL")
        warnings: List[str] = []
        if not bs_fmt["rows"]:
            warnings.append("No Balance Sheet line items detected in parsed Chart of Accounts.")
        if not pl_fmt["rows"]:
            warnings.append("No Profit & Loss line items detected in parsed Chart of Accounts.")
        return {
            "has_coa": True,
            "balance_sheet": bs_fmt,
            "profit_and_loss": pl_fmt,
            "warnings": warnings,
            "rollup_total_placement": rollup_total_placement,
        }

    @classmethod
    def _resolve_blueprint_line_item_meta(
        cls,
        coa: Optional[ChartOfAccounts],
        blueprint: StatementFormatBlueprint,
        stmt_type: str,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
    ) -> Dict[str, Tuple[str, str, str, str]]:
        """Resolves `(tag_out, canonical_tag, coa_code, note_num)` for every blueprint line_item row,
        staying 1:1 aligned with `build_coa_note_catalog(coa)` and `unified_note_sequence`."""
        bp_rows = list(blueprint.get_rows("BS" if stmt_type == "BS" else "PL"))
        coa_rows: List[Dict[str, Any]] = []
        if coa is not None and getattr(coa, "items", None):
            tree = coa.get_hierarchy_tree()
            has_stmt_tree = bool(tree.get("has_bs_hierarchy") if stmt_type == "BS" else tree.get("has_pl_hierarchy"))
            if has_stmt_tree:
                coa_fmts = cls.build_coa_statement_formats(coa, note_number_overrides=None, format_blueprint=None)
                fmt_key = "balance_sheet" if stmt_type == "BS" else "profit_and_loss"
                coa_rows = [
                    r for r in ((coa_fmts.get(fmt_key) or {}).get("rows") or [])
                    if not r.get("is_header") and not r.get("is_total") and not r.get("is_pat_link")
                ]

        by_fmt_code: Dict[str, int] = {}
        by_path_title: Dict[Tuple[Tuple[str, ...], str], List[int]] = {}
        by_title: Dict[str, List[int]] = {}
        for idx, cr in enumerate(coa_rows):
            cc = str(cr.get("coa_code") or "").strip()
            if cc:
                by_fmt_code.setdefault(cc, idx)
            t_low = str(cr.get("title") or "").strip().lower()
            sec_t = tuple(str(s or "").strip().lower() for s in (cr.get("section_path") or []))
            if t_low:
                by_path_title.setdefault((sec_t, t_low), []).append(idx)
                by_title.setdefault(t_low, []).append(idx)

        used_coa_indices: Set[int] = set()
        used_canonical_tags: Set[str] = set()
        used_tags_out: Set[str] = set()
        tag_counter: List[int] = [0]
        resolved: Dict[str, Tuple[str, str, str, str]] = {}
        unmatched_rows: List[FormatRowSpec] = []

        for r in bp_rows:
            if r.row_kind != "line_item":
                continue
            matched_idx: Optional[int] = None
            fmt_code = f"FMT_{r.row_id}"
            if fmt_code in by_fmt_code and by_fmt_code[fmt_code] not in used_coa_indices:
                matched_idx = by_fmt_code[fmt_code]
            else:
                t_low = str(r.title or "").strip().lower()
                sec_t = tuple(str(s or "").strip().lower() for s in (r.section_path or []))
                for candidate_idx in by_path_title.get((sec_t, t_low), []):
                    if candidate_idx not in used_coa_indices:
                        matched_idx = candidate_idx
                        break
                if matched_idx is None:
                    for candidate_idx in by_title.get(t_low, []):
                        if candidate_idx not in used_coa_indices:
                            matched_idx = candidate_idx
                            break

            if matched_idx is not None:
                used_coa_indices.add(matched_idx)
                cr = coa_rows[matched_idx]
                tag_out = str(cr.get("tag") or r.row_id)
                can_tag = str(cr.get("canonical_tag") or tag_out)
                row_coa_code = str(cr.get("coa_code") or "")
                default_note = str(cr.get("note") or "")
                used_canonical_tags.add(can_tag)
                used_tags_out.add(tag_out)
                note_num = cls._resolve_note_number(tag_out, row_coa_code, default_note, note_number_overrides)
                resolved[r.row_id] = (tag_out, can_tag, row_coa_code, note_num)
            else:
                unmatched_rows.append(r)

        for r in unmatched_rows:
            sec = list(r.section_path or [])
            l3_title = sec[0] if sec else r.title
            l2_title = sec[-1] if len(sec) >= 2 else (sec[0] if len(sec) == 1 else "")
            bp_code = "" if r.l0_codes else f"FMT_{r.row_id}"
            can_tag, default_note = cls._match_coa_l1_to_canonical(
                r.title, bp_code, l2_title, l3_title, stmt_type, legacy_note_mode=legacy_note_mode
            )
            tag_out = cls._unique_row_tag(can_tag, bp_code, used_canonical_tags, used_tags_out, tag_counter)
            note_num = cls._resolve_note_number(tag_out, bp_code, default_note, note_number_overrides)
            resolved[r.row_id] = (tag_out, can_tag, bp_code, note_num)

        return resolved

    @classmethod
    def _build_blueprint_format_preview(
        cls,
        blueprint: StatementFormatBlueprint,
        stmt_type: str,
        coa: Optional[ChartOfAccounts] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
    ) -> Dict[str, Any]:
        """Formats a StatementFormatBlueprint for live Company Profile & Pre-Run Preview with exact styling."""
        bp_rows = blueprint.get_rows("BS" if stmt_type == "BS" else "PL")
        coa_items = coa.items if coa else {}
        l0_prov = (blueprint.reconciliation_summary or {}).get("l0_provenance") or {}
        line_meta_map = cls._resolve_blueprint_line_item_meta(
            coa, blueprint, stmt_type, note_number_overrides=note_number_overrides, legacy_note_mode=legacy_note_mode
        )
        rows_out: List[Dict[str, Any]] = []
        level_counts: Dict[int, int] = {}
        l0_seen: Set[str] = set()
        max_lvl = max(3, blueprint.max_level())

        for idx, r in enumerate(bp_rows):
            lvl = int(r.level or 1)
            if r.row_kind != "spacer":
                level_counts[lvl] = level_counts.get(lvl, 0) + 1
            is_hdr = r.row_kind in ("statement_title", "section_header", "inline_rollup_header", "subtotal", "grand_total", "attribution_header")
            is_tot = r.row_kind in ("subtotal", "grand_total")
            is_inline = r.row_kind == "inline_rollup_header"
            is_calc = r.row_kind == "calculated"
            disp_formula = ""
            formula_err: Optional[str] = None
            if r.formula_expression or r.formula_components or r.rollup_children_ids or is_tot or is_inline or is_calc:
                disp_formula, formula_err = StatementFormulaEngine.format_display_formula(r, bp_rows)
            l0_details = []
            for lc in (r.l0_codes or []):
                l0_seen.add(lc)
                it = coa_items.get(lc)
                l0_details.append({
                    "code": lc,
                    "name": it.account_name if it else lc,
                    "account_type": it.account_type.value if it else (r.account_nature or ""),
                    "provenance": l0_prov.get(lc, "USER_EDITED"),
                })

            if r.row_kind == "line_item" and r.row_id in line_meta_map:
                tag_out, can_tag, row_coa_code, note_num = line_meta_map[r.row_id]
            else:
                tag_out = r.pat_role or r.row_id
                can_tag = r.pat_role or r.row_id
                row_coa_code = ""
                note_num = ""

            rows_out.append({
                "row_id": r.row_id,
                "row_ref": f"R{idx + 1}",
                "row_kind": r.row_kind,
                "is_spacer": r.row_kind == "spacer",
                "title": r.title,
                "coa_code": row_coa_code,
                "level": lvl,
                "is_header": is_hdr,
                "is_total": is_tot,
                "is_inline_total": is_inline,
                "is_calculated": is_calc,
                "is_statement_title": r.row_kind == "statement_title",
                "note": note_num,
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": stmt_type,
                "section_path": list(r.section_path or []),
                "account_nature": r.account_nature,
                "l0_codes": list(r.l0_codes or []),
                "l0_details": l0_details,
                "l0_count": len(r.l0_codes or []),
                "display_formula": disp_formula,
                "formula_expression": r.formula_expression,
                "formula_error": formula_err,
                "has_formula": bool(disp_formula),
                "sign_presentation": r.sign_presentation,
                "number_format": r.number_format,
                "style": r.style.model_dump(mode="json"),
            })

        levels_present = sorted(level_counts.keys(), reverse=True)
        return {
            "rows": rows_out,
            "l1_count": sum(1 for r in bp_rows if r.row_kind == "line_item"),
            "l2_count": level_counts.get(2, 0),
            "l3_count": level_counts.get(3, 0),
            "l0_count": len(l0_seen),
            "max_level": max_lvl,
            "levels_present": levels_present,
            "level_counts": {str(k): v for k, v in level_counts.items()},
            "is_blueprint_driven": True,
        }

    @classmethod
    def _build_blueprint_driven_statement(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: Optional[ChartOfAccounts],
        blueprint: StatementFormatBlueprint,
        stmt_type: str,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
    ) -> Dict[str, Any]:
        """Computes Balance Sheet or P&L strictly in the exact order, rollup semantics, signs, and visual styles of the company's StatementFormatBlueprint."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

        from fs_conso.core.format_ingestor import StatementFormatIngestor
        from fs_conso.models.statement_format import FormatRowFormulaComponent, FormatRowSpec, FormatRowStyle

        repaired_bp = StatementFormatIngestor.repair_blueprint_structure(blueprint)
        bp_rows = list(repaired_bp.get_rows("BS" if stmt_type == "BS" else "PL"))
        row_index = cls._build_tb_row_index(conso_tb)
        eff_coa = coa or ChartOfAccounts()

        # Dynamically slot any non-zero Consolidated_TB accounts omitted from blueprint l0_codes
        all_bp_codes: Set[str] = {
            str(lc).strip()
            for r_any in (repaired_bp.bs_rows + repaired_bp.pl_rows)
            for lc in (r_any.l0_codes or [])
            if str(lc).strip()
        }
        for tb_row in (conso_tb.rows or []):
            t_code = (tb_row.account_code or "").strip()
            if not t_code or t_code in all_bp_codes:
                continue
            has_nonzero = (
                abs(float(tb_row.consolidated_total or 0.0)) >= 0.005
                or abs(float(tb_row.total_entities or 0.0)) >= 0.005
                or abs(float(tb_row.eliminations or 0.0)) >= 0.005
                or abs(float(tb_row.adjustments or 0.0)) >= 0.005
                or any(abs(float(v or 0.0)) >= 0.005 for v in (tb_row.entity_balances or {}).values())
            )
            if not has_nonzero:
                continue
            eff_cls = eff_coa.get_effective_classification(t_code)
            if eff_cls is None:
                eff_cls, _ = ChartOfAccounts._infer_classification_from_labels(
                    tb_row.account_description or "", None, t_code
                )
            if stmt_type == "BS" and eff_cls in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                continue
            if stmt_type == "PL" and eff_cls in (
                AccountClassification.ASSET, AccountClassification.LIABILITY, AccountClassification.EQUITY
            ):
                continue

            t_desc_l = (tb_row.account_description or "").lower()
            t_code_l = t_code.lower()
            desired_natures = (
                ("Income",) if eff_cls == AccountClassification.INCOME
                else (("Expense", "Tax") if eff_cls == AccountClassification.EXPENSE
                      else ((eff_cls.value,) if eff_cls else ("Equity",)))
            )
            best_leaf: Optional[FormatRowSpec] = None
            best_score = -1000
            for cand in bp_rows:
                if cand.row_kind != "line_item":
                    continue
                cnat = (cand.account_nature or "").strip()
                if cnat and cnat not in desired_natures and not (
                    stmt_type == "PL" and cnat == "OCI" and eff_cls == AccountClassification.EQUITY
                ):
                    continue
                score = 0
                ct_l = (cand.title or "").lower()
                if "goodwill" in t_desc_l and "goodwill" in ct_l:
                    score += 50
                if ("fctr" in t_desc_l or "translation" in t_desc_l) and ("other equity" in ct_l or "fctr" in ct_l or "reserve" in ct_l):
                    score += 40
                if ("non-controlling" in t_desc_l or re.search(r"\bnci\b", t_desc_l)) and ("non-controlling" in ct_l or "nci" in ct_l):
                    score += 50
                if ("capital reserve" in t_desc_l or "retained" in t_desc_l) and ("other equity" in ct_l or "retained" in ct_l):
                    score += 40
                if any(lc.lower()[:5] == t_code_l[:5] for lc in (cand.l0_codes or []) if len(lc) >= 5):
                    score += 20
                if any(k in ct_l for k in ("other equity", "other non-current", "other current", "other expense", "other income", "other")):
                    score += 5
                if score > best_score:
                    best_score = score
                    best_leaf = cand
            if best_leaf is not None:
                best_leaf.l0_codes.append(t_code)
                all_bp_codes.add(t_code)

        # Precompute PAT ownership values when needed for BS PAT folding/pat_link or PL PAT/NCI/Owners
        pat_total, pat_owners, pat_nci = cls._compute_coa_pat_ownership_vals(
            conso_tb, eff_coa, entity_hierarchy=entity_hierarchy
        )
        has_nonzero_nci_pat = any(abs(float(v or 0.0)) >= 0.005 for v in pat_nci.values())

        def _is_pat_l0_name(l0_code: str, target_role: str) -> bool:
            it = eff_coa.get_item(l0_code) if eff_coa else None
            nm = ((it.account_name if it else "") or "").lower()
            if not nm:
                return False
            if target_role == "NCI":
                return ("profit" in nm or "loss" in nm) and ("nci" in nm or "non-controlling" in nm or "non controlling" in nm)
            return ("profit" in nm or "loss" in nm) and ("year" in nm or "period" in nm) and ("owner" in nm or "attributable" in nm) and "nci" not in nm and "non-controlling" not in nm

        folded_pat_meta: Dict[str, Dict[str, Any]] = {}
        if stmt_type == "BS":
            has_explicit_pat_link = any(r.row_kind == "pat_link" for r in bp_rows)
            if not has_explicit_pat_link:
                eq_leaves = [r for r in bp_rows if r.row_kind == "line_item" and (r.account_nature or "") == "Equity"]
                owners_target = next(
                    (r for r in eq_leaves if any(_is_pat_l0_name(c, "OWNERS") for c in (r.l0_codes or []))),
                    None,
                )
                if owners_target is None:
                    owners_target = next(
                        (r for r in eq_leaves if any(k in (r.title or "").lower() for k in ("other equity", "retained earning", "reserves and surplus", "accumulated profit"))),
                        None,
                    )
                if owners_target is not None:
                    matched_l0 = next((c for c in (owners_target.l0_codes or []) if _is_pat_l0_name(c, "OWNERS")), "")
                    folded_pat_meta[owners_target.row_id] = {
                        "pat_folded_into_row": True,
                        "pat_folded_role": "PAT_OWNERS",
                        "pat_folded_amount": round(float(pat_owners.get("consolidated_net", 0.0) or 0.0), 2),
                        "pat_folded_l0_code": matched_l0,
                        "pat_folded_note": (
                            f"No dedicated Current Year Profit row in reference format — Profit/(Loss) for the year attributable to owners"
                            f"{f' ({matched_l0})' if matched_l0 else ''} is automatically linked into {owners_target.title}."
                        ),
                    }
                else:
                    # Insert dedicated pat_link row before Total equity / Total equity and liabilities
                    ins_idx = next(
                        (i for i, r in enumerate(bp_rows) if r.row_kind in ("subtotal", "grand_total") and ("total equity" in (r.title or "").lower() or ("equity" in (r.title or "").lower() and "liabilit" in (r.title or "").lower()))),
                        len(bp_rows),
                    )
                    auto_pat_row = FormatRowSpec(
                        row_id="bs_auto_pat",
                        statement_type="BS",
                        order=ins_idx,
                        row_kind="pat_link",
                        title="Current Year Profit / (Loss)",
                        level=1,
                        section_path=["EQUITY AND LIABILITIES", "Equity"],
                        account_nature="Equity",
                        pat_role="PAT_OWNERS",
                        style=FormatRowStyle(indent_level=2),
                    )
                    bp_rows.insert(ins_idx, auto_pat_row)
                    for tot_r in bp_rows[ins_idx + 1 :]:
                        if tot_r.row_kind in ("subtotal", "grand_total") and ("equity" in (tot_r.title or "").lower()):
                            if auto_pat_row.row_id not in tot_r.rollup_children_ids:
                                tot_r.rollup_children_ids.append(auto_pat_row.row_id)
                            if not tot_r.formula_expression and all(fc.row_id != auto_pat_row.row_id for fc in tot_r.formula_components):
                                tot_r.formula_components.append(FormatRowFormulaComponent(row_id=auto_pat_row.row_id, sign=1))

                if has_nonzero_nci_pat:
                    nci_target = next(
                        (r for r in eq_leaves if any(_is_pat_l0_name(c, "NCI") for c in (r.l0_codes or []))),
                        None,
                    )
                    if nci_target is None:
                        nci_target = next(
                            (r for r in eq_leaves if any(k in (r.title or "").lower() for k in ("non-controlling", "non controlling", "minority")) or re.search(r"\bnci\b", (r.title or "").lower())),
                            None,
                        )
                    if nci_target is not None:
                        matched_nci_l0 = next((c for c in (nci_target.l0_codes or []) if _is_pat_l0_name(c, "NCI")), "")
                        folded_pat_meta[nci_target.row_id] = {
                            "pat_folded_into_row": True,
                            "pat_folded_role": "PAT_NCI",
                            "pat_folded_amount": round(float(pat_nci.get("consolidated_net", 0.0) or 0.0), 2),
                            "pat_folded_l0_code": matched_nci_l0,
                            "pat_folded_note": (
                                f"NCI share of current year Profit/(Loss)"
                                f"{f' ({matched_nci_l0})' if matched_nci_l0 else ''} is automatically linked into {nci_target.title}."
                            ),
                        }
                    else:
                        ins_idx_nci = next(
                            (i for i, r in enumerate(bp_rows) if r.row_kind in ("subtotal", "grand_total") and ("total equity" in (r.title or "").lower() or ("equity" in (r.title or "").lower() and "liabilit" in (r.title or "").lower()))),
                            len(bp_rows),
                        )
                        auto_nci_row = FormatRowSpec(
                            row_id="bs_auto_pat_nci",
                            statement_type="BS",
                            order=ins_idx_nci,
                            row_kind="pat_link",
                            title="Current Year Profit / (Loss) - NCI",
                            level=1,
                            section_path=["EQUITY AND LIABILITIES", "Equity"],
                            account_nature="Equity",
                            pat_role="PAT_NCI",
                            style=FormatRowStyle(indent_level=2),
                        )
                        bp_rows.insert(ins_idx_nci, auto_nci_row)
                        for tot_r in bp_rows[ins_idx_nci + 1 :]:
                            if tot_r.row_kind in ("subtotal", "grand_total") and ("equity" in (tot_r.title or "").lower()):
                                if auto_nci_row.row_id not in tot_r.rollup_children_ids:
                                    tot_r.rollup_children_ids.append(auto_nci_row.row_id)
                                if not tot_r.formula_expression and all(fc.row_id != auto_nci_row.row_id for fc in tot_r.formula_components):
                                    tot_r.formula_components.append(FormatRowFormulaComponent(row_id=auto_nci_row.row_id, sign=1))

        line_meta_map = cls._resolve_blueprint_line_item_meta(
            coa, repaired_bp, stmt_type, note_number_overrides=note_number_overrides, legacy_note_mode=legacy_note_mode
        )

        def _row_negate_flag(r: FormatRowSpec) -> bool:
            nat = (r.account_nature or "").strip()
            return nat in ("Liability", "Equity", "Income", "OCI")

        # 1. First pass: evaluate leaf line_items, pat_links, and attribution rows
        computed_by_id: Dict[str, Dict[str, float]] = {}
        row_by_id: Dict[str, FormatRowSpec] = {r.row_id: r for r in bp_rows}

        for r in bp_rows:
            if r.row_kind == "line_item":
                vals = cls._sum_exact_codes(
                    conso_tb,
                    set(r.l0_codes or []),
                    negate=_row_negate_flag(r),
                    row_index=row_index,
                )
                if r.row_id in folded_pat_meta:
                    f_role = folded_pat_meta[r.row_id]["pat_folded_role"]
                    cls._add_accum(vals, pat_nci if f_role == "PAT_NCI" else pat_owners, sign=1.0)
                    vals = {k: round(float(v or 0.0), 2) for k, v in vals.items()}
                computed_by_id[r.row_id] = vals
            elif r.row_kind == "pat_link":
                if r.pat_role == "PAT_NCI" or "nci" in (r.title or "").lower():
                    computed_by_id[r.row_id] = dict(pat_nci)
                else:
                    computed_by_id[r.row_id] = dict(pat_owners)
            elif r.row_kind == "attribution_row":
                tl = (r.title or "").lower()
                pr = str(r.pat_role or "").upper()
                if pr.startswith("OCI_") or "other comprehensive" in tl:
                    # Wait until second pass if OCI subtotal exists; initialize zero here if no OCI rows
                    continue
                if pr.startswith("TOTAL_CI_"):
                    continue
                nci_v, own_v = cls._compute_nci_attribution(pat_total, entities, entity_hierarchy, conso_tb=conso_tb, coa=eff_coa)
                if pr == "PAT_NCI" or "non-controlling" in tl or "nci" in tl:
                    computed_by_id[r.row_id] = dict(nci_v)
                else:
                    computed_by_id[r.row_id] = dict(own_v)

        # 2. Second pass: recursively evaluate inline_rollup_header, subtotal, and grand_total (DAG-safe)
        evaluating: Set[str] = set()

        def _eval_row(rid: str) -> Dict[str, float]:
            if rid in computed_by_id:
                return computed_by_id[rid]
            if rid in evaluating:
                return cls._empty_accum(entities)
            r = row_by_id.get(rid)
            if r is None:
                return cls._empty_accum(entities)
            if r.row_kind in ("spacer", "statement_title", "section_header", "attribution_header"):
                return cls._empty_accum(entities)
            if r.row_kind == "attribution_row":
                pr = str(r.pat_role or "").upper()
                if pr.startswith("OCI_"):
                    oci_tot_row = next((x for x in bp_rows if x.pat_role == "OCI_TOTAL"), None)
                    oci_tot_vals = _eval_row(oci_tot_row.row_id) if oci_tot_row else cls._empty_accum(entities)
                    oci_nci_v, oci_own_v = cls._compute_nci_attribution(oci_tot_vals, entities, entity_hierarchy, conso_tb=conso_tb, coa=eff_coa)
                    res_attr = dict(oci_nci_v if pr == "OCI_NCI" else oci_own_v)
                    computed_by_id[rid] = res_attr
                    return res_attr
                if pr.startswith("TOTAL_CI_"):
                    tci_row = next((x for x in bp_rows if x.pat_role == "TOTAL_CI"), None)
                    tci_vals = _eval_row(tci_row.row_id) if tci_row else dict(pat_total)
                    tci_nci_v, tci_own_v = cls._compute_nci_attribution(tci_vals, entities, entity_hierarchy, conso_tb=conso_tb, coa=eff_coa)
                    res_attr = dict(tci_nci_v if pr == "TOTAL_CI_NCI" else tci_own_v)
                    computed_by_id[rid] = res_attr
                    return res_attr

            evaluating.add(rid)
            acc = cls._empty_accum(entities)
            if r.formula_expression:
                deps = StatementFormulaEngine.extract_dependencies(r, ordered_rows=bp_rows)
                dep_vals = {cid: _eval_row(cid) for cid in deps if cid != r.row_id}
                for ck in list(acc.keys()):
                    acc[ck] = StatementFormulaEngine.eval_python(
                        r,
                        bp_rows,
                        lambda cid, _ck=ck: float(dep_vals.get(cid, {}).get(_ck, 0.0) or 0.0),
                        row_by_id=row_by_id,
                        stmt_type=stmt_type,
                    )
            elif r.formula_components:
                has_pl_inc = stmt_type == "PL" and any(
                    row_by_id.get(other.row_id) and row_by_id[other.row_id].account_nature == "Income"
                    for other in r.formula_components
                )
                for fc in r.formula_components:
                    c_row = row_by_id.get(fc.row_id)
                    if c_row is None:
                        continue
                    c_vals = _eval_row(fc.row_id)
                    eff_sign = float(fc.sign)
                    # Canonical P&L sign polarity depends strictly on account_nature (never visual brackets)
                    if stmt_type == "PL" and c_row.row_kind == "line_item" and c_row.account_nature in ("Expense", "Tax"):
                        if eff_sign > 0 and has_pl_inc:
                            eff_sign = -1.0
                    cls._add_accum(acc, c_vals, sign=eff_sign)
            elif r.rollup_children_ids:
                has_pl_inc = stmt_type == "PL" and any(
                    row_by_id.get(ocid) and row_by_id[ocid].account_nature == "Income"
                    for ocid in r.rollup_children_ids
                )
                for cid in r.rollup_children_ids:
                    c_row = row_by_id.get(cid)
                    if c_row is None:
                        continue
                    c_vals = _eval_row(cid)
                    eff_sign = 1.0
                    if stmt_type == "PL" and c_row.account_nature in ("Expense", "Tax") and has_pl_inc:
                        eff_sign = -1.0
                    cls._add_accum(acc, c_vals, sign=eff_sign)
            elif r.pat_role == "PAT":
                acc = dict(pat_total)

            evaluating.discard(rid)
            rounded = {k: round(v, 2) for k, v in acc.items()}
            computed_by_id[rid] = rounded
            return rounded

        out_rows: List[Dict[str, Any]] = []
        total_assets_val: Optional[float] = None
        total_eq_liab_val: Optional[float] = None
        asset_sum = 0.0
        eq_liab_sum = 0.0
        used_bp_tags: Set[str] = set()

        for r in bp_rows:
            is_hdr = r.row_kind in ("statement_title", "section_header", "inline_rollup_header", "subtotal", "grand_total", "attribution_header")
            is_tot = r.row_kind in ("subtotal", "grand_total")
            is_inline = r.row_kind == "inline_rollup_header"
            is_calc = r.row_kind == "calculated"
            vals: Dict[str, float] = {}
            if r.row_kind in ("line_item", "inline_rollup_header", "subtotal", "grand_total", "calculated", "pat_link", "attribution_row"):
                vals = dict(_eval_row(r.row_id))

            tl_low = (r.title or "").strip().lower()
            is_bs_tot_assets = (
                stmt_type == "BS"
                and is_tot
                and "asset" in tl_low
                and "equity" not in tl_low
                and "liabilit" not in tl_low
                and "non-current" not in tl_low
                and "non current" not in tl_low
                and "current" not in tl_low
            )
            is_bs_tot_eq_liab = (
                stmt_type == "BS"
                and is_tot
                and (("equity" in tl_low and "liabilit" in tl_low) or "liabilities and equity" in tl_low)
            )
            if stmt_type == "BS":
                if r.row_kind == "line_item" or r.row_kind == "pat_link":
                    c_net = float(vals.get("consolidated_net", 0.0) or 0.0)
                    if r.account_nature == "Asset":
                        asset_sum += c_net
                    elif r.account_nature in ("Liability", "Equity") or r.row_kind == "pat_link":
                        eq_liab_sum += c_net
                if is_bs_tot_assets:
                    total_assets_val = float(vals.get("consolidated_net", 0.0) or 0.0)
                if is_bs_tot_eq_liab:
                    total_eq_liab_val = float(vals.get("consolidated_net", 0.0) or 0.0)

            negate_pres = _row_negate_flag(r) if r.row_kind == "line_item" else False
            if r.row_kind == "line_item" and r.row_id in line_meta_map:
                tag_out, can_tag, row_coa_code, note_num = line_meta_map[r.row_id]
            else:
                if is_bs_tot_assets and "TOTAL_ASSETS" not in used_bp_tags:
                    tag_out = "TOTAL_ASSETS"
                elif is_bs_tot_eq_liab and "TOTAL_EQUITY_LIAB" not in used_bp_tags:
                    tag_out = "TOTAL_EQUITY_LIAB"
                elif stmt_type == "BS" and is_tot and "total equity" in tl_low and "SUM_EQUITY" not in used_bp_tags:
                    tag_out = "SUM_EQUITY"
                elif stmt_type == "BS" and is_tot and "total liabilities" in tl_low and "TOTAL_LIAB" not in used_bp_tags:
                    tag_out = "TOTAL_LIAB"
                else:
                    tag_out = r.pat_role or r.row_id
                can_tag = tag_out
                row_coa_code = ""
                note_num = ""
            used_bp_tags.add(tag_out)

            f_meta = folded_pat_meta.get(r.row_id) or {}
            out_rows.append({
                "row_id": r.row_id,
                "row_kind": r.row_kind,
                "is_spacer": r.row_kind == "spacer",
                "title": r.title,
                "coa_code": row_coa_code,
                "level": int(r.level or 1),
                "l0_codes": list(r.l0_codes or []),
                "negate_presentation": negate_pres,
                "is_header": is_hdr,
                "is_total": is_tot,
                "is_inline_total": is_inline,
                "is_calculated": is_calc,
                "is_statement_title": r.row_kind == "statement_title",
                "is_pat_link": r.row_kind == "pat_link",
                "pat_role": r.pat_role,
                "pat_folded_into_row": bool(f_meta.get("pat_folded_into_row", False)),
                "pat_folded_role": f_meta.get("pat_folded_role"),
                "pat_folded_amount": f_meta.get("pat_folded_amount"),
                "pat_folded_l0_code": f_meta.get("pat_folded_l0_code"),
                "pat_folded_note": f_meta.get("pat_folded_note"),
                "note": note_num,
                "formula": "=SUM(BLUEPRINT_COMPONENTS)" if (is_tot or is_inline or is_calc) else ("=SUMIFS(Consolidated_TB!{col}, ...)" if r.row_kind == "line_item" else None),
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": stmt_type,
                "section_path": list(r.section_path or []),
                "account_nature": r.account_nature,
                "rollup_children_ids": list(r.rollup_children_ids or []),
                "formula_components": [fc.model_dump(mode="json") for fc in (r.formula_components or [])],
                "formula_expression": r.formula_expression,
                "sign_presentation": r.sign_presentation,
                "number_format": r.number_format,
                "style": r.style.model_dump(mode="json"),
                "values": vals,
            })

        res: Dict[str, Any] = {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": out_rows,
            "is_coa_driven": True,
            "is_blueprint_driven": True,
            "blueprint_id": repaired_bp.blueprint_id,
        }
        if stmt_type == "BS":
            ta = round(total_assets_val if total_assets_val is not None else asset_sum, 2)
            tel = round(total_eq_liab_val if total_eq_liab_val is not None else eq_liab_sum, 2)
            var = round(abs(ta - tel), 2)
            res["total_assets"] = ta
            res["total_equity_and_liabilities"] = tel
            res["variance"] = var
            res["is_balanced"] = var < 0.05
        return res
