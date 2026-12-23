import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { IncidentsPage } from './IncidentsPage';
import type { DashboardNotifications, NotificationItem } from '@/types/notifications';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardNotifications: vi.fn(),
  },
}));

import { api } from '@/api/client';

const recent = new Date(Date.now() - 60 * 60 * 1000).toISOString();

const items: NotificationItem[] = [
  {
    id: 'am-1',
    received_at: recent,
    source: 'alertmanager',
    severity: 'critical',
    title: 'EventDlqRateHigh',
    text: 'DLQ rate high (feature-engine-svc)',
    status: 'firing',
  },
  {
    id: 'ev-1',
    received_at: recent,
    source: 'event',
    severity: 'warning',
    title: 'gov.kill_switch.released',
    text: 'Kill switch released (paper) by operator-1: drill over',
    status: null,
  },
];

const payload: DashboardNotifications = {
  timestamp: '2026-12-07T12:00:00+00:00',
  notifications: { items, limit: 200 },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <IncidentsPage />
    </QueryClientProvider>,
  );
}

describe('IncidentsPage (alerts & notifications)', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardNotifications).mockReset();
  });

  test('lists the feed with severity, source and message', async () => {
    vi.mocked(api.getDashboardNotifications).mockResolvedValue(payload);

    renderPage();

    const alertRow = (await screen.findByText('EventDlqRateHigh')).closest('tr');
    const cells = within(alertRow as HTMLElement);
    expect(cells.getByText('DLQ rate high (feature-engine-svc)')).toBeInTheDocument();
    expect(cells.getByText('Alertmanager')).toBeInTheDocument();
    expect(cells.getByText('firing')).toBeInTheDocument();
    // A platform event reads as what happened, then who and why.
    expect(screen.getByText('Kill switch released')).toBeInTheDocument();
    expect(screen.getByText('paper · operator-1: drill over')).toBeInTheDocument();
  });

  test('KPIs count the last 24 hours', async () => {
    vi.mocked(api.getDashboardNotifications).mockResolvedValue(payload);

    renderPage();

    await screen.findByText('EventDlqRateHigh');
    const critical = screen.getByText('Critical (24h)').closest('.metric-card');
    expect(within(critical as HTMLElement).getByText('1')).toBeInTheDocument();
    const total = screen.getByText('Total (24h)').closest('.metric-card');
    expect(within(total as HTMLElement).getByText('2')).toBeInTheDocument();
  });

  test('an empty feed says so', async () => {
    vi.mocked(api.getDashboardNotifications).mockResolvedValue({ ...payload, notifications: { items: [], limit: 200 } });

    renderPage();

    expect(await screen.findByText('No notifications yet')).toBeInTheDocument();
  });

  test('a failed feed read shows Unavailable and no counts', async () => {
    vi.mocked(api.getDashboardNotifications).mockResolvedValue({ ...payload, notifications: { error: 'down' } });

    renderPage();

    expect(await screen.findByText('Unavailable')).toBeInTheDocument();
    expect(screen.queryByText('EventDlqRateHigh')).not.toBeInTheDocument();
  });

  test('a failed request shows the error state', async () => {
    vi.mocked(api.getDashboardNotifications).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
  });
});
