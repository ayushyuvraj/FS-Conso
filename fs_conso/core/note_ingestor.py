"""Hybrid Note Disclosure Ingestion Router & Safe Spreadsheet Formula Engine.

Routes uploaded schedules intelligently:
- Excel (.xlsx, .xls) & CSV (.csv): Deterministic extraction (preserving merges, formulas, number formats, styles).
- Digital PDF (.pdf): Deterministic table extraction via pdfplumber when clean tabular structure exists.
- Scanned / Complex PDF (.pdf) & Images/Photos (.png, .jpg, .jpeg, .webp): Gemini Multimodal Vision reconstruction.

Includes a sandboxed Excel formula evaluator (no eval()) and 'format_only' stripping for prior-year reports.
"""

import ast
import csv
import io
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter
import pandas as pd
from PIL import Image

from fs_conso.config import config
from fs_conso.core.disclosure_manager import strip_numeric_data_cells
from fs_conso.models.disclosure import DisclosureCell, MergedRange

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB hard cap for safety
MAX_GRID_ROWS = 250
MAX_GRID_COLS = 35

ALLOWED_EXCEL_FUNCS = {"SUM", "AVERAGE", "AVG", "MIN", "MAX", "ABS", "ROUND", "COUNT", "COUNTA"}
DANGEROUS_FORMULA_TOKENS = (
    "CMD", "EXEC", "SYSTEM", "SHELL", "HYPERLINK", "WEBSERVICE",
    "IMPORTXML", "IMPORTHTML", "IMPORTRANGE", "IMPORTDATA", "CALL", "REGISTER"
)


def is_safe_formula(expr: str) -> bool:
    """Validates that an Excel formula string contains only safe arithmetic/accounting functions."""
    if not isinstance(expr, str):
        return False
    s = expr.strip()
    if not s.startswith("="):
        return False
    upper = s.upper()
    for bad in DANGEROUS_FORMULA_TOKENS:
        if re.search(rf"\b{bad}\b", upper):
            return False
    # Check function names used (IDENTIFIER followed by '(')
    for fn in re.findall(r"([A-Z_][A-Z0-9_]*)\s*\(", upper):
        if fn not in ALLOWED_EXCEL_FUNCS:
            return False
    return True


def parse_cell_ref(ref: str) -> Optional[Tuple[int, int]]:
    """Parses A1-style reference (e.g. 'B4' or '$C$12') to 0-indexed (row, col)."""
    m = re.match(r"^\$?([A-Za-z]{1,3})\$?(\d{1,5})$", ref.strip())
    if not m:
        return None
    col_str, row_str = m.group(1).upper(), m.group(2)
    try:
        col_idx = column_index_from_string(col_str) - 1
        row_idx = int(row_str) - 1
        if col_idx < 0 or row_idx < 0 or row_idx >= MAX_GRID_ROWS or col_idx >= MAX_GRID_COLS:
            return None
        return (row_idx, col_idx)
    except Exception:
        return None


def to_cell_ref(row_idx: int, col_idx: int) -> str:
    """Converts 0-indexed (row, col) to A1-style reference."""
    return f"{get_column_letter(col_idx + 1)}{row_idx + 1}"


