"""Make the service package importable during pytest collection."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

#: ``service_hardening_utils`` (test tokens) lives in the repo's tests directory.
_REPO_TESTS = Path(__file__).resolve().parents[3] / "tests"
if str(_REPO_TESTS) not in sys.path:
    sys.path.insert(0, str(_REPO_TESTS))
