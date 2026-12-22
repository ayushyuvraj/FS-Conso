"""Dynamic COA Consolidation Target Resolver.

Resolves target accounts in the uploaded Group Chart of Accounts for:
- Goodwill on Consolidation (Asset, excluding impairment/amortisation)
- Capital Reserve on Consolidation (Equity)
- Non-Controlling Interests / NCI Equity (BS Equity)
- Foreign Currency Translation Reserve / FCTR (BS Equity prioritized, fallback OCI)

Enforces strict Balance Sheet accounting nature gating, uses deterministic matching
followed by Gemini LLM disambiguation (when an API key is configured), and only
synthesizes a non-colliding fallback code when the concept is genuinely absent.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from fs_conso.config import config as settings
from fs_conso.models.coa import AccountClassification, ChartOfAccounts

logger = logging.getLogger("fs_conso.coa_resolver")


class ResolvedCOATarget(BaseModel):
    """Resolved COA line item for a consolidation concept."""

    code: str
    name: str
    classification: str = "Equity"
    statement_type: str = "BS"
    is_synthetic: bool = False
    resolution_method: Literal["DETERMINISTIC", "AI_AGENT", "SYNTHETIC"] = "DETERMINISTIC"
    confidence: float = 1.0
    reasoning: str = ""
    rollup_path: str = ""
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    needs_review: bool = False
    approved: bool = False


class ResolvedCOATargets(BaseModel):
    """Bundle of consolidation COA targets resolved for an active Chart of Accounts."""

    goodwill: ResolvedCOATarget
    capital_reserve: ResolvedCOATarget
    retained_earnings: Optional[ResolvedCOATarget] = None
    adjustment: Optional[ResolvedCOATarget] = None
    nci_equity: ResolvedCOATarget
    fctr: ResolvedCOATarget
    fctr_oci: Optional[ResolvedCOATarget] = None
    coa_signature: str = ""

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "goodwill": self.goodwill.model_dump(mode="json"),
            "capital_reserve": self.capital_reserve.model_dump(mode="json"),
            "retained_earnings": self.retained_earnings.model_dump(mode="json") if self.retained_earnings else None,
            "adjustment": self.adjustment.model_dump(mode="json") if self.adjustment else None,
            "nci_equity": self.nci_equity.model_dump(mode="json"),
            "fctr": self.fctr.model_dump(mode="json"),
            "fctr_oci": self.fctr_oci.model_dump(mode="json") if self.fctr_oci else None,
        }


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())).strip()


class COATargetResolver:
    """Resolves consolidation accounting targets against any uploaded Group COA."""

    _cache: Dict[str, ResolvedCOATargets] = {}
    _lock = threading.RLock()

    SYNTHETIC_SPECS: Dict[str, Tuple[List[str], str, str, str, str]] = {
        "goodwill": (
            ["A110301", "A110299", "A119901", "SYN_GW_01"],
            "Goodwill on Consolidation (Dynamically Configured — Step 5)",
            "Asset",
            "BS",
            "BS › Non-Current Assets › Goodwill on Consolidation (Dynamically Configured — Step 5)",
        ),
        "capital_reserve": (
            ["E210103", "E210399", "E219901", "SYN_CR_01"],
            "Capital Reserve on Consolidation (Dynamically Configured — Step 5)",
            "Equity",
            "BS",
            "BS › Equity › Other Equity › Capital Reserve on Consolidation (Dynamically Configured — Step 5)",
        ),
        "retained_earnings": (
            ["E210102", "E210299", "E219904", "SYN_RE_01"],
            "Pre-Acquisition Retained Earnings (Dynamically Configured — Step 5)",
            "Equity",
            "BS",
            "BS › Equity › Other Equity › Pre-Acquisition Retained Earnings (Dynamically Configured — Step 5)",
        ),
        "adjustment": (
            ["A119902", "A110999", "SYN_ADJ_01"],
            "Fair Value & PPA Adjustments (Dynamically Configured — Step 5)",
            "Asset",
            "BS",
            "BS › Non-Current Assets › Fair Value & PPA Adjustments (Dynamically Configured — Step 5)",
        ),
        "nci_equity": (
            ["E210301", "E219902", "SYN_NCI_01"],
            "Non-Controlling Interests (NCI) (Dynamically Configured — Step 5)",
            "Equity",
            "BS",
            "BS › Equity › Non-Controlling Interests (NCI) (Dynamically Configured — Step 5)",
        ),
        "fctr": (
            ["O620102", "E219903", "SYN_FCTR_01"],
            "Foreign Currency Translation Reserve (FCTR) (Dynamically Configured — Step 3 FX)",
            "Equity",
            "BS",
            "BS › Equity › Other Equity › Foreign Currency Translation Reserve (FCTR) (Dynamically Configured — Step 3 FX)",
        ),
    }

    @classmethod
    def clear_cache(cls) -> None:
        with cls._lock:
            cls._cache.clear()

    @classmethod
    def compute_coa_signature(cls, coa: ChartOfAccounts) -> str:
        parts = [
            f"{it.account_code}|{it.account_name}|{it.level_0_account or ''}|{it.account_type.value}"
            for it in coa.items.values()
        ]
        raw = "\n".join(parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    @classmethod
    def _collect_leaf_candidates(cls, coa: ChartOfAccounts) -> List[Dict[str, Any]]:
        """Collects all posting/leaf accounts from both level_0 items and hierarchy leaves."""
        tree = coa.get_hierarchy_tree()
        l0_meta: Dict[str, Dict[str, Any]] = tree.get("l0_to_meta") or {}
        ordered_codes: List[str] = []
        seen = set()

        for code in l0_meta.keys():
            if code not in seen:
                ordered_codes.append(code)
                seen.add(code)

        for item in coa.get_level_0_items():
            if item.account_code not in seen:
                ordered_codes.append(item.account_code)
                seen.add(item.account_code)

        # Also include canonical leaf posting codes (e.g. mhel E22000001..07 where
        # level_0_account is None and level_1 duplicates account_name)
        for item in coa.items.values():
            if item.account_code in seen:
                continue
            code_str = str(item.account_code or "").strip()
            if re.match(r"^[ALEIXO]\d{4,}$", code_str, re.IGNORECASE):
                ordered_codes.append(item.account_code)
                seen.add(item.account_code)

        candidates: List[Dict[str, Any]] = []
        for code in ordered_codes:
            item = coa.get_item(code)
            if not item:
                continue
            meta = l0_meta.get(code) or {}
            cls_val = meta.get("account_type") or item.account_type
            cls_str = cls_val.value if isinstance(cls_val, AccountClassification) else str(cls_val)
            stmt = meta.get("fs_statement") or (
                "PL" if cls_str in ("Income", "Expense") else "BS"
            )
            levels_path = list(meta.get("levels_path") or [])
            if not levels_path:
                lvls = item.get_levels_map()
                levels_path = [lvls[k] for k in sorted(lvls.keys(), reverse=True) if k > 0]
            disp_name = (item.level_0_account or item.account_name or code).strip()
            rollup_str = " › ".join([*levels_path, f"{code} - {disp_name}"]) if levels_path else f"{code} - {disp_name}"
            path_norm = _norm_text(" ".join(levels_path))
            is_oci = "other comprehensive" in path_norm or bool(re.search(r"\boci\b", path_norm)) or str(code).upper().startswith("O")
            candidates.append(
                {
                    "code": code,
                    "name": disp_name,
                    "raw_name": (item.account_name or disp_name).strip(),
                    "norm": _norm_text(disp_name),
                    "path_norm": path_norm,
                    "classification": cls_str,
                    "statement_type": stmt,
                    "is_oci": is_oci,
                    "rollup_path": rollup_str,
                }
            )
        return candidates

    @classmethod
    def _is_candidate_nature_valid(cls, concept: str, cand: Dict[str, Any]) -> bool:
        cls_str = (cand.get("classification") or "").lower()
        stmt = (cand.get("statement_type") or "BS").upper()
        name_norm = f" {cand.get('norm', '')} "
        path_norm = f" {cand.get('path_norm', '')} "

        if concept == "goodwill":
            if cls_str != "asset" or stmt != "BS":
                return False
            banned = (
                "impairment",
                "amortisation",
                "amortization",
                "accumulated",
                "write off",
                "writeoff",
                "reversal",
                "provision",
                "loss on",
                "gain on",
            )
            return not any(b in name_norm for b in banned)

        if concept == "capital_reserve":
            if cls_str != "equity" or stmt != "BS":
                return False
            if cand.get("is_oci"):
                return False
            if any(b in name_norm for b in ("redemption", "debenture", "revaluation")):
                return False
            return True

        if concept == "retained_earnings":
            if cls_str != "equity" or stmt != "BS":
                return False
            if cand.get("is_oci"):
                return False
            if any(b in name_norm for b in ("non controlling", "minority interest", " nci ", "share capital", "capital reserve", "securities premium", "fctr", "translation", "hedge reserve", "esop", "employee stock")):
                return False
            return True

        if concept == "nci_equity":
            if cls_str != "equity" or stmt != "BS":
                return False
            if "profit attributable" in name_norm or "profit for the year" in name_norm:
                return False
            return True

        if concept == "fctr":
            # Accept BS Equity or OCI Equity lines, never P&L realized FX gain/loss
            if cls_str == "equity":
                return True
            if cand.get("is_oci"):
                return True
            if stmt == "PL" and ("other comprehensive" in path_norm or str(cand.get("code", "")).upper().startswith("O")):
                return True
            return False

        if concept == "adjustment":
            return stmt == "BS" and cls_str in ("asset", "liability", "equity")

        return True

    @classmethod
    def _deterministic_match(
        cls,
        concept: str,
        candidates: List[Dict[str, Any]],
    ) -> Tuple[Optional[ResolvedCOATarget], Optional[ResolvedCOATarget]]:
        """Returns (primary_match, optional_oci_fctr_match) when unambiguous."""
        valid = [c for c in candidates if cls._is_candidate_nature_valid(concept, c)]
        if not valid:
            return None, None

        scored: List[Tuple[int, Dict[str, Any]]] = []
        oci_scored: List[Tuple[int, Dict[str, Any]]] = []

        for c in valid:
            n = f" {c['norm']} "
            p = f" {c['path_norm']} "
            score = 0

            if concept == "goodwill":
                if " goodwill " not in n:
                    continue
                score = 100
                if "goodwill on consolidation" in n:
                    score += 60
                elif "goodwill on acquisition" in n:
                    score += 55
                elif c["norm"] == "goodwill":
                    score += 50
                if "investment" in n and "goodwill" not in c["norm"].split()[0:2]:
                    score -= 20

            elif concept == "capital_reserve":
                if "capital reserve" not in n and "bargain purchase" not in n:
                    continue
                score = 100
                if "capital reserve on consolidation" in n or "capital reserve on acquisition" in n:
                    score += 60
                elif c["norm"] == "capital reserve" or c["norm"] == "capital reserves":
                    score += 50
                elif "bargain purchase" in n:
                    score += 45

            elif concept == "retained_earnings":
                if "retained earning" in n or "retained earnings" in n:
                    score = 130
                    if "acquisition" in n:
                        score += 40
                    elif "opening" in n or "accumulated" in n or "surplus" in n:
                        score += 20
                    elif "closing" in n:
                        score += 10
                elif "surplus in statement of profit" in n or "accumulated surplus" in n or "accumulated profit" in n:
                    score = 125
                elif "profit" in n and ("attributable to owners" in n or "owners" in n or "for the year" in n):
                    score = 115
                elif "general reserve" in n or "reserves and surplus" in n:
                    score = 95
                elif "retained" in p:
                    score = 90
                else:
                    continue

            elif concept == "adjustment":
                if "fair value" in n and ("adjustment" in n or "ppa" in n or "uplift" in n or "reserve" in n):
                    score = 130
                elif "purchase price allocation" in n or " ppa " in n:
                    score = 125
                else:
                    continue

            elif concept == "nci_equity":
                has_nci_token = (
                    "non controlling interest" in n
                    or "non controlling interests" in n
                    or "minority interest" in n
                    or " nci " in n
                )
                if not has_nci_token:
                    continue
                if "retained earning" in n or "reserves" in n:
                    score = 135
                elif c["norm"] in (
                    "non controlling interests",
                    "non controlling interest",
                    "minority interest",
                    "minority interests",
                    "nci",
                ):
                    score = 150
                elif "share capital" in n:
                    score = 110
                else:
                    score = 120
                # Prefer standalone Equity NCI section over nested miscellaneous line
                if "non controlling" in p or "minority" in p:
                    score += 5

            elif concept == "fctr":
                has_fctr = (
                    " fctr " in n
                    or " fcta " in n
                    or "foreign currency translation" in n
                    or "currency translation reserve" in n
                    or "currency translation difference" in n
                    or "translation reserve" in n
                    or ("translation" in n and ("exchange" in n or "currency" in n))
                )
                if not has_fctr:
                    continue
                is_bs_equity = (not c["is_oci"]) and c["statement_type"] == "BS" and "other comprehensive" not in p
                base_s = 120 if is_bs_equity else 95
                if "foreign currency translation reserve" in n:
                    base_s += 30
                elif "foreign currency translation differences" in n or "foreign currency translation difference" in n:
                    base_s += 25
                elif "fctr" in n or "fcta" in n:
                    base_s += 20
                if not is_bs_equity:
                    oci_scored.append((base_s, c))
                score = base_s

            if score > 0:
                scored.append((score, c))

        scored.sort(key=lambda x: (-x[0], x[1]["code"]))
        oci_scored.sort(key=lambda x: (-x[0], x[1]["code"]))

        oci_target: Optional[ResolvedCOATarget] = None
        if concept == "fctr" and oci_scored:
            top_oci = oci_scored[0][1]
            oci_target = ResolvedCOATarget(
                code=top_oci["code"],
                name=top_oci["name"],
                classification=top_oci["classification"],
                statement_type=top_oci["statement_type"],
                is_synthetic=False,
                resolution_method="DETERMINISTIC",
                confidence=1.0,
                reasoning=f"Matched OCI translation account {top_oci['code']} ({top_oci['name']})",
                rollup_path=top_oci["rollup_path"],
            )

        if not scored:
            return None, oci_target

        # Unambiguous deterministic win if top score clearly leads or there is only 1 candidate
        top_score, top_cand = scored[0]
        top_cands_meta = [
            {
                "account_code": c["code"],
                "account_name": c["name"],
                "confidence": round(min(1.0, max(0.55, s / max(top_score, 100))), 4),
                "reasoning": f"COA rule match in {c['classification']} ({c['path_norm'] or 'root'})",
            }
            for s, c in scored[:3]
        ]
        threshold = float(getattr(settings, "ai_confidence_threshold", 0.85) or 0.85)
        target = ResolvedCOATarget(
            code=top_cand["code"],
            name=top_cand["name"],
            classification=top_cand["classification"],
            statement_type=top_cand["statement_type"],
            is_synthetic=False,
            resolution_method="DETERMINISTIC",
            confidence=1.0,
            reasoning=f"Matched Group COA line {top_cand['code']} ({top_cand['name']})",
            rollup_path=top_cand["rollup_path"],
            candidates=top_cands_meta,
            needs_review=(1.0 < threshold),
            approved=(1.0 >= threshold),
        )
        return target, oci_target

    @classmethod
    def _build_synthetic_target(cls, concept: str, existing_codes: set[str]) -> ResolvedCOATarget:
        code_pool, name, cls_str, stmt, rollup = cls.SYNTHETIC_SPECS[concept]
        chosen_code = next((c for c in code_pool if c not in existing_codes), f"SYN_{concept.upper()}")
        return ResolvedCOATarget(
            code=chosen_code,
            name=name,
            classification=cls_str,
            statement_type=stmt,
            is_synthetic=True,
            resolution_method="SYNTHETIC",
            confidence=0.0,
            reasoning=f"Concept absent from uploaded COA; provisioned non-colliding new line {chosen_code} pending review.",
            rollup_path=rollup,
            candidates=[],
            needs_review=True,
            approved=False,
        )

    @classmethod
    def suggest_custom_line_item(
        cls,
        concept: str,
        coa: Optional[ChartOfAccounts] = None,
        existing_codes: Sequence[str] = (),
        use_ai: bool = True,
    ) -> ResolvedCOATarget:
        """Dynamically suggests code, natural financial statement description, and BS nature for '+ Add New Line Item'."""
        c_key = str(concept or "goodwill").strip().lower()
        if c_key not in cls.SYNTHETIC_SPECS:
            c_key = "goodwill"
        code_pool, _, default_cls, default_stmt, default_rollup = cls.SYNTHETIC_SPECS[c_key]
        taken = {str(x).strip() for x in (existing_codes or []) if str(x).strip()}
        if coa and getattr(coa, "items", None):
            taken.update(coa.items.keys())
        chosen_code = next((c for c in code_pool if c not in taken), f"SYN_{c_key.upper()}")

        det_defaults = {
            "goodwill": ("Goodwill on Consolidation", "Asset", "BS", "Non-Current Assets › Intangible Assets / Goodwill"),
            "capital_reserve": ("Capital Reserve on Bargain Purchase", "Equity", "BS", "Equity › Other Equity › Capital Reserve"),
            "retained_earnings": ("Pre-Acquisition Retained Earnings Elimination", "Equity", "BS", "Equity › Other Equity › Retained Earnings"),
            "adjustment": ("Fair Value & PPA Adjustments", "Asset", "BS", "Non-Current Assets › Fair Value & PPA Adjustments"),
            "nci_equity": ("Non-Controlling Interests (NCI)", "Equity", "BS", "Equity › Non-Controlling Interests"),
            "fctr": ("Foreign Currency Translation Reserve (FCTR)", "Equity", "BS", "Equity › Other Equity › FCTR"),
        }
        sug_name, sug_cls, sug_stmt, sug_section = det_defaults[c_key]
        sug_reason = f"Created new {sug_cls} line item under {sug_section}."
        res_method: Literal["DETERMINISTIC", "AI_AGENT", "SYNTHETIC"] = "AI_AGENT" if (use_ai and settings.validate_api_key_strict()) else "SYNTHETIC"

        if use_ai and settings.validate_api_key_strict():
            try:
                from google import genai
                sample_names = [
                    f"{it.account_code}: {it.level_0_account or it.account_name}"
                    for it in (list(coa.items.values())[:25] if (coa and getattr(coa, "items", None)) else [])
                ]
                prompt = (
                    "You are an IFRS / Ind AS consolidation specialist.\n"
                    f"Suggest a concise, executive-ready financial statement line item title and section for a NEW line item "
                    f"representing consolidation concept `{c_key}`.\n"
                    f"Existing Group COA sample style:\n" + ("\n".join(sample_names) if sample_names else "(minimal COA)") + "\n"
                    'Respond strictly as JSON: {"description": "...", "classification": "Asset|Equity", "section_hint": "...", "reasoning": "..."}'
                )
                client = genai.Client(api_key=settings.gemini_api_key)
                resp = client.models.generate_content(
                    model=settings.gemini_model,
                    contents=prompt,
                    config={"temperature": 0.0, "response_mime_type": "application/json"},
                )
                txt = (getattr(resp, "text", None) or "").strip()
                if txt.startswith("```"):
                    txt = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", txt, flags=re.DOTALL).strip()
                parsed = json.loads(txt) if txt else {}
                if isinstance(parsed, dict) and parsed.get("description"):
                    sug_name = str(parsed["description"]).strip()[:120]
                    cand_cls = str(parsed.get("classification") or sug_cls).strip().title()
                    if cand_cls in ("Asset", "Equity", "Liability"):
                        sug_cls = cand_cls
                    if parsed.get("section_hint"):
                        sug_section = str(parsed["section_hint"]).strip()
                    if parsed.get("reasoning"):
                        sug_reason = str(parsed["reasoning"]).strip()
                    res_method = "AI_AGENT"
            except Exception as exc:
                logger.debug("suggest_custom_line_item AI fallback for %s: %s", c_key, exc)

        return ResolvedCOATarget(
            code=chosen_code,
            name=sug_name,
            classification=sug_cls,
            statement_type=sug_stmt or default_stmt,
            is_synthetic=True,
            resolution_method=res_method if res_method in ("DETERMINISTIC", "AI_AGENT", "SYNTHETIC") else "SYNTHETIC",
            confidence=0.90 if res_method == "AI_AGENT" else 1.0,
            reasoning=sug_reason,
            rollup_path=f"{default_stmt} › {sug_section} › {chosen_code} - {sug_name}",
            candidates=[],
            needs_review=True,
            approved=False,
        )

    @classmethod
    def reconcile_translated_fctr_codes(
        cls,
        translated_tbs: Sequence[Any],
        coa: Optional[ChartOfAccounts],
        target_code: Optional[str] = None,
        target_name: Optional[str] = None,
        allow_custom_override: bool = False,
    ) -> int:
        """Unifies stale O620102/SYN_FCTR_01 FCTR plug rows onto the resolved COA FCTR account."""
        if not translated_tbs:
            return 0
        resolved_code = (target_code or "").strip()
        resolved_name = (target_name or "").strip()
        if (not resolved_code or not resolved_name) and coa and getattr(coa, "items", None):
            targets = cls.resolve_consolidation_targets(coa, use_ai=True)
            if targets.fctr and not targets.fctr.is_synthetic:
                resolved_code = targets.fctr.code
                resolved_name = targets.fctr.name
        elif not allow_custom_override and resolved_code in ("O620102", "SYN_FCTR_01", "E219903"):
            return 0

        if not resolved_code or (not allow_custom_override and resolved_code in ("O620102", "SYN_FCTR_01", "E219903")):
            return 0

        updated = 0
        stale_codes = {"O620102", "SYN_FCTR_01", "E219903"}
        for tb in translated_tbs:
            for row in (getattr(tb, "rows", None) or []):
                if getattr(row, "is_fctr_plug", False):
                    rc = str(getattr(row, "account_code", "") or "").strip()
                    if (allow_custom_override or rc in stale_codes) and rc != resolved_code:
                        row.account_code = resolved_code
                        if resolved_name:
                            row.account_description = resolved_name
                        updated += 1
            fctr_row = getattr(tb, "fctr_row", None)
            if fctr_row is not None and getattr(fctr_row, "is_fctr_plug", False):
                frc = str(getattr(fctr_row, "account_code", "") or "").strip()
                if (allow_custom_override or frc in stale_codes) and frc != resolved_code:
                    fctr_row.account_code = resolved_code
                    if resolved_name:
                        fctr_row.account_description = resolved_name
        return updated

    @classmethod
    def clear_cache(cls) -> None:
        with cls._lock:
            cls._cache.clear()

    @classmethod
    def _resolve_missing_via_ai(
        cls,
        missing_concepts: List[str],
        candidates: List[Dict[str, Any]],
    ) -> Dict[str, ResolvedCOATarget]:
        """Uses Gemini at temperature=0.0 to identify abbreviated/non-standard COA accounts."""
        if not missing_concepts or not settings.validate_api_key_strict():
            return {}

        try:
            from google import genai
        except Exception:
            return {}

        cand_by_code = {c["code"]: c for c in candidates}
        # Collect nature-valid options per missing concept (limit prompt size safely)
        concept_pools: Dict[str, List[Dict[str, Any]]] = {}
        for concept in missing_concepts:
            valid = [c for c in candidates if cls._is_candidate_nature_valid(concept, c)]
            if valid:
                concept_pools[concept] = valid[:60]

        if not concept_pools:
            return {}

        lines = []
        for concept, pool in concept_pools.items():
            lines.append(f"### Candidates for `{concept}`:")
            for c in pool:
                lines.append(f"- {c['code']}: {c['name']} [{c['classification']}/{c['statement_type']}] (Path: {c['path_norm'] or 'root'})")

        prompt = (
            "You are an IFRS / Ind AS consolidation accounting specialist.\n"
            "Identify whether any EXISTING Group Chart of Accounts line items correspond to the requested consolidation concepts.\n"
            "Account names may be abbreviated (e.g., FCTA, FX Translation Res, GW, Cap Res, MI, NCI, Ret Earn).\n"
            "STRICT RULES:\n"
            "1. Only select an account_code that literally exists in the respective concept's candidate list below.\n"
            "2. NEVER pick Goodwill Impairment or Amortisation as Goodwill.\n"
            "3. For FCTR, strongly prefer a Balance Sheet Equity reserve line over P&L/OCI if one exists.\n"
            "4. For retained_earnings, pick Retained Earnings on Acquisition, Opening/Closing Retained Earnings, or Reserves/Surplus attributable to owners.\n"
            "5. If NO candidate genuinely represents the concept, return null for that concept (do NOT force a wrong match).\n"
            "Respond strictly with JSON object keyed by concept name (`goodwill`, `capital_reserve`, `retained_earnings`, `nci_equity`, `fctr`), "
            "each value either null or {\"account_code\": \"...\", \"confidence\": 0.0..1.0, \"reasoning\": \"...\"}.\n\n"
            + "\n".join(lines)
        )

        try:
            client = genai.Client(api_key=settings.gemini_api_key)
            resp = client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config={"temperature": 0.0, "response_mime_type": "application/json"},
            )
            raw_text = (getattr(resp, "text", None) or "").strip()
            if not raw_text:
                return {}
            # Strip optional markdown code fences
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
            parsed = json.loads(raw_text)
        except Exception as exc:
            logger.warning("COATargetResolver Gemini disambiguation failed: %s", exc)
            return {}

        out: Dict[str, ResolvedCOATarget] = {}
        threshold = float(getattr(settings, "ai_confidence_threshold", 0.85) or 0.85)
        for concept in missing_concepts:
            entry = parsed.get(concept) if isinstance(parsed, dict) else None
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("account_code") or "").strip()
            cand = cand_by_code.get(code)
            if not cand or not cls._is_candidate_nature_valid(concept, cand):
                continue
            conf = float(entry.get("confidence") or 0.0)
            if conf > 1.0:
                conf = round(conf / 100.0, 4)
            if conf < 0.50:
                continue
            conf_r = round(min(1.0, conf), 4)
            reas = str(entry.get("reasoning") or f"Resolved semantically via AI agent to {cand['code']}")
            out[concept] = ResolvedCOATarget(
                code=cand["code"],
                name=cand["name"],
                classification=cand["classification"],
                statement_type=cand["statement_type"],
                is_synthetic=False,
                resolution_method="AI_AGENT",
                confidence=conf_r,
                reasoning=reas,
                rollup_path=cand["rollup_path"],
                candidates=[
                    {
                        "account_code": cand["code"],
                        "account_name": cand["name"],
                        "confidence": conf_r,
                        "reasoning": reas,
                    }
                ],
                needs_review=(conf_r < threshold),
                approved=(conf_r >= threshold),
            )
        return out

    @classmethod
    def resolve_consolidation_targets(
        cls,
        coa: ChartOfAccounts,
        use_ai: bool = True,
    ) -> ResolvedCOATargets:
        """Resolves goodwill, capital_reserve, nci_equity, and fctr against `coa`."""
        sig = cls.compute_coa_signature(coa)
        with cls._lock:
            cached = cls._cache.get(sig)
            if cached is not None:
                return cached

        candidates = cls._collect_leaf_candidates(coa)
        existing_codes = set(coa.items.keys())

        resolved_map: Dict[str, ResolvedCOATarget] = {}
        fctr_oci_target: Optional[ResolvedCOATarget] = None
        missing: List[str] = []

        for concept in ("goodwill", "capital_reserve", "retained_earnings", "adjustment", "nci_equity", "fctr"):
            det, oci_alt = cls._deterministic_match(concept, candidates)
            if concept == "fctr" and oci_alt is not None:
                fctr_oci_target = oci_alt
            if det is not None:
                resolved_map[concept] = det
            else:
                missing.append(concept)

        if missing and use_ai:
            ai_hits = cls._resolve_missing_via_ai(missing, candidates)
            for concept, target in ai_hits.items():
                resolved_map[concept] = target

        for concept in ("goodwill", "capital_reserve", "retained_earnings", "adjustment", "nci_equity", "fctr"):
            if concept not in resolved_map:
                resolved_map[concept] = cls._build_synthetic_target(concept, existing_codes)

        bundle = ResolvedCOATargets(
            goodwill=resolved_map["goodwill"],
            capital_reserve=resolved_map["capital_reserve"],
            retained_earnings=resolved_map["retained_earnings"],
            adjustment=resolved_map["adjustment"],
            nci_equity=resolved_map["nci_equity"],
            fctr=resolved_map["fctr"],
            fctr_oci=fctr_oci_target,
            coa_signature=sig,
        )
        # Only cache full AI-eligible result so offline -> keyed upgrades always re-evaluate cleanly
        if use_ai or not missing:
            with cls._lock:
                cls._cache[sig] = bundle
        return bundle
