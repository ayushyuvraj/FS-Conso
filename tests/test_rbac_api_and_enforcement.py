"""End-to-End FastAPI RBAC Security, IDOR & Stakeholder Matrix Tests."""

from fastapi.testclient import TestClient
import pytest

from fs_conso.core.company_manager import company_manager
from fs_conso.core.rbac_manager import SESSION_COOKIE_NAME, rbac_manager
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.web import app as web_app


def _make_unauth_client() -> TestClient:
    c = TestClient(web_app.app, cookies={})
    c.cookies.clear()
    return c


def test_fail_closed_unauthenticated_and_csrf_guards():
    client = _make_unauth_client()
    for method, path in [
        ("GET", "/api/status"),
        ("GET", "/api/companies"),
        ("GET", "/api/dashboards"),
        ("GET", "/api/multi-period/comparisons"),
        ("GET", "/api/copilot/settings"),
        ("GET", "/api/rbac/users"),
        ("POST", "/api/runs/create"),
    ]:
        res = client.request(method, path)
        assert res.status_code == 401, f"Expected 401 on unauthenticated {method} {path}, got {res.status_code}"

    # Tampered cookie fails closed with 401
    client.cookies.set(SESSION_COOKIE_NAME, "fake_sid.bad_sig")
    assert client.get("/api/companies").status_code == 401

    # Cross-site Sec-Fetch-Site header blocked with 403 on mutating requests
    cfo_client = TestClient(web_app.app)
    res_csrf = cfo_client.post(
        "/api/companies/switch",
        json={"company_id": "c1"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert res_csrf.status_code == 403


def test_company_scoped_personas_idor_instant_revocation_and_preview():
    cfo_client = TestClient(web_app.app)

    # Ensure two distinct companies exist
    coa = ChartOfAccounts(
        items={
            "1000": COAItem(account_code="1000", account_name="Cash", classification=AccountClassification.ASSET, level=0)
        }
    )
    comp_a = company_manager.create_or_update_profile(
        company_name="RBAC Alpha Co",
        company_code="RALPHA",
        reporting_currency="INR",
        subsidiaries=[],
        coa=coa,
    )
    comp_b = company_manager.create_or_update_profile(
        company_name="RBAC Beta Co",
        company_code="RBETA",
        reporting_currency="USD",
        subsidiaries=[],
        coa=coa,
    )
    cid_a = comp_a["company_id"]
    cid_b = comp_b["company_id"]

    # 1. CFO creates a Step-1 Upload-Only persona on Alpha (Step 1 ON, everything else OFF except upload)
    res_p1 = cfo_client.post(
        f"/api/rbac/companies/{cid_a}/personas",
        json={
            "name": "Step1 Uploader Only",
            "permissions": {
                "pipeline": True,
                "pipeline.view": True,
                "pipeline.run_lifecycle": True,
                "pipeline.step_1": True,
                "pipeline.step_1.upload": True,
                "pipeline.step_1.view": False,
                "pipeline.step_1.reset": False,
                "pipeline.step_1.consolidate": False,
            },
        },
    )
    assert res_p1.status_code == 200
    p_upload_id = res_p1.json()["persona"]["persona_id"]

    # 2. CFO creates a Statutory Auditor persona on Alpha
    res_p2 = cfo_client.post(
        f"/api/rbac/companies/{cid_a}/personas",
        json={"name": "Alpha Auditor", "preset_id": "auditor"},
    )
    assert res_p2.status_code == 200
    p_audit_id = res_p2.json()["persona"]["persona_id"]

    # 3. CFO creates user bound ONLY to Alpha -> Step1 Uploader Only
    res_usr = cfo_client.post(
        "/api/rbac/users",
        json={
            "username": "uploader_a",
            "password": "UploaderPass!1",
            "display_name": "Alpha Uploader",
            "is_master_controller": False,
            "assignments": [{"company_id": cid_a, "persona_id": p_upload_id}],
        },
    )
    assert res_usr.status_code == 200
    uid_a = res_usr.json()["user"]["user_id"]

    # 4. Sign in as uploader_a in an independent unauth TestClient
    user_client = _make_unauth_client()
    login_res = user_client.post("/api/auth/login", json={"identifier": "uploader_a", "password": "UploaderPass!1"})
    assert login_res.status_code == 200
    auth_data = login_res.json()
    assert auth_data["authenticated"] is True
    assert [c["company_id"] for c in auth_data["allowed_companies"]] == [cid_a]

    # Permitted: list companies (filtered strictly to Alpha) & launcher mode
    comps_resp = user_client.get("/api/companies").json()["companies"]
    assert [c["company_id"] for c in comps_resp] == [cid_a]

    # Redacted API key on /api/status since settings.ai_engine is False
    status_resp = user_client.get("/api/status").json()
    assert status_resp["masked_api_key"] == "[RESTRICTED]"

    # Denied: IDOR into Beta, Dashboards, Copilot, Audit, RBAC Users, Consolidate, Reset, Settings AI
    assert user_client.post("/api/companies/switch", json={"company_id": cid_b}).status_code == 403
    assert user_client.get("/api/dashboards").status_code == 403
    assert user_client.get("/api/copilot/settings").status_code == 403
    assert user_client.get("/api/rbac/users").status_code == 403
    assert user_client.post("/api/run-pipeline").status_code == 403
    assert user_client.post("/api/reset-baseline").status_code == 403
    assert user_client.post("/api/settings", json={"ai_confidence_threshold": 0.5}).status_code == 403
    assert user_client.delete(f"/api/companies/{cid_a}").status_code == 403

    # 5. Instant Permission Update (no re-login required!): CFO switches uploader_a's persona to disabled Step 1
    upd_res = cfo_client.put(
        f"/api/rbac/companies/{cid_a}/personas/{p_upload_id}",
        json={"permissions": {"pipeline": True, "pipeline.view": True, "pipeline.step_1": False, "pipeline.step_1.upload": True}},
    )
    assert upd_res.status_code == 200
    # Immediately reflected: step_1.upload is now False -> 403 on upload-batch!
    assert user_client.post("/api/upload-batch").status_code == 403

    # 6. CFO Live Preview as Alpha Auditor -> restricted to Alpha & Auditor rights, then exits cleanly
    # Use a dedicated temporary CFO user/session so rotating preview doesn't invalidate conftest's shared session cookie
    tmp_cfo = cfo_client.post(
        "/api/rbac/users",
        json={
            "username": "preview_cfo_tester",
            "email": "preview_cfo@example.com",
            "display_name": "Preview CFO Tester",
            "password": "PreviewCfoPassword#2026!",
            "is_master_controller": True,
            "assignments": [],
        },
    )
    assert tmp_cfo.status_code == 200
    tmp_cfo_uid = tmp_cfo.json()["user"]["user_id"]
    preview_client = _make_unauth_client()
    assert preview_client.post(
        "/api/auth/login",
        json={"identifier": "preview_cfo_tester", "password": "PreviewCfoPassword#2026!"},
    ).status_code == 200

    prev_on = preview_client.post("/api/rbac/preview", json={"company_id": cid_a, "persona_id": p_audit_id})
    assert prev_on.status_code == 200
    assert prev_on.json()["preview"]["active"] is True
    assert preview_client.get("/api/rbac/users").status_code == 403  # Suspended during preview
    assert preview_client.get("/api/dashboards/data?scope=PORTFOLIO").status_code == 403
    assert preview_client.get("/api/runs").status_code == 200  # Audit.view allowed for Auditor

    prev_off = preview_client.post("/api/rbac/preview", json={"clear": True})
    assert prev_off.status_code == 200
    assert prev_off.json()["preview"]["active"] is False
    assert preview_client.get("/api/rbac/users").status_code == 200

    # Verify ACCESS_DENIED events were captured in RBAC audit log
    log_res = cfo_client.get("/api/rbac/audit-log?action=ACCESS_DENIED")
    assert log_res.status_code == 200
    assert len(log_res.json()["events"]) >= 5

    # Clean up test users & companies
    assert cfo_client.delete(f"/api/rbac/users/{tmp_cfo_uid}").status_code == 200
    assert cfo_client.delete(f"/api/rbac/users/{uid_a}").status_code == 200
    assert cfo_client.delete(f"/api/companies/{cid_a}").status_code == 200
    assert cfo_client.delete(f"/api/companies/{cid_b}").status_code == 200


def test_security_idor_and_privilege_escalation_defenses():
    """Verifies hardened multi-tenant IDOR, Step 6 write gating, CSRF origin/port, and fail-closed preview defenses."""
    cfo_client = TestClient(web_app.app)
    coa = ChartOfAccounts(
        items={
            "1000": COAItem(account_code="1000", account_name="Cash", classification=AccountClassification.ASSET, level=0)
        }
    )
    comp_a = company_manager.create_or_update_profile(
        company_name="Sec Guard Alpha",
        company_code="SECA",
        reporting_currency="INR",
        subsidiaries=[],
        coa=coa,
    )
    comp_b = company_manager.create_or_update_profile(
        company_name="Sec Guard Beta",
        company_code="SECB",
        reporting_currency="USD",
        subsidiaries=[],
        coa=coa,
    )
    cid_a = comp_a["company_id"]
    cid_b = comp_b["company_id"]

    # Create persona on Alpha: Auditor + Portfolio + Copilot + Companies Create (NO companies.edit, NO step_6.journal_entries)
    p_sec = cfo_client.post(
        f"/api/rbac/companies/{cid_a}/personas",
        json={
            "name": "Scoped Auditor + Copilot",
            "permissions": {
                "dashboards": True,
                "dashboards.view": True,
                "dashboards.portfolio": True,
                "companies": True,
                "companies.view": True,
                "companies.create": True,
                "pipeline": True,
                "pipeline.view": True,
                "pipeline.step_6": True,
                "pipeline.step_6.view": True,
                "settings": True,
                "settings.copilot": True,
            },
        },
    )
    assert p_sec.status_code == 200
    p_sec_id = p_sec.json()["persona"]["persona_id"]

    u_res = cfo_client.post(
        "/api/rbac/users",
        json={
            "username": "sec_auditor_a",
            "password": "SecAuditorPass!1",
            "display_name": "Sec Auditor A",
            "is_master_controller": False,
            "assignments": [{"company_id": cid_a, "persona_id": p_sec_id}],
        },
    )
    assert u_res.status_code == 200
    uid_sec = u_res.json()["user"]["user_id"]

    user_client = _make_unauth_client()
    assert user_client.post(
        "/api/auth/login", json={"identifier": "sec_auditor_a", "password": "SecAuditorPass!1"}
    ).status_code == 200

    # 1. POST /api/step6/journal-entries MUST return 403 for read-only step_6.view user
    assert user_client.post(
        "/api/step6/journal-entries",
        json={
            "entry_type": "TRANSACTIONAL",
            "entity_scope": "GROUP",
            "rationale": "Unauthorized test entry",
            "lines": [],
        },
    ).status_code == 403

    # Ensure copilot is enabled for this test (restored after) so observe() enforces company IDOR
    prev_copilot = cfo_client.get("/api/copilot/settings").json()
    cfo_client.post("/api/copilot/settings", json={"enabled": True})
    try:
        # 2. Cross-tenant Copilot observe against Beta must fail closed with 403
        assert user_client.post(
            "/api/copilot/observe",
            json={"screen": "COMPANIES", "company_id": cid_b},
        ).status_code == 403
    finally:
        cfo_client.post("/api/copilot/settings", json={"enabled": bool(prev_copilot.get("enabled", True))})

    # 3. Portfolio dashboard must only expose Beta? NO - strictly Alpha only!
    port_res = user_client.get("/api/dashboards/data?scope=PORTFOLIO")
    assert port_res.status_code == 200
    port_cids = [c["company_id"] for c in port_res.json().get("clients", [])]
    assert cid_a in port_cids and cid_b not in port_cids

    # 4. CSRF guards: Origin null, cross-port origin, and forged X-CSRF-Token must all 403
    assert user_client.post(
        "/api/companies/switch",
        json={"company_id": cid_a},
        headers={"Origin": "null"},
    ).status_code == 403
    assert user_client.post(
        "/api/companies/switch",
        json={"company_id": cid_a},
        headers={"Origin": "http://localhost:3000"},
    ).status_code == 403
    assert user_client.post(
        "/api/companies/switch",
        json={"company_id": cid_a},
        headers={"X-CSRF-Token": "forged_bad_token"},
    ).status_code == 403

    # 5. import-master cannot overwrite existing unauthorized company Beta
    assert user_client.post(
        "/api/companies/import-master",
        data={"company_id": cid_b, "company_name": "Hacked Beta"},
        files={"file": ("conso.xlsx", b"PK\x03\x04dummy", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).status_code == 403

    # 6. Deleted persona while in CFO preview must stay fail-closed (never escalate back to CFO!)
    tmp_cfo2 = cfo_client.post(
        "/api/rbac/users",
        json={
            "username": "preview_failclosed_cfo",
            "password": "PreviewFailClosed!1",
            "display_name": "Preview FailClosed CFO",
            "is_master_controller": True,
            "assignments": [],
        },
    )
    assert tmp_cfo2.status_code == 200
    tmp_uid2 = tmp_cfo2.json()["user"]["user_id"]
    p_del = cfo_client.post(
        f"/api/rbac/companies/{cid_a}/personas",
        json={"name": "Ephemeral Preview Persona", "preset_id": "viewer"},
    )
    assert p_del.status_code == 200
    p_del_id = p_del.json()["persona"]["persona_id"]

    pc = _make_unauth_client()
    assert pc.post("/api/auth/login", json={"identifier": "preview_failclosed_cfo", "password": "PreviewFailClosed!1"}).status_code == 200
    assert pc.post("/api/rbac/preview", json={"company_id": cid_a, "persona_id": p_del_id}).status_code == 200
    # CFO deletes the previewed persona mid-flight
    assert cfo_client.delete(f"/api/rbac/companies/{cid_a}/personas/{p_del_id}").status_code == 200
    # Preview client MUST remain fail-closed (no CFO access, no dashboard access) until exiting preview!
    assert pc.get("/api/rbac/users").status_code == 403
    assert pc.get("/api/companies").status_code == 403
    assert pc.post("/api/rbac/preview", json={"clear": True}).status_code == 200
    assert pc.get("/api/rbac/users").status_code == 200

    # Clean up
    assert cfo_client.delete(f"/api/rbac/users/{tmp_uid2}").status_code == 200
    assert cfo_client.delete(f"/api/rbac/users/{uid_sec}").status_code == 200
    assert cfo_client.delete(f"/api/companies/{cid_a}").status_code == 200
    assert cfo_client.delete(f"/api/companies/{cid_b}").status_code == 200


def test_user_profile_avatar_upload_validation_and_removal():
    """Verifies profile photo magic-byte validation, IDOR guard, and removal under /api/auth/avatar."""
    unauth = _make_unauth_client()
    tiny_png = (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
        b"\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    assert unauth.post("/api/auth/avatar", files={"file": ("a.png", tiny_png, "image/png")}).status_code == 401

    cfo_client = TestClient(web_app.app)
    # Reject spoofed SVG / script payload
    bad = cfo_client.post("/api/auth/avatar", files={"file": ("xss.svg", b"<svg onload=alert(1)>", "image/svg+xml")})
    assert bad.status_code == 400

    # Reject >2MB payload
    oversized = cfo_client.post(
        "/api/auth/avatar",
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + (b"\x00" * (2 * 1024 * 1024 + 10)), "image/png")},
    )
    assert oversized.status_code == 400

    # Upload valid PNG avatar
    up = cfo_client.post("/api/auth/avatar", files={"file": ("avatar.png", tiny_png, "image/png")})
    assert up.status_code == 200
    u_info = up.json()["user"]
    assert u_info["avatar_url"] and u_info["avatar_url"].startswith("/api/auth/avatar/")

    img_res = cfo_client.get(u_info["avatar_url"])
    assert img_res.status_code == 200
    assert img_res.content == tiny_png
    assert img_res.headers.get("content-type", "").startswith("image/png")

    # Delete avatar restores null avatar_url & 404 on fetch
    rm_res = cfo_client.delete("/api/auth/avatar")
    assert rm_res.status_code == 200
    assert rm_res.json()["user"]["avatar_url"] is None
    assert cfo_client.get(f"/api/auth/avatar/{u_info['user_id']}").status_code == 404
