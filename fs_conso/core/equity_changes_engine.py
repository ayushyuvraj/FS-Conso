"""Consolidated Statement of Changes in Equity (SOCIE) Engine.

Handles:
- Dynamic cell-link resolution ("Flowing Numbers") from BS, P&L, Cash Flow, Step 7 Note Schedules,
  Non-TB Workbooks, Cross-Part (PART_A / PART_B), and Prior Baseline Run deltas.
- Sandboxed cross-statement + intra-grid formula evaluation (=SUM, =CUR[PL:PAT], =CUR[BS:FCTR]-PREV[BS:FCTR], etc.).
- Automatic Run Denomination scaling.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl.utils import column_index_from_string, get_column_letter

from fs_conso.core.cash_flow_engine import (
    _apply_allowed_agg_func,
    _eval_numeric_ast,
    _lookup_statement_value,
    evaluate_workbook_expression,
)
from fs_conso.core.note_ingestor import (
    ALLOWED_EXCEL_FUNCS,
    DANGEROUS_FORMULA_TOKENS,
    MAX_GRID_COLS,
    MAX_GRID_ROWS,
    _parse_numeric_string,
    parse_cell_ref,
)
from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook
from fs_conso.models.denomination import get_denomination_factor, normalize_denomination
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.equity_changes import (
    EquityChangesState,
    SocieCell,
    SocieCellLink,
    SociePartData,
    SociePartId,
)


# Matches CUR[BS:TAG], CUR[BS:TAG@ENTITY], PREV[PL:PAT], CUR[CFS:CLOSING_CASH], PREV[PART_A!E8]
_CROSS_STMT_TOKEN_RE = re.compile(
    r"\b(CUR|PREV)\s*\[\s*(BS|PL|CFS|PART_A|PART_B)\s*(?:[:!])\s*([^\]]+?)\s*\]",
    re.IGNORECASE,
)
# Matches NOTE[PPE!E10] or NOTE['PPE'!E10]
_NOTE_CELL_TOKEN_RE = re.compile(
    r"\bNOTE\s*\[\s*'?([A-Za-z0-9_.\-]+)'?\s*!\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})\s*\]",
    re.IGNORECASE,
)
# Matches NONTB[wb_id!'Sheet 1'!B12] or NONTB[wb_id!Sheet1!B12]
_NONTB_CELL_TOKEN_RE = re.compile(
    r"\bNONTB\s*\[\s*([A-Za-z0-9_.\-]+)\s*!\s*(?:'((?:[^']|'')+)'|([A-Za-z0-9_.\-]+))\s*!\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})\s*\]",
    re.IGNORECASE,
)
# Matches cross-part references: PART_A!E8 or PART_B!$C$12
_PART_REF_RE = re.compile(
    r"\b(PART_A|PART_B)\s*!\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})\b",
    re.IGNORECASE,
)
_PART_RANGE_RE = re.compile(
    r"\b(PART_A|PART_B)\s*!\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})\s*:\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})\b",
    re.IGNORECASE,
)
_LOCAL_RANGE_RE = re.compile(
    r"(\$?[A-Za-z]{1,3}\$?\d{1,5})\s*:\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})"
)
_LOCAL_CELL_RE = re.compile(r"\b(\$?[A-Za-z]{1,3}\$?\d{1,5})\b")


def is_safe_socie_formula(expr: str) -> bool:
    """Validates a SOCIE formula expression against injection and disallowed Excel calls."""
    if not isinstance(expr, str) or not expr.strip():
        return False
    s = expr.strip()
    if not s.startswith("="):
        return False
    # Strip known safe structured tokens before scanning function identifiers
    cleaned = _CROSS_STMT_TOKEN_RE.sub("0", s)
    cleaned = _NOTE_CELL_TOKEN_RE.sub("0", cleaned)
    cleaned = _NONTB_CELL_TOKEN_RE.sub("0", cleaned)
    upper = cleaned.upper()
    for bad in DANGEROUS_FORMULA_TOKENS:
        if re.search(rf"\b{bad}\b", upper):
            return False
    for fn in re.findall(r"([A-Z_][A-Z0-9_]*)\s*\(", upper):
        if fn not in ALLOWED_EXCEL_FUNCS:
            return False
    return True


def lookup_statement_value_with_entity(
    statement_data: Optional[Dict[str, Any]],
    tag: Optional[str],
    entity_code: Optional[str] = None,
) -> Optional[float]:
    """Resolves a BS or P&L line value (Consolidated Net by default, or specific Entity Net/Standalone)."""
    if not statement_data or not tag:
        return None
    if not entity_code or str(entity_code).strip().upper() in ("", "ALL", "CONSOLIDATED", "CONSOLIDATED_NET"):
        return _lookup_statement_value(statement_data, tag)

    target = str(tag).strip()
    target_lower = target.lower()
    ent_target = str(entity_code).strip()
    ent_lower = ent_target.lower()
    rows = statement_data.get("rows") or []

    def _extract_entity_val(row: Dict[str, Any]) -> Optional[float]:
        vals = row.get("values") or {}
        # Prefer <entity>_net if available (standalone + elimination), else standalone <entity>
        for k, v in vals.items():
            if k.lower() == f"{ent_lower}_net" and v is not None:
                return float(v)
        for k, v in vals.items():
            if k.lower() == ent_lower and v is not None:
                return float(v)
        return None

    for row in rows:
        if row.get("tag") == target:
            v = _extract_entity_val(row)
            if v is not None:
                return v
    for row in rows:
        rtag = str(row.get("tag") or "").strip().lower()
        rcoa_tag = str(row.get("coa_tag") or "").strip().lower()
        rcoa_code = f"coa_{str(row.get('coa_code') or '').strip().lower()}" if row.get("coa_code") else ""
        if target_lower and target_lower in (rtag, rcoa_tag, rcoa_code):
            v = _extract_entity_val(row)
            if v is not None:
                return v
    norm_target = re.sub(r"\s+", " ", target_lower)
    for row in rows:
        rtitle = re.sub(r"\s+", " ", str(row.get("title") or "").strip().lower())
        if rtitle and rtitle == norm_target and (not row.get("is_header") or row.get("is_total")):
            v = _extract_entity_val(row)
            if v is not None:
                return v
    return None


def lookup_cash_flow_value(
    cf_state: Optional[CashFlowStatementState],
    tag: Optional[str],
) -> Optional[float]:
    """Resolves a Cash Flow Statement section total, summary metric, or line item value (in base units)."""
    if not cf_state or not tag:
        return None
    t = str(tag).strip().upper()
    if t in ("CFO", "CFO_TOTAL"):
        return float(cf_state.section_totals.get("CFO", 0.0))
    if t in ("CFI", "CFI_TOTAL"):
        return float(cf_state.section_totals.get("CFI", 0.0))
    if t in ("CFF", "CFF_TOTAL"):
        return float(cf_state.section_totals.get("CFF", 0.0))
    if t in ("NET_CASH_FLOW", "NET_CHANGE"):
        return float(cf_state.net_cash_flow or 0.0)
    if t in ("OPENING_CASH", "OPENING"):
        return float(cf_state.opening_cash.resolved_amount or 0.0)
    if t in ("CLOSING_CASH", "CLOSING"):
        return float(cf_state.closing_cash or 0.0)
    if t in ("CASH_VARIANCE", "VARIANCE"):
        return float(cf_state.cash_variance or 0.0)

    t_low = str(tag).strip().lower()
    for it in (cf_state.items or []):
        if it.id.lower() == t_low or (it.title or "").strip().lower() == t_low:
            return float(it.resolved_amount or 0.0)
    return None


def build_formula_from_link(link: SocieCellLink) -> str:
    """Generates a canonical formula string representing a SocieCellLink."""
    st = (link.source_type or "BS").upper()
    if st == "PERIOD_FORMULA":
        f = (link.period_formula or "").strip()
        if f and not f.startswith("="):
            f = f"={f}"
        return f
    if st in ("BS", "PL", "CFS"):
        tag = (link.statement_tag or "").strip()
        if not tag:
            return ""
        ent_suffix = f"@{link.entity_code.strip()}" if (link.entity_code and st in ("BS", "PL")) else ""
        ref_inner = f"{st}:{tag}{ent_suffix}"
        mode = (link.period_comparison or "CURRENT").upper()
        if mode == "CURRENT":
            return f"=CUR[{ref_inner}]"
        if mode == "PRIOR_ONLY":
            return f"=PREV[{ref_inner}]"
        if mode == "CURRENT_MINUS_PRIOR":
            return f"=CUR[{ref_inner}] - PREV[{ref_inner}]"
        if mode == "PRIOR_MINUS_CURRENT":
            return f"=PREV[{ref_inner}] - CUR[{ref_inner}]"
        return f"=CUR[{ref_inner}]"
    if st == "NOTE":
        tag = (link.schedule_tag or "").strip()
        cell_ref = (link.cell_formula or "").strip().lstrip("=")
        return f"=NOTE[{tag}!{cell_ref}]" if (tag and cell_ref) else ""
    if st == "NON_TB":
        wb_id = (link.non_tb_workbook_id or "").strip()
        sh = (link.non_tb_sheet or "Sheet1").strip()
        cell_ref = (link.cell_formula or "").strip().lstrip("=")
        if wb_id and cell_ref:
            safe_sh = sh.replace("'", "''")
            return f"=NONTB[{wb_id}!'{safe_sh}'!{cell_ref}]"
        return ""
    if st == "SOCIE_PART":
        tp = (link.target_part_id or "PART_A").upper()
        cell_ref = (link.cell_formula or "").strip().lstrip("=")
        return f"={tp}!{cell_ref}" if cell_ref else ""
    return ""


def _read_cell_numeric_from_part(
    part: Optional[SociePartData],
    cell_ref: str,
) -> Optional[float]:
    if not part or not part.rows:
        return None
    coords = parse_cell_ref(cell_ref)
    if not coords:
        return None
    r_idx, c_idx = coords
    if r_idx >= len(part.rows) or c_idx >= len(part.rows[r_idx]):
        return None
    cell = part.rows[r_idx][c_idx]
    if cell.computed_value is not None:
        return float(cell.computed_value)
    if cell.resolved_from_link is not None:
        return float(cell.resolved_from_link)
    return _parse_numeric_string(cell.value)


def resolve_socie_cell_link(
    link: SocieCellLink,
    cur_bs: Optional[Dict[str, Any]],
    cur_pl: Optional[Dict[str, Any]],
    cur_cfs: Optional[CashFlowStatementState],
    prev_bs: Optional[Dict[str, Any]],
    prev_pl: Optional[Dict[str, Any]],
    prev_cfs: Optional[CashFlowStatementState],
    prev_socie: Optional[EquityChangesState],
    workbooks: Dict[str, NonTBWorkbook],
    note_grids: Dict[str, List[List[DisclosureCell]]],
    run_denomination: str = "units",
) -> Tuple[Optional[float], Optional[str]]:
    """Resolves a structured SocieCellLink into display units (scaled by active run_denomination)."""
    run_denom = normalize_denomination(run_denomination)
    run_factor = get_denomination_factor(run_denom) or 1.0
    st = (link.source_type or "BS").upper()

    if st in ("BS", "PL", "CFS"):
        tag = (link.statement_tag or "").strip()
        if not tag:
            return None, "No target statement line selected."
        mode = (link.period_comparison or "CURRENT").upper()
        cur_val: Optional[float] = None
        prev_val: Optional[float] = None

        if mode != "PRIOR_ONLY":
            if st == "BS":
                cur_val = lookup_statement_value_with_entity(cur_bs, tag, link.entity_code)
            elif st == "PL":
                cur_val = lookup_statement_value_with_entity(cur_pl, tag, link.entity_code)
            else:
                cur_val = lookup_cash_flow_value(cur_cfs, tag)
            if cur_val is None:
                return None, f"Current {st} line '{tag}' not available yet."

        if mode != "CURRENT":
            if st == "BS":
                if prev_bs is None:
                    return None, "Select a Prior Baseline Run to evaluate prior comparison."
                prev_val = lookup_statement_value_with_entity(prev_bs, tag, link.entity_code)
            elif st == "PL":
                if prev_pl is None:
                    return None, "Select a Prior Baseline Run to evaluate prior comparison."
                prev_val = lookup_statement_value_with_entity(prev_pl, tag, link.entity_code)
            else:
                if prev_cfs is None:
                    return None, "Select a Prior Baseline Run with Cash Flow data."
                prev_val = lookup_cash_flow_value(prev_cfs, tag)
            if prev_val is None:
                return None, f"Prior baseline {st} line '{tag}' not found."

        if mode == "CURRENT":
            base = float(cur_val or 0.0)
        elif mode == "PRIOR_ONLY":
            base = float(prev_val or 0.0)
        elif mode == "CURRENT_MINUS_PRIOR":
            base = float(cur_val or 0.0) - float(prev_val or 0.0)
        elif mode == "PRIOR_MINUS_CURRENT":
            base = float(prev_val or 0.0) - float(cur_val or 0.0)
        else:
            base = float(cur_val or 0.0)

        return round(base / run_factor, 2), None

    if st == "NOTE":
        sched_tag = (link.schedule_tag or "").strip()
        if not sched_tag:
            return None, "No Note Disclosure schedule selected."
        rows = note_grids.get(sched_tag)
        if not rows:
            return None, f"Note schedule '{sched_tag}' has no saved grid."
        expr = (link.cell_formula or "").strip()
        if not expr:
            return None, "No cell reference specified for Note schedule."
        raw_val, err = evaluate_workbook_expression({sched_tag: rows}, expr, default_sheet=sched_tag)
        if err or raw_val is None:
            return None, err or "Unable to evaluate Note cell."
        src_factor = get_denomination_factor(link.source_denomination or run_denom)
        base_val = raw_val * src_factor
        return round(base_val / run_factor, 2), None

    if st == "NON_TB":
        wb_id = (link.non_tb_workbook_id or "").strip()
        wb = workbooks.get(wb_id)
        if not wb:
            return None, "Linked Non-TB workbook not found."
        expr = (link.cell_formula or "").strip()
        if not expr:
            return None, "No cell coordinate specified for Non-TB workbook."
        sheet_grids = {s: sh.rows for s, sh in wb.sheets.items()}
        raw_val, err = evaluate_workbook_expression(sheet_grids, expr, default_sheet=link.non_tb_sheet)
        if err or raw_val is None:
            return None, err or "Unable to evaluate Non-TB cell."
        src_factor = get_denomination_factor(link.source_denomination or run_denom)
        base_val = raw_val * src_factor
        return round(base_val / run_factor, 2), None

    if st == "PERIOD_FORMULA":
        expr = (link.period_formula or "").strip()
        if not expr:
            return None, "Period formula is empty."
        return evaluate_socie_expression(
            expr=expr,
            active_part="PART_A",
            part_a=SociePartData(part_id="PART_A", title="A. Equity Share Capital"),
            part_b=SociePartData(part_id="PART_B", title="B. Other Equity"),
            cur_bs=cur_bs,
            cur_pl=cur_pl,
            cur_cfs=cur_cfs,
            prev_bs=prev_bs,
            prev_pl=prev_pl,
            prev_cfs=prev_cfs,
            prev_socie=prev_socie,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=run_denom,
        )

    return None, f"Unsupported link source type '{st}'."


def evaluate_socie_expression(
    expr: str,
    active_part: SociePartId,
    part_a: SociePartData,
    part_b: SociePartData,
    cur_bs: Optional[Dict[str, Any]] = None,
    cur_pl: Optional[Dict[str, Any]] = None,
    cur_cfs: Optional[CashFlowStatementState] = None,
    prev_bs: Optional[Dict[str, Any]] = None,
    prev_pl: Optional[Dict[str, Any]] = None,
    prev_cfs: Optional[CashFlowStatementState] = None,
    prev_socie: Optional[EquityChangesState] = None,
    workbooks: Optional[Dict[str, NonTBWorkbook]] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
    run_denomination: str = "units",
    get_cell_fn: Optional[Any] = None,
) -> Tuple[Optional[float], Optional[str]]:
    """Safely evaluates an arbitrary SOCIE formula combining cross-statement tokens and grid references."""
    raw = str(expr or "").strip()
    if not raw:
        return None, "Empty formula."
    if raw.startswith("=") and not is_safe_socie_formula(raw):
        return None, "Formula contains unsupported or restricted tokens."

    run_denom = normalize_denomination(run_denomination)
    run_factor = get_denomination_factor(run_denom) or 1.0
    wbs = workbooks or {}
    notes = note_grids or {}
    working = raw[1:].strip() if raw.startswith("=") else raw
    if not working:
        return None, "Empty formula."

    def _get_grid_val(p_id: SociePartId, r_idx: int, c_idx: int) -> float:
        if get_cell_fn is not None:
            return float(get_cell_fn(p_id, r_idx, c_idx))
        target_part = part_a if p_id == "PART_A" else part_b
        if r_idx < 0 or c_idx < 0 or r_idx >= len(target_part.rows) or c_idx >= len(target_part.rows[r_idx]):
            return 0.0
        c = target_part.rows[r_idx][c_idx]
        if c.computed_value is not None:
            return float(c.computed_value)
        if c.resolved_from_link is not None:
            return float(c.resolved_from_link)
        return float(_parse_numeric_string(c.value) or 0.0)

    def _subst_external_tokens(sub: str) -> Tuple[Optional[str], Optional[str]]:
        err_holder: List[str] = []

        def _repl_cross(m: re.Match) -> str:
            scope = m.group(1).upper()
            stmt_kind = m.group(2).upper()
            inner = m.group(3).strip()

            if stmt_kind in ("PART_A", "PART_B"):
                cell_ref = inner.strip("'\"")
                if scope == "PREV":
                    if not prev_socie:
                        err_holder.append("Select a Prior Baseline Run to resolve PREV[PART_A/B] references.")
                        return "0"
                    p_part = prev_socie.part_a if stmt_kind == "PART_A" else prev_socie.part_b
                    val = _read_cell_numeric_from_part(p_part, cell_ref)
                    if val is None:
                        err_holder.append(f"Prior baseline {stmt_kind}!{cell_ref} not found.")
                        return "0"
                    return f"({val})"
                else:
                    coords = parse_cell_ref(cell_ref)
                    if not coords:
                        err_holder.append(f"Invalid SOCIE cell reference '{cell_ref}'.")
                        return "0"
                    return f"({_get_grid_val(stmt_kind, coords[0], coords[1])})"

            # BS / PL / CFS with optional @ENTITY suffix
            if "@" in inner:
                tag_part, ent_part = inner.split("@", 1)
                tag_clean = tag_part.strip().strip("'\"")
                ent_clean: Optional[str] = ent_part.strip().strip("'\"")
            else:
                tag_clean = inner.strip("'\"")
                ent_clean = None

            if scope == "PREV":
                if stmt_kind == "BS":
                    if prev_bs is None:
                        err_holder.append("Select a Prior Baseline Run to resolve PREV[BS:...] references.")
                        return "0"
                    v = lookup_statement_value_with_entity(prev_bs, tag_clean, ent_clean)
                elif stmt_kind == "PL":
                    if prev_pl is None:
                        err_holder.append("Select a Prior Baseline Run to resolve PREV[PL:...] references.")
                        return "0"
                    v = lookup_statement_value_with_entity(prev_pl, tag_clean, ent_clean)
                else:
                    if prev_cfs is None:
                        err_holder.append("Select a Prior Baseline Run with Cash Flow data.")
                        return "0"
                    v = lookup_cash_flow_value(prev_cfs, tag_clean)
                if v is None:
                    err_holder.append(f"Prior {stmt_kind} line '{tag_clean}' not found in baseline run.")
                    return "0"
                return f"({round(v / run_factor, 4)})"
            else:
                if stmt_kind == "BS":
                    if cur_bs is None:
                        err_holder.append("Current run Balance Sheet not yet computed.")
                        return "0"
                    v = lookup_statement_value_with_entity(cur_bs, tag_clean, ent_clean)
                elif stmt_kind == "PL":
                    if cur_pl is None:
                        err_holder.append("Current run P&L not yet computed.")
                        return "0"
                    v = lookup_statement_value_with_entity(cur_pl, tag_clean, ent_clean)
                else:
                    if cur_cfs is None:
                        err_holder.append("Current run Cash Flow not yet computed.")
                        return "0"
                    v = lookup_cash_flow_value(cur_cfs, tag_clean)
                if v is None:
                    err_holder.append(f"Current {stmt_kind} line '{tag_clean}' not found.")
                    return "0"
                return f"({round(v / run_factor, 4)})"

        def _repl_note(m: re.Match) -> str:
            sched_tag = m.group(1).strip()
            cell_ref = m.group(2).strip()
            rows = notes.get(sched_tag)
            if not rows:
                err_holder.append(f"Note '{sched_tag}' has no saved grid.")
                return "0"
            v, err = evaluate_workbook_expression({sched_tag: rows}, cell_ref, default_sheet=sched_tag)
            if err or v is None:
                err_holder.append(err or f"Unable to evaluate NOTE[{sched_tag}!{cell_ref}].")
                return "0"
            return f"({v})"

        def _repl_nontb(m: re.Match) -> str:
            wb_id = m.group(1).strip()
            sh_name = (m.group(2) or m.group(3) or "").replace("''", "'").strip()
            cell_ref = m.group(4).strip()
            wb = wbs.get(wb_id)
            if not wb:
                err_holder.append(f"Non-TB workbook '{wb_id}' not found.")
                return "0"
            sheet_grids = {s: sh.rows for s, sh in wb.sheets.items()}
            v, err = evaluate_workbook_expression(sheet_grids, cell_ref, default_sheet=sh_name)
            if err or v is None:
                err_holder.append(err or f"Unable to evaluate NONTB[{wb_id}!{sh_name}!{cell_ref}].")
                return "0"
            return f"({v})"

        out = _CROSS_STMT_TOKEN_RE.sub(_repl_cross, sub)
        if err_holder:
            return None, err_holder[0]
        out = _NOTE_CELL_TOKEN_RE.sub(_repl_note, out)
        if err_holder:
            return None, err_holder[0]
        out = _NONTB_CELL_TOKEN_RE.sub(_repl_nontb, out)
        if err_holder:
            return None, err_holder[0]
        return out, None

    def _expand_part_range(p_id: SociePartId, a1_s: str, a1_e: str) -> List[float]:
        p1 = parse_cell_ref(a1_s)
        p2 = parse_cell_ref(a1_e)
        if not p1 or not p2:
            return []
        target_part = part_a if p_id == "PART_A" else part_b
        r1, c1 = min(p1[0], p2[0]), min(p1[1], p2[1])
        r2, c2 = max(p1[0], p2[0]), max(p1[1], p2[1])
        vals: List[float] = []
        for rr in range(r1, min(r2 + 1, len(target_part.rows))):
            for cc in range(c1, min(c2 + 1, len(target_part.rows[rr]))):
                cell = target_part.rows[rr][cc]
                if (
                    cell.data_type in ("number", "formula")
                    or cell.link is not None
                    or _parse_numeric_string(cell.value) is not None
                ):
                    vals.append(_get_grid_val(p_id, rr, cc))
        return vals

    def _eval_arith(sub: str) -> Tuple[Optional[float], Optional[str]]:
        sub_ext, err = _subst_external_tokens(sub)
        if err or sub_ext is None:
            return None, err

        def _repl_part_cell(m: re.Match) -> str:
            p_id = m.group(1).upper()
            coords = parse_cell_ref(m.group(2))
            if not coords:
                return "0"
            return f"({_get_grid_val(p_id, coords[0], coords[1])})"  # type: ignore[arg-type]

        sub_ext = _PART_REF_RE.sub(_repl_part_cell, sub_ext)

        def _repl_local_cell(m: re.Match) -> str:
            coords = parse_cell_ref(m.group(1))
            if not coords:
                return m.group(0)
            return f"({_get_grid_val(active_part, coords[0], coords[1])})"

        resolved = _LOCAL_CELL_RE.sub(_repl_local_cell, sub_ext)
        return _eval_numeric_ast(resolved, raw)

    # First resolve external tokens once so nested parentheses inside CUR[...] don't confuse function scanning
    pre_resolved, pre_err = _subst_external_tokens(working)
    if pre_err or pre_resolved is None:
        return None, pre_err
    working = pre_resolved

    func_pattern = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(([^()]*)\)")
    for _ in range(30):
        m = func_pattern.search(working)
        if not m:
            break
        fn_name = m.group(1).upper()
        if fn_name not in ALLOWED_EXCEL_FUNCS:
            return None, f"Function '{fn_name}' is not supported."
        args_raw = m.group(2)
        vals: List[float] = []
        for arg in args_raw.split(","):
            a = arg.strip()
            if not a:
                continue
            pm = _PART_RANGE_RE.fullmatch(a)
            if pm:
                vals.extend(_expand_part_range(pm.group(1).upper(), pm.group(2), pm.group(3)))  # type: ignore[arg-type]
                continue
            lm = _LOCAL_RANGE_RE.fullmatch(a)
            if lm:
                vals.extend(_expand_part_range(active_part, lm.group(1), lm.group(2)))
                continue
            sv, serr = _eval_arith(a)
            if serr:
                return None, serr
            if sv is not None:
                vals.append(sv)
        res = _apply_allowed_agg_func(fn_name, vals)
        working = working[:m.start()] + f"({res})" + working[m.end():]

    val, err = _eval_arith(working)
    if err or val is None:
        return None, err
    return round(val, 2), None


def _normalize_part_grid(part: SociePartData) -> None:
    if not part.rows:
        return
    max_cols = min(max((len(r) for r in part.rows), default=0), MAX_GRID_COLS)
    part.rows = part.rows[:MAX_GRID_ROWS]
    for r in part.rows:
        while len(r) < max_cols:
            r.append(SocieCell())
        if len(r) > max_cols:
            del r[max_cols:]


def compute_equity_changes_statement(
    socie_state: EquityChangesState,
    bs_data: Optional[Dict[str, Any]] = None,
    pl_data: Optional[Dict[str, Any]] = None,
    cf_state: Optional[CashFlowStatementState] = None,
    workbooks: Optional[Dict[str, NonTBWorkbook]] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
    run_denomination: str = "units",
    prev_bs_data: Optional[Dict[str, Any]] = None,
    prev_pl_data: Optional[Dict[str, Any]] = None,
    prev_cf_state: Optional[CashFlowStatementState] = None,
    prev_socie_state: Optional[EquityChangesState] = None,
) -> EquityChangesState:
    """Evaluates all dynamic cell links, cross-part & intra-grid Excel formulas, and Statement Checks."""
    from fs_conso.core.statement_checks_engine import evaluate_statement_checks

    st = socie_state.model_copy(deep=True)
    wbs = workbooks or {}
    notes = note_grids or {}
    run_denom = normalize_denomination(run_denomination)

    _normalize_part_grid(st.part_a)
    _normalize_part_grid(st.part_b)

    # Pass 1: Resolve structured SocieCellLink bindings across both parts
    for part in (st.part_a, st.part_b):
        for r in part.rows:
            for cell in r:
                cell.link_error = None
                cell.resolved_from_link = None
                if cell.link is not None:
                    canonical_formula = build_formula_from_link(cell.link)
                    if canonical_formula:
                        cell.value = canonical_formula
                        cell.data_type = "formula"
                        cell.align = "right"
                        if not cell.number_format:
                            cell.number_format = "#,##0.00"
                    is_preview = bs_data is None and pl_data is None and cell.link.source_type in ("BS", "PL")
                    if is_preview:
                        cell.computed_value = None
                        cell.resolved_from_link = None
                    else:
                        val, err = resolve_socie_cell_link(
                            link=cell.link,
                            cur_bs=bs_data,
                            cur_pl=pl_data,
                            cur_cfs=cf_state,
                            prev_bs=prev_bs_data,
                            prev_pl=prev_pl_data,
                            prev_cfs=prev_cf_state,
                            prev_socie=prev_socie_state,
                            workbooks=wbs,
                            note_grids=notes,
                            run_denomination=run_denom,
                        )
                        if err:
                            cell.link_error = err
                            cell.computed_value = None
                        else:
                            cell.resolved_from_link = val
                            cell.computed_value = val

    # Pass 2: Recursive evaluation for intra-grid & cross-part formulas (with cycle protection)
    cache: Dict[Tuple[SociePartId, int, int], float] = {}
    visiting: Set[Tuple[SociePartId, int, int]] = set()

    def get_val(p_id: SociePartId, r_idx: int, c_idx: int) -> float:
        part = st.part_a if p_id == "PART_A" else st.part_b
        if r_idx < 0 or c_idx < 0 or r_idx >= len(part.rows) or c_idx >= len(part.rows[r_idx]):
            return 0.0
        key = (p_id, r_idx, c_idx)
        if key in cache:
            return cache[key]
        if key in visiting:
            return 0.0

        cell = part.rows[r_idx][c_idx]
        if cell.link is not None:
            val = float(cell.resolved_from_link or 0.0)
            cache[key] = val
            return val
        if cell.data_type == "number" or (isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool)):
            num = _parse_numeric_string(cell.value)
            val = float(num) if num is not None else 0.0
            cell.computed_value = round(val, 2)
            cache[key] = val
            return val
        if isinstance(cell.value, str) and cell.value.strip().startswith("="):
            visiting.add(key)
            val, err = evaluate_socie_expression(
                expr=cell.value.strip(),
                active_part=p_id,
                part_a=st.part_a,
                part_b=st.part_b,
                cur_bs=bs_data,
                cur_pl=pl_data,
                cur_cfs=cf_state,
                prev_bs=prev_bs_data,
                prev_pl=prev_pl_data,
                prev_cfs=prev_cf_state,
                prev_socie=prev_socie_state,
                workbooks=wbs,
                note_grids=notes,
                run_denomination=run_denom,
                get_cell_fn=get_val,
            )
            visiting.discard(key)
            if err:
                cell.link_error = err
                cell.computed_value = None
                cache[key] = 0.0
                return 0.0
            cell.link_error = None
            cell.computed_value = round(float(val or 0.0), 2)
            cache[key] = float(cell.computed_value)
            return cache[key]
        if isinstance(cell.value, str):
            num = _parse_numeric_string(cell.value)
            if num is not None:
                cache[key] = float(num)
                return float(num)
        cache[key] = 0.0
        return 0.0

    for p_id, part in (("PART_A", st.part_a), ("PART_B", st.part_b)):
        for r_idx, row in enumerate(part.rows):
            for c_idx in range(len(row)):
                cell = row[c_idx]
                if cell.link is None and (
                    cell.data_type in ("number", "formula")
                    or (isinstance(cell.value, str) and cell.value.strip().startswith("="))
                ):
                    get_val(p_id, r_idx, c_idx)  # type: ignore[arg-type]

    # Pass 3: Evaluate non-blocking Statement Checks
    st.check_results = evaluate_statement_checks(
        rules=st.checks,
        socie_state=st,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        workbooks=wbs,
        note_grids=notes,
        run_denomination=run_denom,
        prev_bs_data=prev_bs_data,
        prev_pl_data=prev_pl_data,
        prev_cf_state=prev_cf_state,
        prev_socie_state=prev_socie_state,
    )
    st.updated_at = st.updated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return st
