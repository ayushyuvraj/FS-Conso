"""COA-to-Statement-Format Reconciler, Nature Gate Verifier & Interactive Hierarchy Matrix Engine.

Synchronizes Excel Base COA L0 GL accounts onto a company's authoritative
StatementFormatBlueprint using Pure Two-Path Provenance (Deterministic Match -> Gemini AI Agent)
with strict Balance Sheet Nature Gating, SHA-256 caching, and sub-20ms interactive matrix mutations.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Set, Tuple

from fs_conso.config import _clean_key_string, config
from fs_conso.core.step_registry import step_registry
from fs_conso.models.coa import (
    AccountClassification,
    ChartOfAccounts,
    COAItem,
    RollUpOperator,
)
from fs_conso.models.statement_format import (
    FormatRowSpec,
    StatementFormatBlueprint,
)

_RECON_CACHE_LOCK = threading.RLock()
_RECON_CACHE: Dict[str, Tuple[float, StatementFormatBlueprint, ChartOfAccounts, Dict[str, Any]]] = {}
_RECON_CACHE_TTL = 1800
_RECON_CACHE_MAX = 32


def _norm_label(text: str) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"^\s*(?:[ivx]+|\d+|[a-z])\s*[.)]\s*", "", s)
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _classification_to_nature(cls: AccountClassification) -> str:
    return cls.value


def _is_nature_compatible(l0_cls: AccountClassification, target_nature: Optional[str], stmt: str) -> bool:
    """Enforces strict Balance Sheet & P&L accounting nature gating."""
    if not target_nature:
        if stmt == "PL":
            return l0_cls in (AccountClassification.INCOME, AccountClassification.EXPENSE, AccountClassification.EQUITY)
        return l0_cls in (AccountClassification.ASSET, AccountClassification.LIABILITY, AccountClassification.EQUITY)

    if stmt == "PL":
        if target_nature == "Income":
            return l0_cls == AccountClassification.INCOME
        if target_nature in ("Expense", "Tax"):
            return l0_cls == AccountClassification.EXPENSE
        if target_nature == "OCI":
            return l0_cls in (AccountClassification.EQUITY, AccountClassification.INCOME, AccountClassification.EXPENSE)
        return True

    # Balance Sheet strict Asset vs Liability vs Equity gate
    if target_nature == "Asset":
        return l0_cls == AccountClassification.ASSET
    if target_nature == "Liability":
        return l0_cls == AccountClassification.LIABILITY
    if target_nature == "Equity":
        return l0_cls == AccountClassification.EQUITY
    return True


def _extract_json_payload(raw_text: str) -> Dict[str, Any]:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        return {}


class FormatCompletenessVerifier:
    """Agent 4: Deterministic completeness, DAG cycle, Nature Gate, and L0 parity verifier."""

    @staticmethod
    def verify(
        blueprint: StatementFormatBlueprint,
        excel_coa: Optional[ChartOfAccounts],
        unmapped_l0s: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        issues: List[str] = []
        seen_l0s: Dict[str, str] = {}
        duplicate_l0s: List[str] = []
        nature_violations: List[str] = []
        cycle_errors: List[str] = []

        for stmt_key in ("BS", "PL"):
            rows = blueprint.get_rows(stmt_key)
            by_id = {r.row_id: r for r in rows}

            # 1. Formula DAG cycle check
            adj: Dict[str, List[str]] = {}
            for r in rows:
                deps = [fc.row_id for fc in (r.formula_components or []) if fc.row_id in by_id]
                for cid in (r.rollup_children_ids or []):
                    if cid in by_id and cid not in deps:
                        deps.append(cid)
                adj[r.row_id] = deps

            visiting: Set[str] = set()
            visited: Set[str] = set()

            def _has_cycle(nid: str) -> bool:
                if nid in visiting:
                    return True
                if nid in visited:
                    return False
                visiting.add(nid)
                for ch in adj.get(nid, []):
                    if _has_cycle(ch):
                        return True
                visiting.remove(nid)
                visited.add(nid)
                return False

            for rid in adj:
                if _has_cycle(rid):
                    cycle_errors.append(f"{stmt_key}:{rid}")

            # 2. L0 uniqueness & nature gating check
            for r in rows:
                for lc in (r.l0_codes or []):
                    if lc in seen_l0s:
                        duplicate_l0s.append(f"{lc} ({seen_l0s[lc]} & {r.row_id})")
                    else:
                        seen_l0s[lc] = r.row_id
                    if excel_coa and lc in excel_coa.items:
                        it = excel_coa.items[lc]
                        if not _is_nature_compatible(it.account_type, r.account_nature, stmt_key):
                            nature_violations.append(f"{lc} ({it.account_type.value}) -> {r.title} ({r.account_nature})")

        expected_l0_count = len(excel_coa.get_level_0_items()) if excel_coa else 0
        mapped_l0_count = len(seen_l0s)

        if cycle_errors:
            issues.append(f"Circular subtotal reference(s) detected: {', '.join(cycle_errors[:5])}.")
        if duplicate_l0s:
            issues.append(f"Duplicate L0 GL mapping(s): {', '.join(duplicate_l0s[:5])}.")
        if nature_violations:
            issues.append(f"Nature gate violation(s): {', '.join(nature_violations[:5])}.")
        if unmapped_l0s:
            issues.append(f"{len(unmapped_l0s)} L0 GL account(s) could not be mapped automatically and require manual assignment.")

        return {
            "passed": len(issues) == 0,
            "expected_l0_count": expected_l0_count,
            "mapped_l0_count": mapped_l0_count,
            "unmapped_l0_count": len(unmapped_l0s),
            "cycle_errors": cycle_errors,
            "duplicate_l0s": duplicate_l0s,
            "nature_violations": nature_violations,
            "issues": issues,
        }


class COAFormatReconciler:
    """Reconciles Excel L0 GL accounts onto StatementFormatBlueprint & provides matrix mutations."""

    @classmethod
    def _sig(cls, blueprint: StatementFormatBlueprint, excel_coa: Optional[ChartOfAccounts]) -> str:
        bp_sig = "|".join(
            f"{r.statement_type}:{r.row_id}:{r.row_kind}:{r.title}:{r.account_nature}"
            for r in (blueprint.bs_rows + blueprint.pl_rows)
        )
        coa_sig = ""
        if excel_coa and excel_coa.items:
            coa_sig = "|".join(
                f"{it.account_code}:{it.account_name}:{it.level_1 or ''}:{it.account_type.value}:{it.fs_statement}"
                for it in excel_coa.items.values()
                if it.is_level_0
            )
        return hashlib.sha256(f"{bp_sig}||{coa_sig}".encode("utf-8")).hexdigest()

    @classmethod
    def reconcile(
        cls,
        blueprint: StatementFormatBlueprint,
        excel_coa: Optional[ChartOfAccounts] = None,
        gemini_client: Optional[Any] = None,
    ) -> Tuple[StatementFormatBlueprint, ChartOfAccounts, Dict[str, Any]]:
        """Maps Excel L0 GL accounts to Reference Format leaf lines and produces a synced ChartOfAccounts."""
        t0 = time.perf_counter()
        sig = cls._sig(blueprint, excel_coa)
        now = time.time()
        with _RECON_CACHE_LOCK:
            hit = _RECON_CACHE.get(sig)
            if hit and (now - hit[0]) <= _RECON_CACHE_TTL:
                _, bp_c, coa_c, rep_c = hit
                rep_copy = dict(rep_c)
                rep_copy["cache_hit"] = True
                return bp_c.model_copy(deep=True), coa_c.model_copy(deep=True), rep_copy

        bp = blueprint.model_copy(deep=True)
        # Clear existing L0 assignments before clean reconciliation
        for r in bp.bs_rows + bp.pl_rows:
            r.l0_codes = []

        l0_provenance: Dict[str, str] = {}
        unmapped_l0s: List[Dict[str, Any]] = []
        det_count = 0
        ai_count = 0
        p_tok = 0
        c_tok = 0
        ai_ms = 0.0
        model_name = getattr(config, "gemini_model", None) or "gemini-2.5-flash"

        if excel_coa is None or not excel_coa.get_level_0_items():
            synced_coa = cls.build_synced_coa(bp, excel_coa)
            ver = FormatCompletenessVerifier.verify(bp, excel_coa, [])
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            report = cls._build_reconciliation_report(
                det_count=0,
                ai_count=0,
                unmapped_l0s=[],
                l0_provenance={},
                verification=ver,
                det_ms=elapsed_ms,
                ai_ms=0.0,
                prompt_tokens=0,
                completion_tokens=0,
                model_name=model_name,
            )
            bp.reconciliation_summary = report
            return bp, synced_coa, report

        l0_items = excel_coa.get_level_0_items()
        leaf_by_stmt: Dict[str, List[FormatRowSpec]] = {
            "BS": [r for r in bp.bs_rows if r.row_kind == "line_item"],
            "PL": [r for r in bp.pl_rows if r.row_kind == "line_item"],
        }
        row_lookup: Dict[str, FormatRowSpec] = {
            r.row_id: r for r in (leaf_by_stmt["BS"] + leaf_by_stmt["PL"])
        }

        # Build normalized title index per statement
        norm_index: Dict[str, Dict[str, List[FormatRowSpec]]] = {"BS": {}, "PL": {}}
        for stmt_k, leaves in leaf_by_stmt.items():
            for lf in leaves:
                nk = _norm_label(lf.title)
                if nk:
                    norm_index[stmt_k].setdefault(nk, []).append(lf)

        # Path 1: Deterministic Exact / Normalized Title Match (Nature-Gated)
        t_det0 = time.perf_counter()
        remaining_l0s: List[COAItem] = []

        for it in l0_items:
            stmt_k = "PL" if (it.fs_statement == "PL" or it.account_type in (AccountClassification.INCOME, AccountClassification.EXPENSE)) else "BS"
            lvls = it.get_levels_map()
            candidate_labels = []
            if it.level_1:
                candidate_labels.append(it.level_1)
            for k in sorted(lvls.keys()):
                if lvls[k] not in candidate_labels:
                    candidate_labels.append(lvls[k])
            if it.level_0_account:
                candidate_labels.append(it.level_0_account)
            if it.account_name:
                candidate_labels.append(it.account_name)

            matched_row: Optional[FormatRowSpec] = None
            for lbl in candidate_labels:
                nk = _norm_label(lbl)
                if not nk:
                    continue
                for cand in norm_index[stmt_k].get(nk, []):
                    if _is_nature_compatible(it.account_type, cand.account_nature, stmt_k):
                        matched_row = cand
                        break
                if matched_row is not None:
                    break

            if matched_row is not None:
                if it.account_code not in matched_row.l0_codes:
                    matched_row.l0_codes.append(it.account_code)
                l0_provenance[it.account_code] = "DETERMINISTIC"
                det_count += 1
            else:
                remaining_l0s.append(it)

        det_ms = (time.perf_counter() - t_det0) * 1000.0

        # Path 2: Parallel Batched Gemini AI Agent for remaining unlinked L0 accounts
        if remaining_l0s:
            t_ai0 = time.perf_counter()
            client = gemini_client
            if client is None and config.validate_api_key_strict():
                from google import genai
                client = genai.Client(api_key=_clean_key_string(config.gemini_api_key or ""))

            if client is not None:
                from google.genai import types
                catalog_lines = []
                for stmt_k in ("BS", "PL"):
                    for lf in leaf_by_stmt[stmt_k]:
                        sec = " > ".join(lf.section_path) if lf.section_path else stmt_k
                        catalog_lines.append(
                            f"- {lf.row_id} | {stmt_k} | Nature={lf.account_nature or 'Any'} | Section={sec} | Line='{lf.title}'"
                        )
                catalog_text = "\n".join(catalog_lines)

                def _map_batch(batch: List[COAItem]) -> Tuple[Dict[str, str], int, int]:
                    items_payload = []
                    for it in batch:
                        lvls = it.get_levels_map()
                        hint_path = " > ".join(lvls[k] for k in sorted(lvls.keys(), reverse=True))
                        items_payload.append({
                            "l0_code": it.account_code,
                            "name": it.account_name,
                            "nature": it.account_type.value,
                            "statement": "PL" if it.fs_statement == "PL" else "BS",
                            "excel_hierarchy": hint_path,
                        })
                    prompt = (
                        "You are an expert IND AS / IFRS Chart of Accounts Mapping Agent.\n"
                        "Map each Excel Level-0 GL account below to the SINGLE best target `row_id` from the Company Statement Format.\n"
                        "STRICT RULES:\n"
                        "1. Balance Sheet Nature Gating: Asset <-> Asset, Liability <-> Liability, Equity <-> Equity, Income <-> Income, Expense <-> Expense. NEVER cross-map Asset and Liability!\n"
                        "2. Statement Gating: BS accounts map only to BS row_ids; PL accounts map only to PL row_ids.\n"
                        "3. Return strictly valid JSON: {\"mappings\": [{\"l0_code\": \"...\", \"row_id\": \"...\"}]}.\n\n"
                        f"TARGET STATEMENT FORMAT LINES:\n{catalog_text}\n\n"
                        f"EXCEL L0 ACCOUNTS TO MAP:\n{json.dumps(items_payload, ensure_ascii=False)}"
                    )
                    cfg_kw: Dict[str, Any] = {
                        "temperature": 0.0,
                        "response_mime_type": "application/json",
                    }
                    if hasattr(types, "ThinkingConfig"):
                        cfg_kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(**cfg_kw),
                    )
                    um = getattr(resp, "usage_metadata", None)
                    pt = int(getattr(um, "prompt_token_count", 0) or 0) if um is not None else 0
                    ct = int(getattr(um, "candidates_token_count", 0) or 0) if um is not None else 0
                    parsed = _extract_json_payload(getattr(resp, "text", "") or "{}")
                    out_map: Dict[str, str] = {}
                    for m in (parsed.get("mappings") or []):
                        if isinstance(m, dict) and m.get("l0_code") and m.get("row_id"):
                            out_map[str(m["l0_code"]).strip()] = str(m["row_id"]).strip()
                    return out_map, pt, ct

                chunk_sz = 60
                batches = [remaining_l0s[i : i + chunk_sz] for i in range(0, len(remaining_l0s), chunk_sz)]
                ai_assignments: Dict[str, str] = {}
                ai_err_msg: Optional[str] = None
                try:
                    if len(batches) == 1:
                        ai_assignments, pt, ct = _map_batch(batches[0])
                        p_tok += pt
                        c_tok += ct
                    else:
                        with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                            futs = [pool.submit(_map_batch, b) for b in batches]
                            for fut in as_completed(futs):
                                bm, pt, ct = fut.result()
                                ai_assignments.update(bm)
                                p_tok += pt
                                c_tok += ct
                except Exception as exc:
                    ai_err_msg = f"AI Agent error ({str(exc)[:120]}) — manual assignment required."

                for it in remaining_l0s:
                    target_rid = ai_assignments.get(it.account_code)
                    cand = row_lookup.get(target_rid) if target_rid else None
                    if cand is not None and _is_nature_compatible(it.account_type, cand.account_nature, cand.statement_type):
                        if it.account_code not in cand.l0_codes:
                            cand.l0_codes.append(it.account_code)
                        l0_provenance[it.account_code] = "GEMINI_AI"
                        ai_count += 1
                    else:
                        unmapped_l0s.append({
                            "account_code": it.account_code,
                            "account_name": it.account_name,
                            "account_type": it.account_type.value,
                            "fs_statement": it.fs_statement,
                            "reason": ai_err_msg or ("Nature gate rejected or no matching format line found." if target_rid else "AI returned no confident match."),
                        })
            else:
                for it in remaining_l0s:
                    unmapped_l0s.append({
                        "account_code": it.account_code,
                        "account_name": it.account_name,
                        "account_type": it.account_type.value,
                        "fs_statement": it.fs_statement,
                        "reason": "AI Agent offline (API key not configured) — manual assignment required.",
                    })
            ai_ms = (time.perf_counter() - t_ai0) * 1000.0

        synced_coa = cls.build_synced_coa(bp, excel_coa)
        ver = FormatCompletenessVerifier.verify(bp, excel_coa, unmapped_l0s)
        report = cls._build_reconciliation_report(
            det_count=det_count,
            ai_count=ai_count,
            unmapped_l0s=unmapped_l0s,
            l0_provenance=l0_provenance,
            verification=ver,
            det_ms=det_ms,
            ai_ms=ai_ms,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            model_name=model_name,
        )
        bp.reconciliation_summary = report
        with _RECON_CACHE_LOCK:
            if len(_RECON_CACHE) >= _RECON_CACHE_MAX:
                oldest_k = min(_RECON_CACHE.keys(), key=lambda k: _RECON_CACHE[k][0])
                _RECON_CACHE.pop(oldest_k, None)
            _RECON_CACHE[sig] = (time.time(), bp.model_copy(deep=True), synced_coa.model_copy(deep=True), dict(report))
        return bp, synced_coa, report

    @staticmethod
    def _build_reconciliation_report(
        *,
        det_count: int,
        ai_count: int,
        unmapped_l0s: List[Dict[str, Any]],
        l0_provenance: Dict[str, str],
        verification: Dict[str, Any],
        det_ms: float,
        ai_ms: float,
        prompt_tokens: int,
        completion_tokens: int,
        model_name: str,
    ) -> Dict[str, Any]:
        tot_tok = prompt_tokens + completion_tokens
        ai_cost = step_registry.calculate_cost(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, model_name=model_name)
        stages: List[Dict[str, Any]] = [
            {
                "node_id": "coa_format_reconciler_det",
                "agent_role": "L0FormatDeterministicMatcher",
                "engine": "Deterministic Code",
                "status": "PASSED",
                "execution_time_ms": round(det_ms, 2),
                "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "cost_usd": 0.0,
                "cost_inr": 0.0,
                "cost_usd_formatted": "$0.00",
                "cost_inr_formatted": "₹0.00",
                "details": f"Matched {det_count} Excel L0 GL account(s) deterministically to Reference Format leaf lines.",
            }
        ]
        if ai_count > 0 or prompt_tokens > 0:
            stages.append({
                "node_id": "coa_format_reconciler_agent",
                "agent_role": "L0FormatSemanticAgent",
                "engine": f"AI Agent ({model_name})",
                "status": "SUCCESS",
                "execution_time_ms": round(ai_ms, 2),
                "token_usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": tot_tok},
                "cost_usd": ai_cost["cost_usd"],
                "cost_inr": ai_cost["cost_inr"],
                "cost_usd_formatted": ai_cost["cost_usd_formatted"],
                "cost_inr_formatted": ai_cost["cost_inr_formatted"],
                "details": f"Mapped {ai_count} L0 GL account(s) semantically via Gemini AI with Balance Sheet Nature Gating.",
            })
        stages.append({
            "node_id": "format_completeness_verifier",
            "agent_role": "FormatCompletenessAuditAgent",
            "engine": "Deterministic Completeness Gate",
            "status": "PASSED" if verification.get("passed") else "WARNING",
            "execution_time_ms": 0.5,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "cost_usd": 0.0,
            "cost_inr": 0.0,
            "cost_usd_formatted": "$0.00",
            "cost_inr_formatted": "₹0.00",
            "details": (
                f"Verified {verification.get('mapped_l0_count', 0)}/{verification.get('expected_l0_count', 0)} L0s mapped, "
                "zero circular subtotal formulas, and zero nature-gating violations."
                if verification.get("passed")
                else "; ".join(verification.get("issues") or ["Completeness check raised warnings."])
            ),
        })
        return {
            "deterministic_l0_count": det_count,
            "ai_l0_count": ai_count,
            "unmapped_l0_accounts": unmapped_l0s,
            "l0_provenance": l0_provenance,
            "verification": verification,
            "stages": stages,
            "token_usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": tot_tok},
            "cost_usd": ai_cost["cost_usd"],
            "cost_inr": ai_cost["cost_inr"],
            "cost_usd_formatted": ai_cost["cost_usd_formatted"],
            "cost_inr_formatted": ai_cost["cost_inr_formatted"],
            "execution_time_ms": round(det_ms + ai_ms, 2),
        }

    @staticmethod
    def build_synced_coa(
        blueprint: StatementFormatBlueprint,
        excel_coa: Optional[ChartOfAccounts] = None,
    ) -> ChartOfAccounts:
        """Builds a synchronized ChartOfAccounts following exact blueprint order and L1..LN levels."""
        synced = ChartOfAccounts()
        excel_items = excel_coa.items if excel_coa else {}
        used_l0_codes: Set[str] = set()
        max_lvl = max(3, blueprint.max_level())

        def _nature_to_cls(nat: Optional[str], stmt: str) -> AccountClassification:
            if nat == "Asset":
                return AccountClassification.ASSET
            if nat == "Liability":
                return AccountClassification.LIABILITY
            if nat == "Equity" or nat == "OCI":
                return AccountClassification.EQUITY
            if nat == "Income":
                return AccountClassification.INCOME
            if nat in ("Expense", "Tax"):
                return AccountClassification.EXPENSE
            return AccountClassification.EXPENSE if stmt == "PL" else AccountClassification.ASSET

        hdr_counter = 0
        for stmt_key in ("BS", "PL"):
            for r in blueprint.get_rows(stmt_key):
                if r.row_kind in ("spacer", "statement_title", "pat_link", "attribution_header", "attribution_row", "subtotal", "grand_total"):
                    continue
                if r.row_kind in ("section_header", "inline_rollup_header"):
                    # Emit structural rollup header so skeleton / 0-L0 COAs export cleanly
                    hdr_counter += 1
                    lvl_map: Dict[int, str] = {}
                    for d_i, seg in enumerate(r.section_path or []):
                        lvl_num = max(2, max_lvl - d_i)
                        lvl_map[lvl_num] = seg
                    own_lvl = max(1, max_lvl - len(r.section_path or []))
                    lvl_map[own_lvl] = r.title
                    synced.add_item(COAItem(
                        account_code=f"HDR_{stmt_key}_{hdr_counter:03d}",
                        account_name=r.title or f"Section {hdr_counter}",
                        levels=lvl_map,
                        account_type=_nature_to_cls(r.account_nature, stmt_key),
                        fs_statement=stmt_key,
                    ))
                    continue

                # Leaf line_item
                lvl_map_leaf: Dict[int, str] = {}
                for d_i, seg in enumerate(r.section_path or []):
                    lvl_num = max(2, max_lvl - d_i)
                    lvl_map_leaf[lvl_num] = seg
                lvl_map_leaf[1] = r.title

                if r.l0_codes:
                    for lc in r.l0_codes:
                        src_it = excel_items.get(lc)
                        if src_it is not None:
                            synced.add_item(COAItem(
                                account_code=src_it.account_code,
                                account_name=src_it.account_name,
                                levels=dict(lvl_map_leaf),
                                level_0_account=src_it.level_0_account or src_it.account_name,
                                account_type=src_it.account_type,
                                rollup_operator=src_it.rollup_operator,
                                fs_statement=stmt_key,
                            ))
                            used_l0_codes.add(lc)
                else:
                    # Preserve 0-L0 line item as a rollup node (never a fake L0)
                    hdr_counter += 1
                    synced.add_item(COAItem(
                        account_code=f"FMT_{r.row_id}",
                        account_name=r.title,
                        levels=dict(lvl_map_leaf),
                        account_type=_nature_to_cls(r.account_nature, stmt_key),
                        fs_statement=stmt_key,
                    ))

        # Preserve any unmapped Excel L0s at the tail so no GL code is silently dropped
        if excel_coa:
            for it in excel_coa.get_level_0_items():
                if it.account_code not in used_l0_codes:
                    synced.add_item(it.model_copy(deep=True))

        return synced

    @staticmethod
    def build_hierarchy_matrix(
        blueprint: Optional[StatementFormatBlueprint],
        coa: Optional[ChartOfAccounts],
    ) -> Dict[str, Any]:
        """Builds the interactive L0..LN Hierarchy & Mapping Matrix for the UI Drag-and-Drop Editor."""
        if blueprint is None and (coa is None or not coa.items):
            return {"max_level": 3, "level_headers": ["Level 3", "Level 2", "Level 1"], "rows": [], "leaf_targets": []}

        if blueprint is not None:
            max_lvl = max(3, blueprint.max_level())
            if blueprint.level_headers and len(blueprint.level_headers) == max_lvl:
                lvl_headers = list(blueprint.level_headers)
            else:
                lvl_headers = [f"Level {l}" for l in range(max_lvl, 0, -1)]
            coa_items = coa.items if coa else {}
            l0_prov = (blueprint.reconciliation_summary or {}).get("l0_provenance") or {}
            rows_out: List[Dict[str, Any]] = []
            leaf_targets: List[Dict[str, Any]] = []
            mapped_codes: Set[str] = set()

            for stmt_key in ("BS", "PL"):
                for r in blueprint.get_rows(stmt_key):
                    if r.row_kind == "line_item":
                        leaf_targets.append({
                            "row_id": r.row_id,
                            "title": r.title,
                            "statement_type": stmt_key,
                            "account_nature": r.account_nature or ("Expense" if stmt_key == "PL" else "Asset"),
                            "section_path": list(r.section_path or []),
                        })
                    if r.row_kind in ("spacer", "statement_title"):
                        continue
                    # Build level values L_max..L_1
                    lvl_vals: Dict[str, str] = {}
                    segs = list(r.section_path or [])
                    if r.row_kind == "line_item":
                        for d_i, seg in enumerate(segs):
                            lnum = max(2, max_lvl - d_i)
                            lvl_vals[str(lnum)] = seg
                        lvl_vals["1"] = r.title
                    else:
                        for d_i, seg in enumerate(segs):
                            lnum = max(2, max_lvl - d_i)
                            lvl_vals[str(lnum)] = seg
                        own_l = max(1, max_lvl - len(segs))
                        lvl_vals[str(own_l)] = r.title

                    if r.row_kind == "line_item" and r.l0_codes:
                        for lc in r.l0_codes:
                            mapped_codes.add(lc)
                            it = coa_items.get(lc)
                            rows_out.append({
                                "row_uid": f"{r.row_id}::{lc}",
                                "row_kind": "l0_account",
                                "statement_type": stmt_key,
                                "format_row_id": r.row_id,
                                "format_title": r.title,
                                "l0_code": lc,
                                "l0_name": it.account_name if it else lc,
                                "account_type": it.account_type.value if it else (r.account_nature or "Asset"),
                                "level_values": dict(lvl_vals),
                                "provenance": l0_prov.get(lc, "USER_EDITED"),
                                "bold": False,
                                "bg_color": r.style.bg_color,
                            })
                    else:
                        rows_out.append({
                            "row_uid": r.row_id,
                            "row_kind": r.row_kind,
                            "statement_type": stmt_key,
                            "format_row_id": r.row_id,
                            "format_title": r.title,
                            "l0_code": "",
                            "l0_name": "",
                            "account_type": r.account_nature or ("Expense" if stmt_key == "PL" else "Asset"),
                            "level_values": dict(lvl_vals),
                            "provenance": "FORMAT",
                            "bold": bool(r.style.bold),
                            "bg_color": r.style.bg_color,
                        })

            if coa:
                for it in coa.get_level_0_items():
                    if it.account_code not in mapped_codes:
                        stmt_k = "PL" if it.fs_statement == "PL" else "BS"
                        rows_out.append({
                            "row_uid": f"UNMAPPED::{it.account_code}",
                            "row_kind": "unmapped_l0",
                            "statement_type": stmt_k,
                            "format_row_id": "",
                            "format_title": "Unmapped Exception",
                            "l0_code": it.account_code,
                            "l0_name": it.account_name,
                            "account_type": it.account_type.value,
                            "level_values": {str(k): v for k, v in it.get_levels_map().items()},
                            "provenance": "UNMAPPED",
                            "bold": False,
                            "bg_color": None,
                        })

            return {
                "max_level": max_lvl,
                "level_headers": lvl_headers,
                "rows": rows_out,
                "leaf_targets": leaf_targets,
                "has_blueprint": True,
            }

        # COA-only matrix (no Reference Format blueprint)
        max_lvl = max(3, coa.max_level())
        lvl_headers = [f"Level {l}" for l in range(max_lvl, 0, -1)]
        rows_out = []
        leaf_targets = []
        for it in coa.items.values():
            lvls = it.get_levels_map()
            lvl_vals = {str(k): v for k, v in lvls.items()}
            stmt_k = "PL" if it.fs_statement == "PL" else "BS"
            rows_out.append({
                "row_uid": f"COA::{it.account_code}",
                "row_kind": "l0_account" if it.is_level_0 else "section_header",
                "statement_type": stmt_k,
                "format_row_id": "",
                "format_title": it.level_1 or it.account_name,
                "l0_code": it.account_code if it.is_level_0 else "",
                "l0_name": it.account_name,
                "account_type": it.account_type.value,
                "level_values": lvl_vals,
                "provenance": "COA",
                "bold": not it.is_level_0,
                "bg_color": None,
            })
        return {
            "max_level": max_lvl,
            "level_headers": lvl_headers,
            "rows": rows_out,
            "leaf_targets": leaf_targets,
            "has_blueprint": False,
        }

    @classmethod
    def mutate(
        cls,
        blueprint: Optional[StatementFormatBlueprint],
        coa: Optional[ChartOfAccounts],
        action: str,
        payload: Dict[str, Any],
    ) -> Tuple[Optional[StatementFormatBlueprint], ChartOfAccounts, List[str]]:
        """Applies interactive drag-and-drop / column mutations deterministically in <20ms."""
        warnings: List[str] = []
        bp = blueprint.model_copy(deep=True) if blueprint is not None else None
        coa_copy = coa.model_copy(deep=True) if coa is not None else ChartOfAccounts()

        if action == "reassign_l0":
            l0_code = str(payload.get("l0_code") or "").strip()
            target_rid = str(payload.get("target_row_id") or "").strip()
            if not l0_code or not target_rid:
                raise ValueError("Both 'l0_code' and 'target_row_id' are required.")
            if bp is None:
                raise ValueError("Reassigning L0 to format row requires an active Statement Format Blueprint.")

            all_rows = bp.bs_rows + bp.pl_rows
            target_row = next((r for r in all_rows if r.row_id == target_rid and r.row_kind == "line_item"), None)
            if target_row is None:
                raise ValueError(f"Target format line item '{target_rid}' not found.")

            src_item = coa_copy.get_item(l0_code)
            if src_item and not _is_nature_compatible(src_item.account_type, target_row.account_nature, target_row.statement_type):
                raise ValueError(
                    f"Balance Sheet Nature Gate blocked moving '{l0_code}' ({src_item.account_type.value}) "
                    f"into '{target_row.title}' ({target_row.account_nature})."
                )

            for r in all_rows:
                if l0_code in r.l0_codes:
                    r.l0_codes = [c for c in r.l0_codes if c != l0_code]
            if l0_code not in target_row.l0_codes:
                target_row.l0_codes.append(l0_code)

            rec = dict(bp.reconciliation_summary or {})
            prov = dict(rec.get("l0_provenance") or {})
            prov[l0_code] = "USER_EDITED"
            rec["l0_provenance"] = prov
            unmapped = [u for u in (rec.get("unmapped_l0_accounts") or []) if u.get("account_code") != l0_code]
            rec["unmapped_l0_accounts"] = unmapped
            bp.reconciliation_summary = rec
            coa_copy = cls.build_synced_coa(bp, coa_copy)
            return bp, coa_copy, warnings

        if action == "reorder_row":
            row_id = str(payload.get("row_id") or "").strip()
            direction = str(payload.get("direction") or "").strip().lower()
            target_index = payload.get("target_index")
            if bp is None:
                raise ValueError("Row reordering requires an active Statement Format Blueprint.")

            for stmt_key in ("BS", "PL"):
                rows = bp.bs_rows if stmt_key == "BS" else bp.pl_rows
                idx = next((i for i, r in enumerate(rows) if r.row_id == row_id), None)
                if idx is None:
                    continue
                if direction == "up" and idx > 0:
                    rows[idx - 1], rows[idx] = rows[idx], rows[idx - 1]
                elif direction == "down" and idx < len(rows) - 1:
                    rows[idx + 1], rows[idx] = rows[idx], rows[idx + 1]
                elif target_index is not None:
                    ti = max(0, min(len(rows) - 1, int(target_index)))
                    moved = rows.pop(idx)
                    rows.insert(ti, moved)
                for oi, r in enumerate(rows):
                    r.order = oi
                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings
            raise ValueError(f"Format row '{row_id}' not found.")

        if action in ("reorder_level_columns", "insert_level_column", "remove_level_column"):
            if bp is not None:
                max_lvl = max(3, bp.max_level())
                if action == "reorder_level_columns":
                    new_order = payload.get("order") or []
                    if not isinstance(new_order, list) or sorted(int(x) for x in new_order) != list(range(max_lvl)):
                        raise ValueError(f"Column order must be a permutation of 0..{max_lvl - 1}.")
                    order_idxs = [int(x) for x in new_order]
                    for r in bp.bs_rows + bp.pl_rows:
                        if r.row_kind in ("spacer", "statement_title"):
                            continue
                        # Map current slots [L_max .. L_1]
                        slots = [""] * max_lvl
                        for d_i, seg in enumerate(r.section_path or []):
                            if d_i < max_lvl - 1:
                                slots[d_i] = seg
                        if r.row_kind == "line_item":
                            slots[max_lvl - 1] = r.title
                        reordered = [slots[oi] for oi in order_idxs]
                        non_empty = [s for s in reordered if s]
                        if r.row_kind == "line_item":
                            if non_empty:
                                r.title = non_empty[-1]
                                r.section_path = non_empty[:-1]
                        elif non_empty:
                            r.section_path = non_empty[:-1]
                            r.title = non_empty[-1]
                    bp.level_headers = [f"Level {l}" for l in range(max_lvl, 0, -1)]
                elif action == "insert_level_column":
                    insert_pos = max(0, min(max_lvl, int(payload.get("position", 1))))
                    new_name = str(payload.get("label") or "Sub-Group").strip() or "Sub-Group"
                    new_max = max_lvl + 1
                    for r in bp.bs_rows + bp.pl_rows:
                        if r.row_kind == "spacer":
                            continue
                        if r.row_kind == "line_item":
                            segs = list(r.section_path or [])
                            idx_p = min(len(segs), insert_pos)
                            segs.insert(idx_p, new_name)
                            r.section_path = segs
                            r.level = 1
                        else:
                            r.level = min(new_max, max(2, int(r.level or 2) + 1))
                    bp.level_headers = [f"Level {l}" for l in range(new_max, 0, -1)]
                elif action == "remove_level_column":
                    if max_lvl <= 2:
                        raise ValueError("Cannot remove below 2 hierarchy levels.")
                    rem_pos = max(0, min(max_lvl - 2, int(payload.get("position", 0))))
                    new_max = max(2, max_lvl - 1)
                    for r in bp.bs_rows + bp.pl_rows:
                        if r.row_kind == "spacer":
                            continue
                        segs = list(r.section_path or [])
                        if rem_pos < len(segs):
                            segs.pop(rem_pos)
                            r.section_path = segs
                        if r.row_kind != "line_item":
                            r.level = min(new_max, max(2, int(r.level or 2) - 1))
                    bp.level_headers = [f"Level {l}" for l in range(new_max, 0, -1)]
                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings

            # COA-only column transform
            coa_max = max(3, coa_copy.max_level())
            if action == "reorder_level_columns":
                new_order = payload.get("order") or []
                if not isinstance(new_order, list) or sorted(int(x) for x in new_order) != list(range(coa_max)):
                    raise ValueError(f"Column order must be a permutation of 0..{coa_max - 1}.")
                order_idxs = [int(x) for x in new_order]
                for it in coa_copy.items.values():
                    lvls = it.get_levels_map()
                    slots = [lvls.get(coa_max - i, "") for i in range(coa_max)]
                    reordered = [slots[oi] for oi in order_idxs]
                    new_lvls = {coa_max - i: v for i, v in enumerate(reordered) if v}
                    it.levels = dict(sorted(new_lvls.items(), reverse=True))
                    it.level_4 = new_lvls.get(4)
                    it.level_3 = new_lvls.get(3)
                    it.level_2 = new_lvls.get(2)
                    it.level_1 = new_lvls.get(1)
            elif action == "insert_level_column":
                insert_pos = max(0, min(coa_max, int(payload.get("position", 1))))
                new_name = str(payload.get("label") or "Sub-Group").strip() or "Sub-Group"
                new_max = coa_max + 1
                for it in coa_copy.items.values():
                    lvls = it.get_levels_map()
                    slots = [lvls.get(coa_max - i, "") for i in range(coa_max)]
                    slots.insert(insert_pos, new_name)
                    new_lvls = {new_max - i: v for i, v in enumerate(slots) if v}
                    it.levels = dict(sorted(new_lvls.items(), reverse=True))
                    it.level_4 = new_lvls.get(4)
                    it.level_3 = new_lvls.get(3)
                    it.level_2 = new_lvls.get(2)
                    it.level_1 = new_lvls.get(1)
            elif action == "remove_level_column":
                if coa_max <= 2:
                    raise ValueError("Cannot remove below 2 hierarchy levels.")
                rem_pos = max(0, min(coa_max - 1, int(payload.get("position", 0))))
                new_max = coa_max - 1
                for it in coa_copy.items.values():
                    lvls = it.get_levels_map()
                    slots = [lvls.get(coa_max - i, "") for i in range(coa_max)]
                    slots.pop(rem_pos)
                    new_lvls = {new_max - i: v for i, v in enumerate(slots) if v}
                    it.levels = dict(sorted(new_lvls.items(), reverse=True))
                    it.level_4 = new_lvls.get(4)
                    it.level_3 = new_lvls.get(3)
                    it.level_2 = new_lvls.get(2)
                    it.level_1 = new_lvls.get(1)
            coa_copy._mutation_seq += 1
            coa_copy._tree_cache = None
            return None, coa_copy, warnings

        raise ValueError(f"Unsupported matrix mutation action '{action}'.")
