import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { RelevantNewsPanel } from './RelevantNewsPanel';
import { NewsDisabledError } from '@/api/newsErrors';
import type { NewsArticleDetail, NewsArticleListItem } from '@/types/news';

vi.mock('@/api/news', () => ({
  newsApi: {
    getArticles: vi.fn(),
    getArticle: vi.fn(),
    requestAnalysis: vi.fn(),
    getAnalysis: vi.fn(),
    submitMappingFeedback: vi.fn(),
    submitAnalysisFeedback: vi.fn(),
  },
}));

import { newsApi } from '@/api/news';

const mockGetArticles = newsApi.getArticles as ReturnType<typeof vi.fn>;
const mockGetArticle = newsApi.getArticle as ReturnType<typeof vi.fn>;
const mockMappingFeedback = newsApi.submitMappingFeedback as ReturnType<typeof vi.fn>;

function article(overrides: Partial<NewsArticleListItem> = {}): NewsArticleListItem {
  return {
    article_id: 'a1',
    title: 'Bitcoin ETF sees record inflows',
    publisher: 'CoinDesk',
    canonical_url: 'https://pub.example/etf',
    source: 'finviz',
    source_url: 'https://finviz.com/news?v=5',
    published_at: new Date(Date.now() - 38 * 60_000).toISOString(),
    published_at_precision: 'minute',
    content_status: 'extracted',
    ingested_at: new Date().toISOString(),
    relevance: 'direct',
    matched_alias: 'BTCUSD',
    confidence: 1,
    assets: [
      { asset: 'BTC', symbol: 'BTC-USDT', relevance: 'direct', match_source: 'finviz_tag', confidence: 1 },
    ],
    latest_analysis_id: null,
    analysis_status: null,
    ...overrides,
  };
}

function detail(): NewsArticleDetail {
  const base = article();
  return {
    ...base,
    dedup_key: 'k',
    raw_tags: ['BTCUSD'],
    body: 'Inflows reached a record high.',
    content_error: '',
    content_fetched_at: null,
    analyses: [],
    feedback: [],
  };
}

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function renderPanel() {
  return render(<RelevantNewsPanel symbol="BTC-USDT" />, { wrapper });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('RelevantNewsPanel', () => {
  test('renders articles for the selected pair', async () => {
    mockGetArticles.mockResolvedValue({
      articles: [article()],
      count: 1,
      symbol: 'BTC-USDT',
      include_broad: true,
    });
    renderPanel();
    expect(screen.getByText(/Relevant News — BTC/)).toBeTruthy();
    await waitFor(() => expect(screen.getByText('Bitcoin ETF sees record inflows')).toBeTruthy());
    expect(screen.getByText('CoinDesk')).toBeTruthy();
    expect(screen.getByText('direct')).toBeTruthy();
    expect(mockGetArticles).toHaveBeenCalledWith({ symbol: 'BTC-USDT', includeBroad: true });
  });

  test('shows AI badge when an analysis exists', async () => {
    mockGetArticles.mockResolvedValue({
      articles: [article({ analysis_status: 'completed', latest_analysis_id: 'an1' })],
      count: 1,
      symbol: 'BTC-USDT',
      include_broad: true,
    });
    renderPanel();
    await waitFor(() => expect(screen.getByText('AI')).toBeTruthy());
  });

  test('shows empty state when nothing is mapped', async () => {
    mockGetArticles.mockResolvedValue({ articles: [], count: 0, symbol: 'BTC-USDT', include_broad: true });
    renderPanel();
    await waitFor(() => expect(screen.getByText('No news yet')).toBeTruthy());
  });

  test('surfaces API errors', async () => {
    mockGetArticles.mockRejectedValue(new Error('news API error: 502'));
    renderPanel();
    await waitFor(() => expect(screen.getByText('News unavailable')).toBeTruthy());
  });

  test('with news collection off, says so and how to turn it on', async () => {
    mockGetArticles.mockRejectedValue(new NewsDisabledError());
    renderPanel();
    expect(await screen.findByText('News is off')).toBeInTheDocument();
    expect(screen.getByText(/LLM_RESEARCH_NEWS_ENABLED=true/)).toBeInTheDocument();
  });

  test('toggling include-broad refetches with the flag off', async () => {
    mockGetArticles.mockResolvedValue({
      articles: [article()],
      count: 1,
      symbol: 'BTC-USDT',
      include_broad: true,
    });
    renderPanel();
    await waitFor(() => expect(screen.getByText('Bitcoin ETF sees record inflows')).toBeTruthy());
    fireEvent.click(screen.getByLabelText(/include broad market/i));
    await waitFor(() =>
      expect(mockGetArticles).toHaveBeenCalledWith({ symbol: 'BTC-USDT', includeBroad: false }),
    );
  });

  test('chart-markers toggle reports the new state to the page', async () => {
    mockGetArticles.mockResolvedValue({ articles: [], count: 0, symbol: 'BTC-USDT', include_broad: true });
    const onChange = vi.fn();
    render(<RelevantNewsPanel symbol="BTC-USDT" showMarkers={false} onShowMarkersChange={onChange} />, {
      wrapper,
    });
    fireEvent.click(screen.getByLabelText(/chart markers/i));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  test('flagging a mapping as wrong submits operator feedback', async () => {
    mockGetArticles.mockResolvedValue({
      articles: [article()],
      count: 1,
      symbol: 'BTC-USDT',
      include_broad: true,
    });
    mockGetArticle.mockResolvedValue(detail());
    mockMappingFeedback.mockResolvedValue({
      feedback_id: 'f1',
      target: 'mapping',
      asset: 'BTC',
      analysis_id: null,
      verdict: 'incorrect',
      note: '',
      submitted_by: 'operator',
      submitted_at: new Date().toISOString(),
    });
    renderPanel();
    await waitFor(() => expect(screen.getByText('Bitcoin ETF sees record inflows')).toBeTruthy());
    fireEvent.click(screen.getByText('Bitcoin ETF sees record inflows'));
    await waitFor(() => expect(screen.getByTestId('asset-group-BTC')).toBeTruthy());
    fireEvent.click(screen.getByLabelText('mapping to BTC is wrong'));
    await waitFor(() => expect(mockMappingFeedback).toHaveBeenCalledWith('a1', 'BTC', 'incorrect'));
  });

  test('clicking an article opens the detail modal with attribution and analyze action', async () => {
    mockGetArticles.mockResolvedValue({
      articles: [article()],
      count: 1,
      symbol: 'BTC-USDT',
      include_broad: true,
    });
    mockGetArticle.mockResolvedValue(detail());
    renderPanel();
    await waitFor(() => expect(screen.getByText('Bitcoin ETF sees record inflows')).toBeTruthy());
    fireEvent.click(screen.getByText('Bitcoin ETF sees record inflows'));
    await waitFor(() => expect(screen.getByTestId('news-modal')).toBeTruthy());
    await waitFor(() =>
      expect(screen.getByText('open original ↗').getAttribute('href')).toBe('https://pub.example/etf'),
    );
    expect(screen.getByTestId('analyze-button')).toBeTruthy();
    expect(screen.getByText('Inflows reached a record high.')).toBeTruthy();
  });
});
