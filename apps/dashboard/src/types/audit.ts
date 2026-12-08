// Payload behind the Admin page's audit tab, as the gateway serves it
// (GET /api/v1/dashboard/audit). An unreachable audit-svc arrives as a
// DownstreamError.
import type { DownstreamError } from '@/types/overview';

/** audit-svc GET /audit/events: one item. */
export interface AuditEventDto {
  readonly id: number;
  readonly event_id: string;
  readonly event_type: string;
  readonly source: string;
  readonly environment: string;
  readonly trace_id: string | null;
  readonly actor: string | null;
  readonly action: string;
  readonly target: string | null;
  readonly payload: Record<string, unknown>;
  readonly metadata: Record<string, unknown>;
  readonly created_at: string;
}

export interface AuditEventPage {
  readonly items: readonly AuditEventDto[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface DashboardAudit {
  readonly timestamp: string;
  /** Newest first, as audit-svc returns them. */
  readonly events: AuditEventPage | DownstreamError;
}
