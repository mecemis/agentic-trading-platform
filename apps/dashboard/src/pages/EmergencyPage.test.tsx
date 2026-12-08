import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { EmergencyPage } from './EmergencyPage';
import type { DashboardRisk, RiskStateDto } from '@/types/risk';
import { RISK_PARAMETERS } from '@/test/riskFixtures';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardRisk: vi.fn(),
    activateKillSwitch: vi.fn(),
    deactivateKillSwitch: vi.fn(),
    setMaintenanceMode: vi.fn(),
  },
}));

import { api } from '@/api/client';

const ACTION = { action_id: 'a1', action: 'x', status: 'ok', timestamp: '2026-12-08T10:00:00+00:00', details: {} };

function state(overrides: Partial<RiskStateDto> = {}): RiskStateDto {
  return {
    environment: 'paper',
    kill_switch_active: false,
    kill_switch_reason: null,
    maintenance_mode: false,
    global_risk_multiplier: 1,
    disabled_symbols: [],
    updated_at: '2026-12-08T10:00:00+00:00',
    daily_pnl: 0,
    daily_loss_count: 0,
    current_drawdown_pct: 0,
    open_position_count: 0,
    gross_exposure: 0,
    net_exposure: 0,
    ...overrides,
  };
}

function risk(overrides: Partial<DashboardRisk> = {}): DashboardRisk {
  return {
    timestamp: '2026-12-08T10:00:00+00:00',
    environment: 'paper',
    state: state(),
    limits: { environment: 'paper', global_risk_multiplier: 1, checks: [], parameters: RISK_PARAMETERS },
    evaluations: { items: [], total: 0 },
    ...overrides,
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <EmergencyPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const confirmSpy = vi.spyOn(window, 'confirm');
const fetchSpy = vi.spyOn(globalThis, 'fetch');

beforeEach(() => {
  vi.mocked(api.getDashboardRisk).mockResolvedValue(risk());
  vi.mocked(api.activateKillSwitch).mockReset().mockResolvedValue(ACTION);
  vi.mocked(api.deactivateKillSwitch).mockReset().mockResolvedValue(ACTION);
  vi.mocked(api.setMaintenanceMode).mockReset().mockResolvedValue(ACTION);
});

afterEach(() => {
  confirmSpy.mockClear();
  fetchSpy.mockClear();
});

describe('EmergencyPage', () => {
  test('activates the paper kill switch through the audited admin action', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Activate Kill Switch' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'exchange outage' } });
    fireEvent.change(within(dialog).getByLabelText(/Type/), { target: { value: 'KILL' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Activate Kill Switch' }));

    await waitFor(() => expect(api.activateKillSwitch).toHaveBeenCalledWith('exchange outage', 'paper'));
    expect(api.getDashboardRisk).toHaveBeenCalledWith('paper');
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  test('an engaged kill switch shows its reason and can be released', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(
      risk({ state: state({ kill_switch_active: true, kill_switch_reason: 'exchange outage' }) }),
    );
    renderPage();

    expect(await screen.findByText(/exchange outage/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Kill Switch' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Deactivate' }));

    await waitFor(() => expect(api.deactivateKillSwitch).toHaveBeenCalledWith('paper'));
  });

  test('offers no force-close and says open positions stay open', async () => {
    renderPage();

    await screen.findByRole('button', { name: 'Activate Kill Switch' });
    expect(screen.queryByRole('button', { name: /force close/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Open positions are not closed/)).toBeInTheDocument();
  });

  test('without the risk state the controls are withheld and the failure is shown', async () => {
    vi.mocked(api.getDashboardRisk).mockRejectedValue(new Error('API error: 502 Bad Gateway'));
    renderPage();

    expect(await screen.findByText('Risk state unavailable: API error: 502 Bad Gateway')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Activate Kill Switch' })).not.toBeInTheDocument();
  });
});

test('links back to the dashboard', async () => {
  renderPage();

  expect(await screen.findByRole('link', { name: '← Back to the dashboard' })).toHaveAttribute('href', '/overview');
});
