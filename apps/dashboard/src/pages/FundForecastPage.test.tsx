/**
 * F9 — fund-level forward calls.
 *
 * The assertions guard what makes this page honest rather than merely
 * confident: the track record is rendered before the new forecast, an empty
 * scoreboard reads as "nothing has come due" instead of a zero hit rate, and an
 * open call is never displayed as a wrong one.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundForecastPage } from './FundForecastPage';
import { writeAnalysisCache } from '@/components/narrative/analysis/analysisCache';
import type { ForecastLogResponse, FundForecastResponse } from '@/types/funds';

const HORIZON_DAYS = { kisa: 92, orta: 366, uzun: 913 } as const;

const SETTLED: ForecastLogResponse = {
  count: 2,
  horizon_days: HORIZON_DAYS,
  scoreboard: [
    { kaynak: 'radar', ufuk: 'kisa', toplam: 4, puanlanan: 2, isabet: 1, ort_getiri: 18.2, ort_nakit: 9.1 },
    // The single-fund reads carry their own record, side by side.
    { kaynak: 'fon', ufuk: 'kisa', toplam: 2, puanlanan: 2, isabet: 2, ort_getiri: 22.0, ort_nakit: 9.1 },
  ],
  forecasts: [
    {
      id: 2,
      fon_kodu: 'AAK',
      yapildi: '2026-05-01T09:00:00+00:00',
      ufuk: 'kisa',
      kaynak: 'radar',
      yon: 'nakdi_yener',
      guven: 'strong',
      dayanak: 'flows',
      gerekce: 'Taking money in while its category loses it.',
      baz_fiyat: 4.25,
      baz_tarih: '2026-05-01',
      backend: 'claude',
      model: 'opus',
      puanlandi: '2026-08-02T09:00:00+00:00',
      gerceklesen_getiri_pct: 4.0,
      nakit_getiri_pct: 9.1,
      isabet: false,
    },
    {
      id: 3,
      fon_kodu: 'TP2',
      yapildi: '2026-08-28T09:00:00+00:00',
      ufuk: 'orta',
      kaynak: 'fon',
      yon: 'nakde_esit',
      guven: 'weak',
      dayanak: null,
      gerekce: null,
      baz_fiyat: 2.1,
      baz_tarih: '2026-08-28',
      backend: 'claude',
      model: 'opus',
      puanlandi: null,
      gerceklesen_getiri_pct: null,
      nakit_getiri_pct: null,
      isabet: null,
    },
  ],
};

const EMPTY: ForecastLogResponse = {
  count: 1,
  horizon_days: HORIZON_DAYS,
  scoreboard: [
    { kaynak: 'radar', ufuk: 'kisa', toplam: 3, puanlanan: 0, isabet: 0, ort_getiri: null, ort_nakit: null },
  ],
  forecasts: [],
};

function stub(payload: ForecastLogResponse) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/backends')) {
        return new Response(JSON.stringify({ backends: ['claude'], default: 'claude', available: true }), {
          status: 200,
        });
      }
      return new Response(JSON.stringify(payload), { status: 200 });
    }),
  );
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FundForecastPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('FundForecastPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear(); // a cached forecast outlives a test otherwise
  });

  it('says on what narrow basis a fund-level call is offered at all', async () => {
    stub(EMPTY);
    renderPage();
    expect(await screen.findByText(/no persistence in fund returns/i)).toBeInTheDocument();
  });

  it('reads an unsettled scoreboard as "nothing has come due", not as a zero hit rate', async () => {
    // Three open calls and none scored. "0%" here would report the method as
    // having failed when it has not yet been tested at all.
    stub(EMPTY);
    renderPage();
    expect(await screen.findByText(/Nothing has come due yet/i)).toBeInTheDocument();
    expect(screen.queryByText('0%')).toBeNull();
  });

  it('shows the hit rate over settled calls only', async () => {
    // One right out of two settled — the two still open do not dilute it.
    stub(SETTLED);
    renderPage();
    expect(await screen.findByText('50%')).toBeInTheDocument();
  });

  it('keeps the two sources apart instead of merging their hit rates', async () => {
    // The board is 1/2 and the fund reads are 2/2. One number over both would
    // report 75% and hide that one method is carrying the other.
    stub(SETTLED);
    renderPage();
    expect(await screen.findByText('50%')).toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
    expect(screen.getAllByText('board forecast').length).toBeGreaterThan(0);
    expect(screen.getAllByText('fund read').length).toBeGreaterThan(0);
  });

  it('marks an unelapsed call open rather than wrong', async () => {
    stub(SETTLED);
    renderPage();
    expect(await screen.findByText('Open')).toBeInTheDocument();
    expect(screen.getByText('Wrong')).toBeInTheDocument();
  });

  it('puts the track record above the new forecast', async () => {
    // A reader should meet what these calls have been worth before meeting the
    // next one.
    stub(SETTLED);
    renderPage();
    const record = await screen.findByText('Track record');
    const forecast = screen.getByText('New forecast');
    expect(record.compareDocumentPosition(forecast) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('restores a forecast from the cache instead of losing it on remount', async () => {
    // A forecast is an LLM call that also wrote rows into the scored log;
    // navigating away must not discard the copy the operator was reading.
    const CACHED: FundForecastResponse = {
      analysis: {
        market_read: 'Deposit rates stay high.',
        candidates: [],
        avoid: [],
        where_this_could_be_wrong: '',
        caveats: [],
        disclaimer: 'research only',
      },
      backend: 'codex',
      model: 'gpt-5.6-luna',
      prompt_version: 'v1-forecast',
      snapshot_generated_at: '2026-09-01',
      logged: 18,
      candidates_offered: 25,
    };
    writeAnalysisCache(['narrative-analysis', 'fund-forecast', null], CACHED);
    stub(SETTLED);
    renderPage();
    expect(await screen.findByText('Deposit rates stay high.')).toBeInTheDocument();
    // And no LLM call was made to show it.
    const called = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) =>
      String(c[0]).includes('/forecast/analyze'),
    );
    expect(called).toBe(false);
  });

  it('offers a model picker', async () => {
    stub(SETTLED);
    renderPage();
    expect(await screen.findByTestId('ai-source-select')).toBeInTheDocument();
  });

  it('shows what the deposit account did beside what the fund did', async () => {
    // +4.0% is a gain and a defeat at once: cash paid +9.1% over the same days.
    stub(SETTLED);
    renderPage();
    expect(await screen.findByText('+4.0%')).toBeInTheDocument();
    // Twice: once as the horizon's average, once on the call itself.
    expect(screen.getAllByText('+9.1%').length).toBeGreaterThan(0);
  });
});
