"""Regression tests for Audit run integrity, completion/finalize guards, telemetry truth, and mid-pipeline resumption."""

import json
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.nodes import translator_node, elimination_node, goodwill_node
from fs_conso.agent.state import ConsolidationState, AgentNodeTrace
from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedRow
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.mapper import MappingDecision
from fs_conso.core.run_manager import run_manager
from fs_conso.core.translator import TranslatedTrialBalance, TranslatedRow
from fs_conso.models.goodwill import GoodwillSchedule, GoodwillEntityData
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow, StandardizedTrialBalance, StandardizedRow
from fs_conso.web.app import app, session


@pytest.fixture
def client():
    return TestClient(app)


def test_finalize_rejected_on_empty_or_incomplete_run(client):
    """Finalizing an empty or incomplete run must return HTTP 400 and never write completed_steps=[7]."""
    comp_res = client.get("/api/companies").json()
    comp_id = comp_res["companies"][0]["company_id"]

    import uuid
    create_res = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2026-03-31", "run_name": f"Finalize Test {uuid.uuid4().hex[:6]}"})
    assert create_res.status_code == 200
    run_id = create_res.json()["run"]["run_id"]

    fin_res = client.post("/api/pipeline/finalize")
    assert fin_res.status_code == 400
    assert "cannot finalize" in fin_res.json()["detail"].lower()

    saved = run_manager.get_run(run_id, comp_id)
    assert saved["is_finalized"] is False
    assert saved["is_completed"] is False
    assert saved["status"] == "IN_PROGRESS"
    assert saved["completed_steps"] == []


def test_save_run_state_requires_all_steps_for_completion():
    """RunManager.save_run_state must NOT mark a run completed if only terminal step [7] is present."""
    from fs_conso.core.company_manager import company_manager
    comps = company_manager.list_companies()
    comp_id = comps[0]["company_id"]
    import uuid
    rec = run_manager.create_run(comp_id, "2026-03-31", run_name=f"Partial State {uuid.uuid4().hex[:6]}")
    run_id = rec["run_id"]

    partial_state = ConsolidationState(
        company_id=comp_id,
        period="2026-03-31",
        current_step=7,
        completed_steps=[7],
        is_finalized=True,
    )
    run_manager.save_run_state(comp_id, run_id, partial_state)

    saved = run_manager.get_run(run_id, comp_id)
    assert saved["is_completed"] is False
    assert saved["is_finalized"] is False
    assert saved["status"] == "IN_PROGRESS"


def test_telemetry_never_fabricates_mapper_success_for_empty_run(client):
    """GET /api/runs/{run_id}/details must report PENDING for Step 2 when mapping never executed."""
    comps = client.get("/api/companies").json()["companies"]
    comp_id = comps[0]["company_id"]
    import uuid
    run_id = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2026-03-31", "run_name": f"Telemetry Test {uuid.uuid4().hex[:6]}"}).json()["run"]["run_id"]

    details = client.get(f"/api/runs/{run_id}/details").json()
    assert details["success"] is True
    step2 = next(s for s in details["step_breakdowns"] if s["step_number"] == 2)
    assert step2["status"] == "PENDING"
    assert "Step not yet executed." in step2["deterministic_summary"]


def test_resume_normalizes_corrupt_step_and_backfills_period(client):
    """Resuming a run with empty state.period and out-of-sync current_step=6 normalizes back to Step 1."""
    comps = client.get("/api/companies").json()["companies"]
    comp_id = comps[0]["company_id"]
    import uuid
    rec = run_manager.create_run(comp_id, "2025-03-31", run_name=f"Corrupt Resume {uuid.uuid4().hex[:6]}")
    run_id = rec["run_id"]

    # Corrupt run record on disk (missing raw_tbs, empty period, completed_steps=[5], current_step=6)
    run_file = run_manager._runs_dir(comp_id) / f"{run_id}.json"
    data = json.loads(run_file.read_text(encoding="utf-8"))
    data["current_step"] = 6
    data["completed_steps"] = [5]
    data["state"]["period"] = ""
    data["state"]["current_step"] = 6
    data["state"]["completed_steps"] = [5]
    run_file.write_text(json.dumps(data), encoding="utf-8")

    res = client.post("/api/runs/resume", json={"run_id": run_id})
    assert res.status_code == 200
    body = res.json()
    assert body["current_step"] == 1
    assert body["completed_steps"] == []
    assert body["is_completed"] is False

    status_body = client.get("/api/status").json()
    assert status_body["current_period"] == "2025-03-31"
    assert status_body["current_step"] == 1


