"""Deterministic OOXML Formula Evaluator & Cached-Value Hydrator.

Evaluates Excel formulas across all worksheets in a generated .xlsx workbook
and injects cached <v> values alongside <f> formulas inside the OOXML XML
without altering any formula strings, styles, images, or hyperlinks.
"""

from __future__ import annotations

import ast
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

_CELL_COORD_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d{1,7})$")


def _col_to_idx(col_str: str) -> int:
    return column_index_from_string(col_str.upper())


def _parse_coord(coord: str) -> Optional[Tuple[int, int]]:
    m = _CELL_COORD_RE.match(coord.strip())
    if not m:
        return None
    return int(m.group(2)), _col_to_idx(m.group(1))


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return float(val) if isinstance(val, bool) else None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    s = str(val).strip().replace(",", "")
    if not s:
        return None
    try:
        v = float(s)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def _matches_criteria(cell_val: Any, criteria: Any) -> bool:
    """Evaluates Excel SUMIF / SUMIFS criteria against a cell value."""
    if criteria is None:
        return cell_val is None or cell_val == ""

    crit_str = str(criteria)
    # Operator prefix checks
    for op in ("<>", ">=", "<=", ">", "<", "="):
        if crit_str.startswith(op):
            rhs_str = crit_str[len(op):].strip()
            rhs_num = _to_float(rhs_str)
            lhs_num = _to_float(cell_val)
            if rhs_num is not None and lhs_num is not None:
                if op == "<>":
                    return abs(lhs_num - rhs_num) > 1e-9
                if op == "=":
                    return abs(lhs_num - rhs_num) <= 1e-9
                if op == ">":
                    return lhs_num > rhs_num
                if op == ">=":
                    return lhs_num >= rhs_num
                if op == "<":
                    return lhs_num < rhs_num
                if op == "<=":
                    return lhs_num <= rhs_num
            lhs_s = str(cell_val if cell_val is not None else "").strip().lower()
            rhs_s = rhs_str.lower()
            if op == "<>":
                return lhs_s != rhs_s
            if op == "=":
                return lhs_s == rhs_s
            return False

    # Wildcards (* and ?)
    if "*" in crit_str or "?" in crit_str:
        lhs_s = str(cell_val if cell_val is not None else "")
        regex_parts = []
        for ch in crit_str:
            if ch == "*":
                regex_parts.append(".*")
            elif ch == "?":
                regex_parts.append(".")
            else:
                regex_parts.append(re.escape(ch))
        pattern = "^" + "".join(regex_parts) + "$"
        return bool(re.match(pattern, lhs_s, flags=re.IGNORECASE | re.DOTALL))

    # Numeric equality if both parse cleanly as numbers
    c_num = _to_float(criteria)
    v_num = _to_float(cell_val)
    if c_num is not None and v_num is not None:
        return abs(c_num - v_num) <= 1e-9

    lhs_s = str(cell_val if cell_val is not None else "").strip().lower()
    rhs_s = crit_str.strip().lower()
    return lhs_s == rhs_s


