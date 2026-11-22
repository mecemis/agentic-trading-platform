import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { EquitySectorsPage } from './EquitySectorsPage';
import type { EquityCompany, EquitySector, SectorBoard, SectorCompanies } from '@/types/equitySectors';

vi.mock('@/api/equitySectors', () => ({
  equitySectorsApi: {
    board: vi.fn(),
    companies: vi.fn(),
    backends: vi.fn(),
    analyzeOutlook: vi.fn(),
    analyzeSector: vi.fn(),
  },
}));
vi.mock('@/api/narrativeAnalysis', () => ({
  narrativeAnalysisApi: { getBackends: vi.fn().mockResolvedValue({ backends: ['ollama'], default: 'ollama', available: true }) },
}));

import { equitySectorsApi } from '@/api/equitySectors';

function sector(overrides: Partial<EquitySector> = {}): EquitySector {
  return {
    key: 'technology',
    etf: 'XLK',
    label: 'Technology',
    is_theme: false,
    last_close: 190.32,
    returns: { '1m': 8.4, '3m': 8.1 },
    relative: { '1m': 4.4, '3m': 3.3, '6m': 22.8, '12m': 21.8 },
    breadth: 0.64,
    dispersion: 38.7,
    above_fast_ma: true,
    above_slow_ma: true,
    acceleration: 1.1,
    score: 0.7674,
    members: 469,
    components: [],
    ...overrides,
  };
}

function company(overrides: Partial<EquityCompany> = {}): EquityCompany {
  return {
    symbol: 'CRDO',
    name: 'Credo Technology Group',
    sector: 'technology',
    industry: 'Semiconductors',
    market_cap: 52_739_679_112,
    last_close: 282.82,
    returns: { '3m': 59.5 },
    relative_to_sector: { '1m': 31.1, '3m': 56.2, '6m': 96.2 },
    distance_to_52w_high_pct: 6.5,
    above_fast_ma: true,
    above_slow_ma: true,
    volume_surge: 1.22,
    adv_usd: 1_067_391_246,
    days_to_cover: null,
    short_interest_chg_pct: null,
    score: 0.9812,
    components: [],
    ...overrides,
  };
}

function board(overrides: Partial<SectorBoard> = {}): SectorBoard {
  return {
    generated_at: '2026-08-18T11:37:00+00:00',
    snapshot_at: '2026-08-18T11:37:00+00:00',
    benchmark: 'SPY',
    benchmark_returns: { '1m': 4.0, '3m': 4.8 },
    coverage: { symbols: 3710, bars: 1_223_813, newest_session: '2026-08-17' },
    count: 2,
    sectors: [sector(), sector({ key: 'semiconductors', etf: 'SMH', label: 'Semiconductors', is_theme: true, breadth: null, dispersion: null, members: 0, score: 0.7224 })],
    ...overrides,
  };
}

function companies(overrides: Partial<SectorCompanies> = {}): SectorCompanies {
  return {
    sector: sector(),
    generated_at: '2026-08-18T11:37:00+00:00',
    snapshot_at: '2026-08-18T11:37:00+00:00',
    count: 1,
    companies: [company()],
    ...overrides,
  };
}

