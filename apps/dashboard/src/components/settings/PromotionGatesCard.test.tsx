import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PromotionGatesCard } from './PromotionGatesCard';
import type { PromotionGatesView } from '@/api/client';

vi.mock('@/api/client', () => ({
  api: { getPromotionGates: vi.fn(), savePromotionGates: vi.fn(), resetPromotionGates: vi.fn() },
}));

import { api } from '@/api/client';

const BACKTESTED = {
  min_trades: 30,
  min_sharpe: 0.5,
  max_drawdown_pct: 25,
  min_win_rate: 0.3,
  min_profit_factor: 1,
  min_psr: 0.6,
  min_dsr: 0.5,
};
const APPROVED = {
  ...BACKTESTED,
  min_sharpe: 0.75,
  max_drawdown_pct: 20,
  min_win_rate: 0.35,
  min_profit_factor: 1.1,
  min_psr: 0.8,
  min_dsr: 0.7,
};

function view(approved = APPROVED, custom = false): PromotionGatesView {
  return {
    stages: {
      backtested: { values: BACKTESTED, defaults: BACKTESTED, custom: false },
      approved: { values: approved, defaults: APPROVED, custom },
    },
    bounds: {
      min_trades: { min: 1, max: 1000, integer: true },
      min_sharpe: { min: 0, max: 10, integer: false },
      max_drawdown_pct: { min: 1, max: 100, integer: false },
      min_win_rate: { min: 0, max: 1, integer: false },
      min_profit_factor: { min: 1, max: 10, integer: false },
      min_psr: { min: 0, max: 1, integer: false },
      min_dsr: { min: 0, max: 1, integer: false },
    },
  };
}

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.getPromotionGates).mockReset().mockResolvedValue(view());
  vi.mocked(api.savePromotionGates).mockReset();
  vi.mocked(api.resetPromotionGates).mockReset();
});

async function approvedColumn(): Promise<HTMLElement> {
  return screen.findByRole('group', { name: 'Approve for paper trading' });
}

describe('PromotionGatesCard', () => {
  test('shows both steps with their current values', async () => {
    render(<PromotionGatesCard />, { wrapper: wrapper() });

    const approved = await approvedColumn();
    expect(within(approved).getByLabelText('Minimum Sharpe')).toHaveValue(0.75);
    const first = screen.getByRole('group', { name: 'First step: backtested' });
    expect(within(first).getByLabelText('Minimum trades')).toHaveValue(30);
    expect(screen.getByText(/Net P&L and expectancy must stay at least zero/)).toBeInTheDocument();
  });

  test('saves the edited step with every value', async () => {
    vi.mocked(api.savePromotionGates).mockResolvedValue(view({ ...APPROVED, min_trades: 12 }, true));
    render(<PromotionGatesCard />, { wrapper: wrapper() });

    const approved = await approvedColumn();
    fireEvent.change(within(approved).getByLabelText('Minimum trades'), { target: { value: '12' } });
    fireEvent.click(within(approved).getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(api.savePromotionGates).toHaveBeenCalledWith('approved', { ...APPROVED, min_trades: 12 }),
    );
    // The saved values remount the step's form, so look the group up again.
    expect(await within(await approvedColumn()).findByText('Saved: the next approval uses these.')).toBeInTheDocument();
  });

  test('an out-of-range value keeps Save disabled and says why', async () => {
    render(<PromotionGatesCard />, { wrapper: wrapper() });

    const approved = await approvedColumn();
    fireEvent.change(within(approved).getByLabelText('Minimum DSR'), { target: { value: '1.5' } });

    expect(within(approved).getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(within(approved).getByText('Minimum DSR must be between 0 and 1')).toBeInTheDocument();
  });

  test('a whole-number gate refuses a fraction', async () => {
    render(<PromotionGatesCard />, { wrapper: wrapper() });

    const approved = await approvedColumn();
    fireEvent.change(within(approved).getByLabelText('Minimum trades'), { target: { value: '2.5' } });

    expect(within(approved).getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  test('reset returns a customised step to the defaults', async () => {
    vi.mocked(api.getPromotionGates).mockResolvedValue(view({ ...APPROVED, min_trades: 12 }, true));
    vi.mocked(api.resetPromotionGates).mockResolvedValue(view());
    render(<PromotionGatesCard />, { wrapper: wrapper() });

    const approved = await approvedColumn();
    expect(within(approved).getByText('Custom values')).toBeInTheDocument();
    fireEvent.click(within(approved).getByRole('button', { name: 'Reset to defaults' }));

    await waitFor(() => expect(api.resetPromotionGates).toHaveBeenCalledWith('approved'));
    await waitFor(async () => expect(within(await approvedColumn()).getByLabelText('Minimum trades')).toHaveValue(30));
  });

  test('a step on its defaults offers no reset', async () => {
    render(<PromotionGatesCard />, { wrapper: wrapper() });
    const approved = await approvedColumn();
    expect(within(approved).queryByRole('button', { name: 'Reset to defaults' })).toBeNull();
  });
});
