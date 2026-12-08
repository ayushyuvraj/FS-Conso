"""Unit and integration tests for Financial Statement Builder, Cell Lineage Tracker, and Agent Tracing."""

import pytest
from fastapi.testclient import TestClient
from fs_conso.web.app import app
from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedRow
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.lineage_tracker import LineageTracker
from fs_conso.agent.state import ConsolidationState, AgentNodeTrace


@pytest.fixture
def client():
    """FastAPI TestClient fixture."""
    return TestClient(app)


@pytest.fixture
def sample_conso_tb():
    """Generates a balanced sample Consolidated Trial Balance."""
    return ConsolidatedTrialBalance(
        period="FY2023-24",
        currency="INR",
        entity_codes=["Company_P", "Company_S1", "Company_S2"],
        rows=[
            ConsolidatedRow(
                account_code="1001",
                account_description="Property, plant and equipment",
                entity_balances={"Company_P": 5000000.0, "Company_S1": 2000000.0, "Company_S2": 1000000.0},
                total_entities=8000000.0,
                eliminations=0.0,
                consolidated_total=8000000.0,
                formula="=SUM(C4:E4) - F4"
            ),
            ConsolidatedRow(
                account_code="1205",
                account_description="Cash and cash equivalents",
                entity_balances={"Company_P": 1500000.0, "Company_S1": 500000.0, "Company_S2": 200000.0},
                total_entities=2200000.0,
                eliminations=0.0,
                consolidated_total=2200000.0,
                formula="=SUM(C5:E5) - F5"
            ),
            ConsolidatedRow(
                account_code="3101",
                account_description="Equity share capital",
                entity_balances={"Company_P": 6000000.0, "Company_S1": 1500000.0, "Company_S2": 500000.0},
                total_entities=8000000.0,
                eliminations=0.0,
                consolidated_total=8000000.0,
                formula="=SUM(C6:E6) - F6"
            ),
            ConsolidatedRow(
                account_code="3302",
                account_description="Trade payables",
                entity_balances={"Company_P": 1200000.0, "Company_S1": 800000.0, "Company_S2": 400000.0},
                total_entities=2400000.0,
                eliminations=200000.0,
                consolidated_total=2200000.0,
                formula="=SUM(C7:E7) - F7"
            ),
            ConsolidatedRow(
                account_code="4101",
                account_description="Revenue from operations",
                entity_balances={"Company_P": 9000000.0, "Company_S1": 4000000.0, "Company_S2": 2000000.0},
                total_entities=15000000.0,
                eliminations=500000.0,
                consolidated_total=14500000.0,
                formula="=SUM(C8:E8) - F8"
            ),
            ConsolidatedRow(
                account_code="5101",
                account_description="Cost of materials consumed",
                entity_balances={"Company_P": 4500000.0, "Company_S1": 2000000.0, "Company_S2": 1000000.0},
                total_entities=7500000.0,
                eliminations=500000.0,
                consolidated_total=7000000.0,
                formula="=SUM(C9:E9) - F9"
            ),
        ],
        total_consolidated=0.0
    )


def test_financial_statement_builder_bs(sample_conso_tb):
    """Verifies IND AS Consolidated Balance Sheet generation and balance check."""
    bs = FinancialStatementBuilder.build_balance_sheet(sample_conso_tb)
    assert bs is not None
    assert "rows" in bs
    assert "columns" in bs
    assert "Company_P" in bs["columns"]
    assert "Total Entities" in bs["columns"]
    assert "Consolidated Net" in bs["columns"]

    # Check Total Assets == Total Equity and Liabilities
    total_assets_row = next((r for r in bs["rows"] if r["tag"] == "TOTAL_ASSETS"), None)
    total_eq_liab_row = next((r for r in bs["rows"] if r["tag"] == "TOTAL_EQUITY_LIAB"), None)

    assert total_assets_row is not None
    assert total_eq_liab_row is not None
    # 8,000,000 (PPE) + 2,200,000 (Cash) = 10,200,000
    assert total_assets_row["values"]["consolidated_net"] == 10200000.0
    # 8,000,000 (Equity) + 2,200,000 (Payables) = 10,200,000
    assert total_eq_liab_row["values"]["consolidated_net"] == 10200000.0
    assert bs["is_balanced"] is True