function renderPage(route = '/narrative/equity-sectors') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <EquitySectorsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('EquitySectorsPage', () => {
  beforeEach(() => {
    vi.mocked(equitySectorsApi.board).mockReset();
    vi.mocked(equitySectorsApi.companies).mockReset();
  });

  test('states that the AI half is a judgement, not a measurement', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText(/Research only/i)).toBeInTheDocument());
  });

  test('renders sector standing as RELATIVE figures, in percentage points', async () => {
    // The whole page is about rotation: an absolute return here would invite the
    // reader to supply the market's move themselves and reach the opposite call.
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText('Technology')).toBeInTheDocument());
    const row = screen.getAllByRole('row')[1];
    expect(within(row).getByText('+4.4pp')).toBeInTheDocument();
    expect(within(row).getByText('+3.3pp')).toBeInTheDocument();
  });

  test('shows breadth with its member count so a narrow leader is visible', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText('Technology')).toBeInTheDocument());
    const row = screen.getAllByRole('row')[1];
    expect(within(row).getByText('64%')).toBeInTheDocument();
    expect(within(row).getByText('/ 469')).toBeInTheDocument();
  });

  test('a theme reports no breadth rather than a number about its manager', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText('Semiconductors')).toBeInTheDocument());
    const themeRow = screen.getAllByRole('row')[2];
    expect(within(themeRow).getByText('n/a')).toBeInTheDocument();
    expect(within(themeRow).getByText(/theme/i)).toBeInTheDocument();
  });

  test('opening a sector loads its companies, measured against that sector', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    vi.mocked(equitySectorsApi.companies).mockResolvedValue(companies());
    renderPage();
    await waitFor(() => expect(screen.getByText('Technology')).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole('row')[1]);
    await waitFor(() => expect(equitySectorsApi.companies).toHaveBeenCalledWith('technology'));
    await waitFor(() => expect(screen.getByText('CRDO')).toBeInTheDocument());
    expect(screen.getByText('+56.2pp')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /3m vs sector/i })).toBeInTheDocument();
  });

  test('a concept theme explains why there is no company ranking', async () => {
    // Solar, Clean Energy and Disruptive Growth have no industry population.
    // Refused rather than answered with an approximation, which would read just
    // as authoritative as a real membership.
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText('Semiconductors')).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole('row')[2]);
    await waitFor(() => expect(screen.getByText(/No company population for this theme/i)).toBeInTheDocument());
    expect(equitySectorsApi.companies).not.toHaveBeenCalled();
  });

  test('a theme backed by an industry population drills into its companies', async () => {
    // Clicking Software showed nothing at all, which read as broken. Most
    // themes do have a population in the screener's industry vocabulary, even
    // though they have none in its sector vocabulary.
    vi.mocked(equitySectorsApi.board).mockResolvedValue(
      board({
        sectors: [
          sector(),
          sector({
            key: 'software',
            etf: 'IGV',
            label: 'Software',
            is_theme: true,
            breadth: null,
            dispersion: null,
            members: 209,
            score: 0.7681,
          }),
        ],
      }),
    );
    vi.mocked(equitySectorsApi.companies).mockResolvedValue(companies());
    renderPage();
    await waitFor(() => expect(screen.getByText('Software')).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole('row')[2]);
    await waitFor(() => expect(equitySectorsApi.companies).toHaveBeenCalledWith('software'));
    await waitFor(() => expect(screen.getByText('CRDO')).toBeInTheDocument());
    // The list is industry-derived, not the ETF's holdings, and says so.
    expect(screen.getByText(/industry labels, not the ETF/i)).toBeInTheDocument();
  });

  test('explains an unrendered board instead of showing an empty page', async () => {
    vi.mocked(equitySectorsApi.board).mockRejectedValue(new Error('503 not rendered yet'));
    renderPage();
    await waitFor(() => expect(screen.getByText(/has not been rendered yet/i)).toBeInTheDocument());
  });

  test('the AI reads are manual — neither fires on load', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    renderPage();
    await waitFor(() => expect(screen.getByText('Technology')).toBeInTheDocument());
    expect(equitySectorsApi.analyzeOutlook).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /Analyse the board with AI/i })).toBeEnabled();
  });

  test('a deep link opens straight into a sector', async () => {
    vi.mocked(equitySectorsApi.board).mockResolvedValue(board());
    vi.mocked(equitySectorsApi.companies).mockResolvedValue(companies());
    renderPage('/narrative/equity-sectors?sector=technology');
    await waitFor(() => expect(equitySectorsApi.companies).toHaveBeenCalledWith('technology'));
  });
});
