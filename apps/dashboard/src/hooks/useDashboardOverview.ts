import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';

/**
 * Overview data is polled, not streamed: paper portfolio state changes on
 * fills and 30 s snapshots, so a 10 s poll is fresh enough and needs no
 * extra socket. Live candles keep their own /ws/candles stream.
 */
export const OVERVIEW_POLL_MS = 10_000;

export function useDashboardOverview(environment: string) {
  return useQuery({
    queryKey: ['dashboard-overview', environment],
    queryFn: () => api.getDashboardOverview(environment),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

export function useSystemHealth() {
  return useQuery({
    queryKey: ['system-health'],
    queryFn: () => api.getSystemHealth(),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

/** Portfolio page data, on the same cadence as the overview. */
export function useDashboardPortfolio(environment: string) {
  return useQuery({
    queryKey: ['dashboard-portfolio', environment],
    queryFn: () => api.getDashboardPortfolio(environment),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

/** Risk page data, on the same cadence as the overview. */
export function useDashboardRisk(environment: string) {
  return useQuery({
    queryKey: ['dashboard-risk', environment],
    queryFn: () => api.getDashboardRisk(environment),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

export const AUDIT_EVENT_LIMIT = 100;

/** Newest audit events for the Admin page's audit tab. */
export function useDashboardAudit() {
  return useQuery({
    queryKey: ['dashboard-audit', AUDIT_EVENT_LIMIT],
    queryFn: () => api.getDashboardAudit(AUDIT_EVENT_LIMIT),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

/** Strategies page data, on the same cadence as the overview. */
export function useDashboardStrategies(environment: string) {
  return useQuery({
    queryKey: ['dashboard-strategies', environment],
    queryFn: () => api.getDashboardStrategies(environment),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

/** Alerts page feed, on the same cadence as the overview. */
export function useDashboardNotifications() {
  return useQuery({
    queryKey: ['dashboard-notifications'],
    queryFn: () => api.getDashboardNotifications(),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}

/** Simulated orders the Paper Monitor lists (most recent first). */
export const PAPER_ORDER_LIMIT = 100;

/** Paper Monitor data: the paper book's positions and simulated orders. */
export function useDashboardPaper() {
  return useQuery({
    queryKey: ['dashboard-paper', PAPER_ORDER_LIMIT],
    queryFn: () => api.getDashboardPaper(PAPER_ORDER_LIMIT),
    refetchInterval: OVERVIEW_POLL_MS,
  });
}
