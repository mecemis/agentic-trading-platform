/**
 * F7 — ready-made mixes.
 *
 * The assertions guard the one thing this page must never do: present the
 * selected funds' trailing return as what the allocation earns. Persistence was
 * measured over five years and there is none, so the category median has to
 * travel beside it and the gap has to be named.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundModelsPage } from './FundModelsPage';
import { writeAnalysisCache } from '@/components/narrative/analysis/analysisCache';
import type { AllocationProposalResponse, ModelPortfolio } from '@/types/funds';

const GROWTH: ModelPortfolio = {
  goal: 'uzun_vadeli_buyume',
  hedeflenen_agirlik: { 'Hisse Senedi Şemsiye Fonu': 40, 'Para Piyasası Şemsiye Fonu': 60 },
  gerceklesen_agirlik: { 'Hisse Senedi Şemsiye Fonu': 40, 'Para Piyasası Şemsiye Fonu': 60 },
  picks: [
    {
      fon_kodu: 'THF',
      fon_unvan: 'TERA PORTFÖY HİSSE SENEDİ FONU',
      kategori: 'Hisse Senedi Şemsiye Fonu',
      kurucu_unvan: 'TERA PORTFÖY',
      agirlik_pct: 40,
      risk_degeri: 6,
      vol_1y_pct: 23.4,
      max_dd_1y_pct: -11.6,
      reel_getiri_1y: 71.6,
      mevduat_farki_1y: 63.4,
      tutarlilik: '13/17',
      secim_gerekcesi: 'size_only',
    },
    {
      fon_kodu: 'TP2',
      fon_unvan: 'TERA PORTFÖY PARA PİYASASI FONU',
      kategori: 'Para Piyasası Şemsiye Fonu',
      kurucu_unvan: 'TERA PORTFÖY',
      agirlik_pct: 60,
      risk_degeri: 2,
      vol_1y_pct: 1.8,
      max_dd_1y_pct: 0,
      reel_getiri_1y: 15.4,
      mevduat_farki_1y: 7.2,
      tutarlilik: '19/19',
      secim_gerekcesi: 'consistency_and_size',
    },
  ],
  profil: {
    volatilite_ust_sinir: 16.0,
    en_derin_dusus_ust_sinir: -11.6,
    reel_getiri_1y: 49.0,
    mevduat_farki_1y: 40.8,
    medyan_reel_getiri_1y: 9.5,
    medyan_mevduat_farki_1y: 1.2,
    kapsanan_agirlik: 100,
  },
};

const READ: AllocationProposalResponse = {
  analysis: {
    goal: 'enflasyondan_koru',
    horizon: 'orta',
    allocation: [
      {
        kategori: 'Para Piyasası Şemsiye Fonu',
        agirlik_pct: 60,
        exposure: 'short_rates',
        rationale: 'The deposit bar is high.',
      },
    ],
    market_read: 'Deposit rates are falling.',
    what_would_change_it: [],
    risks: [],
    caveats: [],
    disclaimer: 'research only',
  },
  backend: 'codex',
  model: 'gpt-5.6-luna',
  snapshot_generated_at: '2026-09-01',
};

/** A goal whose equity sleeve could not be filled. */
const SHORT: ModelPortfolio = {
  ...GROWTH,
  gerceklesen_agirlik: { 'Hisse Senedi Şemsiye Fonu': 0, 'Para Piyasası Şemsiye Fonu': 60 },
};

