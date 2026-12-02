import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { NewsArticleDetail } from './NewsArticleDetail';
import type { NewsArticleDetail as NewsArticleDetailPayload } from '@/types/news';

vi.mock('@/api/news', () => ({
  newsApi: {
    getArticles: vi.fn(),
    getArticle: vi.fn(),
    requestAnalysis: vi.fn(),
    getAnalysis: vi.fn(),
    cancelAnalysis: vi.fn(),
    submitMappingFeedback: vi.fn(),
    submitAnalysisFeedback: vi.fn(),
  },
}));

vi.mock('@/api/client', () => ({
  api: {
    getResearchControl: vi.fn(),
    setResearchControl: vi.fn(),
  },
}));

import { newsApi } from '@/api/news';
import { api } from '@/api/client';
import type { ResearchControl } from '@/api/client';

const researchControl: ResearchControl = {
  enabled: true,
  model: 'qwen2.5:7b',
  backend: 'ollama',
  allowed_models: ['qwen2.5:7b'],
  allowed_backends: ['ollama', 'anthropic'],
  backends: {
    ollama: { models: ['qwen2.5:7b'], default_model: 'qwen2.5:7b' },
    anthropic: { models: ['claude-opus-5-5'], default_model: 'claude-opus-5-5' },
  },
};

const ARTICLE_ID = 'a0000000-0000-0000-0000-00000000000a';
const ANALYSIS_ID = 'b0000000-0000-0000-0000-00000000000b';

const articleDetail = {
  article_id: ARTICLE_ID,
  title: 'Trader loses $2M in exploit',
  publisher: 'coindesk.com',
  canonical_url: 'https://example.com/article',
  source: 'finviz',
  source_url: '',
  published_at: '2026-07-07T05:00:00+00:00',
  published_at_precision: 'minute',
  content_status: 'extracted',
  content_error: '',
  content_fetched_at: null,
  body: 'article body',
  dedup_key: 'k',
  raw_tags: [],
  ingested_at: '2026-07-07T05:01:00+00:00',
  assets: [
    { asset: 'ETH', symbol: 'ETH-USDT', relevance: 'direct', match_source: 'alias_body', confidence: 0.6 },
  ],
  analyses: [],
  feedback: [],
} as unknown as NewsArticleDetailPayload;

function renderDetail() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <NewsArticleDetail articleId={ARTICLE_ID} onClose={() => {}} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(newsApi.getArticle).mockReset();
  vi.mocked(newsApi.requestAnalysis).mockReset();
  vi.mocked(newsApi.getAnalysis).mockReset();
  vi.mocked(api.getResearchControl).mockResolvedValue(researchControl);
});

