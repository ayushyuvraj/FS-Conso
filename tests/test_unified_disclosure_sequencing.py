"""Tests for Unified Step 7 Disclosures & Statement Notes Sequencing, Hierarchies, Sync & Template Inheritance."""

import json
import uuid
from pathlib import Path

import openpyxl
import pytest

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.company_manager import CompanyManager, CompanyProfile
from fs_conso.core.custom_disclosure_manager import CustomDisclosureManager
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.unified_disclosure_registry import (
    UnifiedDisclosureRegistry,
    UnifiedSequenceEntry,
    normalize_note_number,
    parse_note_number_tuple,
)
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.custom_disclosure import CustomDisclosureNote, InlineSegment
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance


def _make_sample_coa() -> ChartOfAccounts:
    items = {
        "A1001": COAItem(account_code="A1001", account_name="Buildings", fs_statement="BS", account_type=AccountClassification.ASSET, level_3="Assets", level_2="Non-Current Assets", level_1="Property, plant and equipment", is_level_0=True),
        "A1002": COAItem(account_code="A1002", account_name="Projects in Progress", fs_statement="BS", account_type=AccountClassification.ASSET, level_3="Assets", level_2="Non-Current Assets", level_1="Capital work in progress", is_level_0=True),
        "A1003": COAItem(account_code="A1003", account_name="Leased Facilities", fs_statement="BS", account_type=AccountClassification.ASSET, level_3="Assets", level_2="Non-Current Assets", level_1="Right-of-use assets", is_level_0=True),
        "E2001": COAItem(account_code="E2001", account_name="Share Capital", fs_statement="BS", account_type=AccountClassification.EQUITY, level_3="Equity and Liabilities", level_2="Equity", level_1="Equity share capital", is_level_0=True),
        "I4001": COAItem(account_code="I4001", account_name="Hospital Revenue", fs_statement="PL", account_type=AccountClassification.INCOME, level_3="Income", level_1="Revenue from operations", is_level_0=True),
        "X5001": COAItem(account_code="X5001", account_name="Admin Costs", fs_statement="PL", account_type=AccountClassification.EXPENSE, level_3="Expenses", level_1="Other expenses", is_level_0=True),
    }
    return ChartOfAccounts(items=items)


def _make_sample_conso_tb() -> ConsolidatedTrialBalance:
    rows = [
        ConsolidatedTBRow(account_code="A1001", account_description="Buildings", entity_balances={"P": 500.0}, entity_translated_amounts={"P": 500.0}, total_entities=500.0, eliminations=0.0, consolidated_total=500.0),
        ConsolidatedTBRow(account_code="A1002", account_description="Projects in Progress", entity_balances={"P": 200.0}, entity_translated_amounts={"P": 200.0}, total_entities=200.0, eliminations=0.0, consolidated_total=200.0),
        ConsolidatedTBRow(account_code="A1003", account_description="Leased Facilities", entity_balances={"P": 100.0}, entity_translated_amounts={"P": 100.0}, total_entities=100.0, eliminations=0.0, consolidated_total=100.0),
        ConsolidatedTBRow(account_code="E2001", account_description="Share Capital", entity_balances={"P": -700.0}, entity_translated_amounts={"P": -700.0}, total_entities=-700.0, eliminations=0.0, consolidated_total=-700.0),
        ConsolidatedTBRow(account_code="I4001", account_description="Hospital Revenue", entity_balances={"P": -300.0}, entity_translated_amounts={"P": -300.0}, total_entities=-300.0, eliminations=0.0, consolidated_total=-300.0),
        ConsolidatedTBRow(account_code="X5001", account_description="Admin Costs", entity_balances={"P": 200.0}, entity_translated_amounts={"P": 200.0}, total_entities=200.0, eliminations=0.0, consolidated_total=200.0),
    ]
    return ConsolidatedTrialBalance(period="31-Mar-2026", currency="INR", entity_codes=["P"], rows=rows)


def test_cwip_gets_distinct_tag_and_not_17():
    coa = _make_sample_coa()
    tb = _make_sample_conso_tb()
    bs = FinancialStatementBuilder.build_balance_sheet(tb, coa=coa)
    cwip_row = next((r for r in bs["rows"] if "capital work" in r["title"].lower()), None)
    assert cwip_row is not None
    assert cwip_row["tag"] == "CWIP"
    assert cwip_row["note"] != "17"

    cat = FinancialStatementBuilder.build_coa_note_catalog(coa)
    tags = [c["line_item_tag"] for c in cat]
    assert len(tags) == len(set(tags))
    assert {"PPE", "CWIP", "ROU", "EQUITY_CAPITAL", "REV_OPS", "OTH_EXP"}.issubset(set(tags))