def test_financial_statement_builder_pl(sample_conso_tb):
    """Verifies IND AS Consolidated Statement of Profit & Loss calculation."""
    pl = FinancialStatementBuilder.build_profit_and_loss(sample_conso_tb)
    assert pl is not None
    assert len(pl["rows"]) > 0

    rev_row = next((r for r in pl["rows"] if r["tag"] == "REV_OPS"), None)
    exp_row = next((r for r in pl["rows"] if r["tag"] == "OP_EXP"), None)
    pbt_row = next((r for r in pl["rows"] if r["tag"] == "PBT"), None)

    assert rev_row is not None
    assert exp_row is not None
    assert pbt_row is not None
    assert rev_row["values"]["consolidated_net"] == 14500000.0
    assert exp_row["values"]["consolidated_net"] == 7000000.0
    # PBT = Revenue - Expenses = 14,500,000 - 7,000,000 = 7,500,000
    assert pbt_row["values"]["consolidated_net"] == 7500000.0


def test_lineage_tracker_query(sample_conso_tb):
    """Verifies multi-tier lineage resolution for cash and payables."""
    state = ConsolidationState(
        consolidated_tb=sample_conso_tb,
        audit_trail=[
            {"timestamp": "2026-11-24T00:00:00", "stage": "Ingestion", "agent": "ValidatorAgent", "action": "Validated", "status": "PASSED"}
        ]
    )

    # Test exact cash query
    cash_res = LineageTracker.trace_account("Cash and cash equivalents", state)
    assert cash_res["found"] is True
    assert cash_res["target"]["account_code"] == "1205"
    assert len(cash_res["lineage_graph"]) >= 4

    # Check tiers exist
    tiers = [node["tier"] for node in cash_res["lineage_graph"]]
    assert 1 in tiers  # Raw TB
    assert 2 in tiers  # Ind AS 21 FX
    assert 4 in tiers  # Consolidated TB
    assert 5 in tiers  # Statement schedule


def test_api_agent_traces_and_audit_export(sample_conso_tb, monkeypatch):
    """Verifies FastAPI endpoints for agent traces, statements, and audit export."""
    from fs_conso.web import app as web_app
    monkeypatch.setattr(
        web_app.session,
        "state",
        ConsolidationState(
            consolidated_tb=sample_conso_tb,
            audit_trail=[
                {"timestamp": "2026-11-24T00:00:00", "stage": "Ingestion", "agent": "ValidatorAgent", "action": "Validated", "status": "PASSED"}
            ],
        ),
    )
    client = TestClient(app)

    # Status endpoint includes total_agent_traces
    res_status = client.get("/api/status")
    assert res_status.status_code == 200
    status_data = res_status.json()
    assert "total_agent_traces" in status_data

    # Agent traces endpoint
    res_traces = client.get("/api/agent-traces")
    assert res_traces.status_code == 200
    traces_data = res_traces.json()
    assert "traces" in traces_data
    assert "total_nodes_executed" in traces_data

    # Lineage endpoint
    res_lineage = client.get("/api/lineage/Cash")
    assert res_lineage.status_code == 200
    lineage_data = res_lineage.json()
    assert lineage_data["found"] is True

    # Audit export JSON
    res_export_json = client.get("/api/audit-trail/export?format=json")
    assert res_export_json.status_code == 200
    assert "application/json" in res_export_json.headers["content-type"]

    # Audit export CSV
    res_export_csv = client.get("/api/audit-trail/export?format=csv")
    assert res_export_csv.status_code == 200
    assert "text/csv" in res_export_csv.headers["content-type"]


def test_observability_section_and_telemetry():
    """Verifies observability telemetry fields and UI two-section architecture."""
    client = TestClient(app)

    # 1. Telemetry in /api/status
    res_status = client.get("/api/status")
    assert res_status.status_code == 200
    status_data = res_status.json()
    assert "token_usage" in status_data
    assert "prompt_tokens" in status_data["token_usage"]
    assert "completion_tokens" in status_data["token_usage"]
    assert "total_tokens" in status_data["token_usage"]
    assert "halted_node" in status_data
    assert "halted_stage" in status_data
    assert "remediation_items" in status_data
    assert isinstance(status_data["remediation_items"], list)

    # 2. Telemetry in /api/pipeline-data
    res_pipe = client.get("/api/pipeline-data")
    assert res_pipe.status_code == 200
    pipe_data = res_pipe.json()
    assert "token_usage" in pipe_data
    assert "halted_node" in pipe_data
    assert "remediation_items" in pipe_data

    # 3. Three-Section Collapsible Architecture in index.html (Companies, Pipeline, Audit)
    res_index = client.get("/")
    assert res_index.status_code == 200
    html = res_index.text
    assert ('id="nav-item-pipeline"' in html or 'id="nav-btn-run"' in html)
    assert ('id="nav-item-audit"' in html or 'id="nav-btn-audit"' in html)
    assert 'id="nav-item-companies"' in html
    assert 'id="sidebar-nav"' in html
    assert 'kpmg-logo.svg' in html
    assert 'id="view-pipeline-run"' in html
    assert 'id="view-observability"' in html
    assert 'id="step-btn-6"' in html
    assert 'id="step-btn-7"' in html
    assert 'id="step-btn-8"' not in html


