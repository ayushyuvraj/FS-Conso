"""Hybrid Balance Sheet & Profit and Loss Ingestor + Two-Path Line Alignment Engine.

Extracts single- or multi-period financial statements from Excel (.xlsx/.xlsm/.xls), CSV,
digital PDFs, and scanned PDFs/Images, normalizes source scales to base Units, captures
reported totals for reconciliation verification, and aligns lines using Two-Path provenance
(Deterministic exact match vs Gemini AI Agent semantic match) with section conflict detection.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pandas as pd
from PIL import Image

from fs_conso.config import config
from fs_conso.core.multi_period_manager import MultiPeriodManager
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.denomination import (
    get_denomination_factor,
    get_denomination_label,
    normalize_denomination,
)
from fs_conso.models.multi_period import (
    BS_SECTION_META,
    PL_SECTION_META,
    StatementKind,
    UploadedStatementData,
    UploadedStatementLine,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_ROWS = 400
MAX_COLS = 45

# Build Canonical Statement Line Catalogs directly from FinancialStatementBuilder
_BS_CANONICAL_SPECS: List[Tuple[str, str, str]] = [
    ("PPE", "Property, plant and equipment", "H_NCA"),
    ("ROU", "Right-of-use assets", "H_NCA"),
    ("INTANGIBLE", "Intangible assets & Goodwill", "H_NCA"),
    ("INVESTMENTS", "Financial assets - Investments", "H_NCA"),
    ("OTHER_NCA", "Other non-current assets", "H_NCA"),
    ("INVENTORIES", "Inventories", "H_CA"),
    ("RECEIVABLES", "Trade receivables", "H_CA"),
    ("CASH", "Cash and cash equivalents", "H_CA"),
    ("OTHER_CA", "Other current financial assets", "H_CA"),
    ("OTHER_CURRENT", "Other current assets", "H_CA"),
    ("EQUITY_CAPITAL", "Equity share capital", "H_EQUITY"),
    ("OTHER_EQUITY", "Other equity & reserves", "H_EQUITY"),
    ("FCTR", "Foreign currency translation reserve (FCTR)", "H_EQUITY"),
    ("NCI", "Non-controlling interests (NCI)", "H_EQUITY"),
    ("NC_BORROWINGS", "Borrowings", "H_NCL"),
    ("NC_LEASE", "Lease liabilities", "H_NCL"),
    ("NC_PROVISIONS", "Provisions & other liabilities", "H_NCL"),
    ("C_BORROWINGS", "Borrowings", "H_CL"),
    ("PAYABLES", "Trade payables", "H_CL"),
    ("C_LEASE", "Lease liabilities", "H_CL"),
    ("C_OTHER_FL", "Other financial liabilities", "H_CL"),
    ("C_OTHER_LIAB", "Other current liabilities & provisions", "H_CL"),
]

_PL_CANONICAL_SPECS: List[Tuple[str, str, str]] = [
    ("REV_OPS", "Revenue from operations", "H_INC"),
    ("OTHER_INC", "Other income", "H_INC"),
    ("OP_EXP", "Cost of materials & operating supplies", "H_EXP"),
    ("EMP_EXP", "Employee benefits expense", "H_EXP"),
    ("FIN_EXP", "Finance costs", "H_EXP"),
    ("DEP_EXP", "Depreciation and amortization expense", "H_EXP"),
    ("OTH_EXP", "Other operating expenses", "H_EXP"),
    ("TAX_EXP", "Tax Expense", "H_TAX"),
    ("PAT_NCI", "Non-controlling interests", "H_ATTR"),
    ("PAT_OWNERS", "Owners of the Parent Company", "H_ATTR"),
]


def _normalize_title(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    # Strip leading Roman numerals / single-letter / numeric section indices like "I.", "A.", "1.", "(a)", "a)"
    s = re.sub(r"^\s*(?:[IVX]+|[A-Za-z]|\d+)\.\s*", "", s)
    s = re.sub(r"^\s*\([a-zA-Z0-9]+\)\s*", "", s)
    s = re.sub(r"^\s*[a-zA-Z]\)\s*", "", s)
    s = re.sub(r"[^a-zA-Z0-9\s&/-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _parse_number(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s:
        return None
    if s in ("-", "—", "–", "nil", "NIL", "Nil", "N/A", "n/a"):
        return 0.0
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
        v = float(s)
        return -v if neg else v
    except ValueError:
        return None


def _detect_scale_from_text(text: str) -> Optional[str]:
    low = (text or "").lower()
    if not low:
        return None
    if any(k in low for k in ("ten crore", "10 crore", "10 cr")):
        return "ten_crores"
    if any(k in low for k in ("in crore", "crores", "₹ cr", "inr cr", "(cr")):
        return "crore"
    if any(k in low for k in ("in lakh", "lakhs", "lacs", "₹ lakh", "inr lakh")):
        return "lakh"
    if any(k in low for k in ("in million", "millions", "mn)")):
        return "million"
    if any(k in low for k in ("in thousand", "thousands", "'000", "000s")):
        return "thousand"
    return None


def _detect_section_key(label: str, statement_type: StatementKind) -> Optional[str]:
    norm = _normalize_title(label)
    if not norm:
        return None
    # Never classify canonical detail lines (e.g. "Other non-current assets", "Other income") as section headers
    if norm.startswith("other "):
        return None
    if statement_type == "BS":
        if norm in ("non current assets", "non-current assets", "fixed assets", "noncurrent assets"):
            return "H_NCA"
        if norm in ("current assets",):
            return "H_CA"
        if norm in ("non current liabilities", "non-current liabilities", "long term liabilities", "noncurrent liabilities"):
            return "H_NCL"
        if norm in ("current liabilities", "short term liabilities"):
            return "H_CL"
        if norm in ("equity", "shareholders funds", "shareholders equity", "equity and reserves"):
            return "H_EQUITY"
        return None
    else:
        if norm in ("income", "revenue", "incomes"):
            return "H_INC"
        if norm in ("expenses", "expense", "expenditure"):
            return "H_EXP"
        if norm.startswith("attributable to"):
            return "H_ATTR"
        return None


def _detect_total_key(label: str, statement_type: StatementKind) -> Optional[str]:
    norm = _normalize_title(label)
    if not norm:
        return None
    if statement_type == "BS":
        if "total non current assets" in norm or "total non-current assets" in norm:
            return "SUM_NCA"
        if "total current assets" in norm and "non" not in norm:
            return "SUM_CA"
        if norm in ("total assets", "assets total"):
            return "TOTAL_ASSETS"
        if norm in ("total equity", "total shareholders equity"):
            return "SUM_EQUITY"
        if "total non current liabilities" in norm or "total non-current liabilities" in norm:
            return "SUM_NCL"
        if "total current liabilities" in norm and "non" not in norm:
            return "SUM_CL"
        if norm in ("total liabilities",):
            return "TOTAL_LIAB"
        if "total equity and liabilities" in norm or "total liabilities and equity" in norm:
            return "TOTAL_EQUITY_LIAB"
    else:
        if norm in ("total income", "total revenue", "total income i ii"):
            return "TOTAL_INCOME"
        if norm in ("total expenses", "total expenditure", "total expenses iv"):
            return "TOTAL_EXP"
        if "profit before tax" in norm or norm == "pbt":
            return "PBT"
        if (
            "profit for the period" in norm
            or "profit for the year" in norm
            or "profit loss for the year" in norm
            or "profit after tax" in norm
            or norm == "pat"
        ):
            return "PAT"
    return None


def _is_super_header_only(label: str, statement_type: StatementKind) -> bool:
    norm = _normalize_title(label)
    if statement_type == "BS":
        return norm in (
            "assets",
            "equity and liabilities",
            "liabilities",
            "balance sheet",
            "consolidated balance sheet",
            "line item",
            "particulars",
        )
    return norm in (
        "statement of profit and loss",
        "profit and loss",
        "consolidated statement of profit and loss",
        "income statement",
        "line item",
        "particulars",
    )


def _infer_statement_kind_from_rows(rows: List[List[Any]], title_hint: str = "") -> StatementKind:
    text = (title_hint or "").lower() + " " + " ".join(
        str(r[0] or "").lower() for r in rows[:45] if r and r[0] is not None
    )
    bs_hits = sum(
        1 for kw in ("assets", "non-current assets", "current assets", "equity", "liabilities", "trade payables", "inventories")
        if kw in text
    )
    pl_hits = sum(
        1 for kw in ("revenue", "other income", "expenses", "profit before tax", "tax expense", "employee benefits", "finance costs")
        if kw in text
    )
    return "PL" if pl_hits > bs_hits else "BS"


def _is_note_or_ignored_col(header_text: str) -> bool:
    h = _normalize_title(header_text)
    if not h:
        return False
    if h in ("note", "notes", "note no", "sch", "schedule", "sr", "sr no", "s no", "sl no", "code", "gl code", "account code"):
        return True
    if any(k in h for k in ("variance", "change", "diff", "%", "pct", "elim")):
        return True
    return False


def _looks_like_entity_breakdown_sheet(headers: List[str]) -> Optional[int]:
    """Detects if a sheet is a Step 7 / Conso.xlsx multi-entity export; returns index of Consolidated Net col."""
    norm_headers = [_normalize_title(h) for h in headers]
    has_total_entities = any(h in ("total entities", "total eliminations", "elim total") for h in norm_headers)
    has_elim = any("elim" in h for h in norm_headers)
    if has_total_entities or has_elim:
        for idx, h in enumerate(norm_headers):
            if h in ("consolidated net", "net total", "consolidated"):
                return idx
        for idx, h in enumerate(norm_headers):
            if h == "consolidation":
                return idx
    return None


def _extract_period_label_from_title(text: str) -> str:
    if not text:
        return ""
    m = re.search(
        r"(?:as at|as on|for (?:the )?(?:year|period|quarter|month) ended)\s*[:\-]?\s*([A-Za-z0-9,\-\/\s]+)",
        text,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1).strip(" .:-")
        return candidate[:40]
    return ""


class MultiPeriodIngestor:
    """Hybrid statement parser and Two-Path line alignment engine for Method 1 uploads."""

    @classmethod
    def get_canonical_catalog(cls, statement_type: StatementKind) -> List[Dict[str, Any]]:
        specs = _BS_CANONICAL_SPECS if statement_type == "BS" else _PL_CANONICAL_SPECS
        sec_meta = BS_SECTION_META if statement_type == "BS" else PL_SECTION_META
        return [
            {
                "tag": tag,
                "title": title,
                "section_key": sec_key,
                "section_label": sec_meta[sec_key]["label"],
                "nature": sec_meta[sec_key]["nature"],
            }
            for tag, title, sec_key in specs
        ]

    @classmethod
    def preview_upload(
        cls,
        file_bytes: bytes,
        filename: str,
        statement_type_hint: str = "AUTO",  # "AUTO" | "BS" | "PL" | "BOTH"
        sheet_name: Optional[str] = None,
        source_scale: str = "auto",
        period_label_override: Optional[str] = None,
        cutoff_date_override: Optional[str] = None,
        existing_custom_lines: Optional[List[Dict[str, Any]]] = None,
        use_ai: bool = True,
    ) -> Dict[str, Any]:
        """Parses an uploaded file, detects sheets & periods, aligns lines, and returns HITL preview."""
        t0 = time.perf_counter()
        if not file_bytes:
            raise ValueError("Uploaded file is empty.")
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError("File exceeds 15 MB upload limit.")

        safe_name = Path(filename or "upload").name
        ext = Path(safe_name).suffix.lower()
        hint_upper = str(statement_type_hint or "AUTO").strip().upper()

        extracted_sheets: List[Dict[str, Any]] = []
        available_sheets: List[str] = []
        source_type = "EXCEL"
        extraction_method = "DETERMINISTIC"
        token_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        if ext in (".xlsx", ".xlsm", ".xls"):
            available_sheets, extracted_sheets = cls._extract_excel_sheets(
                file_bytes=file_bytes,
                ext=ext,
                sheet_name=sheet_name,
                statement_type_hint=hint_upper,
            )
        elif ext == ".csv":
            source_type = "CSV"
            extracted_sheets = cls._extract_csv_sheets(file_bytes, safe_name, hint_upper)
        elif ext == ".pdf":
            source_type = "PDF"
            extracted_sheets, extraction_method, tok = cls._extract_pdf_sheets(
                file_bytes, safe_name, hint_upper, use_ai=use_ai
            )
            token_usage = tok
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            source_type = "IMAGE"
            mime_map = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
            }
            extracted_sheets, extraction_method, tok = cls._extract_gemini_statements(
                file_bytes=file_bytes,
                mime_type=mime_map.get(ext, "image/png"),
                source_type="IMAGE",
                filename=safe_name,
                statement_type_hint=hint_upper,
            )
            token_usage = tok
        else:
            raise ValueError(
                f"Unsupported format '{ext}'. Supported formats: .xlsx, .xls, .csv, .pdf, .png, .jpg, .jpeg, .webp"
            )

        if not extracted_sheets:
            raise ValueError(f"Could not detect any Balance Sheet or Profit & Loss tables inside '{safe_name}'.")

        # Align and reconcile each extracted statement + period column
        statement_previews: List[Dict[str, Any]] = []
        total_ai_calls = 0

        for sheet_blk in extracted_sheets:
            stmt_kind: StatementKind = sheet_blk["statement_type"]
            raw_rows: List[List[Any]] = sheet_blk["rows"]
            banner_text: str = sheet_blk.get("banner_text", "")

            # Scale detection & normalization
            detected_scale = sheet_blk.get("detected_scale") or _detect_scale_from_text(banner_text) or "units"
            eff_scale_raw = detected_scale if (not source_scale or source_scale.strip().lower() == "auto") else source_scale
            norm_scale = normalize_denomination(eff_scale_raw)
            scale_factor = get_denomination_factor(norm_scale)

            parsed_cols = cls._parse_tabular_statement(
                raw_rows=raw_rows,
                statement_type=stmt_kind,
                banner_text=banner_text,
                period_label_override=period_label_override,
                cutoff_date_override=cutoff_date_override,
                fallback_label=Path(safe_name).stem,
            )

            for col_data in parsed_cols:
                lines, match_tok, ai_err = cls._align_statement_lines(
                    raw_lines=col_data["raw_lines"],
                    statement_type=stmt_kind,
                    scale_factor=scale_factor,
                    existing_custom_lines=existing_custom_lines or [],
                    use_ai=use_ai,
                )
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    token_usage[k] += int(match_tok.get(k, 0))
                if match_tok.get("total_tokens", 0) > 0:
                    total_ai_calls += 1

                reported_totals_raw = {
                    k: round(float(v), 2)
                    for k, v in (col_data["reported_totals"] or {}).items()
                }
                reported_totals = {
                    k: round(v * scale_factor, 2)
                    for k, v in reported_totals_raw.items()
                }
                recon = cls.compute_reconciliation_check(
                    lines=lines,
                    reported_totals=reported_totals,
                    statement_type=stmt_kind,
                )

                statement_previews.append({
                    "preview_id": f"{stmt_kind}_{len(statement_previews) + 1}",
                    "statement_type": stmt_kind,
                    "sheet_name": sheet_blk.get("sheet_name") or "",
                    "period_label": col_data["period_label"],
                    "cutoff_date": col_data["cutoff_date"],
                    "source_filename": safe_name,
                    "source_type": source_type,
                    "extraction_method": extraction_method,
                    "source_scale": norm_scale,
                    "detected_scale": detected_scale,
                    "scale_factor": scale_factor,
                    "scale_label": get_denomination_label(norm_scale),
                    "reported_totals": reported_totals,
                    "reported_totals_raw": reported_totals_raw,
                    "lines": [ln.model_dump(mode="json") for ln in lines],
                    "reconciliation": recon,
                    "ai_error": ai_err,
                })

        if not statement_previews:
            raise ValueError(f"No numeric Balance Sheet or P&L columns detected in '{safe_name}'.")

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "success": True,
            "source_filename": safe_name,
            "source_type": source_type,
            "extraction_method": extraction_method,
            "available_sheets": available_sheets,
            "selected_sheet": sheet_name,
            "statements": statement_previews,
            "token_usage": token_usage,
            "latency_ms": elapsed_ms,
        }

    @classmethod
    def _extract_excel_sheets(
        cls,
        file_bytes: bytes,
        ext: str,
        sheet_name: Optional[str],
        statement_type_hint: str,
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        sheets_out: List[Dict[str, Any]] = []
        sheet_names: List[str] = []

        if ext in (".xlsx", ".xlsm"):
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
            try:
                sheet_names = list(wb.sheetnames)
                if not sheet_names:
                    raise ValueError("Uploaded workbook contains no worksheets.")
                targets = cls._select_target_sheets(sheet_names, sheet_name, statement_type_hint)
                for sname, inferred_kind in targets:
                    ws = wb[sname]
                    rows = [list(r[:MAX_COLS]) for _, r in zip(range(MAX_ROWS), ws.iter_rows(values_only=True))]
                    rows = cls._trim_empty_rows_cols(rows)
                    if not rows:
                        continue
                    banner = " ".join(str(c or "") for r in rows[:4] for c in r[:6] if c is not None)
                    kind: StatementKind = (
                        inferred_kind
                        if inferred_kind in ("BS", "PL")
                        else (
                            statement_type_hint
                            if statement_type_hint in ("BS", "PL")
                            else _infer_statement_kind_from_rows(rows, f"{sname} {banner}")
                        )
                    )
                    sheets_out.append({
                        "sheet_name": sname,
                        "statement_type": kind,
                        "rows": rows,
                        "banner_text": banner,
                    })
            finally:
                wb.close()
        else:
            xl = pd.ExcelFile(io.BytesIO(file_bytes))
            sheet_names = list(xl.sheet_names)
            targets = cls._select_target_sheets(sheet_names, sheet_name, statement_type_hint)
            for sname, inferred_kind in targets:
                df = xl.parse(sname, header=None).iloc[:MAX_ROWS, :MAX_COLS]
                rows = df.where(pd.notnull(df), None).values.tolist()
                rows = cls._trim_empty_rows_cols(rows)
                if not rows:
                    continue
                banner = " ".join(str(c or "") for r in rows[:4] for c in r[:6] if c is not None)
                kind = (
                    inferred_kind
                    if inferred_kind in ("BS", "PL")
                    else (
                        statement_type_hint
                        if statement_type_hint in ("BS", "PL")
                        else _infer_statement_kind_from_rows(rows, f"{sname} {banner}")
                    )
                )
                sheets_out.append({
                    "sheet_name": sname,
                    "statement_type": kind,
                    "rows": rows,
                    "banner_text": banner,
                })

        return sheet_names, sheets_out

    @staticmethod
    def _select_target_sheets(
        sheet_names: List[str],
        sheet_name: Optional[str],
        statement_type_hint: str,
    ) -> List[Tuple[str, Optional[StatementKind]]]:
        if sheet_name:
            matched = next((s for s in sheet_names if s.strip().lower() == sheet_name.strip().lower()), None)
            if matched:
                return [(matched, statement_type_hint if statement_type_hint in ("BS", "PL") else None)]

        if len(sheet_names) == 1:
            return [(sheet_names[0], statement_type_hint if statement_type_hint in ("BS", "PL") else None)]

        bs_sheet = None
        pl_sheet = None
        for s in sheet_names:
            sl = s.lower().strip()
            if sl in ("balance_sheet", "balance sheet", "bs") or ("balance" in sl and "sheet" in sl):
                if not bs_sheet:
                    bs_sheet = s
            elif (
                sl in ("profit_and_loss", "profit and loss", "p&l", "pl", "income_statement", "income statement")
                or ("profit" in sl and "loss" in sl)
                or ("income" in sl and "statement" in sl)
            ):
                if not pl_sheet:
                    pl_sheet = s

        selected: List[Tuple[str, Optional[StatementKind]]] = []
        if statement_type_hint == "BS" and bs_sheet:
            return [(bs_sheet, "BS")]
        if statement_type_hint == "PL" and pl_sheet:
            return [(pl_sheet, "PL")]
        if bs_sheet:
            selected.append((bs_sheet, "BS"))
        if pl_sheet and pl_sheet != bs_sheet:
            selected.append((pl_sheet, "PL"))
        if selected:
            return selected

        # Fallback: inspect first sheet
        return [(sheet_names[0], statement_type_hint if statement_type_hint in ("BS", "PL") else None)]

    @classmethod
    def _extract_csv_sheets(
        cls,
        file_bytes: bytes,
        filename: str,
        statement_type_hint: str,
    ) -> List[Dict[str, Any]]:
        text = file_bytes.decode("utf-8-sig", errors="replace")
        lines = [ln for ln in text.splitlines() if ln.strip()][:MAX_ROWS]
        if not lines:
            raise ValueError("Uploaded CSV file is empty.")
        sample = "\n".join(lines[:10])
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=[",", ";", "\t", "|"]).delimiter
        except Exception:
            counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
            delimiter = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
        rows = cls._trim_empty_rows_cols(list(csv.reader(lines, delimiter=delimiter)))
        banner = " ".join(str(c or "") for r in rows[:4] for c in r[:6] if c is not None)
        kind: StatementKind = (
            statement_type_hint
            if statement_type_hint in ("BS", "PL")
            else _infer_statement_kind_from_rows(rows, f"{filename} {banner}")
        )
        return [{"sheet_name": filename, "statement_type": kind, "rows": rows, "banner_text": banner}]

    @classmethod
    def _extract_pdf_sheets(
        cls,
        file_bytes: bytes,
        filename: str,
        statement_type_hint: str,
        use_ai: bool = True,
    ) -> Tuple[List[Dict[str, Any]], str, Dict[str, int]]:
        zero_tok = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        # 1. Try deterministic pdfplumber first
        try:
            import pdfplumber

            blocks: List[Dict[str, Any]] = []
            total_text = 0
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                for p_idx, page in enumerate(pdf.pages[:15]):
                    txt = (page.extract_text() or "").strip()
                    total_text += len(txt)
                    tables = page.extract_tables() or []
                    for tbl in tables:
                        if not tbl or len(tbl) < 4:
                            continue
                        cleaned_rows = cls._trim_empty_rows_cols(tbl)
                        if len(cleaned_rows) < 4:
                            continue
                        top_txt = txt[:400]
                        kind = (
                            statement_type_hint
                            if statement_type_hint in ("BS", "PL")
                            else _infer_statement_kind_from_rows(cleaned_rows, top_txt)
                        )
                        blocks.append({
                            "sheet_name": f"Page {p_idx + 1}",
                            "statement_type": kind,
                            "rows": cleaned_rows,
                            "banner_text": top_txt,
                            "detected_scale": _detect_scale_from_text(top_txt),
                        })
            if total_text >= 40 and blocks:
                return blocks, "DETERMINISTIC", zero_tok
        except Exception as exc:
            logger.info(f"pdfplumber multi-period fallback ({exc}); routing to Gemini Multimodal.")

        if not use_ai:
            raise ValueError("PDF requires Gemini AI Vision extraction, or upload a digital tabular Excel/CSV file.")

        return cls._extract_gemini_statements(
            file_bytes=file_bytes,
            mime_type="application/pdf",
            source_type="PDF",
            filename=filename,
            statement_type_hint=statement_type_hint,
        )

    @classmethod
    def _extract_gemini_statements(
        cls,
        file_bytes: bytes,
        mime_type: str,
        source_type: str,
        filename: str,
        statement_type_hint: str,
    ) -> Tuple[List[Dict[str, Any]], str, Dict[str, int]]:
        if source_type == "IMAGE":
            try:
                with Image.open(io.BytesIO(file_bytes)) as img:
                    img.verify()
            except Exception as exc:
                raise ValueError(f"Invalid or corrupted image file '{filename}': {exc}")

        clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            config.reload_environment()
            clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            raise ValueError(
                f"Gemini API key is required to extract {source_type} files ({filename}). "
                "Configure your API key in Settings, or upload an Excel (.xlsx) / CSV file."
            )

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=clean_key)
        prompt = f"""You are an expert IND AS / IFRS Chartered Accountant.
