"""Interactive Financial Statement Builder for IND AS Balance Sheet & Profit and Loss.

Institutional-grade IND AS 110 / Schedule III financial statement generator.
Computes multi-entity comparative matrices with 100% active formula references.
"""

from typing import Any, Dict, List, Optional, Set, Tuple
import re
from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy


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
        """Returns every distinct BS & P&L Level-1 line item in the Company COA (falling back to NOTE_HIERARCHY_SECTIONS if flat)."""
        if not coa or not coa.get_hierarchy_tree().get("has_hierarchy"):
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

    @classmethod
    def _sum_exact_codes(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        target_codes: Set[str],
        negate: bool = False,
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
        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            if code not in target_codes:
                continue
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
        tree = coa.get_hierarchy_tree()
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
        return cls._sum_exact_codes(conso_tb, pl_codes, negate=True)

    @staticmethod
    def _has_post_audit_columns(conso_tb: ConsolidatedTrialBalance) -> bool:
        return any(
            getattr(r, "pre_audit_consolidated_total", None) is not None
            or abs(float(getattr(r, "transactional_adjustments", 0.0) or 0.0)) > 0.001
            or abs(float(getattr(r, "presentational_reclass", 0.0) or 0.0)) > 0.001
            for r in (conso_tb.rows or [])
        )

    @classmethod
    def _build_coa_driven_balance_sheet(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: ChartOfAccounts,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
    ) -> Dict[str, Any]:
        """Builds a 100% COA-driven IND AS Consolidated Balance Sheet where Total Assets == Total Equity + Liabilities."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

        tree = coa.get_hierarchy_tree()
        bs_tree = tree["BS"]
        l0_meta = tree["l0_to_meta"]

        # Map all Consolidated_TB codes currently assigned to BS L1s
        assigned_codes: Set[str] = set()
        for l3 in bs_tree:
            for l1 in l3["direct_l1"]:
                assigned_codes.update(l1["l0_codes"])
            for l2 in l3["l2_groups"]:
                for l1 in l2["l1_items"]:
                    assigned_codes.update(l1["l0_codes"])

        # Slot any unassigned BS/OCI Consolidated_TB accounts (e.g. Capital Reserve E210103, FCTR O620102, or short codes)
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

        def _attach_unassigned_bs(code: str, desc: str, cls_key: str) -> None:
            desc_l = desc.lower()
            code_l = code.lower()
            best_target = None
            best_score = -1
            for l3 in bs_tree:
                if l3.get("account_type") != cls_key and cls_key.lower() not in l3["title"].lower():
                    continue
                all_l1s = list(l3["direct_l1"]) + [l1 for l2 in l3["l2_groups"] for l1 in l2["l1_items"]]
                for x in all_l1s:
                    score = 0
                    xt = x["title"].lower()
                    xc = str(x.get("coa_code") or "").lower()
                    if any(lc.lower().startswith(code_l) or code_l.startswith(lc.lower()[:5]) for lc in x["l0_codes"] if len(lc) >= 4):
                        score += 10
                    if xc and len(code_l) >= 4 and xc.startswith(code_l[1:5]):
                        score += 8
                    if desc_l and (desc_l in xt or xt in desc_l or any(w in xt for w in desc_l.split() if len(w) > 3)):
                        score += 6
                    if any(k in xt for k in ("other reserve", "other non-current", "other current", "other")):
                        score += 1
                    if score > best_score:
                        best_score = score
                        best_target = x
            if best_target is not None and code not in best_target["l0_codes"]:
                best_target["l0_codes"].append(code)

        for u_code, u_desc, u_cls in unassigned_rows:
            _attach_unassigned_bs(u_code, u_desc, u_cls)

        pat_vals = cls._compute_coa_pat_vals(conso_tb, coa)
        computed_rows: List[Dict[str, Any]] = []
        used_canonical_tags: Set[str] = set()
        l3_totals_by_type: Dict[str, Dict[str, float]] = {
            "Asset": cls._empty_accum(entities),
            "Equity": cls._empty_accum(entities),
            "Liability": cls._empty_accum(entities),
        }
        pat_injected = False

        def _make_l1_row(l1: Dict[str, Any], l3_title: str, l2_title: str, l3_cls: str) -> Tuple[Dict[str, Any], Dict[str, float]]:
            can_tag, default_note = cls._match_coa_l1_to_canonical(
                l1["title"], l1["coa_code"], l2_title, l3_title, "BS", legacy_note_mode=legacy_note_mode
            )
            tag_out = can_tag if can_tag not in used_canonical_tags else f"COA_{l1['coa_code']}"
            used_canonical_tags.add(can_tag)
            note_num = cls._resolve_note_number(tag_out, str(l1.get("coa_code") or ""), default_note, note_number_overrides)
            negate = l3_cls in ("Liability", "Equity")
            codes = list(l1["l0_codes"])
            vals = cls._sum_exact_codes(conso_tb, set(codes), negate=negate)
            row_dict = {
                "title": l1["title"],
                "coa_code": l1["coa_code"],
                "l0_codes": codes,
                "negate_presentation": negate,
                "is_header": False,
                "is_total": False,
                "note": note_num,
                "formula": "=SUMIFS(Consolidated_TB!{col}, ...)",
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": "BS",
                "section_path": [s for s in ["Balance Sheet", l3_title, l2_title] if s],
                "values": vals,
            }
            return row_dict, vals

        for l3_idx, l3 in enumerate(bs_tree, start=1):
            l3_title = l3["title"]
            l3_cls = l3.get("account_type", "Asset")
            if "equity" in l3_title.lower() or "comprehensive" in l3_title.lower() or "oci" in l3_title.lower():
                bucket = "Equity"
            elif "liabilit" in l3_title.lower():
                bucket = "Liability"
            else:
                bucket = "Asset"

            computed_rows.append({
                "title": l3_title,
                "is_header": True,
                "is_total": False,
                "note": "",
                "formula": None,
                "tag": f"H_L3_{l3_idx}",
                "statement_type": "BS",
                "section_path": ["Balance Sheet", l3_title],
                "values": {},
            })

            l3_accum = cls._empty_accum(entities)

            for l1 in l3["direct_l1"]:
                r_dict, vals = _make_l1_row(l1, l3_title, "", l3_cls)
                computed_rows.append(r_dict)
                cls._add_accum(l3_accum, vals)

            for l2_idx, l2 in enumerate(l3["l2_groups"], start=1):
                l2_title = l2["title"]
                computed_rows.append({
                    "title": l2_title,
                    "is_header": True,
                    "is_total": False,
                    "note": "",
                    "formula": None,
                    "tag": f"H_L2_{l3_idx}_{l2_idx}",
                    "statement_type": "BS",
                    "section_path": ["Balance Sheet", l3_title, l2_title],
                    "values": {},
                })
                l2_accum = cls._empty_accum(entities)
                for l1 in l2["l1_items"]:
                    r_dict, vals = _make_l1_row(l1, l3_title, l2_title, l3_cls)
                    computed_rows.append(r_dict)
                    cls._add_accum(l2_accum, vals)
                    # Roll Current-Year PAT directly into Retained Earnings / Equity so BS balances
                    if bucket == "Equity" and not pat_injected and "retained" in l1["title"].lower():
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
                            "section_path": ["Balance Sheet", l3_title, l2_title],
                            "values": dict(pat_vals),
                        })
                        cls._add_accum(l2_accum, pat_vals)

                l2_tag = "SUM_L2_" + re.sub(r"[^A-Z0-9]+", "_", l2_title.upper()).strip("_")
                if "non-current assets" in l2_title.lower():
                    l2_tag = "SUM_NCA"
                elif "current assets" in l2_title.lower():
                    l2_tag = "SUM_CA"
                elif "non-current liabilities" in l2_title.lower():
                    l2_tag = "SUM_NCL"
                elif "current liabilities" in l2_title.lower():
                    l2_tag = "SUM_CL"
                computed_rows.append({
                    "title": f"Total {l2_title}",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(L2_ROWS)",
                    "tag": l2_tag,
                    "statement_type": "BS",
                    "section_path": ["Balance Sheet", l3_title, l2_title],
                    "values": {k: round(v, 2) for k, v in l2_accum.items()},
                })
                cls._add_accum(l3_accum, l2_accum)

            if bucket == "Equity" and not pat_injected:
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
                    "section_path": ["Balance Sheet", l3_title],
                    "values": dict(pat_vals),
                })
                cls._add_accum(l3_accum, pat_vals)

            cls._add_accum(l3_totals_by_type[bucket], l3_accum)
            l3_tag = "TOTAL_ASSETS" if bucket == "Asset" else ("TOTAL_LIAB" if bucket == "Liability" else "SUM_EQUITY")
            # Avoid duplicate SUM_EQUITY if OCI is a separate L3 section
            if bucket == "Equity" and any(r.get("tag") == "SUM_EQUITY" for r in computed_rows):
                l3_tag = f"TOTAL_L3_{l3_idx}"
            computed_rows.append({
                "title": f"TOTAL {l3_title.upper()}",
                "is_header": True,
                "is_total": True,
                "note": "",
                "formula": "=SUM(L3_ROWS)",
                "tag": l3_tag,
                "statement_type": "BS",
                "section_path": ["Balance Sheet", l3_title],
                "values": {k: round(v, 2) for k, v in l3_accum.items()},
            })

        total_eq_liab_vals = cls._empty_accum(entities)
        cls._add_accum(total_eq_liab_vals, l3_totals_by_type["Equity"])
        cls._add_accum(total_eq_liab_vals, l3_totals_by_type["Liability"])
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

        total_assets = round(l3_totals_by_type["Asset"]["consolidated_net"], 2)
        total_eq_liab = round(total_eq_liab_vals["consolidated_net"], 2)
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
        }

    @classmethod
    def build_balance_sheet(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: Optional[ChartOfAccounts] = None,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
        legacy_note_mode: bool = False,
    ) -> Dict[str, Any]:
        """Generates IND AS Consolidated Balance Sheet structure (COA-driven when COA hierarchy exists)."""
        if coa is not None and coa.get_hierarchy_tree().get("has_hierarchy"):
            return cls._build_coa_driven_balance_sheet(
                conso_tb, coa, note_number_overrides=note_number_overrides, legacy_note_mode=legacy_note_mode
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
            l0_meta = coa.get_hierarchy_tree().get("l0_to_meta", {}) if coa else {}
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
    ) -> Dict[str, Any]:
        """Builds a 100% COA-driven IND AS Consolidated Statement of Profit & Loss."""
        entities = conso_tb.entity_codes
        elim_cols = [f"{ec} Elim" for ec in entities]
        has_pa = cls._has_post_audit_columns(conso_tb)
        cols = (
            ["Line Item", "Note"] + entities + ["Total Entities"] + elim_cols
            + (["Total Eliminations", "Pre-Audit", "Trans. Adj", "Reclass", "Consolidated Net"] if has_pa else ["Total Eliminations", "Consolidated Net"])
        )

        tree = coa.get_hierarchy_tree()
        pl_tree = tree["PL"]

        # Slot any unassigned PL Consolidated_TB accounts
        assigned_codes: Set[str] = set()
        for l3 in pl_tree:
            for l1 in l3["direct_l1"]:
                assigned_codes.update(l1["l0_codes"])
            for l2 in l3["l2_groups"]:
                for l1 in l2["l1_items"]:
                    assigned_codes.update(l1["l0_codes"])

        for row in conso_tb.rows:
            code = (row.account_code or "").strip()
            if code in assigned_codes:
                continue
            eff = coa.get_effective_classification(code)
            if eff is None:
                eff, _ = ChartOfAccounts._infer_classification_from_labels(row.account_description or "", None, code)
            if eff not in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                continue
            target_l3 = "Income" if eff == AccountClassification.INCOME else "Expenses"
            desc_l = (row.account_description or "").strip().lower()
            code_l = code.lower()
            best_target = None
            best_score = -1
            for l3 in pl_tree:
                if target_l3.lower() not in l3["title"].lower():
                    continue
                all_l1s = list(l3["direct_l1"]) + [l1 for l2 in l3["l2_groups"] for l1 in l2["l1_items"]]
                for x in all_l1s:
                    score = 0
                    xt = x["title"].lower()
                    xc = str(x.get("coa_code") or "").lower()
                    if any(lc.lower().startswith(code_l) or code_l.startswith(lc.lower()[:5]) or code_l in lc.lower() for lc in x["l0_codes"] if len(lc) >= 4):
                        score += 10
                    if xc and len(code_l) >= 4 and xc.startswith(code_l[:4]):
                        score += 8
                    if desc_l and (desc_l in xt or xt in desc_l or any(w in xt for w in desc_l.split() if len(w) > 4)):
                        score += 6
                    if score > best_score:
                        best_score = score
                        best_target = x
            if best_target is not None and code not in best_target["l0_codes"]:
                best_target["l0_codes"].append(code)

        computed_rows: List[Dict[str, Any]] = []
        used_canonical_tags: Set[str] = set()
        inc_accum = cls._empty_accum(entities)
        exp_accum = cls._empty_accum(entities)
        tax_accum = cls._empty_accum(entities)

        def _make_pl_l1_row(l1: Dict[str, Any], l3_title: str, l2_title: str, is_income: bool) -> Tuple[Dict[str, Any], Dict[str, float]]:
            can_tag, default_note = cls._match_coa_l1_to_canonical(l1["title"], l1["coa_code"], l2_title, l3_title, "PL")
            tag_out = can_tag if can_tag not in used_canonical_tags else f"COA_{l1['coa_code']}"
            used_canonical_tags.add(can_tag)
            note_num = cls._resolve_note_number(tag_out, str(l1.get("coa_code") or ""), default_note, note_number_overrides)
            codes = list(l1["l0_codes"])
            vals = cls._sum_exact_codes(conso_tb, set(codes), negate=is_income)
            row_dict = {
                "title": l1["title"],
                "coa_code": l1["coa_code"],
                "l0_codes": codes,
                "negate_presentation": is_income,
                "is_header": False,
                "is_total": False,
                "note": note_num,
                "formula": "=SUMIFS(Consolidated_TB!{col}, ...)",
                "tag": tag_out,
                "canonical_tag": can_tag,
                "statement_type": "PL",
                "section_path": [s for s in ["Statement of Profit and Loss", l3_title, l2_title] if s],
                "values": vals,
            }
            return row_dict, vals

        for l3_idx, l3 in enumerate(pl_tree, start=1):
            l3_title = l3["title"]
            is_income = "income" in l3_title.lower() or "revenue" in l3_title.lower()
            computed_rows.append({
                "title": l3_title,
                "is_header": True,
                "is_total": False,
                "note": "",
                "formula": None,
                "tag": "H_INC" if is_income else "H_EXP",
                "statement_type": "PL",
                "section_path": ["Statement of Profit and Loss", l3_title],
                "values": {},
            })

            tax_rows_deferred: List[Tuple[Dict[str, Any], Dict[str, float]]] = []
            for l1 in l3["direct_l1"]:
                is_tax = (not is_income) and cls._is_income_tax_l1(l1["title"], l2_title="")
                r_dict, vals = _make_pl_l1_row(l1, l3_title, "", is_income)
                if is_tax:
                    tax_rows_deferred.append((r_dict, vals))
                else:
                    computed_rows.append(r_dict)
                    cls._add_accum(inc_accum if is_income else exp_accum, vals)

            for l2 in l3["l2_groups"]:
                for l1 in l2["l1_items"]:
                    is_tax = (not is_income) and cls._is_income_tax_l1(l1["title"], l2_title=l2["title"])
                    r_dict, vals = _make_pl_l1_row(l1, l3_title, l2["title"], is_income)
                    if is_tax:
                        tax_rows_deferred.append((r_dict, vals))
                    else:
                        computed_rows.append(r_dict)
                        cls._add_accum(inc_accum if is_income else exp_accum, vals)

            if is_income:
                computed_rows.append({
                    "title": "Total Income",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(INCOME_ROWS)",
                    "tag": "TOTAL_INCOME",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss", l3_title],
                    "values": {k: round(v, 2) for k, v in inc_accum.items()},
                })
            else:
                computed_rows.append({
                    "title": "Total Expenses",
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "formula": "=SUM(EXPENSE_ROWS)",
                    "tag": "TOTAL_EXP",
                    "statement_type": "PL",
                    "section_path": ["Statement of Profit and Loss", l3_title],
                    "values": {k: round(v, 2) for k, v in exp_accum.items()},
                })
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

        if not any(r.get("tag") == "PBT" for r in computed_rows):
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

        return {
            "period": conso_tb.period,
            "currency": conso_tb.currency,
            "columns": cols,
            "rows": computed_rows,
            "is_coa_driven": True,
        }

    @classmethod
    def build_profit_and_loss(
        cls,
        conso_tb: ConsolidatedTrialBalance,
        coa: Optional[ChartOfAccounts] = None,
        entity_hierarchy: Optional[EntityHierarchy] = None,
        note_number_overrides: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Generates IND AS Consolidated Statement of Profit and Loss structure."""
        if coa is not None and coa.get_hierarchy_tree().get("has_hierarchy"):
            return cls._build_coa_driven_profit_and_loss(
                conso_tb, coa, entity_hierarchy=entity_hierarchy, note_number_overrides=note_number_overrides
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
            if "other non-current" in t or ("non-current" in l2_l and ("loan" in t or "other financial" in t or "tax asset" in t)):
                return ("OTHER_NCA", "5")
            if "share capital" in t or "equity capital" in t:
                return ("EQUITY_CAPITAL", "11")
            if "fctr" in t or "translation" in t:
                return ("FCTR", "13")
            if "non-controlling" in t or "nci" in t:
                return ("NCI", "14")
            if "retained" in t or "reserve" in t or "other equity" in t or "equity" in l3_l or "comprehensive" in l3_l or "oci" in l3_l:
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
    def build_coa_statement_formats(
        cls,
        coa: Optional[ChartOfAccounts],
        note_number_overrides: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Extracts Balance Sheet and P&L formats directly from a Company COA (L3 -> L2 -> L1), excluding L0 TB accounts."""
        if not coa or not coa.items:
            return {
                "has_coa": False,
                "balance_sheet": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0},
                "profit_and_loss": {"rows": [], "l1_count": 0, "l2_count": 0, "l3_count": 0, "l0_count": 0},
                "warnings": [],
            }

        tree = coa.get_hierarchy_tree()
        trees: Dict[str, List[Dict[str, Any]]] = {"BS": tree.get("BS", []), "PL": tree.get("PL", [])}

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
                    direct_l1 = []
                    for it in items_list:
                        can_tag, note_num = cls._match_coa_l1_to_canonical(it.account_name, it.account_code, "", grp, st_key)
                        direct_l1.append({
                            "title": it.account_name,
                            "coa_code": it.account_code,
                            "l0_codes": [it.account_code],
                            "l2": "",
                            "l3": grp,
                        })
                    trees[st_key].append({"title": grp, "code": "", "l2_groups": [], "direct_l1": direct_l1})

        def _flatten_statement(stmt: str) -> Dict[str, Any]:
            rows: List[Dict[str, Any]] = []
            l1_count = 0
            l2_count = 0
            l3_count = 0
            l0_seen: Set[str] = set()
            used_tags: Set[str] = set()

            for l3_idx, l3_node in enumerate(trees[stmt], start=1):
                l3_count += 1
                l3_title = l3_node["title"]
                rows.append({
                    "title": l3_title,
                    "coa_code": l3_node.get("code") or "",
                    "level": 3,
                    "is_header": True,
                    "is_total": False,
                    "note": "",
                    "tag": f"COA_L3_{stmt}_{l3_idx}",
                    "statement_type": stmt,
                    "l0_count": 0,
                })

                def _append_l1(entry: Dict[str, Any], l2_lbl: str) -> None:
                    nonlocal l1_count
                    l1_count += 1
                    can_tag, default_note = cls._match_coa_l1_to_canonical(entry["title"], entry["coa_code"], l2_lbl, l3_title, stmt)
                    tag_out = can_tag if can_tag not in used_tags else f"COA_{entry['coa_code']}"
                    used_tags.add(can_tag)
                    note_num = cls._resolve_note_number(tag_out, str(entry.get("coa_code") or ""), default_note, note_number_overrides)
                    l0s = list(entry.get("l0_codes") or [])
                    l0_seen.update(l0s)
                    rows.append({
                        "title": entry["title"],
                        "coa_code": entry["coa_code"],
                        "level": 1,
                        "is_header": False,
                        "is_total": False,
                        "note": note_num,
                        "tag": tag_out,
                        "coa_tag": f"COA_{entry['coa_code']}",
                        "statement_type": stmt,
                        "section_path": [s for s in [l3_title, l2_lbl] if s],
                        "l0_count": len(l0s),
                    })

                for item in l3_node.get("direct_l1", []):
                    _append_l1(item, "")

                for l2_idx, l2_node in enumerate(l3_node.get("l2_groups", []), start=1):
                    l2_count += 1
                    l2_title = l2_node["title"]
                    rows.append({
                        "title": l2_title,
                        "coa_code": l2_node.get("code") or "",
                        "level": 2,
                        "is_header": True,
                        "is_total": False,
                        "note": "",
                        "tag": f"COA_L2_{stmt}_{l3_idx}_{l2_idx}",
                        "statement_type": stmt,
                        "l0_count": 0,
                    })
                    for item in l2_node.get("l1_items", []):
                        _append_l1(item, l2_title)
                    if l2_node.get("l1_items"):
                        rows.append({
                            "title": f"Total {l2_title}",
                            "coa_code": "",
                            "level": 2,
                            "is_header": True,
                            "is_total": True,
                            "note": "",
                            "tag": f"SUM_L2_{stmt}_{l3_idx}_{l2_idx}",
                            "statement_type": stmt,
                            "l0_count": 0,
                        })

                rows.append({
                    "title": f"TOTAL {l3_title.upper()}",
                    "coa_code": "",
                    "level": 3,
                    "is_header": True,
                    "is_total": True,
                    "note": "",
                    "tag": f"TOTAL_L3_{stmt}_{l3_idx}",
                    "statement_type": stmt,
                    "l0_count": 0,
                })
            return {
                "rows": rows,
                "l1_count": l1_count,
                "l2_count": l2_count,
                "l3_count": l3_count,
                "l0_count": len(l0_seen),
            }

        bs_fmt = _flatten_statement("BS")
        pl_fmt = _flatten_statement("PL")
        warnings: List[str] = []
        if bs_fmt["l1_count"] == 0:
            warnings.append("No Balance Sheet line items detected in parsed Chart of Accounts.")
        if pl_fmt["l1_count"] == 0:
            warnings.append("No Profit & Loss line items detected in parsed Chart of Accounts.")
        return {
            "has_coa": True,
            "balance_sheet": bs_fmt,
            "profit_and_loss": pl_fmt,
            "warnings": warnings,
        }
