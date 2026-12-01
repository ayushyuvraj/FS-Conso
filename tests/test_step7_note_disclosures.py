"""Comprehensive tests for Step 7 Note Disclosures, Hybrid Ingestion, Formula Engine & Security."""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fs_conso.agent.auditor_node import StrictTeacherAuditor
from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.disclosure_manager import DisclosureManager
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.note_ingestor import NoteIngestor, evaluate_grid_formulas, is_safe_formula
from fs_conso.core.statement_builder import FinancialStatementBuilder, build_disclosure_nomenclature
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.disclosure import DisclosureCell, MergedRange, NoteDisclosureTemplate
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable


def _make_sample_xlsx_bytes(with_merges: bool = True, multi_sheet: bool = False) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Note 1 PPE"
    # Multi-row merged header
    ws["A1"] = "Particulars"
    ws["B1"] = "Gross Carrying Amount"
    ws["D1"] = "Accumulated Depreciation"
    ws["F1"] = "Net Carrying Amount"
    if with_merges:
        ws.merge_cells("A1:A2")
        ws.merge_cells("B1:C1")
        ws.merge_cells("D1:E1")
        ws.merge_cells("F1:F2")
    ws["B2"] = "Opening"
    ws["C2"] = "Additions"
    ws["D2"] = "Opening"
    ws["E2"] = "Charge"

    ws["A3"] = "Land & Buildings"
    ws["B3"] = 5000.0
    ws["C3"] = 1000.0
    ws["D3"] = 500.0
    ws["E3"] = 200.0
    ws["F3"] = "=B3+C3-D3-E3"

    ws["A4"] = "Plant & Machinery"
    ws["B4"] = 1000.0
    ws["C4"] = 200.0
    ws["D4"] = 300.0
    ws["E4"] = 120.0
    ws["F4"] = "=B4+C4-D4-E4"

    ws["A5"] = "Total"
    ws["B5"] = "=SUM(B3:B4)"
    ws["C5"] = "=SUM(C3:C4)"
    ws["D5"] = "=SUM(D3:D4)"
    ws["E5"] = "=SUM(E3:E4)"
    ws["F5"] = "=SUM(F3:F4)"

    for c in range(1, 7):
        ws.cell(1, c).font = openpyxl.styles.Font(bold=True)
        ws.cell(2, c).font = openpyxl.styles.Font(bold=True)
        ws.cell(5, c).font = openpyxl.styles.Font(bold=True)

    if multi_sheet:
        ws2 = wb.create_sheet("Note 2 ROU")
        ws2["A1"] = "Asset Class"
        ws2["B1"] = "Closing"
        ws2["A2"] = "Leased Buildings"
        ws2["B2"] = 450.0

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_nomenclature_and_borrowings_disambiguation():
    n1 = build_disclosure_nomenclature("C2", ["Balance Sheet", "Assets", "Non-Current Assets"], "Property, plant and equipment")
    assert n1 == "C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment"

    nc_b = build_disclosure_nomenclature("C2", ["Balance Sheet", "Equity and Liabilities", "Non-Current Liabilities"], "Borrowings")
    c_b = build_disclosure_nomenclature("C2", ["Balance Sheet", "Equity and Liabilities", "Current Liabilities"], "Borrowings")
    assert nc_b != c_b
    assert "Non-Current Liabilities_Borrowings" in nc_b
    assert "Current Liabilities_Borrowings" in c_b


def test_formula_security_and_circular_guard():
    assert is_safe_formula("=SUM(B3:B10)") is True
    assert is_safe_formula("=ROUND(AVERAGE(B3:D3), 2)") is True
    assert is_safe_formula("=CMD('calc')") is False
    assert is_safe_formula('=HYPERLINK("http://evil.com", "Click")') is False
    assert is_safe_formula('=WEBSERVICE("http://127.0.0.1")') is False

    # Circular reference must terminate cleanly without RecursionError
    rows = [
        [DisclosureCell(value="=B1", data_type="formula"), DisclosureCell(value="=A1", data_type="formula")],
        [DisclosureCell(value=100.0, data_type="number"), DisclosureCell(value="=A2*2", data_type="formula")],
    ]
    out = evaluate_grid_formulas(rows)
    assert out[1][1].computed_value == 200.0


