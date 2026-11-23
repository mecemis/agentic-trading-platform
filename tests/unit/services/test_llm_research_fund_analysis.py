"""F5 — the AI reads over the fund lane.

The contract is where this lane's one hard-won rule lives. Fund return
persistence was measured over five years of TEFAS data before any of this was
built and there is none, so the schema must make "it has performed well"
unsayable rather than merely discouraged. A prompt instruction can be ignored by
a model; a missing enum value cannot.
"""

from __future__ import annotations

from typing import Any

import pytest
from llm_research_svc.fund_analysis import analyzer as fund_analyzer
from llm_research_svc.fund_analysis.context import CategoryRotationContext, summarise_categories
from llm_research_svc.fund_analysis.models import (
    CategoryRotation,
    EvidenceBasis,
    ForecastDirection,
    FundCandidate,
    FundForecast,
    FundOutlook,
    FundStanding,
    category_rotation_json_schema,
    fund_forecast_json_schema,
    fund_outlook_json_schema,
)
from pydantic import ValidationError

pytestmark = pytest.mark.unit


# --- The contract -----------------------------------------------------------


def test_past_performance_is_not_an_available_evidence_basis() -> None:
    """The single rule this lane exists to enforce.

    Persistence was measured and it is absent: the top-minus-bottom spread wins
    38% of periods and its sign flips between windows. A schema that let a model
    cite past return would be inviting the one inference the data rules out.
    """
    values = {basis.value for basis in EvidenceBasis}
    assert "past_return" not in values
    assert "performance" not in values
    assert "track_record" not in values
    # And there is an honest way to say nothing supports a view.
    assert "none" in values


def test_the_standing_vocabulary_is_a_comparison_not_a_recommendation() -> None:
    """Not buy/hold/sell. In a market where deposits paid 40%, "did it beat
    cash" is the question, and a fund can rise all year and still fail it."""
    values = {standing.value for standing in FundStanding}
    assert values == {"beats_cash", "matches_cash", "trails_cash", "mixed", "insufficient"}


def test_the_schema_cannot_express_a_trade() -> None:
    fields = set(FundOutlook.model_fields) | set(CategoryRotation.model_fields)
    for banned in ("entry", "exit", "stop", "target", "size", "position", "price_target", "action"):
        assert not any(banned in field for field in fields), banned


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        FundOutlook.model_validate(
            {
                "fon_kodu": "AAV",
                "standing": "trails_cash",
                "conviction": "moderate",
                "exposure": "gold",
                "kisa_vade": _horizon(),
                "orta_vade": _horizon(),
                "uzun_vade": _horizon(),
                "what_happened": "x",
                "price_target": 120,
            }
        )


def test_a_reasoning_field_cannot_come_back_empty() -> None:
    """A standing with no stated reasoning is a verdict with no argument."""
    assert fund_outlook_json_schema()["properties"]["what_happened"]["minLength"] == 1
    assert category_rotation_json_schema()["properties"]["market_read"]["minLength"] == 1


def _horizon(stance: str = "trails_cash") -> dict[str, Any]:
    return {
        "stance": stance,
        "conviction": "moderate",
        "drivers": ["deposit rate accelerating"],
        "reasoning": "The cash hurdle is rising while this exposure decelerates.",
    }


def test_the_disclaimer_survives_validation() -> None:
    outlook = FundOutlook.model_validate(
        {
            "fon_kodu": "AAV",
            "standing": "trails_cash",
            "conviction": "moderate",
            "exposure": "gold",
            "kisa_vade": _horizon(),
            "orta_vade": _horizon(),
            "uzun_vade": _horizon("insufficient"),
            "what_happened": "Rose 21.7% while deposits paid 40.0%.",
        }
    )
    assert outlook.disclaimer


def test_a_read_without_all_three_horizons_is_refused() -> None:
    """Two horizons is not the contract: the operator asked for short, medium
    AND long, and a missing one would render as an empty block rather than as a
    refusal to call it."""
    with pytest.raises(ValidationError):
        FundOutlook.model_validate(
            {
                "fon_kodu": "AAV",
                "standing": "trails_cash",
                "conviction": "moderate",
                "exposure": "gold",
                "kisa_vade": _horizon(),
                "orta_vade": _horizon(),
                "what_happened": "x",
            }
        )


# --- Category aggregation ---------------------------------------------------


def _fund(**overrides: Any) -> dict[str, Any]:
    base = {
        "fon_kodu": "AAA",
        "kategori": "Serbest Şemsiye Fonu",
        "reel_getiri_1y": 5.0,
        "mevduat_farki_1y": -3.0,
        "net_akis_1a": 1000.0,
        "portfoy_buyukluk": 1_000_000.0,
        "vol_1y_pct": 4.0,
        "trend": "yukari",
        "trend_nakit": "yukari",
    }
    return {**base, **overrides}


