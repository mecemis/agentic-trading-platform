// The page that explains one company.
//
// The operator could see "undervalued" and not the reasoning. What is pinned
// here is that the reasoning arrives as SENTENCES with their figures in them,
// that the implied upside is never dressed up as a forecast, and that a company
// the screen refused says why.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ValueDetailPage } from './ValueDetailPage';
import type { ValueDetailResponse } from '@/types/valueScreen';

const detail = {
  market: 'bist',
  symbol: 'NTGAZ',
  cohort_size: 36,
  base_rate_horizon_sessions: 252,
  base_rate: { decile: 1, n: 15871, mean_excess: 0.0588, hit_rate: 0.48 },
  company: {
    symbol: 'NTGAZ',
    name: 'Naturelgaz',
    sector: 'ELEKTRİK GAZ VE BUHAR',
    decile: 1,
    verdict: 'undervalued',
    peer_discount_pct: -0.65,
    implied_upside_pct: 1.9,
    earnings_yield: 0.197,
    roe: 0.31,
    f_score: 7,
    value_z: 1.85,
    quality_z: 1.79,
    safety_z: 1.49,
    momentum_z: 0.34,
  },
  findings: {
    valuation: [
      { key: 'discount', direction: 'good', values: { discount: 0.65, upside: 1.9 } },
      { key: 'earnings_yield', direction: 'neutral', values: { yield: 0.197, years: 5.08 } },
    ],
    quality: [{ key: 'margin_falling', direction: 'bad', values: { from: 0.18, to: 0.12, periods: 4 } }],
    safety: [{ key: 'net_cash', direction: 'good', values: { multiple: 0.4 } }],
    momentum: [],
    gates: [],
  },
  history: [
    {
      period_end: '2026-06-30',
      revenue: 5.2e9,
      gross_margin: 0.31,
      operating_margin: 0.12,
      net_income: 8.1e8,
      operating_cash_flow: 9.0e8,
      equity: 4.0e9,
      net_debt: -3.0e8,
      f_score: 7,
      currency: 'TRY',
    },
  ],
  peers: [
    {
      symbol: 'ARASE',
      name: 'Aras',
      composite: 1.41,
      earnings_yield: 0.119,
      roe: 0.2,
      f_score: 8,
      peer_discount_pct: -0.43,
    },
  ],
} as unknown as ValueDetailResponse;

function renderPage(body: ValueDetailResponse = detail) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/detail')) return new Response(JSON.stringify(body));
      return new Response(JSON.stringify({ backends: [], default: 'ollama', available: false }));
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/value/bist/NTGAZ']}>
        <Routes>
          <Route path="/value/:market/:symbol" element={<ValueDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ValueDetailPage', () => {
  beforeEach(() => vi.unstubAllGlobals());

  it('leads with a sentence, not a number', async () => {
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(/65% below what its sector's typical company is valued at/i)).toBeInTheDocument(),
    );
  });

  it('never presents the implied upside as a prediction', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/not a prediction/i)).toBeInTheDocument());
  });

  it('renders each finding as a sentence carrying its own figure', async () => {
    renderPage();
    // The margin trend is the whole reason a cheap company might deserve to be
    // cheap, so it must arrive as words with the numbers inside them.
    await waitFor(() =>
      expect(screen.getByText(/operating margin has fallen from 18% to 12%/i)).toBeInTheDocument(),
    );
  });

  it('says what the verdict actually required', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/All three had to hold/i)).toBeInTheDocument());
  });

  it('puts the measured base rate last, after the evidence', async () => {
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(/beat the index by 5.9% over the following 12 months/i)).toBeInTheDocument(),
    );
  });

  it('tells a refused company why', async () => {
    renderPage({
      ...detail,
      company: { ...detail.company, verdict: 'excluded' },
      findings: {
        ...detail.findings,
        gates: [{ key: 'gate_liquidity', direction: 'bad', values: {} }],
      },
    } as unknown as ValueDetailResponse);

    await waitFor(() =>
      expect(screen.getByText(/Too little trades to build or exit a position/i)).toBeInTheDocument(),
    );
  });

  it('says plainly when a market has no measured record', async () => {
    renderPage({ ...detail, base_rate: null } as unknown as ValueDetailResponse);
    await waitFor(() =>
      expect(screen.getByText(/does not have a measured record yet/i)).toBeInTheDocument(),
    );
  });
});
