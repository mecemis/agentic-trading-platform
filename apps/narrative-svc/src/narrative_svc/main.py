"""CLI entry point -- run one monitoring cycle and emit the dashboard outputs.

Free-first: CoinGecko categories (narratives) + CoinGecko markets (tokens) +
DeFiLlama protocols (TVL). Read-only — no trading.

Two modes (``main`` picks based on env):
* default / smoke      -> in-memory store (no persistence)
* NARRATIVE_PERSIST=1  -> Postgres store at DATABASE_URL (history compounds; this
                          is what a daily scheduled job runs)
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.adapters import (
    CoinGeckoAdapter,
    CoinGeckoCategoryMembersAdapter,
    CoinGeckoDevActivityAdapter,
    CoinGeckoGlobalAdapter,
    CoinGeckoMarketsAdapter,
    CoinMarketCapMarketsAdapter,
    DeFiLlamaAdapter,
    DeFiLlamaUnlocksAdapter,
    DuneSmartMoneyAdapter,
    SoSoValueAllocationAdapter,
    SoSoValueEtfAdapter,
    SoSoValueFundraisingAdapter,
    StablecoinSupplyAdapter,
)
from narrative_svc.adapters.base import SourceAdapter
from narrative_svc.adapters.coingecko_pacing import CoinGeckoPacer
from narrative_svc.narrative.rollup import narrative_tvl_observations
from narrative_svc.narrative.tracker import NarrativeTracker
from narrative_svc.output import build_narrative_radar
from narrative_svc.scoring.scorer import TokenScorer
from narrative_svc.store import InMemoryFeatureStore
from narrative_svc.store.base import FeatureStore
from narrative_svc.store.snapshots import SnapshotStore, make_postgres_backends
from narrative_svc.views import build_dashboard_views, persist_dashboard_views
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)
_HEADERS = {"User-Agent": "narrative-svc/0.1 (research monitoring)"}
# How many top narratives to drill into for member tokens each cycle (one
# CoinGecko category call each — kept small to respect free-tier rate limits).
_MEMBERSHIP_TOP_K = 10
# How many top tokens to fetch dev-activity for (one CoinGecko coin call each —
# bounded for the free rate limit). Targeted at the top *scored opportunities* (not
# raw market cap, which is dominated by stablecoins/BTC/ETH that aren't opportunities).
_DEV_TOP_K = 30


async def _top_scored_tokens(store: FeatureStore, now: datetime, k: int) -> list[tuple[str, str | None]]:
    """(id, symbol) of the top-k scored opportunities — drives the dev-activity and VC
    fundraising drills so they land on the tokens the dashboard actually shows, not the
    largest-cap excluded majors."""
    scored = await TokenScorer(store).score(now)
    return [(s.token_id, s.symbol) for s in sorted(scored, key=lambda s: s.score, reverse=True)[:k]]


async def _sosovalue_currency_map(client: httpx.AsyncClient) -> dict[str, str]:
    """SYMBOL -> SoSoValue currency_id (one call; the fundraising drill maps our tokens
    by symbol into SoSoValue's currency universe)."""
    resp = await client.get("/openapi/v1/currencies")
    resp.raise_for_status()
    rows = resp.json().get("data") or []
    return {r["symbol"].upper(): r["currency_id"] for r in rows if r.get("symbol") and r.get("currency_id")}


async def _coingecko_contract_index(
    cg: httpx.AsyncClient, chain: str = "ethereum"
) -> tuple[dict[str, str], dict[str, str]]:
    """(contract->gecko_id, symbol->gecko_id) for one chain, from a single CoinGecko
    ``/coins/list?include_platform=true`` call. The Dune smart-money drill maps its
    on-chain rows back to our tokens by contract (precise); the symbol map is the
    fallback, restricted to chain-resident + unambiguous symbols to avoid collisions."""
    resp = await cg.get("/api/v3/coins/list?include_platform=true")
    resp.raise_for_status()
    contract_to_id: dict[str, str] = {}
    by_symbol: dict[str, list[str]] = {}
    for coin in resp.json():
        gid = coin.get("id")
        addr = (coin.get("platforms") or {}).get(chain)
        if not gid or not addr:
            continue
        contract_to_id[addr.lower()] = gid
        sym = (coin.get("symbol") or "").upper()
        if sym:
            by_symbol.setdefault(sym, []).append(gid)
    symbol_to_id = {sym: ids[0] for sym, ids in by_symbol.items() if len(ids) == 1}
    return contract_to_id, symbol_to_id


async def _defillama_unlock_slugs(
    datasets: httpx.AsyncClient, protocols: httpx.AsyncClient, token_ids: set[str]
) -> dict[str, str]:
    """Map our token ids (== CoinGecko gecko_ids) -> DeFiLlama emission slugs. The free
    emissions CDN lists which protocols have schedules; /protocols carries gecko_id->slug
    (so slugs that differ from the gecko_id still map, e.g. eigenlayer->eigencloud)."""
    el = await datasets.get("/emissionsProtocolsList")
    el.raise_for_status()
    emission_slugs = set(el.json())
    pr = await protocols.get("/protocols")
    pr.raise_for_status()
    gecko_to_slug: dict[str, str] = {}
    for p in pr.json():
        gid, slug = p.get("gecko_id"), p.get("slug")
        if gid and slug and slug in emission_slugs:
            gecko_to_slug.setdefault(gid, slug)
    out: dict[str, str] = {}
    for tid in token_ids:
        slug = gecko_to_slug.get(tid) or (tid if tid in emission_slugs else None)
        if slug:
            out[tid] = slug
    return out


async def _run_cycle(store: FeatureStore, snapshot_store: SnapshotStore | None = None) -> dict[str, Any]:
    """Ingest the free sources, build the radar, drill into the top narratives for
    member tokens, then materialize every dashboard view. When a snapshot store is
    given, persist those rendered views so the read API serves them directly."""
    now = get_clock().now()
    cmc_key = os.environ.get("NARRATIVE_COINMARKETCAP_KEY", "")
    # A CoinGecko Demo key authenticates every CoinGecko drill (categories, markets,
    # members, global, dev) in one place — raises the rate limit so the members/dev
    # drills stop 429-ing on the free tier. No-op when unset.
    cg_key = os.environ.get("NARRATIVE_COINGECKO_KEY", "")
    cg_headers = {**_HEADERS, "x-cg-demo-api-key": cg_key} if cg_key else _HEADERS
    # SoSoValue Data API key authenticates the US-spot-ETF flow drill. No-op when unset.
    soso_key = os.environ.get("NARRATIVE_SOSOVALUE_KEY", "")
    soso_headers = {**_HEADERS, "x-soso-api-key": soso_key} if soso_key else _HEADERS
    # Dune key authenticates the free /sql/execute smart-money DEX-netflow drill. No-op when unset.
    dune_key = os.environ.get("NARRATIVE_DUNE_KEY", "")
    async with (
        httpx.AsyncClient(base_url="https://api.coingecko.com", timeout=60, headers=cg_headers) as cg,
        httpx.AsyncClient(base_url="https://api.llama.fi", timeout=60, headers=_HEADERS) as llama,
        httpx.AsyncClient(base_url="https://stablecoins.llama.fi", timeout=60, headers=_HEADERS) as stables,
        httpx.AsyncClient(base_url="https://pro-api.coinmarketcap.com", timeout=60, headers=_HEADERS) as cmc,
        httpx.AsyncClient(base_url="https://openapi.sosovalue.com", timeout=60, headers=soso_headers) as soso,
        httpx.AsyncClient(base_url="https://defillama-datasets.llama.fi", timeout=60, headers=_HEADERS) as dld,
        httpx.AsyncClient(
            base_url="https://api.dune.com", timeout=120, headers={**_HEADERS, "X-DUNE-API-KEY": dune_key}
        ) as dune,
    ):
        adapters: list[SourceAdapter] = [
            CoinGeckoAdapter(cg),
            CoinGeckoGlobalAdapter(cg),
            CoinGeckoMarketsAdapter(cg),
            DeFiLlamaAdapter(llama),
            StablecoinSupplyAdapter(stables),
        ]
        # CMC enrichment (multi-horizon momentum + VC/listing tags) — key-gated, skip if unset.
        if cmc_key:
            adapters.append(CoinMarketCapMarketsAdapter(cmc, cmc_key))
        # SoSoValue US-spot-ETF net flows (institutional bid) — key-gated, skip if unset.
        if soso_key:
            adapters.append(SoSoValueEtfAdapter(soso))
        for adapter in adapters:
            try:
                new_rows = await store.append(await adapter.fetch(now))
                logger.info("ingested", adapter=adapter.name, new_rows=new_rows)
            except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
                logger.error("adapter_failed", adapter=adapter.name, error=str(exc))

        # Provisional radar to pick the top narratives to drill into for members.
        provisional = build_narrative_radar(await NarrativeTracker(store).snapshot(now), generated_at=now)
        top_ids = [n["id"] for n in provisional["narratives"][:_MEMBERSHIP_TOP_K]]
        # One pacer for both CoinGecko drills: its spacing has to cover all of their calls.
        cg_pacer = CoinGeckoPacer()
        try:
            new_rows = await store.append(await CoinGeckoCategoryMembersAdapter(cg, top_ids, pacer=cg_pacer).fetch(now))
            logger.info("ingested", adapter="coingecko_members", new_rows=new_rows, narratives=len(top_ids))
        except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
            logger.error("adapter_failed", adapter="coingecko_members", error=str(exc))

        # Quality / conviction drills for the top scored opportunities.
        top_tokens = await _top_scored_tokens(store, now, _DEV_TOP_K)
        dev_tokens = [token_id for token_id, _ in top_tokens]
        try:
            new_rows = await store.append(await CoinGeckoDevActivityAdapter(cg, dev_tokens, pacer=cg_pacer).fetch(now))
            logger.info("ingested", adapter="coingecko_dev", new_rows=new_rows, tokens=len(dev_tokens))
        except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
            logger.error("adapter_failed", adapter="coingecko_dev", error=str(exc))

        # SoSoValue per-token enrichment (shared currency map): VC fundraising +
        # insider allocation. 3.5s/call keeps each ~30-token drill under the 20/min limit.
        if soso_key:
            try:
                currency_map = await _sosovalue_currency_map(soso)
            except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
                logger.error("adapter_failed", adapter="sosovalue_currency_map", error=str(exc))
                currency_map = {}
            soso_drills = (
                (
                    "sosovalue_fundraising",
                    SoSoValueFundraisingAdapter(soso, currency_map, top_tokens, request_interval=3.5),
                ),
                (
                    "sosovalue_allocation",
                    SoSoValueAllocationAdapter(soso, currency_map, top_tokens, request_interval=3.5),
                ),
            )
            for label, adapter in soso_drills:
                try:
                    new_rows = await store.append(await adapter.fetch(now))
                    logger.info("ingested", adapter=label, new_rows=new_rows, tokens=len(top_tokens))
                except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
                    logger.error("adapter_failed", adapter=label, error=str(exc))

        # Unlock timing (DeFiLlama emissions CDN, free) — feeds the scorer's acute-risk hook.
        try:
            slug_map = await _defillama_unlock_slugs(dld, llama, {tid for tid, _ in top_tokens})
            new_rows = await store.append(await DeFiLlamaUnlocksAdapter(dld, slug_map, top_tokens).fetch(now))
            logger.info("ingested", adapter="defillama_unlocks", new_rows=new_rows, mapped=len(slug_map))
        except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
            logger.error("adapter_failed", adapter="defillama_unlocks", error=str(exc))

        # Smart-money net DEX inflow (Dune dex.trades via free /sql/execute) — one cheap
        # bounded query, mapped to our tokens by contract. Display-only filter, key-gated.
        if dune_key:
            try:
                contract_to_id, symbol_to_id = await _coingecko_contract_index(cg)
                dune_adapter = DuneSmartMoneyAdapter(dune, contract_to_id, symbol_to_id=symbol_to_id)
                new_rows = await store.append(await dune_adapter.fetch(now))
                logger.info("ingested", adapter="dune_smart_money", new_rows=new_rows, mapped=len(contract_to_id))
            except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
                logger.error("adapter_failed", adapter="dune_smart_money", error=str(exc))

    # Rollup: narrative TVL summed from member-token protocols (store-only, no
    # network) so the radar carries TVL, then materialize every dashboard view.
    await store.append(await narrative_tvl_observations(store, now))
    views = await build_dashboard_views(store, now)
    if snapshot_store is not None:
        await persist_dashboard_views(snapshot_store, views, now)
    return {
        **views,
        "generated_at": now,
        "n_narratives": len(views["radar"]["narratives"]),
        "n_tokens": len(await store.entities("token", as_of=now)),
        "n_protocols": len(await store.entities("protocol")),
        "n_member_narratives": len(views["narrative_tokens"]),
    }


async def run_cycle(store: FeatureStore, snapshot_store: SnapshotStore) -> None:
    """One persistent cycle on stores the caller owns (the read API's scheduler)."""
    await _run_cycle(store, snapshot_store)


async def run_live() -> dict[str, Any]:
    """In-memory smoke cycle (no persistence)."""
    return await _run_cycle(InMemoryFeatureStore())


async def run_persistent_ingest(database_url: str) -> dict[str, Any]:
    """Persistent cycle -> Postgres. This is what a daily scheduled job runs.

    Writes both the observation history and the materialized dashboard snapshots
    the read API serves.
    """
    store, snapshot_store, engine = make_postgres_backends(database_url)
    try:
        return await _run_cycle(store, snapshot_store)
    finally:
        await engine.dispose()


def _print_summary(result: dict[str, Any], *, persisted: bool) -> None:
    radar = result["radar"]
    opps = result["opportunities"]
    mode = "persisted -> postgres" if persisted else "in-memory (smoke)"
    tiers = {t: len(v) for t, v in opps["by_risk_tier"].items()}
    print(
        f"\n[{mode}] narratives: {result['n_narratives']}  |  tokens: {result['n_tokens']}  "
        f"|  protocols: {result['n_protocols']}"
    )
    print(f"generated_at: {radar['generated_at']}")
    print(f"lifecycle distribution: { {k: len(v) for k, v in radar['by_stage'].items()} }")
    print(f"risk tiers: {tiers}")
    print("\ntop low-risk opportunities (by score):")
    print(f"{'token':<28} {'score':>6} {'mcap($B)':>9} {'tier':>7}")
    for t in opps["by_risk_tier"]["low"][:12]:
        mcap_b = (t["market_cap"] or 0) / 1e9
        print(f"{(t['name'] or t['id'])[:28]:<28} {t['score']:>6.2f} {mcap_b:>9.1f} {t['risk_tier']:>7}")


def main() -> None:
    database_url = os.environ.get("DATABASE_URL") or os.environ.get("PLATFORM_DATABASE_URL", "")
    persist = os.environ.get("NARRATIVE_PERSIST", "").lower() in ("1", "true", "yes")
    if persist and database_url:
        result = asyncio.run(run_persistent_ingest(database_url))
        _print_summary(result, persisted=True)
    else:
        result = asyncio.run(run_live())
        _print_summary(result, persisted=False)
        for name, payload in (("narrative_radar", result["radar"]), ("opportunities", result["opportunities"])):
            with open(f"{name}.json", "w") as f:
                json.dump(payload, f, indent=2)
        print("\ndashboard-ready: narrative_radar.json + opportunities.json")


if __name__ == "__main__":
    main()
