"""Unit tests for the equity sector/company measurement core.

What these pin, in priority order:

1. **Everything is relative.** A sector up 4% in a market up 6% is a laggard and
   must score below one up 2% in a market up 1%. If the absolute return ever
   leaks into the score, the page stops being about rotation.
2. **Breadth is only claimed where a population exists.** Themes are a manager's
   selection, not a partition, so a breadth number there would be a statement
   about the manager.
3. **The extension term is non-monotonic.** A name 40% below its high is not a
   leader; one exactly AT its high has no room left. Both must score below one
   sitting just under it, or the ranking rewards whichever extreme is fashionable.
"""

from __future__ import annotations

import pytest
from market_data_svc.equity_sectors import logic


def _ramp(n: int, start: float = 100.0, step: float = 0.5) -> list[float]:
    return [start + step * i for i in range(n)]


@pytest.mark.unit
def test_window_return_needs_more_bars_than_the_window() -> None:
    """A 3-month return computed from 40 bars is a 40-bar return wearing a
    label. None is the honest answer."""
    assert logic.window_return_pct(_ramp(40), logic.SESSIONS_3M) is None
    assert logic.window_return_pct(_ramp(300), logic.SESSIONS_3M) is not None


@pytest.mark.unit
def test_relative_is_the_spread_against_the_benchmark() -> None:
    returns = {"1m": 4.0, "3m": 10.0, "6m": None}
    benchmark = {"1m": 6.0, "3m": 2.0, "6m": 5.0}
    relative = logic._relative(returns, benchmark)
    assert relative["1m"] == pytest.approx(-2.0)
    assert relative["3m"] == pytest.approx(8.0)
    # A window the sector has but the benchmark does not is unanswerable, not zero.
    assert relative["6m"] is None


@pytest.mark.unit
def test_a_leader_in_a_weak_tape_outscores_a_laggard_in_a_strong_one() -> None:
    """The whole point of the surface: absolute return must not decide it."""
    leader, _ = logic.sector_score({"1m": 5.0, "3m": 9.0, "6m": 12.0}, acceleration=1.0, breadth=0.7, above_fast=True)
    laggard, _ = logic.sector_score(
        {"1m": -4.0, "3m": -8.0, "6m": -10.0}, acceleration=-2.0, breadth=0.3, above_fast=False
    )
    assert leader > laggard
    assert 0.0 <= laggard <= 1.0 and 0.0 <= leader <= 1.0


@pytest.mark.unit
def test_a_sector_moving_with_the_market_scores_at_the_midpoint() -> None:
    """0.5 has to mean "no rotation", or every reading is a comparison against
    an invisible baseline the reader has to guess."""
    score, components = logic.sector_score(
        {"1m": 0.0, "3m": 0.0, "6m": 0.0}, acceleration=0.0, breadth=0.5, above_fast=None
    )
    assert score == pytest.approx(0.5)
    assert all(c.value == pytest.approx(0.0) for c in components)


@pytest.mark.unit
def test_every_component_carries_a_readable_note() -> None:
    """The decomposition is the contract — a bare score would be exactly the
    black box the platform's other surfaces refuse to ship."""
    _, components = logic.sector_score(
        {"1m": 3.0, "3m": 6.0, "6m": 9.0}, acceleration=2.0, breadth=0.8, above_fast=True
    )
    assert components
    assert all(c.note and c.key for c in components)


@pytest.mark.unit
def test_acceleration_reads_as_improving_or_deteriorating_in_words() -> None:
    _, improving = logic.sector_score({"3m": 1.0}, acceleration=5.0, breadth=None, above_fast=None)
    _, fading = logic.sector_score({"3m": 1.0}, acceleration=-5.0, breadth=None, above_fast=None)
    assert any("improving" in c.note for c in improving)
    assert any("deteriorating" in c.note for c in fading)


# --- company scoring --------------------------------------------------------


@pytest.mark.unit
def test_leadership_against_its_own_sector_drives_the_company_score() -> None:
    leader, _ = logic.company_score(
        {"1m": 6.0, "3m": 14.0, "6m": 20.0},
        distance_to_high=6.0,
        volume_surge_ratio=1.8,
        above_fast=True,
        days_to_cover=None,
    )
    laggard, _ = logic.company_score(
        {"1m": -6.0, "3m": -14.0, "6m": -20.0},
        distance_to_high=6.0,
        volume_surge_ratio=1.8,
        above_fast=True,
        days_to_cover=None,
    )
    assert leader > laggard


@pytest.mark.unit
def test_short_interest_can_only_nudge_a_company_never_carry_it() -> None:
    """A heavily shorted laggard is still a laggard. Short interest is fuel for
    a move, not a reason to expect one — prior squeeze research said so twice."""
    shorted_laggard, _ = logic.company_score(
        {"1m": -8.0, "3m": -18.0},
        distance_to_high=45.0,
        volume_surge_ratio=1.0,
        above_fast=False,
        days_to_cover=25.0,
    )
    plain_leader, _ = logic.company_score(
        {"1m": 5.0, "3m": 12.0},
        distance_to_high=7.0,
        volume_surge_ratio=1.2,
        above_fast=True,
        days_to_cover=None,
    )
    assert plain_leader > shorted_laggard


