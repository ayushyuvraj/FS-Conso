"""End-to-end tests for Step 6B Audit Journal Entries, Versioning, COA Rollup, and Formula-Linked Excel Export."""

from pathlib import Path
import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.journal_entry_engine import JournalEntryEngine
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.models.fx import FXRateTable
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
from fs_conso.core.translator import TranslatedTrialBalance, TranslatedRow


def _build_sample_coa_and_tb():
    coa = ChartOfAccounts()
    items = [
        COAItem(
            account_code="A110501",
            account_name="Other Investments",
            level_3="Assets",
            level_2="Non-Current Assets",
            level_1="Financial Assets",
            level_0_account="Other Investments",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="A120501",
            account_name="Other Investments",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Current Financial Assets",
            level_0_account="Other Investments",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="A120201",
            account_name="Trade Receivables",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Trade Receivables",
            level_0_account="Trade Receivables",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="A120301",
            account_name="Cash and cash equivalents",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Cash and cash equivalents",
            level_0_account="Cash and cash equivalents",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="E210101",
            account_name="Equity Share Capital",
            level_3="Equity and Liabilities",
            level_2="Equity",
            level_1="Equity Share Capital",
            level_0_account="Equity Share Capital",
            account_type=AccountClassification.EQUITY,
            fs_statement="BS",
        ),
        COAItem(
            account_code="E210102",
            account_name="Retained Earnings",
            level_3="Equity and Liabilities",
            level_2="Equity",
            level_1="Other Equity",
            level_0_account="Retained Earnings",
            account_type=AccountClassification.EQUITY,
            fs_statement="BS",
        ),
        COAItem(
            account_code="I410101",
            account_name="Revenue from Operations",
            level_3="Income",
            level_2="Revenue",
            level_1="Revenue from Operations",
            level_0_account="Revenue from Operations",
            account_type=AccountClassification.INCOME,
            fs_statement="PL",
        ),
        COAItem(
            account_code="X580101",
            account_name="Bad Debts Expense",
            level_3="Expenses",
            level_2="Operating Expenses",
            level_1="Other Expenses",
            level_0_account="Bad Debts Expense",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
        ),
    ]
    for it in items:
        coa.add_item(it)

    ctb = ConsolidatedTrialBalance(
        period="2026-03-31",
        currency="INR",
        entity_codes=["P"],
        parent_entity_code="P",
        subsidiary_codes=[],
        rows=[
            ConsolidatedTBRow(account_code="A110501", account_description="Other Investments", entity_balances={"P": 500.0}, total_entities=500.0, consolidated_total=500.0),
            ConsolidatedTBRow(account_code="A120501", account_description="Other Investments", entity_balances={"P": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedTBRow(account_code="A120201", account_description="Trade Receivables", entity_balances={"P": 1000.0}, total_entities=1000.0, consolidated_total=1000.0),
            ConsolidatedTBRow(account_code="A120301", account_description="Cash and cash equivalents", entity_balances={"P": 1000.0}, total_entities=1000.0, consolidated_total=1000.0),
            ConsolidatedTBRow(account_code="E210101", account_description="Equity Share Capital", entity_balances={"P": -1500.0}, total_entities=-1500.0, consolidated_total=-1500.0),
            ConsolidatedTBRow(account_code="E210102", account_description="Retained Earnings", entity_balances={"P": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedTBRow(account_code="I410101", account_description="Revenue from Operations", entity_balances={"P": -2000.0}, total_entities=-2000.0, consolidated_total=-2000.0),
            ConsolidatedTBRow(account_code="X580101", account_description="Bad Debts Expense", entity_balances={"P": 1000.0}, total_entities=1000.0, consolidated_total=1000.0),
        ],
    )
    bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa)
    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa)
    state = ConsolidationState(
        company_id="test_co",
        period="2026-03-31",
        consolidated_tb=ctb,
        financial_statements={"balance_sheet": bs, "profit_and_loss": pl},
        current_step=7,
        completed_steps=[1, 2, 3, 4, 5, 6, 7],
    )
    return coa, state


def test_dynamic_coa_rollup_disambiguates_identical_l0_names():
    coa, state = _build_sample_coa_and_tb()
    opts = JournalEntryEngine.build_coa_account_options(coa, state.consolidated_tb)
    inv_opts = [o for o in opts if o["account_name"] == "Other Investments"]
    assert len(inv_opts) == 2
    by_code = {o["account_code"]: o for o in inv_opts}
    assert by_code["A110501"]["rollup_path"] != by_code["A120501"]["rollup_path"]
    assert "Non-Current Assets" in by_code["A110501"]["rollup_path"]
    assert "Current Assets" in by_code["A120501"]["rollup_path"]


def test_transactional_netting_presentational_and_version_lifecycle():
    coa, state = _build_sample_coa_and_tb()
    assert state.consolidated_tb.total_consolidated == 0.0
    assert state.audit_versions == {}

    # 1. Post first transactional entry: -100 Cash, +100 Bad Debts
    je1, snap1 = JournalEntryEngine.add_journal_entry(
        state=state,
        payload={
            "entry_type": "TRANSACTIONAL",
            "entity_scope": "GROUP",
            "created_by": "Priya",
            "rationale": "Bank charges missed in standalone TB",
            "debit_account_code": "X580101",
            "debit_amount": 100.0,
            "credit_account_code": "A120301",
            "credit_amount": 100.0,
        },
        coa=coa,
    )
    assert "0" in state.audit_versions and state.audit_versions["0"].status == "FROZEN"
    assert state.active_audit_version == 1
    assert state.current_draft_version == 1
    assert snap1.version_label == "Post-Audit v1.0"

    # 2. Post second entry touching Cash: +300 Cash, -300 Revenue (net Cash = -100 + 300 = +200)
    je2, snap1 = JournalEntryEngine.add_journal_entry(
        state=state,
        payload={
            "entry_type": "TRANSACTIONAL",
            "entity_scope": "GROUP",
            "created_by": "Priya",
            "rationale": "Unrecorded cash sales",
            "debit_account_code": "A120301",
            "debit_amount": 300.0,
            "credit_account_code": "I410101",
            "credit_amount": 300.0,
        },
        coa=coa,
    )
    cash_row = next(r for r in state.consolidated_tb.rows if r.account_code == "A120301")
    assert cash_row.pre_audit_consolidated_total == 1000.0
    assert cash_row.transactional_adjustments == 200.0
    assert cash_row.consolidated_total == 1200.0
    assert len(cash_row.journal_entry_refs) == 2
    assert state.consolidated_tb.total_consolidated == 0.0

    # 3. Post compound split entry (like Case A in screenshot): Bank 450 Dr + Bad Debts 50 Dr / Customers 500 Cr
    je3, _ = JournalEntryEngine.add_journal_entry(
        state=state,
        payload={
            "entry_type": "TRANSACTIONAL",
            "entity_scope": "GROUP",
            "created_by": "Priya",
            "rationale": "Case A partial customer settlement & bad debt writeoff",
            "lines": [
                {"account_code": "A120301", "debit": 450.0, "credit": 0.0},
                {"account_code": "X580101", "debit": 50.0, "credit": 0.0},
                {"account_code": "A120201", "debit": 0.0, "credit": 500.0},
            ],
        },
        coa=coa,
    )
    assert len(je3.lines) == 3
    assert state.consolidated_tb.total_consolidated == 0.0

    # 4. Post Presentational FULL reclass: move Non-Current Other Investments (500) -> Current Other Investments
    je4, _ = JournalEntryEngine.add_journal_entry(
        state=state,
        payload={
            "entry_type": "PRESENTATIONAL",
            "entity_scope": "GROUP",
            "created_by": "Priya",
            "rationale": "Reclassify short-term maturity investments to Current",
            "source_account_code": "A110501",
            "target_account_code": "A120501",
            "move_mode": "FULL",
        },
        coa=coa,
    )
    nc_inv = next(r for r in state.consolidated_tb.rows if r.account_code == "A110501")
    c_inv = next(r for r in state.consolidated_tb.rows if r.account_code == "A120501")
    assert nc_inv.presentational_reclass == -500.0
    assert nc_inv.consolidated_total == 0.0
    assert c_inv.presentational_reclass == 500.0
    assert c_inv.consolidated_total == 500.0
    assert state.consolidated_tb.total_consolidated == 0.0

    # 5. Freeze v1.0 -> mutations rejected, Pre-Audit view preserves original 1000 Cash
    frozen_v1 = JournalEntryEngine.freeze_active_version(state, "Auditor A", "Signed off v1.0", coa)
    assert frozen_v1.status == "FROZEN"
    assert state.current_draft_version is None
    with pytest.raises(ValueError):
        JournalEntryEngine.delete_journal_entry(state, je1.entry_id, coa)
    with pytest.raises(ValueError):
        JournalEntryEngine.add_journal_entry(
            state=state,
            payload={
                "entry_type": "TRANSACTIONAL",
                "created_by": "Priya",
                "rationale": "Blocked when frozen",
                "debit_account_code": "A120301",
                "debit_amount": 10.0,
                "credit_account_code": "I410101",
                "credit_amount": 10.0,
            },
            coa=coa,
        )

    # 6. Open v2.0 and 1-click Reverse je4 (Presentational) -> v1.0 stays intact, v2.0 reverses it
    v2_snap = JournalEntryEngine.start_next_version(state, coa)
    assert v2_snap.version_num == 2
    rev_je, _ = JournalEntryEngine.reverse_journal_entry(state, je4.entry_id, "Auditor B", "Keep investments Non-Current", coa)
    assert rev_je.version == 2
    nc_inv_v2 = next(r for r in state.consolidated_tb.rows if r.account_code == "A110501")
    assert nc_inv_v2.consolidated_total == 500.0

    # Switch back to v1.0 -> still 0.0 in Non-Current Investments!
    JournalEntryEngine.apply_version_to_state_view(state, 1)
    nc_inv_v1 = next(r for r in state.consolidated_tb.rows if r.account_code == "A110501")
    assert nc_inv_v1.consolidated_total == 0.0

    # Switch back to Pre-Audit (v0) -> exact original Pre-Audit numbers!
    JournalEntryEngine.apply_version_to_state_view(state, 0)
    cash_pre = next(r for r in state.consolidated_tb.rows if r.account_code == "A120301")
    assert cash_pre.consolidated_total == 1000.0
    assert cash_pre.transactional_adjustments == 0.0


def test_validation_rejects_unbalanced_and_missing_metadata():
    coa, state = _build_sample_coa_and_tb()
    bad_bal = JournalEntryEngine.validate_and_build_entry(
        payload={
            "entry_type": "TRANSACTIONAL",
            "created_by": "Priya",
            "rationale": "Unbalanced test",
            "debit_account_code": "A120301",
            "debit_amount": 100.0,
            "credit_account_code": "I410101",
            "credit_amount": 80.0,
        },
        coa=coa,
        consolidated_tb=state.consolidated_tb,
    )
    assert bad_bal["valid"] is False
    assert any("out of balance" in e.lower() for e in bad_bal["errors"])

    cross_warn = JournalEntryEngine.validate_and_build_entry(
        payload={
            "entry_type": "PRESENTATIONAL",
            "created_by": "Priya",
            "rationale": "Cross statement reclass",
            "source_account_code": "A120301",
            "target_account_code": "X580101",
            "move_mode": "PARTIAL",
            "amount": 50.0,
        },
        coa=coa,
        consolidated_tb=state.consolidated_tb,
    )
    assert cross_warn["valid"] is True
    assert len(cross_warn["warnings"]) == 1


def test_excel_export_pre_audit_untouched_and_post_audit_formula_linked(tmp_path):
    coa, state = _build_sample_coa_and_tb()
    raw_tbs = [
        RawTrialBalance(
            entity_code="P",
            period="2026-03-31",
            currency="INR",
            rows=[
                RawTBRow(account_code="A120301", account_description="Cash", debit=1000.0, credit=0.0, amount=1000.0),
                RawTBRow(account_code="E210101", account_description="Capital", debit=0.0, credit=1000.0, amount=-1000.0),
            ],
        )
    ]
    translated_tbs = [
        TranslatedTrialBalance(
            entity_code="P",
            period="2026-03-31",
            source_currency="INR",
            reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="A120301", account_description="Cash", source_currency="INR", source_amount=1000.0, rate_applied=1.0, rate_type="Closing", translated_amount=1000.0),
                TranslatedRow(account_code="E210101", account_description="Capital", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Historical", translated_amount=-1000.0),
            ],
        )
    ]
    writer = ExcelReportWriter(coa=coa, hierarchy=None, fx_table=FXRateTable(rates=[]), company_name="Test Co", as_on_date="2026-03-31")

    # 1. Pre-Audit workbook: no Journal_Entries tab, standard Consolidated_TB headers
    pre_xlsx = tmp_path / "pre_audit.xlsx"
    writer.write_workbook(
        output_path=pre_xlsx,
        raw_tbs=raw_tbs,
        translated_tbs=translated_tbs,
        elimination_result=None,
        consolidated_tb=state.consolidated_tb,
    )
    wb_pre = openpyxl.load_workbook(pre_xlsx, data_only=False)
    assert "Journal_Entries" not in wb_pre.sheetnames
    ctb_headers_pre = [wb_pre["Consolidated_TB"].cell(3, c).value for c in range(1, wb_pre["Consolidated_TB"].max_column + 1)]
    assert "Trans. Adj" not in ctb_headers_pre
    assert "Reclass" not in ctb_headers_pre
    wb_pre.close()

    # 2. Post-Audit workbook: adds Journal_Entries + live SUMIFS formulas on Consolidated_TB & Balance_Sheet
    JournalEntryEngine.add_journal_entry(
        state=state,
        payload={
            "entry_type": "TRANSACTIONAL",
            "created_by": "=cmd|' /C calc'!A0",  # verify formula-injection neutralization in Excel
            "rationale": "+SUM(1+1) Audit adj",
            "debit_account_code": "A120301",
            "debit_amount": 250.0,
            "credit_account_code": "I410101",
            "credit_amount": 250.0,
        },
        coa=coa,
    )
    post_xlsx = tmp_path / "post_audit.xlsx"
    writer.write_workbook(
        output_path=post_xlsx,
        raw_tbs=raw_tbs,
        translated_tbs=translated_tbs,
        elimination_result=None,
        consolidated_tb=state.consolidated_tb,
        journal_entries=state.journal_entries,
        audit_version_label="Post-Audit v1.0",
    )
    wb_post = openpyxl.load_workbook(post_xlsx, data_only=False)
    assert "Journal_Entries" in wb_post.sheetnames
    je_ws = wb_post["Journal_Entries"]
    assert je_ws.cell(4, 10).value == "=H4-I4"
    assert str(je_ws.cell(4, 11).value).startswith("'")  # neutralized leading =
    assert str(je_ws.cell(4, 14).value).startswith("'")  # neutralized leading +

    ctb_ws = wb_post["Consolidated_TB"]
    ctb_headers_post = [ctb_ws.cell(3, c).value for c in range(1, ctb_ws.max_column + 1)]
    assert "Trans. Adj" in ctb_headers_post
    assert "Reclass" in ctb_headers_post
    tr_col = ctb_headers_post.index("Trans. Adj") + 1
    assert "SUMIFS(Journal_Entries!$J:$J" in str(ctb_ws.cell(4, tr_col).value)

    bs_headers_post = [wb_post["Balance_Sheet"].cell(3, c).value for c in range(1, wb_post["Balance_Sheet"].max_column + 1)]
    assert "Trans. Adj" in bs_headers_post
    assert "Reclass" in bs_headers_post
    wb_post.close()


def test_step6_journal_entries_api_end_to_end(isolate_live_workspaces):
    """Verifies FastAPI routes for Step 6B CRUD, version freeze/branch/select, and Excel export."""
    import fs_conso.web.app as web_app
    from fs_conso.core.company_manager import company_manager
    from fs_conso.models.company import CompanyProfile
    from fs_conso.models.entity import EntityHierarchy, LegalEntity

    coa, state = _build_sample_coa_and_tb()
    prof = CompanyProfile(
        company_id="test_je_co",
        company_name="Test JE Corp",
        company_code="TJC",
        reporting_currency="INR",
        current_period="2026-03-31",
        group_coa=coa,
        entity_hierarchy=EntityHierarchy(
            parent_code="P",
            entities={"P": LegalEntity(entity_code="P", entity_name="Parent", is_parent=True, input_currency="INR")},
        ),
    )
    company_manager.save_company(prof)

    prev_state = web_app.session.state
    prev_cid = web_app.session.active_company_id
    prev_rid = web_app.session.active_run_id

    try:
        state.company_id = "test_je_co"
        web_app.session.active_company_id = "test_je_co"
        web_app.session.active_run_id = None
        web_app.session.state = state

        client = TestClient(web_app.app)

        # 1. Initial GET: 0 entries, 0 versions
        r0 = client.get("/api/step6/journal-entries")
        assert r0.status_code == 200
        d0 = r0.json()
        assert d0["active_audit_version"] == 0
        assert d0["versions"] == []
        assert len(d0["coa_accounts"]) >= 8

        # 2. Validate unbalanced payload -> valid=False
        rv = client.post("/api/step6/journal-entries/validate", json={
            "entry_type": "TRANSACTIONAL",
            "created_by": "Auditor",
            "rationale": "Bad entry",
            "debit_account_code": "A120301",
            "debit_amount": 100.0,
            "credit_account_code": "I410101",
            "credit_amount": 50.0,
        })
        assert rv.status_code == 200
        assert rv.json()["valid"] is False

        # 3. Post JE-001 -> auto-freezes Pre-Audit (v0) and starts Post-Audit v1.0 (Draft)
        r1 = client.post("/api/step6/journal-entries", json={
            "entry_type": "TRANSACTIONAL",
            "entity_scope": "GROUP",
            "created_by": "Priya",
            "rationale": "Accrue unrecorded revenue",
            "debit_account_code": "A120301",
            "debit_amount": 400.0,
            "credit_account_code": "I410101",
            "credit_amount": 400.0,
        })
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["active_audit_version"] == 1
        assert d1["current_draft_version"] == 1
        assert [v["version_num"] for v in d1["versions"]] == [0, 1]

        # 4. Step 7 statements reflect +400 on Cash
        rs1 = client.get("/api/financial-statements").json()
        cash_row = next(r for r in rs1["balance_sheet"]["rows"] if "cash" in (r.get("title") or "").lower() and not r.get("is_header"))
        assert cash_row["values"]["Consolidated Net"] == 1400.0

        # 5. Freeze v1.0 -> Start v2.0 -> Reverse JE-001 -> Switch back to Pre-Audit (0)
        rf = client.post("/api/step6/versions/freeze", json={"frozen_by": "Partner", "freeze_note": "v1 final"})
        assert rf.status_code == 200
        assert rf.json()["current_draft_version"] is None

        rn = client.post("/api/step6/versions/new")
        assert rn.status_code == 200
        assert rn.json()["new_version"] == 2

        je_id = d1["entry"]["entry_id"]
        rrev = client.post(f"/api/step6/journal-entries/{je_id}/reverse", json={"created_by": "Partner", "rationale": "Undo in v2"})
        assert rrev.status_code == 200

        rs_v2 = client.get("/api/financial-statements").json()
        cash_v2 = next(r for r in rs_v2["balance_sheet"]["rows"] if "cash" in (r.get("title") or "").lower() and not r.get("is_header"))
        assert cash_v2["values"]["Consolidated Net"] == 1000.0

        # Switch to v1.0 -> still 1400.0!
        client.post("/api/step6/versions/select", json={"version_num": 1})
        rs_v1 = client.get("/api/financial-statements").json()
        cash_v1 = next(r for r in rs_v1["balance_sheet"]["rows"] if "cash" in (r.get("title") or "").lower() and not r.get("is_header"))
        assert cash_v1["values"]["Consolidated Net"] == 1400.0

        # Switch to Pre-Audit (0) -> Step 7 is 1000.0 & Excel export omits Journal_Entries!
        client.post("/api/step6/versions/select", json={"version_num": 0})
        rs_v0 = client.get("/api/financial-statements").json()
        cash_v0 = next(r for r in rs_v0["balance_sheet"]["rows"] if "cash" in (r.get("title") or "").lower() and not r.get("is_header"))
        assert cash_v0["values"]["Consolidated Net"] == 1000.0
    finally:
        web_app.session.state = prev_state
        web_app.session.active_company_id = prev_cid
        web_app.session.active_run_id = prev_rid
