import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';
import type { AnalysisBackends } from '@/types/narrative';

export interface AnalysisControls {
  readonly backends: AnalysisBackends | undefined;
  readonly aiAvailable: boolean;
  readonly backend: string | undefined;
  readonly setBackend: (backend: string) => void;
}

/**
 * Shared AI-backend availability + per-analysis source override, reused by every
 * Narrative Intel page that hosts an analysis modal.
 */
export function useAnalysisControls(): AnalysisControls {
  const backendsQuery = useQuery({
    queryKey: ['narrative-analysis-backends'],
    queryFn: narrativeAnalysisApi.getBackends,
    staleTime: 5 * 60_000,
  });
  // The model is picked inside each window (AnalysisModalShell), which drops
  // it when the source changes.
  const [backend, setBackend] = useState<string | undefined>(undefined);
  return {
    backends: backendsQuery.data,
    aiAvailable: backendsQuery.data?.available ?? false,
    backend,
    setBackend,
  };
}
