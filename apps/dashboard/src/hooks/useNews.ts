import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { newsApi } from '@/api/news';
import type { NewsAnalysisSummary, NewsFeedbackVerdict } from '@/types/news';
import { NewsDisabledError, newsRetry } from '@/api/newsErrors';
import type { AiPick } from '@/components/narrative/analysis/AiPickSelects';

const LIST_REFETCH_MS = 60_000; // articles arrive every poll cycle (minutes), 1 min is plenty
const ANALYSIS_POLL_MS = 3_000;

export function useNewsArticles(params: { symbol: string; includeBroad: boolean; enabled?: boolean }) {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: ['news-articles', params.symbol, params.includeBroad],
    queryFn: () => newsApi.getArticles({ symbol: params.symbol, includeBroad: params.includeBroad }),
    refetchInterval: (query) => (query.state.error instanceof NewsDisabledError ? false : LIST_REFETCH_MS),
    retry: newsRetry(queryClient.getDefaultOptions().queries?.retry as Parameters<typeof newsRetry>[0]),
    enabled: params.enabled ?? true,
  });
}

/** A news window's source and model lists, starting from its job's own pick. */
export function useNewsBackends(job: 'analysis' | 'synthesis') {
  return useQuery({
    queryKey: ['news-backends', job],
    queryFn: () => newsApi.getBackends(job),
    staleTime: 60_000,
  });
}

export function useNewsArticle(articleId: string | null) {
  return useQuery({
    queryKey: ['news-article', articleId],
    queryFn: () => newsApi.getArticle(articleId as string),
    enabled: articleId !== null,
  });
}

function isActive(analysis: NewsAnalysisSummary | undefined): boolean {
  return analysis !== undefined && (analysis.status === 'queued' || analysis.status === 'running');
}

/** Polls one analysis while it is queued/running; stops on a terminal state. */
export function useNewsAnalysis(analysisId: string | null) {
  return useQuery({
    queryKey: ['news-analysis', analysisId],
    queryFn: () => newsApi.getAnalysis(analysisId as string),
    enabled: analysisId !== null,
    refetchInterval: (query) => (isActive(query.state.data) ? ANALYSIS_POLL_MS : false),
  });
}

export function useRequestAnalysis(articleId: string | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (pick: AiPick) => newsApi.requestAnalysis(articleId as string, pick.backend, pick.model),
    onSuccess: (analysis) => {
      queryClient.setQueryData(['news-analysis', analysis.analysis_id], analysis);
      void queryClient.invalidateQueries({ queryKey: ['news-article', articleId] });
      void queryClient.invalidateQueries({ queryKey: ['news-articles'] });
    },
  });
}

export function useCancelAnalysis(articleId: string | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (analysisId: string) => newsApi.cancelAnalysis(analysisId),
    onSuccess: (analysis) => {
      queryClient.setQueryData(['news-analysis', analysis.analysis_id], analysis);
      void queryClient.invalidateQueries({ queryKey: ['news-article', articleId] });
      void queryClient.invalidateQueries({ queryKey: ['news-articles'] });
    },
  });
}

export function useSubmitMappingFeedback(articleId: string | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ asset, verdict }: { asset: string; verdict: NewsFeedbackVerdict }) =>
      newsApi.submitMappingFeedback(articleId as string, asset, verdict),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['news-article', articleId] });
    },
  });
}

export function useSubmitAnalysisFeedback(articleId: string | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ analysisId, verdict }: { analysisId: string; verdict: NewsFeedbackVerdict }) =>
      newsApi.submitAnalysisFeedback(analysisId, verdict),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['news-article', articleId] });
    },
  });
}
