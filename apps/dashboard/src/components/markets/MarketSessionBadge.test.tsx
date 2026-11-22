import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { ReactNode } from 'react';
import { MarketSessionBadge } from './MarketSessionBadge';
import type { MarketSessionState } from '@/types/market';

vi.mock('@/api/market', () => ({
  marketApi: {
    getSession: vi.fn(),
  },
}));

import { marketApi } from '@/api/market';

const getSession = vi.mocked(marketApi.getSession);

function sessionState(overrides: Partial<MarketSessionState> = {}): MarketSessionState {
  return {
    exchange: 'alpaca',
    as_of: '2026-07-14T05:47:00+00:00',
    is_24_7: false,
    state: 'closed',
    session: {
      trading_date: '2026-07-14',
      open_at: '2026-07-14T13:30:00+00:00',
      close_at: '2026-07-14T20:00:00+00:00',
      is_early_close: false,
    },
    previous_session_close: '2026-07-13T20:00:00+00:00',
    next_session_open: '2026-07-14T13:30:00+00:00',
    data_delay_minutes: 16,
    ...overrides,
  };
}

function Wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

describe('MarketSessionBadge', () => {
  beforeEach(() => {
    getSession.mockReset();
  });

  test('renders nothing (and asks nothing) for 24/7 venues', () => {
    const { container } = render(<MarketSessionBadge exchange="binance" />, { wrapper: Wrapper });
    expect(container.firstChild).toBeNull();
    expect(getSession).not.toHaveBeenCalled();
  });

  test('closed equity market shows chip, next open and the SIP delay', async () => {
    getSession.mockResolvedValue(sessionState());
    render(<MarketSessionBadge exchange="alpaca" />, { wrapper: Wrapper });

    await waitFor(() => expect(screen.getByTestId('session-badge')).toBeInTheDocument());
    expect(screen.getByText('Market closed')).toBeInTheDocument();
    expect(screen.getByText(/opens/)).toBeInTheDocument();
    expect(screen.getByText(/delayed ~16 min \(SIP\)/)).toBeInTheDocument();
  });

  test('open market shows the close time and flags early closes', async () => {
    getSession.mockResolvedValue(
      sessionState({
        state: 'open',
        session: {
          trading_date: '2026-11-27',
          open_at: '2026-11-27T14:30:00+00:00',
          close_at: '2026-11-27T18:00:00+00:00',
          is_early_close: true,
        },
      }),
    );
    render(<MarketSessionBadge exchange="alpaca" />, { wrapper: Wrapper });

    await waitFor(() => expect(screen.getByText('Market open')).toBeInTheDocument());
    expect(screen.getByText('early close')).toBeInTheDocument();
    expect(screen.getByText(/closes/)).toBeInTheDocument();
  });
});
