import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { BotsPage } from './BotsPage';
import type { BotSummary, BotTradePlan, BotView } from '@/types/chartBots';

const PLAN: BotTradePlan = {
  side: 'long',
  thesis: 't',
  confidence: 0.5,
  horizon: 'days',
  entry_ladder: [{ price_low: 61500, price_high: 61900, weight: 1, rationale: 'r' }],
  exit_ladder: [{ price: 63800, weight: 1, rationale: 'r' }],
  stop: { price: 60000, kind: 'fixed', trail_atr_mult: null, rationale: 'r' },
  time_stop_bars: 168,
  invalidation_price: 60400,
  invalidation_reason: 'r',
  risks: ['x'],
  disclaimer: 'paper',
};

const listData: { bots: BotView[]; count: number } = { bots: [], count: 0 };
let detail: BotView | undefined;

const h = vi.hoisted(() => ({ approve: vi.fn(), reject: vi.fn(), setMode: vi.fn() }));

vi.mock('@/hooks/useChartBots', () => ({
  useAllChartBots: () => ({ data: listData, isLoading: false, isError: false }),
  useChartBotDetail: () => ({ data: detail, isLoading: false, isError: false }),
  useChartBotActions: () => ({
    pause: { mutate: vi.fn(), isPending: false },
    resume: { mutate: vi.fn(), isPending: false },
    stop: { mutate: vi.fn(), isPending: false },
    archive: { mutate: vi.fn(), isPending: false },
    setMode: { mutate: h.setMode, isPending: false },
    approveAdaptation: { mutate: h.approve, isPending: false },
    rejectAdaptation: { mutate: h.reject, isPending: false },
  }),
}));

function summary(over: Partial<BotSummary> = {}): BotSummary {
  return {
    trades: 3,
    entry_fills: 2,
    exit_fills: 1,
    realized_pnl: 50,
    fees_paid: 8,
    net_realized_pnl: 42,
    position_qty: 0.005,
    avg_entry: 62000,
    in_position: true,
    engine_status: 'running',
    unrealized_pnl: 10,
    total_pnl: 52,
    ...over,
  };
}

function bot(over: Partial<BotView> = {}): BotView {
  return {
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
    summary: summary(),
    ...over,
  };
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/bots" element={<BotsPage />} />
        <Route path="/bots/:botId" element={<BotsPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('BotsPage', () => {
  beforeEach(() => {
    h.approve.mockClear();
    h.reject.mockClear();
    h.setMode.mockClear();
  });

  test('empty state when there are no bots', () => {
    listData.bots = [];
    detail = undefined;
    renderAt('/bots');
    expect(screen.getByText(/No bots yet/i)).toBeInTheDocument();
  });

  test('lists bots and shows the selected bot detail with P&L and fills', () => {
    listData.bots = [bot()];
    listData.count = 1;
    detail = bot({
      plan: {
        side: 'long',
        thesis: 't',
        confidence: 0.5,
        horizon: 'days',
        entry_ladder: [{ price_low: 62500, price_high: 62900, weight: 1, rationale: 'r' }],
        exit_ladder: [{ price: 64300, weight: 1, rationale: 'r' }],
        stop: { price: 60400, kind: 'fixed', trail_atr_mult: null, rationale: 'r' },
        time_stop_bars: 168,
        invalidation_price: 60800,
        invalidation_reason: 'r',
        risks: ['x'],
        disclaimer: 'paper',
      },
      tranches: [
        { kind: 'entry', idx: 0, price_low: 62500, price_high: 62900, price: null, weight: 1, state: 'filled', intent_id: 'i', filled_at: '2026-07-11T01:00:00Z' },
        { kind: 'exit', idx: 0, price_low: null, price_high: null, price: 64300, weight: 1, state: 'waiting', intent_id: null, filled_at: null },
      ],
      events: [
        { kind: 'engine_entry_fill', payload: { price: 62700, quantity: 0.005 }, created_at: '2026-07-11T01:00:00Z' },
        { kind: 'activated', payload: {}, created_at: '2026-07-11T00:00:00Z' },
      ],
    });
    renderAt('/bots/bot-1');

    // detail P&L + trades
    expect(screen.getByTestId('bot-detail')).toBeInTheDocument();
    expect(screen.getByText('+52.00')).toBeInTheDocument(); // total P&L
    expect(screen.getByText('3 (2→1)')).toBeInTheDocument(); // trades
    // fill history shows the buy
    expect(screen.getByText('BUY')).toBeInTheDocument();
    expect(screen.getByText(/62,700/)).toBeInTheDocument();
  });

  test('approval-mode bot surfaces the parked proposal and approves it', () => {
    listData.bots = [bot({ adaptation_mode: 'approval', has_pending_adaptation: true })];
    listData.count = 1;
    detail = bot({
      adaptation_mode: 'approval',
      has_pending_adaptation: true,
      plan: PLAN,
      tranches: [],
      events: [],
      pending_adaptation: {
        proposal_id: 'p1',
        trigger: 'bias_flip',
        reason: 'regime shifted bearish; re-laid the ladder lower',
        revised_plan: PLAN,
        created_at: '2026-07-12T00:00:00Z',
      },
    });
    renderAt('/bots/bot-1');

    expect(screen.getByTestId('bot-approval')).toBeInTheDocument();
    expect(screen.getByText(/awaiting approval/i)).toBeInTheDocument();
    expect(screen.getByText(/regime shifted bearish/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Approve/i }));
    expect(h.approve).toHaveBeenCalledWith('bot-1');
  });

  test('switches a bot to autonomous from the detail header', () => {
    listData.bots = [bot({ adaptation_mode: 'approval' })];
    listData.count = 1;
    detail = bot({ adaptation_mode: 'approval', plan: PLAN, tranches: [], events: [] });
    renderAt('/bots/bot-1');

    fireEvent.click(screen.getByRole('radio', { name: 'autonomous' }));
    expect(h.setMode).toHaveBeenCalledWith({ botId: 'bot-1', mode: 'autonomous' });
  });
});
