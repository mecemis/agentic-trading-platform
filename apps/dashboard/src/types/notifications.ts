// Payload shape behind the alerts page, as the gateway serves it
// (GET /api/v1/dashboard/notifications). The feed is notification-svc's:
// Alertmanager alerts and operator events, newest first.
import type { DownstreamError } from '@/types/overview';

export const NOTIFICATION_SEVERITIES = ['critical', 'warning', 'info'] as const;
export const NOTIFICATION_SOURCES = ['event', 'alertmanager'] as const;

export interface NotificationItem {
  readonly id: string;
  readonly received_at: string;
  /** "event" (platform event) or "alertmanager" (Prometheus alert). */
  readonly source: string;
  /** "critical", "warning" or "info". */
  readonly severity: string;
  /** Event type, or the alert's name. */
  readonly title: string;
  readonly text: string;
  /** Alertmanager "firing" / "resolved"; null for platform events. */
  readonly status: string | null;
}

export interface NotificationFeed {
  readonly items: readonly NotificationItem[];
  readonly limit: number;
}

export interface DashboardNotifications {
  readonly timestamp: string;
  readonly notifications: NotificationFeed | DownstreamError;
}
