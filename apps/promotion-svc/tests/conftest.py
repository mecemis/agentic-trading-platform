"""Make the service package importable during pytest collection."""

from __future__ import annotations

import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[2]
for src in [
    _APPS / "promotion-svc" / "src",
    _APPS / "evaluation-svc" / "src",
]:
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

_REPO_TESTS = Path(__file__).resolve().parents[3] / "tests"
if str(_REPO_TESTS) not in sys.path:
    sys.path.insert(0, str(_REPO_TESTS))
