import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { MetricCard } from './MetricCard';

function changeOf(container: HTMLElement): HTMLElement {
  const el = container.querySelector<HTMLElement>('.metric-card__change');
  if (el === null) throw new Error('no change indicator');
  return el;
}

describe('MetricCard change indicator', () => {
  it('shows a rise as a positive up arrow', () => {
    const { container } = render(<MetricCard label="PnL" value="1" change={1.5} />);
    expect(changeOf(container)).toHaveClass('metric-card__change--positive');
    expect(changeOf(container)).toHaveTextContent('▲+1.50%');
  });

  it('shows a fall as a negative down arrow', () => {
    const { container } = render(<MetricCard label="PnL" value="1" change={-2} />);
    expect(changeOf(container)).toHaveClass('metric-card__change--negative');
    expect(changeOf(container)).toHaveTextContent('▼-2.00%');
  });

  it('shows no change as neutral, not as a fall', () => {
    const { container } = render(<MetricCard label="PnL" value="1" change={0} />);
    expect(changeOf(container)).toHaveClass('metric-card__change--neutral');
    expect(changeOf(container)).not.toHaveClass('metric-card__change--negative');
    expect(changeOf(container)).not.toHaveTextContent('▼');
    expect(screen.getByText(/0\.00%/)).toBeInTheDocument();
  });
});
