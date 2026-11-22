// Adding a screened company to the watchlist, from the row.
//
// Two things are pinned. The venue must match the market — a BIST ticker sent
// to the US venue is rejected as a malformed pair, which is how equities
// watched from the Squeeze Radar once silently never appeared. And the control
// must not navigate: the row is a link to the company page.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { WATCHLIST_VENUE, WatchlistStar } from './WatchlistStar';

function renderStar(market: 'bist' | 'us', symbol: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <WatchlistStar symbol={symbol} market={market} />
    </QueryClientProvider>,
  );
}

describe('WatchlistStar', () => {
  beforeEach(() => vi.unstubAllGlobals());

  it('sends a BIST share to the BIST venue, never the US one', async () => {
    const seen: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        seen.push(String(init?.body ?? ''));
        return new Response(JSON.stringify({ created: true }));
      }),
    );

    renderStar('bist', 'THYAO');
    fireEvent.click(screen.getByRole('button'));

    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0]).toContain('"exchange":"bist"');
    expect(seen[0]).toContain('"symbol":"THYAO"');
  });

  it('maps each market to exactly one venue', () => {
    expect(WATCHLIST_VENUE.bist).toBe('bist');
    expect(WATCHLIST_VENUE.us).toBe('alpaca');
  });

  it('says when the company was already on the list', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ created: false }))),
    );

    renderStar('us', 'AAPL');
    fireEvent.click(screen.getByRole('button'));

    // "already there" is a different fact from "added", and a control that
    // renders the same tick for both trains the operator to stop reading it.
    await waitFor(() =>
      expect(screen.getByRole('button')).toHaveAccessibleName(/already on your watchlist: AAPL/i),
    );
  });

  it('does not navigate when clicked', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ created: true }))));
    renderStar('bist', 'THYAO');

    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    const prevented = !screen.getByRole('button').dispatchEvent(event);

    expect(prevented).toBe(true);
  });
});
