"""Which XBRL tags are worth storing, and which one wins for each role.

Two separate decisions live here, and keeping them separate is the point.

**The whitelist** (:data:`STORED_TAGS`) decides what gets ingested. SEC company
facts carry hundreds of tags per filer; storing all of them for 3,800 companies
would be tens of millions of rows, most of which no screen will ever read.

**The priority** (:data:`CONCEPTS`) decides which tag answers a question. This is
the harder problem: companies drift between ``Revenues``,
``RevenueFromContractWithCustomerExcludingAssessedTax`` and ``SalesRevenueNet``
for the same line, and a screen that reads only one of them silently loses a
third of the market to NULLs — which, in a value ranking, is not "no answer" but
"not cheap", because a company with no earnings yield never appears in the cheap
decile.

The priority is applied at READ time, not at ingest. A stored fact keeps its own
tag, so revising this order costs a query rather than a re-ingest of the market.

Ordering rule inside each concept: the most specific and most current tag first,
the broadest and most deprecated last. The first tag with a value for the period
wins; there is no averaging and no summing across tags, because two tags for one
line are alternatives, not components.
"""

from __future__ import annotations

from types import MappingProxyType

#: Canonical role -> candidate tags, best first. Roles are named for what the
#: screener asks, not for a statement line, because the same role is answered by
#: different statements at different filers.
CONCEPTS: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        # --- Income statement (durations) ---
        "revenue": (
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
            "SalesRevenueGoodsNet",
            "RevenuesNetOfInterestExpense",
        ),
        "gross_profit": ("GrossProfit",),
        "operating_income": ("OperatingIncomeLoss",),
        "net_income": (
            # Attributable to the parent first: ProfitLoss includes minority
            # interests, and dividing a consolidated profit by the parent's
            # market cap overstates the earnings yield of every holding company.
            "NetIncomeLoss",
            "NetIncomeLossAvailableToCommonStockholdersBasic",
            "ProfitLoss",
        ),
        "interest_expense": (
            "InterestExpense",
            "InterestExpenseDebt",
            "InterestIncomeExpenseNet",
        ),
        "depreciation_amortisation": (
            "DepreciationDepletionAndAmortization",
            "DepreciationAmortizationAndAccretionNet",
            "DepreciationAndAmortization",
        ),
        "research_development": ("ResearchAndDevelopmentExpense",),
        # --- Balance sheet (instants) ---
        "assets": ("Assets",),
        "assets_current": ("AssetsCurrent",),
        "liabilities": ("Liabilities",),
        "liabilities_current": ("LiabilitiesCurrent",),
        "equity": (
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
        "cash": (
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
            "CashAndCashEquivalentsAtCarryingValueIncludingDiscontinuedOperations",
        ),
        "inventory": ("InventoryNet",),
        "debt_long_term": (
            "LongTermDebtNoncurrent",
            "LongTermDebt",
            "LongTermDebtAndCapitalLeaseObligations",
        ),
        "debt_current": (
            "LongTermDebtCurrent",
            "DebtCurrent",
            "ShortTermBorrowings",
        ),
        # --- Cash flow (durations) ---
        "operating_cash_flow": (
            "NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
        ),
        "capex": (
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "PaymentsToAcquireProductiveAssets",
        ),
        "dividends_paid": (
            "PaymentsOfDividendsCommonStock",
            "PaymentsOfDividends",
        ),
        # --- Share counts ---
        # dei:EntityCommonStockSharesOutstanding is the cover-page count and the
        # closest thing to "shares outstanding today"; the weighted averages are
        # period figures and belong to per-share arithmetic, not to market cap.
        "shares_outstanding": (
            "EntityCommonStockSharesOutstanding",
            "CommonStockSharesOutstanding",
            "CommonStockSharesIssued",
        ),
        "shares_diluted": (
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "WeightedAverageNumberOfSharesOutstandingBasic",
        ),
    }
)

#: Everything the ingest keeps, flattened. A set because the ingest asks "is this
#: tag interesting" once per fact, several million times.
STORED_TAGS: frozenset[str] = frozenset(tag for tags in CONCEPTS.values() for tag in tags)

#: Tags that live under `dei` rather than `us-gaap`. Taxonomy is part of a fact's
#: identity, so the ingest cannot assume one.
DEI_TAGS: frozenset[str] = frozenset({"EntityCommonStockSharesOutstanding"})

#: Annual and quarterly reports only. An 8-K carries the same tags for a press
#: release and would put unaudited, differently-scoped figures beside audited
#: ones under the same period.
STORED_FORMS: frozenset[str] = frozenset({"10-K", "10-Q", "20-F", "40-F", "10-K/A", "10-Q/A", "20-F/A"})

#: Facts older than this are dropped at ingest. The adjusted price series starts
#: in 2016, and a fundamental with no price to divide it by ranks nothing.
DEFAULT_FIRST_YEAR = 2015


def tags_for(concept: str) -> tuple[str, ...]:
    """Candidate tags for a role, best first. Empty for an unknown role."""
    return CONCEPTS.get(concept, ())


def resolve(concept: str, values_by_tag: dict[str, float]) -> tuple[str, float] | None:
    """Pick the tag that answers ``concept`` for one company-period.

    ``values_by_tag`` holds whatever tags that company reported for the period.
    The first candidate present wins; alternatives are never summed, because two
    tags for one line are two ways of saying it, not two parts of it.
    """
    for tag in CONCEPTS.get(concept, ()):
        if tag in values_by_tag:
            return tag, values_by_tag[tag]
    return None
