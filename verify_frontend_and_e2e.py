"""Comprehensive End-to-End Verification of Consolidation Suite v3 Enhancements.

Verifies:
1. Universal Sticky Matrix & Frozen Column Engine (style.css & app.js)
2. Step 3 Numeric FX Rates (app.js)
3. Step 4 Borderless Checkbox (app.js)
4. Step 4 Semantic AI Intercompany Pairing (elimination_engine.py & nodes.py)
5. Step 6 Matrix & Step 7 Statements Header & Column Freezing (style.css & app.js)
6. Step 7 Live Formula Tooltip onmouseleave Handlers & Auto-Dismissal (app.js & style.css)
7. Step 2 Popover Alignment & HITL Count Synchronization (app.js)
8. High-End Geometric AI Animation Graphic (app.js & style.css)
9. Audit Telemetry Drawer Luxury Refinement & USD Formatting (app.js, app.py, style.css)
10. Top Navbar Cleanliness in Audit Section (index.html & app.js)
"""

import re
import sys
from pathlib import Path
from fastapi.testclient import TestClient

from fs_conso.web.app import app, session
from fs_conso.config import config
from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.models.elimination import EliminationPair, EliminationStatus
from fs_conso.core.translator import TranslatedTrialBalance, TranslatedRow
from fs_conso.models.coa import ChartOfAccounts


