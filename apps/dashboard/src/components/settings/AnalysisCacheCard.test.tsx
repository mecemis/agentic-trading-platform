import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test } from 'vitest';
import { AnalysisCacheCard } from './AnalysisCacheCard';
import { writeAnalysisCache } from '@/components/narrative/analysis/analysisCache';

function wrapper() {
  const client = new QueryClient();
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe('AnalysisCacheCard', () => {
  beforeEach(() => localStorage.clear());

  test('shows an empty count and disables clear when nothing is cached', () => {
    render(<AnalysisCacheCard />, { wrapper: wrapper() });
    expect(screen.getByTestId('analysis-cache-count')).toHaveTextContent('0 cached');
    expect(screen.getByRole('button', { name: 'Clear cache' })).toBeDisabled();
  });

  test('clears the cached analyses on click', () => {
    writeAnalysisCache(['narrative-analysis', 'flows', null], { x: 1 });
    writeAnalysisCache(['narrative-analysis', 'radar', null], { x: 2 });

    render(<AnalysisCacheCard />, { wrapper: wrapper() });
    expect(screen.getByTestId('analysis-cache-count')).toHaveTextContent('2 cached');

    fireEvent.click(screen.getByRole('button', { name: 'Clear cache' }));

    expect(screen.getByTestId('analysis-cache-count')).toHaveTextContent('0 cached');
    expect(screen.getByText('Cleared')).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
  });
});
