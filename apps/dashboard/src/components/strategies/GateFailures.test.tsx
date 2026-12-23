import { render, screen, within } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { GateFailures } from './GateFailures';
import { ApiError } from '@/api/errors';

const REFUSAL = {
  reason: 'Failed gates: min_trades, min_net_pnl, max_drawdown, min_dsr, no_degradation',
  blocking: ['min_trades', 'min_net_pnl', 'max_drawdown', 'min_dsr', 'no_degradation'],
  failures: ['Need 30 trades, have 20'],
  gates: [
    {
      gate: 'min_trades',
      criteria: { min_trades: 30 },
      actual: { total_trades: 20 },
      reason: 'Need 30 trades, have 20',
    },
    {
      gate: 'min_net_pnl',
      criteria: { min_net_pnl: 0 },
      actual: { net_pnl: -702.03 },
      reason: 'Net PnL -702.03 < 0.00',
    },
    { gate: 'max_drawdown', criteria: { max_drawdown_pct: 20 }, actual: { max_drawdown_pct: 31.4 }, reason: 'x' },
    { gate: 'min_dsr', criteria: { min_dsr: 0.7 }, actual: { dsr: null }, reason: 'DSR None < 0.7' },
    {
      gate: 'no_degradation',
      criteria: { is_degraded: false },
      actual: { is_degraded: true },
      reason: 'low_sharpe:-1.06',
    },
  ],
};

describe('GateFailures', () => {
  test('lists each failed gate with what it needs and what the run had', () => {
    render(<GateFailures error={new ApiError('API error: Failed gates', 422, REFUSAL)} />);

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('The gates refused this run:');
    const items = within(alert)
      .getAllByRole('listitem')
      .map((li) => li.textContent);
    expect(items).toEqual([
      'Trades: at least 30 needed, 20 here',
      'Net P&L: at least 0 needed, -702.03 here',
      'Drawdown: at most 20% allowed, 31.40% here',
      'DSR: at least 0.70 needed, not computable here',
      'Stable performance: low_sharpe:-1.06',
    ]);
  });

  test('falls back to the message for an error without gates', () => {
    render(<GateFailures error={new ApiError('API error: run x closed no trades', 422, { problems: ['x'] })} />);
    expect(screen.getByRole('alert')).toHaveTextContent('API error: run x closed no trades');
    expect(screen.queryByRole('listitem')).toBeNull();
  });

  test('a plain error shows its message', () => {
    render(<GateFailures error={new Error('network down')} />);
    expect(screen.getByRole('alert')).toHaveTextContent('network down');
  });
});
