"""Accounts API proxy — the operator's REAL exchange wallet.

Read-only pass-through to live-execution-svc's adapter-backed balance and
positions endpoints, i.e. the ACTUAL exchange account (Binance spot/futures
per the live venue's ``market_type``) — NOT the internal $100k paper-
accounting balance that portfolio-state serves. The dashboard Accounts page
renders these.

Read-only by construction: nothing here can place, size, or move an order.
The caller's ``Authorization`` header is forwarded so live-execution's RBAC
(``READ_TRADES``) still applies end-to-end.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi import status as http_status

from api_gateway.service_urls import ServiceURLs
from platform_models.venue import (
    EQUITY_VENUES,
    KNOWN_VENUES,
    account_scope,
    env_market_type,
    has_execution_adapter,
)
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 10.0


def init_accounts_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Install accounts route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


def _auth_headers(request: Request) -> dict[str, str]:
    token = request.headers.get("authorization")
    return {"Authorization": token} if token else {}


async def _forward(path: str, *, request: Request, params: dict[str, str] | None = None) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.live_execution}{path}"
    try:
        response = await _http_client.get(
            url,
            headers=_auth_headers(request),
            params=params,
            timeout=_TIMEOUT,
        )
    except httpx.TimeoutException as exc:
        logger.error("accounts_downstream_timeout", url=url)
        raise HTTPException(
            status_code=http_status.HTTP_504_GATEWAY_TIMEOUT,
            detail="live-execution request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        logger.error("accounts_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY,
            detail="live-execution service unreachable",
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


def _decimal_or_zero(raw: Any) -> Decimal:
    """Numerics arrive as JSON strings (Pydantic serializes Decimal that way).
    A malformed one contributes zero rather than breaking the whole total."""
    try:
        return Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _exchange_of(venue_id: str) -> str:
    """Exchange family from a canonical venue id (``bybit-perp`` → ``bybit``)."""
    head = venue_id.rsplit("-", 1)[0]
    return "binance_tr" if head == "binance-tr" else head.replace("-global", "")


async def _readonly_holdings(request: Request) -> list[dict[str, Any]]:
    """Venues reconciliation can read but nobody can trade.

    Shaped to match the execution-venue rows above so the page renders one list
    rather than two, with ``tradeable``/``read_only`` carrying the difference.

    A failure here returns an empty list rather than propagating: read-only
    venues are additive to the page, so reconciliation being down must not take
    the tradeable venues with it. The venues simply do not appear — which is the
    same thing the operator sees when none are configured, and unlike a balance,
    an absent row cannot be misread as a number.
    """
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.reconciliation}/api/v1/holdings"
    try:
        response = await _http_client.get(url, headers=_auth_headers(request), timeout=_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("readonly_holdings_unavailable", url=url, error=str(exc))
        return []

    rows: list[dict[str, Any]] = []
    for entry in payload.get("venues", []):
        venue_id = str(entry.get("venue", ""))
        rows.append(
            {
                "venue": venue_id,
                "exchange": _exchange_of(venue_id),
                "market_type": entry.get("market_type") or env_market_type(venue_id),
                "account_scope": entry.get("account_scope") or account_scope(venue_id),
                "counted_in_total": False,
                "network": "mainnet",
                # Read-only venues hold REAL funds — that is the whole point of
                # showing them — but nothing here can place an order against
                # them. The dashboard needs both facts to label the row honestly.
                "real_money": True,
                "read_only": True,
                "tradeable": False,
                "is_default": False,
                "caps": None,
                "balance": {"total_equity": str(entry.get("total_equity"))}
                if entry.get("total_equity") is not None
                else None,
                "positions": [],
                "assets": entry.get("assets") or [],
                "error": entry.get("error"),
                "configured": True,
            }
        )
    return rows


def _unconfigured_venues(configured: set[str]) -> list[dict[str, Any]]:
    """Crypto venues the platform knows about but this deployment has not wired.

    Returned as rows so the page can answer "why isn't Bybit here?" — omitting
    them makes an unset credential indistinguishable from an exchange that does
    not exist. They carry no balance and contribute nothing to the total.
    """
    rows: list[dict[str, Any]] = []
    for venue_id in sorted(KNOWN_VENUES - configured - EQUITY_VENUES):
        rows.append(
            {
                "venue": venue_id,
                "exchange": _exchange_of(venue_id),
                "market_type": env_market_type(venue_id),
                "network": "unconfigured",
                "real_money": False,
                "is_default": False,
                "tradeable": has_execution_adapter(venue_id),
                "caps": None,
                "balance": None,
                "positions": [],
                "error": None,
                "configured": False,
            }
        )
    return rows


def _venue_params(venue: str | None) -> dict[str, str] | None:
    """Forward ``?venue=`` only when supplied, so the default-venue behaviour
    of the pre-V2 endpoints is byte-identical."""
    return {"venue": venue} if venue else None


@router.get("/balance", summary="Real exchange wallet balance (live venue)")
async def get_balance(request: Request, venue: str | None = None) -> dict[str, Any]:
    """Live exchange account balance from the execution adapter.

    ``venue`` selects one configured venue (multi-venue V2); omitted, it reads
    the default venue exactly as before.
    """
    balance: dict[str, Any] = await _forward("/api/v1/live/balance", request=request, params=_venue_params(venue))
    return balance


@router.get("/positions", summary="Open positions on the live exchange")
async def get_positions(request: Request, venue: str | None = None) -> list[dict[str, Any]]:
    """Open positions as reported by the live exchange adapter."""
    positions: list[dict[str, Any]] = await _forward(
        "/api/v1/live/positions", request=request, params=_venue_params(venue)
    )
    return positions


@router.get("/venue", summary="Which exchange/market/network the live wallet belongs to")
async def get_venue(request: Request) -> dict[str, Any]:
    """Execution venue behind ``/balance`` and ``/positions``.

    The balance endpoints return bare numbers with no account identity, and a
    testnet futures wallet is indistinguishable from a mainnet spot one. The
    dashboard reads this to label them — ``network`` (mainnet/testnet/mock)
    and ``real_money`` — so a sandbox balance is never mistaken for funds.
    """
    venue: dict[str, Any] = await _forward("/api/v1/live/venue", request=request)
    return venue


@router.get("/holdings", summary="Assets held on every venue, in one call")
async def get_holdings(request: Request) -> dict[str, Any]:
    """What the operator owns, per venue.

    Aggregated server-side rather than fanned out from the browser: with N venues
    the client would need 2N+1 round trips, and a partial failure would leave the
    page showing a total that silently omits a venue. Here a venue that cannot be
    reached is returned WITH its error, so the page can say "Bybit unavailable"
    instead of quietly dropping it from the sum.

    ``quote_total`` is **real money only**. A testnet or mock wallet is play
    money handed out by an exchange — adding it to the number the operator reads
    as "what I have" overstates their position by whatever the sandbox happens to
    be seeded with, which on this deployment is roughly \\$4,800 of pretend
    funds. Sandbox equity is still returned, as ``sandbox_total``, so the page can
    show it as its own labelled figure rather than hiding it.

    Every crypto venue here quotes USDT, so both figures are USD-ish by
    construction — no FX is applied, and none is invented.
    """
    venues_payload = await _forward("/api/v1/live/venues", request=request)
    entries: list[dict[str, Any]] = list(venues_payload.get("venues", []))

    holdings: list[dict[str, Any]] = []
    quote_total = Decimal("0")
    sandbox_total = Decimal("0")
    # Wallets already counted. OKX and Bybit run unified accounts, so their perp
    # and spot venues report the SAME equity — summing per venue would show the
    # operator twice the money they have. Confirmed against a live OKX account:
    # okx-perp and okx-spot returned identical equity and identical assets.
    counted_scopes: set[str] = set()

    def _add_to_total(venue_id: str, equity_raw: Any, *, real_money: bool) -> bool:
        """Add a venue's equity to the figure it belongs in.

        Returns whether THIS row carried the wallet, so the page can mark the
        sibling of a unified account as a view of the same money. A sandbox row
        can still be the carrier — of the sandbox figure.
        """
        scope = account_scope(venue_id)
        if scope in counted_scopes:
            return False
        counted_scopes.add(scope)
        nonlocal quote_total, sandbox_total
        if real_money:
            quote_total += _decimal_or_zero(equity_raw)
        else:
            sandbox_total += _decimal_or_zero(equity_raw)
        return True

    for entry in entries:
        venue_id = str(entry.get("venue", ""))
        params = {"venue": venue_id} if venue_id else None
        record: dict[str, Any] = {
            **entry,
            "balance": None,
            "positions": [],
            "assets": [],
            "read_only": False,
            "account_scope": account_scope(venue_id),
            "counted_in_total": False,
            "error": None,
            "configured": True,
        }
        try:
            record["balance"] = await _forward("/api/v1/live/balance", request=request, params=params)
            record["positions"] = await _forward("/api/v1/live/positions", request=request, params=params)
            record["assets"] = await _forward("/api/v1/live/holdings", request=request, params=params)
        except HTTPException as exc:
            # One unreachable exchange must not blank the whole page, and must
            # not silently vanish from the total either.
            logger.warning("holdings_venue_unavailable", venue=venue_id, detail=str(exc.detail))
            record["error"] = str(exc.detail)
        else:
            record["counted_in_total"] = _add_to_total(
                venue_id,
                record["balance"].get("total_equity"),
                real_money=bool(entry.get("real_money")),
            )
        holdings.append(record)

    readonly_rows = await _readonly_holdings(request)
    for row in readonly_rows:
        balance = row.get("balance")
        if row.get("error") is not None or not isinstance(balance, dict):
            continue
        row["counted_in_total"] = _add_to_total(
            str(row.get("venue", "")),
            balance.get("total_equity"),
            real_money=bool(row.get("real_money")),
        )

    equity_account: dict[str, Any] | None = None
    try:
        equity_account = await get_equity_account(request)
    except HTTPException as exc:
        logger.warning("holdings_equity_unavailable", detail=str(exc.detail))

    seen = {str(e.get("venue", "")) for e in entries} | {str(r.get("venue", "")) for r in readonly_rows}
    return {
        "default_venue": venues_payload.get("default"),
        "quote_total": str(quote_total),
        "sandbox_total": str(sandbox_total),
        "venues": holdings + readonly_rows + _unconfigured_venues(seen),
        "equity": equity_account,
    }


@router.get("/venues", summary="Every venue this deployment can execute on")
async def list_venues(request: Request) -> dict[str, Any]:
    """The venue registry (multi-venue V2): each venue's network, real-money
    flag, and its own caps. ``default`` names the venue that serves orders
    which specify none.

    Venues the platform knows but this deployment has not wired are appended
    with ``configured: false``. The order picker renders them disabled rather
    than hiding them: with only one venue configured, a picker that lists only
    configured venues shows a single option and reads as "there is no choice
    here" — when the truth is "the other exchanges need an API key". Callers
    MUST refuse to submit against a `configured: false` venue; live-execution
    rejects it anyway (`unknown_venue`), this just avoids the round trip.
    """
    venues: dict[str, Any] = await _forward("/api/v1/live/venues", request=request)
    entries = [{**entry, "configured": True} for entry in venues.get("venues", [])]
    configured_ids = {str(entry.get("venue", "")) for entry in entries}
    return {**venues, "venues": entries + _unconfigured_venues(configured_ids)}


@router.get("/venues/{venue_id}", summary="Everything known about one venue")
async def get_venue_detail(venue_id: str, request: Request) -> dict[str, Any]:
    """One exchange in full: identity, caps/arming, balance, positions.

    Assembled here rather than in the browser for the same reason ``/holdings``
    is: three round trips become one, and a venue that cannot be reached comes
    back **with its error** instead of leaving the page half-rendered with no
    explanation.

    404 only when the platform does not know the venue at all. A venue that is
    known but unconfigured returns 200 with ``configured: false`` and no balance
    — "you have not connected this exchange" is an answer, not an error.
    """
    venues_payload = await _forward("/api/v1/live/venues", request=request)
    entries = list(venues_payload.get("venues", []))
    entry = next((e for e in entries if str(e.get("venue", "")) == venue_id), None)

    if entry is None:
        unconfigured = next(
            (e for e in _unconfigured_venues({str(e.get("venue", "")) for e in entries}) if e["venue"] == venue_id),
            None,
        )
        if unconfigured is None:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"unknown venue {venue_id!r}",
            )
        return {**unconfigured, "is_default": False}

    record: dict[str, Any] = {**entry, "configured": True, "balance": None, "positions": [], "error": None}
    params = {"venue": venue_id}
    try:
        record["balance"] = await _forward("/api/v1/live/balance", request=request, params=params)
        record["positions"] = await _forward("/api/v1/live/positions", request=request, params=params)
    except HTTPException as exc:
        logger.warning("venue_detail_unavailable", venue=venue_id, detail=str(exc.detail))
        record["error"] = str(exc.detail)
    return record


@router.put("/venues/{venue_id}/caps", summary="Change one venue's real-money caps")
async def put_venue_caps(venue_id: str, request: Request) -> dict[str, Any]:
    """Proxy a cap change to live-execution.

    The caller's ``Authorization`` header is forwarded, so live-execution's
    ``control:risk_override`` check is what actually authorizes this — the
    gateway does not decide. Arming is not settable through here at all;
    live-execution derives it from environment flags.
    """
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    body = await request.json()
    url = f"{_urls.live_execution}/api/v1/live/venues/{venue_id}/caps"
    try:
        response = await _http_client.put(url, headers=_auth_headers(request), json=body, timeout=_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=http_status.HTTP_504_GATEWAY_TIMEOUT, detail="live-execution request timed out"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY, detail="live-execution service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    caps: dict[str, Any] = response.json()
    return caps


@router.delete("/venues/{venue_id}/caps", summary="Revert a venue to its configured caps")
async def delete_venue_caps(venue_id: str, request: Request) -> dict[str, Any]:
    """Proxy the revert to live-execution; it authorizes via the forwarded token."""
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.live_execution}/api/v1/live/venues/{venue_id}/caps"
    try:
        response = await _http_client.delete(url, headers=_auth_headers(request), timeout=_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=http_status.HTTP_504_GATEWAY_TIMEOUT, detail="live-execution request timed out"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY, detail="live-execution service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    caps: dict[str, Any] = response.json()
    return caps


# --- Equity paper account (EI-3) -------------------------------------------
#
# The equity lane is paper-only (live Alpaca deferred). Unlike the crypto
# wallet above (real Binance venue via live-execution), the equity account is
# the INTERNAL paper accounting from portfolio-state. Positions are aggregated
# per equity ticker (net across strategies) and normalized to the same wallet
# shape the dashboard already renders.


async def _get_portfolio(path: str) -> Any | None:
    """GET a portfolio-state endpoint; ``None`` on 404 (no paper state yet)."""
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.portfolio_state}{path}"
    try:
        response = await _http_client.get(url, timeout=_TIMEOUT)
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        logger.error("equity_account_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY,
            detail="portfolio-state service unreachable",
        ) from exc
    if response.status_code == http_status.HTTP_404_NOT_FOUND:
        return None
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text)
    return response.json()


def _is_equity_symbol(symbol: str) -> bool:
    """Equity tickers are plain (``AAPL``); crypto pairs carry a quote leg
    (``BTC-USDT``). This mirrors the platform's NATS-safe symbol convention (D6)."""
    return bool(symbol) and "-" not in symbol


