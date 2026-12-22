"""Consolidated Trial Balance Aggregator & Acquisition Accounting Engine."""

from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.models.coa import AccountClassification, ChartOfAccounts
from fs_conso.models.elimination import EliminationVoucher
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.goodwill import GoodwillSchedule


class ConsolidatedTBRow(BaseModel):
    account_code: str
    account_description: str
    # Standalone entity balances in presentation currency: { "Company_S1": 500000.0, "Company_P": ... }
    entity_balances: Dict[str, float] = Field(default_factory=dict)
    # Individual entity elimination allocations: { "Company_S1": -100000.0, "Company_S2": 100000.0 }
    entity_eliminations: Dict[str, float] = Field(default_factory=dict)
    # Individual entity Step 5 Acquisition / Goodwill adjustments: { "MHPL": 3500.0, "MHEL": -8451.4 }
    entity_adjustments: Dict[str, float] = Field(default_factory=dict)
    total_entities: float = 0.0
    eliminations: float = 0.0
    adjustments: float = 0.0
    consolidated_total: float = 0.0
    # Provenance metadata for Step 6 Matrix & Lineage Drawer
    provenance_type: str = "TRIAL_BALANCE"
    source_step: Optional[int] = None
    is_dynamically_configured: bool = False
    step5_breakdown: List[Dict[str, Any]] = Field(default_factory=list)
    # Additive Post-Audit Step 6B fields (unused/zero in Pre-Audit baseline)
    pre_audit_consolidated_total: Optional[float] = None
    transactional_adjustments: float = 0.0
    presentational_reclass: float = 0.0
    entity_journal_adjustments: Dict[str, float] = Field(default_factory=dict)
    journal_entry_refs: List[Dict[str, Any]] = Field(default_factory=list)

    def __init__(self, **data):
        if "entity_translated_amounts" in data and "entity_balances" not in data:
            data["entity_balances"] = data["entity_translated_amounts"]
        if "consolidated_net" in data and "consolidated_total" not in data:
            data["consolidated_total"] = data["consolidated_net"]
        if "eliminations_total" in data and "eliminations" not in data:
            data["eliminations"] = data["eliminations_total"]
        super().__init__(**data)

    @property
    def entity_translated_amounts(self) -> Dict[str, float]:
        return self.entity_balances

    @property
    def eliminations_total(self) -> float:
        return self.eliminations

    @property
    def consolidated_net(self) -> float:
        return self.consolidated_total


ConsolidatedRow = ConsolidatedTBRow


class AcquisitionAccountingResult(BaseModel):
    """Details of Ind AS 103 / IFRS 3 Acquisition Accounting."""
    goodwill_total: float = 0.0
    capital_reserve_total: float = 0.0
    nci_equity_total: float = 0.0
    nci_profit_total: float = 0.0
    details_by_sub: Dict[str, Dict[str, float]] = Field(default_factory=dict)


class ConsolidatedTrialBalance(BaseModel):
    period: str
    currency: str = "INR"
    entity_codes: List[str] = Field(default_factory=list)
    parent_entity_code: Optional[str] = None
    subsidiary_codes: List[str] = Field(default_factory=list)
    rows: List[ConsolidatedTBRow] = Field(default_factory=list)
    acquisition_accounting: Optional[AcquisitionAccountingResult] = None

    @property
    def total_consolidated(self) -> float:
        return round(sum(r.consolidated_total for r in self.rows), 2)

    @property
    def is_tallied(self) -> bool:
        return abs(self.total_consolidated) < 0.01


