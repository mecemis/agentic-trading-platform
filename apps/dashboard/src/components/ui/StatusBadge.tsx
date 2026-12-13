import clsx from 'clsx';
import { useTranslation } from 'react-i18next';

interface StatusBadgeProps {
  readonly status: string;
  readonly label?: string;
  readonly size?: 'sm' | 'md';
  readonly pulse?: boolean;
}

const STATUS_COLOR_MAP: Record<string, string> = {
  healthy: 'green',
  approved: 'green',
  active: 'green',
  filled: 'green',
  degraded: 'yellow',
  warning: 'yellow',
  pending: 'yellow',
  down: 'red',
  rejected: 'red',
  critical: 'red',
  unknown: 'gray',
  muted: 'gray',
  proposed: 'blue',
  sandbox: 'blue',
  shadow: 'purple',
};

function resolveColor(status: string): string {
  const normalized = status.toLowerCase();
  return STATUS_COLOR_MAP[normalized] ?? 'gray';
}

export function StatusBadge({
  status,
  label,
  size = 'sm',
  pulse = false,
}: StatusBadgeProps) {
  const { t } = useTranslation('common');
  const color = resolveColor(status);
  // Known statuses read in the UI language; anything else shows as it came.
  const displayText = label ?? t(`status.${status.toLowerCase()}`, { defaultValue: status });

  return (
    <span
      className={clsx(
        'status-badge',
        `status-badge--${color}`,
        `status-badge--${size}`,
        pulse && 'status-badge--pulse',
      )}
    >
      <span className="status-badge__dot" />
      {displayText}
    </span>
  );
}
