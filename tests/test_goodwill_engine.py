"""Test suite for Step 5: Goodwill on Consolidation (Ind AS 103 / IFRS 3).

Verifies Level 0 Share Capital calculation, multi-currency conversion, dynamic adjustments (up to 100),
Net Assets calculation, deterministic/LLM/HITL investment matching, Goodwill vs Capital Reserve,
and integration into Step 6 Consolidated TB.
"""

import pytest
from httpx import AsyncClient, ASGITransport

from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.aggregator import TBAggregator
from fs_conso.models.coa import ChartOfAccounts, COAItem, AccountClassification
from fs_conso.models.goodwill import GoodwillAdjustmentItem, GoodwillEntityData, GoodwillSchedule
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
from fs_conso.core.translator import TranslatedTrialBalance, TranslatedRow
from fs_conso.agent.state import ConsolidationState, MappingDecision
from fs_conso.web.app import app, session


def test_goodwill_share_capital_calculation_from_l0():
    """Verify Share Capital is correctly summed from mapped TB line items."""
    # Mock translated TB with Level 0 account E100101
    trans_row1 = TranslatedRow(
        account_code="E100101",
        account_description="Equity Share Capital - Common",
        category="Equity",
        source_currency="USD",
        source_amount=50000.0,
        rate_applied=83.0,
        rate_type="Historical",
        translated_amount=4150000.0
    )
    trans_row2 = TranslatedRow(
        account_code="E100101",
        account_description="Equity Share Capital - Additional Tranche",
        category="Equity",
        source_currency="USD",
        source_amount=10000.0,
        rate_applied=83.0,
        rate_type="Historical",
        translated_amount=830000.0
    )
    trans_tb = TranslatedTrialBalance(
        entity_code="Sub_1",
        period="31-Mar-2024",
        source_currency="USD",
        reporting_currency="INR",
        rows=[trans_row1, trans_row2]
    )

    state = ConsolidationState(
        company_id="test-co",
        period="31-Mar-2024",
        translated_tbs=[trans_tb],
        mapping_decisions=[
            MappingDecision(
                entity_code="Sub_1",
                local_code="1001",
                local_description="Common Shares",
                group_code="E100101",
                group_description="Equity Share Capital",
                level_0_name="Equity Share Capital",
                confidence=1.0,
                method="DIRECT_CODE_MATCH",
                amount=50000.0
            )
        ]
    )

    amount, name = GoodwillEngine.calculate_share_capital_from_l0("Sub_1", "E100101", state, "INR")
    assert amount == 4980000.0  # 4,150,000 + 830,000
    assert "Share Capital" in name


def test_goodwill_recalculate_positive_goodwill():
    """Verify when Investment > Net Assets, positive Goodwill is recognized."""
    sched = GoodwillSchedule(
        company_id="test-co",
        period="31-Mar-2024",
        reporting_currency="INR",
        parent_entity_code="Company_P",
        entities=["Company_P", "Sub_1"],
        adjustments=[
            GoodwillAdjustmentItem(
                id="adj-1",
                name="Fair Value Uplift",
                amounts_by_entity={"Company_P": 0.0, "Sub_1": 200000.0},
                remarks="Plant & Machinery revaluation"
            )
        ],
        data_by_entity={
            "Company_P": GoodwillEntityData(
                entity_code="Company_P",
                is_parent=True,
                share_capital_amount=10000000.0,
                retained_earnings_amount=5000000.0,
                investment_amount=8000000.0
            ),
            "Sub_1": GoodwillEntityData(
                entity_code="Sub_1",
                is_parent=False,
                share_capital_amount=3000000.0,
                retained_earnings_amount=1000000.0,
                investment_amount=5000000.0  # Investment = 5,000,000; Net Assets = 3M + 200k + 1M = 4,200,000
            )
        }
    )

    res = GoodwillEngine.recalculate_schedule(sched)
    sub_data = res.data_by_entity["Sub_1"]

    # Net Assets = 3,000,000 + 200,000 + 1,000,000 = 4,200,000
    assert sub_data.net_assets_at_acquisition == 4200000.0
    # Goodwill = 5,000,000 - 4,200,000 = 800,000
    assert sub_data.goodwill_amount == 800000.0
    assert sub_data.capital_reserve_amount == 0.0
    assert res.total_goodwill == 800000.0


