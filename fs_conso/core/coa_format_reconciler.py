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
from fs_conso.core.statement_formula import StatementFormulaEngine
from fs_conso.core.step_registry import step_registry
from fs_conso.models.coa import (
    AccountClassification,
    ChartOfAccounts,
    COAItem,
    RollUpOperator,
)
from fs_conso.models.statement_format import (
    FormatRowFormulaComponent,
    FormatRowSpec,
    FormatRowStyle,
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

        empty_total_errors: List[str] = []

        for stmt_key in ("BS", "PL"):
            rows = blueprint.get_rows(stmt_key)
            by_id = {r.row_id: r for r in rows}

            # 1. Formula DAG cycle check & empty total check
            adj: Dict[str, List[str]] = {}
            for r in rows:
                deps = [
                    did
                    for did in StatementFormulaEngine.extract_dependencies(r, ordered_rows=rows)
                    if did in by_id
                ]
                adj[r.row_id] = deps
                if r.row_kind in ("subtotal", "grand_total") and not r.formula_expression and not (r.formula_components or []) and not (r.rollup_children_ids or []):
                    empty_total_errors.append(f"{stmt_key}:{r.title or r.row_id}")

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
        if empty_total_errors:
            issues.append(f"Total row(s) missing formula definition: {', '.join(empty_total_errors[:5])}.")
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
            "empty_total_errors": empty_total_errors,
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

        from fs_conso.core.format_ingestor import StatementFormatIngestor
        bp = StatementFormatIngestor.repair_blueprint_structure(blueprint)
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
                if r.row_kind in ("spacer", "statement_title", "pat_link", "attribution_header", "attribution_row", "subtotal", "grand_total", "calculated"):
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
                "coa_code": it.account_code,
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
            coa_copy._name_cache = None
            return None, coa_copy, warnings

        def _invalidate_coa(c: ChartOfAccounts) -> None:
            c._mutation_seq += 1
            c._tree_cache = None
            c._name_cache = None

        def _parse_cls(raw: str, stmt_hint: str = "BS") -> AccountClassification:
            s = str(raw or "").strip().lower()
            if "liab" in s:
                return AccountClassification.LIABILITY
            if "eq" in s or "oci" in s:
                return AccountClassification.EQUITY
            if "inc" in s or "rev" in s:
                return AccountClassification.INCOME
            if "exp" in s or "tax" in s or "cost" in s:
                return AccountClassification.EXPENSE
            if "asset" in s:
                return AccountClassification.ASSET
            return AccountClassification.EXPENSE if stmt_hint == "PL" else AccountClassification.ASSET

        def _cls_to_nature(cls_val: AccountClassification) -> str:
            return cls_val.value

        if action == "delete_row":
            targets = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
            if not targets:
                raise ValueError("No rows specified for deletion.")
            deleted_any = False

            for item in targets:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("row_id") or "").strip()
                l0c = str(item.get("l0_code") or "").strip()
                coac = str(item.get("coa_code") or l0c or "").strip()
                l0_list = [str(x).strip() for x in (item.get("l0_codes") or []) if str(x).strip()]
                sec_path = [str(x).strip() for x in (item.get("section_path") or []) if str(x).strip()]
                stmt_k = str(item.get("statement_type") or "").strip().upper()
                is_hdr = bool(item.get("is_header"))
                del_scope = str(item.get("delete_scope") or "").strip().lower()

                if bp is not None:
                    # 1. Deleting an individual L0 row inside Hierarchy Editor
                    if l0c and del_scope != "format_row" and (not rid or item.get("source_tab") == "MATRIX"):
                        if l0c in coa_copy.items:
                            coa_copy.items.pop(l0c, None)
                            deleted_any = True
                        for r in bp.bs_rows + bp.pl_rows:
                            if l0c in (r.l0_codes or []):
                                r.l0_codes = [c for c in r.l0_codes if c != l0c]
                                deleted_any = True
                        rec = dict(bp.reconciliation_summary or {})
                        prov = dict(rec.get("l0_provenance") or {})
                        prov.pop(l0c, None)
                        rec["l0_provenance"] = prov
                        rec["unmapped_l0_accounts"] = [
                            u for u in (rec.get("unmapped_l0_accounts") or []) if u.get("account_code") != l0c
                        ]
                        bp.reconciliation_summary = rec
                        continue

                    # 2. Deleting an entire Format row (BS / PL tab or header/subtotal/0-L0 row in Hierarchy Editor)
                    if rid:
                        removed_row: Optional[FormatRowSpec] = None
                        for sk in ("BS", "PL"):
                            rows_ref = bp.bs_rows if sk == "BS" else bp.pl_rows
                            hit_idx = next((i for i, r in enumerate(rows_ref) if r.row_id == rid), None)
                            if hit_idx is not None:
                                removed_row = rows_ref.pop(hit_idx)
                                for oi, r in enumerate(rows_ref):
                                    r.order = oi
                                deleted_any = True
                                break
                        if removed_row is not None:
                            for rem_r in bp.bs_rows + bp.pl_rows:
                                if rem_r.rollup_children_ids and rid in rem_r.rollup_children_ids:
                                    rem_r.rollup_children_ids = [x for x in rem_r.rollup_children_ids if x != rid]
                                if rem_r.formula_components:
                                    rem_r.formula_components = [fc for fc in rem_r.formula_components if fc.row_id != rid]
                            bound_l0s = list(removed_row.l0_codes or [])
                            if bound_l0s:
                                rec = dict(bp.reconciliation_summary or {})
                                prov = dict(rec.get("l0_provenance") or {})
                                for blc in bound_l0s:
                                    coa_copy.items.pop(blc, None)
                                    prov.pop(blc, None)
                                rec["l0_provenance"] = prov
                                rec["unmapped_l0_accounts"] = [
                                    u for u in (rec.get("unmapped_l0_accounts") or []) if u.get("account_code") not in bound_l0s
                                ]
                                bp.reconciliation_summary = rec
                else:
                    # COA-only deletion (simultaneously removes from BS/PL and Hierarchy Editor)
                    codes_to_drop: Set[str] = set()
                    if coac:
                        codes_to_drop.add(coac)
                    if l0c:
                        codes_to_drop.add(l0c)
                    codes_to_drop.update(l0_list)

                    if is_hdr and sec_path:
                        for k_code, it in list(coa_copy.items.items()):
                            it_stmt = "PL" if (it.fs_statement or "").upper() == "PL" else "BS"
                            if stmt_k and it_stmt != stmt_k:
                                continue
                            lvls = it.get_levels_map()
                            vals_list = [lvls[lk].strip().lower() for lk in sorted(lvls.keys(), reverse=True) if lvls.get(lk)]
                            if len(vals_list) >= len(sec_path) and all(
                                vals_list[i] == sec_path[i].strip().lower() for i in range(len(sec_path))
                            ):
                                codes_to_drop.add(k_code)
                    elif not codes_to_drop and sec_path and stmt_k:
                        leaf_title = str(item.get("title") or "").strip().lower()
                        for k_code, it in list(coa_copy.items.items()):
                            it_stmt = "PL" if (it.fs_statement or "").upper() == "PL" else "BS"
                            if it_stmt != stmt_k:
                                continue
                            lvls = it.get_levels_map()
                            vals_list = [lvls[lk].strip().lower() for lk in sorted(lvls.keys(), reverse=True) if lvls.get(lk)]
                            if leaf_title and (vals_list == [s.lower() for s in sec_path] + [leaf_title] or it.account_name.strip().lower() == leaf_title):
                                codes_to_drop.add(k_code)

                    for dc in codes_to_drop:
                        if dc in coa_copy.items:
                            coa_copy.items.pop(dc, None)
                            deleted_any = True

            if not deleted_any:
                raise ValueError("Selected row could not be found for deletion.")
            if bp is not None:
                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings
            _invalidate_coa(coa_copy)
            return None, coa_copy, warnings

        if action == "update_cell":
            field = str(payload.get("field") or "").strip()
            new_val = str(payload.get("value") if payload.get("value") is not None else "").strip()
            rid = str(payload.get("row_id") or "").strip()
            l0c = str(payload.get("l0_code") or "").strip()
            coac = str(payload.get("coa_code") or l0c or "").strip()
            if not field:
                raise ValueError("Missing 'field' for cell edit.")

            if bp is not None:
                max_lvl = max(3, bp.max_level())
                all_rows = bp.bs_rows + bp.pl_rows
                target_row = next((r for r in all_rows if rid and r.row_id == rid), None)
                if target_row is None and l0c:
                    target_row = next((r for r in all_rows if l0c in (r.l0_codes or [])), None)
                coa_item = coa_copy.get_item(l0c) if l0c else None
                if target_row is None and coa_item is None:
                    raise ValueError("Target row not found for edit.")

                m_lvl = re.fullmatch(r"level_(\d+)", field)
                if m_lvl:
                    lvl_num = int(m_lvl.group(1))
                    if lvl_num < 1 or lvl_num > max_lvl:
                        raise ValueError(f"Invalid level column '{field}'.")
                    if target_row is not None:
                        if target_row.row_kind == "line_item":
                            if lvl_num == 1:
                                if not new_val:
                                    raise ValueError("Level 1 line item title cannot be empty.")
                                target_row.title = new_val
                            else:
                                slot_idx = max(0, (max_lvl - lvl_num))
                                segs = list(target_row.section_path or [])
                                while len(segs) <= slot_idx:
                                    segs.append("")
                                segs[slot_idx] = new_val
                                while segs and not segs[-1]:
                                    segs.pop()
                                target_row.section_path = segs
                        else:
                            segs = list(target_row.section_path or [])
                            own_l = max(1, max_lvl - len(segs))
                            if lvl_num == own_l:
                                target_row.title = new_val
                            else:
                                slot_idx = max(0, (max_lvl - lvl_num))
                                while len(segs) <= slot_idx:
                                    segs.append("")
                                segs[slot_idx] = new_val
                                while segs and not segs[-1]:
                                    segs.pop()
                                target_row.section_path = segs
                    elif coa_item is not None:
                        lvls = coa_item.get_levels_map()
                        if new_val:
                            lvls[lvl_num] = new_val
                        else:
                            lvls.pop(lvl_num, None)
                        coa_item.levels = dict(sorted(lvls.items(), reverse=True))
                elif field == "format_title":
                    if target_row is not None:
                        target_row.title = new_val
                elif field == "l0_name":
                    if not new_val:
                        raise ValueError("Account description cannot be empty.")
                    if coa_item is not None:
                        coa_item.account_name = new_val
                        coa_item.level_0_account = new_val
                    elif target_row is not None:
                        target_row.title = new_val
                elif field == "l0_code":
                    if not new_val:
                        raise ValueError("L0 Code cannot be empty.")
                    if coa_item is not None and new_val != coa_item.account_code:
                        if new_val in coa_copy.items:
                            raise ValueError(f"L0 Code '{new_val}' already exists.")
                        coa_copy.items.pop(coa_item.account_code, None)
                        old_c = coa_item.account_code
                        coa_item.account_code = new_val
                        coa_copy.items[new_val] = coa_item
                        for r in all_rows:
                            if old_c in (r.l0_codes or []):
                                r.l0_codes = [new_val if c == old_c else c for c in r.l0_codes]
                        rec = dict(bp.reconciliation_summary or {})
                        prov = dict(rec.get("l0_provenance") or {})
                        if old_c in prov:
                            prov[new_val] = prov.pop(old_c)
                        rec["l0_provenance"] = prov
                        bp.reconciliation_summary = rec
                elif field == "account_type":
                    stmt_hint = (target_row.statement_type if target_row else (coa_item.fs_statement if coa_item else "BS")) or "BS"
                    parsed_cls = _parse_cls(new_val, stmt_hint)
                    if coa_item is not None:
                        coa_item.account_type = parsed_cls
                    if target_row is not None:
                        target_row.account_nature = _cls_to_nature(parsed_cls)
                elif field == "statement_type":
                    st_up = "PL" if new_val.upper() == "PL" else "BS"
                    if target_row is not None and target_row.statement_type != st_up:
                        src_list = bp.bs_rows if target_row.statement_type == "BS" else bp.pl_rows
                        dst_list = bp.pl_rows if st_up == "PL" else bp.bs_rows
                        if target_row in src_list:
                            src_list.remove(target_row)
                            target_row.statement_type = st_up
                            dst_list.append(target_row)
                            for oi, r in enumerate(src_list):
                                r.order = oi
                            for oi, r in enumerate(dst_list):
                                r.order = oi
                    if coa_item is not None:
                        coa_item.fs_statement = st_up
                else:
                    raise ValueError(f"Editable field '{field}' not supported.")

                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings

            # COA-only inline cell edit
            coa_item = coa_copy.get_item(coac)
            if coa_item is None:
                raise ValueError(f"Account '{coac}' not found.")
            m_lvl = re.fullmatch(r"level_(\d+)", field)
            if m_lvl:
                lvl_num = int(m_lvl.group(1))
                lvls = coa_item.get_levels_map()
                if new_val:
                    lvls[lvl_num] = new_val
                else:
                    lvls.pop(lvl_num, None)
                new_lvls = dict(sorted(lvls.items(), reverse=True))
                coa_item.levels = new_lvls
                coa_item.level_4 = new_lvls.get(4)
                coa_item.level_3 = new_lvls.get(3)
                coa_item.level_2 = new_lvls.get(2)
                coa_item.level_1 = new_lvls.get(1)
            elif field in ("l0_name", "format_title"):
                if not new_val:
                    raise ValueError("Account description cannot be empty.")
                old_name = coa_item.account_name
                coa_item.account_name = new_val
                if coa_item.is_level_0:
                    coa_item.level_0_account = new_val
                elif coa_item.levels.get(1) == old_name or not coa_item.levels:
                    coa_item.levels[1] = new_val
                    coa_item.level_1 = new_val
            elif field == "l0_code":
                if not new_val:
                    raise ValueError("Code cannot be empty.")
                if new_val != coa_item.account_code:
                    if new_val in coa_copy.items:
                        raise ValueError(f"Account code '{new_val}' already exists.")
                    coa_copy.items.pop(coa_item.account_code, None)
                    coa_item.account_code = new_val
                    coa_copy.items[new_val] = coa_item
            elif field == "account_type":
                coa_item.account_type = _parse_cls(new_val, coa_item.fs_statement)
            elif field == "statement_type":
                coa_item.fs_statement = "PL" if new_val.upper() == "PL" else "BS"
            else:
                raise ValueError(f"Editable field '{field}' not supported.")
            _invalidate_coa(coa_copy)
            return None, coa_copy, warnings

        if action == "insert_row":
            stmt_k = "PL" if str(payload.get("statement_type") or "BS").strip().upper() == "PL" else "BS"
            title = str(payload.get("title") or "New Line Item").strip() or "New Line Item"
            after_rid = str(payload.get("after_row_id") or "").strip()
            after_code = str(payload.get("after_coa_code") or "").strip()

            if bp is not None:
                rows_ref = bp.bs_rows if stmt_k == "BS" else bp.pl_rows
                ref_idx = next((i for i, r in enumerate(rows_ref) if after_rid and r.row_id == after_rid), None)
                ref_row = rows_ref[ref_idx] if ref_idx is not None else (rows_ref[-1] if rows_ref else None)
                existing_ids = {r.row_id for r in (bp.bs_rows + bp.pl_rows)}
                seq_n = len(rows_ref) + 1
                new_rid = f"{stmt_k.lower()}_custom_{seq_n}"
                while new_rid in existing_ids:
                    seq_n += 1
                    new_rid = f"{stmt_k.lower()}_custom_{seq_n}"
                new_spec = FormatRowSpec(
                    row_id=new_rid,
                    statement_type=stmt_k,
                    order=0,
                    row_kind="line_item",
                    title=title,
                    level=1,
                    section_path=list(ref_row.section_path or []) if ref_row else [],
                    account_nature=(ref_row.account_nature if ref_row else ("Expense" if stmt_k == "PL" else "Asset")),
                    style=FormatRowStyle(indent_level=int(ref_row.style.indent_level) if ref_row else 1),
                )
                if ref_idx is not None:
                    rows_ref.insert(ref_idx + 1, new_spec)
                else:
                    rows_ref.append(new_spec)
                for oi, r in enumerate(rows_ref):
                    r.order = oi
                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings

            # COA-only row insertion
            ref_it = coa_copy.get_item(after_code) if after_code else None
            if ref_it is None:
                ref_it = next((it for it in reversed(list(coa_copy.items.values())) if (it.fs_statement or "BS").upper() == stmt_k), None)
            prefix = "X" if stmt_k == "PL" else "A"
            n_seq = len(coa_copy.items) + 1
            new_code = f"{prefix}99{n_seq:03d}"
            while new_code in coa_copy.items:
                n_seq += 1
                new_code = f"{prefix}99{n_seq:03d}"
            ref_lvls = dict(ref_it.get_levels_map()) if ref_it else {3: ("Expenses" if stmt_k == "PL" else "Assets"), 2: ("Operating" if stmt_k == "PL" else "Current Assets"), 1: title}
            ref_lvls[1] = title
            new_item = COAItem(
                account_code=new_code,
                account_name=title,
                levels=dict(sorted(ref_lvls.items(), reverse=True)),
                level_4=ref_lvls.get(4),
                level_3=ref_lvls.get(3),
                level_2=ref_lvls.get(2),
                level_1=ref_lvls.get(1),
                level_0_account=title,
                account_type=(ref_it.account_type if ref_it else (AccountClassification.EXPENSE if stmt_k == "PL" else AccountClassification.ASSET)),
                fs_statement=stmt_k,
            )
            # Preserve insertion order right after after_code if provided
            if after_code and after_code in coa_copy.items:
                rebuilt: Dict[str, COAItem] = {}
                for k_c, v_c in coa_copy.items.items():
                    rebuilt[k_c] = v_c
                    if k_c == after_code:
                        rebuilt[new_code] = new_item
                coa_copy.items = rebuilt
            else:
                coa_copy.items[new_code] = new_item
            _invalidate_coa(coa_copy)
            return None, coa_copy, warnings

        if action in ("insert_statement_row", "move_statement_row", "update_statement_row"):
            if bp is None:
                bp = cls.promote_coa_to_blueprint(coa_copy)

            if action == "insert_statement_row":
                stmt_k = "PL" if str(payload.get("statement_type") or "BS").strip().upper() == "PL" else "BS"
                raw_kind = str(payload.get("row_kind") or "line_item").strip().lower()
                allowed_kinds = {"line_item", "section_header", "subtotal", "grand_total", "calculated", "spacer"}
                row_kind = raw_kind if raw_kind in allowed_kinds else "line_item"
                anchor_rid = str(payload.get("anchor_row_id") or "").strip()
                pos_mode = "above" if str(payload.get("position") or "below").strip().lower() == "above" else "below"
                raw_title = str(payload.get("title") or "").strip()
                default_titles = {
                    "line_item": "New Line Item",
                    "section_header": "New Section",
                    "subtotal": "Subtotal",
                    "grand_total": "Total",
                    "calculated": "Calculated Metric",
                    "spacer": "",
                }
                title = "" if row_kind == "spacer" else (raw_title or default_titles[row_kind])
                sign_pres = "parentheses" if str(payload.get("sign_presentation") or "positive").strip().lower() == "parentheses" else "positive"

                rows_ref = bp.bs_rows if stmt_k == "BS" else bp.pl_rows
                ref_idx = next((i for i, r in enumerate(rows_ref) if anchor_rid and r.row_id == anchor_rid), None)
                if ref_idx is None and payload.get("anchor_index") is not None:
                    a_i = int(payload["anchor_index"])
                    if 0 <= a_i < len(rows_ref):
                        ref_idx = a_i
                ref_row = rows_ref[ref_idx] if ref_idx is not None else (rows_ref[-1] if rows_ref else None)

                existing_ids = {r.row_id for r in (bp.bs_rows + bp.pl_rows)}
                seq_n = len(rows_ref) + 1
                new_rid = f"{stmt_k.lower()}_fmt_{seq_n}"
                while new_rid in existing_ids:
                    seq_n += 1
                    new_rid = f"{stmt_k.lower()}_fmt_{seq_n}"

                raw_nat = payload.get("account_nature")
                if raw_nat and str(raw_nat).strip() in ("Asset", "Liability", "Equity", "Income", "Expense", "OCI", "Tax"):
                    eff_nat = str(raw_nat).strip()
                elif ref_row and ref_row.account_nature:
                    eff_nat = ref_row.account_nature
                else:
                    eff_nat = "Expense" if stmt_k == "PL" else "Asset"

                max_lvl = max(3, bp.max_level())
                if row_kind == "line_item":
                    eff_lvl = 1
                elif row_kind == "grand_total":
                    eff_lvl = max_lvl
                elif row_kind in ("section_header", "subtotal"):
                    eff_lvl = max(2, int(payload.get("level") or (ref_row.level if ref_row and ref_row.level >= 2 else 2)))
                else:
                    eff_lvl = 1

                if row_kind == "section_header" and ref_row is not None:
                    sec_path = list(ref_row.section_path or [])
                    if ref_row.row_kind == "section_header" and pos_mode == "below":
                        sec_path = sec_path + ([ref_row.title] if ref_row.title else [])
                elif row_kind in ("subtotal", "grand_total"):
                    sec_path = list(ref_row.section_path or [])[:-1] if (ref_row and ref_row.section_path and row_kind == "grand_total") else (list(ref_row.section_path or []) if ref_row else [])
                elif ref_row is not None:
                    if ref_row.row_kind == "section_header":
                        sec_path = list(ref_row.section_path or []) + ([ref_row.title] if ref_row.title else [])
                    else:
                        sec_path = list(ref_row.section_path or [])
                else:
                    sec_path = []

                is_tot_k = row_kind in ("subtotal", "grand_total")
                is_hdr_k = row_kind == "section_header"
                indent_val = int(ref_row.style.indent_level) if (ref_row and ref_row.row_kind == row_kind) else (0 if row_kind in ("section_header", "grand_total") else (1 if is_tot_k else max(0, min(6, len(sec_path)))))
                new_style = FormatRowStyle(
                    bold=(is_tot_k or is_hdr_k),
                    italic=(row_kind == "calculated"),
                    indent_level=max(0, min(8, indent_val)),
                    border_top="thin" if is_tot_k else "none",
                    border_bottom="double" if row_kind == "grand_total" else ("thin" if row_kind == "subtotal" else "none"),
                    font_size_role="grand_total" if row_kind == "grand_total" else ("total" if row_kind == "subtotal" else ("section" if is_hdr_k else "normal")),
                )

                raw_formula = str(payload.get("formula") or "").strip()
                canon_expr: Optional[str] = None
                derived_fcs: List[FormatRowFormulaComponent] = []
                if raw_formula and row_kind in ("subtotal", "grand_total", "calculated", "inline_rollup_header"):
                    canon_expr, derived_fcs = StatementFormulaEngine.parse_display_formula(
                        raw_formula, rows_ref, target_row_id=new_rid
                    )

                new_spec = FormatRowSpec(
                    row_id=new_rid,
                    statement_type=stmt_k,
                    order=0,
                    row_kind=row_kind,  # type: ignore[arg-type]
                    title=title,
                    level=eff_lvl,
                    section_path=sec_path,
                    account_nature=eff_nat,  # type: ignore[arg-type]
                    formula_components=derived_fcs,
                    formula_expression=canon_expr,
                    sign_presentation=sign_pres,  # type: ignore[arg-type]
                    style=new_style,
                    is_custom_subtotal=(row_kind in ("subtotal", "grand_total", "calculated")),
                )
                if ref_idx is not None:
                    ins_idx = ref_idx if pos_mode == "above" else (ref_idx + 1)
                    rows_ref.insert(ins_idx, new_spec)
                else:
                    rows_ref.append(new_spec)
                for oi, r in enumerate(rows_ref):
                    r.order = oi
                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings

            if action == "move_statement_row":
                row_id = str(payload.get("row_id") or "").strip()
                row_idx_fb = payload.get("row_index")
                stmt_hint = str(payload.get("statement_type") or "").strip().upper()
                direction = str(payload.get("direction") or "").strip().lower()
                target_index = payload.get("target_index")
                if not row_id and row_idx_fb is None:
                    raise ValueError("Missing 'row_id' for row move.")
                stmt_order = [stmt_hint] if stmt_hint in ("BS", "PL") else ["BS", "PL"]
                for stmt_key in stmt_order:
                    rows_ref = bp.bs_rows if stmt_key == "BS" else bp.pl_rows
                    idx = next((i for i, r in enumerate(rows_ref) if row_id and r.row_id == row_id), None)
                    if idx is None and row_idx_fb is not None and stmt_key == stmt_hint:
                        ri = int(row_idx_fb)
                        if 0 <= ri < len(rows_ref):
                            idx = ri
                    if idx is None:
                        continue
                    if direction == "up" and idx > 0:
                        rows_ref[idx - 1], rows_ref[idx] = rows_ref[idx], rows_ref[idx - 1]
                    elif direction == "down" and idx < len(rows_ref) - 1:
                        rows_ref[idx + 1], rows_ref[idx] = rows_ref[idx], rows_ref[idx + 1]
                    elif target_index is not None:
                        ti = max(0, min(len(rows_ref) - 1, int(target_index)))
                        moved = rows_ref.pop(idx)
                        rows_ref.insert(ti, moved)
                    for oi, r in enumerate(rows_ref):
                        r.order = oi
                    coa_copy = cls.build_synced_coa(bp, coa_copy)
                    return bp, coa_copy, warnings
                raise ValueError(f"Statement row '{row_id}' not found.")

            if action == "update_statement_row":
                row_id = str(payload.get("row_id") or "").strip()
                row_idx_fb = payload.get("row_index")
                stmt_hint = str(payload.get("statement_type") or "").strip().upper()
                if not row_id and row_idx_fb is None:
                    raise ValueError("Missing 'row_id' for statement row update.")
                target_stmt = None
                target_row: Optional[FormatRowSpec] = None
                stmt_order = [stmt_hint] if stmt_hint in ("BS", "PL") else ["BS", "PL"]
                for sk in stmt_order:
                    rows_ref = bp.bs_rows if sk == "BS" else bp.pl_rows
                    hit = next((r for r in rows_ref if row_id and r.row_id == row_id), None)
                    if hit is None and row_idx_fb is not None and sk == stmt_hint:
                        ri = int(row_idx_fb)
                        if 0 <= ri < len(rows_ref):
                            hit = rows_ref[ri]
                    if hit is not None:
                        target_stmt = sk
                        target_row = hit
                        break
                if target_row is None or target_stmt is None:
                    raise ValueError(f"Statement row '{row_id}' not found.")

                stmt_rows = bp.bs_rows if target_stmt == "BS" else bp.pl_rows

                if "title" in payload and payload["title"] is not None:
                    new_title = str(payload["title"]).strip()
                    if target_row.row_kind not in ("spacer", "subtotal", "grand_total") and not new_title:
                        raise ValueError("Row title cannot be empty.")
                    target_row.title = new_title

                if "row_kind" in payload and payload["row_kind"] is not None:
                    rk = str(payload["row_kind"]).strip().lower()
                    if rk not in ("line_item", "section_header", "subtotal", "grand_total", "calculated", "spacer"):
                        raise ValueError(f"Unsupported row_kind '{rk}'.")
                    target_row.row_kind = rk  # type: ignore[assignment]
                    is_tot_k = rk in ("subtotal", "grand_total")
                    is_hdr_k = rk == "section_header"
                    target_row.style.bold = is_tot_k or is_hdr_k
                    target_row.style.italic = (rk == "calculated")
                    target_row.style.border_top = "thin" if is_tot_k else "none"
                    target_row.style.border_bottom = "double" if rk == "grand_total" else ("thin" if rk == "subtotal" else "none")
                    target_row.style.font_size_role = (
                        "grand_total" if rk == "grand_total" else ("total" if rk == "subtotal" else ("section" if is_hdr_k else "normal"))
                    )
                    if rk in ("line_item", "section_header", "spacer"):
                        target_row.formula_expression = None
                        target_row.formula_components = []
                        target_row.rollup_children_ids = []

                if "sign_presentation" in payload and payload["sign_presentation"] is not None:
                    sp = str(payload["sign_presentation"]).strip().lower()
                    if sp in ("positive", "parentheses", "negated"):
                        target_row.sign_presentation = sp  # type: ignore[assignment]

                if "account_nature" in payload and payload["account_nature"] is not None:
                    nat = str(payload["account_nature"]).strip()
                    if nat in ("Asset", "Liability", "Equity", "Income", "Expense", "OCI", "Tax"):
                        target_row.account_nature = nat  # type: ignore[assignment]

                if "indent_level" in payload and payload["indent_level"] is not None:
                    target_row.style.indent_level = max(0, min(8, int(payload["indent_level"])))

                if "formula" in payload and payload["formula"] is not None:
                    raw_f = str(payload["formula"]).strip()
                    if not raw_f:
                        target_row.formula_expression = None
                        target_row.formula_components = []
                        target_row.rollup_children_ids = []
                    else:
                        if target_row.row_kind not in ("subtotal", "grand_total", "calculated", "inline_rollup_header"):
                            raise ValueError("Formulas can only be attached to Subtotal, Grand Total, Calculated, or Inline Rollup rows.")
                        canon_expr, derived_fcs = StatementFormulaEngine.parse_display_formula(
                            raw_f, stmt_rows, target_row_id=target_row.row_id
                        )
                        target_row.formula_expression = canon_expr
                        target_row.formula_components = derived_fcs
                        target_row.rollup_children_ids = []
                        target_row.is_custom_subtotal = True
                        ver = FormatCompletenessVerifier.verify(bp, coa_copy, [])
                        if ver.get("cycle_errors"):
                            raise ValueError(f"Circular formula reference detected: {', '.join(ver['cycle_errors'])}")

                coa_copy = cls.build_synced_coa(bp, coa_copy)
                return bp, coa_copy, warnings

        raise ValueError(f"Unsupported matrix mutation action '{action}'.")

    @classmethod
    def promote_coa_to_blueprint(
        cls,
        coa: Optional[ChartOfAccounts],
        blueprint_id: str = "promoted_coa_bp",
    ) -> StatementFormatBlueprint:
        """Materializes an editable StatementFormatBlueprint from a COA-only ChartOfAccounts."""
        from fs_conso.core.statement_builder import FinancialStatementBuilder

        eff_coa = coa or ChartOfAccounts()
        coa_items = eff_coa.items or {}
        fmts = FinancialStatementBuilder.build_coa_statement_formats(
            eff_coa, rollup_total_placement="bottom"
        )

        def _cls_to_nature_str(cls_val: AccountClassification) -> str:
            return cls_val.value

        def _infer_nat(row_d: Dict[str, Any], stmt_k: str) -> str:
            for lc in (row_d.get("l0_codes") or []):
                it = coa_items.get(lc)
                if it is not None:
                    return _cls_to_nature_str(it.account_type)
            txt = " ".join(list(row_d.get("section_path") or []) + [str(row_d.get("title") or "")]).lower()
            if stmt_k == "PL":
                if "oci" in txt or "comprehensive" in txt:
                    return "OCI"
                if "profit before tax" in txt or "profit for" in txt or "gross profit" in txt or "ebitda" in txt:
                    return "Income"
                if "tax" in txt:
                    return "Tax"
                if any(k in txt for k in ("revenue", "income", "sales", "other income", "profit", "ebitda", "margin")):
                    return "Income"
                return "Expense"
            if "equity" in txt or "capital" in txt or "reserve" in txt or "retained" in txt:
                return "Equity"
            if "liabilit" in txt or "payable" in txt or "borrowing" in txt or "provision" in txt:
                return "Liability"
            return "Asset"

        def _build_rows(stmt_k: str, raw_rows: List[Dict[str, Any]], max_lvl: int) -> List[FormatRowSpec]:
            specs: List[FormatRowSpec] = []
            raw_paths: List[List[str]] = []
            for idx, rd in enumerate(raw_rows):
                rid = f"{stmt_k.lower()}_p{idx + 1}"
                is_hdr = bool(rd.get("is_header"))
                is_tot = bool(rd.get("is_total"))
                is_prof = bool(rd.get("is_profit_subtotal"))
                title = str(rd.get("title") or "")
                tl = title.strip().lower()
                lvl = int(rd.get("level") or 1)
                raw_sp = list(rd.get("section_path") or [])
                if is_tot:
                    rkind = "grand_total" if (lvl >= max_lvl or "total assets" in tl or ("equity" in tl and "liabilit" in tl) or "profit for the" in tl or "total comprehensive" in tl) else "subtotal"
                    sec_path = raw_sp[:-1] if raw_sp else []
                elif is_hdr:
                    rkind = "section_header"
                    sec_path = raw_sp[:-1] if raw_sp else []
                else:
                    rkind = "line_item"
                    sec_path = raw_sp

                indent_lvl = max(0, min(8, max_lvl - lvl))
                specs.append(
                    FormatRowSpec(
                        row_id=rid,
                        statement_type=stmt_k,  # type: ignore[arg-type]
                        order=idx,
                        row_kind=rkind,  # type: ignore[arg-type]
                        title=title,
                        level=max(1, lvl),
                        section_path=sec_path,
                        account_nature=_infer_nat(rd, stmt_k),  # type: ignore[arg-type]
                        l0_codes=list(rd.get("l0_codes") or []),
                        sign_presentation="positive",
                        style=FormatRowStyle(
                            bold=(is_hdr or is_tot),
                            indent_level=indent_lvl,
                            border_top="thin" if is_tot else "none",
                            border_bottom="double" if rkind == "grand_total" else ("thin" if rkind == "subtotal" else "none"),
                            font_size_role="grand_total" if rkind == "grand_total" else ("total" if rkind == "subtotal" else ("section" if is_hdr else "normal")),
                        ),
                        pat_role="PAT" if (stmt_k == "PL" and is_prof and ("profit for" in tl or "profit after tax" in tl)) else None,
                    )
                )
                raw_paths.append(raw_sp)

            # Bind deterministic subtotal / grand_total formulas using contiguous or direct child sections
            for idx, sp in enumerate(specs):
                if sp.row_kind not in ("subtotal", "grand_total"):
                    continue
                tot_path = raw_paths[idx]
                child_sub_indices: List[int] = []
                leaf_indices: List[int] = []
                for j in range(idx - 1, -1, -1):
                    cand = specs[j]
                    cand_path = raw_paths[j]
                    if len(cand_path) >= len(tot_path) and cand_path[: len(tot_path)] == tot_path:
                        if cand.row_kind in ("subtotal", "grand_total") and len(cand_path) == len(tot_path) + 1:
                            child_sub_indices.append(j)
                        elif cand.row_kind == "line_item":
                            leaf_indices.append(j)
                child_sub_indices.reverse()
                leaf_indices.reverse()

                if child_sub_indices:
                    covered: Set[int] = set()
                    for csi in child_sub_indices:
                        cpath = raw_paths[csi]
                        for li in leaf_indices:
                            if raw_paths[li][: len(cpath)] == cpath:
                                covered.add(li)
                    uncovered_leaves = [li for li in leaf_indices if li not in covered]
                    term_indices = sorted(child_sub_indices + uncovered_leaves)
                else:
                    term_indices = leaf_indices

                if term_indices:
                    has_pl_inc = (
                        stmt_k == "PL"
                        and any(specs[ti].account_nature == "Income" for ti in term_indices)
                    )
                    if not child_sub_indices and len(term_indices) > 1 and term_indices == list(range(term_indices[0], term_indices[-1] + 1)) and not has_pl_inc:
                        first_id = specs[term_indices[0]].row_id
                        last_id = specs[term_indices[-1]].row_id
                        sp.formula_expression = f"SUM(@{{{first_id}}}:@{{{last_id}}})"
                        sp.formula_components = [FormatRowFormulaComponent(row_id=specs[ti].row_id, sign=1) for ti in term_indices]
                    else:
                        expr_parts: List[str] = []
                        fcs: List[FormatRowFormulaComponent] = []
                        for p_i, ti in enumerate(term_indices):
                            cr = specs[ti]
                            sgn = -1 if (has_pl_inc and cr.account_nature in ("Expense", "Tax") and cr.sign_presentation == "positive") else 1
                            fcs.append(FormatRowFormulaComponent(row_id=cr.row_id, sign=sgn))
                            tok = f"@{{{cr.row_id}}}"
                            if p_i == 0:
                                expr_parts.append(tok if sgn > 0 else f"-{tok}")
                            else:
                                expr_parts.append(f" + {tok}" if sgn > 0 else f" - {tok}")
                        sp.formula_expression = "".join(expr_parts)
                        sp.formula_components = fcs
                    sp.rollup_children_ids = [specs[ti].row_id for ti in term_indices]

            return specs

        bs_fmt = fmts.get("balance_sheet") or {}
        pl_fmt = fmts.get("profit_and_loss") or {}
        max_lvl = max(3, int(bs_fmt.get("max_level") or 0), int(pl_fmt.get("max_level") or 0))
        bs_specs = _build_rows("BS", bs_fmt.get("rows") or [], max_lvl)
        pl_specs = _build_rows("PL", pl_fmt.get("rows") or [], max_lvl)

        return StatementFormatBlueprint(
            blueprint_id=blueprint_id,
            source_files=["Base Chart of Accounts"],
            extraction_method="DETERMINISTIC",
            bs_title="Balance Sheet",
            pl_title="Statement of Profit and Loss",
            bs_rows=bs_specs,
            pl_rows=pl_specs,
            level_headers=[f"Level {l}" for l in range(max_lvl, 0, -1)],
        )
