"""Tests for Sidebar Nav State, User-Defined Immutable Run Names, and Company Logo System."""

from __future__ import annotations

import base64
import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.logo_manager import (
    MAX_LOGO_BYTES,
    decode_logo_data_url,
    normalize_domain,
    process_logo_bytes,
    search_online_logos,
    validate_safe_external_url,
)
from fs_conso.core.run_manager import RunManager
from fs_conso.excel.ic_exception_report import ICExceptionReportWriter
from fs_conso.excel.multi_period_writer import MultiPeriodExcelWriter
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance


def _make_png_bytes(width: int = 80, height: int = 40, color: tuple = (0, 51, 141, 255)) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 64, height: int = 64) -> bytes:
    img = Image.new("RGB", (width, height), (13, 148, 136))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def isolated_env(monkeypatch):
    tmp_dir = Path(tempfile.mkdtemp(prefix="test_logo_run_"))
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


def test_sidebar_consolidation_not_hardcoded_active():
    html = (Path(__file__).resolve().parents[1] / "fs_conso" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
    idx_pipe = html.index('id="nav-item-pipeline"')
    end_pipe = html.index("</button>", idx_pipe)
    snippet = html[idx_pipe:end_pipe]
    assert "sidebar-nav-item active" not in snippet
    assert "text-kpmg-blue" not in snippet
    assert "text-slate-400" in snippet
    assert "text-slate-800" in snippet


def test_audit_header_hides_period_currency_denomination():
    js = (Path(__file__).resolve().parents[1] / "fs_conso" / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    idx = js.index("function renderHeaderStatus()")
    snippet = js[idx : idx + 1200]
    assert "activeNavSection === 'AUDIT'" in snippet
    assert "wrapPeriodCurr" in snippet
    # Ensure wrapPeriodCurr hides on AUDIT just like hideHeaderCenter
    wrap_idx = snippet.index("if (wrapPeriodCurr)")
    wrap_block = snippet[wrap_idx : wrap_idx + 350]
    assert "activeNavSection === 'AUDIT'" in wrap_block


def test_ui_rearrangement_table_header_and_modal_slot_contracts():
    root = Path(__file__).resolve().parents[1]
    html = (root / "fs_conso" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (root / "fs_conso" / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")

    # 1. Consolidation top-center header lockup: borderless logo + hairline divider + stacked text
    hdr_idx = html.index('id="header-center-title-container"')
    hdr_end = html.index('<!-- Right Actions:', hdr_idx)
    hdr_block = html[hdr_idx:hdr_end]
    assert 'id="header-active-company-logo"' in hdr_block
    assert 'id="header-active-company-divider"' in hdr_block
    assert 'id="header-center-text-stack"' in hdr_block
    assert "border-slate-200/80 p-0.5" not in hdr_block

    # 2. Modal logo slot: no big gray wrapper box, compact 64x64 slot + 3 ghost buttons below
    modal_idx = html.index("<!-- Company Website Domain & Compact Logo Slot -->")
    modal_end = html.index("<!-- Section 2: Dynamic Subsidiary Details -->", modal_idx)
    modal_block = html[modal_idx:modal_end]
    assert 'id="profile-logo-slot"' in modal_block
    assert "bg-slate-50/70 p-3 space-y-2.5" not in modal_block
    assert modal_block.index('id="profile-logo-slot"') < modal_block.index('id="btn-search-logo-online"')

    # 3. Company Profile table: headerless symbol column -> Company Name -> Code, colspan=11
    tbl_idx = js.index("function renderCompanyTableBody()")
    tbl_end = js.index("function goToCompanyPage(", tbl_idx)
    tbl_block = js[tbl_idx:tbl_end]
    assert 'aria-label="Company Symbol"></th>' in tbl_block
    assert tbl_block.index('<th class="px-3 py-2.5">Company Name</th>') < tbl_block.index('<th class="px-3 py-2.5">Code</th>')
    assert 'colspan="11"' in tbl_block


def test_run_name_validation_uniqueness_and_immutability(isolated_env):
    cm, rm, web_app, client, _ = isolated_env
    cm.create_company("alpha", "Alpha Corp", reporting_currency="USD", company_code="ALPHA")
    cm.create_company("beta", "Beta Corp", reporting_currency="INR", company_code="BETA")

    # Valid run name with spaces collapsed
    r1 = rm.create_run("alpha", "2025-03-31", run_name="  FY25   Q4 (Group) - Close & Audit/1.0  ")
    assert r1["run_name"] == "FY25 Q4 (Group) - Close & Audit/1.0"
    assert r1["run_id"] == "alpha_run_1_20250331"

    # Case-insensitive duplicate rejected within same company
    with pytest.raises(ValueError, match="already exists"):
        rm.create_run("alpha", "2025-03-31", run_name="fy25 q4 (group) - close & audit/1.0")

    # Same name IS allowed for a different company
    r_beta = rm.create_run("beta", "2025-03-31", run_name="FY25 Q4 (Group) - Close & Audit/1.0")
    assert r_beta["run_id"] == "beta_run_1_20250331"

    # Reject invalid names
    invalid_names = [
        "",
        "  ",
        "ab",
        "A" * 81,
        "=SUM(A1)",
        "+cmd",
        "@evil",
        "-leading-dash",
        "Run<script>",
        "Run:Invalid",
        'Run"Quote',
        "Run|Pipe",
        "Run?Query",
        "Run\nNewline",
    ]
    for bad in invalid_names:
        with pytest.raises(ValueError):
            rm.create_run("alpha", "2025-03-31", run_name=bad)

    # API rejects missing or invalid run_name
    res_missing = client.post("/api/runs/create", json={"company_id": "alpha", "run_date": "2025-03-31"})
    assert res_missing.status_code == 422

    res_bad = client.post("/api/runs/create", json={"company_id": "alpha", "run_date": "2025-03-31", "run_name": "=1+1"})
    assert res_bad.status_code == 400

    res_ok = client.post("/api/runs/create", json={"company_id": "alpha", "run_date": "2025-03-31", "run_name": "FY25 Final Close"})
    assert res_ok.status_code == 200
    assert res_ok.json()["run"]["run_name"] == "FY25 Final Close"

    # Status exposes both active_run_name and active_run_id
    st = client.get("/api/status").json()
    assert st["active_run_name"] == "FY25 Final Close"
    assert st["active_run_id"].startswith("alpha_run_2_")


def test_logo_security_and_ssrf_guards():
    # SVG/HTML rejected
    with pytest.raises(ValueError, match="Unsupported image format"):
        process_logo_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    with pytest.raises(ValueError):
        process_logo_bytes(b"<!DOCTYPE html><html></html>")

    # Oversized rejected
    with pytest.raises(ValueError, match="2 MB"):
        process_logo_bytes(b"x" * (MAX_LOGO_BYTES + 1))

    # JPEG converted cleanly to canonical PNG
    jpg = _make_jpeg_bytes(800, 400)
    png_out, w, h = process_logo_bytes(jpg)
    assert png_out.startswith(b"\x89PNG\r\n\x1a\n")
    assert max(w, h) <= 512

    # SSRF / domain sanitization
    assert normalize_domain("https://www.Acme.com/about") == "acme.com"
    for unsafe_dom in ("localhost", "127.0.0.1", "myhost.local", "10.0.0.1", "http://169.254.169.254"):
        with pytest.raises(ValueError):
            normalize_domain(unsafe_dom)

    assert validate_safe_external_url("http://acme.com/logo.png") is False
    assert validate_safe_external_url("https://localhost/logo.png") is False
    assert validate_safe_external_url("https://127.0.0.1/logo.png") is False
    assert validate_safe_external_url("https://169.254.169.254/latest") is False


def test_company_logo_crud_online_search_and_persistence(isolated_env):
    cm, _, _, client, _ = isolated_env
    coa_bytes = COAParser.generate_template_bytes()
    png_bytes = _make_png_bytes(120, 60)

    # 1. Create company with manual uploaded logo
    profile_payload = {
        "company_name": "Acme Holdings Ltd",
        "company_code": "ACME",
        "reporting_currency": "USD",
        "number_of_subsidiaries": 0,
        "subsidiaries": [],
        "website_domain": "acme.com",
        "auto_fetch_logo": False,
    }
    res_create = client.post(
        "/api/companies/create",
        data={"profile_json": json.dumps(profile_payload)},
        files=[
            ("coa_file", ("coa.xlsx", coa_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("logo_file", ("acme_logo.png", png_bytes, "image/png")),
        ],
    )
    assert res_create.status_code == 200, res_create.text
    comp = res_create.json()["company"]
    assert comp["has_logo"] is True
    assert comp["logo_source"] == "upload"
    assert comp["website_domain"] == "acme.com"

    # 2. Stream logo endpoint works
    res_img = client.get("/api/companies/acme/logo")
    assert res_img.status_code == 200
    assert res_img.headers["content-type"] == "image/png"
    assert res_img.content.startswith(b"\x89PNG")

    # 3. Updating profile details preserves existing logo
    edit_payload = {
        "company_name": "Acme Global Holdings Ltd",
        "company_code": "ACME",
        "reporting_currency": "USD",
        "number_of_subsidiaries": 0,
        "subsidiaries": [],
        "website_domain": "acme.com",
        "auto_fetch_logo": False,
        "remove_logo": False,
    }
    res_edit = client.put(
        "/api/companies/acme",
        data={"profile_json": json.dumps(edit_payload)},
    )
    assert res_edit.status_code == 200
    assert res_edit.json()["company"]["has_logo"] is True
    assert res_edit.json()["company"]["company_name"] == "Acme Global Holdings Ltd"

    # 4. Online logo search returns multi-candidate disambiguation list (mocked network)
    sample_a = _make_png_bytes(64, 64, (0, 51, 141, 255))
    sample_b = _make_png_bytes(64, 64, (13, 148, 136, 255))

    class FakeResp:
        def __init__(self, status_code=200, json_data=None, content=b"", headers=None):
            self.status_code = status_code
            self._json = json_data
            self.content = content
            self.headers = headers or {"Content-Type": "image/png"}

        def json(self):
            return self._json

        def iter_content(self, chunk_size=32768):
            yield self.content

    def fake_get(url, **kwargs):
        if "autocomplete.clearbit.com" in url:
            return FakeResp(200, json_data=[
                {"name": "Tata Motors", "domain": "tatamotors.com", "logo": "https://logo.clearbit.com/tatamotors.com"},
                {"name": "Tata Steel", "domain": "tatasteel.com", "logo": "https://logo.clearbit.com/tatasteel.com"},
            ])
        if "tatamotors.com" in url:
            return FakeResp(200, content=sample_a)
        if "tatasteel.com" in url:
            return FakeResp(200, content=sample_b)
        return FakeResp(404)

    with patch("fs_conso.core.logo_manager.validate_safe_external_url", return_value=True), \
         patch("fs_conso.core.logo_manager.requests.get", side_effect=fake_get):
        res_search = client.post("/api/companies/logo-search", json={"company_name": "Tata"})
        assert res_search.status_code == 200
        cands = res_search.json()["candidates"]
        assert len(cands) == 2
        assert cands[0]["name"] == "Tata Motors"
        assert cands[1]["name"] == "Tata Steel"
        assert cands[0]["preview_data_url"].startswith("data:image/png;base64,")

        # Apply candidate via update_company
        edit_with_cand = dict(edit_payload, logo_data_url=cands[1]["preview_data_url"])
        res_swap = client.put("/api/companies/acme", data={"profile_json": json.dumps(edit_with_cand)})
        assert res_swap.status_code == 200
        assert res_swap.json()["company"]["logo_source"] == "online"

    # 5. Delete logo removes logo.png cleanly
    res_del = client.delete("/api/companies/acme/logo")
    assert res_del.status_code == 200
    assert res_del.json()["company"]["has_logo"] is False
    assert client.get("/api/companies/acme/logo").status_code == 404


def test_excel_deliverables_embed_logo_without_breaking_formulas(isolated_env):
    cm, _, _, _, tmp_dir = isolated_env
    cm.create_company("apex", "Apex Group Ltd", reporting_currency="INR", company_code="APEX")
    cm.save_company_logo("apex", _make_png_bytes(100, 50), source="upload")
    logo_path = cm.get_logo_path("apex")
    assert logo_path is not None

    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="120400", account_name="Cash", level_0_account="Cash and cash equivalents", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="310000", account_name="Equity", level_0_account="Equity share capital", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    hierarchy = EntityHierarchy(parent_code="APEX", reporting_currency="INR")
    hierarchy.add_entity(LegalEntity(entity_code="APEX", entity_name="Apex Group Ltd", input_currency="INR", holding_percentage=1.0, consolidation_method="Parent"))
    fx_table = FXRateTable()

    raw_tbs = [
        RawTrialBalance(
            entity_code="APEX",
            period="2025-03-31",
            currency="INR",
            rows=[
                RawTBRow(account_code="120400", account_description="Cash", debit=100.0, credit=0.0, amount=100.0),
                RawTBRow(account_code="310000", account_description="Equity", debit=0.0, credit=100.0, amount=-100.0),
            ],
        )
    ]
    conso_tb = ConsolidatedTrialBalance(
        period="2025-03-31",
        currency="INR",
        entity_codes=["APEX"],
        rows=[
            ConsolidatedRow(account_code="120400", account_description="Cash", entity_balances={"APEX": 100.0}, total_entities=100.0, consolidated_total=100.0),
            ConsolidatedRow(account_code="310000", account_description="Equity", entity_balances={"APEX": -100.0}, total_entities=-100.0, consolidated_total=-100.0),
        ],
        total_consolidated=0.0,
    )

    # 1. Consolidated Financial Statements workbook
    out_xlsx = tmp_dir / "Consolidated_With_Logo.xlsx"
    writer = ExcelReportWriter(coa, hierarchy, fx_table, company_name="Apex Group Ltd", logo_path=logo_path)
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=raw_tbs,
        translated_tbs=[],
        elimination_result=EliminationResult(pairs=[], vouchers=[], matched_count=0, tolerance_warning_count=0, exception_count=0, unresolved_hitl_count=0),
        consolidated_tb=conso_tb,
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    for sheet_name in ("Entity_Structure", "Consolidated_TB", "Balance_Sheet", "Profit_and_Loss", "Cash_Flow_Statement", "Audit_and_Traceability"):
        ws = wb[sheet_name]
        assert len(ws._images) == 1, f"Expected embedded logo on {sheet_name}"
        assert "Apex Group Ltd" in str(ws["A1"].value)
    # Formula integrity preserved on Balance_Sheet
    bs = wb["Balance_Sheet"]
    assert any(isinstance(bs.cell(r, c).value, str) and bs.cell(r, c).value.startswith("=") for r in range(4, bs.max_row + 1) for c in range(3, bs.max_column + 1))
    wb.close()

    # 2. Multi-Period workbook
    mp_xlsx = tmp_dir / "Multi_Period_With_Logo.xlsx"
    mp_writer = MultiPeriodExcelWriter(company_name="Apex Group Ltd", logo_path=logo_path)
    mp_writer.write_workbook(
        mp_xlsx,
        {
            "comparison": {"title": "FY24 vs FY25", "company_name": "Apex Group Ltd", "reporting_currency": "INR", "sort_order": "DESC", "periods": []},
            "denomination_label": "Units",
            "effective_entity_scope": "CONSOLIDATED_NET",
            "balance_sheet": {"columns": [], "variance_columns": [], "rows": []},
            "profit_and_loss": {"columns": [], "variance_columns": [], "rows": []},
        },
    )
    wb_mp = openpyxl.load_workbook(mp_xlsx, data_only=False)
    assert len(wb_mp["Comparative_Balance_Sheet"]._images) == 1
    assert len(wb_mp["Comparative_Profit_and_Loss"]._images) == 1
    assert len(wb_mp["Sources_&_Reconciliation"]._images) == 1
    wb_mp.close()

    # 3. IC Exception Report
    ic_bytes = ICExceptionReportWriter.build_bytes(
        elimination_result=None,
        hierarchy=hierarchy,
        company_name="Apex Group Ltd",
        period="2025-03-31",
        logo_path=logo_path,
    )
    wb_ic = openpyxl.load_workbook(io.BytesIO(ic_bytes), data_only=False)
    assert len(wb_ic["IC_Exception_Report"]._images) == 1
    wb_ic.close()
