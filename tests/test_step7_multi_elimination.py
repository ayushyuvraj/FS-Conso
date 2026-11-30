import pytest
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedTBRow

def test_statement_builder_multi_elimination_columns():
    rows = [
        ConsolidatedTBRow(
            account_code="A110101",
            account_description="Land",
            level_0_code="A1101",
            entity_translated_amounts={"C2": 1200.0, "A": 780.0, "B": 96900.0, "C": 94500.0},
            total_entities=193380.0,
            entity_eliminations={"C2": 0.0, "A": 0.0, "B": 0.0, "C": 0.0},
            eliminations=0.0,
            adjustments=0.0,
            consolidated_total=193380.0
        ),
        ConsolidatedTBRow(
            account_code="A120302",
            account_description="Trade Receivables from Related Parties",
            level_0_code="A1203",
            entity_translated_amounts={"C2": 500.0, "A": 300.0, "B": 0.0, "C": 0.0},
            total_entities=800.0,
            entity_eliminations={"C2": -500.0, "A": -300.0, "B": 0.0, "C": 0.0},
            eliminations=-800.0,
            adjustments=0.0,
            consolidated_total=0.0
        )
    ]

    conso_tb = ConsolidatedTrialBalance(
        run_id="test_run",
        period="2025-03-31",
        currency="INR",
        entity_codes=["C2", "A", "B", "C"],
        parent_entity_code="C2",
        subsidiary_codes=["A", "B", "C"],
        rows=rows,
        net_consolidated_total=0.0
    )

    bs = FinancialStatementBuilder.build_balance_sheet(conso_tb)
    cols = bs["columns"]
    
    # Assert all entity columns exist
    assert "C2" in cols
    assert "A" in cols
    assert "B" in cols
    assert "C" in cols
    assert "Total Entities" in cols
    
    # Assert per-entity elimination columns exist
    assert "C2 Elim" in cols
    assert "A Elim" in cols
    assert "B Elim" in cols
    assert "C Elim" in cols
    assert "Total Eliminations" in cols
    assert "Consolidated Net" in cols

    # Check PPE row values
    ppe_row = next(r for r in bs["rows"] if r["title"] == "Property, plant and equipment")
    assert ppe_row["values"]["C2"] == 1200.0
    assert ppe_row["values"]["A"] == 780.0
    assert ppe_row["values"]["Total Entities"] == 193380.0
    assert ppe_row["values"]["C2 Elim"] == 0.0
    assert ppe_row["values"]["Total Eliminations"] == 0.0
    assert ppe_row["values"]["Consolidated Net"] == 193380.0

    # Check Trade receivables row values
    tr_row = next(r for r in bs["rows"] if r["title"] == "Trade receivables")
    assert tr_row["values"]["C2"] == 500.0
    assert tr_row["values"]["A"] == 300.0
    assert tr_row["values"]["Total Entities"] == 800.0
    assert tr_row["values"]["C2 Elim"] == 500.0
    assert tr_row["values"]["A Elim"] == 300.0
    assert tr_row["values"]["Total Eliminations"] == 800.0
    assert tr_row["values"]["Consolidated Net"] == 0.0
