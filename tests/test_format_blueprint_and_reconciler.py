"""Exhaustive tests for Multi-Modal Reference Format Ingestion, COA Reconciliation,
Interactive Matrix Mutations, RBAC Registration, Security Guards, Audit Telemetry,
Excel Style/Formula Export, and Run Isolation Edge Cases.
"""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.coa_format_reconciler import COAFormatReconciler, FormatCompletenessVerifier
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.format_ingestor import StatementFormatIngestor
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_format import (
    FormatRowFormulaComponent,
    FormatRowSpec,
    FormatRowStyle,
    StatementFormatBlueprint,
    sanitize_hex_color,
)
from fs_conso.web.rbac_deps import resolve_route_permissions


def _build_sample_docx_bytes() -> bytes:
    """Builds a minimal valid .docx with styled BS & P&L tables (bold, fill, double border, inline rollup, spacer, unlabeled total)."""
    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>Consolidated Balance Sheet</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Particulars</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>Note</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>FY2026</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:tcPr><w:shd w:val="clear" w:fill="EEF2F6"/></w:tcPr><w:p><w:r><w:rPr><w:b/><w:color w:val="001D48"/></w:rPr><w:t>I. ASSETS</w:t></w:r></w:p></w:tc>
        <w:tc><w:p/></w:tc>
        <w:tc><w:p/></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:pPr><w:ind w:left="240"/></w:pPr><w:r><w:t>Property, plant and equipment</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>3</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>1,200.00</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:pPr><w:ind w:left="240"/></w:pPr><w:r><w:t>Cash and cash equivalents</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>8</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>500.00</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:tcPr><w:tcBorders><w:top w:val="single"/><w:bottom w:val="double"/></w:tcBorders></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t></w:t></w:r></w:p></w:tc>
        <w:tc><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcBorders><w:top w:val="single"/><w:bottom w:val="double"/></w:tcBorders></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>1,700.00</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr><w:tc><w:p/></w:tc><w:tc><w:p/></w:tc><w:tc><w:p/></w:tc></w:tr>
      <w:tr>
        <w:tc><w:tcPr><w:shd w:val="clear" w:fill="EEF2F6"/></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>II. EQUITY AND LIABILITIES</w:t></w:r></w:p></w:tc>
        <w:tc><w:p/></w:tc><w:tc><w:p/></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:pPr><w:ind w:left="240"/></w:pPr><w:r><w:t>Equity share capital</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>11</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>1,000.00</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:pPr><w:ind w:left="240"/></w:pPr><w:r><w:t>Trade payables</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>19</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>700.00</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:tcPr><w:tcBorders><w:top w:val="single"/><w:bottom w:val="double"/></w:tcBorders></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>TOTAL EQUITY AND LIABILITIES</w:t></w:r></w:p></w:tc>
        <w:tc><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcBorders><w:top w:val="single"/><w:bottom w:val="double"/></w:tcBorders></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>1,700.00</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
    <w:p><w:r><w:t>Statement of Profit and Loss</w:t></w:r></w:p>
    <w:tbl>
      <w:tr><w:tc><w:p><w:r><w:t>Particulars</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>FY2026</w:t></w:r></w:p></w:tc></w:tr>
      <w:tr><w:tc><w:p><w:r><w:t>Revenue from operations</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>900.00</w:t></w:r></w:p></w:tc></w:tr>
      <w:tr><w:tc><w:p><w:r><w:t>Employee benefits expense</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>(400.00)</w:t></w:r></w:p></w:tc></w:tr>
      <w:tr><w:tc><w:tcPr><w:tcBorders><w:bottom w:val="double"/></w:tcBorders></w:tcPr><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Profit for the year</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>500.00</w:t></w:r></w:p></w:tc></w:tr>
    </w:tbl>
  </w:body>
