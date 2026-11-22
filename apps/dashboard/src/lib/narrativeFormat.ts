// Shared formatting + lifecycle/risk-tier colour mapping for the narrative terminal.

// StatusBadge statuses that already resolve to the right colour (green/yellow/red/blue/gray).
export const LIFECYCLE_STATUS: Record<string, string> = {
  emerging: 'proposed', // blue
  accelerating: 'active', // green
  mania: 'warning', // yellow
  exhaustion: 'critical', // red
  rotation: 'muted', // gray
  dormant: 'unknown', // gray
};

export const TIER_STATUS: Record<string, string> = {
  low: 'approved', // green
  medium: 'warning', // yellow
  high: 'critical', // red
};

// Capital-flow direction -> StatusBadge colour.
export const FLOW_STATUS: Record<string, string> = {
  inflow: 'active', // green
  outflow: 'critical', // red
  neutral: 'unknown', // gray
};

// Raw colours (CSS vars) for bars / heat segments.
export const LIFECYCLE_COLOR: Record<string, string> = {
  emerging: 'var(--color-primary)',
  accelerating: 'var(--color-green)',
  mania: 'var(--color-yellow)',
  exhaustion: 'var(--color-red)',
  rotation: 'var(--text-muted)',
  dormant: 'var(--text-disabled)',
};

export const TIER_COLOR: Record<string, string> = {
  low: 'var(--color-green)',
  medium: 'var(--color-yellow)',
  high: 'var(--color-red)',
};

export const LIFECYCLE_ORDER = ['emerging', 'accelerating', 'mania', 'exhaustion', 'rotation', 'dormant'];

export function fmtUsd(n: number | null | undefined): string {
  if (n == null || n === 0) return '—';
  const a = Math.abs(n);
  if (a >= 1e9) return `$${(n / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `$${(n / 1e6).toFixed(1)}M`;
  if (a >= 1e3) return `$${(n / 1e3).toFixed(0)}K`;
  return `$${n.toFixed(0)}`;
}

export function fmtPct(n: number): string {
  return `${n >= 0 ? '+' : ''}${(n * 100).toFixed(1)}%`;
}

export function pnlClass(n: number): string {
  return n > 0 ? 'text-green' : n < 0 ? 'text-red' : 'text-muted';
}

// Unlock-risk severity colour (matches the backend bands: <0.33 low, <0.66 elevated, else severe).
export function unlockColor(r: number | null | undefined): string {
  if (r == null) return 'var(--text-muted)';
  if (r >= 0.66) return 'var(--color-red)';
  if (r >= 0.33) return 'var(--color-yellow)';
  return 'var(--color-green)';
}