def _parse_numeric_string(raw: Any) -> Optional[float]:
    """Parses common accounting numbers ('1,23,456.78', '(1,200.00)', '₹ 500') to float."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s in ("-", "—", "–", "nil", "NIL", "Nil", "N/A", "n/a"):
        return None
    if s.startswith("="):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    s = re.sub(r"[₹$€£¥,\s]", "", s)
    if s.endswith("-"):
        neg = True
        s = s[:-1].strip()
    if not re.match(r"^[+-]?\d+(\.\d+)?$", s):
        return None
    try:
        val = float(s)
        return -val if neg else val
    except ValueError:
        return None


def _looks_like_year_or_header_number(raw_str: str) -> bool:
    s = raw_str.strip()
    if re.match(r"^(19|20)\d{2}$", s):
        return True
    return False


def evaluate_grid_formulas(rows: List[List[DisclosureCell]]) -> List[List[DisclosureCell]]:
    """Safely evaluates Excel formulas (=SUM, =AVERAGE, =B4+C4-D4, etc.) across a 2D DisclosureCell grid."""
    num_rows = len(rows)
    if num_rows == 0:
        return rows
    num_cols = max((len(r) for r in rows), default=0)

    # Normalize rectangular row lengths
    for r in rows:
        while len(r) < num_cols:
            r.append(DisclosureCell())

    cache: Dict[Tuple[int, int], Optional[float]] = {}
    visiting: Set[Tuple[int, int]] = set()

    def get_val(r_idx: int, c_idx: int) -> float:
        if r_idx < 0 or c_idx < 0 or r_idx >= num_rows or c_idx >= num_cols:
            return 0.0
        key = (r_idx, c_idx)
        if key in cache:
            return cache[key] if cache[key] is not None else 0.0
        if key in visiting:
            return 0.0  # Circular ref guard
        cell = rows[r_idx][c_idx]
        if cell.data_type == "number" or (isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool)):
            num = _parse_numeric_string(cell.value)
            val = num if num is not None else 0.0
            cell.computed_value = round(val, 4)
            cache[key] = val
            return val
        if isinstance(cell.value, str) and cell.value.strip().startswith("="):
            visiting.add(key)
            val = eval_formula_str(cell.value.strip())
            visiting.discard(key)
            cell.computed_value = round(val, 4) if val is not None else None
            cache[key] = val
            return val if val is not None else 0.0
        if isinstance(cell.value, str):
            num = _parse_numeric_string(cell.value)
            if num is not None:
                cache[key] = num
                return num
        cache[key] = 0.0
        return 0.0

    def expand_range(a1_start: str, a1_end: str) -> List[float]:
        p1 = parse_cell_ref(a1_start)
        p2 = parse_cell_ref(a1_end)
        if not p1 or not p2:
            return []
        r1, c1 = min(p1[0], p2[0]), min(p1[1], p2[1])
        r2, c2 = max(p1[0], p2[0]), max(p1[1], p2[1])
        vals: List[float] = []
        for rr in range(r1, r2 + 1):
            for cc in range(c1, c2 + 1):
                cell = rows[rr][cc]
                if cell.data_type in ("number", "formula") or _parse_numeric_string(cell.value) is not None:
                    vals.append(get_val(rr, cc))
        return vals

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
            raise ValueError("Unsupported unary op")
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
                return left / right if abs(right) > 1e-12 else 0.0
            raise ValueError("Unsupported binary op")
        raise ValueError("Unsupported AST node")

    def eval_formula_str(formula: str) -> Optional[float]:
        if not is_safe_formula(formula):
            return None
        expr = formula[1:].strip()

        # Recursively resolve innermost functions like SUM(A1:A5) or ABS(B2)
        func_pattern = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(([^()]*)\)")
        max_iters = 30
        for _ in range(max_iters):
            m = func_pattern.search(expr)
            if not m:
                break
            fn_name = m.group(1).upper()
            args_raw = m.group(2)
            vals: List[float] = []
            for arg in args_raw.split(","):
                a = arg.strip()
                if not a:
                    continue
                if ":" in a:
                    parts = a.split(":", 1)
                    vals.extend(expand_range(parts[0], parts[1]))
                else:
                    ref = parse_cell_ref(a)
                    if ref:
                        vals.append(get_val(ref[0], ref[1]))
                    else:
                        sub_val = eval_arithmetic(a)
                        if sub_val is not None:
                            vals.append(sub_val)
            res = 0.0
            if fn_name == "SUM":
                res = sum(vals)
            elif fn_name in ("AVERAGE", "AVG"):
                res = (sum(vals) / len(vals)) if vals else 0.0
            elif fn_name == "MIN":
                res = min(vals) if vals else 0.0
            elif fn_name == "MAX":
                res = max(vals) if vals else 0.0
            elif fn_name in ("COUNT", "COUNTA"):
                res = float(len(vals))
            elif fn_name == "ABS":
                res = abs(vals[0]) if vals else 0.0
            elif fn_name == "ROUND":
                if len(vals) >= 2:
                    res = round(vals[0], int(vals[1]))
                elif vals:
                    res = round(vals[0], 2)
            expr = expr[:m.start()] + f"({res})" + expr[m.end():]

        return eval_arithmetic(expr)

    def eval_arithmetic(expr: str) -> Optional[float]:
        # Replace remaining cell refs with their numeric values
        def _repl(match: re.Match) -> str:
            ref = parse_cell_ref(match.group(0))
            if ref:
                return str(get_val(ref[0], ref[1]))
            return match.group(0)

        resolved = re.sub(r"\$?[A-Za-z]{1,3}\$?\d{1,5}", _repl, expr)
        # Only allow numbers, operators, whitespace, parentheses, decimal points
        if not re.match(r"^[0-9eE\.\+\-\*\/\(\)\s]+$", resolved):
            return None
        try:
            tree = ast.parse(resolved, mode="eval")
            return float(eval_ast(tree))
        except Exception:
            return None

    for r_idx in range(num_rows):
        for c_idx in range(num_cols):
            cell = rows[r_idx][c_idx]
            if cell.data_type == "formula" or (isinstance(cell.value, str) and cell.value.strip().startswith("=")):
                val = get_val(r_idx, c_idx)
                cell.data_type = "formula"
                cell.computed_value = round(val, 2)
            elif cell.data_type == "number":
                num = _parse_numeric_string(cell.value)
                cell.computed_value = round(num, 2) if num is not None else None

    return rows


def _infer_total_cell_ref(rows: List[List[DisclosureCell]]) -> Optional[str]:
    """Heuristically locates the primary closing/total numeric cell for BS/P&L reconciliation."""
    if not rows:
        return None
    # Scan from bottom up for a row mentioning total / closing / net carrying / balance
    total_keywords = ("total", "net carrying", "closing", "balance as at", "grand total", "net block")
    for r_idx in range(len(rows) - 1, -1, -1):
        row = rows[r_idx]
        row_text = " ".join(str(c.value or "").lower() for c in row[:3])
        if any(kw in row_text for kw in total_keywords):
            # Pick right-most numeric/formula cell in that row
            for c_idx in range(len(row) - 1, -1, -1):
                c = row[c_idx]
                if c.data_type in ("formula", "number") and c.computed_value is not None:
                    return to_cell_ref(r_idx, c_idx)
    # Fallback: bottom-right most numeric/formula cell
    for r_idx in range(len(rows) - 1, -1, -1):
        for c_idx in range(len(rows[r_idx]) - 1, -1, -1):
            c = rows[r_idx][c_idx]
            if c.data_type in ("formula", "number") and c.computed_value is not None:
                return to_cell_ref(r_idx, c_idx)
    return None


def _mark_headers_and_totals(rows: List[List[DisclosureCell]]) -> None:
    """Marks header rows and total rows cleanly when not explicitly styled."""
    if not rows:
        return
    # Top rows before first body row containing numeric amounts (excluding 4-digit years)
    header_done = False
    for r_idx, row in enumerate(rows):
        has_body_number = any(
            (c.data_type == "number" or c.data_type == "formula")
            and not _looks_like_year_or_header_number(str(c.value or ""))
            for c in row[1:]
        )
        if not header_done and not has_body_number and r_idx < 5:
            for c in row:
                if c.value not in (None, ""):
                    c.is_header = True
                    c.bold = True
        else:
            header_done = True

        row_label = " ".join(str(c.value or "").lower() for c in row[:2])
        if any(kw in row_label for kw in ("total", "net carrying", "closing balance", "grand total")):
            for c in row:
                c.is_total = True
                c.bold = True


def assess_deterministic_grid_quality(
    rows: List[List[DisclosureCell]],
    format_only: bool = False,
) -> Tuple[bool, List[str]]:
    """Evaluates whether a deterministically extracted PDF grid is structurally sound or requires AI Vision reroute."""
    reasons: List[str] = []
    if not rows or len(rows) < 3:
        reasons.append(f"Insufficient table rows extracted deterministically ({len(rows) if rows else 0} < 3).")
        return False, reasons

    col_counts = [len(r) for r in rows]
    max_cols = max(col_counts, default=0)
    if max_cols < 2:
        reasons.append(f"Collapsed column layout ({max_cols} column detected).")
    elif max_cols > 28:
        reasons.append(f"Excessive fragmented columns detected ({max_cols} > 28).")

    non_empty = 0
    total_cells = 0
    fused_numeric_cells = 0
    numeric_cells = 0

    fused_num_re = re.compile(
        r"(?:\(?[+-]?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)?|\(?[+-]?\d+\.\d{2}\)?)\s+"
        r"(?:\(?[+-]?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)?|\(?[+-]?\d+\.\d{2}\)?)"
    )

    for r_idx, row in enumerate(rows):
        total_cells += len(row)
        for cell in row:
            val_str = "" if cell.value is None else str(cell.value).strip()
            if val_str and cell.data_type != "blank":
                non_empty += 1
            if cell.data_type == "number":
                numeric_cells += 1
            elif val_str and r_idx >= 1 and fused_num_re.search(val_str):
                fused_numeric_cells += 1

    if total_cells == 0 or (non_empty / total_cells) < 0.25:
        reasons.append("Sparse or fragmented table density (< 25% populated cells).")
    if fused_numeric_cells > 0:
        reasons.append(f"Detected {fused_numeric_cells} cell(s) with multiple numbers fused into one column.")
    if not format_only and numeric_cells < 1:
        reasons.append("No numeric schedule values parsed in keep-numbers mode (likely unseparated text blocks).")

    return (len(reasons) == 0), reasons


class NoteIngestor:
    """Hybrid Deterministic + Gemini Multimodal Note Disclosure Ingestor."""

    @classmethod
    def ingest_file(
        cls,
        file_bytes: bytes,
        filename: str,
        note_number: str = "",
        line_item_title: str = "",
        sheet_name: Optional[str] = None,
        mode: str = "keep_numbers",  # "keep_numbers" | "format_only"
        enable_quality_gate: bool = False,
        force_ai_agent: bool = False,
    ) -> Dict[str, Any]:
        """Ingests Excel, CSV, PDF, or Image/Photo into a structured Note Disclosure Grid."""
        t0 = time.perf_counter()
        if not file_bytes:
            raise ValueError("Uploaded file is empty.")
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError("File exceeds 15 MB size limit.")

        safe_name = Path(filename or "upload").name
        ext = Path(safe_name).suffix.lower()
        format_only = (mode or "keep_numbers").strip().lower() == "format_only"

        result: Dict[str, Any]
        if ext in (".xlsx", ".xlsm"):
            result = cls._ingest_xlsx(file_bytes, safe_name, note_number, line_item_title, sheet_name)
        elif ext == ".xls":
            result = cls._ingest_xls(file_bytes, safe_name, sheet_name)
        elif ext == ".csv":
            result = cls._ingest_csv(file_bytes, safe_name)
        elif ext == ".pdf":
            result = cls._ingest_pdf(
                file_bytes,
                safe_name,
                note_number,
                line_item_title,
                format_only=format_only,
                enable_quality_gate=enable_quality_gate,
                force_ai_agent=force_ai_agent,
            )
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            result = cls._ingest_image(file_bytes, safe_name, ext, note_number, line_item_title, format_only=format_only)
        else:
            raise ValueError(f"Unsupported file format '{ext}'. Supported formats: .xlsx, .xls, .csv, .pdf, .png, .jpg, .jpeg, .webp")

        rows: List[List[DisclosureCell]] = result["rows"]
        merges: List[MergedRange] = result.get("merges", [])

        _mark_headers_and_totals(rows)
        rows = evaluate_grid_formulas(rows)

        if format_only:
            rows = strip_numeric_data_cells(rows)
            rows = evaluate_grid_formulas(rows)

        total_cell_ref = result.get("total_cell_ref") or _infer_total_cell_ref(rows)
        col_count = max((len(r) for r in rows), default=0)
        col_widths = result.get("col_widths") or [220 if i == 0 else 130 for i in range(col_count)]
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        return {
            "source_type": result["source_type"],
            "source_filename": safe_name,
            "extraction_method": result["extraction_method"],
            "selected_sheet": result.get("selected_sheet"),
            "available_sheets": result.get("available_sheets", []),
            "rows": rows,
            "merges": merges,
            "col_widths": col_widths,
            "total_cell_ref": total_cell_ref,
            "token_usage": result.get("token_usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}),
            "latency_ms": elapsed_ms,
            "mode": "format_only" if format_only else "keep_numbers",
            "reasoning": result.get("reasoning", ""),
            "rerouted_to_agent": bool(result.get("rerouted_to_agent", False)),
            "quality_gate_reasons": list(result.get("quality_gate_reasons") or []),
            "deterministic_attempted": bool(result.get("deterministic_attempted", False)),
            "model_used": result.get("model_used"),
        }

    @classmethod
    def _pick_best_sheet(cls, sheet_names: List[str], note_number: str, line_item_title: str) -> str:
        if not sheet_names:
            return "Sheet1"
        if len(sheet_names) == 1:
            return sheet_names[0]
        title_tokens = [t for t in re.split(r"[^a-z0-9]+", line_item_title.lower()) if len(t) > 2]
        best_sheet = sheet_names[0]
        best_score = -1
        for sname in sheet_names:
            sl = sname.lower()
            score = 0
            if note_number and re.search(rf"(?:^|[^0-9]){re.escape(note_number)}(?:$|[^0-9])", sl):
                score += 10
            if "note" in sl and note_number and note_number in sl:
                score += 8
            for tok in title_tokens:
                if tok in sl:
                    score += 5
            if score > best_score:
                best_score = score
                best_sheet = sname
        return best_sheet

    @classmethod
    def _ingest_xlsx(
        cls,
        file_bytes: bytes,
        filename: str,
        note_number: str,
        line_item_title: str,
        sheet_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        wb_formulas = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=False)
        wb_values = None
        try:
            wb_values = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        except Exception:
            pass

        sheet_names = list(wb_formulas.sheetnames)
        if not sheet_names:
            wb_formulas.close()
            if wb_values:
                wb_values.close()
            raise ValueError("Workbook contains no worksheets.")

        chosen = sheet_name if (sheet_name and sheet_name in sheet_names) else None
        if not chosen and sheet_name:
            for sn in sheet_names:
                if sn.strip().lower() == sheet_name.strip().lower():
                    chosen = sn
                    break
        if not chosen:
            chosen = cls._pick_best_sheet(sheet_names, note_number, line_item_title)

        ws = wb_formulas[chosen]
        ws_val = wb_values[chosen] if (wb_values and chosen in wb_values.sheetnames) else None

        max_r = min(ws.max_row or 1, MAX_GRID_ROWS)
        max_c = min(ws.max_column or 1, MAX_GRID_COLS)

        # Find bounding box of non-empty cells
        min_r, min_c = max_r + 1, max_c + 1
        actual_max_r, actual_max_c = 0, 0
        for r in range(1, max_r + 1):
            for c in range(1, max_c + 1):
                v = ws.cell(r, c).value
                if v is not None and str(v).strip() != "":
                    min_r = min(min_r, r)
                    min_c = min(min_c, c)
                    actual_max_r = max(actual_max_r, r)
                    actual_max_c = max(actual_max_c, c)

        if actual_max_r == 0 or actual_max_c == 0:
            wb_formulas.close()
            if wb_values:
                wb_values.close()
            raise ValueError(f"Worksheet '{chosen}' appears to be empty.")

        # Build coordinate translation map for formulas if trimmed from top/left
        row_offset = min_r - 1
        col_offset = min_c - 1

        def _shift_formula(f_str: str) -> str:
            if row_offset == 0 and col_offset == 0:
                return f_str
            def _shift_ref(m: re.Match) -> str:
                prefix_dollar_c = "$" if m.group(1) else ""
                col_l = m.group(2)
                prefix_dollar_r = "$" if m.group(3) else ""
                row_n = int(m.group(4))
                c_idx = column_index_from_string(col_l.upper()) - 1 - col_offset
                r_idx = row_n - 1 - row_offset
                if c_idx < 0 or r_idx < 0:
                    return m.group(0)
                return f"{prefix_dollar_c}{get_column_letter(c_idx + 1)}{prefix_dollar_r}{r_idx + 1}"
            return re.sub(r"(\$?)([A-Za-z]{1,3})(\$?)(\d{1,5})", _shift_ref, f_str)

        grid: List[List[DisclosureCell]] = []
        for r in range(min_r, actual_max_r + 1):
            row_cells: List[DisclosureCell] = []
            for c in range(min_c, actual_max_c + 1):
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
                    shifted = _shift_formula(raw_v.strip())
                    if is_safe_formula(shifted):
                        comp = _parse_numeric_string(cached_v)
                        row_cells.append(DisclosureCell(
                            value=shifted,
                            computed_value=comp,
                            data_type="formula",
                            number_format=num_fmt or "#,##0.00",
                            bold=is_bold,
                            align="right",
                        ))
                    else:
                        row_cells.append(DisclosureCell(
                            value=f"'{raw_v.strip()}",
                            data_type="text",
                            bold=is_bold,
                            align=align_val,
                        ))
                elif isinstance(raw_v, (int, float)) and not isinstance(raw_v, bool):
                    if _looks_like_year_or_header_number(str(int(raw_v) if raw_v == int(raw_v) else raw_v)) and (r - min_r) <= 2 and is_bold:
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

        # Extract merged cell ranges clipped to trimmed bounding box
        merges: List[MergedRange] = []
        for rng in ws.merged_cells.ranges:
            sr = max(rng.min_row, min_r) - min_r
            sc = max(rng.min_col, min_c) - min_c
            er = min(rng.max_row, actual_max_r) - min_r
            ec = min(rng.max_col, actual_max_c) - min_c
            if (er > sr or ec > sc) and sr <= er and sc <= ec:
                merges.append(MergedRange(start_row=sr, start_col=sc, end_row=er, end_col=ec))

        # Extract column widths
        col_widths: List[int] = []
        for c in range(min_c, actual_max_c + 1):
            letter = get_column_letter(c)
            w = ws.column_dimensions[letter].width
            px = int(max(95, min(360, (w * 8.5) if w else (220 if c == min_c else 130))))
            col_widths.append(px)

        wb_formulas.close()
        if wb_values:
            wb_values.close()

        return {
            "source_type": "EXCEL",
            "extraction_method": "DETERMINISTIC",
            "selected_sheet": chosen,
            "available_sheets": sheet_names,
            "rows": grid,
            "merges": merges,
            "col_widths": col_widths,
            "reasoning": f"Parsed worksheet '{chosen}' deterministically via openpyxl ({len(grid)} rows x {len(col_widths)} cols, {len(merges)} merged ranges).",
        }

    @classmethod
    def _ingest_xls(cls, file_bytes: bytes, filename: str, sheet_name: Optional[str] = None) -> Dict[str, Any]:
        xl = pd.ExcelFile(io.BytesIO(file_bytes))
        sheet_names = list(xl.sheet_names)
        chosen = sheet_name if (sheet_name and sheet_name in sheet_names) else sheet_names[0]
        df = xl.parse(chosen, header=None).iloc[:MAX_GRID_ROWS, :MAX_GRID_COLS]
        rows = cls._dataframe_to_cells(df)
        return {
            "source_type": "EXCEL",
            "extraction_method": "DETERMINISTIC",
            "selected_sheet": chosen,
            "available_sheets": sheet_names,
            "rows": rows,
            "merges": [],
            "reasoning": f"Parsed legacy .xls sheet '{chosen}' deterministically.",
        }

    @classmethod
    def _ingest_csv(cls, file_bytes: bytes, filename: str) -> Dict[str, Any]:
        text = file_bytes.decode("utf-8-sig", errors="replace")
        lines = [ln for ln in text.splitlines() if ln.strip()][:MAX_GRID_ROWS]
        if not lines:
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
                    if is_safe_formula(val):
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

        return {
            "source_type": "CSV",
            "extraction_method": "DETERMINISTIC",
            "rows": grid,
            "merges": [],
            "reasoning": f"Parsed CSV deterministically ({len(grid)} rows x {max_c} cols).",
        }

    @classmethod
    def _dataframe_to_cells(cls, df: pd.DataFrame) -> List[List[DisclosureCell]]:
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
            if any(c.data_type != "blank" for c in row_cells):
                grid.append(row_cells)
        return grid

    @classmethod
    def _ingest_pdf(
        cls,
        file_bytes: bytes,
        filename: str,
        note_number: str,
        line_item_title: str,
        format_only: bool = False,
        enable_quality_gate: bool = False,
        force_ai_agent: bool = False,
    ) -> Dict[str, Any]:
        """Hybrid PDF ingestion: deterministic pdfplumber table extraction first, Gemini Multimodal fallback."""
        gate_reasons: List[str] = []
        rerouted = False
        deterministic_attempted = False

        if not force_ai_agent:
            deterministic_attempted = True
            deterministic_table = cls._try_pdfplumber_deterministic(file_bytes, note_number, line_item_title)
            if deterministic_table is not None:
                if not enable_quality_gate:
                    return deterministic_table
                passed, gate_reasons = assess_deterministic_grid_quality(
                    deterministic_table.get("rows") or [],
                    format_only=format_only,
                )
                if passed:
                    deterministic_table["deterministic_attempted"] = True
                    deterministic_table["rerouted_to_agent"] = False
                    deterministic_table["quality_gate_reasons"] = []
                    return deterministic_table
                rerouted = True
                logger.info(
                    "Deterministic PDF Quality Gate failed for '%s' (%s); auto-rerouting to Gemini Multimodal Agent.",
                    filename,
                    "; ".join(gate_reasons),
                )
            elif enable_quality_gate:
                rerouted = True
                gate_reasons.append("Deterministic pdfplumber could not extract a valid structured table.")

        # Fallback / automatic Quality-Gate escalation to Gemini Multimodal Vision
        ai_res = cls._extract_via_gemini_multimodal(
            file_bytes=file_bytes,
            mime_type="application/pdf",
            source_type="PDF",
            filename=filename,
            note_number=note_number,
            line_item_title=line_item_title,
            format_only=format_only,
        )
        ai_res["deterministic_attempted"] = deterministic_attempted
        ai_res["rerouted_to_agent"] = rerouted
        ai_res["quality_gate_reasons"] = gate_reasons
        return ai_res

    @classmethod
    def _try_pdfplumber_deterministic(
        cls,
        file_bytes: bytes,
        note_number: str,
        line_item_title: str,
    ) -> Optional[Dict[str, Any]]:
        """Attempts deterministic table extraction via pdfplumber for clean digital PDFs."""
        try:
            import pdfplumber
        except ImportError:
            return None

        try:
            candidates: List[Tuple[int, List[List[str]], int]] = []
            title_tokens = [t for t in re.split(r"[^a-z0-9]+", (line_item_title or "").lower()) if len(t) > 2]
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                total_text_len = 0
                for page_idx, page in enumerate(pdf.pages[:15]):
                    txt = (page.extract_text() or "").strip()
                    total_text_len += len(txt)
                    tables = page.extract_tables() or []
                    for tbl in tables:
                        if not tbl or len(tbl) < 3:
                            continue
                        col_len = max((len(r) for r in tbl), default=0)
                        if col_len < 2 or col_len > MAX_GRID_COLS:
                            continue
                        # Check for merged/ragged blank header chaos vs clean digital grid
                        non_empty = sum(1 for r in tbl for c in r if c and str(c).strip())
                        total_cells = len(tbl) * col_len
                        if total_cells == 0 or (non_empty / total_cells) < 0.28:
                            continue
                        score = len(tbl)
                        txt_lower = txt.lower()
                        if note_number and re.search(rf"note\s*{re.escape(note_number)}\b", txt_lower):
                            score += 25
                        for tok in title_tokens:
                            if tok in txt_lower:
                                score += 10
                        candidates.append((score, tbl, page_idx + 1))

                # If PDF has almost no extractable text, it's a scanned image PDF -> route to Gemini Vision
                if total_text_len < 40 or not candidates:
                    return None

                # If multiple competing tables and no strong semantic match, let Gemini handle complex multi-table PDFs
                candidates.sort(key=lambda x: x[0], reverse=True)
                best_score, best_tbl, page_num = candidates[0]
                if len(candidates) > 3 and best_score < 20:
                    return None

                # Detect complex multi-line cells (newlines inside header cells often indicate merged headers that LLM parses cleaner)
                top_rows_newlines = sum(str(c or "").count("\n") for r in best_tbl[:2] for c in r)
                if top_rows_newlines >= 4:
                    return None

                max_c = min(max(len(r) for r in best_tbl), MAX_GRID_COLS)
                grid: List[List[DisclosureCell]] = []
                for raw_row in best_tbl[:MAX_GRID_ROWS]:
                    row_cells: List[DisclosureCell] = []
                    for c_idx in range(max_c):
                        raw_val = raw_row[c_idx] if c_idx < len(raw_row) else ""
                        val = re.sub(r"\s+", " ", str(raw_val or "")).strip()
                        if not val:
                            row_cells.append(DisclosureCell(data_type="blank"))
                        else:
                            num = None if _looks_like_year_or_header_number(val) else _parse_numeric_string(val)
                            if num is not None:
                                row_cells.append(DisclosureCell(value=num, computed_value=num, data_type="number", align="right", number_format="#,##0.00"))
                            else:
                                row_cells.append(DisclosureCell(value=val, data_type="text", align="left"))
                    if any(c.data_type != "blank" for c in row_cells):
                        grid.append(row_cells)

                if len(grid) < 3:
                    return None

                return {
                    "source_type": "PDF",
                    "extraction_method": "DETERMINISTIC",
                    "rows": grid,
                    "merges": [],
                    "reasoning": f"Extracted clean digital PDF table deterministically via pdfplumber (page {page_num}, {len(grid)} rows x {max_c} cols).",
                }
        except Exception as exc:
            logger.info(f"pdfplumber deterministic extraction skipped ({exc}); routing to Gemini Multimodal.")
            return None

    @classmethod
    def _ingest_image(
        cls,
        file_bytes: bytes,
        filename: str,
        ext: str,
        note_number: str,
        line_item_title: str,
        format_only: bool = False,
    ) -> Dict[str, Any]:
        # Validate image integrity via Pillow
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                img.verify()
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted image file '{filename}': {exc}")

        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        mime_type = mime_map.get(ext, "image/png")
        return cls._extract_via_gemini_multimodal(
            file_bytes=file_bytes,
            mime_type=mime_type,
            source_type="IMAGE",
            filename=filename,
            note_number=note_number,
            line_item_title=line_item_title,
            format_only=format_only,
        )

    @classmethod
    def _extract_via_gemini_multimodal(
        cls,
        file_bytes: bytes,
        mime_type: str,
        source_type: str,
        filename: str,
        note_number: str,
        line_item_title: str,
        format_only: bool = False,
    ) -> Dict[str, Any]:
        """Uses Gemini Multimodal Vision to reconstruct exact spreadsheet tables, merges, and formulas."""
        clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            config.reload_environment()
            clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            raise ValueError(
                f"Gemini API key is required to extract {source_type} files ({filename}). "
                "Configure your API key in Settings, or upload a structured Excel (.xlsx) / CSV file."
            )

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ValueError(f"Google GenAI SDK unavailable: {exc}")

        client = genai.Client(api_key=clean_key)
        target_ctx = f"Note {note_number}: {line_item_title}".strip(": ") if (note_number or line_item_title) else "Financial Note Disclosure Schedule"

        prompt = f"""You are an expert IND AS / IFRS Chartered Accountant and Excel modeling specialist.
