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
    "level_4": ("level 4", "level_4", "l4"),
    "level_3": ("level 3", "level_3", "l3", "statement group", "major group"),
    "level_2": ("level 2", "level_2", "l2", "sub group", "subgroup"),
    "level_1": ("level 1", "level_1", "l1", "fs line", "line item"),
    "level_0_account": ("level 0", "level_0", "level_0_account", "l0"),
    "rollup_operator": ("rollup operator", "rollup_operator", "rollup", "operator", "sign"),
}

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
    return re.sub(r"\s+", " ", str(val).replace("_", " ").strip().lower())


def _match_header_field(header_text: object) -> Optional[str]:
    norm = _norm_header(header_text)
    if not norm:
        return None
    for field, aliases in _HEADER_SYNONYMS.items():
        if norm in aliases:
            return field
    for field, aliases in _HEADER_SYNONYMS.items():
        if any(alias in norm for alias in aliases if len(alias) > 3):
            return field
    return None


def _classify_sheet_role(sheet_name: str) -> Optional[str]:
    norm = _norm_header(sheet_name)
    if norm in _BS_SHEET_ALIASES:
        return "BS"
    if norm in _PL_SHEET_ALIASES:
        return "PL"
    return None


def _parse_account_type(
    raw_val: Optional[str],
    fallback_text: str = "",
    code: str = "",
    default_stmt: Optional[str] = None,
) -> AccountClassification:
    raw = (raw_val or "").strip().lower()
    if raw:
        if any(k in raw for k in ("exp", "cost", "cogs")):
            return AccountClassification.EXPENSE
        if any(k in raw for k in ("inc", "rev", "sales", "turnover")):
            return AccountClassification.INCOME
        if any(k in raw for k in ("liab", "payable", "debt", "borrowing", "provision")):
            return AccountClassification.LIABILITY
        if any(k in raw for k in ("equity", "capital", "reserve", "retained", "nci", "oci", "comprehensive")):
            return AccountClassification.EQUITY
        if any(k in raw for k in ("asset", "receivable", "cash", "bank", "inventory", "ppe", "goodwill")):
            return AccountClassification.ASSET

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
    if any(k in combined for k in ("other comprehensive", "oci", "fctr", "translation reserve", "equity", "share capital", "retained earnings")):
        return AccountClassification.EQUITY
    if any(k in combined for k in ("written back", "revenue", "other income", "sales", "turnover", "gain on")):
        return AccountClassification.INCOME
    if any(k in combined for k in ("income tax", "current tax", "deferred tax", "expense", "cost", "cogs", "depreciation", "amort", "salary", "wages", "rent", "interest on")):
        return AccountClassification.EXPENSE
    if any(k in combined for k in ("liab", "payable", "debt", "borrowing", "provision")):
        return AccountClassification.LIABILITY
    if any(k in combined for k in ("inc", "gain", "profit for the year", "income statement", "profit and loss")):
        return AccountClassification.INCOME
    if "tax" in combined:
        return AccountClassification.EXPENSE
    if any(k in combined for k in ("capital", "reserve", "retained", "nci")):
        return AccountClassification.EQUITY
    if any(k in combined for k in ("asset", "receivable", "cash", "bank", "inventory", "ppe", "goodwill")):
        return AccountClassification.ASSET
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

    for idx, row in enumerate(rows[:15]):
        candidate: Dict[str, int] = {}
        for col_i, cell in enumerate(row):
            field = _match_header_field(cell)
            if field and field not in candidate:
                candidate[field] = col_i
        score = len(candidate)
        if "account_code" in candidate and ("account_name" in candidate or "level_0_account" in candidate or "level_1" in candidate):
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


