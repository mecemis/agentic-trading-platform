# ADR-002: Mandatory Clock Abstraction

## Status: Accepted

## Context

Backtesting requires replaying historical events through the same code that runs live. Any call to `datetime.now()` or `time.time()` in service code creates a lookahead bug — the service sees the real current time instead of the simulated historical time.

## Decision

1. All services MUST use `platform_config.get_clock().now()` instead of `datetime.now()`
2. CI enforces this via `make check-clock` which greps for banned patterns
3. Two implementations: `WallClock` (production) and `SimulationClock` (backtesting)
4. The clock is a module-level singleton, set at service startup

## Consequences

- Backtesting results are reliable (no lookahead contamination)
- Every service has a hard dependency on `platform-config`
- New developers must learn this convention (enforced by CI, not just documentation)
- `SimulationClock` enables deterministic testing of time-dependent logic
