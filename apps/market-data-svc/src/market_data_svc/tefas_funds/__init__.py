"""TEFAS investment-fund ingest: the measured base of the Fonlar lane."""

from market_data_svc.tefas_funds.client import (
    BenchmarkRow,
    FundDailyRow,
    FundReturnRow,
    TefasClient,
    TefasFault,
    TefasThrottled,
    calendar_month_windows,
)
from market_data_svc.tefas_funds.ingester import TefasFundIngester

__all__ = [
    "BenchmarkRow",
    "FundDailyRow",
    "FundReturnRow",
    "TefasClient",
    "TefasFault",
    "TefasFundIngester",
    "TefasThrottled",
    "calendar_month_windows",
]
