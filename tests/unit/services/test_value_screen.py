"""V3 — the cross-sectional value screen.

Every test here corresponds to something the first run of this screen actually
got wrong, and each failure had the same shape: a confident number at the TOP of
a list an operator is meant to act on. A screen that misses a bargain costs
nothing; a screen that ranks garbage first costs money.

The four that happened:

**Currency.** 329 US-listed filers report in CNY, JPY or EUR while the exchange
quotes their market capitalisation in dollars. Dividing one by the other put
Orix at a 996% earnings yield and filled the entire top of the list with ADRs.

**Instrument type.** SEC keys facts to a filer, so a preferred series or a note
inherits the issuer's whole income statement against its own far smaller market
value. The top five were MGRD, RZC, PRS, PRH and ACGLN — two of them the same
company twice, which is the tell.

**One-factor blocks.** The value block averages five yields precisely because
any one of them is fragile. Two companies ranked first and third on a value
block that was nothing but price-to-book.

**Null read as zero.** A missing block score is not "average". It is not
measured, and treating it as the cohort mean is a claim nobody made.
"""

from __future__ import annotations

import pytest
from market_data_svc.value_screen import scoring
from market_data_svc.value_screen.builder import MARKET_CURRENCY, _verdict
from market_data_svc.value_screen.factors import (
    BLOCK_WEIGHTS,
    BLOCKS,
    enterprise_value,
    momentum_factors,
    value_factors,
)
from market_data_svc.value_screen.gates import MIN_F_SCORE, evaluate
from market_data_svc.value_screen.instruments import is_common_equity

pytestmark = pytest.mark.unit


# --- Instrument type ---------------------------------------------------------


@pytest.mark.parametrize(
    "description",
    [
        "Prudential Financial Inc. 5.625% Junior Subordinated Notes",
        "Chimera Investment Corporation 9.000% Senior Notes due 2030",
        "Affiliated Managers Group Inc. 4.200% Junior Subordinated Notes",
        "Arch Capital Group Ltd. Depositary Shares representing 1/1000th",
        "Alphabet Inc. Depositary Shares representing a 1/20th Interest",
        "Some Corp Series A Cumulative Redeemable Preferred",
        "Some Corp Warrant",
        "Some Corp Unit",
        "Comcast Holdings ZONES",
    ],
)
def test_non_equity_lines_are_refused(description: str) -> None:
    """Each of these inherits its issuer's entire income statement against a
    fraction of its market value, and therefore reads as spectacularly cheap."""
    assert is_common_equity(description) is False


@pytest.mark.parametrize(
    "description",
    [
        "Apple Inc. Common Stock",
        "Visa Inc.",
        "AT&T Inc.",
        "Taiwan Semiconductor Manufacturing Company Ltd.",
        "ASML Holding N.V. New York Registry Shares",
        "Shopify Inc. Class A Subordinate Voting Shares",
        "SAP  SE ADS",
        "Banco Santander S.A. Sponsored ADR (Spain)",
        "Alphabet Inc. Class C Capital Stock",
        "Sohu.com Limited American Depositary Shares",
    ],
)
def test_ordinary_equity_survives(description: str) -> None:
    """An ALLOW list on "Common Stock" would drop Visa, AT&T, TSMC and ASML,
    whose descriptions are the company name or a foreign-listing phrasing. That
    is why the rule is a deny list."""
    assert is_common_equity(description) is True


def test_a_missing_description_is_treated_as_equity() -> None:
    """296 lines carry only a company name; excluding them would cost more real
    companies than the exotic instruments it would catch."""
    assert is_common_equity(None) is True
    assert is_common_equity("") is True


def test_word_boundaries_do_not_over_match() -> None:
    assert is_common_equity("United Parcel Service Inc. Class B") is True
    assert is_common_equity("Notestein Holdings Common Stock") is True


# --- Currency ----------------------------------------------------------------


