import type { SystemHealth } from '@/types/overview';
import type {
  AdminActionResponse,
  DashboardOverview,
  PlatformStatusResponse,
} from '@/types/settings';
import type {
  PortfolioSnapshot,
  Position,
  Order,
  Strategy,
  RiskState,
  RiskEvaluation,
  ServiceHealth,
  Alert,
  Incident,
  AuditEntry,
  AllocationState,
  ExposureBreakdown,
  PnlAttribution,
  EquityCurvePoint,
  BacktestResult,
} from '@/types';

const BASE_URL = "/api/v1";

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
        detail = String((body as { detail: unknown }).detail);
      }
    } catch {
      // non-JSON error body — keep the status line
    }
    throw new Error(`API error: ${detail}`);
  }

  return res.json();
}

export const api = {
  // Portfolio
  getPortfolioSnapshot: () => request<PortfolioSnapshot>("/portfolio/snapshot"),
  getPositions: (env?: string) => {
    const qs = env ? `?environment=${env}` : "";
    return request<readonly Position[]>(`/portfolio/positions${qs}`);
  },
  getExposure: () => request<ExposureBreakdown>("/portfolio/exposure"),
  getAllocations: () => request<readonly AllocationState[]>("/portfolio/allocations"),
  getEquityCurve: () => request<readonly EquityCurvePoint[]>("/portfolio/equity-curve"),
  getPnlAttribution: () => request<PnlAttribution>("/portfolio/pnl-attribution"),

  // Strategies
  getStrategies: () => request<readonly Strategy[]>("/strategies"),
  getStrategy: (id: string) => request<Strategy>(`/strategies/${id}`),

  // Orders
  getOrders: (params?: Record<string, string>) => {
    const qs = params ? `?${new URLSearchParams(params)}` : "";
    return request<readonly Order[]>(`/orders${qs}`);
  },

  // Risk
  getRiskState: (env?: string) => {
    const qs = env ? `?environment=${env}` : "";
    return request<RiskState>(`/risk/state${qs}`);
  },
  getRiskEvaluations: () => request<readonly RiskEvaluation[]>("/risk/evaluations"),

  // Services / Health
  getServiceHealth: () => request<readonly ServiceHealth[]>("/health/services"),

  // Alerts & Incidents
  getAlerts: () => request<readonly Alert[]>("/alerts"),
  acknowledgeAlert: (id: string) =>
    request<void>(`/alerts/${id}/acknowledge`, { method: "POST" }),
  getIncidents: () => request<readonly Incident[]>("/incidents"),

  // Audit
  getAuditLog: (params?: Record<string, string>) => {
    const qs = params ? `?${new URLSearchParams(params)}` : "";
    return request<readonly AuditEntry[]>(`/audit${qs}`);
  },

  // Backtests
  getBacktestResults: () => request<readonly BacktestResult[]>("/backtests"),

  // Emergency
  killSwitch: (reason: string) =>
    request<void>("/emergency/kill-switch", {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  forceCloseAll: (reason: string) =>
    request<void>("/emergency/force-close-all", {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  // Admin
  updateRiskParameter: (key: string, value: number) =>
    request<void>("/admin/risk-parameters", {
      method: "PATCH",
      body: JSON.stringify({ key, value }),
    }),

  // LLM research service control (advisory, shadow-only)
  getResearchControl: () => request<ResearchControl>("/admin/research/control"),
  setResearchControl: (body: { enabled?: boolean; model?: string; backend?: string }) =>
    request<ResearchControl>("/admin/research/control", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Overview page — aggregated in the gateway; polled, not streamed
  getSystemHealth: () => request<SystemHealth>("/system/health"),

  // Settings page — live trading guards + platform status (audited admin actions)
  getDashboardOverview: (environment: string) =>
    request<DashboardOverview>(`/dashboard/overview?environment=${encodeURIComponent(environment)}`),
  getPlatformStatus: () => request<PlatformStatusResponse>("/admin/status"),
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