def test_goodwill_recalculate_capital_reserve_gain():
    """Verify when Net Assets > Investment (bargain purchase), Capital Reserve is recognized."""
    sched = GoodwillSchedule(
        company_id="test-co",
        period="31-Mar-2024",
        reporting_currency="INR",
        parent_entity_code="Company_P",
        entities=["Sub_Bargain"],
        adjustments=[],
        data_by_entity={
            "Sub_Bargain": GoodwillEntityData(
                entity_code="Sub_Bargain",
                is_parent=False,
                share_capital_amount=5000000.0,
                retained_earnings_amount=2000000.0,
                investment_amount=6000000.0  # Investment = 6M; Net Assets = 7M
            )
        }
    )

    res = GoodwillEngine.recalculate_schedule(sched)
    sub_data = res.data_by_entity["Sub_Bargain"]

    assert sub_data.net_assets_at_acquisition == 7000000.0
    assert sub_data.goodwill_amount == 0.0
    # Capital Reserve = 7,000,000 - 6,000,000 = 1,000,000
    assert sub_data.capital_reserve_amount == 1000000.0
    assert res.total_capital_reserve == 1000000.0


def test_deterministic_investment_matching():
    """Verify deterministic investment account searching in Parent TB."""
    parent_tb = TranslatedTrialBalance(
        entity_code="Company_P",
        period="31-Mar-2024",
        rows=[
            TranslatedRow(
                account_code="A110401",
                account_description="Investment in Equity of Sub_1",
                category="Asset",
                source_currency="INR",
                source_amount=4500000.0,
                rate_applied=1.0,
                rate_type="Identity",
                translated_amount=4500000.0
            ),
            TranslatedRow(
                account_code="A120101",
                account_description="Cash and Cash Equivalents",
                category="Asset",
                source_currency="INR",
                source_amount=1000000.0,
                rate_applied=1.0,
                rate_type="Identity",
                translated_amount=1000000.0
            )
        ]
    )

    state = ConsolidationState(
        company_id="test-co",
        translated_tbs=[parent_tb]
    )

    code, name, amt, conf, method, hitl = GoodwillEngine.search_investment_account(
        parent_code="Company_P",
        sub_code="Sub_1",
        sub_name="Subsidiary One Ltd",
        state=state
    )

    assert code == "A110401"
    assert amt == 4500000.0
    assert conf >= 0.85
    assert method == "DETERMINISTIC"
    assert hitl is False


def test_goodwill_posting_into_consolidated_tb():
    """Verify Goodwill and Capital Reserve from schedule post into Step 6 Consolidated TB."""
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A110301", account_name="Goodwill on Consolidation", account_type=AccountClassification.ASSET))
    coa.add_item(COAItem(account_code="E210103", account_name="Capital Reserve on Consolidation", account_type=AccountClassification.EQUITY))

    sched = GoodwillSchedule(
        company_id="test-co",
        period="31-Mar-2024",
        total_goodwill=750000.0,
        total_capital_reserve=250000.0,
        entities=["Sub_1"],
        data_by_entity={
            "Sub_1": GoodwillEntityData(
                entity_code="Sub_1",
                goodwill_amount=750000.0,
                capital_reserve_amount=250000.0
            )
        }
    )

    conso_tb = TBAggregator.aggregate(
        coa=coa,
        translated_tbs=[],
        goodwill_schedule=sched
    )

    gw_row = next((r for r in conso_tb.rows if r.account_code == "A110301"), None)
    cr_row = next((r for r in conso_tb.rows if r.account_code == "E210103"), None)

    assert gw_row is not None
    assert gw_row.adjustments == 750000.0
    assert gw_row.consolidated_total == 750000.0

    assert cr_row is not None
    assert cr_row.adjustments == -250000.0
    assert cr_row.consolidated_total == -250000.0


