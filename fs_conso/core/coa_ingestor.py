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
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.config import _clean_key_string, config
from fs_conso.core.coa_parser import (
    COAParser,
    _classify_sheet_role,
    _detect_headers_and_rows,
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
_PL_UMBRELLA_TERMS = ("profit for the year", "income statement", "profit and loss", "profit & loss", "statement of profit")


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


def _normalize_pl_level3(l3: Optional[str], l2: Optional[str], acc_type: AccountClassification) -> Tuple[Optional[str], Optional[str]]:
    """Ensures P&L hierarchies separate Income and Expenses at Level 3 cleanly rather than nesting under 'Profit for the Year'."""
    l3_clean = l3.strip() if l3 else None
    l2_clean = l2.strip() if l2 else None
    if l3_clean and any(k in l3_clean.lower() for k in _PL_UMBRELLA_TERMS):
        if l2_clean and any(k in l2_clean.lower() for k in ("income", "revenue", "expense", "cost", "tax")):
            return l2_clean, None
        return ("Income" if acc_type == AccountClassification.INCOME else "Expenses"), l2_clean
    if not l3_clean and l2_clean and any(k in l2_clean.lower() for k in ("income", "revenue", "expense", "cost")):
        return l2_clean, None
    return l3_clean, l2_clean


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

        total_cost = step_registry.calculate_cost(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model_name=model_name,
        )
        return {
            "provenance": "DETERMINISTIC" if is_standard else "GEMINI_AI",
            "provenance_label": "Deterministic Match" if is_standard else "AI Agent",
            "model": model_name if not is_standard else "Deterministic Rule Engine",
            "rerouted_to_agent": not is_standard,
            "gate_reasons": gate_reasons,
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
        t_start = time.perf_counter()

        for sname, raw_rows in selected_sheets:
            non_empty = [r for r in raw_rows if any(c is not None and str(c).strip() for c in r)]
            if not non_empty:
                continue
            hdr_idx, _col_map, start_row = _detect_headers_and_rows(raw_rows)
            if hdr_idx is not None and hdr_idx < len(raw_rows):
                raw_hdr = raw_rows[hdr_idx]
                data_rows = [r for r in raw_rows[start_row:] if any(c is not None and str(c).strip() for c in r)]
            else:
                raw_hdr = non_empty[0]
                data_rows = non_empty[1:] if len(non_empty) > 1 else non_empty
            sheet_role = _classify_sheet_role(sname)
            # Keep only columns that have either a header or any non-empty cell
            max_col = max((i for r in ([raw_hdr] + data_rows) for i, c in enumerate(r) if c is not None and str(c).strip()), default=0)
            hdr_labels = [
                _clean_cell_text(raw_hdr[ci]) if ci < len(raw_hdr) and raw_hdr[ci] is not None and str(raw_hdr[ci]).strip() else f"Col{ci+1}"
                for ci in range(max_col + 1)
            ]
            chunk_size = 160
            carry_ctx: Dict[str, Any] = {"fs_statement": sheet_role or "BS", "levels": {}}

            for offset in range(0, max(1, len(data_rows)), chunk_size):
                chunk = data_rows[offset : offset + chunk_size]
                total_chunks += 1
                numbered_rows = []
                for idx, r in enumerate(chunk):
                    row_obj = {}
                    for ci in range(max_col + 1):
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
                    f"Prior running hierarchy context before this batch: {json.dumps(carry_ctx, ensure_ascii=False)}\n\n"
                    "TASK: Convert EVERY row below into a structured COA JSON entry (omit null fields).\n"
                    "RULES:\n"
                    "1. Statement Split: rows under 'BS' / 'Balance Sheet' / 'ASSETS' / 'Equity' / 'Liabilities' belong to 'BS'. "
                    "Rows under 'IS' / 'Income Statement' / 'P&L' / 'Profit for the Year' / 'Income' / 'Expenses' belong to 'PL'. "
                    "If the worksheet itself is dedicated to P&L (or BS), preserve OCI in the worksheet where uploaded.\n"
                    "2. Pure divider markers (code 'BS' or 'IS' with only Balance Sheet / Income Statement label) must set is_divider=true.\n"
                    "3. Preserve EXACT uploaded Level columns (Level 0, Level 1, Level 2, Level 3, Level 4, Level 5, Level 6, ... N): "
                    "output `levels` as a dictionary {\"6\": ..., \"5\": ..., \"4\": ..., \"3\": ..., \"2\": ..., \"1\": ...} (only levels present on that row) plus legacy `level_4..level_1` if <=4. "
                    "NEVER collapse Level 4/5/6 into Level 1/2/3, and NEVER promote Level 0 accounts (e.g. NCI breakup under Level 2) up into Level 1 when Level 1 is blank.\n"
                    "4. For P&L items nested under 'Profit for the Year', set level_3 to 'Income' or 'Expenses' when appropriate.\n"
                    "5. Set is_level_0=true ONLY for leaf posting accounts (lowest Level 0 column); is_level_0=false for Level 1..N rollup rows.\n"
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
                for entry in (payload.get("accounts") or []):
                    if not isinstance(entry, dict):
                        continue
                    raw_code = _unescape_formula_cell(str(entry.get("account_code") or "").strip())
                    code = _strip_numeric_dot_zero(raw_code)
                    if not code:
                        continue

                    row_levels: Dict[int, str] = {}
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

                    if entry.get("is_divider") or (
                        code.upper() in _DIVIDER_CODES
                        and not any(k in row_levels for k in (1, 2, 3))
                    ):
                        l4_div = (row_levels.get(4) or entry.get("account_name") or "").strip()
                        if any(k in l4_div.lower() for k in ("income", "profit", "p&l")) or code.upper() in ("IS", "PL", "P&L"):
                            carry_ctx["fs_statement"] = "PL"
                        elif "balance" in l4_div.lower() or code.upper() == "BS":
                            carry_ctx["fs_statement"] = "BS"
                        carry_ctx["levels"] = {4: l4_div} if l4_div else {}
                        continue

                    l4_v = row_levels.get(4)
                    l3_v = row_levels.get(3)
                    l2_v = row_levels.get(2)
                    l1_v = row_levels.get(1)
                    l0_v = _unescape_formula_cell((entry.get("level_0_account") or "").strip()) or None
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
                        if sheet_role == "PL":
                            stmt = "PL"
                        else:
                            stmt = "BS"
                    else:
                        acc_type = _normalize_ai_account_type(entry.get("account_type"), stmt, ctx_str, code)
                        if acc_type in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                            stmt = "PL"
                        elif acc_type in (AccountClassification.ASSET, AccountClassification.LIABILITY):
                            stmt = "BS"

                    if stmt == "PL":
                        l3_v, l2_v = _normalize_pl_level3(l3_v, l2_v, acc_type)
                        if l3_v:
                            row_levels[3] = l3_v
                        elif 3 in row_levels and not l3_v:
                            row_levels.pop(3, None)
                        if l2_v:
                            row_levels[2] = l2_v
                        elif 2 in row_levels and not l2_v:
                            row_levels.pop(2, None)

                    is_l0 = entry.get("is_level_0")
                    if is_l0 is True and not l0_v:
                        l0_v = name
                    elif is_l0 is False and not row_levels:
                        row_levels[1] = name
                        l1_v = name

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

        stage2_ms = (time.perf_counter() - t_start) * 1000.0
        if not coa.items:
            raise ValueError("COA AI Agent could not extract any valid GL accounts from the uploaded file.")

        return coa, {
            "model": model_name,
            "stage2_ms": stage2_ms,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_comp,
            "chunks": total_chunks,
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
            stage1_ms += (time.perf_counter() - t_parse) * 1000.0
            bs_cnt = sum(1 for it in coa.items.values() if it.fs_statement != "PL")
            pl_cnt = sum(1 for it in coa.items.values() if it.fs_statement == "PL")
            telemetry = cls._build_stage_telemetry(
                stage1_ms=stage1_ms,
                is_standard=True,
                gate_reasons=[],
                sheet_names=meta.get("sheet_names", []),
                model_name=active_model,
                total_accounts=len(coa.items),
                bs_count=bs_cnt,
                pl_count=pl_cnt,
            )
            return coa, telemetry

        coa, agent_meta = cls._run_gemini_agent_on_sheets(
            sheets=meta.get("sheets", {}),
            filename=filename,
            gate_reasons=gate_reasons,
            gemini_client=gemini_client,
        )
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
        )
        return coa, telemetry
