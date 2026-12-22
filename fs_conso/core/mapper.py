"""Chart of Accounts (COA) standardization & AI mapping engine.

Features single-shot batched AI inference, complete multi-category COA candidates,
and normalized accounting heuristics for sub-second execution.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

from fs_conso.config import config
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance, StandardizedRow, StandardizedTrialBalance

class MappingDecision(BaseModel):
    local_code: str
    local_description: str
    group_code: str
    group_description: str
    method: str  # "HISTORICAL_RULE", "DIRECT_CODE_MATCH", "HEURISTIC_EXACT", "ACCOUNTING_SYNONYM", "GEMINI_AI", "HEURISTIC_FALLBACK", "USER_APPROVED_RULE", "MANUAL", "UNMAPPED_EXCEPTION"
    provenance_origin: Optional[str] = None
    confidence: float = 1.0
    reasoning: Optional[str] = None
    needs_review: bool = False
    entity_code: Optional[str] = None
    currency: Optional[str] = None
    amount: Optional[float] = None
    level_0_code: Optional[str] = None
    level_0_name: Optional[str] = None
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    is_ambiguous: bool = False
    from_prior_run: bool = False


# Pure Two-Path Architecture: Only Direct Code Match & Exact Name Match evaluate deterministically.
# All other lines are routed directly to Gemini LLM as an expert accounting judge.
ACCOUNTING_SYNONYMS = []


class COAMappingEngine:
    """Standardizes local entity accounts to Group COA import format with deduplicated batched AI inference."""
    _global_decision_cache: Dict[Any, Dict[str, Any]] = {}
    _cache_lock = threading.Lock()

    def __init__(
        self,
        coa: ChartOfAccounts,
        historical_mappings: Optional[Dict[Tuple[str, str], str]] = None,
        company_id: Optional[str] = None,
        historical_entries: Optional[List[Dict[str, str]]] = None,
        persistent_ai_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.coa = coa
        self.historical_mappings = historical_mappings or {}
        self.historical_entries: List[Dict[str, str]] = list(historical_entries or [])
        self.persistent_ai_cache: Dict[str, Dict[str, Any]] = dict(persistent_ai_cache or {})
        self.ai_cache_dirty: bool = False
        self.company_id = (company_id or "").strip().lower()
        self._gemini_client = None
        self._client_lock = threading.Lock()
        self.last_token_usage: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.last_ai_error: Optional[str] = None

    def _coa_signature(self) -> str:
        """Deterministic signature of the active Group COA for cache invalidation."""
        if not self.coa or not getattr(self.coa, "items", None):
            return "empty"
        parts = sorted(
            f"{it.account_code}|{it.account_name}|{it.level_0_account or ''}|{it.account_type.value}"
            for it in self.coa.items.values()
        )
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]

    def _lookup_persisted_user_rule(
        self,
        entity_code: str,
        local_code: str,
        local_description: str,
    ) -> Optional[Dict[str, str]]:
        """Resolves prior user-approved mapping from rich historical_entries or legacy dict."""
        if self.historical_entries:
            from fs_conso.models.company import resolve_user_mapping_entry
            hit = resolve_user_mapping_entry(
                self.historical_entries,
                entity_code=entity_code,
                local_code=local_code,
                local_description=local_description,
                group_coa=self.coa,
            )
            if hit:
                return hit
        if self.historical_mappings:
            ent_up = (entity_code or "").strip().upper()
            loc = (local_code or "").strip()
            for (h_ent, h_loc), grp in self.historical_mappings.items():
                if (h_ent or "").strip().upper() == ent_up and (h_loc or "").strip() == loc and grp:
                    it = self.coa.get_item(grp)
                    if it and it.is_level_0:
                        return {
                            "entity": h_ent,
                            "local_code": h_loc,
                            "group_code": grp,
                            "provenance_origin": "MANUAL",
                        }
        return None

    @staticmethod
    def _normalize_desc_key(desc: str) -> str:
        s = (desc or "").strip().lower()
        s = s.replace("&", " and ")
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _get_gemini_client(self, client=None):
        if client is not None:
            return client
        with self._client_lock:
            clean_key = config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")
            if not clean_key:
                config.reload_environment()
                clean_key = config.gemini_api_key or os.getenv("GEMINI_API_KEY", "")
            clean_key = clean_key.strip("'\" \t\r\n") if clean_key else ""
            if self._gemini_client is not None and getattr(self, "_cached_api_key", None) == clean_key and clean_key:
                return self._gemini_client
            if not clean_key:
                return None
            try:
                from google import genai
                self._gemini_client = genai.Client(api_key=clean_key)
                self._cached_api_key = clean_key
                return self._gemini_client
            except Exception as exc:
                logger.warning(f"Failed to create Google GenAI client: {exc}")
                return None

    def _format_complete_coa_candidates(self) -> str:
        """Categorizes all available leaf Level 0 Chart of Accounts into a structured reference prompt."""
        categories = {
            "ASSET": [],
            "LIABILITY": [],
            "EQUITY": [],
            "INCOME": [],
            "EXPENSE": []
        }
        for item in self.coa.get_level_0_items():
            cat = item.account_type.value.upper()
            if cat in categories:
                l0_desc = item.level_0_account or item.account_name
                categories[cat].append(f"{item.account_code}: {item.account_name} (Level 0: {l0_desc})")

        sections = []
        for cat_name, items in categories.items():
            if items:
                sections.append(f"### {cat_name} LEVEL 0 ACCOUNTS:\n" + "\n".join(items))
        return "\n\n".join(sections)

    @staticmethod
    def _detect_accounting_nature(desc_norm: str) -> Optional[str]:
        """Infers primary accounting nature from unambiguous account tokens to prevent invalid cross-category mappings.

        Precedence order ensures contra-assets, P&L expenses/income, and equity reserves are classified
        before generic Balance Sheet noun tokens (e.g. 'building', 'equipment', 'assets', 'borrowing').
        """
        cleaned = re.sub(r"[^a-z0-9\s]", " ", (desc_norm or "").lower())
        collapsed = re.sub(r"\s+", " ", cleaned).strip()
        d = f" {collapsed} "

        # 1. Contra-Asset & Prepaid Balance Sheet items (must run before Expense tokens like depreciation/maintenance/amc)
        if any(k in d for k in (
            " accumulated depreciation", " accumulated amorti", " accum depreciation",
            " deferred tax asset", " mat credit", " advance tax", " prepaid ",
            " security deposit given", " deposit to related"
        )):
            return "ASSET"

        # 2. Asset-side accrued/receivable interest (must run before general interest expense/liability checks)
        if any(k in d for k in (
            " interest receivable", " interest accrued on fixed deposit", " interest accrued on deposit",
            " interest accrued on commercial", " interest accrued on inter corporate", " interest accrued on loan given"
        )):
            return "ASSET"

        # 3. Liability-side accrued/payable interest & Balance Sheet obligations/provisions/deferred revenue
        #    (must run before Expense tokens like repairs/amc/maintenance, EXCEPT when explicitly Interest/Finance Expense)
        if any(k in d for k in (
            " interest payable", " interest accrued but not due", " interest accrued on borrowing",
            " interest accrued on loan", " interest accrued on debenture",
            " asset retirement obligation", " decommissioning liability",
            " deferred tax liabilit", " unearned revenue", " deferred revenue",
            " provisions", " provision for",
            " trade payable", " accounts payable", " accrued liabilit", " accrued expense",
            " gst payable", " tds payable", " pf payable", " esi payable"
        )):
            return "LIABILITY"

        # 4. Explicit P&L Income disambiguators (must run before Expense/BS nouns like maintenance/fixed assets/interest)
        if any(k in d for k in (
            " gain on sale", " gain on disposal", " profit on sale", " interest income",
            " dividend income", " rental income", " maintenance income", " revenue from", " income from", " fees earned"
        )) or d.endswith(" income "):
            return "INCOME"

        # 5. Explicit P&L Expense disambiguators (must run before BS nouns like equipment, building, inventor, borrowing, lease liabilit)
        if any(k in d for k in (
            " interest expense", " finance cost", " finance charge", " interest on ", " bank charge",
            " depreciation", " amortisation", " amortization",
            " changes in inventor", " change in inventor", " change in stock", " changes in stock",
            " consumption of ", " consumed ", " cost of goods", " cost of material",
            " repair ", " repairs ", " maintenance ", " amc ", " annual maintenance", " upkeep ", " servicing ",
            " loss on sale", " loss on disposal", " write off", " written off", " impairment loss",
            " deferred tax expense", " income tax expense", " current tax expense", " tax expense"
        )):
            return "EXPENSE"

        # 6. Explicit Equity disambiguators (must run before 'cash' / 'asset' tokens)
        if any(k in d for k in (
            " hedge reserve", " cash flow hedge", " translation reserve", " fctr ",
            " revaluation reserve", " capital reserve", " securities premium",
            " retained earning", " share capital", " other equity", " equity "
        )):
            return "EQUITY"

        # 7. Remaining composite Balance Sheet Liability & Asset tokens (after P&L depreciation/interest/finance checks)
        if any(k in d for k in (
            " lease liabilit", " borrowing", " term loan", " bank overdraft"
        )):
            return "LIABILITY"
        if any(k in d for k in (" rou asset", " right of use asset")):
            return "ASSET"

        # 8. General padded keyword fallbacks
        liability_keywords = [" liability ", " liabilities ", " payable ", " payables ", " borrowing ", " borrowings ", " creditor ", " creditors ", " loan from ", " dues to "]
        asset_keywords = [" asset ", " assets ", " receivable ", " receivables ", " debtor ", " debtors ", " cash ", " bank balance", " prepaid ", " inventor", " equipment ", " plant ", " machinery ", " building ", " land ", " cwip ", " goodwill "]
        equity_keywords = [" general reserve"]
        income_keywords = [" sales ", " turnover "]
        expense_keywords = [" expense ", " expenses ", " salary ", " salaries ", " wages ", " purchases "]

        for kw in liability_keywords:
            if kw in d:
                return "LIABILITY"
        for kw in equity_keywords:
            if kw in d:
                return "EQUITY"
        for kw in asset_keywords:
            if kw in d:
                return "ASSET"
        for kw in income_keywords:
            if kw in d:
                return "INCOME"
        for kw in expense_keywords:
            if kw in d:
                return "EXPENSE"
        return None

    @staticmethod
    def _is_nature_compatible(source_nature: Optional[str], target_item: COAItem) -> bool:
        """Enforces Balance Sheet & P&L accounting nature gating."""
        if not source_nature or not target_item:
            return True
        tgt = target_item.account_type.value.upper()
        if source_nature in ("ASSET", "LIABILITY"):
            return tgt == source_nature
        if source_nature == "EQUITY":
            return tgt == "EQUITY"
        if source_nature == "INCOME":
            return tgt == "INCOME"
        if source_nature == "EXPENSE":
            return tgt == "EXPENSE"
        return True

    def _standardize_candidates_with_diagnostics(
        self, raw_matches: List[Dict[str, Any]], desc_norm: str
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Normalizes confidence scale, applies nature gating, deduplicates, sorts deterministically, caps to 3, and reports nature-gate rejections."""
        detected_nature = self._detect_accounting_nature(desc_norm)
        deduped: Dict[str, Dict[str, Any]] = {}
        rejected_notes: List[str] = []

        for m in (raw_matches or []):
            g_code = str(m.get("group_account_code") or "").strip()
            if not g_code:
                continue
            coa_it = self.coa.get_item(g_code)
            if not (coa_it and coa_it.is_level_0):
                continue
            if not self._is_nature_compatible(detected_nature, coa_it):
                logger.info(f"Nature gate rejected candidate '{g_code}' ({coa_it.account_type.value}) for '{desc_norm}' (detected: {detected_nature})")
                rejected_notes.append(f"{g_code} ({coa_it.account_type.value.upper()})")
                continue

            raw_conf = float(m.get("confidence", 0.0) or 0.0)
            if raw_conf > 1.0:
                raw_conf = raw_conf / 100.0
            conf = round(max(0.0, min(1.0, raw_conf)), 4)

            cand_obj = {
                "group_account_code": coa_it.account_code,
                "group_account_name": coa_it.account_name,
                "level_0_account": coa_it.level_0_account or coa_it.account_name,
                "confidence": conf,
                "reasoning": str(m.get("reasoning") or "Inferred via Gemini LLM judge.").strip(),
            }
            prev = deduped.get(coa_it.account_code)
            if prev is None or conf > prev["confidence"]:
                deduped[coa_it.account_code] = cand_obj

        ordered = sorted(
            deduped.values(),
            key=lambda c: (-float(c["confidence"]), str(c["group_account_code"]))
        )
        rejection_reason = None
        if not ordered and rejected_notes and detected_nature:
            blocked_sample = ", ".join(rejected_notes[:2])
            rejection_reason = (
                f"Nature Gate blocked cross-category AI candidates (expected {detected_nature}; "
                f"AI suggested {blocked_sample}). Auditor review required."
            )
        return ordered[:3], rejection_reason

    def _standardize_candidates(self, raw_matches: List[Dict[str, Any]], desc_norm: str) -> List[Dict[str, Any]]:
        """Normalizes confidence scale, applies nature gating, deduplicates, sorts deterministically, and caps to 3."""
        ordered, _ = self._standardize_candidates_with_diagnostics(raw_matches, desc_norm)
        return ordered

    def _call_gemini_chunk(
        self,
        chunk_items: List[Tuple[str, str, str, str]],  # (batch_id, ent_hint, code_hint, desc)
        ai_client: Any,
        coa_reference: str,
        strict_retry: bool = False,
    ) -> Tuple[Dict[str, Dict[str, Any]], Optional[str]]:
        """Executes a single deterministic-temperature Gemini mapping chunk with transient retry."""
        account_lines = []
        for bid, _ent, code, desc in chunk_items:
            detected_nature = self._detect_accounting_nature(self._normalize_desc_key(desc))
            nature_hint = f" | Expected Nature: {detected_nature}" if detected_nature else ""
            account_lines.append(f"- Item ID: {bid} | Sample Local Code: {code} | Account Description: {desc}{nature_hint}")
        accounts_list = "\n".join(account_lines)
        retry_note = (
            "\n6. STRICT COMPLETENESS: A previous pass omitted these items or selected a non-leaf rollup code. "
            "You MUST return an entry for EVERY Item ID above using ONLY leaf Level 0 codes listed in the Group Chart of Accounts "
            "(map specialized items to the closest leaf Level 0 'Other...' category if no dedicated sub-account exists)."
            if strict_retry else ""
        )

        prompt = f"""You are an elite Enterprise Financial Accounting Auditor specializing in IND AS 110 / IFRS 10 group consolidation.
Your role is to act as an expert accounting judge to standardize trial balance account descriptions to the Group Chart of Accounts.

=== GROUP CHART OF ACCOUNTS (AVAILABLE TARGETS) ===
{coa_reference}

=== ACCOUNTS TO STANDARDIZE ===
{accounts_list}

=== AUDIT INSTRUCTIONS ===
1. Examine each account's fundamental accounting nature (Asset, Liability, Equity, Income, Expense) strictly from its description and sample code. When Expected Nature is specified, strictly select candidates from that section. NEVER cross Asset <-> Liability or Income <-> Expense.
2. Select up to 3 top matching leaf Level 0 Group Account Codes from the Group Chart of Accounts above, ordered strictly by best fit descending.
3. CRITICAL REQUIREMENT: You MUST map ONLY to the leaf Level 0 accounts listed above. NEVER select higher-level rollups, sub-headers, or summary groups.
4. Confidence scoring rule: Assign an independent probabilistic fit score (0.00 to 1.00) to EACH candidate option (do NOT artificially split 1.00 across options; if Option A is an 85% fit and Option B is a plausible 78% alternative, score them 0.85 and 0.78).
5. Return ONLY a valid JSON array matching this schema (echo back the exact `item_id` or `local_code`):{retry_note}

[
  {{
    "item_id": "exact_item_id",
    "local_code": "sample_code",
    "top_matches": [
      {{
        "group_account_code": "selected_code",
        "group_account_name": "Account Name",
        "level_0_account": "Level 0 Rollup Name",
        "confidence": 0.94,
        "reasoning": "brief accounting justification"
      }}
    ]
  }}
]
"""
        last_exc: Optional[Exception] = None
        for attempt in range(3):
            try:
                gen_cfg = None
                try:
                    from google.genai import types as genai_types
                    gen_cfg = genai_types.GenerateContentConfig(
                        temperature=0.0,
                        response_mime_type="application/json",
                    )
                except Exception:
                    gen_cfg = None

                try:
                    if gen_cfg is not None:
                        response = ai_client.models.generate_content(
                            model=config.gemini_model,
                            contents=prompt,
                            config=gen_cfg,
                        )
                    else:
                        response = ai_client.models.generate_content(
                            model=config.gemini_model,
                            contents=prompt,
                        )
                except TypeError:
                    response = ai_client.models.generate_content(
                        model=config.gemini_model,
                        contents=prompt,
                    )

                if hasattr(response, "usage_metadata") and response.usage_metadata:
                    p_tok = getattr(response.usage_metadata, "prompt_token_count", 0) or 0
                    c_tok = getattr(response.usage_metadata, "candidates_token_count", 0) or 0
                    t_tok = getattr(response.usage_metadata, "total_token_count", 0) or (p_tok + c_tok)
                    with self._client_lock:
                        self.last_token_usage["prompt_tokens"] += p_tok
                        self.last_token_usage["completion_tokens"] += c_tok
                        self.last_token_usage["total_tokens"] += t_tok

                text = (response.text or "").strip()
                if not text:
                    raise ValueError("Empty response text from Gemini LLM")
                if "```" in text:
                    parts = text.split("```")
                    for p in parts:
                        p_clean = p.strip()
                        if p_clean.startswith("json"):
                            p_clean = p_clean[4:].strip()
                        if p_clean.startswith("[") or p_clean.startswith("{"):
                            text = p_clean
                            break
                if not (text.startswith("[") or text.startswith("{")):
                    s_idx = text.find("[")
                    e_idx = text.rfind("]")
                    if s_idx != -1 and e_idx != -1 and e_idx > s_idx:
                        text = text[s_idx:e_idx + 1]
                    else:
                        s_idx = text.find("{")
                        e_idx = text.rfind("}")
                        if s_idx != -1 and e_idx != -1 and e_idx > s_idx:
                            text = text[s_idx:e_idx + 1]

                items = json.loads(text)
                if isinstance(items, dict):
                    items = items.get("mappings") or items.get("accounts") or [items]

                desc_by_id = {bid: self._normalize_desc_key(desc) for bid, _, _, desc in chunk_items}
                id_by_code = {code: bid for bid, _, code, _ in chunk_items}

                parsed_out: Dict[str, Dict[str, Any]] = {}
                for item in items:
                    bid = str(item.get("item_id") or "").strip()
                    l_code = str(item.get("local_code") or item.get("local_account_code") or item.get("account_code") or "").strip()
                    target_key = bid if bid in desc_by_id else id_by_code.get(l_code)
                    if not target_key:
                        continue

                    matches = item.get("top_matches") or item.get("candidates") or item.get("matches") or []
                    if not matches and item.get("group_account_code"):
                        matches = [{
                            "group_account_code": item.get("group_account_code"),
                            "group_account_name": item.get("group_account_name", ""),
                            "level_0_account": item.get("level_0_account", ""),
                            "confidence": float(item.get("confidence", 0.90)),
                            "reasoning": item.get("reasoning", "")
                        }]

                    valid_l0_matches, rejection_reason = self._standardize_candidates_with_diagnostics(matches, desc_by_id[target_key])
                    if valid_l0_matches:
                        top = valid_l0_matches[0]
                        parsed_out[target_key] = {
                            "group_code": top["group_account_code"],
                            "confidence": float(top["confidence"]),
                            "reasoning": top.get("reasoning", "Inferred via Gemini LLM judge."),
                            "candidates": valid_l0_matches,
                            "method": "GEMINI_AI",
                            "provenance_origin": "GEMINI_AI",
                        }
                    elif rejection_reason:
                        parsed_out[target_key] = {
                            "group_code": "999999",
                            "confidence": 0.0,
                            "reasoning": rejection_reason,
                            "candidates": [],
                            "method": "UNMAPPED_EXCEPTION",
                            "provenance_origin": "UNMAPPED_EXCEPTION",
                        }
                return parsed_out, None
            except Exception as exc:
                last_exc = exc
                err_str = str(exc).lower()
                is_transient = isinstance(exc, json.JSONDecodeError) or any(
                    k in err_str
                    for k in ("429", "503", "resource_exhausted", "temporarily", "timeout", "unavailable", "empty", "expecting value")
                )
                if is_transient and attempt < 2:
                    time.sleep(0.5 * (2 ** attempt))
                    continue
                break

        return {}, f"Gemini LLM mapping batch call failed ({last_exc}). Please check your API key in Settings."

    def _call_gemini_mapping_batch(
        self,
        unmapped_rows: List[Tuple[str, str, str]],  # (entity_code, local_code, local_desc)
        client=None,
        gemini_client=None
    ) -> Dict[str, Dict[str, Any]]:
        """Deduplicates by normalized description and batches unmapped accounts into Gemini LLM-as-a-Judge calls."""
        results: Dict[str, Dict[str, Any]] = {}
        if not unmapped_rows:
            return results

        active_client = client or gemini_client
        if active_client is None and not config.validate_api_key_strict():
            err = "Active Gemini API key is missing or invalid. Please check your Gemini API key in Settings."
            with self._client_lock:
                self.last_ai_error = err
            logger.warning(err)
            for ent, code, desc in unmapped_rows:
                results[code] = {
                    "group_code": "999999",
                    "confidence": 0.0,
                    "reasoning": f"AI Mapping Offline: {err} Click 'Refresh Mapping' to retry after updating key.",
                    "candidates": [],
                    "method": "UNMAPPED_EXCEPTION",
                    "provenance_origin": "UNMAPPED_EXCEPTION",
                }
            return results

        ai_client = self._get_gemini_client(active_client)
        if ai_client is None:
            err = "Unable to initialize Google GenAI Client. Verify your Gemini API key in Settings."
            with self._client_lock:
                self.last_ai_error = err
            logger.warning(err)
            for ent, code, desc in unmapped_rows:
                results[code] = {
                    "group_code": "999999",
                    "confidence": 0.0,
                    "reasoning": f"AI Mapping Offline: {err} Click 'Refresh Mapping' to retry.",
                    "candidates": [],
                    "method": "UNMAPPED_EXCEPTION",
                    "provenance_origin": "UNMAPPED_EXCEPTION",
                }
            return results

        # Deduplicate by normalized account description so identical accounts across entities always get identical AI options
        norm_to_rows: Dict[str, List[Tuple[str, str, str]]] = {}
        unique_items: List[Tuple[str, str, str, str]] = []
        id_to_norm: Dict[str, str] = {}
        for idx, (ent, code, desc) in enumerate(unmapped_rows):
            nkey = self._normalize_desc_key(desc) or f"__code__{code.strip().lower()}"
            if nkey not in norm_to_rows:
                norm_to_rows[nkey] = []
                bid = f"U{len(unique_items) + 1}"
                unique_items.append((bid, ent, code, desc))
                id_to_norm[bid] = nkey
            norm_to_rows[nkey].append((ent, code, desc))

        coa_reference = self._format_complete_coa_candidates()
        chunk_size = 40
        norm_results: Dict[str, Dict[str, Any]] = {}

        chunks = [unique_items[start:start + chunk_size] for start in range(0, len(unique_items), chunk_size)]
        if len(chunks) <= 1:
            chunk_outcomes = [self._call_gemini_chunk(chunks[0], ai_client, coa_reference)] if chunks else []
        else:
            chunk_outcomes = [None] * len(chunks)
            with ThreadPoolExecutor(max_workers=min(5, len(chunks))) as pool:
                fut_to_idx = {
                    pool.submit(self._call_gemini_chunk, ch, ai_client, coa_reference): idx
                    for idx, ch in enumerate(chunks)
                }
                for fut in as_completed(fut_to_idx):
                    idx = fut_to_idx[fut]
                    try:
                        chunk_outcomes[idx] = fut.result()
                    except Exception as exc:
                        chunk_outcomes[idx] = ({}, f"Gemini LLM mapping batch call failed ({exc}). Please check your API key in Settings.")

        for ch_idx, chunk in enumerate(chunks):
            chunk_parsed, chunk_err = chunk_outcomes[ch_idx]
            if chunk_err:
                with self._client_lock:
                    self.last_ai_error = chunk_err
                logger.warning(chunk_err)
                for bid, _ent, _code, _desc in chunk:
                    nkey = id_to_norm[bid]
                    if nkey not in norm_results:
                        norm_results[nkey] = {
                            "group_code": "999999",
                            "confidence": 0.0,
                            "reasoning": f"AI Mapping Offline: {chunk_err} Click 'Refresh Mapping' to retry.",
                            "candidates": [],
                            "method": "UNMAPPED_EXCEPTION",
                            "provenance_origin": "UNMAPPED_EXCEPTION",
                        }
            for bid, res_obj in chunk_parsed.items():
                nkey = id_to_norm.get(bid)
                if nkey:
                    norm_results[nkey] = res_obj

        # Single focused recovery pass for any items omitted or given only non-leaf rollup codes by the LLM
        missed_items = [item for item in unique_items if id_to_norm[item[0]] not in norm_results]
        if missed_items:
            for start in range(0, len(missed_items), 15):
                retry_chunk = missed_items[start:start + 15]
                retry_parsed, retry_err = self._call_gemini_chunk(retry_chunk, ai_client, coa_reference, strict_retry=True)
                if not retry_err:
                    for bid, res_obj in retry_parsed.items():
                        nkey = id_to_norm.get(bid)
                        if nkey:
                            norm_results[nkey] = res_obj

        # Fan out identical standardized decision to every row sharing that normalized description
        for nkey, rows_for_key in norm_to_rows.items():
            resolved = norm_results.get(nkey) or {
                "group_code": "999999",
                "confidence": 0.0,
                "reasoning": "Unmapped account. Gemini LLM found no nature-compatible Level 0 candidate. Auditor review required.",
                "candidates": [],
                "method": "UNMAPPED_EXCEPTION",
                "provenance_origin": "UNMAPPED_EXCEPTION",
            }
            for ent, code, _desc in rows_for_key:
                # Copy candidates list per row so downstream mutations never alias across rows
                row_copy = {
                    **resolved,
                    "candidates": [dict(c) for c in (resolved.get("candidates") or [])],
                }
                results[code] = row_copy
                results[f"{ent}::{code}"] = row_copy

        return results

    @classmethod
    def clear_cache(cls) -> None:
        """Clears the global decision cache across all entities."""
        with cls._cache_lock:
            cls._global_decision_cache.clear()

    def _cache_scope(self) -> str:
        return self.company_id or "__default__"

    def add_user_mapping(self, entity_code: str, local_code: str, group_code: str, reasoning: str = "User approved in HITL workbench") -> None:
        """Stores user approved mapping into learning memory cache and historical rules."""
        target_item = self.coa.get_item(group_code)
        if target_item and not target_item.is_level_0:
            raise ValueError(f"Cannot map to '{group_code}' because it is a higher-level rollup header. Universal consolidation requires Level 0 leaf accounts only.")
        self.historical_mappings[(entity_code, local_code)] = group_code
        with self._cache_lock:
            self._global_decision_cache[(self._cache_scope(), "ENTITY", entity_code, local_code)] = {
                "group_code": group_code,
                "confidence": 1.0,
                "method": "USER_APPROVED_RULE",
                "provenance_origin": "MANUAL",
                "reasoning": reasoning,
                "candidates": [{
                    "group_account_code": target_item.account_code if target_item else group_code,
                    "group_account_name": target_item.account_name if target_item else group_code,
                    "level_0_account": (target_item.level_0_account or target_item.account_name) if target_item else group_code,
                    "confidence": 1.0,
                    "reasoning": reasoning,
                }],
                "is_ambiguous": False,
            }

    def standardize_all_trial_balances(
        self,
        raw_tbs: List[RawTrialBalance],
        company_id: Optional[str] = None,
        use_ai: bool = True,
        gemini_client=None,
    ) -> List[Tuple[StandardizedTrialBalance, List[MappingDecision]]]:
        """Standardizes all entity Trial Balances together with cross-entity description deduplication."""
        if company_id and not self.company_id:
            self.company_id = company_id.strip().lower()
        if not raw_tbs:
            return []

        coa_sig = self._coa_signature()
        per_tb_pending: List[Tuple[RawTrialBalance, List[Tuple[Any, ...]], Dict[int, RawTBRow]]] = []
        pooled_unmapped: List[Tuple[str, str, str]] = []
        seen_norm_descs: set = set()

        for raw_tb in raw_tbs:
            pending_rows: List[Tuple[Any, ...]] = []
            row_by_idx: Dict[int, RawTBRow] = {}

            for idx, row in enumerate(raw_tb.rows, start=1):
                row_by_idx[idx] = row
                local_code = row.account_code.strip()
                local_desc = row.account_description.strip()
                norm_desc = self._normalize_desc_key(local_desc)

                if row.amount is not None and (row.debit is None or row.credit is None or row.debit == row.credit):
                    signed_amount = row.amount
                elif row.debit is not None or row.credit is not None:
                    signed_amount = (row.debit or 0.0) - (row.credit or 0.0)
                else:
                    signed_amount = row.amount or 0.0

                # 0a. Per-entity explicit in-memory user override cache
                with self._cache_lock:
                    ent_cached = self._global_decision_cache.get((self._cache_scope(), "ENTITY", raw_tb.entity_code, local_code))
                    if not ent_cached:
                        # Legacy tuple compatibility if injected directly in tests
                        legacy = self._global_decision_cache.get((raw_tb.entity_code, local_code))
                        if isinstance(legacy, tuple) and len(legacy) >= 4:
                            ent_cached = {
                                "group_code": legacy[0],
                                "confidence": legacy[1],
                                "method": legacy[2],
                                "reasoning": legacy[3],
                                "candidates": [],
                                "is_ambiguous": False,
                            }
                if ent_cached:
                    target_item = self.coa.get_item(ent_cached["group_code"])
                    if target_item and target_item.is_level_0:
                        pending_rows.append((
                            idx, local_code, local_desc, norm_desc, signed_amount,
                            target_item, ent_cached["method"], float(ent_cached.get("confidence", 1.0)),
                            ent_cached.get("reasoning"), ent_cached.get("candidates") or [],
                            bool(ent_cached.get("is_ambiguous", False)), ent_cached.get("provenance_origin") or ent_cached["method"],
                            bool(ent_cached.get("from_prior_run", False)),
                        ))
                        continue

                # 0b. Persisted prior-run user-accepted mapping (description-guarded + changed-code fallback)
                persisted_rule = self._lookup_persisted_user_rule(raw_tb.entity_code, local_code, local_desc)
                if persisted_rule:
                    target_item = self.coa.get_item(persisted_rule["group_code"])
                    if target_item and target_item.is_level_0:
                        prior_origin = persisted_rule.get("provenance_origin") or "MANUAL"
                        pending_rows.append((
                            idx, local_code, local_desc, norm_desc, signed_amount,
                            target_item, "USER_APPROVED_RULE", 1.0,
                            "Previous run input provided by user — auto-applied at 100% confidence.",
                            [], False, prior_origin, True,
                        ))
                        continue

                # 1. Direct code match in Group COA (Level 0 leaf only)
                if local_code in self.coa.items:
                    target_item = self.coa.get_item(local_code)
                    if target_item and target_item.is_level_0:
                        pending_rows.append((
                            idx, local_code, local_desc, norm_desc, signed_amount,
                            target_item, "DIRECT_CODE_MATCH", 1.0,
                            "Local GL code directly matches Group COA code.", [], False, "DIRECT_CODE_MATCH", False,
                        ))
                        continue

                # 2. Exact normalized title match in Group COA (Level 0 leaf only)
                found = self.coa.find_by_name(local_desc)
                if found and found.is_level_0:
                    pending_rows.append((
                        idx, local_code, local_desc, norm_desc, signed_amount,
                        found, "EXACT_NAME_MATCH", 1.0,
                        f"Account description matched '{found.account_name}'.", [], False, "EXACT_NAME_MATCH", False,
                    ))
                    continue

                # 3. Deterministic COA-keyed AI contender cache (prevents contender drift across runs)
                ai_cache_key = norm_desc or f"__code__{local_code.lower()}"
                persist_key = f"{coa_sig}::{ai_cache_key}"
                with self._cache_lock:
                    desc_cached = self._global_decision_cache.get((self._cache_scope(), "DESC", coa_sig, ai_cache_key))
                if not desc_cached:
                    desc_cached = self.persistent_ai_cache.get(persist_key)
                if isinstance(desc_cached, dict) and desc_cached.get("method") == "GEMINI_AI":
                    target_item = self.coa.get_item(desc_cached.get("group_code", ""))
                    valid_cands = [
                        dict(c) for c in (desc_cached.get("candidates") or [])
                        if self.coa.get_item(c.get("group_account_code", "")) and self.coa.get_item(c.get("group_account_code", "")).is_level_0
                    ]
                    if target_item and target_item.is_level_0:
                        pending_rows.append((
                            idx, local_code, local_desc, norm_desc, signed_amount,
                            target_item, desc_cached["method"], float(desc_cached.get("confidence", 0.0)),
                            desc_cached.get("reasoning"), valid_cands,
                            bool(desc_cached.get("is_ambiguous", False)), desc_cached.get("provenance_origin") or desc_cached["method"],
                            False,
                        ))
                        continue
                    with self._cache_lock:
                        self._global_decision_cache.pop((self._cache_scope(), "DESC", coa_sig, ai_cache_key), None)
                    self.persistent_ai_cache.pop(persist_key, None)

                # 4. Route to pooled Gemini LLM batch
                pending_rows.append((
                    idx, local_code, local_desc, norm_desc, signed_amount,
                    None, "PENDING_AI", 0.0, None, [], False, "GEMINI_AI", False,
                ))
                dedup_key = norm_desc or f"__code__{raw_tb.entity_code}::{local_code}"
                if dedup_key not in seen_norm_descs:
                    seen_norm_descs.add(dedup_key)
                    pooled_unmapped.append((raw_tb.entity_code, local_code, local_desc))

            per_tb_pending.append((raw_tb, pending_rows, row_by_idx))

        # Single cross-entity deduplicated Gemini pass
        ai_by_norm: Dict[str, Dict[str, Any]] = {}
        if pooled_unmapped and use_ai:
            raw_ai = self._call_gemini_mapping_batch(pooled_unmapped, client=gemini_client)
            for ent, code, desc in pooled_unmapped:
                nkey = self._normalize_desc_key(desc) or f"__code__{ent}::{code}"
                entry = raw_ai.get(f"{ent}::{code}") or raw_ai.get(code)
                if entry:
                    ai_by_norm[nkey] = entry

        # Finalize decisions & StandardizedTrialBalances identically across all entities
        threshold = config.ai_confidence_threshold
        outputs: List[Tuple[StandardizedTrialBalance, List[MappingDecision]]] = []
        for raw_tb, pending_rows, row_by_idx in per_tb_pending:
            standardized_rows: List[StandardizedRow] = []
            decisions: List[MappingDecision] = []

            for item in pending_rows:
                (
                    idx, local_code, local_desc, norm_desc, signed_amount,
                    target_item, method, confidence, reasoning, candidates, is_ambiguous, prov_origin, from_prior_run,
                ) = item

                if target_item is None and method == "PENDING_AI":
                    nkey = norm_desc or f"__code__{raw_tb.entity_code}::{local_code}"
                    ai_entry = ai_by_norm.get(nkey)
                    if isinstance(ai_entry, dict):
                        ai_code = ai_entry.get("group_code")
                        ai_conf = float(ai_entry.get("confidence", 0.0))
                        ai_reas = ai_entry.get("reasoning", "")
                        raw_cands = ai_entry.get("candidates", [])
                        candidates = [
                            dict(c) for c in raw_cands
                            if self.coa.get_item(c.get("group_account_code", "")) and self.coa.get_item(c.get("group_account_code", "")).is_level_0
                        ]
                        ai_method = ai_entry.get("method", "GEMINI_AI")
                        prov_origin = ai_entry.get("provenance_origin", ai_method)
                        if ai_code and self.coa.get_item(ai_code) and self.coa.get_item(ai_code).is_level_0:
                            target_item = self.coa.get_item(ai_code)
                            method = ai_method
                            confidence = ai_conf
                            reasoning = ai_reas
                        elif candidates:
                            top_cand = candidates[0]
                            target_item = self.coa.get_item(top_cand["group_account_code"])
                            method = ai_method
                            confidence = float(top_cand.get("confidence", 0.90))
                            reasoning = top_cand.get("reasoning", "Inferred via Gemini LLM judge.")
                        elif ai_reas:
                            reasoning = ai_reas
                elif target_item is not None and not candidates:
                    candidates = [{
                        "group_account_code": target_item.account_code,
                        "group_account_name": target_item.account_name,
                        "level_0_account": target_item.level_0_account or target_item.account_name,
                        "confidence": confidence,
                        "reasoning": reasoning or f"Matched via {method}",
                    }]

                if target_item is None:
                    target_code = "999999"
                    target_desc = f"Unmapped: {local_desc}"
                    l0_code = None
                    l0_name = None
                    method = "UNMAPPED_EXCEPTION"
                    prov_origin = "UNMAPPED_EXCEPTION"
                    confidence = 0.0
                    reasoning = reasoning or "No candidate match found; flagged for user resolution."
                    needs_rev = True
                    is_ambiguous = False
                else:
                    target_code = target_item.account_code
                    target_desc = target_item.account_name
                    l0_code = target_item.account_code
                    l0_name = target_item.level_0_account or target_item.account_name

                    if method == "GEMINI_AI" and candidates:
                        is_ambiguous = False
                        high_conf_candidates = [c for c in candidates if float(c.get("confidence", 0.0)) >= threshold]
                        if len(high_conf_candidates) >= 2:
                            c1 = float(candidates[0].get("confidence", 0.0))
                            c2 = float(candidates[1].get("confidence", 0.0))
                            if (c1 - c2) <= 0.08:
                                is_ambiguous = True
                        elif len(candidates) >= 2:
                            c1 = float(candidates[0].get("confidence", 0.0))
                            c2 = float(candidates[1].get("confidence", 0.0))
                            if c1 >= threshold and (c1 - c2) <= 0.08 and c2 >= (threshold - 0.05):
                                is_ambiguous = True

                        if is_ambiguous:
                            needs_rev = True
                            reasoning = f"Ambiguous Candidate Match: {len(candidates)} probable options near threshold ({int(threshold*100)}%). Auditor review required."
                        elif confidence < threshold:
                            needs_rev = True
                            reasoning = f"Confidence ({int(confidence*100)}%) is below required threshold ({int(threshold*100)}%)."
                        else:
                            needs_rev = False
                    elif method in ("DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "HISTORICAL_RULE", "USER_APPROVED_RULE", "ACCOUNTING_SYNONYM"):
                        needs_rev = False
                    else:
                        needs_rev = True

                    # Cache AI decision by COA signature + normalized description (preserving full candidates & ambiguity)
                    if method == "GEMINI_AI" and target_item.is_level_0:
                        ai_cache_key = norm_desc or f"__code__{local_code.lower()}"
                        persist_key = f"{coa_sig}::{ai_cache_key}"
                        cached_payload = {
                            "group_code": target_code,
                            "confidence": confidence,
                            "method": method,
                            "provenance_origin": prov_origin,
                            "reasoning": reasoning,
                            "candidates": [dict(c) for c in candidates],
                            "is_ambiguous": is_ambiguous,
                        }
                        with self._cache_lock:
                            self._global_decision_cache[(self._cache_scope(), "DESC", coa_sig, ai_cache_key)] = cached_payload
                        if self.persistent_ai_cache.get(persist_key) != cached_payload:
                            self.persistent_ai_cache[persist_key] = cached_payload
                            self.ai_cache_dirty = True

                decisions.append(MappingDecision(
                    local_code=local_code,
                    local_description=local_desc,
                    group_code=target_code,
                    group_description=target_desc,
                    method=method,
                    provenance_origin=prov_origin,
                    confidence=confidence,
                    reasoning=reasoning,
                    needs_review=needs_rev,
                    entity_code=raw_tb.entity_code,
                    currency=raw_tb.currency,
                    amount=round(signed_amount, 2),
                    level_0_code=l0_code,
                    level_0_name=l0_name,
                    candidates=candidates,
                    is_ambiguous=is_ambiguous,
                    from_prior_run=from_prior_run,
                ))

                src_row = row_by_idx.get(idx)
                standardized_rows.append(StandardizedRow(
                    account_code=target_code,
                    account_description=target_desc,
                    amount=round(signed_amount, 2),
                    local_account_code=local_code,
                    local_description=local_desc,
                    entity_code=raw_tb.entity_code,
                    currency=raw_tb.currency,
                    source_row_index=idx,
                    ic_flag=(getattr(src_row, "ic_flag", "N") or "N") if src_row else "N",
                    ic_counterparty=getattr(src_row, "ic_counterparty", None) if src_row else None,
                    ic_counterparty_code=getattr(src_row, "ic_counterparty_code", None) if src_row else None,
                ))

            outputs.append((
                StandardizedTrialBalance(
                    entity_code=raw_tb.entity_code,
                    period=raw_tb.period,
                    currency=raw_tb.currency,
                    rows=standardized_rows,
                ),
                decisions,
            ))

        return outputs

    def standardize_trial_balance(
        self,
        raw_tb: RawTrialBalance,
        use_ai: bool = True,
        gemini_client=None
    ) -> Tuple[StandardizedTrialBalance, List[MappingDecision]]:
        """Standardizes a single raw entity TB via the unified deduplicated pipeline."""
        return self.standardize_all_trial_balances([raw_tb], use_ai=use_ai, gemini_client=gemini_client)[0]
