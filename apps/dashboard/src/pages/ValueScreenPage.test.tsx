// V5 — the value screen page.
//
// What is pinned here is what the page must never let a reader misread:
// an unscored block showing as a dash rather than zero, a refused company
// carrying its REASON rather than just its absence, and "cheap" not being
// presented as "undervalued".

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ValueScreenPage } from './ValueScreenPage';
import type { MarketRegimeResponse, ValueScoreRow, ValueScreenResponse } from '@/types/valueScreen';

const row = (over: Partial<ValueScoreRow>): ValueScoreRow =>
  ({
    market: 'bist',
    as_of: '2026-09-08',
    symbol: 'TUPRS',
    name: 'Tüpraş',
    sector: 'KİMYA',
    cohort: 'KİMYA',
    cohort_size: 52,
    period_end: '2026-06-30',
    available_from: '2026-08-28',
    currency: 'TRY',
    price: 180,
    market_cap: 3.5e11,
    enterprise_value: 4e11,
    earnings_yield: 0.159,
    ebitda_to_ev: 0.2,
    book_to_price: 1.1,
    sales_to_ev: 2.0,
    fcf_yield: 0.08,
    gross_profit_to_assets: 0.2,
    roe: 0.22,
    roa: 0.1,
    accruals_inverted: 0.02,
    net_debt_to_ebitda_inverted: -1.2,
    interest_cover: 6,
    current_ratio: 1.4,
    f_score: 8,
    fx_position_to_equity: -0.1,
    momentum_12_1: 0.3,
    above_200d: 0.1,
    high_52w_proximity: -0.05,
    value_z: 1.7,
    quality_z: 1.0,
    safety_z: 0.64,
    momentum_z: 1.62,
    composite: 1.24,
    peer_discount_pct: -0.53,
    implied_upside_pct: 1.14,
    decile: 1,
    rank_in_cohort: 1,
    rank_in_market: 4,
    passed_gates: true,
    gate_failures: null,
    verdict: 'undervalued',
    ...over,
  }) as ValueScoreRow;

const screenBody: ValueScreenResponse = {
  market: 'bist',
  as_of: '2026-09-08',
  count: 2,
  base_rate_horizon_sessions: 252,
  base_rates: [
    { decile: 1, n: 15871, mean_excess: 0.0588, hit_rate: 0.48 },
    { decile: 10, n: 15800, mean_excess: 0.066, hit_rate: 0.45 },
  ],
  companies: [
    row({}),
    row({
      symbol: 'THIN',
      name: 'Thin Co',
      // An insurer-shaped company: no classified balance sheet, so the safety
      // block has too few factors and is NOT scored.
      safety_z: null,
      peer_discount_pct: -0.12,
      implied_upside_pct: 0.14,
      decile: null,
      composite: 0.4,
      rank_in_market: null,
      passed_gates: false,
      gate_failures: 'liquidity,f_score',
      verdict: 'excluded',
    }),
  ],
};

const regimeBody: MarketRegimeResponse = {
  markets: [
    {
      market: 'bist',
      as_of: '2026-09-08',
      index_symbol: 'XU100',
      index_close: 14405,
      index_ma_200: 13383,
      index_above_ma_pct: 0.0764,
      index_return_12m: 0.3426,
      trend: 'bull',
      breadth_above_200d: 0.3983,
      breadth_measured: 236,
      earnings_yield_weighted: 0.0758,
      earnings_yield_median: 0.0454,
      risk_free_rate: 0.4001,
      risk_free_source: 'TEFAS MEVDUAT FAIZI (12m); premium vs real rate after inflation',
      equity_risk_premium: 0.0111,
      inflation_rate: 0.315,
      real_risk_free_rate: 0.0647,
      risk_budget: 0.64,
      risk_budget_reason: 'narrow participation (40% above their 200-day)',
    },
  ],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/value?excluded=1']}>
        <ValueScreenPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ValueScreenPage', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/market-regime')) return new Response(JSON.stringify(regimeBody));
        if (url.includes('/value-screen')) return new Response(JSON.stringify(screenBody));
        return new Response(JSON.stringify({ backends: [], default: 'claude', available: false }));
      }),
    );
  });

  it('renders the ranking', async () => {
    renderPage();
    expect(await screen.findByText('TUPRS')).toBeInTheDocument();
    expect(screen.getByText('+1.24')).toBeInTheDocument();
  });

  it('shows an unscored block as an empty slot, never as an average one', async () => {
    const { container } = renderPage();
    await screen.findByText('THIN');
    // The four block scores are one bar per row now. TUPRS scored all four;
    // THIN's safety block did not score at all. A flat bar would claim THIN is
    // exactly average on something nobody measured, so it renders as an empty
    // slot instead — and there must be exactly one, THIN's.
    expect(container.querySelectorAll('.value-bar--none')).toHaveLength(1);
    // Eight slots in total: four blocks for each of the two companies.
    expect(container.querySelectorAll('.value-bar')).toHaveLength(8);
  });

  it('links each row to the page that explains it', async () => {
    renderPage();
    const link = await screen.findByRole('link', { name: 'TUPRS' });
    expect(link).toHaveAttribute('href', '/value/bist/TUPRS');
  });

  it('gives a refused company its reason rather than only its absence', async () => {
    renderPage();
    await screen.findByText('THIN');
    // "why isn't X on the list" is the question a screen gets asked most.
    expect(screen.getByText(/too illiquid to trade/)).toBeInTheDocument();
    expect(screen.getByText(/failing balance-sheet checks/)).toBeInTheDocument();
  });

  it('shows how far below its peers a company trades, in money', async () => {
    renderPage();
    await screen.findByText('TUPRS');
    // A z-score is a position in a distribution; nobody can act on one.
    expect(screen.getByText('-53%')).toBeInTheDocument();
    expect(screen.getByText('114%')).toBeInTheDocument();
  });

  it('never presents the implied upside as a forecast', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/NOT a forecast/i)).toBeInTheDocument());
  });

  it('shows the measured base rate beside it', async () => {
    renderPage();
    // The one forward-looking number on the page that was measured.
    await waitFor(() => expect(screen.getByText(/5\.9% vs index over 12 months/)).toBeInTheDocument());
  });

  it('states that cheap alone is not undervalued', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/all three at once/i)).toBeInTheDocument());
  });

  it('shows the risk budget with its reasoning, not as a bare number', async () => {
    renderPage();
    await screen.findByText('64%');
    expect(screen.getByText(/narrow participation/)).toBeInTheDocument();
    expect(screen.getByText(/sizes the ranking; it never closes it/i)).toBeInTheDocument();
  });
});
