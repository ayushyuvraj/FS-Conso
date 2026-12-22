"""Dynamic Token Resolution & Slash-Catalog Builder for Step 7 Custom Disclosures."""

from __future__ import annotations

import ast
import re
from typing import Any, Dict, List, Optional, Tuple

from openpyxl.utils import column_index_from_string, get_column_letter
from fs_conso.core.cash_flow_engine import evaluate_workbook_expression
from fs_conso.core.custom_disclosure_manager import derive_plain_header
from fs_conso.core.note_ingestor import DANGEROUS_FORMULA_TOKENS, is_safe_formula
from fs_conso.core.equity_changes_engine import (
    _read_cell_numeric_from_part,
    lookup_cash_flow_value,
    lookup_statement_value_with_entity,
)
from fs_conso.models.cash_flow import CashFlowStatementState
from fs_conso.models.company import CompanyProfile
from fs_conso.models.custom_disclosure import (
    CustomDisclosureNote,
    DisclosureBlock,
    DisclosureTableCell,
    DisclosureTokenOperand,
    DisclosureTokenSpec,
    InlineSegment,
)
from fs_conso.models.denomination import (
    get_denomination_factor,
    get_denomination_label,
    normalize_denomination,
)
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.equity_changes import EquityChangesState


def _format_indian_or_standard_number(val: float, decimals: int = 2) -> str:
    """Formats a float with comma grouping and exact decimal places."""
    fmt = f"{{:,.{max(0, min(6, int(decimals)))}f}}"
    return fmt.format(float(val))


def _format_disclosure_numeric(
    val: float,
    decimals: int = 2,
    value_format: str = "number",
    show_currency: bool = False,
    currency: str = "INR",
) -> str:
    vf = (value_format or "number").lower()
    if vf == "percent":
        return f"{_format_indian_or_standard_number(float(val) * 100.0, decimals)}%"
    if vf == "ratio":
        return f"{_format_indian_or_standard_number(float(val), decimals)}x"
    txt = _format_indian_or_standard_number(float(val), decimals)
    return f"{currency} {txt}" if show_currency else txt


_SAFE_DISCLOSURE_FUNCS: Dict[str, Any] = {
    "SUM": lambda *args: sum(float(a) for a in args),
    "AVERAGE": lambda *args: (sum(float(a) for a in args) / len(args)) if args else 0.0,
    "AVG": lambda *args: (sum(float(a) for a in args) / len(args)) if args else 0.0,
    "MIN": lambda *args: min(float(a) for a in args) if args else 0.0,
    "MAX": lambda *args: max(float(a) for a in args) if args else 0.0,
    "ABS": lambda x: abs(float(x)),
    "ROUND": lambda x, n=0: round(float(x), int(n)),
}


def _expand_range_refs_in_expr(expr: str, cell_map: Dict[str, float]) -> str:
    """Expands A1:B3 cell ranges into comma-separated cell identifiers for AST evaluation."""
    def _repl(match: re.Match) -> str:
        c1, r1, c2, r2 = match.group(1).upper(), int(match.group(2)), match.group(3).upper(), int(match.group(4))
        col1 = column_index_from_string(c1)
        col2 = column_index_from_string(c2)
        c_lo, c_hi = min(col1, col2), max(col1, col2)
        r_lo, r_hi = min(r1, r2), max(r1, r2)
        if (c_hi - c_lo + 1) * (r_hi - r_lo + 1) > 500:
            raise ValueError("Cell range exceeds 500 cells.")
        refs: List[str] = []
        for r in range(r_lo, r_hi + 1):
            for c in range(c_lo, c_hi + 1):
                refs.append(f"{get_column_letter(c)}{r}")
        return ", ".join(refs)

    return re.sub(r"\$?([A-Za-z]{1,3})\$?(\d{1,4})\s*:\s*\$?([A-Za-z]{1,3})\$?(\d{1,4})", _repl, expr)