Extract all Balance Sheet and/or Statement of Profit and Loss tables from this {source_type} document ({filename}).
Hint requested by user: {statement_type_hint}.

Return strictly valid JSON with this structure (no markdown):
{{
  "statements": [
    {{
      "statement_type": "BS" or "PL",
      "detected_scale": "units" | "thousand" | "lakh" | "million" | "crore",
      "banner_text": "title/date/unit header text",
      "rows": [
        ["Line Item", "31 Mar 2025", "31 Mar 2024"],
        ["1. Non-Current Assets", null, null],
        ["Property, plant and equipment", 125000.0, 110000.0]
      ]
    }}
  ]
}}
RULES:
- Preserve exact section headers (Non-Current Assets, Current Assets, Equity, Non-Current Liabilities, Current Liabilities, Income, Expenses) and subtotal/total rows.
- Convert parenthesized negatives like (1,200) to negative JSON numbers (-1200).
- Omit Note/Reference numbers from numeric amount columns (put Note in a separate 'Note' column or omit it).
"""
        resp = client.models.generate_content(
            model=config.gemini_model or "gemini-2.5-flash",
            contents=[types.Part.from_bytes(data=file_bytes, mime_type=mime_type), prompt],
            config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
        )
        usage = getattr(resp, "usage_metadata", None)
        tok = {
            "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
            "completion_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
            "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
        }
        raw_text = (getattr(resp, "text", None) or "").strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()

        payload = json.loads(raw_text)
        out_blocks: List[Dict[str, Any]] = []
        for s in (payload.get("statements") or []):
            s_kind = "PL" if str(s.get("statement_type", "")).upper() == "PL" else "BS"
            rows = cls._trim_empty_rows_cols(s.get("rows") or [])
            if rows:
                out_blocks.append({
                    "sheet_name": s_kind,
                    "statement_type": s_kind,
                    "rows": rows,
                    "banner_text": str(s.get("banner_text") or ""),
                    "detected_scale": s.get("detected_scale"),
                })
        return out_blocks, "GEMINI_AI", tok

    @staticmethod
    def _trim_empty_rows_cols(rows: List[List[Any]]) -> List[List[Any]]:
        if not rows:
            return []
        non_empty_rows = [list(r) for r in rows if any(c is not None and str(c).strip() != "" for c in r)]
        if not non_empty_rows:
            return []
        max_c = max(len(r) for r in non_empty_rows)
        norm_rows = [r + [None] * (max_c - len(r)) for r in non_empty_rows]
        used_cols = [
            c_idx for c_idx in range(max_c)
            if any(r[c_idx] is not None and str(r[c_idx]).strip() != "" for r in norm_rows)
        ]
        if not used_cols:
            return []
        return [[r[c_idx] for c_idx in used_cols] for r in norm_rows]

    @classmethod
    def _parse_tabular_statement(
        cls,
        raw_rows: List[List[Any]],
        statement_type: StatementKind,
        banner_text: str,
        period_label_override: Optional[str],
        cutoff_date_override: Optional[str],
        fallback_label: str,
    ) -> List[Dict[str, Any]]:
        """Extracts 1..M period columns from a parsed Balance Sheet or P&L grid."""
        if not raw_rows:
            return []

        # Locate header row (first row in top 8 with >=2 non-empty cells and at least one non-body label)
        header_idx = 0
        for idx, r in enumerate(raw_rows[:8]):
            non_empty = [c for c in r if c is not None and str(c).strip() != ""]
            if len(non_empty) >= 2:
                header_idx = idx
                break

        header_row = [str(c).strip() if c is not None else "" for c in raw_rows[header_idx]]
        title_col_idx = 0
        # If first column is mostly blank or row numbers, find first textual label column
        for c_i in range(min(3, len(header_row))):
            col_samples = [
                str(r[c_i] or "").strip()
                for r in raw_rows[header_idx + 1 : header_idx + 15]
                if c_i < len(r) and r[c_i] is not None
            ]
            alpha_samples = [s for s in col_samples if re.search(r"[a-zA-Z]{3,}", s)]
            if alpha_samples:
                title_col_idx = c_i
                break

        # Detect if this is an exported multi-entity Step 7 sheet
        conso_col_idx = _looks_like_entity_breakdown_sheet(header_row)
        numeric_col_indices: List[int] = []

        if conso_col_idx is not None:
            numeric_col_indices = [conso_col_idx]
        else:
            for c_idx in range(title_col_idx + 1, len(header_row)):
                h_txt = header_row[c_idx]
                if _is_note_or_ignored_col(h_txt):
                    continue
                # Verify column actually carries numbers in body rows
                has_num = False
                for r in raw_rows[header_idx + 1 :]:
                    val = r[c_idx] if c_idx < len(r) else None
                    if _parse_number(val) is not None and not _is_note_or_ignored_col(h_txt):
                        has_num = True
                        break
                if has_num:
                    numeric_col_indices.append(c_idx)

        if not numeric_col_indices:
            return []

        default_sec = "H_NCA" if statement_type == "BS" else "H_INC"
        banner_period = _extract_period_label_from_title(banner_text)

        out_cols: List[Dict[str, Any]] = []
        for col_pos, c_idx in enumerate(numeric_col_indices):
            raw_hdr = header_row[c_idx] if c_idx < len(header_row) else ""
            if conso_col_idx is not None or _normalize_title(raw_hdr) in ("amount", "value", "balance", "consolidated net", "net total", "total"):
                raw_label = period_label_override or banner_period or fallback_label
            elif len(numeric_col_indices) == 1 and period_label_override:
                raw_label = period_label_override
            else:
                raw_label = raw_hdr or period_label_override or banner_period or f"{fallback_label} Col {col_pos + 1}"

            norm_date = MultiPeriodManager.normalize_cutoff_date(
                cutoff_date_override if (len(numeric_col_indices) == 1 and cutoff_date_override) else raw_label
            )
            if len(numeric_col_indices) > 1 and not cutoff_date_override:
                norm_date = MultiPeriodManager.normalize_cutoff_date(raw_label)

            # Check if normalized date is an actual ISO date or fallback cleanly
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", norm_date or ""):
                norm_date = MultiPeriodManager.normalize_cutoff_date(cutoff_date_override or "")

            pretty_label = MultiPeriodManager.format_period_label(raw_label, fallback=raw_label)

            current_section = default_sec
            raw_lines: List[Dict[str, Any]] = []
            reported_totals: Dict[str, float] = {}

            for r_idx, row in enumerate(raw_rows[header_idx + 1 :], start=1):
                raw_title = str(row[title_col_idx] or "").strip() if title_col_idx < len(row) else ""
                if not raw_title:
                    continue
                val_raw = row[c_idx] if c_idx < len(row) else None
                parsed_num = _parse_number(val_raw)

                # 1. Detect Total / Subtotal row
                tot_key = _detect_total_key(raw_title, statement_type)
                if tot_key:
                    if parsed_num is not None:
                        reported_totals[tot_key] = round(parsed_num, 2)
                    continue

                # 2. Detect Section Header row (usually has no numeric value, or explicitly a section title)
                sec_key = _detect_section_key(raw_title, statement_type)
                if sec_key and (parsed_num is None or abs(parsed_num) == 0.0):
                    current_section = sec_key
                    continue

                # 3. Skip top-level structural banner rows like "I. ASSETS"
                if _is_super_header_only(raw_title, statement_type) and parsed_num is None:
                    continue

                # 4. Skip stray non-numeric sub-headers
                if parsed_num is None:
                    continue

                # Special P&L guard: if row mentions "tax expense" inside Expenses, keep H_TAX cleanly
                if statement_type == "PL" and "tax" in _normalize_title(raw_title) and "expense" in _normalize_title(raw_title):
                    row_sec = "H_TAX"
                else:
                    row_sec = current_section

                raw_lines.append({
                    "line_id": f"ln_{col_pos + 1}_{r_idx}",
                    "raw_title": raw_title,
                    "raw_section_hint": row_sec,
                    "amount_raw": round(parsed_num, 2),
                })

            out_cols.append({
                "period_label": pretty_label,
                "cutoff_date": norm_date,
                "raw_lines": raw_lines,
                "reported_totals": reported_totals,
            })

        return out_cols

    @classmethod
    def _align_statement_lines(
        cls,
        raw_lines: List[Dict[str, Any]],
        statement_type: StatementKind,
        scale_factor: float,
        existing_custom_lines: List[Dict[str, Any]],
        use_ai: bool = True,
    ) -> Tuple[List[UploadedStatementLine], Dict[str, int], Optional[str]]:
        """Executes Two-Path line alignment (Deterministic + Gemini AI) and detects section conflicts."""
        specs = _BS_CANONICAL_SPECS if statement_type == "BS" else _PL_CANONICAL_SPECS
        sec_meta = BS_SECTION_META if statement_type == "BS" else PL_SECTION_META

        by_sec_and_name: Dict[Tuple[str, str], Tuple[str, str, str]] = {}
        by_name: Dict[str, List[Tuple[str, str, str]]] = {}
        by_tag: Dict[str, Tuple[str, str, str]] = {}

        for tag, title, sec_key in specs:
            norm = _normalize_title(title)
            by_sec_and_name[(sec_key, norm)] = (tag, title, sec_key)
            by_name.setdefault(norm, []).append((tag, title, sec_key))
            by_tag[tag] = (tag, title, sec_key)

        # Also index any custom lines already introduced in this comparison so multi-year uploads unify cleanly
        custom_by_sec_name: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for cl in existing_custom_lines:
            if cl.get("statement_type") == statement_type and cl.get("title") and cl.get("section_key"):
                custom_by_sec_name[(cl["section_key"], _normalize_title(cl["title"]))] = cl

        aligned: List[UploadedStatementLine] = []
        unmatched_indices: List[int] = []

        for item in raw_lines:
            raw_title = item["raw_title"]
            norm = _normalize_title(raw_title)
            sec_hint = item["raw_section_hint"]
            amt_raw = float(item["amount_raw"])
            amt_norm = round(amt_raw * scale_factor, 2)

            # Path 1a: Exact match in the SAME section (Deterministic)
            exact_same = by_sec_and_name.get((sec_hint, norm))
            if exact_same:
                tag, canon_title, canon_sec = exact_same
                aligned.append(UploadedStatementLine(
                    line_id=item["line_id"],
                    raw_title=raw_title,
                    raw_section_hint=sec_meta.get(sec_hint, {}).get("label", sec_hint),
                    amount_raw=amt_raw,
                    amount_normalized=amt_norm,
                    matched_tag=tag,
                    matched_title=canon_title,
                    match_method="DETERMINISTIC",
                    confidence=1.0,
                    reasoning=f"Exact title match in {sec_meta[canon_sec]['label']}.",
                    status="MATCHED",
                    canonical_section_key=canon_sec,
                    uploaded_section_key=sec_hint,
                    resolution_action="MAP_TO_EXISTING",
                    target_section_key=canon_sec,
                    target_line_tag=tag,
                ))
                continue

            # Path 1b: Exact match to an existing custom line already in this comparison
            existing_cl = custom_by_sec_name.get((sec_hint, norm))
            if existing_cl:
                aligned.append(UploadedStatementLine(
                    line_id=item["line_id"],
                    raw_title=raw_title,
                    raw_section_hint=sec_meta.get(sec_hint, {}).get("label", sec_hint),
                    amount_raw=amt_raw,
                    amount_normalized=amt_norm,
                    matched_tag=existing_cl["tag"],
                    matched_title=existing_cl["title"],
                    match_method="DETERMINISTIC",
                    confidence=1.0,
                    reasoning=f"Exact match to custom comparison line in {sec_meta[sec_hint]['label']}.",
                    status="MATCHED",
                    canonical_section_key=sec_hint,
                    uploaded_section_key=sec_hint,
                    resolution_action="MAP_TO_EXISTING",
                    target_section_key=sec_hint,
                    target_line_tag=existing_cl["tag"],
                ))
                continue

            # Path 1c: Exact title exists in canonical statements, but under a DIFFERENT section -> SECTION_CONFLICT
            cross_hits = by_name.get(norm)
            if cross_hits:
                # Prefer same broad accounting nature if ambiguous
                hint_nature = sec_meta.get(sec_hint, {}).get("nature")
                chosen_hit = next(
                    (h for h in cross_hits if sec_meta.get(h[2], {}).get("nature") == hint_nature),
                    cross_hits[0],
                )
                tag, canon_title, canon_sec = chosen_hit
                aligned.append(UploadedStatementLine(
                    line_id=item["line_id"],
                    raw_title=raw_title,
                    raw_section_hint=sec_meta.get(sec_hint, {}).get("label", sec_hint),
                    amount_raw=amt_raw,
                    amount_normalized=amt_norm,
                    matched_tag=tag,
                    matched_title=canon_title,
                    match_method="DETERMINISTIC",
                    confidence=1.0,
                    reasoning=(
                        f"Classification mismatch: '{canon_title}' belongs to {sec_meta[canon_sec]['label']} "
                        f"in consolidated statements, uploaded under {sec_meta.get(sec_hint, {}).get('label', sec_hint)}."
                    ),
                    status="SECTION_CONFLICT",
                    canonical_section_key=canon_sec,
                    uploaded_section_key=sec_hint,
                    resolution_action="ALIGN_CANONICAL_SECTION",
                    target_section_key=canon_sec,
                    target_line_tag=tag,
                ))
                continue

            # Defer to AI Agent semantic check (Path 2)
            unmatched_indices.append(len(aligned))
            aligned.append(UploadedStatementLine(
                line_id=item["line_id"],
                raw_title=raw_title,
                raw_section_hint=sec_meta.get(sec_hint, {}).get("label", sec_hint),
                amount_raw=amt_raw,
                amount_normalized=amt_norm,
                match_method="UNMAPPED",
                confidence=0.0,
                reasoning="No exact match found; ready to include as new line item or map manually.",
                status="NEW_LINE",
                uploaded_section_key=sec_hint,
                resolution_action="INCLUDE_NEW_LINE",
                target_section_key=sec_hint,
                custom_title=raw_title,
            ))

        tok_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        ai_err: Optional[str] = None

        if unmatched_indices and use_ai:
            ai_decisions, tok_usage, ai_err = cls._run_ai_line_matching(
                lines=[aligned[i] for i in unmatched_indices],
                statement_type=statement_type,
                by_tag=by_tag,
                sec_meta=sec_meta,
            )
            for idx in unmatched_indices:
                ln = aligned[idx]
                dec = ai_decisions.get(ln.line_id)
                if not dec:
                    if ai_err:
                        ln.reasoning = f"AI offline ({ai_err}) — review placement or map manually."
                    continue

                prop_tag = dec.get("matched_tag")
                conf = float(dec.get("confidence") or 0.0)
                reason = str(dec.get("reasoning") or "").strip()
                if not prop_tag or prop_tag not in by_tag or conf < 0.70:
                    ln.match_method = "UNMAPPED"
                    ln.confidence = conf
                    ln.reasoning = reason or "Distinct line item not present in standard template."
                    continue

                tag, canon_title, canon_sec = by_tag[prop_tag]
                ln_nature = sec_meta.get(ln.uploaded_section_key or "", {}).get("nature")
                canon_nature = sec_meta.get(canon_sec, {}).get("nature")

                # Strict nature gating: never match Asset <-> Liability/Equity or Income <-> Expense automatically
                if ln_nature and canon_nature and ln_nature != canon_nature:
                    # Surface as conflict ONLY if high confidence, otherwise treat as new line
                    if conf >= 0.85:
                        ln.matched_tag = tag
                        ln.matched_title = canon_title
                        ln.match_method = "AI_AGENT"
                        ln.confidence = conf
                        ln.status = "SECTION_CONFLICT"
                        ln.canonical_section_key = canon_sec
                        ln.resolution_action = "DISPLAY_SEPARATELY"
                        ln.target_section_key = ln.uploaded_section_key or canon_sec
                        ln.target_line_tag = tag
                        ln.reasoning = f"Accounting nature mismatch: {reason}"
                    continue

                ln.matched_tag = tag
                ln.matched_title = canon_title
                ln.match_method = "AI_AGENT"
                ln.confidence = conf
                ln.canonical_section_key = canon_sec
                ln.target_line_tag = tag

                if ln.uploaded_section_key and ln.uploaded_section_key != canon_sec:
                    ln.status = "SECTION_CONFLICT"
                    ln.resolution_action = "ALIGN_CANONICAL_SECTION"
                    ln.target_section_key = canon_sec
                    ln.reasoning = (
                        reason
                        or f"Suggested match '{canon_title}' ({sec_meta[canon_sec]['label']}) conflicts with uploaded section ({ln.raw_section_hint})."
                    )
                else:
                    ln.status = "MATCHED"
                    ln.resolution_action = "MAP_TO_EXISTING"
                    ln.target_section_key = canon_sec
                    ln.reasoning = reason or f"Semantically aligned to '{canon_title}'."

        return aligned, tok_usage, ai_err

    @classmethod
    def _run_ai_line_matching(
        cls,
        lines: List[UploadedStatementLine],
        statement_type: StatementKind,
        by_tag: Dict[str, Tuple[str, str, str]],
        sec_meta: Dict[str, Dict[str, Any]],
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int], Optional[str]]:
        zero_tok = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key:
            config.reload_environment()
            clean_key = (config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip("'\" \t\r\n")
        if not clean_key or not config.validate_api_key_strict():
            return {}, zero_tok, "Gemini API key not configured"

        try:
            from google import genai
            from google.genai import types

            catalog_lines = [
                {
                    "tag": tag,
                    "title": title,
                    "section": sec_meta[sec_key]["label"],
                    "nature": sec_meta[sec_key]["nature"],
                }
                for tag, title, sec_key in by_tag.values()
            ]
            query_lines = [
                {
                    "line_id": ln.line_id,
                    "raw_title": ln.raw_title,
                    "uploaded_section": ln.raw_section_hint,
                }
                for ln in lines
            ]

            prompt = f"""You are an IND AS / IFRS Financial Reporting expert.
