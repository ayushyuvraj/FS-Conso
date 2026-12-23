"""Cash Flow Statement engine: multi-sheet workbook parsing, cross-sheet arithmetic, and Gemini AI analysis."""

import ast
import csv
import io
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter
import pandas as pd

from fs_conso.config import config
from fs_conso.core.note_ingestor import (
    ALLOWED_EXCEL_FUNCS,
    DANGEROUS_FORMULA_TOKENS,
    MAX_GRID_COLS,
    MAX_GRID_ROWS,
    MAX_UPLOAD_BYTES,
    _looks_like_year_or_header_number,
    _parse_numeric_string,
)
from fs_conso.models.cash_flow import (
    CashFlowAISuggestion,
    CashFlowComparisonMode,
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
    NonTBWorkbook,
    NonTBWorkbookSheet,
)
from fs_conso.models.denomination import (
    DENOMINATION_METADATA,
    get_denomination_factor,
    normalize_denomination,
)
from fs_conso.models.disclosure import DisclosureCell, MergedRange


def _parse_unbounded_cell_ref(ref: str) -> Optional[Tuple[int, int]]:
    """Parses an A1 cell coordinate into 0-indexed (row, col)."""
    m = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", str(ref or "").strip())
    if not m:
        return None
    try:
        col_idx = column_index_from_string(m.group(1).upper()) - 1
        row_idx = int(m.group(2)) - 1
        if col_idx < 0 or row_idx < 0 or row_idx >= MAX_GRID_ROWS or col_idx >= MAX_GRID_COLS:
            return None
        return (row_idx, col_idx)
    except Exception:
        return None


def is_safe_cross_sheet_formula(expr: str) -> bool:
    """Validates an arithmetic/Excel expression (with optional sheet refs) against injection/unsafe functions."""
    if not isinstance(expr, str):
        return False
    s = expr.strip()
    if not s:
        return False
    # Strip quoted sheet names temporarily when scanning function calls
    no_quoted = re.sub(r"'(?:[^']|'')*'", "'SHEET'", s)
    upper = no_quoted.upper()
    for bad in DANGEROUS_FORMULA_TOKENS:
        if re.search(rf"\b{bad}\b", upper):
            return False
    for fn in re.findall(r"([A-Z_][A-Z0-9_]*)\s*\(", upper):
        if fn not in ALLOWED_EXCEL_FUNCS:
            return False
    return True


def _resolve_sheet_name(sheets: Dict[str, List[List[DisclosureCell]]], target: Optional[str]) -> Optional[str]:
    if not sheets:
        return None
    if target is None:
        return next(iter(sheets.keys()))
    if target in sheets:
        return target
    cleaned = target.strip().lower()
    for k in sheets.keys():
        if k.strip().lower() == cleaned:
            return k
    return None


