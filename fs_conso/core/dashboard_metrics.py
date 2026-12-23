"""Governed Semantic Metrics Engine for Enterprise Consolidation Dashboards.

Reads existing CompanyProfile, RunManager, MultiPeriodManager, StepRegistry, and
JournalEntryEngine data strictly read-only. Never mutates source consolidation runs.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.config import config
from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.core.multi_period_manager import MultiPeriodManager, multi_period_manager as default_multi_period_manager
from fs_conso.core.run_manager import RunManager, run_manager as default_run_manager
from fs_conso.core.step_registry import StepRegistry, step_registry
from fs_conso.models.denomination import (
    get_denomination_factor,
    get_denomination_label,
    normalize_denomination,
)


def _redact_secrets(msg: str) -> str:
    if not msg:
        return ""
    out = re.sub(r"AIza[A-Za-z0-9_-]{15,60}", "[REDACTED_KEY]", str(msg))
    out = re.sub(r"(key|api_key|token)=([^&\s]+)", r"\1=[REDACTED]", out, flags=re.IGNORECASE)
    return out


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or isinstance(val, bool):
            return default
        f = float(val)
        return f if abs(f) < 1e18 else default
    except (TypeError, ValueError):
        return default


def _row_val(row: Dict[str, Any], entity_scope: str = "ALL", prefer_pre_audit: bool = False) -> float:
    vals = row.get("values") or {}
    if not isinstance(vals, dict):
        return 0.0
    if entity_scope and entity_scope != "ALL":
        if f"{entity_scope}_net" in vals:
            return _safe_float(vals.get(f"{entity_scope}_net"))
        if entity_scope in vals:
            return _safe_float(vals.get(entity_scope))
        # Case-insensitive fallback lookup
        eu = entity_scope.upper()
        for k, v in vals.items():
            ku = str(k).upper()
            if ku == f"{eu}_NET" or ku == eu:
                return _safe_float(v)
        return 0.0
    if prefer_pre_audit:
        for k in ("pre_audit_net", "Pre-Audit"):
            if k in vals:
                return _safe_float(vals.get(k))
    for k in ("consolidated_net", "Consolidated Net", "Consolidated"):
        if k in vals:
            return _safe_float(vals.get(k))
    return 0.0


def _find_row_val(
    rows: List[Dict[str, Any]],
    tags: Tuple[str, ...],
    title_keywords: Tuple[str, ...] = (),
    entity_scope: str = "ALL",
    prefer_pre_audit: bool = False,
) -> float:
    tag_set = {t.upper() for t in tags}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        t = str(r.get("tag") or "").strip().upper()
        ct = str(r.get("canonical_tag") or "").strip().upper()
        if t in tag_set or ct in tag_set:
            return _row_val(r, entity_scope, prefer_pre_audit)
    if title_keywords:
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            ttl = str(r.get("title") or "").strip().lower()
            if any(kw in ttl for kw in title_keywords):
                return _row_val(r, entity_scope, prefer_pre_audit)
    return 0.0


def _build_live_fs_from_ctb(state_dict: Dict[str, Any], prof: Any = None) -> Optional[Dict[str, Any]]:
    """Dynamically builds COA-driven BS & PL from ConsolidatedTrialBalance (matching app.py _build_statements_for_state)."""
    ctb_dict = state_dict.get("consolidated_tb")
    if not isinstance(ctb_dict, dict) or not ctb_dict.get("rows"):
        return None
    try:
        from fs_conso.core.aggregator import ConsolidatedTrialBalance
        from fs_conso.core.statement_builder import FinancialStatementBuilder
        ctb = ConsolidatedTrialBalance(**ctb_dict)
        coa = getattr(prof, "group_coa", None) if prof else None
        hierarchy = getattr(prof, "entity_hierarchy", None) if prof else None
        bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, entity_hierarchy=hierarchy)
        pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, entity_hierarchy=hierarchy)
        return {"balance_sheet": bs, "profit_and_loss": pl}
    except Exception:
        return None


def _resolve_statements_and_version_meta(
    state_dict: Dict[str, Any],
    requested_version: Optional[int],
    prof: Any = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], int, List[Dict[str, Any]]]:
    """Resolves BS/PL statements and Step 6B audit version metadata cleanly."""
    audit_versions_raw = state_dict.get("audit_versions") or {}
    active_ver = int(state_dict.get("active_audit_version") or 0)
    target_ver = active_ver if requested_version is None else int(requested_version)

    available_versions: List[Dict[str, Any]] = []
    if isinstance(audit_versions_raw, dict) and audit_versions_raw:
        for k, snap in sorted(
            audit_versions_raw.items(),
            key=lambda kv: int(kv[1].get("version_num", kv[0])) if str(kv[0]).lstrip("-").isdigit() else 0,
        ):
            if not isinstance(snap, dict):
                continue
            vnum = int(snap.get("version_num", 0))
            available_versions.append({
                "version_num": vnum,
                "label": snap.get("version_label") or ("Pre-Audit" if vnum == 0 else f"Post-Audit v{vnum}.0"),
                "status": snap.get("status", "FROZEN"),
                "entry_count": int(snap.get("entry_count", 0)),
                "net_pnl_impact": _safe_float(snap.get("net_pnl_impact", 0.0)),
                "reclass_volume": _safe_float(snap.get("reclass_volume", 0.0)),
            })
    else:
        available_versions.append({
            "version_num": 0,
            "label": "Pre-Audit",
            "status": "ACTIVE",
            "entry_count": 0,
            "net_pnl_impact": 0.0,
            "reclass_volume": 0.0,
        })

    snap_match = audit_versions_raw.get(str(target_ver)) if isinstance(audit_versions_raw, dict) else None
    if isinstance(snap_match, dict) and snap_match.get("financial_statements") and target_ver > 0:
        fs = snap_match.get("financial_statements") or {}
        ver_meta = {
            "version_num": target_ver,
            "label": snap_match.get("version_label") or f"Post-Audit v{target_ver}.0",
            "status": snap_match.get("status", "FROZEN"),
            "entry_count": int(snap_match.get("entry_count", 0)),
            "transactional_count": int(snap_match.get("transactional_count", 0)),
            "presentational_count": int(snap_match.get("presentational_count", 0)),
            "net_pnl_impact": _safe_float(snap_match.get("net_pnl_impact", 0.0)),
            "reclass_volume": _safe_float(snap_match.get("reclass_volume", 0.0)),
            "health_checks": snap_match.get("health_checks") or {},
        }
        return fs, ver_meta, target_ver, available_versions

    # Live COA-driven statements (exact match to Step 7 /api/financial-statements), fallback to saved dict
    live_fs = _build_live_fs_from_ctb(state_dict, prof=prof)
    fs = live_fs or (state_dict.get("financial_statements") or {})
    if isinstance(snap_match, dict) and target_ver == 0 and snap_match.get("financial_statements"):
        # Pre-Audit snapshot exists alongside Post-Audit JEs
        snap_fs = snap_match.get("financial_statements") or {}
        if snap_fs.get("balance_sheet", {}).get("is_coa_driven"):
            fs = snap_fs
    journal_entries = [j for j in (state_dict.get("journal_entries") or []) if isinstance(j, dict)]
    active_jes = [j for j in journal_entries if j.get("status") != "REVERSED"]
    trans_cnt = sum(1 for j in active_jes if j.get("entry_type") == "TRANSACTIONAL")
    reclass_cnt = sum(1 for j in active_jes if j.get("entry_type") == "PRESENTATIONAL")
    ver_meta = {
        "version_num": 0 if (target_ver == 0 and not snap_match) else active_ver,
        "label": "Pre-Audit" if active_ver == 0 else f"Post-Audit v{active_ver}.0",
        "status": "ACTIVE",
        "entry_count": len(active_jes),
        "transactional_count": trans_cnt,
        "presentational_count": reclass_cnt,
        "net_pnl_impact": 0.0,
        "reclass_volume": 0.0,
        "health_checks": {},
    }
    return fs, ver_meta, ver_meta["version_num"], available_versions


def _extract_statement_kpis(
    fs: Dict[str, Any],
    entity_scope: str = "ALL",
    scale_factor: float = 1.0,
    prefer_pre_audit: bool = False,
) -> Dict[str, Any]:
    """Extracts scaled financial KPIs from Balance Sheet & Profit & Loss rows."""
    bs = fs.get("balance_sheet") or {}
    pl = fs.get("profit_and_loss") or {}
    bs_rows = bs.get("rows") or []
    pl_rows = pl.get("rows") or []

    def sc(v: float) -> float:
        return round(v / (scale_factor or 1.0), 2)

    revenue = _find_row_val(pl_rows, ("TOTAL_INCOME", "REV_OPS"), ("total income", "revenue from operations"), entity_scope, prefer_pre_audit)
    expenses = _find_row_val(pl_rows, ("TOTAL_EXP",), ("total expenses",), entity_scope, prefer_pre_audit)
    pbt = _find_row_val(pl_rows, ("PBT",), ("profit before tax",), entity_scope, prefer_pre_audit)
    tax_exp = _find_row_val(pl_rows, ("TAX_EXP",), ("tax expense",), entity_scope, prefer_pre_audit)
    pat = _find_row_val(pl_rows, ("PAT",), ("profit for the period", "profit after tax"), entity_scope, prefer_pre_audit)
    pat_nci = _find_row_val(pl_rows, ("PAT_NCI",), ("non-controlling interests",), entity_scope, prefer_pre_audit)
    pat_owners = _find_row_val(pl_rows, ("PAT_OWNERS",), ("owners of the parent",), entity_scope, prefer_pre_audit)

    total_assets = _find_row_val(bs_rows, ("TOTAL_ASSETS",), ("total assets",), entity_scope, prefer_pre_audit)
    if total_assets == 0.0 and entity_scope == "ALL" and bs.get("total_assets") is not None and not prefer_pre_audit:
        total_assets = _safe_float(bs.get("total_assets"))

    total_equity = _find_row_val(bs_rows, ("SUM_EQUITY", "TOTAL_EQUITY"), ("total equity",), entity_scope, prefer_pre_audit)
    total_liab = _find_row_val(bs_rows, ("TOTAL_LIAB",), ("total liabilities",), entity_scope, prefer_pre_audit)
    total_eq_liab = _find_row_val(bs_rows, ("TOTAL_EQUITY_LIAB",), ("total equity and liabilities",), entity_scope, prefer_pre_audit)
    if total_eq_liab == 0.0 and entity_scope == "ALL" and bs.get("total_equity_and_liabilities") is not None and not prefer_pre_audit:
        total_eq_liab = _safe_float(bs.get("total_equity_and_liabilities"))
    if total_liab == 0.0 and total_eq_liab != 0.0:
        total_liab = total_eq_liab - total_equity

    cash = _find_row_val(bs_rows, ("CASH", "CASH_BANK"), ("cash and cash equivalents",), entity_scope, prefer_pre_audit)
    nca = _find_row_val(bs_rows, ("SUM_L3_NCA", "TOTAL_L3_0", "SUM_NCA"), ("non-current assets",), entity_scope, prefer_pre_audit)
    ca = _find_row_val(bs_rows, ("SUM_L3_CA", "SUM_CA"), ("current assets",), entity_scope, prefer_pre_audit)
    variance = round(abs(total_assets - total_eq_liab), 2) if (total_assets or total_eq_liab) else _safe_float(bs.get("variance", 0.0))

    return {
        "has_statements": bool(bs_rows or pl_rows),
        "revenue": sc(revenue),
        "expenses": sc(expenses),
        "pbt": sc(pbt),
        "tax_expense": sc(tax_exp),
        "pat": sc(pat),
        "pat_owners": sc(pat_owners if (pat_owners or pat == 0.0) else pat),
        "pat_nci": sc(pat_nci),
        "total_assets": sc(total_assets),
        "total_equity": sc(total_equity),
        "total_liabilities": sc(total_liab),
        "total_equity_and_liabilities": sc(total_eq_liab),
        "cash": sc(cash),
        "non_current_assets": sc(nca),
        "current_assets": sc(ca),
        "balance_variance": sc(variance),
        "is_balanced": abs(variance) < 0.05 if (bs_rows) else False,
    }


class DashboardMetricsEngine:
    """Computes strictly governed, read-only dashboard datasets for Company & Portfolio views."""

    def __init__(
        self,
        company_mgr: Optional[CompanyManager] = None,
        run_mgr: Optional[RunManager] = None,
        mp_mgr: Optional[MultiPeriodManager] = None,
    ):
        self.company_manager = company_mgr or default_company_manager
        self.run_manager = run_mgr or default_run_manager
        self.multi_period_manager = mp_mgr or default_multi_period_manager

    def _get_strict_company_run(self, company_id: str, run_id: Optional[str]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Loads company runs strictly scoped to company_id (zero cross-company fallback)."""
        runs = self.run_manager.list_runs(company_id)
        if not runs:
            return None, [], None

        if not run_id:
            # Prefer latest finalized run, then completed run, else latest active run
            finalized = [r for r in runs if r.get("is_finalized")]
            completed = [r for r in runs if r.get("is_completed")]
            chosen_summary = finalized[0] if finalized else (completed[0] if completed else runs[0])
            rec = self.run_manager.get_run(chosen_summary["run_id"], company_id)
            if rec and str(rec.get("company_id", "")).strip().lower() == company_id.lower():
                return rec, runs, None
            return None, runs, None

        rec = self.run_manager.get_run(run_id, company_id)
        if not rec or str(rec.get("company_id", "")).strip().lower() != company_id.lower():
            # Requested run no longer exists or belongs elsewhere -> defensive fallback to latest
            completed = [r for r in runs if r.get("is_completed")]
            chosen_summary = completed[0] if completed else runs[0]
            fallback_rec = self.run_manager.get_run(chosen_summary["run_id"], company_id)
            notice = f"Requested run '{run_id}' was not found; showing '{chosen_summary.get('run_name', chosen_summary['run_id'])}'."
            if fallback_rec and str(fallback_rec.get("company_id", "")).strip().lower() == company_id.lower():
                return fallback_rec, runs, notice
            return None, runs, notice
        return rec, runs, None

    def _build_pipeline_funnel(
        self,
        state_dict: Dict[str, Any],
        total_entities: int,
        exceptions: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Builds dynamic 1..N stage progress aligned strictly to StepRegistry.PIPELINE_STEPS."""
        completed_steps = set(int(s) for s in (state_dict.get("completed_steps") or []) if str(s).isdigit())
        current_step = int(state_dict.get("current_step") or 1)
        is_blocked = bool(state_dict.get("is_blocked"))
        halted_node = str(state_dict.get("halted_node") or "")

        raw_tbs = state_dict.get("raw_tbs") or []
        valid_tbs = [v for v in (state_dict.get("validation_results") or []) if isinstance(v, dict) and v.get("is_valid")]
        translated_tbs = state_dict.get("translated_tbs") or []
        std_tbs = state_dict.get("standardized_tbs") or []
        gw_sched = state_dict.get("goodwill_schedule") or {}
        gw_data = gw_sched.get("data_by_entity") or {}
        ctb = state_dict.get("consolidated_tb") or {}

        n_ent = max(1, total_entities)
        stages: List[Dict[str, Any]] = []
        for step in step_registry.get_all_steps():
            sn = step.step_number
            passed_entities = 0
            if step.step_id == "ingestion":
                passed_entities = min(n_ent, len(valid_tbs) if valid_tbs else len(raw_tbs))
            elif step.step_id == "mapping":
                unmapped = exceptions.get("unmapped_accounts", 0)
                mapped_ents = len(std_tbs)
                passed_entities = max(0, min(n_ent, mapped_ents - (1 if unmapped > 0 and mapped_ents > 0 else 0)))
            elif step.step_id == "translation":
                passed_entities = min(n_ent, len(translated_tbs))
            elif step.step_id == "eliminations":
                elim_res = state_dict.get("elimination_result") or {}
                if elim_res:
                    passed_entities = n_ent if exceptions.get("ic_exceptions", 0) == 0 else 0
            elif step.step_id == "goodwill":
                if gw_sched:
                    pending_gw = sum(1 for v in gw_data.values() if isinstance(v, dict) and v.get("needs_hitl"))
                    passed_entities = max(0, n_ent - pending_gw) if (gw_data or sn in completed_steps) else 0
            elif step.step_id == "consolidation":
                if ctb:
                    passed_entities = n_ent if exceptions.get("balance_errors", 0) == 0 else 0
            else:
                passed_entities = n_ent if sn in completed_steps else 0

            if sn in completed_steps:
                status = "COMPLETED"
                pct = 100
                passed_entities = n_ent
            elif (is_blocked and (halted_node == step.node_id or current_step == sn)):
                status = "BLOCKED"
                pct = int(round((passed_entities / n_ent) * 100)) if n_ent else 0
            elif sn == current_step and state_dict:
                status = "IN_PROGRESS"
                pct = int(round((passed_entities / n_ent) * 100)) if n_ent else 0
            else:
                status = "PENDING"
                pct = int(round((passed_entities / n_ent) * 100)) if n_ent else 0

            stages.append({
                "step_number": sn,
                "step_id": step.step_id,
                "name": step.name,
                "description": step.description,
                "node_id": step.node_id,
                "status": status,
                "pct": min(100, max(0, pct)),
                "passed_entities": passed_entities,
                "total_entities": n_ent,
            })
        return stages

    def _compute_exceptions(
        self,
        state_dict: Dict[str, Any],
        total_entities: int,
        live_fs: Optional[Dict[str, Any]] = None,
        scale_factor: float = 1.0,
    ) -> Dict[str, Any]:
        """Counts real actionable blockers and monetary exposure across Steps 1-N."""
        missing_prereqs = state_dict.get("missing_prerequisites") or []
        raw_tbs = state_dict.get("raw_tbs") or []
        translated_tbs = state_dict.get("translated_tbs") or []
        val_results = state_dict.get("validation_results") or []
        val_errors = sum(
            len([e for e in (vr.get("errors") or []) if isinstance(e, dict) and e.get("severity") == "BLOCKING"])
            for vr in val_results if isinstance(vr, dict)
        )
        missing_tbs = max(0, len([m for m in missing_prereqs if "missing" in str(m).lower() or "trial balance" in str(m).lower()]))
        if not raw_tbs and total_entities > 0 and state_dict:
            missing_tbs = max(missing_tbs, total_entities)

        # Build quick monetary balance lookup (translated preferred, else raw TB net)
        tb_amt_by_key: Dict[Tuple[str, str], float] = {}
        for tb in translated_tbs:
            if not isinstance(tb, dict):
                continue
            ec = str(tb.get("entity_code") or "").strip().upper()
            for r in (tb.get("rows") or []):
                if not isinstance(r, dict):
                    continue
                lc = str(r.get("local_code") or r.get("account_code") or "").strip().upper()
                amt = abs(_safe_float(r.get("translated_amount", 0.0)))
                if ec and lc:
                    tb_amt_by_key[(ec, lc)] = tb_amt_by_key.get((ec, lc), 0.0) + amt
        if not tb_amt_by_key:
            for tb in raw_tbs:
                if not isinstance(tb, dict):
                    continue
                ec = str(tb.get("entity_code") or "").strip().upper()
                for r in (tb.get("rows") or []):
                    if not isinstance(r, dict):
                        continue
                    lc = str(r.get("account_code") or r.get("local_code") or "").strip().upper()
                    amt = abs(_safe_float(r.get("net_amount", _safe_float(r.get("debit", 0.0)) - _safe_float(r.get("credit", 0.0)))))
                    if ec and lc:
                        tb_amt_by_key[(ec, lc)] = tb_amt_by_key.get((ec, lc), 0.0) + amt

        mapping_decisions = [m for m in (state_dict.get("mapping_decisions") or []) if isinstance(m, dict)]
        unmapped_accounts = 0
        unmapped_exposure_raw = 0.0
        for m in mapping_decisions:
            if str(m.get("group_code") or "") == "999999" or bool(m.get("needs_review")):
                unmapped_accounts += 1
                ec = str(m.get("entity_code") or "").strip().upper()
                lc = str(m.get("local_code") or "").strip().upper()
                unmapped_exposure_raw += abs(_safe_float(m.get("amount", 0.0))) or tb_amt_by_key.get((ec, lc), 0.0)

        elim_res = state_dict.get("elimination_result") or {}
        ic_exceptions = int(elim_res.get("exception_count", 0) or 0)
        ic_hitl = int(elim_res.get("unresolved_hitl_count", 0) or 0)
        ic_total_flag = max(ic_exceptions, ic_hitl)
        ic_exposure_raw = abs(_safe_float(elim_res.get("total_uneliminated_variance", 0.0))) if ic_total_flag > 0 else 0.0

        gw = state_dict.get("goodwill_schedule") or {}
        gw_data = gw.get("data_by_entity") or {}
        gw_hitl = sum(1 for v in gw_data.values() if isinstance(v, dict) and v.get("needs_hitl"))

        ctb = state_dict.get("consolidated_tb") or {}
        bs = ((live_fs or state_dict.get("financial_statements") or {}).get("balance_sheet")) or {}
        bs_var = abs(_safe_float(bs.get("variance", 0.0)))
        balance_errors = 1 if (ctb and bs and bs_var >= 0.05) else 0
        validation_issues = val_errors + balance_errors

        sf = scale_factor or 1.0
        unmapped_exposure = round(unmapped_exposure_raw / sf, 2)
        ic_exposure = round(ic_exposure_raw / sf, 2)
        bs_exposure = round((bs_var / sf) if balance_errors > 0 else 0.0, 2)
        total_monetary_exposure = round(unmapped_exposure + ic_exposure + bs_exposure, 2)

        items = [
            {"key": "unmapped_accounts", "label": "Unmapped / Review GL Accounts", "count": unmapped_accounts, "monetary_exposure": unmapped_exposure, "target_step": 2, "open_hitl": unmapped_accounts > 0, "severity": "danger" if unmapped_accounts else "ok"},
            {"key": "ic_exceptions", "label": "Unreconciled IC Balances", "count": ic_total_flag, "monetary_exposure": ic_exposure, "target_step": 4, "open_hitl": False, "severity": "danger" if ic_total_flag else "ok"},
            {"key": "missing_tbs", "label": "Missing Trial Balances", "count": missing_tbs, "monetary_exposure": 0.0, "target_step": 1, "open_hitl": False, "severity": "warning" if missing_tbs else "ok"},
            {"key": "validation_issues", "label": "Validation & Tie-Out Issues", "count": validation_issues, "monetary_exposure": bs_exposure, "target_step": 1 if val_errors else 6, "open_hitl": False, "severity": "danger" if validation_issues else "ok"},
            {"key": "goodwill_hitl", "label": "Acquisition & Investment Review", "count": gw_hitl, "monetary_exposure": 0.0, "target_step": 5, "open_hitl": False, "severity": "warning" if gw_hitl else "ok"},
        ]
        total_open = sum(it["count"] for it in items)
        return {
            "unmapped_accounts": unmapped_accounts,
            "ic_exceptions": ic_total_flag,
            "missing_tbs": missing_tbs,
            "validation_issues": validation_issues,
            "balance_errors": balance_errors,
            "goodwill_hitl": gw_hitl,
            "total_open": total_open,
            "unmapped_exposure": unmapped_exposure,
            "ic_exposure": ic_exposure,
            "bs_exposure": bs_exposure,
            "total_monetary_exposure": total_monetary_exposure,
            "items": items,
        }

    def _compute_mapping_provenance(self, state_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Strict 2-path provenance split: Deterministic Match vs AI Agent vs Unmapped Exception."""
        decisions = [m for m in (state_dict.get("mapping_decisions") or []) if isinstance(m, dict)]
        det_count = 0
        ai_count = 0
        unmapped_count = 0
        prior_user_applied = 0
        touchless_gl = 0
        for d in decisions:
            method = str(d.get("method") or "").upper()
            gcode = str(d.get("group_code") or "")
            if method == "USER_APPROVED_RULE" or bool(d.get("from_prior_run")):
                prior_user_applied += 1
            if not bool(d.get("needs_review")) and gcode != "999999":
                touchless_gl += 1
            if gcode == "999999" or method == "UNMAPPED_EXCEPTION":
                unmapped_count += 1
            elif method in ("DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "DETERMINISTIC"):
                det_count += 1
            elif method in ("GEMINI_AI", "AI_AGENT"):
                ai_count += 1
            else:
                # Never invent a 3rd category; classify human/rule-resolved without AI as Deterministic unless AI-inferred
                if d.get("reasoning") and "gemini" in str(d.get("reasoning")).lower():
                    ai_count += 1
                else:
                    det_count += 1
        total = len(decisions)
        elim_res = state_dict.get("elimination_result") or {}
        ic_pairs = elim_res.get("pairs") or []
        ic_matched = int(elim_res.get("matched_count", 0) or 0)
        ic_total = len(ic_pairs)
        denom = total + ic_total
        touchless_pct = round(((touchless_gl + ic_matched) / denom) * 100, 1) if denom else 0.0
        return {
            "total": total,
            "deterministic_count": det_count,
            "ai_agent_count": ai_count,
            "unmapped_count": unmapped_count,
            "prior_user_applied_count": prior_user_applied,
            "touchless_pct": touchless_pct,
            "deterministic_pct": round((det_count / total) * 100, 1) if total else 0.0,
            "ai_agent_pct": round((ai_count / total) * 100, 1) if total else 0.0,
            "unmapped_pct": round((unmapped_count / total) * 100, 1) if total else 0.0,
        }

    def _compute_telemetry(self, state_dict: Dict[str, Any], active_run_rec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Aggregates dynamic 1..N stage-by-stage token, USD/INR cost, execution mode, and latency telemetry."""
        traces = [t for t in (state_dict.get("agent_traces") or []) if isinstance(t, dict)]
        model = str(state_dict.get("active_model") or config.gemini_model or "gemini-2.5-flash")
        completed_steps = set(int(s) for s in (state_dict.get("completed_steps") or []) if str(s).isdigit())

        traces_by_node: Dict[str, Dict[str, Any]] = {}
        step7_sub_traces: List[Dict[str, Any]] = []
        step7_sub_nodes = {
            "socie_ingestor_code",
            "socie_ingestor_agent",
            "socie_evaluator",
            "socie_checks_engine",
            "note_ingestor",
            "cash_flow_non_tb_analyzer",
            "disclosure_reasoning_agent",
            "disclosure_formula_architect",
        }
        for tr in traces:
            nid = str(tr.get("node_id") or "")
            if nid in step7_sub_nodes:
                step7_sub_traces.append(tr)
            elif nid:
                traces_by_node[nid] = tr

        st_tu = state_dict.get("token_usage") or {}
        st_total_tok = int(st_tu.get("total_tokens", 0) or 0)
        other_traces_tok = sum(
            int(((tr.get("token_usage") or {}).get("total_tokens", 0) or 0))
            for nid, tr in traces_by_node.items()
            if nid != "mapper"
        ) + sum(int(((tr.get("token_usage") or {}).get("total_tokens", 0) or 0)) for tr in step7_sub_traces)

        prompt_tok = 0
        comp_tok = 0
        total_tok = 0
        total_ms = 0.0
        step_latencies: List[Dict[str, Any]] = []

        for step in step_registry.get_all_steps():
            tr = traces_by_node.get(step.node_id) or {}
            tu = dict(tr.get("token_usage") or {})
            pt = int(tu.get("prompt_tokens", 0) or 0)
            ct = int(tu.get("completion_tokens", 0) or 0)
            tt = int(tu.get("total_tokens", pt + ct) or 0)
            ms = _safe_float(tr.get("execution_time_ms", 0.0))

            # Guard against mapper skip trace copying cumulative state.token_usage
            if step.node_id == "mapper" and ms == 0.0 and other_traces_tok > 0 and st_total_tok > 0 and tt == st_total_tok:
                rem = max(0, st_total_tok - other_traces_tok)
                if rem == 0:
                    pt, ct, tt = 0, 0, 0

            if step.is_terminal and step7_sub_traces:
                for sub_t in step7_sub_traces:
                    stu = sub_t.get("token_usage") or {}
                    pt += int(stu.get("prompt_tokens", 0) or 0)
                    ct += int(stu.get("completion_tokens", 0) or 0)
                    tt += int(stu.get("total_tokens", 0) or 0)
                    ms += _safe_float(sub_t.get("execution_time_ms", 0.0))

            prompt_tok += pt
            comp_tok += ct
            total_tok += tt
            total_ms += ms
            sc = StepRegistry.calculate_cost(pt, ct, model)
            has_ai = tt > 0 or bool(tr.get("ai_calls"))
            exec_mode = "HYBRID" if has_ai else "DETERMINISTIC"
            status = str(tr.get("status") or ("SUCCESS" if step.step_number in completed_steps else "PENDING"))

            step_latencies.append({
                "step_number": step.step_number,
                "step_id": step.step_id,
                "node_id": step.node_id,
                "label": step.name,
                "execution_mode": exec_mode,
                "execution_time_ms": round(ms, 1),
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "total_tokens": tt,
                "cost_usd": sc["cost_usd"],
                "cost_inr": sc["cost_inr"],
                "cost_usd_formatted": sc["cost_usd_formatted"],
                "cost_inr_formatted": sc["cost_inr_formatted"],
                "status": status,
            })

        # Append StrictTeacherAuditor trace if present
        aud_tr = traces_by_node.get("auditor")
        if aud_tr:
            atu = aud_tr.get("token_usage") or {}
            apt = int(atu.get("prompt_tokens", 0) or 0)
            act = int(atu.get("completion_tokens", 0) or 0)
            att = int(atu.get("total_tokens", apt + act) or 0)
            ams = _safe_float(aud_tr.get("execution_time_ms", 0.0))
            prompt_tok += apt
            comp_tok += act
            total_tok += att
            total_ms += ams
            asc = StepRegistry.calculate_cost(apt, act, model)
            step_latencies.append({
                "step_number": None,
                "step_id": "auditor",
                "node_id": "auditor",
                "label": "Audit Verification",
                "execution_mode": "HYBRID" if att > 0 else "DETERMINISTIC",
                "execution_time_ms": round(ams, 1),
                "prompt_tokens": apt,
                "completion_tokens": act,
                "total_tokens": att,
                "cost_usd": asc["cost_usd"],
                "cost_inr": asc["cost_inr"],
                "cost_usd_formatted": asc["cost_usd_formatted"],
                "cost_inr_formatted": asc["cost_inr_formatted"],
                "status": str(aud_tr.get("status") or "SUCCESS"),
            })

        # Fallback to state.token_usage if traces didn't store per-node tokens
        if total_tok == 0 and st_tu:
            prompt_tok = int(st_tu.get("prompt_tokens", 0) or 0)
            comp_tok = int(st_tu.get("completion_tokens", 0) or 0)
            total_tok = int(st_tu.get("total_tokens", prompt_tok + comp_tok) or 0)

        cost = StepRegistry.calculate_cost(prompt_tok, comp_tok, model)
        return {
            "model": cost["model"],
            "prompt_tokens": cost["prompt_tokens"],
            "completion_tokens": cost["completion_tokens"],
            "total_tokens": cost["total_tokens"],
            "cost_usd": cost["cost_usd"],
            "cost_inr": cost["cost_inr"],
            "cost_usd_formatted": cost["cost_usd_formatted"],
            "cost_inr_formatted": cost["cost_inr_formatted"],
            "total_latency_ms": round(total_ms, 1),
            "step_latencies": step_latencies,
        }

    def _compute_trends(
        self,
        company_id: str,
        runs_list: List[Dict[str, Any]],
        entity_scope: str,
        scale_factor: float,
        prof: Any = None,
    ) -> List[Dict[str, Any]]:
        """Builds chronological Revenue & PAT trend across completed runs (plus latest multi-period if available)."""
        points: List[Dict[str, Any]] = []
        completed_runs = [r for r in runs_list if r.get("is_completed")]
        # Chronological ascending
        ordered = sorted(completed_runs, key=lambda r: (r.get("run_date") or "", r.get("created_at") or ""))[-8:]
        for r in ordered:
            rec = self.run_manager.get_run(r["run_id"], company_id)
            if not rec or str(rec.get("company_id", "")).strip().lower() != company_id.lower():
                continue
            st = rec.get("state") or {}
            fs, _, _, _ = _resolve_statements_and_version_meta(st, None, prof=prof)
            kpis = _extract_statement_kpis(fs, entity_scope=entity_scope, scale_factor=scale_factor)
            points.append({
                "label": r.get("run_date") or r.get("run_name") or r["run_id"],
                "run_name": r.get("run_name") or r["run_id"],
                "run_id": r["run_id"],
                "revenue": kpis["revenue"],
                "pat": kpis["pat"],
                "total_assets": kpis["total_assets"],
            })
        return points

    def build_company_dashboard_data(
        self,
        company_id: str,
        run_id: Optional[str] = None,
        audit_version: Optional[int] = None,
        entity_scope: str = "ALL",
        denomination: str = "units",
        client_safe_mode: bool = False,
    ) -> Dict[str, Any]:
        """Computes the full hydrated payload for any company-scoped dashboard."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return {
                "scope": "COMPANY",
                "company_found": False,
                "notice": f"Company profile '{company_id}' not found.",
                "entities": [],
                "runs": [],
                "kpis": _extract_statement_kpis({}),
                "client_safe_mode": client_safe_mode,
            }

        norm_denom = normalize_denomination(denomination)
        scale_factor = get_denomination_factor(norm_denom)
        denom_label = get_denomination_label(norm_denom)

        active_run_rec, runs_list, notice = self._get_strict_company_run(prof.company_id, run_id)
        state_dict = (active_run_rec or {}).get("state") or {}

        # Entity hierarchy
        entities_list: List[Dict[str, Any]] = []
        hierarchy = prof.entity_hierarchy
        if hierarchy and getattr(hierarchy, "entities", None):
            for ec, ent in hierarchy.entities.items():
                holding = round(float(getattr(ent, "holding_percentage", 1.0) or 1.0) * 100.0, 2)
                entities_list.append({
                    "entity_code": ent.entity_code,
                    "entity_name": ent.entity_name,
                    "input_currency": ent.input_currency,
                    "ownership_pct": holding,
                    "nci_pct": round(max(0.0, 100.0 - holding), 2),
                    "is_parent": bool(ent.is_parent or ent.consolidation_method == "Parent" or ent.parent_entity_code is None),
                    "consolidation_method": ent.consolidation_method,
                })
        else:
            entities_list.append({
                "entity_code": prof.company_code or prof.company_id.upper(),
                "entity_name": prof.company_name,
                "input_currency": prof.reporting_currency,
                "ownership_pct": 100.0,
                "nci_pct": 0.0,
                "is_parent": True,
                "consolidation_method": "Parent",
            })

        # Defensive entity_scope check
        resolved_entity_scope = "ALL"
        if entity_scope and entity_scope != "ALL":
            known_codes = {e["entity_code"].upper(): e["entity_code"] for e in entities_list}
            if entity_scope.upper() in known_codes:
                resolved_entity_scope = known_codes[entity_scope.upper()]
            else:
                notice = notice or f"Entity '{entity_scope}' is no longer in '{prof.company_name}'; reset to Group Consolidated."

        total_entities = len(entities_list)
        fs, ver_meta, resolved_ver, available_versions = _resolve_statements_and_version_meta(state_dict, audit_version, prof=prof)
        prefer_pre = resolved_ver == 0 and bool(state_dict.get("journal_entries")) and not (state_dict.get("audit_versions") or {}).get("0")

        kpis = _extract_statement_kpis(fs, entity_scope=resolved_entity_scope, scale_factor=scale_factor, prefer_pre_audit=prefer_pre)
        pre_kpis = _extract_statement_kpis(fs, entity_scope=resolved_entity_scope, scale_factor=scale_factor, prefer_pre_audit=True) if resolved_ver > 0 else None

        exceptions = self._compute_exceptions(state_dict, total_entities, live_fs=fs, scale_factor=scale_factor)
        stages = self._build_pipeline_funnel(state_dict, total_entities, exceptions)
        completed_stages = sum(1 for s in stages if s["status"] == "COMPLETED")
        total_stages = max(1, len(stages))
        overall_pct = int(round((completed_stages / total_stages) * 100))

        # Entity-level matrix & subsidiary financial contribution
        raw_tb_map = {str(tb.get("entity_code") or "").upper(): tb for tb in (state_dict.get("raw_tbs") or []) if isinstance(tb, dict)}
        val_map = {str(v.get("entity_code") or "").upper(): v for v in (state_dict.get("validation_results") or []) if isinstance(v, dict)}
        trans_map = {str(t.get("entity_code") or "").upper(): t for t in (state_dict.get("translated_tbs") or []) if isinstance(t, dict)}
        decisions = [m for m in (state_dict.get("mapping_decisions") or []) if isinstance(m, dict)]
        elim_pairs = [p for p in ((state_dict.get("elimination_result") or {}).get("pairs") or []) if isinstance(p, dict)]

        group_rev = kpis["revenue"] if resolved_entity_scope == "ALL" else _extract_statement_kpis(fs, entity_scope="ALL", scale_factor=scale_factor)["revenue"]
        entity_rows: List[Dict[str, Any]] = []
        fctr_rows: List[Dict[str, Any]] = []

        for ent in entities_list:
            ec = ent["entity_code"]
            ecu = ec.upper()
            tb = raw_tb_map.get(ecu)
            vr = val_map.get(ecu)
            tr = trans_map.get(ecu)
            ent_decs = [d for d in decisions if str(d.get("entity_code") or "").upper() == ecu]
            ent_unmapped = sum(1 for d in ent_decs if str(d.get("group_code") or "") == "999999" or d.get("needs_review"))
            ent_map_pct = round(((len(ent_decs) - ent_unmapped) / len(ent_decs)) * 100, 1) if ent_decs else (100.0 if tb else 0.0)
            ent_ic_exc = sum(
                1 for p in elim_pairs
                if (str(p.get("entity_code") or "").upper() == ecu or str(p.get("counterparty_code") or "").upper() == ecu)
                and (p.get("status") == "EXCEPTION" or p.get("needs_hitl"))
            )
            fctr_plug = _safe_float((tr or {}).get("fctr_row", {}).get("translated_amount") if isinstance((tr or {}).get("fctr_row"), dict) else 0.0)
            fctr_scaled = round(fctr_plug / (scale_factor or 1.0), 2)

            ent_kpis = _extract_statement_kpis(fs, entity_scope=ec, scale_factor=scale_factor, prefer_pre_audit=prefer_pre)
            rev_share = round((ent_kpis["revenue"] / group_rev) * 100, 1) if abs(group_rev) > 0.01 else 0.0

            is_ent_done = bool(tb and (vr is None or vr.get("is_valid")) and ent_unmapped == 0 and ent_ic_exc == 0 and (active_run_rec or {}).get("is_completed"))
            ent_status = "Consolidated" if is_ent_done else ("Blocked" if (ent_unmapped > 0 or ent_ic_exc > 0 or (vr and not vr.get("is_valid"))) else ("In Progress" if tb else "Pending TB"))

            entity_rows.append({
                "entity_code": ec,
                "entity_name": ent["entity_name"],
                "is_parent": ent["is_parent"],
                "ownership_pct": ent["ownership_pct"],
                "input_currency": ent["input_currency"],
                "tb_uploaded": bool(tb),
                "tb_tallied": bool((vr or {}).get("is_valid", False)) if vr else bool(tb),
                "mapping_pct": ent_map_pct,
                "unmapped_count": ent_unmapped,
                "ic_exceptions": ent_ic_exc,
                "fctr_plug": fctr_scaled,
                "revenue": ent_kpis["revenue"],
                "pat": ent_kpis["pat"],
                "revenue_share_pct": max(0.0, min(100.0, rev_share)),
                "status": ent_status,
            })

            if tr and (ent["input_currency"] != prof.reporting_currency or abs(fctr_scaled) > 0.0):
                fctr_rows.append({
                    "entity_code": ec,
                    "entity_name": ent["entity_name"],
                    "source_currency": ent["input_currency"],
                    "reporting_currency": prof.reporting_currency,
                    "fctr_plug": fctr_scaled,
                    "total_translated": round(_safe_float(tr.get("total_translated", 0.0)) / (scale_factor or 1.0), 2),
                })

        consolidated_entities = sum(1 for e in entity_rows if e["status"] == "Consolidated")
        pending_entities = max(0, total_entities - consolidated_entities)

        # IC summary
        elim_res = state_dict.get("elimination_result") or {}
        ic_summary = {
            "total_pairs": len(elim_pairs),
            "matched_count": int(elim_res.get("matched_count", 0) or 0),
            "tolerance_warning_count": int(elim_res.get("tolerance_warning_count", 0) or 0),
            "exception_count": int(elim_res.get("exception_count", 0) or 0),
            "total_eliminated": round(_safe_float(elim_res.get("total_eliminated", 0.0)) / (scale_factor or 1.0), 2),
            "total_uneliminated_variance": round(_safe_float(elim_res.get("total_uneliminated_variance", 0.0)) / (scale_factor or 1.0), 2),
        }

        # Goodwill summary
        gw_sched = state_dict.get("goodwill_schedule") or {}
        goodwill_summary = {
            "total_goodwill": round(_safe_float(gw_sched.get("total_goodwill", 0.0)) / (scale_factor or 1.0), 2),
            "total_capital_reserve": round(_safe_float(gw_sched.get("total_capital_reserve", 0.0)) / (scale_factor or 1.0), 2),
            "total_nci_equity": round(_safe_float(gw_sched.get("total_nci_equity", 0.0)) / (scale_factor or 1.0), 2),
            "pending_hitl": exceptions["goodwill_hitl"],
        }

        # Deliverable pack readiness
        completed_set = set(int(s) for s in (state_dict.get("completed_steps") or []) if str(s).isdigit())
        cfs_state = state_dict.get("cash_flow_statement") or {}
        socie_state = state_dict.get("equity_changes_statement") or {}
        note_disc = state_dict.get("note_disclosures") or {}
        custom_disc = state_dict.get("custom_disclosures") or []
        deliverables = {
            "bs_pl_ready": bool(kpis.get("has_statements")),
            "bs_balanced": bool(kpis.get("is_balanced")),
            "cash_flow_ready": bool(cfs_state.get("lines") or cfs_state.get("operating_lines") or cfs_state.get("rows") or cfs_state.get("is_completed")),
            "socie_ready": bool(socie_state.get("part_a") or socie_state.get("part_b")),
            "notes_configured_count": len(note_disc) + len(custom_disc),
            "goodwill_ready": bool(gw_sched.get("is_completed") or 5 in completed_set),
            "excel_ready": bool(state_dict.get("output_excel_path") or (active_run_rec or {}).get("is_completed")),
        }

        # Audit Readiness & Strict Teacher
        teacher_eval = state_dict.get("teacher_evaluation") or {}
        audit_readiness = {
            "teacher_score": round(_safe_float(state_dict.get("teacher_score", 0.0)), 1),
            "passed": bool(teacher_eval.get("passed", False)),
            "pillars": teacher_eval.get("pillar_breakdown") or {},
            "is_finalized": bool((active_run_rec or {}).get("is_finalized")),
            "is_audit_locked": bool((active_run_rec or {}).get("is_audit_locked")),
            "audit_locked_by": (active_run_rec or {}).get("audit_locked_by"),
            "audit_locked_at": (active_run_rec or {}).get("audit_locked_at"),
            "comment_count": int((active_run_rec or {}).get("comment_count", 0) or 0),
            "audit_trail_count": len(state_dict.get("audit_trail") or []),
        }

        # Trends across runs (and Multi-Period comparison count)
        trend_points = self._compute_trends(prof.company_id, runs_list, resolved_entity_scope, scale_factor, prof=prof)

        # Safe automation & speed summary (always available even in Client-Safe Mode, zero tokens/costs)
        raw_prov = self._compute_mapping_provenance(state_dict)
        raw_tel = self._compute_telemetry(state_dict, active_run_rec)
        close_automation = {
            "touchless_pct": raw_prov["touchless_pct"],
            "total_latency_ms": raw_tel["total_latency_ms"],
            "stage_modes": [
                {
                    "step_number": st.get("step_number"),
                    "step_id": st.get("step_id"),
                    "label": st.get("label"),
                    "execution_mode": st.get("execution_mode"),
                    "execution_time_ms": st.get("execution_time_ms"),
                    "status": st.get("status"),
                }
                for st in raw_tel["step_latencies"]
            ],
        }

        # Internal-only telemetry (masked in client_safe_mode)
        provenance = None if client_safe_mode else raw_prov
        telemetry = None if client_safe_mode else raw_tel

        return {
            "scope": "COMPANY",
            "company_found": True,
            "notice": notice,
            "client_safe_mode": client_safe_mode,
            "company": {
                "company_id": prof.company_id,
                "company_code": prof.company_code,
                "company_name": prof.company_name,
                "reporting_currency": prof.reporting_currency,
                "current_period": prof.current_period,
                "has_logo": bool(prof.logo_filename),
            },
            "active_run": {
                "run_id": (active_run_rec or {}).get("run_id"),
                "run_name": (active_run_rec or {}).get("run_name"),
                "run_date": (active_run_rec or {}).get("run_date"),
                "status": (active_run_rec or {}).get("status", "NO_RUNS"),
                "current_step": (active_run_rec or {}).get("current_step", 1),
                "is_completed": bool((active_run_rec or {}).get("is_completed")),
                "is_finalized": bool((active_run_rec or {}).get("is_finalized")),
                "is_audit_locked": bool((active_run_rec or {}).get("is_audit_locked")),
            } if active_run_rec else None,
            "runs": [
                {
                    "run_id": r["run_id"],
                    "run_name": r.get("run_name") or r["run_id"],
                    "run_date": r.get("run_date") or "",
                    "status": r.get("status") or "IN_PROGRESS",
                    "is_completed": bool(r.get("is_completed")),
                    "is_audit_locked": bool(r.get("is_audit_locked")),
                }
                for r in runs_list
            ],
            "entities": entities_list,
            "entity_scope": resolved_entity_scope,
            "denomination": norm_denom,
            "denomination_label": denom_label,
            "denomination_factor": scale_factor,
            "audit_version": resolved_ver,
            "audit_version_meta": ver_meta,
            "available_audit_versions": available_versions,
            "close_kpis": {
                "total_entities": total_entities,
                "consolidated_entities": consolidated_entities,
                "pending_entities": pending_entities,
                "overall_completion_pct": overall_pct,
                "completed_stages": completed_stages,
                "total_stages": total_stages,
            },
            "kpis": kpis,
            "pre_audit_kpis": pre_kpis,
            "stages": stages,
            "exceptions": exceptions,
            "entity_rows": entity_rows,
            "fctr_rows": fctr_rows,
            "ic_summary": ic_summary,
            "goodwill_summary": goodwill_summary,
            "deliverables": deliverables,
            "close_automation": close_automation,
            "audit_readiness": audit_readiness,
            "trend_points": trend_points,
            "provenance": provenance,
            "telemetry": telemetry,
        }

    def build_portfolio_dashboard_data(
        self,
        client_safe_mode: bool = False,
        allowed_company_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Aggregates cross-client engagement status for internal Firm Portfolio views."""
        companies = self.company_manager.list_companies()
        if allowed_company_ids is not None:
            allowed_set = {str(cid).strip().lower() for cid in allowed_company_ids}
            companies = [c for c in companies if str(c.get("company_id", "")).strip().lower() in allowed_set]
        client_rows: List[Dict[str, Any]] = []

        total_runs = 0
        total_completed_runs = 0
        total_locked_runs = 0
        total_open_blockers = 0
        agg_tokens = 0
        agg_cost_usd = 0.0
        agg_cost_inr = 0.0

        for comp in companies:
            cid = comp["company_id"]
            c_runs = self.run_manager.list_runs(cid)
            total_runs += len(c_runs)
            c_completed = sum(1 for r in c_runs if r.get("is_completed"))
            c_locked = sum(1 for r in c_runs if r.get("is_audit_locked"))
            total_completed_runs += c_completed
            total_locked_runs += c_locked

            latest = c_runs[0] if c_runs else None
            c_blockers = 0
            c_score = 0.0
            c_cost_usd = 0.0
            c_cost_inr = 0.0
            c_tokens = 0

            if latest:
                rec = self.run_manager.get_run(latest["run_id"], cid)
                if rec and str(rec.get("company_id", "")).strip().lower() == cid.lower():
                    st = rec.get("state") or {}
                    c_prof = self.company_manager.get_company(cid)
                    live_fs = _build_live_fs_from_ctb(st, prof=c_prof)
                    exc = self._compute_exceptions(st, int(comp.get("entity_count", 1) or 1), live_fs=live_fs)
                    c_blockers = exc["total_open"]
                    c_score = round(_safe_float(st.get("teacher_score", 0.0)), 1)
                    if not client_safe_mode:
                        tel = self._compute_telemetry(st, rec)
                        c_tokens = tel["total_tokens"]
                        c_cost_usd = tel["cost_usd"]
                        c_cost_inr = tel["cost_inr"]

            total_open_blockers += c_blockers
            agg_tokens += c_tokens
            agg_cost_usd += c_cost_usd
            agg_cost_inr += c_cost_inr

            client_rows.append({
                "company_id": cid,
                "company_code": comp.get("company_code") or cid.upper(),
                "company_name": comp.get("company_name") or cid,
                "reporting_currency": comp.get("reporting_currency") or "INR",
                "entity_count": int(comp.get("entity_count", 1) or 1),
                "runs_count": len(c_runs),
                "completed_runs": c_completed,
                "locked_runs": c_locked,
                "latest_run_id": (latest or {}).get("run_id"),
                "latest_run_name": (latest or {}).get("run_name") or "No runs yet",
                "latest_period": (latest or {}).get("run_date") or comp.get("current_period") or "—",
                "latest_status": (latest or {}).get("status") or "NO_RUNS",
                "open_blockers": c_blockers,
                "teacher_score": c_score,
                "ai_tokens": None if client_safe_mode else c_tokens,
                "ai_cost_usd": None if client_safe_mode else round(c_cost_usd, 4),
                "ai_cost_inr": None if client_safe_mode else round(c_cost_inr, 2),
            })

        return {
            "scope": "PORTFOLIO",
            "client_safe_mode": client_safe_mode,
            "portfolio_kpis": {
                "total_clients": len(companies),
                "total_runs": total_runs,
                "completed_runs": total_completed_runs,
                "audit_locked_runs": total_locked_runs,
                "clients_with_blockers": sum(1 for c in client_rows if c["open_blockers"] > 0),
                "total_open_blockers": total_open_blockers,
                "total_tokens": None if client_safe_mode else agg_tokens,
                "total_cost_usd": None if client_safe_mode else round(agg_cost_usd, 4),
                "total_cost_inr": None if client_safe_mode else round(agg_cost_inr, 2),
            },
            "clients": client_rows,
        }

    def generate_ai_executive_brief(
        self,
        company_id: str,
        run_id: Optional[str] = None,
        audit_version: Optional[int] = None,
        entity_scope: str = "ALL",
        denomination: str = "units",
        client_safe_mode: bool = False,
        gemini_client: Any = None,
    ) -> Dict[str, Any]:
        """Generates an on-demand Gemini narrative brief; NEVER fakes deterministic fallback if offline."""
        if gemini_client is None and not config.validate_api_key_strict():
            return {
                "status": "OFFLINE",
                "model": None,
                "summary": "",
                "bullets": [],
                "error": "AI Insights Offline — Configure a valid Gemini API key in Settings to generate executive commentary.",
            }

        payload = self.build_company_dashboard_data(
            company_id=company_id,
            run_id=run_id,
            audit_version=audit_version,
            entity_scope=entity_scope,
            denomination=denomination,
            client_safe_mode=client_safe_mode,
        )
        if not payload.get("company_found"):
            return {
                "status": "ERROR",
                "model": None,
                "summary": "",
                "bullets": [],
                "error": payload.get("notice") or "Company not found.",
            }

        comp = payload["company"]
        kpis = payload["kpis"]
        close_kpis = payload["close_kpis"]
        exc = payload["exceptions"]
        ver = payload["audit_version_meta"]

        prompt_context = {
            "company": comp["company_name"],
            "reporting_currency": comp["reporting_currency"],
            "denomination": payload["denomination_label"],
            "period": (payload.get("active_run") or {}).get("run_date") or comp.get("current_period"),
            "run_status": (payload.get("active_run") or {}).get("status", "NO_RUNS"),
            "audit_version": ver.get("label"),
            "entity_scope": payload["entity_scope"],
            "close_progress": close_kpis,
            "financials": kpis,
            "open_exceptions": {k: v for k, v in exc.items() if k != "items"},
            "ic_summary": payload["ic_summary"],
            "goodwill_summary": payload["goodwill_summary"],
            "top_entities": [
                {"code": e["entity_code"], "name": e["entity_name"], "rev": e["revenue"], "pat": e["pat"], "status": e["status"]}
                for e in (payload.get("entity_rows") or [])[:8]
            ],
        }

        prompt = (
            "You are a Senior Big-4 Financial Consolidation Advisor briefing a CFO and Audit Partner. "
            "Based strictly on the verified JSON metrics below, return a JSON object with keys "
            "\"headline\" (1 crisp sentence) and \"bullets\" (array of 3-4 concise institutional bullets covering "
            "financial performance, balance-sheet tie-out / close readiness, and key exceptions or audit impacts). "
            "Never invent figures not present in the JSON.\n\n"
            f"VERIFIED_METRICS:\n{json.dumps(prompt_context, ensure_ascii=False)}"
        )

        model_name = config.gemini_model or "gemini-2.5-flash"
        try:
            client = gemini_client
            if client is None:
                from google import genai
                api_key = (config.gemini_api_key or "").strip()
                client = genai.Client(api_key=api_key)

            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={"response_mime_type": "application/json", "temperature": 0.2},
            )
            raw_text = str(getattr(resp, "text", "") or "").strip()
            parsed = json.loads(raw_text)
            headline = str(parsed.get("headline") or "").strip()
            bullets = [str(b).strip() for b in (parsed.get("bullets") or []) if str(b).strip()][:5]
            if not headline and not bullets:
                raise ValueError("Empty response from Gemini model.")
            return {
                "status": "OK",
                "model": model_name,
                "summary": headline,
                "bullets": bullets,
                "error": None,
            }
        except Exception as exc_err:
            return {
                "status": "OFFLINE",
                "model": model_name,
                "summary": "",
                "bullets": [],
                "error": f"AI Insights Offline — Unable to fetch Gemini response ({_redact_secrets(str(exc_err))}).",
            }


dashboard_metrics_engine = DashboardMetricsEngine()