function stub(payload: ModelPortfolio, onPost?: () => void) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/backends')) {
        return new Response(
          JSON.stringify({ backends: ['ollama', 'codex'], default: 'ollama', available: true }),
          { status: 200 },
        );
      }
      if (init?.method === 'POST') {
        onPost?.();
        return new Response(JSON.stringify({ id: 1 }), { status: 201 });
      }
      if (url.includes('/radar')) {
        return new Response(
          JSON.stringify({ count: 2, measured: 2, funds: [{ fon_kodu: 'THF', fiyat: 10 }, { fon_kodu: 'TP2', fiyat: 2 }] }),
          { status: 200 },
        );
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
        <FundModelsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('FundModelsPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear(); // the proposal cache outlives a test otherwise
  });

  it('states that past return does not choose the funds', async () => {
    stub(GROWTH);
    renderPage();
    expect(await screen.findByText(/Past return does not choose these funds/i)).toBeInTheDocument();
  });

  it('shows the category median beside the mix return, and names the gap', async () => {
    // +49.0 alone would read as what this mix earns. Beside +9.5 it reads as
    // what picking those particular funds did.
    stub(GROWTH);
    renderPage();
    expect(await screen.findByText('+49.0%')).toBeInTheDocument();
    expect(screen.getByText('+9.5%')).toBeInTheDocument();
    expect(screen.getByText('+39.5%')).toBeInTheDocument();
    expect(screen.getByText('Selection effect')).toBeInTheDocument();
  });

  it('says per row why each fund is in the mix', async () => {
    stub(GROWTH);
    renderPage();
    expect(await screen.findByText('size and liquidity only')).toBeInTheDocument();
    expect(screen.getByText('consistency + size')).toBeInTheDocument();
  });

  it('says the mix is short rather than pretending it is whole', async () => {
    stub(SHORT);
    renderPage();
    expect(await screen.findByText(/This mix is short/i)).toBeInTheDocument();
  });

  it('does not warn about being short when every sleeve was filled', async () => {
    stub(GROWTH);
    renderPage();
    await screen.findByText('THF');
    expect(screen.queryByText(/This mix is short/i)).toBeNull();
  });

  it('copies the mix into the book as one record per fund', async () => {
    let posts = 0;
    stub(GROWTH, () => {
      posts += 1;
    });
    renderPage();
    await screen.findByText('THF');
    fireEvent.click(screen.getByRole('button', { name: 'Copy to portfolio' }));
    await waitFor(() => expect(posts).toBe(2));

    const body = JSON.parse(
      ((globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
        (c) => (c[1] as RequestInit | undefined)?.method === 'POST',
      )?.[1] as RequestInit).body as string,
    );
    // 100000 x 40% at a price of 10 = 4000 units.
    expect(body.fon_kodu).toBe('THF');
    expect(body.adet).toBeCloseTo(4000);
    expect(body.birim_maliyet).toBe(10);
  });

  it('warns that TEFAS fills at the next session before copying', async () => {
    stub(GROWTH);
    renderPage();
    expect(await screen.findByText(/fills at the NEXT session's price/i)).toBeInTheDocument();
  });

  it('offers a model picker, so the operator knows which one wrote the weights', async () => {
    // Before this the page silently used whatever the runtime default was, and
    // the proposal named no model anywhere.
    stub(GROWTH);
    renderPage();
    const picker = await screen.findByTestId('ai-source-select');
    expect(picker).toBeInTheDocument();
    expect(within(picker).getByText(/codex/i)).toBeInTheDocument();
  });

  it('restores a proposal from the cache instead of losing it on remount', async () => {
    // The reported bug: the proposal lived in component state, so changing tab
    // or page threw away an LLM call the operator had waited on.
    writeAnalysisCache(
      ['narrative-analysis', 'fund-allocation', 'enflasyondan_koru', null],
      { mix: GROWTH, read: READ },
    );
    stub(GROWTH);
    renderPage();
    // The AI market read is on screen without anyone pressing the button.
    expect(await screen.findByText('Deposit rates are falling.')).toBeInTheDocument();
    // And it names the model and says it is being kept.
    expect(screen.getByText(/kept until you run it again/i)).toBeInTheDocument();
  });

  it('does not re-run the LLM to show a cached proposal', async () => {
    writeAnalysisCache(
      ['narrative-analysis', 'fund-allocation', 'enflasyondan_koru', null],
      { mix: GROWTH, read: READ },
    );
    stub(GROWTH);
    renderPage();
    await screen.findByText('Deposit rates are falling.');
    const called = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) =>
      String(c[0]).includes('/allocation/analyze'),
    );
    expect(called).toBe(false);
  });

  it('keeps the proposal when the operator switches back to the default mix', async () => {
    // "Back to default" is a view toggle, not a discard: the result cost an LLM
    // call and the operator did not ask to throw it away.
    writeAnalysisCache(
      ['narrative-analysis', 'fund-allocation', 'enflasyondan_koru', null],
      { mix: GROWTH, read: READ },
    );
    stub(GROWTH);
    renderPage();
    await screen.findByText('Deposit rates are falling.');
    fireEvent.click(screen.getByRole('button', { name: 'Back to the default mix' }));
    expect(screen.queryByText('Deposit rates are falling.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Back to the AI mix' }));
    expect(screen.getByText('Deposit rates are falling.')).toBeInTheDocument();
  });
});
