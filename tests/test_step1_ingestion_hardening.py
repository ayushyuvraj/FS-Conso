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
    prev_company_id = session.active_company_id
    company_manager.save_company(prof)
    yield prof
    company_manager.delete_company("test_ic_step1")
    if prev_company_id and company_manager.get_company(prev_company_id):
        session.initialize_company(prev_company_id, load_samples=False)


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


def test_generic_local_gl_code_inr_cr_and_tb_check_deterministic():
    """Verifies Local GL Code beats Account Nature, '(INR Cr)' does not match Credit, and 'TB CHECK' is skipped."""
    wb_bytes = _make_xlsx_bytes({
        "P_CO_TB": [
            ["Local GL Code", "Local GL Description", "Account Nature", "Current / Non-current", "31-Mar-2025 (INR Cr)", "31-Mar-2026 (INR Cr)"],
            ["GL1001", "Cash in hand", "Asset", "Current", 10.5, 12.0],
            ["GL1002", "Bank balance", "Asset", "Current", 14.5, 13.0],
            ["GL3001", "Share Capital", "Equity", "Non-current", -25.0, -25.0],
            ["TB CHECK", "Sum of signed balances", None, None, 0.0, 0.0],
        ]
    })
    h = EntityHierarchy(parent_code="P_CO", reporting_currency="INR")
    h.add_entity(LegalEntity(entity_code="P_CO", entity_name="Parent Corp", input_currency="INR", holding_percentage=1.0, is_parent=True))

    cf = FileClassifier.classify_batch(
        files=[("MultiYear_TB.xlsx", wb_bytes)],
        expected_period="2025-03-31",
        known_entities=h,
        use_deterministic=True,
        use_ai=False,
        reporting_currency="INR",
    )[0]
    assert cf.detected_columns.get("account_code") == "Local GL Code"
    assert cf.detected_columns.get("amount") == "31-Mar-2025 (INR Cr)"
    assert cf.detected_columns.get("credit") == "31-Mar-2025 (INR Cr)"
    assert cf.denomination == "CRORES"
    assert cf.scale_multiplier == 10000000.0
    assert cf.dry_run_status == "PASS"
    assert cf.dry_run_summary.get("row_count") == 3


def test_foreign_currency_sheet_avoids_wide_matrix_and_translated_inr_crores():
    """Verifies non-INR (USD) multi-column sheet selects USD mn (MILLIONS), skips translated INR Cr, and skips wide-matrix unpivoting."""
    wb_bytes = _make_xlsx_bytes({
        "SUB_1_TB": [
            ["Local GL Code", "Local GL Description", "Account Nature", "Current / Non-current", "31-Mar-2025 (USD mn)", "Rate 2025", "Translated INR Cr 2025", "31-Mar-2026 (USD mn)", "Rate 2026", "Translated INR Cr 2026"],
            ["US1001", "Cash in hand", "Asset", "Current", 2.5, 85.0, 21.25, 3.0, 86.0, 25.8],
            ["US1002", "Receivables", "Asset", "Current", 1.5, 85.0, 12.75, 2.0, 86.0, 17.2],
            ["US3001", "Share Capital", "Equity", "Non-current", -4.0, 85.0, -34.0, -5.0, 86.0, -43.0],
            ["TB CHECK", "Local currency", None, None, 0.0, None, 0.0, 0.0, None, 0.0],
        ]
    })
    h = EntityHierarchy(parent_code="P_CO", reporting_currency="INR")
    h.add_entity(LegalEntity(entity_code="P_CO", entity_name="Parent Corp", input_currency="INR", holding_percentage=1.0, is_parent=True))
    h.add_entity(LegalEntity(entity_code="SUB_1", entity_name="Foreign Sub", input_currency="USD", holding_percentage=1.0, is_parent=False))

    cf = FileClassifier.classify_batch(
        files=[("MultiYear_TB.xlsx", wb_bytes)],
        expected_period="2025-03-31",
        known_entities=h,
        use_deterministic=True,
        use_ai=False,
        reporting_currency="INR",
    )[0]
    assert cf.entity_code == "SUB_1"
    assert cf.detected_columns.get("account_code") == "Local GL Code"
    assert cf.detected_columns.get("amount") == "31-Mar-2025 (USD mn)"
    assert cf.denomination == "MILLIONS"
    assert cf.scale_multiplier == 1000000.0
    assert cf.dry_run_status == "PASS"
    assert cf.dry_run_summary.get("row_count") == 3

    # Explicit parse with column_overrides (both debit and credit pointing to USD mn) must NOT trigger wide-matrix unpivoting
    tb = FlexibleTBParser.parse_file(
        file_path_or_bytes=wb_bytes,
        filename="MultiYear_TB.xlsx",
        entity_code="SUB_1",
        period="2025-03-31",
        currency="USD",
        sheet_name="SUB_1_TB",
        column_overrides={
            "account_code": "Local GL Code",
            "debit": "31-Mar-2025 (USD mn)",
            "credit": "31-Mar-2025 (USD mn)",
        },
        scale_multiplier=1000000.0,
    )
    assert len(tb.rows) == 3
    assert tb.total_debit == 4000000.0
    assert tb.total_credit == 4000000.0


