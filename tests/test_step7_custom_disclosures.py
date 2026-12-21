"""End-to-end tests for Step 7 fifth tab: Custom Narrative & Dynamic-Linked Disclosures."""

import io
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.custom_disclosure_engine import (
    build_slash_token_catalog,
    resolve_custom_disclosures,
)
from fs_conso.core.custom_disclosure_manager import (
    CustomDisclosureManager,
    derive_plain_header,
    strip_note_for_template,
)
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.cash_flow import CashFlowLineItem, CashFlowOpeningConfig, CashFlowStatementState
from fs_conso.models.coa import ChartOfAccounts
from fs_conso.models.company import CompanyProfile
from fs_conso.models.custom_disclosure import (
    CustomDisclosureNote,
    DisclosureBlock,
    DisclosureTableCell,
    DisclosureTokenOperand,
    DisclosureTokenSpec,
    InlineSegment,
)
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.entity import LegalEntity, EntityHierarchy
from fs_conso.models.equity_changes import EquityChangesState, SocieCell, SociePartData
from fs_conso.models.fx import FXRateTable
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow


def _make_company_manager(tmp_path: Path) -> CompanyManager:
    cm = CompanyManager(workspaces_dir=tmp_path / "companies")
    prof = CompanyProfile(
        company_id="acme-corp",
        company_code="ACME",
        company_name="Acme Consolidated Holdings Ltd.",
        reporting_currency="INR",
        current_period="31-Mar-2026",
        number_of_subsidiaries=1,
        entity_hierarchy=EntityHierarchy(
            reporting_currency="INR",
            parent_code="P",
            entities={
                "P": LegalEntity(entity_code="P", entity_name="Acme Parent Ltd", input_currency="INR", holding_percentage=1.0),
                "S1": LegalEntity(entity_code="S1", entity_name="Acme Sub One Inc", input_currency="USD", parent_entity_code="P", holding_percentage=0.80),
            },
        ),
    )
    cm.save_company(prof)

    other = CompanyProfile(
        company_id="beta-group",
        company_code="BETA",
        company_name="Beta Group PLC",
        reporting_currency="USD",
        current_period="31-Dec-2025",
    )
    cm.save_company(other)
    return cm


def _sample_bs_pl_data():
    bs_data = {
        "columns": ["Line Item", "Note", "P", "S1", "Total Entities", "P Elim", "S1 Elim", "Total Eliminations", "Consolidated Net"],
        "rows": [
            {
                "title": "Cash and cash equivalents",
                "tag": "CASH",
                "note": "8",
                "is_header": False,
                "is_total": False,
                "values": {"P": 100000.0, "S1": 50000.0, "P_net": 100000.0, "S1_net": 50000.0, "Consolidated Net": 150000.0},
            },
            {
                "title": "Trade receivables",
                "tag": "RECEIVABLES",
                "note": "7",
                "is_header": False,
                "is_total": False,
                "values": {"P": 250000.0, "S1": 100000.0, "P_net": 230000.0, "S1_net": 100000.0, "Consolidated Net": 330000.0},
            },
            {
                "title": "Trade payables",
                "tag": "PAYABLES",
                "note": "16",
                "is_header": False,
                "is_total": False,
                "values": {"P": 80000.0, "S1": 40000.0, "P_net": 60000.0, "S1_net": 40000.0, "Consolidated Net": 100000.0},
            },
        ],
    }
    pl_data = {
        "columns": ["Line Item", "Note", "P", "S1", "Total Entities", "P Elim", "S1 Elim", "Total Eliminations", "Consolidated Net"],
        "rows": [
            {
                "title": "Revenue from operations",
                "tag": "OPERATING_REV",
                "note": "18",
                "is_header": False,
                "is_total": False,
                "values": {"P": 800000.0, "S1": 400000.0, "P_net": 750000.0, "S1_net": 400000.0, "Consolidated Net": 1150000.0},
            },
            {
                "title": "Profit for the year",
                "tag": "PAT",
                "note": "",
                "is_header": False,
                "is_total": True,
                "values": {"P": 120000.0, "S1": 60000.0, "P_net": 120000.0, "S1_net": 60000.0, "Consolidated Net": 180000.0},
            },
        ],
    }
    return bs_data, pl_data


