/**
 * F2 — the Fund Radar page.
 *
 * The assertions that matter are the ones guarding what this page refuses to
 * do. Persistence was measured before the page was written and there is none,
 * so a null must never render as a zero, a rank must never invent a position
 * for a fund with no figure, and no column may present a past return as a
 * forecast.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundsPage } from './FundsPage';
import type { FundRow } from '@/types/funds';

const BASE: FundRow = {
  fon_kodu: 'AAA',
  fon_unvan: 'A PORTFÖY FONU',
  kategori: 'Hisse Senedi Şemsiye Fonu',
  kurucu_unvan: 'A PORTFÖY',
  risk_degeri: 6,
  son_seans: '2026-08-31',
  onceki_seans: '2026-08-30',
  gunluk_getiri_pct: 0.12,
  fiyat: 10,
  portfoy_buyukluk: 1_000_000_000,
  yatirimci_sayisi: 1000,
  getiri_1a: 5,
  getiri_3a: null,
  getiri_6a: null,
  getiri_1y: 50,
  getiri_ytd: null,
  getiri_3y: null,
  getiri_5y: null,
  reel_getiri_1y: 18.24,
  mevduat_farki_1y: 9.99,
  bist100_farki_1y: 20.2,
  reel_getiri_1a: null,
  trend: 'yukari',
  trend_nakit: 'yukari',
  ma50_uzaklik_pct: 3,
  ma200_uzaklik_pct: 8,
  vol_1y_pct: 21.6,
  max_dd_1y_pct: -12.4,
  max_dd_3y_pct: -25.8,
  sharpe_1y: 0.46,
  sortino_1y: 0.6,
  calmar_1y: 1.1,
  net_akis_1h: 1,
  net_akis_1a: 2_000_000_000,
  net_akis_3a: 3,
  net_akis_1a_pct: 12,
  yatirimci_degisim_1a: 250,
  akis_bolunme_var: false,
  kategori_sira_1y: 3,
  kategori_fon_sayisi: 165,
  kategori_yenilen_ay: 14,
  kategori_ay_sayisi: 24,
  seans_sayisi: 700,
  ilk_seans: '2023-09-01',
};

/** A fund launched too recently to have any of the long measures. */
const YOUNG: FundRow = {
  ...BASE,
  fon_kodu: 'YNI',
  fon_unvan: 'YENİ FON',
  portfoy_buyukluk: 5_000_000,
  getiri_1y: null,
  reel_getiri_1y: null,
  mevduat_farki_1y: null,
  trend: null,
  trend_nakit: null,
  sharpe_1y: null,
  max_dd_1y_pct: null,
  net_akis_1a: null,
  kategori_sira_1y: null,
  kategori_fon_sayisi: null,
  kategori_yenilen_ay: null,
  kategori_ay_sayisi: null,
  risk_degeri: null,
};

/** Nominal chart up, cash-relative series down — the page's headline case. */
const LOSING: FundRow = {
  ...BASE,
  fon_kodu: 'GRO',
  fon_unvan: 'G PORTFÖY SERBEST',
  kategori: 'Serbest Şemsiye Fonu',
  getiri_1y: 21.7,
  reel_getiri_1y: -10.06,
  mevduat_farki_1y: -18.31,
  trend: 'yukari',
  trend_nakit: 'asagi',
  sharpe_1y: -14.1,
};

/** A split in the window makes flow unreadable, not zero. */
const SPLIT: FundRow = {
  ...BASE,
  fon_kodu: 'TKM',
  fon_unvan: 'T PORTFÖY',
  net_akis_1a: null,
  akis_bolunme_var: true,
};