def test_always_validate_and_independent_ai_modes_with_self_correction(monkeypatch):
    """Verifies Mode 2 (Det+AI always validates), Mode 3 (AI-only), and 1-pass dry-run self-correction."""
    from fs_conso.config import config

    wb_bytes = _make_xlsx_bytes({
        "SUB_1_TB": [
            ["Local GL Code", "Local GL Description", "Account Nature", "31-Mar-2025 (USD mn)", "Translated INR Cr 2025", "31-Mar-2026 (USD mn)"],
            ["US1001", "Cash", "Asset", 2.0, 17.0, 2.5],
            ["US1002", "Bank", "Asset", 1.0, 8.5, 1.5],
            ["US3001", "Equity", "Equity", -3.0, -25.5, -4.0],
            ["CUSTOM FOOTER", "Reconcile", None, 0.0, 0.0, 0.0],
        ]
    })
    h = EntityHierarchy(parent_code="P_CO", reporting_currency="INR")
    h.add_entity(LegalEntity(entity_code="P_CO", entity_name="Parent Corp", input_currency="INR", holding_percentage=1.0, is_parent=True))
    h.add_entity(LegalEntity(entity_code="SUB_1", entity_name="Foreign Sub", input_currency="USD", holding_percentage=1.0, is_parent=False))

    monkeypatch.setattr(type(config), "validate_api_key_strict", lambda self: True)
    calls = []

    def fake_gemini(cls, preview, roster, expected_period, threshold=0.85, reporting_currency="INR", mode_label="INDEPENDENT_AI", deterministic_proposal=None, self_correction_feedback=None):
        calls.append({"mode": mode_label, "det": deterministic_proposal, "fb": self_correction_feedback})
        from fs_conso.core.file_classifier import ClassifiedFile
        # Simulate pass 1 picking Account Nature on SELF_CORRECTION test, then pass 2 recovering
        if mode_label == "INDEPENDENT_AI":
            return ClassifiedFile(
                filename=preview["filename"],
                sheet_name=preview["sheet_name"],
                file_type="CURRENT_TB",
                entity_code="SUB_1",
                entity_name="Foreign Sub",
                currency="USD",
                confidence=0.95,
                detected_columns={
                    "account_code": "Account Nature",  # intentionally wrong to trigger self-correction!
                    "account_description": "Local GL Description",
                    "amount": "31-Mar-2025 (USD mn)",
                    "hallucinated_col": "Does Not Exist",
                },
                denomination="MILLIONS",
                scale_multiplier=1000000.0,
                is_wide_matrix=False,
                summary_row_labels=["CUSTOM FOOTER"],
            )
        return ClassifiedFile(
            filename=preview["filename"],
            sheet_name=preview["sheet_name"],
            file_type="CURRENT_TB",
            entity_code="SUB_1",
            entity_name="Foreign Sub",
            currency="USD",
            confidence=0.98,
            detected_columns={
                "account_code": "Local GL Code",
                "account_description": "Local GL Description",
                "amount": "31-Mar-2025 (USD mn)",
            },
            denomination="MILLIONS",
            scale_multiplier=1000000.0,
            is_wide_matrix=False,
            summary_row_labels=["CUSTOM FOOTER"],
        )

    monkeypatch.setattr(FileClassifier, "_classify_with_gemini", classmethod(fake_gemini))

    # Mode 2: Check deterministic=ON + AI agents=ON -> AI MUST always validate even though entity matched deterministically
    res_m2 = FileClassifier.classify_batch(
        files=[("Sub.xlsx", wb_bytes)],
        expected_period="2025-03-31",
        known_entities=h,
        use_deterministic=True,
        use_ai=True,
        reporting_currency="INR",
    )
    assert len(calls) == 1
    assert calls[0]["mode"] == "VALIDATE_DETERMINISTIC"
    assert calls[0]["det"] is not None
    assert res_m2[0].classification_method == "DETERMINISTIC+AI_VALIDATED"
    assert res_m2[0].dry_run_status == "PASS"
    assert res_m2[0].dry_run_summary.get("row_count") == 3

    # Mode 3: Check deterministic=OFF + AI agents=ON -> AI runs independently + self-corrects when dry-run fails
    calls.clear()
    res_m3 = FileClassifier.classify_batch(
        files=[("Sub.xlsx", wb_bytes)],
        expected_period="2025-03-31",
        known_entities=h,
        use_deterministic=False,
        use_ai=True,
        reporting_currency="INR",
    )
    assert [c["mode"] for c in calls] == ["INDEPENDENT_AI", "SELF_CORRECTION_RETRY"]
    assert calls[1]["fb"] is not None
    assert res_m3[0].classification_method == "GEMINI_AI"
    assert res_m3[0].detected_columns.get("account_code") == "Local GL Code"
    assert "hallucinated_col" not in res_m3[0].detected_columns
    assert res_m3[0].dry_run_status == "PASS"
    assert res_m3[0].dry_run_summary.get("row_count") == 3


