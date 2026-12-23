import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { BacktestPage } from './BacktestPage';
import i18n from '@/i18n';
import type { CatalogStrategy } from '@/types/ops';

vi.mock('@/api/ops', () => ({
  opsApi: {
    catalog: vi.fn(),
    listBacktests: vi.fn(),
    createBacktest: vi.fn(),
    getBacktestResult: vi.fn(),
    coverage: vi.fn(),
    createBackfill: vi.fn(),
    getBackfill: vi.fn(),
    listBackfills: vi.fn(),
  },
}));

vi.mock('@/api/market', () => ({
  marketApi: { getMeta: vi.fn() },
}));

import { opsApi } from '@/api/ops';
import { marketApi } from '@/api/market';

const mockCatalog = opsApi.catalog as ReturnType<typeof vi.fn>;
const mockList = opsApi.listBacktests as ReturnType<typeof vi.fn>;
const mockCreate = opsApi.createBacktest as ReturnType<typeof vi.fn>;
const mockResult = opsApi.getBacktestResult as ReturnType<typeof vi.fn>;
const mockCoverage = opsApi.coverage as ReturnType<typeof vi.fn>;
const mockMeta = marketApi.getMeta as ReturnType<typeof vi.fn>;

const storedMeta = {
  generated_at: '2026-12-22T00:00:00+00:00',
  cached: false,
  supported_intervals: [],
  series: [
    {
      exchange: 'binance',
      symbol: 'BTC-USDT',
      interval: '1m',
      first_open_time: '2026-11-23T19:34:00+00:00',
      last_open_time: '2026-12-22T09:12:00+00:00',
      candle_count: 39610,
    },
  ],
};
const mockCreateBackfill = opsApi.createBackfill as ReturnType<typeof vi.fn>;
const mockGetBackfill = opsApi.getBackfill as ReturnType<typeof vi.fn>;

function coveragePlan(overrides: Record<string, unknown> = {}) {
  return {
    exchange: 'binance',
    symbol: 'BTC-USDT',
    market_type: 'perp',
    requested_interval: '15m',
    stored_interval: '1m',
    note: '15m is served from stored 1m',
    mode: 'missing_only',
    start: '2025-01-01T00:00:00+00:00',
    end: '2026-01-01T00:00:00+00:00',
    expected_candles: 0,
    gaps: [],
    estimate: { binance_calls: 0, est_seconds: 0, is_large: false },
    symbol_valid: true,
    symbol_reason: null,
    onboard_time: null,
    cap_violations: [],
    actionable: false,
    idempotency_key: 'k',
    ...overrides,
  };
}

const completedJob = {
  job_id: 'j-done',
  strategy_id: 'example-tsmom-v1',
  strategy_family: 'tsmom',
  symbol: 'BTC-USDT',
  interval: '1h',
  status: 'completed',
  start: '2025-01-01T00:00:00+00:00',
  end: '2026-01-01T00:00:00+00:00',
  is_research_override: false,
  error: null,
  overrides: null,
  config_source: 'baseline',
  code_git_sha: 'abc1234',
  engine_version: '1.0.0',
};

// Exactly what production served when NUMERIC columns leaked through as
// strings ('0E-8' included) — clicking View white-screened the whole app.
const stringMetricsResult = {
  job: completedJob,
  result: {
    net_pnl: '337.77259840',
    return_pct: '0.337773',
    sharpe_ratio: '5.045051',
    sortino_ratio: null,
    max_drawdown_pct: '0.203858',
    win_rate: '0.625000',
    profit_factor: '2.428768',
    total_trades: 16,
    avg_trade: '21.11078740',
    fees_paid: '241.40110349',
    long_count: 16,
    long_pnl: '337.77259840',
    short_count: 0,
    short_pnl: '0E-8',
    warnings: ['coverage clipped'],
    equity_curve: [['2025-01-01T00:59:59+00:00', 100000.0]],
    drawdown_curve: [['2025-01-01T00:59:59+00:00', '0E-8']],
    trades: [
      {
        seq: 1,
        direction: 'long',
        entry_at: '2025-01-02T10:00:00+00:00',
        entry_price: '95000.12345678',
        exit_at: '2025-01-03T10:00:00+00:00',
        exit_price: '96000.00000000',
        pnl: '-190.89133237',
        exit_reason: 'signal_flip',
      },
    ],
  },
};

