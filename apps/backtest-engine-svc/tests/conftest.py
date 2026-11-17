"""Make the service package importable during pytest collection."""

from __future__ import annotations

import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[2]
for src in [
    _APPS / "backtest-engine-svc" / "src",
    _APPS / "evaluation-svc" / "src",
    _APPS / "paper-execution-svc" / "src",
    _APPS / "strategy-decision-agent" / "src",
    _APPS / "feature-engine-svc" / "src",
]:
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

_REPO_TESTS = Path(__file__).resolve().parents[3] / "tests"
if str(_REPO_TESTS) not in sys.path:
    sys.path.insert(0, str(_REPO_TESTS))
