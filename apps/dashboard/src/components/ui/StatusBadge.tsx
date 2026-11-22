import clsx from 'clsx';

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
  const color = resolveColor(status);
  const displayText = label ?? status;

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