def evaluate_workbook_expression(
    sheets: Dict[str, List[List[DisclosureCell]]],
    expression: Optional[str],
    default_sheet: Optional[str] = None,
) -> Tuple[Optional[float], Optional[str]]:
    """Safely evaluates a cell reference or cross-sheet/intra-sheet arithmetic formula.

    Supports:
    - Bare cell ref ('B12', '$C$4')
    - Arithmetic ('=A1 - B2 - C3', 'A1 * B2', '=(B4+B5)/2')
    - Cross-sheet refs (\"='Sheet 1'!B5 - 'PPE schedule'!C6\", '=Sheet1!A1 + Sheet2!B2')
    - Functions: SUM, AVERAGE, AVG, MIN, MAX, ABS, ROUND, COUNT, COUNTA
    Returns (value, error_message).
    """
    raw = str(expression or "").strip()
    if not raw:
        return None, "No cell reference or formula provided."

    if not is_safe_cross_sheet_formula(raw):
        return None, "Formula contains unsupported or unsafe functions."

    if not sheets:
        return None, "No worksheet data loaded."

    active_sheet = _resolve_sheet_name(sheets, default_sheet)
    if active_sheet is None:
        return None, f"Worksheet '{default_sheet}' not found."

    expr = raw[1:].strip() if raw.startswith("=") else raw
    if not expr:
        return None, "Formula expression is empty."

    cache: Dict[Tuple[str, int, int], float] = {}
    visiting: Set[Tuple[str, int, int]] = set()

    def get_cell_val(sheet_key: str, r_idx: int, c_idx: int) -> Tuple[Optional[float], Optional[str]]:
        resolved_key = _resolve_sheet_name(sheets, sheet_key)
        if resolved_key is None:
            return None, f"Worksheet '{sheet_key}' not found."
        rows = sheets[resolved_key]
        if r_idx < 0 or c_idx < 0 or r_idx >= len(rows) or c_idx >= len(rows[r_idx]):
            return None, f"Cell {get_column_letter(c_idx + 1)}{r_idx + 1} is outside '{resolved_key}'."
        c_key = (resolved_key, r_idx, c_idx)
        if c_key in cache:
            return cache[c_key], None
        if c_key in visiting:
            return 0.0, None  # Circular guard

        cell = rows[r_idx][c_idx]
        if cell.data_type == "number" or (isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool)):
            num = _parse_numeric_string(cell.value)
            val = float(num) if num is not None else 0.0
            cache[c_key] = val
            return val, None

        if isinstance(cell.value, str) and cell.value.strip().startswith("="):
            # Prefer pre-evaluated computed_value if available, else evaluate recursively
            visiting.add(c_key)
            sub_val, sub_err = _eval_expr(cell.value.strip()[1:], resolved_key)
            visiting.discard(c_key)
            if sub_val is None and cell.computed_value is not None:
                sub_val = float(cell.computed_value)
                sub_err = None
            if sub_val is None:
                return None, sub_err or f"Unable to evaluate cell formula in '{resolved_key}'."
            cache[c_key] = sub_val
            return sub_val, None

        if isinstance(cell.value, str):
            num = _parse_numeric_string(cell.value)
            if num is not None:
                cache[c_key] = num
                return num, None

        # Blank or non-numeric cell contributes 0.0 in Excel arithmetic
        cache[c_key] = 0.0
        return 0.0, None

    def expand_range(sheet_key: str, a1_start: str, a1_end: str) -> Tuple[Optional[List[float]], Optional[str]]:
        resolved_key = _resolve_sheet_name(sheets, sheet_key)
        if resolved_key is None:
            return None, f"Worksheet '{sheet_key}' not found."
        p1 = _parse_unbounded_cell_ref(a1_start)
        p2 = _parse_unbounded_cell_ref(a1_end)
        if not p1 or not p2:
            return None, f"Invalid range '{a1_start}:{a1_end}'."
        rows = sheets[resolved_key]
        r1, c1 = min(p1[0], p2[0]), min(p1[1], p2[1])
        r2, c2 = max(p1[0], p2[0]), max(p1[1], p2[1])
        vals: List[float] = []
        for rr in range(r1, min(r2 + 1, len(rows))):
            for cc in range(c1, min(c2 + 1, len(rows[rr]))):
                cell = rows[rr][cc]
                if cell.data_type in ("number", "formula") or _parse_numeric_string(cell.value) is not None:
                    v, err = get_cell_val(resolved_key, rr, cc)
                    if err:
                        return None, err
                    vals.append(v if v is not None else 0.0)
        return vals, None

    def eval_ast(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return eval_ast(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return float(node.value)
            raise ValueError("Unsupported literal")
        if isinstance(node, ast.UnaryOp):
            operand = eval_ast(node.operand)
            if isinstance(node.op, ast.USub):
                return -operand
            if isinstance(node.op, ast.UAdd):
                return +operand
            raise ValueError("Unsupported unary operator")
        if isinstance(node, ast.BinOp):
            left = eval_ast(node.left)
            right = eval_ast(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if abs(right) <= 1e-12:
                    raise ZeroDivisionError("Division by zero in formula.")
                return left / right
            raise ValueError("Unsupported binary operator")
        raise ValueError("Unsupported expression syntax")

    # Token patterns for sheet-qualified references:
    # 1. Quoted sheet range: 'Sheet Name'!A1:B5
    # 2. Unquoted sheet range: Sheet1!A1:B5
    # 3. Quoted sheet single cell: 'Sheet Name'!$A$1
    # 4. Unquoted sheet single cell: Sheet1!$A$1
    range_ref_re = re.compile(
        r"(?:(?:'((?:[^']|'')+)'|([A-Za-z0-9_.\-]+))!)?(\$?[A-Za-z]{1,3}\$?\d{1,5})\s*:\s*(\$?[A-Za-z]{1,3}\$?\d{1,5})"
    )
    single_ref_re = re.compile(
        r"(?:(?:'((?:[^']|'')+)'|([A-Za-z0-9_.\-]+))!)?(\$?[A-Za-z]{1,3}\$?\d{1,5})"
    )
    func_pattern = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(([^()]*)\)")

    def _eval_arithmetic(sub_expr: str, cur_sheet: str) -> Tuple[Optional[float], Optional[str]]:
        err_holder: List[str] = []

        def _repl(m: re.Match) -> str:
            q_sheet, u_sheet, cell_a1 = m.group(1), m.group(2), m.group(3)
            target_sheet = q_sheet.replace("''", "'") if q_sheet else (u_sheet or cur_sheet)
            coords = _parse_unbounded_cell_ref(cell_a1)
            if not coords:
                err_holder.append(f"Invalid cell reference '{cell_a1}'.")
                return "0"
            v, err = get_cell_val(target_sheet, coords[0], coords[1])
            if err:
                err_holder.append(err)
                return "0"
            return f"({v})"

        resolved = single_ref_re.sub(_repl, sub_expr)
        if err_holder:
            return None, err_holder[0]

        return _eval_numeric_ast(resolved, raw)

    def _eval_expr(sub_expr: str, cur_sheet: str) -> Tuple[Optional[float], Optional[str]]:
        working = sub_expr.strip()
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
                rm = range_ref_re.fullmatch(a)
                if rm:
                    q_sheet, u_sheet, a1_s, a1_e = rm.group(1), rm.group(2), rm.group(3), rm.group(4)
                    target_sheet = q_sheet.replace("''", "'") if q_sheet else (u_sheet or cur_sheet)
                    rvals, err = expand_range(target_sheet, a1_s, a1_e)
                    if err:
                        return None, err
                    vals.extend(rvals or [])
                else:
                    sub_v, sub_err = _eval_arithmetic(a, cur_sheet)
                    if sub_err:
                        return None, sub_err
                    if sub_v is not None:
                        vals.append(sub_v)
            res = _apply_allowed_agg_func(fn_name, vals)
            working = working[:m.start()] + f"({res})" + working[m.end():]

        return _eval_arithmetic(working, cur_sheet)

    val, err = _eval_expr(expr, active_sheet)
    if err:
        return None, err
    return (round(val, 4) if val is not None else None), None


def _evaluate_workbook_all_sheets(wb: NonTBWorkbook) -> None:
    """Evaluates formulas inside all sheets of a NonTBWorkbook (supporting cross-sheet Excel formulas)."""
    sheet_rows = {sname: s.rows for sname, s in wb.sheets.items()}
    for sname, sheet in wb.sheets.items():
        for r_idx, row in enumerate(sheet.rows):
            for c_idx, cell in enumerate(row):
                if cell.data_type == "formula" or (isinstance(cell.value, str) and cell.value.strip().startswith("=")):
                    val, _ = evaluate_workbook_expression(sheet_rows, str(cell.value), default_sheet=sname)
                    if val is not None:
                        cell.computed_value = round(val, 2)
                elif cell.data_type == "number":
                    num = _parse_numeric_string(cell.value)
                    cell.computed_value = round(num, 2) if num is not None else None


def parse_non_tb_workbook(file_bytes: bytes, filename: str) -> NonTBWorkbook:
    """Parses all sheets of an Excel (.xlsx, .xlsm, .xls) or CSV file preserving exact A1 coordinates."""
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds 15 MB size limit.")

    safe_name = Path(filename or "upload.xlsx").name
    ext = Path(safe_name).suffix.lower()
    wb_id = f"nontb_{uuid.uuid4().hex[:10]}"
    sheets: Dict[str, NonTBWorkbookSheet] = {}
    sheet_names: List[str] = []

    if ext in (".xlsx", ".xlsm"):
        wb_f = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=False)
        wb_v = None
        try:
            wb_v = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        except Exception:
            wb_v = None

        try:
            for sname in wb_f.sheetnames:
                ws = wb_f[sname]
                ws_val = wb_v[sname] if (wb_v and sname in wb_v.sheetnames) else None

                max_r = min(ws.max_row or 1, MAX_GRID_ROWS)
                max_c = min(ws.max_column or 1, MAX_GRID_COLS)
                actual_max_r, actual_max_c = 0, 0
                for r in range(1, max_r + 1):
                    for c in range(1, max_c + 1):
                        v = ws.cell(r, c).value
                        if v is not None and str(v).strip() != "":
                            actual_max_r = max(actual_max_r, r)
                            actual_max_c = max(actual_max_c, c)

                if actual_max_r == 0 or actual_max_c == 0:
                    # Keep at least a 5x4 blank placeholder for empty sheets so tabs still render
                    actual_max_r, actual_max_c = 5, 4

                grid: List[List[DisclosureCell]] = []
                # Preserve exact 1-based Excel coordinates (start at row 1, col 1!)
                for r in range(1, actual_max_r + 1):
                    row_cells: List[DisclosureCell] = []
                    for c in range(1, actual_max_c + 1):
                        cell = ws.cell(r, c)
                        raw_v = cell.value
                        cached_v = ws_val.cell(r, c).value if ws_val else None

                        is_bold = bool(cell.font and cell.font.bold)
                        has_fill = bool(cell.fill and cell.fill.fill_type and cell.fill.fill_type != "none")
                        align_val = "left"
                        if cell.alignment and cell.alignment.horizontal in ("left", "center", "right"):
                            align_val = cell.alignment.horizontal
                        num_fmt = cell.number_format if (cell.number_format and cell.number_format != "General") else None

                        if raw_v is None or (isinstance(raw_v, str) and raw_v.strip() == ""):
                            row_cells.append(DisclosureCell(
                                value=None,
                                data_type="blank",
                                bold=is_bold,
                                is_header=has_fill and is_bold,
                                align=align_val,
                            ))
                        elif isinstance(raw_v, str) and raw_v.strip().startswith("="):
                            f_str = raw_v.strip()
                            if is_safe_cross_sheet_formula(f_str):
                                comp = _parse_numeric_string(cached_v)
                                row_cells.append(DisclosureCell(
                                    value=f_str,
                                    computed_value=comp,
                                    data_type="formula",
                                    number_format=num_fmt or "#,##0.00",
                                    bold=is_bold,
                                    align="right",
                                ))
                            else:
                                row_cells.append(DisclosureCell(
                                    value=f"'{f_str}",
                                    data_type="text",
                                    bold=is_bold,
                                    align=align_val,
                                ))
                        elif isinstance(raw_v, (int, float)) and not isinstance(raw_v, bool):
                            if _looks_like_year_or_header_number(str(int(raw_v) if raw_v == int(raw_v) else raw_v)) and r <= 3 and is_bold:
                                row_cells.append(DisclosureCell(
                                    value=str(int(raw_v)),
                                    data_type="text",
                                    is_header=True,
                                    bold=True,
                                    align="center",
                                ))
                            else:
                                row_cells.append(DisclosureCell(
                                    value=float(raw_v),
                                    computed_value=float(raw_v),
                                    data_type="number",
                                    number_format=num_fmt or "#,##0.00",
                                    bold=is_bold,
                                    align="right" if align_val == "left" else align_val,
                                ))
                        else:
                            s_val = str(raw_v).strip()
                            num_parsed = None if _looks_like_year_or_header_number(s_val) else _parse_numeric_string(s_val)
                            if num_parsed is not None:
                                row_cells.append(DisclosureCell(
                                    value=num_parsed,
                                    computed_value=num_parsed,
                                    data_type="number",
                                    number_format=num_fmt or "#,##0.00",
                                    bold=is_bold,
                                    align="right",
                                ))
                            else:
                                row_cells.append(DisclosureCell(
                                    value=s_val,
                                    data_type="text",
                                    is_header=has_fill and is_bold,
                                    bold=is_bold,
                                    align=align_val,
                                ))
                    grid.append(row_cells)

                merges: List[MergedRange] = []
                for rng in ws.merged_cells.ranges:
                    sr = max(rng.min_row, 1) - 1
                    sc = max(rng.min_col, 1) - 1
                    er = min(rng.max_row, actual_max_r) - 1
                    ec = min(rng.max_col, actual_max_c) - 1
                    if (er > sr or ec > sc) and sr <= er and sc <= ec:
                        merges.append(MergedRange(start_row=sr, start_col=sc, end_row=er, end_col=ec))

                col_widths: List[int] = []
                for c in range(1, actual_max_c + 1):
                    letter = get_column_letter(c)
                    w = ws.column_dimensions[letter].width
                    px = int(max(95, min(360, (w * 8.5) if w else (220 if c == 1 else 130))))
                    col_widths.append(px)

                sheet_names.append(sname)
                sheets[sname] = NonTBWorkbookSheet(
                    sheet_name=sname,
                    rows=grid,
                    merges=merges,
                    col_widths=col_widths,
                )
        finally:
            wb_f.close()
            if wb_v:
                wb_v.close()

    elif ext == ".xls":
        xl = pd.ExcelFile(io.BytesIO(file_bytes))
        for sname in xl.sheet_names:
            df = xl.parse(sname, header=None).iloc[:MAX_GRID_ROWS, :MAX_GRID_COLS]
            grid = _dataframe_to_untrimmed_cells(df)
            max_c = max((len(r) for r in grid), default=4)
            sheet_names.append(sname)
            sheets[sname] = NonTBWorkbookSheet(
                sheet_name=sname,
                rows=grid,
                merges=[],
                col_widths=[220 if i == 0 else 130 for i in range(max_c)],
            )
    elif ext == ".csv":
        text = file_bytes.decode("utf-8-sig", errors="replace")
        lines = [ln for ln in text.splitlines()][:MAX_GRID_ROWS]
        if not any(ln.strip() for ln in lines):
            raise ValueError("CSV file is empty.")
        sample = "\n".join(lines[:10])
        delimiter = ","
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=[",", ";", "\t", "|"]).delimiter
        except Exception:
            counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
            delimiter = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
        parsed = list(csv.reader(lines, delimiter=delimiter))
        max_c = min(max((len(r) for r in parsed), default=1), MAX_GRID_COLS)
        grid: List[List[DisclosureCell]] = []
        for raw_row in parsed:
            row_cells: List[DisclosureCell] = []
            for c_idx in range(max_c):
                val = raw_row[c_idx].strip() if c_idx < len(raw_row) else ""
                if not val:
                    row_cells.append(DisclosureCell(data_type="blank"))
                elif val.startswith("="):
                    if is_safe_cross_sheet_formula(val):
                        row_cells.append(DisclosureCell(value=val, data_type="formula", align="right", number_format="#,##0.00"))
                    else:
                        row_cells.append(DisclosureCell(value=f"'{val}", data_type="text", align="left"))
                else:
                    num = None if _looks_like_year_or_header_number(val) else _parse_numeric_string(val)
                    if num is not None:
                        row_cells.append(DisclosureCell(value=num, computed_value=num, data_type="number", align="right", number_format="#,##0.00"))
                    else:
                        row_cells.append(DisclosureCell(value=val, data_type="text", align="left"))
            grid.append(row_cells)
        sheet_names = ["Sheet1"]
        sheets["Sheet1"] = NonTBWorkbookSheet(
            sheet_name="Sheet1",
            rows=grid,
            merges=[],
            col_widths=[220 if i == 0 else 130 for i in range(max_c)],
        )
    else:
        raise ValueError(f"Unsupported file format '{ext}'. Supported Non-TB formats: .xlsx, .xlsm, .xls, .csv")

    if not sheet_names:
        raise ValueError("Uploaded workbook contains no worksheets.")

    wb_obj = NonTBWorkbook(
        workbook_id=wb_id,
        filename=safe_name,
        sheet_names=sheet_names,
        sheets=sheets,
    )
    _evaluate_workbook_all_sheets(wb_obj)
    return wb_obj


def _dataframe_to_untrimmed_cells(df: pd.DataFrame) -> List[List[DisclosureCell]]:
    grid: List[List[DisclosureCell]] = []
    for _, row in df.iterrows():
        row_cells: List[DisclosureCell] = []
        for raw_v in row.values:
            if pd.isna(raw_v) or str(raw_v).strip() == "":
                row_cells.append(DisclosureCell(data_type="blank"))
            elif isinstance(raw_v, (int, float)) and not isinstance(raw_v, bool):
                row_cells.append(DisclosureCell(value=float(raw_v), computed_value=float(raw_v), data_type="number", align="right", number_format="#,##0.00"))
            else:
                s_val = str(raw_v).strip()
                num = None if _looks_like_year_or_header_number(s_val) else _parse_numeric_string(s_val)
                if num is not None:
                    row_cells.append(DisclosureCell(value=num, computed_value=num, data_type="number", align="right", number_format="#,##0.00"))
                else:
                    row_cells.append(DisclosureCell(value=s_val, data_type="text", align="left"))
        grid.append(row_cells)
    return grid or [[DisclosureCell(data_type="blank")]]


def _build_workbook_digest_for_ai(workbook: NonTBWorkbook) -> str:
    """Creates a compact cell-coordinate digest of workbook sheets for Gemini Non-TB reasoning."""
    parts: List[str] = []
    for sname in workbook.sheet_names[:8]:
        sheet = workbook.sheets.get(sname)
        if not sheet:
            continue
        lines: List[str] = [f"### SHEET: {sname}"]
        non_empty_rows = 0
        for r_idx, row in enumerate(sheet.rows[:55]):
            cells_repr: List[str] = []
            for c_idx, cell in enumerate(row[:14]):
                if cell.data_type == "blank" or cell.value in (None, ""):
                    continue
                coord = f"{get_column_letter(c_idx + 1)}{r_idx + 1}"
                if cell.data_type == "formula" and cell.computed_value is not None:
                    cells_repr.append(f"{coord}={cell.computed_value} (fx:{cell.value})")
                else:
                    cells_repr.append(f"{coord}={repr(cell.value)}")
            if cells_repr:
                lines.append(" | ".join(cells_repr))
                non_empty_rows += 1
            if non_empty_rows >= 40:
                break
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def analyze_non_tb_with_gemini(
    workbook: NonTBWorkbook,
    line_title: str = "",
    section: str = "CFO",
    default_denomination: str = "units",
) -> Tuple[CashFlowAISuggestion, Dict[str, int], float]:
    """Uses Gemini AI to analyze an uploaded Non-TB Excel workbook and pre-populate Sheet, Cell/Formula, and Denomination."""
    t0 = time.perf_counter()
    clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
    if not clean_key:
        config.reload_environment()
        clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")

    first_sheet = workbook.sheet_names[0] if workbook.sheet_names else "Sheet1"
    norm_default_denom = normalize_denomination(default_denomination)

    if not clean_key:
        return (
            CashFlowAISuggestion(
                sheet_name=first_sheet,
                cell_formula="",
                denomination=norm_default_denom,
                reasoning="Gemini AI key not configured — please select Sheet, Cell/Formula, and Denomination manually.",
                confidence=0.0,
                ai_available=False,
            ),
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            0.0,
        )

    try:
        from google import genai
        from google.genai import types
    except Exception as exc:
        return (
            CashFlowAISuggestion(
                sheet_name=first_sheet,
                cell_formula="",
                denomination=norm_default_denom,
                reasoning=f"Google GenAI SDK unavailable ({exc}) — please select Sheet, Cell/Formula, and Denomination manually.",
                confidence=0.0,
                ai_available=False,
            ),
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            0.0,
        )

    digest = _build_workbook_digest_for_ai(workbook)
    allowed_denoms = ", ".join(DENOMINATION_METADATA.keys())
    target_line = line_title.strip() or "Cash Flow Line Item"
    section_label = {
        "CFO": "Cash Flow from Operating Activities",
        "CFI": "Cash Flow from Investing Activities",
        "CFF": "Cash Flow from Financing Activities",
    }.get(section, "Cash Flow Statement")

    prompt = f"""You are an expert Chartered Accountant analyzing a supplementary Non-TB Excel workbook to populate a Cash Flow Statement line item.

Target Cash Flow Section: {section_label}
Target Cash Flow Line Item: "{target_line}"
Uploaded Workbook Filename: "{workbook.filename}"
Available Worksheets: {json.dumps(workbook.sheet_names)}
Allowed Denomination Keys: {allowed_denoms} (default if no unit indicator found: "{norm_default_denom}")

Workbook Content (with exact A1 cell coordinates):
{digest}

TASK:
1. Identify the most relevant worksheet (`sheet_name`) from Available Worksheets.
2. Identify the exact cell coordinate (e.g. "B14") OR arithmetic formula (e.g. "C14-B14" or "='PPE schedule'!B5") that produces the cash flow value for "{target_line}".
3. Detect the unit scale/denomination stated in the sheet headers or notes (e.g. "Rs. in Lakhs" -> "lakh", "in Millions" -> "million", "in Crores" -> "crore", "in '000" -> "thousand", else "{norm_default_denom}").
4. Provide a concise 1-sentence reasoning and a confidence score from 0.0 to 1.0.

Return strictly valid JSON (no markdown fences):
{{
  "sheet_name": "<exact sheet name>",
  "cell_formula": "<cell ref or arithmetic expression>",
  "denomination": "<one of allowed denomination keys>",
  "reasoning": "<concise 1-sentence justification>",
  "confidence": 0.92
}}
"""

    model_name = config.gemini_model or "gemini-2.5-flash"
    try:
        client = genai.Client(api_key=clean_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=[prompt],
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        usage = getattr(resp, "usage_metadata", None)
        token_usage = {
            "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
            "completion_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
            "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
        }

        raw_text = (getattr(resp, "text", None) or "").strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
        parsed = json.loads(raw_text)

        sheet_grids = {s: sh.rows for s, sh in workbook.sheets.items()}
        suggested_sheet = _resolve_sheet_name(sheet_grids, parsed.get("sheet_name")) or first_sheet
        raw_formula = str(parsed.get("cell_formula") or "").strip()
        if raw_formula:
            _, ferr = evaluate_workbook_expression(sheet_grids, raw_formula, default_sheet=suggested_sheet)
            if ferr:
                raw_formula = ""

        suggested_denom = normalize_denomination(parsed.get("denomination") or norm_default_denom)
        conf = float(parsed.get("confidence") or 0.0)
        conf = max(0.0, min(1.0, conf))

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return (
            CashFlowAISuggestion(
                sheet_name=suggested_sheet,
                cell_formula=raw_formula,
                denomination=suggested_denom,
                reasoning=str(parsed.get("reasoning") or "Analyzed workbook structure via Gemini AI."),
                confidence=conf,
                ai_available=True,
                model_used=model_name,
            ),
            token_usage,
            elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return (
            CashFlowAISuggestion(
                sheet_name=first_sheet,
                cell_formula="",
                denomination=norm_default_denom,
                reasoning=f"AI analysis unavailable ({str(exc)[:120]}) — please select Sheet, Cell/Formula, and Denomination manually.",
                confidence=0.0,
                ai_available=False,
                model_used=model_name,
            ),
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            elapsed_ms,
        )


def _eval_numeric_ast_node(node: ast.AST) -> float:
    """Safely evaluates an AST restricted to numeric constants and arithmetic (+, -, *, /, unary +/-)."""
    if isinstance(node, ast.Expression):
        return _eval_numeric_ast_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        raise ValueError("Unsupported literal")
    if isinstance(node, ast.UnaryOp):
        operand = _eval_numeric_ast_node(node.operand)
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return +operand
        raise ValueError("Unsupported unary operator")
    if isinstance(node, ast.BinOp):
        left = _eval_numeric_ast_node(node.left)
        right = _eval_numeric_ast_node(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if abs(right) <= 1e-12:
                raise ZeroDivisionError("Division by zero in formula.")
            return left / right
        raise ValueError("Unsupported binary operator")
    raise ValueError("Unsupported expression syntax")


def _eval_numeric_ast(resolved_expr: str, raw_for_err: str = "") -> Tuple[Optional[float], Optional[str]]:
    """Parses and evaluates a pure arithmetic string after all cell/line references are substituted."""
    if not re.match(r"^[0-9eE\.\+\-\*\/\(\)\s]+$", resolved_expr):
        return None, f"Invalid arithmetic syntax near '{raw_for_err or resolved_expr}'."
    try:
        tree = ast.parse(resolved_expr, mode="eval")
        return float(_eval_numeric_ast_node(tree)), None
    except ZeroDivisionError as exc:
        return None, str(exc)
    except Exception:
        return None, f"Could not parse formula '{raw_for_err or resolved_expr}'."


def _apply_allowed_agg_func(fn_name: str, vals: List[float]) -> float:
    """Evaluates whitelisted Excel scalar/aggregation functions cleanly."""
    if fn_name == "SUM":
        return sum(vals)
    if fn_name in ("AVERAGE", "AVG"):
        return (sum(vals) / len(vals)) if vals else 0.0
    if fn_name == "MIN":
        return min(vals) if vals else 0.0
    if fn_name == "MAX":
        return max(vals) if vals else 0.0
    if fn_name in ("COUNT", "COUNTA"):
        return float(len(vals))
    if fn_name == "ABS":
        return abs(vals[0]) if vals else 0.0
    if fn_name == "ROUND":
        if len(vals) >= 2:
            return round(vals[0], int(vals[1]))
        return round(vals[0], 2) if vals else 0.0
    return 0.0


def _lookup_statement_value(statement_data: Optional[Dict[str, Any]], tag: Optional[str]) -> Optional[float]:
    if not statement_data or not tag:
        return None
    target = str(tag).strip()
    target_lower = target.lower()
    rows = statement_data.get("rows") or []

    def _extract_val(row: Dict[str, Any]) -> Optional[float]:
        vals = row.get("values") or {}
        if "consolidated_net" in vals:
            return float(vals["consolidated_net"])
        if "Consolidated Net" in vals:
            return float(vals["Consolidated Net"])
        return None

    for row in rows:
        if row.get("tag") == target:
            v = _extract_val(row)
            if v is not None:
                return v
    for row in rows:
        rtag = str(row.get("tag") or "").strip().lower()
        rcan_tag = str(row.get("canonical_tag") or "").strip().lower()
        rpat_role = str(row.get("pat_role") or "").strip().lower()
        rcoa_tag = str(row.get("coa_tag") or "").strip().lower()
        rcoa_code = f"coa_{str(row.get('coa_code') or '').strip().lower()}" if row.get("coa_code") else ""
        if target_lower and target_lower in (rtag, rcan_tag, rpat_role, rcoa_tag, rcoa_code):
            v = _extract_val(row)
            if v is not None:
                return v
    norm_target = re.sub(r"\s+", " ", target_lower)
    for row in rows:
        rtitle = re.sub(r"\s+", " ", str(row.get("title") or "").strip().lower())
        if rtitle and rtitle == norm_target and (not row.get("is_header") or row.get("is_total")):
            v = _extract_val(row)
            if v is not None:
                return v
    return None


_PERIOD_TOKEN_RE = re.compile(
    r"\b(CUR|PREV)\s*\[\s*(BS|PL)\s*:\s*([^\]]+?)\s*\]",
    re.IGNORECASE,
)


def is_safe_period_formula(expr: str) -> bool:
    """Validates a cross-period arithmetic formula against formula injection and dangerous calls."""
    if not isinstance(expr, str) or not expr.strip():
        return False
    stripped_refs = _PERIOD_TOKEN_RE.sub("0", expr.strip())
    upper = stripped_refs.upper()
    for bad in DANGEROUS_FORMULA_TOKENS:
        if bad in upper:
            return False
    return True


def evaluate_cross_period_formula(
    expr: str,
    cur_bs: Optional[Dict[str, Any]],
    cur_pl: Optional[Dict[str, Any]],
    prev_bs: Optional[Dict[str, Any]],
    prev_pl: Optional[Dict[str, Any]],
) -> Tuple[Optional[float], Optional[str]]:
    """Evaluates cross-period formulas like `=(CUR[BS:TRADE_REC] - PREV[BS:TRADE_REC]) + CUR[PL:PAT]` in base units."""
    raw = str(expr or "").strip()
    if not raw:
        return None, "Empty formula."
    if not is_safe_period_formula(raw):
        return None, "Formula contains unsupported or restricted tokens."

    working = raw[1:].strip() if raw.startswith("=") else raw
    if not working:
        return None, "Empty formula."

    # Guard against unclosed/malformed CUR[...] or PREV[...] tokens
    err_holder: List[str] = []

    def _subst_tokens(sub: str) -> Tuple[Optional[float], Optional[str]]:
        def _repl(m: re.Match) -> str:
            scope = m.group(1).upper()
            stmt_kind = m.group(2).upper()
            tag = m.group(3).strip().strip("'\"")
            if scope == "PREV":
                target_stmt = prev_bs if stmt_kind == "BS" else prev_pl
                if target_stmt is None:
                    err_holder.append("Select a Prior Baseline Run to resolve PREV[...] references.")
                    return "0"
                val = _lookup_statement_value(target_stmt, tag)
                if val is None:
                    err_holder.append(f"Prior {stmt_kind} line '{tag}' not found in baseline run.")
                    return "0"
                return f"({val})"
            else:
                target_stmt = cur_bs if stmt_kind == "BS" else cur_pl
                if target_stmt is None:
                    err_holder.append("Current run financial statements not yet computed.")
                    return "0"
                val = _lookup_statement_value(target_stmt, tag)
                if val is None:
                    err_holder.append(f"Current {stmt_kind} line '{tag}' not found.")
                    return "0"
                return f"({val})"

        err_holder.clear()
        resolved = _PERIOD_TOKEN_RE.sub(_repl, sub)
        if err_holder:
            return None, err_holder[0]
        return _eval_numeric_ast(resolved, raw)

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
            v, err = _subst_tokens(a)
            if err or v is None:
                return None, err or "Invalid function argument."
            vals.append(v)
        res = _apply_allowed_agg_func(fn_name, vals)
        working = working[:m.start()] + f"({res})" + working[m.end():]

    val, err = _subst_tokens(working)
    if err or val is None:
        return None, err or "Could not evaluate period formula."
    return round(val, 2), None


def _resolve_leaf_source(
    source_type: str,
    statement_tag: Optional[str],
    non_tb_workbook_id: Optional[str],
    non_tb_sheet: Optional[str],
    schedule_tag: Optional[str],
    cell_formula: Optional[str],
    source_denomination: Optional[str],
    manual_amount: Optional[float],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    workbooks: Dict[str, NonTBWorkbook],
    note_grids: Dict[str, List[List[DisclosureCell]]],
    run_denomination: str,
    period_comparison: CashFlowComparisonMode = "CURRENT",
    period_formula: Optional[str] = None,
    prev_bs_data: Optional[Dict[str, Any]] = None,
    prev_pl_data: Optional[Dict[str, Any]] = None,
    prev_cash_flow_state: Optional[CashFlowStatementState] = None,
) -> Tuple[Optional[float], float, Optional[float], Optional[float], Optional[str]]:
    """Resolves a single Cash Flow leaf source into (raw_amount, resolved_base, prior_base, current_base, error)."""
    run_denom = normalize_denomination(run_denomination)
    run_factor = get_denomination_factor(run_denom)
    mode = (period_comparison or "CURRENT").upper()
    is_preview = bs_data is None and pl_data is None

    if source_type == "PRIOR_CLOSING_CASH":
        if is_preview:
            return None, 0.0, None, None, None
        if prev_cash_flow_state is None and prev_bs_data is None:
            return None, 0.0, None, None, "Select a Prior Baseline Run to pull Closing Cash."
        if prev_cash_flow_state is not None and (prev_cash_flow_state.initialized or prev_cash_flow_state.items):
            p_close = round(float(prev_cash_flow_state.closing_cash or 0.0), 2)
            return p_close, p_close, p_close, None, None
        p_bs_cash = _lookup_statement_value(prev_bs_data, "CASH")
        if p_bs_cash is None:
            return None, 0.0, None, None, "Prior run has no Closing Cash or Cash Balance (Note 8)."
        p_val = round(float(p_bs_cash), 2)
        return p_val, p_val, p_val, None, None

    if source_type == "PERIOD_FORMULA":
        if is_preview:
            return None, 0.0, None, None, None
        if not (period_formula or "").strip():
            return None, 0.0, None, None, None
        val, err = evaluate_cross_period_formula(
            period_formula, bs_data, pl_data, prev_bs_data, prev_pl_data
        )
        if err or val is None:
            return None, 0.0, None, None, err
        return val, round(val, 2), None, None, None

    if source_type in ("BS", "PL"):
        if not statement_tag:
            return None, 0.0, None, None, None
        if is_preview:
            return None, 0.0, None, None, None
        cur_stmt = bs_data if source_type == "BS" else pl_data
        prev_stmt = prev_bs_data if source_type == "BS" else prev_pl_data
        stmt_lbl = "Balance Sheet" if source_type == "BS" else "P&L"

        cur_val: Optional[float] = None
        if mode != "PRIOR_ONLY":
            cur_val = _lookup_statement_value(cur_stmt, statement_tag)
            if cur_val is None:
                return None, 0.0, None, None, f"{stmt_lbl} line '{statement_tag}' not found."
            cur_val = round(cur_val, 2)

        if mode == "CURRENT":
            return cur_val, round(cur_val or 0.0, 2), None, cur_val, None

        if prev_stmt is None:
            return None, 0.0, None, cur_val, "Select a Prior Baseline Run for period comparison."
        prev_val = _lookup_statement_value(prev_stmt, statement_tag)
        if prev_val is None:
            return None, 0.0, None, cur_val, f"Prior {stmt_lbl} line '{statement_tag}' not found in baseline run."
        prev_val = round(prev_val, 2)

        if mode == "PRIOR_ONLY":
            return prev_val, prev_val, prev_val, cur_val, None
        if mode == "CURRENT_MINUS_PRIOR":
            delta = round((cur_val or 0.0) - prev_val, 2)
            return delta, delta, prev_val, cur_val, None
        if mode == "PRIOR_MINUS_CURRENT":
            delta = round(prev_val - (cur_val or 0.0), 2)
            return delta, delta, prev_val, cur_val, None

    if source_type == "NON_TB":
        if not non_tb_workbook_id:
            return None, 0.0, None, None, None
        wb = workbooks.get(non_tb_workbook_id)
        if not wb:
            return None, 0.0, None, None, "Uploaded Non-TB workbook not found."
        if not (cell_formula or "").strip():
            return None, 0.0, None, None, None
        sheet_grids = {s: sh.rows for s, sh in wb.sheets.items()}
        raw_val, err = evaluate_workbook_expression(sheet_grids, cell_formula, default_sheet=non_tb_sheet)
        if err or raw_val is None:
            return None, 0.0, None, None, err or "Unable to evaluate cell expression."
        src_factor = get_denomination_factor(source_denomination or run_denom)
        base_val = round(raw_val * src_factor, 2)
        return round(raw_val, 4), base_val, None, base_val, None

    if source_type == "SCHEDULE":
        if not schedule_tag:
            return None, 0.0, None, None, None
        rows = note_grids.get(schedule_tag)
        if not rows:
            return None, 0.0, None, None, "No saved grid available for this Schedule."
        if not (cell_formula or "").strip():
            return None, 0.0, None, None, None
        raw_val, err = evaluate_workbook_expression({schedule_tag: rows}, cell_formula, default_sheet=schedule_tag)
        if err or raw_val is None:
            return None, 0.0, None, None, err or "Unable to evaluate schedule formula."
        src_factor = get_denomination_factor(source_denomination or run_denom)
        base_val = round(raw_val * src_factor, 2)
        return round(raw_val, 4), base_val, None, base_val, None

    # MANUAL fallback (input is interpreted in the active Run Denomination)
    raw_m = float(manual_amount or 0.0)
    base_m = round(raw_m * run_factor, 2)
    return raw_m, base_m, None, base_m, None


def compute_cash_flow_statement(
    cf_state: CashFlowStatementState,
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    workbooks: Dict[str, NonTBWorkbook],
    note_grids: Dict[str, List[List[DisclosureCell]]],
    run_denomination: str = "units",
    prev_bs_data: Optional[Dict[str, Any]] = None,
    prev_pl_data: Optional[Dict[str, Any]] = None,
    prev_cash_flow_state: Optional[CashFlowStatementState] = None,
) -> CashFlowStatementState:
    """Enforces 2-layer Parent/Child hierarchy, resolves current & prior-period sources, and calculates section & closing totals."""
    items = [item.model_copy(deep=True) for item in cf_state.items]

    # Identify valid Parent IDs per section (2-layer invariant)
    parent_ids_by_id: Dict[str, CashFlowLineItem] = {it.id: it for it in items if not it.parent_id}
    children_by_parent: Dict[str, List[CashFlowLineItem]] = {pid: [] for pid in parent_ids_by_id}

    for it in items:
        if it.parent_id:
            if it.parent_id in parent_ids_by_id:
                it.section = parent_ids_by_id[it.parent_id].section
                it.has_children = False
                children_by_parent[it.parent_id].append(it)
            else:
                it.parent_id = None
                parent_ids_by_id[it.id] = it
                children_by_parent[it.id] = []

    # 1. Resolve all leaf rows (children and childless parents)
    uses_period_feature = bool(cf_state.prior_run_id)
    for it in items:
        if (it.period_comparison or "CURRENT") != "CURRENT" or it.source_type in ("PERIOD_FORMULA", "PRIOR_CLOSING_CASH"):
            uses_period_feature = True
        is_parent_with_kids = (it.parent_id is None) and len(children_by_parent.get(it.id, [])) > 0
        if is_parent_with_kids:
            it.has_children = True
            it.resolution_error = None
            continue
        it.has_children = False
        raw_val, base_val, p_val, c_val, err = _resolve_leaf_source(
            source_type=it.source_type,
            statement_tag=it.statement_tag,
            non_tb_workbook_id=it.non_tb_workbook_id,
            non_tb_sheet=it.non_tb_sheet,
            schedule_tag=it.schedule_tag,
            cell_formula=it.cell_formula,
            source_denomination=it.source_denomination,
            manual_amount=it.manual_amount,
            bs_data=bs_data,
            pl_data=pl_data,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=run_denomination,
            period_comparison=it.period_comparison,
            period_formula=it.period_formula,
            prev_bs_data=prev_bs_data,
            prev_pl_data=prev_pl_data,
            prev_cash_flow_state=prev_cash_flow_state,
        )
        it.raw_extracted_amount = raw_val
        it.resolved_amount = base_val
        it.prior_amount = p_val
        it.current_amount = c_val
        it.resolution_error = err

    # 2. Sum Children into Parents (including prior & current reference amounts)
    for pid, parent in parent_ids_by_id.items():
        kids = children_by_parent.get(pid, [])
        if kids:
            parent.has_children = True
            parent.resolved_amount = round(sum(k.resolved_amount for k in kids), 2)
            parent.raw_extracted_amount = parent.resolved_amount
            p_kids = [k.prior_amount for k in kids if k.prior_amount is not None]
            c_kids = [k.current_amount for k in kids if k.current_amount is not None]
            parent.prior_amount = round(sum(p_kids), 2) if p_kids else None
            parent.current_amount = round(sum(c_kids), 2) if c_kids else None

    # 3. Section totals (sum top-level Parents in each section)
    sec_totals: Dict[str, float] = {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    prior_sec_totals: Dict[str, float] = {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    cur_sec_totals: Dict[str, float] = {"CFO": 0.0, "CFI": 0.0, "CFF": 0.0}
    for it in items:
        if it.parent_id is None and it.section in sec_totals:
            sec_totals[it.section] = round(sec_totals[it.section] + it.resolved_amount, 2)
            if it.prior_amount is not None:
                prior_sec_totals[it.section] = round(prior_sec_totals[it.section] + it.prior_amount, 2)
            if it.current_amount is not None:
                cur_sec_totals[it.section] = round(cur_sec_totals[it.section] + it.current_amount, 2)

    net_cf = round(sec_totals["CFO"] + sec_totals["CFI"] + sec_totals["CFF"], 2)
    prior_net_cf = round(prior_sec_totals["CFO"] + prior_sec_totals["CFI"] + prior_sec_totals["CFF"], 2)
    cur_net_cf = round(cur_sec_totals["CFO"] + cur_sec_totals["CFI"] + cur_sec_totals["CFF"], 2)

    # 4. Opening Cash (supports either 2-layer Parent/Child OPENING lines OR direct single opening_cash row)
    op = cf_state.opening_cash.model_copy(deep=True)
    opening_parents = [it for it in items if it.parent_id is None and it.section == "OPENING"]
    if opening_parents:
        if (op.period_comparison or "CURRENT") != "CURRENT" or op.source_type in ("PERIOD_FORMULA", "PRIOR_CLOSING_CASH"):
            uses_period_feature = True
        op.resolved_amount = round(sum(p.resolved_amount for p in opening_parents), 2)
        op.raw_extracted_amount = op.resolved_amount
        p_open_vals = [p.prior_amount for p in opening_parents if p.prior_amount is not None]
        c_open_vals = [p.current_amount for p in opening_parents if p.current_amount is not None]
        op.prior_amount = round(sum(p_open_vals), 2) if p_open_vals else None
        op.current_amount = round(sum(c_open_vals), 2) if c_open_vals else None
        op.resolution_error = None
    else:
        if (op.period_comparison or "CURRENT") != "CURRENT" or op.source_type in ("PERIOD_FORMULA", "PRIOR_CLOSING_CASH"):
            uses_period_feature = True
        op_raw, op_base, op_p, op_c, op_err = _resolve_leaf_source(
            source_type=op.source_type,
            statement_tag=op.statement_tag,
            non_tb_workbook_id=op.non_tb_workbook_id,
            non_tb_sheet=op.non_tb_sheet,
            schedule_tag=op.schedule_tag,
            cell_formula=op.cell_formula,
            source_denomination=op.source_denomination,
            manual_amount=op.manual_amount,
            bs_data=bs_data,
            pl_data=pl_data,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=run_denomination,
            period_comparison=op.period_comparison,
            period_formula=op.period_formula,
            prev_bs_data=prev_bs_data,
            prev_pl_data=prev_pl_data,
            prev_cash_flow_state=prev_cash_flow_state,
        )
        op.raw_extracted_amount = op_raw
        op.resolved_amount = op_base
        op.prior_amount = op_p
        op.current_amount = op_c
        op.resolution_error = op_err

    closing_cash = round(net_cf + op.resolved_amount, 2)
    prior_closing_cash = round(prior_net_cf + (op.prior_amount or 0.0), 2)
    cur_closing_cash = round(cur_net_cf + (op.current_amount or 0.0), 2)
    bs_cash = round(_lookup_statement_value(bs_data, "CASH") or 0.0, 2)
    variance = round(closing_cash - bs_cash, 2)

    return CashFlowStatementState(
        items=items,
        opening_cash=op,
        section_totals=sec_totals,
        net_cash_flow=net_cf,
        closing_cash=closing_cash,
        bs_cash_balance=bs_cash,
        cash_variance=variance,
        prior_run_id=cf_state.prior_run_id,
        prior_run_name=cf_state.prior_run_name,
        prior_run_period=cf_state.prior_run_period,
        prior_run_locked=cf_state.prior_run_locked,
        has_period_comparison=uses_period_feature,
        prior_section_totals=prior_sec_totals,
        prior_net_cash_flow=prior_net_cf,
        prior_closing_cash=prior_closing_cash,
        current_section_totals=cur_sec_totals,
        current_net_cash_flow=cur_net_cf,
        current_closing_cash=cur_closing_cash,
        initialized=cf_state.initialized,
        loaded_from_template=cf_state.loaded_from_template,
        updated_at=cf_state.updated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
