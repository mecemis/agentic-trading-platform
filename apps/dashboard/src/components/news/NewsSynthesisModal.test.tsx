import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { NewsSynthesisModal } from './NewsSynthesisModal';
import type { AnalysisBackends } from '@/types/narrative';
import i18n from '@/i18n';

vi.mock('@/api/news', () => ({ newsApi: { getBackends: vi.fn() } }));
vi.mock('@/api/newsSynthesis', () => ({ newsSynthesisApi: { synthesize: vi.fn() } }));

import { newsApi } from '@/api/news';
import { newsSynthesisApi } from '@/api/newsSynthesis';

// The news-summary job has its own pick (cli · opus), apart from the chart analysis.
const synthesisBackends: AnalysisBackends = {
  backends: ['ollama', 'cli'],
  default: 'cli',
  default_model: 'opus',
  models: { ollama: ['q'], cli: ['sonnet', 'opus'] },
  available: true,
};

function renderModal() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NewsSynthesisModal
        symbol="BTC-USDT"
        windowHours={48}
        maxArticles={15}
        backend={undefined}
        onBackendChange={() => {}}
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
}

describe('NewsSynthesisModal', () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    localStorage.clear();
    await i18n.changeLanguage('en');
    vi.mocked(newsApi.getBackends).mockResolvedValue(synthesisBackends);
    vi.mocked(newsSynthesisApi.synthesize).mockReturnValue(new Promise(() => {}));
  });

  test("the window starts from the news-summary job's own pick", async () => {
    renderModal();

    const source = (await screen.findByTestId('ai-source-select')) as HTMLSelectElement;
    expect(source.value).toBe('cli');
    expect((screen.getByTestId('ai-model-select') as HTMLSelectElement).selectedOptions[0].textContent).toBe(
      'opus (default)',
    );
    expect(newsApi.getBackends).toHaveBeenCalledWith('synthesis');
  });

  test('a model picked in the window is sent with its source', async () => {
    renderModal();

    fireEvent.change(await screen.findByTestId('ai-model-select'), { target: { value: 'sonnet' } });
    fireEvent.click(screen.getByRole('button', { name: /run/i }));

    await waitFor(() =>
      expect(newsSynthesisApi.synthesize).toHaveBeenCalledWith(
        expect.objectContaining({ symbol: 'BTC-USDT', backend: 'cli', model: 'sonnet' }),
      ),
    );
  });
});
