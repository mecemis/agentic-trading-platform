"""The pre-publish leak scan: .env values and private details in the git history."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SPEC = importlib.util.spec_from_file_location(
    "leak_scan", Path(__file__).resolve().parents[3] / "scripts" / "leak_scan.py"
)
assert _SPEC and _SPEC.loader
leak_scan = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(leak_scan)


def test_env_values_are_read_but_short_and_harmless_ones_are_skipped() -> None:
    env = "# comment\nSECURITY_JWT_SECRET='a-long-secret-value'\nPORT=15432\nDEBUG=true\nURL=http://localhost:8000\n"

    assert leak_scan.env_values(env) == {"SECURITY_JWT_SECRET": "a-long-secret-value"}


def test_a_committed_env_value_is_reported_by_name_only() -> None:
    findings = leak_scan.scan("+token = 'a-long-secret-value'\n", {"SECURITY_JWT_SECRET": "a-long-secret-value"})

    assert findings == [("env value", "SECURITY_JWT_SECRET", 1)]
    assert "a-long-secret-value" not in repr(findings)


# Built from parts, so this file is not itself a finding once it is committed.
_J = "ey" + "J"


@pytest.mark.parametrize(
    "line",
    [
        "+path = '/" + "Users/someone/Projects/x'",
        "+mount '/" + "Volumes/Some Disk/AI'",
        "+key = '-----BEGIN RSA " + "PRIVATE KEY-----'",
        f"+Authorization: {_J}hbGciOiJIUzI1NiJ9.{_J}zdWIiOiJ4In0.sig",
        "+slack = 'xo" + "xb-1234-abcd'",
        "+mail me at someone" + "@" + "gmail.com",
    ],
)
def test_private_details_are_found(line: str) -> None:
    assert leak_scan.scan(line + "\n", {})


@pytest.mark.parametrize(
    "line",
    [
        "+@pytest.mark.unit",
        "+@router.get('/x')",
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "author <12345+someone@users.noreply.github.com>",
        "+email = 'ops@example.com'",
    ],
)
def test_decorators_and_placeholder_addresses_are_not_findings(line: str) -> None:
    assert leak_scan.scan(line + "\n", {}) == []


def test_model_names_and_reserved_domains_are_public() -> None:
    assert leak_scan.env_values("LLM_RESEARCH_OLLAMA_MODEL=qwen2.5:14b\n") == {}
    assert leak_scan.scan("+login = 'ops@example.invalid' or 'a@b.test'\n", {}) == []