def test_unified_bootstrap_deduplicates_and_separates_custom_and_notes():
    coa = _make_sample_coa()
    cat = FinancialStatementBuilder.build_coa_note_catalog(coa)
    custom_notes = [
        CustomDisclosureNote(note_id="d1", company_id="c1", note_number="1", title_plain="Corporate Information"),
        CustomDisclosureNote(note_id="d2", company_id="c1", note_number="2", title_plain="Basis of Preparation"),
        CustomDisclosureNote(note_id="d3", company_id="c1", note_number="30", title_plain="Earnings Per Share"),
    ]
    seq = UnifiedDisclosureRegistry.bootstrap_sequence(custom_notes=custom_notes, note_catalog=cat)
    nums = [e.note_number for e in seq]
    assert len(nums) == len(set(nums)), "Unified sequence must have zero duplicate numbers"
    assert nums == [str(i) for i in range(1, len(seq) + 1)]
    assert seq[0].entry_id == "disc:d1"
    assert seq[1].entry_id == "disc:d2"
    assert seq[-1].entry_id == "disc:d3"


def test_move_entry_cascades_sub_notes_and_rejects_duplicates():
    entries = [
        UnifiedSequenceEntry(entry_id="disc:d1", item_kind="DISCLOSURE", note_number="1", note_id="d1", title="Corporate Info"),
        UnifiedSequenceEntry(entry_id="note:PPE", item_kind="STATEMENT_NOTE", note_number="1.1", line_item_tag="PPE", statement_type="BS", title="PPE"),
        UnifiedSequenceEntry(entry_id="disc:d2", item_kind="DISCLOSURE", note_number="2", note_id="d2", title="Basis"),
        UnifiedSequenceEntry(entry_id="note:CWIP", item_kind="STATEMENT_NOTE", note_number="3", line_item_tag="CWIP", statement_type="BS", title="CWIP"),
    ]

    # Moving top-level "1" (with child "1.1") down swaps it with "2" and updates "1.1" -> "2.1"
    moved = UnifiedDisclosureRegistry.move_entry(entries, "disc:d1", 1)
    by_id = {e.entry_id: e.note_number for e in moved}
    assert by_id["disc:d2"] == "1"
    assert by_id["disc:d1"] == "2"
    assert by_id["note:PPE"] == "2.1"
    assert by_id["note:CWIP"] == "3"

    # Renumbering CWIP onto an already-used number must raise ValueError
    with pytest.raises(ValueError, match="already assigned"):
        UnifiedDisclosureRegistry.renumber_entry(moved, "note:CWIP", "2.1")

    # Renumbering CWIP cleanly to "1.1" sorts it right under "1"
    nested = UnifiedDisclosureRegistry.renumber_entry(moved, "note:CWIP", "1.1")
    assert [e.entry_id for e in nested] == ["disc:d2", "note:CWIP", "disc:d1", "note:PPE"]
    assert [e.note_number for e in nested] == ["1", "1.1", "2", "2.1"]

    # Dragging root group "2" (with child "2.1") before root "1" swaps them and cascades child numbers
    dropped = UnifiedDisclosureRegistry.move_to_target(nested, "disc:d1", "disc:d2", position="before")
    assert [e.entry_id for e in dropped] == ["disc:d1", "note:PPE", "disc:d2", "note:CWIP"]
    assert [e.note_number for e in dropped] == ["1", "1.1", "2", "2.1"]


