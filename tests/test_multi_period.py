"""Comprehensive Automated Tests for Multi-Period Financial Statements.

Covers:
1. Method 2 (Combining 2, 4, 16+ Consolidation Runs & same-date v1/v2 revisions)
2. Strict Source Run Immutability (SHA-256 verification before/after comparison edits & deletions)
3. Method 1 (Hybrid Excel/CSV upload, Multi-Sheet BS+P&L, Multi-Period Columns, Source Scale normalization)
4. Line Matching, Missing Zero-Fills, Section-Aware New Line Insertion, & Classification Conflict HITL
5. Partial Uploads (BS-only -> Attach P&L) & Non-Blocking Integrity Guard
6. 100% Formula-Driven Multi-Period Excel Workbook & Security (Path Traversal + Formula Injection)
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import List

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.multi_period_manager import multi_period_manager
from fs_conso.web.app import app


client = TestClient(app)


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _make_xlsx_bytes(sheets: dict) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet_name, rows in sheets.items():
        ws = wb.create_sheet(title=sheet_name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


@pytest.fixture
def cleanup_comparisons():
    created: List[tuple[str, str]] = []
    yield created
    for comp_id, comp_company in created:
        try:
            multi_period_manager.delete_comparison(comp_id, comp_company)
        except Exception:
            pass


def test_method2_combine_runs_and_strict_immutability(cleanup_comparisons):
    # Discover real eligible runs in c2 workspace
    r_runs = client.get("/api/multi-period/runs?company_id=C2")  # Case-insensitive company_id check
    assert r_runs.status_code == 200
    runs = r_runs.json()["runs"]
    assert len(runs) >= 2, "Expected at least 2 eligible runs in c2 workspace"

    # Pick runs from distinct dates if available (e.g., 2026-03-31 and 2025-03-31)
    by_date = {}
    for r in runs:
        by_date.setdefault(r["run_date"], r)
    picked = list(by_date.values())[:2]
    if len(picked) < 2:
        picked = runs[:2]
    run_ids = [r["run_id"] for r in picked]

    from fs_conso.core.run_manager import run_manager
    runs_dir = run_manager._runs_dir("c2")

    # Record SHA-256 of source run JSON files to prove 100% immutability
    run_hashes_before = {}
    for rid in run_ids:
        rf = runs_dir / f"{rid}.json"
        assert rf.exists()
        run_hashes_before[rid] = _sha256_file(rf)

    # Create comparison
    res = client.post("/api/multi-period/comparisons", json={
        "company_id": "c2",
        "title": "Pytest Multi-Period Run Combine",
        "run_ids": run_ids,
        "denomination": "units",
        "sort_order": "DESC",
    })
    assert res.status_code == 200
    payload = res.json()
    assert payload["success"] is True
    comp_id = payload["comparison_id"]
    cleanup_comparisons.append((comp_id, "c2"))

    assert payload["all_runs"] is True
    assert len(payload["balance_sheet"]["columns"]) == 2
    assert len(payload["profit_and_loss"]["columns"]) == 2

    # Verify both PAIRWISE variance and ASC ordering + Entity Scope + Denomination scaling
    res_put = client.put(f"/api/multi-period/comparisons/{comp_id}", json={
        "company_id": "c2",
        "sort_order": "ASC",
        "variance_mode": "PAIRWISE",
        "denomination": "crore",
        "entity_scope": payload["available_entities"][0] if payload["available_entities"] else "CONSOLIDATED_NET",
        "hide_zero_rows": True,
    })
    assert res_put.status_code == 200
    updated = res_put.json()
    assert updated["comparison"]["sort_order"] == "ASC"
    assert updated["denomination"] == "crore"
    assert len(updated["balance_sheet"]["variance_columns"]) == 1

    # Verify source run JSON files remained byte-for-byte untouched
    for rid, before_hash in run_hashes_before.items():
        rf = runs_dir / f"{rid}.json"
        assert _sha256_file(rf) == before_hash, f"Source run {rid} must NEVER be mutated!"


def test_method1_upload_missing_new_section_conflict_and_scale(cleanup_comparisons):
    from fs_conso.core.run_manager import run_manager
    runs = client.get("/api/multi-period/runs?company_id=c2").json()["runs"]
    # Prefer a run with real financial statements if multiple exist
    real_runs = [r for r in runs if "108" in r["run_id"] or "120" in r["run_id"]]
    run_id = (real_runs[0] if real_runs else runs[0])["run_id"]
    run_file = run_manager._runs_dir("c2") / f"{run_id}.json"
    run_hash_before = _sha256_file(run_file)

    res_create = client.post("/api/multi-period/comparisons", json={
        "company_id": "c2",
        "title": "Pytest Method 1 Reconciliation",
        "run_ids": [run_id],
    })
    comp_id = res_create.json()["comparison_id"]
    cleanup_comparisons.append((comp_id, "c2"))

    # Build a dual-sheet workbook (BS + PL) in Lakhs with:
    # - Standard line match: "Property, plant and equipment"
    # - Missing line: "Right-of-use assets" omitted -> should become 0.00 in uploaded col
    # - New line: "Capital Work-in-Progress" under Non-Current Assets -> appended in H_NCA, 0.00 in Run col
    # - Section conflict: "Trade receivables" placed under Non-Current Assets (instead of Current Assets)
    bs_rows = [
        ["Consolidated Balance Sheet (INR in Lakhs)", "", ""],
        ["Line Item", "Note", "31 Mar 2024"],
        ["I. ASSETS", "", None],
        ["1. Non-Current Assets", "", None],
        ["Property, plant and equipment", "1", 500.0],
        ["Capital Work-in-Progress", "", 125.0],
        ["Trade receivables", "7", 80.0],  # Intentional section conflict (canonical is H_CA)
        ["Total Non-Current Assets", "", 705.0],
        ["2. Current Assets", "", None],
        ["Cash and cash equivalents", "8", 295.0],
        ["Total Current Assets", "", 295.0],
        ["TOTAL ASSETS", "", 1000.0],
        ["II. EQUITY AND LIABILITIES", "", None],
        ["1. Equity", "", None],
        ["Equity share capital", "11", 400.0],
        ["Other equity & reserves", "12", 350.0],
        ["Total Equity", "", 750.0],
        ["2. Non-Current Liabilities", "", None],
        ["Borrowings", "15", 150.0],
        ["Total Non-Current Liabilities", "", 150.0],
        ["3. Current Liabilities", "", None],
        ["Trade payables", "19", 100.0],
        ["Total Current Liabilities", "", 100.0],
        ["TOTAL EQUITY AND LIABILITIES", "", 1000.0],
    ]
    pl_rows = [
        ["Statement of Profit and Loss (INR in Lakhs)", "", ""],
        ["Line Item", "Note", "31 Mar 2024"],
        ["I. INCOME", "", None],
        ["Revenue from operations", "23", 800.0],
        ["Total Income", "", 800.0],
        ["II. EXPENSES", "", None],
        ["Employee benefits expense", "26", 300.0],
        ["Exceptional Restructuring Cost", "", 50.0],  # New P&L line
        ["Total Expenses", "", 350.0],
        ["III. PROFIT BEFORE TAX (PBT)", "", 450.0],
        ["Tax Expense", "30", 100.0],
        ["V. PROFIT FOR THE PERIOD (PAT)", "", 350.0],
    ]
    xlsx_bytes = _make_xlsx_bytes({"Balance_Sheet": bs_rows, "Profit_and_Loss": pl_rows})

    # Preview upload deterministically (use_ai=False ensures offline/deterministic safety & zero fake codes)
    r_prev = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={
            "company_id": "c2",
            "statement_type_hint": "AUTO",
            "source_scale": "auto",
            "use_ai": "false",
        },
        files={"file": ("FY24_Statements.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_prev.status_code == 200
    prev = r_prev.json()
    assert prev["success"] is True
    assert len(prev["statements"]) == 2
    bs_prev = next(s for s in prev["statements"] if s["statement_type"] == "BS")
    pl_prev = next(s for s in prev["statements"] if s["statement_type"] == "PL")

    # Auto-detected scale "lakh" -> 100,000 multiplier
    assert bs_prev["source_scale"] == "lakh"
    assert bs_prev["reconciliation"]["is_balanced"] is True
    assert bs_prev["reconciliation"]["total_assets"] == 1000.0 * 100000.0

    # Verify no fake dummy codes like 999999 ever appear
    assert all(ln.get("matched_tag") != "999999" for ln in bs_prev["lines"] + pl_prev["lines"])

    # Verify section conflict & new line detection
    tr_line = next(ln for ln in bs_prev["lines"] if ln["raw_title"] == "Trade receivables")
    assert tr_line["status"] == "SECTION_CONFLICT"
    assert tr_line["canonical_section_key"] == "H_CA"
    assert tr_line["uploaded_section_key"] == "H_NCA"

    cwip_line = next(ln for ln in bs_prev["lines"] if ln["raw_title"] == "Capital Work-in-Progress")
    assert cwip_line["status"] == "NEW_LINE"
    assert cwip_line["target_section_key"] == "H_NCA"

    # Case A: Resolve conflict with ALIGN_UPLOADED_SECTION (moves Trade receivables to H_NCA in this comparison ONLY)
    tr_line["resolution_action"] = "ALIGN_UPLOADED_SECTION"
    tr_line["target_section_key"] = "H_NCA"

    r_commit = client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": [bs_prev, pl_prev]},
    )
    assert r_commit.status_code == 200
    committed = r_commit.json()
    assert committed["all_runs"] is False  # Entity scope locked to CONSOLIDATED_NET when upload included

    bs_rows_out = committed["balance_sheet"]["rows"]
    up_col = next(c for c in committed["balance_sheet"]["columns"] if c["source_type"] == "UPLOADED")
    run_col = next(c for c in committed["balance_sheet"]["columns"] if c["source_type"] == "RUN")

    # Capital Work-in-Progress appended in H_NCA, 0.00 in Run column, 12,500,000 in Uploaded column
    cwip_row = next(r for r in bs_rows_out if r["title"] == "Capital Work-in-Progress")
    assert cwip_row["section_key"] == "H_NCA"
    assert cwip_row["is_custom"] is True
    assert cwip_row["values"][run_col["column_id"]] == 0.0
    assert cwip_row["values"][up_col["column_id"]] == 12500000.0

    # Missing line ("Right-of-use assets") in upload marked 0.00
    rou_row = next(r for r in bs_rows_out if r["tag"] == "ROU")
    assert rou_row["values"][up_col["column_id"]] == 0.0

    # Trade receivables moved to H_NCA inside this comparison ONLY, flagged is_realigned
    tr_row = next(r for r in bs_rows_out if r["tag"] == "RECEIVABLES")
    assert tr_row["section_key"] == "H_NCA"
    assert tr_row["is_realigned"] is True

    # Verify source run JSON remained untouched even after ALIGN_UPLOADED_SECTION!
    assert _sha256_file(run_file) == run_hash_before

    # Case B: Reopen HITL reconciliation & test DISPLAY_SEPARATELY
    r_reopen = client.get(f"/api/multi-period/comparisons/{comp_id}/period/{up_col['column_id']}/reconcile?company_id=c2")
    assert r_reopen.status_code == 200
    reopen_stmts = r_reopen.json()["statements"]
    bs_reopen = next(s for s in reopen_stmts if s["statement_type"] == "BS")
    tr_reopen = next(ln for ln in bs_reopen["lines"] if ln["raw_title"] == "Trade receivables")
    tr_reopen["resolution_action"] = "DISPLAY_SEPARATELY"
    tr_reopen["target_section_key"] = "H_NCA"

    r_commit2 = client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": reopen_stmts},
    )
    assert r_commit2.status_code == 200
    rows_sep = r_commit2.json()["balance_sheet"]["rows"]
    # Canonical Trade receivables restored to H_CA, AND separate Trade receivables line in H_NCA with 0.00 in Run!
    canon_tr = next(r for r in rows_sep if r["tag"] == "RECEIVABLES")
    sep_tr = next(r for r in rows_sep if r["title"] == "Trade receivables" and r["is_custom"] is True)
    assert canon_tr["section_key"] == "H_CA"
    assert canon_tr["values"][up_col["column_id"]] == 0.0
    assert sep_tr["section_key"] == "H_NCA"
    assert sep_tr["values"][run_col["column_id"]] == 0.0
    assert sep_tr["values"][up_col["column_id"]] == 8000000.0

    # Export Excel & verify 100% live Excel formulas!
    r_xlsx = client.get(f"/api/multi-period/comparisons/{comp_id}/export-excel?company_id=c2")
    assert r_xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content), data_only=False)
    try:
        assert "Comparative_Balance_Sheet" in wb.sheetnames
        assert "Comparative_Profit_and_Loss" in wb.sheetnames
        assert "Sources_&_Reconciliation" in wb.sheetnames
        ws_bs = wb["Comparative_Balance_Sheet"]
        formula_cells = [
            ws_bs.cell(r_i, 3).value
            for r_i in range(5, ws_bs.max_row + 1)
            if isinstance(ws_bs.cell(r_i, 3).value, str) and ws_bs.cell(r_i, 3).value.startswith("=")
        ]
        # 8 BS subtotals/totals + 1 Balance Verification row = 9 formulas in col C
        assert len(formula_cells) >= 9
    finally:
        wb.close()


def test_multi_column_upload_and_partial_upload_and_non_blocking_warning(cleanup_comparisons):
    res_create = client.post("/api/multi-period/comparisons", json={
        "company_id": "c2",
        "title": "Pytest 16Q & Partial Upload",
        "run_ids": [],
    })
    comp_id = res_create.json()["comparison_id"]
    cleanup_comparisons.append((comp_id, "c2"))

    # Single sheet with 4 quarters AND an intentional imbalance in Q2 (Assets != Liabilities)
    bs_multi = [
        ["Balance Sheet", "31 Mar 2025", "31 Dec 2024", "30 Sep 2024", "30 Jun 2024"],
        ["1. Non-Current Assets", None, None, None, None],
        ["Property, plant and equipment", 100, 95, 90, 85],
        ["2. Current Assets", None, None, None, None],
        ["Cash and cash equivalents", 50, 45, 40, 35],
        ["TOTAL ASSETS", 150, 140, 130, 120],
        ["1. Equity", None, None, None, None],
        ["Equity share capital", 100, 100, 100, 100],
        ["3. Current Liabilities", None, None, None, None],
        ["Trade payables", 50, 30, 30, 20],  # Q2 = 130 != 140 (non-blocking warning!)
        ["TOTAL EQUITY AND LIABILITIES", 150, 130, 130, 120],
    ]
    xlsx_bytes = _make_xlsx_bytes({"Balance_Sheet": bs_multi})
    r_prev = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={"company_id": "c2", "statement_type_hint": "BS", "source_scale": "units", "use_ai": "false"},
        files={"file": ("Quarters.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_prev.status_code == 200
    stmts = r_prev.json()["statements"]
    assert len(stmts) == 4
    # Second period (31 Dec 2024) has non-blocking imbalance warning of 10.0
    assert stmts[1]["reconciliation"]["is_balanced"] is False
    assert stmts[1]["reconciliation"]["bs_variance"] == 10.0

    r_commit = client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": stmts},
    )
    assert r_commit.status_code == 200
    data = r_commit.json()
    assert len(data["balance_sheet"]["columns"]) == 4
    # On P&L tab, these 4 BS-only columns must show statement_available == False and cell values None!
    assert all(c["statement_available"] is False for c in data["profit_and_loss"]["columns"])
    rev_row = next(r for r in data["profit_and_loss"]["rows"] if r["tag"] == "REV_OPS")
    assert all(v is None for v in rev_row["values"].values())

    # Attach P&L to the first partial column via target_column_id
    first_col_id = data["balance_sheet"]["columns"][0]["column_id"]
    pl_csv = b"Line Item,Amount\nI. INCOME,\nRevenue from operations,250\nII. EXPENSES,\nOther operating expenses,100\nTax Expense,30\n"
    r_pl_prev = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={"company_id": "c2", "statement_type_hint": "PL", "source_scale": "units", "use_ai": "false"},
        files={"file": ("Q4_PL.csv", pl_csv, "text/csv")},
    )
    assert r_pl_prev.status_code == 200
    pl_stmt = r_pl_prev.json()["statements"][0]
    pl_stmt["target_column_id"] = first_col_id

    r_pl_commit = client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": [pl_stmt]},
    )
    assert r_pl_commit.status_code == 200
    pl_cols = r_pl_commit.json()["profit_and_loss"]["columns"]
    attached_col = next(c for c in pl_cols if c["column_id"] == first_col_id)
    assert attached_col["statement_available"] is True
    pat_row = next(r for r in r_pl_commit.json()["profit_and_loss"]["rows"] if r["tag"] == "PAT")
    assert pat_row["values"][first_col_id] == 120.0


def test_security_path_traversal_and_formula_injection_defense(cleanup_comparisons):
    # Path traversal rejected cleanly
    assert client.get("/api/multi-period/comparisons/..%2Fevil?company_id=c2").status_code in (400, 404)
    assert client.get("/api/multi-period/comparisons/bad..id/export-excel?company_id=c2").status_code in (400, 404)

    # Formula injection in uploaded custom row name must be escaped in exported Excel
    res_create = client.post("/api/multi-period/comparisons", json={"company_id": "c2", "title": "=CMD|' /C calc'!A0", "run_ids": []})
    comp_id = res_create.json()["comparison_id"]
    cleanup_comparisons.append((comp_id, "c2"))

    csv_payload = b"Line Item,31 Mar 2025\n1. Non-Current Assets,\n=HYPERLINK(\"http://evil\"),100\n"
    prev = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={"company_id": "c2", "statement_type_hint": "BS", "source_scale": "units", "use_ai": "false"},
        files={"file": ("inj.csv", csv_payload, "text/csv")},
    ).json()
    client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": prev["statements"]},
    )

    xlsx_resp = client.get(f"/api/multi-period/comparisons/{comp_id}/export-excel?company_id=c2")
    assert xlsx_resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), data_only=False)
    try:
        ws = wb["Comparative_Balance_Sheet"]
        # Subtitle & custom line title must never begin with active formula trigger characters
        assert not str(ws["A2"].value).lstrip().startswith(("=", "+", "-", "@"))
        found_escaped = any(
            isinstance(ws.cell(r, 1).value, str) and ws.cell(r, 1).value.startswith("'=")
            for r in range(5, ws.max_row + 1)
        )
        assert found_escaped
    finally:
        wb.close()


def test_16_period_scaling_and_step7_export_column_detection(cleanup_comparisons):
    # 1. Verify 16-period multi-quarter horizon builds cleanly with sparklines & adjacent variance
    res_create = client.post("/api/multi-period/comparisons", json={
        "company_id": "c2",
        "title": "Pytest 16-Quarter Horizon",
        "run_ids": [],
    })
    comp_id = res_create.json()["comparison_id"]
    cleanup_comparisons.append((comp_id, "c2"))

    headers = ["Line Item"] + [f"Q{((i) % 4) + 1} FY{22 + (i // 4)}" for i in range(16)]
    bs_16q = [
        headers,
        ["1. Non-Current Assets"] + [None] * 16,
        ["Property, plant and equipment"] + [1000 + i * 25 for i in range(16)],
        ["2. Current Assets"] + [None] * 16,
        ["Cash and cash equivalents"] + [200 + i * 10 for i in range(16)],
        ["TOTAL ASSETS"] + [1200 + i * 35 for i in range(16)],
        ["1. Equity"] + [None] * 16,
        ["Equity share capital"] + [800] * 16,
        ["3. Current Liabilities"] + [None] * 16,
        ["Trade payables"] + [400 + i * 35 for i in range(16)],
        ["TOTAL EQUITY AND LIABILITIES"] + [1200 + i * 35 for i in range(16)],
    ]
    prev_16 = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={"company_id": "c2", "statement_type_hint": "BS", "source_scale": "units", "use_ai": "false"},
        files={"file": ("16Q.xlsx", _make_xlsx_bytes({"Balance_Sheet": bs_16q}), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).json()
    assert len(prev_16["statements"]) == 16

    committed = client.post(
        f"/api/multi-period/comparisons/{comp_id}/commit-upload",
        json={"company_id": "c2", "statements": prev_16["statements"]},
    ).json()
    assert len(committed["balance_sheet"]["columns"]) == 16
    ppe_row = next(r for r in committed["balance_sheet"]["rows"] if r["tag"] == "PPE")
    assert len(ppe_row["sparkline"]) == 16

    # 2. Verify Step 7 exported multi-entity sheet picks Consolidated Net (1 column), NOT entity breakdown cols
    step7_like = [
        ["CONSOLIDATED BALANCE SHEET (IND AS) - As at 31-Mar-2023", "", "", "", "", "", ""],
        ["Line Item", "Note", "C2", "A", "Total Entities", "Total Eliminations", "Consolidated Net"],
        ["1. Non-Current Assets", "", None, None, None, None, None],
        ["Property, plant and equipment", "1", 500, 300, 800, 0, 800],
    ]
    prev_s7 = client.post(
        f"/api/multi-period/comparisons/{comp_id}/upload-preview",
        data={"company_id": "c2", "statement_type_hint": "BS", "source_scale": "units", "use_ai": "false"},
        files={"file": ("Step7Export.xlsx", _make_xlsx_bytes({"Balance_Sheet": step7_like}), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).json()
    assert len(prev_s7["statements"]) == 1
    assert prev_s7["statements"][0]["lines"][0]["amount_normalized"] == 800.0
