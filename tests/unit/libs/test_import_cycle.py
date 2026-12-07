"""platform_observability must import cleanly on its own.

platform_observability -> health -> platform_config -> nats_client -> get_logger
is a cycle; a module whose first platform import is platform_observability
used to fail with "cannot import name 'get_logger' from partially initialized
module". A fresh interpreter is the only honest check: in-process, an earlier
test has usually imported platform_config already.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("first", ["platform_observability", "platform_config"])
def test_either_package_can_be_imported_first(first: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", f"import {first}; import platform_observability, platform_config"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
