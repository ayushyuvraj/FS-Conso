"""Tests for Cross-Run Mapping Persistence & Deterministic Caching in Steps 2 and 5."""

import json
from typing import Any
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.company_manager import company_manager
from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.mapper import COAMappingEngine, MappingDecision
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.company import CompanyProfile
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.models.trial_balance import (
    RawTBRow,
    RawTrialBalance,
)
from fs_conso.web.app import app, session


class CountingGeminiClient:
    """Mock Gemini client that counts generate_content calls and returns deterministic JSON."""

    def __init__(self, response_text: str):
        self.calls = 0
        self.response_text = response_text
        self.models = self

    def generate_content(self, model: str, contents: str, config: Any = None):
        self.calls += 1

        class _Resp:
            def __init__(self, txt: str):
                self.text = txt
                self.usage_metadata = None

        return _Resp(self.response_text)


@pytest.fixture(autouse=True)
def restore_session_after_test():
    """Restores global FastAPI session attributes after each test."""
    prev_cid = session.active_company_id
    prev_rid = session.active_run_id
    prev_rname = session.active_run_name
    prev_state = session.state
    yield
    session.active_company_id = prev_cid
    session.active_run_id = prev_rid
    session.active_run_name = prev_rname
    session.state = prev_state


@pytest.fixture
def isolated_coa() -> ChartOfAccounts:
    coa = ChartOfAccounts()
    coa.add_item(COAItem(
        account_code="A120402",
        account_name="Bank Balances - Current Accounts",
        level_0_account="Bank Balances - Current Accounts",
        account_type=AccountClassification.ASSET,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="A120403",
        account_name="Bank Deposits",
        level_0_account="Bank Deposits",
        account_type=AccountClassification.ASSET,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="A110501",
        account_name="Investments in Subsidiaries",
        level_0_account="Investments in Subsidiaries",
        account_type=AccountClassification.ASSET,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="A110301",
        account_name="Goodwill on Consolidation",
        level_0_account="Goodwill on Consolidation",
        account_type=AccountClassification.ASSET,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="E210101",
        account_name="Equity Share Capital",
        level_0_account="Equity Share Capital",
        account_type=AccountClassification.EQUITY,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="E210102",
        account_name="Retained Earnings",
        level_0_account="Retained Earnings",
        account_type=AccountClassification.EQUITY,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="E210103",
        account_name="Capital Reserve",
        level_0_account="Capital Reserve",
        account_type=AccountClassification.EQUITY,
        fs_statement="BS",
    ))
    coa.add_item(COAItem(
        account_code="L310201",
        account_name="Lease Liabilities",
        level_0_account="Lease Liabilities",
        account_type=AccountClassification.LIABILITY,
        fs_statement="BS",
    ))
    return coa


@pytest.fixture
def persisted_company(isolated_coa: ChartOfAccounts) -> CompanyProfile:
    cid = "persist-test-co"
    hierarchy = EntityHierarchy(parent_code="PAR", reporting_currency="INR")
    hierarchy.add_entity(LegalEntity(
        entity_code="PAR",
        entity_name="Parent Corp",
        input_currency="INR",
        holding_percentage=1.0,
        consolidation_method="Parent",
    ))
    hierarchy.add_entity(LegalEntity(
        entity_code="SUB1",
        entity_name="Alpha Sub Ltd",
        input_currency="INR",
        parent_entity_code="PAR",
        immediate_parent="PAR",
        ultimate_parent="PAR",
        holding_percentage=1.0,
        consolidation_method="Full Consolidation",
    ))
    prof = CompanyProfile(
        company_id=cid,
        company_code="PAR",
        company_name="Persist Test Group",
        reporting_currency="INR",
        current_period="31-Mar-2025",
        number_of_subsidiaries=1,
        group_coa=isolated_coa,
        entity_hierarchy=hierarchy,
    )
    company_manager.save_company(prof)
    company_manager.save_step2_ai_cache(cid, {})
    return prof