def test_each_market_declares_the_currency_its_prices_are_in() -> None:
    """A company reporting in anything else cannot be paired with them."""
    assert MARKET_CURRENCY["bist"] == "TRY"
    assert MARKET_CURRENCY["us"] == "USD"


# --- Value factors -----------------------------------------------------------


def test_value_is_expressed_as_yields_not_multiples() -> None:
    """A loss-maker's P/E is negative, which sorts it among the CHEAPEST names.
    Its earnings yield is negative, which sorts it where it belongs."""
    profitable = value_factors({"net_income": 100.0, "net_debt": 0.0}, market_cap=1000.0)
    lossmaking = value_factors({"net_income": -100.0, "net_debt": 0.0}, market_cap=1000.0)

    assert profitable["earnings_yield"] == 0.1
    assert lossmaking["earnings_yield"] == -0.1
    assert lossmaking["earnings_yield"] < profitable["earnings_yield"]


def test_enterprise_value_refuses_an_unknown_debt() -> None:
    """A company whose debt is unknown is not a company with no debt; treating it
    as one makes the most leveraged names look cheapest on every EV measure."""
    assert enterprise_value(1000.0, 200.0) == 1200.0
    assert enterprise_value(1000.0, None) is None


def test_every_block_weight_names_a_real_block() -> None:
    assert set(BLOCK_WEIGHTS) == set(BLOCKS)
    assert sum(BLOCK_WEIGHTS.values()) == pytest.approx(1.0)


# --- Momentum ----------------------------------------------------------------


def test_the_momentum_window_skips_the_most_recent_month() -> None:
    """Including it turns a momentum factor into a mean-reversion factor with the
    sign flipped. The return is measured to a month ago, not to today."""
    factors = momentum_factors(
        last_close=50.0,  # a crash since last month
        close_1m=120.0,
        close_12m=100.0,
        ma_200=None,
        high_52w=None,
    )

    assert factors["momentum_12_1"] == pytest.approx(0.2)


def test_momentum_is_none_without_its_inputs() -> None:
    factors = momentum_factors(last_close=10.0, close_1m=None, close_12m=None, ma_200=None, high_52w=None)

    assert factors["momentum_12_1"] is None
    assert factors["above_200d"] is None


# --- Scoring -----------------------------------------------------------------


def test_winsorising_clips_rather_than_drops() -> None:
    """One company at 4000% drags the mean and inflates the deviation enough to
    compress everyone else into a band around zero."""
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 400.0]

    clipped = scoring.winsorise(values)

    assert len(clipped) == len(values)
    assert max(clipped) == 9.0


def test_a_small_cohort_still_gets_its_tail_trimmed() -> None:
    """At the 99th percentile of twelve the clip lands on the largest value, so
    a pure percentile trims nothing — in exactly the cohort size where a single
    extreme does the most damage."""
    values = [float(n) for n in range(1, 12)] + [9999.0]

    clipped = scoring.winsorise(values)

    assert max(clipped) == 11.0
    assert min(clipped) == 2.0


def test_a_cohort_too_small_to_trim_is_left_alone() -> None:
    """Removing one of four observations from each end reshapes the distribution
    rather than tidying it."""
    values = [1.0, 2.0, 3.0, 100.0]

    assert scoring.winsorise(values) == values


def test_z_scores_need_a_spread() -> None:
    """Everyone at the mean is not everyone being average by a measurable
    amount; dividing by a near-zero deviation turns rounding into conviction."""
    assert scoring.z_scores({"a": 5.0, "b": 5.0, "c": 5.0}) == {}
    assert scoring.z_scores({"a": 1.0}) == {}


def test_z_scores_are_centred_and_scaled() -> None:
    """A cohort big enough that trimming one from each tail leaves the interior
    ordering intact — the clipped extremes are deliberately tied."""
    values = {chr(ord("a") + n): float(n + 1) for n in range(20)}

    scores = scoring.z_scores(values)

    assert scores["j"] < 0 < scores["k"]
    assert scores["s"] > scores["r"] > scores["k"]
    # The two most extreme observations are clipped onto their neighbours.
    assert scores["t"] == scores["s"]


