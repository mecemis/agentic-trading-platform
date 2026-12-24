import { ApiError } from '@/api/errors';
import type { GateStep, GateValues, PromotionGatesView } from '@/api/gates';
import type { SystemHealth } from '@/types/overview';
import type { DashboardPortfolio } from '@/types/portfolio';
import type { DashboardRisk } from '@/types/risk';
import type { DashboardStrategies } from '@/types/strategies';
import type { DashboardNotifications } from '@/types/notifications';
import type { AnalysisBackends } from '@/types/narrative';
import type {
  AdminActionResponse,
  DashboardOverview,
  PlatformStatusResponse,
} from '@/types/settings';
import type { DashboardPaper } from '@/types/paper';
import type { DashboardAudit } from '@/types/audit';

const BASE_URL = "/api/v1";

/** The operator the gateway attributes admin actions to (API_GATEWAY_OPERATOR_NAME). */
export interface OperatorInfo {
  readonly name: string;
}

export interface ResearchBackendInfo {
  readonly models: readonly string[];
  readonly default_model: string;
}

export interface ResearchControl {
  readonly enabled: boolean;
  readonly model: string;
  readonly backend: string;
  readonly allowed_models: readonly string[];
  readonly allowed_backends: readonly string[];
  readonly backends: Readonly<Record<string, ResearchBackendInfo>>;
}

/** Every AI job that can have its own source and model (llm-research-svc ``task_llm.TASKS``). */
export const AI_TASKS = [
  'classify',
  'news_analysis',
  'news_synthesis',
  'market_analysis',
  'narrative_analysis',
  'squeeze_analysis',
  'strategy_draft',
  'advisor',
] as const;

export type AiTask = (typeof AI_TASKS)[number];

/** One AI job: its own pick (null = the general choice) and what it runs on now. */
export interface AiTaskRow {
  readonly task: AiTask;
  readonly backend: string | null;
  readonly model: string | null;
  readonly effective_backend: string;
  readonly effective_model: string;
}

export interface AiTasksResponse {
  readonly tasks: readonly AiTaskRow[];
}

/** An OpenAI-compatible API the operator added. The key is never sent here. */
export interface LlmSource {
  readonly name: string;
  readonly base_url: string;
  readonly models: readonly string[];
  readonly structured_output: LlmSourceOutputMode;
  /** Environment variable the research service reads this source's key from. */
  readonly key_env: string;
  readonly key_set: boolean;
}

export type LlmSourceOutputMode = 'json_schema' | 'prompt';

export interface LlmSourcesResponse {
  readonly sources: readonly LlmSource[];
  readonly key_env_prefix: string;
}

export interface LlmSourceInput {
  readonly base_url: string;
  readonly models: readonly string[];
  readonly structured_output: LlmSourceOutputMode;
}

/** One knob of a strategy family, with the bounds the gateway enforces. */
export interface StrategyParameterSpec {
  readonly name: string;
  readonly min: number;
  readonly max: number;
  readonly step: number;
  readonly default: number;
  readonly integer: boolean;
  readonly description: string;
}

/** A strategy family a user may create from the dashboard. */
export interface StrategyTemplate {
  readonly family: string;
  readonly label: string;
  readonly description: string;
  readonly parameters: readonly StrategyParameterSpec[];
  readonly regimes: readonly string[];
  readonly default_interval: string;
  /** Built from a description (the rules family): not offered in the slider form. */
  readonly described?: boolean;
}

export interface StrategyTemplatesResponse {
  readonly templates: readonly StrategyTemplate[];
  readonly intervals: readonly string[];
  readonly max_allocation_pct: number;
}

/** A new strategy; it is created at the proposed stage. */
export interface NewStrategyInput {
  readonly strategy_id: string;
  readonly name: string;
  readonly family: string;
  readonly parameters: Readonly<Record<string, unknown>>;
  /** For a drafted strategy: the user's own text the rules came from. */
  readonly description?: string;
  /** For a drafted strategy: ``<backend>/<model>``; the gateway records it as ``llm-draft:...``. */
  readonly drafted_by?: string;
  readonly symbol: string;
  readonly interval: string;
  readonly max_allocation_pct: number;
}

/** What ``POST /strategies/draft`` sends: a description and what the user already picked. */
export interface StrategyDraftInput {
  readonly text: string;
  readonly language: 'en' | 'tr';
  readonly symbol?: string;
  readonly interval?: string;
  readonly backend?: string;
  readonly model?: string;
}

/** A model's rules draft for review; nothing is stored until the user adds it. */
export interface StrategyDraftResult {
  readonly ok: boolean;
  readonly draft: {
    readonly name: string;
    readonly symbol: string;
    readonly interval: string;
    readonly parameters: Readonly<Record<string, unknown>>;
  } | null;
  readonly lines: readonly string[];
  readonly assumptions: readonly string[];
  readonly unsupported: readonly string[];
  readonly problems: readonly string[];
  readonly backend: string;
  readonly model: string;
  readonly cost_usd: number;
}