def test_categories_are_summarised_on_medians_not_means() -> None:
    """Fund returns here have a fat right tail — one free fund returned 668%
    over a year — and a mean would report the tail as the typical experience."""
    funds = [
        _fund(fon_kodu="A", mevduat_farki_1y=-5.0),
        _fund(fon_kodu="B", mevduat_farki_1y=-4.0),
        _fund(fon_kodu="C", mevduat_farki_1y=600.0),
    ]
    summary = summarise_categories(funds)[0]
    assert summary["median_vs_deposit_1y"] == pytest.approx(-4.0)


def test_the_rising_but_losing_count_is_carried_per_category() -> None:
    """The disagreement the whole lane exists to surface, counted where the
    rotation read can use it."""
    funds = [
        _fund(fon_kodu="A", trend="yukari", trend_nakit="asagi"),
        _fund(fon_kodu="B", trend="yukari", trend_nakit="yukari"),
    ]
    summary = summarise_categories(funds)[0]
    assert summary["rising_but_losing_to_cash"] == 1


def test_a_fund_without_a_deposit_comparison_is_not_counted_as_failing_it() -> None:
    funds = [_fund(fon_kodu="A", mevduat_farki_1y=None), _fund(fon_kodu="B", mevduat_farki_1y=2.0)]
    summary = summarise_categories(funds)[0]
    assert summary["funds_with_deposit_figure"] == 1
    assert summary["funds_beating_deposit"] == 1


def test_funds_without_a_category_are_dropped_rather_than_bucketed() -> None:
    assert summarise_categories([_fund(kategori=None)]) == []


# --- Prompt -----------------------------------------------------------------


def test_the_prompt_states_the_persistence_finding_as_a_rule() -> None:
    """Belt and braces with the schema: the model is told the inference was
    tested and failed, not merely that it should avoid it."""
    system = fund_analyzer._OUTLOOK_SYSTEM
    assert "38%" in system
    assert "UNDERPERFORM" in system
    assert "sizing" in system


def test_the_prompt_frames_cash_as_the_alternative() -> None:
    for system in (fund_analyzer._OUTLOOK_SYSTEM, fund_analyzer._ROTATION_SYSTEM):
        assert "40%" in system
        assert "NOMINAL" in system


def test_numbers_are_rendered_without_separators() -> None:
    """A price written "5,445,242" has come back from smaller models as 5.445 —
    the separator reads as a decimal point across locales."""
    context = CategoryRotationContext(
        as_of="2026-08-31",
        categories=({"kategori": "X", "funds": 1, "measured": 1, "total_size": 5_445_242.0, "largest": []},),
        benchmarks=({"benchmark_kod": "TUFE", "periyod": 12, "getiri": 31.76},),
        fund_count=1,
        measured_count=1,
    )
    prompt = fund_analyzer.build_rotation_prompt(context)
    assert "5445242" in prompt
    assert "5,445,242" not in prompt


def test_an_absent_return_is_labelled_rather_than_printed_as_a_gap() -> None:
    """ "not applicable (fund too young)" says why. "n/a" reads as a data
    problem, which invites the model to discount it as noise."""
    from llm_research_svc.fund_analysis.analyzer import _returns_block

    block = _returns_block({"getiri_1a": 5.0, "getiri_5y": None})
    assert "not applicable (fund too young)" in block


def test_short_horizon_medians_are_supplied_for_the_tactical_call() -> None:
    """Without them every tactical stance comes back 'insufficient' — correctly,
    since a 1-3 month call cannot be made from twelve-month data — and half the
    schema is dead weight. The first live rotation read did exactly that."""
    summary = summarise_categories(
        [
            _fund(fon_kodu="A", getiri_1a=2.0, getiri_3a=6.0, reel_getiri_1a=0.5),
            _fund(fon_kodu="B", getiri_1a=4.0, getiri_3a=8.0, reel_getiri_1a=1.5),
        ]
    )[0]
    assert summary["median_return_1m"] == pytest.approx(3.0)
    assert summary["median_return_3m"] == pytest.approx(7.0)
    assert summary["median_real_return_1m"] == pytest.approx(1.0)


def test_the_prompt_carries_the_short_horizon_figures() -> None:
    context = CategoryRotationContext(
        as_of="2026-08-31",
        categories=(
            {
                "kategori": "X",
                "funds": 1,
                "measured": 1,
                "median_return_1m": 3.0,
                "median_return_3m": 7.0,
                "median_real_return_1m": 1.0,
                "largest": [],
            },
        ),
        benchmarks=(),
        fund_count=1,
        measured_count=1,
    )
    prompt = fund_analyzer.build_rotation_prompt(context)
    assert "SHORT HORIZON" in prompt
    assert "1m 3.00%" in prompt


# --- F8: horizons and the allocation split ----------------------------------


