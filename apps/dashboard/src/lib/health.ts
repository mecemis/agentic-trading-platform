// Pure mapping from the gateway's /system/health to the service health page.
import type { ServiceStatus } from '@/types';
import type { SystemHealth } from '@/types/overview';
import { normaliseStatus } from './overview';

export interface HealthRow {
  readonly name: string;
  readonly status: ServiceStatus;
  readonly latencyMs: number | null;
  readonly version: string | null;
  readonly uptimeMs: number | null;
  readonly error: string | null;
}

export interface HealthStats {
  readonly healthy: number;
  readonly degraded: number;
  readonly down: number;
  readonly avgLatencyMs: number | null;
}

function uptimeMs(startedAt: string | null | undefined, nowMs: number): number | null {
  if (!startedAt) return null;
  const started = Date.parse(startedAt);
  return Number.isNaN(started) ? null : Math.max(0, nowMs - started);
}

export function healthRows(health: SystemHealth, nowMs: number): HealthRow[] {
  return Object.values(health.services)
    .map((s) => ({
      name: s.service,
      status: normaliseStatus(s.status),
      latencyMs: s.latency_ms ?? null,
      version: s.version ?? null,
      uptimeMs: uptimeMs(s.started_at, nowMs),
      error: s.error ?? null,
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export function healthStats(rows: readonly HealthRow[]): HealthStats {
  const count = (status: ServiceStatus) => rows.filter((r) => r.status === status).length;
  const latencies = rows.flatMap((r) => (r.latencyMs === null ? [] : [r.latencyMs]));
  return {
    healthy: count('healthy'),
    degraded: count('degraded'),
    down: count('down'),
    avgLatencyMs: latencies.length === 0 ? null : latencies.reduce((a, b) => a + b, 0) / latencies.length,
  };
}