def test_deterministic_excel_ingestion_keep_and_format_only():
    xlsx_bytes = _make_sample_xlsx_bytes(with_merges=True, multi_sheet=True)

    # 1. Keep numbers
    res_keep = NoteIngestor.ingest_file(
        file_bytes=xlsx_bytes,
        filename="ppe_schedule.xlsx",
        note_number="1",
        line_item_title="Property, plant and equipment",
        mode="keep_numbers",
    )
    assert res_keep["source_type"] == "EXCEL"
    assert res_keep["extraction_method"] == "DETERMINISTIC"
    assert res_keep["selected_sheet"] == "Note 1 PPE"
    assert len(res_keep["merges"]) >= 3
    # Row 5 (index 4), Col F (index 5) -> 5300 + 780 = 6080.0
    assert res_keep["rows"][4][5].computed_value == 6080.0
    assert res_keep["total_cell_ref"] == "F5"

    # 2. Format only (clears body numbers, preserves headers, labels, formulas)
    res_fmt = NoteIngestor.ingest_file(
        file_bytes=xlsx_bytes,
        filename="prior_year_ppe.xlsx",
        note_number="1",
        line_item_title="Property, plant and equipment",
        mode="format_only",
    )
    assert res_fmt["rows"][0][1].value == "Gross Carrying Amount"
    assert res_fmt["rows"][2][0].value == "Land & Buildings"
    assert res_fmt["rows"][2][1].data_type == "blank"
    assert res_fmt["rows"][2][1].value is None
    assert res_fmt["rows"][4][5].data_type == "formula"
    assert res_fmt["rows"][4][5].computed_value == 0.0

    # 3. Sheet override selection
    res_s2 = NoteIngestor.ingest_file(
        file_bytes=xlsx_bytes,
        filename="ppe_schedule.xlsx",
        sheet_name="Note 2 ROU",
        mode="keep_numbers",
    )
    assert res_s2["selected_sheet"] == "Note 2 ROU"
    assert res_s2["rows"][1][1].computed_value == 450.0


def test_csv_ingestion_and_formula_injection_defense():
    csv_data = 'Particulars,2025,2024\nLand,1000,900\n"=HYPERLINK(""http://bad"",""x"")",500,400\nTotal,=SUM(B2:B3),=SUM(C2:C3)\n'.encode("utf-8")
    res = NoteIngestor.ingest_file(csv_data, "note1.csv", mode="keep_numbers")
    assert res["source_type"] == "CSV"
    assert res["extraction_method"] == "DETERMINISTIC"
    # Dangerous hyperlink neutralized as text
    assert res["rows"][2][0].data_type == "text"
    assert str(res["rows"][2][0].value).startswith("'")
    # Safe SUM evaluated
    assert res["rows"][3][1].computed_value == 1500.0


