import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { OpportunityAnalysisModal } from './OpportunityAnalysisModal';
import type { AnalysisBackends, MarketAnalysisResponse, TokenAnalysisResponse } from '@/types/narrative';

vi.mock('@/api/narrativeAnalysis', () => ({
  narrativeAnalysisApi: {
    getBackends: vi.fn(),
    analyzeToken: vi.fn(),
    analyzeMarket: vi.fn(),
  },
}));

import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';

const mockAnalyzeToken = narrativeAnalysisApi.analyzeToken as ReturnType<typeof vi.fn>;
const mockAnalyzeMarket = narrativeAnalysisApi.analyzeMarket as ReturnType<typeof vi.fn>;

const BACKENDS: AnalysisBackends = { backends: ['ollama', 'cli'], default: 'ollama', available: true };

const TOKEN_RESULT: TokenAnalysisResponse = {
  kind: 'token',
  token_id: 'lido-dao',
  symbol: 'LDO',
  snapshot_generated_at: '2026-07-08T05:00:00+00:00',
  backend: 'ollama',
  model: 'qwen2.5:7b',
  prompt_version: 'narrative-v1',
  analysis: {
    summary: 'Balanced but overhang-heavy.',
    verdict: 'cautious',
    confidence: 0.55,
    metrics_read: 'FDV/MC and insider allocation dominate.',
    bull_case: ['Smart money accumulating'],
    bear_case: ['Unlock overhang'],
    risk_flags: ['unlock_overhang', 'insider_heavy'],
    disclaimer: 'Research interpretation only; not financial advice or an executable trading signal.',
  },
};

const MARKET_RESULT: MarketAnalysisResponse = {
  kind: 'market',
  token_count: 3,
  snapshot_generated_at: '2026-07-08T05:00:00+00:00',
  backend: 'ollama',
  model: 'qwen2.5:7b',
  prompt_version: 'narrative-v1',
  analysis: {
    market_read: 'Risk-on, alt rotation building.',
    ranking: [
      { symbol: 'LDO', verdict: 'constructive', rationale: 'best score + inflows' },
      { symbol: 'RE', verdict: 'avoid', rationale: 'full unlock' },
    ],
    top_pick: 'LDO',
    avoid: ['RE'],
    caveats: ['thin liquidity'],
    disclaimer: 'Research interpretation only; not financial advice or an executable trading signal.',
  },
};

function newClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function wrapper(client: QueryClient = newClient()) {
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

const runButton = () => screen.getByRole('button', { name: /run/i });

describe('OpportunityAnalysisModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear(); // persistent analysis cache — isolate tests
  });

  test('does not auto-run on open — shows the idle prompt until "Run" is clicked', async () => {
    mockAnalyzeToken.mockResolvedValue(TOKEN_RESULT);
    render(
      <OpportunityAnalysisModal
        mode="token"
        tokenId="lido-dao"
        symbol="LDO"
        backends={BACKENDS}
        backend={undefined}
        onBackendChange={() => {}}
        onClose={() => {}}
      />,
      { wrapper: wrapper() },
    );

    // No LLM call fired just by opening the modal.
    expect(mockAnalyzeToken).not.toHaveBeenCalled();
    expect(screen.getByText(/Run the analysis/)).toBeInTheDocument();
    expect(runButton()).toHaveTextContent('Run');
  });

  test('runs a token analysis on demand and renders the verdict + risk flags', async () => {
    mockAnalyzeToken.mockResolvedValue(TOKEN_RESULT);
    render(
      <OpportunityAnalysisModal
        mode="token"
        tokenId="lido-dao"
        symbol="LDO"
        backends={BACKENDS}
        backend={undefined}
        onBackendChange={() => {}}
        onClose={() => {}}
      />,
      { wrapper: wrapper() },
    );

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText('Balanced but overhang-heavy.')).toBeInTheDocument());
    expect(mockAnalyzeToken).toHaveBeenCalledWith('lido-dao', undefined, undefined);
    expect(screen.getByText('cautious')).toBeInTheDocument();
    expect(screen.getByText('unlock overhang')).toBeInTheDocument();
    // disclaimer is always shown (advisory guarantee)
    expect(screen.getByText(/not financial advice/i)).toBeInTheDocument();
    // button flips to the re-run label
    expect(runButton()).toHaveTextContent('Re-run');
  });

  test('runs a market analysis on demand and renders the ranking + top pick', async () => {
    mockAnalyzeMarket.mockResolvedValue(MARKET_RESULT);
    render(
      <OpportunityAnalysisModal
        mode="market"
        backends={BACKENDS}
        backend={undefined}
        onBackendChange={() => {}}
        onClose={() => {}}
      />,
      { wrapper: wrapper() },
    );

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText('Risk-on, alt rotation building.')).toBeInTheDocument());
    expect(mockAnalyzeMarket).toHaveBeenCalledTimes(1);
    expect(screen.getByText('best score + inflows')).toBeInTheDocument();
    expect(screen.getByText('Top pick (now)')).toBeInTheDocument();
  });

  test('reuses the cached result when the modal is reopened (no second LLM call)', async () => {
    mockAnalyzeToken.mockResolvedValue(TOKEN_RESULT);
    const client = newClient();
    const props = {
      mode: 'token' as const,
      tokenId: 'lido-dao',
      symbol: 'LDO',
      backends: BACKENDS,
      backend: undefined,
      onBackendChange: () => {},
      onClose: () => {},
    };

    const first = render(<OpportunityAnalysisModal {...props} />, { wrapper: wrapper(client) });
    fireEvent.click(runButton());
    await waitFor(() => expect(screen.getByText('Balanced but overhang-heavy.')).toBeInTheDocument());
    expect(mockAnalyzeToken).toHaveBeenCalledTimes(1);
    first.unmount();

    // Reopen against the same client — cached data shows immediately, no new call.
    render(<OpportunityAnalysisModal {...props} />, { wrapper: wrapper(client) });
    expect(screen.getByText('Balanced but overhang-heavy.')).toBeInTheDocument();
    expect(mockAnalyzeToken).toHaveBeenCalledTimes(1);
  });

  test('persists across a reload — a fresh client seeds from storage without a new call', async () => {
    mockAnalyzeToken.mockResolvedValue(TOKEN_RESULT);
    const props = {
      mode: 'token' as const,
      tokenId: 'lido-dao',
      symbol: 'LDO',
      backends: BACKENDS,
      backend: undefined,
      onBackendChange: () => {},
      onClose: () => {},
    };

    const first = render(<OpportunityAnalysisModal {...props} />, { wrapper: wrapper(newClient()) });
    fireEvent.click(runButton());
    await waitFor(() => expect(screen.getByText('Balanced but overhang-heavy.')).toBeInTheDocument());
    expect(mockAnalyzeToken).toHaveBeenCalledTimes(1);
    first.unmount();

    // Simulate a reload: brand-new QueryClient (empty in-memory cache), same localStorage.
    render(<OpportunityAnalysisModal {...props} />, { wrapper: wrapper(newClient()) });
    expect(screen.getByText('Balanced but overhang-heavy.')).toBeInTheDocument();
    expect(mockAnalyzeToken).toHaveBeenCalledTimes(1); // seeded from localStorage, no new call
  });

  test('surfaces a failure without crashing', async () => {
    mockAnalyzeToken.mockRejectedValue(new Error('AI analysis backend unavailable'));
    render(
      <OpportunityAnalysisModal
        mode="token"
        tokenId="lido-dao"
        symbol="LDO"
        backends={BACKENDS}
        backend={undefined}
        onBackendChange={() => {}}
        onClose={() => {}}
      />,
      { wrapper: wrapper() },
    );

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText(/AI analysis failed/)).toBeInTheDocument());
  });
});