const BENCHMARKS = {
  count: 3,
  benchmarks: [
    { benchmark_kod: 'TUFE', periyod: 12, getiri: 31.76, as_of: '2026-08-31' },
    { benchmark_kod: 'MEVDUAT FAIZI', periyod: 12, getiri: 40.01, as_of: '2026-08-31' },
    { benchmark_kod: 'BIST100', periyod: 12, getiri: 29.8, as_of: '2026-08-31' },
  ],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/funds']}>
        <FundsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function stubFetch(funds: readonly FundRow[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/funds/day')) {
        return new Response(
          JSON.stringify({
            seans: '2026-08-31',
            onceki_seans: '2026-08-30',
            gecen_gun: 1,
            fon_sayisi: 2,
            yukselen: 1,
            dusen: 1,
            yatay: 0,
            medyan_pct: 0.05,
            nakit_gun_pct: 0.09,
            kategoriler: [],
            yukselenler: [],
            dusenler: [],
          }),
          { status: 200 },
        );
      }
      if (url.includes('/benchmarks')) {
        return new Response(JSON.stringify(BENCHMARKS), { status: 200 });
      }
      const measured = funds.filter((f) => f.trend !== null).length;
      return new Response(JSON.stringify({ count: funds.length, measured, funds }), { status: 200 });
    }),
  );
}

describe('FundsPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('states that it is a record, not a forecast', async () => {
    stubFetch([BASE]);
    renderPage();
    expect(await screen.findByText(/not a forecast/i)).toBeInTheDocument();
  });

  it('shows what returns are measured against before showing any return', async () => {
    stubFetch([BASE]);
    renderPage();
    expect(await screen.findByText('31.76%')).toBeInTheDocument();
    expect(screen.getByText('40.01%')).toBeInTheDocument();
  });

  it('counts funds beating inflation only among those that can be compared', async () => {
    // BASE beats both; YOUNG has no one-year figure and must not be counted as
    // a fund that failed to beat inflation.
    stubFetch([BASE, YOUNG]);
    renderPage();
    expect(await screen.findByText('1 of 1 beat inflation')).toBeInTheDocument();
    expect(screen.getByText('1 of 1 beat a deposit account')).toBeInTheDocument();
  });

  it('renders a missing measure as absent, never as zero', async () => {
    stubFetch([YOUNG]);
    renderPage();
    const row = (await screen.findByText('YNI')).closest('tr');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).queryByText('0.00%')).toBeNull();
    expect(within(row as HTMLElement).queryByText('+0.00%')).toBeNull();
  });

  it('says a flow is blocked by a split rather than leaving it blank', async () => {
    stubFetch([SPLIT]);
    renderPage();
    expect(await screen.findByText('split')).toBeInTheDocument();
  });

  it('surfaces funds that are rising nominally while losing to cash', async () => {
    stubFetch([BASE, LOSING]);
    renderPage();
    expect(
      await screen.findByText('1 funds are rising on the chart while losing ground to cash'),
    ).toBeInTheDocument();
  });

  it('filters to the rising-but-losing funds through the lens', async () => {
    stubFetch([BASE, LOSING]);
    renderPage();
    await screen.findByText('AAA');
    fireEvent.click(screen.getByRole('button', { name: 'Rising but losing' }));
    expect(screen.queryByText('AAA')).toBeNull();
    expect(screen.getByText('GRO')).toBeInTheDocument();
  });

  it('keeps a fund with no one-year figure out of the beats-deposit lens', async () => {
    stubFetch([BASE, YOUNG]);
    renderPage();
    await screen.findByText('YNI');
    fireEvent.click(screen.getByRole('button', { name: 'Beats deposit' }));
    expect(screen.queryByText('YNI')).toBeNull();
    expect(screen.getByText('AAA')).toBeInTheDocument();
  });

  it('sinks rows with no value to the bottom in both sort directions', async () => {
    stubFetch([YOUNG, BASE]);
    renderPage();
    await screen.findByText('AAA');

    const codes = () =>
      screen.getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[0].textContent);

    fireEvent.click(screen.getByRole('button', { name: /1Y$/ }));
    expect(codes()).toEqual(['AAA', 'YNI']);
    // Ascending would put the smallest first — but a fund with no figure is not
    // the smallest, it is absent, so it stays last.
    fireEvent.click(screen.getByRole('button', { name: /1Y$/ }));
    expect(codes()).toEqual(['AAA', 'YNI']);
  });

  it('reports the consistency denominator alongside the count', async () => {
    stubFetch([BASE]);
    renderPage();
    expect(await screen.findByText('14/24')).toBeInTheDocument();
  });
});