def test_finalization_lifecycle_and_freeze(client):
    """Verifies that finalizing a completed run freezes modifications and unlocking restores editability."""
    from fs_conso.web.app import session
    from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
    from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedRow

    # Ensure baseline is initialized and populated with completed step 1..6 state
    client.post("/api/reset-baseline")
    session.state.raw_tbs = [
        RawTrialBalance(
            entity_code="P",
            period="2024-03-31",
            currency="INR",
            rows=[RawTBRow(account_code="100", account_description="Cash", debit=100.0, credit=0.0, amount=100.0)],
        )
    ]
    session.state.consolidated_tb = ConsolidatedTrialBalance(
        period="2024-03-31",
        currency="INR",
        entity_codes=["P"],
        rows=[ConsolidatedRow(account_code="A100", account_description="Cash", entity_balances={"P": 100.0}, total_entities=100.0, consolidated_total=100.0)],
        total_consolidated=0.0,
    )
    session.state.completed_steps = [1, 2, 3, 4, 5, 6]
    session.state.current_step = 7

    # 1. Verify initial is_finalized status is False
    res = client.get("/api/status")
    assert res.status_code == 200
    assert res.json().get("is_finalized") is False

    # 2. Finalize the run
    fin_res = client.post("/api/pipeline/finalize")
    assert fin_res.status_code == 200
    assert fin_res.json().get("is_finalized") is True

    # 3. Status must reflect is_finalized = True
    status_res = client.get("/api/status")
    assert status_res.status_code == 200
    assert status_res.json().get("is_finalized") is True

    # 4. Mutation attempts (e.g. reset baseline) must be blocked
    block_res = client.post("/api/reset-baseline")
    assert block_res.status_code == 400
    assert "finalized and locked" in block_res.json()["detail"].lower()

    # 5. Unlock the run
    unlock_res = client.post("/api/pipeline/unlock")
    assert unlock_res.status_code == 200
    assert unlock_res.json().get("is_finalized") is False

    # 6. Status must reflect is_finalized = False
    status_unlocked = client.get("/api/status")
    assert status_unlocked.status_code == 200
    assert status_unlocked.json().get("is_finalized") is False


def test_top_nav_pipe_separator_and_normal_currency(client):
    """Verifies pipe separator and normal currency font in index.html top nav bar."""
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    assert 'id="header-period-curr-wrap"' in html
    # Must use pipe separator |
    assert '|' in html
    # Must not have bold font on disp-curr
    assert 'font-mono text-kpmg-blue font-bold" id="disp-curr"' not in html


def test_top_nav_run_id_and_lock_pill(client):
    """Verifies Run ID subtitle and quiet lock pill element in top nav."""
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    assert 'id="header-active-company-name"' in html
    assert 'id="header-active-run-id"' in html
    assert 'id="header-active-lock-pill"' in html
    assert 'text-[10px] font-mono' in html


