import { describe, expect, test } from 'vitest';
import { healthRows, healthStats } from './health';
import type { SystemHealth } from '@/types/overview';

const NOW = Date.parse('2026-12-07T12:00:00Z');

const health: SystemHealth = {
  status: 'degraded',
  timestamp: '2026-12-07T12:00:00+00:00',
  healthy_count: 2,
  total_count: 3,
  services: {
    risk_engine: {
      service: 'risk_engine',
      status: 'ok',
      version: '0.1.0',
      started_at: '2026-12-07T10:00:00+00:00',
      latency_ms: 20,
    },
    audit: { service: 'audit', status: 'ok', version: '0.2.0', latency_ms: 10 },
    narrative: { service: 'narrative', status: 'unhealthy', error: 'connection refused', latency_ms: null },
  },
};

describe('healthRows', () => {
  test('maps each service, sorted by name, with uptime from its start time', () => {
    const rows = healthRows(health, NOW);

    expect(rows.map((r) => r.name)).toEqual(['audit', 'narrative', 'risk_engine']);
    expect(rows[2]).toEqual({
      name: 'risk_engine',
      status: 'healthy',
      latencyMs: 20,
      version: '0.1.0',
      uptimeMs: 2 * 3_600_000,
      error: null,
    });
  });

  test('a service without a start time or reply has no uptime, latency or version', () => {
    const [audit, narrative] = healthRows(health, NOW);

    expect(audit.uptimeMs).toBeNull();
    expect(narrative).toMatchObject({
      status: 'down',
      latencyMs: null,
      version: null,
      uptimeMs: null,
      error: 'connection refused',
    });
  });
});

describe('healthStats', () => {
  test('counts statuses and averages only the latencies that were measured', () => {
    expect(healthStats(healthRows(health, NOW))).toEqual({ healthy: 2, degraded: 0, down: 1, avgLatencyMs: 15 });
  });

  test('no measured latency gives no average', () => {
    expect(healthStats([])).toEqual({ healthy: 0, degraded: 0, down: 0, avgLatencyMs: null });
  });
});
