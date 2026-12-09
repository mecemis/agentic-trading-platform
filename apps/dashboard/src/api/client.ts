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