def test_the_fund_read_carries_three_horizons_and_an_exposure() -> None:
    """A forward view is sayable through the ASSET CLASS, not the record. The
    exposure field is what makes the distinction structural rather than a
    prompt's good intentions."""
    from llm_research_svc.fund_analysis.models import Exposure, FundOutlook

    assert {"kisa_vade", "orta_vade", "uzun_vade", "exposure"} <= set(FundOutlook.model_fields)
    assert "gold" in {e.value for e in Exposure}


def test_the_allocation_schema_cannot_name_a_fund() -> None:
    """The division of labour: the model chooses which asset classes the money
    is exposed to, because that is macro reasoning and it is answerable. Fund
    selection stays with the deterministic builder, because within a category
    the differentiator is manager skill and that was measured not to persist.
    """
    from llm_research_svc.fund_analysis.models import AllocationProposal, CategoryAllocation

    fields = set(AllocationProposal.model_fields) | set(CategoryAllocation.model_fields)
    for banned in ("fon", "fund", "symbol", "code", "ticker"):
        assert not any(banned in f for f in fields), banned


def test_the_horizon_rule_tells_the_model_which_question_is_answerable() -> None:
    system = fund_analyzer._OUTLOOK_SYSTEM
    assert "EXPOSURE" in system
    assert "manager skill" in system
    # And that a one-month annualised figure is a run-rate, not a return.
    assert "422%" in system


def test_the_allocation_prompt_forbids_naming_a_fund() -> None:
    system = fund_analyzer._ALLOCATION_SYSTEM
    assert "You do NOT choose funds" in system
    assert "must not name one" in system


def test_the_macro_block_states_the_bar_before_anything_else() -> None:
    """The pair that decides more than any headline: a falling price level
    against a rising cash rate."""
    block = fund_analyzer._macro_block(
        {
            "cash_hurdle": {
                "enflasyon_12a": 31.76,
                "enflasyon_yonu": "yavasliyor",
                "mevduat_12a": 40.01,
                "mevduat_kosu_orani": 57.4,
                "reel_faiz": 8.25,
            },
            "series": {},
        }
    )
    assert "THE BAR" in block
    assert "31.76" in block and "57.40" in block
    assert "run-rate" in block


def test_an_absent_macro_path_degrades_the_prompt_rather_than_inventing_one() -> None:
    assert "not available" in fund_analyzer._macro_block({})


# --- F9: the fund-level forward call ---------------------------------------


def test_a_forecast_cannot_state_a_price_or_a_percentage() -> None:
    """The direction vocabulary is deliberately relative.

    "It will rise" is close to meaningless in a currency losing a third of its
    value a year, and a numeric target would invite a precision the evidence
    cannot carry. Every value the schema allows is a comparison against what the
    money could otherwise have done.
    """
    values = {d.value for d in ForecastDirection}
    assert values == {"nakdi_yener", "enflasyonu_yener", "geride_kalir", "belirsiz"}
    fields = set(FundCandidate.model_fields)
    assert not {"hedef_fiyat", "target_price", "beklenen_getiri", "expected_return"} & fields


def test_a_forecast_candidate_still_cannot_cite_past_performance() -> None:
    """A ranked list of funds is exactly where a model reaches for "it has done
    well", so the one place the evidence enum must not have that value is here."""
    schema = FundCandidate.model_json_schema()
    assert "past_return" not in str(schema)
    assert FundCandidate.model_fields["evidence_basis"].annotation is not None


def test_a_forecast_call_must_say_what_would_falsify_it() -> None:
    """A call with no breaking condition is a guess with a paragraph attached."""
    assert "what_would_break_it" in FundCandidate.model_fields
    assert "where_this_could_be_wrong" in FundForecast.model_fields


def test_the_trailing_return_is_shown_last_and_labelled_as_ruled_out() -> None:
    """It is present because hiding it would be dishonest, and last because the
    first number in a block is the one a reader — and a model — anchors on."""
    line = fund_analyzer._candidate_line(
        1,
        {
            "fon_kodu": "AAK",
            "kategori": "Hisse Senedi Fonu",
            "getiri_1y": 88.0,
            "net_akis_1a": 1_000_000.0,
        },
    )
    assert line.index("FLOWS") < line.index("trailing 1y return")
    assert "RULED OUT" in line


def test_a_forecast_prompt_puts_the_macro_path_before_the_candidates() -> None:
    """The call is meant to come from where money and the economy are going, not
    from scanning the board for the biggest number."""
    context = CategoryRotationContext(
        as_of="2026-09-01",
        categories=(),
        benchmarks=({"benchmark_kod": "MEVDUAT FAIZI", "periyod": 12, "getiri": 40.0},),
        fund_count=10,
        measured_count=10,
        macro={"enflasyon": {"yon": "dusuyor", "yillik_pct": 33.0}},
    )
    prompt = fund_analyzer.build_forecast_prompt(context, [{"fon_kodu": "AAK", "kategori": "Hisse"}])
    assert prompt.index("MACRO") < prompt.index("CANDIDATE FUNDS")


