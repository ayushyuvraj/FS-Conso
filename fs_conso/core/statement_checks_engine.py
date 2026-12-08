"""Statement-Agnostic Multi-Rule Checks & Reconciliation Engine.

Evaluates user-defined check rules (multiple checks per cell/line supported) across financial statements.
In this phase, wired into Step 7 Consolidated Statement of Changes in Equity (Part A & Part B);
designed so Balance Sheet, P&L, and Cash Flow can plug into the same evaluator seamlessly.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.equity_changes_engine import (
    _read_cell_numeric_from_part,
    evaluate_socie_expression,
    lookup_cash_flow_value,
    lookup_statement_value_with_entity,
)
from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook
from fs_conso.models.denomination import get_denomination_factor, normalize_denomination
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.equity_changes import EquityChangesState
from fs_conso.models.statement_checks import StatementCheckResult, StatementCheckRule


def _compare_values(actual: float, expected: float, operator: str, tolerance: float) -> bool:
    tol = max(0.0, float(tolerance or 0.0))
    diff = actual - expected
    if operator == "==":
        return abs(diff) <= tol
    if operator == "!=":
        return abs(diff) > tol
    if operator == ">":
        return actual > (expected - tol)
    if operator == ">=":
        return actual >= (expected - tol)
    if operator == "<":
        return actual < (expected + tol)
    if operator == "<=":
        return actual <= (expected + tol)
    return abs(diff) <= tol


def _resolve_rule_actual_value(
    rule: StatementCheckRule,
    socie_state: Optional[EquityChangesState],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    run_factor: float,
) -> Tuple[Optional[float], Optional[str]]:
    stmt = (rule.statement or "SOCIE").upper()
    if stmt == "SOCIE":
        if not socie_state:
            return None, "SOCIE state not initialized."
        pid = (rule.part_id or "PART_A").upper()
        part = socie_state.part_a if pid == "PART_A" else socie_state.part_b
        if not part.rows:
            return None, f"{part.title} has no grid rows yet."
        val = _read_cell_numeric_from_part(part, rule.target_cell_ref)
        if val is None:
            return None, f"Cell {pid}!{rule.target_cell_ref} has no numeric value."
        return round(val, 2), None
    if stmt == "BS":
        v = lookup_statement_value_with_entity(bs_data, rule.target_cell_ref, rule.reference_entity)
        return (round(v / run_factor, 2), None) if v is not None else (None, f"BS line '{rule.target_cell_ref}' not found.")
    if stmt == "PL":
        v = lookup_statement_value_with_entity(pl_data, rule.target_cell_ref, rule.reference_entity)
        return (round(v / run_factor, 2), None) if v is not None else (None, f"P&L line '{rule.target_cell_ref}' not found.")
    if stmt == "CFS":
        v = lookup_cash_flow_value(cf_state, rule.target_cell_ref)
        return (round(v / run_factor, 2), None) if v is not None else (None, f"Cash Flow line '{rule.target_cell_ref}' not found.")
    return None, f"Unsupported statement '{stmt}'."


def _resolve_rule_expected_value(
    rule: StatementCheckRule,
    socie_state: Optional[EquityChangesState],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    workbooks: Dict[str, NonTBWorkbook],
    note_grids: Dict[str, List[List[DisclosureCell]]],
    run_denomination: str,
    run_factor: float,
    prev_bs_data: Optional[Dict[str, Any]],
    prev_pl_data: Optional[Dict[str, Any]],
    prev_cf_state: Optional[CashFlowStatementState],
    prev_socie_state: Optional[EquityChangesState],
) -> Tuple[Optional[float], Optional[str]]:
    rtype = (rule.reference_type or "BS").upper()
    if rtype == "CONSTANT":
        return round(float(rule.constant_value or 0.0), 2), None

    if rtype == "BS":
        if bs_data is None:
            return None, "Consolidated Balance Sheet not yet computed."
        tag = (rule.reference_tag or "").strip()
        v = lookup_statement_value_with_entity(bs_data, tag, rule.reference_entity)
        if v is None:
            return None, f"BS line '{tag}' not found."
        return round(v / run_factor, 2), None

    if rtype == "PL":
        if pl_data is None:
            return None, "Consolidated P&L not yet computed."
        tag = (rule.reference_tag or "").strip()
        v = lookup_statement_value_with_entity(pl_data, tag, rule.reference_entity)
        if v is None:
            return None, f"P&L line '{tag}' not found."
        return round(v / run_factor, 2), None

    if rtype == "CFS":
        if cf_state is None:
            return None, "Cash Flow Statement not yet computed."
        tag = (rule.reference_tag or "CLOSING_CASH").strip()
        v = lookup_cash_flow_value(cf_state, tag)
        if v is None:
            return None, f"Cash Flow line '{tag}' not found."
        return round(v / run_factor, 2), None

    if rtype == "SOCIE_CELL":
        if not socie_state:
            return None, "SOCIE state not initialized."
        pid = (rule.reference_part_id or rule.part_id or "PART_A").upper()
        part = socie_state.part_a if pid == "PART_A" else socie_state.part_b
        cref = (rule.reference_cell_ref or "").strip()
        if not cref:
            return None, "No target SOCIE cell specified."
        v = _read_cell_numeric_from_part(part, cref)
        if v is None:
            return None, f"SOCIE cell {pid}!{cref} has no numeric value."
        return round(v, 2), None

    if rtype in ("PRIOR_BASELINE", "FORMULA"):
        expr = (rule.reference_formula or "").strip()
        if not expr:
            if rtype == "PRIOR_BASELINE" and rule.reference_tag:
                # Shorthand: compare against prior BS/PL tag if formula omitted
                v = lookup_statement_value_with_entity(prev_bs_data, rule.reference_tag, rule.reference_entity)
                if v is None:
                    v = lookup_statement_value_with_entity(prev_pl_data, rule.reference_tag, rule.reference_entity)
                if v is None:
                    return None, f"Prior baseline line '{rule.reference_tag}' not found."
                return round(v / run_factor, 2), None
            return None, "No formula expression provided."
        if not expr.startswith("="):
            expr = f"={expr}"
        p_a = socie_state.part_a if socie_state else None
        p_b = socie_state.part_b if socie_state else None
        from fs_conso.models.equity_changes import default_part_a, default_part_b
        v, err = evaluate_socie_expression(
            expr=expr,
            active_part=(rule.part_id or "PART_A").upper(),  # type: ignore[arg-type]
            part_a=p_a or default_part_a(),
            part_b=p_b or default_part_b(),
            cur_bs=bs_data,
            cur_pl=pl_data,
            cur_cfs=cf_state,
            prev_bs=prev_bs_data,
            prev_pl=prev_pl_data,
            prev_cfs=prev_cf_state,
            prev_socie=prev_socie_state,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=run_denomination,
        )
        if err or v is None:
            return None, err or "Unable to evaluate check formula."
        return round(v, 2), None

    return None, f"Unsupported check reference type '{rtype}'."


def evaluate_statement_checks(
    rules: List[StatementCheckRule],
    socie_state: Optional[EquityChangesState] = None,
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
) -> List[StatementCheckResult]:
    """Evaluates all configured check rules without blocking pipeline progression."""
    run_denom = normalize_denomination(run_denomination)
    run_factor = get_denomination_factor(run_denom) or 1.0
    wbs = workbooks or {}
    notes = note_grids or {}

    results: List[StatementCheckResult] = []
    for rule in (rules or []):
        actual, act_err = _resolve_rule_actual_value(
            rule=rule,
            socie_state=socie_state,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            run_factor=run_factor,
        )
        expected, exp_err = _resolve_rule_expected_value(
            rule=rule,
            socie_state=socie_state,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            workbooks=wbs,
            note_grids=notes,
            run_denomination=run_denom,
            run_factor=run_factor,
            prev_bs_data=prev_bs_data,
            prev_pl_data=prev_pl_data,
            prev_cf_state=prev_cf_state,
            prev_socie_state=prev_socie_state,
        )

        if act_err or exp_err or actual is None or expected is None:
            msg = act_err or exp_err or "Check reference unresolved."
            results.append(StatementCheckResult(
                check_id=rule.check_id,
                statement=rule.statement,
                part_id=rule.part_id,
                target_cell_ref=rule.target_cell_ref,
                target_label=rule.target_label,
                label=rule.label or f"{rule.target_cell_ref} {rule.operator} {rule.reference_tag or rule.reference_type}",
                operator=rule.operator,
                actual_value=actual,
                expected_value=expected,
                variance=(round(actual - expected, 2) if (actual is not None and expected is not None) else None),
                tolerance=rule.tolerance,
                passed=False,
                status="ERROR",
                message=msg,
            ))
            continue

        variance = round(actual - expected, 2)
        passed = _compare_values(actual, expected, rule.operator, rule.tolerance)
        status = "PASS" if passed else "FAIL"
        msg = (
            f"Check satisfied ({actual:,.2f} {rule.operator} {expected:,.2f})."
            if passed
            else f"Criteria not fulfilled: Actual {actual:,.2f} vs Expected {expected:,.2f} (Variance: {variance:+,.2f})."
        )
        results.append(StatementCheckResult(
            check_id=rule.check_id,
            statement=rule.statement,
            part_id=rule.part_id,
            target_cell_ref=rule.target_cell_ref,
            target_label=rule.target_label,
            label=rule.label or f"{rule.target_cell_ref} {rule.operator} {rule.reference_tag or rule.reference_type}",
            operator=rule.operator,
            actual_value=actual,
            expected_value=expected,
            variance=variance,
            tolerance=rule.tolerance,
            passed=passed,
            status=status,
            message=msg,
        ))
    return results
