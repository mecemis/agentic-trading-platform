import { render } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { MiniChart } from './MiniChart';

const data = [{ value: 1 }, { value: 2 }];

describe('MiniChart', () => {
  test('fills its card by default, so a wide card has no empty strip', () => {
    const { container } = render(<MiniChart data={data} height={100} />);
    expect(container.querySelector('.mini-chart')).toHaveStyle({ width: '100%', height: '100px' });
  });

  test('a sparkline can still ask for a fixed width', () => {
    const { container } = render(<MiniChart data={data} width={120} />);
    expect(container.querySelector('.mini-chart')).toHaveStyle({ width: '120px' });
  });
});