class _WorkbookFormulaEvaluator:
    """Dependency-aware evaluator for cross-sheet Excel formulas."""

    def __init__(self, wb: openpyxl.Workbook):
        self.wb = wb
        self.sheets: Dict[str, openpyxl.worksheet.worksheet.Worksheet] = {
            name: wb[name] for name in wb.sheetnames
        }
        self.sheet_lower_map: Dict[str, str] = {name.lower(): name for name in wb.sheetnames}
        self.raw_values: Dict[str, Dict[Tuple[int, int], Any]] = {}
        self.formulas: Dict[str, Dict[Tuple[int, int], str]] = {}
        self.max_row: Dict[str, int] = {}
        self.max_col: Dict[str, int] = {}
        self.cache: Dict[Tuple[str, int, int], Any] = {}
        self.visiting: Set[Tuple[str, int, int]] = set()
        self._col_cache: Dict[Tuple[str, int, int, int], List[Any]] = {}

        for sname, ws in self.sheets.items():
            raw_map: Dict[Tuple[int, int], Any] = {}
            f_map: Dict[Tuple[int, int], str] = {}
            mr = ws.max_row or 1
            mc = ws.max_column or 1
            for r_idx, row_vals in enumerate(ws.iter_rows(min_row=1, max_row=mr, min_col=1, max_col=mc, values_only=True), start=1):
                for c_idx, v in enumerate(row_vals, start=1):
                    if isinstance(v, str) and v.startswith("="):
                        f_map[(r_idx, c_idx)] = v
                    elif v is not None:
                        raw_map[(r_idx, c_idx)] = v
            self.raw_values[sname] = raw_map
            self.formulas[sname] = f_map
            self.max_row[sname] = mr
            self.max_col[sname] = mc

    def _resolve_sheet(self, raw_name: Optional[str], default_sheet: str) -> str:
        if not raw_name:
            return default_sheet
        cleaned = raw_name.strip()
        if cleaned.startswith("'") and cleaned.endswith("'") and len(cleaned) >= 2:
            cleaned = cleaned[1:-1].replace("''", "'")
        if cleaned in self.sheets:
            return cleaned
        return self.sheet_lower_map.get(cleaned.lower(), "__MISSING_SHEET__")

    def get_cell(self, sheet: str, row: int, col: int) -> Any:
        key = (sheet, row, col)
        if key in self.cache:
            return self.cache[key]
        if key in self.visiting:
            return 0.0
        f_map = self.formulas.get(sheet, {})
        if (row, col) not in f_map:
            return self.raw_values.get(sheet, {}).get((row, col))

        self.visiting.add(key)
        try:
            expr = f_map[(row, col)]
            val = self.evaluate_formula(expr, sheet)
        except Exception:
            val = None
        finally:
            self.visiting.discard(key)
        self.cache[key] = val
        return val

    def _parse_range_Bounds(self, ref_str: str, current_sheet: str) -> Tuple[str, int, int, int, int]:
        """Parses 'Sheet!A1:B10' or '$A:$A' or 'C4:C10' into (sheet, r1, c1, r2, c2)."""
        s = ref_str.strip()
        sheet = current_sheet
        if "!" in s:
            sh_part, ref_part = s.split("!", 1)
            sheet = self._resolve_sheet(sh_part, current_sheet)
        else:
            ref_part = s

        ref_part = ref_part.strip()
        mr = max(1, self.max_row.get(sheet, 1))
        mc = max(1, self.max_col.get(sheet, 1))

        if ":" in ref_part:
            left, right = [p.strip().replace("$", "") for p in ref_part.split(":", 1)]
            # Whole column range like A:A or C:E
            if left.isalpha() and right.isalpha():
                c1 = _col_to_idx(left)
                c2 = _col_to_idx(right)
                return sheet, 1, min(c1, c2), mr, max(c1, c2)
            # Whole row range like 4:10
            if left.isdigit() and right.isdigit():
                r1 = int(left)
                r2 = int(right)
                return sheet, min(r1, r2), 1, max(r1, r2), mc
            p1 = _parse_coord(left)
            p2 = _parse_coord(right)
            if p1 and p2:
                return sheet, min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1])
        p = _parse_coord(ref_part.replace("$", ""))
        if p:
            return sheet, p[0], p[1], p[0], p[1]
        raise ValueError(f"Unrecognized range: {ref_str}")

    def _get_col_slice(self, sheet: str, r1: int, r2: int, col: int) -> List[Any]:
        key = (sheet, r1, r2, col)
        if key in self._col_cache:
            return self._col_cache[key]
        vals = [self.get_cell(sheet, r, col) for r in range(r1, r2 + 1)]
        # Only cache if nothing in this slice is currently mid-evaluation
        if not any((sheet, r, col) in self.visiting for r in range(r1, r2 + 1)):
            self._col_cache[key] = vals
        return vals

    def _iter_range_values(self, ref_str: str, current_sheet: str) -> List[Any]:
        sheet, r1, c1, r2, c2 = self._parse_range_Bounds(ref_str, current_sheet)
        out: List[Any] = []
        for c in range(c1, c2 + 1):
            out.extend(self._get_col_slice(sheet, r1, r2, c))
        return out

    @staticmethod
    def _split_args(arg_str: str) -> List[str]:
        args: List[str] = []
        buf: List[str] = []
        depth = 0
        in_dquote = False
        in_squote = False
        i = 0
        while i < len(arg_str):
            ch = arg_str[i]
            if ch == '"' and not in_squote:
                in_dquote = not in_dquote
                buf.append(ch)
            elif ch == "'" and not in_dquote:
                in_squote = not in_squote
                buf.append(ch)
            elif not in_dquote and not in_squote:
                if ch == "(":
                    depth += 1
                    buf.append(ch)
                elif ch == ")":
                    depth = max(0, depth - 1)
                    buf.append(ch)
                elif ch == "," and depth == 0:
                    args.append("".join(buf).strip())
                    buf = []
                    i += 1
                    continue
                else:
                    buf.append(ch)
            else:
                buf.append(ch)
            i += 1
        tail = "".join(buf).strip()
        if tail or args:
            args.append(tail)
        return args

    @staticmethod
    def _find_matching_paren(expr: str, open_idx: int) -> int:
        depth = 0
        in_dquote = False
        in_squote = False
        for i in range(open_idx, len(expr)):
            ch = expr[i]
            if ch == '"' and not in_squote:
                in_dquote = not in_dquote
            elif ch == "'" and not in_dquote:
                in_squote = not in_squote
            elif not in_dquote and not in_squote:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        return i
        return -1

    @staticmethod
    def _is_pure_range_arg(arg: str) -> bool:
        if ":" not in arg:
            return False
        unquoted = re.sub(r"'(?:[^']|'')*'", "", arg)
        return not any(op in unquoted for op in ("+", "-", "*", "/", "(", '"'))

    def _eval_function(self, func_name: str, args_raw: List[str], current_sheet: str) -> Any:
        fn = func_name.upper()

        if fn == "SUM":
            total = 0.0
            for arg in args_raw:
                if not arg:
                    continue
                if self._is_pure_range_arg(arg):
                    for v in self._iter_range_values(arg, current_sheet):
                        fv = _to_float(v)
                        if fv is not None:
                            total += fv
                else:
                    val = self.evaluate_expr(arg, current_sheet)
                    fv = _to_float(val)
                    if fv is not None:
                        total += fv
            return total

        if fn in ("AVERAGE", "MIN", "MAX", "COUNT", "COUNTA"):
            vals: List[Any] = []
            for arg in args_raw:
                if not arg:
                    continue
                if self._is_pure_range_arg(arg):
                    vals.extend(self._iter_range_values(arg, current_sheet))
                else:
                    vals.append(self.evaluate_expr(arg, current_sheet))
            nums = [fv for fv in (_to_float(v) for v in vals) if fv is not None]
            if fn == "AVERAGE":
                return (sum(nums) / len(nums)) if nums else 0.0
            if fn == "MIN":
                return min(nums) if nums else 0.0
            if fn == "MAX":
                return max(nums) if nums else 0.0
            if fn == "COUNT":
                return len(nums)
            return sum(1 for v in vals if v not in (None, ""))

        if fn == "ABS":
            v = _to_float(self.evaluate_expr(args_raw[0], current_sheet)) if args_raw else 0.0
            return abs(v or 0.0)

        if fn == "ROUND":
            v = _to_float(self.evaluate_expr(args_raw[0], current_sheet)) or 0.0
            digits = int(_to_float(self.evaluate_expr(args_raw[1], current_sheet)) or 0) if len(args_raw) > 1 else 0
            return round(v, digits)

        if fn == "IF":
            if len(args_raw) < 2:
                return 0.0
            cond = self._eval_condition(args_raw[0], current_sheet)
            if cond:
                return self.evaluate_expr(args_raw[1], current_sheet)
            return self.evaluate_expr(args_raw[2], current_sheet) if len(args_raw) > 2 else False

        if fn == "IFERROR":
            if not args_raw:
                return 0.0
            try:
                v = self.evaluate_expr(args_raw[0], current_sheet)
                if v is None or (isinstance(v, str) and v.startswith("#")):
                    return self.evaluate_expr(args_raw[1], current_sheet) if len(args_raw) > 1 else 0.0
                return v
            except Exception:
                return self.evaluate_expr(args_raw[1], current_sheet) if len(args_raw) > 1 else 0.0

        if fn == "SUMIF":
            if len(args_raw) < 2:
                return 0.0
            crit_range = self._parse_range_Bounds(args_raw[0], current_sheet)
            crit_val = self.evaluate_expr(args_raw[1], current_sheet)
            sum_range = self._parse_range_Bounds(args_raw[2], current_sheet) if len(args_raw) > 2 else crit_range
            c_sh, cr1, cc1, cr2, cc2 = crit_range
            s_sh, sr1, sc1, _, _ = sum_range
            total = 0.0
            for dc in range(cc2 - cc1 + 1):
                c_vec = self._get_col_slice(c_sh, cr1, cr2, cc1 + dc)
                s_vec = self._get_col_slice(s_sh, sr1, sr1 + (cr2 - cr1), sc1 + dc)
                for cv, sv_raw in zip(c_vec, s_vec):
                    if _matches_criteria(cv, crit_val):
                        sv = _to_float(sv_raw)
                        if sv is not None:
                            total += sv
            return total

        if fn == "SUMIFS":
            if len(args_raw) < 3:
                return 0.0
            sum_sh, sr1, sc1, sr2, sc2 = self._parse_range_Bounds(args_raw[0], current_sheet)
            pairs = []
            for i in range(1, len(args_raw) - 1, 2):
                c_bounds = self._parse_range_Bounds(args_raw[i], current_sheet)
                c_val = self.evaluate_expr(args_raw[i + 1], current_sheet)
                pairs.append((c_bounds, c_val))
            total = 0.0
            nrows = sr2 - sr1 + 1
            for dc in range(sc2 - sc1 + 1):
                s_vec = self._get_col_slice(sum_sh, sr1, sr2, sc1 + dc)
                c_vecs = [
                    (self._get_col_slice(c_sh, cr1, cr1 + nrows - 1, cc1 + dc), c_val)
                    for (c_sh, cr1, cc1, _, _), c_val in pairs
                ]
                for dr in range(nrows):
                    matched = True
                    for c_vec, c_val in c_vecs:
                        if not _matches_criteria(c_vec[dr], c_val):
                            matched = False
                            break
                    if matched:
                        sv = _to_float(s_vec[dr])
                        if sv is not None:
                            total += sv
            return total

        if fn == "MATCH":
            if len(args_raw) < 2:
                return None
            lookup_val = self.evaluate_expr(args_raw[0], current_sheet)
            sh, r1, c1, r2, c2 = self._parse_range_Bounds(args_raw[1], current_sheet)
            mt_v = _to_float(self.evaluate_expr(args_raw[2], current_sheet)) if len(args_raw) > 2 else None
            match_type = int(mt_v) if mt_v is not None else 1
            items: List[Any] = []
            if r2 - r1 >= c2 - c1:
                items = self._get_col_slice(sh, r1, r2, c1)
            else:
                for c in range(c1, c2 + 1):
                    items.append(self.get_cell(sh, r1, c))
            if match_type == 0:
                for idx, item in enumerate(items, start=1):
                    if _matches_criteria(item, lookup_val):
                        return idx
                return None
            return None

        if fn == "INDEX":
            if len(args_raw) < 2:
                return None
            sh, r1, c1, r2, c2 = self._parse_range_Bounds(args_raw[0], current_sheet)
            if sh == "__MISSING_SHEET__":
                return None
            row_v = _to_float(self.evaluate_expr(args_raw[1], current_sheet))
            if row_v is None:
                return None
            row_idx = int(row_v)
            col_idx = int(_to_float(self.evaluate_expr(args_raw[2], current_sheet)) or 1) if len(args_raw) > 2 else 1
            if row_idx <= 0 or col_idx <= 0:
                return None
            if r1 == r2 and len(args_raw) == 2:
                return self.get_cell(sh, r1, c1 + row_idx - 1)
            return self.get_cell(sh, r1 + row_idx - 1, c1 + col_idx - 1)

        if fn == "TEXT":
            if len(args_raw) < 2:
                return ""
            val = self.evaluate_expr(args_raw[0], current_sheet)
            fmt = str(self.evaluate_expr(args_raw[1], current_sheet) or "")
            fv = _to_float(val)
            if fv is None:
                return "" if val is None else str(val)
            if "%" in fmt:
                m_dec = re.search(r"\.(0+)", fmt)
                decs = len(m_dec.group(1)) if m_dec else 0
                return f"{fv * 100:,.{decs}f}%"
            m_dec = re.search(r"\.(0+)", fmt)
            decs = len(m_dec.group(1)) if m_dec else 0
            use_comma = "," in fmt
            return f"{fv:,.{decs}f}" if use_comma else f"{fv:.{decs}f}"

        return 0.0

    def _eval_condition(self, expr: str, current_sheet: str) -> bool:
        for op in (">=", "<=", "<>", "=", ">", "<"):
            # Split outside quotes and parens
            parts = self._split_top_level_op(expr, op)
            if parts is not None:
                lhs = self.evaluate_expr(parts[0], current_sheet)
                rhs = self.evaluate_expr(parts[1], current_sheet)
                ln, rn = _to_float(lhs), _to_float(rhs)
                if ln is not None and rn is not None:
                    if op == "=": return abs(ln - rn) <= 1e-9
                    if op == "<>": return abs(ln - rn) > 1e-9
                    if op == ">": return ln > rn
                    if op == ">=": return ln >= rn
                    if op == "<": return ln < rn
                    if op == "<=": return ln <= rn
                ls = str(lhs if lhs is not None else "").strip().lower()
                rs = str(rhs if rhs is not None else "").strip().lower()
                if op == "=": return ls == rs
                if op == "<>": return ls != rs
                return False
        val = self.evaluate_expr(expr, current_sheet)
        if isinstance(val, bool):
            return val
        nv = _to_float(val)
        return bool(nv) if nv is not None else bool(val)

    @staticmethod
    def _split_top_level_op(expr: str, op: str) -> Optional[Tuple[str, str]]:
        depth = 0
        in_dq = False
        in_sq = False
        i = 0
        while i <= len(expr) - len(op):
            ch = expr[i]
            if ch == '"' and not in_sq:
                in_dq = not in_dq
            elif ch == "'" and not in_dq:
                in_sq = not in_sq
            elif not in_dq and not in_sq:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth = max(0, depth - 1)
                elif depth == 0 and expr[i:i + len(op)] == op:
                    return expr[:i].strip(), expr[i + len(op):].strip()
            i += 1
        return None

    def evaluate_formula(self, formula: str, current_sheet: str) -> Any:
        body = formula[1:].strip() if formula.startswith("=") else formula.strip()
        if not body:
            return None
        return self.evaluate_expr(body, current_sheet)

    def evaluate_expr(self, expr: str, current_sheet: str) -> Any:
        s = expr.strip()
        if not s:
            return 0.0

        # Pure string literal
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"' and self._is_single_quoted_literal(s):
            return s[1:-1].replace('""', '"')

        # Pure number literal
        num_lit = _to_float(s)
        if num_lit is not None and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
            return num_lit

        # Replace function calls iteratively from outermost left-to-right (outside quotes)
        rebuilt: List[str] = []
        i = 0
        in_dq = False
        in_sq = False
        while i < len(s):
            ch = s[i]
            if ch == '"' and not in_sq:
                in_dq = not in_dq
                rebuilt.append(ch)
                i += 1
                continue
            if ch == "'" and not in_dq:
                in_sq = not in_sq
                rebuilt.append(ch)
                i += 1
                continue
            if not in_dq and not in_sq and (ch.isalpha() or ch == "_"):
                # Check if followed by identifier + '(' (not preceded by '!')
                m_fn = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", s[i:])
                prev_ch = s[i - 1] if i > 0 else ""
                if m_fn and prev_ch not in ("!", "."):
                    fn_name = m_fn.group(1)
                    open_paren_idx = i + m_fn.end() - 1
                    close_idx = self._find_matching_paren(s, open_paren_idx)
                    if close_idx != -1:
                        inner = s[open_paren_idx + 1:close_idx]
                        args_raw = self._split_args(inner)
                        res = self._eval_function(fn_name, args_raw, current_sheet)
                        if isinstance(res, str):
                            escaped_res = res.replace('"', '""')
                            rebuilt.append(f'"{escaped_res}"')
                        elif isinstance(res, bool):
                            rebuilt.append("1" if res else "0")
                        elif res is None:
                            rebuilt.append("0")
                        else:
                            rebuilt.append(repr(float(res)))
                        i = close_idx + 1
                        continue
            rebuilt.append(ch)
            i += 1

        expr_no_funcs = "".join(rebuilt).strip()
        if len(expr_no_funcs) >= 2 and expr_no_funcs[0] == '"' and expr_no_funcs[-1] == '"' and self._is_single_quoted_literal(expr_no_funcs):
            return expr_no_funcs[1:-1].replace('""', '"')

        # Substitute cell references (cross-sheet and local) outside double quotes (skipping scientific literals like 1e5)
        token_re = re.compile(
            r"""("(?:""|[^"])*")|((?:'(?:[^']|'')+'|[A-Za-z0-9_.-]+)\s*!\s*\$?[A-Za-z]{1,3}\$?\d{1,7}\b)|((?<![A-Za-z0-9_$.])\$?[A-Za-z]{1,3}\$?\d{1,7}\b)"""
        )

        def _repl_token(m: re.Match) -> str:
            if m.group(1) is not None:
                return m.group(1)
            if m.group(2) is not None:
                ref = m.group(2)
                sh_part, coord_part = ref.split("!", 1)
                sh_name = self._resolve_sheet(sh_part, current_sheet)
                parsed = _parse_coord(coord_part)
                if not parsed:
                    return "0"
                val = self.get_cell(sh_name, parsed[0], parsed[1])
            else:
                coord_part = m.group(3)
                parsed = _parse_coord(coord_part)
                if not parsed:
                    return m.group(0)
                val = self.get_cell(current_sheet, parsed[0], parsed[1])

            if val is None:
                return "0"
            if isinstance(val, bool):
                return "1" if val else "0"
            fv = _to_float(val)
            if fv is not None:
                return f"({repr(fv)})" if fv < 0 else repr(fv)
            escaped_val = str(val).replace('"', '""')
            return f'"{escaped_val}"'

        resolved_expr = token_re.sub(_repl_token, expr_no_funcs).strip()
        if len(resolved_expr) >= 2 and resolved_expr[0] == '"' and resolved_expr[-1] == '"' and self._is_single_quoted_literal(resolved_expr):
            return resolved_expr[1:-1].replace('""', '"')

        # Handle Excel string concatenation (&) outside double quotes
        concat_parts = self._split_top_level_amp(resolved_expr)
        if len(concat_parts) > 1:
            pieces: List[str] = []
            for part in concat_parts:
                ps = part.strip()
                if not ps:
                    continue
                if len(ps) >= 2 and ps[0] == '"' and ps[-1] == '"' and self._is_single_quoted_literal(ps):
                    pieces.append(ps[1:-1].replace('""', '"'))
                else:
                    try:
                        sub_val = self.evaluate_expr(ps, current_sheet)
                        pieces.append("" if sub_val is None else str(sub_val))
                    except Exception:
                        pieces.append(ps)
            return "".join(pieces)

        # Pure numeric arithmetic evaluation via Python AST
        py_expr = resolved_expr.replace("^", "**")
        tree = ast.parse(py_expr, mode="eval")
        return self._eval_ast_node(tree.body)

    @staticmethod
    def _is_single_quoted_literal(s: str) -> bool:
        if len(s) < 2 or s[0] != '"' or s[-1] != '"':
            return False
        i = 1
        while i < len(s) - 1:
            if s[i] == '"':
                if i + 1 < len(s) - 1 and s[i + 1] == '"':
                    i += 2
                    continue
                return False
            i += 1
        return True

    @staticmethod
    def _split_top_level_amp(expr: str) -> List[str]:
        parts: List[str] = []
        buf: List[str] = []
        in_dq = False
        i = 0
        while i < len(expr):
            ch = expr[i]
            if ch == '"':
                if in_dq and i + 1 < len(expr) and expr[i + 1] == '"':
                    buf.append('""')
                    i += 2
                    continue
                in_dq = not in_dq
                buf.append(ch)
            elif ch == "&" and not in_dq:
                parts.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
            i += 1
        parts.append("".join(buf))
        return parts

    @classmethod
    def _eval_ast_node(cls, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            v = _to_float(cls._eval_ast_node(node.operand)) or 0.0
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError("Unsupported unary op")
        if isinstance(node, ast.BinOp):
            left = _to_float(cls._eval_ast_node(node.left)) or 0.0
            right = _to_float(cls._eval_ast_node(node.right)) or 0.0
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return (left / right) if abs(right) > 1e-12 else 0.0
            if isinstance(node.op, ast.Pow):
                return left ** right
            raise ValueError("Unsupported binop")
        raise ValueError(f"Unsupported AST node: {type(node).__name__}")


def _resolve_sheet_xml_paths(zf: zipfile.ZipFile) -> Dict[str, str]:
    """Maps workbook sheet names -> zip entry paths (e.g. 'xl/worksheets/sheet1.xml')."""
    wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
    rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))

    rid_to_target: Dict[str, str] = {}
    for rel in rels_xml.findall(f"{{{PKG_REL_NS}}}Relationship"):
        rid = rel.attrib.get("Id")
        tgt = rel.attrib.get("Target", "")
        if rid and tgt:
            norm = tgt.lstrip("/")
            if not norm.startswith("xl/"):
                norm = f"xl/{norm}"
            rid_to_target[rid] = norm

    sheet_map: Dict[str, str] = {}
    for sh in wb_xml.findall(f".//{{{MAIN_NS}}}sheet"):
        name = sh.attrib.get("name")
        rid = sh.attrib.get(f"{{{REL_NS}}}id")
        if name and rid and rid in rid_to_target:
            sheet_map[name] = rid_to_target[rid]
    return sheet_map


