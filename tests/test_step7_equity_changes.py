"""End-to-end tests for Step 7 Consolidated Statement of Changes in Equity (SOCIE).

Covers:
1. Hybrid Ingestion (Excel deterministic, format_only stripping, Quality Gate auto-reroute to AI Agent).
2. Dynamic cell linking (BS, P&L, Prior Baseline delta, Note schedule, cross-part PART_A/PART_B) & denomination scaling.
3. Company template persistence, stripping, and cross-company cloning.
4. Excel export (Changes_in_Equity worksheet with live cross-sheet formulas & red-highlighted checks).
5. Code-vs-Agent Audit Telemetry & security guards (formula injection, audit-lock).
"""

import io
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.equity_changes_engine import compute_equity_changes_statement
from fs_conso.core.equity_changes_template_manager import (
    EquityChangesTemplateManager,
    strip_socie_part_for_template,
)
from fs_conso.core.note_ingestor import NoteIngestor, assess_deterministic_grid_quality
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import ChartOfAccounts
from fs_conso.models.company import CompanyProfile
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.equity_changes import (
    EquityChangesState,
    SocieCell,
    SocieCellLink,
    SociePartData,
)
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_checks import StatementCheckRule
from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.core.elimination_engine import EliminationResult


def _build_socie_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Other_Equity"
    ws.append(["Particulars", "Retained Earnings", "FCTR", "Total Other Equity"])
    ws.append(["Opening Balance", 100.0, 20.0, "=SUM(B2:C2)"])
    ws.append(["Profit for the year", 50.0, 0.0, "=SUM(B3:C3)"])
    ws.append(["Closing Balance", "=SUM(B2:B3)", "=SUM(C2:C3)", "=SUM(D2:D3)"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_deterministic_excel_ingest_and_format_only():
    xlsx_bytes = _build_socie_xlsx_bytes()
    res_keep = NoteIngestor.ingest_file(
        file_bytes=xlsx_bytes,
        filename="socie_part_b.xlsx",
        line_item_title="Other Equity",
        mode="keep_numbers",
        enable_quality_gate=True,
    )
    assert res_keep["extraction_method"] == "DETERMINISTIC"
    assert res_keep["rerouted_to_agent"] is False
    assert res_keep["rows"][3][3].computed_value == pytest.approx(170.0)

    res_fmt = NoteIngestor.ingest_file(
        file_bytes=xlsx_bytes,
        filename="socie_part_b.xlsx",
        line_item_title="Other Equity",
        mode="format_only",
        enable_quality_gate=True,
    )
    # Numeric input cells cleared; formulas preserved
    assert res_fmt["rows"][1][1].data_type == "blank"
    assert res_fmt["rows"][3][3].data_type == "formula"
    assert res_fmt["rows"][3][3].computed_value == pytest.approx(0.0)


def test_quality_gate_rejects_fused_numbers_and_auto_reroutes_to_ai():
    bad_rows = [
        [DisclosureCell(value="Particulars", data_type="text", is_header=True), DisclosureCell(value="Reserves", data_type="text", is_header=True)],
        [DisclosureCell(value="Opening", data_type="text"), DisclosureCell(value="100.00 200.00", data_type="text")],
        [DisclosureCell(value="Closing", data_type="text"), DisclosureCell(value="150.00 250.00", data_type="text")],
    ]
    passed, reasons = assess_deterministic_grid_quality(bad_rows, format_only=False)
    assert passed is False
    assert any("fused" in r.lower() for r in reasons)

    fake_pdf = b"%PDF-1.4 dummy content"
    ai_grid = [
        [DisclosureCell(value="Particulars", data_type="text", is_header=True), DisclosureCell(value="Retained Earnings", data_type="text", is_header=True)],
        [DisclosureCell(value="Opening", data_type="text"), DisclosureCell(value=100.0, computed_value=100.0, data_type="number")],
        [DisclosureCell(value="Closing", data_type="text", is_total=True), DisclosureCell(value="=B2", data_type="formula", is_total=True)],
    ]
    with patch.object(NoteIngestor, "_try_pdfplumber_deterministic", return_value={
        "source_type": "PDF",
        "extraction_method": "DETERMINISTIC",
        "rows": bad_rows,
        "merges": [],
        "reasoning": "pdfplumber raw",
    }), patch.object(NoteIngestor, "_extract_via_gemini_multimodal", return_value={
        "source_type": "PDF",
        "extraction_method": "GEMINI_AI",
        "rows": ai_grid,
        "merges": [],
        "token_usage": {"prompt_tokens": 500, "completion_tokens": 200, "total_tokens": 700},
        "model_used": "gemini-2.5-flash",
        "reasoning": "Vision extracted SOCIE cleanly",
    }) as mock_ai:
        res = NoteIngestor.ingest_file(
            file_bytes=fake_pdf,
            filename="socie_scan.pdf",
            line_item_title="Other Equity",
            enable_quality_gate=True,
        )
        assert mock_ai.called
        assert res["extraction_method"] == "GEMINI_AI"
        assert res["rerouted_to_agent"] is True
        assert res["quality_gate_reasons"]
        assert res["token_usage"]["total_tokens"] == 700

        # Ensure existing Note Disclosure default (enable_quality_gate=False) is NOT altered
        res_legacy = NoteIngestor.ingest_file(
            file_bytes=fake_pdf,
            filename="note_legacy.pdf",
            line_item_title="PPE",
        )
        assert res_legacy["extraction_method"] == "DETERMINISTIC"


def test_dynamic_cell_linking_baseline_delta_and_denomination():
    bs_cur = {
        "rows": [
            {"tag": "EQUITY_CAPITAL", "title": "Equity share capital", "values": {"consolidated_net": 1000000.0, "P_net": 1000000.0}},
            {"tag": "FCTR", "title": "FCTR", "values": {"consolidated_net": 250000.0}},
        ]
    }
    pl_cur = {
        "rows": [
            {"tag": "PAT", "title": "Profit for the period", "values": {"consolidated_net": 500000.0}},
        ]
    }
    bs_prev = {
        "rows": [
            {"tag": "FCTR", "title": "FCTR", "values": {"consolidated_net": 150000.0}},
        ]
    }

    state = EquityChangesState(
        part_a=SociePartData(
            part_id="PART_A",
            title="A. Equity Share Capital",
            rows=[
                [SocieCell(value="Item", data_type="text", is_header=True), SocieCell(value="Amount", data_type="text", is_header=True)],
                [
                    SocieCell(value="Share Capital", data_type="text"),
                    SocieCell(
                        value="",
                        link=SocieCellLink(source_type="BS", statement_tag="EQUITY_CAPITAL", period_comparison="CURRENT"),
                    ),
                ],
            ],
        ),
        part_b=SociePartData(
            part_id="PART_B",
            title="B. Other Equity",
            rows=[
                [SocieCell(value="Item", data_type="text", is_header=True), SocieCell(value="Retained", data_type="text", is_header=True), SocieCell(value="FCTR", data_type="text", is_header=True)],
                [
                    SocieCell(value="PAT & FCTR Movement", data_type="text"),
                    SocieCell(value="=CUR[PL:PAT]", data_type="formula"),
                    SocieCell(
                        value="",
                        link=SocieCellLink(source_type="BS", statement_tag="FCTR", period_comparison="CURRENT_MINUS_PRIOR"),
                    ),
                ],
                [
                    SocieCell(value="Combined + Part A", data_type="text", is_total=True),
                    SocieCell(value="=B2 + C2 + PART_A!B2", data_type="formula", is_total=True),
                    SocieCell(value="", data_type="blank", is_total=True),
                ],
            ],
        ),
        checks=[
            StatementCheckRule(
                check_id="chk1",
                part_id="PART_A",
                target_cell_ref="B2",
                label="Matches BS Equity Capital",
                operator="==",
                reference_type="BS",
                reference_tag="EQUITY_CAPITAL",
            ),
        ],
        initialized=True,
    )

    computed = compute_equity_changes_statement(
        socie_state=state,
        bs_data=bs_cur,
        pl_data=pl_cur,
        prev_bs_data=bs_prev,
        run_denomination="lakh",
    )
    # 1,000,000 / 100,000 = 10.0; 500,000 / 100,000 = 5.0; FCTR delta (250k - 150k)/100k = 1.0
    assert computed.part_a.rows[1][1].computed_value == pytest.approx(10.0)
    assert computed.part_b.rows[1][1].computed_value == pytest.approx(5.0)
    assert computed.part_b.rows[1][2].computed_value == pytest.approx(1.0)
    assert computed.part_b.rows[2][1].computed_value == pytest.approx(16.0)
    assert computed.check_results[0].passed is True


def test_template_stripping_preserves_links_and_formulas():
    part = SociePartData(
        part_id="PART_B",
        title="B. Other Equity",
        rows=[
            [SocieCell(value="Particulars", data_type="text", is_header=True), SocieCell(value="Amount", data_type="text", is_header=True)],
            [SocieCell(value="Manual Opening", data_type="text"), SocieCell(value=500.0, computed_value=500.0, data_type="number")],
            [SocieCell(value="PAT Flow", data_type="text"), SocieCell(value="=CUR[PL:PAT]", data_type="formula", computed_value=250.0, link=SocieCellLink(source_type="PL", statement_tag="PAT"))],
        ],
    )
    stripped = strip_socie_part_for_template(part)
    assert stripped.rows[1][1].data_type == "blank"
    assert stripped.rows[1][1].value is None
    assert stripped.rows[2][1].link is not None
    assert stripped.rows[2][1].value == "=CUR[PL:PAT]"


def test_excel_report_writer_generates_changes_in_equity_sheet(tmp_path: Path):
    coa = ChartOfAccounts(items={})
    hierarchy = EntityHierarchy(entities={})
    fx = FXRateTable(rates=[])
    conso_tb = ConsolidatedTrialBalance(period="31-Mar-2025", entity_codes=["P"], rows=[], net_consolidated_total=0.0)
    elim = EliminationResult(pairs=[], vouchers=[], exception_count=0)

    socie_dict = {
        "part_a": {
            "part_id": "PART_A",
            "title": "A. Equity Share Capital",
            "rows": [
                [{"value": "Particulars", "data_type": "text", "is_header": True}, {"value": "Amount", "data_type": "text", "is_header": True}],
                [{"value": "Closing", "data_type": "text", "is_total": True}, {"value": "=B2", "data_type": "formula", "computed_value": 100.0, "is_total": True}],
            ],
            "merges": [],
        },
        "part_b": {
            "part_id": "PART_B",
            "title": "B. Other Equity",
            "rows": [
                [{"value": "Particulars", "data_type": "text", "is_header": True}, {"value": "Retained", "data_type": "text", "is_header": True}],
                [{"value": "PAT", "data_type": "text"}, {"value": "=CUR[PL:PAT]", "data_type": "formula", "computed_value": 50.0, "link": {"source_type": "PL", "statement_tag": "PAT", "period_comparison": "CURRENT"}}],
                [{"value": "Injection Test", "data_type": "text"}, {"value": "=CMD|calc", "data_type": "text"}],
            ],
            "merges": [],
        },
        "check_results": [
            {"part_id": "PART_A", "target_cell_ref": "B2", "label": "Failing check", "actual_value": 100.0, "expected_value": 120.0, "passed": False, "status": "FAIL"},
        ],
    }

    out_xlsx = tmp_path / "test_conso.xlsx"
    writer = ExcelReportWriter(coa, hierarchy, fx)
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=elim,
        consolidated_tb=conso_tb,
        equity_changes_statement=socie_dict,
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    assert "Changes_in_Equity" in wb.sheetnames
    ws = wb["Changes_in_Equity"]
    # Verify injection string was escaped and check summary formula exists
    all_vals = [ws.cell(r, c).value for r in range(1, ws.max_row + 1) for c in range(1, 8)]
    assert any(isinstance(v, str) and v.startswith("'=CMD") for v in all_vals)
    assert any(isinstance(v, str) and v.startswith("=D") and "-E" in v for v in all_vals)
    wb.close()


def test_socie_api_routes_audit_telemetry_and_locks(tmp_path: Path, monkeypatch):
    from fs_conso.web import app as web_app
    from fs_conso.web.app import app, session
    from fs_conso.agent.state import ConsolidationState
    from fs_conso.core.company_manager import CompanyManager
    from fs_conso.core.equity_changes_template_manager import EquityChangesTemplateManager

    temp_cm = CompanyManager(workspaces_dir=tmp_path / "companies")
    temp_cm.save_company(CompanyProfile(
        company_id="test-socie-co",
        company_code="TSOC",
        company_name="Test SOCIE Corp",
        reporting_currency="INR",
    ))
    temp_tm = EquityChangesTemplateManager(company_mgr=temp_cm)
    monkeypatch.setattr(web_app, "company_manager", temp_cm)
    monkeypatch.setattr(web_app, "equity_changes_template_manager", temp_tm)

    prev_state = session.state
    prev_run = session.active_run_id
    prev_comp = session.active_company_id
    try:
        session.state = ConsolidationState(
            company_id="test-socie-co",
            period="31-Mar-2025",
            is_audit_locked=False,
            is_finalized=False,
        )
        session.active_company_id = "test-socie-co"
        session.active_run_id = None

        client = TestClient(app)
        resp = client.get("/api/step7/equity-changes")
        assert resp.status_code == 200
        assert resp.json()["success"] is True

        # Save grid + multiple checks on B2
        save_payload = {
            "part_a": {
                "rows": [
                    [{"value": "Particulars", "is_header": True}, {"value": "Amount", "is_header": True}],
                    [{"value": "Closing"}, {"value": 100.0}],
                ],
                "merges": [],
            },
            "part_b": {
                "rows": [
                    [{"value": "Particulars", "is_header": True}, {"value": "Reserves", "is_header": True}],
                    [{"value": "Closing"}, {"value": "=PART_A!B2 + 50"}],
                ],
                "merges": [],
            },
            "checks": [
                {"check_id": "k1", "part_id": "PART_A", "target_cell_ref": "B2", "label": "Min floor", "operator": ">=", "reference_type": "CONSTANT", "constant_value": 50.0, "persist_to_company": False},
                {"check_id": "k2", "part_id": "PART_A", "target_cell_ref": "B2", "label": "Fail target", "operator": "==", "reference_type": "CONSTANT", "constant_value": 999.0, "persist_to_company": False},
            ],
            "save_as_company_template": False,
        }
        sresp = client.put("/api/step7/equity-changes", json=save_payload)
        assert sresp.status_code == 200
        sdata = sresp.json()
        assert sdata["equity_changes"]["part_b"]["rows"][1][1]["computed_value"] == pytest.approx(150.0)
        assert len(sdata["equity_changes"]["check_results"]) == 2
        assert sdata["equity_changes"]["check_results"][0]["passed"] is True
        assert sdata["equity_changes"]["check_results"][1]["passed"] is False

        # Verify Code telemetry traces logged cleanly
        node_ids = [t.node_id for t in session.state.agent_traces]
        assert "socie_evaluator" in node_ids
        assert "socie_checks_engine" in node_ids

        # Test HTTP ingest route with Quality Gate auto-reroute & Audit Code-vs-Agent logging
        bad_rows = [
            [DisclosureCell(value="Particulars", data_type="text", is_header=True), DisclosureCell(value="Reserves", data_type="text", is_header=True)],
            [DisclosureCell(value="Opening", data_type="text"), DisclosureCell(value="100.00 200.00", data_type="text")],
            [DisclosureCell(value="Closing", data_type="text"), DisclosureCell(value="150.00 250.00", data_type="text")],
        ]
        ai_grid = [
            [DisclosureCell(value="Particulars", data_type="text", is_header=True), DisclosureCell(value="Retained Earnings", data_type="text", is_header=True)],
            [DisclosureCell(value="Opening", data_type="text"), DisclosureCell(value=100.0, computed_value=100.0, data_type="number")],
            [DisclosureCell(value="Closing", data_type="text", is_total=True), DisclosureCell(value="=B2", data_type="formula", is_total=True)],
        ]
        with patch.object(NoteIngestor, "_try_pdfplumber_deterministic", return_value={
            "source_type": "PDF",
            "extraction_method": "DETERMINISTIC",
            "rows": bad_rows,
            "merges": [],
            "reasoning": "pdfplumber",
        }), patch.object(NoteIngestor, "_extract_via_gemini_multimodal", return_value={
            "source_type": "PDF",
            "extraction_method": "GEMINI_AI",
            "rows": ai_grid,
            "merges": [],
            "token_usage": {"prompt_tokens": 300, "completion_tokens": 120, "total_tokens": 420},
            "model_used": "gemini-2.5-flash",
            "reasoning": "Vision extracted",
        }):
            ing_resp = client.post(
                "/api/step7/equity-changes/PART_B/ingest",
                files={"file": ("socie.pdf", b"%PDF-1.4 fake", "application/pdf")},
                data={"mode": "keep_numbers"},
            )
        assert ing_resp.status_code == 200
        ing_data = ing_resp.json()
        assert ing_data["rerouted_to_agent"] is True
        assert any(t.node_id == "socie_ingestor_code" for t in session.state.agent_traces)
        assert any(t.node_id == "socie_ingestor_agent" and t.token_usage["total_tokens"] == 420 for t in session.state.agent_traces)
        assert any(ev.get("node") == "SOCIE_INGEST" and ev.get("rerouted_from_deterministic") is True for ev in session.state.audit_trail)

        # Verify Audit Lock blocks mutations (403)
        session.state.is_audit_locked = True
        lock_resp = client.put("/api/step7/equity-changes", json=save_payload)
        assert lock_resp.status_code == 403
    finally:
        session.state = prev_state
        session.active_run_id = prev_run
        session.active_company_id = prev_comp


def test_multi_file_batch_and_one_by_one_append_stitching():
    # 1. Deterministic Excel append: strips repeated (CONTD.) header, appends rows, rebuilds =SUM()
    wb1 = openpyxl.Workbook()
    ws1 = wb1.active
    ws1.append(["Particulars", "Retained Earnings", "FCTR"])
    ws1.append(["Opening Balance", 100.0, 10.0])
    buf1 = io.BytesIO()
    wb1.save(buf1)

    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.append(["CONSOLIDATED STATEMENT OF CHANGES IN EQUITY (CONTD.)", "", ""])
    ws2.append(["Particulars", "Retained Earnings", "FCTR"])
    ws2.append(["Profit for the period", 50.0, 5.0])
    ws2.append(["Total", "=SUM(B2:B2)", "=SUM(C2:C2)"])
    buf2 = io.BytesIO()
    wb2.save(buf2)

    p1 = NoteIngestor.ingest_file(buf1.getvalue(), "page1.xlsx", mode="keep_numbers", enable_quality_gate=True)
    stitched = NoteIngestor.ingest_multiple_and_stitch(
        files=[(buf2.getvalue(), "page2.xlsx")],
        mode="keep_numbers",
        ingest_action="append",
        existing_rows=p1["rows"],
        existing_merges=p1["merges"],
        enable_quality_gate=True,
    )
    assert stitched["extraction_method"] == "DETERMINISTIC"
    assert stitched["stitch_mode"] == "APPEND_DETERMINISTIC"
    # Page 1 had 2 rows (hdr + opening), Page 2 adds 2 body rows (Profit + Total) => 4 rows
    assert len(stitched["rows"]) == 4
    # Rebuilt =SUM(B2:B3) should equal 100 + 50 = 150
    assert stitched["rows"][3][1].computed_value == pytest.approx(150.0)
    assert stitched["rows"][3][2].computed_value == pytest.approx(15.0)

    # 2. Multi-image batch upload routes all pages in order to Gemini Multimodal Stitcher
    stitched_ai_grid = [
        [DisclosureCell(value="Particulars", data_type="text", is_header=True), DisclosureCell(value="Amount", data_type="text", is_header=True)],
        [DisclosureCell(value="Page 1 Row", data_type="text"), DisclosureCell(value=200.0, computed_value=200.0, data_type="number")],
        [DisclosureCell(value="Page 2 Row", data_type="text"), DisclosureCell(value=300.0, computed_value=300.0, data_type="number")],
        [DisclosureCell(value="Total", data_type="text", is_total=True), DisclosureCell(value="=SUM(B2:B3)", data_type="formula", is_total=True)],
    ]
    # Valid 1x1 PNG header/bytes generated via Pillow
    from PIL import Image
    img_buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(255, 255, 255)).save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    with patch.object(NoteIngestor, "_extract_via_gemini_multimodal_stitch", return_value={
        "source_type": "IMAGE",
        "extraction_method": "GEMINI_AI",
        "rows": stitched_ai_grid,
        "merges": [],
        "token_usage": {"prompt_tokens": 600, "completion_tokens": 250, "total_tokens": 850},
        "model_used": "gemini-2.5-flash",
        "reasoning": "Stitched 2 image pages seamlessly",
    }) as mock_stitch:
        batch_res = NoteIngestor.ingest_multiple_and_stitch(
            files=[(png_bytes, "page1.png"), (png_bytes, "page2.png")],
            line_item_title="Other Equity",
            mode="keep_numbers",
            ingest_action="replace",
            enable_quality_gate=True,
        )
        assert mock_stitch.called
        assert len(mock_stitch.call_args.kwargs["parts_payload"]) == 2
        assert batch_res["stitch_mode"] == "BATCH_AI"
        assert batch_res["pages_count"] == 2
        assert batch_res["rows"][3][1].computed_value == pytest.approx(500.0)

