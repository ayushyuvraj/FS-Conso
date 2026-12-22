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
    total_entities: float = 0.0
    eliminations: float = 0.0
    adjustments: float = 0.0
    consolidated_total: float = 0.0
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

        # 2. Also ensure any accounts appearing in translated TBs are preserved
        for tb in translated_tbs:
            for r in tb.rows:
                if r.account_code not in all_accounts:
                    all_accounts[r.account_code] = r.account_description

        # 3. Ensure Goodwill, Capital Reserve, NCI, and FCTR standard accounts exist in map
        from fs_conso.core.coa_resolver import COATargetResolver
        gw_code = "A110301"
        gw_name = "Goodwill on Consolidation"
        cr_code = "E210103"
        cr_name = "Capital Reserve on Consolidation"
        nci_code = "E210301"
        nci_name = "Non-Controlling Interests (NCI)"
        if coa:
            t_bundle = COATargetResolver.resolve_consolidation_targets(coa, use_ai=True)
            gw_code, gw_name = t_bundle.goodwill.code, t_bundle.goodwill.name
            cr_code, cr_name = t_bundle.capital_reserve.code, t_bundle.capital_reserve.name
            nci_code, nci_name = t_bundle.nci_equity.code, t_bundle.nci_equity.name
            all_accounts.setdefault(gw_code, gw_name)
            all_accounts.setdefault(cr_code, cr_name)
            all_accounts.setdefault(nci_code, nci_name)
            all_accounts.setdefault(t_bundle.fctr.code, t_bundle.fctr.name)
        else:
            if gw_code not in all_accounts:
                all_accounts[gw_code] = gw_name
            if cr_code not in all_accounts:
                all_accounts[cr_code] = cr_name
            if nci_code not in all_accounts:
                all_accounts[nci_code] = nci_name
            if "O620102" not in all_accounts:
                all_accounts["O620102"] = "Foreign Currency Translation Differences (FCTR)"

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

        # 3. Ind AS 103 Acquisition Accounting (Goodwill, Capital Reserve, NCI)
        acq_result = AcquisitionAccountingResult()
        adj_map: Dict[str, float] = {}

        if goodwill_schedule:
            acq_result.goodwill_total = goodwill_schedule.total_goodwill
            acq_result.capital_reserve_total = goodwill_schedule.total_capital_reserve
            for ent_code, d in goodwill_schedule.data_by_entity.items():
                if not d.is_parent:
                    acq_result.details_by_sub[ent_code] = {
                        "share_capital": d.share_capital_amount,
                        "net_assets": d.net_assets_at_acquisition,
                        "investment": d.investment_amount,
                        "goodwill": d.goodwill_amount,
                        "capital_reserve": d.capital_reserve_amount
                    }
                    gw_target_code = getattr(goodwill_schedule, "goodwill_l0_code", None) or gw_code
                    cr_target_code = getattr(goodwill_schedule, "capital_reserve_l0_code", None) or cr_code
                    nci_target_code = getattr(goodwill_schedule, "nci_equity_l0_code", None) or nci_code
                    all_accounts.setdefault(gw_target_code, getattr(goodwill_schedule, "goodwill_l0_name", gw_name))
                    all_accounts.setdefault(cr_target_code, getattr(goodwill_schedule, "capital_reserve_l0_name", cr_name))
                    all_accounts.setdefault(nci_target_code, getattr(goodwill_schedule, "nci_equity_l0_name", nci_name))

                    # Double-entry Acquisition Accounting Eliminations under Ind AS 103:
                    # 1. Eliminate Subsidiary Share Capital (Debit adjustment to eliminate standalone credit equity)
                    sc_code = d.share_capital_l0_code or "E210101"
                    adj_map[sc_code] = round(adj_map.get(sc_code, 0.0) + d.share_capital_amount, 2)

                    # 2. Eliminate Subsidiary Pre-Acquisition Retained Earnings if specified
                    if getattr(d, "retained_earnings_amount", 0.0):
                        re_code = getattr(d, "retained_earnings_l0_code", None) or "E210102"
                        adj_map[re_code] = round(adj_map.get(re_code, 0.0) + d.retained_earnings_amount, 2)

                    # 3. Eliminate Parent Investment in Subsidiary (Credit adjustment to eliminate standalone debit asset)
                    inv_code = d.investment_account_code or "A110502"
                    adj_map[inv_code] = round(adj_map.get(inv_code, 0.0) - d.investment_amount, 2)

                    # 4. Recognize Goodwill (Debit asset) or Capital Reserve (Credit equity)
                    if d.goodwill_amount > 0:
                        adj_map[gw_target_code] = round(adj_map.get(gw_target_code, 0.0) + d.goodwill_amount, 2)
                    if d.capital_reserve_amount > 0:
                        adj_map[cr_target_code] = round(adj_map.get(cr_target_code, 0.0) - d.capital_reserve_amount, 2)

                    # 5. Recognize NCI Share of Pre-Acquisition Net Assets (Credit equity) if partially owned
                    nci_eq = round(getattr(d, "nci_equity_amount", 0.0) or 0.0, 2)
                    if abs(nci_eq) >= 0.005:
                        adj_map[nci_target_code] = round(adj_map.get(nci_target_code, 0.0) - nci_eq, 2)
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

        # Ensure all adjustment accounts are registered in all_accounts
        for adj_code in adj_map:
            if adj_code not in all_accounts:
                item = coa.get_item(adj_code) if coa else None
                all_accounts[adj_code] = (item.level_0_account or item.account_name) if item else adj_code

        # 4. Build Consolidated Rows in sorted Group COA order
        def _coa_sort_key(c: str) -> Tuple[str, str]:
            it = coa.get_item(c) if coa else None
            return (it.fs_statement if it else "ZZ", c)

        sorted_codes = sorted(all_accounts.keys(), key=_coa_sort_key)

        # Pre-aggregate translated amounts once in O(sum(R_tb)) instead of O(C * sum(R_tb))
        ent_code_sums: Dict[str, Dict[str, float]] = {}
        for tb in translated_tbs:
            ec = tb.entity_code
            sums = ent_code_sums.setdefault(ec, {})
            for r in tb.rows:
                sums[r.account_code] = sums.get(r.account_code, 0.0) + r.translated_amount

        rows: List[ConsolidatedTBRow] = []

        for code in sorted_codes:
            desc = all_accounts[code]
            ent_bals: Dict[str, float] = {
                tb.entity_code: round(ent_code_sums.get(tb.entity_code, {}).get(code, 0.0), 2)
                for tb in translated_tbs
            }

            tot_ent = round(sum(ent_bals.values()), 2)
            elim = round(elim_map.get(code, 0.0), 2)
            adj = adj_map.get(code, 0.0)
            conso_tot = round(tot_ent + elim + adj, 2)

            # Build individual entity elimination allocations for this account
            ent_elims = {ent: entity_elim_map.get(code, {}).get(ent, 0.0) for ent in entity_codes}

            rows.append(ConsolidatedTBRow(
                account_code=code,
                account_description=desc,
                entity_balances=ent_bals,
                entity_eliminations=ent_elims,
                total_entities=tot_ent,
                eliminations=elim,
                adjustments=adj,
                consolidated_total=conso_tot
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