def test_export_excel_does_not_leak_when_active_run_has_no_statements(client):
    """GET /api/export-excel must return HTTP 400 when the active run has no consolidated_tb."""
    comps = client.get("/api/companies").json()["companies"]
    comp_id = comps[0]["company_id"]
    import uuid
    client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2026-03-31", "run_name": f"Excel Guard {uuid.uuid4().hex[:6]}"})

    resp = client.get("/api/export-excel")
    assert resp.status_code == 400
    assert "not generated" in resp.json()["detail"].lower()


def test_mid_pipeline_skip_guards_preserve_completed_steps():
    """Resuming a halted run preserves completed Steps 3/4/5 outputs instead of overwriting them."""
    trans_tb = TranslatedTrialBalance(
        entity_code="C2",
        period="2025-03-31",
        source_currency="INR",
        reporting_currency="INR",
        rows=[TranslatedRow(account_code="A100", account_description="Cash", source_currency="INR", source_amount=500.0, rate_applied=1.0, rate_type="Closing", translated_amount=500.0)],
        total_translated=500.0,
    )
    elim_res = EliminationResult(pairs=[], vouchers=[], matched_count=0, tolerance_warning_count=0, exception_count=0, unresolved_hitl_count=0)
    gw = GoodwillSchedule(
        company_id="c2",
        period="2025-03-31",
        reporting_currency="INR",
        parent_entity_code="C2",
        entities=["C2", "A"],
        data_by_entity={
            "C2": GoodwillEntityData(entity_code="C2", entity_name="Parent", is_parent=True, currency="INR", needs_hitl=False),
            "A": GoodwillEntityData(entity_code="A", entity_name="Sub A", is_parent=False, currency="INR", investment_account_code="A110", investment_amount=12345.0, needs_hitl=False, goodwill_amount=2345.0),
        },
        is_completed=True,
        total_goodwill=2345.0,
    )

    state = ConsolidationState(
        company_id="c2",
        period="2025-03-31",
        raw_tbs=[RawTrialBalance(entity_code="C2", period="2025-03-31", currency="INR", rows=[RawTBRow(account_code="100", account_description="Cash", debit=500.0, credit=0.0, amount=500.0)])],
        standardized_tbs=[StandardizedTrialBalance(entity_code="C2", period="2025-03-31", currency="INR", rows=[StandardizedRow(account_code="A100", account_description="Cash", amount=500.0, local_account_code="100", entity_code="C2", currency="INR")])],
        mapping_decisions=[MappingDecision(entity_code="C2", local_code="100", local_description="Cash", group_code="A100", group_description="Cash", confidence=1.0, method="DIRECT_CODE_MATCH", needs_review=False)],
        translated_tbs=[trans_tb],
        elimination_result=elim_res,
        goodwill_schedule=gw,
        completed_steps=[1, 2, 3, 4, 5],
        current_step=6,
    )

    s1 = translator_node(state)
    assert s1.translated_tbs[0].total_translated == 500.0
    s2 = elimination_node(s1)
    assert s2.elimination_result is elim_res
    s3 = goodwill_node(s2)
    assert s3.goodwill_schedule.data_by_entity["A"].investment_amount == 12345.0
    assert s3.current_step == 6


def test_legacy_tolerance_warning_enum_deserializes():
    """Legacy runs storing status='TOLERANCE_WARNING' must hydrate cleanly without dropping state."""
    from fs_conso.models.elimination import EliminationPair, EliminationStatus
    p = EliminationPair(
        entity_code="C2",
        account_code="L310",
        account_description="IC Loan",
        counterparty_code="A",
        entity_amount=100.0,
        counterparty_amount=-99.0,
        status="TOLERANCE_WARNING",
    )
    assert p.status == EliminationStatus.TOLERANCE_WARNING

