"""İş Yatırım item codes to the roles the screener asks about.

Mapping by code rather than by name, and only for ``XI_29``, is a decision the
data made rather than a preference.

**Industrial codes are stable.** Across 216 companies and nine years, every
``XI_29`` code carries exactly one line-item name — zero collisions. So a code
is a reliable key and the Turkish label is documentation.

**Bank codes are not.** Under ``UFRS``/``UFRS_K`` 78 codes carry more than one
name: ``1AA`` alone is "Kasa", "GERÇEĞE UYGUN DEĞ./ZAR. YANS.(Net)" and two
other things, because the banking chart of accounts was revised and İş Yatırım
reuses the code slots across incompatible layouts. Reading a bank by code would
not leave a gap in the ranking, it would put a confident wrong number at the top
of it. Banks are excluded here and need their own mapping and their own
multiples anyway — price-to-book and net interest margin, not EV/EBITDA.

Two codes are worth noticing because they are given directly and are usually
expensive to derive: ``4B`` is depreciation and amortisation, and ``4BE`` is the
net foreign-currency position — the single most useful safety number for a
Turkish company, since a currency shock is what kills them rather than a
leverage ratio.
"""

from __future__ import annotations

from types import MappingProxyType

#: The statement group this mapping is valid for. Anything else must not be read
#: through it.
SUPPORTED_GROUP = "XI_29"

#: Groups the screener knows it cannot read yet, kept explicit so a company
#: filing under one is skipped deliberately rather than silently producing NULLs.
UNSUPPORTED_GROUPS: frozenset[str] = frozenset({"UFRS", "UFRS_K"})

#: Flows: cumulative from January, so they go through the trailing-twelve or
#: quarterly arithmetic in :mod:`market_data_svc.bist.financials` before use.
FLOW_CODES: MappingProxyType[str, str] = MappingProxyType(
    {
        "3C": "revenue",
        "3D": "gross_profit",
        # 3DF is FAALİYET KARI — operating profit proper. 3H ("Net Faaliyet
        # Kar/Zararı") sits after investment and other income and is not EBIT.
        "3DF": "operating_income",
        # 3L is the consolidated result; 3Z is the parent's share, which is what
        # the parent's market capitalisation is a claim on.
        "3Z": "net_income",
        "4B": "depreciation_amortisation",
        "4BB": "interest_expense",
        "4C": "operating_cash_flow",
        "4CB": "free_cash_flow",
    }
)

#: Stocks: read at the period directly, never summed or differenced.
STOCK_CODES: MappingProxyType[str, str] = MappingProxyType(
    {
        "1BL": "assets",
        "1A": "assets_current",
        "2A": "liabilities_current",
        "2O": "equity",
        "1AA": "cash",
        "1AF": "inventory",
        "2AA": "debt_current",
        "2BA": "debt_long_term",
        "2OA": "paid_in_capital",
        "4BE": "fx_net_position",
    }
)

#: Roles whose value is a sum of several codes. Kept as an explicit list rather
#: than hidden in the builder: "total debt" is a definition, and the definition
#: is that it is the interest-bearing financial debt on both maturities, not
#: total liabilities.
SUMMED_ROLES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "debt_total": ("debt_current", "debt_long_term"),
    }
)


def role_for(code: str) -> str | None:
    """Canonical role for an İş Yatırım code, or ``None`` if it is not read."""
    return FLOW_CODES.get(code) or STOCK_CODES.get(code)


def is_flow(code: str) -> bool:
    """Whether a code is a cumulative flow rather than a point-in-time balance.

    The distinction decides whether a figure is differenced into a quarter and
    summed into a trailing year, or read at the period as it stands. Treating a
    balance as a flow inflates it fourfold; treating a flow as a balance quarters
    it. Both errors move a company several deciles in a value ranking.
    """
    return code in FLOW_CODES