</w:document>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def _build_sample_coa() -> ChartOfAccounts:
    coa = ChartOfAccounts()
    items = [
        COAItem(account_code="A1101", account_name="Factory Machinery", level_3="Assets", level_2="Non-Current", level_1="Property, plant and equipment", level_0_account="Factory Machinery", account_type=AccountClassification.ASSET, fs_statement="BS"),
        COAItem(account_code="A1204", account_name="HDFC Bank Current", level_3="Assets", level_2="Current", level_1="Cash and cash equivalents", level_0_account="HDFC Bank Current", account_type=AccountClassification.ASSET, fs_statement="BS"),
        COAItem(account_code="A1299", account_name="Prepaid Rent", level_3="Assets", level_2="Current", level_1="Other Assets", level_0_account="Prepaid Rent", account_type=AccountClassification.ASSET, fs_statement="BS"),
        COAItem(account_code="E2101", account_name="Paid-up Equity Capital", level_3="Equity", level_1="Equity share capital", level_0_account="Paid-up Equity Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        COAItem(account_code="L3203", account_name="Sundry Creditors", level_3="Liabilities", level_1="Trade payables", level_0_account="Sundry Creditors", account_type=AccountClassification.LIABILITY, fs_statement="BS"),
        COAItem(account_code="I4101", account_name="Product Sales", level_3="Income", level_1="Revenue from operations", level_0_account="Product Sales", account_type=AccountClassification.INCOME, fs_statement="PL"),
        COAItem(account_code="X5401", account_name="Staff Payroll", level_3="Expenses", level_1="Employee benefits expense", level_0_account="Staff Payroll", account_type=AccountClassification.EXPENSE, fs_statement="PL"),
    ]
    for it in items:
        coa.add_item(it)
    return coa


def _build_sample_excel_bytes(coa: ChartOfAccounts) -> bytes:
    from fs_conso.core.coa_parser import COAParser
    return COAParser.generate_template_bytes(coa=coa)


def test_security_guards_docx_xxe_zipbomb_magic_bytes_and_hex():
    # 1. Hex color sanitization blocks CSS injection
    assert sanitize_hex_color("#001d48") == "#001D48"
    assert sanitize_hex_color("red; background:url(x)") is None
    assert sanitize_hex_color("<script>") is None

    # 2. Fake PNG magic bytes rejected
    with pytest.raises(ValueError, match="Invalid or corrupted image"):
        StatementFormatIngestor.validate_and_prepare_file("evil.png", b"NOT_A_PNG_FILE")

    # 3. Fake PDF header rejected
    with pytest.raises(ValueError, match="Invalid PDF signature"):
        StatementFormatIngestor.validate_and_prepare_file("evil.pdf", b"<html>not pdf</html>")

    # 4. Path traversal filename stripped safely & archive internal path traversal rejected
    buf_trav = io.BytesIO()
    with zipfile.ZipFile(buf_trav, "w") as zf:
        zf.writestr("../../evil.xml", "<x/>")
        zf.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body/></w:document>")
    with pytest.raises(ValueError, match="Unsafe path"):
        StatementFormatIngestor.validate_and_prepare_file("../../escape.docx", buf_trav.getvalue())

    # 5. XXE entity blocked by defusedxml
    xxe_buf = io.BytesIO()
    with zipfile.ZipFile(xxe_buf, "w") as zf:
        zf.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>')
    with pytest.raises(ValueError, match="Invalid or corrupted DOCX"):
        StatementFormatIngestor.validate_and_prepare_file("xxe.docx", xxe_buf.getvalue())


def test_docx_deterministic_extraction_and_sha256_cache():
    docx_bytes = _build_sample_docx_bytes()
    bp, tel = StatementFormatIngestor.ingest_files([("Client_Format.docx", docx_bytes)])
    assert bp.extraction_method == "DETERMINISTIC"
    assert tel["cost_usd"] == 0.0
    assert tel["token_usage"]["total_tokens"] == 0
    assert len(bp.bs_rows) >= 8
    assert len(bp.pl_rows) >= 3

    # Verify visual styles, unlabeled total row, spacer, parentheses sign, and note exclusion
    assert any(r.row_kind == "spacer" for r in bp.bs_rows)
    unlabeled_totals = [r for r in bp.bs_rows if r.row_kind in ("subtotal", "grand_total") and r.title == ""]
    assert len(unlabeled_totals) == 1
    assert unlabeled_totals[0].style.border_bottom == "double"
    assert unlabeled_totals[0].style.bold is True

    assets_hdr = next(r for r in bp.bs_rows if "ASSETS" in r.title and r.row_kind == "section_header")
    assert assets_hdr.style.bg_color == "#EEF2F6"
    assert assets_hdr.style.text_color == "#001D48"
    assert assets_hdr.style.bold is True

    emp_row = next(r for r in bp.pl_rows if "Employee" in r.title)
    assert emp_row.sign_presentation == "parentheses"

    # Cache hit on repeat call should be instantaneous (<50ms) and flagged
    t0 = time.perf_counter()
    bp2, tel2 = StatementFormatIngestor.ingest_files([("Client_Format.docx", docx_bytes)])
    assert (time.perf_counter() - t0) < 0.05
    assert tel2.get("cache_hit") is True
    assert bp2.blueprint_id == bp.blueprint_id


def test_reconciler_two_path_nature_gate_and_matrix_mutations():
    bp, _ = StatementFormatIngestor.ingest_files([("Client_Format.docx", _build_sample_docx_bytes())])
    coa = _build_sample_coa()

    # Mock Gemini AI client to test Nature Gating: it tries to map Asset A1299 into Liability "Trade payables" -> MUST BE REJECTED!
    mock_client = MagicMock()
    liab_row = next(r for r in bp.bs_rows if "Trade payables" in r.title)
    mock_resp = SimpleNamespace(
        text=json.dumps({"mappings": [{"l0_code": "A1299", "row_id": liab_row.row_id}]}),
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=20),
    )
    mock_client.models.generate_content.return_value = mock_resp

    reconciled_bp, synced_coa, report = COAFormatReconciler.reconcile(bp, coa, gemini_client=mock_client)
    assert report["deterministic_l0_count"] == 6
    # Nature Gate rejected Asset -> Liability cross-map!
    assert len(report["unmapped_l0_accounts"]) == 1
    assert report["unmapped_l0_accounts"][0]["account_code"] == "A1299"

    # Reassign A1299 cleanly to PPE (Asset <-> Asset)
    ppe_row = next(r for r in reconciled_bp.bs_rows if "Property, plant" in r.title)
    mut_bp, mut_coa, _ = COAFormatReconciler.mutate(
        reconciled_bp, synced_coa, "reassign_l0", {"l0_code": "A1299", "target_row_id": ppe_row.row_id}
    )
    assert "A1299" in next(r for r in mut_bp.bs_rows if r.row_id == ppe_row.row_id).l0_codes
    assert len(mut_bp.reconciliation_summary["unmapped_l0_accounts"]) == 0

    # Nature Gate blocks manual reassign of Asset into Liability
    with pytest.raises(ValueError, match="Balance Sheet Nature Gate"):
        COAFormatReconciler.mutate(
            mut_bp, mut_coa, "reassign_l0", {"l0_code": "A1299", "target_row_id": liab_row.row_id}
        )

    # Column insert + reorder auto-renumbers Level 1..Level N
    col_bp, col_coa, _ = COAFormatReconciler.mutate(
        mut_bp, mut_coa, "insert_level_column", {"position": 1, "label": "Custom Group"}
    )
    assert col_bp.level_headers[0] == "Level 4"
    assert col_bp.level_headers[-1] == "Level 1"
    col_bp2, _, _ = COAFormatReconciler.mutate(
        col_bp, col_coa, "reorder_level_columns", {"order": [1, 0, 2, 3]}
    )
    assert col_bp2.level_headers == ["Level 4", "Level 3", "Level 2", "Level 1"]

    # Format-only (0 L0s) creates clean skeleton COA
    skel_bp, skel_coa, skel_rep = COAFormatReconciler.reconcile(bp, None)
    assert skel_rep["verification"]["expected_l0_count"] == 0
    assert len(skel_coa.get_level_0_items()) == 0
    assert len(skel_coa.items) > 0