def evaluate_disclosure_formula_expr(
    formula_expr: str,
    var_map: Dict[str, float],
    table_cell_map: Optional[Dict[str, float]] = None,
) -> Tuple[Optional[float], Optional[str]]:
    """Strictly sandboxed AST evaluator for Disclosure `=` formulas (+ - * / () SUM AVERAGE MIN MAX ABS ROUND)."""
    raw = (formula_expr or "").strip()
    if not raw:
        return None, "Empty formula expression."
    if not raw.startswith("="):
        raw = f"={raw}"
    if not is_safe_formula(raw):
        return None, "Formula contains disallowed function or unsafe syntax."
    upper = raw[1:].strip()
    if not upper:
        return None, "Empty formula body."
    for bad in DANGEROUS_FORMULA_TOKENS:
        if re.search(rf"\b{bad}\b", upper.upper()):
            return None, "Unsafe formula token rejected."

    lookup: Dict[str, float] = {}
    for k, v in (table_cell_map or {}).items():
        lookup[str(k).upper()] = float(v)
    for k, v in (var_map or {}).items():
        lookup[str(k).upper()] = float(v)

    try:
        expanded = _expand_range_refs_in_expr(upper, lookup)
        # Normalize $A$1 to A1 so AST parses clean Name identifiers
        expanded = re.sub(r"\$([A-Za-z]{1,3})\$([0-9]{1,4})", r"\1\2", expanded)
        tree = ast.parse(expanded, mode="eval")
    except Exception as exc:
        return None, f"Invalid formula syntax: {exc}"

    def _eval_node(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("Only numeric constants allowed.")
            return float(node.value)
        if isinstance(node, ast.Name):
            key = node.id.upper()
            if key not in lookup:
                raise KeyError(f"Unresolved reference '{node.id}'")
            return float(lookup[key])
        if isinstance(node, ast.UnaryOp):
            v = _eval_node(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError("Unsupported unary operator.")
        if isinstance(node, ast.BinOp):
            lv = _eval_node(node.left)
            rv = _eval_node(node.right)
            if isinstance(node.op, ast.Add):
                return lv + rv
            if isinstance(node.op, ast.Sub):
                return lv - rv
            if isinstance(node.op, ast.Mult):
                return lv * rv
            if isinstance(node.op, ast.Div):
                if abs(rv) < 1e-12:
                    raise ZeroDivisionError("Division by zero.")
                return lv / rv
            raise ValueError("Unsupported arithmetic operator.")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise ValueError("Unsupported function call syntax.")
            fn_name = node.func.id.upper()
            if fn_name not in _SAFE_DISCLOSURE_FUNCS:
                raise ValueError(f"Function '{fn_name}' is not allowed.")
            args = [_eval_node(a) for a in node.args]
            return float(_SAFE_DISCLOSURE_FUNCS[fn_name](*args))
        raise ValueError(f"Unsupported expression construct: {type(node).__name__}")

    try:
        res = _eval_node(tree)
        if res != res or res in (float("inf"), float("-inf")):
            return None, "Non-finite formula result."
        return round(float(res), 6), None
    except ZeroDivisionError:
        return None, "Division by zero."
    except KeyError as ke:
        return None, str(ke.args[0]) if ke.args else "Unresolved reference."
    except Exception as exc:
        return None, str(exc)


def _resolve_statement_operand(
    source_type: str,
    statement_tag: Optional[str],
    entity_code: Optional[str],
    cell_ref: Optional[str],
    socie_part: Optional[str],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]],
    run_factor: float,
    use_denomination: bool,
    tb_state: Optional[Any] = None,
    source_field: Optional[str] = None,
    source_sign: str = "natural",
) -> Tuple[Optional[float], Optional[str]]:
    """Resolves a single statement/schedule numeric reference into presentation units."""
    st = (source_type or "BS").upper()
    tag = (statement_tag or "").strip()

    if st in ("BS", "PL"):
        if not tag:
            return None, f"Missing {st} line tag."
        target_stmt = bs_data if st == "BS" else pl_data
        raw_base = lookup_statement_value_with_entity(target_stmt, tag, entity_code)
        if raw_base is None:
            return None, f"{st} line '{tag}' unavailable."
        scaled = (float(raw_base) / run_factor) if use_denomination else float(raw_base)
        return round(scaled, 6), None

    if st == "CFS":
        if not tag:
            return None, "Missing Cash Flow tag."
        raw_base = lookup_cash_flow_value(cf_state, tag)
        if raw_base is None:
            return None, f"Cash Flow line '{tag}' unavailable."
        scaled = (float(raw_base) / run_factor) if use_denomination else float(raw_base)
        return round(scaled, 6), None

    if st == "SOCIE":
        if not socie_state:
            return None, "Statement of Changes in Equity not initialized."
        part_id = (socie_part or "PART_A").upper()
        part_obj = socie_state.part_a if part_id == "PART_A" else socie_state.part_b
        cref = (cell_ref or "").strip().upper()
        if not cref:
            return None, "Missing SOCIE cell reference."
        display_val = _read_cell_numeric_from_part(part_obj, cref)
        if display_val is None:
            return None, f"SOCIE {part_id}!{cref} has no numeric value."
        val = float(display_val) if use_denomination else float(display_val) * run_factor
        return round(val, 6), None

    if st == "NOTE":
        if not tag:
            return None, "Missing Note schedule tag."
        grids = note_grids or {}
        rows = grids.get(tag)
        if not rows:
            return None, f"Note schedule '{tag}' has no saved grid."
        cref = (cell_ref or "").strip()
        if not cref:
            return None, f"Missing cell reference for Note '{tag}'."
        val, err = evaluate_workbook_expression({tag: rows}, cref, default_sheet=tag)
        if err or val is None:
            return None, err or f"Unable to evaluate Note '{tag}!{cref}'."
        out_val = float(val) if use_denomination else float(val) * run_factor
        return round(out_val, 6), None

    if st in ("CTB", "TTB", "RTB"):
        if not tag:
            return None, f"Missing {st} account code."
        if tb_state is None:
            return None, f"{st} trial balance unavailable for this run."
        from fs_conso.core.note_tb_linker import resolve_tb_cell_value
        return resolve_tb_cell_value(
            source_type=st,
            source_code=tag,
            state=tb_state,
            source_entity_code=entity_code,
            source_field=source_field,
            source_sign=source_sign or "natural",
            run_factor=run_factor,
            use_denomination=(bool(use_denomination) and st in ("CTB", "TTB")),
        )

    return None, f"Unsupported source type '{st}'."


