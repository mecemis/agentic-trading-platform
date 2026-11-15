#!/usr/bin/env python3
"""Create NATS JetStream streams for the crypto platform.

Creates the JetStream streams the platform uses:
  MARKET, FEATURES, SIGNALS, ORDERS, PORTFOLIO,
  EVALUATION, GOVERNANCE, SYSTEM, AUDIT

Usage:
    uv run python scripts/setup_nats.py
"""

from __future__ import annotations

import asyncio
import os

import nats
from nats.js.api import RetentionPolicy, StorageType, StreamConfig

NATS_URL = os.environ.get("PLATFORM_NATS_URL", "nats://localhost:4222")

STREAMS: list[dict] = [
    {
        # Right-sized for local dev / supervised testnet runs: a single
        # session typically accumulates ~50-100MB of candle data per
        # symbol/interval over several hours. The previous 10GB
        # allocation was a holdover from a multi-day soak plan and
        # together with the AUDIT stream it pinned ~30GB unnecessarily,
        # contributing to JetStream "insufficient storage resources
        # available" errors when growing other streams.
        "name": "MARKET",
        "subjects": ["market.>"],
        "description": "Market data events (candles, orderbook, trades, health)",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 7 * 24 * 3600,  # 7 days in nanoseconds
        "max_bytes": 2 * 1024**3,  # 2 GB
    },
    {
        "name": "SIGNALS",
        "subjects": ["signals.>"],
        "description": "Strategy intents, sizing results, risk verdicts",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 30 * 24 * 3600,  # 30 days
        "max_bytes": 5 * 1024**3,
    },
    {
        "name": "ORDERS",
        "subjects": ["orders.>"],
        "description": "Order lifecycle events (submitted, filled, cancelled)",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 90 * 24 * 3600,  # 90 days
        "max_bytes": 5 * 1024**3,
    },
    {
        "name": "PORTFOLIO",
        "subjects": ["portfolio.>"],
        "description": "Position, balance, and allocation state changes",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 90 * 24 * 3600,
        "max_bytes": 5 * 1024**3,
    },
    {
        "name": "EVALUATION",
        "subjects": ["evaluation.>"],
        "description": "Strategy evaluation results and metrics",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 180 * 24 * 3600,  # 180 days
        "max_bytes": 2 * 1024**3,
    },
    {
        "name": "GOVERNANCE",
        "subjects": ["governance.>"],
        "description": "Strategy promotion, retirement, and policy events",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 365 * 24 * 3600,  # 1 year
        "max_bytes": 1 * 1024**3,
    },
    {
        "name": "SYSTEM",
        "subjects": ["system.>"],
        "description": "Admin commands, kill switch, heartbeats, health",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 7 * 24 * 3600,
        "max_bytes": 1 * 1024**3,
    },
    {
        # Right-sized for local dev: 20GB allocation was sized for a
        # year of production audit volume and is far above what a
        # single supervised testnet run produces (a few hundred KB).
        # See the MARKET note above for the same tuning rationale.
        "name": "AUDIT",
        "subjects": ["audit.>", "risk.audit"],
        "description": "Audit trail events (append-only, long retention)",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 365 * 24 * 3600,  # 1 year
        "max_bytes": 2 * 1024**3,  # 2 GB
    },
    {
        # llm-research-svc publishes advisory reduce-only event-risk signals on
        # ``research.signal.detected.shadow.*`` (shadow-mode). Nothing consumes
        # it yet; retained 30 days so the outcome worker can join signals to
        # realized market outcomes for Brier calibration. The service also
        # ensures this stream at startup — provisioning it here keeps setup
        # canonical.
        "name": "RESEARCH",
        "subjects": ["research.>"],
        "description": "Advisory LLM event-risk signals (shadow-mode) from llm-research-svc.",
        "retention": RetentionPolicy.LIMITS,
        "max_age": 30 * 24 * 3600,  # 30 days
        "max_bytes": 2 * 1024**3,
    },
]


async def main() -> None:
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()

    print(f"Connected to NATS at {NATS_URL}")
    print(f"Creating {len(STREAMS)} JetStream streams...\n")

    for stream_def in STREAMS:
        config = StreamConfig(
            name=stream_def["name"],
            subjects=stream_def["subjects"],
            description=stream_def["description"],
            retention=stream_def["retention"],
            max_age=stream_def["max_age"],
            max_bytes=stream_def["max_bytes"],
            storage=StorageType.FILE,
            num_replicas=1,
        )

        try:
            info = await js.find_stream_name_by_subject(stream_def["subjects"][0])
            await js.update_stream(config)
            print(f"  [~] Updated stream: {stream_def['name']}")
        except nats.js.errors.NotFoundError:
            # Bug fix: previously a failure inside add_stream here
            # (e.g. "insufficient storage resources available") would
            # propagate out of the loop and skip every subsequent
            # stream. Catch + report so the loop continues and the
            # operator sees the FULL set of failing streams in one
            # output, not just the first.
            try:
                await js.add_stream(config)
                print(f"  [+] Created stream: {stream_def['name']}")
            except Exception as add_exc:  # noqa: BLE001
                print(f"  [!] Stream {stream_def['name']}: {add_exc}")
        except Exception as e:
            # Stream may already exist with these subjects
            try:
                await js.add_stream(config)
                print(f"  [+] Created stream: {stream_def['name']}")
            except Exception:
                print(f"  [!] Stream {stream_def['name']}: {e}")

    # Print stream summary
    print("\nStream summary:")
    print("-" * 60)
    for stream_def in STREAMS:
        try:
            info = await js.stream_info(stream_def["name"])
            msg_count = info.state.messages
            byte_count = info.state.bytes
            print(
                f"  {stream_def['name']:15s} | "
                f"{len(stream_def['subjects'])} subjects | "
                f"{msg_count} msgs | "
                f"{byte_count / 1024:.1f} KB"
            )
        except Exception:
            print(f"  {stream_def['name']:15s} | (info unavailable)")

    await nc.close()
    print("\nNATS setup complete!")


if __name__ == "__main__":
    asyncio.run(main())
