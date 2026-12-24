import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { FlowAnalysisModal, PortfolioAnalysisModal, RadarAnalysisModal } from './modals';
import type {
  AnalysisBackends,
  FlowAnalysisResponse,
  NarrativeAnalysisResponse,
  PortfolioAnalysisResponse,
} from '@/types/narrative';

vi.mock('@/api/narrativeAnalysis', () => ({
  narrativeAnalysisApi: {
    getBackends: vi.fn(),
    analyzeFlows: vi.fn(),
    analyzeRadar: vi.fn(),
    analyzeNarrative: vi.fn(),
    analyzePortfolios: vi.fn(),
    analyzePortfolio: vi.fn(),
  },
}));

import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';

const mockFlows = narrativeAnalysisApi.analyzeFlows as ReturnType<typeof vi.fn>;
const mockNarrative = narrativeAnalysisApi.analyzeNarrative as ReturnType<typeof vi.fn>;
const mockPortfolio = narrativeAnalysisApi.analyzePortfolio as ReturnType<typeof vi.fn>;

const BACKENDS: AnalysisBackends = { backends: ['ollama', 'cli'], default: 'ollama', available: true };
const META = { backend: 'ollama', model: 'qwen2.5:7b', snapshot_generated_at: '2026-07-08T05:00:00+00:00', prompt_version: 'narrative-v1' };
const DISCLAIMER = 'Research interpretation only; not financial advice or an executable trading signal.';

const FLOW: FlowAnalysisResponse = {
  kind: 'flows',
  ...META,
  analysis: {
    regime_read: 'Risk-on, alt rotation building.',
    posture: 'risk_on',
    rotating_into: ['AI'],
    rotating_out_of: ['Memes'],
    watch_items: ['ETF flows'],
    caveats: [],
    disclaimer: DISCLAIMER,
  },
};

const NARRATIVE: NarrativeAnalysisResponse = {
  kind: 'narrative',
  narrative_id: 'ai',
  name: 'AI',
  ...META,
  analysis: {
    summary: 'Early but increasingly crowded.',
    stage: 'accelerating',
    confidence: 0.6,
    metrics_read: 'Strength 0.8 with mild drawdown.',
    tailwinds: ['strong TVL'],
    headwinds: ['late entrants'],
    caveats: [],
    disclaimer: DISCLAIMER,
  },
};

const PORTFOLIO: PortfolioAnalysisResponse = {
  kind: 'portfolio',
  template: 'balanced',
  ...META,
  analysis: {
    summary: 'Concentrated in a single high-tier core.',
    verdict: 'concentrated',
    confidence: 0.5,
    construction_read: 'Top weight 30% sits in the high-risk tier.',
    strengths: ['clear core'],
    concerns: ['high-tier heavy'],
    caveats: [],
    disclaimer: DISCLAIMER,
  },
};

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const runButton = () => screen.getByRole('button', { name: /run/i });
const controls = { backends: BACKENDS, backend: undefined, onBackendChange: () => {}, onClose: () => {} };

describe('narrative analysis modals', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear(); // persistent analysis cache — isolate tests
  });

  test('flow modal does not auto-run and renders the posture + regime read on demand', async () => {
    mockFlows.mockResolvedValue(FLOW);
    render(<FlowAnalysisModal {...controls} />, { wrapper: wrapper() });

    expect(mockFlows).not.toHaveBeenCalled();
    expect(screen.getByText(/Run the analysis/)).toBeInTheDocument();

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText('Risk-on, alt rotation building.')).toBeInTheDocument());
    expect(screen.getByText('risk-on')).toBeInTheDocument();
    expect(screen.getByText('AI')).toBeInTheDocument(); // rotating into
    expect(screen.getByText(/not financial advice/i)).toBeInTheDocument();
  });

  test('radar per-narrative modal runs analyzeNarrative and renders the stage', async () => {
    mockNarrative.mockResolvedValue(NARRATIVE);
    render(<RadarAnalysisModal mode="narrative" narrativeId="ai" name="AI" {...controls} />, { wrapper: wrapper() });

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText('Early but increasingly crowded.')).toBeInTheDocument());
    expect(mockNarrative).toHaveBeenCalledWith('ai', undefined, undefined);
    expect(screen.getByText('accelerating')).toBeInTheDocument();
    expect(screen.getByText('strong TVL')).toBeInTheDocument();
  });

  test('a model picked in the window is sent with the source it belongs to', async () => {
    mockNarrative.mockResolvedValue(NARRATIVE);
    const backends: AnalysisBackends = {
      backends: ['ollama', 'codex'],
      default: 'codex',
      default_model: 'c2',
      models: { ollama: ['q'], codex: ['c1', 'c2'] },
      available: true,
    };
    render(<RadarAnalysisModal mode="narrative" narrativeId="ai" name="AI" {...controls} backends={backends} />, {
      wrapper: wrapper(),
    });

    fireEvent.change(screen.getByTestId('ai-model-select'), { target: { value: 'c1' } });
    fireEvent.click(runButton());

    await waitFor(() => expect(mockNarrative).toHaveBeenCalledWith('ai', 'codex', 'c1'));
  });

  test('portfolio per-template modal runs analyzePortfolio and renders the verdict', async () => {
    mockPortfolio.mockResolvedValue(PORTFOLIO);
    render(<PortfolioAnalysisModal mode="template" template="balanced" {...controls} />, { wrapper: wrapper() });

    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByText('Concentrated in a single high-tier core.')).toBeInTheDocument());
    expect(mockPortfolio).toHaveBeenCalledWith('balanced', undefined, undefined);
    expect(screen.getByText('concentrated')).toBeInTheDocument();
    expect(screen.getByText('high-tier heavy')).toBeInTheDocument();
  });
});