def test_bs_pl_and_excel_sync_and_template_persistence(tmp_path):
    coa = _make_sample_coa()
    tb = _make_sample_conso_tb()

    overrides = {"PPE": "1.1", "CWIP": "3", "REV_OPS": "5"}
    bs = FinancialStatementBuilder.build_balance_sheet(tb, coa=coa, note_number_overrides=overrides)
    pl = FinancialStatementBuilder.build_profit_and_loss(tb, coa=coa, note_number_overrides=overrides)

    bs_notes = {r["tag"]: r["note"] for r in bs["rows"] if r.get("tag") in overrides}
    pl_notes = {r["tag"]: r["note"] for r in pl["rows"] if r.get("tag") in overrides}
    assert bs_notes == {"PPE": "1.1", "CWIP": "3"}
    assert pl_notes == {"REV_OPS": "5"}

    # Excel export preserves exact hierarchical numbers in Balance_Sheet & Profit_and_Loss Note col
    out_xlsx = tmp_path / "unified_test.xlsx"
    hier = EntityHierarchy(
        entities={"P": LegalEntity(entity_code="P", entity_name="Parent Ltd")},
        parent_code="P",
        reporting_currency="INR",
    )
    writer = ExcelReportWriter(coa=coa, hierarchy=hier, fx_table=FXRateTable(), company_name="Test Corp", as_on_date="31-Mar-2026")
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=None,
        consolidated_tb=tb,
        note_number_overrides=overrides,
        unified_note_sequence=[{"entry_id": "note:PPE", "note_number": "1.1"}],
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    bs_ws = wb["Balance_Sheet"]
    found_ppe_note = None
    for row in bs_ws.iter_rows(min_row=4, max_col=2, values_only=True):
        if row[0] and "Property, plant and equipment" in str(row[0]):
            found_ppe_note = str(row[1])
            break
    assert found_ppe_note == "1.1"

    pl_ws = wb["Profit_and_Loss"]
    found_rev_note = None
    for row in pl_ws.iter_rows(min_row=4, max_col=2, values_only=True):
        if row[0] and "Revenue from operations" in str(row[0]):
            found_rev_note = str(row[1])
            break
    assert found_rev_note == "5"


def test_company_template_auto_applied_without_touching_locked_legacy_run(tmp_path):
    cm = CompanyManager(workspaces_dir=tmp_path)
    cm.save_company(CompanyProfile(company_id="demo_co", company_name="Demo Co", company_code="DC"))
    reg = UnifiedDisclosureRegistry(company_mgr=cm)
    cdm = CustomDisclosureManager(company_mgr=cm)

    cdm.save_note(
        "demo_co",
        CustomDisclosureNote(
            note_id="corp_info",
            company_id="demo_co",
            note_number="1",
            header_segments=[InlineSegment(type="text", text="Corporate Information")],
            blocks=[],
        ),
    )

    coa = _make_sample_coa()
    cat = FinancialStatementBuilder.build_coa_note_catalog(coa)
    # Run 2026: customize PPE -> "1.1" and CWIP -> "2", then save Company Template
    seq_2026 = reg.bootstrap_sequence(custom_notes=cdm.list_notes("demo_co"), note_catalog=cat)
    seq_2026 = reg.renumber_entry(seq_2026, "note:PPE", "1.1")
    seq_2026 = reg.renumber_entry(seq_2026, "note:CWIP", "2")
    reg.save_company_template("demo_co", seq_2026, saved_by="tester")

    # Future run (2027) inherits template automatically
    saved_tpl = reg.load_company_template("demo_co")
    seq_2027 = reg.bootstrap_sequence(
        custom_notes=cdm.list_notes("demo_co"),
        note_catalog=cat,
        saved_company_template=saved_tpl,
    )
    map_2027 = {e.entry_id: e.note_number for e in seq_2027}
    assert map_2027["disc:corp_info"] == "1"
    assert map_2027["note:PPE"] == "1.1"
    assert map_2027["note:CWIP"] == "2"

    # Legacy locked 2025 state has unified_sequence_initialized=False & is_finalized=True -> stays untouched
    legacy_state = ConsolidationState(
        company_id="demo_co",
        period="31-Mar-2025",
        is_finalized=True,
        is_audit_locked=True,
        unified_sequence_initialized=False,
    )
    assert legacy_state.unified_note_sequence == []
    assert normalize_note_number("1.1") == "1.1"
    assert parse_note_number_tuple("1.10") > parse_note_number_tuple("1.2")