def test_a_block_needs_more_than_one_factor() -> None:
    """The value block averages five yields because any one of them is fragile.
    Reporting a one-factor average hands back the fragile number wearing the
    composite's confidence — which put two companies first and third."""
    assert scoring.block_score({"a": 1.5, "b": None, "c": None, "d": None}) is None
    assert scoring.block_score({"a": 1.5, "b": 0.5, "c": None}) == 1.0


def test_a_missing_factor_is_skipped_not_zeroed() -> None:
    """Zeroing asserts the company is exactly average on something nobody
    measured — a quarter of a standard deviation in a four-factor block."""
    assert scoring.block_score({"a": 2.0, "b": 2.0, "c": None, "d": None}) == 2.0


def test_the_composite_renormalises_over_the_blocks_present() -> None:
    """A company with no momentum block is scored on what is known about it, not
    penalised by 15% of a standard deviation for a gap in the data."""
    full = scoring.composite({"value": 1.0, "quality": 1.0, "safety": 1.0, "momentum": 1.0}, BLOCK_WEIGHTS)
    partial = scoring.composite({"value": 1.0, "quality": 1.0, "safety": 1.0, "momentum": None}, BLOCK_WEIGHTS)

    assert full == pytest.approx(1.0)
    assert partial == pytest.approx(1.0)


def test_a_company_with_no_blocks_has_no_composite() -> None:
    assert scoring.composite({"value": None, "quality": None}, BLOCK_WEIGHTS) is None


def test_ranking_skips_the_unscored() -> None:
    ranks = scoring.rank({"a": 2.0, "b": None, "c": 1.0})

    assert ranks == {"a": 1, "c": 2}


# --- Gates -------------------------------------------------------------------


def _figures(**kwargs: float) -> dict[str, float]:
    base = {"equity": 1000.0, "f_score": 6.0}
    base.update(kwargs)
    return base


def test_bist_liquidity_uses_free_float_because_turnover_is_absent() -> None:
    """``bist_daily.hacim`` is zero in all 667,909 stored rows. Reading it would
    have refused the entire market — the shape of mistake a COALESCE(volume, 0)
    makes."""
    thin = evaluate(_figures(), market="bist", market_cap=1e9, free_float_value=1e6, dollar_volume=None, safety_z=0.0)
    liquid = evaluate(
        _figures(), market="bist", market_cap=1e9, free_float_value=1e10, dollar_volume=None, safety_z=0.0
    )

    assert "liquidity" in thin.failures
    assert liquid.passed


def test_negative_equity_is_refused() -> None:
    """Negative book value is not a cheap company; every book-based measure
    inverts its meaning there."""
    result = evaluate(
        _figures(equity=-500.0),
        market="us",
        market_cap=1e10,
        free_float_value=None,
        dollar_volume=1e9,
        safety_z=0.0,
    )

    assert "negative_equity" in result.failures


def test_every_failure_is_collected_not_just_the_first() -> None:
    """An operator asking why a company is missing wants the whole answer, and
    three failures is a different situation from one marginal check."""
    result = evaluate(
        _figures(equity=-1.0, f_score=1.0),
        market="us",
        market_cap=1.0,
        free_float_value=None,
        dollar_volume=1.0,
        safety_z=-3.0,
    )

    assert set(result.failures) >= {"liquidity", "size", "negative_equity", "f_score", "safety"}
    assert result.reason is not None and "," in result.reason


def test_an_unknown_f_score_does_not_fail_the_gate() -> None:
    """The score is withheld when the prior year is missing. A data gap must not
    read as a failing balance sheet."""
    result = evaluate(
        {"equity": 1000.0, "f_score": None},
        market="us",
        market_cap=1e10,
        free_float_value=None,
        dollar_volume=1e9,
        safety_z=0.0,
    )

    assert "f_score" not in result.failures
    assert result.passed


