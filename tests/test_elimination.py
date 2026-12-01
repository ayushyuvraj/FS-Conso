"""Automated tests for Intercompany Eliminations & Tolerances."""

import pytest
from fastapi.testclient import TestClient

from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.models.elimination import EliminationPair, EliminationStatus
from fs_conso.agent.state import ConsolidationState
from fs_conso.agent.nodes import elimination_node
from fs_conso.core.translator import TranslatedTrialBalance, TranslatedRow
from fs_conso.web.app import app, session


@pytest.fixture
def test_client():
    return TestClient(app)


def test_intercompany_eliminations_and_tolerances():
    engine = IntercompanyEliminationEngine(abs_tolerance=1000.0, pct_tolerance=0.01)
    raw_pairs = [
        # Exactly matched pair
        ("Sub_1", "Sub_2", "120400", "320300", 50000.0, -50000.0),
        # Within tolerance (diff = 50.0 <= 1000.0) -> Warning
        ("Sub_1", "Sub_2", "120400", "320300", 50000.0, -49950.0),
        # Exceeds tolerance (diff = 5000.0 > 1000.0) -> Exception
        ("Sub_1", "Sub_2", "120400", "320300", 50000.0, -45000.0),
    ]

    res = engine.process_intercompany_pairs(raw_pairs)
    assert res.matched_count == 1
    assert res.tolerance_warning_count == 1
    assert res.exception_count == 1
    assert res.pairs[0].evaluate_status(1000.0, 0.01) == EliminationStatus.MATCHED
    assert res.pairs[1].evaluate_status(1000.0, 0.01) == EliminationStatus.TOLERANCE_WARNING
    assert res.pairs[2].evaluate_status(1000.0, 0.01) == EliminationStatus.EXCEPTION


def test_elimination_pair_serialization():
    """Verifies that EliminationPair serializes net_variance, variance_percentage, and status explicitly."""
    p = EliminationPair(
        entity_code="C2",
        counterparty_code="A",
        account_code="L310104",
        account_description="IC Loan Payable",
        entity_amount=450000000.0,
        counterparty_amount=-97500000.0
    )
    p.evaluate_status(abs_tolerance=10000.0, pct_tolerance=0.01)

    data = p.model_dump()
    assert "net_variance" in data
    assert data["net_variance"] == 352500000.0
    assert "status" in data
    assert data["status"] == "EXCEPTION"
    assert "variance_percentage" in data
    assert data["variance_percentage"] > 0.0


def test_elimination_node_blocking_and_override():
    """Verifies that exceptions block progression unless proceed_despite_exceptions is True."""
    # Build state with translated TB containing intercompany mismatch
    tb_c2 = TranslatedTrialBalance(
        entity_code="C2",
        period="31-Mar-2025",
        source_currency="INR",
        reporting_currency="INR",
        rows=[
            TranslatedRow(
                account_code="L310104",
                account_description="IC Loan Payable",
                category="Liability",
                source_currency="INR",
                source_amount=-450000000.0,
                rate_applied=1.0,
                rate_type="Identity",
                translated_amount=-450000000.0,
                ic_flag="Y",
                ic_counterparty="A",
            )
        ]
    )
    tb_a = TranslatedTrialBalance(
        entity_code="A",
        period="31-Mar-2025",
        source_currency="INR",
        reporting_currency="INR",
        rows=[
            TranslatedRow(
                account_code="L310104",
                account_description="IC Loan Payable",
                category="Liability",
                source_currency="INR",
                source_amount=97500000.0,
                rate_applied=1.0,
                rate_type="Identity",
                translated_amount=97500000.0,
                ic_flag="Y",
                ic_counterparty="C2",
            )
        ]
    )

    # 1. Without override: halts at Step 4
    state_blocked = ConsolidationState(
        company_id="c2",
        period="31-Mar-2025",
        current_step=4,
        completed_steps=[1, 2, 3],
        translated_tbs=[tb_c2, tb_a],
        proceed_despite_exceptions=False
    )
    res_blocked = elimination_node(state_blocked)
    assert res_blocked.is_blocked is True
    assert res_blocked.current_step == 4
    assert 4 not in res_blocked.completed_steps
    assert "Intercompany Reconciliation Incomplete" in res_blocked.error_message
    assert "Proceed despite exceptions" in res_blocked.error_message

    # 2. With override: passes Step 4 and marks complete
    state_override = ConsolidationState(
        company_id="c2",
        period="31-Mar-2025",
        current_step=4,
        completed_steps=[1, 2, 3],
        translated_tbs=[tb_c2, tb_a],
        proceed_despite_exceptions=True
    )
    res_passed = elimination_node(state_override)
    assert res_passed.is_blocked is False
    assert 4 in res_passed.completed_steps
    assert res_passed.current_step >= 4


def test_override_api_endpoint(test_client):
    """Verifies that /api/pipeline/eliminations/override endpoint updates the state flag."""
    session.initialize_company("c2", load_samples=False)
    test_client.post("/api/reset-baseline")
    assert session.state is not None
    assert session.state.proceed_despite_exceptions is False

    # Toggle ON
    res_on = test_client.post("/api/pipeline/eliminations/override", json={"proceed_despite_exceptions": True})
    assert res_on.status_code == 200
    assert res_on.json()["proceed_despite_exceptions"] is True
    assert session.state.proceed_despite_exceptions is True

    # Toggle OFF
    res_off = test_client.post("/api/pipeline/eliminations/override", json={"proceed_despite_exceptions": False})
    assert res_off.status_code == 200
    assert res_off.json()["proceed_despite_exceptions"] is False
    assert session.state.proceed_despite_exceptions is False