def test_run_branching_and_versioned_lineage(client):
    """Verifies that unlocking a finalized run creates a versioned revision (v2) and preserves parent."""
    from fs_conso.core.run_manager import run_manager
    from fs_conso.web.app import session

    # 1. Initialize active company and fresh run
    comp_res = client.get("/api/companies")
    assert comp_res.status_code == 200
    companies = comp_res.json().get("companies", [])
    if not companies:
        pytest.skip("No test companies available")
    comp_id = companies[0]["company_id"]

    import uuid
    create_res = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2026-11-30", "run_name": f"Branch Test {uuid.uuid4().hex[:6]}"})
    assert create_res.status_code == 200
    original_run_id = create_res.json()["run"]["run_id"]
    assert session.active_run_id == original_run_id

    # Populate completed pipeline state before finalizing
    from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
    from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedRow
    from fs_conso.core.run_manager import run_manager as rm
    session.state.raw_tbs = [
        RawTrialBalance(
            entity_code="P",
            period="2026-11-30",
            currency="INR",
            rows=[RawTBRow(account_code="100", account_description="Cash", debit=100.0, credit=0.0, amount=100.0)],
        )
    ]
    session.state.consolidated_tb = ConsolidatedTrialBalance(
        period="2026-11-30",
        currency="INR",
        entity_codes=["P"],
        rows=[ConsolidatedRow(account_code="A100", account_description="Cash", entity_balances={"P": 100.0}, total_entities=100.0, consolidated_total=100.0)],
        total_consolidated=0.0,
    )
    session.state.completed_steps = [1, 2, 3, 4, 5, 6]
    session.state.current_step = 7
    rm.save_run_state(comp_id, original_run_id, session.state)

    # 2. Finalize the run
    fin_res = client.post("/api/pipeline/finalize")
    assert fin_res.status_code == 200
    assert fin_res.json()["is_finalized"] is True

    parent_record = run_manager.get_run(original_run_id, comp_id)
    assert parent_record is not None
    assert parent_record.get("is_finalized") is True

    # 3. Unlock for editing -> should branch into v2
    unlock_res = client.post("/api/pipeline/unlock")
    assert unlock_res.status_code == 200
    data = unlock_res.json()
    assert data["is_finalized"] is False
    assert data["version"] == 2
    assert data["parent_run_id"] == original_run_id
    child_run_id = data["run_id"]
    assert child_run_id.endswith("_v2")
    assert session.active_run_id == child_run_id

    # 4. Verify parent remains finalized on disk
    parent_after = run_manager.get_run(original_run_id, comp_id)
    assert parent_after["is_finalized"] is True

    # 5. Verify child is unlocked on disk
    child_record = run_manager.get_run(child_run_id, comp_id)
    assert child_record is not None
    assert child_record["is_finalized"] is False
    assert child_record["version"] == 2
    assert child_record["parent_run_id"] == original_run_id

    # 6. Verify list_runs contains both parent and child with lineage
    runs_res = client.get(f"/api/runs?company_id={comp_id}")
    assert runs_res.status_code == 200
    all_runs = runs_res.json()["runs"]
    parent_in_list = next((r for r in all_runs if r["run_id"] == original_run_id), None)
    child_in_list = next((r for r in all_runs if r["run_id"] == child_run_id), None)
    assert parent_in_list is not None
    assert parent_in_list.get("is_finalized") is True
    assert child_in_list is not None
    assert child_in_list.get("is_finalized") is False
    assert child_in_list.get("parent_run_id") == original_run_id
    assert child_in_list.get("version") == 2


def test_pipeline_steps_api_endpoint(client):
    """Verify /api/pipeline/steps returns all dynamic steps from StepRegistry."""
    res = client.get("/api/pipeline/steps")
    assert res.status_code == 200
    data = res.json()
    assert data["total_steps"] >= 7
    assert data["terminal_step"]["step_number"] == 7
    assert data["terminal_step"]["name"] == "Statements"
    step_numbers = [s["step_number"] for s in data["steps"]]
    assert step_numbers == list(range(1, data["total_steps"] + 1))


def test_run_details_telemetry_endpoint(client):
    """Verify /api/runs/{run_id}/details returns deep telemetry with cost in USD and INR."""
    comps = client.get("/api/companies").json().get("companies", [])
    if not comps:
        return
    comp_id = comps[0]["company_id"]
    runs = client.get(f"/api/runs?company_id={comp_id}").json().get("runs", [])
    if not runs:
        # Create a run if needed
        import uuid
        create_res = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2024-03-31", "run_name": f"Telemetry Test {uuid.uuid4().hex[:6]}"})
        run_id = create_res.json()["run"]["run_id"]
    else:
        run_id = runs[0]["run_id"]

    res = client.get(f"/api/runs/{run_id}/details")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert "telemetry" in data
    assert "step_breakdown" in data
    telemetry = data["telemetry"]
    assert "prompt_tokens" in telemetry
    assert "completion_tokens" in telemetry
    assert "total_tokens" in telemetry
    assert "cost_usd" in telemetry
    assert "cost_inr" in telemetry
    assert "cost_inr_formatted" in telemetry
    assert "steps" in telemetry

    # Verify step breakdown structure
    breakdown = data["step_breakdown"]
    assert len(breakdown) >= 7
    for step_item in breakdown:
        assert "step_number" in step_item
        assert "name" in step_item
        assert "status" in step_item
        assert "deterministic_decisions" in step_item
        assert "llm_decisions" in step_item
        assert "cost_usd_formatted" in step_item
        assert "cost_inr_formatted" in step_item




