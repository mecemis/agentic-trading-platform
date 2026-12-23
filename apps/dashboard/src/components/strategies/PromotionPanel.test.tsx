import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PromotionPanel } from './PromotionPanel';
import type { PromotionState } from '@/api/client';
import { ApiError } from '@/api/errors';
import type { BacktestRunSummary } from '@/types/ops';

vi.mock('@/api/client', () => ({
  api: {
    getPromotion: vi.fn(),
    advanceStrategy: vi.fn(),
    approveStrategy: vi.fn(),
    skipGates: vi.fn(),
    getRunnerDecisions: vi.fn(),
    retireStrategy: vi.fn(),
    pauseStrategy: vi.fn(),
    resumeStrategy: vi.fn(),
  },
}));
vi.mock('@/api/ops', () => ({ opsApi: { listBacktestResults: vi.fn() } }));

import { api } from '@/api/client';
import { opsApi } from '@/api/ops';

const SID = 'my-breakout-v1';

function state(overrides: Partial<PromotionState> = {}): PromotionState {
  return {
    strategy_id: SID,
    family: 'breakout',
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
    ...overrides,
  };
}

function run(jobId: string, overrides: Partial<BacktestRunSummary> = {}): BacktestRunSummary {
  return {
    job_id: jobId,
    strategy_id: SID,
    strategy_family: 'breakout',
    strategy_version: '1.0.0',
    symbol: 'ETH-USDT',
    interval: '1h',
    start_ts: '2026-11-23T00:00:00Z',
    end_ts: '2026-12-22T00:00:00Z',
    initial_capital: 100_000,
    is_research_override: false,
    requested_by: 'operator',
    completed_at: '2026-12-22T09:00:00Z',
    total_trades: 41,
    net_pnl: 812.5,
    return_pct: 0.81,
    sharpe_ratio: 1.2,
    sortino_ratio: null,
    max_drawdown_pct: 3.1,
    win_rate: 0.5,
    profit_factor: 1.4,
    warnings: [],
    ...overrides,
  };
}

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.getPromotion).mockReset().mockResolvedValue(state());
  vi.mocked(api.advanceStrategy).mockReset();
  vi.mocked(api.approveStrategy).mockReset();
  vi.mocked(opsApi.listBacktestResults)
    .mockReset()
    .mockResolvedValue({
      runs: [
        run('run-own'),
        run('run-override', { is_research_override: true }),
        run('run-other', { strategy_id: 'someone-else-v1' }),
      ],
    });
});

