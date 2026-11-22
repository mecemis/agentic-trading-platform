import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { EquityCalendarPage } from './EquityCalendarPage';
import type { DividendCalendar, EarningsCalendar, EarningsRow } from '@/types/equityCalendar';

vi.mock('@/api/equityCalendar', () => ({
  equityCalendarApi: { earnings: vi.fn(), dividends: vi.fn(), history: vi.fn(), analyze: vi.fn(), backends: vi.fn() },
}));

// The AI read must never fire on load — it costs a model call per click.
vi.mock('@/components/narrative/analysis/useAnalysisControls', () => ({
  useAnalysisControls: () => ({ backends: { backends: ['cli'], default: 'cli', available: true }, aiAvailable: true, backend: undefined, setBackend: vi.fn() }),
}));

import { equityCalendarApi } from '@/api/equityCalendar';

function event(overrides: Partial<EarningsRow> = {}): EarningsRow {
  return {
    symbol: 'WMT',
    report_date: '2026-08-20',
    session: 'pre',
    name: 'Walmart Inc.',
    fiscal_quarter_ending: 'Jul/2026',
    eps_forecast: '0.7300',
    estimate_count: 13,
    last_year_eps: '0.6800',
    last_year_report_date: '2025-08-21',
    market_cap: '909608447417.00',
    sector: 'consumer_staples',
    industry: null,
    days_to_cover: '1.4',
    watched: false,
    quarters: 4,
    beats: 3,
    misses: 1,
    in_line: 0,
    avg_surprise_pct: '6.2',
    median_abs_move_pct: '5.4',
    beat_and_fell: 2,
    direction_hits: 2,
    measured_moves: 4,
    ...overrides,
  };
}

function earningsResponse(events: EarningsRow[]): EarningsCalendar {
  return {
    from: '2026-08-20',
    to: '2026-09-03',
    count: events.length,
    events,
    coverage: { earliest: '2026-08-10', latest: '2026-09-10', events: 1372, refreshed_at: '2026-08-20T12:40:38Z' },
  };
}

const emptyDividends: DividendCalendar = { from: '2026-08-20', to: '2026-09-03', count: 0, events: [] };

function renderPage(route = '/narrative/equity-calendar') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <EquityCalendarPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('EquityCalendarPage', () => {
  beforeEach(() => {
    vi.mocked(equityCalendarApi.earnings).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockResolvedValue(emptyDividends);
  });

  test('a missing consensus says so instead of leaving a number-shaped gap', async () => {
    // Nasdaq omits the estimate for roughly half the names. An empty cell where
    // an EPS number belongs reads as zero — "nobody covers this" and "the
    // street expects nothing" are different claims.
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(
      earningsResponse([event({ symbol: 'TINY', eps_forecast: null, estimate_count: null })]),
    );
    renderPage();

    await waitFor(() => expect(screen.getByText('TINY')).toBeInTheDocument());
    expect(screen.getAllByText(/not stated/i).length).toBeGreaterThan(0);
  });

  test('a consensus is shown with how many estimates stand behind it', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    renderPage();

    await waitFor(() => expect(screen.getByText('0.73')).toBeInTheDocument());
    expect(screen.getByText(/13 est/i)).toBeInTheDocument();
  });

  test('an unknown reporting time is not presented as pre-market', async () => {
    // Before-open and after-close put the reaction on different days; guessing
    // would invent the most tradeable fact on the row.
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(
      earningsResponse([event({ session: 'unknown' })]),
    );
    renderPage();

    await waitFor(() => expect(screen.getByText(/time n\/a/i)).toBeInTheDocument());
    expect(screen.queryByText(/pre-market/i)).toBeNull();
  });

  test('the watchlist scope hides everything else', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(
      earningsResponse([event({ symbol: 'WMT' }), event({ symbol: 'IMVT', watched: true })]),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('WMT')).toBeInTheDocument());

    fireEvent.change(screen.getByRole('combobox', { name: /scope/i }), { target: { value: 'watched' } });
    await waitFor(() => expect(screen.queryByText('WMT')).toBeNull());
    expect(screen.getByText('IMVT')).toBeInTheDocument();
  });

  test('an empty window explains that the source only reaches three weeks out', async () => {
    // Otherwise a far date reads as "nothing is scheduled", which is a claim
    // rather than an absence.
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([]));
    renderPage();

    await waitFor(() => expect(screen.getByText(/Nothing scheduled in this window/i)).toBeInTheDocument());
    expect(screen.getByText(/about three weeks ahead/i)).toBeInTheDocument();
  });

  test('how far the stored agenda reaches is stated', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    renderPage();

    await waitFor(() => expect(screen.getByText(/stored through 2026-09-10/i)).toBeInTheDocument());
  });

  test('the dividend tab opens from a deep link and asks its own endpoint', async () => {
    vi.mocked(equityCalendarApi.dividends).mockResolvedValue({
      ...emptyDividends,
      count: 1,
      events: [
        {
          symbol: 'AMGN',
          ex_date: '2026-08-21',
          name: 'Amgen Inc.',
          record_date: '2026-08-21',
          payment_date: '2026-09-11',
          announcement_date: '2026-07-30',
          dividend_rate: '2.52',
          indicated_annual_dividend: '10.08',
          sector: 'health_care',
          industry: null,
          last_sale: '336.00',
          watched: false,
        },
      ],
    });
    renderPage('/narrative/equity-calendar?tab=dividends');

    await waitFor(() => expect(screen.getByText('AMGN')).toBeInTheDocument());
    expect(equityCalendarApi.earnings).not.toHaveBeenCalled();
    // Yield is derived from the annualised rate and the last price: 10.08/336.
    expect(screen.getByText('3.00%')).toBeInTheDocument();
  });
});


