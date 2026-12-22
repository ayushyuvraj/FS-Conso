"""Safe AST-based Arithmetic & Summation Formula Engine for BS/P&L Statement Formats.

Supports:
- Row references: ``R1``, ``R2``, ... (1-based display indices) stored canonically as ``@{row_id}``
- Range and list summation: ``SUM(R3:R7)``, ``SUM(R3, R5, R7)``
- Full arithmetic: ``+``, ``-``, ``*``, ``/``, unary ``+``/``-``, parentheses ``(...)``, numeric constants
- Deterministic cycle/dependency extraction, Python evaluation (safe zero-division), and Excel compilation
"""

from __future__ import annotations

import ast
import re
from typing import Callable, Dict, List, Optional, Set, Tuple

from fs_conso.models.statement_format import FormatRowFormulaComponent, FormatRowSpec


_ROW_TOKEN_RE = re.compile(r"@\{([A-Za-z0-9_.\-]+)\}")
_DISPLAY_ROW_RE = re.compile(r"\b[Rr](\d+)\b")
_CANON_RANGE_RE = re.compile(r"@\{([A-Za-z0-9_.\-]+)\}\s*:\s*@\{([A-Za-z0-9_.\-]+)\}")
_DISPLAY_RANGE_RE = re.compile(r"\b[Rr](\d+)\s*:\s*[Rr](\d+)\b")

_CALCULABLE_ROW_KINDS: Set[str] = {
    "line_item",
    "inline_rollup_header",
    "subtotal",
    "grand_total",
    "calculated",
    "pat_link",
    "attribution_row",
}