describe('PromotionPanel', () => {
  test('offers only completed runs of this strategy with its own parameters', async () => {
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByText('Stage proposed · next backtested')).toBeInTheDocument();
    const runs = await screen.findByLabelText('Evidence run');
    const options = Array.from(runs.querySelectorAll('option')).map((o) => o.value);
    expect(options).toEqual(['run-own']);
  });

  test('advances on the chosen run and shows the new stage', async () => {
    vi.mocked(api.advanceStrategy).mockResolvedValue(state({ stage: 'backtested', next_stage: 'approved' }));
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.click(await screen.findByRole('button', { name: 'Advance to backtested' }));

    await waitFor(() => expect(api.advanceStrategy).toHaveBeenCalledWith(SID, 'run-own'));
    expect(await screen.findByRole('status')).toHaveTextContent('backtested');
  });

  test('shows why the gates refused a run', async () => {
    vi.mocked(api.advanceStrategy).mockRejectedValue(new Error('Failed gates: min_dsr; DSR None < 0.5'));
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.click(await screen.findByRole('button', { name: 'Advance to backtested' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('min_dsr');
  });

  test('lists each gate a run failed, readably', async () => {
    const detail = {
      reason: 'Failed gates: min_trades',
      blocking: ['min_trades'],
      gates: [{ gate: 'min_trades', criteria: { min_trades: 30 }, actual: { total_trades: 20 }, reason: 'x' }],
    };
    vi.mocked(api.advanceStrategy).mockRejectedValue(new ApiError('API error: Failed gates: min_trades', 422, detail));
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.click(await screen.findByRole('button', { name: 'Advance to backtested' }));

    expect(await screen.findByText('Trades: at least 30 needed, 20 here')).toBeInTheDocument();
    expect(screen.queryByText(/API error/)).toBeNull();
  });

  test('a proposed or backtested strategy can start on paper without the gates; an approved one cannot', async () => {
    const { unmount } = render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });
    expect(await screen.findByRole('button', { name: 'Trade on paper without the gates' })).toBeInTheDocument();
    unmount();

    vi.mocked(api.getPromotion).mockResolvedValue(
      state({ stage: 'approved', registry_stage: 'approved', next_stage: null }),
    );
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({ decisions: [] });
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });
    expect(await screen.findByText(/Stage approved/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Trade on paper without the gates' })).toBeNull();
  });

  test('a strategy started without the gates says so', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({
        stage: 'approved',
        registry_stage: 'approved',
        next_stage: null,
        gates_skipped: true,
        approved_by: 'op',
      }),
    );
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({ decisions: [] });
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByText('Gates skipped: started on paper without passing any gate.')).toBeInTheDocument();
  });

  test('a run already used for a stage is not offered again', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({
        stage: 'backtested',
        next_stage: 'approved',
        evidence: [
          {
            stage: 'backtested',
            job_id: 'run-own',
            created_at: '2026-12-22T09:05:00Z',
            dsr_cohort: 3,
            gates_skipped: false,
            gates: [],
          },
        ],
      }),
    );
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByText(/No unused run/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Advance/ })).not.toBeInTheDocument();
  });

  test('approval needs a note and sends it', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({ stage: 'backtested', next_stage: 'approved', needs_approval: true }),
    );
    vi.mocked(api.approveStrategy).mockResolvedValue(
      state({ stage: 'approved', next_stage: null, approved_by: 'operator' }),
    );
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    const approve = await screen.findByRole('button', { name: 'Approve for paper trading' });
    expect(approve).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Approval note'), { target: { value: 'paper only, small size' } });
    fireEvent.click(approve);

    await waitFor(() => expect(api.approveStrategy).toHaveBeenCalledWith(SID, 'run-own', 'paper only, small size'));
  });

  test('says when the registry lags promotion', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({ stage: 'backtested', registry_stage: 'proposed', in_sync: false }),
    );
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByText(/registry still shows proposed/)).toBeInTheDocument();
  });

  test('an approved strategy shows what the paper runner decided', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(state({ stage: 'approved', next_stage: null }));
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({ decisions: [] });
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByText('Paper runner')).toBeInTheDocument();
    await waitFor(() => expect(api.getRunnerDecisions).toHaveBeenCalledWith(SID));
  });

  test('retires the strategy only after its id is typed, and says so', async () => {
    vi.mocked(api.retireStrategy).mockResolvedValue({
      action_id: 'a-1',
      action: 'strategy_retired',
      status: 'completed',
      timestamp: '2026-12-22T12:00:00Z',
      details: {},
    });
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.click(await screen.findByRole('button', { name: 'Retire' }));
    const dialog = await screen.findByRole('dialog');
    const confirm = Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === 'Retire strategy');
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Type/), { target: { value: SID } });
    fireEvent.click(confirm as HTMLButtonElement);

    await waitFor(() => expect(api.retireStrategy).toHaveBeenCalledWith(SID));
    expect(await screen.findByRole('status')).toHaveTextContent('Retired');
  });

  test('an approved strategy can be paused, a proposed one cannot', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({ stage: 'approved', registry_stage: 'approved', next_stage: null }),
    );
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({ decisions: [] });
    const { unmount } = render(<PromotionPanel strategyId={SID} active onClose={vi.fn()} />, { wrapper: wrapper() });
    expect(await screen.findByRole('button', { name: 'Pause' })).toBeInTheDocument();
    unmount();

    vi.mocked(api.getPromotion).mockResolvedValue(state());
    render(<PromotionPanel strategyId={SID} active onClose={vi.fn()} />, { wrapper: wrapper() });
    expect(await screen.findByRole('button', { name: 'Retire' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
  });

  test('a retired strategy offers no retire button', async () => {
    vi.mocked(api.getPromotion).mockResolvedValue(
      state({ stage: 'retired', registry_stage: 'retired', next_stage: null }),
    );
    render(<PromotionPanel strategyId={SID} onClose={vi.fn()} />, { wrapper: wrapper() });
    expect(await screen.findByText(/Stage retired/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retire' })).toBeNull();
  });
});