describe('EquityCalendarPage measured reaction', () => {
  beforeEach(() => {
    vi.mocked(equityCalendarApi.earnings).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockReset();
    vi.mocked(equityCalendarApi.history).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockResolvedValue(emptyDividends);
  });

  test('the beat record carries how often beating did not help', async () => {
    // A bare "3/4 beat" says the opposite of what happened: it beat three times
    // and fell on two of them, so the expectation was already in the price.
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    renderPage();

    await waitFor(() => expect(screen.getByText(/3\/4 beat/i)).toBeInTheDocument());
    expect(screen.getByText(/2× beat→fell/i)).toBeInTheDocument();
  });

  test('the typical move is shown as a size to plan around', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    renderPage();

    await waitFor(() => expect(screen.getByText('±5.4%')).toBeInTheDocument());
  });

  test('a company with no stored history says so instead of showing zeros', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(
      earningsResponse([
        event({ symbol: 'NEWCO', quarters: null, beats: null, median_abs_move_pct: null, beat_and_fell: null }),
      ]),
    );
    renderPage();

    await waitFor(() => expect(screen.getByText('NEWCO')).toBeInTheDocument());
    expect(screen.queryByText(/0\/0 beat/i)).toBeNull();
  });

  test('opening a row loads that company reported quarters', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    vi.mocked(equityCalendarApi.history).mockResolvedValue({
      symbol: 'WMT',
      count: 1,
      quarters: [
        {
          symbol: 'WMT',
          report_date: '2026-05-21',
          fiscal_quarter_end: 'Apr 2026',
          actual_eps: '0.66',
          consensus_eps: '0.65',
          surprise_pct: '1.54',
          move_session_pct: '-7.27',
          move_span_pct: '-8.09',
        },
      ],
    });
    renderPage();
    await waitFor(() => expect(screen.getByText('WMT')).toBeInTheDocument());

    fireEvent.click(screen.getByText('WMT'));
    await waitFor(() => expect(equityCalendarApi.history).toHaveBeenCalledWith('WMT'));
    // The spanning move is the headline; it beat by 1.5% and still fell 8%.
    expect(await screen.findByText('-8.1%')).toBeInTheDocument();
  });
});


describe('EquityCalendarPage AI read', () => {
  beforeEach(() => {
    vi.mocked(equityCalendarApi.earnings).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockReset();
    vi.mocked(equityCalendarApi.analyze).mockReset();
    // Reset the history spy too: call counts persist across tests, and an
    // earlier describe block opens a row.
    vi.mocked(equityCalendarApi.history).mockReset();
    vi.mocked(equityCalendarApi.dividends).mockResolvedValue(emptyDividends);
  });

  test('the read is manual — nothing is analysed on load', async () => {
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    renderPage();

    await waitFor(() => expect(screen.getByText('WMT')).toBeInTheDocument());
    expect(equityCalendarApi.analyze).not.toHaveBeenCalled();
  });

  test('asking for the read does not also open the history row', async () => {
    // Both live on the same row; a click that did both would fire a model call
    // every time the operator wanted to see the quarters.
    vi.mocked(equityCalendarApi.earnings).mockResolvedValue(earningsResponse([event()]));
    vi.mocked(equityCalendarApi.history).mockResolvedValue({ symbol: 'WMT', count: 0, quarters: [] });
    renderPage();
    await waitFor(() => expect(screen.getByText('WMT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /AI read/i }));
    expect(equityCalendarApi.history).not.toHaveBeenCalled();
  });
});