def _resolve_scoped_statement_operand(
    source_type: str,
    statement_tag: Optional[str],
    entity_code: Optional[str],
    cell_ref: Optional[str],
    socie_part: Optional[str],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]],
    run_factor: float,
    use_denomination: bool,
    period_scope: str = "CUR",
    prior_ctx: Optional[Dict[str, Any]] = None,
    tb_state: Optional[Any] = None,
    source_field: Optional[str] = None,
    source_sign: str = "natural",
) -> Tuple[Optional[float], Optional[str]]:
    if (period_scope or "CUR").upper() == "PREV":
        pctx = prior_ctx or {}
        if not pctx.get("prior_run_id"):
            return None, "No Step 7 baseline run available for Prior Period reference."
        p_factor = float(pctx.get("prior_run_factor") or run_factor or 1.0)
        p_val, p_err = _resolve_statement_operand(
            source_type=source_type,
            statement_tag=statement_tag,
            entity_code=entity_code,
            cell_ref=cell_ref,
            socie_part=socie_part,
            bs_data=pctx.get("prior_bs_data"),
            pl_data=pctx.get("prior_pl_data"),
            cf_state=pctx.get("prior_cf_state"),
            socie_state=pctx.get("prior_socie_state"),
            note_grids=pctx.get("prior_note_grids"),
            run_factor=p_factor if use_denomination else 1.0,
            use_denomination=use_denomination,
            tb_state=pctx.get("prior_state"),
            source_field=source_field,
            source_sign=source_sign,
        )
        # Re-scale into active run's display denomination if use_denomination=True and factors differ
        if p_err is None and p_val is not None and use_denomination and run_factor and p_factor and abs(run_factor - p_factor) > 1e-6 and (source_type or "").upper() != "RTB":
            base_val = p_val * p_factor
            p_val = round(base_val / run_factor, 6)
        return p_val, p_err

    return _resolve_statement_operand(
        source_type=source_type,
        statement_tag=statement_tag,
        entity_code=entity_code,
        cell_ref=cell_ref,
        socie_part=socie_part,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        socie_state=socie_state,
        note_grids=note_grids,
        run_factor=run_factor,
        use_denomination=use_denomination,
        tb_state=tb_state,
        source_field=source_field,
        source_sign=source_sign,
    )


def preview_formula_expression(
    formula_expr: str,
    formula_bindings: Optional[Dict[str, Any]],
    company_profile: Optional[CompanyProfile],
    period: Optional[str] = None,
    denomination: str = "units",
    bs_data: Optional[Dict[str, Any]] = None,
    pl_data: Optional[Dict[str, Any]] = None,
    cf_state: Optional[CashFlowStatementState] = None,
    socie_state: Optional[EquityChangesState] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
    is_preview: bool = False,
    prior_ctx: Optional[Dict[str, Any]] = None,
    table_cell_map: Optional[Dict[str, float]] = None,
    tb_state: Optional[Any] = None,
    value_format: str = "number",
    decimals: int = 2,
    show_currency: bool = False,
    use_denomination: bool = True,
) -> Dict[str, Any]:
    """Evaluates a draft FORMULA_EXPR + variable bindings deterministically for live preview."""
    norm_denom = normalize_denomination(denomination)
    run_factor = get_denomination_factor(norm_denom) or 1.0
    currency = (company_profile.reporting_currency if company_profile else None) or "INR"
    expr = (formula_expr or "").strip()

    parsed_bindings: Dict[str, DisclosureTokenOperand] = {}
    for var_name, raw_op in (formula_bindings or {}).items():
        if isinstance(raw_op, DisclosureTokenOperand):
            parsed_bindings[str(var_name)] = raw_op
        elif isinstance(raw_op, dict) and raw_op.get("statement_tag"):
            try:
                parsed_bindings[str(var_name)] = DisclosureTokenOperand(**raw_op)
            except Exception:
                continue

    var_map: Dict[str, float] = {}
    var_formatted: Dict[str, str] = {}
    var_errors: Dict[str, str] = {}
    for var_name, op in parsed_bindings.items():
        p_scope = (getattr(op, "period_scope", "CUR") or "CUR").upper()
        if is_preview and p_scope == "CUR":
            var_formatted[var_name] = "—"
            continue
        op_val, err = _resolve_scoped_statement_operand(
            source_type=op.source_type,
            statement_tag=op.statement_tag,
            entity_code=op.entity_code,
            cell_ref=op.cell_ref,
            socie_part=op.socie_part,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            socie_state=socie_state,
            note_grids=note_grids,
            run_factor=run_factor,
            use_denomination=bool(use_denomination),
            period_scope=p_scope,
            prior_ctx=prior_ctx,
            tb_state=tb_state,
            source_field=getattr(op, "source_field", None),
            source_sign=getattr(op, "source_sign", "natural") or "natural",
        )
        if err or op_val is None:
            var_errors[var_name] = err or f"Unavailable: {op.statement_tag}"
        else:
            val_f = round(float(op_val), 6)
            var_map[var_name] = val_f
            var_formatted[var_name] = _format_disclosure_numeric(
                val_f,
                decimals=decimals,
                value_format="number",
                show_currency=show_currency,
                currency=currency,
            )

    if not expr or expr == "=":
        return {
            "success": False,
            "resolved_text": "",
            "resolved_value": None,
            "is_preview": is_preview,
            "error": "Enter a formula expression starting with = (e.g. =V1 / V2).",
            "variable_values": var_map,
            "variable_formatted": var_formatted,
            "variable_errors": var_errors,
        }

    # If in preview mode (before Step 6) and any referenced CUR binding exists, report preview cleanly
    referenced_vars = {m.upper() for m in re.findall(r"\b([A-Za-z][A-Za-z0-9_]*)\b", expr)}
    if is_preview and any(
        vk.upper() in referenced_vars and (getattr(op, "period_scope", "CUR") or "CUR").upper() == "CUR"
        for vk, op in parsed_bindings.items()
    ):
        return {
            "success": True,
            "resolved_text": f"— ({expr})",
            "resolved_value": None,
            "is_preview": True,
            "error": None,
            "variable_values": var_map,
            "variable_formatted": var_formatted,
            "variable_errors": var_errors,
        }

    # Check if any referenced variable failed to resolve
    ref_errors = [f"{vk}: {ve}" for vk, ve in var_errors.items() if vk.upper() in referenced_vars]
    if ref_errors:
        return {
            "success": False,
            "resolved_text": "",
            "resolved_value": None,
            "is_preview": False,
            "error": "; ".join(ref_errors),
            "variable_values": var_map,
            "variable_formatted": var_formatted,
            "variable_errors": var_errors,
        }

    val, f_err = evaluate_disclosure_formula_expr(expr, var_map, table_cell_map=table_cell_map)
    if f_err or val is None:
        return {
            "success": False,
            "resolved_text": "",
            "resolved_value": None,
            "is_preview": False,
            "error": f_err or "Evaluation failed.",
            "variable_values": var_map,
            "variable_formatted": var_formatted,
            "variable_errors": var_errors,
        }

    formatted = _format_disclosure_numeric(
        val,
        decimals=decimals,
        value_format=value_format or "number",
        show_currency=bool(show_currency),
        currency=currency,
    )
    return {
        "success": True,
        "resolved_text": formatted,
        "resolved_value": round(float(val), 6),
        "is_preview": False,
        "error": None,
        "variable_values": var_map,
        "variable_formatted": var_formatted,
        "variable_errors": var_errors,
    }