def test_unified_sequence_api_endpoints_and_legacy_run_isolation(tmp_path):
    """End-to-end API test for unified sequencing endpoints, duplicate rejection, BS/PL live sync, and legacy lock safety."""
    from fastapi.testclient import TestClient
    import fs_conso.web.app as web_app

    cid = f"utest_{uuid.uuid4().hex[:6]}"
    orig_cm = web_app.company_manager
    orig_rm = web_app.run_manager
    orig_cdm = web_app.custom_disclosure_manager
    orig_dm = web_app.disclosure_manager
    orig_reg = web_app.unified_disclosure_registry
    orig_state = web_app.session.state
    orig_cid = web_app.session.active_company_id
    orig_rid = web_app.session.active_run_id

    try:
        cm = CompanyManager(workspaces_dir=tmp_path)
        cm.save_company(CompanyProfile(company_id=cid, company_name="Unified Test Corp", company_code="UTC"))
        coa = _make_sample_coa()
        (cm._company_dir(cid) / "coa.json").write_text(coa.model_dump_json(), encoding="utf-8")

        from fs_conso.core.run_manager import RunManager
        from fs_conso.core.disclosure_manager import DisclosureManager

        rm = RunManager(company_mgr=cm)
        cdm = CustomDisclosureManager(company_mgr=cm)
        dm = DisclosureManager(company_mgr=cm)
        reg = UnifiedDisclosureRegistry(company_mgr=cm)

        cdm.save_note(
            cid,
            CustomDisclosureNote(
                note_id="c_corp",
                company_id=cid,
                note_number="1",
                header_segments=[InlineSegment(type="text", text="Corporate Information")],
                blocks=[],
            ),
        )

        web_app.company_manager = cm
        web_app.run_manager = rm
        web_app.custom_disclosure_manager = cdm
        web_app.disclosure_manager = dm
        web_app.unified_disclosure_registry = reg

        rec = rm.create_run(cid, "31-Mar-2026", run_name="Run_2026")
        draft_state = ConsolidationState(
            company_id=cid,
            period="31-Mar-2026",
            consolidated_tb=_make_sample_conso_tb(),
            is_finalized=False,
            is_audit_locked=False,
        )
        web_app.session.active_company_id = cid
        web_app.session.active_run_id = rec["run_id"]
        web_app.session.state = draft_state

        client = TestClient(web_app.app)

        # 1. GET returns unified sequence containing BOTH Custom Disclosures & COA Statement Notes (including CWIP)
        r_get = client.get("/api/step7/custom-disclosures")
        assert r_get.status_code == 200
        d_get = r_get.json()
        seq_items = d_get["sequence_items"]
        eids = [it["entry_id"] for it in seq_items]
        assert "disc:c_corp" in eids
        assert "note:CWIP" in eids
        assert "note:PPE" in eids
        nums = [it["note_number"] for it in seq_items]
        assert len(nums) == len(set(nums))

        # 2. Duplicate renumber attempt returns 400
        r_dup = client.post("/api/step7/unified-sequence/renumber", json={"entry_id": "note:PPE", "note_number": "1"})
        assert r_dup.status_code == 400

        # 3. Assign hierarchical sub-number "1.1" to PPE -> syncs immediately to Balance Sheet
        r_ren = client.post("/api/step7/unified-sequence/renumber", json={"entry_id": "note:PPE", "note_number": "1.1"})
        assert r_ren.status_code == 200
        d_ren = r_ren.json()
        bs_ppe = next(r for r in d_ren["balance_sheet"]["rows"] if r.get("tag") == "PPE")
        assert bs_ppe["note"] == "1.1"

        # 3b. Direct drag drop (target_entry_id + position) moves CWIP before PPE and renumbers cleanly
        r_drop = client.post("/api/step7/unified-sequence/reorder", json={"entry_id": "note:CWIP", "target_entry_id": "note:REV_OPS", "position": "after"})
        assert r_drop.status_code == 200
        d_drop = r_drop.json()
        seq_after_drop = d_drop["sequence_items"]
        rev_idx = next(i for i, x in enumerate(seq_after_drop) if x["entry_id"] == "note:REV_OPS")
        cwip_idx = next(i for i, x in enumerate(seq_after_drop) if x["entry_id"] == "note:CWIP")
        assert cwip_idx == rev_idx + 1
        bs_cwip = next(r for r in d_drop["balance_sheet"]["rows"] if r.get("tag") == "CWIP")
        assert bs_cwip["note"] == seq_after_drop[cwip_idx]["note_number"]

        # 4. Save Sequence as Template
        r_tpl = client.post("/api/step7/unified-sequence/save-template")
        assert r_tpl.status_code == 200
        assert r_tpl.json()["has_company_template"] is True

        # 5. Legacy Audit-Locked 2025 run (unified_sequence_initialized=False) preserves its frozen legacy BS numbering
        locked_state = ConsolidationState(
            company_id=cid,
            period="31-Mar-2025",
            consolidated_tb=_make_sample_conso_tb(),
            is_finalized=True,
            is_audit_locked=True,
            unified_sequence_initialized=False,
        )
        web_app.session.state = locked_state
        r_fs = client.get("/api/financial-statements")
        assert r_fs.status_code == 200
        legacy_ppe = next(r for r in r_fs.json()["balance_sheet"]["rows"] if r.get("tag") == "PPE")
        assert legacy_ppe["note"] == "1"
    finally:
        web_app.company_manager = orig_cm
        web_app.run_manager = orig_rm
        web_app.custom_disclosure_manager = orig_cdm
        web_app.disclosure_manager = orig_dm
        web_app.unified_disclosure_registry = orig_reg
        web_app.session.state = orig_state
        web_app.session.active_company_id = orig_cid
        web_app.session.active_run_id = orig_rid

