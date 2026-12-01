"""Tests for Step 1 Ingestion Hardening & Incremental TB Intercompany Columns."""

import io
import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.file_classifier import FileClassifier
from fs_conso.core.file_parser import FlexibleTBParser
from fs_conso.core.validator import TBValidator
from fs_conso.models.company import CompanyProfile
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance
from fs_conso.web.app import app, company_manager, session


@pytest.fixture
def ic_test_company():
    h = EntityHierarchy(parent_code="P_CO", reporting_currency="INR")
    h.add_entity(LegalEntity(
        entity_code="P_CO",
        entity_name="Parent Corp",
        input_currency="INR",
        holding_percentage=1.0,
        is_parent=True,
        consolidation_method="Parent",
    ))
    h.add_entity(LegalEntity(
        entity_code="SUB_1",
        entity_name="Subsidiary One",
        input_currency="USD",
        parent_entity_code="P_CO",
        holding_percentage=1.0,
        is_parent=False,
        consolidation_method="Full Consolidation",
    ))
    fx = FXRateTable()
    fx.add_rate(FXRateEntry(
        from_currency="USD", to_currency="INR", as_on_date="31-Mar-2024",
        closing_rate=80.0, average_rate=80.0, historical_rate=80.0
    ))
    prof = CompanyProfile(
        company_id="test_ic_step1",
        company_code="P_CO",
        company_name="Test IC Group",
        reporting_currency="INR",
        current_period="31-Mar-2024",
        entity_hierarchy=h,
        fx_tables_by_date={"31-Mar-2024": fx},
    )
    company_manager.save_company(prof)
    yield prof
    company_manager.delete_company("test_ic_step1")