def resolve_token_spec(
    token: DisclosureTokenSpec,
    company_profile: Optional[CompanyProfile],
    period: Optional[str],
    run_name: Optional[str],
    denomination: str,
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]],
    is_preview: bool = False,
    prior_ctx: Optional[Dict[str, Any]] = None,
    table_cell_map: Optional[Dict[str, float]] = None,
    tb_state: Optional[Any] = None,
) -> Tuple[str, Optional[float], bool, Optional[str]]:
    """Resolves a DisclosureTokenSpec into (resolved_text, resolved_value, is_preview, error)."""
    norm_denom = normalize_denomination(denomination)
    run_factor = get_denomination_factor(norm_denom) or 1.0
    currency = (company_profile.reporting_currency if company_profile else None) or "INR"
    kind = (token.kind or "DATE").upper()

    if kind == "DATE":
        txt = str(period or (company_profile.current_period if company_profile else "") or "").strip()
        return (txt or "Reporting Date"), None, False, None

    if kind == "CURRENCY":
        return str(currency), None, False, None

    if kind == "COMPANY_NAME":
        cname = (company_profile.company_name if company_profile else "") or "Company"
        return str(cname), None, False, None

    if kind == "COMPANY_CODE":
        ccode = (company_profile.company_code if company_profile else "") or ""
        return str(ccode or (company_profile.company_id.upper() if company_profile else "")), None, False, None

    if kind == "RUN_NAME":
        return str(run_name or period or "Consolidation Run"), None, False, None

    if kind == "DENOMINATION":
        return get_denomination_label(norm_denom), None, False, None

    if kind == "SUBSIDIARY_COUNT":
        cnt = 0
        if company_profile and company_profile.entity_hierarchy:
            cnt = sum(1 for e in company_profile.entity_hierarchy.entities.values() if not e.is_parent)
        elif company_profile:
            cnt = int(company_profile.number_of_subsidiaries or 0)
        return str(cnt), float(cnt), False, None

    if kind == "ENTITY_INFO":
        ec = (token.entity_code or "").strip()
        field = (token.entity_field or "name").lower()
        ent = None
        if company_profile and company_profile.entity_hierarchy and ec:
            ent = company_profile.entity_hierarchy.entities.get(ec)
            if not ent:
                for k, v in company_profile.entity_hierarchy.entities.items():
                    if k.lower() == ec.lower():
                        ent = v
                        break
        if not ent:
            return f"[{token.label or ec or 'Entity'}]", None, False, f"Entity '{ec}' not found."
        if field == "currency":
            return str(ent.input_currency or currency), None, False, None
        if field == "ownership_pct":
            pct = round(float(ent.holding_percentage or 0.0) * 100.0, 2)
            return f"{pct:g}%", pct, False, None
        if field == "nci_pct":
            nci = round((1.0 - float(ent.holding_percentage or 0.0)) * 100.0, 2)
            return f"{nci:g}%", nci, False, None
        if field == "code":
            return str(ent.entity_code), None, False, None
        return str(ent.entity_name or ent.entity_code), None, False, None

    if kind == "STMT_LINE":
        p_scope = (getattr(token, "period_scope", "CUR") or "CUR").upper()
        if is_preview and p_scope == "CUR" and (token.source_type or "BS").upper() in ("BS", "PL", "CFS", "SOCIE", "CTB", "TTB", "RTB"):
            lbl = token.label or token.statement_tag or "Line Item"
            prefix = f"{currency} " if token.show_currency else ""
            return f"{prefix}— ({lbl})", None, True, None

        val, err = _resolve_scoped_statement_operand(
            source_type=token.source_type or "BS",
            statement_tag=token.statement_tag,
            entity_code=token.entity_code,
            cell_ref=token.cell_ref,
            socie_part=token.socie_part,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            socie_state=socie_state,
            note_grids=note_grids,
            run_factor=run_factor,
            use_denomination=bool(token.use_denomination),
            period_scope=p_scope,
            prior_ctx=prior_ctx,
            tb_state=tb_state,
            source_field=getattr(token, "source_field", None),
            source_sign=getattr(token, "source_sign", "natural") or "natural",
        )
        if err or val is None:
            return f"[{token.label or token.statement_tag or 'Unresolved'}]", None, is_preview, err
        formatted = _format_disclosure_numeric(
            val,
            decimals=token.decimals,
            value_format=getattr(token, "value_format", "number") or "number",
            show_currency=bool(token.show_currency),
            currency=currency,
        )
        return formatted, round(val, 6), False, None

    if kind == "SUM_FORMULA":
        operands = list(token.operands or [])
        if not operands:
            return "[Empty Sum]", None, is_preview, "No operands configured."
        if is_preview:
            lbl = token.label or f"Sum ({len(operands)} items)"
            prefix = f"{currency} " if token.show_currency else ""
            return f"{prefix}— ({lbl})", None, True, None

        total_val = 0.0
        errors: List[str] = []
        for op in operands:
            op_val, err = _resolve_scoped_statement_operand(
                source_type=op.source_type,
                statement_tag=op.statement_tag,
                entity_code=op.entity_code,
                cell_ref=op.cell_ref,
                socie_part=op.socie_part,
                bs_data=bs_data,
                pl_data=pl_data,
                cf_state=cf_state,
                socie_state=socie_state,
                note_grids=note_grids,
                run_factor=run_factor,
                use_denomination=bool(token.use_denomination),
                period_scope=getattr(op, "period_scope", "CUR") or "CUR",
                prior_ctx=prior_ctx,
                tb_state=tb_state,
                source_field=getattr(op, "source_field", None),
                source_sign=getattr(op, "source_sign", "natural") or "natural",
            )
            if err or op_val is None:
                errors.append(err or op.statement_tag)
            else:
                total_val += (-op_val if op.operator == "-" else op_val)

        if errors:
            return f"[{token.label or 'Formula'}]", None, False, "; ".join(errors)
        formatted = _format_disclosure_numeric(
            total_val,
            decimals=token.decimals,
            value_format=getattr(token, "value_format", "number") or "number",
            show_currency=bool(token.show_currency),
            currency=currency,
        )
        return formatted, round(total_val, 6), False, None

    if kind == "FORMULA_EXPR":
        expr = (getattr(token, "formula_expr", "") or "").strip()
        bindings = getattr(token, "formula_bindings", None) or {}
        if not expr:
            return "[Empty Formula]", None, is_preview, "No formula expression configured."
        if is_preview and any((getattr(op, "period_scope", "CUR") or "CUR").upper() == "CUR" for op in bindings.values()):
            lbl = token.label or expr
            return f"— ({lbl})", None, True, None

        var_map: Dict[str, float] = {}
        errors: List[str] = []
        for var_name, op in bindings.items():
            op_val, err = _resolve_scoped_statement_operand(
                source_type=op.source_type,
                statement_tag=op.statement_tag,
                entity_code=op.entity_code,
                cell_ref=op.cell_ref,
                socie_part=op.socie_part,
                bs_data=bs_data,
                pl_data=pl_data,
                cf_state=cf_state,
                socie_state=socie_state,
                note_grids=note_grids,
                run_factor=run_factor,
                use_denomination=bool(token.use_denomination),
                period_scope=getattr(op, "period_scope", "CUR") or "CUR",
                prior_ctx=prior_ctx,
                tb_state=tb_state,
                source_field=getattr(op, "source_field", None),
                source_sign=getattr(op, "source_sign", "natural") or "natural",
            )
            if err or op_val is None:
                errors.append(f"{var_name}: {err or op.statement_tag}")
            else:
                var_map[str(var_name)] = float(op_val)

        if errors:
            return f"[{token.label or expr}]", None, False, "; ".join(errors)

        val, f_err = evaluate_disclosure_formula_expr(expr, var_map, table_cell_map=table_cell_map)
        if f_err or val is None:
            return f"[{token.label or 'Formula Error'}]", None, False, f_err or "Evaluation failed."

        formatted = _format_disclosure_numeric(
            val,
            decimals=token.decimals,
            value_format=getattr(token, "value_format", "number") or "number",
            show_currency=bool(token.show_currency),
            currency=currency,
        )
        return formatted, round(val, 6), False, None

    return f"[{token.label or kind}]", None, False, f"Unknown token kind '{kind}'."


