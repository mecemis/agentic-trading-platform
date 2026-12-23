import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { StrategiesPage } from './StrategiesPage';
import type { DashboardStrategies, RegistryStrategyDto } from '@/types/strategies';
import type { BacktestJob } from '@/types/ops';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardStrategies: vi.fn(),
    getStrategyTemplates: vi.fn(),
    createStrategy: vi.fn(),
    getPromotion: vi.fn(),
    advanceStrategy: vi.fn(),
    approveStrategy: vi.fn(),
    pauseStrategy: vi.fn(),
    resumeStrategy: vi.fn(),
  },
}));
vi.mock('@/api/ops', () => ({
  opsApi: {
    listBacktests: vi.fn(),
    listBacktestResults: vi.fn(),
  },
}));

import { api } from '@/api/client';
import { opsApi } from '@/api/ops';

function strategy(id: string, over: Partial<RegistryStrategyDto> = {}): RegistryStrategyDto {
  return {
    id: `uuid-${id}`,
    strategy_id: id,
    name: `${id} name`,
    family: 'momentum',
    version_major: 1,
    version_minor: 0,
    version_patch: 2,
    symbols: ['BTC-USDT'],
    intervals: ['1h'],
    current_stage: 'sandbox',
    is_active: true,
    deactivation_reason: null,
    max_allocation_pct: 10,
    ...over,
  };
}

const payload: DashboardStrategies = {
  timestamp: '2026-12-07T12:00:00+00:00',
  environment: 'paper',
  strategies: {
    items: [
      strategy('sma-cross'),
      strategy('donchian', { family: 'breakout', current_stage: 'live' }),
      strategy('old-rsi', { current_stage: 'retired', is_active: false, deactivation_reason: 'drawdown' }),
    ],
    total: 3,
  },
  analytics: {
    gross_exposure: '0',
    net_exposure: '0',
    concentration_hhi: 0,
    asset_exposures: [],
    strategy_exposures: [
      {
        strategy_id: 'sma-cross',
        allocated_weight: 0,
        current_weight: 0,
        position_count: 1,
        pnl_contribution: '-25.5',
      },
    ],
  },
};

const job = {
  job_id: 'job-1',
  strategy_id: 'sma-cross',
  strategy_family: 'momentum',
  strategy_version: '1.0.2',
  symbol: 'ETH-USDT',
  exchange: 'binance',
  market_type: 'spot',
  interval: '4h',
  start: '2026-10-01T00:00:00+00:00',
  end: '2026-11-01T00:00:00+00:00',
  status: 'completed',
  progress_pct: 100,
  error: null,
  requested_by: 'operator-1',
} as unknown as BacktestJob;

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <StrategiesPage />
    </QueryClientProvider>,
  );
}