function strat(overrides: Partial<CatalogStrategy>): CatalogStrategy {
  return {
    strategy_id: 'example-tsmom-v1',
    name: 'TSMOM',
    family: 'tsmom',
    version: '1.0.0',
    symbols: ['BTC-USDT'],
    intervals: ['1h'],
    regime_compatibility: [],
    parameters: {},
    current_stage: 'live',
    is_active: true,
    deactivation_reason: null,
    status_label: 'LIVE',
    why: null,
    backtestable: true,
    ...overrides,
  };
}

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockList.mockResolvedValue({ jobs: [] });
  mockCoverage.mockResolvedValue(coveragePlan());
  mockMeta.mockResolvedValue(storedMeta);
  mockCatalog.mockResolvedValue({
    strategies: [
      strat({}),
      strat({
        strategy_id: 'example-breakout-v1',
        family: 'breakout',
        status_label: 'KILLED',
        current_stage: 'retired',
        is_active: false,
        deactivation_reason: 'mainnet_validation_failed',
        why: 'Killed: failed mainnet validation',
      }),
      strat({ strategy_id: 'x-1', family: 'unknown_family', backtestable: false, status_label: 'EXPERIMENTAL' }),
    ],
  });
});

describe('BacktestPage', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  test('lists strategies including killed, which stays selectable', async () => {
    render(<BacktestPage />, { wrapper });
    await waitFor(() => expect(screen.getByText('example-breakout-v1')).toBeInTheDocument());
    expect(screen.getByText('example-tsmom-v1')).toBeInTheDocument();
    // killed strategy row is present and its checkbox is enabled
    const killedRow = screen.getByText('example-breakout-v1').closest('label') as HTMLElement;
    expect(within(killedRow).getByRole('checkbox')).toBeEnabled();
  });

  test('a retired strategy says why in the UI language', async () => {
    await i18n.changeLanguage('tr');
    mockCatalog.mockResolvedValue({
      strategies: [
        strat({
          strategy_id: 'loop-check-v1',
          status_label: 'RETIRED',
          current_stage: 'retired',
          is_active: false,
          deactivation_reason: 'manual',
          why: 'Retired: manual',
        }),
        strat({ strategy_id: 'x-1', status_label: 'EXPERIMENTAL' }),
      ],
    });
    render(<BacktestPage />, { wrapper });

    expect(await screen.findByText('Emekliye ayrıldı: elle')).toBeInTheDocument();
    expect(screen.queryByText('Retired: manual')).not.toBeInTheDocument();
    expect(screen.getByText('deneysel')).toBeInTheDocument();
  });

  test('non-backtestable strategy checkbox is disabled', async () => {
    render(<BacktestPage />, { wrapper });
    await waitFor(() => expect(screen.getByText('x-1')).toBeInTheDocument());
    const row = screen.getByText('x-1').closest('label') as HTMLElement;
    expect(within(row).getByRole('checkbox')).toBeDisabled();
  });

  test('selecting a strategy and running submits strategy_ids', async () => {
    mockCreate.mockResolvedValue({ jobs: [{ strategy_id: 'example-tsmom-v1', job_id: 'j1', status: 'queued', created: true }] });
    render(<BacktestPage />, { wrapper });
    await waitFor(() => expect(screen.getByText('example-tsmom-v1')).toBeInTheDocument());
    const row = screen.getByText('example-tsmom-v1').closest('label') as HTMLElement;
    fireEvent.click(within(row).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: /run backtest/i }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0][0]).toMatchObject({ strategy_ids: ['example-tsmom-v1'], symbol: 'BTC-USDT', interval: '1h' });
  });

  test('a link from a new strategy picks it with its market and interval', async () => {
    window.history.pushState({}, '', '/markets/backtest?strategy=example-tsmom-v1&symbol=ETH-USDT&interval=4h');
    try {
      mockCreate.mockResolvedValue({ jobs: [] });
      render(<BacktestPage />, { wrapper });
      await waitFor(() => expect(screen.getByText('example-tsmom-v1')).toBeInTheDocument());
      const row = screen.getByText('example-tsmom-v1').closest('label') as HTMLElement;
      expect(within(row).getByRole('checkbox')).toBeChecked();
      fireEvent.click(screen.getByRole('button', { name: /run backtest/i }));
      await waitFor(() => expect(mockCreate).toHaveBeenCalled());
      expect(mockCreate.mock.calls[0][0]).toMatchObject({
        strategy_ids: ['example-tsmom-v1'],
        symbol: 'ETH-USDT',
        interval: '4h',
      });
    } finally {
      window.history.pushState({}, '', '/');
    }
  });

  test('View renders a result whose metrics arrive as strings (legacy payloads)', async () => {
    mockList.mockResolvedValue({ jobs: [completedJob] });
    mockResult.mockResolvedValue(stringMetricsResult as never);

    render(<BacktestPage />, { wrapper });
    fireEvent.click(await screen.findByRole('button', { name: 'View' }));

    const panel = await screen.findByTestId('backtest-result');
    expect(within(panel).getByText('337.77')).toBeInTheDocument(); // net pnl
    expect(within(panel).getByText('5.05')).toBeInTheDocument(); // sharpe
    expect(within(panel).getByText('62.5')).toBeInTheDocument(); // win rate %
    expect(within(panel).getByText('—')).toBeInTheDocument(); // sortino null
    expect(within(panel).getByText(/coverage clipped/)).toBeInTheDocument();
    expect(within(panel).getByText('1 trades')).toBeInTheDocument();
  });

  test('View survives a result missing arrays entirely', async () => {
    mockList.mockResolvedValue({ jobs: [completedJob] });
    mockResult.mockResolvedValue({
      job: completedJob,
      result: { net_pnl: null, total_trades: 0 },
    } as never);

    render(<BacktestPage />, { wrapper });
    fireEvent.click(await screen.findByRole('button', { name: 'View' }));

    const panel = await screen.findByTestId('backtest-result');
    expect(within(panel).getByText('No trades.')).toBeInTheDocument();
  });

  test('full coverage shows a green data check and no backfill button', async () => {
    render(<BacktestPage />, { wrapper });

    expect(await screen.findByTestId('coverage-ok')).toBeInTheDocument();
    expect(screen.getByText(/15m is served from stored 1m/)).toBeInTheDocument();
    expect(screen.queryByTestId('backfill-button')).not.toBeInTheDocument();
  });

  test('coverage gaps offer a one-click backfill that queues and tracks a job', async () => {
    mockCoverage.mockResolvedValue(
      coveragePlan({
        expected_candles: 43200,
        gaps: [['2025-01-01T00:00:00+00:00', '2025-02-01T00:00:00+00:00']],
        estimate: { binance_calls: 29, est_seconds: 12, is_large: false },
        actionable: true,
      }),
    );
    mockCreateBackfill.mockResolvedValue({
      dry_run: false,
      created: true,
      job: { job_id: 'bf-1', status: 'queued' },
    });
    mockGetBackfill.mockResolvedValue({
      job_id: 'bf-1',
      status: 'running',
      progress_pct: 40,
      candles_inserted: 17280,
      error: null,
    });

    render(<BacktestPage />, { wrapper });

    expect(await screen.findByTestId('coverage-gaps')).toHaveTextContent('missing ~43,200 1m candles');
    fireEvent.click(screen.getByTestId('backfill-button'));

    await waitFor(() => {
      expect(mockCreateBackfill).toHaveBeenCalledWith(
        expect.objectContaining({
          symbol: 'BTC-USDT',
          mode: 'missing_only',
          confirm: true,
          requested_by: 'backtest-ui',
        }),
      );
    });
    expect(await screen.findByTestId('backfill-progress')).toHaveTextContent('Backfilling… 40%');
  });

  test('the default window is the last 30 days', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-22T10:00:00Z'));
    try {
      render(<BacktestPage />, { wrapper });
      expect(screen.getByLabelText('Start')).toHaveValue('2026-11-22');
      expect(screen.getByLabelText('End')).toHaveValue('2026-12-22');
    } finally {
      vi.useRealTimers();
    }
  });

  test('gaps with backfill off say how to turn it on and offer the stored window', async () => {
    mockCoverage.mockResolvedValue(
      coveragePlan({
        expected_candles: 43200,
        gaps: [['2025-01-01T00:00:00+00:00', '2025-02-01T00:00:00+00:00']],
        actionable: false,
        backfill_enabled: false,
      }),
    );

    render(<BacktestPage />, { wrapper });

    expect(await screen.findByTestId('backfill-off')).toHaveTextContent('MARKET_DATA_BACKFILL_ENABLED');
    expect(screen.queryByTestId('backfill-button')).not.toBeInTheDocument();
    const stored = await screen.findByTestId('stored-window');
    expect(stored).toHaveTextContent('2026-11-23 → 2026-12-22');
    fireEvent.click(within(stored).getByRole('button', { name: 'Use this window' }));
    expect(screen.getByLabelText('Start')).toHaveValue('2026-11-23');
    expect(screen.getByLabelText('End')).toHaveValue('2026-12-22');
  });

  test('invalid overrides JSON blocks the run', async () => {
    render(<BacktestPage />, { wrapper });
    await waitFor(() => expect(screen.getByText('example-tsmom-v1')).toBeInTheDocument());
    const row = screen.getByText('example-tsmom-v1').closest('label') as HTMLElement;
    fireEvent.click(within(row).getByRole('checkbox'));
    fireEvent.change(screen.getByPlaceholderText(/lookback_bars/i), { target: { value: '{not json' } });
    expect(screen.getByTestId('override-warning')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /run backtest/i }));
    expect(screen.getByText('Overrides must be valid JSON')).toBeInTheDocument();
    expect(mockCreate).not.toHaveBeenCalled();
  });
});
