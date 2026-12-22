"""Core calculation engine and AI/deterministic matching for Step 5: Goodwill Schedule."""

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.config import config
from fs_conso.models.goodwill import (
    GoodwillAdjustmentItem,
    GoodwillEntityData,
    GoodwillSchedule,
    TargetMappingEntry,
)

logger = logging.getLogger(__name__)


class GoodwillEngine:
    """Computes Share Capital rollups, dynamic adjustments, investment matching,

    and Goodwill vs Capital Reserve per entity under Ind AS 103 / IFRS 3.
    """

    @classmethod
    def _sum_l0_from_state(
        cls,
        entity_code: str,
        l0_code: str,
        state: Any,
        signed_credit_positive: bool = False,
    ) -> Tuple[float, str]:
        """Sums TB rows mapped to `l0_code` for `entity_code`.

        When `signed_credit_positive` is True, negates TB debit-credit convention (`-amt`)
        so credit profits increase Net Assets (+) and debit accumulated losses reduce Net Assets (-).
        """
        if not l0_code:
            return 0.0, ""

        norm_ent = (entity_code or "").strip().upper()
        norm_l0 = str(l0_code).strip()
        l0_name = norm_l0

        if state and getattr(state, "mapping_decisions", None):
            for d in state.mapping_decisions:
                grp = str(getattr(d, "group_code", "")).strip()
                if grp == norm_l0:
                    l0_name = getattr(d, "level_0_name", None) or getattr(d, "group_description", None) or norm_l0
                    break

        total_amount = 0.0
        found_in_translated = False

        if state and getattr(state, "translated_tbs", None):
            for tb in state.translated_tbs:
                if (getattr(tb, "entity_code", "") or "").strip().upper() == norm_ent:
                    for row in getattr(tb, "rows", []):
                        if getattr(row, "is_fctr_plug", False):
                            continue
                        acc = str(getattr(row, "account_code", "")).strip()
                        if acc == norm_l0:
                            amt = float(getattr(row, "translated_amount", 0.0) or 0.0)
                            total_amount += (-amt if signed_credit_positive else abs(amt))
                            found_in_translated = True

        if not found_in_translated and state and getattr(state, "mapping_decisions", None):
            for d in state.mapping_decisions:
                d_ent = (getattr(d, "entity_code", "") or "").strip().upper()
                grp = str(getattr(d, "group_code", "")).strip()
                if (not d_ent or d_ent == norm_ent) and grp == norm_l0:
                    amt = float(getattr(d, "amount", 0.0) or 0.0)
                    total_amount += (-amt if signed_credit_positive else abs(amt))

        return round(total_amount, 2), l0_name

    @classmethod
    def calculate_share_capital_from_l0(
        cls,
        entity_code: str,
        l0_code: str,
        state: Any,
        reporting_currency: str = "INR"
    ) -> Tuple[float, str]:
        """Calculates Share Capital mapped to `l0_code` for `entity_code`."""
        return cls._sum_l0_from_state(entity_code, l0_code, state, signed_credit_positive=False)

    @classmethod
    def calculate_retained_earnings_from_l0(
        cls,
        entity_code: str,
        l0_code: str,
        state: Any,
        reporting_currency: str = "INR"
    ) -> Tuple[float, str]:
        """Calculates Retained Earnings & Additions mapped to `l0_code` using credit-positive sign."""
        return cls._sum_l0_from_state(entity_code, l0_code, state, signed_credit_positive=True)

    @classmethod
    def _extract_parent_tb_rows(cls, parent_code: str, state: Any) -> List[Any]:
        """Extracts raw or translated TB rows for the parent entity."""
        norm_parent = (parent_code or "Company_P").strip().upper()
        parent_slug = norm_parent.replace("_", "").replace("-", "")
        tbs = getattr(state, "translated_tbs", None) or getattr(state, "raw_tbs", None) or []
        for tb in tbs:
            ent = (getattr(tb, "entity_code", "") or "").strip().upper()
            if ent == norm_parent or ent.replace("_", "").replace("-", "") == parent_slug:
                return list(getattr(tb, "rows", []) or [])
        if tbs:
            return list(getattr(tbs[0], "rows", []) or [])
        return []

    @classmethod
    def _extract_parent_row_meta(cls, idx: int, r: Any) -> Dict[str, Any]:
        """Normalizes a parent TB row into comparable code, description, and amount fields."""
        code = str(getattr(r, "account_code", "") or getattr(r, "local_account_code", "")).strip()
        local_code = str(getattr(r, "local_account_code", "") or "").strip()
        group_desc = str(getattr(r, "account_description", "") or getattr(r, "account_name", "")).strip()
        local_desc = str(getattr(r, "local_description", "") or "").strip()
        display_name = local_desc or group_desc or code
        amt = abs(float(getattr(r, "translated_amount", None) or getattr(r, "source_amount", None) or getattr(r, "amount", 0.0) or 0.0))
        return {
            "row_key": f"{idx}::{code}::{local_code}",
            "code": code,
            "local_code": local_code or None,
            "group_desc": group_desc,
            "local_desc": local_desc,
            "display_name": display_name,
            "amount": amt,
        }

    @classmethod
    def extract_memory_from_schedule(
        cls,
        schedule: GoodwillSchedule,
        existing_memory: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Extracts Step 5 dropdowns and Consolidated TB Target mappings (never manual amounts)."""
        from fs_conso.models.company import normalize_mapping_description
        mem: Dict[str, Any] = dict(existing_memory or {})
        tm_mem: Dict[str, Any] = dict(mem.get("target_mappings") or {})
        ent_mem: Dict[str, Any] = dict(mem.get("entities") or {})

        for concept, entry in (getattr(schedule, "target_mappings", None) or {}).items():
            if not entry:
                continue
            if getattr(entry, "user_overridden", False) or getattr(entry, "approved", False):
                tm_mem[concept] = {
                    "code": str(entry.code or "").strip(),
                    "name": str(entry.name or "").strip(),
                    "classification": str(entry.classification or "Equity"),
                    "statement_type": str(entry.statement_type or "BS"),
                    "is_custom_new_line": bool(entry.is_custom_new_line),
                    "resolution_method": str(entry.resolution_method or "DETERMINISTIC"),
                    "confidence": float(entry.confidence or 1.0),
                    "reasoning": str(entry.reasoning or ""),
                    "approved": bool(entry.approved),
                    "user_overridden": bool(entry.user_overridden),
                }

        for ent_code, ed in (getattr(schedule, "data_by_entity", None) or {}).items():
            if not ed:
                continue
            k = (ent_code or "").strip().upper()
            prev_e = dict(ent_mem.get(k) or {})
            prev_e["entity_code"] = ent_code
            prev_e["entity_name"] = ed.entity_name or prev_e.get("entity_name") or ent_code
            if ed.share_capital_l0_code:
                prev_e["share_capital_l0_code"] = str(ed.share_capital_l0_code).strip()
                prev_e["share_capital_l0_name"] = str(ed.share_capital_l0_name or ed.share_capital_l0_code).strip()
            if ed.retained_earnings_l0_code:
                prev_e["retained_earnings_l0_code"] = str(ed.retained_earnings_l0_code).strip()
                prev_e["retained_earnings_l0_name"] = str(ed.retained_earnings_l0_name or ed.retained_earnings_l0_code).strip()
            if not ed.is_parent and ed.investment_account_code:
                inv_desc = (ed.investment_local_description or ed.investment_account_name or "").strip()
                prev_e["investment_account_code"] = str(ed.investment_account_code).strip()
                prev_e["investment_local_code"] = str(ed.investment_local_code or "").strip() or None
                prev_e["investment_local_description"] = inv_desc or None
                prev_e["investment_account_name"] = str(ed.investment_account_name or inv_desc).strip() or None
                prev_e["investment_norm_desc"] = normalize_mapping_description(inv_desc)
            ent_mem[k] = prev_e

        mem["target_mappings"] = tm_mem
        mem["entities"] = ent_mem
        return mem

    @classmethod
    def _resolve_l0_from_memory(
        cls,
        saved_code: Optional[str],
        saved_name: Optional[str],
        coa: Any,
    ) -> Optional[Tuple[str, str]]:
        """Resolves a saved L0 code against the active Group COA by code or normalized description."""
        from fs_conso.models.company import normalize_mapping_description
        s_code = (saved_code or "").strip()
        s_name = (saved_name or "").strip()
        if coa and getattr(coa, "items", None):
            if s_code:
                it = coa.get_item(s_code)
                if it and it.is_level_0:
                    return it.account_code, (it.level_0_account or it.account_name)
            if s_name:
                target_norm = normalize_mapping_description(s_name)
                for it in coa.get_level_0_items():
                    lbl = it.level_0_account or it.account_name
                    if normalize_mapping_description(lbl) == target_norm or normalize_mapping_description(it.account_name) == target_norm:
                        return it.account_code, lbl
            return None
        if s_code:
            return s_code, (s_name or s_code)
        return None

    @classmethod
    def _match_investment_from_memory(
        cls,
        parent_code: str,
        sub_code: str,
        sub_name: str,
        mem_ent: Dict[str, Any],
        state: Any,
    ) -> Optional[Tuple[Optional[str], Optional[str], Optional[str], Optional[str], float, float, str, bool]]:
        """Matches a subsidiary investment row in Parent TB from prior-run dropdown memory."""
        from fs_conso.models.company import normalize_mapping_description
        s_local_code = str(mem_ent.get("investment_local_code") or "").strip()
        s_code = str(mem_ent.get("investment_account_code") or "").strip()
        s_desc = str(mem_ent.get("investment_local_description") or mem_ent.get("investment_account_name") or "").strip()
        s_norm = (mem_ent.get("investment_norm_desc") or normalize_mapping_description(s_desc)).strip()
        if not (s_local_code or s_code or s_norm):
            return None

        parent_rows = cls._extract_parent_tb_rows(parent_code, state)
        if not parent_rows:
            return None

        metas = [cls._extract_parent_row_meta(idx, r) for idx, r in enumerate(parent_rows)]

        # 1. Exact local GL code (or Group code when no local code) + normalized description match
        for m in metas:
            if s_local_code:
                code_match = bool(m["local_code"] and m["local_code"].lower() == s_local_code.lower())
            else:
                code_match = bool(s_code and m["code"].lower() == s_code.lower())
            if not code_match:
                continue
            n_loc = normalize_mapping_description(m["local_desc"])
            n_grp = normalize_mapping_description(m["group_desc"])
            if not s_norm or n_loc == s_norm or n_grp == s_norm:
                return m["row_key"], m["code"], m["local_code"], m["display_name"], m["amount"], 1.0, "PRIOR_RUN_EXACT", False

        # 2. GL code changed -> exact normalized description match across non-cash rows
        if s_norm:
            desc_hits = []
            for m in metas:
                combined_lower = f"{m['local_desc']} {m['group_desc']}".lower()
                if any(k in combined_lower for k in ("cash", "bank balance", "current account", "fixed deposit")):
                    continue
                n_loc = normalize_mapping_description(m["local_desc"])
                n_grp = normalize_mapping_description(m["group_desc"])
                if n_loc == s_norm or n_grp == s_norm:
                    desc_hits.append(m)
            if len(desc_hits) == 1:
                m = desc_hits[0]
                return m["row_key"], m["code"], m["local_code"], m["display_name"], m["amount"], 1.0, "PRIOR_RUN_DESC", False

        # 3. AI Agent fallback when both GL code and description changed
        non_cash = [
            m for m in metas
            if not (any(k in f"{m['local_desc']} {m['group_desc']}".lower() for k in ("cash", "bank balance", "current account", "fixed deposit")) or m["code"].startswith(("A1204", "1204")))
        ]
        # Prefer asset/investment rows or description-token overlap
        s_tokens = {t for t in s_norm.split() if len(t) > 2}
        scored_cands = []
        for m in non_cash:
            combo = f"{m['local_desc']} {m['group_desc']}".lower()
            overlap = sum(1 for t in s_tokens if t in combo)
            is_inv = any(k in combo for k in ("investment", "shares in", "equity in", "subsidiar")) or m["code"].startswith(("A1105", "1105", "INV"))
            if overlap > 0 or is_inv:
                scored_cands.append((overlap + (2 if is_inv else 0), m))
        scored_cands.sort(key=lambda x: x[0], reverse=True)
        cand_pool = [x[1] for x in scored_cands[:12]]

        if config.validate_api_key_strict() and cand_pool:
            try:
                from google import genai
                client = genai.Client(api_key=config.gemini_api_key)
                cand_json = json.dumps([
                    {"row_key": c["row_key"], "code": c["code"], "local_code": c["local_code"], "desc": c["display_name"], "amount": c["amount"]}
                    for c in cand_pool
                ])
                prompt = f"""You are an expert consolidation accountant.
Target subsidiary: {sub_name} (Code: {sub_code}).
In the prior consolidation run, the auditor mapped this subsidiary's investment to:
- Prior Local GL Code: {s_local_code or s_code}
- Prior Description: {s_desc}

Current Parent company candidate TB rows:
{cand_json}

Identify the matching investment row in the current Parent TB (accounting for renamed codes or reworded descriptions).
Return JSON:
{{"row_key": "...", "code": "...", "confidence": 0.0 to 1.0, "reasoning": "..."}}
"""
                resp = client.models.generate_content(model=config.gemini_model, contents=prompt)
                text = resp.text or ""
                m_re = re.search(r"\{.*\}", text, re.DOTALL)
                if m_re:
                    parsed = json.loads(m_re.group(0))
                    p_rk = parsed.get("row_key")
                    p_code = parsed.get("code")
                    conf = float(parsed.get("confidence", 0.0))
                    matched = next((c for c in cand_pool if c["row_key"] == p_rk), None) or next((c for c in cand_pool if c["code"] == p_code), None)
                    if matched:
                        if conf >= config.ai_confidence_threshold:
                            return matched["row_key"], matched["code"], matched["local_code"], matched["display_name"], matched["amount"], conf, "AI_INFERRED", False
                        return matched["row_key"], matched["code"], matched["local_code"], matched["display_name"], matched["amount"], conf, "HITL", True
            except Exception as exc:
                logger.warning(f"LLM prior-run investment matching failed: {exc}")

        return None

    @classmethod
    def _search_investment_row(
        cls,
        parent_code: str,
        sub_code: str,
        sub_name: str,
        state: Any,
        reporting_currency: str = "INR"
    ) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], float, float, str, bool]:
        """Searches parent entity trial balance for the exact investment row in the given subsidiary.

        Matches against both Group L0 and local GL code/description so duplicate L0 codes resolve cleanly.
        Returns: (row_key, account_code, local_code, display_name, amount, confidence, match_method, needs_hitl)
        """
        norm_parent = (parent_code or "Company_P").strip().upper()
        norm_sub_code = (sub_code or "").strip().lower()
        norm_sub_name = (sub_name or "").strip().lower()

        # Extract parent TB rows (slug and case-insensitive matching with fallback to first entity)
        parent_rows = []
        tbs = getattr(state, "translated_tbs", None) or getattr(state, "raw_tbs", None) or []
        for tb in tbs:
            ent = (getattr(tb, "entity_code", "") or "").strip().upper()
            if ent == norm_parent or ent.replace("_", "").replace("-", "") == norm_parent.replace("_", "").replace("-", ""):
                parent_rows = getattr(tb, "rows", [])
                break
        if not parent_rows and tbs:
            parent_rows = getattr(tbs[0], "rows", [])

        if not parent_rows:
            return None, None, None, None, 0.0, 0.0, "HITL", True

        # 1. Deterministic Search (evaluating both Group L0 and Local GL descriptions/codes)
        candidates = []
        for idx, r in enumerate(parent_rows):
            code = str(getattr(r, "account_code", "") or getattr(r, "local_account_code", "")).strip()
            local_code = str(getattr(r, "local_account_code", "") or "").strip()
            group_desc = str(getattr(r, "account_description", "") or getattr(r, "account_name", "")).strip()
            local_desc = str(getattr(r, "local_description", "") or "").strip()
            display_name = local_desc or group_desc or code
            combined_desc_lower = f"{local_desc} {group_desc}".strip().lower()
            combined_codes_lower = f"{local_code} {code}".strip().lower()
            amt = abs(float(getattr(r, "translated_amount", None) or getattr(r, "source_amount", None) or getattr(r, "amount", 0.0) or 0.0))

            is_cash_or_bank = any(k in combined_desc_lower for k in ["cash", "bank balance", "current account", "fixed deposit"]) or code.startswith(("A1204", "1204"))
            if is_cash_or_bank:
                continue

            is_investment_desc = any(k in combined_desc_lower for k in ["investment", "shares in", "equity in", "subsidiar"])
            code_prefix_match = code.startswith(("A1105", "1105", "INV"))

            sub_code_match = bool(
                norm_sub_code
                and (
                    re.search(rf"\b{re.escape(norm_sub_code)}\b", combined_desc_lower)
                    or (len(norm_sub_code) >= 2 and norm_sub_code in combined_codes_lower)
                    or norm_sub_code == code.lower()
                    or (local_code and norm_sub_code == local_code.lower())
                )
            )
            sub_name_match = bool(
                norm_sub_name
                and any(
                    re.search(rf"\b{re.escape(part)}\b", combined_desc_lower)
                    for part in norm_sub_name.split()
                    if len(part) > 2
                )
            )

            score = 0.0
            if (is_investment_desc or code_prefix_match) and (sub_code_match or sub_name_match):
                score = 1.0
            elif is_investment_desc and (sub_code_match or sub_name_match):
                score = 0.95
            elif (sub_code_match or sub_name_match):
                score = 0.75
            elif is_investment_desc:
                score = 0.50

            if score > 0.4:
                row_key = f"{idx}::{code}::{local_code}"
                candidates.append((row_key, code, local_code or None, display_name, amt, score))

        # Sort candidates descending by score
        candidates.sort(key=lambda x: x[5], reverse=True)

        if candidates and candidates[0][5] >= 0.85:
            top = candidates[0]
            return top[0], top[1], top[2], top[3], top[4], top[5], "DETERMINISTIC", False

        # 2. Gemini LLM Matching Fallback
        if config.validate_api_key_strict() and candidates:
            try:
                from google import genai
                client = genai.Client(api_key=config.gemini_api_key)
                cand_json = json.dumps([
                    {"row_key": c[0], "code": c[1], "local_code": c[2], "desc": c[3], "amount": c[4]}
                    for c in candidates[:12]
                ])
                prompt = f"""You are an expert consolidation accountant.
Target subsidiary: {sub_name} (Code: {sub_code}).
Parent company candidate investment accounts:
{cand_json}

Identify the exact parent company account row representing the investment/shares in this subsidiary.
Return JSON:
{{"row_key": "...", "code": "...", "desc": "...", "confidence": 0.0 to 1.0, "reasoning": "..."}}
"""
                resp = client.models.generate_content(
                    model=config.gemini_model,
                    contents=prompt
                )
                text = resp.text or ""
                m = re.search(r"\{.*\}", text, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    p_row_key = parsed.get("row_key")
                    p_code = parsed.get("code")
                    conf = float(parsed.get("confidence", 0.0))
                    matched_cand = (
                        next((c for c in candidates if c[0] == p_row_key), None)
                        or next((c for c in candidates if c[1] == p_code), None)
                    )
                    if matched_cand and conf >= config.ai_confidence_threshold:
                        return matched_cand[0], matched_cand[1], matched_cand[2], matched_cand[3], matched_cand[4], conf, "AI_INFERRED", False
            except Exception as exc:
                logger.warning(f"LLM investment matching failed: {exc}")

        # 3. Route to HITL
        best_cand = candidates[0] if candidates else (None, None, None, None, 0.0, 0.0)
        return best_cand[0], best_cand[1], best_cand[2], best_cand[3], best_cand[4], best_cand[5] if candidates else 0.0, "HITL", True

    @classmethod
    def search_investment_account(
        cls,
        parent_code: str,
        sub_code: str,
        sub_name: str,
        state: Any,
        reporting_currency: str = "INR"
    ) -> Tuple[Optional[str], Optional[str], float, float, str, bool]:
        """Searches parent entity trial balance for the investment account in the given subsidiary."""
        _rk, code, _lc, name, amt, conf, method, hitl = cls._search_investment_row(
            parent_code=parent_code,
            sub_code=sub_code,
            sub_name=sub_name,
            state=state,
            reporting_currency=reporting_currency,
        )
        return code, name, amt, conf, method, hitl

    @classmethod
    def sync_coa_targets(
        cls,
        schedule: GoodwillSchedule,
        coa: Any,
        step5_memory: Optional[Dict[str, Any]] = None,
    ) -> GoodwillSchedule:
        """Resolves and syncs Group COA target accounts & HITL review metadata onto GoodwillSchedule."""
        if not (schedule and coa and getattr(coa, "items", None)):
            return schedule
        try:
            from fs_conso.core.coa_resolver import COATargetResolver
            from fs_conso.models.company import normalize_mapping_description
            t_bundle = COATargetResolver.resolve_consolidation_targets(coa, use_ai=True)
            threshold = float(getattr(config, "ai_confidence_threshold", 0.85) or 0.85)
            tm = dict(getattr(schedule, "target_mappings", None) or {})
            if step5_memory is None and getattr(schedule, "company_id", None):
                try:
                    from fs_conso.core.company_manager import company_manager
                    _prof_mem = company_manager.get_company(schedule.company_id)
                    if _prof_mem and getattr(_prof_mem, "step5_mapping_memory", None):
                        step5_memory = dict(_prof_mem.step5_mapping_memory or {})
                except Exception:
                    step5_memory = {}
            mem_tm = dict((step5_memory or {}).get("target_mappings") or {})

            concept_attr_map = {
                "goodwill": ("goodwill_l0_code", "goodwill_l0_name", "goodwill_l0_is_synthetic", "goodwill_resolution_method", t_bundle.goodwill),
                "capital_reserve": ("capital_reserve_l0_code", "capital_reserve_l0_name", "capital_reserve_l0_is_synthetic", "capital_reserve_resolution_method", t_bundle.capital_reserve),
                "retained_earnings": ("retained_earnings_l0_code", "retained_earnings_l0_name", "retained_earnings_l0_is_synthetic", "retained_earnings_resolution_method", t_bundle.retained_earnings),
                "nci_equity": ("nci_equity_l0_code", "nci_equity_l0_name", "nci_equity_l0_is_synthetic", "nci_equity_resolution_method", t_bundle.nci_equity),
                "fctr": ("fctr_l0_code", "fctr_l0_name", "fctr_l0_is_synthetic", "fctr_resolution_method", t_bundle.fctr),
                "adjustment": ("adjustment_l0_code", "adjustment_l0_name", "adjustment_l0_is_synthetic", "adjustment_resolution_method", getattr(t_bundle, "adjustment", None)),
            }

            for concept, (c_attr, n_attr, s_attr, m_attr, tgt) in concept_attr_map.items():
                if tgt is None:
                    continue
                existing = tm.get(concept)
                if existing and existing.user_overridden:
                    existing.needs_review = (not existing.approved) and (
                        existing.is_custom_new_line or float(existing.confidence or 0.0) < threshold
                    )
                    setattr(schedule, c_attr, existing.code)
                    setattr(schedule, n_attr, existing.name)
                    setattr(schedule, s_attr, existing.is_custom_new_line)
                    setattr(schedule, m_attr, existing.resolution_method)
                    tm[concept] = existing
                elif concept in mem_tm and isinstance(mem_tm[concept], dict):
                    saved = mem_tm[concept]
                    s_code = str(saved.get("code") or "").strip()
                    s_name = str(saved.get("name") or s_code).strip()
                    s_custom = bool(saved.get("is_custom_new_line", False))
                    restored_entry: Optional[TargetMappingEntry] = None
                    if s_custom and s_code and not coa.get_item(s_code):
                        restored_entry = TargetMappingEntry(
                            code=s_code,
                            name=s_name,
                            classification=str(saved.get("classification") or tgt.classification),
                            statement_type=str(saved.get("statement_type") or tgt.statement_type),
                            is_custom_new_line=True,
                            resolution_method=str(saved.get("resolution_method") or "SYNTHETIC"),
                            confidence=1.0,
                            reasoning="Previous run input provided by user — auto-applied.",
                            candidates=list(tgt.candidates or []),
                            needs_review=False,
                            approved=bool(saved.get("approved", True)),
                            user_overridden=True,
                            from_prior_run=True,
                        )
                    elif s_code:
                        it = coa.get_item(s_code)
                        if it and it.is_level_0:
                            restored_entry = TargetMappingEntry(
                                code=it.account_code,
                                name=(it.level_0_account or it.account_name),
                                classification=(it.account_type.value if hasattr(it.account_type, "value") else tgt.classification),
                                statement_type=getattr(it, "fs_statement", None) or tgt.statement_type,
                                is_custom_new_line=False,
                                resolution_method=str(saved.get("resolution_method") or "DETERMINISTIC"),
                                confidence=1.0,
                                reasoning="Previous run input provided by user — auto-applied.",
                                candidates=list(tgt.candidates or []),
                                needs_review=False,
                                approved=True,
                                user_overridden=True,
                                from_prior_run=True,
                            )
                        elif s_name:
                            # Code changed in COA -> exact normalized description fallback
                            s_norm = normalize_mapping_description(s_name)
                            matched_it = next(
                                (
                                    cand_it for cand_it in coa.get_level_0_items()
                                    if normalize_mapping_description(cand_it.level_0_account or cand_it.account_name) == s_norm
                                    or normalize_mapping_description(cand_it.account_name) == s_norm
                                ),
                                None,
                            )
                            if matched_it:
                                restored_entry = TargetMappingEntry(
                                    code=matched_it.account_code,
                                    name=(matched_it.level_0_account or matched_it.account_name),
                                    classification=(matched_it.account_type.value if hasattr(matched_it.account_type, "value") else tgt.classification),
                                    statement_type=getattr(matched_it, "fs_statement", None) or tgt.statement_type,
                                    is_custom_new_line=False,
                                    resolution_method="DETERMINISTIC",
                                    confidence=1.0,
                                    reasoning="Previous run input matched by description — auto-applied.",
                                    candidates=list(tgt.candidates or []),
                                    needs_review=False,
                                    approved=True,
                                    user_overridden=True,
                                    from_prior_run=True,
                                )
                    if restored_entry is not None:
                        tm[concept] = restored_entry
                        setattr(schedule, c_attr, restored_entry.code)
                        setattr(schedule, n_attr, restored_entry.name)
                        setattr(schedule, s_attr, restored_entry.is_custom_new_line)
                        setattr(schedule, m_attr, restored_entry.resolution_method)
                        continue
                    # Fall through to default target resolution if saved code/name vanished
                    is_app = bool(existing.approved) if existing else bool(tgt.approved)
                    needs_rev = (not is_app) and (tgt.is_synthetic or float(tgt.confidence or 0.0) < threshold)
                    entry = TargetMappingEntry(
                        code=tgt.code,
                        name=tgt.name,
                        classification=tgt.classification,
                        statement_type=tgt.statement_type,
                        is_custom_new_line=bool(tgt.is_synthetic),
                        resolution_method=tgt.resolution_method,
                        confidence=float(tgt.confidence or 0.0),
                        reasoning=tgt.reasoning or "",
                        candidates=list(tgt.candidates or []),
                        needs_review=needs_rev,
                        approved=is_app,
                        user_overridden=False,
                    )
                    tm[concept] = entry
                    setattr(schedule, c_attr, entry.code)
                    setattr(schedule, n_attr, entry.name)
                    setattr(schedule, s_attr, entry.is_custom_new_line)
                    setattr(schedule, m_attr, entry.resolution_method)
                else:
                    is_app = bool(existing.approved) if existing else bool(tgt.approved)
                    needs_rev = (not is_app) and (tgt.is_synthetic or float(tgt.confidence or 0.0) < threshold)
                    entry = TargetMappingEntry(
                        code=tgt.code,
                        name=tgt.name,
                        classification=tgt.classification,
                        statement_type=tgt.statement_type,
                        is_custom_new_line=bool(tgt.is_synthetic),
                        resolution_method=tgt.resolution_method,
                        confidence=float(tgt.confidence or 0.0),
                        reasoning=tgt.reasoning or "",
                        candidates=list(tgt.candidates or []),
                        needs_review=needs_rev,
                        approved=is_app,
                        user_overridden=False,
                    )
                    tm[concept] = entry
                    setattr(schedule, c_attr, entry.code)
                    setattr(schedule, n_attr, entry.name)
                    setattr(schedule, s_attr, entry.is_custom_new_line)
                    setattr(schedule, m_attr, entry.resolution_method)

            schedule.target_mappings = tm
            re_entry = tm.get("retained_earnings")
            if re_entry:
                for ed in (schedule.data_by_entity or {}).values():
                    cur_re = (getattr(ed, "retained_earnings_l0_code", None) or "").strip()
                    if not cur_re or (cur_re == "E210102" and not coa.get_item(cur_re)):
                        ed.retained_earnings_l0_code = re_entry.code
                        ed.retained_earnings_l0_name = re_entry.name
                    elif not getattr(ed, "retained_earnings_l0_name", None):
                        it_re = coa.get_item(cur_re)
                        if it_re:
                            ed.retained_earnings_l0_name = it_re.level_0_account or it_re.account_name
            adj_entry = tm.get("adjustment")
            if adj_entry:
                for adj in (schedule.adjustments or []):
                    cur_adj = (getattr(adj, "target_l0_code", None) or "").strip()
                    if not cur_adj or (cur_adj in ("A119902", "A110999", "SYN_ADJ_01") and not coa.get_item(cur_adj)):
                        adj.target_l0_code = adj_entry.code
                        adj.target_l0_name = adj_entry.name
        except Exception:
            pass
        return schedule

    @classmethod
    def recalculate_schedule(cls, schedule: GoodwillSchedule) -> GoodwillSchedule:
        """Computes Net Assets at acquisition, Parent/NCI ownership split, Goodwill, and Capital Reserve."""
        total_goodwill = 0.0
        total_capital_reserve = 0.0
        total_nci_equity = 0.0

        for ent_code in schedule.entities:
            data = schedule.data_by_entity.get(ent_code)
            if not data:
                continue

            # Calculate sum of all dynamic adjustments for this entity
            adj_sum = sum(
                float(adj.amounts_by_entity.get(ent_code, 0.0) or 0.0)
                for adj in schedule.adjustments
            )

            # Net Assets at Acquisition = Share Capital + Adjustments + Retained Earnings
            net_assets = round(
                data.share_capital_amount + adj_sum + data.retained_earnings_amount,
                2
            )
            data.net_assets_at_acquisition = net_assets

            h_raw = getattr(data, "holding_percentage", 1.0)
            holding_ratio = (float(h_raw) / 100.0) if (h_raw is not None and float(h_raw) > 1.0) else max(0.0, min(1.0, float(h_raw if h_raw is not None else 1.0)))
            nci_ratio = round(max(0.0, 1.0 - holding_ratio), 4)
            data.holding_percentage = round(holding_ratio, 4)
            data.nci_percentage = nci_ratio

            if data.is_parent or ent_code == schedule.parent_entity_code:
                # Parent company does not acquire itself; goodwill, capital reserve, and NCI are 0.0
                data.goodwill_amount = 0.0
                data.capital_reserve_amount = 0.0
                data.nci_equity_amount = 0.0
                data.needs_hitl = False
            else:
                # Diff = Investment by Parent - (Holding % * Net Assets at acquisition)
                parent_share = round(net_assets * holding_ratio, 2)
                data.nci_equity_amount = round(net_assets * nci_ratio, 2)
                diff = round(data.investment_amount - parent_share, 2)

                if diff > 0.001:
                    data.goodwill_amount = diff
                    data.capital_reserve_amount = 0.0
                elif diff < -0.001:
                    data.goodwill_amount = 0.0
                    data.capital_reserve_amount = abs(diff)
                else:
                    data.goodwill_amount = 0.0
                    data.capital_reserve_amount = 0.0

                total_goodwill += data.goodwill_amount
                total_capital_reserve += data.capital_reserve_amount
                total_nci_equity += data.nci_equity_amount

        schedule.total_goodwill = round(total_goodwill, 2)
        schedule.total_capital_reserve = round(total_capital_reserve, 2)
        schedule.total_nci_equity = round(total_nci_equity, 2)
        return schedule

    @classmethod
    def initialize_schedule(
        cls,
        company_id: str,
        period: str,
        state: Any,
        company_profile: Any = None
    ) -> GoodwillSchedule:
        """Creates or rehydrates a GoodwillSchedule from company profile and active state."""
        rep_curr = "INR"
        if company_profile and getattr(company_profile, "reporting_currency", None):
            rep_curr = company_profile.reporting_currency
        elif state and getattr(state, "reporting_currency", None):
            rep_curr = state.reporting_currency

        # Determine entities: Parent first, then Subsidiaries
        from fs_conso.models.entity import EntityHierarchy
        from fs_conso.core.loader import load_entity_hierarchy_for_company

        hierarchy = None
        if isinstance(company_profile, EntityHierarchy):
            hierarchy = company_profile
        elif company_profile and getattr(company_profile, "entity_hierarchy", None):
            hierarchy = company_profile.entity_hierarchy
        elif company_id:
            try:
                hierarchy = load_entity_hierarchy_for_company(company_id)
            except Exception:
                hierarchy = None

        parent_code = "Parent"
        entities_list: List[str] = []
        entity_info_map: Dict[str, Dict[str, Any]] = {}

        if hierarchy and getattr(hierarchy, "entities", None):
            parent_code = hierarchy.parent_code or (getattr(company_profile, "company_code", None) if company_profile else None)
            if not parent_code and hierarchy.entities:
                for e_code, ent in hierarchy.entities.items():
                    if ent.is_parent or ent.parent_entity_code is None:
                        parent_code = e_code
                        break
                if not parent_code:
                    parent_code = list(hierarchy.entities.keys())[0]

            # Put parent first
            p_ent = hierarchy.get_entity(parent_code)
            entities_list.append(parent_code)
            entity_info_map[parent_code] = {
                "name": p_ent.entity_name if p_ent else (getattr(company_profile, "company_name", parent_code) or parent_code),
                "is_parent": True,
                "currency": (p_ent.input_currency if p_ent else None) or rep_curr,
                "holding_percentage": 1.0,
            }

            # Put subsidiaries next
            for e_code, ent in hierarchy.entities.items():
                if e_code != parent_code:
                    h_raw = getattr(ent, "holding_percentage", 1.0)
                    h_norm = (float(h_raw) / 100.0) if (h_raw is not None and float(h_raw) > 1.0) else max(0.0, min(1.0, float(h_raw if h_raw is not None else 1.0)))
                    entities_list.append(e_code)
                    entity_info_map[e_code] = {
                        "name": ent.entity_name,
                        "is_parent": False,
                        "currency": ent.input_currency or rep_curr,
                        "holding_percentage": h_norm,
                    }
        elif state and getattr(state, "raw_tbs", None) and state.raw_tbs:
            # Fallback from raw TBs
            parent_code = state.raw_tbs[0].entity_code
            for tb in state.raw_tbs:
                code = tb.entity_code
                if code not in entities_list:
                    entities_list.append(code)
                    entity_info_map[code] = {
                        "name": getattr(tb, "entity_name", code) or code,
                        "is_parent": (code == parent_code),
                        "currency": tb.currency or rep_curr
                    }

        if not entities_list:
            entities_list = ["Company_P", "Sub_1", "Sub_2"]
            entity_info_map = {
                "Company_P": {"name": "Company P (Parent)", "is_parent": True, "currency": rep_curr},
                "Sub_1": {"name": "Subsidiary 1", "is_parent": False, "currency": "USD"},
                "Sub_2": {"name": "Subsidiary 2", "is_parent": False, "currency": "EUR"},
            }

        # Create schedule
        sched = GoodwillSchedule(
            company_id=company_id,
            period=period or "31-Mar-2024",
            reporting_currency=rep_curr,
            parent_entity_code=parent_code,
            entities=entities_list,
            adjustments=[
                GoodwillAdjustmentItem(
                    id="adj-1",
                    name="Fair Value & PPA Adjustments",
                    amounts_by_entity={e: 0.0 for e in entities_list},
                    remarks="Fair value uplift on acquisition"
                )
            ],
            data_by_entity={}
        )
        step5_mem: Dict[str, Any] = {}
        if company_profile and getattr(company_profile, "step5_mapping_memory", None):
            step5_mem = dict(company_profile.step5_mapping_memory or {})
        elif company_id:
            try:
                from fs_conso.core.company_manager import company_manager
                loaded_prof = company_manager.get_company(company_id)
                if loaded_prof and getattr(loaded_prof, "step5_mapping_memory", None):
                    step5_mem = dict(loaded_prof.step5_mapping_memory or {})
            except Exception:
                step5_mem = {}

        coa = getattr(state, "coa_snapshot", None) if state else None
        if not (coa and getattr(coa, "items", None)) and company_id:
            try:
                from fs_conso.core.loader import load_coa_for_company
                coa = load_coa_for_company(company_id)
            except Exception:
                coa = None
        try:
            cls.sync_coa_targets(sched, coa, step5_memory=step5_mem)
        except Exception:
            pass

        mem_entities: Dict[str, Any] = dict(step5_mem.get("entities") or {})
        def _find_mem_entity(e_code: str, e_name: str) -> Dict[str, Any]:
            e_up = (e_code or "").strip().upper()
            if e_up in mem_entities and isinstance(mem_entities[e_up], dict):
                return mem_entities[e_up]
            n_low = (e_name or "").strip().lower()
            if n_low:
                for mv in mem_entities.values():
                    if isinstance(mv, dict) and (mv.get("entity_name") or "").strip().lower() == n_low:
                        return mv
            return {}

        # Pre-index mapping_decisions and translated_tbs once for O(1) lookup across all entities
        decisions_by_ent: Dict[str, List[Any]] = {}
        l0_name_by_code: Dict[str, str] = {}
        if state and getattr(state, "mapping_decisions", None):
            for d in state.mapping_decisions:
                grp = str(getattr(d, "group_code", "")).strip()
                if grp and grp not in l0_name_by_code:
                    l0_name_by_code[grp] = getattr(d, "level_0_name", None) or getattr(d, "group_description", None) or grp
                d_ent = (getattr(d, "entity_code", "") or "").strip().upper()
                decisions_by_ent.setdefault(d_ent, []).append(d)

        translated_by_ent_code: Dict[Tuple[str, str], float] = {}
        if state and getattr(state, "translated_tbs", None):
            for tb in state.translated_tbs:
                tb_ent = (getattr(tb, "entity_code", "") or "").strip().upper()
                for row in getattr(tb, "rows", []):
                    acc = str(getattr(row, "account_code", "")).strip()
                    amt = float(getattr(row, "translated_amount", 0.0) or 0.0)
                    translated_by_ent_code[(tb_ent, acc)] = translated_by_ent_code.get((tb_ent, acc), 0.0) + abs(amt)

        for ent_code in entities_list:
            info = entity_info_map.get(ent_code, {})
            h_pct = float(info.get("holding_percentage", 1.0))
            ent_name = info.get("name", ent_code)
            mem_ent = _find_mem_entity(ent_code, ent_name)
            ent_data = GoodwillEntityData(
                entity_code=ent_code,
                entity_name=ent_name,
                is_parent=info.get("is_parent", False),
                currency=info.get("currency", rep_curr),
                holding_percentage=round(h_pct, 4),
                nci_percentage=round(max(0.0, 1.0 - h_pct), 4),
                share_capital_amount=0.0,
                retained_earnings_l0_code=getattr(sched, "retained_earnings_l0_code", None),
                retained_earnings_l0_name=getattr(sched, "retained_earnings_l0_name", None),
                retained_earnings_amount=0.0,
                net_assets_at_acquisition=0.0,
                investment_amount=0.0
            )

            # Auto-populate Share Capital L0 from prior run memory first, else auto-detect
            ent_up = ent_code.upper()
            cand_decisions = (decisions_by_ent.get(ent_up, []) + decisions_by_ent.get("", []))
            sc_resolved = cls._resolve_l0_from_memory(
                mem_ent.get("share_capital_l0_code"),
                mem_ent.get("share_capital_l0_name"),
                coa,
            )
            if sc_resolved:
                sc_code, sc_name = sc_resolved
                ent_data.share_capital_l0_code = sc_code
                ent_data.share_capital_l0_name = sc_name
                ent_data.share_capital_from_prior_run = True
                if (ent_up, sc_code) in translated_by_ent_code:
                    ent_data.share_capital_amount = round(translated_by_ent_code[(ent_up, sc_code)], 2)
                else:
                    amt, _ = cls.calculate_share_capital_from_l0(ent_code, sc_code, state, rep_curr)
                    ent_data.share_capital_amount = amt
            else:
                for d in cand_decisions:
                    grp_desc = str(getattr(d, "group_description", "") or "").lower()
                    lvl_name = str(getattr(d, "level_0_name", "") or "").lower()
                    if any(k in grp_desc or k in lvl_name for k in ["share capital", "equity capital", "common stock"]):
                        sc_code = getattr(d, "group_code", None)
                        ent_data.share_capital_l0_code = sc_code
                        ent_data.share_capital_l0_name = getattr(d, "level_0_name", None) or getattr(d, "group_description", None)
                        norm_sc = str(sc_code or "").strip()
                        if (ent_up, norm_sc) in translated_by_ent_code:
                            ent_data.share_capital_amount = round(translated_by_ent_code[(ent_up, norm_sc)], 2)
                        else:
                            amt, _ = cls.calculate_share_capital_from_l0(ent_code, sc_code, state, rep_curr)
                            ent_data.share_capital_amount = amt
                        break

            # Auto-populate Retained Earnings L0 from prior run memory first, else auto-detect
            re_code_detected: Optional[str] = None
            re_name_detected: Optional[str] = None
            re_resolved = cls._resolve_l0_from_memory(
                mem_ent.get("retained_earnings_l0_code"),
                mem_ent.get("retained_earnings_l0_name"),
                coa,
            )
            if re_resolved:
                re_code_detected, re_name_detected = re_resolved
                ent_data.retained_earnings_from_prior_run = True
            else:
                sched_re_code = str(getattr(sched, "retained_earnings_l0_code", "") or "").strip()
                if sched_re_code and (ent_up, sched_re_code) in translated_by_ent_code:
                    re_code_detected = sched_re_code
                    re_name_detected = getattr(sched, "retained_earnings_l0_name", None) or l0_name_by_code.get(sched_re_code, sched_re_code)
                else:
                    re_kw = ("retained earning", "opening retained", "accumulated profit", "accumulated surplus", "surplus in statement", "general reserve")
                    re_excl = ("non controlling", "non-controlling", "minority", "nci", "fctr", "translation", "share capital", "capital reserve")
                    for d in cand_decisions:
                        grp_code_d = str(getattr(d, "group_code", "") or "").strip()
                        grp_desc_d = str(getattr(d, "group_description", "") or "").lower()
                        lvl_name_d = str(getattr(d, "level_0_name", "") or "").lower()
                        loc_desc_d = str(getattr(d, "local_description", "") or "").lower()
                        combo = f"{grp_desc_d} {lvl_name_d} {loc_desc_d}"
                        if any(ex in combo for ex in re_excl):
                            continue
                        if any(k in combo for k in re_kw) and grp_code_d:
                            re_code_detected = grp_code_d
                            re_name_detected = getattr(d, "level_0_name", None) or getattr(d, "group_description", None) or grp_code_d
                            break

            if re_code_detected:
                ent_data.retained_earnings_l0_code = re_code_detected
                ent_data.retained_earnings_l0_name = re_name_detected
                re_amt, re_lbl = cls.calculate_retained_earnings_from_l0(ent_code, re_code_detected, state, rep_curr)
                ent_data.retained_earnings_amount = re_amt
                if re_lbl and not ent_data.retained_earnings_l0_name:
                    ent_data.retained_earnings_l0_name = re_lbl

            sched.data_by_entity[ent_code] = ent_data

        def _resolve_sub_investment(ed_item: GoodwillEntityData) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], float, float, str, bool, bool]:
            m_ent = _find_mem_entity(ed_item.entity_code, ed_item.entity_name)
            if m_ent:
                mem_hit = cls._match_investment_from_memory(
                    parent_code=parent_code,
                    sub_code=ed_item.entity_code,
                    sub_name=ed_item.entity_name,
                    mem_ent=m_ent,
                    state=state,
                )
                if mem_hit is not None:
                    return (*mem_hit, True)
            std_hit = cls._search_investment_row(
                parent_code=parent_code,
                sub_code=ed_item.entity_code,
                sub_name=ed_item.entity_name,
                state=state,
                reporting_currency=rep_curr,
            )
            return (*std_hit, False)

        # Search investment accounts in parallel across subsidiaries when multiple exist
        sub_entries = [ed for ed in sched.data_by_entity.values() if not ed.is_parent]
        if len(sub_entries) == 1:
            ed = sub_entries[0]
            inv_rk, inv_code, inv_lc, inv_name, inv_amt, conf, method, hitl, from_prior = _resolve_sub_investment(ed)
            ed.investment_row_key = inv_rk
            ed.investment_account_code = inv_code
            ed.investment_local_code = inv_lc
            ed.investment_account_name = inv_name
            ed.investment_local_description = inv_name
            ed.investment_amount = inv_amt
            ed.investment_confidence = conf
            ed.investment_match_method = method
            ed.needs_hitl = hitl
            ed.investment_from_prior_run = from_prior
        elif len(sub_entries) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(sub_entries))) as pool:
                futs = {pool.submit(_resolve_sub_investment, ed): ed for ed in sub_entries}
                for fut in as_completed(futs):
                    ed = futs[fut]
                    try:
                        inv_rk, inv_code, inv_lc, inv_name, inv_amt, conf, method, hitl, from_prior = fut.result()
                    except Exception:
                        inv_rk, inv_code, inv_lc, inv_name, inv_amt, conf, method, hitl, from_prior = None, None, None, None, 0.0, 0.0, "HITL", True, False
                    ed.investment_row_key = inv_rk
                    ed.investment_account_code = inv_code
                    ed.investment_local_code = inv_lc
                    ed.investment_account_name = inv_name
                    ed.investment_local_description = inv_name
                    ed.investment_amount = inv_amt
                    ed.investment_confidence = conf
                    ed.investment_match_method = method
                    ed.needs_hitl = hitl
                    ed.investment_from_prior_run = from_prior

        # Recalculate Net Assets, Goodwill, and Reserves
        return cls.recalculate_schedule(sched)