def test_foreign_currency_gate_and_re_inspect_endpoint(ic_test_company):
    """Verifies /api/pipeline/re-inspect-mapping and Foreign-Currency Denomination/Column Gate in confirm-ingestion."""
    client = TestClient(app)
    client.post("/api/companies/switch", json={"company_id": "test_ic_step1"})

    wb_bytes = _make_xlsx_bytes({
        "P_CO": [
            ["Local GL Code", "Local GL Description", "31-Mar-2024 (INR Cr)"],
            ["1001", "Cash", 1.0],
            ["3001", "Equity", -1.0],
        ],
        "SUB_1": [
            ["Local GL Code", "Local GL Description", "31-Mar-2024 (USD mn)", "Translated INR Cr 2024"],
            ["2001", "USD Cash", 2.0, 16.0],
            ["4001", "USD Equity", -2.0, -16.0],
        ],
    })
    up = client.post(
        "/api/upload-batch",
        files=[("files", ("multi.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        data={"period": "31-Mar-2024", "use_deterministic": "true", "use_ai": "false"},
    )
    assert up.status_code == 200
    state = up.json()["approval_state"]
    assert state["parent"]["scale_multiplier"] == 10000000.0
    assert state["subsidiaries"][0]["scale_multiplier"] == 1000000.0

    # 1. Re-inspect endpoint flags Translated INR Cr column mapped to USD subsidiary
    reinspect = client.post("/api/pipeline/re-inspect-mapping", json={
        "entity_code": "SUB_1",
        "filename": "multi.xlsx",
        "sheet_name": "SUB_1",
        "columns": {
            "account_code": "Local GL Code",
            "debit": "Translated INR Cr 2024",
            "credit": "Translated INR Cr 2024",
        },
        "scale_multiplier": 10000000.0,
    })
    assert reinspect.status_code == 200
    assert reinspect.json()["currency_denom_warning"] is not None

    # 2. confirm-ingestion blocks mapping Translated INR Cr onto USD subsidiary
    bad_col_res = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "multi.xlsx", "sheet_name": "P_CO", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (INR Cr)", "credit": "31-Mar-2024 (INR Cr)"}, "scale_multiplier": 10000000.0},
            {"entity_code": "SUB_1", "filename": "multi.xlsx", "sheet_name": "SUB_1", "columns": {"account_code": "Local GL Code", "debit": "Translated INR Cr 2024", "credit": "Translated INR Cr 2024"}, "scale_multiplier": 1000000.0},
        ]
    })
    assert bad_col_res.status_code == 400
    assert "currency mismatch" in bad_col_res.json()["detail"].lower()

    # 3. confirm-ingestion blocks Crores scale on USD subsidiary unless override is set
    bad_scale_res = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "multi.xlsx", "sheet_name": "P_CO", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (INR Cr)", "credit": "31-Mar-2024 (INR Cr)"}, "scale_multiplier": 10000000.0},
            {"entity_code": "SUB_1", "filename": "multi.xlsx", "sheet_name": "SUB_1", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (USD mn)", "credit": "31-Mar-2024 (USD mn)"}, "scale_multiplier": 10000000.0},
        ]
    })
    assert bad_scale_res.status_code == 400
    assert "denomination mismatch" in bad_scale_res.json()["detail"].lower()

    # 4. Valid USD mn + Millions succeeds cleanly
    ok_res = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "multi.xlsx", "sheet_name": "P_CO", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (INR Cr)", "credit": "31-Mar-2024 (INR Cr)"}, "scale_multiplier": 10000000.0},
            {"entity_code": "SUB_1", "filename": "multi.xlsx", "sheet_name": "SUB_1", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (USD mn)", "credit": "31-Mar-2024 (USD mn)"}, "scale_multiplier": 1000000.0},
        ]
    })
    assert ok_res.status_code == 200, ok_res.json()
    assert 1 in ok_res.json()["completed_steps"]


