import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { NewStrategyForm } from './NewStrategyForm';
import type { StrategyTemplatesResponse } from '@/api/client';

vi.mock('@/api/client', () => ({
  api: {
    getStrategyTemplates: vi.fn(),
    createStrategy: vi.fn(),
  },
}));

import { api } from '@/api/client';

const templates: StrategyTemplatesResponse = {
  intervals: ['1h', '4h', '1d'],
  max_allocation_pct: 25,
  templates: [
    {
      family: 'momentum',
      label: 'Momentum (RSI, SMA, MACD)',
      description: 'Long while price is above SMA(50).',
      regimes: ['trending_up'],
      default_interval: '1h',
      parameters: [
        { name: 'rsi_upper', min: 55, max: 80, step: 5, default: 70, integer: false, description: 'RSI ceiling' },
        { name: 'atr_multiplier', min: 1, max: 3, step: 0.5, default: 1.5, integer: false, description: 'ATR stop' },
      ],
    },
    {
      family: 'tsmom',
      label: 'Time-series momentum',
      description: 'Hold the sign of the trailing return.',
      regimes: ['trending_up'],
      default_interval: '4h',
      parameters: [
        { name: 'lookback_bars', min: 24, max: 720, step: 24, default: 168, integer: true, description: 'Bars' },
      ],
    },
    {
      family: 'rules',
      label: 'Described rules',
      description: 'Rules drafted from a description.',
      regimes: ['trending_up'],
      default_interval: '1h',
      parameters: [],
      described: true,
    },
  ],
};

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.getStrategyTemplates).mockResolvedValue(templates);
  vi.mocked(api.createStrategy).mockReset().mockResolvedValue({ strategy_id: 'my-momentum-v1' });
});

describe('NewStrategyForm', () => {
  test('a family built from a description is not offered as a slider form', async () => {
    render(<NewStrategyForm onCreated={vi.fn()} />, { wrapper: wrapper() });
    await screen.findByLabelText('rsi_upper');

    const families = Array.from((screen.getByLabelText('Family') as HTMLSelectElement).options).map((o) => o.value);
    expect(families).toEqual(['momentum', 'tsmom']);
  });

  test('starts from the first template with its defaults', async () => {
    render(<NewStrategyForm onCreated={vi.fn()} />, { wrapper: wrapper() });

    expect(await screen.findByLabelText('rsi_upper')).toHaveValue(70);
    expect(screen.getByLabelText('atr_multiplier')).toHaveValue(1.5);
    expect(screen.getByLabelText('Strategy ID')).toHaveValue('my-momentum-v1');
    expect(screen.getByText('Long while price is above SMA(50).')).toBeInTheDocument();
  });

  test('switching family swaps the parameters and the default interval', async () => {
    render(<NewStrategyForm onCreated={vi.fn()} />, { wrapper: wrapper() });
    await screen.findByLabelText('rsi_upper');

    fireEvent.change(screen.getByLabelText('Family'), { target: { value: 'tsmom' } });

    expect(screen.queryByLabelText('rsi_upper')).not.toBeInTheDocument();
    expect(screen.getByLabelText('lookback_bars')).toHaveValue(168);
    expect(screen.getByLabelText('Interval')).toHaveValue('4h');
    expect(screen.getByLabelText('Strategy ID')).toHaveValue('my-tsmom-v1');
  });

  test('submits the strategy with numeric parameters and reports it', async () => {
    const onCreated = vi.fn();
    render(<NewStrategyForm onCreated={onCreated} />, { wrapper: wrapper() });
    await screen.findByLabelText('rsi_upper');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My momentum' } });
    fireEvent.change(screen.getByLabelText('Symbol'), { target: { value: 'eth-usdt' } });
    fireEvent.change(screen.getByLabelText('rsi_upper'), { target: { value: '75' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create strategy' }));

    await waitFor(() => expect(api.createStrategy).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.createStrategy).mock.calls[0][0]).toEqual({
      strategy_id: 'my-momentum-v1',
      name: 'My momentum',
      family: 'momentum',
      parameters: { rsi_upper: 75, atr_multiplier: 1.5 },
      symbol: 'ETH-USDT',
      interval: '1h',
      max_allocation_pct: 10,
    });
    await waitFor(() =>
      expect(onCreated).toHaveBeenCalledWith({ strategyId: 'my-momentum-v1', symbol: 'ETH-USDT', interval: '1h' }),
    );
  });

  test('an out-of-range value blocks the submit and names the parameter', async () => {
    render(<NewStrategyForm onCreated={vi.fn()} />, { wrapper: wrapper() });
    await screen.findByLabelText('rsi_upper');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'x' } });
    fireEvent.change(screen.getByLabelText('rsi_upper'), { target: { value: '99' } });

    expect(screen.getByText(/rsi_upper must be between 55 and 80/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create strategy' })).toBeDisabled();
  });

  test('shows the server refusal', async () => {
    vi.mocked(api.createStrategy).mockRejectedValue(new Error("API error: Strategy 'my-momentum-v1' already exists"));
    render(<NewStrategyForm onCreated={vi.fn()} />, { wrapper: wrapper() });
    await screen.findByLabelText('rsi_upper');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create strategy' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('already exists');
  });
});
