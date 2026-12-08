"""Tests for Official Audit Lock Seal, Persistent Run Comments, Period-over-Period Cash Flow & Excel Export."""

import io
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.cash_flow_engine import (
    compute_cash_flow_statement,
    evaluate_cross_period_formula,
)
from fs_conso.core.cash_flow_template_manager import (
    CashFlowTemplateManager,
    strip_cash_flow_for_template,
)
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.disclosure_manager import DisclosureManager
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.run_manager import RunManager
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.cash_flow import (
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
)
from fs_conso.models.coa import AccountClassification, ChartOfAccounts
from fs_conso.models.company import CompanyProfile
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.fx import FXRateTable


def _make_conso_tb(
    period: str,
    cash: float,
    receivables: float,
    payables: float,
    pat_rev: float,
    dep: float,
) -> ConsolidatedTrialBalance:
    return ConsolidatedTrialBalance(
        period=period,
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(
                account_code="A1204",
                account_description="Cash and cash equivalents",
                classification=AccountClassification.ASSET,
                entity_translated_amounts={"P1": cash},
                total_entities=cash,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=cash,
            ),
            ConsolidatedRow(
                account_code="A1203",
                account_description="Trade receivables",
                classification=AccountClassification.ASSET,
                entity_translated_amounts={"P1": receivables},
                total_entities=receivables,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=receivables,
            ),
            ConsolidatedRow(
                account_code="L3203",
                account_description="Trade payables",
                classification=AccountClassification.LIABILITY,
                entity_translated_amounts={"P1": payables},
                total_entities=payables,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=payables,
            ),
            ConsolidatedRow(
                account_code="4001",
                account_description="Revenue from operations",
                classification=AccountClassification.INCOME,
                entity_translated_amounts={"P1": pat_rev},
                total_entities=pat_rev,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=pat_rev,
            ),
            ConsolidatedRow(
                account_code="5701",
                account_description="Depreciation and amortization expense",
                classification=AccountClassification.EXPENSE,
                entity_translated_amounts={"P1": dep},
                total_entities=dep,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=dep,
            ),
        ],
        net_consolidated_total=0.0,
    )


def test_cross_period_formula_security_and_arithmetic():
    cur_bs = {"rows": [{"tag": "TRADE_REC", "title": "Trade receivables", "values": {"consolidated_net": 150.0}}, {"tag": "CASH", "title": "Cash", "values": {"consolidated_net": 500.0}}]}
    cur_pl = {"rows": [{"tag": "PAT", "title": "Profit for the Period", "values": {"consolidated_net": 300.0}}]}
    prev_bs = {"rows": [{"tag": "TRADE_REC", "title": "Trade receivables", "values": {"consolidated_net": 100.0}}, {"tag": "CASH", "title": "Cash", "values": {"consolidated_net": 250.0}}]}
    prev_pl = {"rows": [{"tag": "PAT", "title": "Profit for the Period", "values": {"consolidated_net": 200.0}}]}

    # Arithmetic (+, -, *, /, parentheses)
    val, err = evaluate_cross_period_formula(
        "=(PREV[BS:TRADE_REC] - CUR[BS:TRADE_REC]) + (CUR[PL:PAT] * 0.5)",
        cur_bs, cur_pl, prev_bs, prev_pl,
    )
    assert err is None
    assert val == 100.0  # (100 - 150) + (300 * 0.5) = -50 + 150 = 100

    # Security against code injection
    bad_val, bad_err = evaluate_cross_period_formula("__import__('os').system('echo pwn')", cur_bs, cur_pl, prev_bs, prev_pl)
    assert bad_val is None
    assert bad_err is not None

    # Missing prior baseline returns helpful error
    no_prev, no_prev_err = evaluate_cross_period_formula("=PREV[BS:TRADE_REC]", cur_bs, cur_pl, None, None)
    assert no_prev is None
    assert "Prior Baseline" in no_prev_err