def _register_xml_namespaces(xml_bytes: bytes) -> None:
    ET.register_namespace("", MAIN_NS)
    ET.register_namespace("r", REL_NS)
    for m in re.finditer(rb'xmlns:([A-Za-z0-9_]+)="([^"]+)"', xml_bytes[:4096]):
        prefix = m.group(1).decode("utf-8", errors="ignore")
        uri = m.group(2).decode("utf-8", errors="ignore")
        if prefix and uri:
            ET.register_namespace(prefix, uri)


def hydrate_workbook_cached_values(xlsx_path: Path) -> Path:
    """Evaluates all formulas in an .xlsx workbook and injects cached <v> values into OOXML XML."""
    wb = openpyxl.load_workbook(xlsx_path, data_only=False)
    try:
        evaluator = _WorkbookFormulaEvaluator(wb)
        computed_by_sheet: Dict[str, Dict[str, Any]] = {}
        for sname in wb.sheetnames:
            f_map = evaluator.formulas.get(sname, {})
            if not f_map:
                continue
            sheet_vals: Dict[str, Any] = {}
            for (r, c) in f_map:
                coord = f"{get_column_letter(c)}{r}"
                val = evaluator.get_cell(sname, r, c)
                if val is not None:
                    sheet_vals[coord] = val
            if sheet_vals:
                computed_by_sheet[sname] = sheet_vals
    finally:
        wb.close()

    fd, tmp_name = tempfile.mkstemp(suffix=".xlsx", dir=str(xlsx_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(xlsx_path, "r") as zin:
            sheet_xml_map = _resolve_sheet_xml_paths(zin)
            target_to_vals = {
                sheet_xml_map[sname]: vals
                for sname, vals in computed_by_sheet.items()
                if sname in sheet_xml_map
            }

            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "xl/workbook.xml":
                        _register_xml_namespaces(data)
                        root = ET.fromstring(data)
                        calc_pr = root.find(f"{{{MAIN_NS}}}calcPr")
                        if calc_pr is None:
                            calc_pr = ET.SubElement(root, f"{{{MAIN_NS}}}calcPr")
                        calc_pr.attrib["calcMode"] = "auto"
                        calc_pr.attrib["fullCalcOnLoad"] = "1"
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    elif item.filename in target_to_vals:
                        vals_map = target_to_vals[item.filename]
                        _register_xml_namespaces(data)
                        root = ET.fromstring(data)
                        for c_el in root.findall(f".//{{{MAIN_NS}}}c"):
                            coord = c_el.attrib.get("r")
                            if not coord or coord not in vals_map:
                                continue
                            f_el = c_el.find(f"{{{MAIN_NS}}}f")
                            if f_el is None:
                                continue
                            val = vals_map[coord]
                            v_el = c_el.find(f"{{{MAIN_NS}}}v")
                            if v_el is None:
                                v_el = ET.SubElement(c_el, f"{{{MAIN_NS}}}v")
                            if isinstance(val, bool):
                                c_el.attrib["t"] = "b"
                                v_el.text = "1" if val else "0"
                            elif isinstance(val, (int, float)):
                                if "t" in c_el.attrib:
                                    del c_el.attrib["t"]
                                if isinstance(val, float):
                                    val_out = 0.0 if abs(val) < 1e-11 else round(val, 6)
                                    v_el.text = repr(val_out)
                                else:
                                    v_el.text = str(val)
                            else:
                                c_el.attrib["t"] = "str"
                                v_el.text = str(val)
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    zout.writestr(item, data)
        os.replace(str(tmp_path), str(xlsx_path))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return xlsx_path