def _make_xlsx_bytes(sheets: dict[str, list[list]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_cr_credit_column_does_not_trigger_crores():
    """Verify 'Cr' / 'Cr.' column headers stay UNITS (1.0), while explicit Crores triggers 1e7."""
    sample_credit_hdr = [
        ["Account Code", "Description", "Dr", "Cr"],
        ["1001", "Cash", "5000", "0"],
        ["2001", "Capital", "0", "5000"],
    ]
    denom, mult, _ = FileClassifier._detect_denomination(sample_credit_hdr, "TB", "Parent_TB.xlsx")
    assert denom == "UNITS"
    assert mult == 1.0

    sample_crores = [
        ["Trial Balance (₹ Cr)"],
        ["Account Code", "Description", "Debit", "Credit"],
        ["1001", "Cash", "1.5", "0"],
    ]
    denom_c, mult_c, _ = FileClassifier._detect_denomination(sample_crores, "TB", "Parent_TB.xlsx")
    assert denom_c == "CRORES"
    assert mult_c == 10000000.0


def test_blank_cells_preserved_vs_explicit_zeros():
    """Completely blank amount rows remain None (is_blank=True); '-'/'0' become 0.0; one-sided 2-col fills other side 0.0."""
    df_two_col = pd.DataFrame({
        "Account Code": ["1001", "1002", "1003"],
        "Description": ["Cash", "Capital", "Missing Balance"],
        "Debit": ["1000", "-", None],
        "Credit": [None, "1000", ""],
    })
    tb = FlexibleTBParser.parse_dataframe(df_two_col, "P_CO", "31-Mar-2024", "INR")
    assert tb.rows[0].debit == 1000.0 and tb.rows[0].credit == 0.0
    assert tb.rows[0].is_blank is False
    assert tb.rows[1].debit == 0.0 and tb.rows[1].credit == 1000.0
    assert tb.rows[1].is_blank is False
    assert tb.rows[2].is_blank is True

    val = TBValidator.validate(tb)
    assert val.is_valid is False
    assert any(e.error_code == "MISSING_DATA_BLANK" and e.account_code == "1003" for e in val.errors)


def test_repeated_gl_code_with_distinct_ic_counterparty_passes():
    """Allows repeated GL codes when (account_code, ic_flag, ic_counterparty) differs."""
    df = pd.DataFrame({
        "Account Code": ["120300", "120300", "120300", "310100"],
        "Description": ["Receivable External", "Receivable Sub 1", "Receivable Sub 2", "Equity"],
        "Debit": [500, 300, 200, 0],
        "Credit": [0, 0, 0, 1000],
        "IC Flag": ["N", "Y", "Y", "N"],
        "Counterparty": ["", "SUB_1", "SUB_2", ""],
    })
    tb = FlexibleTBParser.parse_dataframe(df, "P_CO", "31-Mar-2024", "INR")
    assert tb.ic_columns_present is True
    assert tb.rows[0].ic_flag == "N"
    assert tb.rows[1].ic_flag == "Y" and tb.rows[1].ic_counterparty == "SUB_1"
    assert tb.rows[2].ic_flag == "Y" and tb.rows[2].ic_counterparty == "SUB_2"

    val = TBValidator.validate(tb)
    assert val.is_valid is True


def test_confirm_ingestion_blocks_unbalanced_tb_and_allows_missing_ic_cols(ic_test_company):
    """confirm-ingestion blocks unbalanced TB immediately; balanced TB without IC cols succeeds with ic_columns_present=False."""
    client = TestClient(app)
    client.post("/api/companies/switch", json={"company_id": "test_ic_step1"})

    # 1. Unbalanced Parent TB -> must reject with HTTP 400 before locking Step 1
    unbal_bytes = _make_xlsx_bytes({
        "P_CO": [
            ["Account Code", "Description", "Debit", "Credit"],
            ["1001", "Cash", 1000, 0],
            ["3001", "Capital", 0, 900],
        ],
        "SUB_1": [
            ["Account Code", "Description", "Debit", "Credit"],
            ["1001", "Cash", 100, 0],
            ["3001", "Capital", 0, 100],
        ],
    })
    up_res = client.post(
        "/api/upload-batch",
        files=[("files", ("unbal.xlsx", unbal_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        data={"period": "31-Mar-2024", "use_deterministic": "true", "use_ai": "false"},
    )
    assert up_res.status_code == 200
    conf_bad = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "unbal.xlsx", "sheet_name": "P_CO"},
            {"entity_code": "SUB_1", "filename": "unbal.xlsx", "sheet_name": "SUB_1"},
        ]
    })
    assert conf_bad.status_code == 400
    assert "not tallied" in conf_bad.json()["detail"].lower()
    assert 1 not in session.state.completed_steps

    # 2. Balanced TBs WITHOUT IC columns -> succeeds non-blockingly and marks ic_columns_present=False
    bal_bytes = _make_xlsx_bytes({
        "P_CO": [
            ["Account Code", "Description", "Debit", "Credit"],
            ["1001", "Cash", 1000, 0],
            ["3001", "Capital", 0, 1000],
        ],
        "SUB_1": [
            ["Account Code", "Description", "Debit", "Credit"],
            ["1001", "Cash", 100, 0],
            ["3001", "Capital", 0, 100],
        ],
    })
    client.post(
        "/api/upload-batch",
        files=[("files", ("bal.xlsx", bal_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        data={"period": "31-Mar-2024", "use_deterministic": "true", "use_ai": "false"},
    )
    conf_ok = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "bal.xlsx", "sheet_name": "P_CO"},
            {"entity_code": "SUB_1", "filename": "bal.xlsx", "sheet_name": "SUB_1"},
        ]
    })
    assert conf_ok.status_code == 200, conf_ok.json()
    assert 1 in conf_ok.json()["completed_steps"]
    assert all(tb.ic_columns_present is False for tb in session.state.raw_tbs)
    assert all(r.ic_flag == "N" for tb in session.state.raw_tbs for r in tb.rows)


def test_batch_upload_magic_byte_rejection(ic_test_company):
    """Batch upload rejects spoofed .xlsx without ZIP/PK header."""
    client = TestClient(app)
    client.post("/api/companies/switch", json={"company_id": "test_ic_step1"})
    res = client.post(
        "/api/upload-batch",
        files=[("files", ("fake.xlsx", b"NOT_A_REAL_EXCEL", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        data={"period": "31-Mar-2024"},
    )
    assert res.status_code == 400
    assert "signature mismatch" in res.json()["detail"].lower()
