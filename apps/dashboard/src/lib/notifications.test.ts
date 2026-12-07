import { describe, expect, test } from 'vitest';
import { filterNotifications, notificationStats } from './notifications';
import type { NotificationItem } from '@/types/notifications';

const NOW = Date.parse('2026-12-07T12:00:00Z');

function item(id: string, severity: string, receivedAt: string, source = 'event'): NotificationItem {
  return { id, received_at: receivedAt, source, severity, title: 't', text: 'x', status: null };
}

// Newest first, as the feed returns them.
const items = [
  item('a', 'critical', '2026-12-07T11:00:00+00:00', 'alertmanager'),
  item('b', 'warning', '2026-12-07T08:00:00+00:00'),
  item('c', 'info', '2026-12-07T01:00:00+00:00'),
  item('d', 'critical', '2026-12-05T12:00:00+00:00'),
];

describe('notificationStats', () => {
  test('counts the last 24 hours by severity and finds the latest', () => {
    expect(notificationStats(items, NOW)).toEqual({
      critical24h: 1,
      warning24h: 1,
      total24h: 3,
      latestAt: '2026-12-07T11:00:00+00:00',
    });
  });

  test('an empty feed has no latest notification', () => {
    expect(notificationStats([], NOW)).toEqual({ critical24h: 0, warning24h: 0, total24h: 0, latestAt: null });
  });
});

describe('filterNotifications', () => {
  test('empty filters keep everything; set filters combine', () => {
    expect(filterNotifications(items, { severity: '', source: '' })).toHaveLength(4);
    expect(filterNotifications(items, { severity: 'critical', source: '' }).map((i) => i.id)).toEqual(['a', 'd']);
    expect(filterNotifications(items, { severity: 'critical', source: 'event' }).map((i) => i.id)).toEqual(['d']);
  });
});
