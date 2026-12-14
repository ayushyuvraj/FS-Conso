"""Unit & Edge-Case Tests for Hierarchical RBAC Catalog & RBACManager."""

from pathlib import Path
import pytest

from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.rbac_catalog import (
    build_permission_tree,
    build_preset_permissions,
    get_all_permission_keys,
    normalize_permissions_map,
    resolve_effective_permissions,
)
from fs_conso.core.rbac_manager import RBACManager
from fs_conso.core.step_registry import PIPELINE_STEPS, PipelineStep, step_registry
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem


def _seed_two_companies(tmp_path: Path):
    ws_dir = tmp_path / "workspaces"
    cm = CompanyManager(workspaces_dir=ws_dir)
    coa = ChartOfAccounts(
        items={
            "1000": COAItem(account_code="1000", account_name="Cash", classification=AccountClassification.ASSET, level=0)
        }
    )
    c1 = cm.create_or_update_profile(
        company_name="Alpha Corp",
        company_code="ALPHA",
        reporting_currency="INR",
        subsidiaries=[],
        coa=coa,
    )
    c2 = cm.create_or_update_profile(
        company_name="Beta Holdings",
        company_code="BETA",
        reporting_currency="USD",
        subsidiaries=[],
        coa=coa,
    )
    rm = RBACManager(rbac_dir=tmp_path / "_rbac", company_mgr=cm)
    return cm, rm, c1["company_id"], c2["company_id"]


def test_hierarchical_parent_off_forces_all_descendants_off():
    # Even if child toggles are passed True, disabling parent Step 1 or Pipeline forces them False
    raw = {
        "pipeline": True,
        "pipeline.step_1": False,
        "pipeline.step_1.view": True,
        "pipeline.step_1.upload": True,
        "pipeline.step_1.consolidate": True,
        "__malicious_injected_key__": True,
    }
    norm = normalize_permissions_map(raw)
    assert norm["pipeline"] is True
    assert norm["pipeline.step_1"] is False
    assert norm["pipeline.step_1.view"] is False
    assert norm["pipeline.step_1.upload"] is False
    assert norm["pipeline.step_1.consolidate"] is False
    assert "__malicious_injected_key__" not in norm

    # Disabling top-level `pipeline` disables EVERY step and facility beneath it
    raw2 = {
        "pipeline": False,
        "pipeline.step_1": True,
        "pipeline.step_1.upload": True,
        "pipeline.step_7": True,
        "pipeline.step_7.export": True,
    }
    norm2 = normalize_permissions_map(raw2)
    assert all(v is False for k, v in norm2.items() if k.startswith("pipeline"))


def test_enable_parent_clear_all_inside_and_hand_pick_one_facility():
    # User enables Pipeline & Step 1, disables everything inside, then manually picks ONLY Upload
    raw = {
        "pipeline": True,
        "pipeline.view": False,
        "pipeline.run_lifecycle": False,
        "pipeline.step_1": True,
        "pipeline.step_1.view": False,
        "pipeline.step_1.upload": True,
        "pipeline.step_1.review_approve": False,
        "pipeline.step_1.reset": False,
        "pipeline.step_1.consolidate": False,
    }
    norm = normalize_permissions_map(raw)
    assert norm["pipeline"] is True
    assert norm["pipeline.step_1"] is True
    assert norm["pipeline.step_1.upload"] is True
    assert norm["pipeline.step_1.view"] is False
    assert norm["pipeline.step_1.reset"] is False
    assert norm["pipeline.step_1.consolidate"] is False


def test_master_controller_vs_preview_effective_resolution():
    master_perms = resolve_effective_permissions(is_master_controller=True, is_preview_active=False)
    assert master_perms["rbac.manage"] is True
    assert all(master_perms[k] is True for k in get_all_permission_keys())

    # When CFO previews a restricted persona, rbac.manage and denied facilities drop to False
    viewer = build_preset_permissions("viewer")
    preview_perms = resolve_effective_permissions(is_master_controller=True, persona_permissions=viewer, is_preview_active=True)
    assert preview_perms["rbac.manage"] is False
    assert preview_perms["dashboards.view"] is True
    assert preview_perms["companies.delete"] is False
    assert preview_perms["pipeline.step_1.upload"] is False


def test_dynamic_step_registry_extension_inherits_rbac_tree():
    orig_len = len(PIPELINE_STEPS)
    try:
        step_registry.register_step(
            PipelineStep(
                step_number=8,
                step_id="xbrl_filing",
                name="XBRL Filing",
                description="Statutory XBRL Tagging",
                node_id="xbrl",
                agent_role="XBRLAgent",
            )
        )
        keys = set(get_all_permission_keys())
        assert "pipeline.step_8" in keys
        assert "pipeline.step_8.view" in keys
        assert "pipeline.step_8.execute" in keys
    finally:
        PIPELINE_STEPS[:] = PIPELINE_STEPS[:orig_len]


def test_rbac_manager_password_cookie_and_last_cfo_protection(tmp_path):
    cm, rm, c1_id, c2_id = _seed_two_companies(tmp_path)

    assert rm.has_master_controller() is False
    cfo = rm.setup_master_controller(username="cfo_admin", password="StrongPassword!1", display_name="Chief Controller")
    assert rm.has_master_controller() is True

    with pytest.raises(PermissionError):
        rm.setup_master_controller(username="cfo2", password="StrongPassword!2")

    acct, rec, cookie_val = rm.authenticate_and_create_session("cfo_admin", "StrongPassword!1")
    assert acct.user_id == cfo.user_id
    assert rm.verify_session_cookie(cookie_val) == rec.session_id
    # Tampered signature must fail closed
    assert rm.verify_session_cookie(cookie_val[:-2] + "00") is None

    # Cannot demote, deactivate, or delete the last active CFO
    with pytest.raises(ValueError):
        rm.update_user(cfo.user_id, is_master_controller=False)
    with pytest.raises(ValueError):
        rm.update_user(cfo.user_id, is_active=False)
    with pytest.raises(ValueError):
        rm.delete_user(cfo.user_id)

    # Company-scoped personas stay strictly isolated
    p1 = rm.create_company_persona(c1_id, "Alpha Preparer", preset_id="preparer")
    p2 = rm.create_company_persona(c2_id, "Beta Viewer", preset_id="viewer")
    assert len(rm.list_company_personas(c1_id)) == 1
    assert len(rm.list_company_personas(c2_id)) == 1

    # User assigned to Alpha only
    u = rm.create_user(
        username="alpha_user",
        password="AlphaUser!99",
        display_name="Alpha User",
        assignments=[{"company_id": c1_id, "persona_id": p1.persona_id}],
    )
    _, _, u_cookie = rm.authenticate_and_create_session("alpha_user", "AlphaUser!99")
    ctx = rm.resolve_auth_context(u_cookie)
    assert ctx is not None
    assert ctx.allowed_company_ids == [c1_id]
    assert ctx.effective_permissions["pipeline.step_1.upload"] is True
    assert ctx.effective_permissions["companies.delete"] is False

    # Deleting Alpha cleans up stale bindings from alpha_user
    cm.delete_company(c1_id)
    rm.cleanup_deleted_company_bindings(c1_id)
    ctx_after = rm.resolve_auth_context(u_cookie)
    assert ctx_after is not None
    assert ctx_after.allowed_company_ids == []
    assert ctx_after.effective_permissions["pipeline.step_1.upload"] is False
