// Shared cells + formatters for the equity sector page.
//
// One rule shapes all of them: a relative figure is never rendered as if it
// were an absolute one. Every "+4.4pp" on this page means "against the
// benchmark" (sector) or "against its own sector" (company), and the suffix and
// tooltip say so, because the same number means the opposite thing if the
// reader supplies the wrong baseline.

import { useTranslation } from 'react-i18next';
import type { EquitySector, SectorStance, WindowMap } from '@/types/equitySectors';

/** Rotation bands. Coarse on purpose: 0.5 is "moving with the market". */
export function scoreTone(score: number): string {
  if (score >= 0.68) return '#22c55e';
  if (score >= 0.56) return '#84cc16';
  if (score >= 0.44) return 'var(--text-muted, #94a3b8)';
  if (score >= 0.32) return '#f97316';
  return '#ef4444';
}

export const STANCE_TONE: Record<SectorStance, string> = {
  gaining: '#22c55e',
  early: '#38bdf8',
  crowded: '#f97316',
  fading: '#ef4444',
  neutral: 'var(--text-muted, #94a3b8)',
};

export function pp(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
}

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value.toFixed(digits)}%`;
}

export function compactUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e12) return `$${(value / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `$${(value / 1e9).toFixed(1)}B`;
  if (abs >= 1e6) return `$${(value / 1e6).toFixed(0)}M`;
  return `$${value.toFixed(0)}`;
}

/** A relative figure, coloured by sign. Never shown without its "pp" unit. */
export function RelativeCell({ value }: { readonly value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="text-muted">—</span>;
  return <span className={value >= 0 ? 'text-green' : 'text-red'}>{pp(value)}pp</span>;
}

/**
 * Breadth, or an explicit absence for themes.
 *
 * A theme ETF's holdings are a manager's selection rather than a population, so
 * a breadth number there would describe the manager. Rendering a dash with the
 * reason attached is the honest version.
 */
export function BreadthCell({ sector }: { readonly sector: EquitySector }) {
  const { t } = useTranslation('equity');
  if (sector.is_theme) {
    return (
      <span className="text-muted" title={t('board.breadthThemeHint')}>
        {t('board.notApplicable')}
      </span>
    );
  }
  if (sector.breadth === null) {
    return (
      <span className="text-muted" title={t('board.breadthMissingHint')}>
        —
      </span>
    );
  }
  const share = Math.round(sector.breadth * 100);
  return (
    <span title={t('board.breadthHint', { share, members: sector.members })}>
      <span className={share >= 60 ? 'text-green' : share <= 40 ? 'text-red' : ''}>{share}%</span>{' '}
      <span className="text-muted">/ {sector.members}</span>
    </span>
  );
}

/** Trend as two words rather than two booleans the reader has to decode. */
export function TrendCell({ fast, slow }: { readonly fast: boolean | null; readonly slow: boolean | null }) {
  const { t } = useTranslation('equity');
  if (fast === null && slow === null) return <span className="text-muted">—</span>;
  const key = fast && slow ? 'up' : !fast && !slow ? 'down' : 'mixed';
  return <span className={key === 'up' ? 'text-green' : key === 'down' ? 'text-red' : ''}>{t(`board.trend.${key}`)}</span>;
}

export function windowValue(map: WindowMap, key: '1m' | '3m' | '6m' | '12m'): number | null {
  const value = map[key];
  return value === undefined ? null : value;
}
