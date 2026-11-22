import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SqueezePage } from './SqueezePage';
import type { SqueezeList, SqueezeRow } from '@/types/squeeze';

vi.mock('@/api/squeeze', () => ({
  squeezeApi: { list: vi.fn(), detail: vi.fn() },
}));
vi.mock('@/api/watchlist', () => ({
  watchlistApi: { add: vi.fn() },
}));

import { squeezeApi } from '@/api/squeeze';
import { watchlistApi } from '@/api/watchlist';

/** Column offsets. The first four cells are identity/actions (select, rank,
 *  symbol, watch); everything after them comes from the column descriptors. */
const COL = { symbol: 2, probability: 4, expectedMove: 5, move: 6, plan: 7, aiPlan: 8, ai: 9 } as const;

function row(overrides: Partial<SqueezeRow> = {}): SqueezeRow {
  return {
    symbol: 'BTC-USDT',
    score: 0.42,
    band: 'building',
    calibrated: true,
    model_version: 'v1',
    p_squeeze_24h: 0.21,
    p_squeeze_72h: null,
    snapshot_at: '2026-08-07T16:00:00+00:00',
    evidence: {
      features: { oi_z: 1.8, funding_annualized_pct: -12.5, days_to_cover: 1.2 },
      components: [],
      tape: {
        status: 'starting',
        excursion_pct: 3.4,
        retained_pct: 2.9,
        threshold_pct: 11.7,
        progress: 0.29,
        volume_ratio: 2.4,
        volume_z: 1.8,
        anchor_bars: 24,
        anchor_price: 60000,
        invalidation_price: 58800,
      },
      last_close: 62000,
    },
    expected_move: {
      '24': {
        threshold_pct: 11.7,
        typical_pct: 16.6,
        low_pct: 13.7,
        high_pct: 22.0,
        quiet_pct: 4.1,
        floor_binds: false,
        sample_size: 24809,
        version: 'v1',
      },
    },
    plan: {
      horizon_hours: 24,
      direction: 'short',
      entry: { price: 62000, pct_from_entry: 0, basis: 'signal_close' },
      stop: { price: 58800, pct_from_entry: -5.2, basis: 'window_extreme' },
      targets: [
        { price: 69254, pct_from_entry: 11.7, basis: 'event_threshold' },
        { price: 72292, pct_from_entry: 16.6, basis: 'conditional_typical' },
        { price: 75640, pct_from_entry: 22.0, basis: 'conditional_high' },
      ],
      trigger: { price: 64500, pct_from_entry: 4.0, basis: 'trigger_break' },
      stop_atr_multiple: 1.8,
      stop_floor_applied: false,
      risk_reward: 3.2,
    },
    ...overrides,
  };
}

function list(overrides: Partial<SqueezeList> = {}): SqueezeList {
  return {
    direction: 'short',
    exchange: 'binance',
    generated_at: '2026-08-07T16:05:00+00:00',
    snapshot_max_age_hours: 6,
    count: 1,
    horizons: { '24': 'P(forced-covering event within 24h)' },
    base_rates: { '24': 0.084, '72': null },
    results: [row()],
    ...overrides,
  };
}

/** Symbols in render order. */
function symbolOrder(): string[] {
  return screen
    .getAllByRole('row')
    .slice(1)
    .map((r) => within(r).getAllByRole('cell')[COL.symbol]?.textContent ?? '');
}

function cellOf(rowIndex: number, column: number): HTMLElement {
  return within(screen.getAllByRole('row')[rowIndex]).getAllByRole('cell')[column];
}

