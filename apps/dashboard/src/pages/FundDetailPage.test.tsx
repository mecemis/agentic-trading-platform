/**
 * F3 — the fund detail page.
 *
 * The assertions guard the same commitments as the radar: an absence is stated
 * rather than drawn as a blank, and nothing on the page presents a past return
 * as a forecast. The uncovered-fund case matters most — roughly a thousand of
 * the two thousand funds in the daily feed have no measurements at all, and
 * without a sentence saying why, the page reads as broken.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundDetailPage } from './FundDetailPage';

const FUND = {
  fon_kodu: 'GRO',
  fon_unvan: 'GARANTİ PORTFÖY OTUZUNCU SERBEST FON',
  kategori: 'Serbest Şemsiye Fonu',
  kurucu_unvan: 'GARANTİ PORTFÖY',
  kurucu_kodu: 'GPY',
  risk_degeri: 3,
  tefas_durum: true,
  first_seen_on: '2021-09-01',
  last_seen_on: '2026-08-31',
  getiri_as_of: '2026-08-31',
  son_seans: '2026-08-31',
  fiyat: 54.520352,
  gunluk_getiri_pct: 0.13,
  onceki_seans: '2026-08-28',
  pay_adedi: 3_496_843_388,
  portfoy_buyukluk: 190_649_131_923,
  yatirimci_sayisi: 27_312,
  getiri_1a: 1.9,
  getiri_3a: 6.3,
  getiri_6a: 11.7,
  getiri_1y: 21.7,
  getiri_ytd: 14.8,
  getiri_3y: 103.2,
  getiri_5y: null,
  reel_getiri_1y: -10.0,
  mevduat_farki_1y: -18.3,
  bist100_farki_1y: -8.1,
  reel_getiri_1a: 0.1,
  trend: 'yukari' as const,
  trend_nakit: 'asagi' as const,
  ma50: 53,
  ma200: 50,
  ma50_uzaklik_pct: 2,
  ma200_uzaklik_pct: 8,
  vol_1y_pct: 1.3,
  max_dd_1y_pct: -0.1,
  max_dd_3y_pct: -0.4,
  sharpe_1y: -14.1,
  sortino_1y: -10.53,
  calmar_1y: 1,
  net_akis_1h: 1,
  net_akis_1a: -1_800_000_000,
  net_akis_3a: 2,
  net_akis_1a_pct: -1,
  yatirimci_degisim_1a: 94,
  akis_bolunme_var: false,
  kategori_sira_1y: 234,
  kategori_fon_sayisi: 328,
  kategori_yenilen_ay: 4,
  kategori_ay_sayisi: 24,
  seans_sayisi: 756,
  ilk_seans: '2023-09-01',
};

const DETAIL = {
  fund: FUND,
  window: '1y' as const,
  since: '2025-08-30',
  series: [
    { tarih: '2025-09-01', fiyat: 44.8, endeks: 100, akran_endeks: 100, nakit_endeks: 100, pay_adedi: 1, portfoy_buyukluk: 1, yatirimci_sayisi: 1 },
    { tarih: '2026-08-31', fiyat: 54.5, endeks: 121.7, akran_endeks: 128.8, nakit_endeks: 139.6, pay_adedi: 1, portfoy_buyukluk: 1, yatirimci_sayisi: 1 },
  ],
  peer_members: 337,
  cash_rate_pct: 40.01,
  monthly_flows: [{ ay: '2026-08-01', net_akis: -1_800_000_000, yatirimci_degisim: 94, bolunme_var: false }],
  splits: [],
  benchmarks: [
    { benchmark_kod: 'TUFE', periyod: 12, getiri: 31.76, as_of: '2026-08-31' },
    { benchmark_kod: 'MEVDUAT FAIZI', periyod: 12, getiri: 40.01, as_of: '2026-08-31' },
    { benchmark_kod: 'TUFE', periyod: 60, getiri: 655.63, as_of: '2026-08-31' },
  ],
  disclosures: [
    {
      kaynak: 'spk',
      dis_id: '2026/25#7',
      baslik: 'Devredilen Fonlar',
      ozet: 'Devredilen Fonlar Aşağıda ünvanlarına yer verilen fonların kurucu değişikliği',
      yayin_tarihi: '2026-04-16T00:00:00Z',
      url: 'https://spk.gov.tr/data/x/2026-25.pdf',
      referans: '2026/25 · D2',
      eslesme: 'fon' as const,
    },
    {
      kaynak: 'news',
      dis_id: 'https://example.test/a',
      baslik: 'SPK düzenlemesinin fonlarda yoğunlaşmayı önlemesi bekleniyor',
      ozet: null,
      yayin_tarihi: '2026-08-31T00:00:00Z',
      url: 'https://example.test/a',
      referans: 'aa_ekonomi',
      eslesme: 'sektor' as const,
    },
  ],
};

/** A fund present only in the daily price feed: no category, no measurements. */
const UNCOVERED = {
  ...DETAIL,
  fund: {
    ...FUND,
    fon_kodu: 'TKM',
    tefas_durum: null,
    kategori: null,
    getiri_1a: null,
    getiri_1y: null,
    getiri_3y: null,
    getiri_ytd: null,
    trend: null,
    trend_nakit: null,
    sharpe_1y: null,
    kategori_sira_1y: null,
    kategori_fon_sayisi: null,
  },
  peer_members: 0,
  splits: [{ tarih: '2022-11-28', carpan: 9108.6, fiyat_orani: 0.0001, aum_orani: 0.912 }],
  disclosures: [],
};

