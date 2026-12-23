// notification-svc writes one English line per event and keeps the event type
// as the title. This turns the known shapes into the UI language; anything
// else (Prometheus alerts, new event types) shows as it came.
import type { TFunction } from 'i18next';
import type { NotificationItem } from '@/types/notifications';

type Tr = TFunction<['ops', 'common']>;

export interface NotificationText {
  readonly title: string;
  readonly text: string;
}

const ADMIN_PREFIX = 'audit.admin.';
const NO_TARGET = '-';
const ADMIN_TEXT = /^Admin action \S+ by (\S+) on (.+)$/;
const PROMOTED_TEXT = /^Strategy (\S+) v(\S+) promoted (\S+) → (\S+) by (\S+)$/;
const KILL_TEXT = /^Kill switch (?:ENGAGED|released) \((\S+)\) by (\S+): (.*)$/;

const EVENT_TITLE = {
  'governance.strategy.promoted': 'incidents.event.promoted',
  'gov.kill_switch.engaged': 'incidents.event.killEngaged',
  'gov.kill_switch.released': 'incidents.event.killReleased',
} as const;

type EventTitleKey = (typeof EVENT_TITLE)[keyof typeof EVENT_TITLE];

function stage(t: Tr, value: string): string {
  return t(`common:status.${value.toLowerCase()}`, { defaultValue: value });
}

function title(t: Tr, raw: string): string {
  if (raw.startsWith(ADMIN_PREFIX)) {
    const action = raw.slice(ADMIN_PREFIX.length);
    return t(`incidents.action.${action}`, { defaultValue: action.replace(/_/g, ' ') });
  }
  const key: EventTitleKey | undefined = (EVENT_TITLE as Readonly<Record<string, EventTitleKey>>)[raw];
  return key ? t(key) : raw;
}

function text(t: Tr, raw: string): string {
  const admin = ADMIN_TEXT.exec(raw);
  if (admin) {
    const [, actor, target] = admin;
    return target === NO_TARGET ? actor : t('incidents.msg.admin', { actor, target });
  }
  const promoted = PROMOTED_TEXT.exec(raw);
  if (promoted) {
    const [, id, version, from, to, actor] = promoted;
    return t('incidents.msg.promoted', { id, version, from: stage(t, from), to: stage(t, to), actor });
  }
  const kill = KILL_TEXT.exec(raw);
  if (kill) {
    const [, environment, actor, reason] = kill;
    return t('incidents.msg.kill', { environment, actor, reason });
  }
  return raw;
}

/** The title and message of a notification in the UI language. */
export function describeNotification(t: Tr, item: NotificationItem): NotificationText {
  return { title: title(t, item.title), text: text(t, item.text) };
}
