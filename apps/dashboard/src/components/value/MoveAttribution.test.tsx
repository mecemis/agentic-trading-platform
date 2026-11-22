// Why the price moved — and the two ways this panel could lie.
//
// The panel exists because the operator asked what data drove a move that the
// fundamentals could not explain. Its answer is a subtraction, and a
// subtraction is only honest if the inputs are honest about themselves:
//
//   1. A beta that is NOT distinguishable from zero must not read as a finding.
//      The most tempting number here is an oil sensitivity on a petrochemical
//      company, and on the real data that is exactly the one that comes back
//      insignificant.
//   2. A session missing a factor must say so rather than count it as zero,
//      which would inflate the company-specific share.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MoveAttribution } from './MoveAttribution';
import type { MacroAttributionResponse } from '@/types/macroAttribution';

function loading(beta: number, measured: boolean) {
  return { beta, std_error: 0.1, t_statistic: measured ? 9 : 0.4, measured };
}

const RESPONSE: MacroAttributionResponse = {
  symbol: 'PETKM',
  as_of: '2026-09-09',
  available: true,
  betas: {
    window_sessions: 60,
    observations: 60,
    r_squared: 0.12,
    residual_vol: 0.0303,
    factors: {
      market: loading(0.95, true),
      oil: loading(0.13, false),
      fx: loading(-2.82, false),
    },
  },
  long_betas: null,
  sessions: [
    {
      trade_date: '2026-09-07',
      actual: 0.0997,
      market: 0.0094,
      oil: -0.0012,
      fx: 0.0006,
      expected: 0.0088,
      residual: 0.0909,
      residual_z: 3.0,
      company_specific: true,
      missing: [],
    },
    {
      trade_date: '2026-09-08',
      actual: 0.0997,
      market: 0.017,
      oil: 0,
      fx: -0.0016,
      expected: 0.0154,
      residual: 0.0843,
      residual_z: 2.8,
      company_specific: true,
      missing: ['oil'],
    },
  ],
  totals: {
    sessions: 2,
    actual: 0.2094,
    market: 0.0264,
    oil: -0.0012,
    fx: -0.001,
    expected: 0.0242,
    residual: 0.1852,
    company_specific_sessions: 2,
    explained_fraction: 0.115,
  },
};

function renderPanel(payload: unknown, ok = true) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(payload), { status: ok ? 200 : 404 })),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MoveAttribution symbol="PETKM" />
    </QueryClientProvider>,
  );
}

describe('MoveAttribution', () => {
  beforeEach(() => vi.unstubAllGlobals());

  it('states the split between what macro explains and what it does not', async () => {
    renderPanel(RESPONSE);
    await waitFor(() => expect(screen.getByText(/\+20\.9%/)).toBeInTheDocument());
    // The remainder is the finding, so it has to be on the page as a number.
    expect(screen.getByText(/\+18\.5%/)).toBeInTheDocument();
  });

  it('dims a beta that is not distinguishable from zero instead of asserting it', async () => {
    const { container } = renderPanel(RESPONSE);
    await waitFor(() => expect(screen.getAllByText(/sensitivity/i).length).toBeGreaterThan(0));

    const noise = container.querySelectorAll('.ma-leg--noise');
    // Oil and currency both came back insignificant on the real PETKM fit.
    expect(noise).toHaveLength(2);
    // And it says so in words, not only in opacity — the claim must survive a
    // reader who cannot see the styling.
    expect(screen.getAllByText(/not distinguishable from zero/i)).toHaveLength(2);
  });

  it('does not dim the one loading that WAS measured', async () => {
    const { container } = renderPanel(RESPONSE);
    await waitFor(() => expect(container.querySelectorAll('.ma-leg').length).toBe(3));
    const legs = Array.from(container.querySelectorAll('.ma-leg'));
    const market = legs.find((el) => el.textContent?.includes('XU100'));
    expect(market?.className).not.toContain('ma-leg--noise');
  });

  it('names a session whose factor had no observation rather than hiding it', async () => {
    renderPanel(RESPONSE);
    // The 8th is a real +9.97% day that a US market holiday left without an oil
    // reading. Dropping it would remove a price move from the middle of the
    // week the operator is asking about.
    await waitFor(() => expect(screen.getByText('2026-09-08')).toBeInTheDocument());
    expect(screen.getByText(/no data/i)).toBeInTheDocument();
  });

  it('says nothing was measured rather than rendering an empty split', async () => {
    renderPanel({ symbol: 'XYZ', as_of: '2026-09-09', available: false, reason: 'not_fitted', sessions: [] });
    await waitFor(() => expect(screen.getByText(/not measured for this company/i)).toBeInTheDocument());
  });

  it('survives the cold state where no betas exist at all', async () => {
    renderPanel({ detail: 'No factor betas have been computed yet' }, false);
    await waitFor(() => expect(screen.getByText(/not measured for this company/i)).toBeInTheDocument());
  });
});
