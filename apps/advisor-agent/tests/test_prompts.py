"""The prompt registry: every text that steers the advisor, named and hashed in one place."""

from __future__ import annotations

import pytest
from advisor_agent import prompts, router

pytestmark = pytest.mark.unit


def test_every_prompt_and_the_guard_rules_are_registered() -> None:
    assert set(prompts.versions()) == {"router", "rewrite", "pick_tool", "live_answer", "answer", "reminder", "guards"}


def test_a_version_is_a_short_hash_of_its_text() -> None:
    versions = prompts.versions()

    assert all(len(sha) == 12 and int(sha, 16) >= 0 for sha in versions.values())
    assert versions["router"] == router.prompt_hash()


def test_changing_any_prompt_changes_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    before = prompts.fingerprint()

    monkeypatch.setattr(router, "SYSTEM", router.SYSTEM + " ")

    assert prompts.fingerprint() != before


def test_the_fingerprint_is_stable_across_calls() -> None:
    assert prompts.fingerprint() == prompts.fingerprint()
