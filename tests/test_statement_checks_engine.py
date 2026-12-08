"""Automated tests for the reusable multi-rule Statement Checks Engine."""

import pytest

from fs_conso.core.statement_checks_engine import evaluate_statement_checks
from fs_conso.models.disclosure import MergedRange
from fs_conso.models.equity_changes import (
    EquityChangesState,
    SocieCell,
    SociePartData,
)
from fs_conso.models.statement_checks import StatementCheckRule


def _sample_socie_state() -> EquityChangesState:
    return EquityChangesState(
        part_a=SociePartData(
            part_id="PART_A",
            title="A. Equity Share Capital",
            rows=[
                [
                    SocieCell(value="Particulars", data_type="text", is_header=True),
                    SocieCell(value="Amount", data_type="text", is_header=True),
                ],
                [
                    SocieCell(value="Opening Balance", data_type="text"),
                    SocieCell(value=1000.0, computed_value=1000.0, data_type="number"),
                ],
                [
                    SocieCell(value="Closing Balance", data_type="text", is_total=True),
                    SocieCell(value=1250.0, computed_value=1250.0, data_type="number", is_total=True),
                ],
            ],
            merges=[],
            col_widths=[220, 140],
        ),
        part_b=SociePartData(
            part_id="PART_B",
            title="B. Other Equity",
            rows=[
                [
                    SocieCell(value="Particulars", data_type="text", is_header=True),
                    SocieCell(value="Retained Earnings", data_type="text", is_header=True),
                    SocieCell(value="Total", data_type="text", is_header=True),
                ],
                [
                    SocieCell(value="Closing Balance", data_type="text", is_total=True),
                    SocieCell(value=500.0, computed_value=500.0, data_type="number", is_total=True),
                    SocieCell(value=500.0, computed_value=500.0, data_type="number", is_total=True),
                ],
            ],
        ),
        initialized=True,
    )


def _sample_bs_pl():
    bs = {
        "rows": [
            {"tag": "EQUITY_CAPITAL", "title": "Equity share capital", "values": {"consolidated_net": 125000000.0}},
            {"tag": "OTHER_EQUITY", "title": "Other equity", "values": {"consolidated_net": 45000000.0}},
        ]
    }
    pl = {
        "rows": [
            {"tag": "PAT", "title": "Profit for the period", "values": {"consolidated_net": 25000000.0}},
        ]
    }
    return bs, pl


def test_multiple_checks_on_single_cell_and_denomination_scaling():
    socie = _sample_socie_state()
    bs, pl = _sample_bs_pl()

    # In lakhs: BS EQUITY_CAPITAL = 125,000,000 / 100,000 = 1250.00 (PASS)
    # Also attach a 2nd check on the SAME cell B3: B3 >= 1000 (PASS)
    # And a 3rd check on the SAME cell B3: B3 == 1300 (FAIL -> variance -50)
    rules = [
        StatementCheckRule(
            check_id="c1",
            statement="SOCIE",
            part_id="PART_A",
            target_cell_ref="B3",
            label="Closing Equity matches BS Note 11",
            operator="==",
            reference_type="BS",
            reference_tag="EQUITY_CAPITAL",
            tolerance=0.05,
        ),
        StatementCheckRule(
            check_id="c2",
            statement="SOCIE",
            part_id="PART_A",
            target_cell_ref="B3",
            label="Closing Equity non-negative floor",
            operator=">=",
            reference_type="CONSTANT",
            constant_value=1000.0,
            tolerance=0.05,
        ),
        StatementCheckRule(
            check_id="c3",
            statement="SOCIE",
            part_id="PART_A",
            target_cell_ref="B3",
            label="Intentional Board Target Check",
            operator="==",
            reference_type="CONSTANT",
            constant_value=1300.0,
            tolerance=0.05,
        ),
    ]

    results = evaluate_statement_checks(
        rules=rules,
        socie_state=socie,
        bs_data=bs,
        pl_data=pl,
        run_denomination="lakh",
    )
    assert len(results) == 3
    by_id = {r.check_id: r for r in results}
    assert by_id["c1"].passed is True
    assert by_id["c1"].status == "PASS"
    assert by_id["c1"].expected_value == pytest.approx(1250.0)
    assert by_id["c2"].passed is True
    assert by_id["c3"].passed is False
    assert by_id["c3"].status == "FAIL"
    assert by_id["c3"].variance == pytest.approx(-50.0)


def test_cross_part_and_prior_baseline_checks_plus_error_handling():
    socie = _sample_socie_state()
    bs, pl = _sample_bs_pl()
    prev_bs = {
        "rows": [
            {"tag": "OTHER_EQUITY", "title": "Other equity", "values": {"consolidated_net": 40000000.0}},
        ]
    }
    rules = [
        # Part B C2 == Part B B2 (500 == 500 -> PASS)
        StatementCheckRule(
            check_id="c_cross",
            part_id="PART_B",
            target_cell_ref="C2",
            label="Total Other Equity matches Retained Earnings",
            operator="==",
            reference_type="SOCIE_CELL",
            reference_part_id="PART_B",
            reference_cell_ref="B2",
        ),
        # Part B C2 == CUR[BS:OTHER_EQUITY] - PREV[BS:OTHER_EQUITY] (450 - 400 = 50 -> FAIL against 500)
        StatementCheckRule(
            check_id="c_delta",
            part_id="PART_B",
            target_cell_ref="C2",
            label="Other Equity matches YoY BS movement",
            operator="==",
            reference_type="PRIOR_BASELINE",
            reference_formula="=CUR[BS:OTHER_EQUITY] - PREV[BS:OTHER_EQUITY]",
        ),
        # Unresolved cell returns ERROR cleanly without throwing
        StatementCheckRule(
            check_id="c_missing",
            part_id="PART_A",
            target_cell_ref="Z99",
            label="Missing target cell",
            operator="==",
            reference_type="CONSTANT",
            constant_value=0.0,
        ),
    ]

    results = evaluate_statement_checks(
        rules=rules,
        socie_state=socie,
        bs_data=bs,
        pl_data=pl,
        prev_bs_data=prev_bs,
        run_denomination="lakh",
    )
    by_id = {r.check_id: r for r in results}
    assert by_id["c_cross"].passed is True
    assert by_id["c_delta"].passed is False
    assert by_id["c_delta"].expected_value == pytest.approx(50.0)
    assert by_id["c_delta"].variance == pytest.approx(450.0)
    assert by_id["c_missing"].status == "ERROR"
    assert by_id["c_missing"].passed is False