def test_pdf_hybrid_deterministic_and_image_gemini_routing(monkeypatch):
    # 1. Digital PDF table -> Deterministic via pdfplumber
    fake_page = MagicMock()
    fake_page.extract_text.return_value = "Note 1: Property, plant and equipment\nLand 1000\nTotal 1000"
    fake_page.extract_tables.return_value = [[
        ["Particulars", "Opening", "Closing"],
        ["Land", "1000", "1200"],
        ["Building", "2000", "2300"],
        ["Total", "3000", "3500"],
    ]]
    fake_pdf = MagicMock()
    fake_pdf.__enter__.return_value = fake_pdf
    fake_pdf.__exit__.return_value = False
    fake_pdf.pages = [fake_page]

    with patch("pdfplumber.open", return_value=fake_pdf):
        res_pdf = NoteIngestor.ingest_file(b"%PDF-1.4 fake", "digital_note.pdf", note_number="1", line_item_title="Property, plant and equipment")
    assert res_pdf["source_type"] == "PDF"
    assert res_pdf["extraction_method"] == "DETERMINISTIC"
    assert res_pdf["rows"][3][2].computed_value == 3500.0

    # 2. Image PNG -> Gemini Multimodal Vision
    img_buf = io.BytesIO()
    Image.new("RGB", (60, 40), color="white").save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    fake_json = json.dumps({
        "rows": [
            [{"value": "Asset Class", "is_header": True}, {"value": "Closing", "is_header": True}],
            [{"value": "Equipment"}, {"value": 6080}],
            [{"value": "Total", "is_total": True}, {"value": "=SUM(B2:B2)", "is_total": True}],
        ],
        "merges": [],
        "total_cell_ref": "B3",
        "reasoning": "Extracted PPE photo schedule."
    })
    fake_resp = SimpleNamespace(
        text=fake_json,
        usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=85, total_token_count=205),
    )
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_resp

    monkeypatch.setattr("fs_conso.core.note_ingestor.config.gemini_api_key", "AIzaSyTestKey12345678901234567890")
    with patch("google.genai.Client", return_value=fake_client):
        res_img = NoteIngestor.ingest_file(png_bytes, "ppe_photo.png", note_number="1", line_item_title="Property, plant and equipment", mode="format_only")

    assert res_img["source_type"] == "IMAGE"
    assert res_img["extraction_method"] == "GEMINI_AI"
    assert res_img["token_usage"]["total_tokens"] == 205
    # Format-only cleared the body input cell (B2) while keeping the formula in B3
    assert res_img["rows"][1][1].data_type == "blank"
    assert res_img["rows"][2][1].data_type == "formula"

    # 3. Corrupt image raises clean ValueError
    with pytest.raises(ValueError, match="Invalid or corrupted image"):
        NoteIngestor.ingest_file(b"not-an-image", "broken.png")


def test_company_template_reuse_and_cross_company_copy(tmp_path):
    cm = CompanyManager(workspaces_dir=tmp_path)
    cm.create_company("c2", "Client Two Ltd", reporting_currency="INR", company_code="C2")
    cm.create_company("c1", "Client One Ltd", reporting_currency="INR", company_code="C1")
    dm = DisclosureManager(company_mgr=cm)

    # Path traversal defense: dot-only slug or invalid tag is rejected, and path never escapes workspace
    with pytest.raises(ValueError):
        dm._safe_tag_slug("../../..")
    safe_escaped_dir = cm._company_dir("../../evil")
    assert safe_escaped_dir.resolve().is_relative_to(cm.workspaces_dir.resolve())

    parsed = NoteIngestor.ingest_file(_make_sample_xlsx_bytes(), "c2_ppe.xlsx", note_number="1", line_item_title="Property, plant and equipment")
    tpl = NoteDisclosureTemplate(
        disclosure_id="",
        nomenclature="",
        company_id="c2",
        company_code="C2",
        statement_type="BS",
        section_path=["Balance Sheet", "Assets", "Non-Current Assets"],
        line_item_tag="PPE",
        line_item_title="Property, plant and equipment",
        note_number="1",
        col_widths=parsed["col_widths"],
        rows=parsed["rows"],
        merges=parsed["merges"],
        total_cell_ref=parsed["total_cell_ref"],
        source_type="EXCEL",
        extraction_method="DETERMINISTIC",
    )
    saved_c2 = dm.save_disclosure("c2", tpl, strip_numbers_in_template=True)
    assert saved_c2.nomenclature == "C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment"
    # Template on Company Profile has numbers stripped (ready for future runs)
    assert saved_c2.rows[2][1].data_type == "blank"
    assert saved_c2.rows[4][5].data_type == "formula"

    # Copy C2 format to C1
    cloned_c1 = dm.copy_disclosure("c2", "PPE", "c1", "PPE", include_values=False)
    assert cloned_c1.nomenclature == "C1_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment"
    assert cloned_c1.copied_from == saved_c2.nomenclature
    assert len(cloned_c1.merges) == len(saved_c2.merges)
    assert len(dm.list_all_disclosures_catalog()) == 2


