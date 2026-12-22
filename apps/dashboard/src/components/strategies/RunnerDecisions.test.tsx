import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { RunnerDecisions } from './RunnerDecisions';
import type { RunnerDecision } from '@/api/client';

vi.mock('@/api/client', () => ({ api: { getRunnerDecisions: vi.fn() } }));

import { api } from '@/api/client';

const SID = 'my-breakout-v1';

function wrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

function decision(overrides: Partial<RunnerDecision> = {}): RunnerDecision {
  return {
    strategy_id: SID,
    bar_open_time: '2026-12-22T09:00:00+00:00',
    action: 'hold',
    direction: null,
    reason: 'no signal',
    intent_id: null,
    verdict: null,
    detail: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(api.getRunnerDecisions).mockReset();
});

describe('RunnerDecisions', () => {
  test('says the runner has not decided yet when there is nothing', async () => {
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({ decisions: [] });
    render(<RunnerDecisions strategyId={SID} />, { wrapper: wrapper() });
    expect(await screen.findByText(/No decision yet/)).toBeInTheDocument();
  });

  test('lists each bar with the action and the risk verdict', async () => {
    vi.mocked(api.getRunnerDecisions).mockResolvedValue({
      decisions: [
        decision({
          action: 'open',
          direction: 'long',
          reason: 'breakout long',
          verdict: 'approved',
        }),
        decision({
          bar_open_time: '2026-12-22T08:00:00+00:00',
          action: 'close',
          direction: 'close_long',
          verdict: 'rejected',
          detail: 'max drawdown',
        }),
      ],
    });
    render(<RunnerDecisions strategyId={SID} />, { wrapper: wrapper() });

    const rows = await screen.findAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('long');
    expect(rows[0]).toHaveTextContent('approved');
    expect(rows[1]).toHaveTextContent('rejected');
    expect(rows[1]).toHaveTextContent('max drawdown');
  });

  test('shows when the runner cannot be reached', async () => {
    vi.mocked(api.getRunnerDecisions).mockRejectedValue(new Error('Cannot reach strategy-runner-svc'));
    render(<RunnerDecisions strategyId={SID} />, { wrapper: wrapper() });
    expect(await screen.findByRole('alert')).toHaveTextContent('strategy-runner-svc');
  });
});
