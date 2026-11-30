import pytest
from fs_conso.models.goodwill import GoodwillSchedule, GoodwillEntityData, GoodwillAdjustmentItem
from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedTBRow
from fs_conso.models.denomination import DENOMINATION_METADATA, Denomination

def test_goodwill_parent_net_assets_calculation():
    """Verify parent company gets Net Assets at Acquisition calculated but zero goodwill/reserves."""
    sched = GoodwillSchedule(
        company_id="c2",
        period="2025-03-31",
        entities=["Client_2", "A"],
        data_by_entity={
            "Client_2": GoodwillEntityData(
                entity_code="Client_2",
                entity_name="Client 2 Parent",
                is_parent=True,
                share_capital_amount=2000.0,
                retained_earnings_amount=0.0,
                investment_amount=0.0
            ),
            "A": GoodwillEntityData(
                entity_code="A",
                entity_name="Subsidiary A",
                is_parent=False,
                share_capital_amount=1300.0,
                retained_earnings_amount=0.0,
                investment_amount=1800.0
            )
        }
    )

    recalculated = GoodwillEngine.recalculate_schedule(sched)
    p = recalculated.data_by_entity["Client_2"]
    sub = recalculated.data_by_entity["A"]

    assert p.net_assets_at_acquisition == 2000.0
    assert p.goodwill_amount == 0.0
    assert p.capital_reserve_amount == 0.0
    assert p.needs_hitl is False

    assert sub.net_assets_at_acquisition == 1300.0
    assert sub.goodwill_amount == 500.0
    assert sub.capital_reserve_amount == 0.0

def test_statement_builder_multi_elimination_columns():
    """Verify statement builder generates individual entity elimination columns."""
    conso_tb = ConsolidatedTrialBalance(
        run_id="test_run",
        period="2025-03-31",
        currency="INR",
        entity_codes=["C2", "A", "B", "C"],
        subsidiary_codes=["A", "B", "C"],
        parent_entity_code="C2",
        rows=[
            ConsolidatedTBRow(
                account_code="A110101",
                account_description="Land",
                level_0_code="A1101",
                entity_translated_amounts={"C2": 1200.0, "A": 780.0, "B": 96900.0, "C": 94500.0},
                total_entities=193380.0,
                entity_eliminations={"C2": 35.0, "A": -35.0, "B": 0.0, "C": 0.0},
                eliminations=0.0,
                adjustments=0.0,
                consolidated_total=193380.0
            )
        ],
        net_consolidated_total=193380.0
    )

    bs = FinancialStatementBuilder.build_balance_sheet(conso_tb)
    cols = bs["columns"]

    assert "Line Item" in cols
    assert "Note" in cols
    assert "C2" in cols
    assert "A" in cols
    assert "Total Entities" in cols
    assert "C2 Elim" in cols
    assert "A Elim" in cols
    assert "B Elim" in cols
    assert "C Elim" in cols
    assert "Total Eliminations" in cols
    assert "Consolidated Net" in cols

    ppe_row = next(r for r in bs["rows"] if r["title"] == "Property, plant and equipment")
    vals = ppe_row["values"]
    assert vals["C2"] == 1200.0
    assert vals["A"] == 780.0
    assert vals["total_entities"] == 193380.0
    assert vals["C2 Elim"] == 35.0
    assert vals["A Elim"] == 35.0  # absolute presentation for BS row
    assert vals["total_eliminations"] == 0.0
    assert vals["consolidated_net"] == 193380.0

def test_denomination_metadata_labels_clean():
    """Verify denomination metadata does not have bracketed zeros like (1,000,000s)."""
    for key, meta in DENOMINATION_METADATA.items():
        assert "(" not in meta["label"]
        assert ")" not in meta["label"]
        assert "(" not in meta["short_label"]
        assert ")" not in meta["short_label"]
