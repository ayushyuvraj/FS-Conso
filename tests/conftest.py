"""Global pytest workspace isolation to prevent tests from polluting live inputs/workspaces/."""

import shutil
import sys
import tempfile
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fs_conso.config import config
from fs_conso.core.company_manager import company_manager
from fs_conso.core.run_manager import run_manager
from fs_conso.core.multi_period_manager import multi_period_manager
from fs_conso.core.rbac_manager import SESSION_COOKIE_NAME, rbac_manager

import weakref
import httpx
from starlette.testclient import TestClient as _StarletteTestClient

_TEST_CLIENTS: "weakref.WeakSet[_StarletteTestClient]" = weakref.WeakSet()
_TEST_CFO_COOKIE: str = ""
_ORIG_TC_INIT = _StarletteTestClient.__init__
_ORIG_ASYNC_INIT = httpx.AsyncClient.__init__


def _patched_tc_init(self, app, *args, **kwargs):
    _ORIG_TC_INIT(self, app, *args, **kwargs)
    if "cookies" not in kwargs:
        _TEST_CLIENTS.add(self)
        if _TEST_CFO_COOKIE and SESSION_COOKIE_NAME not in self.cookies:
            self.cookies.set(SESSION_COOKIE_NAME, _TEST_CFO_COOKIE)


def _patched_async_init(self, *args, **kwargs):
    _ORIG_ASYNC_INIT(self, *args, **kwargs)
    if "cookies" not in kwargs and _TEST_CFO_COOKIE and SESSION_COOKIE_NAME not in self.cookies:
        self.cookies.set(SESSION_COOKIE_NAME, _TEST_CFO_COOKIE)


_StarletteTestClient.__init__ = _patched_tc_init
httpx.AsyncClient.__init__ = _patched_async_init


@pytest.fixture(scope="session", autouse=True)
def isolate_live_workspaces():
    """Copies company definitions (excluding historical runs/) to a temp dir for all tests."""
    global _TEST_CFO_COOKIE
    orig_ws = company_manager.workspaces_dir
    orig_rbac = rbac_manager.rbac_dir
    tmp_base = ROOT_DIR / ".pytest_tmp"
    tmp_base.mkdir(parents=True, exist_ok=True)
    tmp_ws = Path(tempfile.mkdtemp(prefix="pytest_fs_conso_ws_", dir=str(tmp_base)))
    tmp_rbac = tmp_ws / "_rbac_test"

    if orig_ws.exists():
        for entry in orig_ws.iterdir():
            if entry.is_dir():
                dst = tmp_ws / entry.name
                shutil.copytree(
                    entry,
                    dst,
                    ignore=shutil.ignore_patterns("runs", "multi_period", "*.tmp"),
                )
                # Copy only valid completed runs into temp workspace for read-only multi-period tests
                orig_runs = entry / "runs"
                if orig_runs.is_dir():
                    dst_runs = dst / "runs"
                    dst_runs.mkdir(parents=True, exist_ok=True)
                    for rf in orig_runs.glob("*.json"):
                        if any(k in rf.name for k in ("c2_run_108_20260331", "c2_run_120_20250331")):
                            shutil.copy2(rf, dst_runs / rf.name)

    company_manager.workspaces_dir = tmp_ws
    run_manager.workspaces_dir = tmp_ws
    multi_period_manager.workspaces_dir = tmp_ws
    rbac_manager.set_rbac_dir(tmp_rbac)

    # Seed an isolated test CFO account & attach real signed session cookie to default TestClient instances
    rbac_manager.setup_master_controller(
        username="pytest_cfo",
        password="PytestCfoPassword123!",
        display_name="Pytest Product Controller",
        email="pytest_cfo@example.local",
    )
    _, _, cfo_cookie = rbac_manager.authenticate_and_create_session("pytest_cfo", "PytestCfoPassword123!")
    _TEST_CFO_COOKIE = cfo_cookie
    for tc in list(_TEST_CLIENTS):
        if SESSION_COOKIE_NAME not in tc.cookies:
            tc.cookies.set(SESSION_COOKIE_NAME, cfo_cookie)

    try:
        yield tmp_ws
    finally:
        _TEST_CFO_COOKIE = ""
        company_manager.workspaces_dir = orig_ws
        run_manager.workspaces_dir = orig_ws
        multi_period_manager.workspaces_dir = orig_ws
        rbac_manager.set_rbac_dir(orig_rbac)
        shutil.rmtree(tmp_ws, ignore_errors=True)