Inspect the attached {source_type} document and extract the complete financial disclosure schedule table for: "{target_ctx}".

RULES:
1. Reconstruct the EXACT tabular grid structure: multi-row column headers, particulars/line-item labels, sub-sections, and total rows.
2. Identify merged cells (e.g. group headers spanning multiple sub-columns like "Gross Carrying Amount" over Opening/Additions/Disposals/Closing) using 0-indexed coordinates in `merges`.
3. For Total / Subtotal / Closing / Net Carrying Amount cells where values are sums or arithmetic of other cells in the table, write valid Excel formulas (e.g. "=SUM(B4:B8)", "=B5+C5-D5", "=E5-I5") instead of static numbers! Only use Excel functions: SUM, AVERAGE, MIN, MAX, ABS, ROUND.
4. Keep numbers accurately (numeric JSON numbers for data cells) UNLESS a cell is clearly blank/dash. Note: {"User requested FORMAT ONLY — still accurately identify the header rows (is_header=true), label text, and Excel formulas so the template structure is complete." if format_only else "Extract all visible numbers accurately."}
5. Return strictly valid JSON matching this exact schema (no markdown fences):
{{
  "rows": [
    [
      {{"value": "Particulars", "data_type": "text", "is_header": true, "is_total": false, "bold": true, "align": "left"}}
    ]
  ],
  "merges": [
    {{"start_row": 0, "start_col": 1, "end_row": 0, "end_col": 4}}
  ],
  "total_cell_ref": "E10",
  "reasoning": "Brief 1-sentence summary of extracted schedule"
}}
"""
        model_name = config.gemini_model or "gemini-2.5-flash"
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
                prompt,
            ],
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

        try:
            payload = json.loads(raw_text)
        except Exception as exc:
            raise ValueError(f"Gemini returned invalid structured table JSON for '{filename}': {exc}")

        return cls._parse_gemini_grid_payload(
            payload=payload,
            filename=filename,
            source_type=source_type,
            model_name=model_name,
            token_usage=token_usage,
        )

    @classmethod
    def _parse_gemini_grid_payload(
        cls,
        payload: Dict[str, Any],
        filename: str,
        source_type: str,
        model_name: str,
        token_usage: Dict[str, int],
    ) -> Dict[str, Any]:
        raw_rows = payload.get("rows") or []
        if not raw_rows:
            raise ValueError(f"No financial schedule table could be detected in '{filename}'.")

        max_cols = min(max((len(r) for r in raw_rows), default=1), MAX_GRID_COLS)
        grid: List[List[DisclosureCell]] = []
        for r in raw_rows[:MAX_GRID_ROWS]:
            row_cells: List[DisclosureCell] = []
            for c_idx in range(max_cols):
                raw_c = r[c_idx] if c_idx < len(r) else {}
                if not isinstance(raw_c, dict):
                    raw_c = {"value": raw_c}
                val = raw_c.get("value")
                is_hdr = bool(raw_c.get("is_header", False))
                is_tot = bool(raw_c.get("is_total", False))
                is_bold = bool(raw_c.get("bold", is_hdr or is_tot))
                align = raw_c.get("align") if raw_c.get("align") in ("left", "center", "right") else "left"

                if val is None or str(val).strip() == "":
                    row_cells.append(DisclosureCell(data_type="blank", is_header=is_hdr, is_total=is_tot, bold=is_bold, align=align))
                elif isinstance(val, str) and val.strip().startswith("="):
                    f_str = val.strip()
                    if is_safe_formula(f_str):
                        row_cells.append(DisclosureCell(
                            value=f_str,
                            data_type="formula",
                            number_format="#,##0.00",
                            is_header=is_hdr,
                            is_total=is_tot,
                            bold=is_bold,
                            align="right",
                        ))
                    else:
                        row_cells.append(DisclosureCell(value=f"'{f_str}", data_type="text", is_header=is_hdr, is_total=is_tot, bold=is_bold))
                else:
                    num = None if (is_hdr or _looks_like_year_or_header_number(str(val))) else _parse_numeric_string(val)
                    if num is not None:
                        row_cells.append(DisclosureCell(
                            value=num,
                            computed_value=num,
                            data_type="number",
                            number_format="#,##0.00",
                            is_header=is_hdr,
                            is_total=is_tot,
                            bold=is_bold,
                            align="right",
                        ))
                    else:
                        row_cells.append(DisclosureCell(
                            value=str(val).strip(),
                            data_type="text",
                            is_header=is_hdr,
                            is_total=is_tot,
                            bold=is_bold,
                            align=align if align != "left" else ("center" if is_hdr else "left"),
                        ))
            grid.append(row_cells)

        merges: List[MergedRange] = []
        for m in (payload.get("merges") or []):
            try:
                sr = int(m["start_row"])
                sc = int(m["start_col"])
                er = min(int(m["end_row"]), len(grid) - 1)
                ec = min(int(m["end_col"]), max_cols - 1)
                if sr >= 0 and sc >= 0 and (er > sr or ec > sc) and sr <= er and sc <= ec:
                    merges.append(MergedRange(start_row=sr, start_col=sc, end_row=er, end_col=ec))
            except Exception:
                continue

        return {
            "source_type": source_type,
            "extraction_method": "GEMINI_AI",
            "rows": grid,
            "merges": merges,
            "total_cell_ref": payload.get("total_cell_ref"),
            "token_usage": token_usage,
            "model_used": model_name,
            "reasoning": payload.get("reasoning") or f"Reconstructed {source_type} schedule via Gemini Multimodal ({len(grid)} rows x {max_cols} cols).",
        }

    @staticmethod
    def _shift_grid_formula_rows(formula_str: str, row_delta: int) -> str:
        if row_delta == 0 or not isinstance(formula_str, str):
            return formula_str
        return re.sub(
            r"(\$?[A-Za-z]{1,3})(\$?)(\d{1,5})\b",
            lambda m: f"{m.group(1)}{m.group(2)}{max(1, int(m.group(3)) + row_delta)}",
            formula_str,
        )

    @classmethod
    def _try_deterministic_append(
        cls,
        base_rows: List[List[DisclosureCell]],
        base_merges: List[MergedRange],
        new_rows: List[List[DisclosureCell]],
        new_merges: List[MergedRange],
    ) -> Optional[Tuple[List[List[DisclosureCell]], List[MergedRange]]]:
        """Deterministically stitches new_rows onto base_rows when column count & header signatures match."""
        if not base_rows or not new_rows:
            return None
        base_cols = max((len(r) for r in base_rows), default=0)
        new_cols = max((len(r) for r in new_rows), default=0)
        if base_cols < 2 or new_cols != base_cols:
            return None

        def _row_text(row: List[DisclosureCell]) -> str:
            return " ".join(str(c.value or "").strip().lower() for c in row if c.value not in (None, ""))

        def _norm_hdr(row: List[DisclosureCell]) -> List[str]:
            return [re.sub(r"\s+", " ", str(c.value or "").strip().lower()) for c in row]

        # Identify leading header / (CONTD.) rows in new_rows
        base_hdr_sigs = {_norm_hdr(r)[0] if r else "" for r in base_rows if any(c.is_header for c in r)}
        base_hdr_full = [tuple(_norm_hdr(r)) for r in base_rows if any(c.is_header for c in r)]

        skip_prefix = 0
        for idx, nr in enumerate(new_rows):
            txt = _row_text(nr)
            is_contd_banner = "contd" in txt or "continued" in txt or "statement of changes in equity" in txt
            is_same_hdr = tuple(_norm_hdr(nr)) in base_hdr_full
            if idx < 4 and (nr and any(c.is_header for c in nr) or is_contd_banner or is_same_hdr):
                skip_prefix = idx + 1
            else:
                break

        body_new = new_rows[skip_prefix:]
        if not body_new:
            return None

        combined_rows: List[List[DisclosureCell]] = [[c.model_copy(deep=True) for c in r] for r in base_rows]
        row_offset = len(combined_rows) - skip_prefix
        for r in body_new:
            cloned_r: List[DisclosureCell] = []
            for c in r:
                cc = c.model_copy(deep=True)
                if cc.data_type == "formula" and isinstance(cc.value, str) and cc.value.strip().startswith("="):
                    cc.value = cls._shift_grid_formula_rows(cc.value.strip(), row_offset)
                cloned_r.append(cc)
            while len(cloned_r) < base_cols:
                cloned_r.append(DisclosureCell())
            combined_rows.append(cloned_r[:base_cols])

        combined_merges: List[MergedRange] = [m.model_copy(deep=True) for m in (base_merges or [])]
        for nm in (new_merges or []):
            if nm.start_row >= skip_prefix:
                combined_merges.append(MergedRange(
                    start_row=nm.start_row + row_offset,
                    start_col=nm.start_col,
                    end_row=nm.end_row + row_offset,
                    end_col=nm.end_col,
                ))

        # Rebuild trailing column =SUM(...) ranges if the last row has column totals
        last_r_idx = len(combined_rows) - 1
        first_body_idx = 0
        while first_body_idx < last_r_idx and any(c.is_header for c in combined_rows[first_body_idx]):
            first_body_idx += 1
        if last_r_idx > first_body_idx and any(c.is_total for c in combined_rows[last_r_idx]):
            for c_idx in range(1, base_cols):
                tc = combined_rows[last_r_idx][c_idx]
                if tc.data_type == "formula" and isinstance(tc.value, str) and tc.value.strip().upper().startswith("=SUM("):
                    col_l = get_column_letter(c_idx + 1)
                    tc.value = f"=SUM({col_l}{first_body_idx + 1}:{col_l}{last_r_idx})"

        return combined_rows[:MAX_GRID_ROWS], combined_merges

    @classmethod
    def _extract_via_gemini_multimodal_stitch(
        cls,
        parts_payload: List[Tuple[bytes, str, str]],  # (bytes, mime_type, filename)
        note_number: str,
        line_item_title: str,
        format_only: bool = False,
        existing_rows: Optional[List[List[DisclosureCell]]] = None,
    ) -> Dict[str, Any]:
        """Stitches multiple pages/images OR appends continuation pages onto an existing grid via Gemini Vision."""
        clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            config.reload_environment()
            clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            raise ValueError("Gemini API key is required to stitch multi-page PDF/Image disclosures.")

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ValueError(f"Google GenAI SDK unavailable: {exc}")

        client = genai.Client(api_key=clean_key)
        target_ctx = f"Note {note_number}: {line_item_title}".strip(": ") if (note_number or line_item_title) else "Financial Disclosure Schedule"

        existing_ctx = ""
        if existing_rows:
            compact_rows = [
                [
                    {
                        "value": c.value,
                        "data_type": c.data_type,
                        "is_header": c.is_header,
                        "is_total": c.is_total,
                        "bold": c.bold,
                        "align": c.align,
                    }
                    for c in r
                ]
                for r in existing_rows[:MAX_GRID_ROWS]
            ]
            existing_ctx = (
                "\nEXISTING PARTIAL TABLE (Page 1 already ingested — APPEND & STITCH the newly attached continuation page(s) into this exact table):\n"
                + json.dumps(compact_rows, ensure_ascii=False)
                + "\n"
            )

        prompt = f"""You are an expert IND AS / IFRS Chartered Accountant and Excel modeling specialist.
