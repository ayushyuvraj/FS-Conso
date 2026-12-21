"""Agentic Batch Document Classifier, Column Profiler & Self-Verifying Layout Architect.

Accepts arbitrary Excel/CSV files or multi-sheet workbooks in a batch and classifies each:
- CURRENT_TB: Trial balance for the active period
- PRIOR_TB: Prior period trial balance for roll-forward consistency validation
- INTERCOMPANY_SCHEDULE: Intercompany transaction / counterparty breakdown
- FX_RATES: Date-effective exchange rate table
- COA_MASTER: Group Chart of Accounts structure
- ENTITY_STRUCTURE: Entity hierarchy and ownership table

Supports 3 explicit dual-engine modes:
1. Check deterministic=ON, AI agents=OFF -> Hardened deterministic + dry-run invariants (0 AI tokens)
2. Check deterministic=ON, AI agents=ON  -> Deterministic proposal + ALWAYS-ON Gemini validation (parallelized)
3. Check deterministic=OFF, AI agents=ON -> Independent Gemini verification of every sheet (parallelized)
Includes a closed-loop dry-run accounting invariant check with at most 1 AI self-correction pass for unseen layouts.
"""

from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
import pandas as pd
from pydantic import BaseModel, Field

from fs_conso.config import config
from fs_conso.core.date_parser import (
    evaluate_period_discrepancy,
    get_date_format_pref,
)
from fs_conso.core.file_parser import FlexibleTBParser
from fs_conso.core.validator import TBValidator


class ClassifiedFile(BaseModel):
    """Classification and metadata for an ingested file or workbook sheet."""
    filename: str
    sheet_name: Optional[str] = None
    file_type: str = Field(..., description="CURRENT_TB, PRIOR_TB, INTERCOMPANY_SCHEDULE, FX_RATES, COA_MASTER, ENTITY_STRUCTURE, UNKNOWN")
    entity_code: Optional[str] = None
    entity_name: Optional[str] = None
    period: Optional[str] = None
    currency: Optional[str] = None
    confidence: float = 1.0
    classification_method: str = "DETERMINISTIC"  # DETERMINISTIC, DETERMINISTIC+AI_VALIDATED, GEMINI_AI, USER_OVERRIDE, FALLBACK
    reasoning: str = ""
    needs_review: bool = False
    sheet_names: List[str] = Field(default_factory=list)
    detected_columns: Dict[str, str] = Field(default_factory=dict)
    sample_rows: List[List[str]] = Field(default_factory=list)
    tail_rows: List[List[str]] = Field(default_factory=list)
    column_profiles: List[Dict[str, Any]] = Field(default_factory=list)
    date_status: str = "MATCH"  # MATCH, MISMATCH, MULTI_PERIOD
    detected_period: Optional[str] = None
    is_extra_unassigned: bool = False
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    denomination: str = "UNITS"  # UNITS, LAKHS, CRORES, TEN_CRORES, MILLIONS, THOUSANDS, HUNDREDS, TENS, TEN_THOUSAND
    scale_multiplier: float = 1.0
    scale_instruction: str = "Reported in exact absolute currency (multiplier 1.0)"
    ic_columns_present: bool = False
    summary_row_labels: List[str] = Field(default_factory=list)
    is_wide_matrix: Optional[bool] = None
    warnings: List[str] = Field(default_factory=list)
    dry_run_status: str = "SKIPPED"  # PASS, FAIL, SKIPPED
    dry_run_summary: Dict[str, Any] = Field(default_factory=dict)
    ai_validated: bool = False
    token_usage: Dict[str, int] = Field(default_factory=dict)
    fx_entries: List[Dict[str, Any]] = Field(default_factory=list)
    raw_data: Optional[bytes] = Field(default=None, repr=False)


