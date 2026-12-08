"""Tests for Entity Rename & Code Change Propagation and Self-Healing Run Reconciliation."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.elimination_engine import EliminationPair, EliminationResult, EliminationVoucher
from fs_conso.core.mapper import MappingDecision
from fs_conso.core.run_manager import RunManager
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.core.validator import ValidationResult
from fs_conso.models.goodwill import GoodwillAdjustmentItem, GoodwillEntityData, GoodwillSchedule
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance, StandardizedRow, StandardizedTrialBalance


def _build_full_populated_state(company_id: str, parent_code: str, parent_name: str, sub_code: str = "A") -> ConsolidationState:
    return ConsolidationState(
        company_id=company_id,
        period="2025-03-31",
        missing_prerequisites=[f"Missing Trial Balance for 1 active entities: OLD"],
        raw_tbs=[
            RawTrialBalance(
                entity_code=parent_code,
                entity_name=parent_name,
                period="2025-03-31",
                currency="INR",
                rows=[
                    RawTBRow(account_code="1002", account_description="Cash", debit=100.0, credit=0.0, amount=100.0, ic_flag="Y", ic_counterparty=sub_code, ic_counterparty_code=sub_code),
                    RawTBRow(account_code="3100", account_description="Equity", debit=0.0, credit=100.0, amount=-100.0),
                ],
            ),
            RawTrialBalance(
                entity_code=sub_code,
                entity_name="Sub Alpha",
                period="2025-03-31",
                currency="INR",
                rows=[
                    RawTBRow(account_code="2002", account_description="Payable", debit=0.0, credit=50.0, amount=-50.0, ic_flag="Y", ic_counterparty=parent_code, ic_counterparty_code=parent_code),
                    RawTBRow(account_code="1002", account_description="Cash", debit=50.0, credit=0.0, amount=50.0),
                ],
            ),
        ],
        validation_results=[
            ValidationResult(entity_code=parent_code, period="2025-03-31", is_valid=True),
            ValidationResult(entity_code=sub_code, period="2025-03-31", is_valid=True),
        ],
        standardized_tbs=[
            StandardizedTrialBalance(
                entity_code=parent_code,
                period="2025-03-31",
                currency="INR",
                rows=[StandardizedRow(account_code="A120401", account_description="Cash", amount=100.0, local_account_code="1002", local_description="Cash", entity_code=parent_code, currency="INR")],
            ),
            StandardizedTrialBalance(
                entity_code=sub_code,
                period="2025-03-31",
                currency="INR",
                rows=[StandardizedRow(account_code="A120401", account_description="Cash", amount=50.0, local_account_code="1002", local_description="Cash", entity_code=sub_code, currency="INR")],
            ),
        ],
        mapping_decisions=[
            MappingDecision(entity_code=parent_code, local_code="1002", local_description="Cash", group_code="A120401", group_description="Cash", confidence=1.0, method="DETERMINISTIC", needs_review=False),
            MappingDecision(entity_code=sub_code, local_code="1002", local_description="Cash", group_code="A120401", group_description="Cash", confidence=1.0, method="DETERMINISTIC", needs_review=False),
        ],
        translated_tbs=[
            TranslatedTrialBalance(
                entity_code=parent_code,
                entity_name=parent_name,
                period="2025-03-31",
                source_currency="INR",
                reporting_currency="INR",
                rows=[TranslatedRow(account_code="A120401", account_description="Cash", source_currency="INR", source_amount=100.0, rate_applied=1.0, rate_type="Closing", translated_amount=100.0)],
                total_translated=0.0,
            ),
            TranslatedTrialBalance(
                entity_code=sub_code,
                entity_name="Sub Alpha",
                period="2025-03-31",
                source_currency="INR",
                reporting_currency="INR",
                rows=[TranslatedRow(account_code="A120401", account_description="Cash", source_currency="INR", source_amount=50.0, rate_applied=1.0, rate_type="Closing", translated_amount=50.0)],
                total_translated=0.0,
            ),
        ],
        elimination_result=EliminationResult(
            pairs=[
                EliminationPair(
                    pair_id="p1",
                    entity_code=parent_code,
                    account_code="A120101",
                    account_description="IC Receivable",
                    counterparty_code=sub_code,
                    entity_amount=50.0,
                    counterparty_amount=-50.0,
                )
            ],
            vouchers=[
                EliminationVoucher(
                    voucher_id="v1",
                    entity_code=parent_code,
                    counterparty_code=sub_code,
                    debit_account="L210101",
                    credit_account="A120101",
                    eliminated_amount=50.0,
                    entity_allocations={parent_code: -50.0, sub_code: 50.0},
                )
            ],
            matched_count=1,
            matrix={parent_code: {sub_code: 50.0}, sub_code: {parent_code: -50.0}},
            exception_matrix_rows=[{"entity_code": parent_code, "counterparty_code": sub_code, "delta": 0.0}],
        ),
        goodwill_schedule=GoodwillSchedule(
            company_id=company_id,
            period="2025-03-31",
            reporting_currency="INR",
            parent_entity_code=parent_code,
            entities=[parent_code, sub_code],
            adjustments=[GoodwillAdjustmentItem(id="adj-1", name="PPA", amounts_by_entity={parent_code: 0.0, sub_code: 10.0})],
            data_by_entity={
                parent_code: GoodwillEntityData(entity_code=parent_code, entity_name=parent_name, is_parent=True, share_capital_amount=100.0),
                sub_code: GoodwillEntityData(entity_code=sub_code, entity_name="Sub Alpha", is_parent=False, share_capital_amount=50.0, investment_amount=70.0, goodwill_amount=10.0),
            },
            is_completed=True,
            total_goodwill=10.0,
        ),
        consolidated_tb=ConsolidatedTrialBalance(
            period="2025-03-31",
            currency="INR",
            parent_entity_code=parent_code,
            subsidiary_codes=[sub_code],
            entity_codes=[parent_code, sub_code],
            rows=[
                ConsolidatedRow(
                    account_code="A120401",
                    account_description="Cash",
                    entity_balances={parent_code: 100.0, sub_code: 50.0},
                    entity_eliminations={parent_code: 0.0, sub_code: 0.0},
                    total_entities=150.0,
                    consolidated_total=150.0,
                ),
                ConsolidatedRow(
                    account_code="E210101",
                    account_description="Equity",
                    entity_balances={parent_code: -100.0, sub_code: -50.0},
                    entity_eliminations={parent_code: 0.0, sub_code: 0.0},
                    total_entities=-150.0,
                    consolidated_total=-150.0,
                ),
            ],
        ),
        current_step=7,
        completed_steps=[1, 2, 3, 4, 5, 6, 7],
        is_blocked=False,
    )


@pytest.fixture
def isolated_env():
    tmp_dir = Path(tempfile.mkdtemp(prefix="test_rename_prop_"))
    cm = CompanyManager(workspaces_dir=tmp_dir / "workspaces")
    rm = RunManager(company_mgr=cm)

    import fs_conso.web.app as web_app

    orig_cm = web_app.company_manager
    orig_rm = web_app.run_manager
    orig_comp = web_app.session.active_company_id
    orig_run = web_app.session.active_run_id
    orig_run_name = web_app.session.active_run_name
    orig_launcher = web_app.session.is_launcher_active
    orig_state = web_app.session.state

    web_app.company_manager = cm
    web_app.run_manager = rm
    web_app.session.active_company_id = None
    web_app.session.active_run_id = None
    web_app.session.active_run_name = None
    web_app.session.is_launcher_active = True
    web_app.session.state = None

    try:
        yield cm, rm, web_app, TestClient(web_app.app), tmp_dir
    finally:
        web_app.company_manager = orig_cm
        web_app.run_manager = orig_rm
        web_app.session.active_company_id = orig_comp
        web_app.session.active_run_id = orig_run
        web_app.session.active_run_name = orig_run_name
        web_app.session.is_launcher_active = orig_launcher
        web_app.session.state = orig_state
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_forward_propagation_across_unlocked_and_audit_locked_runs(isolated_env):
    cm, rm, web_app, client, _ = isolated_env
    coa = COAParser.parse_file(COAParser.generate_template_bytes(), "coa.xlsx")
    if coa.get_item("A120401"):
        coa.get_item("A120401").level_0_account = "Cash and Cash Equivalents"
    cm.create_or_update_profile(
        company_name="Client_2",
        company_code="C2",
        reporting_currency="INR",
        subsidiaries=[{"entity_code": "A", "entity_name": "Sub Alpha", "input_currency": "INR", "ownership_pct": 100.0, "acquisition_date": "2024-03-31"}],
        coa=coa,
        coa_filename="coa.xlsx",
    )
    prof = cm.get_company("c2")
    prof.add_mapping("C2", "1002", "A120401")
    cm.save_company(prof)

    # Create two runs: one completed/unlocked and one Audit-Locked
    r1 = rm.create_run("c2", "2025-03-31", run_name="FY25 Active Close")
    r2 = rm.create_run("c2", "2024-03-31", run_name="FY24 Audited Baseline")
    rm.save_run_state("c2", r1["run_id"], _build_full_populated_state("c2", "C2", "Client_2", "A"))
    rm.save_run_state("c2", r2["run_id"], _build_full_populated_state("c2", "C2", "Client_2", "A"))
    rm.audit_lock_run(r2["run_id"], "CA Auditor", "Signed off baseline", "c2")

    # Rename parent (C2 / Client_2 -> APOLLO / Apollo Hospitals) and subsidiary name (Sub Alpha -> Apollo Diagnostic)
    update_payload = {
        "company_name": "Apollo Hospitals",
        "company_code": "APOLLO",
        "reporting_currency": "INR",
        "number_of_subsidiaries": 1,
        "subsidiaries": [
            {"entity_code": "A", "entity_name": "Apollo Diagnostic", "input_currency": "INR", "ownership_pct": 100.0, "acquisition_date": "2024-03-31"}
        ],
        "auto_fetch_logo": False,
    }
    res = client.put("/api/companies/c2", data={"profile_json": json.dumps(update_payload)})
    assert res.status_code == 200, res.text

    # Historical mappings updated
    prof_after = cm.get_company("c2")
    assert prof_after.get_mapping("APOLLO", "1002") == "A120401"
    assert prof_after.get_mapping("C2", "1002") is None

    # Both unlocked and Audit-Locked runs updated cleanly with zero C2 leftovers and intact run_name & lock seals
    for rid, expected_name, expect_locked in ((r1["run_id"], "FY25 Active Close", False), (r2["run_id"], "FY24 Audited Baseline", True)):
        rec = rm.get_run(rid, "c2")
        assert rec["run_name"] == expected_name
        assert rec["company_name"] == "Apollo Hospitals"
        assert rec["company_code"] == "APOLLO"
        assert rec["is_audit_locked"] is expect_locked
        st = rec["state"]
        assert [tb["entity_code"] for tb in st["raw_tbs"]] == ["APOLLO", "A"]
        assert [tb["entity_name"] for tb in st["raw_tbs"]] == ["Apollo Hospitals", "Apollo Diagnostic"]
        assert st["raw_tbs"][1]["rows"][0]["ic_counterparty"] == "APOLLO"
        assert [d["entity_code"] for d in st["mapping_decisions"]] == ["APOLLO", "A"]
        assert [tb["entity_code"] for tb in st["translated_tbs"]] == ["APOLLO", "A"]
        assert st["elimination_result"]["pairs"][0]["entity_code"] == "APOLLO"
        assert "APOLLO" in st["elimination_result"]["vouchers"][0]["entity_allocations"]
        assert "APOLLO" in st["elimination_result"]["matrix"]
        assert st["goodwill_schedule"]["parent_entity_code"] == "APOLLO"
        assert st["goodwill_schedule"]["entities"] == ["APOLLO", "A"]
        assert st["goodwill_schedule"]["data_by_entity"]["APOLLO"]["entity_name"] == "Apollo Hospitals"
        assert st["goodwill_schedule"]["data_by_entity"]["A"]["entity_name"] == "Apollo Diagnostic"
        assert st["goodwill_schedule"]["total_goodwill"] == 10.0
        assert st["consolidated_tb"]["entity_codes"] == ["APOLLO", "A"]
        assert "APOLLO" in st["consolidated_tb"]["rows"][0]["entity_balances"]
        assert "C2" not in st["consolidated_tb"]["rows"][0]["entity_balances"]


def test_self_healing_reconciliation_on_resume_of_drifted_run(isolated_env):
    cm, rm, web_app, client, _ = isolated_env
    coa = COAParser.parse_file(COAParser.generate_template_bytes(), "coa.xlsx")
    if coa.get_item("A120401"):
        coa.get_item("A120401").level_0_account = "Cash and Cash Equivalents"
    cm.create_or_update_profile(
        company_name="Client_2",
        company_code="C2",
        reporting_currency="INR",
        subsidiaries=[{"entity_code": "A", "entity_name": "Sub Alpha", "input_currency": "INR", "ownership_pct": 100.0, "acquisition_date": "2024-03-31"}],
        coa=coa,
        coa_filename="coa.xlsx",
    )
    r1 = rm.create_run("c2", "2025-03-31", run_name="Pre-Fix Drifted Run")
    rm.save_run_state("c2", r1["run_id"], _build_full_populated_state("c2", "C2", "Client_2", "A"))

    # Simulate profile having been renamed BEFORE our propagation fix existed (bypassing propagation)
    prof = cm.get_company("c2")
    prof.company_code = "APOLLO"
    prof.company_name = "Apollo Hospitals"
    prof.entity_hierarchy.parent_code = "APOLLO"
    old_parent = prof.entity_hierarchy.entities.pop("C2")
    old_parent.entity_code = "APOLLO"
    old_parent.entity_name = "Apollo Hospitals"
    prof.entity_hierarchy.entities = {"APOLLO": old_parent, **prof.entity_hierarchy.entities}
    prof.entity_hierarchy.entities["A"].parent_entity_code = "APOLLO"
    prof.historical_mappings = [{"entity": "C2", "local_code": "1002", "group_code": "A120401"}]
    cm.save_company(prof)

    # Resume the drifted run -> must auto-reconcile C2 -> APOLLO and mark perimeter 100% complete
    res = client.post("/api/runs/resume", json={"run_id": r1["run_id"]})
    assert res.status_code == 200, res.text
    rdata = res.json()
    assert rdata["completed_steps"] == [1, 2, 3, 4, 5, 6, 7]

    st = client.get("/api/status").json()
    assert st["is_perimeter_complete"] is True
    assert st["missing_entities"] == []

    pdata = client.get("/api/pipeline-data").json()
    assert [tb["entity_code"] for tb in pdata["raw_tbs"]] == ["APOLLO", "A"]
    assert [tb["entity_name"] for tb in pdata["raw_tbs"]] == ["Apollo Hospitals", "Sub Alpha"]
    assert cm.get_company("c2").get_mapping("APOLLO", "1002") == "A120401"
