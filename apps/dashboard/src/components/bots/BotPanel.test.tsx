import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { BotPanel } from './BotPanel';
import type { BotPlanProposal, BotPreviewResponse, BotView } from '@/types/chartBots';

const propose = vi.fn();
const autoPropose = vi.fn();
const preview = vi.fn();
vi.mock('@/api/chartBots', () => ({
  botPlansApi: {
    propose: (...a: unknown[]) => propose(...a),
    autoPropose: (...a: unknown[]) => autoPropose(...a),
  },
  chartBotsApi: { preview: (...a: unknown[]) => preview(...a) },
}));

const createMutate = vi.fn();
const activateMutate = vi.fn();
const pauseMutate = vi.fn();
const stopMutate = vi.fn();
let botList: BotView[] = [];
let detailPlan: BotView | undefined;

vi.mock('@/hooks/useChartBots', () => ({
  useBotPlanCatalog: () => ({ data: { available: true } }),
  useChartBots: () => ({ data: { bots: botList, count: botList.length } }),
  useChartBotDetail: () => ({ data: detailPlan }),
  useChartBotActions: () => ({
    create: { mutate: createMutate, isPending: false },
    activate: { mutate: activateMutate, isPending: false },
    pause: { mutate: pauseMutate, isPending: false },
    resume: { mutate: vi.fn(), isPending: false },
    stop: { mutate: stopMutate, isPending: false },
    archive: { mutate: vi.fn(), isPending: false },
  }),
}));

const PROPOSAL: BotPlanProposal = {
  kind: 'bot_plan',
  symbol: 'BTC-USDT',
  exchange: 'binance',
  interval: '1h',
  template: 'zone_accumulate',
  risk_profile: 'balanced',
  source: 'llm',
  last_close: 63000,
  levels_included: true,
  news_count: 3,
  plan: {
    side: 'long',
    thesis: 'accumulate into demand below spot',
    confidence: 0.55,
    horizon: 'days',
    entry_ladder: [
      { price_low: 62500, price_high: 62900, weight: 0.3, rationale: 'a' },
      { price_low: 61900, price_high: 62300, weight: 0.3, rationale: 'b' },
      { price_low: 61200, price_high: 61600, weight: 0.4, rationale: 'c' },
    ],
    exit_ladder: [
      { price: 64300, weight: 0.5, rationale: 'x' },
      { price: 65600, weight: 0.5, rationale: 'y' },
    ],
    stop: { price: 60400, kind: 'fixed', trail_atr_mult: null, rationale: 's' },
    time_stop_bars: 168,
    invalidation_price: 60800,
    invalidation_reason: 'break',
    risks: ['supply'],
    disclaimer: 'paper only',
  },
  envelope: {
    max_tranche_shift_atr: 1,
    max_tp_shift_atr: 1,
    min_replan_interval_minutes: 360,
    max_replans_per_day: 2,
    min_material_change_fraction: 0.003,
  },
  snapshot_generated_at: '2026-07-11T06:00:00Z',
  backend: 'ollama',
  model: 'qwen',
  prompt_version: 'bot-plan-v1',
};

const PREVIEW: BotPreviewResponse = {
  kind: 'bot_preview',
  symbol: 'BTC-USDT',
  exchange: 'binance',
  interval: '1h',
  lookback_days: 60,
  capital_quote: 1000,
  window_start: '2026-05-12T00:00:00Z',
  window_end: '2026-07-11T00:00:00Z',
  last_close: 63000,
  result: {
    status: 'completed',
    candles: 1440,
    entry_fills: 3,
    exit_fills: 2,
    invalidated: false,
    realized_pnl: 42.5,
    unrealized_pnl: 0,
    fees_paid: 1.2,
    net_pnl: 41.3,
    return_on_capital_pct: 4.13,
    max_drawdown_quote: 8.0,
    bars_in_market: 96,
    final_position_qty: 0,
    events: [],
  },
};

function renderPanel(onFocusPlan = vi.fn()) {
  return render(
    <MemoryRouter>
      <BotPanel
        symbol="BTC-USDT"
        exchange="binance"
        interval="1h"
        lastClose={63000}
        technical={null}
        news={null}
        fused={null}
        onFocusPlan={onFocusPlan}
      />
    </MemoryRouter>,
  );
}

