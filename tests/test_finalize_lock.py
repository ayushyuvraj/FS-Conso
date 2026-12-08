"""Tests for Step 7 Finish read-only lock, backend guards, UI morph & unification contracts."""

from pathlib import Path
import pytest
from starlette.testclient import TestClient

from fs_conso.web.app import app, session
from fs_conso.agent.state import ConsolidationState
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
from fs_conso.core.aggregator import ConsolidatedTrialBalance, ConsolidatedRow


@pytest.fixture
def isolated_finalized_client():
    """Provides a TestClient with an isolated in-memory ConsolidationState (no disk pollution)."""
    client = TestClient(app)
    orig_state = session.state
    orig_cid = session.active_company_id
    orig_rid = session.active_run_id
    orig_rname = session.active_run_name

    try:
        session.active_company_id = "c2"
        session.active_run_id = None
        session.active_run_name = None
        session.state = ConsolidationState(
            period="2024-03-31",
            reporting_currency="INR",
            raw_tbs=[RawTrialBalance(entity_code="P", period="2024-03-31", currency="INR", rows=[RawTBRow(account_code="100", account_description="Cash", debit=100.0, credit=0.0, amount=100.0)])],
            consolidated_tb=ConsolidatedTrialBalance(period="2024-03-31", currency="INR", entity_codes=["P"], rows=[ConsolidatedRow(account_code="A100", account_description="Cash", entity_balances={"P": 100.0}, total_entities=100.0, consolidated_total=100.0)], total_consolidated=0.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            is_finalized=False,
        )
        yield client
    finally:
        session.state = orig_state
        session.active_company_id = orig_cid
        session.active_run_id = orig_rid
        session.active_run_name = orig_rname


def test_backend_finalized_lock_blocks_all_mutations_and_allows_reads_and_unlock(isolated_finalized_client):
    client = isolated_finalized_client

    # 1. Finalize via Step 7 Finish endpoint
    res = client.post("/api/pipeline/finalize")
    assert res.status_code == 200
    assert res.json()["is_finalized"] is True
    assert session.state.is_finalized is True

    # 2. Assert every mutating endpoint returns HTTP 400 while finalized
    locked_calls = [
        ("POST", "/api/reset-baseline", {}),
        ("POST", "/api/runs/denomination", {"denomination": "lakhs"}),
        ("POST", "/api/pipeline/confirm-ingestion", {"entities": []}),
        ("POST", "/api/pipeline/run-mapping", {}),
        ("POST", "/api/confirm-ingestion-mappings", {"overrides": []}),
        ("POST", "/api/hitl/resolve", {"entity_code": "P", "local_code": "100", "group_code": "A100", "reasoning": "test"}),
        ("POST", "/api/hitl/batch-resolve", {"entity_code": "P"}),
        ("POST", "/api/pipeline/remap", {}),
        ("POST", "/api/pipeline/eliminations/override", {"proceed_despite_exceptions": True}),
        ("POST", "/api/pipeline/eliminations/resolve-hitl", {"row_id": "r1", "counterparty_row_id": "r2"}),
        ("POST", "/api/pipeline/goodwill/update", {}),
        ("POST", "/api/pipeline/goodwill/add-adjustment", {"name": "Adj"}),
        ("POST", "/api/pipeline/goodwill/delete-adjustment", {"id": "adj-1"}),
        ("POST", "/api/pipeline/goodwill/confirm", {}),
        ("POST", "/api/run-pipeline", {}),
    ]
    for method, url, payload in locked_calls:
        resp = client.request(method, url, json=payload)
        assert resp.status_code == 400, f"{url} should return 400 when finalized, got {resp.status_code}"
        assert "finalized and locked" in resp.json().get("detail", "").lower(), f"Missing lock message for {url}"

    # 3. Multipart upload endpoints must also reject with 400 when finalized
    dummy_file = ("test.csv", b"Account,Description,Debit,Credit\n100,Cash,100,0\n", "text/csv")
    up_batch = client.post("/api/upload-batch", files={"files": dummy_file})
    assert up_batch.status_code == 400
    assert "finalized and locked" in up_batch.json().get("detail", "").lower()

    up_single = client.post(
        "/api/pipeline/single-entity-upload",
        data={"entity_code": "P"},
        files={"file": dummy_file},
    )
    assert up_single.status_code == 400
    assert "finalized and locked" in up_single.json().get("detail", "").lower()

    up_tb = client.post(
        "/api/upload-tb",
        data={"entity_code": "P"},
        files={"file": dummy_file},
    )
    assert up_tb.status_code == 400
    assert "finalized and locked" in up_tb.json().get("detail", "").lower()

    # 4. Read-only & Export endpoints remain accessible (200)
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/pipeline-data").status_code == 200
    assert client.get("/api/pipeline/goodwill").status_code == 200
    assert client.get("/api/pipeline/eliminations/exception-report").status_code == 200

    # 5. Unlock re-opens mutations
    unlock_res = client.post("/api/pipeline/unlock")
    assert unlock_res.status_code == 200
    assert unlock_res.json()["is_finalized"] is False
    assert session.state.is_finalized is False

    override_res = client.post("/api/pipeline/eliminations/override", json={"proceed_despite_exceptions": True})
    assert override_res.status_code == 200
    assert override_res.json()["proceed_despite_exceptions"] is True


def test_ui_unification_morph_and_finalize_lock_contracts():
    """Verify Step 2/3 tab sync, Step 3/6 strip removal, Morph CSS, and Sidebar/Step read-only bindings."""
    html = Path("fs_conso/web/templates/index.html").read_text(encoding="utf-8")
    css = Path("fs_conso/web/static/css/style.css").read_text(encoding="utf-8")
    js = Path("fs_conso/web/static/js/app.js").read_text(encoding="utf-8")

    # Redundant sidebar Workflow Actions buttons have been removed
    assert 'id="btn-sidebar-consolidate"' not in html
    assert 'id="btn-sidebar-batch-ingest"' not in html
    assert "Workflow Actions" not in html

    # Morph transition & unified 2-line entity tab styles
    assert ".step-morph-forward" in css
    assert ".step-morph-backward" in css
    assert "prefers-reduced-motion" in css
    assert ".entity-tab-btn" in css

    # Step 2 Refresh Mapping button is icon-only ghost button (no visible "Refresh Mapping" span)
    assert "<span>Refresh Mapping</span>" not in js
    assert 'id="btn-refresh-mapping"' in js

    # Shared unified 2-line Entity Tabs across Steps 2 & 3
    assert "function _renderUnifiedEntityTabsHtml(" in js
    assert js.count("_renderUnifiedEntityTabsHtml(") >= 3  # definition + Step 2 + Step 3

    # Step 3 mid-page Currency Routing / FCTR / Net Translated strip removed
    assert "Currency Routing:" not in js
    assert "FCTR Reserve:" not in js
    assert "Net Translated:" not in js

    # Step 6 mid-page toolbar strip & L0/count buttons removed
    assert "Show All L0 Accounts" not in js
    assert "Active Balances Only" not in js
    assert "Showing <strong>" not in js
    assert 'id="step6-account-search"' in js

    # Morph transition tracking in switchStep/renderActiveStepContent
    assert "_applyStepMorphAnimation(" in js

    # Persistent Step 7 statement toolbar shell, body-only morph & unified ghost buttons
    assert 'id="step7-persistent-shell"' in js
    assert 'id="step7-persistent-actions"' in js
    assert 'id="step7-statement-body"' in js
    assert ".stmt-morph-forward" in css
    assert ".stmt-morph-backward" in css
    assert 'id="btn-cfs-company-format"' in js
    assert 'id="cfs-company-format-popover"' in js
    assert 'id="btn-cfs-reload-template"' in js
    assert 'id="btn-cfs-save-template"' in js
    assert "function _buildCommentsGhostBtnHtml(" in js
    assert "function _buildAuditLockGhostBtnHtml(" in js
    assert js.count("_buildCommentsGhostBtnHtml(") >= 3
    assert js.count("_buildAuditLockGhostBtnHtml(") >= 3
    assert 'id="btn-finish-pipeline"' in js

    # Comments drawer shares backdrop & mutual exclusion across drawers/popovers
    comments_open_fn = js.split("async function openRunCommentsDrawer(runId)")[1].split("function closeRunCommentsDrawer()")[0]
    assert "closeStep7Popovers" in comments_open_fn
    assert "closeAllDrawers" in comments_open_fn
    assert "drawer-backdrop" in comments_open_fn
    close_all_fn = js.split("function closeAllDrawers()")[1].split("function updateThresholdDisplay(")[0]
    assert "run-comments-drawer" in close_all_fn
    assert "closeStep7Popovers" in close_all_fn

    # Sticky table headers stay isolated inside .fin-table and below drawer backdrop/drawers
    assert "isolation: isolate" in css
    assert 'id="drawer-backdrop" onclick="closeAllDrawers()"' in html
    assert "z-[60] drawer-backdrop" in html
