"""Multi-Period Comparative Matrix Assembly Engine.

Combines 2..N Consolidation Runs (read-only) and/or Manually Uploaded Period Statements
into unified IND AS Balance Sheet and Profit & Loss comparison matrices with:
- Zero-filling for missing lines
- Section-aware insertion of newly uploaded lines
- Comparison-scoped section realignment (zero mutation of source runs)
- Dynamic subtotal recalculation, denomination scaling, variance math, and sparkline series
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.core.multi_period_ingestor import _BS_CANONICAL_SPECS, _PL_CANONICAL_SPECS, _normalize_title
from fs_conso.core.run_manager import RunManager, run_manager as default_run_manager
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.denomination import get_denomination_factor, get_denomination_label, normalize_denomination
from fs_conso.models.multi_period import (
    BS_SECTION_META,
    PL_SECTION_META,
    MultiPeriodComparison,
    PeriodColumn,
    StatementKind,
    UploadedStatementData,
)


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", _normalize_title(text)).strip("_").upper()
    return s[:48] or "CUSTOM_LINE"


class MultiPeriodBuilder:
    """Assembles unified multi-period Balance Sheet & P&L comparative structures."""

    BS_CANONICAL_SECTIONS_ORDER = ["H_NCA", "H_CA", "H_EQUITY", "H_NCL", "H_CL"]
    PL_CANONICAL_SECTIONS_ORDER = ["H_INC", "H_EXP", "H_TAX", "H_ATTR"]

    @classmethod
    def build_comparison_matrices(
        cls,
        comparison: MultiPeriodComparison,
        run_mgr: Optional[RunManager] = None,
    ) -> Dict[str, Any]:
        """Builds unified BS and PL comparative matrices for a saved MultiPeriodComparison."""
        rm = run_mgr or default_run_manager
        norm_denom = normalize_denomination(comparison.denomination)
        denom_factor = get_denomination_factor(norm_denom)
        denom_label = get_denomination_label(norm_denom)

        # Sort periods chronologically (DESC = newest first, ASC = oldest first), preserving display_order on ties
        def _sort_key(col: PeriodColumn) -> Tuple[int, str, int]:
            dt = col.cutoff_date or ""
            has_dt = 1 if re.match(r"^\d{4}-\d{2}-\d{2}$", dt) else 0
            return (has_dt, dt, -col.display_order if comparison.sort_order == "DESC" else col.display_order)

        ordered_cols = sorted(
            comparison.periods,
            key=lambda c: (
                c.cutoff_date or ("0000-00-00" if comparison.sort_order == "DESC" else "9999-99-99"),
                -c.display_order if comparison.sort_order == "DESC" else c.display_order,
            ),
            reverse=(comparison.sort_order == "DESC"),
        )
        # Ensure columns without dates don't accidentally jump ahead/behind unpredictably when mixed
        chronological_cols = sorted(
            comparison.periods,
            key=lambda c: (c.cutoff_date or "9999-99-99", c.display_order),
        )

        all_runs = bool(ordered_cols) and all(c.source_type == "RUN" for c in ordered_cols)
        available_entities: List[str] = []
        run_payloads: Dict[str, Dict[str, Any]] = {}

        for col in ordered_cols:
            if col.source_type == "RUN" and col.run_id:
                run_rec = rm.get_run(col.run_id, comparison.company_id)
                bs_raw, pl_raw, ents = cls._extract_run_statements_readonly(run_rec)
                run_payloads[col.column_id] = {
                    "run_rec": run_rec,
                    "BS": bs_raw,
                    "PL": pl_raw,
                    "entities": ents,
                }
                for e in ents:
                    if e not in available_entities:
                        available_entities.append(e)

        eff_entity_scope = comparison.entity_scope if all_runs else "CONSOLIDATED_NET"
        if eff_entity_scope != "CONSOLIDATED_NET" and eff_entity_scope not in available_entities:
            eff_entity_scope = "CONSOLIDATED_NET"

        bs_matrix = cls._build_single_statement(
            statement_type="BS",
            comparison=comparison,
            ordered_cols=ordered_cols,
            chronological_cols=chronological_cols,
            run_payloads=run_payloads,
            entity_scope=eff_entity_scope,
            denom_factor=denom_factor,
        )
        pl_matrix = cls._build_single_statement(
            statement_type="PL",
            comparison=comparison,
            ordered_cols=ordered_cols,
            chronological_cols=chronological_cols,
            run_payloads=run_payloads,
            entity_scope=eff_entity_scope,
            denom_factor=denom_factor,
        )

        # Collect existing custom line catalog across this comparison for future upload unification
        custom_catalog = []
        seen_custom = set()
        for st_key, mat in (("BS", bs_matrix), ("PL", pl_matrix)):
            for row in mat["rows"]:
                if row.get("is_custom") and row.get("tag") not in seen_custom:
                    seen_custom.add(row["tag"])
                    custom_catalog.append({
                        "statement_type": st_key,
                        "tag": row["tag"],
                        "title": row["title"],
                        "section_key": row.get("section_key", ""),
                    })

        return {
            "comparison": comparison.model_dump(mode="json"),
            "denomination": norm_denom,
            "denomination_factor": denom_factor,
            "denomination_label": denom_label,
            "all_runs": all_runs,
            "effective_entity_scope": eff_entity_scope,
            "available_entities": available_entities,
            "custom_lines_catalog": custom_catalog,
            "balance_sheet": bs_matrix,
            "profit_and_loss": pl_matrix,
        }

    @staticmethod
    def _extract_run_statements_readonly(
        run_rec: Optional[Dict[str, Any]],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[str]]:
        if not run_rec:
            return None, None, []
        state = run_rec.get("state") or {}
        fs = state.get("financial_statements") or {}
        bs = fs.get("balance_sheet")
        pl = fs.get("profit_and_loss")

        if (not bs or not pl) and state.get("consolidated_tb"):
            try:
                ctb = ConsolidatedTrialBalance(**state["consolidated_tb"])
                bs = bs or FinancialStatementBuilder.build_balance_sheet(ctb)
                pl = pl or FinancialStatementBuilder.build_profit_and_loss(ctb)
            except Exception:
                pass

        entities: List[str] = []
        if bs and isinstance(bs.get("columns"), list):
            cols = bs["columns"]
            if "Total Entities" in cols:
                entities = [str(c) for c in cols[2 : cols.index("Total Entities")]]
        elif state.get("consolidated_tb") and isinstance(state["consolidated_tb"], dict):
            entities = [str(c) for c in (state["consolidated_tb"].get("entity_codes") or [])]

        return bs, pl, entities

    @classmethod
    def _build_single_statement(
        cls,
        statement_type: StatementKind,
        comparison: MultiPeriodComparison,
        ordered_cols: List[PeriodColumn],
        chronological_cols: List[PeriodColumn],
        run_payloads: Dict[str, Dict[str, Any]],
        entity_scope: str,
        denom_factor: float,
    ) -> Dict[str, Any]:
        specs = _BS_CANONICAL_SPECS if statement_type == "BS" else _PL_CANONICAL_SPECS
        sec_meta = BS_SECTION_META if statement_type == "BS" else PL_SECTION_META
        note_map = FinancialStatementBuilder.get_note_catalog_map()

        # Map canonical tag -> (title, section_key, note_num)
        canon_info: Dict[str, Dict[str, Any]] = {}
        for tag, title, sec_key in specs:
            effective_sec = comparison.section_overrides.get(f"{statement_type}:{tag}", sec_key)
            if effective_sec not in sec_meta:
                effective_sec = sec_key
            canon_info[tag] = {
                "tag": tag,
                "title": title,
                "default_section": sec_key,
                "section_key": effective_sec,
                "note": (note_map.get(tag) or {}).get("note_number", ""),
                "is_realigned": effective_sec != sec_key,
            }

        # Extract per-column availability, raw values keyed by row_tag, and provenance
        col_meta_list: List[Dict[str, Any]] = []
        col_values: Dict[str, Dict[str, float]] = {}  # col_id -> { tag -> raw_amount }
        col_provenance: Dict[str, Dict[str, str]] = {}  # col_id -> { tag -> provenance string }
        custom_rows_registry: Dict[str, Dict[str, Any]] = {}  # custom_tag -> { title, section_key, source_labels }

        for col in ordered_cols:
            cid = col.column_id
            col_values[cid] = {}
            col_provenance[cid] = {}

            if col.source_type == "RUN":
                rp = run_payloads.get(cid, {})
                stmt_obj = rp.get(statement_type)
                avail = bool(stmt_obj and stmt_obj.get("rows"))
                run_rec = rp.get("run_rec") or {}

                if avail:
                    for r in stmt_obj["rows"]:
                        if r.get("is_header") or r.get("is_total"):
                            continue
                        tag = r.get("tag")
                        if not tag:
                            continue
                        vals_dict = r.get("values") or {}
                        if entity_scope == "CONSOLIDATED_NET":
                            raw_val = float(vals_dict.get("consolidated_net", 0.0) or 0.0)
                            prov = f"Run {col.run_id} · Consolidated Net"
                        else:
                            if f"{entity_scope}_net" in vals_dict:
                                raw_val = float(vals_dict.get(f"{entity_scope}_net", 0.0) or 0.0)
                            else:
                                raw_val = float(vals_dict.get(entity_scope, 0.0) or 0.0) + float(
                                    vals_dict.get(f"{entity_scope}_elim", 0.0) or 0.0
                                )
                            prov = f"Run {col.run_id} · {entity_scope} Net"
                        col_values[cid][tag] = round(raw_val, 2)
                        col_provenance[cid][tag] = prov

                col_meta_list.append({
                    "column_id": cid,
                    "source_type": "RUN",
                    "label": col.label,
                    "cutoff_date": col.cutoff_date,
                    "run_id": col.run_id,
                    "run_name": col.run_name,
                    "run_version": col.run_version,
                    "run_status": run_rec.get("status") or col.run_status,
                    "statement_available": avail,
                    "has_reconciliation_warning": False,
                    "source_summary": f"Run · v{col.run_version or 1}",
                })
            else:
                stmt_data: Optional[UploadedStatementData] = col.bs_data if statement_type == "BS" else col.pl_data
                avail = stmt_data is not None

                if stmt_data is not None:
                    for ln in stmt_data.lines:
                        if ln.resolution_action == "IGNORE":
                            continue
                        amt = float(ln.amount_normalized or 0.0)

                        # Determine target row key & section
                        if ln.status == "SECTION_CONFLICT":
                            if ln.resolution_action == "ALIGN_CANONICAL_SECTION" and (ln.target_line_tag or ln.matched_tag):
                                target_tag = ln.target_line_tag or ln.matched_tag or ""
                                col_values[cid][target_tag] = round(col_values[cid].get(target_tag, 0.0) + amt, 2)
                                col_provenance[cid][target_tag] = cls._format_upload_prov(stmt_data, ln)
                            elif ln.resolution_action == "ALIGN_UPLOADED_SECTION" and (ln.target_line_tag or ln.matched_tag):
                                target_tag = ln.target_line_tag or ln.matched_tag or ""
                                chosen_sec = ln.target_section_key or ln.uploaded_section_key or ""
                                if target_tag in canon_info and chosen_sec in sec_meta:
                                    canon_info[target_tag]["section_key"] = chosen_sec
                                    canon_info[target_tag]["is_realigned"] = (
                                        chosen_sec != canon_info[target_tag]["default_section"]
                                    )
                                col_values[cid][target_tag] = round(col_values[cid].get(target_tag, 0.0) + amt, 2)
                                col_provenance[cid][target_tag] = cls._format_upload_prov(stmt_data, ln)
                            elif ln.resolution_action == "DISPLAY_SEPARATELY":
                                chosen_sec = ln.target_section_key or ln.uploaded_section_key or (
                                    "H_NCA" if statement_type == "BS" else "H_EXP"
                                )
                                title_str = ln.custom_title or ln.raw_title
                                c_tag = f"CUSTOM::{chosen_sec}::{_slugify(title_str)}"
                                custom_rows_registry.setdefault(c_tag, {
                                    "tag": c_tag,
                                    "title": title_str,
                                    "section_key": chosen_sec,
                                    "source_labels": set(),
                                })
                                custom_rows_registry[c_tag]["source_labels"].add(col.label)
                                col_values[cid][c_tag] = round(col_values[cid].get(c_tag, 0.0) + amt, 2)
                                col_provenance[cid][c_tag] = cls._format_upload_prov(stmt_data, ln)
                            else:
                                # Fallback to MAP_TO_EXISTING if chosen
                                t_tag = ln.target_line_tag or ln.matched_tag
                                if t_tag:
                                    col_values[cid][t_tag] = round(col_values[cid].get(t_tag, 0.0) + amt, 2)
                                    col_provenance[cid][t_tag] = cls._format_upload_prov(stmt_data, ln)

                        elif ln.resolution_action == "MAP_TO_EXISTING" and (ln.target_line_tag or ln.matched_tag):
                            t_tag = ln.target_line_tag or ln.matched_tag or ""
                            col_values[cid][t_tag] = round(col_values[cid].get(t_tag, 0.0) + amt, 2)
                            col_provenance[cid][t_tag] = cls._format_upload_prov(stmt_data, ln)

                        else:
                            # INCLUDE_NEW_LINE (or custom line merge)
                            chosen_sec = ln.target_section_key or ln.uploaded_section_key or (
                                "H_CA" if statement_type == "BS" else "H_EXP"
                            )
                            if chosen_sec not in sec_meta:
                                chosen_sec = "H_CA" if statement_type == "BS" else "H_EXP"
                            title_str = (ln.custom_title or ln.raw_title).strip()
                            c_tag = (
                                ln.target_line_tag
                                if (ln.target_line_tag and str(ln.target_line_tag).startswith("CUSTOM::"))
                                else f"CUSTOM::{chosen_sec}::{_slugify(title_str)}"
                            )
                            custom_rows_registry.setdefault(c_tag, {
                                "tag": c_tag,
                                "title": title_str,
                                "section_key": chosen_sec,
                                "source_labels": set(),
                            })
                            custom_rows_registry[c_tag]["source_labels"].add(col.label)
                            col_values[cid][c_tag] = round(col_values[cid].get(c_tag, 0.0) + amt, 2)
                            col_provenance[cid][c_tag] = cls._format_upload_prov(stmt_data, ln)

                col_meta_list.append({
                    "column_id": cid,
                    "source_type": "UPLOADED",
                    "label": col.label,
                    "cutoff_date": col.cutoff_date,
                    "source_filename": stmt_data.source_filename if stmt_data else None,
                    "source_scale": stmt_data.source_scale if stmt_data else None,
                    "scale_label": get_denomination_label(stmt_data.source_scale) if stmt_data else None,
                    "extraction_method": stmt_data.extraction_method if stmt_data else None,
                    "statement_available": avail,
                    "has_reconciliation_warning": bool(stmt_data.has_reconciliation_warning) if stmt_data else False,
                    "reconciliation_variance": stmt_data.reconciliation_variance if stmt_data else 0.0,
                    "source_summary": (
                        f"Uploaded · {get_denomination_label(stmt_data.source_scale)}"
                        if stmt_data
                        else "Not uploaded"
                    ),
                })

        # Helper to build scaled + raw values & variance + sparkline for any detail row
        def _build_row_payload(
            title: str,
            tag: str,
            section_key: str,
            is_header: bool = False,
            is_total: bool = False,
            note: str = "",
            is_custom: bool = False,
            is_realigned: bool = False,
            custom_sources: Optional[List[str]] = None,
            raw_by_col_override: Optional[Dict[str, Optional[float]]] = None,
            prov_override: Optional[Dict[str, str]] = None,
        ) -> Dict[str, Any]:
            raw_map: Dict[str, Optional[float]] = {}
            scaled_map: Dict[str, Optional[float]] = {}
            prov_map: Dict[str, str] = {}

            for cm in col_meta_list:
                cid = cm["column_id"]
                if not cm["statement_available"]:
                    raw_map[cid] = None
                    scaled_map[cid] = None
                    prov_map[cid] = "Statement not uploaded for this period"
                    continue

                if raw_by_col_override is not None:
                    r_val = raw_by_col_override.get(cid)
                else:
                    r_val = round(float(col_values.get(cid, {}).get(tag, 0.0)), 2)

                raw_map[cid] = r_val
                scaled_map[cid] = round(r_val / denom_factor, 2) if (r_val is not None and denom_factor) else r_val
                if prov_override and cid in prov_override:
                    prov_map[cid] = prov_override[cid]
                else:
                    prov_map[cid] = col_provenance.get(cid, {}).get(tag, "0.00 (Not present in period)")

            non_null_raws = [v for v in raw_map.values() if v is not None]
            all_zero = (not is_header and not is_total) and all(abs(v) < 0.005 for v in non_null_raws)

            # Variance computation (using raw base precision for %, scaled for absolute delta)
            variances = cls._compute_variances(comparison, col_meta_list, raw_map, denom_factor)

            # Chronological sparkline array (Oldest -> Newest) across available columns
            sparkline: List[Optional[float]] = []
            for ch_col in chronological_cols:
                cm_match = next((m for m in col_meta_list if m["column_id"] == ch_col.column_id), None)
                if cm_match and cm_match["statement_available"]:
                    sparkline.append(scaled_map.get(ch_col.column_id))

            return {
                "title": title,
                "tag": tag,
                "section_key": section_key,
                "is_header": is_header,
                "is_total": is_total,
                "note": note,
                "is_custom": is_custom,
                "is_realigned": is_realigned,
                "custom_sources": sorted(custom_sources or []),
                "all_zero": all_zero,
                "raw_values": raw_map,
                "values": scaled_map,
                "provenance": prov_map,
                "variances": variances,
                "sparkline": sparkline,
            }

        # Group canonical + custom detail rows by effective section
        rows_by_sec: Dict[str, List[Dict[str, Any]]] = {
            k: [] for k in (cls.BS_CANONICAL_SECTIONS_ORDER if statement_type == "BS" else cls.PL_CANONICAL_SECTIONS_ORDER)
        }

        for tag, _, _ in specs:
            info = canon_info[tag]
            sec_k = info["section_key"]
            rows_by_sec.setdefault(sec_k, []).append(
                _build_row_payload(
                    title=info["title"],
                    tag=tag,
                    section_key=sec_k,
                    note=info["note"],
                    is_realigned=info["is_realigned"],
                )
            )

        for c_tag, c_info in custom_rows_registry.items():
            sec_k = c_info["section_key"]
            rows_by_sec.setdefault(sec_k, []).append(
                _build_row_payload(
                    title=c_info["title"],
                    tag=c_tag,
                    section_key=sec_k,
                    note="—",
                    is_custom=True,
                    custom_sources=list(c_info["source_labels"]),
                )
            )

        def _sum_rows_raw(detail_rows: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
            out: Dict[str, Optional[float]] = {}
            for cm in col_meta_list:
                cid = cm["column_id"]
                if not cm["statement_available"]:
                    out[cid] = None
                else:
                    out[cid] = round(sum(float(r["raw_values"].get(cid) or 0.0) for r in detail_rows), 2)
            return out

        def _combine_raw(fn) -> Dict[str, Optional[float]]:
            out: Dict[str, Optional[float]] = {}
            for cm in col_meta_list:
                cid = cm["column_id"]
                if not cm["statement_available"]:
                    out[cid] = None
                else:
                    out[cid] = round(fn(cid), 2)
            return out

        assembled_rows: List[Dict[str, Any]] = []
        balance_summary: Dict[str, Dict[str, Any]] = {}

        if statement_type == "BS":
            sum_nca = _sum_rows_raw(rows_by_sec["H_NCA"])
            sum_ca = _sum_rows_raw(rows_by_sec["H_CA"])
            tot_assets = _combine_raw(lambda c: float(sum_nca.get(c) or 0.0) + float(sum_ca.get(c) or 0.0))

            sum_eq = _sum_rows_raw(rows_by_sec["H_EQUITY"])
            sum_ncl = _sum_rows_raw(rows_by_sec["H_NCL"])
            sum_cl = _sum_rows_raw(rows_by_sec["H_CL"])
            tot_liab = _combine_raw(lambda c: float(sum_ncl.get(c) or 0.0) + float(sum_cl.get(c) or 0.0))
            tot_eq_liab = _combine_raw(lambda c: float(sum_eq.get(c) or 0.0) + float(tot_liab.get(c) or 0.0))

            for cm in col_meta_list:
                cid = cm["column_id"]
                if not cm["statement_available"]:
                    balance_summary[cid] = {"available": False, "is_balanced": True, "variance": 0.0}
                else:
                    a_val = float(tot_assets.get(cid) or 0.0)
                    l_val = float(tot_eq_liab.get(cid) or 0.0)
                    var = round(abs(a_val - l_val), 2)
                    is_bal = var < 0.05
                    balance_summary[cid] = {
                        "available": True,
                        "is_balanced": is_bal,
                        "variance": round(var / denom_factor, 2) if denom_factor else var,
                        "raw_variance": var,
                    }
                    if not is_bal:
                        cm["has_reconciliation_warning"] = True

            assembled_rows.extend([
                _build_row_payload("I. ASSETS", "H_ASSETS", "H_ASSETS", is_header=True),
                _build_row_payload("1. Non-Current Assets", "H_NCA", "H_NCA", is_header=True),
                *rows_by_sec["H_NCA"],
                _build_row_payload(
                    "Total Non-Current Assets", "SUM_NCA", "H_NCA", is_header=True, is_total=True,
                    raw_by_col_override=sum_nca,
                    prov_override={cm["column_id"]: "=SUM(Non-Current Assets)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("2. Current Assets", "H_CA", "H_CA", is_header=True),
                *rows_by_sec["H_CA"],
                _build_row_payload(
                    "Total Current Assets", "SUM_CA", "H_CA", is_header=True, is_total=True,
                    raw_by_col_override=sum_ca,
                    prov_override={cm["column_id"]: "=SUM(Current Assets)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload(
                    "TOTAL ASSETS", "TOTAL_ASSETS", "H_ASSETS", is_header=True, is_total=True,
                    raw_by_col_override=tot_assets,
                    prov_override={cm["column_id"]: "=Total Non-Current Assets + Total Current Assets" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("II. EQUITY AND LIABILITIES", "H_EQUITY_LIAB", "H_EQUITY_LIAB", is_header=True),
                _build_row_payload("1. Equity", "H_EQUITY", "H_EQUITY", is_header=True),
                *rows_by_sec["H_EQUITY"],
                _build_row_payload(
                    "Total Equity", "SUM_EQUITY", "H_EQUITY", is_header=True, is_total=True,
                    raw_by_col_override=sum_eq,
                    prov_override={cm["column_id"]: "=SUM(Equity)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("2. Non-Current Liabilities", "H_NCL", "H_NCL", is_header=True),
                *rows_by_sec["H_NCL"],
                _build_row_payload(
                    "Total Non-Current Liabilities", "SUM_NCL", "H_NCL", is_header=True, is_total=True,
                    raw_by_col_override=sum_ncl,
                    prov_override={cm["column_id"]: "=SUM(Non-Current Liabilities)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("3. Current Liabilities", "H_CL", "H_CL", is_header=True),
                *rows_by_sec["H_CL"],
                _build_row_payload(
                    "Total Current Liabilities", "SUM_CL", "H_CL", is_header=True, is_total=True,
                    raw_by_col_override=sum_cl,
                    prov_override={cm["column_id"]: "=SUM(Current Liabilities)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload(
                    "TOTAL LIABILITIES", "TOTAL_LIAB", "H_EQUITY_LIAB", is_header=True, is_total=True,
                    raw_by_col_override=tot_liab,
                    prov_override={cm["column_id"]: "=Total Non-Current Liabilities + Total Current Liabilities" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload(
                    "TOTAL EQUITY AND LIABILITIES", "TOTAL_EQUITY_LIAB", "H_EQUITY_LIAB", is_header=True, is_total=True,
                    raw_by_col_override=tot_eq_liab,
                    prov_override={cm["column_id"]: "=Total Equity + TOTAL LIABILITIES" for cm in col_meta_list if cm["statement_available"]},
                ),
            ])
        else:
            tot_inc = _sum_rows_raw(rows_by_sec["H_INC"])
            tot_exp = _sum_rows_raw(rows_by_sec["H_EXP"])
            pbt = _combine_raw(lambda c: float(tot_inc.get(c) or 0.0) - float(tot_exp.get(c) or 0.0))
            tot_tax = _sum_rows_raw(rows_by_sec["H_TAX"])
            pat = _combine_raw(lambda c: float(pbt.get(c) or 0.0) - float(tot_tax.get(c) or 0.0))

            assembled_rows.extend([
                _build_row_payload("I. INCOME", "H_INC", "H_INC", is_header=True),
                *rows_by_sec["H_INC"],
                _build_row_payload(
                    "Total Income", "TOTAL_INCOME", "H_INC", is_header=True, is_total=True,
                    raw_by_col_override=tot_inc,
                    prov_override={cm["column_id"]: "=SUM(Income)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("II. EXPENSES", "H_EXP", "H_EXP", is_header=True),
                *rows_by_sec["H_EXP"],
                _build_row_payload(
                    "Total Expenses", "TOTAL_EXP", "H_EXP", is_header=True, is_total=True,
                    raw_by_col_override=tot_exp,
                    prov_override={cm["column_id"]: "=SUM(Expenses)" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload(
                    "III. PROFIT BEFORE TAX (PBT)", "PBT", "H_EXP", is_header=True, is_total=True,
                    raw_by_col_override=pbt,
                    prov_override={cm["column_id"]: "=Total Income - Total Expenses" for cm in col_meta_list if cm["statement_available"]},
                ),
                *rows_by_sec["H_TAX"],
                _build_row_payload(
                    "V. PROFIT FOR THE PERIOD (PAT)", "PAT", "H_TAX", is_header=True, is_total=True,
                    raw_by_col_override=pat,
                    prov_override={cm["column_id"]: "=PBT - Tax Expense" for cm in col_meta_list if cm["statement_available"]},
                ),
                _build_row_payload("VI. ATTRIBUTABLE TO:", "H_ATTR", "H_ATTR", is_header=True),
                *rows_by_sec["H_ATTR"],
            ])

        variance_cols = cls._describe_variance_columns(comparison, col_meta_list)

        return {
            "statement_type": statement_type,
            "columns": col_meta_list,
            "variance_columns": variance_cols,
            "rows": assembled_rows,
            "balance_summary": balance_summary,
        }

    @staticmethod
    def _format_upload_prov(stmt_data: UploadedStatementData, ln: Any) -> str:
        scale_lbl = get_denomination_label(stmt_data.source_scale)
        base = f"Uploaded: {stmt_data.source_filename} (Raw {ln.amount_raw:,.2f} in {scale_lbl})"
        if ln.match_method == "DETERMINISTIC":
            return f"{base} · Deterministic Match"
        if ln.match_method == "AI_AGENT":
            return f"{base} · AI Agent ({int(round(ln.confidence * 100))}%)"
        return f"{base} · Added Line Item"

    @classmethod
    def _describe_variance_columns(
        cls,
        comparison: MultiPeriodComparison,
        col_meta_list: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if comparison.variance_mode == "NONE" or len(col_meta_list) < 2:
            return []

        if comparison.variance_mode == "PAIRWISE":
            # Default: compare column[0] vs column[1] (or selected target vs base)
            target_col = next(
                (c for c in col_meta_list if c["column_id"] == comparison.variance_target_col_id),
                col_meta_list[0],
            )
            base_col = next(
                (c for c in col_meta_list if c["column_id"] == comparison.variance_base_col_id),
                col_meta_list[1] if target_col["column_id"] == col_meta_list[0]["column_id"] else col_meta_list[0],
            )
            if target_col["column_id"] == base_col["column_id"] and len(col_meta_list) >= 2:
                base_col = col_meta_list[1] if target_col == col_meta_list[0] else col_meta_list[0]

            return [{
                "var_id": f"var_{target_col['column_id']}_vs_{base_col['column_id']}",
                "target_col_id": target_col["column_id"],
                "base_col_id": base_col["column_id"],
                "target_label": target_col["label"],
                "base_label": base_col["label"],
                "title": f"Variance ({target_col['label']} vs {base_col['label']})",
            }]

        if comparison.variance_mode == "ADJACENT":
            out = []
            for idx in range(len(col_meta_list) - 1):
                c_left = col_meta_list[idx]
                c_right = col_meta_list[idx + 1]
                # When DESC (newest on left), delta = left - right; when ASC (oldest on left), delta = right - left
                target_col, base_col = (c_left, c_right) if comparison.sort_order == "DESC" else (c_right, c_left)
                out.append({
                    "var_id": f"adj_{idx}",
                    "target_col_id": target_col["column_id"],
                    "base_col_id": base_col["column_id"],
                    "target_label": target_col["label"],
                    "base_label": base_col["label"],
                    "title": f"Δ ({target_col['label']} vs {base_col['label']})",
                })
            return out

        return []

    @classmethod
    def _compute_variances(
        cls,
        comparison: MultiPeriodComparison,
        col_meta_list: List[Dict[str, Any]],
        raw_map: Dict[str, Optional[float]],
        denom_factor: float,
    ) -> Dict[str, Dict[str, Any]]:
        var_cols = cls._describe_variance_columns(comparison, col_meta_list)
        out: Dict[str, Dict[str, Any]] = {}
        for vc in var_cols:
            t_raw = raw_map.get(vc["target_col_id"])
            b_raw = raw_map.get(vc["base_col_id"])
            if t_raw is None or b_raw is None:
                out[vc["var_id"]] = {"amount": None, "raw_amount": None, "pct": None}
            else:
                diff_raw = round(t_raw - b_raw, 2)
                diff_scaled = round(diff_raw / denom_factor, 2) if denom_factor else diff_raw
                pct = round((diff_raw / abs(b_raw)) * 100.0, 2) if abs(b_raw) > 1e-9 else None
                out[vc["var_id"]] = {
                    "amount": diff_scaled,
                    "raw_amount": diff_raw,
                    "pct": pct,
                }
        return out