def test_audit_lock_comments_revision_and_period_cash_flow_e2e(tmp_path: Path):
    import fs_conso.web.app as web_app

    cm = CompanyManager(workspaces_dir=tmp_path)
    cm.save_company(CompanyProfile(company_id="pcomp", company_code="PCO", company_name="Period Corp"))
    rm = RunManager(company_mgr=cm)
    dm = DisclosureManager(company_mgr=cm)
    tm = CashFlowTemplateManager(company_mgr=cm)

    orig_state = web_app.session.state
    orig_run_id = web_app.session.active_run_id
    orig_comp_id = web_app.session.active_company_id
    orig_cm = web_app.company_manager
    orig_rm = web_app.run_manager
    orig_dm = web_app.disclosure_manager
    orig_tm = web_app.cash_flow_template_manager

    try:
        web_app.company_manager = cm
        web_app.run_manager = rm
        web_app.disclosure_manager = dm
        web_app.cash_flow_template_manager = tm
        web_app.session.active_company_id = "pcomp"

        client = TestClient(web_app.app)

        # --- RUN 1: Draft/Incomplete cannot be Audit-Locked ---
        r1 = rm.create_run("pcomp", "2025-03-31", denomination="lakh", run_name="FY25 Draft Run")
        r1_id = r1["run_id"]
        bad_lock = client.post(f"/api/runs/{r1_id}/audit-lock", json={"auditor_name": "CA Sharma", "comment": "Try early"})
        assert bad_lock.status_code == 400

        # Complete Run 1 (Prior FY25 in Lakhs: Cash=100, Receivables=80, Payables=-50, PAT_Rev=-400, Dep=20)
        st1 = ConsolidationState(
            company_id="pcomp",
            company_name="Period Corp",
            period="2025-03-31",
            denomination="lakh",
            denomination_factor=100000.0,
            consolidated_tb=_make_conso_tb("2025-03-31", cash=100.0, receivables=80.0, payables=-50.0, pat_rev=-400.0, dep=20.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            cash_flow_statement=CashFlowStatementState(
                items=[
                    CashFlowLineItem(id="fy25_open", section="CFO", order=0, title="Net Cash Seed", source_type="MANUAL", manual_amount=0.001, resolved_amount=100.0),
                ],
                opening_cash=CashFlowOpeningConfig(source_type="MANUAL", manual_amount=0.0),
                closing_cash=100.0,
                initialized=True,
            ).model_dump(mode="json"),
        )
        rm.save_run_state("pcomp", r1_id, st1)

        # Apply Official Audit Lock Seal onto FY25 run
        res_lock = client.post(
            f"/api/runs/{r1_id}/audit-lock",
            json={"auditor_name": "CA Priya Menon", "comment": "FY25 statutory audit signed off cleanly."},
        )
        assert res_lock.status_code == 200
        lock_j = res_lock.json()
        assert lock_j["is_audit_locked"] is True
        assert lock_j["is_finalized"] is True
        assert lock_j["audit_locked_by"] == "CA Priya Menon"

        # Append Review Comments AFTER Audit Lock -> allowed without modifying numbers!
        res_cmt = client.post(
            f"/api/runs/{r1_id}/comments",
            json={"author": "Group CFO", "message": "Use this run as FY25 base for FY26 cash flow.", "context": "AUDIT"},
        )
        assert res_cmt.status_code == 200
        assert res_cmt.json()["comment_count"] == 2  # seal comment + CFO note

        # Mutations to an Audit-Locked run MUST return 403
        web_app.session.active_run_id = r1_id
        web_app.session.state = ConsolidationState(**rm.get_run(r1_id, "pcomp")["state"])
        res_mut = client.put("/api/step7/cash-flow", json={"items": [], "opening_cash": {}})
        assert res_mut.status_code == 403

        # Branching a revision from Audit-Locked run produces unlocked v2 while original stays sealed!
        res_rev = client.post("/api/pipeline/unlock")
        assert res_rev.status_code == 200
        rev_id = res_rev.json()["run_id"]
        assert rm.get_run(r1_id, "pcomp")["is_audit_locked"] is True
        assert rm.get_run(rev_id, "pcomp")["is_audit_locked"] is False

        # Baseline runs list prioritizes Audit-Locked FY25 run
        res_base = client.get("/api/companies/pcomp/baseline-runs")
        assert res_base.status_code == 200
        assert any(b["run_id"] == r1_id and b["is_audit_locked"] is True for b in res_base.json()["runs"])

        # --- RUN 2: Current FY26 (in Crores! Cash=250, Receivables=140, Payables=-90, PAT_Rev=-500, Dep=30) ---
        r2 = rm.create_run("pcomp", "2026-03-31", denomination="crore", run_name="FY26 Crores Run")
        r2_id = r2["run_id"]
        st2 = ConsolidationState(
            company_id="pcomp",
            company_name="Period Corp",
            period="2026-03-31",
            denomination="crore",
            denomination_factor=10000000.0,
            consolidated_tb=_make_conso_tb("2026-03-31", cash=250.0, receivables=140.0, payables=-90.0, pat_rev=-500.0, dep=30.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
        )
        rm.save_run_state("pcomp", r2_id, st2)
        web_app.session.active_run_id = r2_id
        web_app.session.state = st2

        # Save Cash Flow using 1-click period deltas, custom cross-period formula, and Prior Closing Cash!
        res_cf = client.put(
            "/api/step7/cash-flow",
            json={
                "prior_run_id": r1_id,
                "items": [
                    {
                        "id": "cf_dep",
                        "section": "CFO",
                        "order": 0,
                        "title": "Depreciation Add-back",
                        "source_type": "PL",
                        "statement_tag": "DEP_EXP",
                        "period_comparison": "CURRENT",
                    },
                    {
                        "id": "cf_ar",
                        "section": "CFO",
                        "order": 1,
                        "title": "Movement in Trade Receivables (Prior - Cur)",
                        "source_type": "BS",
                        "statement_tag": "RECEIVABLES",
                        "period_comparison": "PRIOR_MINUS_CURRENT",
                    },
                    {
                        "id": "cf_ap",
                        "section": "CFO",
                        "order": 2,
                        "title": "Working Capital Custom XYZ",
                        "source_type": "PERIOD_FORMULA",
                        "period_formula": "=(CUR[BS:PAYABLES] - PREV[BS:PAYABLES]) * 0.5",
                    },
                ],
                "opening_cash": {"source_type": "PRIOR_CLOSING_CASH"},
            },
        )
        assert res_cf.status_code == 200
        cf_j = res_cf.json()
        assert cf_j["auto_saved_company_template"] is True
        cf = cf_j["cash_flow"]
        assert cf["prior_run_id"] == r1_id
        assert cf["prior_run_locked"] is True
        assert cf["has_period_comparison"] is True

        # Verify exact base-unit arithmetic regardless of Lakhs (FY25) vs Crores (FY26) presentation!
        it_dep, it_ar, it_xyz = cf["items"]
        assert it_dep["resolved_amount"] == 30.0
        assert it_ar["prior_amount"] == 80.0
        assert it_ar["current_amount"] == 140.0
        assert it_ar["resolved_amount"] == -60.0  # 80 - 140
        assert it_xyz["resolved_amount"] == 20.0   # (90 - 50) * 0.5 = 20
        assert cf["section_totals"]["CFO"] == -10.0  # 30 - 60 + 20
        assert cf["opening_cash"]["resolved_amount"] == 100.0  # FY25 closing cash!
        assert cf["closing_cash"] == 90.0  # -10 + 100

        # Evaluate-period-formula endpoint returns display value scaled to Crores
        res_eval = client.post(
            "/api/step7/cash-flow/evaluate-period-formula",
            json={"prior_run_id": r1_id, "formula": "=CUR[BS:RECEIVABLES] - PREV[BS:RECEIVABLES]"},
        )
        assert res_eval.status_code == 200
        assert res_eval.json()["base_value"] == 60.0

        # --- RUN 3: Fresh run auto-hydrates period rules AND auto-selects latest Audit-Locked run ---
        tpl = tm.get_template("pcomp")
        assert tpl is not None
        assert tpl.items[1].period_comparison == "PRIOR_MINUS_CURRENT"
        assert tpl.items[2].period_formula == "=(CUR[BS:PAYABLES] - PREV[BS:PAYABLES]) * 0.5"
        assert tpl.items[1].prior_amount is None

        r3 = rm.create_run("pcomp", "2027-03-31", denomination="units", run_name="FY27 Units Run")
        r3_id = r3["run_id"]
        st3 = ConsolidationState(
            company_id="pcomp",
            company_name="Period Corp",
            period="2027-03-31",
            consolidated_tb=_make_conso_tb("2027-03-31", cash=310.0, receivables=200.0, payables=-110.0, pat_rev=-600.0, dep=45.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
        )
        rm.save_run_state("pcomp", r3_id, st3)
        web_app.session.active_run_id = r3_id
        web_app.session.state = st3

        res_r3 = client.get("/api/step7/cash-flow")
        assert res_r3.status_code == 200
        r3_cf = res_r3.json()["cash_flow"]
        assert res_r3.json()["auto_hydrated_now"] is True
        assert r3_cf["prior_run_id"] == r1_id  # Auto-picked Audit-Locked FY25 run!
        assert r3_cf["items"][1]["resolved_amount"] == -120.0  # FY25 80 - FY27 200 = -120

        # --- Excel Export writes 7 transparent Prior / Current / Movement columns ---
        out_xlsx = tmp_path / "period_cash_flow.xlsx"
        writer = ExcelReportWriter(
            coa=ChartOfAccounts(),
            hierarchy=EntityHierarchy(parent_code="P1"),
            fx_table=FXRateTable(),
        )
        writer.write_workbook(
            output_path=out_xlsx,
            raw_tbs=[],
            translated_tbs=[],
            elimination_result=EliminationResult(pairs=[]),
            consolidated_tb=st2.consolidated_tb,
            cash_flow_statement=cf,
        )
        wb = openpyxl.load_workbook(out_xlsx, data_only=False)
        ws = wb["Cash_Flow_Statement"]
        assert str(ws["E3"].value).startswith("Prior Period")
        assert str(ws["F3"].value).startswith("Current Period")
        assert str(ws["G3"].value).startswith("Cash Movement")
        # AR row (row 6: 4=hdr, 5=dep, 6=ar) uses =E6-F6 Excel formula!
        assert ws["G6"].value == "=E6-F6"
        wb.close()
    finally:
        web_app.session.state = orig_state
        web_app.session.active_run_id = orig_run_id
        web_app.session.active_company_id = orig_comp_id
        web_app.company_manager = orig_cm
        web_app.run_manager = orig_rm
        web_app.disclosure_manager = orig_dm
        web_app.cash_flow_template_manager = orig_tm


def test_opening_cash_parent_child_hierarchy_and_excel(tmp_path: Path):
    """Opening Cash & Cash Equivalents supports 2-layer Parent/Child components, template reuse, and Excel formulas."""
    tb = _make_conso_tb("2026-03-31", cash=350.0, receivables=100.0, payables=-50.0, pat_rev=-400.0, dep=40.0)
    from fs_conso.core.statement_builder import FinancialStatementBuilder

    bs_data = FinancialStatementBuilder.build_balance_sheet(tb)
    pl_data = FinancialStatementBuilder.build_profit_and_loss(tb)

    cf_state = CashFlowStatementState(
        items=[
            CashFlowLineItem(id="cfo_dep", section="CFO", order=0, title="Depreciation", source_type="PL", statement_tag="DEP_EXP"),
            CashFlowLineItem(id="op_p1", section="OPENING", order=1, title="Cash & Bank Balances (Opening)", source_type="MANUAL"),
            CashFlowLineItem(id="op_c1", section="OPENING", parent_id="op_p1", order=2, title="Cash on Hand", source_type="MANUAL", manual_amount=100.0),
            CashFlowLineItem(id="op_c2", section="OPENING", parent_id="op_p1", order=3, title="Bank Current Account", source_type="MANUAL", manual_amount=210.0),
        ],
        opening_cash=CashFlowOpeningConfig(source_type="MANUAL", manual_amount=999.0),  # Ignored when OPENING lines exist
        initialized=True,
    )

    computed = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=bs_data,
        pl_data=pl_data,
        workbooks={},
        note_grids={},
        run_denomination="units",
    )
    assert computed.section_totals["CFO"] == 40.0
    assert computed.net_cash_flow == 40.0
    assert computed.items[1].has_children is True
    assert computed.items[1].resolved_amount == 310.0
    assert computed.opening_cash.resolved_amount == 310.0
    assert computed.closing_cash == 350.0
    assert computed.cash_variance == 0.0

    # Strip for Company Template preserves OPENING Parent/Child hierarchy while clearing manual amounts
    stripped_items, _ = strip_cash_flow_for_template(computed)
    assert any(it.section == "OPENING" and it.id == "op_p1" for it in stripped_items)
    assert any(it.section == "OPENING" and it.parent_id == "op_p1" and it.manual_amount is None for it in stripped_items)

    # Excel export writes IV. Opening Cash & Cash Equivalents — Components with =SUM formula
    out_xlsx = tmp_path / "opening_hierarchy.xlsx"
    writer = ExcelReportWriter(
        coa=ChartOfAccounts(),
        hierarchy=EntityHierarchy(parent_code="P1"),
        fx_table=FXRateTable(),
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=EliminationResult(pairs=[]),
        consolidated_tb=tb,
        cash_flow_statement=computed.model_dump(mode="json"),
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws = wb["Cash_Flow_Statement"]
    vals_col_a = [ws.cell(row=r, column=1).value for r in range(1, ws.max_row + 1)]
    assert "IV. Opening Cash & Cash Equivalents — Components" in vals_col_a
    open_hdr_idx = vals_col_a.index("Opening Cash & Cash Equivalents") + 1
    open_formula = str(ws.cell(row=open_hdr_idx, column=5).value)
    assert open_formula.startswith("=")
    wb.close()
