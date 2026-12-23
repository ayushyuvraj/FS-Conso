"""Intercompany elimination engine driven by TB IC Flag (Y/N) & Counterparty columns.

Evaluates reciprocal intercompany balances strictly in the parent company's translated
reporting currency (after Step 3 FX translation), uses TB descriptions and accounting
nature (plus Gemini semantic ranking when multi-row pools are ambiguous), routes
ambiguous pairings to Step 4 HITL dropdowns, and generates balanced EliminationVouchers
plus N x N delta matrix data for the Intercompany Elimination Exception Report.
"""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from fs_conso.config import config
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.models.coa import AccountClassification, ChartOfAccounts
from fs_conso.models.elimination import (
    EliminationCandidate,
    EliminationPair,
    EliminationStatus,
    EliminationVoucher,
    IntercompanyEliminationResult,
    IntercompanyRecord,
)
from fs_conso.models.entity import EntityHierarchy

# Export legacy alias for backwards compatibility
EliminationResult = IntercompanyEliminationResult

_STOP_WORDS = {
    "a", "an", "the", "to", "from", "of", "for", "in", "on", "with", "by", "and", "or",
    "intercompany", "inter", "company", "ic", "related", "party", "account", "balance",
    "due", "receivable", "payable", "loan", "advance", "sub", "subsidiary", "parent",
}