def test_step2_user_approval_persists_across_runs_at_100_percent(persisted_company: CompanyProfile):
    """Approved mappings persist across runs at 100% confidence with from_prior_run=True."""
    client = TestClient(app)
    cid = persisted_company.company_id
    res_sw = client.post("/api/companies/switch", json={"company_id": cid})
    assert res_sw.status_code == 200

    # Run 1: create run and seed an ambiguous decision needing review
    r1 = client.post("/api/runs/create", json={"company_id": cid, "run_date": "31-Mar-2025", "run_name": "Run 1"})
    assert r1.status_code == 200

    session.state.raw_tbs = [
        RawTrialBalance(
            entity_code="SUB1",
            period="31-Mar-2025",
            currency="INR",
            rows=[RawTBRow(account_code="1002", account_description="HDFC Bank Current Account", amount=5000.0)],
        )
    ]
    session.state.mapping_decisions = [
        MappingDecision(
            local_code="1002",
            local_description="HDFC Bank Current Account",
            group_code="A120403",
            group_description="Bank Deposits",
            method="GEMINI_AI",
            provenance_origin="GEMINI_AI",
            confidence=0.80,
            needs_review=True,
            entity_code="SUB1",
            currency="INR",
            amount=5000.0,
            level_0_code="A120403",
            level_0_name="Bank Deposits",
            is_ambiguous=True,
        )
    ]
    session.state.hitl_pending_reviews = [{"entity_code": "SUB1", "local_code": "1002"}]

    # User selects A120402 via HITL resolve
    res_hitl = client.post("/api/hitl/resolve", json={
        "entity_code": "SUB1",
        "local_code": "1002",
        "group_code": "A120402",
        "reasoning": "Auditor chose Current Account",
    })
    assert res_hitl.status_code == 200

    # Run 2: brand new run & fresh COAMappingEngine (with cleared in-memory cache)
    r2 = client.post("/api/runs/create", json={"company_id": cid, "run_date": "30-Jun-2025", "run_name": "Run 2"})
    assert r2.status_code == 200

    COAMappingEngine.clear_cache()
    reloaded_prof = company_manager.get_company(cid)
    assert reloaded_prof is not None

    engine = COAMappingEngine(
        reloaded_prof.group_coa,
        reloaded_prof.get_mappings_dict(),
        company_id=cid,
        historical_entries=reloaded_prof.historical_mappings,
        persistent_ai_cache=company_manager.load_step2_ai_cache(cid),
    )
    tb_run2 = RawTrialBalance(
        entity_code="SUB1",
        period="30-Jun-2025",
        currency="INR",
        rows=[RawTBRow(account_code="1002", account_description="HDFC Bank Current Account", amount=7500.0)],
    )
    _, decisions = engine.standardize_trial_balance(tb_run2, use_ai=False)
    assert len(decisions) == 1
    d = decisions[0]
    assert d.group_code == "A120402"
    assert d.confidence == 1.0
    assert d.needs_review is False
    assert d.from_prior_run is True
    assert d.method == "USER_APPROVED_RULE"
    assert "Previous run input provided by user" in (d.reasoning or "")


def test_step2_reused_code_with_different_description_does_not_mismap(persisted_company: CompanyProfile):
    """A repurposed GL code with a different description must NOT auto-apply the old mapping."""
    persisted_company.add_mapping(
        "SUB1", "1002", "A120402",
        local_description="HDFC Bank Current Account",
        provenance_origin="GEMINI_AI",
    )
    engine = COAMappingEngine(
        persisted_company.group_coa,
        company_id=persisted_company.company_id,
        historical_entries=persisted_company.historical_mappings,
    )
    COAMappingEngine.clear_cache()
    tb = RawTrialBalance(
        entity_code="SUB1",
        period="30-Jun-2025",
        currency="INR",
        rows=[RawTBRow(account_code="1002", account_description="Office Lease Liability - Current", amount=-2000.0)],
    )
    _, decisions = engine.standardize_trial_balance(tb, use_ai=False)
    d = decisions[0]
    assert d.group_code == "999999"
    assert d.needs_review is True
    assert d.from_prior_run is False


def test_step2_changed_code_with_matching_description_auto_applies(persisted_company: CompanyProfile):
    """If local GL code changed but normalized description matches prior user input, auto-apply at 100%."""
    persisted_company.add_mapping(
        "SUB1", "1002", "A120402",
        local_description="HDFC Bank & Current Account",
        provenance_origin="GEMINI_AI",
    )
    engine = COAMappingEngine(
        persisted_company.group_coa,
        company_id=persisted_company.company_id,
        historical_entries=persisted_company.historical_mappings,
    )
    COAMappingEngine.clear_cache()
    tb = RawTrialBalance(
        entity_code="SUB1",
        period="30-Jun-2025",
        currency="INR",
        rows=[RawTBRow(account_code="991002", account_description="  hdfc bank and current account ", amount=4000.0)],
    )
    _, decisions = engine.standardize_trial_balance(tb, use_ai=False)
    d = decisions[0]
    assert d.group_code == "A120402"
    assert d.confidence == 1.0
    assert d.needs_review is False
    assert d.from_prior_run is True