def test_excel_report_writer_note_tabs_hyperlinks_and_auditor(tmp_path):
    coa = ChartOfAccounts(items={
        "A1101": COAItem(account_code="A1101", account_name="Property, plant and equipment", account_type=AccountClassification.ASSET),
        "E2101": COAItem(account_code="E2101", account_name="Equity share capital", account_type=AccountClassification.EQUITY),
    })
    hierarchy = EntityHierarchy(
        parent_entity_code="C2",
        entities={
            "C2": LegalEntity(entity_code="C2", entity_name="Client Two", input_currency="INR", holding_percentage=1.0, consolidation_method="Parent")
        }
    )
    fx = FXRateTable(period="31-03-2025", reporting_currency="INR", rates={})
    conso_tb = ConsolidatedTrialBalance(
        period="31-03-2025",
        currency="INR",
        entity_codes=["C2"],
        rows=[
            ConsolidatedRow(account_code="A1101", account_description="Property, plant and equipment", account_type=AccountClassification.ASSET, entity_translated_amounts={"C2": 6080.0}, total_entities=6080.0, consolidated_total=6080.0),
            ConsolidatedRow(account_code="E2101", account_description="Equity share capital", account_type=AccountClassification.EQUITY, entity_translated_amounts={"C2": -6080.0}, total_entities=-6080.0, consolidated_total=-6080.0),
        ],
        total_consolidated=0.0,
    )

    parsed = NoteIngestor.ingest_file(_make_sample_xlsx_bytes(), "ppe.xlsx", note_number="1", line_item_title="Property, plant and equipment")
    disc_payload = {
        "line_item_tag": "PPE",
        "note_number": "1",
        "nomenclature": "C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment",
        "rows": [r for r in parsed["rows"]],
        "merges": parsed["merges"],
    }

    writer = ExcelReportWriter(coa, hierarchy, fx)
    out_xlsx = tmp_path / "Consolidated_Financial_Statements.xlsx"
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=EliminationResult(matched_pairs=[], exception_pairs=[], total_eliminations=0.0),
        consolidated_tb=conso_tb,
        audit_log=None,
        note_disclosures=[disc_payload],
    )

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    assert "Note_1_PPE" in wb.sheetnames
    ws_bs = wb["Balance_Sheet"]
    # Row 6 is Property, plant and equipment; Col 2 is Note 1 with internal hyperlink
    assert ws_bs.cell(6, 2).value == 1
    assert ws_bs.cell(6, 2).hyperlink is not None
    assert "Note_1_PPE" in str(ws_bs.cell(6, 2).hyperlink.location or ws_bs.cell(6, 2).hyperlink.target)

    ws_note = wb["Note_1_PPE"]
    assert "C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment" in str(ws_note["A1"].value)
    # Row 5 (index 4) shifted by +2 -> Row 7 in consolidated workbook; formula shifted from SUM(F3:F4) -> SUM(F5:F6)
    assert ws_note["F7"].value == "=SUM(F5:F6)"
    wb.close()

    # Standalone single-note export keeps 1:1 row coordinates
    single_xlsx = tmp_path / "Single_Note_1.xlsx"
    writer.write_single_note_workbook(single_xlsx, disc_payload)
    wb_single = openpyxl.load_workbook(single_xlsx, data_only=False)
    assert wb_single.active["F5"].value == "=SUM(F3:F4)"
    wb_single.close()

    # StrictTeacherAuditor still passes cleanly (Formula Integrity = 25/25)
    state = ConsolidationState(
        company_id="c2",
        period="31-03-2025",
        consolidated_tb=conso_tb,
        elimination_result=EliminationResult(matched_pairs=[], exception_pairs=[], total_eliminations=0.0),
        output_excel_path=str(out_xlsx),
        current_step=7,
        completed_steps=[1, 2, 3, 4, 5, 6, 7],
        audit_trail=[{"a": 1}] * 6,
    )
    score, eval_res = StrictTeacherAuditor.audit(state)
    assert eval_res["pillar_breakdown"]["formula_integrity"] == 25.0
    assert score >= 95.0


