"""Root conftest.py — shared fixtures for all tests.

Also bootstraps ``sys.path`` so the cross-service unit tests under
``tests/unit/services/`` can ``from evaluation_svc.metrics import ...``
without requiring a full workspace install. Each app under ``apps/*``
is a uv workspace member with its own ``src/`` layout, and
``pytest`` discovery does not know about the workspace — so we add
the src roots here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_APPS = _REPO_ROOT / "apps"
# Inserting app src roots on sys.path lets ``tests/unit/services/test_*`` files
# import their services directly (e.g. ``from paper_execution_svc.shadow import
# ...``). The in-repo tests under ``apps/*/tests/`` already do this via their
# own conftest — this mirrors that behaviour at the repo root.
for _app_dir in sorted(_APPS.iterdir() if _APPS.exists() else []):
    _src = _app_dir / "src"
    if _src.is_dir():
        _src_str = str(_src)
        if _src_str not in sys.path:
            sys.path.insert(0, _src_str)

# Re-export shared fixtures so they're available in all test files
from platform_testing.fixtures import mock_nats, mock_redis, simulation_clock  # noqa: E402, F401


@pytest.fixture(autouse=True)
def _reset_clock() -> None:
    """Reset the global clock to WallClock after each test.

    Prevents test pollution when a test installs SimulationClock.
    """
    from platform_config.clock import WallClock, set_clock

    yield
    set_clock(WallClock())
