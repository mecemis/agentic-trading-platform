// Chart-bot API clients.
// Plan proposals go to llm-research-svc (`/api/v1/bot-plans/*`); bot
// lifecycle + previews go to chart-bot-svc (`/api/v1/chart-bots/*`).
// Both are proxied by the api-gateway (dev: vite proxies /api → :8016).

import { currentLocale } from '@/i18n';
import type {
  AdaptationMode,
  BotListResponse,
  BotPlanCatalog,
  BotPlanProposal,
  BotPreviewResponse,
  BotRiskProfile,
  BotTemplate,
  BotTradePlan,
  BotView,
} from '@/types/chartBots';

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body: unknown = await res.json();
      if (body && typeof body === 'object' && 'detail' in body) {
        const raw = (body as { detail: unknown }).detail;
        detail = typeof raw === 'string' ? raw : JSON.stringify(raw);
      }
    } catch {
      // non-JSON error body — keep the status line
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export interface ProposePlanParams {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly template: BotTemplate;
  readonly riskProfile: BotRiskProfile;
  readonly backend?: string;
  /** Cached dashboard AI reads forwarded as extra evidence (never re-run). */
  readonly technical?: object | null;
  readonly news?: object | null;
  readonly fused?: object | null;
}

export type AutoProposeParams = Omit<ProposePlanParams, 'template'>;

export const botPlansApi = {
  getCatalog: () => request<BotPlanCatalog>('/api/v1/bot-plans/catalog'),
  propose: ({ symbol, exchange, interval, template, riskProfile, backend, technical, news, fused }: ProposePlanParams) =>
    request<BotPlanProposal>(`/api/v1/bot-plans/${encodeURIComponent(symbol)}/propose`, {
      method: 'POST',
      body: JSON.stringify({
        requested_by: 'operator',
        exchange,
        interval,
        template,
        risk_profile: riskProfile,
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
        technical: technical ?? null,
        news: news ?? null,
        fused: fused ?? null,
      }),
    }),
  // AI-decides: the backend picks the template, then proposes a plan for it.
  autoPropose: ({ symbol, exchange, interval, riskProfile, backend, technical, news, fused }: AutoProposeParams) =>
    request<BotPlanProposal>(`/api/v1/bot-plans/${encodeURIComponent(symbol)}/auto`, {
      method: 'POST',
      body: JSON.stringify({
        requested_by: 'operator',
        exchange,
        interval,
        risk_profile: riskProfile,
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
        technical: technical ?? null,
        news: news ?? null,
        fused: fused ?? null,
      }),
    }),
};

export interface CreateBotParams {
  readonly proposal: BotPlanProposal;
  readonly capitalQuote: number;
  readonly adaptationMode?: AdaptationMode;
}

export interface PreviewParams {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly template: BotTemplate;
  readonly plan: BotTradePlan;
  readonly capitalQuote: number;
  readonly lookbackDays?: number;
}

export const chartBotsApi = {
  list: (symbol?: string) =>
    request<BotListResponse>(`/api/v1/chart-bots${symbol !== undefined ? `?symbol=${encodeURIComponent(symbol)}` : ''}`),
  get: (botId: string) => request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}`),
  create: ({ proposal, capitalQuote, adaptationMode }: CreateBotParams) =>
    request<BotView>('/api/v1/chart-bots', {
      method: 'POST',
      body: JSON.stringify({
        symbol: proposal.symbol,
        exchange: proposal.exchange,
        template: proposal.template,
        risk_profile: proposal.risk_profile,
        interval: proposal.interval,
        capital_quote: capitalQuote,
        plan: proposal.plan,
        envelope: proposal.envelope,
        source: proposal.source,
        provenance: {
          backend: proposal.backend,
          model: proposal.model,
          prompt_version: proposal.prompt_version,
          snapshot_generated_at: proposal.snapshot_generated_at,
          last_close: proposal.last_close,
        },
        requested_by: 'operator',
        ...(adaptationMode !== undefined ? { adaptation_mode: adaptationMode } : {}),
      }),
    }),
  preview: ({ symbol, exchange, interval, template, plan, capitalQuote, lookbackDays }: PreviewParams) =>
    request<BotPreviewResponse>('/api/v1/chart-bots/preview', {
      method: 'POST',
      body: JSON.stringify({
        symbol,
        exchange,
        interval,
        template,
        plan,
        capital_quote: capitalQuote,
        ...(lookbackDays !== undefined ? { lookback_days: lookbackDays } : {}),
      }),
    }),
  activate: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/activate`, { method: 'POST' }),
  pause: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/pause`, { method: 'POST' }),
  resume: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/resume`, { method: 'POST' }),
  stop: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/stop`, { method: 'POST' }),
  archive: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/archive`, { method: 'POST' }),
  setAdaptationMode: (botId: string, mode: AdaptationMode) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/adaptation-mode`, {
      method: 'POST',
      body: JSON.stringify({ mode }),
    }),
  approveAdaptation: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/adaptation/approve`, { method: 'POST' }),
  rejectAdaptation: (botId: string) =>
    request<BotView>(`/api/v1/chart-bots/${encodeURIComponent(botId)}/adaptation/reject`, { method: 'POST' }),
};