def test_multi_period_pair_labeled_and_pivoted_fx_parsing():
    """Verifies parse_fx_rates handles pair-labeled multi-period sheets and pivoted FX matrices."""
    # 1. Pair-labeled multi-period sheet (blank col 0 header, Historical/acquisition, Average, Closing + caption footer)
    fx_multi_bytes = _make_xlsx_bytes({
        "FX Rates": [
            [None, "Historical / acquisition", "Average", "Closing"],
            ["FY 2024-25 USD/INR", 82.0, 83.2, 85.6],
            ["FY 2025-26 USD/INR", 83.5, 85.4, 87.2],
            [None, "Share capital equity", "Income and expense", "Assets and liabilities"],
        ]
    })
    fx_2025 = FlexibleTBParser.parse_fx_rates(fx_multi_bytes, "rates.xlsx", sheet_name="FX Rates", reporting_currency="INR", as_on_date="2025-03-31")
    r_25 = fx_2025.get_rate("USD", "INR")
    assert r_25 is not None
    assert r_25.historical_rate == 82.0
    assert r_25.average_rate == 83.2
    assert r_25.closing_rate == 85.6

    fx_2026 = FlexibleTBParser.parse_fx_rates(fx_multi_bytes, "rates.xlsx", sheet_name="FX Rates", reporting_currency="INR", as_on_date="2026-03-31")
    r_26 = fx_2026.get_rate("USD", "INR")
    assert r_26 is not None
    assert r_26.historical_rate == 83.5
    assert r_26.average_rate == 85.4
    assert r_26.closing_rate == 87.2

    # 2. Pivoted matrix (rate types down rows, currency pairs across columns)
    fx_pivoted_bytes = _make_xlsx_bytes({
        "Pivoted_FX": [
            ["Rate Type", "USD/INR (2025)", "USD/INR (2026)", "EUR/INR (2026)"],
            ["Closing", 85.6, 87.2, 95.1],
            ["Average", 83.2, 85.4, 93.4],
            ["Historical", 82.0, 83.5, 91.0],
        ]
    })
    fx_piv = FlexibleTBParser.parse_fx_rates(fx_pivoted_bytes, "piv.xlsx", sheet_name="Pivoted_FX", reporting_currency="INR", as_on_date="2026-03-31")
    u_26 = fx_piv.get_rate("USD", "INR")
    e_26 = fx_piv.get_rate("EUR", "INR")
    assert u_26 is not None and u_26.closing_rate == 87.2 and u_26.average_rate == 85.4 and u_26.historical_rate == 83.5
    assert e_26 is not None and e_26.closing_rate == 95.1 and e_26.average_rate == 93.4 and e_26.historical_rate == 91.0


