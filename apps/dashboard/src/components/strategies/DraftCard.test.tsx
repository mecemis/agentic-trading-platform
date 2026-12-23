import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { StrategyDraftResult } from '@/api/client';
import { DraftCard, draftedBy, suggestedDraftId } from './DraftCard';

vi.mock('@/api/client', () => ({ api: { createStrategy: vi.fn() } }));

import { api } from '@/api/client';

const RULES = { entry_long: { mode: 'all', conditions: [] }, stop: { kind: 'pct', value: 0.02 } };
const TEXT = 'buy BTC at market if it rose 1% in the last 2 seconds';

const OK: StrategyDraftResult = {
  ok: true,
  draft: { name: 'BTC jump', symbol: 'BTC-USDT', interval: '1m', parameters: RULES },
  lines: ['Long when return over 1 bars > 0.01', 'Stop: 2% from entry'],
  assumptions: ['a 2% stop, since none was given'],
  unsupported: ["'last 2 seconds': the shortest window is one closed 1m candle"],
  problems: [],
  backend: 'claude-cli',
  model: 'Sonnet 4.5',
  cost_usd: 0,
};

function wrapper() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

describe('DraftCard', () => {
  beforeEach(() => vi.mocked(api.createStrategy).mockReset().mockResolvedValue({ strategy_id: 'btc-jump-v1' }));

  test('shows the readable rules, the assumptions, the unsupported parts and who drafted it', () => {
    render(<DraftCard result={OK} text={TEXT} onCreated={vi.fn()} onDiscard={vi.fn()} />, { wrapper: wrapper() });

    expect(screen.getByText('Long when return over 1 bars > 0.01')).toBeInTheDocument();
    expect(screen.getByText('a 2% stop, since none was given')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('shortest window is one closed 1m candle');
    expect(screen.getByText(/Drafted by claude-cli\/Sonnet 4\.5/)).toBeInTheDocument();
    expect(screen.getByLabelText('Strategy ID')).toHaveValue('btc-jump-v1');
  });

  test('Discard creates nothing', () => {
    const onDiscard = vi.fn();
    render(<DraftCard result={OK} text={TEXT} onCreated={vi.fn()} onDiscard={onDiscard} />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));

    expect(onDiscard).toHaveBeenCalledTimes(1);
    expect(api.createStrategy).not.toHaveBeenCalled();
  });

  test('Add strategy sends the rules, the user text and the model that drafted them', async () => {
    const onCreated = vi.fn();
    render(<DraftCard result={OK} text={TEXT} onCreated={onCreated} onDiscard={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Add strategy' }));

    await waitFor(() =>
      expect(api.createStrategy).toHaveBeenCalledWith({
        strategy_id: 'btc-jump-v1',
        name: 'BTC jump',
        family: 'rules',
        parameters: RULES,
        description: TEXT,
        drafted_by: 'claude-cli/sonnet-4.5',
        symbol: 'BTC-USDT',
        interval: '1m',
        max_allocation_pct: 10,
      }),
    );
    expect(onCreated).toHaveBeenCalledWith({ strategyId: 'btc-jump-v1', symbol: 'BTC-USDT', interval: '1m' });
  });

  test('a failed draft lists its problems and offers no Add', () => {
    const failed: StrategyDraftResult = {
      ...OK,
      ok: false,
      draft: null,
      lines: [],
      problems: ['stop: Field required'],
    };
    render(<DraftCard result={failed} text={TEXT} onCreated={vi.fn()} onDiscard={vi.fn()} />, { wrapper: wrapper() });

    expect(screen.getByRole('alert')).toHaveTextContent('stop: Field required');
    expect(screen.queryByRole('button', { name: 'Add strategy' })).not.toBeInTheDocument();
  });

  test('ids and the drafted-by marker fit what the gateway accepts', () => {
    expect(suggestedDraftId('BTC 1% jump!')).toBe('btc-1-jump-v1');
    expect(suggestedDraftId('42')).toBe('my-42-v1');
    expect(draftedBy('Ollama', 'llama3.1:8b')).toBe('ollama/llama3.1:8b');
    expect(draftedBy('x', 'M'.repeat(200))).toHaveLength(100);
  });
});