class IntercompanyEliminationEngine:
    """Matches intercompany transactions flagged in TBs (IC Flag = Y) across N entities
    strictly in the parent reporting/base currency, with description-guided pairing and HITL support.
    """

    def __init__(
        self,
        abs_tolerance: float = 10000.0,
        pct_tolerance: float = 0.01,
        abs_tol: Optional[float] = None,
        pct_tol: Optional[float] = None
    ):
        self.abs_tolerance = abs_tol if abs_tol is not None else abs_tolerance
        self.pct_tolerance = pct_tol if pct_tol is not None else pct_tolerance
        self.last_token_usage: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.ai_calls: List[Dict[str, Any]] = []
        self._token_lock = threading.Lock()
        self._gemini_client = None
        self._cached_gemini_key: str = ""

    @staticmethod
    def _classify_account_type(row: TranslatedRow, coa: Optional[ChartOfAccounts]) -> str:
        if row.category:
            return row.category
        if coa:
            item = coa.get_item(row.account_code)
            if item and item.account_type:
                return item.account_type.value if hasattr(item.account_type, "value") else str(item.account_type)
        return "Asset"

    @staticmethod
    def _resolve_entity_code(
        raw_cp: Optional[str],
        current_entity: str,
        hierarchy: Optional[EntityHierarchy],
        perimeter_codes: List[str]
    ) -> Optional[str]:
        """Resolves a free-text counterparty name/code to a perimeter entity_code."""
        if not raw_cp or not str(raw_cp).strip():
            return None
        cp_clean = str(raw_cp).strip()
        cp_lower = cp_clean.lower()
        cp_alnum = re.sub(r"[^a-z0-9]", "", cp_lower)
        curr_upper = current_entity.strip().upper()

        entities_list = list(hierarchy.entities.values()) if (hierarchy and hierarchy.entities) else []

        # 1. Exact entity_code or entity_name or short_name match
        for ent in entities_list:
            if ent.entity_code.strip().upper() == curr_upper:
                continue
            candidates = [
                ent.entity_code,
                ent.entity_name,
                getattr(ent, "entity_short_name", None) or "",
            ]
            for c in candidates:
                if c and c.strip().lower() == cp_lower:
                    return ent.entity_code
                if c and cp_alnum and re.sub(r"[^a-z0-9]", "", c.lower()) == cp_alnum:
                    return ent.entity_code

        # 2. Match against perimeter_codes list directly
        for code in perimeter_codes:
            if code.strip().upper() == curr_upper:
                continue
            if code.strip().lower() == cp_lower or (cp_alnum and re.sub(r"[^a-z0-9]", "", code.lower()) == cp_alnum):
                return code

        # 3. Parent / Holding alias
        if cp_lower in ("parent", "holding", "hq", "parent company", "holding company"):
            if hierarchy and hierarchy.parent_code and hierarchy.parent_code.strip().upper() != curr_upper:
                return hierarchy.parent_code
            for ent in entities_list:
                if getattr(ent, "is_parent", False) and ent.entity_code.strip().upper() != curr_upper:
                    return ent.entity_code

        # 4. Subsidiary token matching (e.g., "Subsidiary 1", "Sub 1", "Sub A", "Subsidiary A")
        m_sub = re.match(r"^(?:subsidiary|sub)\s*[-_ ]*\s*([a-z0-9]+)$", cp_lower)
        if m_sub:
            tok = m_sub.group(1)
            for ent in entities_list:
                if ent.entity_code.strip().upper() == curr_upper:
                    continue
                ec_l = ent.entity_code.lower()
                en_l = (ent.entity_name or "").lower()
                if ec_l == tok or ec_l.endswith(f"_{tok}") or ec_l == f"s{tok}" or ec_l == f"sub{tok}" or ec_l == f"sub_{tok}" or tok in en_l.split():
                    return ent.entity_code
            for code in perimeter_codes:
                if code.strip().upper() == curr_upper:
                    continue
                c_l = code.lower()
                if c_l == tok or c_l.endswith(f"_{tok}") or c_l == f"s{tok}" or c_l == f"sub{tok}":
                    return code

        # 5. Substring distinctive token match on entity_name
        for ent in entities_list:
            if ent.entity_code.strip().upper() == curr_upper:
                continue
            en_clean = re.sub(r"[^a-z0-9]", "", (ent.entity_name or "").lower())
            if len(en_clean) >= 3 and len(cp_alnum) >= 3 and (cp_alnum in en_clean or en_clean in cp_alnum):
                return ent.entity_code

        return None

    @staticmethod
    def ordered_perimeter_codes(
        hierarchy: Optional[EntityHierarchy] = None,
        extra_codes: Optional[List[str]] = None
    ) -> List[str]:
        """Returns deterministic entity order: Parent (matching hierarchy.parent_code) first, then subsidiaries."""
        codes: List[str] = []
        parent_code = (hierarchy.parent_code if hierarchy else None) or ""
        parent_upper = parent_code.strip().upper()
        if hierarchy and hierarchy.entities:
            for code in hierarchy.entities.keys():
                if parent_upper and code.strip().upper() == parent_upper:
                    codes.append(code)
                    break
            for code in hierarchy.entities.keys():
                if code not in codes:
                    codes.append(code)
        for code in (extra_codes or []):
            if code and code != "UNSPECIFIED" and code not in codes:
                codes.append(code)
        return codes

    @staticmethod
    def _tokenize_desc(text: str) -> Set[str]:
        tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
        return {t for t in tokens if len(t) > 1 and t not in _STOP_WORDS}

    @classmethod
    def _score_candidate_pair(
        cls,
        r1: Dict[str, Any],
        r2: Dict[str, Any]
    ) -> Tuple[float, str]:
        """Scores compatibility between two IC rows in the same entity pair using TB descriptions,
        accounting nature (Asset<->Liability, Income<->Expense), and translated amount proximity.
        """
        reasons: List[str] = []
        score = 0.0

        # 1. Description token similarity (0.0 to 0.45)
        t1 = r1.get("_desc_tokens")
        if t1 is None:
            d1 = r1.get("local_description") or r1.get("account_description") or ""
            t1 = cls._tokenize_desc(d1)
            r1["_desc_tokens"] = t1
        t2 = r2.get("_desc_tokens")
        if t2 is None:
            d2 = r2.get("local_description") or r2.get("account_description") or ""
            t2 = cls._tokenize_desc(d2)
            r2["_desc_tokens"] = t2
        if t1 and t2:
            overlap = t1 & t2
            union = t1 | t2
            jaccard = len(overlap) / float(len(union))
            desc_pts = round(min(0.45, jaccard * 0.65), 3)
            score += desc_pts
            if overlap:
                reasons.append(f"shared terms: {', '.join(sorted(overlap)[:4])}")

        # 2. Accounting nature & sign opposition (-0.30 to +0.35)
        cat1 = r1.get("account_type", "Asset")
        cat2 = r2.get("account_type", "Asset")
        amt1 = float(r1.get("amount", 0.0))
        amt2 = float(r2.get("amount", 0.0))

        reciprocal_natures = {
            ("Asset", "Liability"),
            ("Liability", "Asset"),
            ("Income", "Expense"),
            ("Expense", "Income"),
        }
        if (cat1, cat2) in reciprocal_natures and (amt1 * amt2 < 0):
            score += 0.35
            reasons.append(f"reciprocal {cat1}/{cat2}")
        elif amt1 * amt2 < 0:
            score += 0.20
            reasons.append("opposite Dr/Cr signs")
        elif amt1 * amt2 > 0:
            score -= 0.30
            reasons.append("same Dr/Cr sign")

        # 3. Amount proximity (0.0 to 0.25)
        denom = max(abs(amt1), abs(amt2), 1.0)
        rel_diff = abs(amt1 + amt2) / denom
        amt_pts = round(max(0.0, (1.0 - min(1.0, rel_diff)) * 0.25), 3)
        score += amt_pts
        if abs(amt1 + amt2) < 0.01:
            reasons.append("exact amount match")

        final_score = round(max(0.0, min(1.0, score)), 3)
        return final_score, ("; ".join(reasons) if reasons else "candidate comparison")

    def _call_gemini_description_pairing(
        self,
        ent1: str,
        ent2: str,
        rows1: List[Dict[str, Any]],
        rows2: List[Dict[str, Any]],
        reporting_currency: str
    ) -> Dict[str, Dict[str, Any]]:
        """Uses Gemini to rank/pair ambiguous multi-row IC transactions between two entities using descriptions."""
        clean_key = (config.gemini_api_key or "").strip("'\" \t\r\n")
        if not clean_key:
            return {}

        try:
            from google import genai
            with self._token_lock:
                if self._gemini_client is None or self._cached_gemini_key != clean_key:
                    self._gemini_client = genai.Client(api_key=clean_key)
                    self._cached_gemini_key = clean_key
                client = self._gemini_client
            model = getattr(config, "gemini_model", None) or "gemini-2.0-flash"

            payload_1 = [
                {
                    "row_id": r["row_id"],
                    "account_code": r["account_code"],
                    "account_type": r["account_type"],
                    "description": r["local_description"] or r["account_description"],
                    "translated_amount": r["amount"],
                }
                for r in rows1
            ]
            payload_2 = [
                {
                    "row_id": r["row_id"],
                    "account_code": r["account_code"],
                    "account_type": r["account_type"],
                    "description": r["local_description"] or r["account_description"],
                    "translated_amount": r["amount"],
                }
                for r in rows2
            ]

            prompt = (
                f"You are an expert financial consolidation auditor pairing intercompany transactions.\n"
                f"All amounts are already translated into the Parent reporting currency ({reporting_currency}).\n\n"
                f"Entity 1 ({ent1}) IC='Y' rows targeting {ent2}:\n{json.dumps(payload_1, indent=2)}\n\n"
                f"Entity 2 ({ent2}) IC='Y' rows targeting {ent1}:\n{json.dumps(payload_2, indent=2)}\n\n"
                f"Match each Entity 1 row to its true reciprocal counter-entry in Entity 2 using TB descriptions, "
                f"accounting nature (Asset<->Liability, Income<->Expense), and translated amount.\n"
                f"Only output high-confidence matches; if ambiguous, set confidence below 0.70.\n"
                f"Return STRICT JSON list:\n"
                f'[{{"row_id_1": "...", "row_id_2": "...", "confidence": 0.92, "reasoning": "..."}}]'
            )

            response = client.models.generate_content(model=model, contents=prompt)
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                p_tok = getattr(response.usage_metadata, "prompt_token_count", 0) or 0
                c_tok = getattr(response.usage_metadata, "candidates_token_count", 0) or 0
                with self._token_lock:
                    self.last_token_usage["prompt_tokens"] += p_tok
                    self.last_token_usage["completion_tokens"] += c_tok
                    self.last_token_usage["total_tokens"] += (p_tok + c_tok)

            text = re.sub(r"^```(?:json)?\s*", "", (response.text or "").strip())
            text = re.sub(r"\s*```$", "", text.strip())
            parsed = json.loads(text)

            out: Dict[str, Dict[str, Any]] = {}
            for item in parsed if isinstance(parsed, list) else []:
                r1_id = item.get("row_id_1")
                r2_id = item.get("row_id_2")
                conf = float(item.get("confidence", 0.0))
                reas = str(item.get("reasoning", "Matched via description semantics."))
                if r1_id and r2_id:
                    out[r1_id] = {"row_id_2": r2_id, "confidence": conf, "reasoning": reas}
            return out
        except Exception:
            return {}

    def match_from_translated_tbs(
        self,
        translated_tbs: List[TranslatedTrialBalance],
        hierarchy: Optional[EntityHierarchy] = None,
        coa: Optional[ChartOfAccounts] = None,
        reporting_currency: str = "INR",
        hitl_overrides: Optional[Dict[str, str]] = None,
        use_ai: bool = True
    ) -> IntercompanyEliminationResult:
        """Executes Step 4 elimination matching strictly on TB rows with ic_flag == 'Y'
        in the parent company's translated reporting currency.
        """
        self.last_token_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.ai_calls = []

        rep_curr = (reporting_currency or (hierarchy.reporting_currency if hierarchy else None) or config.reporting_currency or "INR").strip().upper()

        # 1. Enforce strict single-currency base comparison (translated amounts only)
        for tb in translated_tbs:
            tb_rep = (getattr(tb, "reporting_currency", None) or rep_curr).strip().upper()
            if tb_rep != rep_curr:
                raise ValueError(
                    f"Cannot compare intercompany balances across currencies: '{tb.entity_code}' is in '{tb_rep}', expected parent base currency '{rep_curr}'."
                )

        # Build canonical entity order: Parent first, then Subsidiaries
        perimeter_codes = self.ordered_perimeter_codes(
            hierarchy=hierarchy,
            extra_codes=[tb.entity_code for tb in translated_tbs]
        )

        ent_order = {code: idx for idx, code in enumerate(perimeter_codes)}

        # 2. Collect all IC='Y' rows across translated TBs
        ic_rows_by_id: Dict[str, Dict[str, Any]] = {}
        unresolved_cp_rows: List[Dict[str, Any]] = []
        directed_pools: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

        for tb in translated_tbs:
            for idx, r in enumerate(tb.rows, start=1):
                if (getattr(r, "ic_flag", "N") or "N").strip().upper() != "Y":
                    continue
                if abs(r.translated_amount) < 0.005:
                    continue

                row_id = f"{tb.entity_code}::{idx}::{r.local_account_code or r.account_code}"
                raw_cp = getattr(r, "ic_counterparty", None)
                resolved_cp = getattr(r, "ic_counterparty_code", None)
                if resolved_cp and resolved_cp not in perimeter_codes:
                    resolved_cp = self._resolve_entity_code(resolved_cp, tb.entity_code, hierarchy, perimeter_codes)
                if not resolved_cp:
                    resolved_cp = self._resolve_entity_code(raw_cp, tb.entity_code, hierarchy, perimeter_codes)

                rec = {
                    "row_id": row_id,
                    "entity_code": tb.entity_code,
                    "account_code": r.account_code,
                    "local_account_code": getattr(r, "local_account_code", None) or r.account_code,
                    "account_description": r.account_description,
                    "local_description": getattr(r, "local_description", None) or r.account_description,
                    "account_type": self._classify_account_type(r, coa),
                    "amount": round(float(r.translated_amount), 2),
                    "raw_counterparty": raw_cp,
                    "resolved_counterparty": resolved_cp,
                }
                ic_rows_by_id[row_id] = rec

                if not resolved_cp:
                    unresolved_cp_rows.append(rec)
                else:
                    directed_pools.setdefault((tb.entity_code, resolved_cp), []).append(rec)

        pairs: List[EliminationPair] = []
        consumed_row_ids: Set[str] = set()
        overrides = hitl_overrides or {}

        def _make_pair(
            r1: Dict[str, Any],
            r2: Optional[Dict[str, Any]],
            method: str,
            reasoning: str,
            needs_hitl: bool = False,
            candidates: Optional[List[EliminationCandidate]] = None
        ) -> EliminationPair:
            cp_code = r2["entity_code"] if r2 else (r1.get("resolved_counterparty") or r1.get("raw_counterparty") or "UNSPECIFIED")
            pair = EliminationPair(
                row_id=r1["row_id"],
                entity_code=r1["entity_code"],
                entity_account_type=r1["account_type"],
                account_code=r1["account_code"],
                local_account_code=r1["local_account_code"],
                account_description=r1["local_description"] or r1["account_description"],
                counterparty_code=cp_code,
                counterparty_row_id=r2["row_id"] if r2 else None,
                counterparty_account_type=r2["account_type"] if r2 else "Unknown",
                counterparty_account_code=r2["account_code"] if r2 else None,
                counterparty_local_account_code=r2["local_account_code"] if r2 else None,
                counterparty_account_description=(r2["local_description"] or r2["account_description"]) if r2 else None,
                entity_amount=r1["amount"],
                counterparty_amount=r2["amount"] if r2 else 0.0,
                currency=rep_curr,
                needs_hitl=needs_hitl,
                has_counter_entry=(r2 is not None),
                match_method=method,
                reasoning=reasoning,
                candidates=candidates or [],
            )
            pair.evaluate_status(self.abs_tolerance, self.pct_tolerance)
            return pair

        # 3. Handle rows whose Counterparty was blank or unknown
        for rec in unresolved_cp_rows:
            consumed_row_ids.add(rec["row_id"])
            raw_cp = rec.get("raw_counterparty") or ""
            pairs.append(_make_pair(
                rec,
                None,
                method="UNMATCHED",
                reasoning=f"IC Flag is 'Y' but Counterparty '{raw_cp}' is missing or not in the entity perimeter.",
            ))

        # 4. Group remaining directed pools into unordered entity pairs {ent_1, ent_2}
        unordered_keys: List[Tuple[str, str]] = []
        seen_unordered: Set[Tuple[str, str]] = set()
        for a, b in directed_pools.keys():
            ordered = tuple(sorted([a, b], key=lambda x: ent_order.get(x, 999)))
            if ordered not in seen_unordered:
                seen_unordered.add(ordered)
                unordered_keys.append(ordered)

        # Pre-pass: identify multi-row pairs that need AI description pairing so we can run them in parallel
        ai_hints_by_pair: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}
        if use_ai and config.validate_api_key_strict():
            ai_jobs: List[Tuple[str, str, List[Dict[str, Any]], List[Dict[str, Any]]]] = []
            sim_consumed = set(consumed_row_ids)
            for ent_1, ent_2 in unordered_keys:
                p1 = [r for r in directed_pools.get((ent_1, ent_2), []) if r["row_id"] not in sim_consumed]
                p2 = [r for r in directed_pools.get((ent_2, ent_1), []) if r["row_id"] not in sim_consumed]
                # Skip rows covered by overrides or unambiguous 1-to-1 / 1-to-0
                r1_rem = [r for r in p1 if r["row_id"] not in overrides]
                r2_rem = [r for r in p2 if r["row_id"] not in overrides]
                if len(r1_rem) > 0 and len(r2_rem) > 0 and not (len(r1_rem) == 1 and len(r2_rem) == 1):
                    ai_jobs.append((ent_1, ent_2, p1, p2))
            if len(ai_jobs) == 1:
                e1, e2, p1, p2 = ai_jobs[0]
                ai_hints_by_pair[(e1, e2)] = self._call_gemini_description_pairing(e1, e2, p1, p2, rep_curr)
            elif len(ai_jobs) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(ai_jobs))) as pool:
                    fut_map = {
                        pool.submit(self._call_gemini_description_pairing, e1, e2, p1, p2, rep_curr): (e1, e2)
                        for e1, e2, p1, p2 in ai_jobs
                    }
                    for fut in as_completed(fut_map):
                        pair_k = fut_map[fut]
                        try:
                            ai_hints_by_pair[pair_k] = fut.result()
                        except Exception:
                            ai_hints_by_pair[pair_k] = {}

        hitl_pairs: Set[Tuple[str, str]] = set()
        for ent_1, ent_2 in unordered_keys:
            pool_1 = [r for r in directed_pools.get((ent_1, ent_2), []) if r["row_id"] not in consumed_row_ids]
            pool_2 = [r for r in directed_pools.get((ent_2, ent_1), []) if r["row_id"] not in consumed_row_ids]

            def _build_hitl_candidates(source_row: Dict[str, Any], opp_pool: List[Dict[str, Any]], selected_id: Optional[str]) -> List[EliminationCandidate]:
                other_claimed = {
                    ov_val
                    for ov_key, ov_val in overrides.items()
                    if ov_key != source_row["row_id"] and ov_val and ov_val != "__UNMATCHED__"
                }
                scored: List[Tuple[float, Dict[str, Any], str]] = []
                for cand in opp_pool:
                    if cand["row_id"] != selected_id and cand["row_id"] in other_claimed:
                        continue
                    sc, rsn = self._score_candidate_pair(source_row, cand)
                    scored.append((sc, cand, rsn))
                scored.sort(key=lambda x: x[0], reverse=True)
                return [
                    EliminationCandidate(
                        row_id=c_r["row_id"],
                        entity_code=c_r["entity_code"],
                        account_code=c_r["account_code"],
                        local_account_code=c_r["local_account_code"],
                        account_type=c_r["account_type"],
                        account_description=c_r["local_description"] or c_r["account_description"],
                        amount=c_r["amount"],
                        score=round(sc, 3),
                        reason=rsn,
                    )
                    for sc, c_r, rsn in scored
                ]

            # 4a. Apply explicit HITL selections first (preserving candidates so selections remain editable)
            for r1 in list(pool_1):
                if r1["row_id"] in overrides:
                    choice = overrides[r1["row_id"]]
                    if not choice or choice == "__CLEAR__":
                        continue
                    if choice == "__UNMATCHED__":
                        consumed_row_ids.add(r1["row_id"])
                        pairs.append(_make_pair(
                            r1, None, method="HITL_SELECTED",
                            reasoning="Auditor marked entry as having no matching counter-entry (Exception).",
                            candidates=_build_hitl_candidates(r1, pool_2, None),
                        ))
                    else:
                        r2 = next((cand for cand in pool_2 if cand["row_id"] == choice and cand["row_id"] not in consumed_row_ids), None)
                        if r2:
                            cand_list = _build_hitl_candidates(r1, pool_2, r2["row_id"])
                            consumed_row_ids.add(r1["row_id"])
                            consumed_row_ids.add(r2["row_id"])
                            pairs.append(_make_pair(
                                r1, r2, method="HITL_SELECTED",
                                reasoning="Auditor selected counter-entry from Step 4 HITL dropdown.",
                                candidates=cand_list,
                            ))

            for r2 in list(pool_2):
                if r2["row_id"] not in consumed_row_ids and r2["row_id"] in overrides:
                    choice = overrides[r2["row_id"]]
                    if not choice or choice == "__CLEAR__":
                        continue
                    if choice == "__UNMATCHED__":
                        consumed_row_ids.add(r2["row_id"])
                        pairs.append(_make_pair(
                            r2, None, method="HITL_SELECTED",
                            reasoning="Auditor marked entry as having no matching counter-entry (Exception).",
                            candidates=_build_hitl_candidates(r2, pool_1, None),
                        ))
                    else:
                        r1 = next((cand for cand in pool_1 if cand["row_id"] == choice and cand["row_id"] not in consumed_row_ids), None)
                        if r1:
                            cand_list = _build_hitl_candidates(r2, pool_1, r1["row_id"])
                            consumed_row_ids.add(r2["row_id"])
                            consumed_row_ids.add(r1["row_id"])
                            pairs.append(_make_pair(
                                r2, r1, method="HITL_SELECTED",
                                reasoning="Auditor selected counter-entry from Step 4 HITL dropdown.",
                                candidates=cand_list,
                            ))

            rem_1 = [r for r in pool_1 if r["row_id"] not in consumed_row_ids]
            rem_2 = [r for r in pool_2 if r["row_id"] not in consumed_row_ids]

            if not rem_1 and not rem_2:
                continue

            # 4b. Unambiguous 1-to-1 pair
            if len(rem_1) == 1 and len(rem_2) == 1:
                r1, r2 = rem_1[0], rem_2[0]
                consumed_row_ids.add(r1["row_id"])
                consumed_row_ids.add(r2["row_id"])
                pairs.append(_make_pair(
                    r1, r2, method="DETERMINISTIC",
                    reasoning=f"Unambiguous 1-to-1 reciprocal IC='Y' entry between {ent_1} and {ent_2} in {rep_curr}."
                ))
                continue

            # 4c. 1-to-0 / 0-to-N (one entity flagged IC='Y', counterparty has zero rows)
            if rem_1 and not rem_2:
                for r1 in rem_1:
                    consumed_row_ids.add(r1["row_id"])
                    pairs.append(_make_pair(
                        r1, None, method="UNMATCHED",
                        reasoning=f"No counter-entry flagged IC='Y' for {ent_1} found in {ent_2}'s Trial Balance."
                    ))
                continue

            if rem_2 and not rem_1:
                for r2 in rem_2:
                    consumed_row_ids.add(r2["row_id"])
                    pairs.append(_make_pair(
                        r2, None, method="UNMATCHED",
                        reasoning=f"No counter-entry flagged IC='Y' for {ent_2} found in {ent_1}'s Trial Balance."
                    ))
                continue

            # 4d. Multi-row (1:N or M:N) — Description + Accounting Nature + optional Gemini ranking
            ai_hints: Dict[str, Dict[str, Any]] = {}
            if use_ai and config.validate_api_key_strict():
                ai_hints = ai_hints_by_pair.get((ent_1, ent_2))
                if ai_hints is None:
                    ai_hints = self._call_gemini_description_pairing(ent_1, ent_2, rem_1, rem_2, rep_curr)
                for r1_id, h_obj in ai_hints.items():
                    self.ai_calls.append({
                        "entity": ent_1,
                        "counterparty": ent_2,
                        "accounts": f"{r1_id} <-> {h_obj.get('row_id_2')}",
                        "confidence": h_obj.get("confidence", 0.0),
                        "reasoning": h_obj.get("reasoning", ""),
                    })

            threshold = getattr(config, "ai_confidence_threshold", 0.85)

            for r1 in rem_1:
                available_2 = [r2 for r2 in rem_2 if r2["row_id"] not in consumed_row_ids]
                if not available_2:
                    consumed_row_ids.add(r1["row_id"])
                    pairs.append(_make_pair(
                        r1, None, method="UNMATCHED",
                        reasoning=f"Remaining IC='Y' entry in {ent_1} with no remaining counter-entry in {ent_2}."
                    ))
                    continue

                scored_candidates: List[Tuple[float, Dict[str, Any], str]] = []
                for r2 in available_2:
                    det_score, det_reason = self._score_candidate_pair(r1, r2)
                    hint = ai_hints.get(r1["row_id"])
                    if hint and hint.get("row_id_2") == r2["row_id"]:
                        blended = max(det_score, float(hint.get("confidence", det_score)))
                        reason_txt = hint.get("reasoning") or det_reason
                    else:
                        blended = det_score
                        reason_txt = det_reason
                    scored_candidates.append((blended, r2, reason_txt))

                scored_candidates.sort(key=lambda x: x[0], reverse=True)
                best_score, best_r2, best_reason = scored_candidates[0]
                runner_up_score = scored_candidates[1][0] if len(scored_candidates) > 1 else 0.0

                # Accept auto-pairing only if clearly confident AND distinctly ahead of runner-up
                is_clear_winner = (best_score >= max(0.75, threshold)) and ((best_score - runner_up_score) >= 0.15 or len(scored_candidates) == 1)

                if is_clear_winner:
                    consumed_row_ids.add(r1["row_id"])
                    consumed_row_ids.add(best_r2["row_id"])
                    used_ai = r1["row_id"] in ai_hints and ai_hints[r1["row_id"]].get("row_id_2") == best_r2["row_id"]
                    pairs.append(_make_pair(
                        r1, best_r2,
                        method="GEMINI_AI" if used_ai else "DETERMINISTIC",
                        reasoning=f"Description-matched ({best_score:.0%}): {best_reason}"
                    ))
                else:
                    # Route to Step 4 HITL Dropdown (do NOT consume r2 so user can pick among all probable options)
                    cand_models = [
                        EliminationCandidate(
                            row_id=c_r2["row_id"],
                            entity_code=c_r2["entity_code"],
                            account_code=c_r2["account_code"],
                            local_account_code=c_r2["local_account_code"],
                            account_type=c_r2["account_type"],
                            account_description=c_r2["local_description"] or c_r2["account_description"],
                            amount=c_r2["amount"],
                            score=round(sc, 3),
                            reason=rsn,
                        )
                        for sc, c_r2, rsn in scored_candidates
                    ]
                    consumed_row_ids.add(r1["row_id"])
                    hitl_pairs.add((ent_1, ent_2))
                    pairs.append(_make_pair(
                        r1, None,
                        method="AMBIGUOUS_HITL",
                        reasoning=f"Ambiguous multi-row IC pairing between {ent_1} and {ent_2}. Select matching counter-entry from dropdown.",
                        needs_hitl=True,
                        candidates=cand_models,
                    ))

            # Any leftover rem_2 rows not paired or reserved
            leftover_2 = [r2 for r2 in rem_2 if r2["row_id"] not in consumed_row_ids]
            # Only emit leftover_2 as unmatched if no HITL row from rem_1 could still claim it
            has_pending_hitl_for_pair = (ent_1, ent_2) in hitl_pairs
            if leftover_2 and not has_pending_hitl_for_pair:
                for r2 in leftover_2:
                    consumed_row_ids.add(r2["row_id"])
                    pairs.append(_make_pair(
                        r2, None, method="UNMATCHED",
                        reasoning=f"Remaining IC='Y' entry in {ent_2} with no matching counter-entry in {ent_1}."
                    ))

        # 5. Assign IC Group IDs, build Vouchers, and build N x N Matrix
        vouchers: List[EliminationVoucher] = []
        matrix: Dict[str, Dict[str, float]] = {e: {other: 0.0 for other in perimeter_codes} for e in perimeter_codes}
        tot_elim = 0.0
        tot_var = 0.0
        n_matched = 0
        n_warning = 0
        n_exc = 0
        n_hitl = 0

        for idx, pair in enumerate(pairs, start=1):
            pair.pair_id = f"ICG_{idx:03d}"
            pair.ic_group_id = f"IC Group {idx}"

            if pair.needs_hitl:
                n_hitl += 1

            if pair.status == EliminationStatus.MATCHED:
                n_matched += 1
            elif pair.status == EliminationStatus.TOLERANCE_WARNING:
                n_warning += 1
            else:
                n_exc += 1

            tot_var += abs(pair.net_variance)

            ent_a = pair.entity_code
            ent_b = pair.counterparty_code
            if ent_a in matrix and ent_b in matrix[ent_a]:
                matrix[ent_a][ent_b] = round(matrix[ent_a][ent_b] + pair.entity_amount, 2)
            if ent_b in matrix and ent_a in matrix[ent_b] and pair.has_counter_entry:
                matrix[ent_b][ent_a] = round(matrix[ent_b][ent_a] + pair.counterparty_amount, 2)

            # Emit balanced elimination voucher when both sides exist and are Matched or Tolerance Match
            if pair.has_counter_entry and not pair.needs_hitl and pair.counterparty_account_code:
                ent_amt = pair.entity_amount
                cp_amt = pair.counterparty_amount
                # Only emit double-entry voucher when signs oppose (Asset vs Liability / Income vs Expense)
                if ent_amt * cp_amt < 0:
                    elim_amt = round(min(abs(ent_amt), abs(cp_amt)), 2)
                    tot_elim += elim_amt
                    # Positive balance (Asset/Expense) gets Credit (-elim_amt); Negative balance (Liab/Income) gets Debit (+elim_amt)
                    debit_acc = pair.counterparty_account_code if ent_amt > 0 else pair.account_code
                    credit_acc = pair.account_code if ent_amt > 0 else pair.counterparty_account_code
                    allocations = {
                        ent_a: -elim_amt if ent_amt > 0 else elim_amt,
                        ent_b: -elim_amt if cp_amt > 0 else elim_amt,
                    }
                    vouchers.append(EliminationVoucher(
                        voucher_id=f"ELIM_{idx:03d}",
                        entity_code=ent_a,
                        counterparty_code=ent_b,
                        debit_account=debit_acc,
                        credit_account=credit_acc,
                        eliminated_amount=elim_amt,
                        variance_amount=round(pair.net_variance, 2),
                        status=pair.status,
                        entity_allocations=allocations,
                    ))

        # 6. Build Exception Matrix Rows for the Lower-Triangle Exception Report
        exception_matrix_rows: List[Dict[str, Any]] = []
        for pair in pairs:
            idx_a = ent_order.get(pair.entity_code, 999)
            idx_b = ent_order.get(pair.counterparty_code, 999)
            # Place variance in the lower triangle: row_entity = higher perimeter index, col_cp = lower perimeter index
            if pair.counterparty_code in ent_order and idx_b > idx_a:
                row_ent = pair.counterparty_code
                col_cp = pair.entity_code
                acc_code = pair.counterparty_account_code or pair.account_code
                acc_desc = pair.counterparty_account_description or pair.account_description
            else:
                row_ent = pair.entity_code
                col_cp = pair.counterparty_code if pair.counterparty_code in ent_order else None
                acc_code = pair.account_code
                acc_desc = pair.account_description

            exception_matrix_rows.append({
                "ic_group_id": pair.ic_group_id,
                "account_code": acc_code,
                "account_description": acc_desc,
                "entity_code": row_ent,
                "counterparty_code": col_cp,
                "delta": round(pair.net_variance, 2),
                "status": pair.status.value,
            })

        return IntercompanyEliminationResult(
            pairs=pairs,
            vouchers=vouchers,
            matched_count=n_matched,
            tolerance_warning_count=n_warning,
            exception_count=n_exc,
            unresolved_hitl_count=n_hitl,
            reporting_currency=rep_curr,
            total_eliminated=round(tot_elim, 2),
            total_uneliminated_variance=round(tot_var, 2),
            matrix=matrix,
            exception_matrix_rows=exception_matrix_rows,
        )

    def process_intercompany_pairs(
        self,
        raw_pairs: List[Tuple[str, str, str, str, float, float]],
        all_entity_codes: Optional[List[str]] = None
    ) -> IntercompanyEliminationResult:
        """Processes direct reciprocal tuple pairs into EliminationResult and N x N matrix."""
        pairs: List[EliminationPair] = []
        vouchers: List[EliminationVoucher] = []
        tot_elim = 0.0
        tot_var = 0.0
        n_matched = 0
        n_warning = 0
        n_exc = 0

        entities = set(all_entity_codes or [])
        for ent, cp, _, _, _, _ in raw_pairs:
            entities.add(ent)
            entities.add(cp)
        ent_list = sorted(list(entities))

        matrix: Dict[str, Dict[str, float]] = {e: {other: 0.0 for other in ent_list} for e in ent_list}

        for idx, (ent, cp, ent_acc, cp_acc, ent_amt, cp_amt) in enumerate(raw_pairs, start=1):
            pair = EliminationPair(
                pair_id=f"ICG_{idx:03d}",
                ic_group_id=f"IC Group {idx}",
                entity_code=ent,
                counterparty_code=cp,
                account_code=ent_acc,
                account_description=f"IC between {ent} and {cp}",
                counterparty_account_code=cp_acc,
                counterparty_account_description=f"IC between {cp} and {ent}",
                entity_amount=ent_amt,
                counterparty_amount=cp_amt,
                has_counter_entry=True,
            )
            status = pair.evaluate_status(self.abs_tolerance, self.pct_tolerance)
            pairs.append(pair)

            if status == EliminationStatus.MATCHED:
                n_matched += 1
            elif status == EliminationStatus.TOLERANCE_WARNING:
                n_warning += 1
            else:
                n_exc += 1

            elim_amt = min(abs(ent_amt), abs(cp_amt))
            variance = pair.net_variance
            tot_elim += elim_amt
            tot_var += abs(variance)

            if ent in matrix and cp in matrix[ent]:
                matrix[ent][cp] = round(matrix[ent][cp] + ent_amt, 2)
            if cp in matrix and ent in matrix[cp]:
                matrix[cp][ent] = round(matrix[cp][ent] + cp_amt, 2)

            allocations = {
                ent: -round(elim_amt, 2) if ent_amt > 0 else round(elim_amt, 2),
                cp: -round(elim_amt, 2) if cp_amt > 0 else round(elim_amt, 2),
            }

            vouchers.append(EliminationVoucher(
                voucher_id=f"ELIM_{idx:03d}",
                entity_code=ent,
                counterparty_code=cp,
                debit_account=cp_acc if ent_amt > 0 else ent_acc,
                credit_account=ent_acc if ent_amt > 0 else cp_acc,
                eliminated_amount=round(elim_amt, 2),
                variance_amount=round(variance, 2),
                status=status,
                entity_allocations=allocations,
            ))

        return IntercompanyEliminationResult(
            pairs=pairs,
            vouchers=vouchers,
            total_eliminated=round(tot_elim, 2),
            total_uneliminated_variance=round(tot_var, 2),
            matched_count=n_matched,
            tolerance_warning_count=n_warning,
            exception_count=n_exc,
            matrix=matrix,
        )

    def run(
        self,
        records: Union[List[IntercompanyRecord], List[Tuple[str, str, str, str, float, float]]],
        all_entity_codes: Optional[List[str]] = None
    ) -> IntercompanyEliminationResult:
        """High-level runner accepting either IntercompanyRecord objects or raw tuple pairs."""
        if not records:
            return IntercompanyEliminationResult()
        if isinstance(records[0], tuple):
            return self.process_intercompany_pairs(records, all_entity_codes)

        pairs_map: Dict[Tuple[str, str], List[IntercompanyRecord]] = {}
        for r in records:
            pair_key = tuple(sorted([r.entity_code, r.counterparty_code]))
            pairs_map.setdefault(pair_key, []).append(r)

        raw_pairs: List[Tuple[str, str, str, str, float, float]] = []
        for _, recs in pairs_map.items():
            if len(recs) >= 2:
                r1, r2 = recs[0], recs[1]
                raw_pairs.append((r1.entity_code, r2.entity_code, r1.account_code, r2.account_code, r1.amount, r2.amount))
            elif len(recs) == 1:
                r = recs[0]
                raw_pairs.append((r.entity_code, r.counterparty_code, r.account_code, r.account_code, r.amount, 0.0))

        return self.process_intercompany_pairs(raw_pairs, all_entity_codes)