describe('NewsArticleDetail analyze flow', () => {
  test('a partial queue response (no result field) must not crash the modal', async () => {
    // Regression: the analyze 202 historically returned only
    // {analysis_id, article_id, status, requested_at, attempts}. Seeding the
    // cache with it made `analysis.result` UNDEFINED, the old `!== null`
    // guard passed, and AnalysisResultView white-screened the whole app.
    vi.mocked(newsApi.getArticle).mockResolvedValue(articleDetail);
    vi.mocked(newsApi.requestAnalysis).mockResolvedValue({
      analysis_id: ANALYSIS_ID,
      article_id: ARTICLE_ID,
      status: 'queued',
      requested_at: '2026-07-07T06:00:00+00:00',
      attempts: 0,
    } as never);
    vi.mocked(newsApi.getAnalysis).mockResolvedValue({
      analysis_id: ANALYSIS_ID,
      status: 'queued',
      requested_by: 'operator',
      requested_at: '2026-07-07T06:00:00+00:00',
      started_at: null,
      completed_at: null,
      model_id: '',
      prompt_version: '',
      result: null,
      error: '',
      attempts: 0,
    });

    renderDetail();
    fireEvent.click(await screen.findByTestId('analyze-button'));

    // The modal must survive and show the queued state.
    expect(await screen.findByText('Analyzing…')).toBeInTheDocument();
    expect(screen.getByText('Trader loses $2M in exploit')).toBeInTheDocument();
    expect(screen.queryByTestId('analysis-result')).not.toBeInTheDocument();
  });

  test('a completed analysis renders the structured result', async () => {
    vi.mocked(newsApi.getArticle).mockResolvedValue({
      ...articleDetail,
      analyses: [
        {
          analysis_id: ANALYSIS_ID,
          status: 'completed',
          requested_by: 'operator',
          requested_at: '2026-07-07T06:00:00+00:00',
          started_at: '2026-07-07T06:00:05+00:00',
          completed_at: '2026-07-07T06:00:20+00:00',
          model_id: 'qwen2.5:7b',
          prompt_version: 'news-v1',
          result: {
            summary: 'MEV exploit cost a trader $2M.',
            disclaimer: 'Research interpretation only.',
            risk_flags: ['ambiguous_mapping'],
            article_facts: ['A trader lost $2 million.'],
            primary_assets: [],
          },
          error: '',
          attempts: 1,
        },
      ],
    } as unknown as NewsArticleDetailPayload);
    vi.mocked(newsApi.getAnalysis).mockResolvedValue({
      analysis_id: ANALYSIS_ID,
      status: 'completed',
      requested_by: 'operator',
      requested_at: '2026-07-07T06:00:00+00:00',
      started_at: '2026-07-07T06:00:05+00:00',
      completed_at: '2026-07-07T06:00:20+00:00',
      model_id: 'qwen2.5:7b',
      prompt_version: 'news-v1',
      result: {
        summary: 'MEV exploit cost a trader $2M.',
        disclaimer: 'Research interpretation only.',
        risk_flags: ['ambiguous_mapping'],
        article_facts: ['A trader lost $2 million.'],
        primary_assets: [],
      },
      error: '',
      attempts: 1,
    } as never);

    renderDetail();

    expect(await screen.findByTestId('analysis-result')).toBeInTheDocument();
    expect(screen.getByText('MEV exploit cost a trader $2M.')).toBeInTheDocument();
  });

  test('AI source dropdown defaults to the control backend and sends the pick', async () => {
    vi.mocked(newsApi.getArticle).mockResolvedValue(articleDetail);
    vi.mocked(newsApi.requestAnalysis).mockResolvedValue({
      analysis_id: ANALYSIS_ID,
      status: 'queued',
      requested_by: 'operator',
      requested_at: '2026-07-07T06:00:00+00:00',
      started_at: null,
      completed_at: null,
      model_id: '',
      prompt_version: '',
      result: null,
      error: '',
      attempts: 0,
      backend: 'anthropic',
    } as never);
    vi.mocked(newsApi.getAnalysis).mockResolvedValue({
      analysis_id: ANALYSIS_ID,
      status: 'queued',
      requested_by: 'operator',
      requested_at: '2026-07-07T06:00:00+00:00',
      started_at: null,
      completed_at: null,
      model_id: '',
      prompt_version: '',
      result: null,
      error: '',
      attempts: 0,
      backend: 'anthropic',
    });

    renderDetail();

    const select = (await screen.findByTestId('ai-source-select')) as HTMLSelectElement;
    expect(select.value).toBe('ollama');

    fireEvent.change(select, { target: { value: 'anthropic' } });
    fireEvent.click(screen.getByTestId('analyze-button'));

    await waitFor(() => {
      expect(newsApi.requestAnalysis).toHaveBeenCalledWith(ARTICLE_ID, 'anthropic');
    });
  });

  test('a running analysis shows Cancel and cancelling flips it to cancelled', async () => {
    const running = {
      analysis_id: ANALYSIS_ID,
      status: 'running' as const,
      requested_by: 'operator',
      requested_at: '2026-07-07T06:00:00+00:00',
      started_at: '2026-07-07T06:00:05+00:00',
      completed_at: null,
      model_id: '',
      prompt_version: '',
      result: null,
      error: '',
      attempts: 1,
      backend: 'anthropic',
    };
    vi.mocked(newsApi.getArticle).mockResolvedValue({
      ...articleDetail,
      analyses: [running],
    } as unknown as NewsArticleDetailPayload);
    vi.mocked(newsApi.getAnalysis).mockResolvedValue(running);
    vi.mocked(newsApi.cancelAnalysis).mockResolvedValue({
      ...running,
      status: 'cancelled',
      completed_at: '2026-07-07T06:05:00+00:00',
      error: 'cancelled by operator',
    });

    renderDetail();

    // Stuck analysis: the analyze button is locked in "Analyzing…" — Cancel is the way out.
    expect(await screen.findByText('Analyzing…')).toBeDisabled();
    fireEvent.click(await screen.findByTestId('cancel-analysis-button'));

    await waitFor(() => {
      expect(newsApi.cancelAnalysis).toHaveBeenCalledWith(ANALYSIS_ID);
    });
    // Terminal state: Cancel disappears, the analyze button unlocks.
    await waitFor(() => {
      expect(screen.queryByTestId('cancel-analysis-button')).not.toBeInTheDocument();
    });
    expect(screen.getByTestId('analyze-button')).toBeEnabled();
  });
});
