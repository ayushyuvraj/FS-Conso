"""Dual-Engine Base Chart of Accounts Ingestor (Deterministic Quality Gate + Gemini COA AI Agent).

Architecture:
1. Stage 1 (`coa_ingestor_code` — Deterministic Quality Gate):
   Checks if the uploaded workbook strictly follows the recommended 2-sheet Excel standard
   ('Balance Sheet' + 'Profit and Loss'). When satisfied, parses deterministically with 0 tokens ($0.00).
2. Stage 2 (`coa_ingestor_agent` — Gemini COA AI Agent):
   Automatically triggered when the upload is non-standard (single-sheet, extra sheets, Level 4 columns,
   inline BS/IS/P&L section dividers, CSV, or ambiguous headers). Dynamically classifies BS vs PL,
   normalizes L3 -> L2 -> L1 -> L0 hierarchy, and emits stepwise token/cost/latency telemetry.
"""

from __future__ import annotations

from datetime import datetime
import json
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl.utils import get_column_letter

from fs_conso.config import _clean_key_string, config
from fs_conso.core.coa_parser import (
    COAParser,
    _classify_sheet_role,
    _detect_headers_and_rows,
    _find_contiguous_coa_columns,
    _parse_account_type,
    _parse_rollup,
    _strip_numeric_dot_zero,
    _unescape_formula_cell,
)
from fs_conso.core.step_registry import step_registry
from fs_conso.models.coa import (
    AccountClassification,
    ChartOfAccounts,
    COAItem,
    RollUpOperator,
)


_PREVIEW_CACHE_LOCK = threading.RLock()
_PREVIEW_CACHE: Dict[str, Dict[str, Any]] = {}
_PREVIEW_TTL_SECONDS = 1800
_PREVIEW_MAX_ENTRIES = 32

_DIVIDER_CODES = {"BS", "IS", "PL", "P&L"}
_SKIP_TOTAL_CODES = {"---", "TOTAL", "SUBTOTAL", "SUB-TOTAL", "GRAND TOTAL"}