def _aggregate_equity_positions(positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Net per-ticker positions across strategies → one wallet row per symbol."""
    agg: dict[str, dict[str, float]] = {}
    for p in positions:
        symbol = str(p.get("symbol", ""))
        if not _is_equity_symbol(symbol):
            continue
        side = str(p.get("side", ""))
        qty = float(p.get("quantity", 0.0) or 0.0)
        signed = qty if side == "long" else (-qty if side == "short" else 0.0)
        bucket = agg.setdefault(symbol, {"signed_qty": 0.0, "cost": 0.0, "unrealized": 0.0})
        bucket["signed_qty"] += signed
        bucket["cost"] += signed * float(p.get("avg_entry_price", 0.0) or 0.0)
        bucket["unrealized"] += float(p.get("unrealized_pnl", 0.0) or 0.0)
    rows: list[dict[str, Any]] = []
    for symbol, bucket in sorted(agg.items()):
        net = bucket["signed_qty"]
        if abs(net) < 1e-9:
            continue  # flat — omit
        avg_entry = abs(bucket["cost"] / net) if net != 0 else 0.0
        rows.append(
            {
                "symbol": symbol,
                "side": "long" if net > 0 else "short",
                "quantity": str(abs(net)),
                "avg_entry_price": str(round(avg_entry, 4)),
                "unrealized_pnl": str(round(bucket["unrealized"], 2)),
            }
        )
    return rows


@router.get("/equity", summary="Equity paper account (USD cash + equity positions)")
async def get_equity_account(request: Request) -> dict[str, Any]:
    """Internal paper accounting for the equity lane (NOT the Binance wallet)."""
    balance_raw = await _get_portfolio("/api/v1/portfolio/balance?environment=paper")
    positions_raw = await _get_portfolio("/api/v1/portfolio/positions?environment=paper") or []
    balance: dict[str, str] | None = None
    if isinstance(balance_raw, dict):
        balance = {
            "total_equity": str(balance_raw.get("total_equity", 0)),
            "available_balance": str(balance_raw.get("available_balance", 0)),
            "margin_used": str(balance_raw.get("margin_used", 0)),
            "unrealized_pnl": str(balance_raw.get("unrealized_pnl", 0)),
        }
    positions = _aggregate_equity_positions(positions_raw if isinstance(positions_raw, list) else [])
    return {"environment": "paper", "balance": balance, "positions": positions}
