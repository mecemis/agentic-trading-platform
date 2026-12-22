"""The supervisor does not restart a service whose port another process holds.

A process left over from an earlier start (not in ``.run/pids``) keeps the
port; restarting would fail with "address already in use" every
RESTART_BACKOFF_S, and the stale process would keep serving old code with no
sign of it. ``port_holder`` finds such a listener so the supervisor can say so.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_services.sh"


def _port_holder(port: int) -> str:
    result = subprocess.run(
        ["bash", "-c", f'source "{_SCRIPT}"; port_holder {port}'],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof not installed")
def test_a_listening_port_names_its_process() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]

        holder = _port_holder(port)

    assert holder.isdigit()


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof not installed")
def test_a_free_port_has_no_holder() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    assert _port_holder(port) == ""


def test_sourcing_the_script_starts_nothing() -> None:
    result = subprocess.run(
        ["bash", "-c", f'source "{_SCRIPT}"; echo sourced'],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.stdout.strip() == "sourced"