def test_custom_disclosure_manager_crud_reorder_and_clone(tmp_path: Path):
    cm = _make_company_manager(tmp_path)
    mgr = CustomDisclosureManager(company_mgr=cm)

    n1 = CustomDisclosureNote(
        note_id="disc_basis",
        note_number="1",
        header_segments=[
            InlineSegment(type="text", text="Basis of Preparation as at "),
            InlineSegment(
                type="token",
                token=DisclosureTokenSpec(kind="DATE", label="Reporting Date"),
                resolved_text="31-Mar-2026",
            ),
        ],
        blocks=[
            DisclosureBlock(
                block_type="paragraph",
                segments=[
                    InlineSegment(type="text", text="Currency: "),
                    InlineSegment(
                        type="token",
                        token=DisclosureTokenSpec(kind="CURRENCY", label="Base Currency"),
                        resolved_text="INR",
                    ),
                ],
            )
        ],
    )
    saved1 = mgr.save_note("acme-corp", n1)
    assert saved1.note_id == "disc_basis"
    # Transient resolved_text must be stripped from persisted template
    assert saved1.header_segments[1].resolved_text is None
    assert saved1.blocks[0].segments[1].resolved_text is None

    n2 = CustomDisclosureNote(
        note_id="disc_cash",
        note_number="2",
        header_segments=[InlineSegment(type="text", text="Cash & Liquidity Summary")],
    )
    mgr.save_note("acme-corp", n2)
    listed = mgr.list_notes("acme-corp")
    assert [n.note_id for n in listed] == ["disc_basis", "disc_cash"]

    reordered = mgr.reorder_notes("acme-corp", ["disc_cash", "disc_basis"])
    assert [n.note_id for n in reordered] == ["disc_cash", "disc_basis"]

    # Cross-company cloning
    catalog = mgr.list_catalog(exclude_company_id="beta-group")
    assert len(catalog) == 2
    cloned = mgr.copy_note("acme-corp", "disc_basis", "beta-group")
    assert cloned.company_id == "beta-group"
    assert cloned.note_id != "disc_basis"
    assert "ACME" in (cloned.copied_from or "")
    assert len(mgr.list_notes("beta-group")) == 1

    # Delete
    assert mgr.delete_note("acme-corp", "disc_cash") is True
    assert mgr.delete_note("acme-corp", "nonexistent") is False
    assert [n.note_id for n in mgr.list_notes("acme-corp")] == ["disc_basis"]