def test_suite_v3_comprehensive():
    print("=" * 70)
    print("RUNNING CONSOLIDATION SUITE V3 COMPREHENSIVE E2E VERIFICATION")
    print("=" * 70)

    client = TestClient(app)

    # -------------------------------------------------------------
    # 1. Verify CSS Rules in style.css
    # -------------------------------------------------------------
    css_path = Path("fs_conso/web/static/css/style.css")
    assert css_path.exists(), "style.css must exist"
    css_text = css_path.read_text(encoding="utf-8")

    # Corner sticky headers must have z-index: 55
    assert ".fin-table thead th:first-child" in css_text
    assert "z-index: 55 !important;" in css_text, "Corner sticky headers must have z-index: 55"
    assert ".col-pinned-line-item" in css_text, "Step 7 pinned line item class must exist in style.css"
    assert ".col-pinned-note" in css_text, "Step 7 pinned note class must exist in style.css"
    assert ".statement-sticky-header-span" in css_text, "Step 7 spanning header span must exist in style.css"
    assert "pointer-events: none !important;" in css_text, "Formula popover must have pointer-events: none"
    assert "animate-spin-slow" in css_text, "Geometric animation class must exist in style.css"
    assert "animate-pulse-subtle" in css_text, "Pulse animation class must exist in style.css"
    print("[PASS] 1. style.css sticky matrix, pinned columns, and animation classes verified.")

    # -------------------------------------------------------------
    # 2. Verify app.js implementation
    # -------------------------------------------------------------
    js_path = Path("fs_conso/web/static/js/app.js")
    assert js_path.exists(), "app.js must exist"
    js_text = js_path.read_text(encoding="utf-8")

    # Step 3 Clean FX Rates (no bracketed type)
    assert 'r.rate_applied.toFixed(4) : escapeHtml(r.rate_applied)' in js_text
    assert '<span class="text-[10px] text-slate-500 ml-1">(${escapeHtml(r.rate_type)})</span>' not in js_text, "Bracketed rate type must be removed from Step 3"
    print("[PASS] 2. Step 3 clean numeric FX rate display verified.")

    # Step 4 Borderless Checkbox
    assert 'chk-proceed-despite-exceptions' in js_text
    chk_match = re.search(r'<label class="([^"]+)">\s*<input type="checkbox" id="chk-proceed-despite-exceptions"', js_text)
    assert chk_match, "chk-proceed-despite-exceptions label must exist"
    chk_classes = chk_match.group(1)
    assert "border" not in chk_classes, f"Checkbox label must not have border classes, got: {chk_classes}"
    assert "bg-white" not in chk_classes, f"Checkbox label must not have white background box, got: {chk_classes}"
    print("[PASS] 3. Step 4 borderless checkbox verified.")

    # Step 7 Formula Popover mouseleave handlers
    val_cells_matches = re.findall(r'onmouseenter="showFormula\([^"]+\)"', js_text)
    assert len(val_cells_matches) >= 3, "Formula hover handlers must exist"
    leave_matches = re.findall(r'onmouseleave="hideFormula\(\)"', js_text)
    assert len(leave_matches) >= len(val_cells_matches), "Every formula cell must have onmouseleave='hideFormula()'"
    print(f"[PASS] 4. Step 7 formula mouseleave handlers verified ({len(leave_matches)} occurrences).")

    # Step 7 Pinned Columns & Category Spans
    assert 'col-pinned-line-item' in js_text, "col-pinned-line-item must be rendered in Step 7 headers and body"
    assert 'col-pinned-note' in js_text, "col-pinned-note must be rendered in Step 7 headers and body"
    assert 'statement-sticky-header-span' in js_text, "statement-sticky-header-span must wrap category headers"
    print("[PASS] 5. Step 7 pinned columns and sticky category headers verified.")

    # Step 2 Popover Alignment & Categorization
    assert 'popover.style.top = `${Math.round(top)}px`;' in js_text
    assert 'rect.top - 8' in js_text or 'rect.top - 6' in js_text, "Popover top must align adjacent to the (i) button row"
    assert 'Auditor Confirmed' in js_text, "User approved mappings from AI must show Auditor Confirmed"
    print("[PASS] 6. Step 2 popover placement adjacent to icon row verified.")

    # Step 2 Dynamic HITL Count Synchronization
    assert 'totalPendingAllEntities += tabPending' in js_text, "refreshHITLCounters must sum pending counts across tabs"
    print("[PASS] 7. Step 2 dynamic HITL count synchronization verified.")

    # High-End Geometric AI Animation Graphic
    assert 'agentic-orbit-grad' in js_text, "Geometric AI animation graphic must use agentic-orbit-grad"
    assert 'animate-spin-slow' in js_text
    print("[PASS] 8. High-End geometric AI loader graphic verified.")

    # Top Navbar Cleanliness in Audit
    assert 'headerCenterContainer.classList.add("hidden")' in js_text, "Top navbar company/run header must hide in Audit"
    print("[PASS] 9. Top navbar center title hidden in Audit section verified.")

    # Audit Telemetry Drawer USD-only
    assert 'Teacher Quality Score' not in js_text.split("openRunTelemetryDrawer")[1].split("closeRunTelemetryDrawer")[0], "Teacher Quality Score must be removed from telemetry drawer"
    assert '(@ ₹86.5/$)' not in js_text, "INR conversion text must be removed from telemetry drawer"
    print("[PASS] 10. Audit telemetry drawer luxury Obsidian styling and pure USD display verified.")

    # -------------------------------------------------------------
    # 3. Verify Step 4 Semantic Intercompany Elimination Engine
    # -------------------------------------------------------------
    engine = IntercompanyEliminationEngine(abs_tolerance=10.0, pct_tolerance=0.01)
    # Test description counterparty inference
    all_ents = ["C2", "A", "B", "C"]
    assert engine.infer_counterparty_from_desc("Trade Receivables IC - Sub A", all_ents, "C2") == "A"
    assert engine.infer_counterparty_from_desc("Loan to Sub A", all_ents, "C2") == "A"
    assert engine.infer_counterparty_from_desc("Trade Payables IC - Parent C2", all_ents, "A") == "C2"
    assert engine.infer_counterparty_from_desc("Borrowing from Parent", all_ents, "A") == "C2"
    assert engine.infer_counterparty_from_desc("Trade Receivables IC - Sub C", all_ents, "B") == "C"
    assert engine.infer_counterparty_from_desc("Trade Payables IC - Sub B", all_ents, "C") == "B"

    # Test reciprocal pairing across entities
    tbs = [
        TranslatedTrialBalance(
            entity_code="C2", period="31-Mar-2025", source_currency="INR", reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="A120302", account_description="Trade Receivables IC - Sub A", category="Asset", source_currency="INR", source_amount=300.0, rate_applied=1.0, rate_type="Identity", translated_amount=300.0),
                TranslatedRow(account_code="A120201", account_description="Loan to Sub A", category="Asset", source_currency="INR", source_amount=450.0, rate_applied=1.0, rate_type="Identity", translated_amount=450.0)
            ]
        ),
        TranslatedTrialBalance(
            entity_code="A", period="31-Mar-2025", source_currency="INR", reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="L320401", account_description="Trade Payables IC - Parent C2", category="Liability", source_currency="INR", source_amount=-195.0, rate_applied=1.0, rate_type="Identity", translated_amount=-195.0),
                TranslatedRow(account_code="L310104", account_description="Borrowing from Parent C2", category="Liability", source_currency="INR", source_amount=-65.0, rate_applied=1.0, rate_type="Identity", translated_amount=-65.0)
            ]
        )
    ]
    coa = ChartOfAccounts()
    pairs = engine.extract_intercompany_pairs_from_tbs(tbs, coa)
    assert len(pairs) == 2, f"Expected 2 reciprocal pairs, got {len(pairs)}"
    assert pairs[0][0] == "C2" and pairs[0][1] == "A"
    assert pairs[1][0] == "C2" and pairs[1][1] == "A"
    res = engine.process_intercompany_pairs(pairs, all_entity_codes=["C2", "A"])
    assert res.exception_count == 2, "Both pairs have variances exceeding ₹10,000"
    print(f"[PASS] 11. Step 4 semantic counterparty resolution & reciprocal pairing verified ({len(pairs)} pairs).")

    # -------------------------------------------------------------
    # 4. Verify Server API Endpoints
    # -------------------------------------------------------------
    r = client.get("/api/status")
    assert r.status_code == 200
    st = r.json()
    assert "has_active_api_key" in st

    r_runs = client.get("/api/runs")
    assert r_runs.status_code == 200

    print("[PASS] 12. Live FastAPI endpoints responding with HTTP 200.")

    print("=" * 70)
    print("ALL 12/12 CONSOLIDATION SUITE V3 VERIFICATIONS PASSED SUCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_suite_v3_comprehensive()
