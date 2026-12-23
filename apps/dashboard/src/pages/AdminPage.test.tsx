import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AdminPage } from './AdminPage';
import type { DashboardRisk, RiskStateDto } from '@/types/risk';
import type { AuditEventDto, DashboardAudit } from '@/types/audit';
import { RISK_PARAMETERS } from '@/test/riskFixtures';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardRisk: vi.fn(),
    getDashboardAudit: vi.fn(),
    activateKillSwitch: vi.fn(),
    deactivateKillSwitch: vi.fn(),
    setMaintenanceMode: vi.fn(),
  },
}));

// The research card is wired to its own service and tested on its own.
vi.mock('@/components/ResearchControlCard', () => ({ ResearchControlCard: () => null }));

import { api } from '@/api/client';

const ACTION = { action_id: 'a1', action: 'x', status: 'ok', timestamp: '2026-12-08T10:00:00+00:00', details: {} };

function state(overrides: Partial<RiskStateDto> = {}): RiskStateDto {
  return {
    environment: 'paper',
    kill_switch_active: false,
    kill_switch_reason: null,
    maintenance_mode: false,
    global_risk_multiplier: 0.5,
    disabled_symbols: ['DOGE-USDT'],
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
    limits: { environment: 'paper', global_risk_multiplier: 0.5, checks: [], parameters: RISK_PARAMETERS },
    evaluations: { items: [], total: 0 },
    ...overrides,
  };
}

function auditEvent(overrides: Partial<AuditEventDto> = {}): AuditEventDto {
  return {
    id: 1,
    event_id: 'e1',
    event_type: 'audit.admin.risk_multiplier_set',
    source: 'api-gateway',
    environment: 'paper',
    trace_id: null,
    actor: 'operator',
    action: 'risk_multiplier_set',
    target: '',
    payload: {},
    metadata: {},
    created_at: '2026-12-07T18:35:17+00:00',
    ...overrides,
  };
}

function audit(overrides: Partial<DashboardAudit> = {}): DashboardAudit {
  return {
    timestamp: '2026-12-08T10:00:00+00:00',
    events: {
      items: [
        auditEvent({}),
        auditEvent({ event_id: 'e2', event_type: 'risk.evaluation.completed', source: 'risk-engine', actor: null, action: 'evaluate', target: 'BTC-USDT' }),
      ],
      total: 9,
      limit: 100,
      offset: 0,
    },
    ...overrides,
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AdminPage />
    </QueryClientProvider>,
  );
}

function parameter(label: string): string | null {
  return screen.getByText(label).closest('.card-alt')?.textContent ?? null;
}

beforeEach(() => {
  vi.mocked(api.getDashboardRisk).mockResolvedValue(risk());
  vi.mocked(api.getDashboardAudit).mockResolvedValue(audit());
  vi.mocked(api.activateKillSwitch).mockReset().mockResolvedValue(ACTION);
  vi.mocked(api.deactivateKillSwitch).mockReset().mockResolvedValue(ACTION);
  vi.mocked(api.setMaintenanceMode).mockReset().mockResolvedValue(ACTION);
});

describe('AdminPage controls', () => {
  test('shows the live guard state, configured parameters and disabled symbols', async () => {
    renderPage();

    expect(await screen.findByText('DOGE-USDT')).toBeInTheDocument();
    expect(api.getDashboardRisk).toHaveBeenCalledWith('paper');
    expect(parameter('Max Drawdown')).toContain('15%');
    expect(parameter('Max Notional per Trade')).toContain('$50,000.00');
    expect(parameter('Max Open Positions')).toContain('20');
    expect(parameter('Portfolio Leverage Cap')).toContain('10×');
    expect(parameter('Stale Data Threshold')).toContain('60 s');
    expect(screen.getByText(/Operator multiplier 0\.50×/)).toBeInTheDocument();
  });

  test('activates the kill switch only with a reason and the typed confirmation', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Activate Kill Switch' }));
    const dialog = screen.getByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Activate Kill Switch' });

    fireEvent.change(within(dialog).getByLabelText(/Type/), { target: { value: 'KILL' } });
    expect(confirm).toBeDisabled();

    fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: '  feed outage  ' } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);

    await waitFor(() => expect(api.activateKillSwitch).toHaveBeenCalledWith('feed outage', 'paper'));
  });

  test('the kill switch and maintenance say off or on, not healthy', async () => {
    renderPage();

    const status = (await screen.findByText('Kill Switch:')).closest('.admin-status') as HTMLElement;
    expect(within(status).queryByText('healthy')).not.toBeInTheDocument();
    expect(within(status).getAllByText('off')).toHaveLength(2);
  });

  test('an engaged kill switch says so', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(risk({ state: state({ kill_switch_active: true }) }));
    renderPage();

    const status = (await screen.findByText('Kill Switch:')).closest('.admin-status') as HTMLElement;
    expect(within(status).getByText('engaged')).toBeInTheDocument();
  });

  test('an active kill switch shows its reason and can be deactivated', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(
      risk({ state: state({ kill_switch_active: true, kill_switch_reason: 'feed outage' }) }),
    );
    renderPage();

    expect(await screen.findByText(/feed outage/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Kill Switch' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Deactivate' }));

    await waitFor(() => expect(api.deactivateKillSwitch).toHaveBeenCalledWith('paper'));
  });

  test('enters maintenance mode after confirmation', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Enter Maintenance' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Enter Maintenance' }));

    await waitFor(() => expect(api.setMaintenanceMode).toHaveBeenCalledWith(true, 'paper'));
  });

  test('a failed action is reported', async () => {
    vi.mocked(api.setMaintenanceMode).mockRejectedValue(new Error('API error: risk-engine down'));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Enter Maintenance' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Enter Maintenance' }));

    expect(await screen.findByText('API error: risk-engine down')).toBeInTheDocument();
  });

  test('without the risk state the controls are withheld', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(
      risk({ state: { error: 'connection refused', url: 'http://risk' }, limits: { error: 'connection refused', url: 'http://risk' } }),
    );
    renderPage();

    expect(await screen.findByText('Risk state unavailable: connection refused')).toBeInTheDocument();
    expect(screen.getByText('Risk parameters unavailable: connection refused')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Activate Kill Switch' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Enter Maintenance' })).not.toBeInTheDocument();
  });
});

describe('AdminPage audit log', () => {
  test('lists the newest audit events', async () => {
    renderPage();
    fireEvent.click(screen.getByRole('button', { name: 'Audit Log' }));

    expect(await screen.findByText('risk.evaluation.completed')).toBeInTheDocument();
    expect(screen.getByText('audit.admin.risk_multiplier_set')).toBeInTheDocument();
    expect(screen.getByText('system')).toBeInTheDocument();
    expect(screen.getByText('Most recent 2 of 9 audit events')).toBeInTheDocument();
  });

  test('an unreachable audit service is reported', async () => {
    vi.mocked(api.getDashboardAudit).mockResolvedValue(audit({ events: { error: 'timeout', url: 'http://audit' } }));
    renderPage();
    fireEvent.click(screen.getByRole('button', { name: 'Audit Log' }));

    expect(await screen.findByText('Audit log unavailable: timeout')).toBeInTheDocument();
  });
});