/** One gate's outcome on a stage's evidence. */
export interface PromotionGate {
  readonly gate: string;
  readonly passed: boolean;
  readonly reason: string | null;
}

/** The backtest run a stage was granted on, and its gates. */
export interface PromotionEvidence {
  readonly stage: string;
  readonly job_id: string | null;
  readonly created_at: string;
  /** Runs of the family the deflated Sharpe ratio was computed against. */
  readonly dsr_cohort: number | null;
  /** The approval was started without the gates: no run, no gates. */
  readonly gates_skipped: boolean;
  readonly gates: readonly PromotionGate[];
}


/** One bar the paper runner decided for an approved strategy, with the risk gate's verdict. */
export interface RunnerDecision {
  readonly strategy_id: string;
  readonly bar_open_time: string;
  readonly action: "open" | "close" | "hold";
  readonly direction: string | null;
  readonly reason: string;
  readonly intent_id: string | null;
  /** approved / rejected / modified, or not_sent; null for a hold. */
  readonly verdict: string | null;
  readonly detail: string | null;
}

/** The runner's answer to a manual close: the risk gate's verdict, and whether the strategy was paused. */
export interface ClosePositionResult {
  readonly verdict: string;
  readonly detail: string | null;
  readonly intent_id: string | null;
  readonly paused: boolean;
}

export interface RunnerDecisionsResponse {
  readonly decisions: readonly RunnerDecision[];
}

/** A strategy's stage as promotion-svc records it, and what comes next. */
export interface PromotionState {
  readonly strategy_id: string;
  readonly family: string;
  readonly stage: string;
  readonly registry_stage: string;
  readonly in_sync: boolean;
  /** null once nothing further is reachable on paper. */
  readonly next_stage: string | null;
  readonly needs_approval: boolean;
  readonly candidate_id: string | null;
  readonly approved_by: string | null;
  readonly approved_at: string | null;
  /** Approved by skipping the gates; the page marks it. */
  readonly gates_skipped: boolean;
  readonly evidence: readonly PromotionEvidence[];
}

/** The first non-empty list among ``keys`` in a ``detail`` object. */
function detailList(detail: object, keys: readonly string[]): readonly string[] | null {
  for (const key of keys) {
    const value = (detail as Record<string, unknown>)[key];
    if (Array.isArray(value) && value.length > 0) return value.map(String);
  }
  return null;
}

/**
 * A FastAPI ``detail``: a string; ``{errors: [...]}`` from a checked request;
 * or promotion-svc's ``{reason, problems}`` / ``{reason, blocking, failures}``.
 */
function detailText(detail: unknown): string {
  if (detail && typeof detail === "object") {
    const list = detailList(detail, ["errors", "problems"]);
    if (list) return list.join("; ");
    const reason = (detail as { reason?: unknown }).reason;
    const failures = detailList(detail, ["failures"]);
    if (typeof reason === "string") return failures ? [reason, ...failures].join("; ") : reason;
  }
  return typeof detail === "string" ? detail : JSON.stringify(detail);
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
    },
    ...options,
  });

  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    let body: unknown = null;
    try {
      const parsed: unknown = await res.json();
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        body = (parsed as { detail: unknown }).detail;
        detail = detailText(body);
      }
    } catch {
      // non-JSON error body — keep the status line
    }
    throw new ApiError(`API error: ${detail}`, res.status, body);
  }

  return res.json();
}

