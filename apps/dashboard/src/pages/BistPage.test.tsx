/**
 * B1 — the Borsa Istanbul scan.
 *
 * The assertions guard the two things this page must not let a reader assume:
 * that the prices are adjusted (they are raw, and a dividend leaves a step down
 * that was never a loss), and that the day view is a ranking (one session is
 * the noisiest possible version of past return).
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { BistPage } from './BistPage';
import type { BistShare } from '@/types/bist';

const BASE: BistShare = {
  ticker: 'THYAO',
  unvan: 'TURK HAVA YOLLARI A.O.',
  sehir: 'ISTANBUL',
  piyasa_degeri: 1_018_517_000_000,
  fiili_dolasim: 694_761_613,
  olculdu: '2026-09-03T10:19:33+03:00',
  son_seans: '2026-09-02',
  onceki_seans: '2026-09-01',
  kapanis: 295.5,
  acilis: 292.5,
  yuksek: null,
  dusuk: null,
  hacim: 2_097_227_136,
  islem_adedi: 7_100_000,
  gunluk_getiri_pct: 1.37,
};

const SHARES: readonly BistShare[] = [
  BASE,
  { ...BASE, ticker: 'KCHOL', unvan: 'KOC HOLDING A.S.', sehir: 'ISTANBUL', piyasa_degeri: 793_000_000_000, kapanis: 213, gunluk_getiri_pct: -0.79 },
  { ...BASE, ticker: 'ACSEL', unvan: 'ACISELSAN A.S.', sehir: 'DENIZLI', piyasa_degeri: 675_298_452, kapanis: 114.8, gunluk_getiri_pct: 0.44 },
];

function stub(shares: readonly BistShare[] = SHARES) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/bist/coverage')) {
        return new Response(
          JSON.stringify({
            sirketler: 804,
            islem_goren: 629,
            satirlar: 666031,
            seanslar: 1251,
            ilk: '2021-09-06',
            son: '2026-09-02',
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ count: shares.length, shares }), { status: 200 });
    }),
  );
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <BistPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('BistPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('says the prices are adjusted before showing any of them', async () => {
    // Measured, not assumed: 1144 of TUPRS's 1251 closes sit off the tick grid
    // although it never split, and the share of on-grid closes falls from 81%
    // in 2026 to 22% in 2021 — the signature of back-adjustment. A reader
    // reconciling against a broker statement needs to know.
    stub();
    renderPage();
    expect(await screen.findByText(/ADJUSTED for splits and dividends/i)).toBeInTheDocument();
  });

  it('lists the traded shares with their daily move', async () => {
    // Scoped to the table: every ticker also appears in the movers list above
    // it, which is the point of that list.
    stub();
    renderPage();
    await screen.findAllByText('THYAO');
    const table = screen.getByRole('table');
    expect(within(table).getByText('THYAO')).toBeInTheDocument();
    expect(within(table).getByText('+1.37%')).toBeInTheDocument();
    expect(within(table).getByText('-0.79%')).toBeInTheDocument();
  });

  it('reports breadth alongside the median, not instead of it', async () => {
    // Two of three rose, and the median is +0.44%. Either number alone
    // describes a different day than the two together.
    stub();
    renderPage();
    expect(await screen.findByText('67%')).toBeInTheDocument();
    // The median also appears as ACSEL's own move in the table, so the fact
    // tile is read by its label rather than by the bare number.
    const median = screen.getByText('Median share').closest('.funds-fact');
    expect(median).toHaveTextContent('+0.44%');
  });

  it('says the day view is not a recommendation', async () => {
    stub();
    renderPage();
    expect(await screen.findByText(/what happened, not what to buy/i)).toBeInTheDocument();
  });

  it('searches company and city, not only the ticker', async () => {
    stub();
    renderPage();
    await screen.findAllByText('THYAO');
    fireEvent.change(screen.getByPlaceholderText(/Ticker, company or city/i), {
      target: { value: 'DENIZLI' },
    });
    const table = screen.getByRole('table');
    expect(within(table).getByText('ACSEL')).toBeInTheDocument();
    expect(within(table).queryByText('THYAO')).toBeNull();
  });

  it('sorts by a column and sinks nulls in both directions', async () => {
    // A share with no figure has not underperformed; it has not reported.
    stub([...SHARES, { ...BASE, ticker: 'NEWCO', unvan: 'NEW CO', piyasa_degeri: null, gunluk_getiri_pct: null }]);
    renderPage();
    await screen.findByText('NEWCO');
    fireEvent.click(screen.getByRole('button', { name: /Size/i }));
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows[rows.length - 1]).toHaveTextContent('NEWCO');
    fireEvent.click(screen.getByRole('button', { name: /Size/i }));
    const ascending = screen.getAllByRole('row').slice(1);
    expect(ascending[ascending.length - 1]).toHaveTextContent('NEWCO');
  });

  it('states how far the stored history reaches', async () => {
    stub();
    renderPage();
    expect(await screen.findByText(/1251 sessions/i)).toBeInTheDocument();
  });
});