def test_step2_ai_contenders_cached_by_coa_signature_preventing_drift(isolated_coa: ChartOfAccounts):
    """Unapproved AI contenders stay identical across runs without re-calling Gemini unless COA changes."""
    cid = "ai-cache-test"
    company_manager.save_company(CompanyProfile(
        company_id=cid,
        company_code="AIC",
        company_name="AI Cache Test",
        group_coa=isolated_coa,
        entity_hierarchy=EntityHierarchy(parent_code="AIC", reporting_currency="INR"),
    ))
    mock_json = json.dumps([{
        "item_id": "U1",
        "local_code": "5001",
        "top_matches": [
            {"group_account_code": "A120402", "confidence": 0.87, "reasoning": "Primary bank match"},
            {"group_account_code": "A120403", "confidence": 0.84, "reasoning": "Secondary deposit match"},
        ],
    }])
    mock_client = CountingGeminiClient(mock_json)
    tb = RawTrialBalance(
        entity_code="AIC",
        period="31-Mar-2025",
        currency="INR",
        rows=[RawTBRow(account_code="5001", account_description="Escrow Operating Bank Account", amount=1200.0)],
    )

    COAMappingEngine.clear_cache()
    ai_cache = {}
    eng1 = COAMappingEngine(isolated_coa, company_id=cid, persistent_ai_cache=ai_cache)
    _, dec1 = eng1.standardize_trial_balance(tb, use_ai=True, gemini_client=mock_client)
    assert mock_client.calls == 1
    assert eng1.ai_cache_dirty is True
    company_manager.save_step2_ai_cache(cid, eng1.persistent_ai_cache)

    # Clear volatile memory and run again on same COA + TB -> 0 new Gemini calls, identical contenders
    COAMappingEngine.clear_cache()
    loaded_cache = company_manager.load_step2_ai_cache(cid)
    eng2 = COAMappingEngine(isolated_coa, company_id=cid, persistent_ai_cache=loaded_cache)
    _, dec2 = eng2.standardize_trial_balance(tb, use_ai=True, gemini_client=mock_client)
    assert mock_client.calls == 1
    assert [c["group_account_code"] for c in dec2[0].candidates] == [c["group_account_code"] for c in dec1[0].candidates]
    assert dec2[0].group_code == dec1[0].group_code
    assert dec2[0].confidence == dec1[0].confidence

    # Modify Group COA -> signature changes -> cache invalidates -> Gemini called once more
    isolated_coa.add_item(COAItem(
        account_code="A120499",
        account_name="Restricted Escrow Balances",
        level_0_account="Restricted Escrow Balances",
        account_type=AccountClassification.ASSET,
        fs_statement="BS",
    ))
    COAMappingEngine.clear_cache()
    eng3 = COAMappingEngine(isolated_coa, company_id=cid, persistent_ai_cache=loaded_cache)
    eng3.standardize_trial_balance(tb, use_ai=True, gemini_client=mock_client)
    assert mock_client.calls == 2


