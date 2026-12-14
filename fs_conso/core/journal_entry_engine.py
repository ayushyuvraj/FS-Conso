"""Deterministic Engine for Step 6B Audit Journal Entries & Pre-Audit / Post-Audit Versioning.

Purely additive layer: never mutates Pre-Audit baseline logic or prior frozen snapshots.
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.coa import AccountClassification, ChartOfAccounts
from fs_conso.models.journal_entry import (
    ConsolidationVersionSnapshot,
    JournalEntry,
    JournalEntryLine,
)


def _fmt_ver_label(version_num: int) -> str:
    if version_num <= 0:
        return "Pre-Audit"
    return f"Post-Audit v{version_num}.0"


def _sanitize_text(val: Any, max_len: int = 500) -> str:
    s = str(val or "").strip()
    if len(s) > max_len:
        s = s[:max_len]
    return s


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
                l3 = str(meta.get("level_3") or getattr(it, "level_3", "") or "").strip()
                l2 = str(meta.get("level_2") or getattr(it, "level_2", "") or "").strip()
                l1 = str(meta.get("level_1") or getattr(it, "level_1", "") or "").strip()
                fs_line = str(getattr(it, "fs_line", "") or "").strip()
                l0_name = str(it.level_0_account or it.account_name or desc_map.get(code, code)).strip()
                acc_type = (
                    it.account_type.value
                    if hasattr(it.account_type, "value")
                    else str(it.account_type or "Asset")
                )

                parts: List[str] = [stmt]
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

        # Ensure any system/CTB-only accounts (e.g. Goodwill A110301, Cap Reserve E210103, NCI, FCTR) are also selectable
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

    @classmethod
    def validate_and_build_entry(
        cls,
        payload: Dict[str, Any],
        coa: Optional[ChartOfAccounts],
        consolidated_tb: Optional[ConsolidatedTrialBalance],
        valid_entities: Optional[List[str]] = None,
        require_author_and_rationale: bool = True,
    ) -> Dict[str, Any]:
        """Validates an incoming Transactional or Presentational entry and resolves normalized lines."""
        entry_type = str(payload.get("entry_type") or "TRANSACTIONAL").strip().upper()
        if entry_type not in ("TRANSACTIONAL", "PRESENTATIONAL"):
            entry_type = "TRANSACTIONAL"

        entity_scope = str(payload.get("entity_scope") or "GROUP").strip() or "GROUP"
        if entity_scope != "GROUP" and valid_entities and entity_scope not in valid_entities:
            entity_scope = "GROUP"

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

        if entry_type == "PRESENTATIONAL":
            src_code = str(payload.get("source_account_code") or "").strip()
            tgt_code = str(payload.get("target_account_code") or "").strip()
            move_mode = str(payload.get("move_mode") or "PARTIAL").strip().upper()
            if move_mode not in ("FULL", "PARTIAL"):
                move_mode = "PARTIAL"

            src_opt = opt_by_code.get(src_code)
            tgt_opt = opt_by_code.get(tgt_code)

            if not src_opt or not tgt_opt:
                errors.append("Select valid 'Move Out Of' and 'Move Into' COA accounts.")
                checks.append({"id": "accounts", "label": "Valid COA Accounts", "status": "FAIL", "detail": "Missing account selection"})
            elif src_code == tgt_code:
                errors.append("Source and Target accounts cannot be identical.")
                checks.append({"id": "accounts", "label": "Distinct Accounts", "status": "FAIL", "detail": "Same account selected on both sides"})
            else:
                checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "PASS", "detail": f"{src_code} → {tgt_code}"})

            src_bal = float(src_opt["current_balance"]) if src_opt else 0.0
            tgt_bal = float(tgt_opt["current_balance"]) if tgt_opt else 0.0

            if move_mode == "FULL":
                moved_signed = round(src_bal, 2)
                raw_amt = round(abs(moved_signed), 2)
            else:
                try:
                    raw_amt = round(float(payload.get("amount") or 0.0), 2)
                except (TypeError, ValueError):
                    raw_amt = 0.0
                if raw_amt <= 0:
                    moved_signed = 0.0
                elif abs(src_bal) >= 0.01:
                    moved_signed = raw_amt if src_bal > 0 else -raw_amt
                else:
                    # Fall back to natural COA sign of source account
                    is_credit_nat = bool(src_opt and src_opt.get("account_type") in ("Liability", "Equity", "Income"))
                    moved_signed = -raw_amt if is_credit_nat else raw_amt

            if raw_amt <= 0.009:
                msg = (
                    "Source account balance is 0.00 (nothing to move)."
                    if move_mode == "FULL"
                    else "Amount to reclassify must be greater than zero."
                )
                errors.append(msg)
                checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "FAIL", "detail": msg})
            else:
                checks.append({"id": "amount", "label": "Non-Zero Reclass Amount", "status": "PASS", "detail": f"{raw_amt:,.2f}"})

            if src_opt and tgt_opt and raw_amt > 0.009 and src_code != tgt_code:
                # Source loses moved_signed; Target gains moved_signed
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
                    w = f"Cross-statement move ({src_opt['fs_statement']} → {tgt_opt['fs_statement']}) affects Net Profit / Balance Sheet split."
                    warnings.append(w)
                    checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "WARN", "detail": w})
                else:
                    checks.append({"id": "cross_stmt", "label": "Same Statement Check", "status": "PASS", "detail": f"Both in {src_opt['fs_statement']}"})
        else:
            raw_lines = payload.get("lines") or []
            if not raw_lines and (payload.get("debit_account_code") or payload.get("credit_account_code")):
                try:
                    d_amt = round(float(payload.get("debit_amount") or payload.get("amount") or 0.0), 2)
                except (TypeError, ValueError):
                    d_amt = 0.0
                try:
                    c_amt = round(float(payload.get("credit_amount") if payload.get("credit_amount") is not None else d_amt), 2)
                except (TypeError, ValueError):
                    c_amt = 0.0
                raw_lines = [
                    {"account_code": payload.get("debit_account_code"), "debit": d_amt, "credit": 0.0},
                    {"account_code": payload.get("credit_account_code"), "debit": 0.0, "credit": c_amt},
                ]

            if len(raw_lines) < 2:
                errors.append("Transactional journal entry must have at least 2 lines (Debit and Credit).")
                checks.append({"id": "lines", "label": "Minimum 2 Lines", "status": "FAIL", "detail": "Provide at least 1 Debit and 1 Credit line"})
            else:
                bad_acct = False
                bad_amt = False
                line_codes: List[str] = []
                for rl in raw_lines:
                    code = str(rl.get("account_code") or "").strip()
                    opt = opt_by_code.get(code)
                    try:
                        dr = round(float(rl.get("debit") or 0.0), 2)
                    except (TypeError, ValueError):
                        dr = 0.0
                    try:
                        cr = round(float(rl.get("credit") or 0.0), 2)
                    except (TypeError, ValueError):
                        cr = 0.0

                    if not opt:
                        bad_acct = True
                    if dr < 0 or cr < 0 or (dr > 0 and cr > 0) or (dr == 0 and cr == 0):
                        bad_amt = True

                    if opt:
                        line_codes.append(code)
                        signed_amt = round(dr - cr, 2)
                        lines.append(JournalEntryLine(
                            account_code=code,
                            account_description=opt["account_name"],
                            coa_rollup_path=opt["rollup_path"],
                            fs_statement=opt["fs_statement"],
                            account_type=opt["account_type"],
                            debit=dr,
                            credit=cr,
                            signed_amount=signed_amt,
                        ))

                if bad_acct:
                    errors.append("Every journal line must map to a valid Level 0 COA account.")
                    checks.append({"id": "accounts", "label": "Valid COA Accounts", "status": "FAIL", "detail": "Invalid or missing account code"})
                elif len(set(line_codes)) < 2:
                    errors.append("Debit and Credit must target distinct COA accounts.")
                    checks.append({"id": "accounts", "label": "Distinct Accounts", "status": "FAIL", "detail": "Same account used on all lines"})
                else:
                    checks.append({"id": "accounts", "label": "Valid Distinct COA Accounts", "status": "PASS", "detail": f"{len(lines)} lines valid"})

                if bad_amt:
                    errors.append("Each line must have a positive amount in either Debit or Credit (never both or zero).")
                    checks.append({"id": "amount", "label": "Positive Line Amounts", "status": "FAIL", "detail": "Check Debit/Credit amounts"})
                else:
                    checks.append({"id": "amount", "label": "Positive Line Amounts", "status": "PASS", "detail": "All lines > 0"})

                tot_dr = round(sum(l.debit for l in lines), 2)
                tot_cr = round(sum(l.credit for l in lines), 2)
                diff = round(tot_dr - tot_cr, 2)
                if abs(diff) >= 0.01:
                    errors.append(f"Journal entry is out of balance by {abs(diff):,.2f} (Debit {tot_dr:,.2f} vs Credit {tot_cr:,.2f}).")
                    checks.append({"id": "balance", "label": "Debit = Credit", "status": "FAIL", "detail": f"Diff {diff:+,.2f}"})
                elif tot_dr <= 0:
                    errors.append("Total Debit/Credit must be greater than zero.")
                    checks.append({"id": "balance", "label": "Debit = Credit", "status": "FAIL", "detail": "Zero total"})
                else:
                    checks.append({"id": "balance", "label": "Debit = Credit", "status": "PASS", "detail": f"Balanced at {tot_dr:,.2f}"})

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
        # Ensure Pre-Audit rows store pre_audit_consolidated_total cleanly without altering consolidated_tb
        ctb_copy = copy.deepcopy(state.consolidated_tb)
        for row in ctb_copy.rows:
            if row.pre_audit_consolidated_total is None:
                row.pre_audit_consolidated_total = round(float(row.consolidated_total or 0.0), 2)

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
            cash_flow_statement=copy.deepcopy(getattr(state, "cash_flow_statement", None) or {}),
            equity_changes_statement=copy.deepcopy(getattr(state, "equity_changes_statement", None) or {}),
            note_disclosures=copy.deepcopy(getattr(state, "note_disclosures", None) or {}),
            custom_disclosures=copy.deepcopy(getattr(state, "custom_disclosures", None) or []),
            entry_count=0,
            transactional_count=0,
            presentational_count=0,
            net_pnl_impact=0.0,
            reclass_volume=0.0,
        )
        versions["0"] = snap
        return snap

    @classmethod
    def recompute_post_audit_version(
        cls,
        state: Any,
        version_num: int,
        coa: Optional[ChartOfAccounts],
        hierarchy: Any = None,
        company_profile: Any = None,
    ) -> ConsolidationVersionSnapshot:
        """Recomputes Consolidated TB and all 5 Step 7 tabs for a given Post-Audit version from Pre-Audit base."""
        pre_snap = cls.ensure_pre_audit_snapshot(state)
        base_ctb = ConsolidatedTrialBalance(**copy.deepcopy(pre_snap.consolidated_tb))

        # Collect all entries belonging to versions <= version_num
        active_entries: List[JournalEntry] = [
            e for e in (getattr(state, "journal_entries", None) or [])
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
                reclass_vol += round(sum(float(l.debit or 0.0) for l in je.lines), 2)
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

                # Net P&L impact (Income is negative credit, Expense is positive debit -> profit impact is -signed)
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
            # Note: row.adjustments remains acquisition accounting; post-audit consolidated_total adds JE deltas
            row.consolidated_total = round(pre_val + t_adj + p_rcl, 2)

        # Rebuild Step 7 Tabs 1 & 2 (BS & PL)
        bs = FinancialStatementBuilder.build_balance_sheet(base_ctb, coa=coa, entity_hierarchy=hierarchy)
        pl = FinancialStatementBuilder.build_profit_and_loss(base_ctb, coa=coa, entity_hierarchy=hierarchy)
        fin_stmts = {"balance_sheet": bs, "profit_and_loss": pl}

        # Recompute Step 7 Tab 3 (Cash Flow Statement) if initialized or template exists
        cf_out = copy.deepcopy(pre_snap.cash_flow_statement or getattr(state, "cash_flow_statement", None) or {})
        try:
            cf_out = cls._recompute_cash_flow_for_snapshot(state, base_ctb, bs, pl, cf_out)
        except Exception:
            pass

        # Recompute Step 7 Tab 4 (SOCIE) if initialized
        socie_out = copy.deepcopy(pre_snap.equity_changes_statement or getattr(state, "equity_changes_statement", None) or {})
        try:
            socie_out = cls._recompute_socie_for_snapshot(state, bs, pl, cf_out, socie_out)
        except Exception:
            pass

        # Recompute Step 7 Tab 5 (Custom Disclosures) if initialized
        cust_out = copy.deepcopy(pre_snap.custom_disclosures or getattr(state, "custom_disclosures", None) or [])
        try:
            cust_out = cls._recompute_custom_disclosures_for_snapshot(
                state, company_profile, bs, pl, cf_out, socie_out, cust_out
            )
        except Exception:
            pass

        existing_snap = (state.audit_versions or {}).get(str(version_num))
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
            note_disclosures=copy.deepcopy(getattr(state, "note_disclosures", None) or {}),
            custom_disclosures=cust_out,
            entry_count=len(active_entries),
            transactional_count=trans_cnt,
            presentational_count=reclass_cnt,
            net_pnl_impact=round(pnl_impact, 2),
            reclass_volume=round(reclass_vol, 2),
        )
        state.audit_versions[str(version_num)] = snap

        # Sync active view onto state if currently viewing this version
        if int(getattr(state, "active_audit_version", 0)) == int(version_num):
            cls.apply_version_to_state_view(state, int(version_num))

        return snap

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
        if snap.custom_disclosures:
            state.custom_disclosures = copy.deepcopy(snap.custom_disclosures)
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

        # Determine active draft version (auto-start v1.0 if none yet, or raise if frozen without new draft)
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

        # Validate against current draft view (or Pre-Audit if v1 first entry)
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

        # Validate against state excluding this entry's prior effect
        temp_entries = [e for e in entries if e.entry_id != entry_id]
        orig_entries = state.journal_entries
        state.journal_entries = temp_entries
        try:
            temp_snap = cls.recompute_post_audit_version(state, target.version, coa, hierarchy, company_profile)
            base_ctb = ConsolidatedTrialBalance(**temp_snap.consolidated_tb) if temp_snap.consolidated_tb else state.consolidated_tb
            res = cls.validate_and_build_entry(
                payload=payload,
                coa=coa,
                consolidated_tb=base_ctb,
                valid_entities=valid_entities,
                require_author_and_rationale=True,
            )
        finally:
            state.journal_entries = orig_entries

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
        # If this entry reversed an earlier entry, clear that reversal marker
        if target.reverses_entry_id:
            for e in entries:
                if e.entry_id == target.reverses_entry_id:
                    e.reversed_by_entry_id = None
                    e.reversed_in_version = None
                    if e.status == "REVERSED":
                        e.status = "FROZEN"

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
    ) -> Tuple[JournalEntry, ConsolidationVersionSnapshot]:
        draft_ver = getattr(state, "current_draft_version", None)
        if draft_ver is None:
            raise ValueError("Start a new Post-Audit draft version before reversing a frozen entry.")

        entries = list(getattr(state, "journal_entries", None) or [])
        orig = next((e for e in entries if e.entry_id == entry_id), None)
        if not orig:
            raise ValueError(f"Journal entry '{entry_id}' not found.")
        if orig.reversed_by_entry_id:
            raise ValueError(f"Entry '{entry_id}' has already been reversed by '{orig.reversed_by_entry_id}'.")

        clean_author = _sanitize_text(author or "", 120) or "Auditor"
        clean_rationale = _sanitize_text(rationale or "", 1000) or f"Reversal of {orig.entry_id} ({orig.rationale})"

        rev_lines = [
            JournalEntryLine(
                account_code=ln.account_code,
                account_description=ln.account_description,
                coa_rollup_path=ln.coa_rollup_path,
                fs_statement=ln.fs_statement,
                account_type=ln.account_type,
                debit=float(ln.credit or 0.0),
                credit=float(ln.debit or 0.0),
                signed_amount=round(-float(ln.signed_amount or 0.0), 2),
            )
            for ln in orig.lines
        ]

        seq_num = len(entries) + 1
        prefix = "RCL" if orig.entry_type == "PRESENTATIONAL" else "JE"
        rev_id = f"{prefix}-{seq_num:03d}"
        existing_ids = {e.entry_id for e in entries}
        while rev_id in existing_ids:
            seq_num += 1
            rev_id = f"{prefix}-{seq_num:03d}"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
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
            lines=rev_lines,
            validation_summary={"checks": [{"id": "reversal", "label": "Mirror Reversal (Dr = Cr)", "status": "PASS", "detail": f"Reverses {orig.entry_id}"}], "warnings": []},
        )
        orig.reversed_by_entry_id = rev_id
        orig.reversed_in_version = int(draft_ver)
        orig.status = "REVERSED"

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
        if not ver_entries:
            raise ValueError(f"Add at least one journal entry before freezing Post-Audit v{draft_ver}.0.")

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

    @staticmethod
    def _recompute_cash_flow_for_snapshot(
        state: Any,
        conso_tb: ConsolidatedTrialBalance,
        bs_data: Dict[str, Any],
        pl_data: Dict[str, Any],
        raw_cf: Dict[str, Any],
    ) -> Dict[str, Any]:
        from fs_conso.core.cash_flow_engine import compute_cash_flow_statement
        from fs_conso.core.cash_flow_template_manager import cash_flow_template_manager
        from fs_conso.core.disclosure_manager import disclosure_manager
        from fs_conso.core.note_ingestor import evaluate_grid_formulas
        from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook
        from fs_conso.models.disclosure import DisclosureCell

        if not raw_cf.get("initialized") and not raw_cf.get("items"):
            tpl = cash_flow_template_manager.instantiate_run_state(state.company_id)
            if not tpl:
                return raw_cf
            cf_state = tpl
        else:
            cf_state = CashFlowStatementState(**raw_cf)

        note_grids: Dict[str, Any] = {}
        seen = set()
        for tag, run_d in (getattr(state, "note_disclosures", None) or {}).items():
            if isinstance(run_d, dict) and run_d.get("rows"):
                parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
                note_grids[tag] = evaluate_grid_formulas(parsed)
                seen.add(tag)
        for tpl_n in disclosure_manager.list_company_disclosures(state.company_id):
            if tpl_n.line_item_tag not in seen and tpl_n.rows:
                note_grids[tpl_n.line_item_tag] = evaluate_grid_formulas(tpl_n.rows)

        workbooks: Dict[str, NonTBWorkbook] = {}
        for wid, rwb in (getattr(state, "non_tb_workbooks", None) or {}).items():
            try:
                workbooks[wid] = NonTBWorkbook(**rwb) if isinstance(rwb, dict) else rwb
            except Exception:
                pass

        computed = compute_cash_flow_statement(
            cf_state=cf_state,
            bs_data=bs_data,
            pl_data=pl_data,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=getattr(state, "denomination", "units") or "units",
        )
        return computed.model_dump(mode="json")

    @staticmethod
    def _recompute_socie_for_snapshot(
        state: Any,
        bs_data: Dict[str, Any],
        pl_data: Dict[str, Any],
        cf_out: Dict[str, Any],
        raw_socie: Dict[str, Any],
    ) -> Dict[str, Any]:
        from fs_conso.core.disclosure_manager import disclosure_manager
        from fs_conso.core.equity_changes_engine import compute_equity_changes_statement
        from fs_conso.core.equity_changes_template_manager import equity_changes_template_manager
        from fs_conso.core.note_ingestor import evaluate_grid_formulas
        from fs_conso.models.cash_flow import CashFlowStatementState, NonTBWorkbook
        from fs_conso.models.disclosure import DisclosureCell
        from fs_conso.models.equity_changes import EquityChangesState

        if not raw_socie.get("initialized") and not (raw_socie.get("part_a") or {}).get("rows") and not (raw_socie.get("part_b") or {}).get("rows"):
            tpl = equity_changes_template_manager.instantiate_run_state(state.company_id)
            if not tpl or (not tpl.part_a.rows and not tpl.part_b.rows):
                return raw_socie
            socie_state = tpl
        else:
            socie_state = EquityChangesState(**raw_socie)

        note_grids: Dict[str, Any] = {}
        seen = set()
        for tag, run_d in (getattr(state, "note_disclosures", None) or {}).items():
            if isinstance(run_d, dict) and run_d.get("rows"):
                parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
                note_grids[tag] = evaluate_grid_formulas(parsed)
                seen.add(tag)
        for tpl_n in disclosure_manager.list_company_disclosures(state.company_id):
            if tpl_n.line_item_tag not in seen and tpl_n.rows:
                note_grids[tpl_n.line_item_tag] = evaluate_grid_formulas(tpl_n.rows)

        workbooks: Dict[str, NonTBWorkbook] = {}
        for wid, rwb in (getattr(state, "non_tb_workbooks", None) or {}).items():
            try:
                workbooks[wid] = NonTBWorkbook(**rwb) if isinstance(rwb, dict) else rwb
            except Exception:
                pass

        cf_obj = CashFlowStatementState(**cf_out) if cf_out else None
        computed = compute_equity_changes_statement(
            socie_state=socie_state,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_obj,
            workbooks=workbooks,
            note_grids=note_grids,
            run_denomination=getattr(state, "denomination", "units") or "units",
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
    ) -> List[Dict[str, Any]]:
        from fs_conso.core.custom_disclosure_engine import resolve_custom_disclosures
        from fs_conso.core.custom_disclosure_manager import custom_disclosure_manager
        from fs_conso.core.disclosure_manager import disclosure_manager
        from fs_conso.core.note_ingestor import evaluate_grid_formulas
        from fs_conso.models.cash_flow import CashFlowStatementState
        from fs_conso.models.custom_disclosure import CustomDisclosureNote
        from fs_conso.models.disclosure import DisclosureCell
        from fs_conso.models.equity_changes import EquityChangesState

        templates = custom_disclosure_manager.list_notes(state.company_id)
        if not templates:
            return raw_custom

        note_grids: Dict[str, Any] = {}
        seen = set()
        for tag, run_d in (getattr(state, "note_disclosures", None) or {}).items():
            if isinstance(run_d, dict) and run_d.get("rows"):
                parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in run_d["rows"]]
                note_grids[tag] = evaluate_grid_formulas(parsed)
                seen.add(tag)
        for tpl_n in disclosure_manager.list_company_disclosures(state.company_id):
            if tpl_n.line_item_tag not in seen and tpl_n.rows:
                note_grids[tpl_n.line_item_tag] = evaluate_grid_formulas(tpl_n.rows)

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
        )
        return [n.model_dump(mode="json") for n in resolved]
