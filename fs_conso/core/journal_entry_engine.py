"""Deterministic Engine for Step 6B Audit Journal Entries & Pre-Audit / Post-Audit Versioning.

Purely additive layer: never mutates Pre-Audit baseline logic or prior frozen snapshots.
"""

from __future__ import annotations

import copy
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.coa import ChartOfAccounts
from fs_conso.models.journal_entry import (
    ConsolidationVersionSnapshot,
    JournalEntry,
    JournalEntryLine,
)

MAX_ABS_AMOUNT = 1e15


def _fmt_ver_label(version_num: int) -> str:
    if version_num <= 0:
        return "Pre-Audit"
    return f"Post-Audit v{version_num}.0"


def _sanitize_text(val: Any, max_len: int = 500) -> str:
    s = str(val or "").strip()
    if len(s) > max_len:
        s = s[:max_len]
    return s


def _parse_finite_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return 0.0
    if isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or abs(num) > MAX_ABS_AMOUNT:
        return None
    return round(num, 2)


class JournalEntryEngine:
    """Handles COA rollup options, real-time validation checks, Post-Audit aggregation, and Version Control."""

    @staticmethod
    def build_coa_account_options(
        coa: Optional[ChartOfAccounts],
        consolidated_tb: Optional[ConsolidatedTrialBalance] = None,
        entity_scope: str = "GROUP",
    ) -> List[Dict[str, Any]]:
        """Builds dynamic full-rollup COA options (L3 -> L2 -> L1 -> L0) with current balances."""
        bal_map: Dict[str, float] = {}
        desc_map: Dict[str, str] = {}
        if consolidated_tb and consolidated_tb.rows:
            for r in consolidated_tb.rows:
                code = str(r.account_code or "").strip()
                if not code:
                    continue
                desc_map[code] = str(r.account_description or code)
                if entity_scope and entity_scope != "GROUP":
                    ent_bal = float((r.entity_balances or {}).get(entity_scope, 0.0) or 0.0)
                    ent_elim = float((r.entity_eliminations or {}).get(entity_scope, 0.0) or 0.0)
                    ent_je = float((getattr(r, "entity_journal_adjustments", None) or {}).get(entity_scope, 0.0) or 0.0)
                    bal_map[code] = round(ent_bal + ent_elim + ent_je, 2)
                else:
                    bal_map[code] = round(float(r.consolidated_total or 0.0), 2)

        options: List[Dict[str, Any]] = []
        seen_codes = set()

        if coa and getattr(coa, "items", None):
            tree = coa.get_hierarchy_tree()
            l0_meta = tree.get("l0_to_meta", {})

            for it in coa.get_level_0_items():
                code = str(it.account_code or "").strip()
                if not code or code in seen_codes:
                    continue
                seen_codes.add(code)
                meta = l0_meta.get(code, {})
                stmt = str(meta.get("fs_statement") or getattr(it, "fs_statement", "BS") or "BS").upper()
                # Note: coa.get_hierarchy_tree() stores l3/l2/l1 keys in l0_to_meta
                l3 = str(meta.get("l3") or meta.get("level_3") or getattr(it, "level_3", "") or "").strip()
                l2 = str(meta.get("l2") or meta.get("level_2") or getattr(it, "level_2", "") or "").strip()
                l1 = str(meta.get("l1") or meta.get("level_1") or getattr(it, "level_1", "") or "").strip()
                fs_line = str(getattr(it, "fs_line", "") or "").strip()
                l0_name = str(it.level_0_account or it.account_name or desc_map.get(code, code)).strip()
                acc_type = (
                    it.account_type.value
                    if hasattr(it.account_type, "value")
                    else str(it.account_type or "Asset")
                )

                parts: List[str] = [stmt]
                levels_path = meta.get("levels_path") or []
                if levels_path:
                    for seg in levels_path:
                        s_seg = str(seg or "").strip()
                        if s_seg and s_seg.lower() != l0_name.lower() and s_seg not in parts:
                            parts.append(s_seg)
                    if fs_line and fs_line.lower() != l0_name.lower() and fs_line not in parts:
                        parts.append(fs_line)
                else:
                    for seg in (l3, l2, l1, fs_line):
                        if seg and seg.lower() != l0_name.lower() and seg not in parts:
                            parts.append(seg)
                rollup_prefix = " › ".join(parts)
                full_rollup = f"{rollup_prefix} › {code} - {l0_name}" if rollup_prefix else f"{code} - {l0_name}"

                options.append({
                    "account_code": code,
                    "account_name": l0_name,
                    "fs_statement": stmt,
                    "account_type": acc_type,
                    "level_3": l3,
                    "level_2": l2,
                    "level_1": l1,
                    "rollup_prefix": rollup_prefix,
                    "rollup_path": full_rollup,
                    "current_balance": bal_map.get(code, 0.0),
                })

        for code, desc in desc_map.items():
            if code in seen_codes:
                continue
            seen_codes.add(code)
            it = coa.get_item(code) if coa else None
            stmt = str(getattr(it, "fs_statement", None) or ("PL" if code.startswith(("I", "X")) else "BS")).upper()
            acc_type = (
                it.account_type.value
                if (it and hasattr(it.account_type, "value"))
                else ("Income" if code.startswith("I") else "Expense" if code.startswith("X") else "Equity" if code.startswith(("E", "O")) else "Liability" if code.startswith("L") else "Asset")
            )
            rollup_prefix = f"{stmt} › Consolidated System Account"
            options.append({
                "account_code": code,
                "account_name": desc,
                "fs_statement": stmt,
                "account_type": acc_type,
                "level_3": acc_type,
                "level_2": "",
                "level_1": "",
                "rollup_prefix": rollup_prefix,
                "rollup_path": f"{rollup_prefix} › {code} - {desc}",
                "current_balance": bal_map.get(code, 0.0),
            })

        options.sort(key=lambda o: (0 if o["fs_statement"] == "BS" else 1, o["rollup_prefix"], o["account_code"]))
        return options

    @staticmethod
    def _resolve_fx_for_entity(
        entity_code: str,
        state: Any = None,
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> Tuple[str, str, float, float, float]:
        """Resolves (entity_currency, reporting_currency, closing_rate, average_rate, historical_rate) for an entity."""
        rep_curr = (
            (getattr(company_profile, "reporting_currency", None) if company_profile else None)
            or (getattr(getattr(state, "consolidated_tb", None), "currency", None) if state else None)
            or "INR"
        ).strip().upper()

        ent_curr = None
        if hierarchy and getattr(hierarchy, "entities", None):
            ent_obj = hierarchy.get_entity(entity_code) if hasattr(hierarchy, "get_entity") else None
            if not ent_obj:
                for k, v in hierarchy.entities.items():
                    if k.lower() == entity_code.lower():
                        ent_obj = v
                        break
            if ent_obj and getattr(ent_obj, "input_currency", None):
                ent_curr = str(ent_obj.input_currency).strip().upper()

        if not ent_curr and state and getattr(state, "raw_tbs", None):
            for tb in state.raw_tbs:
                if str(getattr(tb, "entity_code", "")).strip().lower() == entity_code.lower():
                    if getattr(tb, "currency", None):
                        ent_curr = str(tb.currency).strip().upper()
                    break

        ent_curr = ent_curr or rep_curr
        if ent_curr == rep_curr:
            return ent_curr, rep_curr, 1.0, 1.0, 1.0

        closing_r = average_r = historical_r = 1.0
        fx_table = None
        if company_profile and hasattr(company_profile, "get_fx_table_for_period"):
            period = getattr(state, "period", None) if state else None
            fx_table = company_profile.get_fx_table_for_period(period)
        if not fx_table and getattr(company_profile, "company_id", None):
            try:
                from fs_conso.core.loader import load_fx_rates_for_company
                fx_table = load_fx_rates_for_company(
                    company_profile.company_id,
                    period=(getattr(state, "period", None) if state else None),
                )
            except Exception:
                fx_table = None

        fx_entry = fx_table.get_rate(ent_curr, rep_curr) if fx_table else None
        if fx_entry is not None:
            closing_r = float(getattr(fx_entry, "closing_rate", 1.0) or 1.0)
            average_r = float(getattr(fx_entry, "average_rate", closing_r) or closing_r)
            historical_r = float(getattr(fx_entry, "historical_rate", closing_r) or closing_r)
        elif state and getattr(state, "translated_tbs", None):
            # Fallback: infer rates from Step 3 translated rows if FX table wasn't passed
            for tb in state.translated_tbs:
                if str(getattr(tb, "entity_code", "")).strip().lower() == entity_code.lower():
                    for r in (getattr(tb, "rows", None) or []):
                        rt = str(getattr(r, "rate_type", "") or "").lower()
                        rv = float(getattr(r, "rate_applied", 1.0) or 1.0)
                        if rt == "closing" and rv > 0:
                            closing_r = rv
                        elif rt == "average" and rv > 0:
                            average_r = rv
                        elif rt == "historical" and rv > 0:
                            historical_r = rv
                    break
            if average_r == 1.0 and closing_r != 1.0:
                average_r = closing_r
            if historical_r == 1.0 and closing_r != 1.0:
                historical_r = closing_r

        return ent_curr, rep_curr, closing_r, average_r, historical_r

    @classmethod
    def build_entity_tb_account_options(
        cls,
        state: Any,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, str], Dict[str, Dict[str, float]], str]:
        """Builds unit-level Step 1 Trial Balance line catalogs per entity for Transactional JEs."""
        rep_curr = (
            (getattr(company_profile, "reporting_currency", None) if company_profile else None)
            or (getattr(getattr(state, "consolidated_tb", None), "currency", None) if state else None)
            or "INR"
        ).strip().upper()

        coa_tree = coa.get_hierarchy_tree() if coa else {"l0_to_meta": {}}
        l0_meta = coa_tree.get("l0_to_meta", {})

        # Map (entity_upper, local_code) -> group_code from Step 2 mapping_decisions
        mapping_by_ent_local: Dict[Tuple[str, str], str] = {}
        mapping_by_local: Dict[str, str] = {}
        for d in (getattr(state, "mapping_decisions", None) or []):
            lc = str(getattr(d, "local_code", None) or getattr(d, "source_account_code", "") or "").strip()
            gc = str(getattr(d, "group_code", "") or "").strip()
            ec = str(getattr(d, "entity_code", "") or "").strip().upper()
            if lc and gc and gc != "999999":
                if ec:
                    mapping_by_ent_local[(ec, lc)] = gc
                mapping_by_local.setdefault(lc, gc)

        # Also accumulate any already-posted Transactional local adjustments per (ent, local_code)
        posted_local_delta: Dict[Tuple[str, str], float] = {}
        for je in (getattr(state, "journal_entries", None) or []):
            if getattr(je, "entry_type", "") == "TRANSACTIONAL":
                esc = str(getattr(je, "entity_scope", "") or "").strip().upper()
                for ln in (getattr(je, "lines", None) or []):
                    lc = str(getattr(ln, "local_account_code", "") or "").strip()
                    if esc and lc:
                        posted_local_delta[(esc, lc)] = round(
                            posted_local_delta.get((esc, lc), 0.0) + float(getattr(ln, "actual_signed_amount", 0.0) or 0.0),
                            2,
                        )

        entity_tb_accounts: Dict[str, List[Dict[str, Any]]] = {}
        entity_currencies: Dict[str, str] = {}
        entity_fx_rates: Dict[str, Dict[str, float]] = {}

        for tb in (getattr(state, "raw_tbs", None) or []):
            ec = str(getattr(tb, "entity_code", "") or "").strip()
            if not ec:
                continue
            ent_curr, _, closing_r, average_r, historical_r = cls._resolve_fx_for_entity(
                ec, state=state, hierarchy=hierarchy, company_profile=company_profile
            )
            entity_currencies[ec] = ent_curr
            entity_fx_rates[ec] = {
                "closing_rate": closing_r,
                "average_rate": average_r,
                "historical_rate": historical_r,
            }
            rows_out: List[Dict[str, Any]] = []
            seen_local = set()
            for r in (getattr(tb, "rows", None) or []):
                lc = str(getattr(r, "account_code", "") or "").strip()
                if not lc or lc in seen_local:
                    continue
                seen_local.add(lc)
                ldesc = str(getattr(r, "account_description", None) or getattr(r, "account_name", "") or lc).strip()
                native_amt = float(getattr(r, "amount", None) if getattr(r, "amount", None) is not None else (float(getattr(r, "debit", 0.0) or 0.0) - float(getattr(r, "credit", 0.0) or 0.0)))
                native_amt = round(native_amt + posted_local_delta.get((ec.upper(), lc), 0.0), 2)

                gc = mapping_by_ent_local.get((ec.upper(), lc)) or mapping_by_local.get(lc) or (lc if (coa and coa.get_item(lc)) else "")
                meta = l0_meta.get(gc, {}) if gc else {}
                coa_item = coa.get_item(gc) if (coa and gc) else None
                acc_type = meta.get("account_type") or (coa_item.account_type.value if (coa_item and hasattr(coa_item.account_type, "value")) else (str(coa_item.account_type) if coa_item else "Asset"))
                fs_stmt = meta.get("fs_statement") or ("PL" if acc_type in ("Income", "Expense") else "BS")
                grp_desc = meta.get("account_name") or (coa_item.level_0_account or coa_item.account_name if coa_item else gc or ldesc)
                rollup_prefix = meta.get("rollup_prefix") or acc_type

                if ent_curr == rep_curr:
                    fx_rate, fx_type = 1.0, "Identity"
                elif acc_type in ("Income", "Expense"):
                    fx_rate, fx_type = average_r, "Average"
                elif acc_type == "Equity":
                    fx_rate, fx_type = historical_r, "Historical"
                else:
                    fx_rate, fx_type = closing_r, "Closing"

                rows_out.append({
                    "account_code": lc,
                    "local_account_code": lc,
                    "local_description": ldesc,
                    "group_coa_code": gc or lc,
                    "group_coa_desc": grp_desc,
                    "account_type": acc_type,
                    "fs_statement": fs_stmt,
                    "rollup_prefix": rollup_prefix,
                    "rollup_path": f"{rollup_prefix} › {gc or lc} - {grp_desc}",
                    "native_currency": ent_curr,
                    "native_balance": native_amt,
                    "base_balance": round(native_amt * fx_rate, 2),
                    "fx_rate": fx_rate,
                    "fx_rate_type": fx_type,
                })
            entity_tb_accounts[ec] = rows_out

        return entity_tb_accounts, entity_currencies, entity_fx_rates, rep_curr

    @classmethod
    def validate_and_build_entry(
        cls,
        payload: Dict[str, Any],
        coa: Optional[ChartOfAccounts],
        consolidated_tb: Optional[ConsolidatedTrialBalance],
        valid_entities: Optional[List[str]] = None,
        require_author_and_rationale: bool = True,
        state: Any = None,
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> Dict[str, Any]:
        """Validates an incoming Transactional or Presentational entry and resolves normalized lines."""
        entry_type = str(payload.get("entry_type") or "TRANSACTIONAL").strip().upper()
        if entry_type not in ("TRANSACTIONAL", "PRESENTATIONAL"):
            entry_type = "TRANSACTIONAL"

        raw_scope = str(payload.get("entity_scope") or "GROUP").strip() or "GROUP"
        if not valid_entities:
            inferred: List[str] = []
            for ec in (getattr(consolidated_tb, "entity_codes", None) or []):
                if ec and ec not in inferred:
                    inferred.append(ec)
            for tb in (getattr(state, "raw_tbs", None) or []):
                ec = str(getattr(tb, "entity_code", "") or "").strip()
                if ec and ec not in inferred:
                    inferred.append(ec)
            if hierarchy and getattr(hierarchy, "entities", None):
                for ec in hierarchy.entities.keys():
                    if ec and ec not in inferred:
                        inferred.append(ec)
            valid_entities = inferred
        entity_scope = "GROUP"
        scope_error = None
        if raw_scope.upper() == "GROUP":
            entity_scope = "GROUP"
        elif valid_entities:
            matched_ent = next((e for e in valid_entities if e.lower() == raw_scope.lower()), None)
            if matched_ent:
                entity_scope = matched_ent
            else:
                scope_error = f"Entity scope '{raw_scope}' does not exist in this run's perimeter ({', '.join(valid_entities)})."
        else:
            scope_error = f"Entity scope '{raw_scope}' is invalid (only 'GROUP' is available)."

        created_by = _sanitize_text(payload.get("created_by") or "", 120)
        rationale = _sanitize_text(payload.get("rationale") or "", 1000)
        audit_ref = _sanitize_text(payload.get("audit_ref") or "", 120)
        entry_date = _sanitize_text(payload.get("entry_date") or "", 40)

        options = cls.build_coa_account_options(coa, consolidated_tb, entity_scope=entity_scope)
        opt_by_code = {o["account_code"]: o for o in options}

        checks: List[Dict[str, str]] = []
        errors: List[str] = []
        warnings: List[str] = []
        lines: List[JournalEntryLine] = []
        presentational_meta: Optional[Dict[str, Any]] = None
        actual_currency = ""
        reporting_currency = ""
        actual_total_debit = 0.0
        actual_total_credit = 0.0
        fctr_amount = 0.0

        if scope_error:
            errors.append(scope_error)
            checks.append({"id": "scope", "label": "Entity Scope", "status": "FAIL", "detail": scope_error})

        if entry_type == "PRESENTATIONAL":
            src_code = str(payload.get("source_account_code") or "").strip()
            move_mode = str(payload.get("move_mode") or "PARTIAL").strip().upper()
            if move_mode not in ("FULL", "PARTIAL", "SPLIT", "CONSOLIDATE"):
                move_mode = "PARTIAL"

            raw_sources = payload.get("source_lines") or []
            raw_targets = payload.get("target_lines") or []
            if not raw_targets and payload.get("target_account_code"):
                raw_targets = [{"account_code": payload.get("target_account_code"), "amount": payload.get("amount")}]
            if move_mode != "CONSOLIDATE" and len(raw_sources) > 1:
                move_mode = "CONSOLIDATE"
            elif move_mode not in ("SPLIT", "CONSOLIDATE") and len(raw_targets) > 1:
                move_mode = "SPLIT"

            src_opt = opt_by_code.get(src_code)
            src_bal = float(src_opt["current_balance"]) if src_opt else 0.0

            if move_mode == "CONSOLIDATE":
                # Many-to-One Reverse-Distribute: merge multiple source COA lines into 1 target COA account
                tgt_code = str(payload.get("target_account_code") or (raw_targets[0].get("account_code") if raw_targets else "") or "").strip()
                tgt_opt = opt_by_code.get(tgt_code)
                valid_sources: List[Tuple[Dict[str, Any], float]] = []
                bad_src = False
                bad_src_amt = False
                seen_srcs = set()
                for rs in raw_sources:
                    s_code = str(rs.get("account_code") or "").strip()
                    s_opt = opt_by_code.get(s_code)
                    s_amt = _parse_finite_float(rs.get("amount"))
                    if not s_opt or s_code == tgt_code or s_code in seen_srcs:
                        bad_src = True
                    else:
                        seen_srcs.add(s_code)
                    if s_amt is None or s_amt <= 0.009:
                        bad_src_amt = True
                    elif s_opt:
                        valid_sources.append((s_opt, s_amt))

                if not tgt_opt or bad_src or len(valid_sources) < 2:
                    errors.append("Select at least 2 distinct Source COA accounts and a distinct Target COA account.")
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "FAIL", "detail": "Need >=2 distinct sources & 1 target"})
                else:
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "PASS", "detail": f"{len(valid_sources)} sources → {tgt_code}"})

                total_merged = round(sum(a for _, a in valid_sources), 2)
                if bad_src_amt or total_merged <= 0.009:
                    errors.append("Every source line must have a positive finite amount.")
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "FAIL", "detail": "Check source amounts"})
                else:
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "PASS", "detail": f"{total_merged:,.2f}"})

                if tgt_opt and not bad_src and not bad_src_amt and len(valid_sources) >= 2 and total_merged > 0.009:
                    src_meta_list = []
                    net_target_delta = 0.0
                    cross_stmt = False
                    for s_opt, s_amt in valid_sources:
                        s_bal = float(s_opt["current_balance"])
                        if abs(s_bal) >= 0.01:
                            s_dir = 1.0 if s_bal > 0 else -1.0
                        else:
                            s_dir = -1.0 if s_opt.get("account_type") in ("Liability", "Equity", "Income") else 1.0
                        s_moved_signed = round(s_amt * s_dir, 2)
                        s_delta = round(-s_moved_signed, 2)
                        net_target_delta = round(net_target_delta + s_moved_signed, 2)
                        if s_opt["fs_statement"] != tgt_opt["fs_statement"]:
                            cross_stmt = True
                        lines.append(JournalEntryLine(
                            account_code=s_opt["account_code"],
                            account_description=s_opt["account_name"],
                            coa_rollup_path=s_opt["rollup_path"],
                            fs_statement=s_opt["fs_statement"],
                            account_type=s_opt["account_type"],
                            debit=round(s_delta, 2) if s_delta > 0 else 0.0,
                            credit=round(-s_delta, 2) if s_delta < 0 else 0.0,
                            signed_amount=s_delta,
                        ))
                        src_meta_list.append({
                            "account_code": s_opt["account_code"],
                            "account_name": s_opt["account_name"],
                            "amount": s_amt,
                            "before": s_bal,
                            "after": round(s_bal + s_delta, 2),
                        })

                    tgt_bal = float(tgt_opt["current_balance"])
                    lines.append(JournalEntryLine(
                        account_code=tgt_code,
                        account_description=tgt_opt["account_name"],
                        coa_rollup_path=tgt_opt["rollup_path"],
                        fs_statement=tgt_opt["fs_statement"],
                        account_type=tgt_opt["account_type"],
                        debit=round(net_target_delta, 2) if net_target_delta > 0 else 0.0,
                        credit=round(-net_target_delta, 2) if net_target_delta < 0 else 0.0,
                        signed_amount=net_target_delta,
                    ))
                    presentational_meta = {
                        "source_account_code": valid_sources[0][0]["account_code"],
                        "source_account_name": f"{len(valid_sources)} source accounts",
                        "source_lines": src_meta_list,
                        "target_account_code": tgt_code,
                        "target_account_name": tgt_opt["account_name"],
                        "move_mode": "CONSOLIDATE",
                        "amount": total_merged,
                        "moved_signed": net_target_delta,
                        "target_before": tgt_bal,
                        "target_after": round(tgt_bal + net_target_delta, 2),
                    }
                    if abs(sum(l.signed_amount for l in lines)) >= 0.01:
                        errors.append("Merged source signs net to zero; ensure source accounts do not cancel each other.")
                        checks.append({"id": "balance", "label": "Zero-Sum Reclass (Dr = Cr)", "status": "FAIL", "detail": "Net 0 move"})
                    else:
                        checks.append({"id": "balance", "label": "Zero-Sum Reclass (Dr = Cr)", "status": "PASS", "detail": "Net 0.00"})
                    if cross_stmt:
                        w = f"Cross-statement merge into {tgt_opt['fs_statement']} changes Net Profit — consider Transactional if adjusting earnings."
                        warnings.append(w)
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "WARN", "detail": w})
                    else:
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "PASS", "detail": f"All in {tgt_opt['fs_statement']}"})
            elif move_mode == "SPLIT" or len(raw_targets) > 1:
                # 1-to-Many Presentational Split: move sum(targets) out of source into multiple target COA accounts
                valid_targets: List[Tuple[Dict[str, Any], float]] = []
                bad_tgt = False
                bad_tgt_amt = False
                seen_tgts = set()
                for rt in raw_targets:
                    t_code = str(rt.get("account_code") or "").strip()
                    t_opt = opt_by_code.get(t_code)
                    t_amt = _parse_finite_float(rt.get("amount"))
                    if not t_opt or t_code == src_code or t_code in seen_tgts:
                        bad_tgt = True
                    else:
                        seen_tgts.add(t_code)
                    if t_amt is None or t_amt <= 0.009:
                        bad_tgt_amt = True
                    elif t_opt:
                        valid_targets.append((t_opt, t_amt))

                if not src_opt or bad_tgt or not valid_targets:
                    errors.append("Select a valid Source COA account and distinct Target COA accounts.")
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "FAIL", "detail": "Invalid/duplicate target accounts"})
                else:
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "PASS", "detail": f"{src_code} → {len(valid_targets)} targets"})

                total_split = round(sum(a for _, a in valid_targets), 2)
                if bad_tgt_amt or total_split <= 0.009:
                    errors.append("Every target split line must have a positive finite amount.")
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "FAIL", "detail": "Check target amounts"})
                else:
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "PASS", "detail": f"{total_split:,.2f}"})

                if src_opt and not bad_tgt and not bad_tgt_amt and total_split > 0.009:
                    if abs(src_bal) >= 0.01:
                        sign_dir = 1.0 if src_bal > 0 else -1.0
                    else:
                        is_cr_nat = src_opt.get("account_type") in ("Liability", "Equity", "Income")
                        sign_dir = -1.0 if is_cr_nat else 1.0

                    src_moved_signed = round(total_split * sign_dir, 2)
                    src_delta = round(-src_moved_signed, 2)
                    lines.append(JournalEntryLine(
                        account_code=src_code,
                        account_description=src_opt["account_name"],
                        coa_rollup_path=src_opt["rollup_path"],
                        fs_statement=src_opt["fs_statement"],
                        account_type=src_opt["account_type"],
                        debit=round(src_delta, 2) if src_delta > 0 else 0.0,
                        credit=round(-src_delta, 2) if src_delta < 0 else 0.0,
                        signed_amount=src_delta,
                    ))
                    tgt_meta_list = []
                    cross_stmt = False
                    for t_opt, t_amt in valid_targets:
                        t_delta = round(t_amt * sign_dir, 2)
                        if t_opt["fs_statement"] != src_opt["fs_statement"]:
                            cross_stmt = True
                        lines.append(JournalEntryLine(
                            account_code=t_opt["account_code"],
                            account_description=t_opt["account_name"],
                            coa_rollup_path=t_opt["rollup_path"],
                            fs_statement=t_opt["fs_statement"],
                            account_type=t_opt["account_type"],
                            debit=round(t_delta, 2) if t_delta > 0 else 0.0,
                            credit=round(-t_delta, 2) if t_delta < 0 else 0.0,
                            signed_amount=t_delta,
                        ))
                        t_bal = float(t_opt["current_balance"])
                        tgt_meta_list.append({
                            "account_code": t_opt["account_code"],
                            "account_name": t_opt["account_name"],
                            "amount": t_amt,
                            "before": t_bal,
                            "after": round(t_bal + t_delta, 2),
                        })
                    presentational_meta = {
                        "source_account_code": src_code,
                        "source_account_name": src_opt["account_name"],
                        "target_account_code": valid_targets[0][0]["account_code"],
                        "target_account_name": f"{len(valid_targets)} target accounts",
                        "target_lines": tgt_meta_list,
                        "move_mode": "SPLIT",
                        "amount": total_split,
                        "moved_signed": src_moved_signed,
                        "source_before": src_bal,
                        "source_after": round(src_bal + src_delta, 2),
                    }
                    checks.append({"id": "balance", "label": "Zero-Sum Reclass (Dr = Cr)", "status": "PASS", "detail": "Net 0.00"})
                    if cross_stmt:
                        w = f"Cross-statement move from {src_opt['fs_statement']} changes Net Profit — consider Transactional if adjusting earnings."
                        warnings.append(w)
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "WARN", "detail": w})
                    else:
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "PASS", "detail": f"All in {src_opt['fs_statement']}"})
            else:
                tgt_code = str(raw_targets[0].get("account_code") if raw_targets else (payload.get("target_account_code") or "")).strip()
                tgt_opt = opt_by_code.get(tgt_code)

                if not src_opt or not tgt_opt:
                    errors.append("Select valid 'Move Out Of' and 'Move Into' COA accounts.")
                    checks.append({"id": "accounts", "label": "Valid COA Accounts", "status": "FAIL", "detail": "Missing account selection"})
                elif src_code == tgt_code:
                    errors.append("Source and Target accounts cannot be identical.")
                    checks.append({"id": "accounts", "label": "Distinct Accounts", "status": "FAIL", "detail": "Same account selected on both sides"})
                else:
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "PASS", "detail": f"{src_code} → {tgt_code}"})

                tgt_bal = float(tgt_opt["current_balance"]) if tgt_opt else 0.0

                if move_mode == "FULL":
                    moved_signed = round(src_bal, 2)
                    raw_amt: Optional[float] = round(abs(moved_signed), 2)
                else:
                    raw_amt = _parse_finite_float(raw_targets[0].get("amount") if raw_targets else payload.get("amount"))
                    if raw_amt is None or raw_amt <= 0:
                        moved_signed = 0.0
                    elif abs(src_bal) >= 0.01:
                        moved_signed = raw_amt if src_bal > 0 else -raw_amt
                    else:
                        is_credit_nat = bool(src_opt and src_opt.get("account_type") in ("Liability", "Equity", "Income"))
                        moved_signed = -raw_amt if is_credit_nat else raw_amt

                if raw_amt is None:
                    errors.append("Amount must be a valid finite number.")
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "FAIL", "detail": "Invalid number"})
                elif raw_amt <= 0.009:
                    msg = (
                        "Source account balance is 0.00 (nothing to move)."
                        if move_mode == "FULL"
                        else "Amount to reclassify must be greater than zero."
                    )
                    errors.append(msg)
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "FAIL", "detail": msg})
                else:
                    checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "PASS", "detail": f"{raw_amt:,.2f}"})

                if src_opt and tgt_opt and raw_amt is not None and raw_amt > 0.009 and src_code != tgt_code:
                    src_delta = round(-moved_signed, 2)
                    tgt_delta = round(moved_signed, 2)
                    lines = [
                        JournalEntryLine(
                            account_code=src_code,
                            account_description=src_opt["account_name"],
                            coa_rollup_path=src_opt["rollup_path"],
                            fs_statement=src_opt["fs_statement"],
                            account_type=src_opt["account_type"],
                            debit=round(src_delta, 2) if src_delta > 0 else 0.0,
                            credit=round(-src_delta, 2) if src_delta < 0 else 0.0,
                            signed_amount=src_delta,
                        ),
                        JournalEntryLine(
                            account_code=tgt_code,
                            account_description=tgt_opt["account_name"],
                            coa_rollup_path=tgt_opt["rollup_path"],
                            fs_statement=tgt_opt["fs_statement"],
                            account_type=tgt_opt["account_type"],
                            debit=round(tgt_delta, 2) if tgt_delta > 0 else 0.0,
                            credit=round(-tgt_delta, 2) if tgt_delta < 0 else 0.0,
                            signed_amount=tgt_delta,
                        ),
                    ]
                    presentational_meta = {
                        "source_account_code": src_code,
                        "source_account_name": src_opt["account_name"],
                        "target_account_code": tgt_code,
                        "target_account_name": tgt_opt["account_name"],
                        "move_mode": move_mode,
                        "amount": raw_amt,
                        "moved_signed": moved_signed,
                        "source_before": src_bal,
                        "source_after": round(src_bal + src_delta, 2),
                        "target_before": tgt_bal,
                        "target_after": round(tgt_bal + tgt_delta, 2),
                    }
                    checks.append({"id": "balance", "label": "Zero-Sum Reclass (Dr = Cr)", "status": "PASS", "detail": "Net 0.00"})
                    if src_opt["fs_statement"] != tgt_opt["fs_statement"]:
                        w = f"Cross-statement move ({src_opt['fs_statement']} → {tgt_opt['fs_statement']}) changes Net Profit — consider Transactional if adjusting earnings."
                        warnings.append(w)
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "WARN", "detail": w})
                    else:
                        checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "PASS", "detail": f"Both in {src_opt['fs_statement']}"})
        else:
            raw_lines = payload.get("lines") or []
            if not raw_lines and (payload.get("debit_account_code") or payload.get("credit_account_code")):
                d_amt = _parse_finite_float(payload.get("debit_amount") if payload.get("debit_amount") is not None else payload.get("amount"))
                c_amt = _parse_finite_float(payload.get("credit_amount") if payload.get("credit_amount") is not None else d_amt)
                raw_lines = [
                    {"account_code": payload.get("debit_account_code"), "debit": d_amt, "credit": 0.0},
                    {"account_code": payload.get("credit_account_code"), "debit": 0.0, "credit": c_amt},
                ]

            entity_tb_by_local: Dict[str, Dict[str, Any]] = {}
            ent_curr = (getattr(consolidated_tb, "currency", None) or "INR").strip().upper()
            rep_curr = ent_curr
            if state is not None and entity_scope != "GROUP":
                tb_map, cur_map, _, resolved_rep = cls.build_entity_tb_account_options(
                    state=state, coa=coa, hierarchy=hierarchy, company_profile=company_profile
                )
                rep_curr = resolved_rep
                ent_curr = cur_map.get(entity_scope, rep_curr)
                for item in tb_map.get(entity_scope, []):
                    entity_tb_by_local[item["local_account_code"]] = item
            elif company_profile is not None:
                rep_curr = (getattr(company_profile, "reporting_currency", None) or rep_curr).strip().upper()
                ent_curr = rep_curr

            actual_currency = ent_curr
            reporting_currency = rep_curr
            use_unit_tb_fx = bool(entity_scope != "GROUP" and entity_tb_by_local)

            if len(raw_lines) < 2:
                errors.append("Transactional journal entry must have at least 2 lines (Debit and Credit).")
                checks.append({"id": "lines", "label": "Minimum 2 Lines", "status": "FAIL", "detail": "Provide at least 1 Debit and 1 Credit line"})
            else:
                bad_acct = False
                bad_amt = False
                line_keys: List[str] = []
                for rl in raw_lines:
                    lcode = str(rl.get("local_account_code") or rl.get("account_code") or "").strip()
                    tb_opt = entity_tb_by_local.get(lcode) if use_unit_tb_fx else None
                    grp_code = tb_opt["group_coa_code"] if tb_opt else str(rl.get("account_code") or lcode).strip()
                    opt = opt_by_code.get(grp_code)

                    dr_raw = _parse_finite_float(rl.get("actual_debit") if rl.get("actual_debit") not in (None, "") else rl.get("debit"))
                    cr_raw = _parse_finite_float(rl.get("actual_credit") if rl.get("actual_credit") not in (None, "") else rl.get("credit"))

                    if use_unit_tb_fx:
                        if not tb_opt or (not opt and not tb_opt.get("group_coa_code")):
                            bad_acct = True
                    else:
                        if not opt:
                            bad_acct = True

                    if dr_raw is None or cr_raw is None or dr_raw < 0 or cr_raw < 0 or (dr_raw > 0 and cr_raw > 0) or (dr_raw == 0 and cr_raw == 0):
                        bad_amt = True

                    if (tb_opt or opt) and dr_raw is not None and cr_raw is not None:
                        line_keys.append(lcode if use_unit_tb_fx else grp_code)
                        act_signed = round(dr_raw - cr_raw, 2)
                        if tb_opt:
                            fx_rate = float(tb_opt.get("fx_rate") or 1.0)
                            fx_type = str(tb_opt.get("fx_rate_type") or "Identity")
                            acc_name = tb_opt.get("group_coa_desc") or (opt["account_name"] if opt else tb_opt["local_description"])
                            rollup_path = tb_opt.get("rollup_path") or (opt["rollup_path"] if opt else grp_code)
                            fs_stmt = tb_opt.get("fs_statement") or (opt["fs_statement"] if opt else "BS")
                            acc_type = tb_opt.get("account_type") or (opt["account_type"] if opt else "Asset")
                            loc_code = tb_opt["local_account_code"]
                            loc_desc = tb_opt["local_description"]
                        else:
                            fx_rate = 1.0
                            fx_type = "Identity"
                            acc_name = opt["account_name"]
                            rollup_path = opt["rollup_path"]
                            fs_stmt = opt["fs_statement"]
                            acc_type = opt["account_type"]
                            loc_code = None
                            loc_desc = ""

                        base_dr = round(dr_raw * fx_rate, 2)
                        base_cr = round(cr_raw * fx_rate, 2)
                        base_signed = round(base_dr - base_cr, 2)
                        lines.append(JournalEntryLine(
                            account_code=grp_code,
                            account_description=acc_name,
                            coa_rollup_path=rollup_path,
                            fs_statement=fs_stmt,
                            account_type=acc_type,
                            debit=base_dr,
                            credit=base_cr,
                            signed_amount=base_signed,
                            local_account_code=loc_code,
                            local_description=loc_desc,
                            actual_currency=ent_curr,
                            actual_debit=dr_raw,
                            actual_credit=cr_raw,
                            actual_signed_amount=act_signed,
                            fx_rate=fx_rate,
                            fx_rate_type=fx_type,
                            is_fctr_plug=False,
                        ))

                if bad_acct:
                    errors.append(
                        "Every journal line must map to a valid entity Trial Balance account."
                        if use_unit_tb_fx
                        else "Every journal line must map to a valid Level 0 COA account."
                    )
                    checks.append({"id": "accounts", "label": "Valid TB Accounts" if use_unit_tb_fx else "Valid COA Accounts", "status": "FAIL", "detail": "Invalid or missing account"})
                elif len(set(line_keys)) < 2:
                    errors.append("Debit and Credit must target distinct accounts.")
                    checks.append({"id": "accounts", "label": "Distinct Accounts", "status": "FAIL", "detail": "Same account used on all lines"})
                else:
                    checks.append({"id": "accounts", "label": "Valid Distinct Accounts", "status": "PASS", "detail": f"{len(lines)} lines valid"})

                if bad_amt:
                    errors.append("Each line must have a finite positive amount in either Debit or Credit (never both, zero, or NaN).")
                    checks.append({"id": "amount", "label": "Positive Line Amounts", "status": "FAIL", "detail": "Check Debit/Credit amounts"})
                else:
                    checks.append({"id": "amount", "label": "Positive Line Amounts", "status": "PASS", "detail": "All lines > 0"})

                actual_total_debit = round(sum(l.actual_debit for l in lines), 2)
                actual_total_credit = round(sum(l.actual_credit for l in lines), 2)
                act_diff = round(actual_total_debit - actual_total_credit, 2)
                if bad_amt or abs(act_diff) >= 0.01:
                    if not bad_amt:
                        errors.append(f"Journal entry is out of balance in {ent_curr} by {abs(act_diff):,.2f} (Debit {actual_total_debit:,.2f} vs Credit {actual_total_credit:,.2f}).")
                    checks.append({"id": "balance", "label": f"Debit = Credit ({ent_curr})", "status": "FAIL", "detail": "Invalid amounts" if bad_amt else f"Diff {act_diff:+,.2f}"})
                elif actual_total_debit <= 0:
                    errors.append("Total Debit/Credit must be greater than zero.")
                    checks.append({"id": "balance", "label": f"Debit = Credit ({ent_curr})", "status": "FAIL", "detail": "Zero total"})
                else:
                    checks.append({"id": "balance", "label": f"Debit = Credit ({ent_curr})", "status": "PASS", "detail": f"Balanced at {ent_curr} {actual_total_debit:,.2f}"})

                    # Ind AS 21 per-transaction FCTR plug when crossing rate types in foreign currency
                    net_base_before_fctr = round(sum(l.signed_amount for l in lines), 2)
                    if ent_curr != rep_curr and abs(net_base_before_fctr) >= 0.01:
                        fctr_amount = round(-net_base_before_fctr, 2)
                        from fs_conso.core.coa_resolver import COATargetResolver
                        fctr_target = COATargetResolver.resolve_consolidation_targets(coa, use_ai=False).fctr if coa else None
                        fctr_code = fctr_target.code if fctr_target else "O620102"
                        fctr_opt = opt_by_code.get(fctr_code)
                        fctr_name = (fctr_opt["account_name"] if fctr_opt else (fctr_target.name if fctr_target else "Foreign Currency Translation Reserve (FCTR Plug)"))
                        fctr_rollup = (fctr_opt["rollup_path"] if fctr_opt else (fctr_target.rollup_path if fctr_target and fctr_target.rollup_path else f"BS › Equity › {fctr_code} - {fctr_name}"))
                        lines.append(JournalEntryLine(
                            account_code=fctr_code,
                            account_description=fctr_name,
                            coa_rollup_path=fctr_rollup,
                            fs_statement=(fctr_target.statement_type if fctr_target else "BS"),
                            account_type=(fctr_target.classification if fctr_target else "Equity"),
                            debit=round(fctr_amount, 2) if fctr_amount > 0 else 0.0,
                            credit=round(-fctr_amount, 2) if fctr_amount < 0 else 0.0,
                            signed_amount=fctr_amount,
                            local_account_code=fctr_code,
                            local_description="FCTR Translation Plug (Ind AS 21)",
                            actual_currency=ent_curr,
                            actual_debit=0.0,
                            actual_credit=0.0,
                            actual_signed_amount=0.0,
                            fx_rate=1.0,
                            fx_rate_type="FCTR_Plug",
                            is_fctr_plug=True,
                        ))
                        checks.append({"id": "fctr", "label": f"Ind AS 21 FCTR ({rep_curr})", "status": "PASS", "detail": f"{fctr_code} {fctr_amount:+,.2f}"})
                    elif ent_curr != rep_curr:
                        checks.append({"id": "fctr", "label": f"Ind AS 21 FCTR ({rep_curr})", "status": "PASS", "detail": "0.00 (Same rate type)"})

        if require_author_and_rationale:
            if not created_by:
                errors.append("'Entered By' author name is required for audit traceability.")
            if not rationale:
                errors.append("Audit rationale / narration is required for every entry.")
            if created_by and rationale:
                checks.append({"id": "audit_meta", "label": "Author & Rationale", "status": "PASS", "detail": created_by})
            else:
                checks.append({"id": "audit_meta", "label": "Author & Rationale", "status": "FAIL", "detail": "Author & Rationale required"})

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
            "entry_type": entry_type,
            "entity_scope": entity_scope,
            "created_by": created_by or "Auditor",
            "rationale": rationale,
            "audit_ref": audit_ref,
            "entry_date": entry_date,
            "actual_currency": actual_currency or reporting_currency,
            "reporting_currency": reporting_currency,
            "actual_total_debit": actual_total_debit,
            "actual_total_credit": actual_total_credit,
            "fctr_amount": fctr_amount,
            "lines": lines,
            "presentational_meta": presentational_meta,
            "total_debit": round(sum(l.debit for l in lines), 2),
            "total_credit": round(sum(l.credit for l in lines), 2),
        }

    @staticmethod
    def ensure_pre_audit_snapshot(state: Any) -> ConsolidationVersionSnapshot:
        """Locks and snapshots the untouched Pre-Audit baseline (v0) before the first JE is applied."""
        versions = getattr(state, "audit_versions", None)
        if versions is None:
            state.audit_versions = {}
            versions = state.audit_versions

        if "0" in versions and versions["0"] is not None:
            return versions["0"]

        if not state.consolidated_tb:
            raise ValueError("Cannot create Pre-Audit snapshot before Step 6 Consolidated TB is generated.")

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ctb_copy = copy.deepcopy(state.consolidated_tb)
        for row in ctb_copy.rows:
            if row.pre_audit_consolidated_total is None:
                row.pre_audit_consolidated_total = round(float(row.consolidated_total or 0.0), 2)

        pre_bs = (state.financial_statements or {}).get("balance_sheet")
        pre_pl = (state.financial_statements or {}).get("profit_and_loss")
        pre_cf = copy.deepcopy(getattr(state, "cash_flow_statement", None) or {})
        pre_notes = copy.deepcopy(getattr(state, "note_disclosures", None) or {})
        pre_metrics = JournalEntryEngine.compute_statement_summary_metrics(pre_bs, pre_pl, ctb_copy)
        pre_health = JournalEntryEngine.compute_post_audit_health_checks(ctb_copy, pre_bs, pre_pl, pre_cf, pre_notes)

        snap = ConsolidationVersionSnapshot(
            version_num=0,
            version_label="Pre-Audit",
            status="FROZEN",
            created_at=now_str,
            frozen_at=now_str,
            frozen_by="System (Auto-Locked on First Audit Entry)",
            freeze_note="Original Consolidated Trial Balance & Financial Statements prior to Step 6B audit adjustments.",
            consolidated_tb=ctb_copy.model_dump(mode="json"),
            financial_statements=copy.deepcopy(state.financial_statements or {}),
            cash_flow_statement=pre_cf,
            equity_changes_statement=copy.deepcopy(getattr(state, "equity_changes_statement", None) or {}),
            note_disclosures=pre_notes,
            custom_disclosures=copy.deepcopy(getattr(state, "custom_disclosures", None) or []),
            entry_count=0,
            transactional_count=0,
            presentational_count=0,
            net_pnl_impact=0.0,
            reclass_volume=0.0,
            summary_metrics=pre_metrics,
            health_checks=pre_health,
        )
        versions["0"] = snap
        return snap

    @classmethod
    def _build_ctb_and_aggregates(
        cls,
        pre_snap: ConsolidationVersionSnapshot,
        entries: List[JournalEntry],
        version_num: int,
        coa: Optional[ChartOfAccounts],
    ) -> Tuple[ConsolidatedTrialBalance, int, int, int, float, float]:
        """Pure computation helper returning (ctb, total_cnt, trans_cnt, reclass_cnt, pnl_impact, reclass_vol)."""
        base_ctb = ConsolidatedTrialBalance(**copy.deepcopy(pre_snap.consolidated_tb))
        active_entries = [
            e for e in (entries or [])
            if int(getattr(e, "version", 1)) <= int(version_num)
        ]

        trans_map: Dict[str, float] = {}
        reclass_map: Dict[str, float] = {}
        ent_je_map: Dict[str, Dict[str, float]] = {}
        refs_map: Dict[str, List[Dict[str, Any]]] = {}

        trans_cnt = 0
        reclass_cnt = 0
        reclass_vol = 0.0
        pnl_impact = 0.0

        coa_tree = coa.get_hierarchy_tree() if coa else {"l0_to_meta": {}}
        l0_meta = coa_tree.get("l0_to_meta", {})

        for je in active_entries:
            if je.entry_type == "PRESENTATIONAL":
                reclass_cnt += 1
            else:
                trans_cnt += 1

            for ln in je.lines:
                code = str(ln.account_code or "").strip()
                if not code:
                    continue
                signed_amt = round(float(ln.signed_amount or 0.0), 2)
                if je.entry_type == "PRESENTATIONAL":
                    reclass_map[code] = round(reclass_map.get(code, 0.0) + signed_amt, 2)
                else:
                    trans_map[code] = round(trans_map.get(code, 0.0) + signed_amt, 2)

                if je.entity_scope and je.entity_scope != "GROUP":
                    if code not in ent_je_map:
                        ent_je_map[code] = {}
                    ent_je_map[code][je.entity_scope] = round(
                        ent_je_map[code].get(je.entity_scope, 0.0) + signed_amt, 2
                    )

                refs_map.setdefault(code, []).append({
                    "entry_id": je.entry_id,
                    "entry_type": je.entry_type,
                    "version": je.version,
                    "entity_scope": je.entity_scope,
                    "signed_amount": signed_amt,
                    "debit": float(ln.debit or 0.0),
                    "credit": float(ln.credit or 0.0),
                    "created_by": je.created_by,
                    "created_at": je.created_at,
                    "rationale": je.rationale,
                    "reverses_entry_id": je.reverses_entry_id,
                })

                stmt = ln.fs_statement or (l0_meta.get(code, {}).get("fs_statement") if code in l0_meta else "BS")
                if str(stmt).upper() == "PL":
                    pnl_impact = round(pnl_impact - signed_amt, 2)

        existing_codes = {r.account_code for r in base_ctb.rows}
        extra_codes = (set(trans_map.keys()) | set(reclass_map.keys())) - existing_codes
        for ex_code in sorted(extra_codes):
            it = coa.get_item(ex_code) if coa else None
            desc = (it.level_0_account or it.account_name) if it else ex_code
            base_ctb.rows.append(ConsolidatedTBRow(
                account_code=ex_code,
                account_description=desc,
                entity_balances={e: 0.0 for e in base_ctb.entity_codes},
                entity_eliminations={e: 0.0 for e in base_ctb.entity_codes},
                total_entities=0.0,
                eliminations=0.0,
                adjustments=0.0,
                consolidated_total=0.0,
                pre_audit_consolidated_total=0.0,
            ))

        for row in base_ctb.rows:
            code = str(row.account_code or "").strip()
            pre_val = round(
                float(row.pre_audit_consolidated_total if row.pre_audit_consolidated_total is not None else row.consolidated_total or 0.0),
                2,
            )
            t_adj = round(trans_map.get(code, 0.0), 2)
            p_rcl = round(reclass_map.get(code, 0.0), 2)
            row.pre_audit_consolidated_total = pre_val
            row.transactional_adjustments = t_adj
            row.presentational_reclass = p_rcl
            row.entity_journal_adjustments = ent_je_map.get(code, {})
            row.journal_entry_refs = refs_map.get(code, [])
            row.consolidated_total = round(pre_val + t_adj + p_rcl, 2)

        reclass_vol = round(sum(abs(v) for v in reclass_map.values()) / 2.0, 2)
        return base_ctb, len(active_entries), trans_cnt, reclass_cnt, round(pnl_impact, 2), reclass_vol

    @classmethod
    def recompute_post_audit_version(
        cls,
        state: Any,
        version_num: int,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> ConsolidationVersionSnapshot:
        """Recomputes Consolidated TB and all 5 Step 7 tabs for a Post-Audit version, carrying prior version Step 7 edits forward."""
        pre_snap = cls.ensure_pre_audit_snapshot(state)
        base_ctb, total_cnt, trans_cnt, reclass_cnt, pnl_impact, reclass_vol = cls._build_ctb_and_aggregates(
            pre_snap=pre_snap,
            entries=getattr(state, "journal_entries", None) or [],
            version_num=version_num,
            coa=coa,
        )

        # Carry Step 7 structures from existing_snap -> previous version (vN-1) -> pre_snap (v0)
        versions = getattr(state, "audit_versions", None) or {}
        existing_snap = versions.get(str(version_num))
        prior_ver_snap = None
        for k in range(int(version_num) - 1, -1, -1):
            if str(k) in versions and versions[str(k)] is not None:
                prior_ver_snap = versions[str(k)]
                break
        source_snap = existing_snap or prior_ver_snap or pre_snap

        # Rebuild Step 7 Tabs 1 & 2 (BS & PL)
        bs = FinancialStatementBuilder.build_balance_sheet(base_ctb, coa=coa, entity_hierarchy=hierarchy)
        pl = FinancialStatementBuilder.build_profit_and_loss(base_ctb, coa=coa, entity_hierarchy=hierarchy)
        fin_stmts = {"balance_sheet": bs, "profit_and_loss": pl}

        # Note disclosures carried from source snapshot (or state if viewing active draft)
        note_out = copy.deepcopy(
            (getattr(state, "note_disclosures", None) if (existing_snap and int(getattr(state, "active_audit_version", 0)) == int(version_num)) else None)
            or source_snap.note_disclosures
            or getattr(state, "note_disclosures", None)
            or {}
        )

        # Build hydrated note_grids & shared prior_ctx cache ONCE across CF, SOCIE, and Custom Disclosures
        shared_note_grids = cls._build_hydrated_note_grids_once(state, note_out)
        prior_ctx_cache: Dict[Optional[str], Dict[str, Any]] = {}

        # Recompute Step 7 Tab 3 (Cash Flow Statement)
        cf_seed = copy.deepcopy(
            (getattr(state, "cash_flow_statement", None) if (existing_snap and int(getattr(state, "active_audit_version", 0)) == int(version_num)) else None)
            or source_snap.cash_flow_statement
            or getattr(state, "cash_flow_statement", None)
            or {}
        )
        cf_out = cf_seed
        try:
            cf_out = cls._recompute_cash_flow_for_snapshot(
                state, base_ctb, bs, pl, cf_seed, note_out,
                precomputed_note_grids=shared_note_grids,
                prior_ctx_cache=prior_ctx_cache,
            )
        except Exception as exc:
            cls._record_recompute_warning(state, f"Cash Flow recompute warning (v{version_num}.0): {exc}")

        # Recompute Step 7 Tab 4 (SOCIE)
        socie_seed = copy.deepcopy(
            (getattr(state, "equity_changes_statement", None) if (existing_snap and int(getattr(state, "active_audit_version", 0)) == int(version_num)) else None)
            or source_snap.equity_changes_statement
            or getattr(state, "equity_changes_statement", None)
            or {}
        )
        socie_out = socie_seed
        try:
            socie_out = cls._recompute_socie_for_snapshot(
                state, bs, pl, cf_out, socie_seed, note_out,
                precomputed_note_grids=shared_note_grids,
                prior_ctx_cache=prior_ctx_cache,
            )
        except Exception as exc:
            cls._record_recompute_warning(state, f"SOCIE recompute warning (v{version_num}.0): {exc}")

        # Recompute Step 7 Tab 5 (Custom Disclosures)
        cust_seed = copy.deepcopy(
            (getattr(state, "custom_disclosures", None) if (existing_snap and int(getattr(state, "active_audit_version", 0)) == int(version_num)) else None)
            or source_snap.custom_disclosures
            or getattr(state, "custom_disclosures", None)
            or []
        )
        cust_out = cust_seed
        try:
            cust_out = cls._recompute_custom_disclosures_for_snapshot(
                state, company_profile, bs, pl, cf_out, socie_out, cust_seed, note_out,
                precomputed_note_grids=shared_note_grids,
            )
        except Exception as exc:
            cls._record_recompute_warning(state, f"Disclosures recompute warning (v{version_num}.0): {exc}")

        summary_metrics = cls.compute_statement_summary_metrics(bs, pl, base_ctb)
        health_checks = cls.compute_post_audit_health_checks(base_ctb, bs, pl, cf_out, note_out)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        snap = ConsolidationVersionSnapshot(
            version_num=int(version_num),
            version_label=_fmt_ver_label(int(version_num)),
            status=(existing_snap.status if existing_snap else "DRAFT"),
            created_at=(existing_snap.created_at if existing_snap and existing_snap.created_at else now_str),
            frozen_at=(existing_snap.frozen_at if existing_snap else None),
            frozen_by=(existing_snap.frozen_by if existing_snap else None),
            freeze_note=(existing_snap.freeze_note if existing_snap else None),
            consolidated_tb=base_ctb.model_dump(mode="json"),
            financial_statements=fin_stmts,
            cash_flow_statement=cf_out,
            equity_changes_statement=socie_out,
            note_disclosures=note_out,
            custom_disclosures=cust_out,
            entry_count=total_cnt,
            transactional_count=trans_cnt,
            presentational_count=reclass_cnt,
            net_pnl_impact=pnl_impact,
            reclass_volume=reclass_vol,
            summary_metrics=summary_metrics,
            health_checks=health_checks,
        )
        state.audit_versions[str(version_num)] = snap

        if int(getattr(state, "active_audit_version", 0)) == int(version_num):
            cls.apply_version_to_state_view(state, int(version_num))

        return snap

    @staticmethod
    def _record_recompute_warning(state: Any, msg: str) -> None:
        try:
            trail = list(getattr(state, "audit_trail", None) or [])
            trail.append({
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "stage": "Audit Journal Entry",
                "agent": "Step6BJournalEngine",
                "action": "Step 7 Recompute Warning",
                "status": "WARNING",
                "details": str(msg)[:400],
                "execution_type": "DETERMINISTIC",
            })
            state.audit_trail = trail
        except Exception:
            pass

    @staticmethod
    def apply_version_to_state_view(state: Any, version_num: int) -> ConsolidationVersionSnapshot:
        """Selects a version snapshot (0=Pre-Audit, 1+=Post-Audit) as the active display view."""
        versions = getattr(state, "audit_versions", None) or {}
        snap = versions.get(str(version_num))
        if not snap:
            raise ValueError(f"Version {version_num} does not exist.")
        state.active_audit_version = int(version_num)
        if snap.consolidated_tb:
            state.consolidated_tb = ConsolidatedTrialBalance(**copy.deepcopy(snap.consolidated_tb))
        if snap.financial_statements:
            state.financial_statements = copy.deepcopy(snap.financial_statements)
        state.cash_flow_statement = copy.deepcopy(snap.cash_flow_statement or {})
        state.equity_changes_statement = copy.deepcopy(snap.equity_changes_statement or {})
        state.note_disclosures = copy.deepcopy(snap.note_disclosures or {})
        state.custom_disclosures = copy.deepcopy(snap.custom_disclosures or [])
        return snap

    @classmethod
    def add_journal_entry(
        cls,
        state: Any,
        payload: Dict[str, Any],
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
        valid_entities: Optional[List[str]] = None,
    ) -> Tuple[JournalEntry, ConsolidationVersionSnapshot]:
        """Validates and appends a new JE, auto-freezing Pre-Audit and initializing v1.0 if needed."""
        cls.ensure_pre_audit_snapshot(state)

        draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            existing_nums = [int(k) for k in (state.audit_versions or {}).keys() if str(k).isdigit()]
            max_ver = max(existing_nums) if existing_nums else 0
            if max_ver == 0:
                draft_ver = 1
                state.current_draft_version = 1
            else:
                raise ValueError(
                    f"Post-Audit v{max_ver}.0 is frozen. Click 'New Version (v{max_ver + 1}.0)' before adding entries."
                )

        base_ctb = state.consolidated_tb
        if str(draft_ver) in (state.audit_versions or {}) and state.audit_versions[str(draft_ver)].consolidated_tb:
            base_ctb = ConsolidatedTrialBalance(**state.audit_versions[str(draft_ver)].consolidated_tb)
        elif "0" in (state.audit_versions or {}) and state.audit_versions["0"].consolidated_tb:
            base_ctb = ConsolidatedTrialBalance(**state.audit_versions["0"].consolidated_tb)

        res = cls.validate_and_build_entry(
            payload=payload,
            coa=coa,
            consolidated_tb=base_ctb,
            valid_entities=valid_entities,
            require_author_and_rationale=True,
            state=state,
            hierarchy=hierarchy,
            company_profile=company_profile,
        )
        if not res["valid"]:
            raise ValueError("; ".join(res["errors"]))

        entries = list(getattr(state, "journal_entries", None) or [])
        prefix = "RCL" if res["entry_type"] == "PRESENTATIONAL" else "JE"
        seq_num = len(entries) + 1
        entry_id = f"{prefix}-{seq_num:03d}"
        existing_ids = {e.entry_id for e in entries}
        while entry_id in existing_ids:
            seq_num += 1
            entry_id = f"{prefix}-{seq_num:03d}"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry_date = res["entry_date"] or getattr(state, "period", "") or now_str[:10]

        je = JournalEntry(
            entry_id=entry_id,
            entry_type=res["entry_type"],
            version=int(draft_ver),
            status="DRAFT",
            entity_scope=res["entity_scope"],
            entry_date=entry_date,
            created_by=res["created_by"],
            created_at=now_str,
            audit_ref=res["audit_ref"],
            rationale=res["rationale"],
            actual_currency=res.get("actual_currency", ""),
            reporting_currency=res.get("reporting_currency", ""),
            actual_total_debit=float(res.get("actual_total_debit", 0.0) or 0.0),
            actual_total_credit=float(res.get("actual_total_credit", 0.0) or 0.0),
            fctr_amount=float(res.get("fctr_amount", 0.0) or 0.0),
            lines=res["lines"],
            presentational_meta=res["presentational_meta"],
            validation_summary={"checks": res["checks"], "warnings": res["warnings"]},
        )
        entries.append(je)
        state.journal_entries = entries
        state.active_audit_version = int(draft_ver)

        snap = cls.recompute_post_audit_version(
            state=state,
            version_num=int(draft_ver),
            coa=coa,
            hierarchy=hierarchy,
            company_profile=company_profile,
        )
        return je, snap

    @classmethod
    def update_journal_entry(
        cls,
        state: Any,
        entry_id: str,
        payload: Dict[str, Any],
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
        valid_entities: Optional[List[str]] = None,
    ) -> Tuple[JournalEntry, ConsolidationVersionSnapshot]:
        entries = list(getattr(state, "journal_entries", None) or [])
        target = next((e for e in entries if e.entry_id == entry_id), None)
        if not target:
            raise ValueError(f"Journal entry '{entry_id}' not found.")
        if target.status != "DRAFT" or int(target.version) != int(getattr(state, "current_draft_version", -1) or -1):
            raise ValueError(f"Journal entry '{entry_id}' belongs to a frozen version and cannot be modified. Use Reverse in a new draft version.")
        if target.reverses_entry_id:
            raise ValueError(f"Reversal entry '{entry_id}' cannot be edited directly; delete it if you want to undo the reversal.")

        # Validate non-destructively against TB excluding this entry's prior effect
        pre_snap = cls.ensure_pre_audit_snapshot(state)
        temp_entries = [e for e in entries if e.entry_id != entry_id]
        base_ctb, *_ = cls._build_ctb_and_aggregates(pre_snap, temp_entries, target.version, coa)
        res = cls.validate_and_build_entry(
            payload=payload,
            coa=coa,
            consolidated_tb=base_ctb,
            valid_entities=valid_entities,
            require_author_and_rationale=True,
            state=state,
            hierarchy=hierarchy,
            company_profile=company_profile,
        )
        if not res["valid"]:
            raise ValueError("; ".join(res["errors"]))

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        target.entry_type = res["entry_type"]
        target.entity_scope = res["entity_scope"]
        target.entry_date = res["entry_date"] or target.entry_date
        target.created_by = res["created_by"]
        target.updated_at = now_str
        target.audit_ref = res["audit_ref"]
        target.rationale = res["rationale"]
        target.actual_currency = res.get("actual_currency", "")
        target.reporting_currency = res.get("reporting_currency", "")
        target.actual_total_debit = float(res.get("actual_total_debit", 0.0) or 0.0)
        target.actual_total_credit = float(res.get("actual_total_credit", 0.0) or 0.0)
        target.fctr_amount = float(res.get("fctr_amount", 0.0) or 0.0)
        target.lines = res["lines"]
        target.presentational_meta = res["presentational_meta"]
        target.validation_summary = {"checks": res["checks"], "warnings": res["warnings"]}

        state.active_audit_version = int(target.version)
        snap = cls.recompute_post_audit_version(state, target.version, coa, hierarchy, company_profile)
        return target, snap

    @classmethod
    def delete_journal_entry(
        cls,
        state: Any,
        entry_id: str,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> ConsolidationVersionSnapshot:
        entries = list(getattr(state, "journal_entries", None) or [])
        target = next((e for e in entries if e.entry_id == entry_id), None)
        if not target:
            raise ValueError(f"Journal entry '{entry_id}' not found.")
        if target.status != "DRAFT" or int(target.version) != int(getattr(state, "current_draft_version", -1) or -1):
            raise ValueError(f"Journal entry '{entry_id}' belongs to a frozen version and cannot be deleted. Use Reverse in a new draft version.")

        draft_ver = int(target.version)
        if target.reverses_entry_id:
            for e in entries:
                if e.entry_id == target.reverses_entry_id:
                    pr_list = [p for p in (getattr(e, "partial_reversals", None) or []) if p.get("entry_id") != entry_id]
                    e.partial_reversals = pr_list
                    if pr_list:
                        e.reversed_amount_total = round(sum(float(p.get("amount", 0.0) or 0.0) for p in pr_list), 2)
                    else:
                        e.reversed_amount_total = 0.0
                    if e.reversed_by_entry_id == entry_id:
                        e.reversed_by_entry_id = None
                        e.reversed_in_version = None

        state.journal_entries = [e for e in entries if e.entry_id != entry_id]
        state.active_audit_version = draft_ver
        return cls.recompute_post_audit_version(state, draft_ver, coa, hierarchy, company_profile)

    @classmethod
    def reverse_journal_entry(
        cls,
        state: Any,
        entry_id: str,
        author: str,
        rationale: str,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
        reverse_mode: str = "FULL",
        partial_amount: Optional[float] = None,
    ) -> Tuple[JournalEntry, ConsolidationVersionSnapshot]:
        entries = list(getattr(state, "journal_entries", None) or [])
        orig = next((e for e in entries if e.entry_id == entry_id), None)
        if not orig:
            raise ValueError(f"Journal entry '{entry_id}' not found.")
        if orig.status == "DRAFT":
            raise ValueError(f"Entry '{entry_id}' belongs to the active Draft version — edit or delete it directly instead of reversing.")
        if orig.reversed_by_entry_id:
            raise ValueError(f"Entry '{entry_id}' has already been fully reversed by '{orig.reversed_by_entry_id}'.")

        draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            cls.start_next_version(state, coa=coa, hierarchy=hierarchy, company_profile=company_profile)
            draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            raise ValueError("Unable to initialize a Post-Audit draft version for reversal.")
        if int(orig.version) >= int(draft_ver):
            raise ValueError(f"Entry '{entry_id}' belongs to the active Draft version — edit or delete it directly instead of reversing.")

        non_fctr_lines = [ln for ln in orig.lines if not getattr(ln, "is_fctr_plug", False)]
        has_actual = bool(getattr(orig, "actual_total_debit", 0.0) and float(orig.actual_total_debit) > 0.0)
        orig_magnitude = round(
            float(orig.actual_total_debit) if has_actual else sum(float(ln.debit or 0.0) for ln in non_fctr_lines),
            2,
        )
        already_rev = round(float(getattr(orig, "reversed_amount_total", 0.0) or 0.0), 2)
        remaining_cap = round(max(0.0, orig_magnitude - already_rev), 2)
        if remaining_cap <= 0.009:
            raise ValueError(f"Entry '{entry_id}' has 0.00 remaining reversible balance.")

        mode_u = str(reverse_mode or "FULL").strip().upper()
        if mode_u == "PARTIAL":
            req_amt = _parse_finite_float(partial_amount)
            if req_amt is None or req_amt <= 0.009:
                raise ValueError("Partial reversal amount must be greater than zero.")
            if req_amt > remaining_cap + 0.01:
                raise ValueError(f"Partial reversal amount ({req_amt:,.2f}) exceeds remaining reversible amount ({remaining_cap:,.2f}).")
            rev_amt = min(req_amt, remaining_cap)
            ratio = rev_amt / orig_magnitude if orig_magnitude > 0 else 1.0
        else:
            rev_amt = remaining_cap
            ratio = remaining_cap / orig_magnitude if orig_magnitude > 0 else 1.0

        is_full_remainder = abs(rev_amt - remaining_cap) <= 0.01
        clean_author = _sanitize_text(author or "", 120) or "Auditor"
        clean_rationale = _sanitize_text(rationale or "", 1000) or (
            f"Reversal of {orig.entry_id} ({orig.rationale})"
            if is_full_remainder
            else f"Partial reversal ({rev_amt:,.2f}) of {orig.entry_id} ({orig.rationale})"
        )

        rev_lines: List[JournalEntryLine] = []
        if abs(ratio - 1.0) < 1e-6:
            for ln in orig.lines:
                rev_lines.append(JournalEntryLine(
                    account_code=ln.account_code,
                    account_description=ln.account_description,
                    coa_rollup_path=ln.coa_rollup_path,
                    fs_statement=ln.fs_statement,
                    account_type=ln.account_type,
                    debit=float(ln.credit or 0.0),
                    credit=float(ln.debit or 0.0),
                    signed_amount=round(-float(ln.signed_amount or 0.0), 2),
                    local_account_code=getattr(ln, "local_account_code", None),
                    local_description=getattr(ln, "local_description", "") or "",
                    actual_currency=getattr(ln, "actual_currency", "") or "",
                    actual_debit=float(getattr(ln, "actual_credit", 0.0) or 0.0),
                    actual_credit=float(getattr(ln, "actual_debit", 0.0) or 0.0),
                    actual_signed_amount=round(-float(getattr(ln, "actual_signed_amount", 0.0) or 0.0), 2),
                    fx_rate=float(getattr(ln, "fx_rate", 1.0) or 1.0),
                    fx_rate_type=getattr(ln, "fx_rate_type", "Identity") or "Identity",
                    is_fctr_plug=bool(getattr(ln, "is_fctr_plug", False)),
                ))
        else:
            for ln in non_fctr_lines:
                fx_r = float(getattr(ln, "fx_rate", 1.0) or 1.0)
                if has_actual:
                    act_dr = round(float(getattr(ln, "actual_credit", 0.0) or 0.0) * ratio, 2)
                    act_cr = round(float(getattr(ln, "actual_debit", 0.0) or 0.0) * ratio, 2)
                    base_dr = round(act_dr * fx_r, 2)
                    base_cr = round(act_cr * fx_r, 2)
                else:
                    act_dr = 0.0
                    act_cr = 0.0
                    base_dr = round(float(ln.credit or 0.0) * ratio, 2)
                    base_cr = round(float(ln.debit or 0.0) * ratio, 2)
                rev_lines.append(JournalEntryLine(
                    account_code=ln.account_code,
                    account_description=ln.account_description,
                    coa_rollup_path=ln.coa_rollup_path,
                    fs_statement=ln.fs_statement,
                    account_type=ln.account_type,
                    debit=base_dr,
                    credit=base_cr,
                    signed_amount=round(base_dr - base_cr, 2),
                    local_account_code=getattr(ln, "local_account_code", None),
                    local_description=getattr(ln, "local_description", "") or "",
                    actual_currency=getattr(ln, "actual_currency", "") or "",
                    actual_debit=act_dr,
                    actual_credit=act_cr,
                    actual_signed_amount=round(act_dr - act_cr, 2),
                    fx_rate=fx_r,
                    fx_rate_type=getattr(ln, "fx_rate_type", "Identity") or "Identity",
                    is_fctr_plug=False,
                ))

            # Penny-rounding reconciliation in actual (or base if no actual) currency
            if has_actual:
                act_diff = round(sum(l.actual_debit for l in rev_lines) - sum(l.actual_credit for l in rev_lines), 2)
                if abs(act_diff) >= 0.01 and rev_lines:
                    tgt_ln = max(rev_lines, key=lambda l: max(l.actual_debit, l.actual_credit))
                    if tgt_ln.actual_credit > 0:
                        tgt_ln.actual_credit = round(tgt_ln.actual_credit + act_diff, 2)
                    else:
                        tgt_ln.actual_debit = round(tgt_ln.actual_debit - act_diff, 2)
                    tgt_ln.actual_signed_amount = round(tgt_ln.actual_debit - tgt_ln.actual_credit, 2)
                    tgt_ln.debit = round(tgt_ln.actual_debit * tgt_ln.fx_rate, 2)
                    tgt_ln.credit = round(tgt_ln.actual_credit * tgt_ln.fx_rate, 2)
                    tgt_ln.signed_amount = round(tgt_ln.debit - tgt_ln.credit, 2)
            else:
                base_diff = round(sum(l.debit for l in rev_lines) - sum(l.credit for l in rev_lines), 2)
                if abs(base_diff) >= 0.01 and rev_lines:
                    tgt_ln = max(rev_lines, key=lambda l: max(l.debit, l.credit))
                    if tgt_ln.credit > 0:
                        tgt_ln.credit = round(tgt_ln.credit + base_diff, 2)
                    else:
                        tgt_ln.debit = round(tgt_ln.debit - base_diff, 2)
                    tgt_ln.signed_amount = round(tgt_ln.debit - tgt_ln.credit, 2)

            # Recompute FCTR plug for foreign-currency partial reversals so Base Dr == Base Cr
            fctr_net = round(sum(l.signed_amount for l in rev_lines), 2)
            if abs(fctr_net) >= 0.01:
                fctr_val = round(-fctr_net, 2)
                orig_fctr = next((l for l in orig.lines if getattr(l, "is_fctr_plug", False)), None)
                from fs_conso.core.coa_resolver import COATargetResolver
                fctr_target = COATargetResolver.resolve_consolidation_targets(coa, use_ai=False).fctr if coa else None
                fctr_code = (orig_fctr.account_code if orig_fctr else (fctr_target.code if fctr_target else "O620102"))
                fctr_name = (orig_fctr.account_description if orig_fctr else (fctr_target.name if fctr_target else "Foreign Currency Translation Reserve (FCTR Plug)"))
                fctr_rollup = (orig_fctr.coa_rollup_path if orig_fctr else (fctr_target.rollup_path if fctr_target and fctr_target.rollup_path else f"BS › Equity › {fctr_code} - {fctr_name}"))
                rev_lines.append(JournalEntryLine(
                    account_code=fctr_code,
                    account_description=fctr_name,
                    coa_rollup_path=fctr_rollup,
                    fs_statement=(orig_fctr.fs_statement if orig_fctr else (fctr_target.statement_type if fctr_target else "BS")),
                    account_type=(orig_fctr.account_type if orig_fctr else (fctr_target.classification if fctr_target else "Equity")),
                    debit=round(fctr_val, 2) if fctr_val > 0 else 0.0,
                    credit=round(-fctr_val, 2) if fctr_val < 0 else 0.0,
                    signed_amount=fctr_val,
                    local_account_code=fctr_code,
                    local_description="FCTR Translation Plug (Ind AS 21)",
                    actual_currency=getattr(orig, "actual_currency", "") or "",
                    actual_debit=0.0,
                    actual_credit=0.0,
                    actual_signed_amount=0.0,
                    fx_rate=1.0,
                    fx_rate_type="FCTR_Plug",
                    is_fctr_plug=True,
                ))

        seq_num = len(entries) + 1
        prefix = "RCL" if orig.entry_type == "PRESENTATIONAL" else "JE"
        rev_id = f"{prefix}-{seq_num:03d}"
        existing_ids = {e.entry_id for e in entries}
        while rev_id in existing_ids:
            seq_num += 1
            rev_id = f"{prefix}-{seq_num:03d}"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rev_fctr = round(sum(l.signed_amount for l in rev_lines if getattr(l, "is_fctr_plug", False)), 2)
        rev_pres_meta = None
        if orig.entry_type == "PRESENTATIONAL" and orig.presentational_meta:
            pm = copy.deepcopy(orig.presentational_meta)
            # Invert move direction metadata for cloning convenience
            if pm.get("move_mode") in ("FULL", "PARTIAL") and pm.get("source_account_code") and pm.get("target_account_code"):
                rev_pres_meta = {
                    "source_account_code": pm["target_account_code"],
                    "source_account_name": pm.get("target_account_name", ""),
                    "target_account_code": pm["source_account_code"],
                    "target_account_name": pm.get("source_account_name", ""),
                    "move_mode": "PARTIAL",
                    "amount": rev_amt,
                }
            elif pm.get("move_mode") == "CONSOLIDATE" and isinstance(pm.get("source_lines"), list):
                rev_pres_meta = {
                    "source_account_code": pm.get("target_account_code", ""),
                    "source_account_name": pm.get("target_account_name", ""),
                    "move_mode": "SPLIT",
                    "target_lines": [
                        {
                            "account_code": sl.get("account_code", ""),
                            "account_name": sl.get("account_name", ""),
                            "amount": round(float(sl.get("amount", 0.0)) * ratio, 2),
                        }
                        for sl in pm["source_lines"]
                    ],
                    "amount": rev_amt,
                }
            elif pm.get("move_mode") == "SPLIT" and isinstance(pm.get("target_lines"), list):
                rev_pres_meta = {
                    "target_account_code": pm.get("source_account_code", ""),
                    "target_account_name": pm.get("source_account_name", ""),
                    "move_mode": "CONSOLIDATE",
                    "source_lines": [
                        {
                            "account_code": tl.get("account_code", ""),
                            "account_name": tl.get("account_name", ""),
                            "amount": round(float(tl.get("amount", 0.0)) * ratio, 2),
                        }
                        for tl in pm["target_lines"]
                    ],
                    "amount": rev_amt,
                }
            else:
                rev_pres_meta = pm
                rev_pres_meta["amount"] = rev_amt

        rev_je = JournalEntry(
            entry_id=rev_id,
            entry_type=orig.entry_type,
            version=int(draft_ver),
            status="DRAFT",
            entity_scope=orig.entity_scope,
            entry_date=getattr(state, "period", "") or now_str[:10],
            created_by=clean_author,
            created_at=now_str,
            audit_ref=f"REV-{orig.entry_id}",
            rationale=clean_rationale,
            reverses_entry_id=orig.entry_id,
            actual_currency=getattr(orig, "actual_currency", "") or "",
            reporting_currency=getattr(orig, "reporting_currency", "") or "",
            actual_total_debit=round(sum(getattr(l, "actual_debit", 0.0) or 0.0 for l in rev_lines), 2),
            actual_total_credit=round(sum(getattr(l, "actual_credit", 0.0) or 0.0 for l in rev_lines), 2),
            fctr_amount=rev_fctr,
            lines=rev_lines,
            presentational_meta=rev_pres_meta,
            validation_summary={"checks": [{"id": "reversal", "label": "Partial Reversal (Dr = Cr)" if not is_full_remainder else "Mirror Reversal (Dr = Cr)", "status": "PASS", "detail": f"Reverses {rev_amt:,.2f} of {orig.entry_id}"}], "warnings": []},
        )
        # Keep orig.status == "FROZEN" so prior frozen snapshots remain untouched; track cumulative reversal
        orig.reversed_amount_total = round(already_rev + rev_amt, 2)
        pr_list = list(getattr(orig, "partial_reversals", None) or [])
        pr_list.append({"entry_id": rev_id, "version": int(draft_ver), "amount": rev_amt, "created_at": now_str})
        orig.partial_reversals = pr_list
        if orig.reversed_amount_total >= orig_magnitude - 0.01:
            orig.reversed_by_entry_id = rev_id
            orig.reversed_in_version = int(draft_ver)

        entries.append(rev_je)
        state.journal_entries = entries
        state.active_audit_version = int(draft_ver)
        snap = cls.recompute_post_audit_version(state, int(draft_ver), coa, hierarchy, company_profile)
        return rev_je, snap

    @classmethod
    def freeze_active_version(
        cls,
        state: Any,
        author: str,
        note: str,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> ConsolidationVersionSnapshot:
        draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            raise ValueError("No active Post-Audit draft version to freeze.")

        ver_entries = [e for e in (state.journal_entries or []) if int(e.version) == int(draft_ver)]
        if int(draft_ver) == 1 and not ver_entries:
            raise ValueError("Add at least one journal entry before freezing Post-Audit v1.0.")

        snap = cls.recompute_post_audit_version(state, int(draft_ver), coa, hierarchy, company_profile)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        clean_author = _sanitize_text(author or "", 120) or "Auditor"
        clean_note = _sanitize_text(note or "", 500) or f"Frozen Post-Audit v{draft_ver}.0"

        for e in state.journal_entries:
            if int(e.version) == int(draft_ver) and e.status == "DRAFT":
                e.status = "FROZEN"

        snap.status = "FROZEN"
        snap.frozen_at = now_str
        snap.frozen_by = clean_author
        snap.freeze_note = clean_note
        state.audit_versions[str(draft_ver)] = snap
        state.current_draft_version = None
        state.active_audit_version = int(draft_ver)
        cls.apply_version_to_state_view(state, int(draft_ver))
        return snap

    @classmethod
    def start_next_version(
        cls,
        state: Any,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> ConsolidationVersionSnapshot:
        cls.ensure_pre_audit_snapshot(state)
        if getattr(state, "current_draft_version", None) is not None:
            cur = state.current_draft_version
            raise ValueError(f"Post-Audit v{cur}.0 is currently in Draft. Freeze v{cur}.0 before starting a new version.")

        existing_nums = [int(k) for k in (state.audit_versions or {}).keys() if str(k).isdigit()]
        next_ver = (max(existing_nums) if existing_nums else 0) + 1
        state.current_draft_version = int(next_ver)
        state.active_audit_version = int(next_ver)
        return cls.recompute_post_audit_version(state, int(next_ver), coa, hierarchy, company_profile)

    @classmethod
    def discard_draft_version(
        cls,
        state: Any,
        coa: Optional[ChartOfAccounts] = None,
    ) -> ConsolidationVersionSnapshot:
        """Discards the active Draft Post-Audit version and reverts view to the latest frozen snapshot."""
        draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            raise ValueError("No active Post-Audit draft version to discard.")

        entries = list(getattr(state, "journal_entries", None) or [])
        # Undo reversal markers created inside the discarded draft
        for e in entries:
            if e.reversed_in_version is not None and int(e.reversed_in_version) == int(draft_ver):
                e.reversed_by_entry_id = None
                e.reversed_in_version = None

        state.journal_entries = [e for e in entries if int(e.version) != int(draft_ver)]
        versions = dict(getattr(state, "audit_versions", None) or {})
        versions.pop(str(draft_ver), None)
        state.audit_versions = versions
        state.current_draft_version = None

        remaining_nums = sorted([int(k) for k in versions.keys() if str(k).isdigit()])
        target_ver = remaining_nums[-1] if remaining_nums else 0
        if target_ver == 0 and not state.journal_entries:
            # Clean revert back to pure Pre-Audit baseline
            snap = cls.apply_version_to_state_view(state, 0)
            state.audit_versions = {}
            state.active_audit_version = 0
            return snap
        return cls.apply_version_to_state_view(state, target_ver)

    @staticmethod
    def _load_prior_context_for_state(state: Any, prior_run_id: Optional[str]) -> Dict[str, Any]:
        ctx = {
            "prior_bs_data": None,
            "prior_pl_data": None,
            "prior_cf_state": None,
            "prior_socie_state": None,
        }
        if not prior_run_id or not getattr(state, "company_id", None):
            return ctx
        try:
            from fs_conso.core.loader import load_coa_for_company, load_entity_hierarchy_for_company
            from fs_conso.core.run_manager import run_manager
            from fs_conso.models.cash_flow import CashFlowStatementState
            from fs_conso.models.equity_changes import EquityChangesState

            rec = run_manager.get_run(prior_run_id, state.company_id)
            if not rec:
                return ctx
            st_dict = rec.get("state") or {}
            ctb_raw = st_dict.get("consolidated_tb")
            if ctb_raw:
                ctb = ConsolidatedTrialBalance(**ctb_raw)
                p_coa = load_coa_for_company(state.company_id)
                p_hier = load_entity_hierarchy_for_company(state.company_id)
                ctx["prior_bs_data"] = FinancialStatementBuilder.build_balance_sheet(ctb, coa=p_coa, entity_hierarchy=p_hier)
                ctx["prior_pl_data"] = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=p_coa, entity_hierarchy=p_hier)
            if st_dict.get("cash_flow_statement"):
                ctx["prior_cf_state"] = CashFlowStatementState(**st_dict["cash_flow_statement"])
            if st_dict.get("equity_changes_statement"):
                ctx["prior_socie_state"] = EquityChangesState(**st_dict["equity_changes_statement"])
        except Exception:
            pass
        return ctx

    @classmethod
    def _build_hydrated_note_grids_once(
        cls,
        state: Any,
        note_disclosures: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from fs_conso.core.disclosure_manager import disclosure_manager
        from fs_conso.core.note_ingestor import evaluate_grid_formulas
        from fs_conso.core.note_tb_linker import _build_tb_lookup_index, hydrate_note_tb_links
        from fs_conso.models.disclosure import DisclosureCell

        note_grids: Dict[str, Any] = {}
        seen = set()
        notes_src = note_disclosures if note_disclosures is not None else (getattr(state, "note_disclosures", None) or {})
        tb_index = _build_tb_lookup_index(state)
        for tag, run_d in notes_src.items():
            if isinstance(run_d, dict) and run_d.get("rows"):
                parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c.model_copy(deep=True) for c in r] for r in run_d["rows"]]
                hyd, _ = hydrate_note_tb_links(parsed, state, tb_index=tb_index, copy_rows=False)
                note_grids[tag] = evaluate_grid_formulas(hyd)
                seen.add(tag)
        for tpl_n in disclosure_manager.list_company_disclosures(state.company_id):
            if tpl_n.line_item_tag not in seen and tpl_n.rows:
                hyd_t, _ = hydrate_note_tb_links(tpl_n.rows, state, tb_index=tb_index, copy_rows=True)
                note_grids[tpl_n.line_item_tag] = evaluate_grid_formulas(hyd_t)
        return note_grids

    @classmethod
    def _recompute_cash_flow_for_snapshot(
        cls,
        state: Any,
        conso_tb: ConsolidatedTrialBalance,
        bs_data: Dict[str, Any],
        pl_data: Dict[str, Any],
        raw_cf: Dict[str, Any],
        note_disclosures: Optional[Dict[str, Any]] = None,
        precomputed_note_grids: Optional[Dict[str, Any]] = None,
        prior_ctx_cache: Optional[Dict[Optional[str], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        from fs_conso.core.cash_flow_engine import compute_cash_flow_statement
        from fs_conso.core.cash_flow_template_manager import cash_flow_template_manager
        from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook

        if not raw_cf.get("initialized") and not raw_cf.get("items"):
            tpl = cash_flow_template_manager.instantiate_run_state(state.company_id)
            if not tpl:
                return raw_cf
            cf_state = tpl
        else:
            cf_state = CashFlowStatementState(**raw_cf)

        note_grids = precomputed_note_grids if precomputed_note_grids is not None else cls._build_hydrated_note_grids_once(state, note_disclosures)

        workbooks: Dict[str, NonTBWorkbook] = {}
        for wid, rwb in (getattr(state, "non_tb_workbooks", None) or {}).items():
            try:
                workbooks[wid] = NonTBWorkbook(**rwb) if isinstance(rwb, dict) else rwb
            except Exception:
                pass

        p_rid = getattr(cf_state, "prior_run_id", None)
        if prior_ctx_cache is not None and p_rid in prior_ctx_cache:
            prior_ctx = prior_ctx_cache[p_rid]
        else:
            prior_ctx = cls._load_prior_context_for_state(state, p_rid)
            if prior_ctx_cache is not None:
                prior_ctx_cache[p_rid] = prior_ctx
        computed = compute_cash_flow_statement(
            cf_state=cf_state,
            bs_data=bs_data,
            pl_data=pl_data,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=getattr(state, "denomination", "units") or "units",
            prev_bs_data=prior_ctx["prior_bs_data"],
            prev_pl_data=prior_ctx["prior_pl_data"],
            prev_cash_flow_state=prior_ctx["prior_cf_state"],
        )
        return computed.model_dump(mode="json")

    @classmethod
    def _recompute_socie_for_snapshot(
        cls,
        state: Any,
        bs_data: Dict[str, Any],
        pl_data: Dict[str, Any],
        cf_out: Dict[str, Any],
        raw_socie: Dict[str, Any],
        note_disclosures: Optional[Dict[str, Any]] = None,
        precomputed_note_grids: Optional[Dict[str, Any]] = None,
        prior_ctx_cache: Optional[Dict[Optional[str], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        from fs_conso.core.equity_changes_engine import compute_equity_changes_statement
        from fs_conso.core.equity_changes_template_manager import equity_changes_template_manager
        from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook
        from fs_conso.models.equity_changes import EquityChangesState

        if not raw_socie.get("initialized") and not (raw_socie.get("part_a") or {}).get("rows") and not (raw_socie.get("part_b") or {}).get("rows"):
            tpl = equity_changes_template_manager.instantiate_run_state(state.company_id)
            if not tpl or (not tpl.part_a.rows and not tpl.part_b.rows):
                return raw_socie
            socie_state = tpl
        else:
            socie_state = EquityChangesState(**raw_socie)

        note_grids = precomputed_note_grids if precomputed_note_grids is not None else cls._build_hydrated_note_grids_once(state, note_disclosures)

        workbooks: Dict[str, NonTBWorkbook] = {}
        for wid, rwb in (getattr(state, "non_tb_workbooks", None) or {}).items():
            try:
                workbooks[wid] = NonTBWorkbook(**rwb) if isinstance(rwb, dict) else rwb
            except Exception:
                pass

        cf_obj = CashFlowStatementState(**cf_out) if cf_out else None
        p_rid = getattr(socie_state, "prior_run_id", None)
        if prior_ctx_cache is not None and p_rid in prior_ctx_cache:
            prior_ctx = prior_ctx_cache[p_rid]
        else:
            prior_ctx = cls._load_prior_context_for_state(state, p_rid)
            if prior_ctx_cache is not None:
                prior_ctx_cache[p_rid] = prior_ctx
        computed = compute_equity_changes_statement(
            socie_state=socie_state,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_obj,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=getattr(state, "denomination", "units") or "units",
            prev_bs_data=prior_ctx["prior_bs_data"],
            prev_pl_data=prior_ctx["prior_pl_data"],
            prev_cf_state=prior_ctx["prior_cf_state"],
            prev_socie_state=prior_ctx["prior_socie_state"],
        )
        return computed.model_dump(mode="json")

    @staticmethod
    def _recompute_custom_disclosures_for_snapshot(
        state: Any,
        company_profile: Any,
        bs_data: Dict[str, Any],
        pl_data: Dict[str, Any],
        cf_out: Dict[str, Any],
        socie_out: Dict[str, Any],
        raw_custom: List[Dict[str, Any]],
        note_disclosures: Optional[Dict[str, Any]] = None,
        precomputed_note_grids: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        from fs_conso.core.custom_disclosure_engine import resolve_custom_disclosures
        from fs_conso.core.custom_disclosure_manager import custom_disclosure_manager
        from fs_conso.models.cash_flow import CashFlowStatementState
        from fs_conso.models.equity_changes import EquityChangesState

        templates = custom_disclosure_manager.list_notes(state.company_id)
        if not templates:
            return raw_custom

        note_grids = (
            precomputed_note_grids
            if precomputed_note_grids is not None
            else JournalEntryEngine._build_hydrated_note_grids_once(state, note_disclosures)
        )

        cf_obj = CashFlowStatementState(**cf_out) if cf_out else None
        socie_obj = EquityChangesState(**socie_out) if socie_out else None
        resolved = resolve_custom_disclosures(
            notes=templates,
            company_profile=company_profile,
            period=state.period,
            run_name=state.period,
            denomination=getattr(state, "denomination", "units") or "units",
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_obj,
            socie_state=socie_obj,
            note_grids=note_grids,
            is_preview=False,
            tb_state=state,
        )
        return [n.model_dump(mode="json") for n in resolved]

    @staticmethod
    def compute_statement_summary_metrics(
        bs_data: Optional[Dict[str, Any]],
        pl_data: Optional[Dict[str, Any]],
        conso_tb: Optional[ConsolidatedTrialBalance] = None,
    ) -> Dict[str, float]:
        """Extracts canonical BS/P&L KPIs for version-over-version bridges."""
        def _row_net(stmt: Optional[Dict[str, Any]], tags: Tuple[str, ...]) -> float:
            if not stmt or not stmt.get("rows"):
                return 0.0
            for r in stmt["rows"]:
                t = str(r.get("tag") or "").upper()
                ct = str(r.get("canonical_tag") or "").upper()
                if t in tags or ct in tags:
                    vals = r.get("values") or {}
                    return round(float(vals.get("Consolidated Net", vals.get("consolidated_net", 0.0)) or 0.0), 2)
            return 0.0

        tot_assets = _row_net(bs_data, ("TOTAL_ASSETS",))
        tot_liab = _row_net(bs_data, ("TOTAL_LIAB",))
        tot_eq = _row_net(bs_data, ("SUM_EQUITY",))
        tot_inc = _row_net(pl_data, ("TOTAL_INCOME",))
        pbt = _row_net(pl_data, ("PBT", "PROFIT_BEFORE_TAX"))
        pat = _row_net(pl_data, ("PAT", "NET_PROFIT"))
        pat_nci = _row_net(pl_data, ("PAT_NCI",))
        pat_owners = _row_net(pl_data, ("PAT_OWNERS",))
        cash_val = _row_net(bs_data, ("CASH",))
        ctb_net = round(float(conso_tb.total_consolidated), 2) if conso_tb else 0.0

        return {
            "total_assets": tot_assets,
            "total_liabilities": tot_liab,
            "total_equity": tot_eq,
            "total_income": tot_inc,
            "pbt": pbt,
            "pat": pat,
            "pat_nci": pat_nci,
            "pat_owners": pat_owners,
            "cash_and_equivalents": cash_val,
            "ctb_net_balance": ctb_net,
        }

    @classmethod
    def compute_post_audit_health_checks(
        cls,
        conso_tb: Optional[ConsolidatedTrialBalance],
        bs_data: Optional[Dict[str, Any]],
        pl_data: Optional[Dict[str, Any]],
        cf_out: Optional[Dict[str, Any]],
        note_disclosures: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Evaluates BS, CTB, Cash Flow, and Note Disclosure tie-outs after any JE or version update."""
        metrics = cls.compute_statement_summary_metrics(bs_data, pl_data, conso_tb)
        ctb_net = metrics["ctb_net_balance"]
        ctb_ok = abs(ctb_net) < 0.05

        tot_assets = metrics["total_assets"]
        tot_eq_liab = round(metrics["total_equity"] + metrics["total_liabilities"], 2)
        if bs_data and bs_data.get("rows"):
            for r in bs_data["rows"]:
                if str(r.get("tag") or "").upper() == "TOTAL_EQUITY_LIAB":
                    vals = r.get("values") or {}
                    tot_eq_liab = round(float(vals.get("Consolidated Net", vals.get("consolidated_net", tot_eq_liab)) or 0.0), 2)
                    break
        bs_diff = round(tot_assets - tot_eq_liab, 2)
        bs_ok = abs(bs_diff) < 0.05

        cf_initialized = bool(cf_out and (cf_out.get("initialized") or cf_out.get("items")))
        cf_var = round(float((cf_out or {}).get("cash_variance") or 0.0), 2) if cf_initialized else 0.0
        cf_ok = (not cf_initialized) or (abs(cf_var) < 0.05)

        # Check populated note schedules against updated BS/PL values
        out_of_sync_notes: List[Dict[str, Any]] = []
        if note_disclosures:
            stmt_vals: Dict[str, float] = {}
            for st_obj in (bs_data, pl_data):
                for r in ((st_obj or {}).get("rows") or []):
                    tag = r.get("tag")
                    ctag = r.get("canonical_tag")
                    vals = r.get("values") or {}
                    v = round(float(vals.get("Consolidated Net", vals.get("consolidated_net", 0.0)) or 0.0), 2)
                    if tag:
                        stmt_vals[str(tag)] = v
                    if ctag and str(ctag) not in stmt_vals:
                        stmt_vals[str(ctag)] = v
            try:
                from fs_conso.core.note_ingestor import evaluate_grid_formulas
                from fs_conso.models.disclosure import DisclosureCell
                for tag, run_d in note_disclosures.items():
                    if not isinstance(run_d, dict) or not run_d.get("rows"):
                        continue
                    parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in row] for row in run_d["rows"]]
                    ev_rows = evaluate_grid_formulas(parsed)
                    tot_ref = run_d.get("total_cell_ref")
                    note_tot = None
                    if tot_ref:
                        from fs_conso.core.note_ingestor import parse_cell_ref
                        rc = parse_cell_ref(tot_ref)
                        if rc and 0 <= rc[0] < len(ev_rows) and 0 <= rc[1] < len(ev_rows[rc[0]]):
                            c = ev_rows[rc[0]][rc[1]]
                            note_tot = c.computed_value if c.computed_value is not None else (c.value if isinstance(c.value, (int, float)) else None)
                    if note_tot is not None and tag in stmt_vals:
                        diff_n = round(float(note_tot) - float(stmt_vals[tag]), 2)
                        if abs(diff_n) >= 0.05:
                            out_of_sync_notes.append({
                                "tag": tag,
                                "note_total": round(float(note_tot), 2),
                                "statement_value": stmt_vals[tag],
                                "variance": diff_n,
                            })
            except Exception:
                pass

        checks_list = [
            {
                "label": "CTB Equilibrium",
                "status": "PASS" if ctb_ok else "FAIL",
                "detail": f"Net {round(ctb_net, 2):.2f}",
            },
            {
                "label": "BS Balanced",
                "status": "PASS" if bs_ok else "FAIL",
                "detail": f"Var {round(bs_diff, 2):.2f}" if not bs_ok else "0.00 Var",
            },
            {
                "label": "CFS Tie-Out",
                "status": "PASS" if (not cf_initialized or cf_ok) else "WARN",
                "detail": "Synced" if not cf_initialized else (f"Var {round(cf_var, 2):.2f}" if not cf_ok else "Matched"),
            },
            {
                "label": "Notes Sync",
                "status": "PASS" if len(out_of_sync_notes) == 0 else "WARN",
                "detail": "All Synced" if len(out_of_sync_notes) == 0 else f"{len(out_of_sync_notes)} note(s) differ",
            },
        ]
        return {
            "ctb_balanced": ctb_ok,
            "ctb_net": ctb_net,
            "bs_balanced": bs_ok,
            "bs_variance": bs_diff,
            "cfs_initialized": cf_initialized,
            "cfs_balanced": cf_ok,
            "cfs_variance": cf_var,
            "out_of_sync_notes": out_of_sync_notes,
            "notes_synced": len(out_of_sync_notes) == 0,
            "all_ok": ctb_ok and bs_ok and cf_ok and (len(out_of_sync_notes) == 0),
            "checks": checks_list,
        }

    @staticmethod
    def build_row_lineage_breakdown(
        state: Any,
        coa: Optional[ChartOfAccounts],
        account_code: str,
    ) -> Dict[str, Any]:
        """Builds full Step 2 -> Step 3 -> Step 4 -> Step 5 -> Step 6B lineage for a Level 0 Consolidated TB row."""
        code = str(account_code or "").strip()
        ctb = getattr(state, "consolidated_tb", None)
        ctb_row = next((r for r in (ctb.rows if ctb else []) if str(r.account_code or "").strip() == code), None)

        # Map local GLs -> this Level 0 code using mapping_decisions + raw_tbs + translated_tbs
        mapped_local_keys = set()
        dec_by_ent_code: Dict[Tuple[str, str], Any] = {}
        for d in (getattr(state, "mapping_decisions", None) or []):
            tgt = str(
                getattr(d, "group_code", "")
                or getattr(d, "target_account_code", "")
                or getattr(d, "mapped_account_code", "")
                or ""
            ).strip()
            if tgt != code:
                continue
            ent = str(getattr(d, "entity_code", "") or "").strip()
            lcode = str(getattr(d, "local_code", "") or getattr(d, "source_account_code", "") or "").strip()
            mapped_local_keys.add((ent.lower(), lcode.lower()))
            dec_by_ent_code[(ent.lower(), lcode.lower())] = d

        local_gls: List[Dict[str, Any]] = []
        raw_lookup: Dict[Tuple[str, str], Any] = {}
        for rtb in (getattr(state, "raw_tbs", None) or []):
            ec = str(rtb.entity_code or "").strip()
            for r in (rtb.rows or []):
                rc = str(r.account_code or "").strip()
                raw_lookup[(ec.lower(), rc.lower())] = (r, rtb.currency)
                if (ec.lower(), rc.lower()) in mapped_local_keys:
                    amt = float(getattr(r, "amount", None) if getattr(r, "amount", None) is not None else (float(getattr(r, "debit", 0.0) or 0.0) - float(getattr(r, "credit", 0.0) or 0.0)))
                    dec = dec_by_ent_code.get((ec.lower(), rc.lower()))
                    local_gls.append({
                        "entity_code": ec,
                        "local_code": rc,
                        "local_description": str(getattr(r, "account_description", "") or ""),
                        "local_currency": rtb.currency,
                        "local_amount": round(amt, 2),
                        "mapping_source": getattr(dec, "method", None) or getattr(dec, "provenance_origin", None) or getattr(dec, "mapping_source", None) or "MAPPED",
                        "confidence": getattr(dec, "confidence", None),
                    })

        translated_rows: List[Dict[str, Any]] = []
        fctr_plug_rows: List[Dict[str, Any]] = []
        gw_sched = getattr(state, "goodwill_schedule", None)
        fctr_target_code = str(getattr(gw_sched, "fctr_l0_code", "") or "").strip() if gw_sched else ""
        if not fctr_target_code and coa and getattr(coa, "items", None):
            try:
                from fs_conso.core.coa_resolver import COATargetResolver
                fctr_target_code = COATargetResolver.resolve_consolidation_targets(coa, use_ai=False).fctr.code
            except Exception:
                fctr_target_code = ""
        stale_fctr_codes = {"O620102", "SYN_FCTR_01", "E219903"}

        for ttb in (getattr(state, "translated_tbs", None) or []):
            ec = str(ttb.entity_code or "").strip()
            for tr in (ttb.rows or []):
                tr_code = str(tr.account_code or "").strip()
                is_fctr_row = bool(getattr(tr, "is_fctr_plug", False))
                matches_unified_fctr = bool(
                    is_fctr_row
                    and fctr_target_code
                    and code == fctr_target_code
                    and tr_code in stale_fctr_codes
                )
                if tr_code == code or matches_unified_fctr:
                    tr_entry = {
                        "entity_code": ec,
                        "source_currency": tr.source_currency,
                        "source_amount": round(float(tr.source_amount or 0.0), 2),
                        "rate_type": tr.rate_type,
                        "rate_applied": tr.rate_applied,
                        "translated_amount": round(float(tr.translated_amount or 0.0), 2),
                        "is_fctr_plug": is_fctr_row,
                    }
                    translated_rows.append(tr_entry)
                    if is_fctr_row:
                        fctr_plug_rows.append(tr_entry)

        # Fallback if mapping_decisions used direct match without entity_code populated (exclude synthetic FCTR plugs)
        if not local_gls and translated_rows:
            for tr in translated_rows:
                if tr.get("is_fctr_plug"):
                    continue
                local_gls.append({
                    "entity_code": tr["entity_code"],
                    "local_code": code,
                    "local_description": ctb_row.account_description if ctb_row else code,
                    "local_currency": tr["source_currency"],
                    "local_amount": tr["source_amount"],
                    "mapping_source": "DIRECT_OR_SYSTEM",
                    "confidence": 1.0,
                })

        ic_elims: List[Dict[str, Any]] = []
        elim_res = getattr(state, "elimination_result", None)
        if elim_res and getattr(elim_res, "vouchers", None):
            for v in elim_res.vouchers:
                if str(v.debit_account or "").strip() == code or str(v.credit_account or "").strip() == code:
                    ic_elims.append({
                        "voucher_id": getattr(v, "voucher_id", ""),
                        "entity_code": v.entity_code,
                        "counterparty_code": v.counterparty_code,
                        "debit_account": v.debit_account,
                        "credit_account": v.credit_account,
                        "eliminated_amount": round(float(v.eliminated_amount or 0.0), 2),
                        "signed_impact_on_account": round(
                            (float(v.eliminated_amount or 0.0) if str(v.debit_account or "").strip() == code else 0.0)
                            - (float(v.eliminated_amount or 0.0) if str(v.credit_account or "").strip() == code else 0.0),
                            2,
                        ),
                    })

        coa_opts = JournalEntryEngine.build_coa_account_options(coa, ctb)
        opt = next((o for o in coa_opts if o["account_code"] == code), None)

        ent_adjs = dict(getattr(ctb_row, "entity_adjustments", None) or {}) if ctb_row else {}
        s5_breakdown = list(getattr(ctb_row, "step5_breakdown", None) or []) if ctb_row else []
        prov_type = getattr(ctb_row, "provenance_type", "TRIAL_BALANCE") if ctb_row else "TRIAL_BALANCE"
        src_step = getattr(ctb_row, "source_step", None) if ctb_row else None
        is_dyn = bool(getattr(ctb_row, "is_dynamically_configured", False)) if ctb_row else False

        # Reconstruct Step 5 breakdown dynamically from state.goodwill_schedule if not cached on ctb_row
        gw_sched = getattr(state, "goodwill_schedule", None)
        if not s5_breakdown and gw_sched and getattr(gw_sched, "data_by_entity", None):
            gw_c = str(getattr(gw_sched, "goodwill_l0_code", "A110301") or "").strip()
            cr_c = str(getattr(gw_sched, "capital_reserve_l0_code", "E210103") or "").strip()
            nci_c = str(getattr(gw_sched, "nci_equity_l0_code", "E210301") or "").strip()
            re_def = str(getattr(gw_sched, "retained_earnings_l0_code", "E210102") or "").strip()
            adj_def = str(getattr(gw_sched, "adjustment_l0_code", "A119902") or "").strip()
            parent_ent = getattr(gw_sched, "parent_entity_code", None) or "Parent"
            for ent_c, d in gw_sched.data_by_entity.items():
                if getattr(d, "is_parent", False):
                    continue
                if code == (d.share_capital_l0_code or "E210101") and abs(float(d.share_capital_amount or 0.0)) >= 0.005:
                    s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"Eliminate {ent_c} Share Capital", "amount": round(float(d.share_capital_amount), 2)})
                if code == (getattr(d, "retained_earnings_l0_code", None) or re_def) and abs(float(getattr(d, "retained_earnings_amount", 0.0) or 0.0)) >= 0.005:
                    s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"Eliminate {ent_c} Pre-Acq Retained Earnings", "amount": round(float(d.retained_earnings_amount), 2)})
                if code == (d.investment_account_code or "A110502") and abs(float(d.investment_amount or 0.0)) >= 0.005:
                    s5_breakdown.append({"entity_code": parent_ent, "role": "Parent", "component": f"Eliminate Parent Investment in {ent_c}", "amount": round(-float(d.investment_amount), 2)})
                for adj_item in (getattr(gw_sched, "adjustments", None) or []):
                    adj_ent_v = float((getattr(adj_item, "amounts_by_entity", None) or {}).get(ent_c, 0.0) or 0.0)
                    adj_c_ent = str(getattr(adj_item, "target_l0_code", None) or adj_def).strip()
                    if code == adj_c_ent and abs(adj_ent_v) >= 0.005:
                        adj_lbl = getattr(adj_item, "name", None) or "Fair Value Adjustment"
                        s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"{adj_lbl} ({ent_c})", "amount": round(adj_ent_v, 2)})
                if code == gw_c and float(d.goodwill_amount or 0.0) > 0:
                    s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"Goodwill on Acquisition of {ent_c}", "amount": round(float(d.goodwill_amount), 2)})
                if code == cr_c and float(d.capital_reserve_amount or 0.0) > 0:
                    s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"Capital Reserve on Acquisition of {ent_c}", "amount": round(-float(d.capital_reserve_amount), 2)})
                if code == nci_c and abs(float(getattr(d, "nci_equity_amount", 0.0) or 0.0)) >= 0.005:
                    s5_breakdown.append({"entity_code": ent_c, "role": "Subsidiary", "component": f"NCI Share of Pre-Acq Net Assets ({ent_c})", "amount": round(-float(d.nci_equity_amount), 2)})
            if s5_breakdown and not ent_adjs:
                for it_s5 in s5_breakdown:
                    ec_s5 = it_s5["entity_code"]
                    ent_adjs[ec_s5] = round(ent_adjs.get(ec_s5, 0.0) + it_s5["amount"], 2)

        if src_step is None:
            if s5_breakdown and not local_gls:
                src_step = 5
                prov_type = "STEP5_DYNAMIC" if (not (coa and coa.get_item(code))) else "STEP5_GOODWILL"
            elif fctr_plug_rows and not local_gls:
                src_step = 3
                prov_type = "STEP3_FCTR_DYNAMIC" if (not (coa and coa.get_item(code))) else "STEP3_FCTR"
            elif s5_breakdown:
                src_step = 5
                prov_type = "STEP5_GOODWILL"
            elif fctr_plug_rows:
                src_step = 3
                prov_type = "STEP3_FCTR"

        if not is_dyn and not (coa and coa.get_item(code)) and src_step in (3, 5):
            is_dyn = True

        # Attach target mapping metadata (AI confidence, Approve status, custom new-line flag) if this account is a consolidation target
        target_concept: Optional[str] = None
        target_mapping_meta: Optional[Dict[str, Any]] = None
        if gw_sched and getattr(gw_sched, "target_mappings", None):
            for c_key, tm_entry in gw_sched.target_mappings.items():
                if str(getattr(tm_entry, "code", "") or "").strip() == code:
                    target_concept = c_key
                    target_mapping_meta = tm_entry.model_dump() if hasattr(tm_entry, "model_dump") else dict(tm_entry)
                    break

        return {
            "account_code": code,
            "account_description": (ctb_row.account_description if ctb_row else (opt["account_name"] if opt else code)),
            "rollup_path": opt["rollup_path"] if opt else code,
            "rollup_prefix": opt["rollup_prefix"] if opt else "",
            "entity_balances": dict(ctb_row.entity_balances) if ctb_row else {},
            "entity_adjustments": ent_adjs,
            "total_entities": float(ctb_row.total_entities) if ctb_row else 0.0,
            "eliminations": float(ctb_row.eliminations) if ctb_row else 0.0,
            "adjustments": float(ctb_row.adjustments) if ctb_row else 0.0,
            "pre_audit_total": (
                float(ctb_row.pre_audit_consolidated_total)
                if (ctb_row and ctb_row.pre_audit_consolidated_total is not None)
                else (float(ctb_row.consolidated_total) if ctb_row else 0.0)
            ),
            "transactional_adjustments": float(ctb_row.transactional_adjustments) if ctb_row else 0.0,
            "presentational_reclass": float(ctb_row.presentational_reclass) if ctb_row else 0.0,
            "consolidated_total": float(ctb_row.consolidated_total) if ctb_row else 0.0,
            "provenance_type": prov_type,
            "source_step": src_step,
            "is_dynamically_configured": is_dyn,
            "target_concept": target_concept,
            "target_mapping": target_mapping_meta,
            "step5_breakdown": s5_breakdown,
            "fctr_plug_rows": fctr_plug_rows,
            "local_gls": local_gls,
            "translated_rows": translated_rows,
            "ic_eliminations": ic_elims,
            "journal_entries": list(ctb_row.journal_entry_refs) if ctb_row else [],
        }
