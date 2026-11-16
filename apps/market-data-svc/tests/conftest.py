"""Make the service package importable during pytest collection."""

from __future__ import annotations

import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[2]
for src in [
    _APPS / "market-data-svc" / "src",
]:
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

_REPO_TESTS = Path(__file__).resolve().parents[3] / "tests"
if str(_REPO_TESTS) not in sys.path:
    sys.path.insert(0, str(_REPO_TESTS))

# Importing ``platform_observability`` first in a fresh interpreter trips a
# pre-existing circular import (observability.health → platform_config →
# nats_client → observability), so a test module whose subject logs fails when
# run on its own while passing inside a larger run — which hides the problem
# rather than avoiding it. Priming the working order here keeps every module
# runnable in isolation, which is what makes a failure bisectable.
import platform_config  # noqa: E402, F401