export const api = {
  // LLM research service control (advisory, shadow-only)
  getResearchControl: () => request<ResearchControl>("/admin/research/control"),
  setResearchControl: (body: { enabled?: boolean; model?: string; backend?: string }) =>
    request<ResearchControl>("/admin/research/control", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Operator-added LLM sources (OpenAI-compatible APIs; keys stay in the service env)
  getAiTasks: () => request<AiTasksResponse>("/admin/research/tasks"),
  setAiTask: (task: AiTask, body: { backend: string | null; model: string | null }) =>
    request<AiTasksResponse>(`/admin/research/tasks/${encodeURIComponent(task)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  getLlmSources: () => request<LlmSourcesResponse>("/admin/research/sources"),
  putLlmSource: (name: string, body: LlmSourceInput) =>
    request<LlmSourcesResponse>(`/admin/research/sources/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteLlmSource: (name: string) =>
    request<LlmSourcesResponse>(`/admin/research/sources/${encodeURIComponent(name)}`, { method: "DELETE" }),

  // Strategies page — create a strategy from a family template (lands at proposed)
  getStrategyTemplates: () => request<StrategyTemplatesResponse>("/strategies/templates"),
  createStrategy: (body: NewStrategyInput) =>
    request<{ readonly strategy_id: string }>("/strategies", { method: "POST", body: JSON.stringify(body) }),
  /** Sources and models the draft form may pick, starting from the strategy-draft job's own. */
  getDraftBackends: () => request<AnalysisBackends>("/strategies/draft/backends"),
  draftStrategy: (body: StrategyDraftInput) =>
    request<StrategyDraftResult>("/strategies/draft", { method: "POST", body: JSON.stringify(body) }),
  getPromotion: (strategyId: string) =>
    request<PromotionState>(`/strategies/${encodeURIComponent(strategyId)}/promotion`),
  advanceStrategy: (strategyId: string, jobId: string) =>
    request<PromotionState>(`/strategies/${encodeURIComponent(strategyId)}/advance`, {
      method: "POST",
      body: JSON.stringify({ job_id: jobId }),
    }),
  retireStrategy: (strategyId: string) =>
    request<AdminActionResponse>(`/admin/retire-strategy/${encodeURIComponent(strategyId)}`, { method: "POST" }),
  closePosition: (strategyId: string, symbol: string, pauseStrategy: boolean) =>
    request<ClosePositionResult>(`/strategies/${encodeURIComponent(strategyId)}/close-position`, {
      method: "POST",
      body: JSON.stringify({ symbol, pause_strategy: pauseStrategy }),
    }),
  resetPaper: () =>
    request<AdminActionResponse>("/admin/reset-paper", { method: "POST", body: JSON.stringify({ environment: "paper" }) }),
  pauseStrategy: (strategyId: string) =>
    request<AdminActionResponse>(`/admin/pause-strategy/${encodeURIComponent(strategyId)}`, { method: "POST" }),
  resumeStrategy: (strategyId: string) =>
    request<AdminActionResponse>(`/admin/resume-strategy/${encodeURIComponent(strategyId)}`, { method: "POST" }),
  getRunnerDecisions: (strategyId: string) =>
    request<RunnerDecisionsResponse>(`/strategies/${encodeURIComponent(strategyId)}/runner`),
  skipGates: (strategyId: string, note?: string) =>
    request<PromotionState>(`/strategies/${encodeURIComponent(strategyId)}/skip-gates`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null }),
    }),
  getPromotionGates: () => request<PromotionGatesView>("/admin/promotion-gates"),
  savePromotionGates: (stage: GateStep, values: GateValues) =>
    request<PromotionGatesView>(`/admin/promotion-gates/${stage}`, { method: "PUT", body: JSON.stringify(values) }),
  resetPromotionGates: (stage: GateStep) =>
    request<PromotionGatesView>(`/admin/promotion-gates/${stage}`, { method: "DELETE" }),
  approveStrategy: (strategyId: string, jobId: string, note: string) =>
    request<PromotionState>(`/strategies/${encodeURIComponent(strategyId)}/approve`, {
      method: "POST",
      body: JSON.stringify({ job_id: jobId, note }),
    }),

  // Overview page — aggregated in the gateway; polled, not streamed
  getSystemHealth: () => request<SystemHealth>("/system/health"),

  // Settings page — live trading guards + platform status (audited admin actions)
  getDashboardOverview: (environment: string) =>
    request<DashboardOverview>(`/dashboard/overview?environment=${encodeURIComponent(environment)}`),
  getDashboardPortfolio: (environment: string) =>
    request<DashboardPortfolio>(`/dashboard/portfolio?environment=${encodeURIComponent(environment)}`),
  getDashboardNotifications: () => request<DashboardNotifications>('/dashboard/notifications'),
  getDashboardStrategies: (environment: string) =>
    request<DashboardStrategies>(`/dashboard/strategies?environment=${encodeURIComponent(environment)}`),
  getDashboardPaper: (orderLimit: number) => request<DashboardPaper>(`/dashboard/paper?limit=${orderLimit}`),
  getDashboardRisk: (environment: string) =>
    request<DashboardRisk>(`/dashboard/risk?environment=${encodeURIComponent(environment)}`),
  getDashboardAudit: (limit: number) => request<DashboardAudit>(`/dashboard/audit?limit=${limit}`),
  activateKillSwitch: (reason: string, environment: string) =>
    request<AdminActionResponse>("/admin/kill-switch", {
      method: "POST",
      body: JSON.stringify({ reason, environment }),
    }),
  deactivateKillSwitch: (environment: string) =>
    request<AdminActionResponse>("/admin/kill-switch", {
      method: "DELETE",
      body: JSON.stringify({ environment }),
    }),
  getPlatformStatus: () => request<PlatformStatusResponse>("/admin/status"),
  getOperator: () => request<OperatorInfo>("/admin/operator"),
  setMaintenanceMode: (active: boolean, environment: string) =>
    request<AdminActionResponse>("/admin/maintenance", {
      method: "POST",
      body: JSON.stringify({ active, environment }),
    }),
  setRiskMultiplier: (multiplier: number, environment: string) =>
    request<AdminActionResponse>("/admin/risk-multiplier", {
      method: "PUT",
      body: JSON.stringify({ multiplier, environment }),
    }),
  disableSymbol: (symbol: string, environment: string) =>
    request<AdminActionResponse>("/admin/disable-symbol", {
      method: "POST",
      body: JSON.stringify({ symbol, environment }),
    }),
  enableSymbol: (symbol: string, environment: string) =>
    request<AdminActionResponse>("/admin/disable-symbol", {
      method: "DELETE",
      body: JSON.stringify({ symbol, environment }),
    }),
};

export type { GateKey, GateStep, GateValues, PromotionGatesView } from '@/api/gates';
