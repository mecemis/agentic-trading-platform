"""Make the service package importable during pytest collection.

Mirrors regime-agent's conftest: ``platform_config`` MUST be imported
before ``platform_observability`` to break the documented circular-import
cycle, and the service ``src`` dir is prepended to ``sys.path`` because
apps are not editable-installed.
"""

from __future__ import annotations

import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[2]
for src in [
    _APPS / "llm-research-svc" / "src",
]:
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

# Pre-import platform_config to break the circular-import cycle before
# any test module imports platform_observability.
import platform_config  # noqa: E402, F401