def resolve_segments(
    segments: List[InlineSegment],
    **kwargs: Any,
) -> List[InlineSegment]:
    """Resolves every token segment in a segment list while preserving text segments."""
    out: List[InlineSegment] = []
    for seg in (segments or []):
        s_copy = seg.model_copy(deep=True)
        if s_copy.type == "token" and s_copy.token is not None:
            r_text, r_val, is_prev, err = resolve_token_spec(s_copy.token, **kwargs)
            s_copy.resolved_text = r_text
            s_copy.resolved_value = r_val
            s_copy.is_preview = is_prev
            s_copy.resolve_error = err
        out.append(s_copy)
    return out


def _extract_numeric_cell_value(cell: DisclosureTableCell) -> Optional[float]:
    """Extracts a scalar numeric value from a DisclosureTableCell for A1 table formula references."""
    segs = cell.segments or []
    for s in segs:
        if s.type == "token" and s.token is not None and s.resolved_value is not None:
            return float(s.resolved_value)
    plain = "".join((s.resolved_text if s.type == "token" else (s.text or "")) for s in segs).strip()
    if not plain or plain in ("-", "—", "–"):
        return None
    neg = False
    if plain.startswith("(") and plain.endswith(")"):
        neg = True
        plain = plain[1:-1].strip()
    cleaned = re.sub(r"[₹$€£¥,\s%x]", "", plain)
    if re.match(r"^[+-]?\d+(\.\d+)?$", cleaned):
        try:
            v = float(cleaned)
            return -v if neg else v
        except ValueError:
            return None
    return None


