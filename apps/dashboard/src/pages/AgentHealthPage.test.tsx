import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AgentHealthPage } from './AgentHealthPage';
import type { SystemHealth } from '@/types/overview';

vi.mock('@/api/client', () => ({
  api: {
    getSystemHealth: vi.fn(),
  },
}));

import { api } from '@/api/client';

const startedTwoHoursAgo = new Date(Date.now() - (2 * 60 + 5) * 60_000).toISOString();

const health: SystemHealth = {
  status: 'degraded',
  timestamp: new Date().toISOString(),
  healthy_count: 2,
  total_count: 3,
  services: {
    risk_engine: {
      service: 'risk_engine',
      status: 'ok',
      version: '0.1.0',
      started_at: startedTwoHoursAgo,
      latency_ms: 20,
    },
    audit: { service: 'audit', status: 'ok', version: '0.2.0', started_at: startedTwoHoursAgo, latency_ms: 10 },
    narrative: { service: 'narrative', status: 'unhealthy', error: 'connection refused', latency_ms: null },
  },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AgentHealthPage />
    </QueryClientProvider>,
  );
}

function kpi(label: string): HTMLElement {
  return screen.getByText(label).closest('.metric-card') as HTMLElement;
}

describe('AgentHealthPage (service health)', () => {
  beforeEach(() => {
    vi.mocked(api.getSystemHealth).mockReset();
  });

  test('lists every service with latency, version, uptime and error', async () => {
    vi.mocked(api.getSystemHealth).mockResolvedValue(health);

    renderPage();

    await screen.findAllByText('risk_engine');
    const table = screen.getByRole('table');
    const risk = within(table).getByText('risk_engine').closest('tr') as HTMLElement;
    expect(within(risk).getByText('20ms')).toBeInTheDocument();
    expect(within(risk).getByText('0.1.0')).toBeInTheDocument();
    expect(within(risk).getByText('2h 5m')).toBeInTheDocument();
    const narrative = within(table).getByText('narrative').closest('tr') as HTMLElement;
    expect(within(narrative).getByText('connection refused')).toBeInTheDocument();
  });

  test('KPIs count statuses and average the measured latencies', async () => {
    vi.mocked(api.getSystemHealth).mockResolvedValue(health);

    renderPage();

    await screen.findAllByText('risk_engine');
    expect(within(kpi('Total Services')).getByText('3')).toBeInTheDocument();
    expect(within(kpi('Healthy')).getByText('2')).toBeInTheDocument();
    expect(within(kpi('Down')).getByText('1')).toBeInTheDocument();
    expect(within(kpi('Avg Latency')).getByText('15')).toBeInTheDocument();
  });

  test('a failed request shows the error and no counts', async () => {
    vi.mocked(api.getSystemHealth).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
    expect(within(kpi('Total Services')).getByText('—')).toBeInTheDocument();
  });
});