def test_custom_disclosure_engine_resolution_all_tokens_and_sum(tmp_path: Path):
    cm = _make_company_manager(tmp_path)
    prof = cm.get_company("acme-corp")
    bs_data, pl_data = _sample_bs_pl_data()

    cf_state = CashFlowStatementState(
        initialized=True,
        section_totals={"CFO": 250000.0, "CFI": -50000.0, "CFF": -20000.0},
        net_cash_flow=180000.0,
        opening_cash=CashFlowOpeningConfig(resolved_amount=100000.0),
        closing_cash=280000.0,
        items=[CashFlowLineItem(id="cf_op_1", section="CFO", title="Operating Profit", resolved_amount=250000.0)],
    )
    socie_state = EquityChangesState(
        initialized=True,
        part_a=SociePartData(
            part_id="PART_A",
            title="Part A",
            rows=[
                [SocieCell(value="Particulars", data_type="text", is_header=True), SocieCell(value="Amount", data_type="text", is_header=True)],
                [SocieCell(value="Closing Share Capital", data_type="text"), SocieCell(value=5.0, computed_value=5.0, data_type="number", is_total=True)],
            ],
        ),
    )
    note_grids = {
        "PPE": [
            [DisclosureCell(value="Asset", data_type="text", is_header=True), DisclosureCell(value="Total", data_type="text", is_header=True)],
            [DisclosureCell(value="Buildings", data_type="text"), DisclosureCell(value=12.5, computed_value=12.5, data_type="number", is_total=True)],
        ]
    }

    note = CustomDisclosureNote(
        note_id="disc_summary",
        note_number="1",
        header_segments=[
            InlineSegment(type="token", token=DisclosureTokenSpec(kind="COMPANY_NAME", label="Company")),
            InlineSegment(type="text", text=" — Balances as at "),
            InlineSegment(type="token", token=DisclosureTokenSpec(kind="DATE", label="Date")),
        ],
        blocks=[
            DisclosureBlock(
                block_type="paragraph",
                segments=[
                    InlineSegment(type="text", text="Reporting currency is "),
                    InlineSegment(type="token", token=DisclosureTokenSpec(kind="CURRENCY", label="Currency")),
                    InlineSegment(type="text", text=" in "),
                    InlineSegment(type="token", token=DisclosureTokenSpec(kind="DENOMINATION", label="Scale")),
                    InlineSegment(type="text", text=". Subsidiary "),
                    InlineSegment(type="token", token=DisclosureTokenSpec(kind="ENTITY_INFO", entity_code="S1", entity_field="name", label="S1 Name")),
                    InlineSegment(type="text", text=" ownership is "),
                    InlineSegment(type="token", token=DisclosureTokenSpec(kind="ENTITY_INFO", entity_code="S1", entity_field="ownership_pct", label="S1 %")),
                    InlineSegment(type="text", text=". Parent Cash: "),
                    InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="BS", statement_tag="CASH", entity_code="P", show_currency=True, label="Parent Cash")),
                    InlineSegment(type="text", text=". Working Liquid Sum (Cash + Rec - Pay): "),
                    InlineSegment(
                        type="token",
                        token=DisclosureTokenSpec(
                            kind="SUM_FORMULA",
                            label="Net Liquid",
                            show_currency=True,
                            operands=[
                                DisclosureTokenOperand(operator="+", source_type="BS", statement_tag="CASH", label="Cash"),
                                DisclosureTokenOperand(operator="+", source_type="BS", statement_tag="RECEIVABLES", label="Receivables"),
                                DisclosureTokenOperand(operator="-", source_type="BS", statement_tag="PAYABLES", label="Payables"),
                            ],
                        ),
                    ),
                ],
            ),
            DisclosureBlock(
                block_type="table",
                rows=[
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Metric")], is_header=True),
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Value")], is_header=True, align="right"),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Revenue (P&L)")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="PL", statement_tag="OPERATING_REV", label="Revenue"))], align="right"),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="CFO Total")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="CFS", statement_tag="CFO", label="CFO"))], align="right"),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="SOCIE Closing Capital")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="SOCIE", socie_part="PART_A", cell_ref="B2", label="Share Capital"))], align="right"),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Note PPE")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="NOTE", statement_tag="PPE", cell_ref="B2", label="PPE"))], align="right"),
                    ],
                ],
            ),
        ],
    )

    # Resolve in Lakhs (factor = 100,000)
    resolved = resolve_custom_disclosures(
        notes=[note],
        company_profile=prof,
        period="31-Mar-2026",
        run_name="FY26 Final",
        denomination="lakh",
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        socie_state=socie_state,
        note_grids=note_grids,
        is_preview=False,
    )
    rn = resolved[0]
    assert rn.title_plain == "Acme Consolidated Holdings Ltd. — Balances as at 31-Mar-2026"

    p_segs = rn.blocks[0].segments
    assert p_segs[1].resolved_text == "INR"
    assert p_segs[3].resolved_text == "Lakhs"
    assert p_segs[5].resolved_text == "Acme Sub One Inc"
    assert p_segs[7].resolved_text == "80%"
    # Parent Cash = 100,000 / 100,000 = 1.00 Lakhs
    assert p_segs[9].resolved_value == 1.00
    assert p_segs[9].resolved_text == "INR 1.00"
    # Net Liquid = (150,000 + 330,000 - 100,000) / 100,000 = 3.80 Lakhs
    assert p_segs[11].resolved_value == 3.80
    assert p_segs[11].resolved_text == "INR 3.80"

    t_rows = rn.blocks[1].rows
    assert t_rows[1][1].segments[0].resolved_value == 11.50  # 1,150,000 / 100,000
    assert t_rows[2][1].segments[0].resolved_value == 2.50   # CFO 250,000 / 100,000
    assert t_rows[3][1].segments[0].resolved_value == 5.00   # SOCIE cell already in Lakhs
    assert t_rows[4][1].segments[0].resolved_value == 12.50  # Note cell

    # Verify Format Preview resolves Date/Currency/Company immediately while marking statement tokens as preview
    preview_res = resolve_custom_disclosures(
        notes=[note],
        company_profile=prof,
        period="31-Mar-2026",
        denomination="lakh",
        is_preview=True,
    )[0]
    assert preview_res.title_plain == "Acme Consolidated Holdings Ltd. — Balances as at 31-Mar-2026"
    assert preview_res.blocks[0].segments[9].is_preview is True
    assert "INR —" in (preview_res.blocks[0].segments[9].resolved_text or "")

    # Verify catalog builder returns structured slash options
    cat = build_slash_token_catalog(
        company_profile=prof,
        period="31-Mar-2026",
        run_name="FY26",
        denomination="lakh",
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        socie_state=socie_state,
        note_catalog=[{"line_item_tag": "PPE", "note_number": "1", "line_item_title": "Property, plant and equipment"}],
    )
    assert any(r["command"] == "/date" for r in cat["run_inputs"])
    assert len(cat["bs_items"]) == 3
    assert len(cat["pl_items"]) == 2
    assert len(cat["cfs_items"]) >= 6


