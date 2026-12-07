// Pure helpers over notification-svc's feed for the alerts page.
import type { NotificationItem } from '@/types/notifications';

const DAY_MS = 24 * 60 * 60 * 1000;

export interface NotificationStats {
  readonly critical24h: number;
  readonly warning24h: number;
  readonly total24h: number;
  /** received_at of the newest item; null for an empty feed. */
  readonly latestAt: string | null;
}

// A type alias (not an interface) so it fits FilterBar's string record.
export type NotificationFilters = {
  readonly severity: string;
  readonly source: string;
};

/** Counts over the last 24 hours; ``items`` are newest first, as served. */
export function notificationStats(items: readonly NotificationItem[], nowMs: number): NotificationStats {
  const recent = items.filter((i) => nowMs - Date.parse(i.received_at) <= DAY_MS);
  return {
    critical24h: recent.filter((i) => i.severity === 'critical').length,
    warning24h: recent.filter((i) => i.severity === 'warning').length,
    total24h: recent.length,
    latestAt: items[0]?.received_at ?? null,
  };
}

export function filterNotifications(
  items: readonly NotificationItem[],
  filters: NotificationFilters,
): NotificationItem[] {
  return items.filter(
    (i) =>
      (filters.severity === '' || i.severity === filters.severity) &&
      (filters.source === '' || i.source === filters.source),
  );
}