def _parse_sheet_rows_into_coa(
    coa: ChartOfAccounts,
    rows: List[List[object]],
    col_map: Dict[str, int],
    start_row: int,
    forced_stmt: Optional[str] = None,
) -> int:
    added = 0
    ctx_l4: Optional[str] = None
    ctx_l3: Optional[str] = None
    ctx_l2: Optional[str] = None
    ctx_l1: Optional[str] = None

    for row in rows[start_row:]:
        def _get(field: str) -> Optional[str]:
            ci = col_map.get(field)
            if ci is None or ci >= len(row):
                return None
            val = row[ci]
            if val is None:
                return None
            s = str(val).strip()
            return s if s and s.lower() != "nan" else None

        code = _get("account_code")
        if not code:
            continue
        if re.fullmatch(r"\d+\.0", code):
            code = code[:-2]

        l4 = _get("level_4")
        l3 = _get("level_3")
        l2 = _get("level_2")
        l1 = _get("level_1")
        l0 = _get("level_0_account")
        if l4:
            ctx_l4 = l4
            ctx_l3 = None
            ctx_l2 = None
            ctx_l1 = None
        if l3:
            ctx_l3 = l3
            ctx_l2 = None
            ctx_l1 = None
        if l2:
            ctx_l2 = l2
            ctx_l1 = None
        if l1:
            ctx_l1 = l1

        # Skip pure statement divider marker rows (e.g., BS | Balance Sheet, IS | Income Statement)
        if code.strip().upper() in _DIVIDER_CODES and not l3 and not l2 and not l1 and not l0:
            if not ctx_l4 and l4:
                ctx_l4 = l4
            continue

        name = _get("account_name") or l0 or l1 or l2 or l3 or l4 or code
        raw_type = _get("account_type")
        active_l4 = l4 or ctx_l4
        default_stmt = forced_stmt
        if default_stmt is None and active_l4:
            l4_low = active_l4.lower()
            if any(k in l4_low for k in ("income statement", "profit and loss", "profit & loss", "p&l")):
                default_stmt = "PL"
            elif "balance sheet" in l4_low:
                default_stmt = "BS"

        fallback_ctx = " ".join(p for p in (active_l4, l3 or ctx_l3, l2 or ctx_l2, l1 or ctx_l1, name) if p)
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

        coa.add_item(
            COAItem(
                account_code=code,
                account_name=name,
                level_4=l4,
                level_3=l3,
                level_2=l2,
                level_1=l1,
                level_0_account=l0 if l0 else (None if (l1 or l2 or l3 or l4) else name),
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
            df = pd.read_csv(io.BytesIO(file_bytes), header=None, dtype=object)
            sheets["CSV"] = df.where(pd.notnull(df), None).values.tolist()
            return sheets

        if ext == ".xls":
            xl = pd.ExcelFile(io.BytesIO(file_bytes))
            for sname in xl.sheet_names:
                df = xl.parse(sheet_name=sname, header=None, dtype=object)
                sheets[sname] = df.where(pd.notnull(df), None).values.tolist()
            return sheets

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
        file_bytes: bytes, filename: str
    ) -> Tuple[bool, List[str], Dict[str, Any]]:
        """Deterministic Quality Gate verifying whether an upload matches the recommended 2-sheet COA format.

        Returns (is_standard, gate_reasons, metadata).
        """
        reasons: List[str] = []
        ext = Path(filename).suffix.lower()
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

        # Validate structure and clean separation on each sheet
        parsed_counts: Dict[str, int] = {}
        for role_key, sname in (("BS", bs_sheet), ("PL", pl_sheet)):
            srows = sheets[sname]
            hdr_idx, col_map, start_row = _detect_headers_and_rows(srows)
            if hdr_idx is None or "account_code" not in col_map:
                reasons.append(f"Sheet '{sname}' is missing standard column headers (requires 'Account Code' + description/level columns).")
                continue
            if "level_4" in col_map:
                reasons.append(f"Sheet '{sname}' contains a 'Level 4' hierarchy column requiring dynamic AI normalization.")
                continue
            # Ensure no inline divider rows (BS/IS/P&L) or mismatched account classifications
            temp_coa = ChartOfAccounts()
            cnt = _parse_sheet_rows_into_coa(temp_coa, srows, col_map, start_row, forced_stmt=role_key)
            if cnt == 0:
                reasons.append(f"Sheet '{sname}' contains no valid GL accounts.")
                continue
            # Check for obvious mixed statement leakage on raw rows
            for r in srows[start_row:]:
                ci = col_map.get("account_code")
                code_val = str(r[ci]).strip().upper() if (ci is not None and ci < len(r) and r[ci] is not None) else ""
                if code_val in _DIVIDER_CODES:
                    reasons.append(f"Sheet '{sname}' contains inline statement divider '{code_val}'; routing to AI Agent for clean structural extraction.")
                    break
            parsed_counts[role_key] = cnt

        is_std = len(reasons) == 0 and parsed_counts.get("BS", 0) > 0 and parsed_counts.get("PL", 0) > 0
        return is_std, reasons, {
            "sheet_names": sheet_names,
            "bs_sheet": bs_sheet,
            "pl_sheet": pl_sheet,
            "sheets": sheets,
            "counts": parsed_counts,
        }

    @staticmethod
    def parse_file(file_bytes: bytes, filename: str) -> ChartOfAccounts:
        """Deterministically parses standard 2-sheet Excel COA workbooks or legacy single-sheet/CSV files."""
        sheets = COAParser.extract_workbook_sheets(file_bytes, filename)
        is_std, _reasons, meta = COAParser.inspect_standard_two_sheet_format(file_bytes, filename)

        coa = ChartOfAccounts()
        if is_std:
            for role_key, sname in (("BS", meta["bs_sheet"]), ("PL", meta["pl_sheet"])):
                srows = sheets[sname]
                _hdr, col_map, start_row = _detect_headers_and_rows(srows)
                _parse_sheet_rows_into_coa(coa, srows, col_map, start_row, forced_stmt=role_key)
        else:
            # Deterministic single-sheet/best-match fallback (used for legacy/direct callers)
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
    def generate_template_bytes() -> bytes:
        """Generates the standardized 2-sheet Excel COA template ('Balance Sheet' & 'Profit and Loss')."""
        wb = openpyxl.Workbook()
        header_fill = PatternFill(start_color="00338D", end_color="00338D", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=10)
        headers = [
            "Account Code",
            "Account Name",
            "Account Type",
            "Level 3",
            "Level 2",
            "Level 1",
            "Level 0",
            "Rollup Operator",
        ]
        col_widths = [16, 30, 14, 18, 24, 28, 28, 16]

        def _populate_sheet(ws: Any, sheet_title: str, sample_rows: List[List[str]]) -> None:
            ws.title = sheet_title
            ws.append(headers)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="left", vertical="center")
            for row_data in sample_rows:
                ws.append(row_data)
            for idx, width in enumerate(col_widths, start=1):
                ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = width

        bs_ws = wb.active
        _populate_sheet(
            bs_ws,
            "Balance Sheet",
            [
                ["A110101", "Land & Buildings", "Asset", "Assets", "Non-Current Assets", "Property, Plant & Equipment", "Land & Buildings", "Addition"],
                ["A120301", "Trade Receivables - Domestic", "Asset", "Assets", "Current Assets", "Trade Receivables", "Trade Receivables - Domestic", "Addition"],
                ["A120401", "Cash and Cash Equivalents", "Asset", "Assets", "Current Assets", "Cash and Bank Balances", "Cash and Cash Equivalents", "Addition"],
                ["L320301", "Trade Payables - Vendors", "Liability", "Liabilities", "Current Liabilities", "Trade Payables", "Trade Payables - Vendors", "Addition"],
                ["E210101", "Equity Share Capital", "Equity", "Equity", "Shareholders' Equity", "Share Capital", "Equity Share Capital", "Addition"],
            ],
        )

        pl_ws = wb.create_sheet("Profit and Loss")
        _populate_sheet(
            pl_ws,
            "Profit and Loss",
            [
                ["I410101", "Hospital & Service Revenue", "Income", "Income", "Operating Revenue", "Revenue from Operations", "Hospital & Service Revenue", "Addition"],
                ["X510101", "Direct Operating Supplies", "Expense", "Expenses", "Operating Expenses", "Cost of Services", "Direct Operating Supplies", "Addition"],
            ],
        )

        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()