def test_excel_export_custom_disclosure_sheets_and_live_formula_hydration(tmp_path: Path):
    coa = ChartOfAccounts()
    hierarchy = EntityHierarchy(
        reporting_currency="INR",
        parent_code="P",
        entities={
            "P": LegalEntity(entity_code="P", entity_name="Parent Corp", input_currency="INR", holding_percentage=1.0),
        },
    )
    fx = FXRateTable(reporting_currency="INR", as_on_date="31-Mar-2026", rates=[])
    raw_tbs = [
        RawTrialBalance(
            entity_code="P",
            period="31-Mar-2026",
            currency="INR",
            rows=[
                RawTBRow(account_code="11001", account_description="Cash at Bank", debit=500.0, credit=0.0, row_number=2),
                RawTBRow(account_code="21001", account_description="Trade Payables", debit=0.0, credit=200.0, row_number=3),
                RawTBRow(account_code="3101", account_description="Equity Share Capital", debit=0.0, credit=300.0, row_number=4),
            ],
        )
    ]
    translated_tbs = [
        TranslatedTrialBalance(
            entity_code="P",
            period="31-Mar-2026",
            source_currency="INR",
            reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="11001", account_description="Cash at Bank", category="Asset", source_currency="INR", source_amount=500.0, rate_applied=1.0, rate_type="Identity", translated_amount=500.0, local_account_code="11001", source_row_index=2),
                TranslatedRow(account_code="21001", account_description="Trade Payables", category="Liability", source_currency="INR", source_amount=-200.0, rate_applied=1.0, rate_type="Identity", translated_amount=-200.0, local_account_code="21001", source_row_index=3),
                TranslatedRow(account_code="3101", account_description="Equity Share Capital", category="Equity", source_currency="INR", source_amount=-300.0, rate_applied=1.0, rate_type="Identity", translated_amount=-300.0, local_account_code="3101", source_row_index=4),
            ],
        )
    ]
    ctb = ConsolidatedTrialBalance(
        period="31-Mar-2026",
        currency="INR",
        entity_codes=["P"],
        parent_entity_code="P",
        rows=[
            ConsolidatedTBRow(account_code="11001", account_description="Cash at Bank", entity_balances={"P": 500.0}, total_entities=500.0, consolidated_total=500.0),
            ConsolidatedTBRow(account_code="21001", account_description="Trade Payables", entity_balances={"P": -200.0}, total_entities=-200.0, consolidated_total=-200.0),
            ConsolidatedTBRow(account_code="3101", account_description="Equity Share Capital", entity_balances={"P": -300.0}, total_entities=-300.0, consolidated_total=-300.0),
        ],
    )

    custom_discs = [
        {
            "note_id": "disc_1",
            "note_number": "1",
            "title_plain": "Liquidity Position",
            "header_segments": [
                {"type": "text", "text": "Liquidity as at "},
                {"type": "token", "token": {"kind": "DATE", "label": "Date"}},
            ],
            "blocks": [
                {
                    "block_type": "paragraph",
                    "segments": [
                        {"type": "text", "text": "Total Cash in "},
                        {"type": "token", "token": {"kind": "CURRENCY", "label": "Currency"}},
                        {"type": "text", "text": " stood at "},
                        {"type": "token", "token": {"kind": "STMT_LINE", "source_type": "BS", "statement_tag": "CASH", "show_currency": True, "decimals": 2, "use_denomination": True}},
                        {"type": "text", "text": "."},
                    ],
                },
                {
                    "block_type": "table",
                    "rows": [
                        [
                            {"segments": [{"type": "text", "text": "Particulars"}], "is_header": True},
                            {"segments": [{"type": "text", "text": "Amount"}], "is_header": True, "align": "right"},
                        ],
                        [
                            {"segments": [{"type": "text", "text": "Cash Balance"}]},
                            {"segments": [{"type": "token", "token": {"kind": "STMT_LINE", "source_type": "BS", "statement_tag": "CASH", "decimals": 2, "use_denomination": True}}], "align": "right"},
                        ],
                        [
                            {"segments": [{"type": "text", "text": "Cash + Payables Total"}], "is_total": True},
                            {
                                "segments": [
                                    {
                                        "type": "token",
                                        "token": {
                                            "kind": "SUM_FORMULA",
                                            "decimals": 2,
                                            "use_denomination": True,
                                            "operands": [
                                                {"operator": "+", "source_type": "BS", "statement_tag": "CASH"},
                                                {"operator": "+", "source_type": "BS", "statement_tag": "PAYABLES"},
                                            ],
                                        },
                                    }
                                ],
                                "is_total": True,
                                "align": "right",
                            },
                        ],
                    ],
                },
            ],
        }
    ]

    out_xlsx = tmp_path / "Consolidated_Out.xlsx"
    writer = ExcelReportWriter(
        coa=coa,
        hierarchy=hierarchy,
        fx_table=fx,
        company_name="Parent Corp",
        denomination="units",
        denomination_factor=1.0,
        as_on_date="31-Mar-2026",
        run_name="FY26 Run",
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=raw_tbs,
        translated_tbs=translated_tbs,
        elimination_result=EliminationResult(),
        consolidated_tb=ctb,
        custom_disclosures=custom_discs,
    )

    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)
    try:
        # Existing Parameter box intact + F6:G8 populated
        assert wb_v["Entity_Structure"]["G5"].value == "INR"
        assert wb_v["Entity_Structure"]["G6"].value == "31-Mar-2026"
        assert wb_v["Entity_Structure"]["G7"].value == "Parent Corp"

        disc_sheets = [s for s in wb_f.sheetnames if s.startswith("Disc_1")]
        assert len(disc_sheets) == 1
        ds_name = disc_sheets[0]
        ws_f = wb_f[ds_name]
        ws_v = wb_v[ds_name]

        # Header formula links Entity_Structure!$G$6
        hdr_formula = str(ws_f["A4"].value)
        assert "Entity_Structure!$G$6" in hdr_formula
        assert ws_v["A4"].value == "Note 1 — Liquidity as at 31-Mar-2026"

        # Paragraph formula links Currency + Balance_Sheet + TEXT()
        para_formula = str(ws_f["A6"].value)
        assert "Entity_Structure!$G$5" in para_formula
        assert "Balance_Sheet!" in para_formula
        assert "TEXT(" in para_formula
        assert ws_v["A6"].value == "Total Cash in INR stood at INR 500.00."

        # Table single-token cells are pure numeric formulas matching Balance_Sheet!
        tbl_cash_formula = str(ws_f["B8"].value)
        assert tbl_cash_formula.startswith("=Balance_Sheet!")
        assert float(ws_v["B8"].value) == 500.0

        tbl_sum_formula = str(ws_f["B9"].value)
        assert tbl_sum_formula.startswith("=(Balance_Sheet!")
        assert float(ws_v["B9"].value) == 700.0
    finally:
        wb_f.close()
        wb_v.close()


