"""Shared full-date parsing, extraction, and comparison utilities.

Replaces fragile partial YYYY-MM regexes across ingestion, classification,
FX resolution, validation, and company management so full dates (Y, M, D) are
preserved accurately without misclassifying ISO strings like 2025-03-31 as FY 2002-03.
"""

from contextvars import ContextVar
from datetime import date, datetime, timedelta
import re
from typing import Any, Dict, List, Optional, Tuple


_date_format_ctx: ContextVar[str] = ContextVar("date_format_pref", default="DD/MM")


def get_date_format_pref() -> str:
    val = (_date_format_ctx.get() or "DD/MM").strip().upper()
    return "MM/DD" if "MM/DD" in val or val == "MDY" else "DD/MM"


def set_date_format_pref(fmt: Optional[str]):
    norm = "MM/DD" if fmt and ("MM/DD" in fmt.upper() or fmt.strip().upper() == "MDY") else "DD/MM"
    return _date_format_ctx.set(norm)


def reset_date_format_pref(token: Any) -> None:
    if token is not None:
        _date_format_ctx.reset(token)


_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_MONTH_NAMES_RE = (
    r"january|jan|february|feb|march|mar|april|apr|may|june|jun|"
    r"july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec"
)


def _expand_two_digit_year(y: int) -> int:
    if y >= 100:
        return y
    return 2000 + y if y <= 79 else 1900 + y


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        if 1900 <= y <= 2199 and 1 <= m <= 12 and 1 <= d <= 31:
            return date(y, m, d)
    except ValueError:
        return None
    return None


def _disambiguate_numeric(p1: int, p2: int, py: int, pref: str) -> Optional[date]:
    yr = _expand_two_digit_year(py)
    if p1 > 12 and p2 <= 12:
        return _safe_date(yr, p2, p1)
    if p2 > 12 and p1 <= 12:
        return _safe_date(yr, p1, p2)
    if pref == "MM/DD":
        return _safe_date(yr, p1, p2) or _safe_date(yr, p2, p1)
    return _safe_date(yr, p2, p1) or _safe_date(yr, p1, p2)