class TBAggregator:
    """Aggregates translated entity TBs and intercompany eliminations into Consolidated TB
    and computes Ind AS 103 Acquisition Accounting.
    """

    @staticmethod
    def calculate_acquisition_accounting(
        holding_percentage: float,
        consideration_paid: float,
        net_assets_at_acquisition: float
    ) -> tuple:
        """Computes Goodwill, Capital Reserve, and NCI under Ind AS 103 / IFRS 3."""
        holding_ratio = holding_percentage / 100.0 if holding_percentage > 1.0 else holding_percentage
        nci_ratio = max(0.0, 1.0 - holding_ratio)
        parent_share_net_assets = round(net_assets_at_acquisition * holding_ratio, 2)
        nci_val = round(net_assets_at_acquisition * nci_ratio, 2)
        diff = round(consideration_paid - parent_share_net_assets, 2)
        goodwill = max(0.0, diff)
        capital_reserve = max(0.0, -diff)
        return goodwill, capital_reserve, nci_val

    @classmethod
    def aggregate(
        cls,
        coa: ChartOfAccounts,
        translated_tbs: List[TranslatedTrialBalance],
        elimination_vouchers: Optional[List[EliminationVoucher]] = None,
        period: str = "31-Mar-2024",
        currency: str = "INR",
        entity_hierarchy: Optional[EntityHierarchy] = None,
        goodwill_schedule: Optional[GoodwillSchedule] = None
    ) -> ConsolidatedTrialBalance:
        entity_codes = [tb.entity_code for tb in translated_tbs]
        parent_code = None
        if entity_hierarchy and getattr(entity_hierarchy, "parent_code", None):
            parent_code = entity_hierarchy.parent_code
        if not parent_code and entity_codes:
            parent_code = next(
                (e for e in entity_codes if "parent" in e.lower() or e.upper() in ("P", "C2", "COMPANY_P")),
                entity_codes[0]
            )
        subsidiary_codes = [e for e in entity_codes if e != parent_code]

        all_accounts: Dict[str, str] = {}

        # 1. Populate all Level 0 items from Group COA (matching mapping dropdown)
        if coa and getattr(coa, "items", None):
            for it in coa.get_level_0_items():
                all_accounts[it.account_code] = it.level_0_account or it.account_name

        # 2. Resolve Goodwill, Capital Reserve, Retained Earnings, NCI, and FCTR targets first
        #    (respecting any explicit user overrides / custom '+ Add New Line Item' mappings on goodwill_schedule)
        from fs_conso.core.coa_resolver import COATargetResolver
        gw_code, gw_name, gw_syn = "A110301", "Goodwill on Consolidation", True
        cr_code, cr_name, cr_syn = "E210103", "Capital Reserve on Bargain Purchase", True
        re_default_code, re_default_name, re_syn = "E210102", "Pre-Acquisition Retained Earnings Elimination", True
        nci_code, nci_name, nci_syn = "E210301", "Non-Controlling Interests (NCI)", True
        fctr_code, fctr_name, fctr_syn = "O620102", "Foreign Currency Translation Reserve (FCTR)", True
        adj_default_code, adj_default_name, adj_syn = "A119902", "Fair Value & PPA Adjustments", True

        synthetic_meta: Dict[str, Tuple[str, int]] = {}
        custom_new_codes: set = set()
        t_bundle = None
        if coa and getattr(coa, "items", None):
            t_bundle = COATargetResolver.resolve_consolidation_targets(coa, use_ai=True)
            gw_code, gw_name, gw_syn = t_bundle.goodwill.code, t_bundle.goodwill.name, t_bundle.goodwill.is_synthetic
            cr_code, cr_name, cr_syn = t_bundle.capital_reserve.code, t_bundle.capital_reserve.name, t_bundle.capital_reserve.is_synthetic
            if t_bundle.retained_earnings is not None:
                re_default_code, re_default_name, re_syn = (
                    t_bundle.retained_earnings.code,
                    t_bundle.retained_earnings.name,
                    t_bundle.retained_earnings.is_synthetic,
                )
            nci_code, nci_name, nci_syn = t_bundle.nci_equity.code, t_bundle.nci_equity.name, t_bundle.nci_equity.is_synthetic
            fctr_code, fctr_name, fctr_syn = t_bundle.fctr.code, t_bundle.fctr.name, t_bundle.fctr.is_synthetic
            if getattr(t_bundle, "adjustment", None) is not None:
                adj_default_code, adj_default_name, adj_syn = (
                    t_bundle.adjustment.code,
                    t_bundle.adjustment.name,
                    t_bundle.adjustment.is_synthetic,
                )

        sched_tm = (getattr(goodwill_schedule, "target_mappings", None) or {}) if goodwill_schedule else {}
        fctr_overridden = False
        if sched_tm:
            if "goodwill" in sched_tm and sched_tm["goodwill"].user_overridden:
                gw_code = sched_tm["goodwill"].code
                gw_name = sched_tm["goodwill"].name
                gw_syn = bool(sched_tm["goodwill"].is_custom_new_line)
            if "capital_reserve" in sched_tm and sched_tm["capital_reserve"].user_overridden:
                cr_code = sched_tm["capital_reserve"].code
                cr_name = sched_tm["capital_reserve"].name
                cr_syn = bool(sched_tm["capital_reserve"].is_custom_new_line)
            if "retained_earnings" in sched_tm and sched_tm["retained_earnings"].user_overridden:
                re_default_code = sched_tm["retained_earnings"].code
                re_default_name = sched_tm["retained_earnings"].name
                re_syn = bool(sched_tm["retained_earnings"].is_custom_new_line)
            if "nci_equity" in sched_tm and sched_tm["nci_equity"].user_overridden:
                nci_code = sched_tm["nci_equity"].code
                nci_name = sched_tm["nci_equity"].name
                nci_syn = bool(sched_tm["nci_equity"].is_custom_new_line)
            if "fctr" in sched_tm and sched_tm["fctr"].user_overridden:
                fctr_code = sched_tm["fctr"].code
                fctr_name = sched_tm["fctr"].name
                fctr_syn = bool(sched_tm["fctr"].is_custom_new_line)
                fctr_overridden = True
            if "adjustment" in sched_tm and sched_tm["adjustment"].user_overridden:
                adj_default_code = sched_tm["adjustment"].code
                adj_default_name = sched_tm["adjustment"].name
                adj_syn = bool(sched_tm["adjustment"].is_custom_new_line)

        # Only pre-add non-synthetic COA accounts; synthetic / '+ Add New Line Item' rows are added conditionally when non-zero
        for c_code, c_name, c_syn, c_step in (
            (gw_code, gw_name, gw_syn, 5),
            (cr_code, cr_name, cr_syn, 5),
            (re_default_code, re_default_name, re_syn, 5),
            (nci_code, nci_name, nci_syn, 5),
            (fctr_code, fctr_name, fctr_syn, 3),
            (adj_default_code, adj_default_name, adj_syn, 5),
        ):
            if not c_syn:
                all_accounts.setdefault(c_code, c_name)
            else:
                synthetic_meta[c_code] = (c_name, c_step)
                custom_new_codes.add(c_code)

        # 3. Ensure translated TB accounts are registered & unify stale FCTR plugs onto resolved FCTR target
        fctr_plug_codes: set = set()
        non_fctr_tb_codes: set = set()
        stale_fctr_placeholders = {"O620102", "SYN_FCTR_01", "E219903"}

        def _eff_tr_code(r_obj: Any) -> Tuple[str, str]:
            rc = str(getattr(r_obj, "account_code", "") or "").strip()
            rd = str(getattr(r_obj, "account_description", "") or rc)
            if getattr(r_obj, "is_fctr_plug", False):
                if (not fctr_syn and rc in stale_fctr_placeholders) or fctr_overridden:
                    return fctr_code, fctr_name
            return rc, rd

        for tb in translated_tbs:
            for r in tb.rows:
                eff_c, eff_d = _eff_tr_code(r)
                if getattr(r, "is_fctr_plug", False):
                    fctr_plug_codes.add(eff_c)
                else:
                    non_fctr_tb_codes.add(eff_c)
                if eff_c not in all_accounts:
                    all_accounts[eff_c] = eff_d

        # 4. Compute elimination impacts and entity-specific allocations
        elim_map: Dict[str, float] = {}
        entity_elim_map: Dict[str, Dict[str, float]] = {}  # { acc_code: { entity_code: elim_amount } }

        if elimination_vouchers:
            for v in elimination_vouchers:
                # Debit account adjustment
                elim_map[v.debit_account] = elim_map.get(v.debit_account, 0.0) + v.eliminated_amount
                # Credit account adjustment
                elim_map[v.credit_account] = elim_map.get(v.credit_account, 0.0) - v.eliminated_amount

                # Entity-specific allocations
                if v.entity_allocations:
                    for ent, alloc in v.entity_allocations.items():
                        target_acc = v.debit_account if alloc > 0 else v.credit_account
                        if target_acc not in entity_elim_map:
                            entity_elim_map[target_acc] = {}
                        entity_elim_map[target_acc][ent] = round(
                            entity_elim_map[target_acc].get(ent, 0.0) + alloc, 2
                        )
                else:
                    if v.debit_account not in entity_elim_map:
                        entity_elim_map[v.debit_account] = {}
                    if v.credit_account not in entity_elim_map:
                        entity_elim_map[v.credit_account] = {}
                    entity_elim_map[v.debit_account][v.counterparty_code] = round(
                        entity_elim_map[v.debit_account].get(v.counterparty_code, 0.0) + v.eliminated_amount, 2
                    )
                    entity_elim_map[v.credit_account][v.entity_code] = round(
                        entity_elim_map[v.credit_account].get(v.entity_code, 0.0) - v.eliminated_amount, 2
                    )

        # 3. Ind AS 103 Acquisition Accounting (Goodwill, Capital Reserve, NCI, Pre-Acq Retained Earnings)
        acq_result = AcquisitionAccountingResult()
        adj_map: Dict[str, float] = {}
        entity_adj_map: Dict[str, Dict[str, float]] = {}
        step5_breakdown_map: Dict[str, List[Dict[str, Any]]] = {}
        step5_primary_codes: set = set()

        def _record_step5_adj(acc_code: str, ent: str, amt_val: float, component: str, role: str, desc_hint: Optional[str] = None) -> None:
            amt_r = round(float(amt_val or 0.0), 2)
            adj_map[acc_code] = round(adj_map.get(acc_code, 0.0) + amt_r, 2)
            if abs(amt_r) >= 0.005 or acc_code in all_accounts:
                ent_map = entity_adj_map.setdefault(acc_code, {})
                ent_map[ent] = round(ent_map.get(ent, 0.0) + amt_r, 2)
                step5_breakdown_map.setdefault(acc_code, []).append({
                    "entity_code": ent,
                    "role": role,
                    "component": component,
                    "amount": amt_r,
                })
                if acc_code not in all_accounts:
                    if acc_code in synthetic_meta:
                        all_accounts[acc_code] = synthetic_meta[acc_code][0]
                    elif desc_hint:
                        all_accounts[acc_code] = desc_hint

        def _resolve_target_code(sched_code: Optional[str], resolved_code: str, stale_placeholders: Tuple[str, ...]) -> str:
            sc_c = (sched_code or "").strip()
            if not sc_c:
                return resolved_code
            if coa and getattr(coa, "items", None) and sc_c in stale_placeholders and not coa.get_item(sc_c):
                return resolved_code
            return sc_c

        if goodwill_schedule:
            acq_result.goodwill_total = goodwill_schedule.total_goodwill
            acq_result.capital_reserve_total = goodwill_schedule.total_capital_reserve
            gw_parent_code = getattr(goodwill_schedule, "parent_entity_code", None) or parent_code or (entity_codes[0] if entity_codes else "Parent")
            gw_target_code = _resolve_target_code(getattr(goodwill_schedule, "goodwill_l0_code", None), gw_code, ("A110301", "SYN_GW_01"))
            cr_target_code = _resolve_target_code(getattr(goodwill_schedule, "capital_reserve_l0_code", None), cr_code, ("E210103", "SYN_CR_01"))
            nci_target_code = _resolve_target_code(getattr(goodwill_schedule, "nci_equity_l0_code", None), nci_code, ("E210301", "SYN_NCI_01"))
            sched_re_default = _resolve_target_code(getattr(goodwill_schedule, "retained_earnings_l0_code", None), re_default_code, ("E210102", "SYN_RE_01"))
            sched_adj_default = _resolve_target_code(getattr(goodwill_schedule, "adjustment_l0_code", None), adj_default_code, ("A119902", "A110999", "SYN_ADJ_01"))
            step5_primary_codes.update({gw_target_code, cr_target_code, nci_target_code})

            # Sync resolved targets back onto schedule when schedule held stale non-COA placeholders (unless user overrode)
            if coa and getattr(coa, "items", None) and t_bundle is not None:
                if not (sched_tm.get("goodwill") and sched_tm["goodwill"].user_overridden):
                    goodwill_schedule.goodwill_l0_code = gw_target_code
                    goodwill_schedule.goodwill_l0_name = gw_name if gw_target_code == gw_code else getattr(goodwill_schedule, "goodwill_l0_name", gw_name)
                    goodwill_schedule.goodwill_l0_is_synthetic = gw_syn if gw_target_code == gw_code else False
                if not (sched_tm.get("capital_reserve") and sched_tm["capital_reserve"].user_overridden):
                    goodwill_schedule.capital_reserve_l0_code = cr_target_code
                    goodwill_schedule.capital_reserve_l0_name = cr_name if cr_target_code == cr_code else getattr(goodwill_schedule, "capital_reserve_l0_name", cr_name)
                    goodwill_schedule.capital_reserve_l0_is_synthetic = cr_syn if cr_target_code == cr_code else False
                if not (sched_tm.get("nci_equity") and sched_tm["nci_equity"].user_overridden):
                    goodwill_schedule.nci_equity_l0_code = nci_target_code
                    goodwill_schedule.nci_equity_l0_name = nci_name if nci_target_code == nci_code else getattr(goodwill_schedule, "nci_equity_l0_name", nci_name)
                    goodwill_schedule.nci_equity_l0_is_synthetic = nci_syn if nci_target_code == nci_code else False
                if not (sched_tm.get("retained_earnings") and sched_tm["retained_earnings"].user_overridden):
                    goodwill_schedule.retained_earnings_l0_code = sched_re_default
                    goodwill_schedule.retained_earnings_l0_name = re_default_name if sched_re_default == re_default_code else getattr(goodwill_schedule, "retained_earnings_l0_name", re_default_name)
                    goodwill_schedule.retained_earnings_l0_is_synthetic = re_syn if sched_re_default == re_default_code else False
                if not (sched_tm.get("adjustment") and sched_tm["adjustment"].user_overridden):
                    goodwill_schedule.adjustment_l0_code = sched_adj_default
                    goodwill_schedule.adjustment_l0_name = adj_default_name if sched_adj_default == adj_default_code else getattr(goodwill_schedule, "adjustment_l0_name", adj_default_name)
                    goodwill_schedule.adjustment_l0_is_synthetic = adj_syn if sched_adj_default == adj_default_code else False

            for ent_code, d in goodwill_schedule.data_by_entity.items():
                if not d.is_parent:
                    acq_result.details_by_sub[ent_code] = {
                        "share_capital": d.share_capital_amount,
                        "net_assets": d.net_assets_at_acquisition,
                        "investment": d.investment_amount,
                        "goodwill": d.goodwill_amount,
                        "capital_reserve": d.capital_reserve_amount
                    }

                    # Double-entry Acquisition Accounting Eliminations under Ind AS 103:
                    # 1. Eliminate Subsidiary Share Capital (Debit adjustment to eliminate standalone credit equity)
                    sc_code = d.share_capital_l0_code or "E210101"
                    if abs(d.share_capital_amount) >= 0.005 or sc_code in all_accounts:
                        _record_step5_adj(sc_code, ent_code, d.share_capital_amount, f"Eliminate {ent_code} Share Capital", "Subsidiary")

                    # 2. Eliminate Subsidiary Pre-Acquisition Retained Earnings if specified
                    re_amt = float(getattr(d, "retained_earnings_amount", 0.0) or 0.0)
                    if abs(re_amt) >= 0.005:
                        re_code = _resolve_target_code(getattr(d, "retained_earnings_l0_code", None), sched_re_default, ("E210102", "SYN_RE_01"))
                        if re_code == sched_re_default and getattr(d, "retained_earnings_l0_code", None) != sched_re_default:
                            d.retained_earnings_l0_code = sched_re_default
                            d.retained_earnings_l0_name = getattr(goodwill_schedule, "retained_earnings_l0_name", re_default_name)
                        if re_code == re_default_code and re_syn:
                            synthetic_meta.setdefault(re_code, (re_default_name, 5))
                            step5_primary_codes.add(re_code)
                        _record_step5_adj(
                            re_code,
                            ent_code,
                            re_amt,
                            f"Eliminate {ent_code} Pre-Acq Retained Earnings",
                            "Subsidiary",
                            desc_hint=re_default_name,
                        )

                    # 3. Eliminate Parent Investment in Subsidiary (Credit adjustment to eliminate standalone debit asset)
                    inv_code = d.investment_account_code or "A110502"
                    if abs(d.investment_amount) >= 0.005 or inv_code in all_accounts:
                        _record_step5_adj(inv_code, gw_parent_code, -d.investment_amount, f"Eliminate Parent Investment in {ent_code}", "Parent")

                    # 3b. Dynamic Fair Value / PPA Adjustments (Debit uplift to Net Assets balances Goodwill/CapReserve/NCI delta)
                    for adj_item in (getattr(goodwill_schedule, "adjustments", None) or []):
                        adj_ent_val = float((getattr(adj_item, "amounts_by_entity", None) or {}).get(ent_code, 0.0) or 0.0)
                        if abs(adj_ent_val) >= 0.005:
                            adj_code_item = _resolve_target_code(getattr(adj_item, "target_l0_code", None), sched_adj_default, ("A119902", "A110999", "SYN_ADJ_01"))
                            if adj_code_item == adj_default_code and adj_syn:
                                synthetic_meta.setdefault(adj_code_item, (adj_default_name, 5))
                                step5_primary_codes.add(adj_code_item)
                            adj_label = getattr(adj_item, "name", None) or adj_default_name
                            _record_step5_adj(
                                adj_code_item,
                                ent_code,
                                adj_ent_val,
                                f"{adj_label} ({ent_code})",
                                "Subsidiary",
                                desc_hint=adj_default_name,
                            )

                    # 4. Recognize Goodwill (Debit asset) or Capital Reserve (Credit equity)
                    if d.goodwill_amount > 0:
                        _record_step5_adj(gw_target_code, ent_code, d.goodwill_amount, f"Goodwill on Acquisition of {ent_code}", "Subsidiary", desc_hint=gw_name)
                    if d.capital_reserve_amount > 0:
                        _record_step5_adj(cr_target_code, ent_code, -d.capital_reserve_amount, f"Capital Reserve on Acquisition of {ent_code}", "Subsidiary", desc_hint=cr_name)

                    # 5. Recognize NCI Share of Pre-Acquisition Net Assets (Credit equity) if partially owned
                    nci_eq = round(getattr(d, "nci_equity_amount", 0.0) or 0.0, 2)
                    if abs(nci_eq) >= 0.005:
                        _record_step5_adj(nci_target_code, ent_code, -nci_eq, f"NCI Share of Pre-Acq Net Assets ({ent_code})", "Subsidiary", desc_hint=nci_name)
        elif entity_hierarchy:
            for ent_code in entity_codes:
                legal_ent = entity_hierarchy.get_entity(ent_code)
                if legal_ent and not legal_ent.is_parent:
                    holding = legal_ent.holding_percentage
                    nci_pct = legal_ent.nci_percentage
                    
                    # Calculate sub equity (Share Capital + Retained Earnings)
                    sub_tb = next((t for t in translated_tbs if t.entity_code == ent_code), None)
                    if sub_tb:
                        sub_equity = sum(
                            abs(r.translated_amount) for r in sub_tb.rows
                            if coa.get_item(r.account_code) and coa.get_item(r.account_code).account_type == AccountClassification.EQUITY
                        )
                        nci_val = round(sub_equity * nci_pct, 2)
                        acq_result.nci_equity_total += nci_val
                        acq_result.details_by_sub[ent_code] = {
                            "holding_percentage": holding,
                            "nci_percentage": nci_pct,
                            "sub_equity": sub_equity,
                            "nci_equity": nci_val
                        }

        # Ensure all non-zero adjustment accounts are registered in all_accounts
        for adj_code, adj_val in adj_map.items():
            if adj_code not in all_accounts:
                if abs(adj_val) < 0.005 and adj_code in synthetic_meta:
                    continue
                item = coa.get_item(adj_code) if coa else None
                if item:
                    all_accounts[adj_code] = item.level_0_account or item.account_name
                elif adj_code in synthetic_meta:
                    all_accounts[adj_code] = synthetic_meta[adj_code][0]
                else:
                    all_accounts[adj_code] = f"{adj_code} (Dynamically Configured — Step 5)"

        # If a translated TB used a dynamically configured FCTR code, label it cleanly
        for fc in fctr_plug_codes:
            if fc in synthetic_meta and fc in all_accounts:
                all_accounts[fc] = synthetic_meta[fc][0]

        # 4. Build Consolidated Rows in sorted Group COA order (appending newly added custom lines at the bottom)
        def _coa_sort_key(c: str) -> Tuple[int, str, str]:
            if c in custom_new_codes:
                return (1, "ZZ", c)
            it = coa.get_item(c) if coa else None
            return (0, it.fs_statement if it else "ZZ", c)

        sorted_codes = sorted(all_accounts.keys(), key=_coa_sort_key)

        # Pre-aggregate translated amounts once in O(sum(R_tb)) instead of O(C * sum(R_tb))
        ent_code_sums: Dict[str, Dict[str, float]] = {}
        for tb in translated_tbs:
            ec = tb.entity_code
            sums = ent_code_sums.setdefault(ec, {})
            for r in tb.rows:
                eff_c, _ = _eff_tr_code(r)
                sums[eff_c] = sums.get(eff_c, 0.0) + r.translated_amount

        rows: List[ConsolidatedTBRow] = []

        for code in sorted_codes:
            desc = all_accounts[code]
            ent_bals: Dict[str, float] = {
                tb.entity_code: round(ent_code_sums.get(tb.entity_code, {}).get(code, 0.0), 2)
                for tb in translated_tbs
            }

            tot_ent = round(sum(ent_bals.values()), 2)
            elim = round(elim_map.get(code, 0.0), 2)
            adj = round(adj_map.get(code, 0.0), 2)
            conso_tot = round(tot_ent + elim + adj, 2)

            # Build individual entity elimination allocations & Step 5 entity adjustments
            ent_elims = {ent: entity_elim_map.get(code, {}).get(ent, 0.0) for ent in entity_codes}
            ent_adjs = {ent: round(entity_adj_map.get(code, {}).get(ent, 0.0), 2) for ent in entity_codes}
            s5_items = list(step5_breakdown_map.get(code, []))
            is_dyn = (code in custom_new_codes) or ((code in synthetic_meta) and not (coa and coa.get_item(code)))

            prov_type = "TRIAL_BALANCE"
            src_step: Optional[int] = None
            if code in step5_primary_codes or (s5_items and abs(tot_ent) < 0.005):
                src_step = 5
                prov_type = "STEP5_DYNAMIC" if is_dyn else "STEP5_GOODWILL"
            elif code in fctr_plug_codes and code not in non_fctr_tb_codes:
                src_step = 3
                prov_type = "STEP3_FCTR_DYNAMIC" if is_dyn else "STEP3_FCTR"
            elif s5_items:
                src_step = 5
                prov_type = "STEP5_GOODWILL"
            elif code in fctr_plug_codes:
                src_step = 3
                prov_type = "STEP3_FCTR"

            rows.append(ConsolidatedTBRow(
                account_code=code,
                account_description=desc,
                entity_balances=ent_bals,
                entity_eliminations=ent_elims,
                entity_adjustments=ent_adjs,
                total_entities=tot_ent,
                eliminations=elim,
                adjustments=adj,
                consolidated_total=conso_tot,
                provenance_type=prov_type,
                source_step=src_step,
                is_dynamically_configured=is_dyn,
                step5_breakdown=s5_items,
            ))

        return ConsolidatedTrialBalance(
            period=period,
            currency=currency,
            entity_codes=entity_codes,
            parent_entity_code=parent_code,
            subsidiary_codes=subsidiary_codes,
            rows=rows,
            acquisition_accounting=acq_result
        )

ConsolidationAggregator = TBAggregator
