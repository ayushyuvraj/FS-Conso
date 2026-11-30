import pytest
from httpx import AsyncClient, ASGITransport

from fs_conso.web.app import app, session
from fs_conso.core.aggregator import TBAggregator
from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.loader import load_coa_for_company, load_entity_hierarchy_for_company
from fs_conso.models.goodwill import GoodwillSchedule, GoodwillEntityData
from fs_conso.models.coa import ChartOfAccounts, COAItem, AccountClassification
from fs_conso.agent.state import ConsolidationState
from fs_conso.agent.nodes import aggregator_node, excel_builder_node
from fs_conso.agent.auditor_node import auditor_node


def test_parent_company_excluded_from_goodwill_and_capital_reserve():
    """Ensure parent entity cannot compute goodwill or capital reserve on itself."""
    sched = GoodwillSchedule(
        company_id="company-p",
        period="31-Mar-2024",
        entities=["Parent", "Sub_1"],
        data_by_entity={
            "Parent": GoodwillEntityData(
                entity_code="Parent",
                entity_name="Parent Corp",
                is_parent=True,
                share_capital_amount=5000000.0,
                net_assets_at_acquisition=5000000.0,
                investment_amount=0.0
            ),
            "Sub_1": GoodwillEntityData(
                entity_code="Sub_1",
                entity_name="Subsidiary 1",
                is_parent=False,
                share_capital_amount=1000000.0,
                net_assets_at_acquisition=1000000.0,
                investment_amount=1200000.0
            )
        }
    )

    recalculated = GoodwillEngine.recalculate_schedule(sched)
    parent_data = recalculated.data_by_entity["Parent"]
    sub_data = recalculated.data_by_entity["Sub_1"]

    assert parent_data.goodwill_amount == 0.0
    assert parent_data.capital_reserve_amount == 0.0
    assert sub_data.goodwill_amount == 200000.0
    assert recalculated.total_goodwill == 200000.0
    assert recalculated.total_capital_reserve == 0.0


def test_acquisition_accounting_double_entry_tally():
    """Ensure acquisition accounting eliminations strictly balance debits and credits to 0.00."""
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="E210101", account_name="Equity Share Capital", account_type=AccountClassification.EQUITY))
    coa.add_item(COAItem(account_code="A110502", account_name="Investment in Subsidiary", account_type=AccountClassification.ASSET))
    coa.add_item(COAItem(account_code="A110301", account_name="Goodwill on Consolidation", account_type=AccountClassification.ASSET))
    coa.add_item(COAItem(account_code="E210103", account_name="Capital Reserve on Consolidation", account_type=AccountClassification.EQUITY))

    sched = GoodwillSchedule(
        company_id="company-p",
        period="31-Mar-2024",
        total_goodwill=200000.0,
        total_capital_reserve=0.0,
        entities=["Sub_1"],
        data_by_entity={
            "Sub_1": GoodwillEntityData(
                entity_code="Sub_1",
                is_parent=False,
                share_capital_l0_code="E210101",
                share_capital_amount=1000000.0,
                investment_account_code="A110502",
                investment_amount=1200000.0,
                goodwill_amount=200000.0,
                capital_reserve_amount=0.0
            )
        }
    )

    conso_tb = TBAggregator.aggregate(
        coa=coa,
        translated_tbs=[],
        goodwill_schedule=sched
    )

    sc_row = next((r for r in conso_tb.rows if r.account_code == "E210101"), None)
    inv_row = next((r for r in conso_tb.rows if r.account_code == "A110502"), None)
    gw_row = next((r for r in conso_tb.rows if r.account_code == "A110301"), None)

    assert sc_row.adjustments == 1000000.0   # Debit (+ adjustment to eliminate credit equity)
    assert inv_row.adjustments == -1200000.0  # Credit (- adjustment to eliminate debit asset)
    assert gw_row.adjustments == 200000.0    # Debit (+ asset)

    # Net adjustments must equal exactly 0.00
    assert round(sum(r.adjustments for r in conso_tb.rows), 2) == 0.00
    assert conso_tb.is_tallied


@pytest.mark.anyio
async def test_end_to_end_step6_to_step7_progression():
    """Verify that when at Step 6, downstream execution succeeds and advances to Step 7."""
    session.initialize_company("company-p", load_samples=True)

    # Initialize Step 5 Goodwill schedule and mark steps 1..5 complete
    state = session.state
    from fs_conso.core.elimination_engine import EliminationResult
    state.elimination_result = EliminationResult(pairs=[], vouchers=[])
    hierarchy = load_entity_hierarchy_for_company(state.company_id)
    state.goodwill_schedule = GoodwillEngine.initialize_schedule(state.company_id, state.period, state, hierarchy)
    state.completed_steps = [1, 2, 3, 4, 5]
    state.current_step = 6
    state.is_blocked = False

    st_conso = aggregator_node(state)
    assert not st_conso.is_blocked
    assert 6 in st_conso.completed_steps
    assert st_conso.current_step == 7

    st_final = excel_builder_node(st_conso)
    assert not st_final.is_blocked
    assert 7 in st_final.completed_steps
    assert st_final.output_excel_path is not None

    st_audit = auditor_node(st_final)
    assert st_audit.teacher_score >= 95.0


@pytest.mark.anyio
async def test_pipeline_data_does_not_invoke_mapper_node_when_mapping_empty():
    """Verify that GET /api/pipeline-data returns immediately without invoking heavy mapper_node."""
    session.initialize_company("company-p", load_samples=False)
    from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
    session.state = ConsolidationState(company_id="company-p", period="31-Mar-2024")
    # Add raw trial balances with empty mapping decisions
    session.state.raw_tbs = [
        RawTrialBalance(
            entity_code="P",
            period="31-Mar-2024",
            currency="INR",
            rows=[RawTBRow(account_code="1001", account_description="Cash", debit=100.0, credit=0.0)]
        )
    ]
    session.state.mapping_decisions = []

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/pipeline-data")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["raw_tbs"]) == 1
        assert data["raw_tbs"][0]["entity_code"] == "P"
        # mapping_decisions should still be empty (not triggered by GET request)
        assert len(data["mapping_decisions"]) == 0
