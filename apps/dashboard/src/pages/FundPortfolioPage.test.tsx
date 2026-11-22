/**
 * F6 — the hand-entered fund book.
 *
 * The assertions guard what this page refuses to imply. A nominal gain is not
 * the answer in a market where deposits paid 40%, a holding whose fund has
 * split has a quantity that is no longer what the operator owns, and a total
 * that silently drops a position would be wrong while looking complete.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundPortfolioPage } from './FundPortfolioPage';
import type { FundHolding, FundPortfolio } from '@/types/funds';

const HOLDING: FundHolding = {
  holding_id: 1,
  fon_kodu: 'GRO',
  fon_unvan: 'GARANTİ PORTFÖY OTUZUNCU SERBEST FON',
  kategori: 'Serbest Şemsiye Fonu',
  adet: 1000,
  birim_maliyet: 45.8,
  alim_tarihi: '2025-09-01',
  not_metni: null,
  son_fiyat: 54.52,
  son_seans: '2026-08-31',
  maliyet: 45_800,
  deger: 54_520,
  kar_zarar: 8_720,
  getiri_pct: 19.04,
  nakit_deger: 64_065,
  nakit_farki: -9_545,
  gun_sayisi: 364,
  bolunme_var: false,
  agirlik_pct: 83,
};

/** Bought before a split, so the recorded unit count is stale. */
const SPLIT_HOLDING: FundHolding = {
  ...HOLDING,
  holding_id: 3,
  fon_kodu: 'TKM',
  fon_unvan: 'TEB PORTFÖY PARA PİYASASI (TL) FONU',
  adet: 100_000,
  birim_maliyet: 0.05,
  alim_tarihi: '2022-06-01',
  maliyet: 5_000,
  deger: null,
  kar_zarar: null,
  getiri_pct: null,
  nakit_deger: null,
  nakit_farki: null,
  gun_sayisi: 1552,
  bolunme_var: true,
  agirlik_pct: null,
};

const PORTFOLIO: FundPortfolio = {
  count: 2,
  deposit_rate_pct: 40.01,
  summary: {
    toplam_maliyet: 50_800,
    degerlenen_maliyet: 45_800,
    toplam_deger: 54_520,
    toplam_kar_zarar: 8_720,
    toplam_getiri_pct: 19.04,
    nakit_deger: 64_065,
    nakit_farki: -9_545,
    pozisyon: 2,
    degerlenemeyen: 1,
  },
  holdings: [HOLDING, SPLIT_HOLDING],
};

const EMPTY: FundPortfolio = {
  count: 0,
  deposit_rate_pct: 40.01,
  summary: {
    toplam_maliyet: 0,
    degerlenen_maliyet: 0,
    toplam_deger: null,
    toplam_kar_zarar: null,
    toplam_getiri_pct: null,
    nakit_deger: null,
    nakit_farki: null,
    pozisyon: 0,
    degerlenemeyen: 0,
  },
  holdings: [],
};

function stub(payload: FundPortfolio, post?: () => Response) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'POST' && post) return post();
      if (init?.method === 'DELETE') return new Response('{}', { status: 200 });
      return new Response(JSON.stringify(payload), { status: 200 });
    }),
  );
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FundPortfolioPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('FundPortfolioPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('says plainly that nothing acts on these records', async () => {
    stub(EMPTY);
    renderPage();
    expect(await screen.findByText(/not positions the platform manages/i)).toBeInTheDocument();
  });

  it('shows the cash comparison beside the nominal gain', async () => {
    // Up 19% and still 9,545 lira behind a deposit account — the whole point.
    stub(PORTFOLIO);
    renderPage();
    expect((await screen.findAllByText('+19.0%')).length).toBeGreaterThan(0);
    // The cash gap is negative and shown as its own figure, not folded into
    // the return: the position is up and behind at the same time.
    expect(screen.getAllByText('-10 bin').length).toBeGreaterThan(0);
  });

  it('withholds the valuation of a holding whose fund has split', async () => {
    stub(PORTFOLIO);
    renderPage();
    const row = (await screen.findByText('TKM')).closest('tr');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText(/unit split/i)).toBeInTheDocument();
    // And no invented return in its place.
    expect(within(row as HTMLElement).queryByText(/%$/)).toBeNull();
  });

  it('says the totals are partial and against which cost', async () => {
    stub(PORTFOLIO);
    renderPage();
    expect(
      await screen.findByText(/could not be valued and are excluded from the totals/i),
    ).toBeInTheDocument();
  });

  it('records a position and refreshes the book', async () => {
    const post = vi.fn(() => new Response(JSON.stringify({ id: 9 }), { status: 201 }));
    stub(PORTFOLIO, post);
    renderPage();
    await screen.findByText('GRO');

    fireEvent.change(screen.getByPlaceholderText('AAV'), { target: { value: 'aav' } });
    fireEvent.change(screen.getByLabelText('Units'), { target: { value: '12.5' } });
    fireEvent.change(screen.getByLabelText('Unit cost'), { target: { value: '63.92' } });
    fireEvent.change(screen.getByLabelText('Purchase date'), { target: { value: '2026-03-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record position' }));

    await waitFor(() => expect(post).toHaveBeenCalled());
    const body = JSON.parse(
      ((globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
        (c) => (c[1] as RequestInit | undefined)?.method === 'POST',
      )?.[1] as RequestInit).body as string,
    );
    // Upper-cased on the way out, so "aav" and "AAV" are one fund.
    expect(body.fon_kodu).toBe('AAV');
    expect(body.alim_tarihi).toBe('2026-03-01');
  });

  it('surfaces an unknown fund rather than swallowing it', async () => {
    const post = vi.fn(
      () => new Response(JSON.stringify({ detail: "unknown fund 'ZZZZ'" }), { status: 422 }),
    );
    stub(PORTFOLIO, post);
    renderPage();
    await screen.findByText('GRO');

    fireEvent.change(screen.getByPlaceholderText('AAV'), { target: { value: 'ZZZZ' } });
    fireEvent.change(screen.getByLabelText('Units'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Unit cost'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Purchase date'), { target: { value: '2026-03-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record position' }));

    expect(await screen.findByText(/unknown fund/i)).toBeInTheDocument();
  });

  it('offers something to do when the book is empty', async () => {
    stub(EMPTY);
    renderPage();
    expect(await screen.findByText('No positions recorded')).toBeInTheDocument();
  });
});