def resolve_custom_disclosures(
    notes: List[CustomDisclosureNote],
    company_profile: Optional[CompanyProfile],
    period: Optional[str] = None,
    run_name: Optional[str] = None,
    denomination: str = "units",
    bs_data: Optional[Dict[str, Any]] = None,
    pl_data: Optional[Dict[str, Any]] = None,
    cf_state: Optional[CashFlowStatementState] = None,
    socie_state: Optional[EquityChangesState] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
    is_preview: bool = False,
    prior_ctx: Optional[Dict[str, Any]] = None,
    tb_state: Optional[Any] = None,
) -> List[CustomDisclosureNote]:
    """Resolves all tokens in a list of CustomDisclosureNote templates against live run data."""
    ctx = dict(
        company_profile=company_profile,
        period=period,
        run_name=run_name,
        denomination=denomination,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        socie_state=socie_state,
        note_grids=note_grids,
        is_preview=is_preview,
        prior_ctx=prior_ctx,
        tb_state=tb_state,
    )
    resolved_notes: List[CustomDisclosureNote] = []
    for note in (notes or []):
        n_copy = note.model_copy(deep=True)
        n_copy.header_segments = resolve_segments(n_copy.header_segments, **ctx)
        n_copy.title_plain = derive_plain_header(n_copy.header_segments)
        res_blocks: List[DisclosureBlock] = []
        for blk in (n_copy.blocks or []):
            b_copy = blk.model_copy(deep=True)
            b_copy.segments = resolve_segments(b_copy.segments, **ctx)
            if b_copy.block_type == "table":
                # Multi-pass table evaluation so FORMULA_EXPR cells can reference A1, B2, SUM(A1:A3), or other formulas
                cur_rows: List[List[DisclosureTableCell]] = [
                    [cell.model_copy(deep=True) for cell in row]
                    for row in (b_copy.rows or [])
                ]
                has_table_formula = any(
                    seg.type == "token" and seg.token is not None and (seg.token.kind or "").upper() == "FORMULA_EXPR"
                    for row in cur_rows
                    for cell in row
                    for seg in (cell.segments or [])
                )
                table_cell_map: Dict[str, float] = {}
                max_passes = 3 if has_table_formula else 1
                for _pass in range(max_passes):
                    prev_snapshot = dict(table_cell_map) if _pass > 0 else None
                    next_rows: List[List[DisclosureTableCell]] = []
                    for r_idx, row in enumerate(cur_rows):
                        next_row: List[DisclosureTableCell] = []
                        for c_idx, cell in enumerate(row):
                            # On pass >= 1, skip re-evaluating cells without FORMULA_EXPR (already resolved in pass 0)
                            cell_has_fx = _pass == 0 or any(
                                seg.type == "token" and seg.token is not None and (seg.token.kind or "").upper() == "FORMULA_EXPR"
                                for seg in (cell.segments or [])
                            )
                            if cell_has_fx:
                                c_copy = cell.model_copy(deep=True)
                                c_copy.segments = resolve_segments(c_copy.segments, table_cell_map=table_cell_map, **ctx)
                                val_num = _extract_numeric_cell_value(c_copy)
                                if val_num is not None:
                                    table_cell_map[f"{get_column_letter(c_idx + 1)}{r_idx + 1}"] = val_num
                                next_row.append(c_copy)
                            else:
                                next_row.append(cell)
                        next_rows.append(next_row)
                    cur_rows = next_rows
                    if prev_snapshot is not None and table_cell_map == prev_snapshot:
                        break
                b_copy.rows = cur_rows
            res_blocks.append(b_copy)
        n_copy.blocks = res_blocks
        resolved_notes.append(n_copy)
    return resolved_notes