Inspect the attached {len(parts_payload)} document page(s) in order for: "{target_ctx}".
{existing_ctx}
RULES FOR MULTI-PAGE / CONTINUATION STITCHING:
1. Combine all pages (or append the new continuation page(s) onto the EXISTING PARTIAL TABLE) into ONE unified, seamless Excel grid.
2. Eliminate repeated continuation banners (like "(CONTD.)") or duplicate column headers across pages — keep the unified column header structure cleanly at the top, and align every continuation row under the exact matching columns.
3. If continuation pages introduce additional reserve/period columns side-by-side or additional rows vertically, merge them cleanly into the unified grid and record 0-indexed `merges`.
4. Rebuild valid Excel formulas (`=SUM(...)`, `=B4+C4`, etc. using ONLY SUM, AVERAGE, MIN, MAX, ABS, ROUND) across the FULL stitched table for all Total / Subtotal / Closing rows and columns!
5. {"User requested FORMAT ONLY — preserve header rows (is_header=true), labels, and Excel formulas while clearing static numeric body cells." if format_only else "Extract all visible numbers accurately."}
6. Return strictly valid JSON matching:
{{
  "rows": [
    [{{"value": "Particulars", "data_type": "text", "is_header": true, "is_total": false, "bold": true, "align": "left"}}]
  ],
  "merges": [{{"start_row": 0, "start_col": 1, "end_row": 0, "end_col": 4}}],
  "total_cell_ref": "E10",
  "reasoning": "Brief summary of multi-page stitching and formula reconstruction"
}}
"""
        contents: List[Any] = []
        for fbytes, mime, _fname in parts_payload:
            contents.append(types.Part.from_bytes(data=fbytes, mime_type=mime))
        contents.append(prompt)

        model_name = config.gemini_model or "gemini-2.5-flash"
        resp = client.models.generate_content(
            model=model_name,
            contents=contents,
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
        joined_names = ", ".join(fn for _, _, fn in parts_payload)
        try:
            payload = json.loads(raw_text)
        except Exception as exc:
            raise ValueError(f"Gemini returned invalid stitched JSON for '{joined_names}': {exc}")

        src_type = "PDF" if any(m == "application/pdf" for _, m, _ in parts_payload) else "IMAGE"
        return cls._parse_gemini_grid_payload(
            payload=payload,
            filename=joined_names,
            source_type=src_type,
            model_name=model_name,
            token_usage=token_usage,
        )

    @classmethod
    def ingest_multiple_and_stitch(
        cls,
        files: List[Tuple[bytes, str]],
        note_number: str = "",
        line_item_title: str = "",
        sheet_name: Optional[str] = None,
        mode: str = "keep_numbers",
        ingest_action: str = "replace",
        existing_rows: Optional[List[List[DisclosureCell]]] = None,
        existing_merges: Optional[List[MergedRange]] = None,
        enable_quality_gate: bool = False,
        force_ai_agent: bool = False,
    ) -> Dict[str, Any]:
        """Ingests 1..N files (batch or one-by-one Append onto existing_rows) with deterministic-first stitching."""
        if not files:
            raise ValueError("No files uploaded.")
        t0 = time.perf_counter()
        action = (ingest_action or "replace").strip().lower()
        format_only = (mode or "keep_numbers").strip().lower() == "format_only"

        # Fast path: single file replace preserves exact legacy single-file contract
        if len(files) == 1 and (action != "append" or not existing_rows):
            fbytes, fname = files[0]
            res = cls.ingest_file(
                file_bytes=fbytes,
                filename=fname,
                note_number=note_number,
                line_item_title=line_item_title,
                sheet_name=sheet_name,
                mode=mode,
                enable_quality_gate=enable_quality_gate,
                force_ai_agent=force_ai_agent,
            )
            res["stitch_mode"] = "SINGLE_REPLACE"
            res["pages_count"] = 1
            return res

        # Validate sizes and categorize files
        mime_map = {
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        tabular_exts = {".xlsx", ".xlsm", ".xls", ".csv"}
        all_tabular = all(Path(fn or "").suffix.lower() in tabular_exts for _, fn in files)

        if all_tabular:
            cur_rows = [list(r) for r in existing_rows] if (action == "append" and existing_rows) else None
            cur_merges = list(existing_merges or []) if (action == "append" and existing_rows) else []
            last_res: Optional[Dict[str, Any]] = None
            all_det = True
            for idx, (fbytes, fname) in enumerate(files):
                parsed = cls.ingest_file(
                    file_bytes=fbytes,
                    filename=fname,
                    note_number=note_number,
                    line_item_title=line_item_title,
                    sheet_name=sheet_name if idx == 0 else None,
                    mode=mode,
                    enable_quality_gate=enable_quality_gate,
                )
                last_res = parsed
                if cur_rows is None:
                    cur_rows = parsed["rows"]
                    cur_merges = parsed["merges"]
                else:
                    stitched = cls._try_deterministic_append(cur_rows, cur_merges, parsed["rows"], parsed["merges"])
                    if stitched is None:
                        all_det = False
                        break
                    cur_rows, cur_merges = stitched

            if all_det and cur_rows is not None and last_res is not None:
                _mark_headers_and_totals(cur_rows)
                cur_rows = evaluate_grid_formulas(cur_rows)
                if format_only:
                    cur_rows = strip_numeric_data_cells(cur_rows)
                    cur_rows = evaluate_grid_formulas(cur_rows)
                col_count = max((len(r) for r in cur_rows), default=0)
                return {
                    "source_type": last_res["source_type"],
                    "source_filename": ", ".join(Path(fn or "upload").name for _, fn in files),
                    "extraction_method": "DETERMINISTIC",
                    "selected_sheet": last_res.get("selected_sheet"),
                    "available_sheets": last_res.get("available_sheets", []),
                    "rows": cur_rows,
                    "merges": cur_merges,
                    "col_widths": [220 if i == 0 else 130 for i in range(col_count)],
                    "total_cell_ref": _infer_total_cell_ref(cur_rows),
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "mode": "format_only" if format_only else "keep_numbers",
                    "reasoning": f"Stitched {len(files)} structured file(s) deterministically via header & column alignment.",
                    "rerouted_to_agent": False,
                    "quality_gate_reasons": [],
                    "deterministic_attempted": True,
                    "stitch_mode": "APPEND_DETERMINISTIC" if action == "append" else "BATCH_DETERMINISTIC",
                    "pages_count": len(files),
                }

        # Multi-page PDF/Image batch OR misaligned/complex append -> Gemini Multimodal Stitcher
        parts_payload: List[Tuple[bytes, str, str]] = []
        for fbytes, fname in files:
            if not fbytes:
                raise ValueError(f"Uploaded file '{fname}' is empty.")
            if len(fbytes) > MAX_UPLOAD_BYTES:
                raise ValueError(f"File '{fname}' exceeds 15 MB size limit.")
            safe_fn = Path(fname or "upload").name
            ext = Path(safe_fn).suffix.lower()
            if ext in mime_map:
                if ext != ".pdf":
                    try:
                        with Image.open(io.BytesIO(fbytes)) as img:
                            img.verify()
                    except Exception as exc:
                        raise ValueError(f"Invalid or corrupted image file '{safe_fn}': {exc}")
                parts_payload.append((fbytes, mime_map[ext], safe_fn))
            elif ext in tabular_exts:
                # Convert tabular sheet into compact CSV text part for AI alignment when headers differed
                parsed_tab = cls.ingest_file(file_bytes=fbytes, filename=safe_fn, mode=mode)
                csv_lines = [",".join(str(c.value or "") for c in r) for r in parsed_tab["rows"]]
                parts_payload.append(("\n".join(csv_lines).encode("utf-8"), "text/plain", safe_fn))
            else:
                raise ValueError(f"Unsupported file format '{ext}'.")

        ai_res = cls._extract_via_gemini_multimodal_stitch(
            parts_payload=parts_payload,
            note_number=note_number,
            line_item_title=line_item_title,
            format_only=format_only,
            existing_rows=existing_rows if action == "append" else None,
        )
        rows: List[List[DisclosureCell]] = ai_res["rows"]
        merges: List[MergedRange] = ai_res.get("merges", [])
        _mark_headers_and_totals(rows)
        rows = evaluate_grid_formulas(rows)
        if format_only:
            rows = strip_numeric_data_cells(rows)
            rows = evaluate_grid_formulas(rows)

        col_count = max((len(r) for r in rows), default=0)
        return {
            "source_type": ai_res["source_type"],
            "source_filename": ai_res.get("source_filename") or ", ".join(p[2] for p in parts_payload),
            "extraction_method": "GEMINI_AI",
            "selected_sheet": None,
            "available_sheets": [],
            "rows": rows,
            "merges": merges,
            "col_widths": [220 if i == 0 else 130 for i in range(col_count)],
            "total_cell_ref": ai_res.get("total_cell_ref") or _infer_total_cell_ref(rows),
            "token_usage": ai_res.get("token_usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "mode": "format_only" if format_only else "keep_numbers",
            "reasoning": ai_res.get("reasoning", ""),
            "rerouted_to_agent": bool(all_tabular),
            "quality_gate_reasons": ["Column alignment mismatch across continuation sheets; routed to AI Vision Stitcher."] if all_tabular else [],
            "deterministic_attempted": bool(all_tabular),
            "model_used": ai_res.get("model_used"),
            "stitch_mode": "APPEND_AI" if (action == "append" and existing_rows) else "BATCH_AI",
            "pages_count": len(files),
        }