class FileClassifier:
    """Classifies batch uploaded files and multi-sheet workbooks into consolidation perimeter roles."""

    INDIAN_SCALE_DENOMINATIONS = {"TEN_CRORES", "CRORES", "LAKHS"}
    INDIAN_SCALE_MULTIPLIERS = {100000.0, 10000000.0, 100000000.0}

    @staticmethod
    def _build_snapshot_from_rows(all_rows: List[List[str]]) -> Dict[str, Any]:
        """Builds top sample rows, bottom tail rows, and per-column data profiles + sums from raw sheet rows."""
        if not all_rows:
            return {"top_rows": [], "tail_rows": [], "column_profiles": []}

        top_rows = [r[:20] for r in all_rows[:20]]
        tail_rows = [r[:20] for r in all_rows[-5:]] if len(all_rows) > 5 else [r[:20] for r in all_rows]

        # Detect header row index within first 25 rows by scoring non-empty width + accounting header tokens
        _HDR_KEYWORDS = (
            "account", "gl", "code", "desc", "particular", "name", "debit", "credit",
            "balance", "amount", "currency", "rate", "date", "ic", "intercompany", "counterparty",
            "dr", "cr", "entity", "closing", "average", "historical",
        )
        hdr_idx = 0
        best_hdr_score = -1
        for idx in range(min(25, len(all_rows))):
            row = all_rows[idx]
            non_empty = [re.sub(r"\s+", " ", str(c)).strip() for c in row if str(c or "").strip()]
            if len(non_empty) < 2:
                continue
            str_like = sum(1 for c in non_empty if FlexibleTBParser.clean_number(c) is None)
            if str_like < 2:
                continue
            kw_hits = sum(
                1 for c in non_empty
                if any(kw in c.lower() for kw in _HDR_KEYWORDS)
            )
            score = len(non_empty) * 2 + kw_hits * 5 + str_like
            if score > best_hdr_score:
                best_hdr_score = score
                hdr_idx = idx

        headers = [re.sub(r"\s+", " ", str(c or "")).strip() for c in all_rows[hdr_idx]]
        data_rows = all_rows[hdr_idx + 1:]
        profiles: List[Dict[str, Any]] = []

        for col_i, h in enumerate(headers):
            if not h:
                continue
            non_empty_vals: List[str] = []
            numeric_vals: List[float] = []
            for r in data_rows:
                if col_i >= len(r):
                    continue
                first_cell = str(r[0]).strip() if r and r[0] is not None else ""
                second_cell = str(r[1]).strip() if len(r) > 1 and r[1] is not None else ""
                if first_cell and FlexibleTBParser._is_summary_row(first_cell, second_cell):
                    continue
                raw_v = str(r[col_i] or "").strip()
                if not raw_v:
                    continue
                non_empty_vals.append(raw_v)
                num_v = FlexibleTBParser.clean_number(raw_v)
                if num_v is not None:
                    numeric_vals.append(num_v)

            cnt = len(non_empty_vals)
            uniq_ratio = round(len(set(non_empty_vals)) / cnt, 3) if cnt > 0 else 0.0
            num_ratio = round(len(numeric_vals) / cnt, 3) if cnt > 0 else 0.0
            sample_vals: List[str] = []
            for v in non_empty_vals:
                if v not in sample_vals:
                    sample_vals.append(v)
                if len(sample_vals) >= 4:
                    break

            prof_entry: Dict[str, Any] = {
                "header": h,
                "non_empty_count": cnt,
                "unique_ratio": uniq_ratio,
                "numeric_ratio": num_ratio,
                "sample_values": sample_vals,
            }
            if num_ratio >= 0.4 and numeric_vals:
                prof_entry["raw_signed_sum"] = round(sum(numeric_vals), 4)
                prof_entry["positive_sum"] = round(sum(v for v in numeric_vals if v > 0), 4)
                prof_entry["negative_sum"] = round(sum(abs(v) for v in numeric_vals if v < 0), 4)
            profiles.append(prof_entry)

        return {
            "top_rows": top_rows,
            "tail_rows": tail_rows,
            "column_profiles": profiles,
            "header_row_index": hdr_idx,
            "headers": [h for h in headers if h],
        }

    @classmethod
    def _inspect_file_preview(cls, file_bytes: bytes, filename: str) -> Dict[str, Any]:
        """Extracts sheet names, top rows, tail rows, and column profiles from an Excel or CSV file."""
        preview: Dict[str, Any] = {
            "filename": filename,
            "sheets": [],
            "sample_rows": [],
            "tail_rows": [],
            "column_profiles": [],
        }
        fname_lower = filename.lower()
        if fname_lower.endswith(".csv"):
            preview["sheets"] = ["Sheet1"]
            try:
                content = file_bytes.decode("utf-8-sig", errors="replace")
                lines = [line for line in content.splitlines() if line.strip()][:5000]
                sample = "\n".join(lines[:10])
                delimiter = ","
                try:
                    delimiter = csv.Sniffer().sniff(sample, delimiters=[",", ";", "\t", "|"]).delimiter
                except Exception:
                    counts = {",": sample.count(","), ";": sample.count(";"), "\t": sample.count("\t"), "|": sample.count("|")}
                    delimiter = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
                all_rows = [
                    [c.strip() for c in next(csv.reader([line], delimiter=delimiter))][:20]
                    for line in lines
                ]
                snap = cls._build_snapshot_from_rows(all_rows)
                preview["sample_rows"] = snap["top_rows"][:10]
                preview["tail_rows"] = snap["tail_rows"]
                preview["column_profiles"] = snap["column_profiles"]
            except Exception:
                pass
            return preview

        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            preview["sheets"] = list(wb.sheetnames)
            first_sheet = wb.active or wb[wb.sheetnames[0]]
            snap = cls._inspect_sheet_snapshot(wb, first_sheet.title)
            preview["sample_rows"] = snap["top_rows"][:10]
            preview["tail_rows"] = snap["tail_rows"]
            preview["column_profiles"] = snap["column_profiles"]
            wb.close()
        except Exception:
            try:
                xl = pd.ExcelFile(io.BytesIO(file_bytes))
                preview["sheets"] = list(xl.sheet_names)
                if xl.sheet_names:
                    df_p = xl.parse(xl.sheet_names[0], header=None, nrows=5000)
                    all_rows = [
                        [str(c).strip() if pd.notna(c) else "" for c in r.values][:20]
                        for _, r in df_p.iterrows()
                        if any(pd.notna(c) for c in r.values)
                    ]
                    snap = cls._build_snapshot_from_rows(all_rows)
                    preview["sample_rows"] = snap["top_rows"][:10]
                    preview["tail_rows"] = snap["tail_rows"]
                    preview["column_profiles"] = snap["column_profiles"]
            except Exception:
                pass

        return preview

    @classmethod
    def _inspect_sheet_snapshot(
        cls,
        wb: openpyxl.Workbook,
        sheet_name: str,
        max_profile_rows: int = 5000
    ) -> Dict[str, Any]:
        """Extracts top sample rows, tail rows, and full-sheet column profiles."""
        all_rows: List[List[str]] = []
        try:
            ws = wb[sheet_name]
            for r in ws.iter_rows(values_only=True):
                if any(c is not None for c in r):
                    clean_row = [str(c).strip() if c is not None else "" for c in r][:20]
                    all_rows.append(clean_row)
                    if len(all_rows) >= max_profile_rows:
                        break
        except Exception:
            pass
        return cls._build_snapshot_from_rows(all_rows)

    @staticmethod
    def _inspect_sheet_preview(wb: openpyxl.Workbook, sheet_name: str, max_rows: int = 50) -> List[List[str]]:
        """Extracts top sample rows from a specific sheet in an open workbook."""
        rows = []
        try:
            ws = wb[sheet_name]
            for r in ws.iter_rows(values_only=True):
                if any(c is not None for c in r):
                    clean_row = [str(c).strip() if c is not None else "" for c in r][:20]
                    rows.append(clean_row)
                    if len(rows) >= max_rows:
                        break
        except Exception:
            pass
        return rows

    @classmethod
    def _detect_columns_from_sample(
        cls,
        sample_rows: List[List[str]],
        is_fx: bool = False,
        expected_period: Optional[str] = None,
        entity_currency: Optional[str] = None,
        column_profiles: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, str]:
        """Detects column mappings from top sample rows using FlexibleTBParser aliases, currency, and uniqueness."""
        if not sample_rows:
            return {}

        best_mapping: Dict[str, str] = {}
        max_scan = min(20, len(sample_rows))
        prof_by_header = {p["header"]: p for p in (column_profiles or []) if p.get("header")}

        for r_idx in range(max_scan):
            row_vals = [c.strip() for c in sample_rows[r_idx] if c and c.strip()]
            if not row_vals:
                continue

            if is_fx:
                mapping = {}
                f_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_FROM_CURRENCY_ALIASES)
                t_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_TO_CURRENCY_ALIASES)
                c_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_CLOSING_RATE_ALIASES)
                a_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_AVERAGE_RATE_ALIASES)
                h_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_HISTORICAL_RATE_ALIASES)
                s_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_SWAP_RATE_ALIASES)
                d_c = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.FX_AS_ON_DATE_ALIASES)
                if f_c: mapping["from_currency"] = f_c
                if t_c: mapping["to_currency"] = t_c
                if c_c: mapping["closing_rate"] = c_c
                if a_c: mapping["average_rate"] = a_c
                if h_c: mapping["historical_rate"] = h_c
                if s_c: mapping["swap_rate"] = s_c
                if d_c: mapping["date"] = d_c
                if len(mapping) >= 2:
                    return mapping
            else:
                mapping = {}
                code_col = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.ACCOUNT_CODE_ALIASES)

                # Uniqueness guard: reject low-uniqueness categorical columns if a high-uniqueness code column exists
                if code_col and code_col in prof_by_header:
                    p_code = prof_by_header[code_col]
                    if p_code.get("non_empty_count", 0) >= 5 and p_code.get("unique_ratio", 1.0) < 0.6:
                        better = [
                            p["header"] for p in (column_profiles or [])
                            if p["header"] in row_vals
                            and p["header"] != code_col
                            and not FlexibleTBParser._is_non_code_account_column(p["header"])
                            and p.get("numeric_ratio", 1.0) < 0.8
                            and p.get("unique_ratio", 0.0) >= 0.85
                        ]
                        if better:
                            code_col = better[0]

                desc_col = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.DESCRIPTION_ALIASES)
                debit_col = FlexibleTBParser._find_currency_specific_column(
                    row_vals, FlexibleTBParser.DEBIT_ALIASES, target_currency=entity_currency, exclude_indicators=True
                )
                credit_col = FlexibleTBParser._find_currency_specific_column(
                    row_vals, FlexibleTBParser.CREDIT_ALIASES, target_currency=entity_currency, exclude_indicators=True
                )
                amount_col = FlexibleTBParser._find_currency_specific_column(
                    row_vals, FlexibleTBParser.AMOUNT_ALIASES, target_currency=entity_currency
                )
                ind_col = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.DR_CR_INDICATOR_ALIASES)
                ic_flag_col = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.IC_FLAG_ALIASES)
                ic_cp_col = FlexibleTBParser._find_column(row_vals, FlexibleTBParser.IC_COUNTERPARTY_ALIASES)

                # Period / Fiscal year + functional currency based amount column detection
                if not (debit_col and credit_col) and not amount_col:
                    excluded = {c for c in (code_col, desc_col, ind_col, ic_flag_col, ic_cp_col) if c}

                    def _has_sample_numeric(col_name: str) -> bool:
                        if col_name in prof_by_header:
                            return prof_by_header[col_name].get("numeric_ratio", 0.0) >= 0.4
                        col_idx_in_row = sample_rows[r_idx].index(col_name) if col_name in sample_rows[r_idx] else -1
                        if col_idx_in_row >= 0:
                            for s_row in sample_rows[r_idx + 1:r_idx + 4]:
                                if col_idx_in_row < len(s_row) and FlexibleTBParser.clean_number(s_row[col_idx_in_row]) is not None:
                                    return True
                        return False

                    picked = FlexibleTBParser.pick_period_amount_column(
                        columns=row_vals,
                        excluded_cols=excluded,
                        expected_period=expected_period,
                        target_currency=entity_currency,
                        numeric_check_fn=_has_sample_numeric,
                    )
                    if picked:
                        amount_col = picked

                if code_col: mapping["account_code"] = code_col
                if desc_col: mapping["account_description"] = desc_col
                if debit_col: mapping["debit"] = debit_col
                if credit_col: mapping["credit"] = credit_col
                if amount_col:
                    mapping["amount"] = amount_col
                    if not debit_col:
                        mapping["debit"] = amount_col
                    if not credit_col:
                        mapping["credit"] = amount_col
                    mapping["net_amount"] = amount_col
                if ind_col: mapping["indicator"] = ind_col
                if ic_flag_col: mapping["ic_flag"] = ic_flag_col
                if ic_cp_col: mapping["ic_counterparty"] = ic_cp_col

                if code_col and (debit_col or credit_col or amount_col or desc_col):
                    return mapping
                if len(mapping) > len(best_mapping):
                    best_mapping = mapping

        return best_mapping

    @classmethod
    def _build_focused_date_text(
        cls,
        filename: str,
        sheet_name: Optional[str],
        rows: List[List[str]],
        column_profiles: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """Collects date signals from filename, sheet name, preamble/header rows, and date columns (never body GL codes)."""
        parts: List[str] = [str(filename or ""), str(sheet_name or "")]
        prof_headers = {str(p.get("header") or "").strip().lower() for p in (column_profiles or []) if p.get("header")}
        hdr_row_idx = None
        if rows:
            for idx, r in enumerate(rows[:15]):
                cells = [str(c or "").strip() for c in r if str(c or "").strip()]
                if len(cells) >= 2 and prof_headers and sum(1 for c in cells if c.lower() in prof_headers) >= min(2, len(prof_headers)):
                    hdr_row_idx = idx
                    break
            if hdr_row_idx is None:
                # Include up to 5 preamble/header rows if column_profiles didn't pinpoint
                for r in rows[:5]:
                    parts.append(" ".join(str(c or "") for c in r))
            else:
                for r in rows[: hdr_row_idx + 1]:
                    parts.append(" ".join(str(c or "") for c in r))
        for p in (column_profiles or []):
            h = str(p.get("header") or "").strip()
            if h:
                parts.append(h)
                hl = h.lower()
                if any(k in hl for k in ("date", "period", "as on", "as at", "cutoff", "fy")):
                    parts.extend(str(v) for v in (p.get("sample_values") or []) if v is not None)
        return " ".join(parts)

    @classmethod
    def _evaluate_date_discrepancy(
        cls,
        text_corpus: str,
        expected_period: Optional[str],
        date_format_pref: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """Evaluates whether detected dates match the expected run date or indicate discrepancy / multi-period."""
        return evaluate_period_discrepancy(text_corpus, expected_period, date_format_pref=date_format_pref)

    @classmethod
    def _match_denomination_text(
        cls,
        text: str,
        allow_indian_units: bool = True,
        entity_currency: Optional[str] = None,
    ) -> Optional[Tuple[str, float, str]]:
        """Extracts scale denomination from a focused text snippet respecting currency context."""
        norm = (text or "").lower().strip()
        if not norm:
            return None

        curr_clean = (entity_currency or "").strip().lower()
        explicit_entity_crore = bool(
            curr_clean and re.search(rf"\b{re.escape(curr_clean)}\s*(?:crores?|cr\.?)\b", norm)
        )
        explicit_entity_lakh = bool(
            curr_clean and re.search(rf"\b{re.escape(curr_clean)}\s*(?:lakh?s?|lacs?)\b", norm)
        )
        indian_allowed = allow_indian_units or explicit_entity_crore or explicit_entity_lakh

        # 0. Ten Crores (10^8)
        if indian_allowed and re.search(r"\b(?:in\s+)?(?:rs\.?|inr|₹)?\s*(?:ten\s+crores?|10\s*crores?|10\s*cr\.?)\b", norm):
            return "TEN_CRORES", 100000000.0, "Reported in Ten Crores — multiplied by 100,000,000 to normalize to absolute currency"

        # 1. Crores (10^7) — never match bare '(Cr)' / 'cr' / 'cr.' (Credit column header)
        if indian_allowed and re.search(
            r"\b(?:in\s+)?(?:rs\.?|inr|₹)?\s*crores?\b"
            r"|\b(?:in\s+cr\.?)\b"
            r"|\b(?:rs\.?|inr|₹)\s*cr\.?\b"
            r"|\(\s*(?:rs\.?|inr|₹)\s*cr\.?\s*\)",
            norm
        ):
            return "CRORES", 10000000.0, "Reported in ₹ Crores — multiplied by 10,000,000 to normalize to absolute currency"

        # 2. Lakhs (10^5)
        if indian_allowed and re.search(r"\b(?:in\s+)?(?:rs\.?|inr|₹)?\s*(?:lakhs?|lacs?)\b|\b(?:in\s+(?:lakhs?|lacs?))\b|\b(?:lakhs?|lacs?)\b", norm):
            return "LAKHS", 100000.0, "Reported in ₹ Lakhs — multiplied by 100,000 to normalize to absolute currency"

        # 3. Millions (10^6)
        if re.search(r"\b(?:in\s+)?(?:usd|\$|eur|€|sgd|gbp|£|inr|₹)?\s*(?:millions?|mn)\b|\b(?:in\s+millions?)\b|\bmillions?\b", norm):
            return "MILLIONS", 1000000.0, "Reported in Millions — multiplied by 1,000,000 to normalize to absolute currency"

        # 4. Ten Thousands (10^4)
        if re.search(r"\b(?:in\s+)?(?:ten\s+thousands?|10\s*thousands?|10k)\b", norm):
            return "TEN_THOUSAND", 10000.0, "Reported in Ten Thousands — multiplied by 10,000 to normalize to absolute currency"

        # 5. Thousands (10^3) — require apostrophe `'000` or `in 000s` (never bare `000`)
        if re.search(r"\b(?:in\s+)?(?:usd|\$|eur|€|sgd|gbp|£|inr|₹)?\s*(?:thousands?|'000s?)\b|\b(?:in\s+'?000s?)\b|\bthousands?\b", norm):
            return "THOUSANDS", 1000.0, "Reported in Thousands — multiplied by 1,000 to normalize to absolute currency"

        # 6. Hundreds (10^2)
        if re.search(r"\b(?:in\s+)?(?:hundreds?|'00)\b|\bhundreds?\b", norm):
            return "HUNDREDS", 100.0, "Reported in Hundreds — multiplied by 100 to normalize to absolute currency"

        # 7. Tens (10^1)
        if re.search(r"\b(?:in\s+tens)\b", norm):
            return "TENS", 10.0, "Reported in Tens — multiplied by 10 to normalize to absolute currency"

        return None

    @classmethod
    def _detect_denomination(
        cls,
        sample_rows: Optional[List[List[str]]] = None,
        sheet_name: Optional[str] = None,
        filename: Optional[str] = None,
        detected_columns: Optional[Dict[str, str]] = None,
        entity_currency: Optional[str] = None,
        reporting_currency: Optional[str] = None,
    ) -> Tuple[str, float, str]:
        """Detects financial scale denomination.

        1. Inspects the mapped Amount/Debit/Credit header(s) FIRST so reference columns like
           'Translated INR Cr 2025' never override '31-Mar-2025 (USD mn)'.
        2. Gates Indian-specific units (Crores, Lakhs) so non-INR entities never inherit 'INR Cr' from
           translated reporting-currency columns.
        """
        ent_curr_clean = (entity_currency or "").strip().upper()
        allow_indian_units = (not ent_curr_clean) or (ent_curr_clean == "INR")

        # Step A: Highest priority — inspect mapped functional-currency column headers first
        if detected_columns:
            col_headers = []
            for k in ("amount", "net_amount", "debit", "credit"):
                v = detected_columns.get(k)
                if v and v not in col_headers:
                    col_headers.append(str(v))
            if col_headers:
                col_text = " ".join(col_headers)
                matched = cls._match_denomination_text(
                    col_text, allow_indian_units=allow_indian_units, entity_currency=ent_curr_clean
                )
                if matched:
                    return matched

        # Step B: Sheet / Filename / Sample preamble fallback (filtering out translated/competing-currency cells)
        all_currencies = {"inr", "usd", "eur", "gbp", "sgd", "aed", "cad", "aud", "jpy", "cny", "$", "₹", "€", "£"}
        ent_tokens = {ent_curr_clean.lower()} if ent_curr_clean else set()
        if ent_curr_clean == "INR":
            ent_tokens.update({"rs", "rs.", "₹"})
        elif ent_curr_clean == "USD":
            ent_tokens.add("$")
        competing = all_currencies - ent_tokens

        filtered_cells: List[str] = []
        if sample_rows:
            for r in sample_rows[:10]:
                for c in r:
                    cs = str(c or "").strip()
                    if not cs:
                        continue
                    cs_low = cs.lower()
                    if ent_curr_clean:
                        has_competing = "translated" in cs_low or any(
                            (comp in ("$", "₹", "€", "£") and comp in cs_low)
                            or bool(re.search(rf"\b{re.escape(comp)}\b", cs_low))
                            for comp in competing
                        )
                        has_entity = any(
                            (tok in ("$", "₹", "€", "£") and tok in cs_low)
                            or bool(re.search(rf"\b{re.escape(tok)}\b", cs_low))
                            for tok in ent_tokens
                        )
                        if has_competing and not has_entity:
                            continue
                    filtered_cells.append(cs)

        fallback_corpus = f"{filename or ''} {sheet_name or ''} " + " ".join(filtered_cells)
        matched_fb = cls._match_denomination_text(
            fallback_corpus, allow_indian_units=allow_indian_units, entity_currency=ent_curr_clean
        )
        if matched_fb:
            return matched_fb

        return "UNITS", 1.0, "Reported in exact absolute currency (multiplier 1.0)"

    @classmethod
    def evaluate_currency_denomination_check(
        cls,
        entity_currency: Optional[str],
        reporting_currency: Optional[str],
        detected_columns: Optional[Dict[str, str]],
        scale_multiplier: float,
    ) -> Optional[str]:
        """Checks whether a non-base-currency entity has a competing-currency column or Indian-only scale."""
        ent_curr = (entity_currency or "").strip().upper()
        rep_curr = (reporting_currency or "").strip().upper()
        if not ent_curr or not rep_curr or ent_curr == rep_curr:
            return None

        cols = detected_columns or {}
        mapped_headers = [
            str(cols.get(k) or "").strip()
            for k in ("amount", "net_amount", "debit", "credit")
            if cols.get(k)
        ]
        all_currencies = {"inr", "usd", "eur", "gbp", "sgd", "aed", "cad", "aud", "jpy", "cny", "$", "₹", "€", "£"}
        ent_tokens = {ent_curr.lower()}
        if ent_curr == "USD":
            ent_tokens.add("$")
        elif ent_curr == "INR":
            ent_tokens.update({"rs", "rs.", "₹"})
        elif ent_curr == "EUR":
            ent_tokens.add("€")
        elif ent_curr == "GBP":
            ent_tokens.add("£")
        competing = all_currencies - ent_tokens

        for h in mapped_headers:
            h_low = re.sub(r"[_\-]+", " ", h.lower())
            has_ent = any(
                (tok in ("$", "₹", "€", "£") and tok in h_low)
                or bool(re.search(rf"\b{re.escape(tok)}\b", h_low))
                for tok in ent_tokens
            )
            has_comp = "translated" in h_low or any(
                (comp in ("$", "₹", "€", "£") and comp in h_low)
                or bool(re.search(rf"\b{re.escape(comp)}\b", h_low))
                for comp in competing
            )
            if has_comp and not has_ent:
                return (
                    f"Currency Mismatch: Entity functional currency is {ent_curr}, "
                    f"but mapped column '{h}' appears to be in a different/translated currency."
                )

        if ent_curr != "INR" and any(abs(float(scale_multiplier or 1.0) - m) < 0.1 for m in cls.INDIAN_SCALE_MULTIPLIERS):
            joined = " ".join(mapped_headers).lower()
            if not re.search(rf"\b{re.escape(ent_curr.lower())}\s*(?:crores?|cr\.?|lakh?s?|lacs?)\b", joined):
                return (
                    f"Denomination Mismatch: Entity functional currency is {ent_curr}, "
                    f"which typically uses Units/Thousands/Millions rather than Indian Lakhs/Crores."
                )

        return None

    @classmethod
    def _extract_roster(cls, target_entities: Any) -> List[Dict[str, Any]]:
        """Normalizes entities from EntityHierarchy, dicts, or lists into a roster."""
        roster: List[Dict[str, Any]] = []
        if not target_entities:
            return roster

        if hasattr(target_entities, "entities"):  # EntityHierarchy
            for ent in target_entities.entities.values():
                roster.append({
                    "code": getattr(ent, "entity_code", ""),
                    "name": getattr(ent, "entity_name", ""),
                    "currency": getattr(ent, "input_currency", "INR"),
                    "holding": getattr(ent, "holding_percentage", 1.0)
                })
        elif isinstance(target_entities, list):
            for item in target_entities:
                if isinstance(item, dict):
                    roster.append({
                        "code": item.get("entity_code") or item.get("code", ""),
                        "name": item.get("entity_name") or item.get("name", ""),
                        "currency": item.get("input_currency") or item.get("currency", "INR"),
                        "holding": item.get("holding_percentage", 1.0)
                    })
                elif hasattr(item, "entity_code"):
                    roster.append({
                        "code": getattr(item, "entity_code", ""),
                        "name": getattr(item, "entity_name", ""),
                        "currency": getattr(item, "input_currency", "INR"),
                        "holding": getattr(item, "holding_percentage", 1.0)
                    })
                elif isinstance(item, str):
                    roster.append({
                        "code": item,
                        "name": item,
                        "currency": "INR",
                        "holding": 1.0
                    })
        return roster

    @staticmethod
    def _sanitize_ai_columns(
        ai_cols: Optional[Dict[str, Any]],
        valid_headers: List[str],
    ) -> Dict[str, str]:
        """Ensures every column returned by Gemini exists in the sheet's actual header row."""
        if not ai_cols or not isinstance(ai_cols, dict):
            return {}
        if not valid_headers:
            return {}
        header_map = {str(h).strip().lower(): str(h).strip() for h in valid_headers if str(h).strip()}
        cleaned: Dict[str, str] = {}
        for k, v in ai_cols.items():
            if not v or not isinstance(v, str):
                continue
            v_clean = v.strip()
            if v_clean.lower() in header_map:
                cleaned[k] = header_map[v_clean.lower()]
        # If AI returned a single signed amount column without debit/credit, expose it consistently
        if cleaned.get("amount") and not cleaned.get("debit") and not cleaned.get("credit"):
            cleaned["debit"] = cleaned["amount"]
            cleaned["credit"] = cleaned["amount"]
            cleaned["net_amount"] = cleaned["amount"]
        elif cleaned.get("debit") and cleaned.get("credit") and cleaned["debit"] == cleaned["credit"]:
            cleaned["amount"] = cleaned["debit"]
            cleaned["net_amount"] = cleaned["debit"]
        return cleaned

    @classmethod
    def _run_dry_run_invariants(
        cls,
        file_bytes: Optional[bytes],
        filename: str,
        sheet_name: Optional[str],
        entity_code: Optional[str],
        entity_currency: Optional[str],
        reporting_currency: Optional[str],
        expected_period: Optional[str],
        detected_columns: Dict[str, str],
        scale_multiplier: float,
        summary_row_labels: Optional[List[str]] = None,
        is_wide_matrix: Optional[bool] = None,
    ) -> Tuple[str, Dict[str, Any], List[str]]:
        """Runs an in-memory dry-run parse + TBValidator check to catch unseen layout errors early."""
        warnings: List[str] = []
        curr_warn = cls.evaluate_currency_denomination_check(
            entity_currency=entity_currency,
            reporting_currency=reporting_currency,
            detected_columns=detected_columns,
            scale_multiplier=scale_multiplier,
        )
        if curr_warn:
            warnings.append(curr_warn)

        if not file_bytes or not entity_code:
            return "SKIPPED", {}, warnings

        has_code = bool(detected_columns.get("account_code"))
        has_amt = bool(detected_columns.get("debit") or detected_columns.get("credit") or detected_columns.get("amount"))
        if not (has_code and has_amt):
            return "FAIL", {"errors": ["Missing required Account Code or Debit/Credit/Amount column mapping."]}, warnings

        try:
            col_overrides = {
                k: v for k, v in detected_columns.items()
                if k in ("account_code", "account_description", "debit", "credit", "amount", "net_amount", "ic_flag", "ic_counterparty") and v
            }
            raw_tb = FlexibleTBParser.parse_file(
                file_path_or_bytes=file_bytes,
                filename=filename,
                entity_code=entity_code,
                period=expected_period or "31-Mar-2024",
                currency=entity_currency or "INR",
                column_overrides=col_overrides,
                sheet_name=sheet_name,
                scale_multiplier=scale_multiplier or 1.0,
                extra_summary_labels=summary_row_labels,
                allow_wide_matrix=is_wide_matrix,
            )
            # Validate internal accounting invariants (skip expected_period check here since date_status handles it)
            v_res = TBValidator.validate(raw_tb, expected_period=None, expected_entity=entity_code)
            blocking = [e.message for e in v_res.errors if e.severity == "BLOCKING"]
            summary = {
                "row_count": v_res.checked_rows,
                "total_debit": v_res.total_debit,
                "total_credit": v_res.total_credit,
                "net_diff": v_res.net_difference,
                "errors": blocking[:5],
            }
            if not v_res.is_valid or blocking:
                return "FAIL", summary, warnings + blocking[:3]
            return "PASS", summary, warnings
        except Exception as exc:
            msg = f"Dry-run parse failed: {str(exc)[:180]}"
            return "FAIL", {"errors": [msg]}, warnings + [msg]

    @classmethod
    def _scale_metadata_from_denomination(cls, denom_name: str, mult_fallback: float = 1.0) -> Tuple[str, float, str]:
        d = (denom_name or "UNITS").strip().upper()
        table = {
            "TEN_CRORES": (100000000.0, "Reported in Ten Crores — multiplied by 100,000,000 to normalize to absolute currency"),
            "CRORES": (10000000.0, "Reported in ₹ Crores — multiplied by 10,000,000 to normalize to absolute currency"),
            "LAKHS": (100000.0, "Reported in ₹ Lakhs — multiplied by 100,000 to normalize to absolute currency"),
            "MILLIONS": (1000000.0, "Reported in Millions — multiplied by 1,000,000 to normalize to absolute currency"),
            "TEN_THOUSAND": (10000.0, "Reported in Ten Thousands — multiplied by 10,000 to normalize to absolute currency"),
            "THOUSANDS": (1000.0, "Reported in Thousands — multiplied by 1,000 to normalize to absolute currency"),
            "HUNDREDS": (100.0, "Reported in Hundreds — multiplied by 100 to normalize to absolute currency"),
            "TENS": (10.0, "Reported in Tens — multiplied by 10 to normalize to absolute currency"),
            "UNITS": (1.0, "Reported in exact absolute currency (multiplier 1.0)"),
        }
        if d in table:
            m, instr = table[d]
            return d, m, instr
        return "UNITS", mult_fallback or 1.0, "Reported in exact absolute currency (multiplier 1.0)"

    @classmethod
    def _populate_fx_entries(
        cls,
        cf: ClassifiedFile,
        file_bytes: Optional[bytes],
        filename: str,
        sheet_name: Optional[str],
        expected_period: Optional[str],
        reporting_currency: str,
        roster: List[Dict[str, Any]],
        use_ai: bool = True,
    ) -> None:
        """Extracts period-matched FXRateEntry records for FX_RATES sheets (with AI fallback for pivoted sheets)."""
        if cf.file_type != "FX_RATES" or not file_bytes:
            return
        req_currs = sorted({
            str(e.get("currency") or "").strip().upper()
            for e in (roster or [])
            if e.get("currency") and str(e.get("currency")).strip().upper() != (reporting_currency or "INR").strip().upper()
        })
        try:
            fx_table, fx_method = FlexibleTBParser.parse_fx_rates_with_ai(
                file_path_or_bytes=file_bytes,
                filename=filename,
                sheet_name=sheet_name,
                reporting_currency=reporting_currency or "INR",
                as_on_date=expected_period or "31-Mar-2024",
                column_overrides=cf.detected_columns or None,
                use_ai=use_ai,
                required_currencies=req_currs,
            )
            cf.fx_entries = [
                {
                    "from_currency": e.from_currency,
                    "to_currency": e.to_currency,
                    "as_on_date": e.as_on_date,
                    "closing_rate": e.closing_rate,
                    "average_rate": e.average_rate,
                    "historical_rate": e.historical_rate,
                    "swap_rate": e.swap_rate,
                }
                for e in fx_table.entries
            ]
            if fx_method == "GEMINI_AI" and cf.classification_method == "DETERMINISTIC":
                cf.classification_method = "DETERMINISTIC+AI_VALIDATED"
                cf.ai_validated = True
            if cf.fx_entries and cf.date_status in ("MULTI_PERIOD", "MATCH"):
                cf.needs_review = False
        except Exception:
            pass

    @classmethod
    def classify_sheet_or_file(
        cls,
        file_bytes: bytes,
        filename: str,
        sheet_name: Optional[str] = None,
        sample_rows: Optional[List[List[str]]] = None,
        all_sheet_names: Optional[List[str]] = None,
        expected_period: Optional[str] = None,
        target_entities: Optional[Any] = None,
        use_deterministic: bool = True,
        use_ai: bool = True,
        confidence_threshold: Optional[float] = None,
        reporting_currency: Optional[str] = None,
        tail_rows: Optional[List[List[str]]] = None,
        column_profiles: Optional[List[Dict[str, Any]]] = None,
    ) -> ClassifiedFile:
        """Classifies a sheet or standalone file across 3 dual-engine modes with dry-run invariant verification."""
        threshold = confidence_threshold if confidence_threshold is not None else config.ai_confidence_threshold
        roster = cls._extract_roster(target_entities)
        rep_curr = reporting_currency or (
            getattr(target_entities, "reporting_currency", None) if target_entities is not None else None
        ) or "INR"

        fname_lower = filename.lower()
        sname_lower = (sheet_name or "").lower()
        sheets_list = all_sheet_names or ([sheet_name] if sheet_name else ["Sheet1"])
        rows = sample_rows or []

        # Build column profiles & tail rows if caller passed raw sample_rows directly
        if rows and (column_profiles is None or tail_rows is None):
            snap = cls._build_snapshot_from_rows(rows)
            if tail_rows is None:
                tail_rows = snap["tail_rows"]
            if column_profiles is None:
                column_profiles = snap["column_profiles"]
        tail_rows = tail_rows or []
        column_profiles = column_profiles or []

        focused_date_text = cls._build_focused_date_text(filename, sheet_name, rows, column_profiles)
        date_status, detected_date = cls._evaluate_date_discrepancy(focused_date_text, expected_period)

        det_proposal_cf: Optional[ClassifiedFile] = None
        matched_ent = None
        matched_conf = 0.0
        ftype = "CURRENT_TB"

        # -------------------------------------------------------------
        # Tier 1: Deterministic Engine (when Check deterministic = ON)
        # -------------------------------------------------------------
        if use_deterministic:
            sname_norm = sname_lower.replace("_", " ")
            fname_norm = fname_lower.replace("_", " ")

            # 1. Chart of Accounts Master
            if any(k in sname_lower or k in sname_norm for k in ["chart of accounts", "chart_of_accounts", "account_master"]) or \
               "coa" in sname_norm.split() or \
               any(k in fname_lower or k in fname_norm for k in ["chart of accounts", "chart_of_accounts", "account_master", "group coa"]) or \
               "coa" in fname_norm.split():
                det_proposal_cf = ClassifiedFile(
                    filename=filename,
                    sheet_name=sheet_name,
                    file_type="COA_MASTER",
                    confidence=1.0,
                    classification_method="DETERMINISTIC",
                    reasoning="Identified Group Chart of Accounts via explicit sheet or file title.",
                    needs_review=False,
                    sheet_names=sheets_list,
                    sample_rows=rows[:5],
                    tail_rows=tail_rows,
                    column_profiles=column_profiles,
                    raw_data=file_bytes
                )

            # 2. Entity Structure / Ownership
            elif any(k in sname_lower or k in sname_norm for k in ["entity structure", "entity_structure", "ownership", "ownership_structure", "hierarchy"]) or \
                 any(k in fname_lower or k in fname_norm for k in ["entity structure", "entity_structure", "ownership", "ownership_structure", "hierarchy"]):
                det_proposal_cf = ClassifiedFile(
                    filename=filename,
                    sheet_name=sheet_name,
                    file_type="ENTITY_STRUCTURE",
                    confidence=1.0,
                    classification_method="DETERMINISTIC",
                    reasoning="Identified Entity Structure / Ownership matrix.",
                    needs_review=False,
                    sheet_names=sheets_list,
                    sample_rows=rows[:5],
                    tail_rows=tail_rows,
                    column_profiles=column_profiles,
                    raw_data=file_bytes
                )

            # 3. FX Rates Table
            elif (
                any(k in sname_lower or k in sname_norm for k in ["fx_rate", "fx rate", "fxrates", "exchange rate", "exchange_rate", "forex"]) or
                any(k in fname_lower or k in fname_norm for k in ["fx_rate", "fx rate", "fxrates", "exchange rate", "exchange_rate", "forex"]) or
                "fx" in sname_norm.split()
            ):
                det_cols = cls._detect_columns_from_sample(rows, is_fx=True, expected_period=expected_period, column_profiles=column_profiles)
                reason = f"Identified FX rate table for period {expected_period or '31-Mar-2024'}."
                needs_rev = False
                if date_status == "MISMATCH":
                    needs_rev = True
                    reason += f" [Period Mismatch: Found {detected_date} vs Run Date {expected_period}]"

                det_proposal_cf = ClassifiedFile(
                    filename=filename,
                    sheet_name=sheet_name,
                    file_type="FX_RATES",
                    period=expected_period,
                    confidence=0.98,
                    classification_method="DETERMINISTIC",
                    reasoning=reason,
                    needs_review=needs_rev,
                    sheet_names=sheets_list,
                    detected_columns=det_cols,
                    sample_rows=rows[:5],
                    tail_rows=tail_rows,
                    column_profiles=column_profiles,
                    date_status=date_status,
                    detected_period=detected_date,
                    raw_data=file_bytes
                )

            # 4. Intercompany Transactions / Schedules
            elif any(k in fname_lower for k in ["intercompany", "ic_trans", "ic_elim", "ic_schedule", "reciprocal"]) or \
                 any(k in sname_lower for k in ["ic_eliminations", "intercompany", "ic eliminations"]):
                det_proposal_cf = ClassifiedFile(
                    filename=filename,
                    sheet_name=sheet_name,
                    file_type="INTERCOMPANY_SCHEDULE",
                    confidence=0.95,
                    classification_method="DETERMINISTIC",
                    reasoning="Identified Intercompany Transactions Schedule.",
                    needs_review=False,
                    sheet_names=sheets_list,
                    sample_rows=rows[:5],
                    tail_rows=tail_rows,
                    column_profiles=column_profiles,
                    raw_data=file_bytes
                )

            # 5. Deterministic Trial Balance (with Entity matching)
            else:
                if sheet_name:
                    for ent in roster:
                        code = ent["code"].lower().strip()
                        if not code:
                            continue
                        code_pattern = rf"(^|[_\-\s\(\)\.\[\]]){re.escape(code)}([_\-\s\(\)\.\[\]]|\.|$)"
                        if re.search(code_pattern, sname_lower):
                            matched_ent = ent
                            matched_conf = 0.96
                            break

                    if not matched_ent:
                        if any(w in sname_norm.split() for w in ["parent", "holding", "parent company"]) or \
                           ("parent" in sname_lower and "sub" not in sname_norm.split()):
                            parent_ent = next((e for e in roster if e.get("holding", 1.0) == 1.0), roster[0] if roster else None)
                            if parent_ent:
                                matched_ent = parent_ent
                                matched_conf = 0.96

                    if not matched_ent:
                        m_sub = re.search(r"(?:subsidiary|sub|s)[_\s-]*([a-z0-9]+)", sname_lower)
                        if m_sub:
                            tok = m_sub.group(1).lower()
                            for ent in roster:
                                ent_c = ent["code"].lower()
                                ent_n = ent["name"].lower()
                                if ent_c.endswith(tok) or f"_{tok}" in ent_c or ent_c == tok or f"s{tok}" in ent_c or ent_n == tok:
                                    matched_ent = ent
                                    matched_conf = 0.96
                                    break

                    if not matched_ent:
                        for ent in roster:
                            name_clean = re.sub(r"[^a-z0-9]", "", ent["name"].lower())
                            sname_clean = re.sub(r"[^a-z0-9]", "", sname_lower)
                            if len(name_clean) >= 2 and (name_clean == sname_clean or name_clean in sname_clean.split()):
                                matched_ent = ent
                                matched_conf = 0.94
                                break

                if not matched_ent:
                    for ent in roster:
                        code = ent["code"].lower().strip()
                        if not code:
                            continue
                        code_pattern = rf"(^|[_\-\s\(\)\.\[\]]){re.escape(code)}([_\-\s\(\)\.\[\]]|\.|$)"
                        if re.search(code_pattern, fname_lower):
                            matched_ent = ent
                            matched_conf = 0.92
                            break

                if not matched_ent:
                    m_sub_f = re.search(r"(?:subsidiary|sub|s)[_\s-]*([a-z0-9]+)", fname_lower)
                    if m_sub_f:
                        tok_f = m_sub_f.group(1).lower()
                        for ent in roster:
                            ent_c = ent["code"].lower()
                            ent_n = ent["name"].lower()
                            if ent_c.endswith(tok_f) or f"_{tok_f}" in ent_c or ent_c == tok_f or f"s{tok_f}" in ent_c or ent_n == tok_f or f"sub_{tok_f}" in ent_c:
                                matched_ent = ent
                                matched_conf = 0.90
                                break

                if not matched_ent:
                    for ent in roster:
                        if ent.get("holding", 1.0) == 1.0 and ("parent" in fname_lower or "_p_" in fname_lower or fname_lower.endswith("_p")):
                            matched_ent = ent
                            matched_conf = 0.90
                            break

                GENERIC_TOKENS = {"subsidiary", "sub", "company", "corp", "corporation", "inc", "ltd", "limited", "pvt", "private", "llc", "group"}
                if not matched_ent:
                    for ent in roster:
                        name_clean = re.sub(r"[^a-z0-9]", "", ent["name"].lower())
                        fname_clean = re.sub(r"[^a-z0-9]", "", fname_lower)
                        if len(name_clean) >= 3 and name_clean in fname_clean:
                            matched_ent = ent
                            matched_conf = 0.93
                            break
                        distinct_tokens = [t for t in re.split(r"[_\-\s]+", ent["name"].lower()) if len(t) > 2 and t not in GENERIC_TOKENS]
                        if distinct_tokens and all(t in fname_lower for t in distinct_tokens):
                            matched_ent = ent
                            matched_conf = 0.90
                            break

                is_prior = "prior" in sname_lower or "prior" in fname_lower or "opening" in sname_lower or "py" in fname_lower
                ftype = "PRIOR_TB" if is_prior else "CURRENT_TB"

                if matched_ent:
                    ent_curr = matched_ent.get("currency", "INR")
                    det_cols = cls._detect_columns_from_sample(
                        rows,
                        is_fx=False,
                        expected_period=expected_period,
                        entity_currency=ent_curr,
                        column_profiles=column_profiles,
                    )
                    det_denom, det_multiplier, det_instruction = cls._detect_denomination(
                        rows,
                        sheet_name,
                        filename,
                        detected_columns=det_cols,
                        entity_currency=ent_curr,
                        reporting_currency=rep_curr,
                    )
                    has_acct_code = bool(det_cols.get("account_code"))

                    if rows and not has_acct_code:
                        det_proposal_cf = ClassifiedFile(
                            filename=filename,
                            sheet_name=sheet_name,
                            file_type="UNKNOWN",
                            confidence=0.40,
                            classification_method="DETERMINISTIC",
                            reasoning=f"Sheet '{sheet_name}' contains supplementary data without account codes. Categorized as unassigned / extra.",
                            needs_review=True,
                            sheet_names=sheets_list,
                            sample_rows=rows[:5],
                            tail_rows=tail_rows,
                            column_profiles=column_profiles,
                            is_extra_unassigned=True,
                            candidates=roster,
                            raw_data=file_bytes
                        )
                    else:
                        reason = f"Deterministically matched legal entity '{matched_ent['name']}' ({matched_ent['code']})."
                        needs_rev = False
                        if date_status == "MISMATCH" and not is_prior:
                            matched_conf = 0.40
                            needs_rev = True
                            reason = f"Period Discrepancy: Uploaded sheet pertains to {detected_date}, but selected consolidation run date is {expected_period}."

                        if matched_conf >= threshold or not use_ai:
                            det_proposal_cf = ClassifiedFile(
                                filename=filename,
                                sheet_name=sheet_name,
                                file_type=ftype,
                                entity_code=matched_ent["code"],
                                entity_name=matched_ent["name"],
                                period=expected_period,
                                currency=ent_curr,
                                confidence=matched_conf,
                                classification_method="DETERMINISTIC",
                                reasoning=reason,
                                needs_review=needs_rev,
                                sheet_names=sheets_list,
                                detected_columns=det_cols,
                                sample_rows=rows[:5],
                                tail_rows=tail_rows,
                                column_profiles=column_profiles,
                                date_status=date_status,
                                detected_period=detected_date,
                                candidates=roster,
                                denomination=det_denom,
                                scale_multiplier=det_multiplier,
                                scale_instruction=det_instruction,
                                ic_columns_present=bool(det_cols.get("ic_flag") or det_cols.get("ic_counterparty")),
                                raw_data=file_bytes
                            )

        # -------------------------------------------------------------
        # Tier 2: Gemini AI Validation / Independent AI Verification
        #   - When AI agents = ON and sheet has inspectable rows:
        #     * If Check deterministic = ON: AI ALWAYS validates & refines det_proposal_cf
        #     * If Check deterministic = OFF: AI individually inspects & classifies every sheet
        # -------------------------------------------------------------
        if use_ai and config.validate_api_key_strict() and rows:
            skip_ai_for_structural_master = (
                det_proposal_cf is not None
                and det_proposal_cf.file_type in ("COA_MASTER", "ENTITY_STRUCTURE")
            )
            if not skip_ai_for_structural_master:
                mode_label = "VALIDATE_DETERMINISTIC" if (use_deterministic and det_proposal_cf is not None) else "INDEPENDENT_AI"
                det_prop_dict = None
                if det_proposal_cf is not None:
                    det_prop_dict = {
                        "file_type": det_proposal_cf.file_type,
                        "entity_code": det_proposal_cf.entity_code,
                        "currency": det_proposal_cf.currency,
                        "detected_columns": det_proposal_cf.detected_columns,
                        "denomination": det_proposal_cf.denomination,
                        "scale_multiplier": det_proposal_cf.scale_multiplier,
                        "date_status": det_proposal_cf.date_status,
                        "detected_period": det_proposal_cf.detected_period,
                    }

                ai_cf = cls._classify_with_gemini(
                    preview={
                        "filename": filename,
                        "sheet_name": sheet_name,
                        "sheets": sheets_list,
                        "sample_rows": rows[:12],
                        "tail_rows": tail_rows,
                        "column_profiles": column_profiles,
                    },
                    roster=roster,
                    expected_period=expected_period,
                    reporting_currency=rep_curr,
                    threshold=threshold,
                    mode_label=mode_label,
                    deterministic_proposal=det_prop_dict,
                )

                if ai_cf:
                    ai_cf.raw_data = file_bytes
                    ai_cf.candidates = roster
                    ai_cf.sample_rows = rows[:5]
                    ai_cf.tail_rows = tail_rows
                    ai_cf.column_profiles = column_profiles
                    ai_cf.ai_validated = True

                    # Post-AI header verification & fallback
                    valid_headers = [p["header"] for p in column_profiles] if column_profiles else (
                        [str(c).strip() for c in rows[0] if str(c).strip()] if rows else []
                    )
                    sanitized_cols = cls._sanitize_ai_columns(ai_cf.detected_columns, valid_headers)
                    if not sanitized_cols:
                        sanitized_cols = cls._detect_columns_from_sample(
                            rows,
                            is_fx=(ai_cf.file_type == "FX_RATES"),
                            expected_period=expected_period,
                            entity_currency=ai_cf.currency,
                            column_profiles=column_profiles,
                        )
                    ai_cf.detected_columns = sanitized_cols
                    ai_cf.ic_columns_present = bool(sanitized_cols.get("ic_flag") or sanitized_cols.get("ic_counterparty"))

                    # Currency-aware denomination check on AI output (prevent Indian units on non-INR from translated cols)
                    ent_curr_eff = ai_cf.currency or "INR"
                    if ent_curr_eff.upper() != "INR" and ai_cf.denomination in cls.INDIAN_SCALE_DENOMINATIONS:
                        det_d, det_m, det_i = cls._detect_denomination(
                            rows, sheet_name, filename,
                            detected_columns=sanitized_cols,
                            entity_currency=ent_curr_eff,
                            reporting_currency=rep_curr,
                        )
                        ai_cf.denomination = det_d
                        ai_cf.scale_multiplier = det_m
                        ai_cf.scale_instruction = det_i

                    # Respect Gemini AI's independent date verification verdict; only apply deterministic date mismatch if AI did not return a date_status
                    if not ai_cf.ai_validated and date_status == "MISMATCH" and ai_cf.file_type != "PRIOR_TB":
                        ai_cf.date_status = date_status
                        ai_cf.detected_period = detected_date
                        ai_cf.needs_review = True
                    elif ai_cf.date_status in ("MISMATCH", "MULTI_PERIOD") and ai_cf.file_type != "PRIOR_TB":
                        ai_cf.needs_review = True
                        if "Period Mismatch" not in ai_cf.reasoning and ai_cf.detected_period:
                            ai_cf.reasoning += f" [Period Verification: {ai_cf.detected_period} vs Run Date {expected_period}]"

                    if use_deterministic and det_proposal_cf is not None:
                        ai_cf.classification_method = "DETERMINISTIC+AI_VALIDATED"
                    else:
                        ai_cf.classification_method = "GEMINI_AI"

                    # Run dry-run accounting invariants & 1-pass self-correction if needed
                    if ai_cf.file_type in ("CURRENT_TB", "PRIOR_TB") and ai_cf.entity_code:
                        dr_status, dr_summary, dr_warnings = cls._run_dry_run_invariants(
                            file_bytes=file_bytes,
                            filename=filename,
                            sheet_name=sheet_name,
                            entity_code=ai_cf.entity_code,
                            entity_currency=ai_cf.currency,
                            reporting_currency=rep_curr,
                            expected_period=expected_period,
                            detected_columns=ai_cf.detected_columns,
                            scale_multiplier=ai_cf.scale_multiplier,
                            summary_row_labels=ai_cf.summary_row_labels,
                            is_wide_matrix=ai_cf.is_wide_matrix,
                        )
                        if dr_status == "FAIL":
                            retry_feedback = {
                                "failed_columns": ai_cf.detected_columns,
                                "failed_denomination": ai_cf.denomination,
                                "dry_run_errors": dr_summary.get("errors", []),
                                "dry_run_totals": {
                                    "row_count": dr_summary.get("row_count"),
                                    "total_debit": dr_summary.get("total_debit"),
                                    "total_credit": dr_summary.get("total_credit"),
                                    "net_diff": dr_summary.get("net_diff"),
                                },
                            }
                            retry_cf = cls._classify_with_gemini(
                                preview={
                                    "filename": filename,
                                    "sheet_name": sheet_name,
                                    "sheets": sheets_list,
                                    "sample_rows": rows[:12],
                                    "tail_rows": tail_rows,
                                    "column_profiles": column_profiles,
                                },
                                roster=roster,
                                expected_period=expected_period,
                                reporting_currency=rep_curr,
                                threshold=threshold,
                                mode_label="SELF_CORRECTION_RETRY",
                                deterministic_proposal=det_prop_dict,
                                self_correction_feedback=retry_feedback,
                            )
                            if retry_cf:
                                retry_cols = cls._sanitize_ai_columns(retry_cf.detected_columns, valid_headers)
                                if retry_cols:
                                    retry_cf.detected_columns = retry_cols
                                    retry_cf.raw_data = file_bytes
                                    retry_cf.candidates = roster
                                    retry_cf.sample_rows = rows[:5]
                                    retry_cf.tail_rows = tail_rows
                                    retry_cf.column_profiles = column_profiles
                                    retry_cf.ai_validated = True
                                    retry_cf.ic_columns_present = bool(retry_cols.get("ic_flag") or retry_cols.get("ic_counterparty"))
                                    retry_cf.classification_method = ai_cf.classification_method
                                    retry_cf.token_usage = {
                                        "prompt_tokens": (ai_cf.token_usage.get("prompt_tokens", 0) + retry_cf.token_usage.get("prompt_tokens", 0)),
                                        "completion_tokens": (ai_cf.token_usage.get("completion_tokens", 0) + retry_cf.token_usage.get("completion_tokens", 0)),
                                    }
                                    dr2_status, dr2_summary, dr2_warnings = cls._run_dry_run_invariants(
                                        file_bytes=file_bytes,
                                        filename=filename,
                                        sheet_name=sheet_name,
                                        entity_code=retry_cf.entity_code,
                                        entity_currency=retry_cf.currency,
                                        reporting_currency=rep_curr,
                                        expected_period=expected_period,
                                        detected_columns=retry_cf.detected_columns,
                                        scale_multiplier=retry_cf.scale_multiplier,
                                        summary_row_labels=retry_cf.summary_row_labels,
                                        is_wide_matrix=retry_cf.is_wide_matrix,
                                    )
                                    ai_cf = retry_cf
                                    dr_status, dr_summary, dr_warnings = dr2_status, dr2_summary, dr2_warnings

                        ai_cf.dry_run_status = dr_status
                        ai_cf.dry_run_summary = dr_summary
                        for w in dr_warnings:
                            if w and w not in ai_cf.warnings:
                                ai_cf.warnings.append(w)
                        if dr_status == "FAIL":
                            ai_cf.needs_review = True

                    if ai_cf.file_type == "FX_RATES":
                        cls._populate_fx_entries(
                            ai_cf, file_bytes, filename, sheet_name, expected_period, rep_curr, roster, use_ai=use_ai
                        )
                    return ai_cf
                elif det_proposal_cf is not None:
                    det_proposal_cf.warnings.append("AI inspection returned no response; deterministic verification applied.")
                    return det_proposal_cf

        # If deterministic produced a confident proposal (and AI is OFF or unavailable), finalize with dry-run check
        if det_proposal_cf is not None:
            if det_proposal_cf.file_type == "FX_RATES":
                cls._populate_fx_entries(
                    det_proposal_cf, file_bytes, filename, sheet_name, expected_period, rep_curr, roster, use_ai=False
                )
            if det_proposal_cf.file_type in ("CURRENT_TB", "PRIOR_TB") and det_proposal_cf.entity_code:
                dr_status, dr_summary, dr_warnings = cls._run_dry_run_invariants(
                    file_bytes=file_bytes,
                    filename=filename,
                    sheet_name=sheet_name,
                    entity_code=det_proposal_cf.entity_code,
                    entity_currency=det_proposal_cf.currency,
                    reporting_currency=rep_curr,
                    expected_period=expected_period,
                    detected_columns=det_proposal_cf.detected_columns,
                    scale_multiplier=det_proposal_cf.scale_multiplier,
                    summary_row_labels=det_proposal_cf.summary_row_labels,
                    is_wide_matrix=det_proposal_cf.is_wide_matrix,
                )
                det_proposal_cf.dry_run_status = dr_status
                det_proposal_cf.dry_run_summary = dr_summary
                det_proposal_cf.warnings.extend(w for w in dr_warnings if w not in det_proposal_cf.warnings)
                if dr_status == "FAIL" or any("Mismatch" in w for w in dr_warnings):
                    det_proposal_cf.needs_review = True
            return det_proposal_cf

        # -------------------------------------------------------------
        # Tier 3: Human-in-the-Loop Fallback
        # -------------------------------------------------------------
        best_code = matched_ent["code"] if (use_deterministic and matched_ent) else None
        best_name = matched_ent["name"] if (use_deterministic and matched_ent) else None
        best_curr = matched_ent["currency"] if (use_deterministic and matched_ent) else "INR"
        best_conf = matched_conf if (use_deterministic and matched_conf) else 0.50

        is_extra = best_code is None and not any(k in sname_lower for k in ["fx", "rate", "currency", "tb", "ledger", "trial", "balance", "gl"])
        det_cols = cls._detect_columns_from_sample(
            rows,
            is_fx=False,
            expected_period=expected_period,
            entity_currency=best_curr,
            column_profiles=column_profiles,
        )
        det_denom, det_multiplier, det_instruction = cls._detect_denomination(
            rows,
            sheet_name,
            filename,
            detected_columns=det_cols,
            entity_currency=best_curr if best_code else None,
            reporting_currency=rep_curr,
        )

        reasoning_msg = f"Confidence ({best_conf:.2f}) below threshold ({threshold:.2f}). Routed to Human-in-the-Loop review."
        if not use_ai and use_deterministic:
            reasoning_msg = f"Deterministic confidence ({best_conf:.2f}) below threshold ({threshold:.2f}) with 0 AI tokens spent. Routed to Human-in-the-Loop."
        elif not use_deterministic and use_ai:
            reasoning_msg = "Independent AI verification unavailable or returned no match. Manual review required."
        elif not use_deterministic and not use_ai:
            reasoning_msg = "Both Deterministic and AI classification bypassed. Manual review required."

        fb_cf = ClassifiedFile(
            filename=filename,
            sheet_name=sheet_name,
            file_type=ftype if best_code else "UNKNOWN",
            entity_code=best_code,
            entity_name=best_name,
            period=expected_period,
            currency=best_curr,
            confidence=best_conf,
            classification_method="DETERMINISTIC" if best_code else "FALLBACK",
            reasoning=reasoning_msg,
            needs_review=True,
            sheet_names=sheets_list,
            detected_columns=det_cols,
            sample_rows=rows[:5],
            tail_rows=tail_rows,
            column_profiles=column_profiles,
            date_status=date_status,
            detected_period=detected_date,
            is_extra_unassigned=is_extra,
            candidates=roster,
            denomination=det_denom,
            scale_multiplier=det_multiplier,
            scale_instruction=det_instruction,
            ic_columns_present=bool(det_cols.get("ic_flag") or det_cols.get("ic_counterparty")),
            raw_data=file_bytes
        )
        if fb_cf.file_type in ("CURRENT_TB", "PRIOR_TB") and fb_cf.entity_code:
            dr_status, dr_summary, dr_warnings = cls._run_dry_run_invariants(
                file_bytes=file_bytes,
                filename=filename,
                sheet_name=sheet_name,
                entity_code=fb_cf.entity_code,
                entity_currency=fb_cf.currency,
                reporting_currency=rep_curr,
                expected_period=expected_period,
                detected_columns=fb_cf.detected_columns,
                scale_multiplier=fb_cf.scale_multiplier,
            )
            fb_cf.dry_run_status = dr_status
            fb_cf.dry_run_summary = dr_summary
            fb_cf.warnings.extend(dr_warnings)
        return fb_cf

    @classmethod
    def _classify_with_gemini(
        cls,
        preview: Dict[str, Any],
        roster: Optional[List[Dict[str, Any]]],
        expected_period: Optional[str],
        threshold: float = 0.85,
        reporting_currency: str = "INR",
        mode_label: str = "INDEPENDENT_AI",
        deterministic_proposal: Optional[Dict[str, Any]] = None,
        self_correction_feedback: Optional[Dict[str, Any]] = None,
    ) -> Optional[ClassifiedFile]:
        """Invokes Gemini Agentic Brain to verify or independently classify layouts, columns, and denomination."""
        try:
            import google.genai as genai
            from google.genai import types

            client = genai.Client(api_key=config.gemini_api_key)
            prompt = f"""
You are a Senior Financial Consolidation & ERP Ingestion Architect.
Inspect this uploaded worksheet/file, verify its exact accounting structure, map its columns, and determine its functional denomination.

=== CONSOLIDATION CONTEXT ===
File Name: {preview['filename']}
Sheet Name: {preview.get('sheet_name', 'Default')}
All Sheets in Workbook: {preview.get('sheets', [])}
Expected Consolidation Cutoff Date: {expected_period or '31-Mar-2024'}
User Regional Date Format Preference: {get_date_format_pref()} (use this to disambiguate slash/dash dates like 03/04/2025)
Group Reporting Currency: {reporting_currency or 'INR'}
Verification Mode: {mode_label}

In-Scope Legal Entities (code, name, functional currency):
{json.dumps(roster or [{'code': 'P', 'name': 'Parent Company', 'currency': 'INR'}], indent=2)}

=== COLUMN DATA PROFILE & NUMERIC SUMS (computed across sheet rows) ===
Each entry shows: header, unique_ratio (0..1), numeric_ratio (0..1), non_empty_count, raw_signed_sum, positive_sum, negative_sum, sample_values
{json.dumps(preview.get('column_profiles', []), indent=2)}

=== TOP SAMPLE ROWS (including header) ===
{json.dumps(preview.get('sample_rows', [])[:12])}

=== BOTTOM TAIL ROWS (footer / total / control rows) ===
{json.dumps(preview.get('tail_rows', [])[:5])}

=== DETERMINISTIC PROPOSAL TO AUDIT (null if Independent AI mode) ===
{json.dumps(deterministic_proposal, indent=2) if deterministic_proposal else "null"}

=== DRY-RUN SELF-CORRECTION FEEDBACK (null on first pass) ===
{json.dumps(self_correction_feedback, indent=2) if self_correction_feedback else "null"}

=== STRICT ACCOUNTING & LAYOUT RULES ===
1. FILE TYPE: Classify strictly as one of:
   CURRENT_TB | PRIOR_TB | INTERCOMPANY_SCHEDULE | FX_RATES | COA_MASTER | ENTITY_STRUCTURE | UNKNOWN.
2. ENTITY MATCH: Match entity_code from Known In-Scope Entities above (or null for FX_RATES / UNKNOWN).
3. ACCOUNT CODE COLUMN (`account_code`):
   - MUST hold unique GL/account identifiers (high unique_ratio, alphanumeric or numeric codes).
   - NEVER pick repeating categorical/attribute columns (e.g., "Account Nature", "Account Type", "Account Category", "Current / Non-current") even if the header contains "Account".
4. AMOUNT / DEBIT / CREDIT COLUMNS:
   - Select columns matching BOTH the matched entity's FUNCTIONAL CURRENCY and the Expected Consolidation Cutoff Date ({expected_period or '31-Mar-2024'}).
   - Use COLUMN DATA PROFILE sums to distinguish genuine Trial Balance columns (where Debits ≈ Credits or raw_signed_sum ≈ 0) from FX rates, year numbers, or translated reporting-currency columns.
   - NEVER select a "Translated ..." reporting-currency column, an FX rate column, or a different year's column as Debit/Credit/Amount.
   - Do NOT confuse "Cr" meaning Crores (e.g., "(INR Cr)", "Rs. Cr") with a Credit column.
   - If the sheet uses a SINGLE signed balance column for the target period, set "amount" to that exact column header and set "debit": null, "credit": null.
   - If the sheet uses separate Debit and Credit columns, set "debit" and "credit" to those exact headers and "amount": null.
   - For FX_RATES, map "date", "from_currency", "to_currency", "closing_rate", "average_rate", "historical_rate", "swap_rate" (using exact headers or null).
5. DENOMINATION & SCALE:
   - Determine denomination strictly from the SELECTED functional-currency Amount/Debit/Credit column header first (falling back to sheet title only if the column header has no unit).
   - NEVER infer "CRORES" or "LAKHS" from a secondary "Translated INR Cr" column when the entity's functional currency is not INR (e.g., if entity currency is USD and selected column is "(USD mn)", denomination MUST be "MILLIONS", multiplier 1000000.0).
   - Allowed denominations: UNITS (1.0), HUNDREDS (100.0), THOUSANDS (1000.0), LAKHS (100000.0), MILLIONS (1000000.0), CRORES (10000000.0), TEN_CRORES (100000000.0).
6. WIDE MATRIX CHECK (`is_wide_matrix`):
   - Set true ONLY if the sheet is a genuine multi-dimension pivot (e.g., 10+ department/branch/cost-center columns to unpivot into rows) with no single period/balance column.
   - Set false for multi-year comparative TBs, FX-rate/translated TBs, or TBs with attribute columns.
7. SUMMARY / CONTROL FOOTER ROWS (`summary_row_labels`):
   - Check BOTTOM TAIL ROWS and list any exact code/label strings representing totals, subtotals, differences, or control checks (e.g., "Grand Total", "TB CHECK", "Check") to exclude from GL rows.
8. PERIOD & DATA WARNINGS (FULL CALENDAR DATE VERIFICATION):
   - Parse exact full calendar dates (Year, Month, Day) from sheet headers, banners, and date columns (e.g., ISO `2025-03-31` is 31-Mar-2025, NOT FY 2002-03!). Disambiguate numeric slash dates using User Regional Date Format Preference (`MM/DD` vs `DD/MM`).
   - Only interpret `FY 2024-25` as 31-Mar-2025 when FY/fiscal span is explicit. Never coerce explicit calendar dates like `31 December 2025` to 31 March.
   - Compare exact period against Expected Consolidation Cutoff Date ({expected_period or '31-Mar-2024'}), return `date_status` (`MATCH` | `MISMATCH` | `MULTI_PERIOD`) and `detected_period`, and flag any currency mismatch, period mismatch, or visible imbalance in "warnings".

Return STRICT JSON matching this exact schema (use exact verbatim header strings from COLUMN DATA PROFILE for all column fields):
{{
  "file_type": "CURRENT_TB",
  "entity_code": "string or null",
  "period": "string or null",
  "currency": "string or null",
  "confidence": 0.96,
  "detected_columns": {{
    "account_code": "exact header or null",
    "account_description": "exact header or null",
    "debit": "exact header or null",
    "credit": "exact header or null",
    "amount": "exact header or null",
    "dr_cr_indicator": "exact header or null",
    "ic_flag": "exact header or null",
    "ic_counterparty": "exact header or null",
    "date": "exact header or null",
    "from_currency": "exact header or null",
    "to_currency": "exact header or null",
    "closing_rate": "exact header or null",
    "average_rate": "exact header or null",
    "historical_rate": "exact header or null",
    "swap_rate": "exact header or null"
  }},
  "denomination": "UNITS | HUNDREDS | THOUSANDS | LAKHS | MILLIONS | CRORES | TEN_CRORES",
  "scale_multiplier": 1.0,
  "scale_instruction": "string",
  "is_wide_matrix": false,
  "summary_row_labels": ["string"],
  "date_status": "MATCH | MISMATCH | MULTI_PERIOD",
  "detected_period": "string or null",
  "validated_deterministic": true,
  "corrections_applied": ["string"],
  "warnings": ["string"],
  "reasoning": "concise audit reasoning"
}}
"""
            t0 = time.perf_counter()
            response = client.models.generate_content(
                model=config.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    response_mime_type="application/json"
                )
            )
            _elapsed_ms = (time.perf_counter() - t0) * 1000.0

            usage = {}
            um = getattr(response, "usage_metadata", None)
            if um is not None:
                usage = {
                    "prompt_tokens": int(getattr(um, "prompt_token_count", 0) or 0),
                    "completion_tokens": int(getattr(um, "candidates_token_count", 0) or 0),
                }

            text = (response.text or "").strip()
            data = json.loads(text)
            conf = float(data.get("confidence", 0.90))

            ent_code = data.get("entity_code")
            matched_ent = next(
                (e for e in (roster or []) if (e.get("code") or "").lower() == str(ent_code or "").lower()
                 or (e.get("name") or "").lower() == str(ent_code or "").lower()),
                None
            )
            ent_name = matched_ent["name"] if matched_ent else None
            ent_curr = matched_ent["currency"] if matched_ent else data.get("currency")
            if matched_ent:
                ent_code = matched_ent["code"]

            ftype = data.get("file_type", "CURRENT_TB")
            is_extra = ftype == "UNKNOWN"

            raw_cols = data.get("detected_columns") or {}
            if not isinstance(raw_cols, dict):
                raw_cols = {}
            ai_cols_str = {str(k): str(v) for k, v in raw_cols.items() if v is not None and str(v).strip()}

            raw_denom = str(data.get("denomination") or "").strip().upper()
            try:
                raw_mult = float(data.get("scale_multiplier") or 1.0)
            except (ValueError, TypeError):
                raw_mult = 1.0

            if raw_denom:
                final_denom, final_mult, final_inst = cls._scale_metadata_from_denomination(raw_denom, raw_mult)
                if data.get("scale_instruction"):
                    final_inst = str(data.get("scale_instruction"))
            else:
                final_denom, final_mult, final_inst = cls._detect_denomination(
                    preview.get("sample_rows"),
                    preview.get("sheet_name"),
                    preview["filename"],
                    detected_columns=ai_cols_str,
                    entity_currency=ent_curr,
                    reporting_currency=reporting_currency,
                )

            summary_lbls = [str(x).strip() for x in (data.get("summary_row_labels") or []) if str(x).strip()]
            warnings = [str(x).strip() for x in (data.get("warnings") or []) if str(x).strip()]
            is_wide = data.get("is_wide_matrix")
            if is_wide is not None:
                is_wide = bool(is_wide)

            ai_date_status = str(data.get("date_status") or "MATCH").upper()
            if ai_date_status not in ("MATCH", "MISMATCH", "MULTI_PERIOD"):
                ai_date_status = "MATCH"
            date_needs_rev = (ai_date_status in ("MISMATCH", "MULTI_PERIOD")) and ftype != "PRIOR_TB"
            return ClassifiedFile(
                filename=preview["filename"],
                sheet_name=preview.get("sheet_name"),
                file_type=ftype,
                entity_code=ent_code,
                entity_name=ent_name,
                period=data.get("period") or expected_period,
                currency=ent_curr,
                confidence=conf,
                classification_method="GEMINI_AI",
                reasoning=str(data.get("reasoning") or "Classified via Gemini Agentic Brain layout inspection."),
                needs_review=(conf < threshold or (ent_code is None and ftype == "CURRENT_TB") or bool(warnings) or date_needs_rev),
                sheet_names=preview.get("sheets", []),
                detected_columns=ai_cols_str,
                date_status=ai_date_status,
                detected_period=data.get("detected_period") or expected_period,
                is_extra_unassigned=is_extra,
                candidates=roster or [],
                denomination=final_denom,
                scale_multiplier=final_mult,
                scale_instruction=final_inst,
                summary_row_labels=summary_lbls,
                is_wide_matrix=is_wide,
                warnings=warnings,
                ai_validated=True,
                token_usage=usage,
            )
        except Exception:
            return None

    @classmethod
    def classify_file(
        cls,
        file_bytes: bytes,
        filename: str,
        expected_period: Optional[str] = None,
        known_entities: Optional[Any] = None,
        entity_hierarchy: Optional[Any] = None,
        use_deterministic: bool = True,
        use_ai: bool = True,
        confidence_threshold: Optional[float] = None,
        reporting_currency: Optional[str] = None,
    ) -> ClassifiedFile:
        """Classifies a single file for backwards compatibility."""
        target_entities = known_entities if known_entities is not None else entity_hierarchy
        preview = cls._inspect_file_preview(file_bytes or b"", filename)
        first_sheet = preview["sheets"][0] if preview["sheets"] else None
        return cls.classify_sheet_or_file(
            file_bytes=file_bytes,
            filename=filename,
            sheet_name=first_sheet,
            sample_rows=preview["sample_rows"],
            all_sheet_names=preview["sheets"],
            expected_period=expected_period,
            target_entities=target_entities,
            use_deterministic=use_deterministic,
            use_ai=use_ai,
            confidence_threshold=confidence_threshold,
            reporting_currency=reporting_currency,
            tail_rows=preview.get("tail_rows"),
            column_profiles=preview.get("column_profiles"),
        )

    @classmethod
    def classify_batch(
        cls,
        files: List[Tuple[str, bytes]],
        expected_period: Optional[str] = None,
        known_entities: Optional[Any] = None,
        entity_hierarchy: Optional[Any] = None,
        use_deterministic: bool = True,
        use_ai: bool = True,
        confidence_threshold: Optional[float] = None,
        reporting_currency: Optional[str] = None,
    ) -> List[ClassifiedFile]:
        """Classifies a batch of uploaded files, inspecting each sheet (parallelized when AI is active)."""
        target_entities = known_entities if known_entities is not None else entity_hierarchy
        sheet_tasks: List[Dict[str, Any]] = []

        for filename, file_bytes in files:
            fname_lower = filename.lower()
            if fname_lower.endswith((".xlsx", ".xls")):
                loaded = False
                try:
                    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
                    sheet_names = list(wb.sheetnames)
                    for s_name in (sheet_names or ["Sheet1"]):
                        snap = cls._inspect_sheet_snapshot(wb, s_name)
                        sheet_tasks.append({
                            "file_bytes": file_bytes,
                            "filename": filename,
                            "sheet_name": s_name,
                            "sample_rows": snap["top_rows"],
                            "tail_rows": snap["tail_rows"],
                            "column_profiles": snap["column_profiles"],
                            "all_sheet_names": sheet_names,
                        })
                    wb.close()
                    loaded = True
                except Exception:
                    try:
                        xl = pd.ExcelFile(io.BytesIO(file_bytes))
                        sheet_names = list(xl.sheet_names)
                        for s_name in sheet_names:
                            df_s = xl.parse(s_name, header=None, nrows=5000)
                            s_rows = [
                                [str(c).strip() if pd.notna(c) else "" for c in r.values][:20]
                                for _, r in df_s.iterrows()
                                if any(pd.notna(c) for c in r.values)
                            ]
                            snap = cls._build_snapshot_from_rows(s_rows)
                            sheet_tasks.append({
                                "file_bytes": file_bytes,
                                "filename": filename,
                                "sheet_name": s_name,
                                "sample_rows": snap["top_rows"],
                                "tail_rows": snap["tail_rows"],
                                "column_profiles": snap["column_profiles"],
                                "all_sheet_names": sheet_names,
                            })
                        loaded = True
                    except Exception:
                        pass

                if not loaded:
                    preview = cls._inspect_file_preview(file_bytes or b"", filename)
                    first_sheet = preview["sheets"][0] if preview["sheets"] else None
                    sheet_tasks.append({
                        "file_bytes": file_bytes,
                        "filename": filename,
                        "sheet_name": first_sheet,
                        "sample_rows": preview["sample_rows"],
                        "tail_rows": preview.get("tail_rows", []),
                        "column_profiles": preview.get("column_profiles", []),
                        "all_sheet_names": preview["sheets"],
                    })
            else:
                preview = cls._inspect_file_preview(file_bytes or b"", filename)
                first_sheet = preview["sheets"][0] if preview["sheets"] else None
                sheet_tasks.append({
                    "file_bytes": file_bytes,
                    "filename": filename,
                    "sheet_name": first_sheet,
                    "sample_rows": preview["sample_rows"],
                    "tail_rows": preview.get("tail_rows", []),
                    "column_profiles": preview.get("column_profiles", []),
                    "all_sheet_names": preview["sheets"],
                })

        def _run_task(t: Dict[str, Any]) -> ClassifiedFile:
            return cls.classify_sheet_or_file(
                file_bytes=t["file_bytes"],
                filename=t["filename"],
                sheet_name=t["sheet_name"],
                sample_rows=t["sample_rows"],
                all_sheet_names=t["all_sheet_names"],
                expected_period=expected_period,
                target_entities=target_entities,
                use_deterministic=use_deterministic,
                use_ai=use_ai,
                confidence_threshold=confidence_threshold,
                reporting_currency=reporting_currency,
                tail_rows=t["tail_rows"],
                column_profiles=t["column_profiles"],
            )

        if use_ai and config.validate_api_key_strict() and len(sheet_tasks) > 1:
            with ThreadPoolExecutor(max_workers=min(6, len(sheet_tasks))) as pool:
                return list(pool.map(_run_task, sheet_tasks))

        return [_run_task(t) for t in sheet_tasks]