@pytest.mark.unit
@pytest.mark.parametrize(("distance", "label"), [(45.0, "far below"), (0.0, "at the high")])
def test_position_versus_the_high_peaks_in_between(distance: float, label: str) -> None:
    """Non-monotonic on purpose: a broken name and an exhausted one are both
    worse than one consolidating just under its high."""
    edge, _ = logic.company_score(
        {"3m": 5.0}, distance_to_high=distance, volume_surge_ratio=None, above_fast=True, days_to_cover=None
    )
    middle, _ = logic.company_score(
        {"3m": 5.0}, distance_to_high=8.0, volume_surge_ratio=None, above_fast=True, days_to_cover=None
    )
    assert middle > edge, label


@pytest.mark.unit
def test_volume_surge_uses_the_median_so_one_prior_spike_does_not_mask_the_next() -> None:
    volumes = [1_000.0] * 19 + [50_000.0] + [3_000.0]
    assert logic.volume_surge(volumes) == pytest.approx(3.0)


@pytest.mark.unit
def test_distance_to_high_is_zero_at_the_high_not_missing() -> None:
    """Zero and None are different claims: one says "it IS the high", the other
    says "we could not tell"."""
    assert logic.distance_to_high_pct(_ramp(300)) == pytest.approx(0.0)
    assert logic.distance_to_high_pct([100.0]) is None


# --- breadth ----------------------------------------------------------------


@pytest.mark.unit
def test_breadth_is_the_share_of_members_above_their_50_day() -> None:
    rising = [_ramp(200) for _ in range(6)]
    falling = [list(reversed(_ramp(200))) for _ in range(4)]
    breadth, dispersion = logic.breadth_and_dispersion(rising + falling)
    assert breadth == pytest.approx(0.6)
    assert dispersion is not None and dispersion > 0


@pytest.mark.unit
def test_breadth_is_withheld_when_too_few_members_have_history() -> None:
    """A breadth number computed over three survivors says nothing about a
    sector of ninety, and stating it anyway is the failure mode."""
    breadth, dispersion = logic.breadth_and_dispersion([_ramp(200), _ramp(200), _ramp(30)])
    assert breadth is None
    assert dispersion is None


@pytest.mark.unit
def test_strong_readings_stay_distinguishable_instead_of_pinning_at_the_ceiling() -> None:
    """Regression: with a hard clamp, 115 of 801 companies scored exactly 1.000
    — 37 of the 75 in health care — so the ranking had no resolution at the top,
    the only place anyone reads it."""
    strong, _ = logic.company_score(
        {"1m": 20.0, "3m": 40.0, "6m": 60.0},
        distance_to_high=8.0,
        volume_surge_ratio=3.0,
        above_fast=True,
        days_to_cover=15.0,
    )
    stronger, _ = logic.company_score(
        {"1m": 60.0, "3m": 120.0, "6m": 180.0},
        distance_to_high=8.0,
        volume_surge_ratio=3.0,
        above_fast=True,
        days_to_cover=15.0,
    )
    assert strong < stronger < 1.0


@pytest.mark.unit
def test_the_squash_is_monotonic_and_bounded() -> None:
    values = [logic.squash(t) for t in (-6.0, -1.0, -0.2, 0.0, 0.2, 1.0, 6.0)]
    assert values == sorted(values)
    assert values[0] > 0.0 and values[-1] < 1.0
    assert logic.squash(0.0) == pytest.approx(0.5)


@pytest.mark.unit
def test_a_theme_with_an_industry_population_can_be_drilled_into() -> None:
    """Clicking Software used to show nothing: themes had no member list at all,
    even though the screener knows exactly which companies are software."""
    from market_data_svc.equity_sectors.sectors import SECTOR_BY_KEY

    software = SECTOR_BY_KEY["software"]
    assert software.is_theme
    assert "Computer Software: Prepackaged Software" in software.screener_industries
    # EDP Services is where the screener files most cloud/SaaS names; leaving it
    # out would drop the part of software that matters most.
    assert "EDP Services" in software.screener_industries


@pytest.mark.unit
def test_concept_themes_stay_empty_rather_than_being_approximated() -> None:
    """Solar, Clean Energy and Disruptive Growth are investment concepts. An
    approximate membership would read as authoritative as a real one."""
    from market_data_svc.equity_sectors.sectors import SECTOR_BY_KEY

    for key in ("solar", "clean_energy", "disruptive_growth"):
        assert SECTOR_BY_KEY[key].screener_industries == ()


@pytest.mark.unit
def test_themes_never_claim_a_sector_membership() -> None:
    """A theme is not part of the partition; only sectors carry screener sectors."""
    from market_data_svc.equity_sectors.sectors import SECTORS

    assert all(s.screener_sectors == () for s in SECTORS if s.is_theme)
    assert all(s.screener_industries == () for s in SECTORS if not s.is_theme)
