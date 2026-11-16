"""The one macro series this platform could not already read at daily frequency.

USD/TRY moves Turkish shares more than any other single number, and the fund
lane's benchmark table already carries a "USD" row — but as MONTHLY PERIOD
RETURNS, sixty of them. A monthly return cannot support a daily regression, and
resampling one into daily observations would manufacture data. So the currency
is fetched properly, from the ECB's published reference rates via Frankfurter:
keyless, no registration, and the rate itself comes from the central bank rather
than a broker's tape.

Two things about ECB rates that matter downstream and are easy to miss:

* They are published on TARGET business days, so a day Istanbul trades and
  Frankfurt does not simply has no observation. The regression inner-joins
  rather than filling, so those days drop out — which is correct, and is why
  they are not filled here either.
* The fix is struck at 14:15 CET, 16:15 in Istanbul, INSIDE the BIST session.
  That is what makes the currency safe to use contemporaneously while the US
  energy factor has to be lagged.

The API's older ``api.frankfurter.app`` host answers 301 to a redirect this
client does not follow; ``api.frankfurter.dev`` is the live one.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

#: Keyless ECB reference rates. Verified 2026-09-09: `.app` answers 301, `.dev`
#: answers 200 with a `{"rates": {"<date>": {"TRY": <rate>}}}` body.
FRANKFURTER_URL = "https://api.frankfurter.dev/v1/{first}..{last}"

#: The series code stored in ``market_data.macro_series``. Lira per dollar, so a
#: RISING value is a WEAKENING lira — the direction every fx beta is read against.
USDTRY = "usdtry"

SOURCE_NAME = "frankfurter/ecb"

_TIMEOUT = httpx.Timeout(30.0)


async def fetch_usdtry(first: date, last: date) -> dict[date, float]:
    """Daily USD/TRY reference rates over a closed interval.

    Raises on a transport or status failure rather than returning an empty dict:
    a currency history that is empty because the API moved again looks exactly
    like a currency history that is empty because the market was shut, and the
    caller would go on to write "no data" over a series that exists.
    """
    url = FRANKFURTER_URL.format(first=first.isoformat(), last=last.isoformat())
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        response = await client.get(url, params={"base": "USD", "symbols": "TRY"})
        response.raise_for_status()
        payload: dict[str, Any] = response.json()

    rates = payload.get("rates")
    if not isinstance(rates, dict):
        raise ValueError(f"frankfurter returned no rates block for {first}..{last}")

    out: dict[date, float] = {}
    for day, quote in rates.items():
        value = quote.get("TRY") if isinstance(quote, dict) else None
        if value is None:
            continue
        try:
            out[date.fromisoformat(day)] = float(value)
        except (TypeError, ValueError):
            logger.warning("macro_series.bad_rate", series=USDTRY, day=day, value=value)
    return out