@pytest.mark.anyio
async def test_goodwill_api_lifecycle():
    """End-to-end verification of Goodwill API endpoints."""
    session.initialize_company("company-p", load_samples=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Fetch initial schedule
        res = await client.get("/api/pipeline/goodwill")
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        sched = data["schedule"]
        assert len(sched["entities"]) >= 2

        # 2. Add an adjustment row
        add_res = await client.post("/api/pipeline/goodwill/add-adjustment", json={"name": "PPA Adjustment", "remarks": "PPA Uplift"})
        assert add_res.status_code == 200
        new_sched = add_res.json()["schedule"]
        assert len(new_sched["adjustments"]) >= 2
        new_adj_id = new_sched["adjustments"][-1]["id"]

        # 3. Update adjustment amounts and retained earnings
        first_sub = sched["entities"][1]
        update_payload = {
            "share_capital_l0_codes": {first_sub: "E100101"},
            "retained_earnings": {first_sub: 500000.0},
            "investments": {first_sub: 2500000.0},
            "adjustments": [
                {
                    "id": new_adj_id,
                    "name": "PPA Adjustment",
                    "amounts_by_entity": {first_sub: 150000.0},
                    "remarks": "Updated PPA"
                }
            ]
        }
        up_res = await client.post("/api/pipeline/goodwill/update", json=update_payload)
        assert up_res.status_code == 200
        up_sched = up_res.json()["schedule"]
        assert up_sched["data_by_entity"][first_sub]["retained_earnings_amount"] == 500000.0

        # 4. Confirm schedule
        conf_res = await client.post("/api/pipeline/goodwill/confirm")
        assert conf_res.status_code == 200
        conf_data = conf_res.json()
        assert conf_data["success"] is True
        assert 5 in conf_data["completed_steps"]
        assert conf_data["current_step"] >= 6


@pytest.mark.anyio
async def test_duplicate_investment_code_resolution_and_api_row_keys():
    """Verifies shared Group L0 investment codes (e.g. A11000601) resolve to each subsidiary's distinct row & amount."""
    parent_tb = TranslatedTrialBalance(
        entity_code="MHEL",
        period="2025-03-31",
        rows=[
            TranslatedRow(
                account_code="A11000601",
                local_account_code="MH100006",
                account_description="Investment in equity instruments of a Joint Venture and Associate Company",
                local_description="Investment in MHPL",
                category="Asset",
                source_currency="INR",
                source_amount=7000.0,
                rate_applied=1.0,
                rate_type="Closing",
                translated_amount=7000.0,
                source_row_index=6,
            ),
            TranslatedRow(
                account_code="A11000601",
                local_account_code="MH100007",
                account_description="Investment in equity instruments of a Joint Venture and Associate Company",
                local_description="Investment in MHDPL",
                category="Asset",
                source_currency="INR",
                source_amount=138.1,
                rate_applied=1.0,
                rate_type="Closing",
                translated_amount=138.1,
                source_row_index=7,
            ),
            TranslatedRow(
                account_code="A11000601",
                local_account_code="MH100008",
                account_description="Investment in equity instruments of a Joint Venture and Associate Company",
                local_description="Investment in MHBPL",
                category="Asset",
                source_currency="INR",
                source_amount=1183.3,
                rate_applied=1.0,
                rate_type="Closing",
                translated_amount=1183.3,
                source_row_index=8,
            ),
        ],
    )

    state = ConsolidationState(company_id="mhel", translated_tbs=[parent_tb])

    rk1, code1, lc1, name1, amt1, conf1, method1, hitl1 = GoodwillEngine._search_investment_row(
        parent_code="MHEL", sub_code="MHPL", sub_name="Manipal Hospitals Private Limited", state=state
    )
    rk2, code2, lc2, name2, amt2, conf2, method2, hitl2 = GoodwillEngine._search_investment_row(
        parent_code="MHEL", sub_code="MHDPL", sub_name="Manipal Hospitals (Dwarka) Private Limited", state=state
    )
    rk3, code3, lc3, name3, amt3, conf3, method3, hitl3 = GoodwillEngine._search_investment_row(
        parent_code="MHEL", sub_code="MHBPL", sub_name="Manipal Hospitals (Bengaluru) Private Limited", state=state
    )

    assert (code1, lc1, amt1, method1, hitl1) == ("A11000601", "MH100006", 7000.0, "DETERMINISTIC", False)
    assert (code2, lc2, amt2, method2, hitl2) == ("A11000601", "MH100007", 138.1, "DETERMINISTIC", False)
    assert (code3, lc3, amt3, method3, hitl3) == ("A11000601", "MH100008", 1183.3, "DETERMINISTIC", False)
    assert len({rk1, rk2, rk3}) == 3

    # Verify API returns distinct row_key / local_code / local_description and persists selected duplicate-code row
    session.initialize_company("company-p", load_samples=True)
    session.state.translated_tbs = [parent_tb]
    session.state.goodwill_schedule = GoodwillSchedule(
        company_id="mhel",
        period="2025-03-31",
        parent_entity_code="MHEL",
        entities=["MHEL", "MHPL", "MHDPL"],
        data_by_entity={
            "MHEL": GoodwillEntityData(entity_code="MHEL", entity_name="Parent", is_parent=True),
            "MHPL": GoodwillEntityData(entity_code="MHPL", entity_name="MHPL", is_parent=False),
            "MHDPL": GoodwillEntityData(entity_code="MHDPL", entity_name="MHDPL", is_parent=False),
        },
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/pipeline/goodwill")
        assert res.status_code == 200
        ptb = res.json()["parent_tb_accounts"]
        assert len(ptb) == 3
        assert len({r["row_key"] for r in ptb}) == 3
        assert [r["local_code"] for r in ptb] == ["MH100006", "MH100007", "MH100008"]

        up = await client.post("/api/pipeline/goodwill/update", json={
            "investments": {"MHDPL": 138.1},
            "investment_accounts": {"MHDPL": "A11000601"},
            "investment_row_keys": {"MHDPL": ptb[1]["row_key"]},
            "investment_local_codes": {"MHDPL": "MH100007"},
            "investment_local_descriptions": {"MHDPL": "Investment in MHDPL"},
            "investment_account_names": {"MHDPL": "Investment in MHDPL"},
        })
        assert up.status_code == 200
        mhdpl = up.json()["schedule"]["data_by_entity"]["MHDPL"]
        assert mhdpl["investment_amount"] == 138.1
        assert mhdpl["investment_row_key"] == ptb[1]["row_key"]
        assert mhdpl["investment_local_code"] == "MH100007"


@pytest.mark.anyio
async def test_target_mapper_add_new_edit_select_approve_and_threshold_sync():
    """Verify /api/pipeline/targets/update ADD_NEW, EDIT_DESC, SELECT, APPROVE & Settings threshold sync."""
    from fs_conso.config import config as app_cfg
    from fs_conso.core.coa_resolver import COATargetResolver

    COATargetResolver.clear_cache()
    prev_thresh = app_cfg.ai_confidence_threshold
    app_cfg.ai_confidence_threshold = 0.90
    session.initialize_company("company-p", load_samples=True)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            gw_res = await client.get("/api/pipeline/goodwill")
            assert gw_res.status_code == 200
            gw_data = gw_res.json()
            assert gw_data["ai_confidence_threshold"] == 0.90
            assert "goodwill" in gw_data["schedule"]["target_mappings"]

            # Switch Goodwill target to '+ Add New Line Item'
            add_res = await client.post(
                "/api/pipeline/targets/update",
                json={"concept": "goodwill", "mode": "ADD_NEW", "approved": True, "refresh_step6": True},
            )
            assert add_res.status_code == 200
            tm = add_res.json()["target_mapping"]
            assert tm["is_custom_new_line"] is True
            assert tm["user_overridden"] is True
            new_code = tm["code"]

            # Edit description of newly created line item (e.g. from Step 5 or Step 6)
            edit_res = await client.post(
                "/api/pipeline/targets/update",
                json={
                    "concept": "goodwill",
                    "mode": "EDIT_DESC",
                    "account_code": new_code,
                    "description": "Custom Acquisition Goodwill (Edited)",
                    "refresh_step6": True,
                },
            )
            assert edit_res.status_code == 200
            assert edit_res.json()["target_mapping"]["name"] == "Custom Acquisition Goodwill (Edited)"
            assert edit_res.json()["schedule"]["goodwill_l0_name"] == "Custom Acquisition Goodwill (Edited)"

            # Map back to an existing COA account & Approve
            sel_res = await client.post(
                "/api/pipeline/targets/update",
                json={"concept": "goodwill", "mode": "SELECT", "account_code": new_code, "refresh_step6": True},
            )
            assert sel_res.status_code == 200
            assert sel_res.json()["target_mapping"]["approved"] is True
            assert sel_res.json()["target_mapping"]["needs_review"] is False
    finally:
        app_cfg.ai_confidence_threshold = prev_thresh


@pytest.mark.anyio
async def test_adjustment_target_mapper_replicates_and_balances():
    """Verify 'adjustment' target selection replicates onto incremental rows & balances Step 6 Consolidated TB."""
    from fs_conso.core.coa_resolver import COATargetResolver
    from fs_conso.models.goodwill import GoodwillAdjustmentItem

    COATargetResolver.clear_cache()
    session.initialize_company("company-p", load_samples=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        gw_res = await client.get("/api/pipeline/goodwill")
        assert gw_res.status_code == 200
        sched = gw_res.json()["schedule"]
        assert "adjustment" in sched["target_mappings"]

        # Map adjustment target to an existing COA account
        target_acc = "A110101"
        sel_res = await client.post(
            "/api/pipeline/targets/update",
            json={"concept": "adjustment", "mode": "SELECT", "account_code": target_acc, "approved": True, "refresh_step6": True},
        )
        assert sel_res.status_code == 200
        s_after_sel = sel_res.json()["schedule"]
        assert s_after_sel["adjustment_l0_code"] == target_acc
        assert all(a["target_l0_code"] == target_acc for a in s_after_sel["adjustments"])

        # Add incremental Adjustment 2 -> inherits selected target automatically
        add_res = await client.post(
            "/api/pipeline/goodwill/add-adjustment",
            json={"name": "PPA Revaluation", "remarks": "Testing replication"},
        )
        assert add_res.status_code == 200
        s_after_add = add_res.json()["schedule"]
        assert len(s_after_add["adjustments"]) >= 2
        assert s_after_add["adjustments"][-1]["target_l0_code"] == target_acc

    # Pure unit balance check with non-zero Adjustment amount in TBAggregator
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A110301", account_name="Goodwill on Consolidation", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210101", account_name="Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210102", account_name="Retained Earnings", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210103", account_name="Capital Reserve", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210301", account_name="NCI", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A110502", account_name="Investment in Sub", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A119902", account_name="Fair Value Adjustments", account_type=AccountClassification.ASSET, fs_statement="BS"))

    sched_bal = GoodwillSchedule(
        company_id="test-co",
        period="31-Mar-2025",
        parent_entity_code="Parent",
        entities=["Parent", "Sub1"],
        adjustment_l0_code="A119902",
        adjustment_l0_name="Fair Value Adjustments",
        adjustments=[
            GoodwillAdjustmentItem(id="adj-1", name="FV Uplift", amounts_by_entity={"Parent": 0.0, "Sub1": 250.0}, target_l0_code="A119902"),
            GoodwillAdjustmentItem(id="adj-2", name="PPA Uplift", amounts_by_entity={"Parent": 0.0, "Sub1": 150.0}, target_l0_code="A119902"),
        ],
        data_by_entity={
            "Parent": GoodwillEntityData(entity_code="Parent", is_parent=True, holding_percentage=1.0),
            "Sub1": GoodwillEntityData(
                entity_code="Sub1",
                is_parent=False,
                holding_percentage=0.8,
                share_capital_l0_code="E210101",
                share_capital_amount=1000.0,
                retained_earnings_l0_code="E210102",
                retained_earnings_amount=600.0,
                investment_account_code="A110502",
                investment_amount=1800.0,
            ),
        },
    )
    from fs_conso.core.goodwill_engine import GoodwillEngine
    sched_bal = GoodwillEngine.recalculate_schedule(sched_bal)
    conso_tb = TBAggregator.aggregate(coa=coa, translated_tbs=[], goodwill_schedule=sched_bal)
    assert round(sum(r.consolidated_total for r in conso_tb.rows), 2) == 0.0
    adj_row = next((r for r in conso_tb.rows if r.account_code == "A119902"), None)
    assert adj_row is not None
    assert round(adj_row.adjustments, 2) == 400.0
    assert round(sum(r.adjustments for r in conso_tb.rows), 2) == 0.0
