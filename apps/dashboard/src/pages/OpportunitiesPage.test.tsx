import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { OpportunitiesPage } from './OpportunitiesPage';
import type { Opportunities, TokenRow } from '@/types/narrative';

vi.mock('@/api/narrative', () => ({
  narrativeApi: {
    getOpportunities: vi.fn(),
    getIngestStatus: vi.fn().mockResolvedValue({
      enabled: true,
      interval_hours: 24,
      running: false,
      last_collected_at: '2026-12-23T16:13:51+00:00',
      last_error: null,
    }),
  },
}));

vi.mock('@/api/narrativeAnalysis', () => ({
  narrativeAnalysisApi: { getBackends: vi.fn().mockResolvedValue({ backends: [], default: null }) },
}));

import { narrativeApi } from '@/api/narrative';

const token: TokenRow = {
  id: 'uniswap',
  symbol: 'UNI',
  name: 'Uniswap',
  market_cap: 5e9,
  price: 8,
  score: 0.71,
  risk_tier: 'low',
  features: { momentum_7d: 0.04 },
};

const payload: Opportunities = {
  generated_at: '2026-12-23T16:13:51+00:00',
  n_scored: 1,
  tier_counts: { low: 1 },
  tokens: [token],
  by_risk_tier: { low: [token], medium: [], high: [] },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <OpportunitiesPage />
    </QueryClientProvider>,
  );
}

describe('OpportunitiesPage', () => {
  test('lists the scored tokens with no developer-activity column (the source stopped sending it)', async () => {
    vi.mocked(narrativeApi.getOpportunities).mockResolvedValue(payload);

    renderPage();

    expect((await screen.findAllByText('UNI')).length).toBeGreaterThan(0);
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
    expect(headers).not.toContain('Dev');
  });
});
