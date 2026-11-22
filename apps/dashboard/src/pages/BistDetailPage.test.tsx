/**
 * B1 — one share.
 *
 * The page has to be honest about two things a reader cannot see in the
 * numbers: the closes are back-adjusted (so they do not match a broker
 * statement from that date), and open/high/low/volume exist only for sessions
 * the ingest saw live.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { BistDetailPage } from './BistDetailPage';
import type { BistDetail } from '@/types/bist';

const DETAIL: BistDetail = {
  share: {
    ticker: 'ASELS',
    unvan: 'ASELSAN A.S.',
    sehir: 'ANKARA',
    uye_tipi: 'IGS',
    islem_goruyor: true,
    first_seen_on: '2026-09-03',
    last_seen_on: '2026-09-03',
  },
  window: '1y',
  since: '2025-09-03',
  series: [
    { tarih: '2025-09-02', kapanis: 173.98, acilis: null, yuksek: null, dusuk: null, hacim: null, piyasa_degeri: null },
    { tarih: '2026-09-01', kapanis: 350.0, acilis: null, yuksek: null, dusuk: null, hacim: null, piyasa_degeri: null },
    { tarih: '2026-09-02', kapanis: 380.75, acilis: 383.5, yuksek: 385.0, dusuk: 379.0, hacim: 81_748_010, piyasa_degeri: 306_744_183_000 },
  ],
};

function stub(payload: BistDetail | null = DETAIL) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      payload
        ? new Response(JSON.stringify(payload), { status: 200 })
        : new Response('not stored', { status: 404 }),
    ),
  );
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/bist/ASELS']}>
        <Routes>
          <Route path="/bist/:ticker" element={<BistDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('BistDetailPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('computes the window return from the stored endpoints', async () => {
    // 173.98 -> 380.75 is +118.8%.
    stub();
    renderPage();
    expect(await screen.findByText('+118.8%')).toBeInTheDocument();
  });

  it('says the closes are adjusted, under the chart that draws them', async () => {
    stub();
    renderPage();
    expect(await screen.findByText(/Adjusted closes/i)).toBeInTheDocument();
  });

  it('explains why older sessions carry no open or volume', async () => {
    // Not a bug and not missing data — the source publishes only the close for
    // a back-filled session, and a reader seeing a column of dashes deserves
    // to know which of the two it is.
    stub();
    renderPage();
    expect(await screen.findByText(/only recorded for sessions the ingest saw live/i)).toBeInTheDocument();
  });

  it('surfaces the reason when a share is not stored', async () => {
    stub(null);
    renderPage();
    expect(await screen.findByText(/could not be read/i)).toBeInTheDocument();
  });
});
