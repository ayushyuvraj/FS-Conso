"""Flexible Trial Balance File Parser.

Handles real-world messy client Excel and CSV files:
- Fuzzy column header resolution across ERP dialects (GL Code, Acc No, Dr, Cr, Description, Net Balance, Dr/Cr Type).
- Strict word-boundary matching (prevents false matches like 'gl' in 'conglomerate' or 'dr' in 'dr/cr').
- Multi-concept header detection (scans top 25 rows for true column headers).
- Distinguishes true blank (missing data = None) from accounting nil balance ('-', 'nil', '0' = 0.00).
- Robust number parsing: handles Indian/Western comma groupings, European decimals (1.200.000,50),
  currency codes/symbols (₹, $, €, £, SGD, USD, INR), parentheses '(1,000.00)', '$ (1,000.00)',
  trailing minus '1,000-', and CR/DR notation.
- Strips whitespace and skips summary/total rows (Grand Total, Total, Subtotal, End of report).
- Configurable duplicate handling: 'keep' or 'aggregate'.
"""

import csv
import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import openpyxl
import pandas as pd

from fs_conso.config import config
from fs_conso.core.date_parser import extract_dates_from_text, parse_full_date
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance


class FlexibleTBParser:
    """Parses Excel or CSV files into RawTrialBalance with enterprise fault-tolerance."""

    # Fuzzy column aliases across enterprise ERP dialects (SAP, Oracle, Tally, NetSuite, QuickBooks)
    # Specific code headers precede bare "account" so "Account Nature" never shadows "Local GL Code".
    ACCOUNT_CODE_ALIASES = [
        "account code", "account_code", "accountcode", "local gl code", "local_gl_code",
        "local account code", "gl code", "gl_code", "glcode", "acc code", "acc_code",
        "acc_no", "acc no", "account_no", "account no", "account no.", "account number",
        "gl account", "gl number", "nominal code", "ledger code", "account #", "acct #",
        "acct no", "acct code", "account id", "gl acct", "nominal a/c", "general ledger code",
        "gl", "code", "account"
    ]
    DESCRIPTION_ALIASES = [
        "account description", "account_description", "accountdescription",
        "description", "gl description", "gl_description", "desc", "account name",
        "account_name", "accountname", "name", "particulars", "line item", "ledger name",
        "title", "account title", "details", "line description", "account details"
    ]
    DEBIT_ALIASES = [
        "debit", "debits", "dr", "dr amount", "debit amount", "debit balance", "dr.",
        "actual debit", "debit (inr)", "debit ($)", "closing dr", "opening dr",
        "debit lc", "amount dr", "dr_amt", "debit total", "debit amt", "debit_balance"
    ]
    CREDIT_ALIASES = [
        "credit", "credits", "cr", "cr amount", "credit amount", "credit balance", "cr.",
        "actual credit", "credit (inr)", "credit ($)", "closing cr", "opening cr",
        "credit lc", "amount cr", "cr_amt", "credit total", "credit amt", "credit_balance"
    ]
    AMOUNT_ALIASES = [
        "amount", "signed amount", "balance", "net balance", "net amount", "closing balance",
        "net", "closing", "amount in inr", "total amount", "bal", "amt", "ending balance",
        "ytd balance", "closing bal", "net bal", "current balance"
    ]
    DR_CR_INDICATOR_ALIASES = [
        "dr/cr", "d/c", "dr / cr", "d / c", "indicator", "type", "dc", "dr_cr",
        "sign", "balance type", "debit/credit"
    ]
    IC_FLAG_ALIASES = [
        "ic flag", "ic_flag", "icflag", "intercompany flag", "intercompany_flag",
        "intercompany", "ic elimination", "ic_elimination", "elim flag", "ic",
        "is intercompany", "is_ic", "related party flag", "ic (y/n)", "ic y/n", "y/n"
    ]
    IC_COUNTERPARTY_ALIASES = [
        "counterparty", "counter party", "counter_party", "ic counterparty",
        "ic_counterparty", "counterparty name", "counterparty_name", "counterparty entity",
        "partner", "trading partner", "related party", "cp", "counterparty code", "counterparty_code"
    ]

    FX_AS_ON_DATE_ALIASES = [
        "as on date", "as_on_date", "as of date", "as_of_date", "date", "period", "effective date", "effective_date", "fiscal year", "fy"
    ]
    FX_FROM_CURRENCY_ALIASES = [
        "from currency", "from_currency", "from", "from_curr", "source currency", "source_currency",
        "currency", "curr", "currency pair", "fx pair", "pair"
    ]
    FX_TO_CURRENCY_ALIASES = [
        "to currency", "to_currency", "to", "to_curr", "target currency", "target_currency", "reporting currency", "base currency"
    ]
    FX_CLOSING_RATE_ALIASES = [
        "closing", "closing rate", "closing_rate", "spot", "spot rate", "spot_rate", "bs rate", "ending rate", "closing / spot"
    ]
    FX_AVERAGE_RATE_ALIASES = [
        "average", "average rate", "average_rate", "avg", "avg rate", "avg_rate", "pl rate", "p&l rate", "p&l / average"
    ]
    FX_HISTORICAL_RATE_ALIASES = [
        "historical", "historical rate", "historical_rate", "hist", "hist rate", "equity rate",
        "historical / acquisition", "historical/acquisition", "acquisition rate", "acquisition", "opening / historical"
    ]
    FX_SWAP_RATE_ALIASES = [
        "swap", "swap rate", "swap_rate", "swap rates", "forward", "forward rate", "forward_rate"
    ]

    KNOWN_ISO_CURRENCIES = {
        "INR", "USD", "EUR", "GBP", "SGD", "AED", "JPY", "CNY", "AUD", "CAD", "CHF", "HKD",
        "MYR", "THB", "SAR", "QAR", "KWD", "BHD", "OMR", "ZAR", "NZD", "SEK", "NOK", "DKK",
        "KRW", "TWD", "IDR", "PHP", "VND", "BRL", "MXN"
    }

    SUMMARY_ROW_KEYWORDS = [
        "total", "grand total", "total debit", "total credit", "subtotal", "sub-total",
        "balance check", "tb check", "tb_check", "trial balance check", "sum of signed balances",
        "difference", "net total", "end of report", "tally total", "report total"
    ]

    NIL_BALANCE_INDICATORS = {
        "-", "—", "–", "--", "( - )", "(-)", "nil", "null (nil)", "zero", "0", "0.0", "0.00", "0.000"
    }

    CURRENCY_TOKENS = {
        "₹", "$", "€", "£", "¥", "sgd", "usd", "inr", "eur", "gbp", "rs", "rs."
    }

    @classmethod
    def clean_number(cls, val: Any) -> Optional[float]:
        """Cleans dirty financial numbers across global formats.

        - Preserves None for blank cells (distinguishing missing data from zero).
        - Converts dashes ('-', '--', '—') and explicit zero text ('nil', '0.00') to 0.0.
        - Handles currency symbols (₹, $, €, £, ¥, SGD, INR, USD, EUR, GBP, Rs, Rs.).
        - Handles accounting parentheses: '(1,200.50)' or '$ (1,200.50)' -> -1200.50.
        - Handles trailing minus / CR indicators: '1,200.00-' or '1,200.00 CR' -> -1200.00.
        - Handles Indian numbering (12,34,567.89) and European decimal commas (1.200,50).
        """
        if val is None or pd.isna(val):
            return None
        if isinstance(val, (int, float)):
            return float(val)

        # Replace non-breaking and Unicode whitespace
        s = str(val).replace("\u00a0", " ").strip()
        if not s or s.lower() in ("nan", "none", "null", "n/a", "na", "#n/a", "#value!", "#ref!"):
            return None

        # Accounting nil / zero check
        if s in cls.NIL_BALANCE_INDICATORS or s.lower() in cls.NIL_BALANCE_INDICATORS:
            return 0.0

        # Strip outer currency symbols and words before negative check
        # This handles '$ (1,200.50)' by stripping '$' first -> '(1,200.50)'
        for token in cls.CURRENCY_TOKENS:
            pattern = re.compile(rf"\b{re.escape(token)}\b|[₹$€£¥]", re.IGNORECASE)
            s = pattern.sub("", s).strip()

        is_negative = False
        s_lower = s.lower()

        # Check for negative notations
        if s.startswith("(") and s.endswith(")"):
            is_negative = True
            s = s[1:-1].strip()
        elif s.endswith("-"):
            is_negative = True
            s = s[:-1].strip()
        elif s.startswith("-"):
            is_negative = True
            s = s[1:].strip()
        elif s_lower.endswith("cr") or s_lower.endswith("cr."):
            is_negative = True
            s = s[: -2 if s_lower.endswith("cr") else -3].strip()
        elif s_lower.endswith("dr") or s_lower.endswith("dr."):
            is_negative = False
            s = s[: -2 if s_lower.endswith("dr") else -3].strip()

        # In case currency was inside parentheses: '($1,200.50)'
        for token in cls.CURRENCY_TOKENS:
            pattern = re.compile(rf"\b{re.escape(token)}\b|[₹$€£¥]", re.IGNORECASE)
            s = pattern.sub("", s).strip()

        if not s:
            return 0.0 if is_negative else None

        # European decimal notation (1.200.000,50) vs Standard (1,200,000.50 or Indian 12,34,567.89)
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                # European: 1.200.000,50 -> 1200000.50
                s = s.replace(".", "").replace(",", ".")
            else:
                # Standard / Indian: 1,200,000.50 or 12,34,567.89
                s = s.replace(",", "")
        elif "," in s and "." not in s:
            parts = s.split(",")
            if len(parts) == 2 and len(parts[1]) in (1, 2):
                s = s.replace(",", ".")
            else:
                s = s.replace(",", "")

        # Strip remaining internal whitespace, quotes
        s = re.sub(r"[\",\s]", "", s)

        try:
            num = float(s)
            return -abs(num) if is_negative else num
        except ValueError:
            return None

    @classmethod
    def _is_indicator_column(cls, col_name: str) -> bool:
        col_clean = re.sub(r"[\s_\.\-#/]+", "", str(col_name).strip().lower())
        for ind_alias in cls.DR_CR_INDICATOR_ALIASES:
            ind_clean = re.sub(r"[\s_\.\-#/]+", "", ind_alias.lower())
            if col_clean == ind_clean:
                return True
        return False

    @classmethod
    def _is_non_code_account_column(cls, col_name: str) -> bool:
        """Prevents categorical/descriptive headers like 'Account Nature' or 'Account Name' from matching account_code."""
        c_lower = str(col_name or "").strip().lower()
        return bool(re.search(
            r"\b(?:nature|type|category|classification|class|group|name|description|desc|title|status|hierarchy|level|subtype|sub-type)\b",
            c_lower
        ))

    @classmethod
    def _is_denomination_cr_column(cls, col_name: str) -> bool:
        """Detects 'Cr' used as Indian Crores (e.g. '(INR Cr)', 'Translated INR Cr') rather than Credit."""
        c_lower = str(col_name or "").strip().lower()
        if re.search(r"\bcredit\b", c_lower):
            return False
        if re.search(r"\bcrores?\b", c_lower):
            return True
        if re.search(r"\b(?:inr|rs\.?|in)\s*cr\.?\b|₹\s*cr\.?\b", c_lower):
            return True
        if re.search(r"\btranslated\b.*\bcr\.?\b", c_lower):
            return True
        return False

    @classmethod
    def _find_column(cls, columns: List[str], aliases: List[str], exclude_indicators: bool = False) -> Optional[str]:
        col_lower = {str(c).strip().lower(): c for c in columns}
        is_code_search = aliases is cls.ACCOUNT_CODE_ALIASES
        is_credit_search = aliases is cls.CREDIT_ALIASES

        def _should_skip(col_orig: str, alias_val: str) -> bool:
            if exclude_indicators and cls._is_indicator_column(col_orig):
                return True
            if is_code_search and cls._is_non_code_account_column(col_orig):
                return True
            if is_credit_search and alias_val.lower() in ("cr", "cr.") and cls._is_denomination_cr_column(col_orig):
                return True
            return False

        # 1. Exact match
        for alias in aliases:
            if alias in col_lower:
                matched_col = col_lower[alias]
                if _should_skip(matched_col, alias):
                    continue
                return matched_col

        # 2. Normalized punctuation match (gl_code -> gl code)
        norm_map = {re.sub(r"[\s_\.\-#]+", " ", str(c).strip().lower()): c for c in columns}
        for alias in aliases:
            alias_norm = re.sub(r"[\s_\.\-#]+", " ", alias.lower())
            if alias_norm in norm_map:
                matched_col = norm_map[alias_norm]
                if _should_skip(matched_col, alias):
                    continue
                return matched_col

        # 3. Word-boundary regex match (strictly prevents 'gl' matching 'conglomerate' or 'dr' matching 'dr/cr')
        for alias in aliases:
            pattern = re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE)
            for c_str, original in col_lower.items():
                if _should_skip(original, alias):
                    continue
                if pattern.search(c_str):
                    return original

        return None

    @classmethod
    def _find_currency_specific_column(
        cls,
        columns: List[str],
        aliases: List[str],
        target_currency: Optional[str] = None,
        exclude_indicators: bool = False
    ) -> Optional[str]:
        """Finds column matching alias and specifically tailored to target functional currency."""
        if not target_currency:
            return cls._find_column(columns, aliases, exclude_indicators=exclude_indicators)

        curr_clean = str(target_currency).strip().lower()
        curr_tokens = [curr_clean]
        if curr_clean == "inr":
            curr_tokens.extend(["rs", "rs.", "₹", "rupees", "rupee"])
        elif curr_clean == "usd":
            curr_tokens.extend(["$", "us$", "dollar", "dollars"])
        elif curr_clean == "eur":
            curr_tokens.extend(["€", "euro", "euros"])
        elif curr_clean == "gbp":
            curr_tokens.extend(["£", "pound", "pounds"])
        elif curr_clean == "sgd":
            curr_tokens.extend(["s$", "sgd$"])
        elif curr_clean == "aed":
            curr_tokens.extend(["dhs", "dirham", "dirhams"])

        col_lower = {str(c).strip().lower(): c for c in columns}

        is_credit_search = aliases is cls.CREDIT_ALIASES

        # 1. Exact alias AND target currency token match
        for alias in aliases:
            for token in curr_tokens:
                for c_str, original in col_lower.items():
                    if exclude_indicators and cls._is_indicator_column(original):
                        continue
                    if is_credit_search and alias.lower() in ("cr", "cr.") and cls._is_denomination_cr_column(original):
                        continue
                    c_norm = re.sub(r"[_\-]+", " ", c_str)
                    if re.search(rf"\b{re.escape(alias)}\b", c_norm) and (
                        (token in ("$", "₹", "€", "£") and token in c_norm)
                        or re.search(rf"\b{re.escape(token)}\b", c_norm)
                    ):
                        return original

        # 2. Look for column matching alias that does NOT contain other competing currencies or "translated"
        all_competing = {"inr", "usd", "eur", "gbp", "sgd", "aed", "cad", "aud", "jpy", "cny", "$", "₹", "€", "£"} - set(curr_tokens)
        candidate = cls._find_column(columns, aliases, exclude_indicators=exclude_indicators)
        if candidate:
            cand_norm = re.sub(r"[_\-]+", " ", str(candidate).lower())
            has_competing = "translated" in cand_norm or any(
                (comp in ("$", "₹", "€", "£") and comp in cand_norm)
                or bool(re.search(rf"\b{re.escape(comp)}\b", cand_norm))
                for comp in all_competing
            )
            has_target = any(
                (tok in ("$", "₹", "€", "£") and tok in cand_norm)
                or bool(re.search(rf"\b{re.escape(tok)}\b", cand_norm))
                for tok in curr_tokens
            )
            if has_competing and not has_target:
                return None
            return candidate

        return candidate

    @classmethod
    def _normalize_ic_flag(cls, val: Any) -> str:
        """Normalizes an intercompany flag cell value strictly to 'Y' or 'N'."""
        if val is None or pd.isna(val):
            return "N"
        s = str(val).strip().lower()
        if s in ("y", "yes", "true", "1", "1.0", "ic"):
            return "Y"
        return "N"

    @classmethod
    def pick_period_amount_column(
        cls,
        columns: List[str],
        excluded_cols: set,
        expected_period: Optional[str] = None,
        target_currency: Optional[str] = None,
        numeric_check_fn: Optional[Any] = None
    ) -> Optional[str]:
        """Selects the best period/amount column using period alignment, currency alignment, and numeric presence."""
        candidates = [
            c for c in columns
            if c not in excluded_cols
            and str(c).strip().lower() not in ("currency", "curr", "account nature", "current / non-current")
        ]
        if not candidates:
            return None

        exp_year_m = re.search(r"20\d{2}", expected_period) if expected_period else None
        exp_year = int(exp_year_m.group(0)) if exp_year_m else None

        curr_clean = str(target_currency or "").strip().lower()
        curr_tokens: List[str] = []
        if curr_clean:
            curr_tokens = [curr_clean]
            if curr_clean == "inr":
                curr_tokens.extend(["rs", "rs.", "₹", "rupees", "rupee"])
            elif curr_clean == "usd":
                curr_tokens.extend(["$", "us$", "dollar", "dollars"])
            elif curr_clean == "eur":
                curr_tokens.extend(["€", "euro", "euros"])
            elif curr_clean == "gbp":
                curr_tokens.extend(["£", "pound", "pounds"])
            elif curr_clean == "sgd":
                curr_tokens.extend(["s$", "sgd$"])
            elif curr_clean == "aed":
                curr_tokens.extend(["dhs", "dirham", "dirhams"])
        all_currencies = {"inr", "usd", "eur", "gbp", "sgd", "aed", "cad", "aud", "jpy", "cny", "$", "₹", "€", "£", "rs"}
        competing_tokens = all_currencies - set(curr_tokens) if curr_tokens else set()

        best_cand = None
        best_score = -999
        for c in candidates:
            score = 0
            c_lower = str(c).lower()
            c_norm = re.sub(r"[_\-]+", " ", c_lower)

            if re.search(r"\b(?:fx\s*)?rate\b|\bexchange\s*rate\b", c_norm):
                score -= 50

            if curr_tokens:
                has_target_curr = any(
                    (tok in ("$", "₹", "€", "£") and tok in c_norm)
                    or bool(re.search(rf"\b{re.escape(tok)}\b", c_norm))
                    for tok in curr_tokens
                )
                has_competing_curr = any(
                    (comp in ("$", "₹", "€", "£") and comp in c_norm)
                    or bool(re.search(rf"\b{re.escape(comp)}\b", c_norm))
                    for comp in competing_tokens
                )
                if has_target_curr:
                    score += 25
                if "translated" in c_norm or (has_competing_curr and not has_target_curr):
                    score -= 40

            col_dates = extract_dates_from_text(c_lower)
            if col_dates["exact_dates"]:
                exp_dt = parse_full_date(expected_period) if expected_period else None
                if exp_dt and exp_dt in col_dates["exact_dates"]:
                    score += 35
                elif exp_year and any(d.year == exp_year for d in col_dates["exact_dates"]):
                    score += 20 if not exp_dt else -15
                elif exp_year:
                    score -= 30
            elif col_dates["fy_closing_years"]:
                if exp_year and exp_year in col_dates["fy_closing_years"]:
                    score += 30
                elif exp_year:
                    score -= 30
            elif exp_year:
                if exp_year in col_dates["years"] or (not col_dates["years"] and str(exp_year)[2:] in c_lower):
                    score += 20
                elif col_dates["years"]:
                    score -= 25
            elif re.search(r"(?:fy|fiscal|yr|year|cy|py)?\s*(?:20\d\d|\d\d)", c_lower):
                score += 5

            if any(w in c_lower for w in ["lakh", "crore", "million", "mn", "thousand", "bal", "amt", "amount"]):
                score += 5

            if numeric_check_fn and numeric_check_fn(c):
                score += 10

            if score > best_score:
                best_score = score
                best_cand = c

        if best_cand and best_score >= 10:
            return best_cand
        return None

    @classmethod
    def _is_summary_row(cls, code: str, desc: str, extra_summary_labels: Optional[List[str]] = None) -> bool:
        code_clean = str(code).lower().strip()
        if code_clean in ("check", "chk", "tb check", "tb_check", "trial balance check", "diff", "difference", "total", "tally"):
            return True
        if extra_summary_labels:
            extra_clean = {str(lbl).strip().lower() for lbl in extra_summary_labels if lbl and str(lbl).strip()}
            if code_clean in extra_clean or str(desc).lower().strip() in extra_clean:
                return True
        combined = f"{code} {desc}".lower().strip()
        if any(kw in combined for kw in cls.SUMMARY_ROW_KEYWORDS):
            return True
        if code.startswith("***") or code.startswith("[") or "end of report" in combined:
            return True
        return False

    @classmethod
    def detect_header_row_from_lines(cls, lines: List[str], delimiter: str = ",") -> Tuple[int, Dict[str, str]]:
        """Scans CSV lines using csv.reader to detect true column header row without parser errors."""
        best_row_idx = 0
        best_score = -1
        best_mapping: Dict[str, str] = {}

        max_scan = min(25, len(lines))
        for r_idx in range(max_scan):
            line = lines[r_idx].strip()
            if not line:
                continue
            try:
                row_vals = [val.strip() for val in next(csv.reader([line], delimiter=delimiter)) if val.strip()]
            except Exception:
                row_vals = [v.strip() for v in line.split(delimiter) if v.strip()]

            if not row_vals:
                continue

            score = 0
            mapping: Dict[str, str] = {}

            code_col = cls._find_column(row_vals, cls.ACCOUNT_CODE_ALIASES)
            if code_col:
                score += 10
                mapping["account_code"] = code_col

            desc_col = cls._find_column(row_vals, cls.DESCRIPTION_ALIASES)
            if desc_col:
                score += 3
                mapping["account_description"] = desc_col

            debit_col = cls._find_column(row_vals, cls.DEBIT_ALIASES, exclude_indicators=True)
            if debit_col:
                score += 5
                mapping["debit"] = debit_col

            credit_col = cls._find_column(row_vals, cls.CREDIT_ALIASES, exclude_indicators=True)
            if credit_col:
                score += 5
                mapping["credit"] = credit_col

            amount_col = cls._find_column(row_vals, cls.AMOUNT_ALIASES)
            if amount_col:
                score += 4
                mapping["amount"] = amount_col

            ind_col = cls._find_column(row_vals, cls.DR_CR_INDICATOR_ALIASES)
            if ind_col:
                score += 2
                mapping["indicator"] = ind_col

            # Require code_col AND at least one monetary column or description
            if code_col and (debit_col or credit_col or amount_col or desc_col):
                score += 10

            if score > best_score:
                best_score = score
                best_row_idx = r_idx
                best_mapping = mapping

        if best_score >= 15:
            return best_row_idx, best_mapping
        return 0, {}

    @classmethod
    def detect_header_row_df(cls, df: pd.DataFrame) -> Tuple[int, Dict[str, str]]:
        """Scans DataFrame rows to detect genuine header row."""
        best_row_idx = 0
        best_score = -1
        best_mapping: Dict[str, str] = {}

        max_scan = min(25, len(df))
        for r_idx in range(max_scan):
            row_vals = [str(x).strip() for x in df.iloc[r_idx].values if pd.notna(x) and str(x).strip()]
            if not row_vals:
                continue

            score = 0
            mapping: Dict[str, str] = {}

            code_col = cls._find_column(row_vals, cls.ACCOUNT_CODE_ALIASES)
            if code_col:
                score += 10
                mapping["account_code"] = code_col

            desc_col = cls._find_column(row_vals, cls.DESCRIPTION_ALIASES)
            if desc_col:
                score += 3
                mapping["account_description"] = desc_col

            debit_col = cls._find_column(row_vals, cls.DEBIT_ALIASES, exclude_indicators=True)
            if debit_col:
                score += 5
                mapping["debit"] = debit_col

            credit_col = cls._find_column(row_vals, cls.CREDIT_ALIASES, exclude_indicators=True)
            if credit_col:
                score += 5
                mapping["credit"] = credit_col

            amount_col = cls._find_column(row_vals, cls.AMOUNT_ALIASES)
            if amount_col:
                score += 4
                mapping["amount"] = amount_col

            ind_col = cls._find_column(row_vals, cls.DR_CR_INDICATOR_ALIASES)
            if ind_col:
                score += 2
                mapping["indicator"] = ind_col

            if code_col and (debit_col or credit_col or amount_col or desc_col):
                score += 10

            if score > best_score:
                best_score = score
                best_row_idx = r_idx
                best_mapping = mapping

        if best_score >= 15:
            return best_row_idx, best_mapping
        return 0, {}

    @classmethod
    def _parse_complex_layout_with_gemini(
        cls,
        df: pd.DataFrame,
        entity_code: Optional[str] = None,
        entity_name: Optional[str] = None,
        entity_currency: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Uses Gemini Agentic Brain to analyze messy layouts, multi-tables, or ambiguous headers."""
        if not config.validate_api_key_strict():
            return None
        try:
            import json
            import google.genai as genai
            from google.genai import types

            client = genai.Client(api_key=config.gemini_api_key)
            preview_rows = df.head(8).fillna("").to_dict(orient="records")
            columns = [str(c) for c in df.columns]

            target_ctx = f"Entity: {entity_code or ''} ({entity_name or ''}), Functional Currency: {entity_currency or 'INR'}"
            prompt = f"""
You are an expert financial system parser analyzing a complex accounting trial balance sheet.
Target Company: {target_ctx}
Identify the functional role of the columns in this dataset.
Important: If there are multiple currency columns (e.g., amount_INR, amount_USD), select the columns that correspond to the entity's functional currency ({entity_currency or 'INR'}).

Columns ({len(columns)}): {columns[:40]}
Sample Rows:
{json.dumps(preview_rows[:5], default=str)}

Return a JSON object identifying which column name corresponds to:
- "code_col": column holding the GL account code or account number
- "desc_col": column holding the account description or name (optional)
- "debit_col": column holding debit amounts (optional)
- "credit_col": column holding credit amounts (optional)
- "amount_col": column holding signed or net amounts (optional)
- "dr_cr_col": column indicating DR or CR (optional)
- "reasoning": brief explanation of column choices

Schema:
{{
  "code_col": "string",
  "desc_col": "string or null",
  "debit_col": "string or null",
  "credit_col": "string or null",
  "amount_col": "string or null",
  "dr_cr_col": "string or null",
  "reasoning": "string"
}}
"""
            res = client.models.generate_content(
                model=config.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json")
            )
            return json.loads(res.text.strip())
        except Exception:
            return None

    @classmethod
    def _unpivot_wide_matrix(
        cls,
        df: pd.DataFrame,
        code_col: str,
        desc_col: Optional[str],
        numeric_cols: List[str],
        entity_code: str,
        period: str,
        currency: str,
        duplicate_policy: str,
        scale_multiplier: float = 1.0
    ) -> RawTrialBalance:
        """Unpivots a wide dimensional matrix (e.g., 75 department/dimension columns) into normalized rows."""
        rows: List[RawTBRow] = []
        for _, r in df.iterrows():
            c_raw = r[code_col]
            if pd.isna(c_raw) or not str(c_raw).strip():
                continue
            code = str(c_raw).strip()
            desc = str(r[desc_col]).strip() if desc_col and pd.notna(r[desc_col]) else code
            if cls._is_summary_row(code, desc):
                continue

            for dim_col in numeric_cols:
                val = cls.clean_number(r[dim_col])
                if val is not None and abs(val) > 0.0001:
                    if scale_multiplier != 1.0 and scale_multiplier > 0:
                        val = round(val * float(scale_multiplier), 2)
                    rows.append(RawTBRow(
                        account_code=code,
                        account_description=desc,
                        amount=val,
                        dimensions={"dimension": str(dim_col).strip()}
                    ))

        # If duplicate policy is aggregate, sum up by account code
        if duplicate_policy == "aggregate" and rows:
            agg_map: Dict[str, RawTBRow] = {}
            for row in rows:
                if row.account_code not in agg_map:
                    agg_map[row.account_code] = row.model_copy()
                else:
                    curr = agg_map[row.account_code]
                    curr.amount = round((curr.amount or 0.0) + (row.amount or 0.0), 2)
            rows = list(agg_map.values())

        return RawTrialBalance(
            entity_code=entity_code,
            period=period,
            currency=currency,
            rows=rows
        )

    @classmethod
    def parse_dataframe(
        cls,
        df: pd.DataFrame,
        entity_code: str,
        period: str = "31-Mar-2024",
        currency: str = "INR",
        duplicate_policy: str = "keep",
        entity_name: Optional[str] = None,
        column_overrides: Optional[Dict[str, str]] = None,
        scale_multiplier: float = 1.0,
        extra_summary_labels: Optional[List[str]] = None,
        allow_wide_matrix: Optional[bool] = None,
    ) -> RawTrialBalance:
        df = df.dropna(how="all").copy()
        if df.empty:
            return RawTrialBalance(entity_code=entity_code, entity_name=entity_name, period=period, currency=currency, rows=[])

        cols = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]
        df.columns = cols

        # Multi-period date filtering
        date_candidates = ["date", "period", "as_on_date", "as_of_date", "reporting_period", "year", "fiscal_year"]
        date_col = cls._find_column(cols, date_candidates)
        if date_col and period:
            valid_dates = df[date_col].dropna().astype(str).str.strip()
            unique_dates = valid_dates.unique()
            if len(unique_dates) > 1:
                p_norm = re.sub(r"[^a-z0-9]", "", period.lower())
                mask = valid_dates.apply(lambda d: p_norm in re.sub(r"[^a-z0-9]", "", str(d).lower()) or re.sub(r"[^a-z0-9]", "", str(d).lower()) in p_norm)
                if mask.any():
                    df = df[mask].copy()

        code_col = cls._find_column(cols, cls.ACCOUNT_CODE_ALIASES)

        # Check if header is offset in the data rows (preamble detection)
        if not code_col or not any(cls._find_column(cols, a) for a in (cls.DEBIT_ALIASES, cls.AMOUNT_ALIASES, cls.DESCRIPTION_ALIASES)):
            header_idx, _ = cls.detect_header_row_df(df)
            if header_idx is not None and header_idx < len(df):
                new_cols = [re.sub(r"\s+", " ", str(x)).strip() if pd.notna(x) else f"Unnamed: {i}" for i, x in enumerate(df.iloc[header_idx].values)]
                df = df.iloc[header_idx + 1:].copy()
                df.columns = new_cols
                cols = list(new_cols)
                code_col = cls._find_column(cols, cls.ACCOUNT_CODE_ALIASES)

        if not code_col:
            # Stage 2: Agentic Brain layout inspection fallback
            ai_layout = cls._parse_complex_layout_with_gemini(
                df,
                entity_code=entity_code,
                entity_name=entity_name,
                entity_currency=currency
            )
            if ai_layout and ai_layout.get("code_col"):
                code_col = ai_layout.get("code_col")
                desc_col = ai_layout.get("desc_col")
                debit_col = ai_layout.get("debit_col")
                credit_col = ai_layout.get("credit_col")
                amount_col = ai_layout.get("amount_col")
                dr_cr_col = ai_layout.get("dr_cr_col")
            else:
                # Deterministic fallback: pick first non-empty column as code
                code_col = cols[0] if cols else None
                if not code_col:
                    raise ValueError(
                        f"Could not identify an 'Account Code' column. Columns inspected: {', '.join([str(c) for c in cols[:8]])}."
                    )

        # Data-profile sanity check: if auto-detected code_col has very low uniqueness (categorical attribute),
        # escalate to Gemini layout inspection when another column looks like a unique code column.
        has_explicit_code_override = bool(column_overrides and (column_overrides.get("account_code") or column_overrides.get("code_col")))
        if code_col and not has_explicit_code_override and len(df) >= 5:
            non_empty_codes = df[code_col].dropna().astype(str).str.strip()
            non_empty_codes = non_empty_codes[non_empty_codes != ""]
            if len(non_empty_codes) >= 5 and (non_empty_codes.nunique() / len(non_empty_codes)) < 0.5:
                ai_layout = cls._parse_complex_layout_with_gemini(
                    df,
                    entity_code=entity_code,
                    entity_name=entity_name,
                    entity_currency=currency
                )
                if ai_layout and ai_layout.get("code_col") and ai_layout.get("code_col") in cols:
                    code_col = ai_layout.get("code_col")
                    desc_col = ai_layout.get("desc_col") or desc_col
                    debit_col = ai_layout.get("debit_col")
                    credit_col = ai_layout.get("credit_col")
                    amount_col = ai_layout.get("amount_col")
                    dr_cr_col = ai_layout.get("dr_cr_col")

        desc_col = desc_col if 'desc_col' in locals() and desc_col else cls._find_column(cols, cls.DESCRIPTION_ALIASES)
        debit_col = debit_col if 'debit_col' in locals() and debit_col else cls._find_currency_specific_column(cols, cls.DEBIT_ALIASES, target_currency=currency, exclude_indicators=True)
        credit_col = credit_col if 'credit_col' in locals() and credit_col else cls._find_currency_specific_column(cols, cls.CREDIT_ALIASES, target_currency=currency, exclude_indicators=True)
        amount_col = amount_col if 'amount_col' in locals() and amount_col else cls._find_currency_specific_column(cols, cls.AMOUNT_ALIASES, target_currency=currency)
        dr_cr_col = dr_cr_col if 'dr_cr_col' in locals() and dr_cr_col else cls._find_column(cols, cls.DR_CR_INDICATOR_ALIASES)

        used_cols = {c for c in (code_col, desc_col, debit_col, credit_col, amount_col, dr_cr_col) if c}
        remaining_cols_for_ic = [c for c in cols if c not in used_cols]
        ic_flag_col = cls._find_column(remaining_cols_for_ic, cls.IC_FLAG_ALIASES)
        remaining_cols_for_cp = [c for c in remaining_cols_for_ic if c != ic_flag_col]
        ic_cp_col = cls._find_column(remaining_cols_for_cp, cls.IC_COUNTERPARTY_ALIASES)

        # Smart period / annual column detection if neither debit nor credit nor amount was found
        if not (debit_col and credit_col) and not amount_col:
            excluded = {c for c in (code_col, desc_col, dr_cr_col, ic_flag_col, ic_cp_col) if c}
            picked = cls.pick_period_amount_column(
                columns=cols,
                excluded_cols=excluded,
                expected_period=period,
                target_currency=currency,
                numeric_check_fn=lambda col: pd.to_numeric(
                    df[col].dropna().astype(str).str.replace(r"[,()₹$€£\s]", "", regex=True),
                    errors="coerce"
                ).notna().any()
            )
            if picked:
                amount_col = picked

        # Apply manual column overrides if provided
        if column_overrides:
            if column_overrides.get("account_code") or column_overrides.get("code_col"):
                code_col = column_overrides.get("account_code") or column_overrides.get("code_col")
            if column_overrides.get("account_description") or column_overrides.get("desc_col"):
                desc_col = column_overrides.get("account_description") or column_overrides.get("desc_col")
            if column_overrides.get("debit") or column_overrides.get("debit_col"):
                debit_col = column_overrides.get("debit") or column_overrides.get("debit_col")
            if column_overrides.get("credit") or column_overrides.get("credit_col"):
                credit_col = column_overrides.get("credit") or column_overrides.get("credit_col")
            if column_overrides.get("amount") or column_overrides.get("amount_col") or column_overrides.get("net_amount"):
                amount_col = column_overrides.get("amount") or column_overrides.get("amount_col") or column_overrides.get("net_amount")
            if "ic_flag" in column_overrides:
                ic_flag_col = column_overrides.get("ic_flag") or None
            if "ic_counterparty" in column_overrides:
                ic_cp_col = column_overrides.get("ic_counterparty") or None

            # If debit column is provided without credit (or debit == credit), it's a signed net amount column
            if debit_col and (not credit_col or debit_col == credit_col):
                amount_col = debit_col
                debit_col = None
                credit_col = None
            elif credit_col and not debit_col:
                amount_col = credit_col
                credit_col = None

        # General guard: If debit == credit (single net balance column passed as both), convert to amount_col
        if debit_col and credit_col and str(debit_col).strip().lower() == str(credit_col).strip().lower():
            amount_col = debit_col
            debit_col = None
            credit_col = None

        # Check for wide dimensional layout (e.g. 75 cost center/subsidiary columns)
        # Never unpivot when an explicit single balance/amount column was selected or auto-detected.
        explicit_single_col = bool(
            column_overrides and (
                column_overrides.get("amount")
                or column_overrides.get("amount_col")
                or column_overrides.get("net_amount")
                or column_overrides.get("debit")
                or column_overrides.get("credit")
            )
        )
        numeric_cols = [c for c in cols if c not in (code_col, desc_col, dr_cr_col, ic_flag_col, ic_cp_col)]
        if allow_wide_matrix is False or explicit_single_col or amount_col:
            is_wide_matrix = False
        else:
            is_wide_matrix = len(numeric_cols) > 5 and not (debit_col and credit_col)

        if is_wide_matrix:
            return cls._unpivot_wide_matrix(df, code_col, desc_col, numeric_cols, entity_code, period, currency, duplicate_policy, scale_multiplier=scale_multiplier)

        rows: List[RawTBRow] = []

        for _, row_data in df.iterrows():
            code_raw = row_data[code_col]
            if pd.isna(code_raw) or not str(code_raw).strip():
                continue
            code = str(code_raw).strip()

            desc = str(row_data[desc_col]).strip() if desc_col and pd.notna(row_data[desc_col]) else code

            if cls._is_summary_row(code, desc, extra_summary_labels=extra_summary_labels):
                continue

            ic_flag_val = cls._normalize_ic_flag(row_data[ic_flag_col]) if ic_flag_col else "N"
            ic_cp_raw = row_data[ic_cp_col] if ic_cp_col else None
            ic_cp_val = str(ic_cp_raw).strip() if ic_cp_raw is not None and pd.notna(ic_cp_raw) and str(ic_cp_raw).strip() else None
            if ic_flag_val != "Y":
                ic_cp_val = None

            if amount_col:
                # Single signed column: positive -> debit, negative -> credit
                amount_val = cls.clean_number(row_data[amount_col])
                if dr_cr_col and amount_val is not None:
                    indicator = str(row_data[dr_cr_col]).strip().lower()
                    if indicator in ("cr", "credit", "c", "-"):
                        amount_val = -abs(amount_val)
                    elif indicator in ("dr", "debit", "d", "+"):
                        amount_val = abs(amount_val)

                if scale_multiplier != 1.0 and scale_multiplier > 0 and amount_val is not None:
                    amount_val = round(amount_val * float(scale_multiplier), 2)

                if amount_val is not None:
                    d_val = amount_val if amount_val >= 0 else 0.0
                    c_val = abs(amount_val) if amount_val < 0 else 0.0
                    rows.append(RawTBRow(
                        account_code=code,
                        account_description=desc,
                        debit=d_val,
                        credit=c_val,
                        amount=amount_val,
                        ic_flag=ic_flag_val,
                        ic_counterparty=ic_cp_val,
                    ))
                else:
                    # Preserve blank cell as None so TBValidator flags MISSING_DATA_BLANK
                    rows.append(RawTBRow(
                        account_code=code,
                        account_description=desc,
                        debit=None,
                        credit=None,
                        amount=None,
                        ic_flag=ic_flag_val,
                        ic_counterparty=ic_cp_val,
                    ))
            else:
                # Two-column TB
                debit_raw = cls.clean_number(row_data[debit_col]) if debit_col else None
                credit_raw = cls.clean_number(row_data[credit_col]) if credit_col else None
                if debit_raw is None and credit_raw is None:
                    # Both cells are genuinely blank -> preserve None so MISSING_DATA_BLANK catches missing numbers
                    rows.append(RawTBRow(
                        account_code=code,
                        account_description=desc,
                        debit=None,
                        credit=None,
                        amount=None,
                        ic_flag=ic_flag_val,
                        ic_counterparty=ic_cp_val,
                    ))
                else:
                    debit_val = debit_raw or 0.0
                    credit_val = credit_raw or 0.0
                    if scale_multiplier != 1.0 and scale_multiplier > 0:
                        debit_val = round(debit_val * float(scale_multiplier), 2)
                        credit_val = round(credit_val * float(scale_multiplier), 2)
                    amt_val = round(debit_val - credit_val, 2)
                    rows.append(RawTBRow(
                        account_code=code,
                        account_description=desc,
                        debit=debit_val,
                        credit=credit_val,
                        amount=amt_val,
                        ic_flag=ic_flag_val,
                        ic_counterparty=ic_cp_val,
                    ))

        # Handle duplicate policy: "aggregate" (preserve distinct IC Flag + Counterparty splits)
        if duplicate_policy == "aggregate" and rows:
            agg_map: Dict[Tuple[str, str, str], RawTBRow] = {}
            for r in rows:
                agg_key = (r.account_code, r.ic_flag, (r.ic_counterparty or "").strip().lower())
                if agg_key not in agg_map:
                    agg_map[agg_key] = r.model_copy()
                else:
                    curr = agg_map[agg_key]
                    if r.debit is not None or curr.debit is not None:
                        curr.debit = round((curr.debit or 0.0) + (r.debit or 0.0), 2)
                    if r.credit is not None or curr.credit is not None:
                        curr.credit = round((curr.credit or 0.0) + (r.credit or 0.0), 2)
                    if r.amount is not None or curr.amount is not None:
                        curr.amount = round((curr.amount or 0.0) + (r.amount or 0.0), 2)
            rows = list(agg_map.values())

        detected = {}
        if code_col: detected["account_code"] = code_col
        if desc_col: detected["account_description"] = desc_col
        if debit_col: detected["debit"] = debit_col
        if credit_col: detected["credit"] = credit_col
        if amount_col: detected["amount"] = amount_col
        if ic_flag_col: detected["ic_flag"] = ic_flag_col
        if ic_cp_col: detected["ic_counterparty"] = ic_cp_col

        clean_avail_cols = [c for c in cols if c and not str(c).lower().startswith("unnamed:")]
        return RawTrialBalance(
            entity_code=entity_code,
            entity_name=entity_name,
            period=period,
            currency=currency,
            rows=rows,
            detected_columns=detected,
            available_columns=clean_avail_cols,
            detection_trace=f"Mapped columns for {entity_name or entity_code} ({currency}): Code={code_col}, Desc={desc_col}, Debit={debit_col}, Credit={credit_col}, Amount={amount_col}, ICFlag={ic_flag_col}, Counterparty={ic_cp_col}",
            ic_columns_present=bool(ic_flag_col or ic_cp_col),
            ic_flag_column_found=bool(ic_flag_col),
            ic_counterparty_column_found=bool(ic_cp_col),
        )

    @classmethod
    def parse_file(
        cls,
        file_path_or_bytes: Union[Path, str, bytes],
        filename: str,
        entity_code: str,
        period: str = "31-Mar-2024",
        currency: str = "INR",
        duplicate_policy: str = "keep",
        entity_name: Optional[str] = None,
        column_overrides: Optional[Dict[str, str]] = None,
        sheet_name: Optional[str] = None,
        scale_multiplier: float = 1.0,
        extra_summary_labels: Optional[List[str]] = None,
        allow_wide_matrix: Optional[bool] = None,
    ) -> RawTrialBalance:
        fn_lower = filename.lower()
        if fn_lower.endswith(".csv"):
            raw_text = ""
            if isinstance(file_path_or_bytes, bytes):
                try:
                    raw_text = file_path_or_bytes.decode("utf-8-sig")
                except UnicodeDecodeError:
                    try:
                        raw_text = file_path_or_bytes.decode("utf-8")
                    except UnicodeDecodeError:
                        raw_text = file_path_or_bytes.decode("latin1", errors="replace")
            elif isinstance(file_path_or_bytes, Path):
                raw_text = file_path_or_bytes.read_text(encoding="utf-8-sig", errors="replace")
            else:
                raw_text = str(file_path_or_bytes)

            raw_lines = [line for line in raw_text.splitlines() if line.strip()]

            # Sniff delimiter
            sample = "\n".join(raw_lines[:15])
            delimiter = ","
            try:
                sniffer = csv.Sniffer()
                dialect = sniffer.sniff(sample, delimiters=[",", ";", "\t", "|"])
                delimiter = dialect.delimiter
            except Exception:
                counts = {",": sample.count(","), ";": sample.count(";"), "\t": sample.count("\t"), "|": sample.count("|")}
                delimiter = max(counts, key=counts.get) if max(counts.values()) > 0 else ","

            # Detect true header line in lines 0 to 25
            header_line_idx, _ = cls.detect_header_row_from_lines(raw_lines, delimiter=delimiter)

            cleaned_csv = "\n".join(raw_lines[header_line_idx:])
            df = pd.read_csv(io.StringIO(cleaned_csv), sep=delimiter, skipinitialspace=True, on_bad_lines="skip")
        elif fn_lower.endswith((".xlsx", ".xls")):
            read_kwargs = {}
            if sheet_name:
                read_kwargs["sheet_name"] = sheet_name
            if isinstance(file_path_or_bytes, bytes):
                df = pd.read_excel(io.BytesIO(file_path_or_bytes), **read_kwargs)
            else:
                df = pd.read_excel(file_path_or_bytes, **read_kwargs)
        else:
            raise ValueError(f"Unsupported file format '{filename}'. Please upload .xlsx, .xls, or .csv.")

        res = cls.parse_dataframe(
            df,
            entity_code,
            period,
            currency,
            duplicate_policy=duplicate_policy,
            entity_name=entity_name,
            column_overrides=column_overrides,
            scale_multiplier=scale_multiplier,
            extra_summary_labels=extra_summary_labels,
            allow_wide_matrix=allow_wide_matrix,
        )
        res.source_filename = filename
        res.source_sheet = sheet_name or "Sheet1"
        return res

    @classmethod
    def _extract_fx_pair(cls, text: Any, default_to_curr: str = "INR") -> Optional[Tuple[str, str]]:
        """Extracts (from_currency, to_currency) from labels like 'USD', 'USD/INR', or 'FY 2025-26 USD/INR'."""
        if text is None or (isinstance(text, float) and pd.isna(text)):
            return None
        s = str(text).strip().upper()
        if not s or s in ("FROM", "SOURCE", "TOTAL", "CURRENCY", "NAN", "NONE"):
            return None

        rep = (default_to_curr or "INR").strip().upper()
        # 1. Pair pattern e.g. USD/INR, USD-INR, USD -> INR
        for m in re.finditer(r"\b([A-Z]{3})\s*(?:/|-|->|→|TO)\s*([A-Z]{3})\b", s):
            c1, c2 = m.group(1), m.group(2)
            if c1 in cls.KNOWN_ISO_CURRENCIES and c2 in cls.KNOWN_ISO_CURRENCIES and c1 != c2:
                return c1, c2

        # 2. Standalone currency token (e.g. 'USD', 'USD (2025)')
        tokens = re.findall(r"\b([A-Z]{3})\b", s)
        found = [t for t in tokens if t in cls.KNOWN_ISO_CURRENCIES]
        non_rep = [t for t in found if t != rep]
        if non_rep:
            return non_rep[0], rep
        if len(found) == 1 and found[0] == rep:
            return rep, rep
        return None

    @staticmethod
    def _fx_period_score(text: str, as_on_date: str) -> int:
        """Scores how well an FX row/column label aligns with target as_on_date (positive=match, negative=mismatch)."""
        if not as_on_date or not text:
            return 0
        exp_dt = parse_full_date(as_on_date)
        exp_m = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(as_on_date))
        exp_year = exp_dt.year if exp_dt else (int(exp_m.group(1)) if exp_m else None)
        if not exp_year:
            return 0
        ext = extract_dates_from_text(str(text))
        if ext["exact_dates"]:
            if exp_dt and exp_dt in ext["exact_dates"]:
                return 15
            if any(d.year == exp_year for d in ext["exact_dates"]):
                return 10 if not exp_dt else -5
            return -10
        if ext["fy_closing_years"]:
            return 10 if exp_year in ext["fy_closing_years"] else -10
        if ext["years"]:
            return 10 if exp_year in ext["years"] else -10
        return 0

    @classmethod
    def parse_fx_rates(
        cls,
        file_path_or_bytes: Union[Path, str, bytes],
        filename: str,
        sheet_name: Optional[str] = None,
        reporting_currency: str = "INR",
        as_on_date: str = "31-Mar-2024",
        column_overrides: Optional[Dict[str, str]] = None
    ) -> FXRateTable:
        """Parses standard, pair-labeled multi-period, or pivoted FX schedules into an FXRateTable."""
        fn_lower = filename.lower()
        if fn_lower.endswith(".csv"):
            if isinstance(file_path_or_bytes, bytes):
                df = pd.read_csv(io.BytesIO(file_path_or_bytes))
            else:
                df = pd.read_csv(file_path_or_bytes)
        elif fn_lower.endswith((".xlsx", ".xls")):
            read_kwargs = {}
            if sheet_name:
                read_kwargs["sheet_name"] = sheet_name
            if isinstance(file_path_or_bytes, bytes):
                df = pd.read_excel(io.BytesIO(file_path_or_bytes), **read_kwargs)
            else:
                df = pd.read_excel(file_path_or_bytes, **read_kwargs)
        else:
            raise ValueError(f"Unsupported FX file format '{filename}'.")

        df = df.dropna(how="all").copy()
        if df.empty:
            return FXRateTable()

        cols = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]
        df.columns = cols

        # Preamble detection if rate/currency header is offset below row 0
        from_col = cls._find_column(cols, cls.FX_FROM_CURRENCY_ALIASES)
        closing_col = cls._find_column(cols, cls.FX_CLOSING_RATE_ALIASES)
        avg_col = cls._find_column(cols, cls.FX_AVERAGE_RATE_ALIASES)
        hist_col = cls._find_column(cols, cls.FX_HISTORICAL_RATE_ALIASES)

        if not (closing_col or avg_col or hist_col):
            for r_idx in range(min(15, len(df))):
                row_vals = [str(x).strip() for x in df.iloc[r_idx].values if pd.notna(x)]
                c_c = cls._find_column(row_vals, cls.FX_CLOSING_RATE_ALIASES)
                a_c = cls._find_column(row_vals, cls.FX_AVERAGE_RATE_ALIASES)
                h_c = cls._find_column(row_vals, cls.FX_HISTORICAL_RATE_ALIASES)
                if c_c and (a_c or h_c or cls._find_column(row_vals, cls.FX_FROM_CURRENCY_ALIASES)):
                    raw_hdrs = [re.sub(r"\s+", " ", str(x)).strip() if pd.notna(x) else f"Unnamed: {i}" for i, x in enumerate(df.iloc[r_idx].values)]
                    df.columns = raw_hdrs
                    df = df.iloc[r_idx + 1:].copy()
                    cols = list(raw_hdrs)
                    break

        date_col = cls._find_column(cols, cls.FX_AS_ON_DATE_ALIASES)
        from_col = cls._find_column(cols, cls.FX_FROM_CURRENCY_ALIASES)
        to_col = cls._find_column(cols, cls.FX_TO_CURRENCY_ALIASES)
        closing_col = cls._find_column(cols, cls.FX_CLOSING_RATE_ALIASES)
        avg_col = cls._find_column(cols, cls.FX_AVERAGE_RATE_ALIASES)
        hist_col = cls._find_column(cols, cls.FX_HISTORICAL_RATE_ALIASES)
        swap_col = cls._find_column(cols, cls.FX_SWAP_RATE_ALIASES)

        if column_overrides:
            if column_overrides.get("date"): date_col = column_overrides["date"]
            if column_overrides.get("from_currency"): from_col = column_overrides["from_currency"]
            if column_overrides.get("to_currency"): to_col = column_overrides["to_currency"]
            if column_overrides.get("closing_rate"): closing_col = column_overrides["closing_rate"]
            if column_overrides.get("average_rate"): avg_col = column_overrides["average_rate"]
            if column_overrides.get("historical_rate"): hist_col = column_overrides["historical_rate"]
            if column_overrides.get("swap_rate"): swap_col = column_overrides["swap_rate"]

        # Layout B fallback: rate headers exist (e.g. Closing/Average/Historical), but first label column had blank/Unnamed header
        if (closing_col or avg_col or hist_col) and not from_col:
            used_rate_cols = {c for c in (date_col, to_col, closing_col, avg_col, hist_col, swap_col) if c}
            for cand_c in cols:
                if cand_c in used_rate_cols:
                    continue
                if df[cand_c].dropna().apply(lambda v: cls._extract_fx_pair(v, reporting_currency) is not None).any():
                    from_col = cand_c
                    break

        best_entries: Dict[Tuple[str, str], Tuple[int, FXRateEntry]] = {}

        # Layout A / B: Row-per-pair (standard or pair-labeled multi-period)
        if from_col and (closing_col or avg_col or hist_col):
            for _, row_data in df.iterrows():
                raw_from = row_data[from_col] if from_col in row_data.index else None
                raw_to = row_data[to_col] if (to_col and to_col in row_data.index and pd.notna(row_data[to_col])) else None
                pair = cls._extract_fx_pair(raw_from, str(raw_to or reporting_currency).strip().upper() or reporting_currency)
                if not pair:
                    continue
                from_val, to_val = pair
                if raw_to:
                    to_pair = cls._extract_fx_pair(raw_to, reporting_currency)
                    if to_pair:
                        to_val = to_pair[0]

                closing_raw = cls.clean_number(row_data[closing_col]) if (closing_col and closing_col in row_data.index) else None
                avg_raw = cls.clean_number(row_data[avg_col]) if (avg_col and avg_col in row_data.index) else None
                hist_raw = cls.clean_number(row_data[hist_col]) if (hist_col and hist_col in row_data.index) else None
                swap_raw = cls.clean_number(row_data[swap_col]) if (swap_col and swap_col in row_data.index) else None

                # Require at least one valid positive rate (skips explanatory/caption footer rows)
                numeric_rates = [v for v in (closing_raw, avg_raw, hist_raw) if v is not None and v > 0]
                if not numeric_rates:
                    continue

                closing_val = closing_raw if (closing_raw is not None and closing_raw > 0) else numeric_rates[0]
                avg_val = avg_raw if (avg_raw is not None and avg_raw > 0) else closing_val
                hist_val = hist_raw if (hist_raw is not None and hist_raw > 0) else closing_val
                raw_date_cell = str(row_data[date_col]).strip() if (date_col and date_col in row_data.index and pd.notna(row_data[date_col])) else ""
                row_date = raw_date_cell or str(as_on_date)
                p_score = cls._fx_period_score(f"{raw_date_cell} {raw_from}", as_on_date)

                entry = FXRateEntry(
                    from_currency=from_val,
                    to_currency=to_val,
                    as_on_date=row_date if date_col else as_on_date,
                    closing_rate=float(closing_val),
                    average_rate=float(avg_val),
                    historical_rate=float(hist_val),
                    swap_rate=float(swap_raw) if swap_raw is not None else None,
                )
                key = (from_val.upper(), to_val.upper())
                if key not in best_entries or p_score > best_entries[key][0]:
                    best_entries[key] = (p_score, entry)

        # Layout C: Pivoted Matrix (rate types as row labels, currency pairs/periods as column headers)
        if not best_entries and cols:
            label_col = cols[0]
            rate_rows: Dict[str, Any] = {}
            for _, row_data in df.iterrows():
                lbl = str(row_data[label_col]).strip() if pd.notna(row_data[label_col]) else ""
                if not lbl:
                    continue
                if cls._find_column([lbl], cls.FX_CLOSING_RATE_ALIASES):
                    rate_rows["closing"] = row_data
                elif cls._find_column([lbl], cls.FX_AVERAGE_RATE_ALIASES):
                    rate_rows["average"] = row_data
                elif cls._find_column([lbl], cls.FX_HISTORICAL_RATE_ALIASES):
                    rate_rows["historical"] = row_data
                elif cls._find_column([lbl], cls.FX_SWAP_RATE_ALIASES):
                    rate_rows["swap"] = row_data

            if rate_rows and any(k in rate_rows for k in ("closing", "average", "historical")):
                for col_h in cols[1:]:
                    pair = cls._extract_fx_pair(col_h, reporting_currency)
                    if not pair:
                        continue
                    f_c, t_c = pair
                    c_v = cls.clean_number(rate_rows["closing"][col_h]) if "closing" in rate_rows else None
                    a_v = cls.clean_number(rate_rows["average"][col_h]) if "average" in rate_rows else None
                    h_v = cls.clean_number(rate_rows["historical"][col_h]) if "historical" in rate_rows else None
                    s_v = cls.clean_number(rate_rows["swap"][col_h]) if "swap" in rate_rows else None
                    nums = [v for v in (c_v, a_v, h_v) if v is not None and v > 0]
                    if not nums:
                        continue
                    p_score = cls._fx_period_score(col_h, as_on_date)
                    entry = FXRateEntry(
                        from_currency=f_c,
                        to_currency=t_c,
                        as_on_date=as_on_date,
                        closing_rate=float(c_v if (c_v is not None and c_v > 0) else nums[0]),
                        average_rate=float(a_v if (a_v is not None and a_v > 0) else nums[0]),
                        historical_rate=float(h_v if (h_v is not None and h_v > 0) else nums[0]),
                        swap_rate=float(s_v) if s_v is not None else None,
                    )
                    key = (f_c.upper(), t_c.upper())
                    if key not in best_entries or p_score > best_entries[key][0]:
                        best_entries[key] = (p_score, entry)

        fx_table = FXRateTable()
        for _, entry in best_entries.values():
            fx_table.add_rate(entry)
        return fx_table

    @classmethod
    def parse_fx_rates_with_ai(
        cls,
        file_path_or_bytes: Union[Path, str, bytes],
        filename: str,
        sheet_name: Optional[str] = None,
        reporting_currency: str = "INR",
        as_on_date: str = "31-Mar-2024",
        column_overrides: Optional[Dict[str, str]] = None,
        use_ai: bool = True,
        required_currencies: Optional[List[str]] = None,
    ) -> Tuple[FXRateTable, str]:
        """Parses FX rates deterministically and invokes Gemini FX AI fallback if pivoted/incomplete."""
        fx_table = cls.parse_fx_rates(
            file_path_or_bytes=file_path_or_bytes,
            filename=filename,
            sheet_name=sheet_name,
            reporting_currency=reporting_currency,
            as_on_date=as_on_date,
            column_overrides=column_overrides,
        )
        rep = (reporting_currency or "INR").strip().upper()
        missing = [
            c.strip().upper() for c in (required_currencies or [])
            if c and c.strip().upper() != rep and fx_table.get_rate(c.strip().upper(), rep) is None
        ]
        if (len(fx_table.entries) > 0 and not missing) or not use_ai or not config.validate_api_key_strict():
            return fx_table, "DETERMINISTIC"

        # AI fallback for arbitrary pivoted or messy FX layouts
        try:
            import json
            import google.genai as genai
            from google.genai import types

            fn_lower = filename.lower()
            if fn_lower.endswith(".csv"):
                df_raw = pd.read_csv(io.BytesIO(file_path_or_bytes) if isinstance(file_path_or_bytes, bytes) else file_path_or_bytes, header=None, nrows=25)
            else:
                rk: Dict[str, Any] = {"header": None, "nrows": 25}
                if sheet_name:
                    rk["sheet_name"] = sheet_name
                df_raw = pd.read_excel(io.BytesIO(file_path_or_bytes) if isinstance(file_path_or_bytes, bytes) else file_path_or_bytes, **rk)
            raw_rows = [
                [str(c).strip() if pd.notna(c) else "" for c in r.values][:15]
                for _, r in df_raw.iterrows()
                if any(pd.notna(c) for c in r.values)
            ]
            if not raw_rows:
                return fx_table, "DETERMINISTIC"

            client = genai.Client(api_key=config.gemini_api_key)
            prompt = f"""
You are a Financial Consolidation Foreign Exchange Extraction Agent.
Extract the exchange rates applicable for the Target Consolidation Date from this potentially pivoted or multi-period Excel/CSV table.

File Name: {filename}
Sheet Name: {sheet_name or 'Default'}
Target Consolidation Date: {as_on_date}
Base / Reporting Currency: {rep}
Required Foreign Currencies: {json.dumps(missing or [c for c in (required_currencies or []) if c != rep])}

Raw Table Rows:
{json.dumps(raw_rows[:25])}

Rules:
- Match the row/column corresponding to Target Consolidation Date ({as_on_date}) if multiple fiscal years or dates appear.
- Express rates as: 1 unit of `from_currency` = rate units of `to_currency` ({rep}).
- Extract positive numbers (> 0) for `closing_rate`, `average_rate`, `historical_rate` (and optional `swap_rate` or null).

Return STRICT JSON:
{{
  "entries": [
    {{
      "from_currency": "USD",
      "to_currency": "{rep}",
      "closing_rate": 87.2,
      "average_rate": 85.4,
      "historical_rate": 83.5,
      "swap_rate": null
    }}
  ]
}}
"""
            res = client.models.generate_content(
                model=config.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json"),
            )
            data = json.loads((res.text or "").strip())
            added = 0
            for item in (data.get("entries") or []):
                fc = str(item.get("from_currency") or "").strip().upper()
                tc = str(item.get("to_currency") or rep).strip().upper()
                c_r = cls.clean_number(item.get("closing_rate"))
                a_r = cls.clean_number(item.get("average_rate"))
                h_r = cls.clean_number(item.get("historical_rate"))
                s_r = cls.clean_number(item.get("swap_rate"))
                nums = [v for v in (c_r, a_r, h_r) if v is not None and v > 0]
                if fc and nums and fx_table.get_rate(fc, tc) is None:
                    fx_table.add_rate(FXRateEntry(
                        from_currency=fc,
                        to_currency=tc,
                        as_on_date=str(as_on_date),
                        closing_rate=float(c_r if (c_r and c_r > 0) else nums[0]),
                        average_rate=float(a_r if (a_r and a_r > 0) else nums[0]),
                        historical_rate=float(h_r if (h_r and h_r > 0) else nums[0]),
                        swap_rate=float(s_r) if s_r is not None else None,
                    ))
                    added += 1
            return fx_table, ("GEMINI_AI" if added > 0 and len(fx_table.entries) == added else ("DETERMINISTIC+AI_VALIDATED" if added > 0 else "DETERMINISTIC"))
        except Exception:
            return fx_table, "DETERMINISTIC"
