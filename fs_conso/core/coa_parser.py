"""Flexible Chart of Accounts (COA) parser, 2-sheet standard validator, and template generator."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import pandas as pd

from fs_conso.models.coa import (
    AccountClassification,
    ChartOfAccounts,
    COAItem,
    RollUpOperator,
)


_HEADER_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "account_code": (
        "account code",
        "account_code",
        "gl code",
        "gl_code",
        "gl account",
        "account no",
        "account number",
        "account #",
        "code",
        "gl",
    ),
    "account_name": (
        "account name",
        "account_name",
        "account description",
        "gl description",
        "description",
        "particulars",
        "name",
        "title",
    ),
    "account_type": (
        "account type",
        "account_type",
        "classification",
        "category",
        "nature",
        "class",
        "type",
    ),
    "fs_statement": (
        "fs statement",
        "fs_statement",
        "statement",
        "report",
        "fs",
    ),
    "level_3": ("statement group", "major group"),
    "level_2": ("sub group", "subgroup"),
    "level_1": ("fs line", "line item"),
    "level_0_account": ("level 0", "level_0", "level_0_account", "l0"),
    "rollup_operator": ("rollup operator", "rollup_operator", "rollup", "operator", "sign", "operator / comment"),
}

_LEVEL_HEADER_RE = re.compile(r"^(?:level|lvl|l)\s*(\d+)$", re.IGNORECASE)
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _escape_formula_cell(val: Optional[str]) -> str:
    if val is None:
        return ""
    s = str(val)
    if s and s[0] in _FORMULA_PREFIXES:
        return "'" + s
    return s


def _unescape_formula_cell(val: str) -> str:
    if len(val) >= 2 and val[0] == "'" and val[1] in _FORMULA_PREFIXES:
        return val[1:]
    return val


def _strip_numeric_dot_zero(code: str) -> str:
    s = str(code).strip()
    if re.fullmatch(r"\d+\.0+", s):
        return s.split(".", 1)[0]
    return s

_BS_SHEET_ALIASES = {
    "balance sheet",
    "balance_sheet",
    "balancesheet",
    "bs",
    "consolidated balance sheet",
}
_PL_SHEET_ALIASES = {
    "profit and loss",
    "profit & loss",
    "profit_and_loss",
    "p&l",
    "pl",
    "income statement",
    "income_statement",
    "is",
    "statement of profit and loss",
}
_DIVIDER_CODES = {"BS", "IS", "PL", "P&L"}


def _norm_header(val: object) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val).replace("\ufeff", "").replace("_", " ").strip().lower())


def _match_header_field(header_text: object) -> Optional[str]:
    norm = _norm_header(header_text)
    if not norm:
        return None
    m_lvl = _LEVEL_HEADER_RE.match(norm)
    if m_lvl:
        lvl_num = int(m_lvl.group(1))
        return "level_0_account" if lvl_num == 0 else f"level_{lvl_num}"
    for field, aliases in _HEADER_SYNONYMS.items():
        if norm in aliases:
            return field
    # Only multi-word or exact-boundary aliases (>4 chars, excluding generic 'code'/'name'/'type'/'class')
    _SAFE_SUBSTR_SKIP = {"code", "name", "type", "class", "title", "sign", "report"}
    for field, aliases in _HEADER_SYNONYMS.items():
        for alias in aliases:
            if len(alias) > 4 and alias not in _SAFE_SUBSTR_SKIP:
                if re.search(rf"\b{re.escape(alias)}\b", norm):
                    return field
    return None


def _classify_sheet_role(sheet_name: str) -> Optional[str]:
    norm = re.sub(r"[-_/]+", " ", _norm_header(sheet_name))
    norm = re.sub(r"\s+", " ", norm).strip()
    if norm in _BS_SHEET_ALIASES:
        return "BS"
    if norm in _PL_SHEET_ALIASES:
        return "PL"
    if "balance sheet" in norm and "profit" not in norm and "loss" not in norm:
        return "BS"
    if any(k in norm for k in ("profit and loss", "profit & loss", "income statement", "statement of profit")):
        return "PL"
    return None


def _parse_account_type(
    raw_val: Optional[str],
    fallback_text: str = "",
    code: str = "",
    default_stmt: Optional[str] = None,
) -> AccountClassification:
    raw = (raw_val or "").strip().lower()
    raw_has_oci = bool(re.search(r"\bother\s+comprehensive\b|\boci\b", raw))
    if raw:
        if raw_has_oci or any(k in raw for k in ("equity", "capital", "reserve", "retained", "nci")):
            return AccountClassification.EQUITY
        if any(k in raw for k in ("liab", "payable", "debt", "borrowing", "provision")):
            return AccountClassification.LIABILITY
        if any(k in raw for k in ("asset", "receivable", "cash", "bank", "inventory", "ppe", "goodwill")):
            return AccountClassification.ASSET
        if any(k in raw for k in ("exp", "cost", "cogs")):
            return AccountClassification.EXPENSE
        if any(k in raw for k in ("inc", "rev", "sales", "turnover")):
            return AccountClassification.INCOME

    c_up = (code or "").strip().upper()
    if c_up.startswith("I") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.INCOME
    if c_up.startswith("X") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.EXPENSE
    if c_up.startswith("O") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.EQUITY
    if c_up.startswith("E") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.EQUITY
    if c_up.startswith("L") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.LIABILITY
    if c_up.startswith("A") and len(c_up) >= 4 and c_up[1:2].isdigit():
        return AccountClassification.ASSET

    combined = f"{raw} {fallback_text}".strip().lower()
    has_oci = bool(re.search(r"\bother\s+comprehensive\b|\boci\b", combined))
    if has_oci or any(k in combined for k in ("fctr", "translation reserve", "equity", "share capital", "retained earnings")):
        return AccountClassification.EQUITY
    if any(k in combined for k in ("liab", "payable", "debt", "borrowing", "provision", "deferred revenue", "unearned income")):
        return AccountClassification.LIABILITY
    if any(k in combined for k in ("asset", "receivable", "cash", "bank", "inventory", "ppe", "goodwill")):
        return AccountClassification.ASSET
    if any(k in combined for k in ("written back", "revenue", "other income", "sales", "turnover", "gain on")):
        return AccountClassification.INCOME
    if any(k in combined for k in ("income tax", "current tax", "deferred tax", "expense", "cost", "cogs", "depreciation", "amort", "salary", "wages", "rent", "interest on")):
        return AccountClassification.EXPENSE
    if any(k in combined for k in ("inc", "gain", "profit for the year", "income statement", "profit and loss")):
        return AccountClassification.INCOME
    if "tax" in combined:
        return AccountClassification.EXPENSE
    if any(k in combined for k in ("capital", "reserve", "retained", "nci")):
        return AccountClassification.EQUITY
    if default_stmt == "PL":
        return AccountClassification.EXPENSE
    return AccountClassification.ASSET


def _parse_rollup(raw_val: Optional[str]) -> RollUpOperator:
    if raw_val and any(k in str(raw_val).strip().lower() for k in ("sub", "minus", "deduct", "-")):
        return RollUpOperator.SUBTRACTION
    return RollUpOperator.ADDITION


def _detect_headers_and_rows(rows: List[List[object]]) -> Tuple[Optional[int], Dict[str, int], int]:
    header_idx: Optional[int] = None
    col_map: Dict[str, int] = {}
    best_score = 0

    for idx, row in enumerate(rows[:25]):
        candidate: Dict[str, int] = {}
        for col_i, cell in enumerate(row):
            field = _match_header_field(cell)
            if field and field not in candidate:
                candidate[field] = col_i
        score = len(candidate)
        has_any_lvl = any(k.startswith("level_") for k in candidate)
        if "account_code" in candidate and ("account_name" in candidate or "level_0_account" in candidate or has_any_lvl):
            score += 5
        if score > best_score and len(candidate) >= 2:
            best_score = score
            header_idx = idx
            col_map = candidate

    if header_idx is not None:
        return header_idx, col_map, header_idx + 1

    first_non_empty = next((i for i, r in enumerate(rows) if any(c is not None and str(c).strip() for c in r)), 0)
    sample = rows[first_non_empty] if rows else []
    if len(sample) >= 6:
        col_map = {
            "account_code": 0,
            "level_3": 1,
            "level_2": 2,
            "level_1": 3,
            "level_0_account": 4,
            "account_type": 5,
            "rollup_operator": 6,
        }
    elif len(sample) >= 2:
        col_map = {"account_code": 0, "account_name": 1}
        if len(sample) >= 3:
            col_map["account_type"] = 2
    return None, col_map, first_non_empty


def _find_contiguous_coa_columns(
    raw_hdr: List[object],
    data_rows: List[List[object]],
    col_map: Dict[str, int],
) -> Tuple[List[int], List[int]]:
    """Returns (coa_active_cols, ignored_trailing_cols), excluding scratchpad/note columns outside the COA table."""
    max_col = max(
        (ci for r in ([raw_hdr] + data_rows) for ci, c in enumerate(r) if c is not None and str(c).strip() and str(c).strip().lower() != "nan"),
        default=-1,
    )
    if max_col < 0:
        return [], []
    rightmost_known = max(col_map.values(), default=-1)
    coa_cols: List[int] = []
    ignored_cols: List[int] = []
    hit_trailing_boundary = False

    for ci in range(max_col + 1):
        hdr_s = str(raw_hdr[ci]).strip() if (ci < len(raw_hdr) and raw_hdr[ci] is not None) else ""
        if hdr_s.lower() == "nan":
            hdr_s = ""
        has_data = any(
            ci < len(r) and r[ci] is not None and str(r[ci]).strip() and str(r[ci]).strip().lower() != "nan"
            for r in data_rows
        )
        if not hdr_s and not has_data:
            if rightmost_known >= 0 and ci > rightmost_known:
                hit_trailing_boundary = True
            continue
        if hit_trailing_boundary:
            ignored_cols.append(ci)
            continue
        if rightmost_known >= 0 and ci > rightmost_known and not hdr_s:
            hit_trailing_boundary = True
            ignored_cols.append(ci)
            continue
        coa_cols.append(ci)
    return coa_cols, ignored_cols


def _parse_sheet_rows_into_coa(
    coa: ChartOfAccounts,
    rows: List[List[object]],
    col_map: Dict[str, int],
    start_row: int,
    forced_stmt: Optional[str] = None,
) -> int:
    added = 0
    ctx_levels: Dict[int, str] = {}
    level_cols: List[Tuple[int, str]] = sorted(
        [
            (int(k.split("_", 1)[1]), k)
            for k in col_map
            if re.fullmatch(r"level_\d+", k) and int(k.split("_", 1)[1]) >= 1
        ],
        reverse=True,
    )

    for row in rows[start_row:]:
        def _get(field: str) -> Optional[str]:
            ci = col_map.get(field)
            if ci is None or ci >= len(row):
                return None
            val = row[ci]
            if val is None:
                return None
            s = _unescape_formula_cell(str(val).strip())
            return s if s and s.lower() != "nan" else None

        code = _get("account_code")
        if not code:
            continue
        code = _strip_numeric_dot_zero(code)
        code_up = code.strip().upper()
        if code_up in ("---", "TOTAL", "SUBTOTAL", "SUB-TOTAL", "GRAND TOTAL"):
            continue

        row_levels: Dict[int, str] = {}
        for lvl_num, field_key in level_cols:
            v = _get(field_key)
            if v:
                row_levels[lvl_num] = v
                ctx_levels[lvl_num] = v
                for lower_k in [lk for lk in list(ctx_levels.keys()) if lk < lvl_num]:
                    ctx_levels.pop(lower_k, None)

        l4 = row_levels.get(4)
        l3 = row_levels.get(3)
        l2 = row_levels.get(2)
        l1 = row_levels.get(1)
        l0 = _get("level_0_account")

        # Skip pure statement divider marker rows (e.g., BS | Balance Sheet, IS | Income Statement)
        if code_up in _DIVIDER_CODES and not l2 and not l1 and not l0:
            top_lbl = (row_levels.get(4) or row_levels.get(3) or "").strip().lower()
            if not row_levels or top_lbl in ("balance sheet", "income statement", "profit and loss", "profit & loss", "statement of profit and loss"):
                continue

        deepest_row_lbl = row_levels[min(row_levels.keys())] if row_levels else None
        name = _get("account_name") or l0 or deepest_row_lbl or code
        raw_type = _get("account_type")

        top_ctx_parts = [ctx_levels[k] for k in sorted(ctx_levels.keys(), reverse=True) if k >= 4]
        default_stmt = forced_stmt
        if default_stmt is None and top_ctx_parts:
            top_low = " ".join(top_ctx_parts).lower()
            if any(k in top_low for k in ("income statement", "profit and loss", "profit & loss", "p&l")):
                default_stmt = "PL"
            elif "balance sheet" in top_low:
                default_stmt = "BS"

        ctx_parts = [row_levels.get(k) or ctx_levels.get(k) for k in sorted(set(row_levels.keys()) | set(ctx_levels.keys()), reverse=True)]
        fallback_ctx = " ".join(p for p in (*ctx_parts, name) if p)
        acc_type = _parse_account_type(raw_type, fallback_text=fallback_ctx, code=code, default_stmt=default_stmt)
        rollup = _parse_rollup(_get("rollup_operator"))

        raw_stmt = (_get("fs_statement") or "").upper()
        if forced_stmt in ("BS", "PL"):
            stmt = forced_stmt
        elif raw_stmt in ("BS", "BALANCE SHEET"):
            stmt = "BS"
        elif raw_stmt in ("PL", "P&L", "PROFIT AND LOSS", "INCOME STATEMENT", "IS"):
            stmt = "PL"
        elif default_stmt in ("BS", "PL") and acc_type not in (AccountClassification.EQUITY,):
            stmt = default_stmt
        else:
            stmt = "PL" if acc_type in (AccountClassification.INCOME, AccountClassification.EXPENSE) else "BS"

        has_any_higher = bool(row_levels)
        coa.add_item(
            COAItem(
                account_code=code,
                account_name=name,
                levels=row_levels,
                level_4=l4,
                level_3=l3,
                level_2=l2,
                level_1=l1,
                level_0_account=l0 if l0 else (None if has_any_higher else name),
                account_type=acc_type,
                rollup_operator=rollup,
                fs_statement=stmt,
            )
        )
        added += 1
    return added


class COAParser:
    """Parses uploaded Excel/CSV files into a ChartOfAccounts and validates the 2-sheet standard format."""

    @staticmethod
    def extract_workbook_sheets(file_bytes: bytes, filename: str) -> Dict[str, List[List[object]]]:
        """Reads all sheets from .xlsx, .xls, or .csv bytes into an ordered {sheet_name: rows} dict."""
        if not file_bytes:
            raise ValueError("Uploaded Chart of Accounts file is empty.")

        ext = Path(filename).suffix.lower()
        if ext not in {".xlsx", ".xls", ".csv"}:
            raise ValueError(f"Unsupported COA file format '{ext}'. Please upload .xlsx, .xls, or .csv.")

        sheets: Dict[str, List[List[object]]] = {}
        if ext == ".csv":
            import csv as _csv
            text = None
            for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
                try:
                    text = file_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                text = file_bytes.decode("utf-8-sig", errors="replace")
            sample = "\n".join(text.splitlines()[:10])
            sep = ","
            try:
                sep = _csv.Sniffer().sniff(sample, delimiters=[",", ";", "\t", "|"]).delimiter
            except Exception:
                counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
                if max(counts.values()) > 0:
                    sep = max(counts, key=counts.get)
            df = pd.read_csv(io.StringIO(text), header=None, dtype=object, sep=sep)
            sheets["CSV"] = df.where(pd.notnull(df), None).values.tolist()
            return sheets

        if ext == ".xls":
            xl = pd.ExcelFile(io.BytesIO(file_bytes))
            for sname in xl.sheet_names:
                df = xl.parse(sheet_name=sname, header=None, dtype=object)
                sheets[sname] = df.where(pd.notnull(df), None).values.tolist()
            return sheets

        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=False)
            try:
                for sname in wb.sheetnames:
                    ws = wb[sname]
                    if hasattr(ws, "reset_dimensions"):
                        try:
                            ws.reset_dimensions()
                        except Exception:
                            pass
                    grid = [list(r) for r in ws.iter_rows(values_only=True)]
                    # Forward-fill merged cells when present
                    for m_range in list(getattr(ws.merged_cells, "ranges", []) or []):
                        top_val = grid[m_range.min_row - 1][m_range.min_col - 1] if (m_range.min_row - 1 < len(grid) and m_range.min_col - 1 < len(grid[m_range.min_row - 1])) else None
                        if top_val is not None:
                            for rr in range(m_range.min_row - 1, min(m_range.max_row, len(grid))):
                                for cc in range(m_range.min_col - 1, min(m_range.max_col, len(grid[rr]))):
                                    if grid[rr][cc] is None:
                                        grid[rr][cc] = top_val
                    sheets[sname] = grid
            finally:
                wb.close()
        except Exception:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
            try:
                for sname in wb.sheetnames:
                    ws = wb[sname]
                    sheets[sname] = [list(r) for r in ws.iter_rows(values_only=True)]
            finally:
                wb.close()
        return sheets

    @staticmethod
    def inspect_standard_two_sheet_format(
        file_bytes: bytes,
        filename: str,
        sheets: Optional[Dict[str, List[List[object]]]] = None,
    ) -> Tuple[bool, List[str], Dict[str, Any]]:
        """Deterministic Quality Gate verifying whether an upload matches the recommended 2-sheet COA format.

        Supports arbitrary hierarchy depth (Level 0 .. Level N). Returns (is_standard, gate_reasons, metadata).
        """
        reasons: List[str] = []
        ext = Path(filename).suffix.lower()
        if sheets is None:
            sheets = COAParser.extract_workbook_sheets(file_bytes, filename)
        sheet_names = list(sheets.keys())

        if ext == ".csv":
            reasons.append("CSV file uses single-table structure instead of recommended 2-sheet Excel format ('Balance Sheet' & 'Profit and Loss').")
            return False, reasons, {"sheet_names": sheet_names, "sheets": sheets}

        if len(sheet_names) != 2:
            reasons.append(
                f"Expected strictly 2 worksheets ('Balance Sheet' and 'Profit and Loss'), found {len(sheet_names)} sheet(s): {', '.join(sheet_names)}."
            )
            return False, reasons, {"sheet_names": sheet_names, "sheets": sheets}

        bs_sheet = None
        pl_sheet = None
        for sname in sheet_names:
            role = _classify_sheet_role(sname)
            if role == "BS" and bs_sheet is None:
                bs_sheet = sname
            elif role == "PL" and pl_sheet is None:
                pl_sheet = sname
            else:
                reasons.append(f"Worksheet '{sname}' does not match dedicated 'Balance Sheet' or 'Profit and Loss' naming.")

        if not bs_sheet or not pl_sheet:
            if not bs_sheet:
                reasons.append("Missing dedicated 'Balance Sheet' worksheet.")
            if not pl_sheet:
                reasons.append("Missing dedicated 'Profit and Loss' worksheet.")
            return False, reasons, {"sheet_names": sheet_names, "sheets": sheets}

        parsed_counts: Dict[str, int] = {}
        seen_codes_by_sheet: Dict[str, set] = {}
        soft_warnings: List[str] = []
        schema_notes: List[str] = []
        ignored_trailing_by_sheet: Dict[str, List[str]] = {}
        for role_key, sname in (("BS", bs_sheet), ("PL", pl_sheet)):
            srows = sheets[sname]
            hdr_idx, col_map, start_row = _detect_headers_and_rows(srows)
            if hdr_idx is None or "account_code" not in col_map:
                reasons.append(f"Sheet '{sname}' is missing standard column headers (requires 'Account Code' + description/level columns).")
                continue
            hdr_row = srows[hdr_idx] if hdr_idx < len(srows) else []
            coa_cols, ignored_cols = _find_contiguous_coa_columns(hdr_row, srows[start_row:], col_map)
            if ignored_cols:
                ignored_trailing_by_sheet[sname] = [openpyxl.utils.get_column_letter(ci + 1) for ci in ignored_cols]
            for ci in coa_cols:
                has_data = any(
                    ci < len(r) and r[ci] is not None and str(r[ci]).strip() and str(r[ci]).strip().lower() != "nan"
                    for r in srows[start_row:]
                )
                if not has_data:
                    continue
                hdr_val = str(hdr_row[ci]).strip() if (ci < len(hdr_row) and hdr_row[ci] is not None) else ""
                if not hdr_val or hdr_val.lower() == "nan":
                    col_let = openpyxl.utils.get_column_letter(ci + 1)
                    msg = f"Sheet '{sname}': missing header in Column {col_let}; routed to AI Schema Architect."
                    reasons.append(msg)
                    schema_notes.append(f"{sname}!Col {col_let} (unlabeled)")
            temp_coa = ChartOfAccounts()
            cnt = _parse_sheet_rows_into_coa(temp_coa, srows, col_map, start_row, forced_stmt=role_key)
            if cnt == 0:
                reasons.append(f"Sheet '{sname}' contains no valid GL accounts.")
                continue
            seen_codes_by_sheet[role_key] = set(temp_coa.items.keys())
            for r in srows[start_row:]:
                ci = col_map.get("account_code")
                code_val = str(r[ci]).strip().upper() if (ci is not None and ci < len(r) and r[ci] is not None) else ""
                if code_val in _DIVIDER_CODES:
                    reasons.append(f"Sheet '{sname}' contains inline statement divider '{code_val}'; routing to AI Agent for clean structural extraction.")
                    break
            parsed_counts[role_key] = cnt

        overlap = seen_codes_by_sheet.get("BS", set()) & seen_codes_by_sheet.get("PL", set())
        if overlap:
            reasons.append(f"Duplicate account code(s) found across Balance Sheet and Profit & Loss sheets: {', '.join(sorted(overlap)[:5])}.")

        is_std = len(reasons) == 0 and parsed_counts.get("BS", 0) > 0 and parsed_counts.get("PL", 0) > 0
        return is_std, reasons, {
            "sheet_names": sheet_names,
            "bs_sheet": bs_sheet,
            "pl_sheet": pl_sheet,
            "sheets": sheets,
            "counts": parsed_counts,
            "soft_warnings": soft_warnings,
            "schema_notes": schema_notes,
            "ignored_trailing_by_sheet": ignored_trailing_by_sheet,
        }

    @staticmethod
    def parse_file(
        file_bytes: bytes,
        filename: str,
        sheets: Optional[Dict[str, List[List[object]]]] = None,
        inspection: Optional[Tuple[bool, List[str], Dict[str, Any]]] = None,
    ) -> ChartOfAccounts:
        """Deterministically parses standard 2-sheet Excel COA workbooks or legacy single-sheet/CSV files."""
        if sheets is None:
            sheets = COAParser.extract_workbook_sheets(file_bytes, filename)
        if inspection is not None:
            is_std, _reasons, meta = inspection
        else:
            is_std, _reasons, meta = COAParser.inspect_standard_two_sheet_format(file_bytes, filename, sheets=sheets)

        coa = ChartOfAccounts()
        if is_std:
            for role_key, sname in (("BS", meta["bs_sheet"]), ("PL", meta["pl_sheet"])):
                srows = sheets[sname]
                _hdr, col_map, start_row = _detect_headers_and_rows(srows)
                _parse_sheet_rows_into_coa(coa, srows, col_map, start_row, forced_stmt=role_key)
        else:
            sheet_names = list(sheets.keys())
            target_name = next((s for s in sheet_names if any(k in s.lower() for k in ("chart", "coa"))), sheet_names[0])
            srows = sheets[target_name]
            if not srows:
                raise ValueError("Uploaded Chart of Accounts sheet contains no rows.")
            _hdr, col_map, start_row = _detect_headers_and_rows(srows)
            if "account_code" not in col_map:
                raise ValueError(
                    "Could not identify an 'Account Code' (or 'GL Code') column in the uploaded Chart of Accounts."
                )
            _parse_sheet_rows_into_coa(coa, srows, col_map, start_row, forced_stmt=None)

        if not coa.items:
            raise ValueError("No valid GL accounts found in the uploaded Chart of Accounts file.")
        return coa

    @staticmethod
    def generate_template_bytes(coa: Optional[ChartOfAccounts] = None) -> bytes:
        """Generates the standardized 2-sheet Excel COA template ('Balance Sheet' & 'Profit and Loss').

        - When `coa` is None: generates the onboarding template with Level 6 down to Level 0 columns
          (supporting Level 7+ dynamically if added).
        - When `coa` is provided: exports the company's existing Chart of Accounts preserving all its
          levels (Level N .. Level 0) for round-trip editing and deterministic re-upload.
        """
        from openpyxl.comments import Comment

        wb = openpyxl.Workbook()
        header_fill = PatternFill(start_color="00338D", end_color="00338D", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=10)

        max_lvl = max(3, coa.max_level()) if coa is not None else 6
        level_headers = [f"Level {lvl}" for lvl in range(max_lvl, 0, -1)]
        headers = (
            ["Account Code", "Account Name", "Account Type"]
            + level_headers
            + ["Level 0", "Rollup Operator"]
        )
        col_widths = [16, 30, 14] + [22 for _ in level_headers] + [28, 16]

        def _populate_sheet(ws: Any, sheet_title: str, data_rows: List[List[str]]) -> None:
            ws.title = sheet_title
            ws.append(headers)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="left", vertical="center")
            ws.cell(row=1, column=1).comment = Comment(
                "Keep fixed column headers unchanged (Account Code, Account Name, Account Type, Level N..Level 0, Rollup Operator). "
                "You may add higher levels (e.g. Level 7, Level 8) to the left of the highest Level column if needed.",
                "FS Conso",
            )
            ws.freeze_panes = "A2"
            for row_data in data_rows:
                ws.append([_escape_formula_cell(v) for v in row_data])
            for idx, width in enumerate(col_widths, start=1):
                ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = width

        if coa is not None:
            bs_rows: List[List[str]] = []
            pl_rows: List[List[str]] = []
            for it in coa.items.values():
                lvls = it.get_levels_map()
                lvl_cells = [lvls.get(lvl, "") for lvl in range(max_lvl, 0, -1)]
                row = (
                    [
                        it.account_code,
                        it.account_name,
                        it.account_type.value if hasattr(it.account_type, "value") else str(it.account_type),
                    ]
                    + lvl_cells
                    + [
                        it.level_0_account or "",
                        it.rollup_operator.value if hasattr(it.rollup_operator, "value") else str(it.rollup_operator),
                    ]
                )
                if (it.fs_statement or "").strip().upper() == "PL":
                    pl_rows.append(row)
                else:
                    bs_rows.append(row)
        else:
            # Blank onboarding template with Level 6 .. Level 0 sample structure
            pad_6_4 = ["", "", ""]  # Level 6, Level 5, Level 4 (optional higher levels)
            bs_rows = [
                ["A110101", "Land & Buildings", "Asset"] + pad_6_4 + ["Assets", "Non-Current Assets", "Property, Plant & Equipment", "Land & Buildings", "Addition"],
                ["A120301", "Trade Receivables - Domestic", "Asset"] + pad_6_4 + ["Assets", "Current Assets", "Trade Receivables", "Trade Receivables - Domestic", "Addition"],
                ["A120401", "Cash and Cash Equivalents", "Asset"] + pad_6_4 + ["Assets", "Current Assets", "Cash and Bank Balances", "Cash and Cash Equivalents", "Addition"],
                ["L320301", "Trade Payables - Vendors", "Liability"] + pad_6_4 + ["Liabilities", "Current Liabilities", "Trade Payables", "Trade Payables - Vendors", "Addition"],
                ["E210101", "Equity Share Capital", "Equity"] + pad_6_4 + ["Equity", "Shareholders' Equity", "Share Capital", "Equity Share Capital", "Addition"],
            ]
            pl_rows = [
                ["I410101", "Hospital & Service Revenue", "Income"] + pad_6_4 + ["Income", "Operating Revenue", "Revenue from Operations", "Hospital & Service Revenue", "Addition"],
                ["X510101", "Direct Operating Supplies", "Expense"] + pad_6_4 + ["Expenses", "Operating Expenses", "Cost of Services", "Direct Operating Supplies", "Addition"],
            ]

        bs_ws = wb.active
        _populate_sheet(bs_ws, "Balance Sheet", bs_rows)

        pl_ws = wb.create_sheet("Profit and Loss")
        _populate_sheet(pl_ws, "Profit and Loss", pl_rows)

        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()