def test_foreign_subsidiary_fx_matrix_and_manual_rate_persistence(ic_test_company):
    """Verifies build_perimeter_approval_state exposes foreign_subsidiaries and confirm-ingestion persists inline manual_rates."""
    client = TestClient(app)
    client.post("/api/companies/switch", json={"company_id": "test_ic_step1"})

    wb_bytes = _make_xlsx_bytes({
        "P_CO": [
            ["Local GL Code", "Local GL Description", "31-Mar-2024 (INR Cr)"],
            ["1001", "Cash", 1.0],
            ["3001", "Equity", -1.0],
        ],
        "SUB_1": [
            ["Local GL Code", "Local GL Description", "31-Mar-2024 (USD mn)"],
            ["2001", "USD Cash", 2.0],
            ["4001", "USD Equity", -2.0],
        ],
        "FX Rates": [
            [None, "Historical / acquisition", "Average", "Closing"],
            ["FY 2023-24 USD/INR", 80.5, 82.1, 83.4],
            ["FY 2024-25 USD/INR", 82.0, 83.2, 85.6],
        ],
    })
    up = client.post(
        "/api/upload-batch",
        files=[("files", ("multi_fx.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        data={"period": "31-Mar-2024", "use_deterministic": "true", "use_ai": "false"},
    )
    assert up.status_code == 200
    fx_state = up.json()["approval_state"]["fx_rates"]
    f_subs = fx_state["foreign_subsidiaries"]
    assert len(f_subs) == 1
    assert f_subs[0]["entity_code"] == "SUB_1"
    assert f_subs[0]["base_currency"] == "INR"
    assert f_subs[0]["subsidiary_currency"] == "USD"
    assert f_subs[0]["closing_rate"] == 83.4
    assert f_subs[0]["average_rate"] == 82.1
    assert f_subs[0]["historical_rate"] == 80.5

    # Override Closing Rate inline via manual_rates on confirm-ingestion
    conf = client.post("/api/pipeline/confirm-ingestion", json={
        "entities": [
            {"entity_code": "P_CO", "filename": "multi_fx.xlsx", "sheet_name": "P_CO", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (INR Cr)", "credit": "31-Mar-2024 (INR Cr)"}, "scale_multiplier": 10000000.0},
            {"entity_code": "SUB_1", "filename": "multi_fx.xlsx", "sheet_name": "SUB_1", "columns": {"account_code": "Local GL Code", "debit": "31-Mar-2024 (USD mn)", "credit": "31-Mar-2024 (USD mn)"}, "scale_multiplier": 1000000.0},
        ],
        "fx_rates": {
            "filename": "multi_fx.xlsx",
            "sheet_name": "FX Rates",
            "manual_rates": [
                {"from_currency": "USD", "to_currency": "INR", "closing_rate": 84.0, "average_rate": 82.5, "historical_rate": 80.5}
            ]
        }
    })
    assert conf.status_code == 200, conf.json()
    saved_fx = company_manager.get_company("test_ic_step1").get_fx_table_for_period("31-Mar-2024").get_rate("USD", "INR")
    assert saved_fx.closing_rate == 84.0
    assert saved_fx.average_rate == 82.5
    assert saved_fx.historical_rate == 80.5
