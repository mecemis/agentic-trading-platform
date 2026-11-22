import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';
import type { AnalysisBackends } from '@/types/narrative';

export interface AnalysisControls {
  readonly backends: AnalysisBackends | undefined;
  readonly aiAvailable: boolean;
  readonly backend: string | undefined;
  readonly setBackend: (backend: string) => void;
  /** Model within the chosen backend; undefined = that backend's own default. */
  readonly model: string | undefined;
  readonly setModel: (model: string | undefined) => void;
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
  const [backend, setBackendState] = useState<string | undefined>(undefined);
  const [model, setModel] = useState<string | undefined>(undefined);
  // Switching source clears the model: a model name belongs to one backend, and
  // carrying it across would ask for something the new backend does not have.
  const setBackend = (next: string) => {
    setBackendState(next);
    setModel(undefined);
  };
  return {
    backends: backendsQuery.data,
    aiAvailable: backendsQuery.data?.available ?? false,
    backend,
    setBackend,
    model,
    setModel,
  };
}