def parse_full_date(raw: Any, date_format_pref: Optional[str] = None) -> Optional[date]:
    """Parses a scalar value/string into an exact calendar `date(Y, M, D)` if unambiguous."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw

    pref = (
        "MM/DD"
        if (date_format_pref and ("MM/DD" in str(date_format_pref).upper() or str(date_format_pref).strip().upper() == "MDY"))
        else get_date_format_pref()
    )

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if 20000 <= float(raw) <= 80000:
            try:
                return date(1899, 12, 30) + timedelta(days=int(float(raw)))
            except Exception:
                return None
        return None

    s = str(raw).strip()
    if not s or s.lower() in ("none", "null", "nan", "nat", "dd-mm-yyyy", "yyyy-mm-dd", "mm/dd/yyyy", "optional"):
        return None

    # Excel serial string
    if re.match(r"^\d{5}(?:\.0+)?$", s):
        serial = int(float(s))
        if 20000 <= serial <= 80000:
            try:
                return date(1899, 12, 30) + timedelta(days=serial)
            except Exception:
                pass

    # Strip trailing time portion for ISO timestamps
    s_notime = re.sub(r"[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$", "", s).strip()

    # 1. ISO YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s_notime)
    if m_iso:
        return _safe_date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))

    # 2. Named month: "31 March 2025", "31-Mar-25", "March 31, 2025"
    s_clean = re.sub(r"[,]+", " ", s_notime)
    s_clean = re.sub(r"\s+", " ", s_clean).strip()
    m_dmy_name = re.match(
        rf"^(\d{{1,2}})(?:st|nd|rd|th)?[-/\s]+({_MONTH_NAMES_RE})[-/\s,]+(\d{{2,4}})$",
        s_clean,
        re.IGNORECASE,
    )
    if m_dmy_name:
        d = int(m_dmy_name.group(1))
        m = _MONTH_MAP[m_dmy_name.group(2).lower()]
        y = _expand_two_digit_year(int(m_dmy_name.group(3)))
        return _safe_date(y, m, d)

    m_mdy_name = re.match(
        rf"^({_MONTH_NAMES_RE})[-/\s]+(\d{{1,2}})(?:st|nd|rd|th)?[-/\s,]+(\d{{2,4}})$",
        s_clean,
        re.IGNORECASE,
    )
    if m_mdy_name:
        m = _MONTH_MAP[m_mdy_name.group(1).lower()]
        d = int(m_mdy_name.group(2))
        y = _expand_two_digit_year(int(m_mdy_name.group(3)))
        return _safe_date(y, m, d)

    # 3. Numeric D/M/Y or M/D/Y
    m_num = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s_notime)
    if m_num:
        return _disambiguate_numeric(int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3)), pref)

    # 4. Explicit FY-only strings like "FY 2024-25" or "FY 2025" -> ending 31-Mar of closing FY year
    m_fy_range = re.match(r"^(?:fy|fiscal|financial\s*year)\s*(20\d{2})[-/](\d{2,4})$", s_clean, re.IGNORECASE)
    if m_fy_range:
        s_yr, e_yr = m_fy_range.groups()
        closing = int(s_yr[:2] + e_yr) if len(e_yr) == 2 else int(e_yr)
        return _safe_date(closing, 3, 31)
    m_fy_single = re.match(r"^(?:fy|fiscal|financial\s*year)\s*(20\d{2})$", s_clean, re.IGNORECASE)
    if m_fy_single:
        return _safe_date(int(m_fy_single.group(1)), 3, 31)

    return None


def extract_dates_from_text(text: str, date_format_pref: Optional[str] = None) -> Dict[str, Any]:
    """Extracts exact full dates, month-years, FY periods, and years from text without YYYY-MM/GL collisions."""
    pref = (
        "MM/DD"
        if (date_format_pref and ("MM/DD" in str(date_format_pref).upper() or str(date_format_pref).strip().upper() == "MDY"))
        else get_date_format_pref()
    )
    src = str(text or "")
    exact_dates: List[date] = []
    month_years: List[Tuple[int, int]] = []
    fy_closing_years: List[int] = []

    def _mask(match_str: str) -> str:
        return " " * len(match_str)

    # 1. ISO YYYY-MM-DD / YYYY/MM/DD (must run first and mask so 2025-03 is never seen as FY)
    def _sub_iso(m: re.Match) -> str:
        dt = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt and dt not in exact_dates:
            exact_dates.append(dt)
        return _mask(m.group(0))

    work = re.sub(r"(?<!\d)(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", _sub_iso, src)

    # 2. Named full dates: DD Mon YYYY / DD-Mon-YY / Month DD, YYYY
    def _sub_dmy_name(m: re.Match) -> str:
        d = int(m.group(1))
        mo = _MONTH_MAP.get(m.group(2).lower())
        y = _expand_two_digit_year(int(m.group(3)))
        dt = _safe_date(y, mo or 0, d)
        if dt and dt not in exact_dates:
            exact_dates.append(dt)
        return _mask(m.group(0))

    work = re.sub(
        rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[-/\s_]+({_MONTH_NAMES_RE})[-/\s_,]+(\d{{2,4}})(?!\d)",
        _sub_dmy_name,
        work,
        flags=re.IGNORECASE,
    )

    def _sub_mdy_name(m: re.Match) -> str:
        mo = _MONTH_MAP.get(m.group(1).lower())
        d = int(m.group(2))
        y = _expand_two_digit_year(int(m.group(3)))
        dt = _safe_date(y, mo or 0, d)
        if dt and dt not in exact_dates:
            exact_dates.append(dt)
        return _mask(m.group(0))

    work = re.sub(
        rf"\b({_MONTH_NAMES_RE})[-/\s_]+(\d{{1,2}})(?:st|nd|rd|th)?(?:[-/\s_,]+|\s+)(20\d{{2}}|\d{{2}})\b",
        _sub_mdy_name,
        work,
        flags=re.IGNORECASE,
    )

    # 3. Numeric D/M/Y or M/D/Y (e.g., 31/03/2025, 03/31/2025, 31.03.25)
    def _sub_num_date(m: re.Match) -> str:
        dt = _disambiguate_numeric(int(m.group(1)), int(m.group(2)), int(m.group(3)), pref)
        if dt and dt not in exact_dates:
            exact_dates.append(dt)
        return _mask(m.group(0))

    work = re.sub(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2}|\d{2})(?!\d)", _sub_num_date, work)

    # 4. Month + Year only (e.g. "March 2025", "Mar-2025")
    def _sub_mon_yr(m: re.Match) -> str:
        mo = _MONTH_MAP.get(m.group(1).lower())
        y = int(m.group(2))
        if mo:
            pair = (y, mo)
            if pair not in month_years:
                month_years.append(pair)
        return _mask(m.group(0))

    work = re.sub(rf"\b({_MONTH_NAMES_RE})[-/\s_]+(20\d{{2}})\b", _sub_mon_yr, work, flags=re.IGNORECASE)

    # 5. Explicit Fiscal Year ranges: ONLY when FY prefix is present OR consecutive years (e.g., 2024-25, 2024-2025)
    def _sub_fy_range(m: re.Match) -> str:
        has_prefix = bool(m.group(1))
        s_yr = int(m.group(2))
        e_raw = m.group(3)
        e_yr = int(m.group(2)[:2] + e_raw) if len(e_raw) == 2 else int(e_raw)
        if has_prefix or e_yr == s_yr + 1:
            if e_yr not in fy_closing_years:
                fy_closing_years.append(e_yr)
            return _mask(m.group(0))
        return m.group(0)

    work = re.sub(
        r"(?<!\d)(fy|fiscal|financial\s*year)?\s*(20\d{2})[-/](20\d{2}|\d{2})(?!\d)",
        _sub_fy_range,
        work,
        flags=re.IGNORECASE,
    )

    # Single explicit FY year like "FY 2025"
    def _sub_fy_single(m: re.Match) -> str:
        yr = int(m.group(1))
        if yr not in fy_closing_years:
            fy_closing_years.append(yr)
        return _mask(m.group(0))

    work = re.sub(r"\b(?:fy|fiscal|financial\s*year)\s*(20\d{2})\b", _sub_fy_single, work, flags=re.IGNORECASE)

    # 6. Remaining standalone 4-digit years (2000..2099)
    years: List[int] = []
    for y_str in re.findall(r"(?<!\d)(20\d{2})(?!\d)", work):
        y_int = int(y_str)
        if y_int not in years:
            years.append(y_int)

    return {
        "exact_dates": exact_dates,
        "month_years": month_years,
        "fy_closing_years": fy_closing_years,
        "years": years,
    }


def evaluate_period_discrepancy(
    text_corpus: str,
    expected_period: Optional[str],
    date_format_pref: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """Evaluates extracted dates/FYs/years against expected run cutoff date.

    Returns ("MATCH" | "MISMATCH" | "MULTI_PERIOD", detected_label).
    """
    if not expected_period:
        return "MATCH", None

    pref = (
        "MM/DD"
        if (date_format_pref and ("MM/DD" in str(date_format_pref).upper() or str(date_format_pref).strip().upper() == "MDY"))
        else get_date_format_pref()
    )

    exp_exact = parse_full_date(expected_period, pref)
    if exp_exact is None:
        exp_ext = extract_dates_from_text(expected_period, pref)
        if exp_ext["exact_dates"]:
            exp_exact = exp_ext["exact_dates"][0]
        elif exp_ext["fy_closing_years"]:
            exp_exact = date(exp_ext["fy_closing_years"][0], 3, 31)
    exp_year = exp_exact.year if exp_exact else None
    if exp_year is None:
        m_yr = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(expected_period))
        exp_year = int(m_yr.group(1)) if m_yr else None

    found = extract_dates_from_text(text_corpus, pref)
    exact_dates: List[date] = found["exact_dates"]
    month_years: List[Tuple[int, int]] = found["month_years"]
    fy_years: List[int] = found["fy_closing_years"]
    years: List[int] = found["years"]

    # Priority 1: Exact full calendar dates detected
    if exact_dates:
        uniq_dates = sorted(set(exact_dates))
        if exp_exact:
            if exp_exact in uniq_dates:
                if len(uniq_dates) > 1:
                    return "MULTI_PERIOD", expected_period
                return "MATCH", exp_exact.isoformat()
            # Dates exist, none match expected cutoff
            return "MISMATCH", ", ".join(d.isoformat() for d in uniq_dates[:3])
        elif exp_year:
            yrs_found = {d.year for d in uniq_dates}
            if exp_year in yrs_found:
                return ("MULTI_PERIOD" if len(yrs_found) > 1 else "MATCH"), expected_period
            return "MISMATCH", ", ".join(d.isoformat() for d in uniq_dates[:3])

    # Priority 2: Explicit FY closing years (e.g., FY 2024-25 -> 2025-03-31)
    if fy_years:
        uniq_fys = sorted(set(fy_years))
        if exp_exact:
            # FY assumption implies March closing of the closing year
            if exp_year in uniq_fys and exp_exact.month == 3:
                return ("MULTI_PERIOD" if len(uniq_fys) > 1 else "MATCH"), expected_period
            if exp_year in uniq_fys and exp_exact.month != 3:
                detected_fys = ", ".join(f"FY {y-1}-{str(y)[2:]}" for y in uniq_fys)
                return "MISMATCH", f"{detected_fys} (ending 31-Mar-{max(uniq_fys)})"
            detected_fys = ", ".join(f"FY {y-1}-{str(y)[2:]}" for y in uniq_fys)
            return "MISMATCH", f"{detected_fys} (ending 31-Mar-{max(uniq_fys)})"
        elif exp_year:
            if exp_year in uniq_fys:
                return ("MULTI_PERIOD" if len(uniq_fys) > 1 else "MATCH"), expected_period
            detected_fys = ", ".join(f"FY {y-1}-{str(y)[2:]}" for y in uniq_fys)
            return "MISMATCH", f"{detected_fys} (ending 31-Mar-{max(uniq_fys)})"

    # Priority 3: Month + Year labels (e.g., "March 2025")
    if month_years:
        uniq_my = sorted(set(month_years))
        if exp_exact:
            if (exp_exact.year, exp_exact.month) in uniq_my:
                return ("MULTI_PERIOD" if len(uniq_my) > 1 else "MATCH"), expected_period
            return "MISMATCH", ", ".join(f"{y:04d}-{m:02d}" for y, m in uniq_my[:3])
        elif exp_year:
            yrs_my = {y for y, _ in uniq_my}
            if exp_year in yrs_my:
                return ("MULTI_PERIOD" if len(yrs_my) > 1 else "MATCH"), expected_period
            return "MISMATCH", ", ".join(f"{y:04d}-{m:02d}" for y, m in uniq_my[:3])

    # Priority 4: Standalone years
    if exp_year and years:
        uniq_yrs = sorted(set(years))
        if exp_year in uniq_yrs:
            return ("MULTI_PERIOD" if len(uniq_yrs) > 1 else "MATCH"), expected_period
        return "MISMATCH", ", ".join(str(y) for y in uniq_yrs[:3])

    return "MATCH", expected_period