class StatementFormulaEngine:
    """Safe parser, formatter, Python evaluator, and Excel compiler for FormatRowSpec formulas."""

    @staticmethod
    def is_calculable_row(row: FormatRowSpec) -> bool:
        return row.row_kind in _CALCULABLE_ROW_KINDS

    @classmethod
    def _parse_canonical_ast(
        cls, canonical_expr: str
    ) -> Tuple[ast.Expression, Dict[str, str]]:
        """Parses a canonical ``@{row_id}`` expression into a validated AST + placeholder->row_id map."""
        raw = str(canonical_expr or "").strip()
        if raw.startswith("="):
            raw = raw[1:].strip()
        if not raw:
            raise ValueError("Formula expression cannot be empty.")

        sym_to_rid: Dict[str, str] = {}
        rid_to_sym: Dict[str, str] = {}

        def _sym_for(rid: str) -> str:
            if rid not in rid_to_sym:
                sym = f"__ROW_{len(rid_to_sym)}__"
                rid_to_sym[rid] = sym
                sym_to_rid[sym] = rid
            return rid_to_sym[rid]

        # Replace ranges @{a}:@{b} first so Python ast sees __RANGE__(__ROW_0__, __ROW_1__)
        def _repl_range(m: re.Match[str]) -> str:
            s_a = _sym_for(m.group(1))
            s_b = _sym_for(m.group(2))
            return f"__RANGE__({s_a}, {s_b})"

        stage = _CANON_RANGE_RE.sub(_repl_range, raw)
        stage = _ROW_TOKEN_RE.sub(lambda m: _sym_for(m.group(1)), stage)
        # Case-insensitive SUM(...)
        stage = re.sub(r"\b[Ss][Uu][Mm]\s*\(", "SUM(", stage)

        try:
            tree = ast.parse(stage, mode="eval")
        except SyntaxError as exc:
            raise ValueError(f"Invalid formula syntax: {exc.msg or 'check parentheses and operators'}.") from exc

        cls._validate_ast(tree.body)
        return tree, sym_to_rid

    @classmethod
    def _validate_ast(cls, node: ast.AST, *, inside_sum: bool = False) -> None:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
                raise ValueError("Only numeric constants are allowed in formulas.")
            return
        if isinstance(node, ast.Name):
            if not node.id.startswith("__ROW_"):
                raise ValueError(f"Unknown identifier '{node.id}' in formula. Use R1, R2, ... row references.")
            return
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub)):
                raise ValueError("Unsupported unary operator in formula.")
            cls._validate_ast(node.operand, inside_sum=False)
            return
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise ValueError("Only +, -, *, and / arithmetic operators are supported.")
            cls._validate_ast(node.left, inside_sum=False)
            cls._validate_ast(node.right, inside_sum=False)
            return
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ValueError("Unsupported function call in formula.")
            if node.keywords:
                raise ValueError("Keyword arguments are not supported in formula functions.")
            if node.func.id == "SUM":
                if not node.args:
                    raise ValueError("SUM(...) requires at least one row or range argument.")
                for arg in node.args:
                    cls._validate_ast(arg, inside_sum=True)
                return
            if node.func.id == "__RANGE__":
                if not inside_sum:
                    raise ValueError("Row ranges (R1:R5) can only be used inside SUM(...).")
                if len(node.args) != 2 or not all(isinstance(a, ast.Name) for a in node.args):
                    raise ValueError("Invalid range inside SUM(...).")
                return
            raise ValueError(f"Unsupported function '{node.func.id}'. Only SUM(...) is supported.")
        raise ValueError("Unsupported expression element in formula.")

    @classmethod
    def parse_display_formula(
        cls,
        display_expr: str,
        ordered_rows: List[FormatRowSpec],
        *,
        target_row_id: Optional[str] = None,
    ) -> Tuple[str, List[FormatRowFormulaComponent]]:
        """Parses a display formula (e.g. ``=SUM(R3:R7)`` or ``=(R10-R12)/R10*100``).

        Returns ``(canonical_formula_expression, derived_formula_components)``.
        """
        raw = str(display_expr or "").strip()
        if raw.startswith("="):
            raw = raw[1:].strip()
        if not raw:
            raise ValueError("Formula expression cannot be empty.")

        n_rows = len(ordered_rows)

        def _resolve_idx(idx_str: str) -> FormatRowSpec:
            idx = int(idx_str)
            if idx < 1 or idx > n_rows:
                raise ValueError(f"Row reference 'R{idx}' is out of range (valid: R1..R{n_rows}).")
            r = ordered_rows[idx - 1]
            if target_row_id and r.row_id == target_row_id:
                raise ValueError(f"Circular self-reference to R{idx} is not allowed.")
            return r

        def _repl_disp_range(m: re.Match[str]) -> str:
            r_a = _resolve_idx(m.group(1))
            r_b = _resolve_idx(m.group(2))
            return f"@{{{r_a.row_id}}}:@{{{r_b.row_id}}}"

        def _repl_disp_single(m: re.Match[str]) -> str:
            r = _resolve_idx(m.group(1))
            if not cls.is_calculable_row(r):
                raise ValueError(f"Row R{m.group(1)} ('{r.title or r.row_kind}') is a {r.row_kind} and has no numeric value.")
            return f"@{{{r.row_id}}}"

        canon = _DISPLAY_RANGE_RE.sub(_repl_disp_range, raw)
        canon = _DISPLAY_ROW_RE.sub(_repl_disp_single, canon)

        tree, sym_to_rid = cls._parse_canonical_ast(canon)
        # Re-emit normalized canonical string from validated AST
        normalized_canon = cls._emit_canonical(tree.body, sym_to_rid)
        derived_components = cls._derive_linear_components(tree.body, sym_to_rid, ordered_rows)
        return normalized_canon, derived_components

    @classmethod
    def _emit_canonical(cls, node: ast.AST, sym_to_rid: Dict[str, str], parent_prec: int = 0) -> str:
        if isinstance(node, ast.Constant):
            val = node.value
            if isinstance(val, float) and val.is_integer():
                return str(int(val))
            return str(val)
        if isinstance(node, ast.Name):
            return f"@{{{sym_to_rid[node.id]}}}"
        if isinstance(node, ast.UnaryOp):
            op_s = "-" if isinstance(node.op, ast.USub) else "+"
            inner = cls._emit_canonical(node.operand, sym_to_rid, 3)
            out = f"{op_s}{inner}"
            return f"({out})" if parent_prec > 3 else out
        if isinstance(node, ast.BinOp):
            prec = 1 if isinstance(node.op, (ast.Add, ast.Sub)) else 2
            op_map = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
            op_s = op_map[type(node.op)]
            left_s = cls._emit_canonical(node.left, sym_to_rid, prec)
            # Right operand needs parens if same precedence for non-associative - or /
            right_prec = prec + (1 if isinstance(node.op, (ast.Sub, ast.Div)) else 0)
            right_s = cls._emit_canonical(node.right, sym_to_rid, right_prec)
            out = f"{left_s} {op_s} {right_s}"
            return f"({out})" if prec < parent_prec else out
        if isinstance(node, ast.Call):
            if node.func.id == "__RANGE__":
                a_s = cls._emit_canonical(node.args[0], sym_to_rid, 0)
                b_s = cls._emit_canonical(node.args[1], sym_to_rid, 0)
                return f"{a_s}:{b_s}"
            args_s = ", ".join(cls._emit_canonical(a, sym_to_rid, 0) for a in node.args)
            return f"SUM({args_s})"
        return ""

    @classmethod
    def _expand_range_ids(
        cls, rid_a: str, rid_b: str, ordered_rows: List[FormatRowSpec]
    ) -> List[str]:
        pos = {r.row_id: i for i, r in enumerate(ordered_rows)}
        if rid_a not in pos or rid_b not in pos:
            return []
        lo, hi = min(pos[rid_a], pos[rid_b]), max(pos[rid_a], pos[rid_b])
        return [
            r.row_id
            for r in ordered_rows[lo : hi + 1]
            if cls.is_calculable_row(r)
        ]

    @classmethod
    def _derive_linear_components(
        cls,
        node: ast.AST,
        sym_to_rid: Dict[str, str],
        ordered_rows: List[FormatRowSpec],
    ) -> List[FormatRowFormulaComponent]:
        """Extracts flat +/- FormatRowFormulaComponent list when expression is purely linear in rows."""
        acc: List[FormatRowFormulaComponent] = []

        def _walk(n: ast.AST, sign: int) -> bool:
            if isinstance(n, ast.Name):
                acc.append(FormatRowFormulaComponent(row_id=sym_to_rid[n.id], sign=1 if sign >= 0 else -1))
                return True
            if isinstance(n, ast.UnaryOp):
                s = sign * (-1 if isinstance(n.op, ast.USub) else 1)
                return _walk(n.operand, s)
            if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
                if not _walk(n.left, sign):
                    return False
                r_sign = sign * (-1 if isinstance(n.op, ast.Sub) else 1)
                return _walk(n.right, r_sign)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "SUM":
                for arg in n.args:
                    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "__RANGE__":
                        ra = sym_to_rid[arg.args[0].id]
                        rb = sym_to_rid[arg.args[1].id]
                        for cid in cls._expand_range_ids(ra, rb, ordered_rows):
                            acc.append(FormatRowFormulaComponent(row_id=cid, sign=1 if sign >= 0 else -1))
                    elif not _walk(arg, sign):
                        return False
                return True
            return False

        if _walk(node, 1):
            return acc
        return []

    @classmethod
    def extract_dependencies(
        cls,
        row: FormatRowSpec,
        ordered_rows: Optional[List[FormatRowSpec]] = None,
    ) -> List[str]:
        """Returns unique referenced row_ids for DAG cycle detection."""
        deps: List[str] = []
        seen: Set[str] = set()

        def _add(rid: str) -> None:
            if rid and rid not in seen:
                seen.add(rid)
                deps.append(rid)

        if row.formula_expression:
            for m in _CANON_RANGE_RE.finditer(row.formula_expression):
                ra, rb = m.group(1), m.group(2)
                if ordered_rows:
                    for cid in cls._expand_range_ids(ra, rb, ordered_rows):
                        if cid != row.row_id:
                            _add(cid)
                else:
                    _add(ra)
                    _add(rb)
            for m in _ROW_TOKEN_RE.finditer(row.formula_expression):
                if m.group(1) != row.row_id:
                    _add(m.group(1))

        for fc in (row.formula_components or []):
            _add(fc.row_id)
        for cid in (row.rollup_children_ids or []):
            _add(cid)
        return deps

    @classmethod
    def format_display_formula(
        cls,
        row: FormatRowSpec,
        ordered_rows: List[FormatRowSpec],
    ) -> Tuple[str, Optional[str]]:
        """Formats stored formula into ``=SUM(R3:R7)`` / ``=(R10 - R12) / R10`` for current row order."""
        pos_map = {r.row_id: idx + 1 for idx, r in enumerate(ordered_rows)}

        if row.formula_expression:
            missing: List[str] = []
            try:
                tree, sym_to_rid = cls._parse_canonical_ast(row.formula_expression)
            except ValueError as exc:
                return f"={row.formula_expression}", str(exc)

            def _emit_disp(n: ast.AST, parent_prec: int = 0) -> str:
                if isinstance(n, ast.Constant):
                    val = n.value
                    if isinstance(val, float) and val.is_integer():
                        return str(int(val))
                    return str(val)
                if isinstance(n, ast.Name):
                    rid = sym_to_rid[n.id]
                    if rid not in pos_map:
                        missing.append(rid)
                        return "[DELETED]"
                    return f"R{pos_map[rid]}"
                if isinstance(n, ast.UnaryOp):
                    op_s = "-" if isinstance(n.op, ast.USub) else "+"
                    inner = _emit_disp(n.operand, 3)
                    out = f"{op_s}{inner}"
                    return f"({out})" if parent_prec > 3 else out
                if isinstance(n, ast.BinOp):
                    prec = 1 if isinstance(n.op, (ast.Add, ast.Sub)) else 2
                    op_map = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
                    op_s = op_map[type(n.op)]
                    left_s = _emit_disp(n.left, prec)
                    right_prec = prec + (1 if isinstance(n.op, (ast.Sub, ast.Div)) else 0)
                    right_s = _emit_disp(n.right, right_prec)
                    out = f"{left_s} {op_s} {right_s}"
                    return f"({out})" if prec < parent_prec else out
                if isinstance(n, ast.Call):
                    if n.func.id == "__RANGE__":
                        ra = sym_to_rid[n.args[0].id]
                        rb = sym_to_rid[n.args[1].id]
                        pa = pos_map.get(ra)
                        pb = pos_map.get(rb)
                        if pa is None or pb is None:
                            if pa is None:
                                missing.append(ra)
                            if pb is None:
                                missing.append(rb)
                            return "[DELETED]:[DELETED]"
                        lo, hi = min(pa, pb), max(pa, pb)
                        return f"R{lo}:R{hi}"
                    args_s = ", ".join(_emit_disp(a, 0) for a in n.args)
                    return f"SUM({args_s})"
                return ""

            disp = "=" + _emit_disp(tree.body)
            err = f"Referenced row(s) deleted: {', '.join(missing)}" if missing else None
            return disp, err

        # Legacy formula_components or rollup_children_ids fallback display
        if row.formula_components:
            parts: List[str] = []
            missing = []
            valid_pos: List[Tuple[int, int]] = []
            for fc in row.formula_components:
                p = pos_map.get(fc.row_id)
                if p is None:
                    missing.append(fc.row_id)
                else:
                    valid_pos.append((p, int(fc.sign or 1)))
            if valid_pos:
                all_pos = all(s > 0 for _, s in valid_pos)
                idxs = [p for p, _ in valid_pos]
                if all_pos and len(idxs) > 1 and idxs == list(range(idxs[0], idxs[-1] + 1)):
                    return f"=SUM(R{idxs[0]}:R{idxs[-1]})", (f"Missing ref: {', '.join(missing)}" if missing else None)
                for i_t, (p_num, s_val) in enumerate(valid_pos):
                    if i_t == 0:
                        parts.append(f"R{p_num}" if s_val >= 0 else f"-R{p_num}")
                    else:
                        parts.append(f" + R{p_num}" if s_val >= 0 else f" - R{p_num}")
                return "=" + "".join(parts), (f"Missing ref: {', '.join(missing)}" if missing else None)

        if row.rollup_children_ids:
            idxs = sorted(pos_map[cid] for cid in row.rollup_children_ids if cid in pos_map)
            if len(idxs) > 1 and idxs == list(range(idxs[0], idxs[-1] + 1)):
                return f"=SUM(R{idxs[0]}:R{idxs[-1]})", None
            if idxs:
                return "=" + " + ".join(f"R{p}" for p in idxs), None

        return "", None

    @classmethod
    def eval_python(
        cls,
        row: FormatRowSpec,
        ordered_rows: List[FormatRowSpec],
        resolve_fn: Callable[[str], float],
        *,
        row_by_id: Optional[Dict[str, FormatRowSpec]] = None,
        stmt_type: str = "BS",
    ) -> float:
        """Evaluates ``row.formula_expression`` safely via AST (returns 0.0 on ZeroDivisionError)."""
        if not row.formula_expression:
            return 0.0
        tree, sym_to_rid = cls._parse_canonical_ast(row.formula_expression)
        by_id = row_by_id or {r.row_id: r for r in ordered_rows}

        # Check P&L mixed positive-expense vs income convention when expression is purely additive
        all_rids = cls.extract_dependencies(row, ordered_rows)
        has_pl_income = (
            stmt_type == "PL"
            and any(by_id.get(rid) and by_id[rid].account_nature == "Income" for rid in all_rids)
        )

        def _row_val(rid: str, *, apply_pl_exp_flip: bool = False) -> float:
            v = float(resolve_fn(rid) or 0.0)
            if apply_pl_exp_flip and has_pl_income:
                cr = by_id.get(rid)
                if cr and cr.row_kind == "line_item" and cr.account_nature in ("Expense", "Tax") and cr.sign_presentation == "positive":
                    return -v
            return v

        def _eval_node(n: ast.AST) -> float:
            if isinstance(n, ast.Constant):
                return float(n.value)
            if isinstance(n, ast.Name):
                return _row_val(sym_to_rid[n.id], apply_pl_exp_flip=False)
            if isinstance(n, ast.UnaryOp):
                v = _eval_node(n.operand)
                return -v if isinstance(n.op, ast.USub) else v
            if isinstance(n, ast.BinOp):
                lv = _eval_node(n.left)
                rv = _eval_node(n.right)
                if isinstance(n.op, ast.Add):
                    return lv + rv
                if isinstance(n.op, ast.Sub):
                    return lv - rv
                if isinstance(n.op, ast.Mult):
                    return lv * rv
                if isinstance(n.op, ast.Div):
                    return (lv / rv) if abs(rv) > 1e-12 else 0.0
            if isinstance(n, ast.Call) and n.func.id == "SUM":
                total = 0.0
                for arg in n.args:
                    if isinstance(arg, ast.Call) and arg.func.id == "__RANGE__":
                        ra = sym_to_rid[arg.args[0].id]
                        rb = sym_to_rid[arg.args[1].id]
                        for cid in cls._expand_range_ids(ra, rb, ordered_rows):
                            if cid != row.row_id:
                                total += _row_val(cid, apply_pl_exp_flip=True)
                    elif isinstance(arg, ast.Name):
                        total += _row_val(sym_to_rid[arg.id], apply_pl_exp_flip=True)
                    else:
                        total += _eval_node(arg)
                return total
            return 0.0

        return round(_eval_node(tree.body), 2)

    @classmethod
    def to_excel_formula(
        cls,
        row: FormatRowSpec,
        ordered_rows: List[FormatRowSpec],
        rid_to_excel_row: Dict[str, int],
        col_letter: str,
        *,
        row_by_id: Optional[Dict[str, FormatRowSpec]] = None,
        stmt_type: str = "BS",
    ) -> str:
        """Compiles ``row.formula_expression`` into a native Excel formula for ``col_letter``."""
        if not row.formula_expression:
            return "=0.00"
        tree, sym_to_rid = cls._parse_canonical_ast(row.formula_expression)
        by_id = row_by_id or {r.row_id: r for r in ordered_rows}
        all_rids = cls.extract_dependencies(row, ordered_rows)
        has_pl_income = (
            stmt_type == "PL"
            and any(by_id.get(rid) and by_id[rid].account_nature == "Income" for rid in all_rids)
        )

        def _ref_for(rid: str, *, allow_pl_flip: bool = False) -> Tuple[str, int]:
            ex_r = rid_to_excel_row.get(rid)
            if not ex_r or rid == row.row_id:
                return "0", 1
            sgn = 1
            if allow_pl_flip and has_pl_income:
                cr = by_id.get(rid)
                if cr and cr.row_kind == "line_item" and cr.account_nature in ("Expense", "Tax") and cr.sign_presentation == "positive":
                    sgn = -1
            return f"{col_letter}{ex_r}", sgn

        def _compile(n: ast.AST, parent_prec: int = 0) -> str:
            if isinstance(n, ast.Constant):
                val = n.value
                if isinstance(val, float) and val.is_integer():
                    return str(int(val))
                return str(val)
            if isinstance(n, ast.Name):
                ref, _ = _ref_for(sym_to_rid[n.id], allow_pl_flip=False)
                return ref
            if isinstance(n, ast.UnaryOp):
                op_s = "-" if isinstance(n.op, ast.USub) else "+"
                inner = _compile(n.operand, 3)
                out = f"{op_s}{inner}"
                return f"({out})" if parent_prec > 3 else out
            if isinstance(n, ast.BinOp):
                prec = 1 if isinstance(n.op, (ast.Add, ast.Sub)) else 2
                op_map = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
                op_s = op_map[type(n.op)]
                ls = _compile(n.left, prec)
                r_prec = prec + (1 if isinstance(n.op, (ast.Sub, ast.Div)) else 0)
                rs = _compile(n.right, r_prec)
                out = f"{ls}{op_s}{rs}"
                if isinstance(n.op, ast.Div):
                    return f"IFERROR({out},0)"
                return f"({out})" if prec < parent_prec else out
            if isinstance(n, ast.Call) and n.func.id == "SUM":
                sum_parts: List[str] = []
                for arg in n.args:
                    if isinstance(arg, ast.Call) and arg.func.id == "__RANGE__":
                        ra = sym_to_rid[arg.args[0].id]
                        rb = sym_to_rid[arg.args[1].id]
                        cids = [c for c in cls._expand_range_ids(ra, rb, ordered_rows) if c != row.row_id and c in rid_to_excel_row]
                        if not cids:
                            sum_parts.append("0")
                            continue
                        terms = [_ref_for(cid, allow_pl_flip=True) for cid in cids]
                        ex_rows = [rid_to_excel_row[cid] for cid in cids]
                        all_pos = all(s > 0 for _, s in terms)
                        if all_pos and len(ex_rows) > 1 and ex_rows == list(range(ex_rows[0], ex_rows[-1] + 1)):
                            sum_parts.append(f"SUM({col_letter}{ex_rows[0]}:{col_letter}{ex_rows[-1]})")
                        else:
                            expr_t = ""
                            for i_t, (rf, sg) in enumerate(terms):
                                if i_t == 0:
                                    expr_t += rf if sg >= 0 else f"-{rf}"
                                else:
                                    expr_t += f"+{rf}" if sg >= 0 else f"-{rf}"
                            sum_parts.append(expr_t)
                    elif isinstance(arg, ast.Name):
                        rf, sg = _ref_for(sym_to_rid[arg.id], allow_pl_flip=True)
                        sum_parts.append(rf if sg >= 0 else f"-{rf}")
                    else:
                        sum_parts.append(_compile(arg, 0))
                if not sum_parts:
                    return "0"
                if len(sum_parts) == 1:
                    return sum_parts[0]
                # Combine SUM parts cleanly
                combined = sum_parts[0]
                for sp in sum_parts[1:]:
                    combined += sp if sp.startswith("-") else f"+{sp}"
                return f"({combined})" if parent_prec > 1 else combined
            return "0"

        body = _compile(tree.body, 0)
        return f"={body}" if body else "=0.00"
