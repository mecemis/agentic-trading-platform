import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { marketAnalysisApi } from '@/api/marketAnalysis';
import type { AnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';

/**
 * AI-backend availability + per-analysis source override for the Markets
 * chart analysis — same shape as the Narrative Intel controls, but sourced
 * from the market-analysis endpoints.
 */
export function useMarketAnalysisControls(): AnalysisControls {
  const backendsQuery = useQuery({
    queryKey: ['market-analysis-backends'],
    queryFn: marketAnalysisApi.getBackends,
    staleTime: 5 * 60_000,
  });
  // The model is picked inside each window, which drops it when the source changes.
  const [backend, setBackend] = useState<string | undefined>(undefined);
  return {
    backends: backendsQuery.data,
    aiAvailable: backendsQuery.data?.available ?? false,
    backend,
    setBackend,
  };
}