def _is_profit_subtotal_text(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(
        k in t
        for k in (
            "profit for the year",
            "profit after tax",
            "profit before tax",
            "profit before ",
            "share of loss",
            "share of profit",
            "exceptional item",
        )
    )


def _clean_cell_text(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.lower() == "nan":
        return ""
    return re.sub(r"[\r\n\t]+", " ", s)[:160]


def _normalize_ai_account_type(raw_type: Optional[str], stmt: str, fallback_text: str, code: str) -> AccountClassification:
    s = (raw_type or "").strip().lower()
    if s in ("asset", "assets"):
        return AccountClassification.ASSET
    if s in ("liability", "liabilities"):
        return AccountClassification.LIABILITY
    if s in ("equity", "oci"):
        return AccountClassification.EQUITY
    if s in ("income", "revenue"):
        return AccountClassification.INCOME
    if s in ("expense", "expenses", "tax"):
        return AccountClassification.EXPENSE
    return _parse_account_type(raw_type, fallback_text=fallback_text, code=code, default_stmt=stmt)


def _select_coa_sheets_for_agent(sheets: Dict[str, List[List[Any]]]) -> List[Tuple[str, List[List[Any]]]]:
    """Filters out auxiliary non-COA sheets (like 'Naming of Subsidiaries') when clear COA sheets exist."""
    if len(sheets) <= 1:
        return list(sheets.items())

    coa_like: List[Tuple[str, List[List[Any]]]] = []
    for sname, rows in sheets.items():
        low = sname.strip().lower()
        if any(k in low for k in ("subsidiar", "entity list", "entities", "naming", "fx", "instruction", "readme")):
            continue
        non_empty = [r for r in rows if any(c is not None and str(c).strip() for c in r)]
        if len(non_empty) >= 2:
            coa_like.append((sname, non_empty))
    return coa_like if coa_like else [(k, [r for r in v if any(c is not None and str(c).strip() for c in r)]) for k, v in sheets.items()]


def _extract_json_payload(raw_text: str) -> Dict[str, Any]:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else {"accounts": parsed if isinstance(parsed, list) else []}
    except Exception:
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("Gemini COA Agent returned malformed JSON output.")


class DualEngineCOAIngestor:
    """Dual-Engine Base COA Ingestor with deterministic gate, Gemini AI fallback, and stepwise telemetry."""

    @staticmethod
    def _prune_preview_cache() -> None:
        now = time.time()
        with _PREVIEW_CACHE_LOCK:
            expired = [k for k, v in _PREVIEW_CACHE.items() if now - float(v.get("created_epoch", 0)) > _PREVIEW_TTL_SECONDS]
            for k in expired:
                _PREVIEW_CACHE.pop(k, None)
            if len(_PREVIEW_CACHE) >= _PREVIEW_MAX_ENTRIES:
                oldest = sorted(_PREVIEW_CACHE.items(), key=lambda kv: kv[1].get("created_epoch", 0))
                for k, _ in oldest[: max(1, len(_PREVIEW_CACHE) - _PREVIEW_MAX_ENTRIES + 1)]:
                    _PREVIEW_CACHE.pop(k, None)

    @classmethod
    def store_preview(
        cls,
        coa: ChartOfAccounts,
        filename: str,
        provenance: str,
        telemetry: Dict[str, Any],
        user_scope: str = "global",
    ) -> str:
        cls._prune_preview_cache()
        preview_id = f"coa_prev_{uuid.uuid4().hex[:12]}"
        with _PREVIEW_CACHE_LOCK:
            _PREVIEW_CACHE[preview_id] = {
                "preview_id": preview_id,
                "user_scope": user_scope or "global",
                "coa": coa,
                "filename": filename,
                "provenance": provenance,
                "telemetry": telemetry,
                "created_epoch": time.time(),
            }
        return preview_id

    @classmethod
    def peek_preview(
        cls,
        preview_id: str,
        user_scope: str = "global",
    ) -> Optional[Dict[str, Any]]:
        cls._prune_preview_cache()
        if not preview_id:
            return None
        with _PREVIEW_CACHE_LOCK:
            rec = _PREVIEW_CACHE.get(preview_id)
            if not rec:
                return None
            if rec.get("user_scope") != (user_scope or "global"):
                return None
            return rec

    @classmethod
    def pop_preview(cls, preview_id: str, user_scope: str = "global") -> Optional[Dict[str, Any]]:
        cls._prune_preview_cache()
        if not preview_id:
            return None
        with _PREVIEW_CACHE_LOCK:
            rec = _PREVIEW_CACHE.get(preview_id)
            if not rec:
                return None
            if rec.get("user_scope") != (user_scope or "global"):
                return None
            return _PREVIEW_CACHE.pop(preview_id, None)

    @classmethod
    def _build_stage_telemetry(
        cls,
        stage1_ms: float,
        is_standard: bool,
        gate_reasons: List[str],
        sheet_names: List[str],
        model_name: str,
        total_accounts: int,
        bs_count: int,
        pl_count: int,
        stage2_ms: float = 0.0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        agent_chunks: int = 0,
        soft_warnings: Optional[List[str]] = None,
        verification_summary: Optional[Dict[str, Any]] = None,
        summary_bullets: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        stage1_cost = step_registry.calculate_cost(prompt_tokens=0, completion_tokens=0, model_name=model_name)
        stages: List[Dict[str, Any]] = [
            {
                "node_id": "coa_ingestor_code",
                "agent_role": "DeterministicQualityGate",
                "engine": "Deterministic Code",
                "status": "PASSED" if is_standard else "REROUTED",
                "execution_time_ms": round(stage1_ms, 2),
                "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "cost_usd": stage1_cost["cost_usd"],
                "cost_inr": stage1_cost["cost_inr"],
                "cost_usd_formatted": "$0.00",
                "cost_inr_formatted": "₹0.00",
                "details": (
                    f"Recommended 2-sheet Excel standard verified ({', '.join(sheet_names)}); parsed {total_accounts} COA rows deterministically."
                    if is_standard
                    else f"Non-standard COA structure ({'; '.join(gate_reasons[:2])}) -> automatically routed to COA AI Agent."
                ),
            }
        ]

        total_tokens = prompt_tokens + completion_tokens
        if not is_standard:
            stage2_cost = step_registry.calculate_cost(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                model_name=model_name,
            )
            stages.append({
                "node_id": "coa_ingestor_agent",
                "agent_role": "COAFormatArchitectAgent",
                "engine": f"AI Agent ({model_name})",
                "status": "SUCCESS",
                "execution_time_ms": round(stage2_ms, 2),
                "token_usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                },
                "cost_usd": stage2_cost["cost_usd"],
                "cost_inr": stage2_cost["cost_inr"],
                "cost_usd_formatted": stage2_cost["cost_usd_formatted"],
                "cost_inr_formatted": stage2_cost["cost_inr_formatted"],
                "chunks": agent_chunks,
                "details": (
                    f"Gemini COA AI Agent dynamically normalized {total_accounts} accounts across "
                    f"BS ({bs_count}) and P&L ({pl_count}) in {agent_chunks} pass(es)."
                ),
            })

        if verification_summary and (
            verification_summary.get("has_discrepancy")
            or (verification_summary.get("token_usage") or {}).get("total_tokens", 0) > 0
        ):
            v_tok = verification_summary.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            v_cost = step_registry.calculate_cost(
                prompt_tokens=int(v_tok.get("prompt_tokens", 0)),
                completion_tokens=int(v_tok.get("completion_tokens", 0)),
                model_name=model_name,
            )
            stages.append({
                "node_id": "coa_ingestor_verifier",
                "agent_role": "COACompletenessAuditAgent",
                "engine": f"AI + Deterministic Completeness Gate ({model_name})" if not is_standard else "Deterministic Completeness Gate",
                "status": "WARNING" if verification_summary.get("has_discrepancy") else "PASSED",
                "execution_time_ms": round(float(verification_summary.get("execution_time_ms", 0.0)), 2),
                "token_usage": v_tok,
                "cost_usd": v_cost["cost_usd"],
                "cost_inr": v_cost["cost_inr"],
                "cost_usd_formatted": v_cost["cost_usd_formatted"],
                "cost_inr_formatted": v_cost["cost_inr_formatted"],
                "details": verification_summary.get("details", "Verified zero missed rows, zero missed columns, and zero extra generated columns across BS & P&L."),
            })

        total_cost = step_registry.calculate_cost(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model_name=model_name,
        )
        ver_dict = dict(verification_summary or {})
        resolved_bullets = list(summary_bullets or ver_dict.get("summary_bullets") or [])
        if not resolved_bullets:
            prov_text = "Deterministic Match" if is_standard else f"AI Agent ({model_name})"
            resolved_bullets = [
                f"Summary: Parsed via {prov_text} ({len(sheet_names)} sheet(s), {bs_count} BS / {pl_count} P&L items).",
                "Schema: " + ("; ".join(gate_reasons[:2]) if gate_reasons else "Standard 2-sheet template headers matched cleanly."),
                "Completeness: " + (ver_dict.get("details") or "Verified row and hierarchy column capture."),
            ]
        ver_dict["summary_bullets"] = resolved_bullets[:3]
        return {
            "provenance": "DETERMINISTIC" if is_standard else "GEMINI_AI",
            "provenance_label": "Deterministic Match" if is_standard else "AI Agent",
            "model": model_name if not is_standard else "Deterministic Rule Engine",
            "rerouted_to_agent": not is_standard,
            "gate_reasons": gate_reasons,
            "soft_warnings": list(soft_warnings or []),
            "summary_bullets": resolved_bullets[:3],
            "verification": ver_dict,
            "sheet_names": sheet_names,
            "total_accounts": total_accounts,
            "bs_account_count": bs_count,
            "pl_account_count": pl_count,
            "execution_time_ms": round(stage1_ms + stage2_ms, 2),
            "token_usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            },
            "cost_usd": total_cost["cost_usd"],
            "cost_inr": total_cost["cost_inr"],
            "cost_usd_formatted": total_cost["cost_usd_formatted"],
            "cost_inr_formatted": total_cost["cost_inr_formatted"],
            "stages": stages,
            "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    @staticmethod
    def _inspect_sheet_completeness(
        coa: ChartOfAccounts,
        sname: str,
        raw_rows: List[List[Any]],
        col_map: Dict[str, int],
        start_row: int,
        raw_hdr: List[Any],
        active_cols: List[int],
        divider_cols: Optional[Set[int]] = None,
    ) -> Dict[str, Any]:
        """Verifies row completeness, active-column capture, and absence of self-generated phantom levels."""
        div_cols = divider_cols or set()
        audit_cols = [ci for ci in active_cols if ci not in div_cols]
        code_ci = col_map.get("account_code", 0)
        l0_ci = col_map.get("level_0_account")
        non_hier_cols = {
            col_map[k]
            for k in ("account_code", "account_name", "account_type", "fs_statement", "level_0_account", "rollup_operator")
            if k in col_map
        }
        expected_hier_col_count = len([ci for ci in audit_cols if ci not in non_hier_cols])
        data_rows = [r for r in raw_rows[start_row:] if any(c is not None and str(c).strip() for c in r)]

        expected_codes: List[str] = []
        row_by_code: Dict[str, List[Any]] = {}
        for r in data_rows:
            raw_c = _clean_cell_text(r[code_ci]) if code_ci < len(r) else ""
            if not raw_c:
                continue
            code = _strip_numeric_dot_zero(_unescape_formula_cell(raw_c))
            c_up = code.strip().upper()
            if c_up in _SKIP_TOTAL_CODES or c_up in _DIVIDER_CODES:
                continue
            expected_codes.append(code)
            row_by_code.setdefault(code, r)

        missing_codes = [c for c in expected_codes if c not in coa.items]
        # Verify active data columns are actually populated across extracted items (no column dropped)
        missed_data_cells = 0
        for code, r in row_by_code.items():
            it = coa.get_item(code)
            if not it:
                continue
            extracted_texts = {
                str(v).strip().lower()
                for v in (
                    [it.account_code, it.account_name, it.level_0_account]
                    + list(it.get_levels_map().values())
                )
                if v
            }
            for ci in audit_cols:
                if ci in non_hier_cols and ci != l0_ci:
                    continue
                val = _clean_cell_text(r[ci]) if ci < len(r) else ""
                if val and val.lower() not in extracted_texts:
                    # Check partial match when normalization stripped whitespace/newlines
                    if not any(val.lower() in et or et in val.lower() for et in extracted_texts):
                        missed_data_cells += 1

        distinct_levels = {
            ln
            for c in expected_codes
            if c in coa.items
            for ln in coa.items[c].get_levels_map().keys()
        }
        max_lvl_in_sheet = max(distinct_levels, default=0)
        extra_levels_count = max(0, len(distinct_levels) - expected_hier_col_count) if expected_hier_col_count > 0 else 0
        return {
            "sheet": sname,
            "expected_rows": len(expected_codes),
            "captured_rows": len(expected_codes) - len(missing_codes),
            "missing_codes": missing_codes,
            "row_by_code": row_by_code,
            "active_columns": len(audit_cols),
            "expected_hier_col_count": expected_hier_col_count,
            "distinct_levels_extracted": sorted(distinct_levels),
            "extra_levels_count": extra_levels_count,
            "max_level_extracted": max_lvl_in_sheet,
            "missed_data_cells": missed_data_cells,
        }

    @staticmethod
    def _is_divider_only_column(ci: int, data_rows: List[List[Any]]) -> bool:
        """Returns True iff every populated cell in column `ci` is a pure statement banner (BS / IS / P&L)."""
        banners = {
            "bs", "is", "pl", "p&l",
            "balance sheet", "income statement", "profit and loss", "profit & loss", "statement of profit and loss",
        }
        vals = [
            _clean_cell_text(r[ci]).strip().lower()
            for r in data_rows
            if ci < len(r) and _clean_cell_text(r[ci])
        ]
        return bool(vals) and all(v in banners for v in vals)

    @staticmethod
    def _needs_ai_schema_architect(
        active_cols: List[int],
        raw_hdr: List[Any],
        col_map: Dict[str, int],
        data_rows: List[List[Any]],
    ) -> bool:
        """Triggers the pre-pass AI Schema Architect whenever active COA columns have missing or shifted headers."""
        for ci in active_cols:
            raw_h = _clean_cell_text(raw_hdr[ci]) if ci < len(raw_hdr) else ""
            if not raw_h:
                return True
        known_meta = {"account_code", "account_name", "account_type", "fs_statement", "level_0_account", "rollup_operator"}
        mapped_vals = set(col_map.values())
        hier_nums: List[Tuple[int, int]] = []
        for ci in active_cols:
            if ci not in mapped_vals:
                return True
            matched_keys = [k for k, v in col_map.items() if v == ci]
            for k in matched_keys:
                m = re.fullmatch(r"level_([1-9]\d*)", k)
                if m:
                    hier_nums.append((ci, int(m.group(1))))
                elif k not in known_meta:
                    return True
        if hier_nums:
            hier_nums.sort(key=lambda x: x[0])
            # Check strict descending order with step 1 down to level 1
            for i in range(len(hier_nums) - 1):
                if hier_nums[i][1] <= hier_nums[i + 1][1]:
                    return True
            if hier_nums[-1][1] != 1:
                return True
        return False

    @classmethod
    def _infer_sheet_schema_with_ai(
        cls,
        gemini_client: Any,
        types_mod: Any,
        model_name: str,
        sname: str,
        active_cols: List[int],
        raw_hdr: List[Any],
        data_rows: List[List[Any]],
        col_map: Dict[str, int],
    ) -> Tuple[Dict[int, Dict[str, Any]], Set[int], str, int, int]:
        """Runs a lightweight Gemini Schema Architect pass + deterministic monotonicity normalization."""
        col_descriptions: List[str] = []
        for ci in active_cols:
            col_let = get_column_letter(ci + 1)
            raw_h = _clean_cell_text(raw_hdr[ci]) if ci < len(raw_hdr) else ""
            col_descriptions.append(f"Col {col_let}: {repr(raw_h) if raw_h else '<MISSING HEADER>'}")

        sample_rows: List[str] = []
        seen_signatures: Set[str] = set()
        for r in data_rows:
            row_dict = {}
            for ci in active_cols:
                val = _clean_cell_text(r[ci]) if ci < len(r) else ""
                if val:
                    row_dict[f"Col {get_column_letter(ci + 1)}"] = val
            if not row_dict:
                continue
            # Prioritize rows with higher-level or subtotal content, plus early samples
            sig = "|".join(sorted(row_dict.keys()))
            is_interesting = any(
                any(k in v.lower() for k in ("balance sheet", "income statement", "profit", "tax", "income", "expense", "asset", "liabilit", "equity"))
                for v in row_dict.values()
            )
            if len(sample_rows) < 12 or (is_interesting and len(sample_rows) < 30 and sig not in seen_signatures) or (len(sample_rows) < 28 and sig not in seen_signatures):
                seen_signatures.add(sig)
                sample_rows.append(json.dumps(row_dict, ensure_ascii=False))
            if len(sample_rows) >= 30:
                break

        schema_prompt = (
            "You are a Senior Ind AS / IFRS Chart of Accounts Schema Architect.\n"
            f"Worksheet: '{_clean_cell_text(sname)[:80]}'\n"
            f"ACTIVE COA COLUMNS: {', '.join(col_descriptions)}\n\n"
            "Inspect the column headers and representative rows below. Some header(s) may be missing or shifted by 1 column "
            "(for example, a pure statement divider 'Income Statement'/'BS'/'IS' occupying the leftmost level column, pushing 'Profit for the Year' up to Level 4, an unlabeled column holding 'Profit Before Tax' at Level 3, etc.).\n"
            "Assign EVERY active column its exact structural role from left to right:\n"
            "- 'account_code', 'level_0_account', 'account_type', 'fs_statement', 'rollup_operator', 'account_name'\n"
            "- 'level_N' (with integer 'level': 1..N from deepest grouping L1 up to root L3/L4/L5)\n"
            "- 'divider_level' (when a column ONLY contains statement banner markers like 'Income Statement' / 'Balance Sheet' with 'is_divider_only': true)\n"
            "Return compact JSON: {\"columns\": {\"<COL_LETTER>\": {\"role\": str, \"level\": int|null, \"is_divider_only\": bool}}, \"resolution_note\": str}.\n\n"
            "SAMPLE ROWS:\n" + "\n".join(sample_rows)
        )

        gen_cfg_kwargs: Dict[str, Any] = {"response_mime_type": "application/json", "temperature": 0.0}
        if hasattr(types_mod, "ThinkingConfig"):
            gen_cfg_kwargs["thinking_config"] = types_mod.ThinkingConfig(thinking_budget=0)

        p_tok = 0
        c_tok = 0
        ai_columns_raw: Dict[str, Any] = {}
        resolution_note = ""
        try:
            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=schema_prompt,
                config=types_mod.GenerateContentConfig(**gen_cfg_kwargs),
            )
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                p_tok = int(getattr(um, "prompt_token_count", 0) or 0)
                c_tok = int(getattr(um, "candidates_token_count", 0) or 0)
            parsed = _extract_json_payload(getattr(resp, "text", "") or "{}")
            if isinstance(parsed.get("columns"), dict):
                ai_columns_raw = parsed["columns"]
            resolution_note = str(parsed.get("resolution_note") or "").strip()
        except Exception:
            ai_columns_raw = {}

        col_roles: Dict[int, Dict[str, Any]] = {}
        divider_cols: Set[int] = set()
        let_to_idx = {get_column_letter(ci + 1): ci for ci in active_cols}
        for col_let, spec in ai_columns_raw.items():
            norm_let = str(col_let).strip().upper().replace("COL ", "")
            ci = let_to_idx.get(norm_let)
            if ci is None or not isinstance(spec, dict):
                continue
            role = str(spec.get("role") or "").strip().lower()
            lvl = spec.get("level")
            try:
                lvl_int = int(lvl) if lvl is not None else None
            except (TypeError, ValueError):
                lvl_int = None
            is_div = bool(spec.get("is_divider_only")) or role == "divider_level"
            if is_div and cls._is_divider_only_column(ci, data_rows):
                divider_cols.add(ci)
            else:
                is_div = False
            col_roles[ci] = {"role": role, "level": lvl_int, "is_divider_only": is_div}

        # Deterministic backfill from col_map + strict right-to-left monotonic level normalization
        for ci in active_cols:
            if ci in col_roles:
                continue
            matched = [k for k, v in col_map.items() if v == ci]
            if matched:
                k = matched[0]
                m = re.fullmatch(r"level_([1-9]\d*)", k)
                col_roles[ci] = {
                    "role": k,
                    "level": int(m.group(1)) if m else (0 if k == "level_0_account" else None),
                    "is_divider_only": cls._is_divider_only_column(ci, data_rows) if m else False,
                }
                if col_roles[ci]["is_divider_only"]:
                    divider_cols.add(ci)

        # Ensure contiguous hierarchy columns (between account_code and level_0_account / non-hier metadata)
        # step strictly as ..., L5 (or divider), L4, L3, L2, L1 from right to left.
        l0_ci = next((ci for ci, s in col_roles.items() if s.get("role") == "level_0_account"), col_map.get("level_0_account"))
        meta_roles = {"account_code", "account_name", "account_type", "fs_statement", "level_0_account", "rollup_operator"}
        hier_cis = [
            ci for ci in sorted(active_cols)
            if (l0_ci is None or ci < l0_ci)
            and col_roles.get(ci, {}).get("role") not in meta_roles
        ]
        # Force any divider-only column in hier_cis to highest level, and monotonically assign L1..Lk for visible hierarchy cols
        visible_hier_cis = [ci for ci in hier_cis if ci not in divider_cols and not cls._is_divider_only_column(ci, data_rows)]
        for offset_rev, ci in enumerate(reversed(visible_hier_cis), start=1):
            cur = col_roles.get(ci) or {}
            col_roles[ci] = {"role": f"level_{offset_rev}", "level": offset_rev, "is_divider_only": False}
        next_lvl = len(visible_hier_cis) + 1
        for ci in reversed([c for c in hier_cis if c not in visible_hier_cis]):
            divider_cols.add(ci)
            col_roles[ci] = {"role": "divider_level", "level": next_lvl, "is_divider_only": True}
            next_lvl += 1

        if not resolution_note:
            inferred_parts = [
                f"{get_column_letter(ci + 1)}→L{col_roles[ci]['level']}" + (" (divider)" if ci in divider_cols else "")
                for ci in sorted(hier_cis)
                if ci in col_roles and col_roles[ci].get("level")
            ]
            resolution_note = f"{sname}: " + ", ".join(inferred_parts) if inferred_parts else ""
        return col_roles, divider_cols, resolution_note, p_tok, c_tok

    @classmethod
    def _run_gemini_agent_on_sheets(
        cls,
        sheets: Dict[str, List[List[Any]]],
        filename: str,
        gate_reasons: List[str],
        gemini_client: Optional[Any] = None,
    ) -> Tuple[ChartOfAccounts, Dict[str, Any]]:
        """Invokes Gemini COA AI Agent to extract & classify non-standard COA files cleanly."""
        if gemini_client is None:
            if not config.validate_api_key_strict():
                reason_str = "; ".join(gate_reasons[:2]) if gate_reasons else "Non-standard COA structure"
                raise ValueError(
                    f"{reason_str}. Automatic AI Agent fallback requires a configured Gemini API key; "
                    "either configure your API key in Settings or upload the recommended 2-sheet Excel template ('Balance Sheet' & 'Profit and Loss')."
                )
            from google import genai
            clean_key = _clean_key_string(config.gemini_api_key or "")
            gemini_client = genai.Client(api_key=clean_key)

        from google.genai import types
        model_name = getattr(config, "gemini_model", None) or "gemini-2.5-flash"

        selected_sheets = _select_coa_sheets_for_agent(sheets)
        coa = ChartOfAccounts()
        total_prompt = 0
        total_comp = 0
        total_chunks = 0
        verify_prompt = 0
        verify_comp = 0
        soft_warnings: List[str] = []
        schema_resolutions: List[str] = []
        ignored_trailing_notes: List[str] = []
        sheet_audit_reports: List[Dict[str, Any]] = []
        t_start = time.perf_counter()

        def _ingest_agent_entries(
            entries: List[Dict[str, Any]],
            sheet_role: Optional[str],
            carry_ctx: Dict[str, Any],
            l0_col_idx: Optional[int],
            has_level_cols: bool,
            row_lookup: Dict[str, List[Any]],
            ai_col_roles: Optional[Dict[int, Dict[str, Any]]] = None,
            divider_cols: Optional[Set[int]] = None,
        ) -> None:
            div_cols_set = divider_cols or set()
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                raw_code = _unescape_formula_cell(str(entry.get("account_code") or "").strip())
                code = _strip_numeric_dot_zero(raw_code)
                if not code or code.strip().upper() in _SKIP_TOTAL_CODES:
                    continue

                src_row = row_lookup.get(code)
                row_levels: Dict[int, str] = {}
                if ai_col_roles and src_row is not None:
                    for ci, spec in ai_col_roles.items():
                        if ci in div_cols_set or spec.get("is_divider_only"):
                            continue
                        lvl_num = spec.get("level")
                        if lvl_num is not None and lvl_num >= 1 and ci < len(src_row):
                            s_lv = _unescape_formula_cell(_clean_cell_text(src_row[ci]))
                            if s_lv:
                                row_levels[int(lvl_num)] = s_lv
                else:
                    raw_lvls = entry.get("levels")
                    if isinstance(raw_lvls, dict):
                        for lk, lv in raw_lvls.items():
                            try:
                                lnum = int(str(lk).strip())
                            except (TypeError, ValueError):
                                continue
                            if lnum >= 1 and lv is not None:
                                s_lv = _unescape_formula_cell(str(lv).strip())
                                if s_lv and s_lv.lower() != "nan":
                                    row_levels[lnum] = s_lv
                    for lnum, key in ((4, "level_4"), (3, "level_3"), (2, "level_2"), (1, "level_1")):
                        lv = entry.get(key)
                        if lv is not None and str(lv).strip() and str(lv).strip().lower() != "nan":
                            row_levels.setdefault(lnum, _unescape_formula_cell(str(lv).strip()))

                div_texts = []
                if src_row is not None and div_cols_set:
                    for dci in div_cols_set:
                        if dci < len(src_row) and _clean_cell_text(src_row[dci]):
                            div_texts.append(_clean_cell_text(src_row[dci]))
                cand_lbl = (
                    (row_levels.get(max(row_levels.keys())) if row_levels else None)
                    or (div_texts[0] if div_texts else None)
                    or entry.get("account_name")
                    or ""
                ).strip().lower()
                is_pure_stmt_banner = cand_lbl in (
                    "", "bs", "is", "pl", "p&l",
                    "balance sheet", "income statement", "profit and loss", "profit & loss", "statement of profit and loss",
                )
                if entry.get("is_divider") or (
                    code.upper() in _DIVIDER_CODES
                    and is_pure_stmt_banner
                    and not any(k in row_levels for k in (1, 2, 3, 4))
                ):
                    l4_div = (div_texts[0] if div_texts else None) or row_levels.get(max(row_levels.keys(), default=4)) or entry.get("account_name") or ""
                    l4_div = str(l4_div).strip()
                    if any(k in l4_div.lower() for k in ("income", "profit", "p&l")) or code.upper() in ("IS", "PL", "P&L"):
                        carry_ctx["fs_statement"] = "PL"
                    elif "balance" in l4_div.lower() or code.upper() == "BS":
                        carry_ctx["fs_statement"] = "BS"
                    carry_ctx["levels"] = {}
                    continue

                l4_v = row_levels.get(4)
                l3_v = row_levels.get(3)
                l2_v = row_levels.get(2)
                l1_v = row_levels.get(1)
                l0_v = _unescape_formula_cell((entry.get("level_0_account") or "").strip()) or None

                # Strict L0 Fidelity: if the uploaded sheet has a Level 0 column and that cell is empty,
                # NEVER fabricate/promote L1/L2 into L0.
                if l0_col_idx is not None and src_row is not None:
                    raw_l0_cell = _clean_cell_text(src_row[l0_col_idx]) if l0_col_idx < len(src_row) else ""
                    if not raw_l0_cell:
                        l0_v = None
                    elif not l0_v or ai_col_roles:
                        l0_v = _unescape_formula_cell(raw_l0_cell)
                elif has_level_cols and not l0_v:
                    l0_v = None

                deepest_row_lbl = row_levels[min(row_levels.keys())] if row_levels else None
                name = _unescape_formula_cell((entry.get("account_name") or l0_v or deepest_row_lbl or code).strip())

                raw_stmt = str(entry.get("fs_statement") or sheet_role or carry_ctx.get("fs_statement") or "BS").strip().upper()
                stmt = "PL" if raw_stmt in ("PL", "P&L", "IS", "INCOME STATEMENT") else "BS"
                ctx_lvls = carry_ctx.get("levels") or {}
                ctx_str = " ".join(
                    str(x) for x in [ctx_lvls.get(3), l3_v, l2_v, l1_v, name] if x
                ).lower()
                is_oci_ctx = bool(
                    code.upper().startswith(("O61", "X61", "610", "OCI"))
                    or re.search(r"\bother\s+comprehensive\b|\boci\b", ctx_str)
                )
                if is_oci_ctx:
                    acc_type = AccountClassification.EQUITY
                    stmt = "PL" if sheet_role == "PL" else "BS"
                elif _is_profit_subtotal_text(name) or stmt == "PL":
                    if _is_profit_subtotal_text(name) and any(k in name.lower() for k in ("share of loss", "exceptional")):
                        acc_type = AccountClassification.INCOME if "profit before" in name.lower() else AccountClassification.EXPENSE
                    elif _is_profit_subtotal_text(name):
                        acc_type = AccountClassification.INCOME
                    else:
                        acc_type = _normalize_ai_account_type(entry.get("account_type"), stmt, ctx_str, code)
                        if acc_type == AccountClassification.EQUITY and not is_oci_ctx:
                            acc_type = AccountClassification.EXPENSE if "tax" in ctx_str else AccountClassification.INCOME
                    stmt = "PL"
                else:
                    acc_type = _normalize_ai_account_type(entry.get("account_type"), stmt, ctx_str, code)
                    if acc_type in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                        stmt = "PL"
                    elif acc_type in (AccountClassification.ASSET, AccountClassification.LIABILITY):
                        stmt = "BS"

                if not has_level_cols and not row_levels and entry.get("is_level_0") is True and not l0_v:
                    l0_v = name

                for ln in sorted(row_levels.keys(), reverse=True):
                    carry_ctx["levels"][ln] = row_levels[ln]
                    for lk in [k for k in list(carry_ctx["levels"].keys()) if k < ln]:
                        carry_ctx["levels"].pop(lk, None)
                carry_ctx["fs_statement"] = stmt

                rollup = _parse_rollup(entry.get("rollup_operator"))
                coa.add_item(
                    COAItem(
                        account_code=code,
                        account_name=name,
                        levels=row_levels,
                        level_4=l4_v,
                        level_3=l3_v,
                        level_2=l2_v,
                        level_1=l1_v,
                        level_0_account=l0_v,
                        account_type=acc_type,
                        rollup_operator=rollup,
                        fs_statement=stmt,
                    )
                )

        for sname, raw_rows in selected_sheets:
            non_empty = [r for r in raw_rows if any(c is not None and str(c).strip() for c in r)]
            if not non_empty:
                continue
            hdr_idx, col_map, start_row = _detect_headers_and_rows(raw_rows)
            if hdr_idx is not None and hdr_idx < len(raw_rows):
                raw_hdr = raw_rows[hdr_idx]
                data_rows = [r for r in raw_rows[start_row:] if any(c is not None and str(c).strip() for c in r)]
            else:
                raw_hdr = non_empty[0]
                data_rows = non_empty[1:] if len(non_empty) > 1 else non_empty
            sheet_role = _classify_sheet_role(sname)
            active_cols, ignored_trailing = _find_contiguous_coa_columns(raw_hdr, data_rows, col_map)
            if ignored_trailing:
                ign_lets = [get_column_letter(ci + 1) for ci in ignored_trailing]
                ign_span = f"{ign_lets[0]}–{ign_lets[-1]}" if len(ign_lets) > 1 else ign_lets[0]
                ignored_trailing_notes.append(f"{sname}: {ign_span}")

            ai_col_roles: Optional[Dict[int, Dict[str, Any]]] = None
            divider_cols: Set[int] = set()
            effective_col_map = dict(col_map)
            if cls._needs_ai_schema_architect(active_cols, raw_hdr, col_map, data_rows):
                ai_col_roles, divider_cols, res_note, sp_tok, sc_tok = cls._infer_sheet_schema_with_ai(
                    gemini_client=gemini_client,
                    types_mod=types,
                    model_name=model_name,
                    sname=sname,
                    active_cols=active_cols,
                    raw_hdr=raw_hdr,
                    data_rows=data_rows,
                    col_map=col_map,
                )
                total_prompt += sp_tok
                total_comp += sc_tok
                if res_note:
                    schema_resolutions.append(res_note)
                for ci, spec in ai_col_roles.items():
                    rname = spec.get("role")
                    if rname and rname != "divider_level" and spec.get("level") != 0:
                        effective_col_map[rname] = ci
                    elif rname == "level_0_account":
                        effective_col_map["level_0_account"] = ci

            hdr_labels: Dict[int, str] = {}
            col_layout_parts: List[str] = []
            for ci in active_cols:
                col_let = get_column_letter(ci + 1)
                raw_h = _clean_cell_text(raw_hdr[ci]) if ci < len(raw_hdr) else ""
                if ai_col_roles and ci in ai_col_roles:
                    spec = ai_col_roles[ci]
                    r_role = spec.get("role") or ""
                    if ci in divider_cols:
                        hdr_labels[ci] = f"Divider_Level_{spec.get('level') or 'Banner'}_Col_{col_let}"
                        col_layout_parts.append(f"Col {col_let}=Divider Level {spec.get('level') or ''} (statement banner only)")
                    elif r_role.startswith("level_") and spec.get("level"):
                        hdr_labels[ci] = f"Level {spec['level']}"
                        col_layout_parts.append(f"Col {col_let}='Level {spec['level']}' (resolved from {repr(raw_h) if raw_h else 'unlabeled'})")
                    else:
                        hdr_labels[ci] = raw_h or r_role or f"Col_{col_let}"
                        col_layout_parts.append(f"Col {col_let}='{hdr_labels[ci]}'")
                elif raw_h:
                    hdr_labels[ci] = raw_h
                    col_layout_parts.append(f"Col {col_let}='{raw_h}'")
                else:
                    hdr_labels[ci] = f"Unlabeled_Col_{col_let}"
                    col_layout_parts.append(f"Col {col_let}=(MISSING HEADER - dynamically infer level/role from row values and adjacent columns)")

            l0_col_idx = effective_col_map.get("level_0_account")
            if l0_col_idx is None:
                for ci, lbl in hdr_labels.items():
                    if re.fullmatch(r"(?:level|lvl|l)\s*0(?:\s+account)?", lbl.strip(), re.IGNORECASE):
                        l0_col_idx = ci
                        break
            has_level_cols = bool(ai_col_roles) or any(
                k.startswith("level_") and k != "level_0_account" for k in effective_col_map
            ) or any(
                re.match(r"^(?:level|lvl|l)\s*[1-9]\d*$", lbl.strip(), re.IGNORECASE)
                for lbl in hdr_labels.values()
            )

            code_ci = effective_col_map.get("account_code", 0)
            row_lookup: Dict[str, List[Any]] = {}
            for r in data_rows:
                rc = _clean_cell_text(r[code_ci]) if code_ci < len(r) else ""
                if rc:
                    row_lookup[_strip_numeric_dot_zero(_unescape_formula_cell(rc))] = r

            chunk_size = 160
            carry_ctx: Dict[str, Any] = {"fs_statement": sheet_role or "BS", "levels": {}}
            col_layout_str = ", ".join(col_layout_parts)

            for offset in range(0, max(1, len(data_rows)), chunk_size):
                chunk = data_rows[offset : offset + chunk_size]
                total_chunks += 1
                numbered_rows = []
                for idx, r in enumerate(chunk):
                    row_obj = {}
                    for ci in active_cols:
                        val = _clean_cell_text(r[ci]) if ci < len(r) else ""
                        if val:
                            row_obj[hdr_labels[ci]] = val
                    if row_obj:
                        numbered_rows.append(f"R{offset + idx + 2}: " + json.dumps(row_obj, ensure_ascii=False))

                safe_fn_prompt = _clean_cell_text(filename)[:80]
                safe_sn_prompt = _clean_cell_text(sname)[:80]
                prompt = (
                    "You are a Senior Ind AS / IFRS Chart of Accounts Architect.\n"
                    f"File: {safe_fn_prompt} | Worksheet: '{safe_sn_prompt}'\n"
                    f"ACTIVE COLUMNS (left-to-right): {col_layout_str}\n"
                    f"Prior running hierarchy context before this batch: {json.dumps(carry_ctx, ensure_ascii=False)}\n\n"
                    "TASK: Convert EVERY row below into a structured COA JSON entry (omit null fields).\n"
                    "RULES:\n"
                    "1. Statement Split: rows under 'BS' / 'Balance Sheet' / 'ASSETS' / 'Equity' / 'Liabilities' belong to 'BS'. "
                    "Rows under 'IS' / 'Income Statement' / 'P&L' / 'Profit for the Year' / 'Income' / 'Expenses' belong to 'PL'. "
                    "If the worksheet itself is dedicated to P&L (or BS), preserve OCI in the worksheet where uploaded.\n"
                    "2. Pure divider markers (code 'BS' or 'IS' with only Balance Sheet / Income Statement label) must set is_divider=true.\n"
                    "3. Preserve EXACT uploaded Level columns (Level 0 .. Level N) in left-to-right order: "
                    "if any column has a missing header (Unlabeled_Col_*), infer its exact structural level from its column position between adjacent Level columns and its cell values. "
                    "NEVER invent extra levels not present in ACTIVE COLUMNS, NEVER skip non-empty columns, and NEVER collapse Level 4/5/6 into Level 1/2/3.\n"
                    "4. Preserve exact P&L top-down hierarchy verbatim — including 'Profit for the Year', 'Profit Before Tax', 'Profit before share of loss...', 'Income', 'Expenses', 'Tax Expense', and 'Other comprehensive income'. NEVER rewrite 'Profit for the Year' into 'Income'.\n"
                    "5. Set level_0_account ONLY when the Level 0 cell on that row is actually populated; NEVER copy Level 1 or Level 2 into level_0_account when Level 0 is blank. Set is_level_0=true ONLY when Level 0 is populated.\n"
                    "6. Return compact JSON: {\"accounts\": [{\"account_code\": str, \"account_name\": str, \"levels\"?: {\"1\": str, ...}, \"level_4\"?: str, \"level_3\"?: str, \"level_2\"?: str, \"level_1\"?: str, \"level_0_account\"?: str, \"account_type\": \"Asset\"|\"Liability\"|\"Equity\"|\"Income\"|\"Expense\", \"rollup_operator\": \"Addition\"|\"Subtraction\", \"fs_statement\": \"BS\"|\"PL\", \"is_level_0\": bool, \"is_divider\"?: bool}]}.\n\n"
                    "ROWS:\n" + "\n".join(numbered_rows)
                )

                gen_cfg_kwargs: Dict[str, Any] = {
                    "response_mime_type": "application/json",
                    "temperature": 0.0,
                }
                if hasattr(types, "ThinkingConfig"):
                    gen_cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

                resp = gemini_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(**gen_cfg_kwargs),
                )
                um = getattr(resp, "usage_metadata", None)
                if um is not None:
                    total_prompt += int(getattr(um, "prompt_token_count", 0) or 0)
                    total_comp += int(getattr(um, "candidates_token_count", 0) or 0)

                payload = _extract_json_payload(getattr(resp, "text", "") or "{}")
                _ingest_agent_entries(
                    payload.get("accounts") or [],
                    sheet_role,
                    carry_ctx,
                    l0_col_idx,
                    has_level_cols,
                    row_lookup,
                    ai_col_roles=ai_col_roles,
                    divider_cols=divider_cols,
                )

            # Completeness & Column-Fidelity Audit (with targeted recovery pass for any missed rows)
            audit = cls._inspect_sheet_completeness(coa, sname, raw_rows, effective_col_map, start_row, raw_hdr, active_cols, divider_cols=divider_cols)
            if audit["missing_codes"]:
                missed_numbered = []
                for mc in audit["missing_codes"][:80]:
                    mr = audit["row_by_code"].get(mc)
                    if not mr:
                        continue
                    robj = {
                        hdr_labels[ci]: _clean_cell_text(mr[ci])
                        for ci in active_cols
                        if ci not in divider_cols and ci < len(mr) and _clean_cell_text(mr[ci])
                    }
                    if robj:
                        missed_numbered.append(json.dumps(robj, ensure_ascii=False))
                if missed_numbered:
                    rec_prompt = (
                        "You are a Chart of Accounts Completeness Verification Agent.\n"
                        f"Worksheet: '{_clean_cell_text(sname)[:80]}' | ACTIVE COLUMNS: {col_layout_str}\n"
                        "The following rows were missed in the initial extraction pass. Extract EVERY row below verbatim into the exact same JSON schema, preserving hierarchy levels without inventing extra levels or fabricating blank Level 0 cells.\n"
                        "MISSED ROWS:\n" + "\n".join(missed_numbered)
                    )
                    gen_cfg_kwargs = {"response_mime_type": "application/json", "temperature": 0.0}
                    if hasattr(types, "ThinkingConfig"):
                        gen_cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                    rec_resp = gemini_client.models.generate_content(
                        model=model_name,
                        contents=rec_prompt,
                        config=types.GenerateContentConfig(**gen_cfg_kwargs),
                    )
                    um_v = getattr(rec_resp, "usage_metadata", None)
                    if um_v is not None:
                        verify_prompt += int(getattr(um_v, "prompt_token_count", 0) or 0)
                        verify_comp += int(getattr(um_v, "candidates_token_count", 0) or 0)
                    rec_payload = _extract_json_payload(getattr(rec_resp, "text", "") or "{}")
                    _ingest_agent_entries(
                        rec_payload.get("accounts") or [],
                        sheet_role,
                        carry_ctx,
                        l0_col_idx,
                        has_level_cols,
                        row_lookup,
                        ai_col_roles=ai_col_roles,
                        divider_cols=divider_cols,
                    )
                    # Preserve exact uploaded Excel row order after recovery pass
                    ordered_items = ChartOfAccounts()
                    seen_reordered: set = set()
                    for existing_c, existing_it in coa.items.items():
                        if existing_c not in row_lookup:
                            ordered_items.add_item(existing_it)
                            seen_reordered.add(existing_c)
                    for ordered_c in row_lookup.keys():
                        if ordered_c in coa.items and ordered_c not in seen_reordered:
                            ordered_items.add_item(coa.items[ordered_c])
                            seen_reordered.add(ordered_c)
                    for rem_c, rem_it in coa.items.items():
                        if rem_c not in seen_reordered:
                            ordered_items.add_item(rem_it)
                    coa = ordered_items
                    audit = cls._inspect_sheet_completeness(coa, sname, raw_rows, effective_col_map, start_row, raw_hdr, active_cols, divider_cols=divider_cols)

            if audit["missing_codes"]:
                soft_warnings.append(
                    f"Sheet '{sname}': {len(audit['missing_codes'])} row(s) could not be extracted ({', '.join(audit['missing_codes'][:5])})."
                )
            if audit["missed_data_cells"] > 0:
                soft_warnings.append(
                    f"Sheet '{sname}': {audit['missed_data_cells']} non-empty cell(s) were not mapped to hierarchy levels."
                )
            if audit.get("extra_levels_count", 0) > 0:
                soft_warnings.append(
                    f"Sheet '{sname}': extracted {len(audit['distinct_levels_extracted'])} hierarchy levels across {audit['expected_hier_col_count']} hierarchy column(s); please verify level mapping."
                )
            sheet_audit_reports.append({
                "sheet": sname,
                "expected_rows": audit["expected_rows"],
                "captured_rows": audit["captured_rows"],
                "missing_count": len(audit["missing_codes"]),
                "active_columns": audit["active_columns"],
                "missed_data_cells": audit["missed_data_cells"],
                "extra_levels_count": audit.get("extra_levels_count", 0),
            })

        stage2_ms = (time.perf_counter() - t_start) * 1000.0
        if not coa.items:
            raise ValueError("COA AI Agent could not extract any valid GL accounts from the uploaded file.")

        has_disc = any(
            r["missing_count"] > 0 or r["missed_data_cells"] > 0 or r.get("extra_levels_count", 0) > 0
            for r in sheet_audit_reports
        )
        summary_parts = [
            f"{r['sheet']}: {r['captured_rows']}/{r['expected_rows']} rows, {r['active_columns']} cols"
            for r in sheet_audit_reports
        ]
        # Build concise 3-bullet summary (never raw multi-paragraph dumps)
        bs_items_cnt = sum(1 for it in coa.items.values() if it.fs_statement != "PL")
        pl_items_cnt = sum(1 for it in coa.items.values() if it.fs_statement == "PL")
        l0_cnt = len(coa.get_level_0_items())
        max_lvl_all = max((max(it.get_levels_map().keys(), default=0) for it in coa.items.values()), default=0)
        b1 = f"Summary: Parsed {len(selected_sheets)} sheet(s) via AI Agent ({model_name}) — {bs_items_cnt} BS / {pl_items_cnt} P&L items, {l0_cnt} L0 GLs (L{max_lvl_all}..L0)."
        res_parts: List[str] = []
        if schema_resolutions:
            res_parts.append("Resolved schema: " + "; ".join(schema_resolutions[:2]))
        elif gate_reasons:
            res_parts.append("Auto-routed due to custom workbook structure")
        if ignored_trailing_notes:
            res_parts.append("Ignored trailing notes cols (" + "; ".join(ignored_trailing_notes) + ")")
        b2 = "Resolution: " + (" · ".join(res_parts) if res_parts else "Mapped column hierarchy left-to-right cleanly.")
        if not has_disc:
            b3 = "Completeness: 100% of COA rows and active hierarchy cells verified cleanly."
        else:
            b3 = "Completeness: " + "; ".join(soft_warnings[:2]) if soft_warnings else "Completeness: Review unresolved column gaps below."
        summary_bullets = [b1, b2, b3]

        verification_summary = {
            "has_discrepancy": has_disc,
            "sheets": sheet_audit_reports,
            "summary_bullets": summary_bullets,
            "token_usage": {
                "prompt_tokens": verify_prompt,
                "completion_tokens": verify_comp,
                "total_tokens": verify_prompt + verify_comp,
            },
            "execution_time_ms": round(stage2_ms * 0.1, 2) if verify_prompt else 0.0,
            "details": "Completeness Audit (" + "; ".join(summary_parts) + ").",
        }
        total_prompt += verify_prompt
        total_comp += verify_comp

        return coa, {
            "model": model_name,
            "stage2_ms": stage2_ms,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_comp,
            "chunks": total_chunks,
            "soft_warnings": soft_warnings,
            "summary_bullets": summary_bullets,
            "verification": verification_summary,
        }

    @classmethod
    def ingest(
        cls,
        file_bytes: bytes,
        filename: str,
        gemini_client: Optional[Any] = None,
    ) -> Tuple[ChartOfAccounts, Dict[str, Any]]:
        """Runs Stage 1 Deterministic Gate and auto-routes non-standard formats to Stage 2 AI Agent."""
        t1 = time.perf_counter()
        sheets = COAParser.extract_workbook_sheets(file_bytes, filename)
        inspection = COAParser.inspect_standard_two_sheet_format(file_bytes, filename, sheets=sheets)
        is_std, gate_reasons, meta = inspection
        stage1_ms = (time.perf_counter() - t1) * 1000.0

        active_model = getattr(config, "gemini_model", None) or "gemini-2.5-flash"
        if is_std:
            t_parse = time.perf_counter()
            coa = COAParser.parse_file(file_bytes, filename, sheets=sheets, inspection=inspection)
            det_audits = []
            soft_warns = list(meta.get("soft_warnings") or [])
            for sname in (meta.get("bs_sheet"), meta.get("pl_sheet")):
                if not sname or sname not in sheets:
                    continue
                srows = sheets[sname]
                hdr_idx, col_map, start_row = _detect_headers_and_rows(srows)
                raw_hdr = srows[hdr_idx] if (hdr_idx is not None and hdr_idx < len(srows)) else []
                data_rows = [r for r in srows[start_row:] if any(c is not None and str(c).strip() for c in r)]
                active_cols, _ign = _find_contiguous_coa_columns(raw_hdr, data_rows, col_map)
                a = cls._inspect_sheet_completeness(coa, sname, srows, col_map, start_row, raw_hdr, active_cols)
                det_audits.append({
                    "sheet": sname,
                    "expected_rows": a["expected_rows"],
                    "captured_rows": a["captured_rows"],
                    "missing_count": len(a["missing_codes"]),
                    "active_columns": a["active_columns"],
                    "missed_data_cells": a["missed_data_cells"],
                })
            stage1_ms += (time.perf_counter() - t_parse) * 1000.0
            bs_cnt = sum(1 for it in coa.items.values() if it.fs_statement != "PL")
            pl_cnt = sum(1 for it in coa.items.values() if it.fs_statement == "PL")
            summary_parts = [f"{r['sheet']}: {r['captured_rows']}/{r['expected_rows']} rows, {r['active_columns']} cols" for r in det_audits]
            telemetry = cls._build_stage_telemetry(
                stage1_ms=stage1_ms,
                is_standard=True,
                gate_reasons=[],
                sheet_names=meta.get("sheet_names", []),
                model_name=active_model,
                total_accounts=len(coa.items),
                bs_count=bs_cnt,
                pl_count=pl_cnt,
                soft_warnings=soft_warns,
                verification_summary={
                    "has_discrepancy": any(r["missing_count"] > 0 or r["missed_data_cells"] > 0 for r in det_audits),
                    "sheets": det_audits,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "execution_time_ms": 0.0,
                    "details": "Completeness Audit (" + "; ".join(summary_parts) + ").",
                },
            )
            return coa, telemetry

        coa, agent_meta = cls._run_gemini_agent_on_sheets(
            sheets=meta.get("sheets", {}),
            filename=filename,
            gate_reasons=gate_reasons,
            gemini_client=gemini_client,
        )
        merged_soft_warnings: List[str] = []
        for w in list(meta.get("soft_warnings") or []) + list(agent_meta.get("soft_warnings") or []):
            if w and w not in merged_soft_warnings:
                merged_soft_warnings.append(w)
        bs_cnt = sum(1 for it in coa.items.values() if it.fs_statement != "PL")
        pl_cnt = sum(1 for it in coa.items.values() if it.fs_statement == "PL")
        telemetry = cls._build_stage_telemetry(
            stage1_ms=stage1_ms,
            is_standard=False,
            gate_reasons=gate_reasons,
            sheet_names=meta.get("sheet_names", []),
            model_name=agent_meta["model"],
            total_accounts=len(coa.items),
            bs_count=bs_cnt,
            pl_count=pl_cnt,
            stage2_ms=agent_meta["stage2_ms"],
            prompt_tokens=agent_meta["prompt_tokens"],
            completion_tokens=agent_meta["completion_tokens"],
            agent_chunks=agent_meta["chunks"],
            soft_warnings=merged_soft_warnings,
            verification_summary=agent_meta.get("verification"),
            summary_bullets=agent_meta.get("summary_bullets"),
        )
        return coa, telemetry
