import type { SystemHealth } from '@/types/overview';
import type { DashboardPortfolio } from '@/types/portfolio';
import type { DashboardRisk } from '@/types/risk';
import type { DashboardStrategies } from '@/types/strategies';
import type { DashboardNotifications } from '@/types/notifications';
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
  readonly parameters: Readonly<Record<string, number>>;
  readonly symbol: string;
  readonly interval: string;
  readonly max_allocation_pct: number;
}

/** A FastAPI ``detail``: a string, or ``{errors: [...]}`` from a checked request. */
function detailText(detail: unknown): string {
  if (detail && typeof detail === "object" && "errors" in detail) {
    const errors = (detail as { errors: unknown }).errors;
    if (Array.isArray(errors)) return errors.map(String).join("; ");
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
    try {
      const body: unknown = await res.json();
      if (body && typeof body === "object" && "detail" in body) {
        detail = detailText((body as { detail: unknown }).detail);
      }
    } catch {
      // non-JSON error body — keep the status line
    }
    throw new Error(`API error: ${detail}`);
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
