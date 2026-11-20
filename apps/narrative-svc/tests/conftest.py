"""Make the service package importable during pytest collection.

Apps are not editable-installed; each service adds its own ``src`` to the path.
``platform_config`` MUST be imported before ``platform_observability`` to break
the documented circular-import cycle (see other services' conftest).
"""

from __future__ import annotations

import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[2]
_SRC = _APPS / "narrative-svc" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

# Pre-import to break the circular-import cycle before any module pulls in
# platform_observability. Harmless if unused by a given test.
import platform_config  # noqa: E402, F401