def test_step5_dropdowns_and_targets_persist_across_runs_without_copying_numbers(persisted_company: CompanyProfile):
    """Step 5 dropdowns & Consolidated TB Targets persist across runs; TB balances recompute; manual adjustments reset to 0."""
    client = TestClient(app)
    cid = persisted_company.company_id
    client.post("/api/companies/switch", json={"company_id": cid})
    client.post("/api/runs/create", json={"company_id": cid, "run_date": "31-Mar-2025", "run_name": "GW Run 1"})

    def _build_state(sc_par: float, sc_sub: float, inv_sub: float, inv_local_code: str, inv_desc: str) -> ConsolidationState:
        return ConsolidationState(
            company_id=cid,
            period="31-Mar-2025",
            coa_snapshot=persisted_company.group_coa,
            completed_steps=[1, 2, 3, 4],
            mapping_decisions=[
                MappingDecision(entity_code="PAR", local_code="3001", local_description="Equity Capital", group_code="E210101", group_description="Equity Share Capital", level_0_code="E210101", level_0_name="Equity Share Capital", method="USER_APPROVED_RULE", amount=-sc_par),
                MappingDecision(entity_code="SUB1", local_code="3001", local_description="Share Capital", group_code="E210101", group_description="Equity Share Capital", level_0_code="E210101", level_0_name="Equity Share Capital", method="USER_APPROVED_RULE", amount=-sc_sub),
            ],
            translated_tbs=[
                TranslatedTrialBalance(
                    entity_code="PAR",
                    period="31-Mar-2025",
                    source_currency="INR",
                    reporting_currency="INR",
                    rows=[
                        TranslatedRow(account_code="E210101", account_description="Equity Share Capital", category="Equity", local_account_code="3001", local_description="Equity Capital", source_currency="INR", source_amount=-sc_par, translated_amount=-sc_par, rate_applied=1.0, rate_type="Historical"),
                        TranslatedRow(account_code="A110501", account_description="Investments in Subsidiaries", category="Asset", local_account_code=inv_local_code, local_description=inv_desc, source_currency="INR", source_amount=inv_sub, translated_amount=inv_sub, rate_applied=1.0, rate_type="Historical"),
                    ],
                ),
                TranslatedTrialBalance(
                    entity_code="SUB1",
                    period="31-Mar-2025",
                    source_currency="INR",
                    reporting_currency="INR",
                    rows=[
                        TranslatedRow(account_code="E210101", account_description="Equity Share Capital", category="Equity", local_account_code="3001", local_description="Share Capital", source_currency="INR", source_amount=-sc_sub, translated_amount=-sc_sub, rate_applied=1.0, rate_type="Historical"),
                    ],
                ),
            ],
        )

    session.state = _build_state(sc_par=100000.0, sc_sub=50000.0, inv_sub=70000.0, inv_local_code="INV_A", inv_desc="Holding in Alpha Subsidiary")
    res_get = client.get("/api/pipeline/goodwill")
    assert res_get.status_code == 200

    # User selects dropdowns, enters a manual adjustment, and adds a custom Consolidated TB Target description
    res_upd = client.post("/api/pipeline/goodwill/update", json={
        "share_capital_l0_codes": {"PAR": "E210101", "SUB1": "E210101"},
        "retained_earnings_l0_codes": {"PAR": "E210102", "SUB1": "E210102"},
        "retained_earnings": {"PAR": 0.0, "SUB1": 5000.0},
        "investments": {"SUB1": 70000.0},
        "investment_accounts": {"SUB1": "A110501"},
        "investment_local_codes": {"SUB1": "INV_A"},
        "investment_account_names": {"SUB1": "Holding in Alpha Subsidiary"},
        "investment_local_descriptions": {"SUB1": "Holding in Alpha Subsidiary"},
        "adjustments": [{"id": "adj-1", "name": "Fair Value & PPA Adjustments", "amounts_by_entity": {"PAR": 0.0, "SUB1": 12000.0}, "remarks": "Run 1 PPA"}],
    })
    assert res_upd.status_code == 200

    res_tm = client.post("/api/pipeline/targets/update", json={
        "concept": "adjustment",
        "mode": "ADD_NEW",
        "description": "Custom Acquisition PPA Line",
        "approved": True,
        "refresh_step6": False,
    })
    assert res_tm.status_code == 200

    # Create Run 2 with NEW balances AND a changed local GL code for the exact same Investment description
    r2 = client.post("/api/runs/create", json={"company_id": cid, "run_date": "31-Mar-2026", "run_name": "GW Run 2"})
    assert r2.status_code == 200
    state_r2 = _build_state(sc_par=120000.0, sc_sub=60000.0, inv_sub=85000.0, inv_local_code="INV_NEW_99", inv_desc="Holding in Alpha Subsidiary")
    prof_reloaded = company_manager.get_company(cid)

    sched_r2 = GoodwillEngine.initialize_schedule(cid, "31-Mar-2026", state_r2, company_profile=prof_reloaded)
    assert sched_r2.is_completed is False  # Still pauses once at Step 5 for auditor review/number entry
    assert sched_r2.target_mappings["adjustment"].is_custom_new_line is True
    assert sched_r2.target_mappings["adjustment"].name == "Custom Acquisition PPA Line"
    assert sched_r2.target_mappings["adjustment"].approved is True
    assert sched_r2.target_mappings["adjustment"].from_prior_run is True

    sub_r2 = sched_r2.data_by_entity["SUB1"]
    assert sub_r2.share_capital_l0_code == "E210101"
    assert sub_r2.share_capital_amount == 60000.0  # Re-computed from Run 2 TB
    assert sub_r2.share_capital_from_prior_run is True

    assert sub_r2.retained_earnings_l0_code == "E210102"
    assert sub_r2.retained_earnings_from_prior_run is True

    # Investment matched by normalized description despite local GL code changing INV_A -> INV_NEW_99
    assert sub_r2.investment_account_code == "A110501"
    assert sub_r2.investment_local_code == "INV_NEW_99"
    assert sub_r2.investment_amount == 85000.0
    assert sub_r2.investment_match_method == "PRIOR_RUN_DESC"
    assert sub_r2.needs_hitl is False
    assert sub_r2.investment_from_prior_run is True

    # Manual adjustment amounts from Run 1 must NOT carry over
    assert sched_r2.adjustments[0].amounts_by_entity.get("SUB1", 0.0) == 0.0
