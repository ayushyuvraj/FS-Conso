"""Multi-denomination models, scale factors, and normalization helpers."""

from enum import Enum
from typing import Any, Dict, List, Optional


class Denomination(str, Enum):
    """Supported presentation denominations across consolidation runs."""
    UNITS = "units"              # 10^0 = 1.0 (Absolute Currency)
    TENS = "tens"                # 10^1 = 10.0
    HUNDREDS = "hundreds"        # 10^2 = 100.0
    THOUSAND = "thousand"        # 10^3 = 1,000.0
    TEN_THOUSAND = "ten_thousand"# 10^4 = 10,000.0
    LAKH = "lakh"                # 10^5 = 100,000.0 (1,00,000)
    MILLION = "million"          # 10^6 = 1,000,000.0
    CRORE = "crore"              # 10^7 = 10,000,000.0 (1,00,00,000)
    TEN_CRORES = "ten_crores"    # 10^8 = 100,000,000.0 (10,00,00,000)


DENOMINATION_METADATA: Dict[str, Dict[str, Any]] = {
    Denomination.UNITS.value: {
        "factor": 1.0,
        "label": "Units / Absolute Currency",
        "short_label": "Units",
        "symbol": "",
        "order": 0
    },
    Denomination.TENS.value: {
        "factor": 10.0,
        "label": "Tens (10s)",
        "short_label": "Tens",
        "symbol": "Tens",
        "order": 1
    },
    Denomination.HUNDREDS.value: {
        "factor": 100.0,
        "label": "Hundreds (100s)",
        "short_label": "Hundreds",
        "symbol": "Hundreds",
        "order": 2
    },
    Denomination.THOUSAND.value: {
        "factor": 1000.0,
        "label": "Thousands (1,000s)",
        "short_label": "Thousands",
        "symbol": "Thousand",
        "order": 3
    },
    Denomination.TEN_THOUSAND.value: {
        "factor": 10000.0,
        "label": "Ten Thousands (10,000s)",
        "short_label": "Ten Thousands",
        "symbol": "10k",
        "order": 4
    },
    Denomination.LAKH.value: {
        "factor": 100000.0,
        "label": "Lakhs (1,00,000s)",
        "short_label": "Lakhs",
        "symbol": "Lakh",
        "order": 5
    },
    Denomination.MILLION.value: {
        "factor": 1000000.0,
        "label": "Millions (1,000,000s)",
        "short_label": "Millions",
        "symbol": "Mn",
        "order": 6
    },
    Denomination.CRORE.value: {
        "factor": 10000000.0,
        "label": "Crores (1,00,00,000s)",
        "short_label": "Crores",
        "symbol": "Cr",
        "order": 7
    },
    Denomination.TEN_CRORES.value: {
        "factor": 100000000.0,
        "label": "Ten Crores (10,00,00,000s)",
        "short_label": "Ten Crores",
        "symbol": "10 Cr",
        "order": 8
    },
}

# Alias resolution mapping for case-insensitivity and plural/singular forms
_DENOMINATION_ALIASES: Dict[str, str] = {
    "unit": Denomination.UNITS.value,
    "units": Denomination.UNITS.value,
    "ones": Denomination.UNITS.value,
    "absolute": Denomination.UNITS.value,
    "raw": Denomination.UNITS.value,
    "ten": Denomination.TENS.value,
    "tens": Denomination.TENS.value,
    "10": Denomination.TENS.value,
    "hundred": Denomination.HUNDREDS.value,
    "hundreds": Denomination.HUNDREDS.value,
    "100": Denomination.HUNDREDS.value,
    "thousand": Denomination.THOUSAND.value,
    "thousands": Denomination.THOUSAND.value,
    "1000": Denomination.THOUSAND.value,
    "1k": Denomination.THOUSAND.value,
    "k": Denomination.THOUSAND.value,
    "ten_thousand": Denomination.TEN_THOUSAND.value,
    "ten_thousands": Denomination.TEN_THOUSAND.value,
    "ten thousand": Denomination.TEN_THOUSAND.value,
    "ten thousands": Denomination.TEN_THOUSAND.value,
    "10000": Denomination.TEN_THOUSAND.value,
    "10k": Denomination.TEN_THOUSAND.value,
    "lakh": Denomination.LAKH.value,
    "lakhs": Denomination.LAKH.value,
    "lac": Denomination.LAKH.value,
    "lacs": Denomination.LAKH.value,
    "million": Denomination.MILLION.value,
    "millions": Denomination.MILLION.value,
    "mn": Denomination.MILLION.value,
    "m": Denomination.MILLION.value,
    "crore": Denomination.CRORE.value,
    "crores": Denomination.CRORE.value,
    "cr": Denomination.CRORE.value,
    "ten_crore": Denomination.TEN_CRORES.value,
    "ten_crores": Denomination.TEN_CRORES.value,
    "ten crore": Denomination.TEN_CRORES.value,
    "ten crores": Denomination.TEN_CRORES.value,
    "10_crores": Denomination.TEN_CRORES.value,
    "10 crores": Denomination.TEN_CRORES.value,
    "10cr": Denomination.TEN_CRORES.value,
}


def normalize_denomination(key: Optional[str]) -> str:
    """Normalizes any user or system denomination string to canonical enum value. Defaults to 'units'."""
    if not key:
        return Denomination.UNITS.value
    cleaned = str(key).strip().lower().replace("-", "_")
    return _DENOMINATION_ALIASES.get(cleaned, _DENOMINATION_ALIASES.get(cleaned.replace("_", " "), Denomination.UNITS.value))


def get_denomination_factor(key: Optional[str]) -> float:
    """Returns the numeric divisor factor for the given denomination key."""
    norm_key = normalize_denomination(key)
    meta = DENOMINATION_METADATA.get(norm_key)
    return meta["factor"] if meta else 1.0


def get_denomination_label(key: Optional[str], short: bool = False) -> str:
    """Returns human-readable institutional label for the denomination."""
    norm_key = normalize_denomination(key)
    meta = DENOMINATION_METADATA.get(norm_key, DENOMINATION_METADATA[Denomination.UNITS.value])
    return meta["short_label"] if short else meta["label"]


def get_denomination_choices() -> List[Dict[str, Any]]:
    """Returns list of denomination choices ordered logically from Units to Ten Crores."""
    items = []
    for k, v in sorted(DENOMINATION_METADATA.items(), key=lambda x: x[1]["order"]):
        items.append({
            "key": k,
            "label": v["label"],
            "short_label": v["short_label"],
            "factor": v["factor"],
            "symbol": v["symbol"],
            "is_default": k == Denomination.UNITS.value
        })
    return items