def test_step7_note_api_endpoints_end_to_end(tmp_path, monkeypatch):
    import fs_conso.web.app as web_app

    cm = CompanyManager(workspaces_dir=tmp_path / "workspaces")
    cm.create_company("c2", "Client Two Ltd", reporting_currency="INR", company_code="C2")
    cm.create_company("c1", "Client One Ltd", reporting_currency="INR", company_code="C1")
    dm = DisclosureManager(company_mgr=cm)

    monkeypatch.setattr(web_app, "company_manager", cm)
    monkeypatch.setattr(web_app, "disclosure_manager", dm)
    monkeypatch.setattr(web_app.run_manager, "company_manager", cm)
    monkeypatch.setattr(web_app.run_manager, "workspaces_dir", cm.workspaces_dir)
    monkeypatch.setattr(web_app.config, "outputs_dir", tmp_path / "outputs")

    prev_company_id = web_app.session.active_company_id
    prev_run_id = web_app.session.active_run_id
    prev_state = web_app.session.state

    try:
        web_app.session.active_company_id = "c2"
        web_app.session.active_run_id = None
        web_app.session.state = ConsolidationState(
            company_id="c2",
            period="31-03-2025",
            consolidated_tb=ConsolidatedTrialBalance(
                period="31-03-2025",
                currency="INR",
                entity_codes=["C2"],
                rows=[
                    ConsolidatedRow(account_code="A1101", account_description="Property, plant and equipment", account_type=AccountClassification.ASSET, entity_translated_amounts={"C2": 6080.0}, total_entities=6080.0, consolidated_total=6080.0),
                    ConsolidatedRow(account_code="E2101", account_description="Equity share capital", account_type=AccountClassification.EQUITY, entity_translated_amounts={"C2": -6080.0}, total_entities=-6080.0, consolidated_total=-6080.0),
                ],
                total_consolidated=0.0,
            ),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
        )

        client = TestClient(web_app.app)

        # 1. Ingest Excel into C2 Note 1 (PPE)
        xlsx_bytes = _make_sample_xlsx_bytes()
        r1 = client.post(
            "/api/step7/notes/PPE/ingest",
            files={"file": ("c2_ppe.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"mode": "keep_numbers"},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "FILLED"
        assert d1["nomenclature"] == "C2_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment"
        assert d1["note_total"] == 6080.0
        assert d1["reconciliation_diff"] == 0.0

        # 2. Verify Company Profile disclosures endpoint shows C2's format
        r_comp = client.get("/api/companies/c2/disclosures")
        assert r_comp.status_code == 200
        assert len(r_comp.json()["disclosures"]) == 1

        # 3. Future run for C2 automatically inherits template (with blank numbers)
        web_app.session.state = ConsolidationState(company_id="c2", period="31-03-2026")
        r_next = client.get("/api/step7/notes/PPE")
        assert r_next.status_code == 200
        d_next = r_next.json()
        assert d_next["status"] == "TEMPLATE_ATTACHED"
        assert d_next["has_company_template"] is True
        assert d_next["rows"][2][1]["value"] is None  # Template numbers cleared

        # 4. Switch to C1 and copy format from C2
        web_app.session.active_company_id = "c1"
        web_app.session.state = ConsolidationState(company_id="c1", period="31-03-2025")
        r_copy = client.post(
            "/api/step7/notes/copy-from-company",
            json={"source_company_id": "c2", "source_tag": "PPE", "target_tag": "PPE", "include_values": False},
        )
        assert r_copy.status_code == 200
        assert r_copy.json()["nomenclature"] == "C1_Balance Sheet_Assets_Non-Current Assets_Property, plant and equipment"

        # 5. Export standalone single note .xlsx
        r_exp = client.get("/api/step7/notes/PPE/export-xlsx")
        assert r_exp.status_code == 200
        assert r_exp.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

        # 6. Finalized run rejects edits with 403
        web_app.session.state.is_finalized = True
        r_locked = client.post("/api/step7/notes/PPE/save", json={"rows": d_next["rows"], "merges": []})
        assert r_locked.status_code == 403
    finally:
        web_app.session.active_company_id = prev_company_id
        web_app.session.active_run_id = prev_run_id
        web_app.session.state = prev_state