def test_api_endpoints_auto_hydration_and_audit_lock_freeze(tmp_path: Path, monkeypatch):
    from fs_conso.web import app as web_app
    from fs_conso.core.run_manager import RunManager
    from fs_conso.agent.state import ConsolidationState

    cm = _make_company_manager(tmp_path)
    rm = RunManager(company_mgr=cm)
    cdm = CustomDisclosureManager(company_mgr=cm)

    monkeypatch.setattr(web_app, "company_manager", cm)
    monkeypatch.setattr(web_app, "run_manager", rm)
    monkeypatch.setattr(web_app, "custom_disclosure_manager", cdm)

    bs1, pl1 = _sample_bs_pl_data()
    st1 = ConsolidationState(company_id="acme-corp", period="31-Mar-2025", denomination="units", denomination_factor=1.0)
    st1.raw_tbs = [RawTrialBalance(entity_code="P", period="31-Mar-2025", currency="INR", rows=[RawTBRow(account_code="11001", account_description="Cash", debit=100.0, credit=0.0)])]
    st1.consolidated_tb = ConsolidatedTrialBalance(period="31-Mar-2025", currency="INR", entity_codes=["P"], rows=[])
    st1.completed_steps = [1, 2, 3, 4, 5, 6]

    run1 = rm.create_run("acme-corp", run_date="31-Mar-2025", run_name="FY25 Run")
    rm.save_run_state("acme-corp", run1["run_id"], st1)
    web_app.session.active_company_id = "acme-corp"
    web_app.session.active_run_id = run1["run_id"]
    web_app.session.active_run_name = "FY25"
    web_app.session.state = st1

    monkeypatch.setattr(web_app, "_build_statements_for_state", lambda st: (bs1, pl1))

    client = TestClient(web_app.app)

    # Create a custom disclosure note on Run 1
    resp = client.post(
        "/api/step7/custom-disclosures",
        json={
            "note_number": "1",
            "header_segments": [
                {"type": "text", "text": "Cash Disclosure "},
                {"type": "token", "token": {"kind": "DATE", "label": "Date"}},
            ],
            "blocks": [
                {
                    "block_type": "paragraph",
                    "segments": [
                        {"type": "text", "text": "=HYPERLINK_LITERAL "},
                        {"type": "token", "token": {"kind": "STMT_LINE", "source_type": "BS", "statement_tag": "CASH", "show_currency": True}},
                    ],
                }
            ],
        },
    )
    assert resp.status_code == 200
    d1 = resp.json()
    assert d1["notes"][0]["title_plain"] == "Cash Disclosure 31-Mar-2025"
    assert d1["notes"][0]["blocks"][0]["segments"][1]["resolved_value"] == 150000.0

    # Finalize Run 1 (freezes snapshot)
    fin_resp = client.post("/api/pipeline/finalize")
    assert fin_resp.status_code == 200
    assert web_app.session.state.is_finalized is True

    # Editing finalized run must return 403
    locked_edit = client.post(
        "/api/step7/custom-disclosures",
        json={"note_id": d1["notes"][0]["note_id"], "note_number": "1", "header_segments": [], "blocks": []},
    )
    assert locked_edit.status_code == 403

    # Start Run 2 for FY26 with updated BS Cash = 999,000 -> auto-hydrates from Company Profile!
    bs2 = {
        "columns": bs1["columns"],
        "rows": [{**bs1["rows"][0], "values": {**bs1["rows"][0]["values"], "Consolidated Net": 999000.0}}],
    }
    st2 = ConsolidationState(company_id="acme-corp", period="31-Mar-2026", denomination="units", denomination_factor=1.0)
    st2.consolidated_tb = ConsolidatedTrialBalance(period="31-Mar-2026", currency="INR", entity_codes=["P"], rows=[])
    run2 = rm.create_run("acme-corp", run_date="31-Mar-2026", run_name="FY26 Run")
    rm.save_run_state("acme-corp", run2["run_id"], st2)
    web_app.session.active_run_id = run2["run_id"]
    web_app.session.active_run_name = "FY26"
    web_app.session.state = st2
    monkeypatch.setattr(web_app, "_build_statements_for_state", lambda st: (bs2, pl1))

    resp2 = client.get("/api/step7/custom-disclosures")
    assert resp2.status_code == 200
    d2 = resp2.json()
    assert d2["notes"][0]["title_plain"] == "Cash Disclosure 31-Mar-2026"
    assert d2["notes"][0]["blocks"][0]["segments"][1]["resolved_value"] == 999000.0

    # Live Formula Preview endpoint (with BS + PL items + table_cell_map + error cases)
    prev_ok = client.post(
        "/api/step7/custom-disclosures/preview-formula",
        json={
            "formula_expr": "=V1 / V2",
            "formula_bindings": {
                "V1": {"source_type": "BS", "statement_tag": "CASH", "period_scope": "CUR"},
                "V2": {"source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "CUR"},
            },
            "value_format": "ratio",
            "decimals": 2,
        },
    )
    assert prev_ok.status_code == 200
    pj = prev_ok.json()
    assert pj["success"] is True
    assert pj["resolved_value"] == pytest.approx(999000.0 / 1150000.0, rel=1e-4)
    assert pj["resolved_text"] == "0.87x"
    assert pj["variable_values"]["V1"] == pytest.approx(999000.0)
    assert pj["variable_values"]["V2"] == pytest.approx(1150000.0)

    # AI Formula Generator endpoint (offline returns clean ai_status="OFFLINE")
    from fs_conso.config import config as app_cfg
    monkeypatch.setattr(app_cfg, "gemini_api_key", "")
    monkeypatch.setattr(type(app_cfg), "validate_api_key_strict", lambda self: False)
    gen_off_resp = client.post(
        "/api/step7/custom-disclosures/generate-formula",
        json={"instruction": "Cash to Revenue ratio"},
    )
    assert gen_off_resp.status_code == 200
    assert gen_off_resp.json()["success"] is False
    assert gen_off_resp.json()["ai_status"] == "OFFLINE"

    # Table cell range SUM preview
    prev_tbl = client.post(
        "/api/step7/custom-disclosures/preview-formula",
        json={
            "formula_expr": "=SUM(B2:B3)",
            "formula_bindings": {},
            "table_cell_map": {"B2": 125.0, "B3": 75.0},
            "value_format": "number",
            "decimals": 2,
        },
    )
    assert prev_tbl.status_code == 200
    assert prev_tbl.json()["success"] is True
    assert prev_tbl.json()["resolved_value"] == pytest.approx(200.0)

    # Unresolved reference returns clean success=False error (never 500)
    prev_err = client.post(
        "/api/step7/custom-disclosures/preview-formula",
        json={"formula_expr": "=V1 + V99", "formula_bindings": {"V1": {"source_type": "BS", "statement_tag": "CASH"}}},
    )
    assert prev_err.status_code == 200
    assert prev_err.json()["success"] is False
    assert "V99" in (prev_err.json()["error"] or "")

    # RBAC check: non-master user without pipeline.step_7.edit_statements can preview but cannot generate-formula if denied,
    # and preview-formula is mapped in resolve_route_permissions
    from fs_conso.web.rbac_deps import resolve_route_permissions
    assert resolve_route_permissions("POST", "/api/step7/custom-disclosures/preview-formula") == ("pipeline.step_7.view", "pipeline.step_7.edit_statements")
    assert resolve_route_permissions("POST", "/api/step7/custom-disclosures/generate-formula") == ("pipeline.step_7.edit_statements",)
