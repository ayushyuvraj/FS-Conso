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


@pytest.fixture(scope="session", autouse=True)
def isolate_live_workspaces():
    """Copies company definitions (excluding historical runs/) to a temp dir for all tests."""
    orig_ws = company_manager.workspaces_dir
    tmp_base = ROOT_DIR / ".pytest_tmp"
    tmp_base.mkdir(parents=True, exist_ok=True)
    tmp_ws = Path(tempfile.mkdtemp(prefix="pytest_fs_conso_ws_", dir=str(tmp_base)))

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

    try:
        yield tmp_ws
    finally:
        company_manager.workspaces_dir = orig_ws
        run_manager.workspaces_dir = orig_ws
        multi_period_manager.workspaces_dir = orig_ws
        shutil.rmtree(tmp_ws, ignore_errors=True)