describe('StrategiesPage', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardStrategies).mockReset();
    vi.mocked(opsApi.listBacktests).mockReset();
    vi.mocked(opsApi.listBacktests).mockResolvedValue({ jobs: [job] });
  });

  test('renders the registry with stage counts and combined PnL', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);

    renderPage();

    const row = (await screen.findByText('sma-cross name')).closest('tr');
    const cells = within(row as HTMLElement);
    expect(cells.getByText('v1.0.2')).toBeInTheDocument();
    expect(cells.getByText('-$25.50')).toBeInTheDocument();
    expect(screen.getByText('-$25.50', { selector: '.metric-card__value' })).toBeInTheDocument();
    expect(screen.getByText('donchian name')).toBeInTheDocument();
    expect(api.getDashboardStrategies).toHaveBeenCalledWith('paper');
  });

  test('the paper-only registry has no live-trading count', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);

    renderPage();

    await screen.findByText('sma-cross name');
    const labels = [...document.querySelectorAll('.metric-card__label')].map((n) => n.textContent);
    expect(labels).not.toContain('Live');
  });

  test('a strategy a model drafted is marked with that model, with the text it came from', async () => {
    const drafted = strategy('rsi-dip-v1', {
      family: 'rules',
      created_by: 'llm-draft:claude-cli/sonnet',
      description: 'buy the dip',
    });
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: { items: [drafted], total: 1 },
    });

    renderPage();

    const row = (await screen.findByText('rsi-dip-v1 name')).closest('tr');
    const marker = within(row as HTMLElement).getByText('Drafted by claude-cli/sonnet from a description');
    expect(marker).toHaveAttribute('title', 'buy the dip');
  });

  test('a strategy started without the gates is marked in its row', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: { items: [strategy('quick-v1', { current_stage: 'approved' })], total: 1 },
      gates_skipped: { strategy_ids: ['quick-v1'] },
    });

    renderPage();

    const row = (await screen.findByText('quick-v1 name')).closest('tr');
    expect(within(row as HTMLElement).getByText('Gates skipped')).toBeInTheDocument();
  });

  test('the pipeline shows the two-step path, and an old stage only while a strategy is at it', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: {
        items: [strategy('a', { current_stage: 'proposed' }), strategy('b', { current_stage: 'wf_validated' })],
        total: 2,
      },
    });

    renderPage();

    const pipeline = (await screen.findByText('Promotion Pipeline')).closest('.card') as HTMLElement;
    await waitFor(() => expect(within(pipeline).getByText('walk-forward validated')).toBeInTheDocument());
    for (const stage of ['proposed', 'backtested', 'approved', 'retired']) {
      expect(within(pipeline).getByText(stage)).toBeInTheDocument();
    }
    expect(within(pipeline).queryByText('sandbox')).toBeNull();
    expect(within(pipeline).queryByText('shadow validated')).toBeNull();
  });

  test('an approved strategy is paused from its row, without opening its panel', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: {
        items: [
          strategy('runner-v1', { current_stage: 'approved' }),
          strategy('idea-v1', { current_stage: 'proposed' }),
        ],
        total: 2,
      },
    });
    vi.mocked(api.pauseStrategy).mockResolvedValue({} as never);

    renderPage();

    const row = (await screen.findByText('runner-v1 name')).closest('tr') as HTMLElement;
    const ideaRow = screen.getByText('idea-v1 name').closest('tr') as HTMLElement;
    expect(within(ideaRow).queryByRole('button', { name: 'Pause' })).toBeNull();
    fireEvent.click(within(row).getByRole('button', { name: 'Pause' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Pause strategy' }));

    await waitFor(() => expect(api.pauseStrategy).toHaveBeenCalledWith('runner-v1'));
    expect(screen.queryByRole('region', { name: /runner-v1/ })).toBeNull();
    expect(screen.queryByText(/Nothing to pause/)).toBeNull();
  });

  test('a paused approved strategy offers Resume in its row', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: {
        items: [strategy('runner-v1', { current_stage: 'approved', is_active: false, deactivation_reason: 'paused' })],
        total: 1,
      },
    });

    renderPage();

    const row = (await screen.findByText('runner-v1 name')).closest('tr') as HTMLElement;
    expect(within(row).getByRole('button', { name: 'Resume' })).toBeInTheDocument();
  });

  test('with no approved strategy, the list says where Pause will appear', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);

    renderPage();

    expect(
      await screen.findByText('Nothing to pause: an approved strategy gets a Pause button in its row.'),
    ).toBeInTheDocument();
  });

  test('an inactive strategy says why', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);

    renderPage();

    const row = (await screen.findByText('old-rsi name')).closest('tr');
    expect(within(row as HTMLElement).getByText(/drawdown/)).toBeInTheDocument();
  });

  test('an empty registry says so', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({ ...payload, strategies: { items: [], total: 0 } });

    renderPage();

    expect(await screen.findByText('No strategies registered yet')).toBeInTheDocument();
  });

  test('a failed registry read shows Unavailable and no counts', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue({
      ...payload,
      strategies: { error: 'connection refused' },
    });

    renderPage();

    expect(await screen.findByText('Unavailable')).toBeInTheDocument();
    expect(screen.queryByText('sma-cross name')).not.toBeInTheDocument();
  });

  test('the backtests tab lists recent runs', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);

    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Backtest Runs' }));

    const row = (await screen.findByText('ETH-USDT')).closest('tr');
    const cells = within(row as HTMLElement);
    expect(cells.getByText('sma-cross')).toBeInTheDocument();
    expect(cells.getByText('4h')).toBeInTheDocument();
    expect(cells.getByText('operator-1')).toBeInTheDocument();
  });

  test('a failed request shows the error state', async () => {
    vi.mocked(api.getDashboardStrategies).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
  });

  test('a new strategy is created from the form and offered for a backtest', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);
    vi.mocked(api.getStrategyTemplates).mockResolvedValue({
      intervals: ['1h', '4h'],
      max_allocation_pct: 25,
      templates: [
        {
          family: 'momentum',
          label: 'Momentum',
          description: 'Momentum rules.',
          regimes: ['trending_up'],
          default_interval: '1h',
          parameters: [
            { name: 'rsi_upper', min: 55, max: 80, step: 5, default: 70, integer: false, description: 'RSI ceiling' },
          ],
        },
      ],
    });
    vi.mocked(api.createStrategy).mockResolvedValue({ strategy_id: 'my-momentum-v1' });

    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'New strategy' }));
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Mine' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create strategy' }));

    expect(await screen.findByText('Created my-momentum-v1 at proposed.')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Backtest it' });
    expect(link).toHaveAttribute('href', '/markets/backtest?strategy=my-momentum-v1&symbol=BTC-USDT&interval=1h');
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Create strategy' })).not.toBeInTheDocument());
  });

  test('clicking a strategy opens its promotion panel', async () => {
    vi.mocked(api.getDashboardStrategies).mockResolvedValue(payload);
    vi.mocked(opsApi.listBacktestResults).mockResolvedValue({ runs: [] });
    vi.mocked(api.getPromotion).mockResolvedValue({
      strategy_id: 'sma-cross',
      family: 'momentum',
      stage: 'proposed',
      registry_stage: 'proposed',
      in_sync: true,
      next_stage: 'backtested',
      needs_approval: false,
      candidate_id: null,
      approved_by: null,
      approved_at: null,
      gates_skipped: false,
      evidence: [],
    });

    renderPage();
    fireEvent.click(await screen.findByText('sma-cross name'));

    const panel = await screen.findByRole('region', { name: 'Promotion: sma-cross' });
    expect(await within(panel).findByText('Stage proposed · next backtested')).toBeInTheDocument();
    expect(api.getPromotion).toHaveBeenCalledWith('sma-cross');
  });
});