def build_slash_token_catalog(
    company_profile: Optional[CompanyProfile],
    period: Optional[str],
    run_name: Optional[str],
    denomination: str,
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_catalog: List[Dict[str, Any]],
    is_preview: bool = False,
    prior_ctx: Optional[Dict[str, Any]] = None,
    tb_state: Optional[Any] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
) -> Dict[str, Any]:
    """Builds the searchable Notion-style `/` command catalog for the Step 7 Disclosures editor."""
    norm_denom = normalize_denomination(denomination)
    run_factor = get_denomination_factor(norm_denom) or 1.0
    currency = (company_profile.reporting_currency if company_profile else None) or "INR"

    run_inputs = [
        {"kind": "DATE", "command": "/date", "label": "Reporting Date", "preview": str(period or (company_profile.current_period if company_profile else "") or "Reporting Date")},
        {"kind": "CURRENCY", "command": "/currency", "label": "Base Currency", "preview": currency},
        {"kind": "COMPANY_NAME", "command": "/company", "label": "Company Name", "preview": (company_profile.company_name if company_profile else "") or "Company"},
        {"kind": "COMPANY_CODE", "command": "/code", "label": "Company Code", "preview": (company_profile.company_code if company_profile else "") or ""},
        {"kind": "DENOMINATION", "command": "/denomination", "label": "Report Scale / Denomination", "preview": get_denomination_label(norm_denom)},
        {"kind": "RUN_NAME", "command": "/run", "label": "Run Name", "preview": str(run_name or period or "Active Run")},
        {"kind": "SUBSIDIARY_COUNT", "command": "/subsidiaries", "label": "Number of Subsidiaries", "preview": str(company_profile.number_of_subsidiaries if company_profile else 0)},
    ]

    entities: List[Dict[str, Any]] = []
    entity_codes: List[str] = []
    if company_profile and company_profile.entity_hierarchy:
        for ent in company_profile.entity_hierarchy.entities.values():
            entity_codes.append(ent.entity_code)
            entities.append({
                "entity_code": ent.entity_code,
                "entity_name": ent.entity_name,
                "input_currency": ent.input_currency,
                "holding_percentage": ent.holding_percentage,
                "nci_pct": round((1.0 - float(ent.holding_percentage or 0.0)) * 100.0, 2),
                "is_parent": ent.is_parent,
            })

    def _build_stmt_val_index(stmt_data: Optional[Dict[str, Any]]) -> Dict[str, float]:
        """Builds an O(R) lookup matching _lookup_statement_value priority."""
        exact_tag_map: Dict[str, float] = {}
        lower_tag_map: Dict[str, float] = {}
        for r in ((stmt_data or {}).get("rows") or []):
            vals = r.get("values") or {}
            v_raw = vals.get("consolidated_net") if "consolidated_net" in vals else vals.get("Consolidated Net")
            if v_raw is None:
                continue
            v_f = float(v_raw)
            r_tag = r.get("tag")
            if r_tag and str(r_tag).strip() not in exact_tag_map:
                exact_tag_map[str(r_tag).strip()] = v_f
            for cand in (r_tag, r.get("coa_tag"), f"coa_{r.get('coa_code')}" if r.get("coa_code") else None):
                if cand:
                    cl = str(cand).strip().lower()
                    if cl and cl not in lower_tag_map:
                        lower_tag_map[cl] = v_f
        return {"exact": exact_tag_map, "lower": lower_tag_map}  # type: ignore[return-value]

    def _fast_stmt_val(idx_pair: Dict[str, Any], tag: str) -> Optional[float]:
        t = str(tag).strip()
        ex = idx_pair["exact"]
        if t in ex:
            return ex[t]
        return idx_pair["lower"].get(t.lower())

    def _extract_stmt_items(stmt_data: Optional[Dict[str, Any]], stmt_code: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not stmt_data:
            return out
        val_idx = _build_stmt_val_index(stmt_data) if not is_preview else None
        for row in (stmt_data.get("rows") or []):
            if row.get("is_header") and not row.get("is_total"):
                continue
            tag = row.get("tag") or row.get("coa_tag") or (f"COA_{row.get('coa_code')}" if row.get("coa_code") else None)
            if not tag:
                continue
            net_base = None
            if not is_preview and val_idx is not None:
                net_base = _fast_stmt_val(val_idx, tag)
                if net_base is None:
                    net_base = lookup_statement_value_with_entity(stmt_data, tag, None)
            out.append({
                "source_type": stmt_code,
                "tag": tag,
                "title": row.get("title") or tag,
                "note": row.get("note") or "",
                "is_total": bool(row.get("is_total", False)),
                "preview_value": round(net_base / run_factor, 2) if (net_base is not None) else None,
            })
        return out

    bs_items = _extract_stmt_items(bs_data, "BS")
    pl_items = _extract_stmt_items(pl_data, "PL")

    cfs_items: List[Dict[str, Any]] = [
        {"source_type": "CFS", "tag": "CFO", "title": "Net Cash Flow from Operating Activities (CFO)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFO", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CFI", "title": "Net Cash Flow from Investing Activities (CFI)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFI", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CFF", "title": "Net Cash Flow from Financing Activities (CFF)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFF", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "NET_CASH_FLOW", "title": "Net Increase / (Decrease) in Cash & Cash Equivalents", "is_total": True, "preview_value": round(float(cf_state.net_cash_flow or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "OPENING_CASH", "title": "Cash & Cash Equivalents at Beginning of Period", "is_total": True, "preview_value": round(float(cf_state.opening_cash.resolved_amount or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CLOSING_CASH", "title": "Cash & Cash Equivalents at End of Period", "is_total": True, "preview_value": round(float(cf_state.closing_cash or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
    ]
    if cf_state:
        for it in (cf_state.items or []):
            cfs_items.append({
                "source_type": "CFS",
                "tag": it.id,
                "title": it.title,
                "is_total": False,
                "preview_value": round(float(it.resolved_amount or 0.0) / run_factor, 2) if not is_preview else None,
            })

    socie_cells: List[Dict[str, Any]] = []
    if socie_state:
        from openpyxl.utils import get_column_letter
        for part_id, part_obj in [("PART_A", socie_state.part_a), ("PART_B", socie_state.part_b)]:
            rows = part_obj.rows or []
            for r_idx, row in enumerate(rows):
                row_label = ""
                for cell in row:
                    if cell.data_type == "text" and cell.value and not cell.is_header:
                        row_label = str(cell.value).strip()
                        break
                for c_idx, cell in enumerate(row):
                    if cell.is_header:
                        continue
                    val = cell.computed_value if cell.computed_value is not None else cell.resolved_from_link
                    if val is None and cell.data_type == "number":
                        try:
                            val = float(cell.value)
                        except (TypeError, ValueError):
                            val = None
                    if val is not None:
                        cref = f"{get_column_letter(c_idx + 1)}{r_idx + 1}"
                        col_hdr = ""
                        if rows and c_idx < len(rows[0]) and rows[0][c_idx].value:
                            col_hdr = str(rows[0][c_idx].value).strip()
                        label_parts = [p for p in [row_label, col_hdr] if p]
                        socie_cells.append({
                            "source_type": "SOCIE",
                            "socie_part": part_id,
                            "cell_ref": cref,
                            "title": f"{'Part A' if part_id == 'PART_A' else 'Part B'} ! {cref}" + (f" — {' | '.join(label_parts)}" if label_parts else ""),
                            "is_total": bool(cell.is_total),
                            "preview_value": round(float(val), 2) if not is_preview else None,
                        })

    notes_list = []
    for n in (note_catalog or []):
        n_tag = n.get("line_item_tag")
        if not n_tag:
            continue
        t_ref = n.get("total_cell_ref") or ""
        n_pv = None
        if note_grids and t_ref and n_tag in note_grids and not is_preview:
            val_n, err_n = evaluate_workbook_expression(
                {n_tag: note_grids[n_tag]}, t_ref, default_sheet=n_tag
            )
            if err_n is None and val_n is not None:
                n_pv = round(float(val_n), 2)
        notes_list.append({
            "source_type": "NOTE",
            "tag": n_tag,
            "note_number": n.get("note_number", ""),
            "title": n.get("line_item_title") or n_tag,
            "total_cell_ref": t_ref,
            "status": n.get("status", "UNCONFIGURED"),
            "preview_value": n_pv,
        })

    pctx = prior_ctx or {}
    p_run_id = pctx.get("prior_run_id")
    p_factor = float(pctx.get("prior_run_factor") or run_factor or 1.0)
    prior_baseline_info = {
        "has_baseline": bool(p_run_id and pctx.get("prior_bs_data")),
        "prior_run_id": p_run_id,
        "prior_run_name": pctx.get("prior_run_name"),
        "prior_run_period": pctx.get("prior_run_period"),
        "prior_run_locked": bool(pctx.get("prior_run_locked", False)),
        "error": pctx.get("error"),
    }

    def _extract_prior_stmt(stmt_data: Optional[Dict[str, Any]], stmt_code: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not stmt_data:
            return out
        val_idx = _build_stmt_val_index(stmt_data)
        for row in (stmt_data.get("rows") or []):
            if row.get("is_header") and not row.get("is_total"):
                continue
            tag = row.get("tag") or row.get("coa_tag") or (f"COA_{row.get('coa_code')}" if row.get("coa_code") else None)
            if not tag:
                continue
            net_base = _fast_stmt_val(val_idx, tag)
            if net_base is None:
                net_base = lookup_statement_value_with_entity(stmt_data, tag, None)
            scaled = (round((float(net_base) / run_factor), 2) if run_factor else net_base) if net_base is not None else None
            out.append({
                "source_type": stmt_code,
                "tag": tag,
                "title": row.get("title") or tag,
                "note": row.get("note") or "",
                "is_total": bool(row.get("is_total", False)),
                "period_scope": "PREV",
                "preview_value": scaled,
            })
        return out

    prior_bs_items = _extract_prior_stmt(pctx.get("prior_bs_data"), "BS") if prior_baseline_info["has_baseline"] else []
    prior_pl_items = _extract_prior_stmt(pctx.get("prior_pl_data"), "PL") if prior_baseline_info["has_baseline"] else []

    from fs_conso.core.note_tb_linker import lookup_tb_accounts
    ctb_items: List[Dict[str, Any]] = []
    ttb_items: List[Dict[str, Any]] = []
    rtb_items: List[Dict[str, Any]] = []
    if tb_state is not None and not is_preview:
        ctb_items = lookup_tb_accounts(tb_state, "CTB", run_factor=run_factor, limit=250).get("items") or []
        ttb_items = lookup_tb_accounts(tb_state, "TTB", run_factor=run_factor, limit=250).get("items") or []
        rtb_items = lookup_tb_accounts(tb_state, "RTB", run_factor=run_factor, limit=250).get("items") or []
    p_cf = pctx.get("prior_cf_state")
    prior_cfs_items: List[Dict[str, Any]] = []
    if p_cf and prior_baseline_info["has_baseline"]:
        for key, title in [
            ("CFO", "Net Cash Flow from Operating Activities (CFO)"),
            ("CFI", "Net Cash Flow from Investing Activities (CFI)"),
            ("CFF", "Net Cash Flow from Financing Activities (CFF)"),
        ]:
            val = float((p_cf.section_totals or {}).get(key, 0.0))
            prior_cfs_items.append({
                "source_type": "CFS", "tag": key, "title": title, "is_total": True,
                "period_scope": "PREV", "preview_value": round(val / run_factor, 2) if run_factor else round(val, 2),
            })
        for key, raw_v, title in [
            ("NET_CASH_FLOW", float(p_cf.net_cash_flow or 0.0), "Net Increase / (Decrease) in Cash & Cash Equivalents"),
            ("OPENING_CASH", float(p_cf.opening_cash.resolved_amount or 0.0) if p_cf.opening_cash else 0.0, "Cash & Cash Equivalents at Beginning of Period"),
            ("CLOSING_CASH", float(p_cf.closing_cash or 0.0), "Cash & Cash Equivalents at End of Period"),
        ]:
            prior_cfs_items.append({
                "source_type": "CFS", "tag": key, "title": title, "is_total": True,
                "period_scope": "PREV", "preview_value": round(raw_v / run_factor, 2) if run_factor else round(raw_v, 2),
            })

    return {
        "currency": currency,
        "denomination": norm_denom,
        "denomination_label": get_denomination_label(norm_denom),
        "run_inputs": run_inputs,
        "entities": entities,
        "entity_codes": entity_codes,
        "bs_items": bs_items,
        "pl_items": pl_items,
        "cfs_items": cfs_items,
        "socie_cells": socie_cells,
        "note_schedules": notes_list,
        "prior_baseline": prior_baseline_info,
        "prior_bs_items": prior_bs_items,
        "prior_pl_items": prior_pl_items,
        "prior_cfs_items": prior_cfs_items,
        "ctb_items": ctb_items,
        "ttb_items": ttb_items,
        "rtb_items": rtb_items,
    }