describe('BotPanel', () => {
  beforeEach(() => {
    propose.mockReset();
    autoPropose.mockReset();
    preview.mockReset();
    createMutate.mockReset();
    activateMutate.mockReset();
    pauseMutate.mockReset();
    stopMutate.mockReset();
    botList = [];
    detailPlan = undefined;
  });

  test('generates a proposal, previews it, and pushes the plan overlay', async () => {
    propose.mockResolvedValue(PROPOSAL);
    preview.mockResolvedValue(PREVIEW);
    const onFocusPlan = vi.fn();
    renderPanel(onFocusPlan);

    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    fireEvent.click(screen.getByRole('radio', { name: 'Accumulate + distribute' }));
    fireEvent.click(screen.getByRole('button', { name: 'balanced' }));

    await waitFor(() => expect(screen.getByTestId('bot-proposal-card')).toBeInTheDocument());
    expect(propose).toHaveBeenCalledWith(expect.objectContaining({ symbol: 'BTC-USDT', riskProfile: 'balanced' }));
    // preview stats surface
    await waitFor(() => expect(screen.getByText('+41.30')).toBeInTheDocument());
    expect(screen.getByText('+4.13%')).toBeInTheDocument();
    // the focused plan is pushed up for the chart overlay
    expect(onFocusPlan).toHaveBeenCalledWith(PROPOSAL.plan);
  });

  test('AI selects (default) calls the auto endpoint and shows the pick', async () => {
    autoPropose.mockResolvedValue({
      ...PROPOSAL,
      selected_template: 'hold',
      selection_rationale: 'strong dip worth holding',
    });
    preview.mockResolvedValue(PREVIEW);
    renderPanel();

    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    // 'AI selects' is the default strategy — generate directly.
    fireEvent.click(screen.getByRole('button', { name: 'balanced' }));

    await waitFor(() => expect(autoPropose).toHaveBeenCalledWith(expect.objectContaining({ riskProfile: 'balanced' })));
    expect(propose).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByText(/strong dip worth holding/)).toBeInTheDocument());
  });

  test('creating a bot forwards the proposal and the capital amount', async () => {
    propose.mockResolvedValue(PROPOSAL);
    preview.mockResolvedValue(PREVIEW);
    renderPanel();

    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    fireEvent.click(screen.getByRole('radio', { name: 'Accumulate + distribute' }));
    fireEvent.click(screen.getByRole('button', { name: 'balanced' }));
    await waitFor(() => expect(screen.getByTestId('bot-proposal-card')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Create bot' }));
    expect(createMutate).toHaveBeenCalledWith(
      { proposal: PROPOSAL, capitalQuote: 1000, adaptationMode: 'autonomous' },
      expect.anything(),
    );
  });

  test('selecting a strategy generates with that template', async () => {
    propose.mockResolvedValue(PROPOSAL);
    preview.mockResolvedValue(PREVIEW);
    renderPanel();

    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    fireEvent.click(screen.getByRole('radio', { name: 'Buy + hold' }));
    fireEvent.click(screen.getByRole('button', { name: 'balanced' }));
    await waitFor(() => expect(propose).toHaveBeenCalledWith(expect.objectContaining({ template: 'hold' })));
  });

  test('AI designs (free-form) generates with the freeform template', async () => {
    propose.mockResolvedValue(PROPOSAL);
    preview.mockResolvedValue(PREVIEW);
    renderPanel();

    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    fireEvent.click(screen.getByRole('radio', { name: '✦ AI designs' }));
    fireEvent.click(screen.getByRole('button', { name: 'balanced' }));
    await waitFor(() => expect(propose).toHaveBeenCalledWith(expect.objectContaining({ template: 'freeform' })));
    expect(autoPropose).not.toHaveBeenCalled();
  });

  test('renders active bots with lifecycle controls wired to the right bot', () => {
    botList = [
      {
        bot_id: 'bot-1',
        symbol: 'BTC-USDT',
        exchange: 'binance',
        template: 'zone_accumulate',
        risk_profile: 'balanced',
        environment: 'paper',
        status: 'active',
        capital_quote: 1000,
        interval: '1h',
        created_by: 'operator',
        created_at: '2026-07-11T00:00:00Z',
        updated_at: '2026-07-11T00:00:00Z',
        activated_at: '2026-07-11T00:00:00Z',
        stopped_at: null,
        plan_version: 1,
        plan_source: 'llm',
        adaptation_mode: 'autonomous',
        has_pending_adaptation: false,
        summary: {
          trades: 0,
          entry_fills: 0,
          exit_fills: 0,
          realized_pnl: 0,
          fees_paid: 0,
          net_realized_pnl: 0,
          position_qty: 0,
          avg_entry: null,
          in_position: false,
          engine_status: 'running',
        },
      },
    ];
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));

    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(pauseMutate).toHaveBeenCalledWith('bot-1');
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(stopMutate).toHaveBeenCalledWith('bot-1');
  });

  test('surfaces a proposal error from the AI-selects flow', async () => {
    autoPropose.mockRejectedValue(new Error('AI backend unavailable'));
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /AI Bots/i }));
    fireEvent.click(screen.getByRole('button', { name: 'aggressive' }));
    await waitFor(() => expect(screen.getByText(/AI backend unavailable/)).toBeInTheDocument());
  });
});