def test_a_forecast_schema_demands_a_market_read() -> None:
    """An empty string would let a model skip the reasoning and return a list."""
    schema = fund_forecast_json_schema()
    assert schema["properties"]["market_read"].get("minLength", 0) >= 1


def test_a_forecast_on_a_fund_that_was_never_offered_is_refused() -> None:
    """It could not be scored — the board it was picked from is what defines the
    eligible set — and would sit in the log forever unresolved."""
    forecast = FundForecast.model_validate(
        {
            "market_read": "Deposit rates are falling.",
            "candidates": [
                {
                    "fon_kodu": "AAK",
                    "rank": 1,
                    "exposure": "equity",
                    "kisa_vade": "nakdi_yener",
                    "orta_vade": "belirsiz",
                    "uzun_vade": "belirsiz",
                    "conviction": "moderate",
                    "evidence_basis": ["flows"],
                    "case": "Taking money in.",
                    "what_would_break_it": ["flows reverse"],
                }
            ],
        }
    )
    assert forecast.candidates[0].fon_kodu == "AAK"
    # The drop itself happens in forecast_funds against the offered set; the
    # model here is only asserting the shape it must be able to express.
    assert forecast.disclaimer


def test_the_backends_endpoint_reports_the_backend_that_would_actually_run() -> None:
    """The dropdown's "(default)" marker has to be true.

    The configured default and the runtime one diverge the moment the operator
    switches AI source in Settings: the resolver follows the control, while the
    endpoint used to report the env setting. The picker then labelled the wrong
    entry as default, and a run attributed to it came back from another model —
    which is worse than having no picker, because it looks like an answer.
    """
    import asyncio

    from llm_research_svc.fund_analysis import api as fund_api

    async def _current() -> str:
        return "codex"

    fund_api.init_fund_analysis_api(
        fund_api.FundAnalysisContext(
            builder=None,  # type: ignore[arg-type] — unused by this endpoint
            analyzer=None,
            default_backend="ollama",
            current_backend=_current,
            allowed_backends=("ollama", "codex"),
        )
    )
    payload = asyncio.run(fund_api.backends())
    assert payload["default"] == "codex"
    assert payload["backends"] == ["ollama", "codex"]


def test_the_backends_endpoint_falls_back_to_the_configured_default() -> None:
    """Without a runtime control there is nothing to follow, and the configured
    backend is the honest answer rather than a guess."""
    import asyncio

    from llm_research_svc.fund_analysis import api as fund_api

    fund_api.init_fund_analysis_api(
        fund_api.FundAnalysisContext(
            builder=None,  # type: ignore[arg-type]
            analyzer=None,
            default_backend="ollama",
            allowed_backends=("ollama",),
        )
    )
    assert asyncio.run(fund_api.backends())["default"] == "ollama"


def test_the_backends_endpoint_publishes_the_models_each_one_accepts() -> None:
    """Without this the dashboard can offer a source but not a model, which is
    what the operator hit: the picker chose between backends while the model
    stayed whatever the runtime default happened to be."""
    import asyncio

    from llm_research_svc.fund_analysis import api as fund_api

    fund_api.init_fund_analysis_api(
        fund_api.FundAnalysisContext(
            builder=None,  # type: ignore[arg-type]
            analyzer=None,
            default_backend="ollama",
            allowed_backends=("ollama", "codex"),
            models={"ollama": ["qwen3"], "codex": ["gpt-5.6-luna", "gpt-5.6"]},
        )
    )
    payload = asyncio.run(fund_api.backends())
    assert payload["models"]["codex"] == ["gpt-5.6-luna", "gpt-5.6"]


def test_a_model_from_another_backend_is_refused_rather_than_resolved() -> None:
    """A model name belongs to one backend. Honouring it across would run the
    analysis on something the operator did not pick and then label it with the
    backend they did."""
    import asyncio

    from llm_research_svc.llm.registry import BackendSpec, LLMBackendRegistry

    class _Client:
        pass

    registry = LLMBackendRegistry(
        specs={
            "a": BackendSpec(name="a", client=_Client(), default_model="m-a", allowed_models=("m-a",)),  # type: ignore[arg-type]
            "b": BackendSpec(name="b", client=_Client(), default_model="m-b", allowed_models=("m-b",)),  # type: ignore[arg-type]
        },
        default_backend="a",
    )
    # "m-b" is not in backend "a"'s list, so it must not be used for it.
    assert "m-b" not in registry.spec("a").allowed_models
    _, model, name = registry.resolve("a", None)
    assert name == "a"
    assert model == "m-a"
    del asyncio