function stub(payload: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(payload), { status: 200 })),
  );
}

/** GRO's payload for /funds/GRO, a younger fund for /funds/TP2, and the radar
 *  for the picker — routed by URL so the comparison path is exercised. */
function stubCompare() {
  const younger = {
    ...DETAIL,
    fund: { ...FUND, fon_kodu: 'TP2', fon_unvan: 'TERA PORTFÖY PARA PİYASASI', getiri_1y: 60.3 },
    // Starts a month after GRO's window opens.
    series: DETAIL.series.slice(1).map((p) => ({ ...p })),
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/radar')) {
        return new Response(
          JSON.stringify({ count: 2, measured: 2, funds: [FUND, younger.fund] }),
          { status: 200 },
        );
      }
      if (url.includes('/funds/TP2')) {
        return new Response(JSON.stringify(younger), { status: 200 });
      }
      return new Response(JSON.stringify(DETAIL), { status: 200 });
    }),
  );
}

function renderPage(vs: readonly string[] = [], code = 'GRO') {
  const query = vs.length ? `?vs=${vs.join(',')}` : '';
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/funds/${code}${query}`]}>
        <Routes>
          <Route path="/funds/:fonKodu" element={<FundDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('FundDetailPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('names the fund and its manager', async () => {
    stub(DETAIL);
    renderPage();
    expect(await screen.findByText('GARANTİ PORTFÖY OTUZUNCU SERBEST FON')).toBeInTheDocument();
    // Category and manager share one subtitle line under the name.
    expect(screen.getByText('Serbest Şemsiye Fonu · GARANTİ PORTFÖY · Risk 3/7')).toBeInTheDocument();
  });

  it('shows each period beside what it was measured against', async () => {
    stub(DETAIL);
    renderPage();
    // +21.7% over the year, but 18.3 points behind a deposit account.
    expect(await screen.findByText('+21.7%')).toBeInTheDocument();
    expect(screen.getByText('-10.1%')).toBeInTheDocument();
    expect(screen.getByText('-18.3%')).toBeInTheDocument();
  });

  it('leaves a comparison blank where the yardstick is not published', async () => {
    // The deposit rate has no 60-month row, and year-to-date is not a trailing
    // window at all, so neither can be compared.
    stub(DETAIL);
    renderPage();
    const rows = await screen.findAllByRole('row');
    const ytd = rows.find((r) => r.textContent?.includes('Year to date'));
    expect(ytd).toBeDefined();
    expect(ytd?.textContent).toContain('+14.8%');
    expect(ytd?.textContent?.match(/–/g)?.length).toBe(5);
  });

  it('explains why an uncovered fund has no measurements', async () => {
    stub(UNCOVERED);
    renderPage([], 'TKM');
    expect(await screen.findByText(/not in the TEFAS-traded set/i)).toBeInTheDocument();
  });

  it('does not show that explanation for a covered fund', async () => {
    stub(DETAIL);
    renderPage();
    await screen.findByText('GARANTİ PORTFÖY OTUZUNCU SERBEST FON');
    expect(screen.queryByText(/not in the TEFAS-traded set/i)).toBeNull();
  });

  it('lists a unit split as the reason a flow is unreadable', async () => {
    stub(UNCOVERED);
    renderPage([], 'TKM');
    expect(await screen.findByText(/9108.6× units/)).toBeInTheDocument();
  });

  it('switches the window through the URL so a view can be shared', async () => {
    stub(DETAIL);
    renderPage();
    await screen.findByText('GARANTİ PORTFÖY OTUZUNCU SERBEST FON');
    fireEvent.click(screen.getByRole('button', { name: '3 years' }));
    const calls = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls;
    expect(String(calls[calls.length - 1][0])).toContain('window=3y');
  });

  it('reports the consistency denominator, not a bare count', async () => {
    stub(DETAIL);
    renderPage();
    expect(await screen.findByText('4/24')).toBeInTheDocument();
  });

  it('separates an announcement about the fund from one about its industry', async () => {
    // Three tiers that read very differently: SPK approved something about THIS
    // fund, versus the fund industry being in the news. Blending them would let
    // the second be read as the first.
    stub(DETAIL);
    renderPage();
    expect(await screen.findByText('this fund')).toBeInTheDocument();
    expect(screen.getByText('fund industry')).toBeInTheDocument();
    expect(screen.getByText('Devredilen Fonlar')).toBeInTheDocument();
  });

  it('links an SPK item back to the bulletin it came from', async () => {
    stub(DETAIL);
    renderPage();
    const link = await screen.findByRole('link', { name: 'Devredilen Fonlar' });
    expect(link).toHaveAttribute('href', 'https://spk.gov.tr/data/x/2026-25.pdf');
    expect(screen.getByText(/2026\/25 · D2/)).toBeInTheDocument();
  });

  it('says so when nothing has been announced', async () => {
    stub(UNCOVERED);
    renderPage([], 'TKM');
    expect(await screen.findByText(/Nothing announced about this fund/i)).toBeInTheDocument();
  });
});

describe('comparing against other funds', () => {
  it("shows the fund's own move for the day", async () => {
    // Every other measure on this page trails a month or more; this is the one
    // that answers "what just happened".
    stub(DETAIL);
    renderPage();
    expect(await screen.findByText('+0.13%')).toBeInTheDocument();
  });

  it('rebases both funds to the same day rather than trusting each payload', async () => {
    // TP2 launched inside the window, so its own payload indexes it to 100 on a
    // later date. Drawn as-is beside a full-window line it would compare two
    // different periods while looking like one comparison.
    stubCompare();
    renderPage(['TP2']);
    // The page says the window was cut back to the shared start.
    expect(await screen.findByText(/comparison starts at/i)).toBeInTheDocument();
  });

  it('lists the compared funds side by side with what cash did', async () => {
    stubCompare();
    renderPage(['TP2']);
    const heading = await screen.findByText('Period returns, side by side');
    expect(heading).toBeInTheDocument();
    // The deposit row travels with them: the largest fund return in this market
    // is routinely below what cash paid.
    expect(screen.getAllByText(/deposit/i).length).toBeGreaterThan(0);
  });
});