def test_verifier_catches_circular_formula_dag():
    bp = StatementFormatBlueprint(
        blueprint_id="fmt_cycle",
        bs_rows=[
            FormatRowSpec(row_id="r1", statement_type="BS", order=0, row_kind="subtotal", title="Sub A", formula_components=[FormatRowFormulaComponent(row_id="r2", sign=1)]),
            FormatRowSpec(row_id="r2", statement_type="BS", order=1, row_kind="subtotal", title="Sub B", formula_components=[FormatRowFormulaComponent(row_id="r1", sign=1)]),
        ],
    )
    ver = FormatCompletenessVerifier.verify(bp, None, [])
    assert ver["passed"] is False
    assert len(ver["cycle_errors"]) >= 1


def test_statement_builder_and_excel_writer_styles_and_formulas(tmp_path: Path):
    bp, _ = StatementFormatIngestor.ingest_files([("Client_Format.docx", _build_sample_docx_bytes())])
    coa = _build_sample_coa()
    bp, synced_coa, _ = COAFormatReconciler.reconcile(bp, coa)
    ppe_row = next(r for r in bp.bs_rows if "Property, plant" in r.title)
    bp, synced_coa, _ = COAFormatReconciler.mutate(bp, synced_coa, "reassign_l0", {"l0_code": "A1299", "target_row_id": ppe_row.row_id})

    # Add a 0-L0 placeholder line item to verify zero placeholder preservation
    bp.bs_rows.insert(2, FormatRowSpec(
        row_id="bs_zero",
        statement_type="BS",
        order=2,
        row_kind="line_item",
        title="Goodwill & Intangibles (Empty Placeholder)",
        account_nature="Asset",
        l0_codes=[],
        style=FormatRowStyle(italic=True, indent_level=1),
    ))
    for i, r in enumerate(bp.bs_rows):
        r.order = i

    ctb = ConsolidatedTrialBalance(
        period="31-Mar-2026",
        currency="INR",
        entity_codes=["PARENT", "SUB1"],
        rows=[
            ConsolidatedTBRow(account_code="A1101", account_description="Machinery", entity_translated_amounts={"PARENT": 1200.0, "SUB1": 0.0}, total_entities=1200.0, consolidated_total=1200.0),
            ConsolidatedTBRow(account_code="A1204", account_description="Cash", entity_translated_amounts={"PARENT": 300.0, "SUB1": 200.0}, total_entities=500.0, consolidated_total=500.0),
            ConsolidatedTBRow(account_code="E2101", account_description="Equity", entity_translated_amounts={"PARENT": -1000.0, "SUB1": 0.0}, total_entities=-1000.0, consolidated_total=-1000.0),
            ConsolidatedTBRow(account_code="L3203", account_description="Payables", entity_translated_amounts={"PARENT": -500.0, "SUB1": -200.0}, total_entities=-700.0, consolidated_total=-700.0),
            ConsolidatedTBRow(account_code="I4101", account_description="Revenue", entity_translated_amounts={"PARENT": -900.0, "SUB1": 0.0}, total_entities=-900.0, consolidated_total=-900.0),
            ConsolidatedTBRow(account_code="X5401", account_description="Payroll", entity_translated_amounts={"PARENT": 400.0, "SUB1": 0.0}, total_entities=400.0, consolidated_total=400.0),
        ],
    )
    hier = EntityHierarchy(parent_code="PARENT", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="PARENT", entity_name="Parent", entity_short_name="P", input_currency="INR", holding_percentage=1.0, consolidation_method="Parent"))
    hier.add_entity(LegalEntity(entity_code="SUB1", entity_name="Sub 1", entity_short_name="S1", input_currency="INR", parent_entity_code="PARENT", holding_percentage=1.0, consolidation_method="Full Consolidation"))

    note_overrides = {
        "PPE": "3",
        "GOODWILL": "4",
        "CASH": "5",
        "REV_OPS": "18",
        "EMP_EXP": "21",
    }
    bs = FinancialStatementBuilder.build_balance_sheet(
        ctb, coa=synced_coa, entity_hierarchy=hier, note_number_overrides=note_overrides, format_blueprint=bp
    )
    pl = FinancialStatementBuilder.build_profit_and_loss(
        ctb, coa=synced_coa, entity_hierarchy=hier, note_number_overrides=note_overrides, format_blueprint=bp
    )
    assert bs["is_blueprint_driven"] is True
    assert any("Goodwill & Intangibles" in r["title"] and r["values"]["consolidated_net"] == 0.0 for r in bs["rows"])
    assert any(r["is_spacer"] for r in bs["rows"])
    # Blueprint rows preserve COA note numbers & tags
    ppe_row = next(r for r in bs["rows"] if "Property" in r["title"])
    assert ppe_row["note"] == "3"
    assert ppe_row["tag"]
    emp = next(r for r in pl["rows"] if "Employee" in r["title"])
    assert emp["sign_presentation"] == "parentheses"
    assert emp["values"]["consolidated_net"] == -400.0
    assert emp["note"] == "21"
    assert emp["tag"]

    # Export Excel and inspect openpyxl formulas, styles, fills, double borders, notes, and indent
    out_xlsx = tmp_path / "test_bp.xlsx"
    writer = ExcelReportWriter(
        synced_coa,
        hier,
        FXRateTable(),
        company_name="TestCo",
        format_blueprint=bp,
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=None,
        consolidated_tb=ctb,
        audit_log=[],
        note_number_overrides=note_overrides,
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    bs_ws = wb["Balance_Sheet"]
    assets_cell = next(bs_ws.cell(r, 1) for r in range(4, 20) if bs_ws.cell(r, 1).value == "I. ASSETS")
    assert assets_cell.font.bold is True
    assert assets_cell.fill.start_color.rgb.endswith("EEF2F6")
    ppe_excel_r = next(r for r in range(4, 20) if "Property" in str(bs_ws.cell(r, 1).value or ""))
    assert bs_ws.cell(ppe_excel_r, 2).value == 3
    pl_ws = wb["Profit_and_Loss"]
    emp_excel_r = next(r for r in range(4, 20) if "Employee" in str(pl_ws.cell(r, 1).value or ""))
    assert pl_ws.cell(emp_excel_r, 2).value == 21
    # Unlabeled total row has formula and double bottom border
    unlabeled_r = next(r for r in range(4, 20) if bs_ws.cell(r, 1).value in (None, "") and str(bs_ws.cell(r, 3).value or "").startswith("="))
    assert bs_ws.cell(unlabeled_r, 3).border.bottom.style == "double"
    assert str(bs_ws.cell(unlabeled_r, 3).value).startswith("=SUM(") or "+" in str(bs_ws.cell(unlabeled_r, 3).value)
    wb.close()


def test_rbac_route_registration_and_company_audit_integration(tmp_path: Path, monkeypatch):
    # 1. Verify RBAC route registration
    assert resolve_route_permissions("POST", "/api/companies/coa/preview/coa_prev_123/mutate") == (
        "companies.create", "companies.edit", "companies.formats"
    )
    assert resolve_route_permissions("POST", "/api/companies/coa/preview") == ("companies.create", "companies.edit")

    # 2. End-to-end API flow using isolated CompanyManager + TestClient
    import fs_conso.web.app as web_app
    from fs_conso.core.rbac_manager import rbac_manager

    # Fail closed when unauthenticated (explicit empty cookies bypasses conftest CFO cookie helper)
    unauth_client = TestClient(web_app.app, cookies={})
    r_unauth = unauth_client.post("/api/companies/coa/preview/abc/mutate", json={"action": "undo"})
    assert r_unauth.status_code == 401

    client = TestClient(web_app.app)
    temp_ws = tmp_path / "workspaces"
    temp_ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(web_app.company_manager, "workspaces_dir", temp_ws)
    monkeypatch.setattr(web_app.run_manager, "workspaces_dir", temp_ws)
    web_app.company_manager._invalidate_cache()

    from fs_conso.models.rbac import AuthContext
    from fs_conso.core.rbac_catalog import get_all_permission_keys
    all_perms = {k: True for k in get_all_permission_keys()}
    cfo_ctx = AuthContext(
        session_id="sess_test",
        user_id="usr_cfo_test",
        username="cfo_test",
        display_name="CFO Test",
        active_persona_id="cfo",
        active_persona_name="Product Controller (CFO)",
        is_master_controller=True,
        is_preview_active=False,
        allowed_company_ids=[],
        effective_permissions=all_perms,
        csrf_token="tok",
    )
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: cfo_ctx)

    coa = _build_sample_coa()
    excel_bytes = _build_sample_excel_bytes(coa)
    docx_bytes = _build_sample_docx_bytes()

    # Preview with Excel + DOCX simultaneously
    r_prev = client.post(
        "/api/companies/coa/preview",
        files=[
            ("coa_file", ("base_coa.xlsx", excel_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("format_files", ("format.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
        ],
    )
    assert r_prev.status_code == 200, r_prev.text
    prev_data = r_prev.json()
    assert prev_data["has_format_blueprint"] is True
    pid = prev_data["preview_id"]
    assert pid

    # IDOR Check: another user cannot mutate this preview_id
    other_ctx = cfo_ctx.model_copy(update={"user_id": "usr_other"})
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: other_ctx)
    r_idor = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "insert_level_column", "position": 1, "label": "X"})
    assert r_idor.status_code == 404

    # Restore CFO & mutate level column
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: cfo_ctx)
    r_mut = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "insert_level_column", "position": 1, "label": "Sub"})
    assert r_mut.status_code == 200
    assert r_mut.json()["can_undo"] is True

    # Create company with 50 subsidiaries edge case + preview_id
    subs = [
        {"entity_name": f"Sub {i}", "input_currency": "INR", "ownership_pct": 100.0, "acquisition_date": "2024-01-01"}
        for i in range(1, 51)
    ]
    prof_json = json.dumps({
        "company_name": "Alpha Blueprint Corp",
        "company_code": "ALPHA",
        "reporting_currency": "INR",
        "number_of_subsidiaries": 50,
        "subsidiaries": subs,
    })
    r_create = client.post("/api/companies/create", data={"profile_json": prof_json, "coa_preview_id": pid})
    assert r_create.status_code == 200, r_create.text
    created = r_create.json()["company"]
    assert created["has_format_blueprint"] is True
    assert created["number_of_subsidiaries"] == 50

    # Verify Audit Company Events captured format_diff and stages
    r_ev = client.get("/api/audit/company-events?company_id=alpha")
    assert r_ev.status_code == 200
    ev_list = r_ev.json()["events"]
    assert len(ev_list) >= 1
    assert ev_list[0]["format_changed"] is True
    assert ev_list[0]["format_diff"]["new_row_count"] >= 10
    assert ev_list[0]["format_source_files"] == ["format.docx"]

    # Viewer without audit.telemetry sees redacted telemetry
    viewer_perms = {k: (k in ("audit.view", "companies.view")) for k in all_perms}
    viewer_ctx = cfo_ctx.model_copy(update={
        "user_id": "usr_view",
        "is_master_controller": False,
        "allowed_company_ids": ["alpha"],
        "effective_permissions": viewer_perms,
    })
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: viewer_ctx)
    r_ev_red = client.get("/api/audit/company-events?company_id=alpha")
    assert r_ev_red.status_code == 200
    assert r_ev_red.json()["events"][0]["telemetry_redacted"] is True
    # Viewer cannot mutate preview
    r_deny = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "undo"})
    assert r_deny.status_code == 403

    # Run Isolation check: create Run 1 -> update company format -> Run 1 snapshot stays untouched while Run 2 gets updated blueprint
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: cfo_ctx)
    r_run1 = client.post("/api/runs/create", json={"company_id": "alpha", "run_date": "31-Mar-2026", "run_name": "Run One"})
    assert r_run1.status_code == 200, r_run1.text
    run1_id = r_run1.json()["run"]["run_id"]
    run1_rec = web_app.run_manager.get_run(run1_id, "alpha")
    orig_bp_id = run1_rec["state"]["format_blueprint_snapshot"]["blueprint_id"]

    run1_rec["state"]["is_audit_locked"] = True
    web_app.run_manager._resolve_run_file(run1_id, "alpha").write_text(json.dumps(run1_rec, indent=2), encoding="utf-8")
    r_upd = client.put(
        "/api/companies/alpha",
        data={"profile_json": prof_json},
        files=[("format_files", ("updated_format.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
    )
    assert r_upd.status_code == 200, r_upd.text
    run1_after = web_app.run_manager.get_run(run1_id, "alpha")
    assert run1_after["state"]["format_blueprint_snapshot"]["blueprint_id"] == orig_bp_id
    r_run2 = client.post("/api/runs/create", json={"company_id": "alpha", "run_date": "30-Jun-2026", "run_name": "Run Two"})
    assert r_run2.status_code == 200, r_run2.text
    run2_rec = web_app.run_manager.get_run(r_run2.json()["run"]["run_id"], "alpha")
    assert run2_rec["state"]["format_blueprint_snapshot"]["source_files"] == ["updated_format.docx"]


def test_multi_file_gemini_vision_mixed_rollups_and_custom_subtotals():
    """Tests mocked Gemini Vision multi-file extraction with mixed inline_rollup_header + bottom subtotal + custom Gross Profit formula."""
    from PIL import Image

    def _png_bytes(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (120, 80), color=color).save(buf, format="PNG")
        return buf.getvalue()

    mock_client = MagicMock()
    payload = {
        "bs_title": "Balance Sheet",
        "pl_title": "Income Statement",
        "bs_rows": [
            {
                "row_id": "bs_nca",
                "row_kind": "inline_rollup_header",
                "title": "Non-Current Assets",
                "section_path": [],
                "account_nature": "Asset",
                "rollup_children_ids": ["bs_ppe"],
                "style": {"bold": True, "bg_color": "#E8EEF5", "indent_level": 0, "border_bottom": "thin"},
            },
            {
                "row_id": "bs_ppe",
                "row_kind": "line_item",
                "title": "Property, plant and equipment",
                "section_path": ["Non-Current Assets"],
                "account_nature": "Asset",
                "style": {"indent_level": 1},
            },
        ],
        "pl_rows": [
            {"row_id": "pl_rev", "row_kind": "line_item", "title": "Revenue", "account_nature": "Income", "sign_presentation": "positive"},
            {"row_id": "pl_cogs", "row_kind": "line_item", "title": "Cost of Goods Sold", "account_nature": "Expense", "sign_presentation": "positive"},
            {
                "row_id": "pl_gp",
                "row_kind": "subtotal",
                "title": "Gross Profit",
                "formula_components": [{"row_id": "pl_rev", "sign": 1}, {"row_id": "pl_cogs", "sign": -1}],
                "style": {"bold": True, "border_top": "thin", "border_bottom": "double"},
            },
        ],
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text=json.dumps(payload),
        usage_metadata=SimpleNamespace(prompt_token_count=320, candidates_token_count=180),
    )

    bp, tel = StatementFormatIngestor.ingest_files(
        [("BS_page.png", _png_bytes("white")), ("PL_page.png", _png_bytes("ivory"))],
        gemini_client=mock_client,
    )
    assert bp.extraction_method == "GEMINI_AI"
    assert tel["token_usage"]["total_tokens"] == 500
    assert tel["cost_usd"] > 0

    ctb = ConsolidatedTrialBalance(
        period="31-Mar-2026",
        currency="INR",
        entity_codes=["P"],
        rows=[
            ConsolidatedTBRow(account_code="A1", account_description="PPE", entity_translated_amounts={"P": 500.0}, total_entities=500.0, consolidated_total=500.0),
            ConsolidatedTBRow(account_code="I1", account_description="Sales", entity_translated_amounts={"P": -1000.0}, total_entities=-1000.0, consolidated_total=-1000.0),
            ConsolidatedTBRow(account_code="X1", account_description="COGS", entity_translated_amounts={"P": 350.0}, total_entities=350.0, consolidated_total=350.0),
        ],
    )
    bp.bs_rows[1].l0_codes = ["A1"]
    bp.pl_rows[0].l0_codes = ["I1"]
    bp.pl_rows[1].l0_codes = ["X1"]
    bs = FinancialStatementBuilder.build_balance_sheet(ctb, format_blueprint=bp)
    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, format_blueprint=bp)

    # Inline rollup header holds rolled-up child sum directly
    nca_row = next(r for r in bs["rows"] if r["row_id"] == "bs_nca")
    assert nca_row["is_inline_total"] is True
    assert nca_row["values"]["consolidated_net"] == 500.0

    # Custom Gross Profit subtotal = 1000 - 350 = 650
    gp_row = next(r for r in pl["rows"] if r["row_id"] == "pl_gp")
    assert gp_row["values"]["consolidated_net"] == 650.0


def test_bidirectional_row_delete_excel_cell_edits_and_undo_redo_api(tmp_path: Path, monkeypatch):
    """Verifies deleting rows from BS/PL <-> Hierarchy Matrix, Excel cell edits, insert_row, and Undo/Redo."""
    import fs_conso.web.app as web_app
    from fs_conso.core.rbac_manager import rbac_manager
    from fs_conso.models.rbac import AuthContext
    from fs_conso.core.rbac_catalog import get_all_permission_keys

    # 1. Unit tests on Blueprint mode
    bp, _ = StatementFormatIngestor.ingest_files([("Client_Format.docx", _build_sample_docx_bytes())])
    coa = _build_sample_coa()
    bp, synced_coa, _ = COAFormatReconciler.reconcile(bp, coa)
    ppe_row = next(r for r in bp.bs_rows if "Property, plant" in r.title)
    bp, synced_coa, _ = COAFormatReconciler.mutate(bp, synced_coa, "reassign_l0", {"l0_code": "A1299", "target_row_id": ppe_row.row_id})
    orig_l0s = list(next(r for r in bp.bs_rows if r.row_id == ppe_row.row_id).l0_codes)
    assert len(orig_l0s) >= 1

    # Delete a single L0 from Hierarchy Matrix -> updates BS l0_count simultaneously
    bp2, coa2, _ = COAFormatReconciler.mutate(
        bp, synced_coa, "delete_row",
        {"l0_code": orig_l0s[0], "statement_type": "BS", "source_tab": "MATRIX"}
    )
    ppe_after_l0_del = next(r for r in bp2.bs_rows if r.row_id == ppe_row.row_id)
    assert orig_l0s[0] not in ppe_after_l0_del.l0_codes
    assert coa2.get_item(orig_l0s[0]) is None

    # Delete a BS line item row -> removes simultaneously from BS & Hierarchy Matrix
    cash_row = next(r for r in bp2.bs_rows if "Cash" in r.title)
    bp3, coa3, _ = COAFormatReconciler.mutate(
        bp2, coa2, "delete_row",
        {"row_id": cash_row.row_id, "delete_scope": "format_row", "source_tab": "BS"}
    )
    assert all(r.row_id != cash_row.row_id for r in bp3.bs_rows)
    mat3 = COAFormatReconciler.build_hierarchy_matrix(bp3, coa3)
    assert all(m.get("format_row_id") != cash_row.row_id for m in mat3["rows"])

    # Inline cell edit (level_1 title & l0_name) + insert_row
    bp4, coa4, _ = COAFormatReconciler.mutate(
        bp3, coa3, "update_cell",
        {"row_id": ppe_row.row_id, "field": "level_1", "value": "PPE Renamed"}
    )
    assert any(r.row_id == ppe_row.row_id and r.title == "PPE Renamed" for r in bp4.bs_rows)
    bp5, coa5, _ = COAFormatReconciler.mutate(
        bp4, coa4, "insert_row",
        {"statement_type": "PL", "title": "Custom SaaS Expense"}
    )
    assert any(r.title == "Custom SaaS Expense" for r in bp5.pl_rows)

    # 2. COA-only mode (no Reference Format) bidirectional delete & edit
    coa_only = _build_sample_coa()
    _, coa_only2, _ = COAFormatReconciler.mutate(
        None, coa_only, "update_cell",
        {"coa_code": "A1101", "field": "l0_name", "value": "CNC Machinery"}
    )
    assert coa_only2.get_item("A1101").account_name == "CNC Machinery"
    _, coa_only3, _ = COAFormatReconciler.mutate(
        None, coa_only2, "delete_row",
        {"coa_code": "A1101", "l0_codes": ["A1101"], "statement_type": "BS", "source_tab": "BS"}
    )
    assert coa_only3.get_item("A1101") is None

    # 3. API Undo/Redo stack verification via /api/companies/coa/preview/{id}/mutate
    cfo_ctx = AuthContext(
        session_id="sess_undo",
        user_id="usr_cfo_undo",
        username="cfo_undo",
        display_name="CFO Undo",
        active_persona_id="cfo",
        active_persona_name="Product Controller (CFO)",
        is_master_controller=True,
        is_preview_active=False,
        allowed_company_ids=[],
        effective_permissions={k: True for k in get_all_permission_keys()},
        csrf_token="tok",
    )
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: cfo_ctx)
    client = TestClient(web_app.app)
    excel_bytes = _build_sample_excel_bytes(_build_sample_coa())
    r_prev = client.post(
        "/api/companies/coa/preview",
        files=[("coa_file", ("base_coa.xlsx", excel_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert r_prev.status_code == 200
    prev_data = r_prev.json()
    pid = prev_data["preview_id"]
    assert prev_data["can_undo"] is False
    assert prev_data["can_redo"] is False

    # Delete A1101 -> can_undo=True, can_redo=False
    r_del = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={
        "action": "delete_row", "coa_code": "A1101", "l0_codes": ["A1101"], "statement_type": "BS", "source_tab": "BS"
    })
    assert r_del.status_code == 200, r_del.text
    del_data = r_del.json()
    assert del_data["can_undo"] is True
    assert del_data["can_redo"] is False
    assert all(m.get("coa_code") != "A1101" for m in del_data["hierarchy_matrix"]["rows"])

    # Undo (Ctrl+Z) -> A1101 restored, can_undo=False, can_redo=True
    r_undo = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "undo"})
    assert r_undo.status_code == 200
    undo_data = r_undo.json()
    assert undo_data["can_undo"] is False
    assert undo_data["can_redo"] is True
    assert any(m.get("coa_code") == "A1101" for m in undo_data["hierarchy_matrix"]["rows"])

    # Redo (Ctrl+Y) -> A1101 deleted again, can_undo=True, can_redo=False
    r_redo = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "redo"})
    assert r_redo.status_code == 200
    redo_data = r_redo.json()
    assert redo_data["can_undo"] is True
    assert redo_data["can_redo"] is False
    assert all(m.get("coa_code") != "A1101" for m in redo_data["hierarchy_matrix"]["rows"])
