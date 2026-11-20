"""Output-language helper tests (i18n P2).

The ``-tr`` prompt_version suffix is load-bearing: it segments the analysis
cache and calibration per language, and the news-analysis queue round-trips
the requested language through it.
"""

from __future__ import annotations

import pytest
from llm_research_svc.llm.language import (
    language_of_prompt_version,
    localize_system,
    localized_prompt_version,
)

pytestmark = pytest.mark.unit


class TestLocalizeSystem:
    def test_english_leaves_the_system_prompt_untouched(self) -> None:
        assert localize_system("You are an analyst.", "en") == "You are an analyst."

    def test_turkish_appends_the_directive_after_the_base_prompt(self) -> None:
        system = localize_system("You are an analyst.", "tr")
        assert system.startswith("You are an analyst.\n")
        assert "TURKISH" in system

    def test_directive_keeps_the_glossary_terms_english(self) -> None:
        system = localize_system("base", "tr")
        for term in ("stop-loss", "take-profit", "funding", "breakout", "RSI", "EMA", "ATR"):
            assert term in system

    def test_directive_protects_enums_numbers_and_json_keys(self) -> None:
        system = localize_system("base", "tr")
        assert "enum values" in system
        assert "JSON keys" in system
        assert "no Turkish decimal comma" in system


class TestPromptVersionSuffix:
    def test_english_is_the_bare_version(self) -> None:
        assert localized_prompt_version("market-pair-v1", "en") == "market-pair-v1"

    def test_turkish_appends_tr(self) -> None:
        assert localized_prompt_version("market-pair-v1", "tr") == "market-pair-v1-tr"

    def test_language_round_trips_through_the_suffix(self) -> None:
        for language in ("en", "tr"):
            version = localized_prompt_version("news-v1", language)
            assert language_of_prompt_version(version) == language

    def test_legacy_empty_prompt_version_reads_as_english(self) -> None:
        # Rows queued before this feature carry '' — they must stay English.
        assert language_of_prompt_version("") == "en"
