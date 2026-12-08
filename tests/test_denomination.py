"""Tests for multi-denomination presentation scaling, normalization, and persistence."""

import pytest
from fastapi.testclient import TestClient
from fs_conso.web.app import app
from fs_conso.models.denomination import (
    Denomination,
    DENOMINATION_METADATA,
    normalize_denomination,
    get_denomination_factor,
    get_denomination_label,
    get_denomination_choices,
)
from fs_conso.core.run_manager import run_manager
from fs_conso.core.company_manager import company_manager


@pytest.fixture
def client():
    return TestClient(app)


def test_denomination_normalization():
    assert normalize_denomination(None) == "units"
    assert normalize_denomination("") == "units"
    assert normalize_denomination("units") == "units"
    assert normalize_denomination("absolute") == "units"
    assert normalize_denomination("RAW") == "units"
    assert normalize_denomination("tens") == "tens"
    assert normalize_denomination("10") == "tens"
    assert normalize_denomination("hundreds") == "hundreds"
    assert normalize_denomination("thousand") == "thousand"
    assert normalize_denomination("thousands") == "thousand"
    assert normalize_denomination("1k") == "thousand"
    assert normalize_denomination("ten_thousand") == "ten_thousand"
    assert normalize_denomination("ten thousands") == "ten_thousand"
    assert normalize_denomination("lakh") == "lakh"
    assert normalize_denomination("lakhs") == "lakh"
    assert normalize_denomination("million") == "million"
    assert normalize_denomination("millions") == "million"
    assert normalize_denomination("mn") == "million"
    assert normalize_denomination("crore") == "crore"
    assert normalize_denomination("crores") == "crore"
    assert normalize_denomination("cr") == "crore"
    assert normalize_denomination("ten_crores") == "ten_crores"
    assert normalize_denomination("ten crores") == "ten_crores"
    assert normalize_denomination("10cr") == "ten_crores"


def test_denomination_factors():
    assert get_denomination_factor("units") == 1.0
    assert get_denomination_factor("tens") == 10.0
    assert get_denomination_factor("hundreds") == 100.0
    assert get_denomination_factor("thousand") == 1000.0
    assert get_denomination_factor("ten_thousand") == 10000.0
    assert get_denomination_factor("lakh") == 100000.0
    assert get_denomination_factor("million") == 1000000.0
    assert get_denomination_factor("crore") == 10000000.0
    assert get_denomination_factor("ten_crores") == 100000000.0


def test_denomination_choices_structure():
    choices = get_denomination_choices()
    assert len(choices) == 9
    assert choices[0]["key"] == "units"
    assert choices[0]["is_default"] is True
    assert choices[0]["factor"] == 1.0
    keys = [c["key"] for c in choices]
    assert keys == [
        "units", "tens", "hundreds", "thousand",
        "ten_thousand", "lakh", "million", "crore", "ten_crores"
    ]


def test_run_creation_with_denomination(client):
    companies = company_manager.list_companies()
    if not companies:
        pytest.skip("No companies available for run creation test")
    comp_id = companies[0]["company_id"]

    # 1. Create run with 'million'
    import uuid
    res = client.post("/api/runs/create", json={
        "company_id": comp_id,
        "run_date": "2025-03-31",
        "run_name": f"Denom Million {uuid.uuid4().hex[:6]}",
        "denomination": "million"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    run_rec = data["run"]
    assert run_rec["denomination"] == "million"
    assert run_rec["denomination_factor"] == 1000000.0
    assert "Million" in run_rec["denomination_label"]

    # 2. Check /api/status returns denomination
    st_res = client.get("/api/status")
    assert st_res.status_code == 200
    st_data = st_res.json()
    assert st_data["denomination"] == "million"
    assert st_data["denomination_factor"] == 1000000.0

    # 3. Switch denomination to 'crore'
    switch_res = client.post("/api/runs/denomination", json={
        "denomination": "crore"
    })
    assert switch_res.status_code == 200
    sw_data = switch_res.json()
    assert sw_data["success"] is True
    assert sw_data["denomination"] == "crore"
    assert sw_data["denomination_factor"] == 10000000.0

    # 4. Verify /api/pipeline-data reflects switched denomination
    pipe_res = client.get("/api/pipeline-data")
    assert pipe_res.status_code == 200
    p_data = pipe_res.json()
    assert p_data["denomination"] == "crore"
    assert p_data["denomination_factor"] == 10000000.0