function renderPage(route = '/squeeze') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <SqueezePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SqueezePage', () => {
  beforeEach(() => {
    vi.mocked(squeezeApi.list).mockReset();
    vi.mocked(squeezeApi.detail).mockReset();
    vi.mocked(watchlistApi.add).mockReset();
    localStorage.clear();
  });

  test('renders the not-a-trading-signal notice', async () => {
    // Prior research killed the tradable version of this idea. The surface must
    // say so on the page, not only in a doc nobody opens.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText(/Observation only/i)).toBeInTheDocument());
  });

  test('shows a probability together with its lift, never bare', async () => {
    // 21% against a base rate of 8.4% is 2.5x. Rendering "21%" alone would let
    // the reader supply their own prior, which is the failure this avoids.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText('21.0%')).toBeInTheDocument());
    expect(screen.getByText(/2\.5×/)).toBeInTheDocument();
  });

  test('shows the qualifying threshold beside the typical move, not the typical alone', async () => {
    // 16.6% on its own reads as a forecast. Beside the threshold it reads as
    // what it is: the median of a distribution that starts there. The threshold
    // now says so in words — "≥11.7%" alone was a second bare number.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    const cell = cellOf(1, COL.expectedMove);
    expect(cell.textContent).toContain('threshold 11.7%');
    expect(cell.textContent).toContain('16.6%');
  });

  test('the move points down on the long-flush tab', async () => {
    // An unsigned percentage under a "long flush" heading gets read as upside.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ direction: 'long' }));
    renderPage('/squeeze?direction=long');
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    const cell = cellOf(1, COL.expectedMove);
    expect(cell.textContent).toContain('▼');
    expect(cell.textContent).not.toContain('▲');
  });

  test('a row without a measured move shows a dash, not a zero', async () => {
    // ATR can be unavailable on a freshly listed perp. "0.0%" would be a claim.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ results: [row({ expected_move: {} })] }));
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    expect(cellOf(1, COL.expectedMove).textContent).toBe('—');
  });

  test('labels an uncalibrated row as ordering only', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ results: [row({ calibrated: false, p_squeeze_24h: null })] }));
    renderPage();
    await waitFor(() => expect(screen.getByText(/Ordering only/i)).toBeInTheDocument());
  });

  test('explains an empty scan instead of showing a bare blank table', async () => {
    // The sweep legitimately skips symbols without enough history; an unexplained
    // empty table reads as a broken page.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ count: 0, results: [] }));
    renderPage();
    await waitFor(() => expect(screen.getByText(/No scored symbols yet/i)).toBeInTheDocument());
    expect(screen.getByText(/skips symbols without enough price history/i)).toBeInTheDocument();
  });

  test('switching direction refetches for the other side', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(squeezeApi.list).toHaveBeenCalledWith('short', 'binance'));

    fireEvent.click(screen.getByRole('button', { name: /Long flush/i }));
    await waitFor(() => expect(squeezeApi.list).toHaveBeenCalledWith('long', 'binance'));
  });

  test('surfaces a load failure rather than an empty page', async () => {
    vi.mocked(squeezeApi.list).mockRejectedValue(new Error('boom'));
    renderPage();
    await waitFor(() => expect(screen.getByText(/Could not load the scan/i)).toBeInTheDocument());
  });

  test('ranks by our evidence score by default, in the order the service returned', async () => {
    // The page is named after our ranking; the service already sorts by it, so
    // the default view must not reorder behind the operator's back.
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({
        results: [
          row({ symbol: 'AAA-USDT', score: 0.9, p_squeeze_24h: 0.05 }),
          row({ symbol: 'BBB-USDT', score: 0.1, p_squeeze_24h: 0.9 }),
        ],
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('AAA-USDT')).toBeInTheDocument());
    expect(symbolOrder()).toEqual(['AAA-USDT', 'BBB-USDT']);
  });

  // --- sorting -------------------------------------------------------------

  test('a column header sorts by that column, descending first', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({
        results: [
          row({ symbol: 'AAA-USDT', score: 0.9, p_squeeze_24h: 0.05 }),
          row({ symbol: 'BBB-USDT', score: 0.1, p_squeeze_24h: 0.9 }),
        ],
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('AAA-USDT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /Probability/i }));
    await waitFor(() => expect(symbolOrder()).toEqual(['BBB-USDT', 'AAA-USDT']));
  });

  test('clicking a sorted header reverses it, and a third click restores the scan order', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({
        results: [
          row({ symbol: 'AAA-USDT', score: 0.9, p_squeeze_24h: 0.05 }),
          row({ symbol: 'BBB-USDT', score: 0.1, p_squeeze_24h: 0.9 }),
        ],
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('AAA-USDT')).toBeInTheDocument());
    const header = () => screen.getByRole('button', { name: /Probability/i });

    fireEvent.click(header());
    await waitFor(() => expect(symbolOrder()).toEqual(['BBB-USDT', 'AAA-USDT']));
    fireEvent.click(header());
    await waitFor(() => expect(symbolOrder()).toEqual(['AAA-USDT', 'BBB-USDT']));
    fireEvent.click(header());
    // Back to the service's ranking — which here happens to look the same, so
    // the reset control disappearing is what pins it.
    await waitFor(() => expect(screen.queryByRole('button', { name: /Back to scan order/i })).toBeNull());
  });

  test('sorting sinks missing values in both directions rather than treating them as zero', async () => {
    // An uncalibrated row is not "0% likely". Sorting it as zero would put
    // missing data at one end of the table as though it were a finding.
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({
        results: [
          row({ symbol: 'AAA-USDT', calibrated: false, p_squeeze_24h: null }),
          row({ symbol: 'BBB-USDT', p_squeeze_24h: 0.4 }),
        ],
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('AAA-USDT')).toBeInTheDocument());
    const header = () => screen.getByRole('button', { name: /Probability/i });

    fireEvent.click(header());
    await waitFor(() => expect(symbolOrder()).toEqual(['BBB-USDT', 'AAA-USDT']));
    fireEvent.click(header()); // ascending — the missing row must STILL be last
    await waitFor(() => expect(symbolOrder()).toEqual(['BBB-USDT', 'AAA-USDT']));
  });

  // --- the measured tape ---------------------------------------------------

  test('shows how much of the qualifying move has already happened', async () => {
    // The scan says "an event is likely"; without this column a setup whose move
    // is nearly spent looks identical to one that has not moved at all.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    const cell = cellOf(1, COL.move);
    expect(cell.textContent).toContain('Starting');
    // The travel itself, in price terms and in the same units as the
    // expected-move column beside it — not a share of the threshold the reader
    // would have to multiply out.
    expect(cell.textContent).toContain('3.4%');
    expect(cell.textContent).toContain('2.4×'); // volume against its median
  });

  test('the peak travel and what is still held are shown together', async () => {
    // A spike that gave itself back has a large excursion and a small retained
    // move; showing only the peak would make a faded setup look live.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    const cell = cellOf(1, COL.move);
    expect(cell.textContent).toContain('▲3.4%'); // peak from the anchor
    expect(cell.textContent).toContain('now 2.9%'); // still held at the close
  });

  test('the travel arrow points down on the long-flush tab', async () => {
    // The tape stores travel as a positive magnitude toward the squeeze, so on
    // the long tab an unsigned "3.4%" would read as a rise.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ direction: 'long' }));
    renderPage('/squeeze?direction=long');
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    expect(cellOf(1, COL.move).textContent).toContain('▼3.4%');
  });

  test('a snapshot written before the tape shipped shows a dash, not a false "not started"', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({ results: [row({ evidence: { features: {}, components: [] } })] }),
    );
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    expect(cellOf(1, COL.move).textContent).toBe('—');
  });

  // --- operator-selected AI analysis ---------------------------------------

  test('the AI comparison runs on the operator selection, not on a fixed top slice', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({ results: [row({ symbol: 'AAA-USDT' }), row({ symbol: 'BBB-USDT' })] }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText('AAA-USDT')).toBeInTheDocument());

    // Nothing selected → nothing to compare.
    expect(screen.getByRole('button', { name: /Analyse selected \(0\)/i })).toBeDisabled();

    fireEvent.click(screen.getByRole('checkbox', { name: /Select BBB-USDT/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Analyse selected \(1\)/i })).toBeEnabled());
  });

  test('the batch comparison is manual — it does not fire on load', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Analyse selected/i })).toBeDisabled();
  });

  test('selecting the visible rows fills up to the batch cap in the current order', async () => {
    const many = Array.from({ length: 20 }, (_, i) => row({ symbol: `S${i}-USDT` }));
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ results: many }));
    renderPage();
    await waitFor(() => expect(screen.getByText('S0-USDT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('checkbox', { name: /Select the visible rows/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Analyse selected \(12\)/i })).toBeInTheDocument());
  });

  test('renders a stored AI verdict in its own column, labelled as the model\'s own', async () => {
    localStorage.setItem(
      'squeeze-ai-verdict:crypto:short',
      JSON.stringify({
        'BTC-USDT': {
          move_status: 'underway',
          assessed_probability_pct: 34,
          assessed_move_low_pct: 5,
          assessed_move_high_pct: 12,
          at: Date.now(),
        },
      }),
    );
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    const cell = cellOf(1, COL.ai);
    expect(cell.textContent).toContain('34%');
    expect(cell.textContent).toContain('5–12%');
  });

  test('an expired AI verdict is dropped rather than shown beside a live tape', async () => {
    localStorage.setItem(
      'squeeze-ai-verdict:crypto:short',
      JSON.stringify({
        'BTC-USDT': {
          move_status: 'underway',
          assessed_probability_pct: 34,
          assessed_move_low_pct: 5,
          assessed_move_high_pct: 12,
          at: Date.now() - 48 * 60 * 60 * 1000,
        },
      }),
    );
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));
    expect(cellOf(1, COL.ai).textContent).toBe('—');
  });

  // --- level plans ---------------------------------------------------------

  test('the measured plan renders entry, stop and the typical target as prices', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    const cell = cellOf(1, COL.plan);
    expect(cell.textContent).toContain('62,000'); // entry
    expect(cell.textContent).toContain('58,800'); // stop
    expect(cell.textContent).toContain('72,292'); // conditional-median target
  });

  test('level prices are not padded with meaningless trailing zeros', async () => {
    // "850.0500" on an 850-dollar asset is two columns of nothing, and four
    // such prices per row is what pushed the plan off the right edge.
    vi.mocked(squeezeApi.list).mockResolvedValue(
      list({
        results: [
          row({
            plan: {
              ...row().plan!,
              entry: { price: 850.05, pct_from_entry: 0, basis: 'signal_close' },
            },
          }),
        ],
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    const cell = cellOf(1, COL.plan);
    expect(cell.textContent).toContain('850.05');
    expect(cell.textContent).not.toContain('850.0500');
  });

  test('a row with no plan shows nothing rather than a partial one', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ results: [row({ plan: null })] }));
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    expect(cellOf(1, COL.plan).textContent).toBe('—');
  });

  test("the AI's own levels render in their own column, beside the measured ones", async () => {
    localStorage.setItem(
      'squeeze-ai-verdict:crypto:short',
      JSON.stringify({
        'BTC-USDT': {
          move_status: 'underway',
          assessed_probability_pct: 34,
          assessed_move_low_pct: 5,
          assessed_move_high_pct: 12,
          suggested_entry_price: 62500,
          suggested_stop_price: 60100,
          suggested_target_prices: [68000, 71000],
          at: Date.now(),
        },
      }),
    );
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    const cell = cellOf(1, COL.aiPlan);
    expect(cell.textContent).toContain('62,500');
    expect(cell.textContent).toContain('60,100');
    expect(cell.textContent).toContain('68,000');
    // The measured plan is unchanged beside it — the pair is the point.
    expect(cellOf(1, COL.plan).textContent).toContain('62,000');
  });

  test('an analysed row where the model declined levels says so, not "—"', async () => {
    localStorage.setItem(
      'squeeze-ai-verdict:crypto:short',
      JSON.stringify({
        'BTC-USDT': {
          move_status: 'underway',
          assessed_probability_pct: 34,
          assessed_move_low_pct: 5,
          assessed_move_high_pct: 12,
          suggested_entry_price: 0,
          suggested_stop_price: 0,
          suggested_target_prices: [],
          at: Date.now(),
        },
      }),
    );
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    // "no levels" is the model's answer; "—" would mean nobody asked.
    expect(cellOf(1, COL.aiPlan).textContent).toBe('no levels');
    expect(cellOf(1, COL.aiPlan).textContent).not.toBe('—');
  });

  test('an unanalysed row shows nothing in the AI-levels column', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    expect(cellOf(1, COL.aiPlan).textContent).toBe('—');
  });

  test('composite cells name what each number is measured against', async () => {
    // The bare-middot form ("≥5.9% · 8.3%", "154% · 3.3×") gave the reader two
    // numbers and no denominators. Each qualifier now carries a word.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('row').length).toBeGreaterThan(1));

    expect(cellOf(1, COL.expectedMove).textContent).toContain('threshold 11.7%');
    expect(cellOf(1, COL.probability).textContent).toContain('base rate');
    expect(cellOf(1, COL.move).textContent).toContain('now 2.9%');
  });

  test('the order button stages a row without opening the evidence drawer', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    vi.mocked(squeezeApi.detail).mockResolvedValue({ symbol: 'BTC-USDT' } as never);
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /Prepare an order for BTC-USDT/i }));

    await waitFor(() => expect(screen.getByText(/prepare order/i)).toBeInTheDocument());
    // Staging and inspecting are different questions; the row click still owns
    // the drawer, and the order button must not answer both.
    expect(screen.queryByText(/BTC-USDT — evidence/i)).toBeNull();
  });

  test('the order button is refused on the long-flush tab', async () => {
    // Protection only attaches to a buy, so a long-flush plan has no order to
    // stage — the button says so rather than staging levels upside down.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ direction: 'long' }));
    renderPage('/squeeze?direction=long');
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());

    expect(screen.getByRole('button', { name: /Prepare an order for BTC-USDT/i })).toBeDisabled();
  });

  // --- crypto / equity split ----------------------------------------------

  test('the equity tab reads a different scan, not a filter over the crypto one', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(squeezeApi.list).toHaveBeenCalledWith('short', 'binance'));

    fireEvent.click(screen.getByRole('tab', { name: /US equities/i }));
    await waitFor(() => expect(squeezeApi.list).toHaveBeenCalledWith('short', 'alpaca'));
  });

  test('the equity tab does not offer a long flush it cannot evidence', async () => {
    // No per-symbol open interest or margin feed exists for equities, so the
    // mirrored read would be arithmetic over data that does not exist.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ exchange: 'alpaca' }));
    renderPage('/squeeze?market=equity');
    await waitFor(() => expect(screen.getByRole('tab', { name: /US equities/i })).toHaveAttribute('aria-selected', 'true'));
    expect(screen.queryByRole('button', { name: /Long flush/i })).toBeNull();
    expect(screen.getByText(/Long flush not offered here/i)).toBeInTheDocument();
  });

  test('a long-flush URL on the equity tab falls back to the short scan', async () => {
    // Otherwise a shared link would request a direction the tab cannot serve.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ exchange: 'alpaca' }));
    renderPage('/squeeze?market=equity&direction=long');
    await waitFor(() => expect(squeezeApi.list).toHaveBeenCalledWith('short', 'alpaca'));
  });

  test('the equity tab shows short-interest columns instead of funding and fuel', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ exchange: 'alpaca' }));
    renderPage('/squeeze?market=equity');
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Short volume/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Funding/i })).toBeNull();
  });

  test('switching tabs clears a selection that is no longer on screen', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('checkbox', { name: /Select BTC-USDT/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Analyse selected \(1\)/i })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('tab', { name: /US equities/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Analyse selected \(0\)/i })).toBeInTheDocument());
  });

  // --- actions -------------------------------------------------------------

  test('adds a symbol to the watchlist without opening the detail drawer', async () => {
    // The row click opens the drawer; watching must not do both.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    vi.mocked(watchlistApi.add).mockResolvedValue({ created: true } as never);
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^Watch$/i }));
    await waitFor(() => expect(watchlistApi.add).toHaveBeenCalledWith('BTC-USDT', 'binance'));
    expect(squeezeApi.detail).not.toHaveBeenCalled();
  });

  test('watching from the equity tab sends the EQUITY venue, not the crypto default', async () => {
    // Regression: the button omitted the venue, so the API defaulted to binance
    // and rejected every US ticker as a malformed pair. The add 422'd and the
    // row silently never appeared in the watchlist.
    vi.mocked(squeezeApi.list).mockResolvedValue(list({ exchange: 'alpaca', results: [row({ symbol: 'IMVT' })] }));
    vi.mocked(watchlistApi.add).mockResolvedValue({ created: true } as never);
    renderPage('/squeeze?market=equity');
    await waitFor(() => expect(screen.getByText('IMVT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^Watch$/i }));
    await waitFor(() => expect(watchlistApi.add).toHaveBeenCalledWith('IMVT', 'alpaca'));
  });

  test('ticking a row for analysis does not open the detail drawer', async () => {
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('checkbox', { name: /Select BTC-USDT/i }));
    expect(squeezeApi.detail).not.toHaveBeenCalled();
  });

  test('the watch action sits next to the symbol, not off the right edge', async () => {
    // Regression: it was first shipped as the LAST of 13 columns. The table
    // scrolls horizontally, so on a normal screen the button was simply
    // invisible — present, tested, and undiscoverable.
    vi.mocked(squeezeApi.list).mockResolvedValue(list());
    renderPage();
    await waitFor(() => expect(screen.getByText('BTC-USDT')).toBeInTheDocument());

    const cells = within(screen.getAllByRole('row')[1]).getAllByRole('cell');
    // The cell now holds two actions (watch + stage order), so match on the
    // watch button specifically rather than "any button".
    const watchIndex = cells.findIndex(
      (cell) => within(cell).queryByRole('button', { name: /watchlist/i }) !== null,
    );
    expect(watchIndex).toBeLessThanOrEqual(3);
  });
});
