"""Verification tests for Vercel serverless storage, auth gate, and entrypoint readiness."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from fastapi.testclient import TestClient

from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.disclosure_manager import DisclosureManager
from fs_conso.core.multi_period_manager import MultiPeriodManager
from fs_conso.core.run_manager import RunManager
from fs_conso.core.storage import StorageBackend
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.disclosure import DisclosureCell, NoteDisclosureTemplate
from fs_conso.web import auth as auth_mod
from fs_conso.web.app import app


class _FakeCursor:
    def __init__(self, store: Dict[str, Any]):
        self._store = store
        self._rows: List[Tuple[Any, ...]] = []
        self.rowcount = 0

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        q = " ".join(sql.split())
        self._rows = []
        self.rowcount = 0
        if q.startswith("CREATE TABLE"):
            return
        if "INSERT INTO fs_documents" in q:
            ns, cid, dk, data_json = params
            self._store["docs"][(ns, cid, dk)] = json.loads(data_json)
            self.rowcount = 1
        elif "SELECT data FROM fs_documents" in q:
            ns, cid, dk = params
            val = self._store["docs"].get((ns, cid, dk))
            if val is not None:
                self._rows = [(val,)]
        elif "DELETE FROM fs_documents WHERE namespace" in q:
            ns, cid, dk = params
            existed = (ns, cid, dk) in self._store["docs"]
            self._store["docs"].pop((ns, cid, dk), None)
            self.rowcount = 1 if existed else 0
        elif "DELETE FROM fs_documents WHERE company_id" in q:
            (cid,) = params
            keys = [k for k in self._store["docs"] if k[1] == cid]
            for k in keys:
                del self._store["docs"][k]
            self.rowcount = len(keys)
        elif "SELECT company_id, doc_key, data FROM fs_documents WHERE namespace = %s AND company_id = %s" in q:
            ns, cid = params
            self._rows = [
                (k[1], k[2], v)
                for k, v in sorted(self._store["docs"].items())
                if k[0] == ns and k[1] == cid
            ]
        elif "SELECT company_id, doc_key, data FROM fs_documents WHERE namespace = %s" in q:
            (ns,) = params
            self._rows = [
                (k[1], k[2], v)
                for k, v in sorted(self._store["docs"].items())
                if k[0] == ns
            ]
        elif "SELECT DISTINCT company_id FROM fs_documents" in q:
            cids = sorted({k[1] for k in self._store["docs"] if k[0] == "company" and k[2] == "profile"})
            self._rows = [(c,) for c in cids]
        elif "INSERT INTO fs_blobs" in q:
            bkey, content, ctype = params
            self._store["blobs"][bkey] = bytes(content)
            self.rowcount = 1
        elif "SELECT content FROM fs_blobs WHERE blob_key =" in q:
            (bkey,) = params
            val = self._store["blobs"].get(bkey)
            if val is not None:
                self._rows = [(val,)]
        elif "SELECT content FROM fs_blobs WHERE blob_key LIKE" in q:
            (pattern,) = params
            suffix = pattern.lstrip("%").replace("\\_", "_")
            for k, v in self._store["blobs"].items():
                if k.endswith(suffix):
                    self._rows = [(v,)]
                    break
        elif "INSERT INTO fs_sessions" in q:
            sid, payload_json = params
            self._store["sessions"][sid] = json.loads(payload_json)
            self.rowcount = 1
        elif "SELECT payload FROM fs_sessions" in q:
            (sid,) = params
            val = self._store["sessions"].get(sid)
            if val is not None:
                self._rows = [(val,)]

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class _FakeConn:
    def __init__(self, store: Dict[str, Any]):
        self._store = store
        self.autocommit = True

    def cursor(self):
        return _FakeCursor(self._store)

    def close(self):
        pass


class _FakeDriver:
    def __init__(self):
        self.store: Dict[str, Any] = {"docs": {}, "blobs": {}, "sessions": {}}
        self.connect_calls = 0

    def connect(self, **kwargs):
        self.connect_calls += 1
        return _FakeConn(self.store)


def test_vercel_entrypoint_imports():
    import api.index as vercel_entry
    assert vercel_entry.app is app


def test_remote_storage_managers_round_trip(tmp_path):
    drv = _FakeDriver()
    backend = StorageBackend(database_url="postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require", driver=drv)

    cm = CompanyManager(storage=backend)
    assert cm._use_remote is True

    coa = ChartOfAccounts()
    coa.add_item(
        COAItem(
            account_code="120400",
            account_name="Cash & Cash Equivalents",
            level_0_account="Cash & Cash Equivalents",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        )
    )
    summary = cm.create_or_update_profile(
        company_name="Acme Global Holdings",
        company_code="ACME",
        reporting_currency="INR",
        subsidiaries=[],
        coa=coa,
        coa_filename="coa.xlsx",
    )
    assert summary["company_id"] == "acme"
    assert len(cm.list_companies()) == 1
    loaded = cm.get_company("ACME")
    assert loaded is not None
    assert loaded.company_name == "Acme Global Holdings"
    assert "120400" in loaded.group_coa.items

    rm = RunManager(company_mgr=cm)
    run_rec = rm.create_run("acme", "2025-03-31", denomination="lakhs")
    assert rm.get_run(run_rec["run_id"], "acme") is not None
    assert len(rm.list_runs("acme")) == 1

    dm = DisclosureManager(company_mgr=cm)
    tpl = NoteDisclosureTemplate(
        disclosure_id="",
        nomenclature="",
        company_id="acme",
        company_code="ACME",
        statement_type="BS",
        section_path=["Assets"],
        line_item_tag="PPE",
        line_item_title="Property, Plant & Equipment",
        note_number="1",
        rows=[[DisclosureCell(row=0, col=0, value="Particulars", is_header=True, data_type="text")]],
    )
    saved_tpl = dm.save_disclosure("acme", tpl)
    assert saved_tpl.line_item_tag == "PPE"
    assert len(dm.list_company_disclosures("acme")) == 1

    mpm = MultiPeriodManager(company_mgr=cm, run_mgr=rm)
    comp = mpm.create_comparison("acme", title="FY25 Comparison", run_ids=[])
    assert mpm.get_comparison(comp.comparison_id, "acme") is not None
    assert len(mpm.list_comparisons("acme")) == 1

    # Blob + session round-trip
    backend.put_blob("uploads/acme/tb.xlsx", b"excel-bytes")
    assert backend.get_blob("uploads/acme/tb.xlsx") == b"excel-bytes"
    assert backend.find_blob_by_suffix("/tb.xlsx") == b"excel-bytes"

    backend.put_session("sess12345", {"active_company_id": "acme", "is_launcher_active": False})
    assert backend.get_session("sess12345")["active_company_id"] == "acme"

    assert cm.delete_company("acme") is True
    assert cm.list_companies() == []


def test_certified_personnel_auth_gate_shared_and_user_modes(monkeypatch):
    client = TestClient(app)

    # 1. Shared passcode mode
    monkeypatch.setenv("APP_ACCESS_CODE", "KPMG-Conso-2026")
    monkeypatch.delenv("AUTHORIZED_USERS", raising=False)
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret")

    st = client.get("/api/auth/status").json()
    assert st["auth_required"] is True
    assert st["authenticated"] is False

    # Protected API blocked
    assert client.get("/api/companies").status_code == 401
    assert client.post("/api/auth/login", json={"passcode": "wrong"}).status_code == 401

    ok = client.post("/api/auth/login", json={"passcode": "KPMG-Conso-2026"})
    assert ok.status_code == 200
    assert ok.json()["authenticated"] is True
    assert auth_mod.AUTH_COOKIE_NAME in ok.cookies

    # Protected API now accessible
    assert client.get("/api/companies").status_code == 200

    # Logout re-locks
    client.post("/api/auth/logout")
    assert client.get("/api/companies").status_code == 401

    # 2. Per-user allowlist mode
    monkeypatch.delenv("APP_ACCESS_CODE", raising=False)
    monkeypatch.setenv("AUTHORIZED_USERS", json.dumps({"auditor@client.com": "AuditPass99"}))
    st2 = client.get("/api/auth/status").json()
    assert st2["requires_username"] is True

    assert client.post("/api/auth/login", json={"username": "stranger@evil.com", "passcode": "AuditPass99"}).status_code == 401
    ok2 = client.post("/api/auth/login", json={"username": "Auditor@Client.com", "passcode": "AuditPass99"})
    assert ok2.status_code == 200
    assert ok2.json()["user"] == "auditor@client.com"
    assert client.get("/api/companies").status_code == 200
    client.post("/api/auth/logout")