def test_a_low_f_score_fails() -> None:
    result = evaluate(
        _figures(f_score=float(MIN_F_SCORE - 1)),
        market="us",
        market_cap=1e10,
        free_float_value=None,
        dollar_volume=1e9,
        safety_z=0.0,
    )

    assert "f_score" in result.failures


# --- The verdict -------------------------------------------------------------


def test_cheap_alone_is_not_undervalued() -> None:
    """The cheapest decile of any market is full of companies that are cheap
    because they are failing."""
    cheap_but_fragile = {"value_z": 2.0, "safety_z": -1.0, "quality_z": 0.5}

    assert _verdict(cheap_but_fragile, passed=True) == "neutral"


def test_undervalued_needs_price_balance_sheet_and_quality_to_agree() -> None:
    row = {"value_z": 1.5, "safety_z": 0.3, "quality_z": 0.0}

    assert _verdict(row, passed=True) == "undervalued"


def test_an_unscored_safety_block_cannot_be_undervalued() -> None:
    """Insurers and BDCs report no classified balance sheet, so the block is
    None — which must not be read as "safe enough"."""
    row = {"value_z": 3.0, "safety_z": None, "quality_z": 1.0}

    assert _verdict(row, passed=True) == "neutral"


def test_a_gated_company_is_excluded_whatever_its_scores() -> None:
    row = {"value_z": 3.0, "safety_z": 2.0, "quality_z": 2.0}

    assert _verdict(row, passed=False) == "excluded"


# --- Saying how cheap, in money ----------------------------------------------


def test_a_discount_needs_more_than_one_measure() -> None:
    """Same corroboration rule as the blocks: a re-rating implied by a single
    yield would be published with the confidence of a composite."""
    from market_data_svc.value_screen.factors import peer_discount

    medians = {"earnings_yield": 0.10}
    discount, upside = peer_discount({"earnings_yield": 0.20}, medians)

    assert discount is None
    assert upside is None


def test_the_discount_is_the_median_across_measures() -> None:
    """A company on twice its cohort's yield trades at half its valuation."""
    from market_data_svc.value_screen.factors import peer_discount

    medians = {"earnings_yield": 0.10, "book_to_price": 1.0, "fcf_yield": 0.05}
    discount, upside = peer_discount({"earnings_yield": 0.20, "book_to_price": 2.0, "fcf_yield": 0.10}, medians)

    assert upside == pytest.approx(1.0)
    assert discount == pytest.approx(-0.5)


def test_a_negative_yield_is_a_loss_not_a_discount() -> None:
    """Left out of the median rather than allowed to read as very cheap."""
    from market_data_svc.value_screen.factors import peer_discount

    medians = {"earnings_yield": 0.10, "book_to_price": 1.0, "fcf_yield": 0.05}
    discount, _upside = peer_discount({"earnings_yield": -0.20, "book_to_price": 2.0, "fcf_yield": 0.10}, medians)

    # Only the two positive measures survive, and both say half the valuation.
    assert discount == pytest.approx(-0.5)


def test_a_cohort_of_loss_makers_has_no_valuation_to_re_rate_towards() -> None:
    """Dividing by a zero or negative median produces a number that looks like
    an opportunity and is a division artefact."""
    from market_data_svc.value_screen.factors import cohort_medians

    rows = [{"earnings_yield": -0.05, "book_to_price": None} for _ in range(20)]

    assert cohort_medians(rows) == {}


def test_a_thin_cohort_produces_no_median() -> None:
    """Below the floor the 'median' is a handful of companies and the implied
    upside is an artefact of who happened to report."""
    from market_data_svc.value_screen.factors import MIN_PEERS_FOR_DISCOUNT, cohort_medians

    rows = [{"earnings_yield": 0.10} for _ in range(MIN_PEERS_FOR_DISCOUNT - 1)]

    assert cohort_medians(rows) == {}
