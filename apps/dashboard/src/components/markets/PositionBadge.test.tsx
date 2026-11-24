import { render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { PositionBadge } from './PositionBadge';
import type { ChartPosition } from '@/types/market';

function position(overrides: Partial<ChartPosition> = {}): ChartPosition {
  return {
    strategy_id: 'tsmom',
    side: 'long',
    quantity: 0.5,
    avg_entry_price: 60000,
    current_price: 61000,
    unrealized_pnl: 500,
    opened_at: null,
    ...overrides,
  };
}

describe('PositionBadge', () => {
  test('renders nothing when there is no open position', () => {
    const { container } = render(<PositionBadge positions={[]} environment="paper" />);
    expect(container.firstChild).toBeNull();
  });

  test('shows side, size and a positive uPnL for a winning long', () => {
    render(<PositionBadge positions={[position()]} environment="paper" />);
    expect(screen.getByText('LONG')).toBeInTheDocument();
    expect(screen.getByText(/0\.5 @ 60,000/)).toBeInTheDocument();
    expect(screen.getByText(/\+500\.00/)).toBeInTheDocument();
  });

  test('marks a losing position with the down modifier', () => {
    const { container } = render(
      <PositionBadge positions={[position({ side: 'short', unrealized_pnl: -125.5 })]} environment="paper" />,
    );
    expect(container.querySelector('.position-badge__item--down')).not.toBeNull();
    expect(screen.getByText(/-125\.50/)).toBeInTheDocument();
  });
});
