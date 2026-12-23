import { afterEach, beforeEach, describe, expect, test } from 'vitest';
import i18n from '@/i18n';
import { describeNotification } from './notificationText';
import type { NotificationItem } from '@/types/notifications';

function item(title: string, text: string): NotificationItem {
  return { id: '1', received_at: '2026-12-23T12:00:00Z', source: 'event', severity: 'info', title, text, status: null };
}

type Tr = Parameters<typeof describeNotification>[0];
const tr = (): Tr => i18n.getFixedT('tr', ['ops', 'common']) as unknown as Tr;

beforeEach(async () => {
  await i18n.loadLanguages('tr');
});

afterEach(async () => {
  await i18n.changeLanguage('en');
});

describe('describeNotification', () => {
  test('an admin action reads as what happened, by whom, on what', () => {
    const out = describeNotification(
      tr(),
      item('audit.admin.strategy_retired', 'Admin action strategy_retired by operator on skip-gates-check-v1'),
    );
    expect(out).toEqual({ title: 'Strateji emekliye ayrıldı', text: 'operator · skip-gates-check-v1' });
  });

  test('a promotion names the strategy and both stages in the UI language', () => {
    const out = describeNotification(
      tr(),
      item('governance.strategy.promoted', 'Strategy close-check-v1 v1.0.0 promoted approved → retired by operator'),
    );
    expect(out).toEqual({
      title: 'Strateji aşaması değişti',
      text: 'close-check-v1 v1.0.0: onaylandı → emekliye ayrıldı · operator',
    });
  });

  test('an action without a target leaves the target out', () => {
    const out = describeNotification(
      tr(),
      item('audit.admin.risk_multiplier_set', 'Admin action risk_multiplier_set by operator on -'),
    );
    expect(out.text).toBe('operator');
  });

  test('an event it does not know shows as it came', () => {
    const raw = item('HighErrorRate', 'error rate above 5% on gateway');
    expect(describeNotification(tr(), raw)).toEqual({ title: 'HighErrorRate', text: 'error rate above 5% on gateway' });
  });
});
