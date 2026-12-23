import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, test } from 'vitest';
import i18n from '@/i18n';
import { ExpectedMoveCell } from './cells';
import type { SqueezeExpectedMove } from '@/types/squeeze';

function move(overrides: Partial<SqueezeExpectedMove> = {}): SqueezeExpectedMove {
  return {
    threshold_pct: 5,
    typical_pct: 7.12,
    low_pct: 5.85,
    high_pct: 9.4,
    quiet_pct: 1.74,
    floor_binds: true,
    extrapolated: false,
    sample_size: 49185,
    version: 'v1',
    disclaimer: 'conditional',
    ...overrides,
  } as SqueezeExpectedMove;
}

afterEach(async () => {
  await i18n.changeLanguage('en');
});

describe('ExpectedMoveCell', () => {
  test('a calm symbol says its threshold is the floor, and why every calm one reads the same', async () => {
    await i18n.changeLanguage('tr');
    render(<ExpectedMoveCell move={move()} direction="long" />);

    const sub = screen.getByText(/eşik %5.0/);
    expect(sub).toHaveTextContent('eşik %5.0 · taban');
    expect(sub).toHaveAttribute('title', expect.stringContaining('%5 tabanı'));
  });

  test('a volatile symbol shows its own threshold with no floor mark', () => {
    render(
      <ExpectedMoveCell move={move({ threshold_pct: 8.4, typical_pct: 11.95, floor_binds: false })} direction="long" />,
    );

    const sub = screen.getByText(/threshold 8.4%/);
    expect(sub).toHaveTextContent(/^threshold 8.4%$/);
    expect(sub).not.toHaveAttribute('title');
  });
});
