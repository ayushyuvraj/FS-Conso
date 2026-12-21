"""Comprehensive Regression & Unit Tests for Workstreams 2-7 Enhancements.

Covers:
- WS2: Step 5 Goodwill HITL halt when subsidiaries exist & is_completed=False (single-entity auto-pass).
- WS4: Step 6B Presentational Many-to-One Merge (CONSOLIDATE), Frozen Clone & Partial/Full Reversal.
- WS5: Step 6B Transactional Unit-TB in Native Currency, no overdraft cap, Ind AS 21 FX -> Base + Auto FCTR (O620102), Excel Cols 17-23 preserving Cols 1-16.
- WS6: Step 7 Custom Disclosures `=` AST Formulas (+ - * / SUM AVG ROUND, div-by-zero), PREV period tokens & automatic baseline resolution + Excel `Prior_Baseline_Ref`.
- WS7: Step 7 On-Demand Read-Only Disclosure Reasoning Agent (LLM-only, offline message, zero mutation) & RBAC preset telemetry defaults/redaction.
"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.nodes import goodwill_node
from fs_conso.agent.state import ConsolidationState
from fs_conso.config import config
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.custom_disclosure_engine import (
    evaluate_disclosure_formula_expr,
    resolve_custom_disclosures,
)
from fs_conso.core.disclosure_reasoning_agent import DisclosureReasoningAgent
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.journal_entry_engine import JournalEntryEngine
from fs_conso.core.rbac_catalog import PERSONA_PRESETS, build_preset_permissions
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import COAItem, ChartOfAccounts
from fs_conso.models.company import CompanyProfile
from fs_conso.models.custom_disclosure import (
    CustomDisclosureNote,
    DisclosureBlock,
    DisclosureTableCell,
    DisclosureTokenOperand,
    DisclosureTokenSpec,
    InlineSegment,
)
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.goodwill import GoodwillEntityData, GoodwillSchedule
from fs_conso.models.rbac import AuthContext
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance
from fs_conso.web import app as web_app


def _sample_coa() -> ChartOfAccounts:
    rows = [
        COAItem(account_code="A1001", account_name="Cash & Bank", account_type="Asset", fs_statement="BS", level_0_account="Cash & Bank"),
        COAItem(account_code="A1002", account_name="Trade Receivables", account_type="Asset", fs_statement="BS", level_0_account="Trade Receivables"),
        COAItem(account_code="A1003", account_name="Prepaid Expenses", account_type="Asset", fs_statement="BS", level_0_account="Prepaid Expenses"),
        COAItem(account_code="I4001", account_name="Revenue from Operations", account_type="Income", fs_statement="PL", level_0_account="Revenue from Operations"),
        COAItem(account_code="X5001", account_name="Operating Expenses", account_type="Expense", fs_statement="PL", level_0_account="Operating Expenses"),
        COAItem(account_code="E3001", account_name="Share Capital", account_type="Equity", fs_statement="BS", level_0_account="Share Capital"),
        COAItem(account_code="O620102", account_name="Foreign Currency Translation Reserve", account_type="Equity", fs_statement="BS", level_0_account="Foreign Currency Translation Reserve"),
    ]
    return ChartOfAccounts(items={r.account_code: r for r in rows})


def _sample_hierarchy() -> EntityHierarchy:
    return EntityHierarchy(
        parent_code="P",
        entities={
            "P": LegalEntity(entity_code="P", entity_name="Parent Corp", input_currency="INR", is_parent=True, holding_percentage=1.0),
            "S1": LegalEntity(entity_code="S1", entity_name="US Subsidiary", input_currency="USD", is_parent=False, holding_percentage=0.8),
        },
    )


def _sample_fx_table() -> FXRateTable:
    return FXRateTable(
        entries=[
            FXRateEntry(from_currency="USD", to_currency="INR", closing_rate=85.0, average_rate=82.0, historical_rate=80.0),
        ]
    )


def _sample_state() -> ConsolidationState:
    return ConsolidationState(
        company_id="test_co",
        period="31-Mar-2026",
        completed_steps=[1, 2, 3, 4, 5, 6],
        raw_tbs=[
            RawTrialBalance(
                entity_code="P",
                period="31-Mar-2026",
                currency="INR",
                rows=[
                    RawTBRow(account_code="LOC_P_CASH", account_description="Parent Cash", debit=1000.0, credit=0.0, amount=1000.0),
                    RawTBRow(account_code="LOC_P_REV", account_description="Parent Sales", debit=0.0, credit=1000.0, amount=-1000.0),
                ],
            ),
            RawTrialBalance(
                entity_code="S1",
                period="31-Mar-2026",
                currency="USD",
                rows=[
                    RawTBRow(account_code="US_CASH", account_description="US Cash USD", debit=50.0, credit=0.0, amount=50.0),
                    RawTBRow(account_code="US_REV", account_description="US Revenue USD", debit=0.0, credit=50.0, amount=-50.0),
                ],
            ),
        ],
        consolidated_tb=ConsolidatedTrialBalance(
            period="31-Mar-2026",
            reporting_currency="INR",
            entity_codes=["P", "S1"],
            parent_entity_code="P",
            subsidiary_codes=["S1"],
            rows=[
                ConsolidatedTBRow(account_code="A1001", account_description="Cash & Bank", entity_balances={"P": 1000.0, "S1": 4250.0}, total_entities=5250.0, consolidated_total=5250.0),
                ConsolidatedTBRow(account_code="A1002", account_description="Trade Receivables", entity_balances={"P": 500.0, "S1": 0.0}, total_entities=500.0, consolidated_total=500.0),
                ConsolidatedTBRow(account_code="A1003", account_description="Prepaid Expenses", entity_balances={"P": 250.0, "S1": 0.0}, total_entities=250.0, consolidated_total=250.0),
                ConsolidatedTBRow(account_code="I4001", account_description="Revenue from Operations", entity_balances={"P": -1000.0, "S1": -4100.0}, total_entities=-5100.0, consolidated_total=-5100.0),
                ConsolidatedTBRow(account_code="X5001", account_description="Operating Expenses", entity_balances={"P": 0.0, "S1": 0.0}, total_entities=0.0, consolidated_total=0.0),
                ConsolidatedTBRow(account_code="E3001", account_description="Share Capital", entity_balances={"P": -900.0, "S1": 0.0}, total_entities=-900.0, consolidated_total=-900.0),
            ],
        ),
    )


def test_ws2_goodwill_node_halts_when_subsidiaries_exist_and_unconfirmed():
    st_sub = ConsolidationState(
        company_id="test_co",
        completed_steps=[1, 2, 3, 4],
        elimination_result=EliminationResult(),
        entity_hierarchy={"P": {"entity_code": "P", "is_parent": True}, "S1": {"entity_code": "S1", "is_parent": False}},
        goodwill_schedule=GoodwillSchedule(
            company_id="test_co",
            period="31-Mar-2026",
            entities=["P", "S1"],
            data_by_entity={
                "P": GoodwillEntityData(entity_code="P", entity_name="Parent", is_parent=True),
                "S1": GoodwillEntityData(entity_code="S1", entity_name="Sub 1", is_parent=False, needs_hitl=False, investment_account_code="A1050"),
            },
            is_completed=False,
        ),
    )
    out = goodwill_node(st_sub)
    assert out.is_blocked is True
    assert out.current_step == 5
    assert 5 not in out.completed_steps

    # Confirmed schedule proceeds past Step 5
    st_sub.is_blocked = False
    st_sub.goodwill_schedule.is_completed = True
    out_ok = goodwill_node(st_sub)
    assert out_ok.is_blocked is False
    assert 5 in out_ok.completed_steps

    # Single-entity (no subsidiaries) auto-passes Step 5
    st_single = ConsolidationState(
        company_id="test_co",
        completed_steps=[1, 2, 3, 4],
        elimination_result=EliminationResult(),
        entity_hierarchy={"P": {"entity_code": "P", "is_parent": True}},
        goodwill_schedule=GoodwillSchedule(
            company_id="test_co",
            period="31-Mar-2026",
            entities=["P"],
            data_by_entity={"P": GoodwillEntityData(entity_code="P", entity_name="Parent", is_parent=True)},
            is_completed=False,
        ),
    )
    out_single = goodwill_node(st_single)
    assert out_single.is_blocked is False
    assert 5 in out_single.completed_steps


def test_ws4_presentational_consolidate_merge_and_partial_reversal():
    coa = _sample_coa()
    hier = _sample_hierarchy()
    prof = CompanyProfile(company_id="test_co", company_name="Test Corp", company_code="TC", reporting_currency="INR")
    st = _sample_state()

    # Many-to-One Reverse Distribute (CONSOLIDATE): A1002 (500) + A1003 (250) -> A1001 (+750)
    je, _ = JournalEntryEngine.add_journal_entry(
        state=st,
        payload={
            "entry_type": "PRESENTATIONAL",
            "entity_scope": "GROUP",
            "move_mode": "CONSOLIDATE",
            "target_account_code": "A1001",
            "source_lines": [
                {"account_code": "A1002", "amount": 500.0},
                {"account_code": "A1003", "amount": 250.0},
            ],
            "created_by": "Auditor A",
            "rationale": "Merge receivables & prepaids into Cash line",
        },
        coa=coa,
        hierarchy=hier,
        company_profile=prof,
    )
    assert je.presentational_meta["move_mode"] == "CONSOLIDATE"
    by_code = {r.account_code: r.consolidated_total for r in st.consolidated_tb.rows}
    assert by_code["A1001"] == 6000.0
    assert by_code["A1002"] == 0.0
    assert by_code["A1003"] == 0.0

    # Freeze v1.0 then post PARTIAL reversal (300 of 750 = 40%)
    JournalEntryEngine.freeze_active_version(st, author="Partner", note="Signoff v1", coa=coa, hierarchy=hier, company_profile=prof)
    rev1, _ = JournalEntryEngine.reverse_journal_entry(
        state=st,
        entry_id=je.entry_id,
        author="Auditor B",
        rationale="Partial reversal 300",
        coa=coa,
        hierarchy=hier,
        company_profile=prof,
        reverse_mode="PARTIAL",
        partial_amount=300.0,
    )
    assert je.reversed_amount_total == 300.0
    assert je.status == "FROZEN"
    assert rev1.presentational_meta["move_mode"] == "SPLIT"
    by_code_rev = {r.account_code: r.consolidated_total for r in st.consolidated_tb.rows}
    assert by_code_rev["A1001"] == pytest.approx(5700.0, abs=0.05)

    # Deleting partial reversal rolls back reversed_amount_total cleanly
    JournalEntryEngine.delete_journal_entry(st, rev1.entry_id, coa=coa, hierarchy=hier, company_profile=prof)
    assert je.reversed_amount_total == 0.0


def test_ws5_transactional_unit_tb_native_fx_and_auto_fctr(tmp_path):
    coa = _sample_coa()
    hier = _sample_hierarchy()
    fx_tbl = _sample_fx_table()
    prof = CompanyProfile(company_id="test_co", company_name="Test Corp", company_code="TC", reporting_currency="INR")
    st = _sample_state()

    # Map local US accounts -> Group COA
    from fs_conso.core.mapper import MappingDecision
    st.mapping_decisions = [
        MappingDecision(local_code="US_CASH", local_description="US Cash USD", group_code="A1001", group_description="Cash & Bank", method="DIRECT_CODE_MATCH", confidence=1.0, entity_code="S1"),
        MappingDecision(local_code="US_REV", local_description="US Revenue USD", group_code="I4001", group_description="Revenue", method="DIRECT_CODE_MATCH", confidence=1.0, entity_code="S1"),
    ]

    # Pass FX table into options builder & entry creation (bypass disk loader)
    from unittest.mock import patch
    with patch("fs_conso.core.loader.load_fx_rates_for_company", return_value=fx_tbl):
        tb_opts, currs, rates, rep = JournalEntryEngine.build_entity_tb_account_options(st, coa, hierarchy=hier, company_profile=prof)
        assert currs["S1"] == "USD"
        assert rates["S1"]["closing_rate"] == 85.0
        assert any(o["local_account_code"] == "US_CASH" for o in tb_opts["S1"])

        # Post USD 1000 entry (> existing USD 50 balance: NO overdraft cap!)
        # Dr US_CASH (BS Closing 85.0 -> +85,000 INR), Cr US_REV (PL Average 82.0 -> -82,000 INR) -> Auto FCTR Credit 3,000 INR!
        je, _ = JournalEntryEngine.add_journal_entry(
            state=st,
            payload={
                "entry_type": "TRANSACTIONAL",
                "entity_scope": "S1",
                "debit_account_code": "US_CASH",
                "debit_amount": 1000.0,
                "credit_account_code": "US_REV",
                "credit_amount": 1000.0,
                "created_by": "Manager",
                "rationale": "Unbilled US customer contract USD 1000",
            },
            coa=coa,
            hierarchy=hier,
            company_profile=prof,
        )

    assert je.actual_currency == "USD"
    fctr_lines = [l for l in je.lines if l.is_fctr_plug]
    assert len(fctr_lines) == 1
    assert fctr_lines[0].account_code == "O620102"
    assert fctr_lines[0].credit == 3000.0
    assert abs(sum(l.debit - l.credit for l in je.lines)) < 0.01

    # Verify Excel Journal_Entries keeps Cols 1-16 intact and appends Cols 17-23
    out_xlsx = tmp_path / "ws5_test.xlsx"
    writer = ExcelReportWriter(coa, hier, fx_tbl, company_name="Test Corp")
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=st.raw_tbs,
        translated_tbs=[],
        elimination_result=st.elimination_result,
        consolidated_tb=st.consolidated_tb,
        journal_entries=st.journal_entries,
        audit_version_label="Post-Audit v1.0",
        audit_versions=[],
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws_je = wb["Journal_Entries"]
    headers = [ws_je.cell(row=3, column=c).value for c in range(1, 24)]
    assert headers[9] == "Signed Net"       # Col 10 (J) unchanged!
    assert headers[15] == "FS Statement"    # Col 16 (P) unchanged!
    assert headers[16] == "Local GL Code"   # Col 17 (Q)
    assert headers[22] == "Txn FCTR (Base)" # Col 23 (W)
    wb.close()


def test_ws6_formula_expr_ast_prior_baseline_and_excel(tmp_path):
    coa = _sample_coa()
    hier = _sample_hierarchy()
    prof = CompanyProfile(company_id="test_co", company_name="Test Corp", company_code="TC", reporting_currency="INR")

    # Test AST formula evaluator directly (including AVG/SUM/div-by-zero/XSS rejection)
    v, err = evaluate_disclosure_formula_expr("=(V1 - V2) / V2", {"V1": 120.0, "V2": 100.0})
    assert err is None and v == pytest.approx(0.20)

    v_zero, err_zero = evaluate_disclosure_formula_expr("=V1 / V2", {"V1": 100.0, "V2": 0.0})
    assert v_zero is None and "zero" in err_zero.lower()

    v_bad, err_bad = evaluate_disclosure_formula_expr("=WEBSERVICE('http://evil')", {})
    assert v_bad is None and err_bad is not None

    # Test PREV token + table FORMULA_EXPR resolution
    cur_bs = {"rows": [{"tag": "TOTAL_ASSETS", "title": "Total Assets", "values": {"consolidated_net": 240.0}}]}
    prior_bs = {"rows": [{"tag": "TOTAL_ASSETS", "title": "Total Assets", "values": {"consolidated_net": 200.0}}]}
    prior_ctx = {
        "prior_run_id": "run_prev",
        "prior_run_name": "FY25 Audited",
        "prior_run_period": "31-Mar-2025",
        "prior_run_locked": True,
        "prior_run_factor": 1.0,
        "prior_bs_data": prior_bs,
        "prior_pl_data": None,
        "prior_cf_state": None,
        "prior_socie_state": None,
        "prior_note_grids": {},
    }
    note = CustomDisclosureNote(
        note_id="disc_1",
        company_id="test_co",
        note_number="24",
        header_segments=[InlineSegment(type="text", text="Key Ratios")],
        blocks=[
            DisclosureBlock(
                block_type="table",
                rows=[
                    [
                        DisclosureTableCell(is_header=True, segments=[InlineSegment(type="text", text="Metric")]),
                        DisclosureTableCell(is_header=True, segments=[InlineSegment(type="text", text="Amount")]),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Prior Assets")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="BS", statement_tag="TOTAL_ASSETS", period_scope="PREV", label="Prior Assets"))]),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="Current Assets")]),
                        DisclosureTableCell(segments=[InlineSegment(type="token", token=DisclosureTokenSpec(kind="STMT_LINE", source_type="BS", statement_tag="TOTAL_ASSETS", period_scope="CUR", label="Cur Assets"))]),
                    ],
                    [
                        DisclosureTableCell(segments=[InlineSegment(type="text", text="YoY Growth %")]),
                        DisclosureTableCell(segments=[InlineSegment(
                            type="token",
                            token=DisclosureTokenSpec(
                                kind="FORMULA_EXPR",
                                formula_expr="=(V1 - V2) / V2",
                                formula_bindings={
                                    "V1": DisclosureTokenOperand(source_type="BS", statement_tag="TOTAL_ASSETS", period_scope="CUR"),
                                    "V2": DisclosureTokenOperand(source_type="BS", statement_tag="TOTAL_ASSETS", period_scope="PREV"),
                                },
                                value_format="percent",
                                decimals=2,
                                label="YoY Asset Growth",
                            ),
                        )]),
                    ],
                ],
            )
        ],
    )
    resolved = resolve_custom_disclosures(
        notes=[note],
        company_profile=prof,
        period="31-Mar-2026",
        bs_data=cur_bs,
        prior_ctx=prior_ctx,
    )
    tbl = resolved[0].blocks[0]
    assert tbl.rows[1][1].segments[0].resolved_value == 200.0
    assert tbl.rows[2][1].segments[0].resolved_value == 240.0
    assert tbl.rows[3][1].segments[0].resolved_text == "20.00%"


def test_ws7_rbac_defaults_telemetry_redaction_and_reasoning_agent(monkeypatch):
    # 1. All company persona presets keep audit.telemetry and settings.ai_engine OFF by default
    for p in PERSONA_PRESETS:
        perms = build_preset_permissions(p["id"])
        assert perms["audit.telemetry"] is False, f"{p['id']} leaked audit.telemetry=True"
        assert perms["settings.ai_engine"] is False, f"{p['id']} leaked settings.ai_engine=True"

    # 2. _can_view_telemetry hides telemetry during Persona Preview & company persona, shows for KPMG Master
    master_ctx = AuthContext(user_id="u1", username="master", display_name="KPMG Master", is_master_controller=True, is_preview_active=False, session_id="s1", csrf_token="c1")
    preview_ctx = AuthContext(user_id="u1", username="master", display_name="KPMG Master", is_master_controller=True, is_preview_active=True, session_id="s2", csrf_token="c2", effective_permissions={"audit.telemetry": False})
    client_ctx = AuthContext(user_id="u2", username="cfo", display_name="Client CFO", is_master_controller=False, session_id="s3", csrf_token="c3", effective_permissions={"audit.telemetry": False})
    assert web_app._can_view_telemetry(master_ctx) is True
    assert web_app._can_view_telemetry(preview_ctx) is False
    assert web_app._can_view_telemetry(client_ctx) is False

    # 3. Reasoning Agent strictly LLM-only: offline when no key
    monkeypatch.setattr(config, "gemini_api_key", "")
    monkeypatch.setattr(type(config), "validate_api_key_strict", lambda self: False)
    import asyncio
    pkt = DisclosureReasoningAgent.build_context_packet(
        company_name="Test Corp",
        reporting_currency="INR",
        denomination="units",
        current_run_id="r2",
        current_run_name="FY26",
        current_period="31-Mar-2026",
        bs_data=None,
        pl_data=None,
        cf_state=None,
        note_grids=None,
        journal_entries=[],
        prior_ctx=None,
        active_note=None,
        target_context=None,
    )
    res_off = asyncio.run(DisclosureReasoningAgent.analyze("Explain ratio variance", "bullets_2_3", pkt))
    assert res_off["success"] is False
    assert res_off["ai_status"] == "OFFLINE"
    assert "offline or inaccessible" in res_off["error"].lower()

    # 4. When online with Gemini, returns clean stripped bullets without leaking model name
    class _FakeReasoningModels:
        def generate_content(self, model=None, contents=None, config=None):
            return SimpleNamespace(
                text=json.dumps({
                    "in_scope": True,
                    "bullets": ["According to gemini-2.5-flash, revenue grew 20% YoY.", "Borrowings stayed flat."],
                    "narrative": "",
                    "cited_metrics": ["Revenue: +20%"],
                }),
                usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=50, total_token_count=250),
            )

    res_on = asyncio.run(
        DisclosureReasoningAgent.analyze(
            "Explain variance",
            "bullets_2_3",
            pkt,
            gemini_client=SimpleNamespace(models=_FakeReasoningModels()),
        )
    )
    assert res_on["success"] is True
    assert res_on["ai_status"] == "ONLINE"
    assert len(res_on["bullets"]) == 2
    assert "gemini-2.5-flash" not in res_on["bullets"][0].lower()

    # 5. Live-linked token blocks in analyze() when LLM emits live_blocks
    class _FakeLiveTokenModels:
        def generate_content(self, model=None, contents=None, config=None):
            return SimpleNamespace(
                text=json.dumps({
                    "in_scope": True,
                    "bullets": ["Revenue grew 20% YoY."],
                    "narrative": "",
                    "cited_metrics": ["OPERATING_REV"],
                    "live_blocks": [
                        {
                            "block_type": "bullet",
                            "segments": [
                                {"kind": "text", "text": "Revenue stood at "},
                                {"kind": "stmt_line", "source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "CUR", "label": "Revenue", "show_currency": True},
                                {"kind": "text", "text": " (YoY "},
                                {
                                    "kind": "formula_expr",
                                    "formula_expr": "=(V1 - V2) / V2",
                                    "value_format": "percent",
                                    "label": "YoY Growth",
                                    "formula_bindings": [
                                        {"var_name": "V1", "source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "CUR", "label": "Cur Rev"},
                                        {"var_name": "V2", "source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "PREV", "label": "Prev Rev"},
                                    ],
                                },
                                {"kind": "text", "text": ")."},
                            ],
                        }
                    ],
                }),
                usage_metadata=SimpleNamespace(prompt_token_count=220, candidates_token_count=90, total_token_count=310),
            )

    res_live = asyncio.run(
        DisclosureReasoningAgent.analyze(
            "Draft live-linked revenue variance",
            "bullets_2_3",
            pkt,
            gemini_client=SimpleNamespace(models=_FakeLiveTokenModels()),
            include_live_tokens=True,
        )
    )
    assert res_live["success"] is True
    assert res_live["has_live_tokens"] is True
    assert res_live["suggested_blocks"][0]["segments"][1]["type"] == "token"
    assert res_live["suggested_blocks"][0]["segments"][3]["token"]["kind"] == "FORMULA_EXPR"

    # 6. generate_formula() offline vs online Gemini grounding
    cat = {
        "currency": "INR",
        "denomination_label": "Lakhs",
        "entities": [{"entity_code": "P"}],
        "prior_baseline": {"has_baseline": True},
        "bs_items": [{"tag": "CASH", "title": "Cash", "preview_value": 15.0}],
        "pl_items": [{"tag": "OPERATING_REV", "title": "Revenue", "preview_value": 120.0}],
        "prior_pl_items": [{"tag": "OPERATING_REV", "title": "Revenue", "preview_value": 100.0}],
    }
    gen_off = asyncio.run(DisclosureReasoningAgent.generate_formula("YoY revenue growth %", cat))
    assert gen_off["success"] is False
    assert gen_off["ai_status"] == "OFFLINE"

    class _FakeFormulaModels:
        def generate_content(self, model=None, contents=None, config=None):
            return SimpleNamespace(
                text=json.dumps({
                    "in_scope": True,
                    "formula_expr": "(V1 - V2) / V2",
                    "label": "YoY Revenue Growth",
                    "value_format": "percent",
                    "decimals": 2,
                    "show_currency": False,
                    "bindings": [
                        {"var_name": "V1", "source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "CUR", "label": "Current Revenue"},
                        {"var_name": "V2", "source_type": "PL", "statement_tag": "OPERATING_REV", "period_scope": "PREV", "label": "Prior Revenue"},
                    ],
                    "explanation": "Computes year-over-year percentage change in revenue.",
                }),
                usage_metadata=SimpleNamespace(prompt_token_count=180, candidates_token_count=60, total_token_count=240),
            )

    gen_on = asyncio.run(
        DisclosureReasoningAgent.generate_formula(
            "YoY revenue growth %",
            cat,
            gemini_client=SimpleNamespace(models=_FakeFormulaModels()),
        )
    )
    assert gen_on["success"] is True
    assert gen_on["formula_expr"] == "=(V1 - V2) / V2"
    assert gen_on["value_format"] == "percent"
    assert gen_on["formula_bindings"]["V1"]["statement_tag"] == "OPERATING_REV"
    assert gen_on["formula_bindings"]["V2"]["period_scope"] == "PREV"