Match each uploaded {statement_type} line item to the closest equivalent line item in the Canonical Statement Catalog, ONLY if it genuinely represents the same financial statement line (synonym or slight rewording).
If the uploaded line is a distinct line item not represented in the catalog (for example: "Capital Work-in-Progress", "Deferred Tax Assets", "Contract Assets", "Exceptional Items"), return matched_tag: null so it can be appended cleanly as a new line item.

Canonical Catalog:
{json.dumps(catalog_lines, indent=2)}

Uploaded Unmatched Lines:
{json.dumps(query_lines, indent=2)}

Return strictly valid JSON:
{{
  "matches": [
    {{
      "line_id": "ln_1_1",
      "matched_tag": "RECEIVABLES" or null,
      "confidence": 0.92,
      "reasoning": "Concise 1-sentence accounting justification."
    }}
  ]
}}
"""
            client = genai.Client(api_key=clean_key)
            resp = client.models.generate_content(
                model=config.gemini_model or "gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
            )
            usage = getattr(resp, "usage_metadata", None)
            tok = {
                "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
                "completion_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
                "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
            }
            raw_text = (getattr(resp, "text", None) or "").strip()
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
            parsed = json.loads(raw_text)
            out: Dict[str, Dict[str, Any]] = {}
            for m in (parsed.get("matches") or []):
                lid = str(m.get("line_id") or "").strip()
                if lid:
                    out[lid] = m
            return out, tok, None
        except Exception as exc:
            logger.warning(f"Multi-Period AI line matching skipped: {exc}")
            return {}, zero_tok, str(exc)[:120]

    @classmethod
    def compute_reconciliation_check(
        cls,
        lines: List[UploadedStatementLine],
        reported_totals: Dict[str, float],
        statement_type: StatementKind,
    ) -> Dict[str, Any]:
        """Computes extracted section totals vs uploaded sheet's printed totals & BS balance check."""
        sec_sums: Dict[str, float] = {}
        for ln in lines:
            if ln.resolution_action == "IGNORE":
                continue
            eff_sec = ln.target_section_key or ln.uploaded_section_key or ""
            if ln.status == "SECTION_CONFLICT" and ln.resolution_action in ("DISPLAY_SEPARATELY", "ALIGN_UPLOADED_SECTION"):
                eff_sec = ln.uploaded_section_key or eff_sec
            elif ln.status == "SECTION_CONFLICT" and ln.resolution_action == "ALIGN_CANONICAL_SECTION":
                eff_sec = ln.canonical_section_key or eff_sec
            elif ln.resolution_action == "MAP_TO_EXISTING" and ln.target_line_tag:
                # Look up canonical section for mapped tag
                specs = _BS_CANONICAL_SPECS if statement_type == "BS" else _PL_CANONICAL_SPECS
                canon_sec = next((s[2] for s in specs if s[0] == ln.target_line_tag), eff_sec)
                eff_sec = canon_sec
            sec_sums[eff_sec] = round(sec_sums.get(eff_sec, 0.0) + float(ln.amount_normalized or 0.0), 2)

        if statement_type == "BS":
            sum_nca = round(sec_sums.get("H_NCA", 0.0), 2)
            sum_ca = round(sec_sums.get("H_CA", 0.0), 2)
            total_assets = round(sum_nca + sum_ca, 2)
            sum_eq = round(sec_sums.get("H_EQUITY", 0.0), 2)
            sum_ncl = round(sec_sums.get("H_NCL", 0.0), 2)
            sum_cl = round(sec_sums.get("H_CL", 0.0), 2)
            total_liab = round(sum_ncl + sum_cl, 2)
            total_eq_liab = round(sum_eq + total_liab, 2)
            bs_variance = round(abs(total_assets - total_eq_liab), 2)

            printed_checks = []
            max_printed_var = 0.0
            for tot_key, calc_val in (
                ("SUM_NCA", sum_nca),
                ("SUM_CA", sum_ca),
                ("TOTAL_ASSETS", total_assets),
                ("SUM_EQUITY", sum_eq),
                ("SUM_NCL", sum_ncl),
                ("SUM_CL", sum_cl),
                ("TOTAL_LIAB", total_liab),
                ("TOTAL_EQUITY_LIAB", total_eq_liab),
            ):
                if tot_key in reported_totals:
                    rep = round(float(reported_totals[tot_key]), 2)
                    diff = round(calc_val - rep, 2)
                    max_printed_var = max(max_printed_var, abs(diff))
                    printed_checks.append({
                        "key": tot_key,
                        "extracted": calc_val,
                        "reported": rep,
                        "variance": diff,
                    })

            has_warning = bs_variance >= 0.05 or max_printed_var >= 0.05
            return {
                "statement_type": "BS",
                "total_assets": total_assets,
                "total_equity_and_liabilities": total_eq_liab,
                "bs_variance": bs_variance,
                "is_balanced": bs_variance < 0.05,
                "max_printed_variance": round(max_printed_var, 2),
                "printed_checks": printed_checks,
                "has_warning": has_warning,
            }
        else:
            tot_inc = round(sec_sums.get("H_INC", 0.0), 2)
            tot_exp = round(sec_sums.get("H_EXP", 0.0), 2)
            pbt = round(tot_inc - tot_exp, 2)
            tax = round(sec_sums.get("H_TAX", 0.0), 2)
            pat = round(pbt - tax, 2)

            printed_checks = []
            max_printed_var = 0.0
            for tot_key, calc_val in (
                ("TOTAL_INCOME", tot_inc),
                ("TOTAL_EXP", tot_exp),
                ("PBT", pbt),
                ("PAT", pat),
            ):
                if tot_key in reported_totals:
                    rep = round(float(reported_totals[tot_key]), 2)
                    diff = round(calc_val - rep, 2)
                    max_printed_var = max(max_printed_var, abs(diff))
                    printed_checks.append({
                        "key": tot_key,
                        "extracted": calc_val,
                        "reported": rep,
                        "variance": diff,
                    })

            return {
                "statement_type": "PL",
                "total_income": tot_inc,
                "total_expenses": tot_exp,
                "pbt": pbt,
                "pat": pat,
                "max_printed_variance": round(max_printed_var, 2),
                "printed_checks": printed_checks,
                "has_warning": max_printed_var >= 0.05,
            }
