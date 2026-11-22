// Cell renderers for the ranked squeeze table.
//
// Split out of the page because the same cells are now rendered under two
// different column sets (crypto and US equities) and the page had grown past
// the point where the table's rules were findable inside it.
//
// The rules themselves are unchanged and are the reason these are components
// rather than format calls: a probability never renders without its base rate,
// a magnitude never renders without its direction, and an AI number never
// renders without being labelled as one.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { watchlistApi } from '@/api/watchlist';
import type { SqueezeVerdict } from '@/lib/squeezeVerdicts';
import type {
  SqueezeBand,
  SqueezeDirection,
  SqueezeExpectedMove,
  SqueezeMoveStatus,
  SqueezePlan,
  SqueezeRow,
  SqueezeTape,
} from '@/types/squeeze';

// Bands are coarse on purpose — the underlying evidence does not support finer
// discrimination, and a continuous 0-100 gauge would imply precision we do not
// have. Colour follows the same restraint: quiet is unstyled, not green, because
// "no squeeze" is the normal state rather than a positive finding.
export const BAND_TONE: Record<SqueezeBand, string> = {
  extreme: '#ef4444',
  elevated: '#f97316',
  building: '#eab308',
  quiet: 'var(--text-muted, #94a3b8)',
};

/** A move that has already happened is a warning, not a promotion. */
const MOVE_TONE: Record<SqueezeMoveStatus, string> = {
  not_started: 'var(--text-muted, #94a3b8)',
  starting: '#eab308',
  underway: '#f97316',
  fired: '#ef4444',
  faded: 'var(--text-muted, #94a3b8)',
};

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

export function num(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toFixed(digits);
}

/**
 * A level price at the precision the symbol actually needs, and no more.
 *
 * `formatPrice` pads to a fixed decimal count, which writes an 850-dollar
 * asset as "850.0500". Four columns of these side by side is what pushed the
 * level plan off the right edge of the table — and the two trailing zeros were
 * never information. Trailing zeros are trimmed; the significant digits are
 * untouched.
 */
export function levelPrice(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  // The 100 band exists because entry and target sit in one cell: a real close
  // of 850.05 beside a derived target of 920.8592 reads as two different
  // instruments. Above 100 nobody quotes more than cents, so both land on 2.
  const decimals = abs >= 100 ? 2 : abs >= 1 ? 4 : 6;
  const trimmed = Number(value.toFixed(decimals));
  return trimmed.toLocaleString('en-US', { maximumFractionDigits: decimals });
}

/**
 * The same precision `levelPrice` renders, as a plain machine-readable decimal.
 *
 * Separate from `levelPrice` because that one localises — under a Turkish
 * locale it produces "0,02817", which is not a legal form value. And separate
 * from the raw float because that produces "0.03495876" where the note beside
 * it says "0.034959": the operator would be staring at two spellings of one
 * level and reasonably wonder which one the order carries.
 */
export function levelValue(value: number): string {
  const abs = Math.abs(value);
  const decimals = abs >= 100 ? 2 : abs >= 1 ? 4 : 6;
  return String(Number(value.toFixed(decimals)));
}

export function compactUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e9) return `$${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `$${(value / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `$${(value / 1e3).toFixed(0)}K`;
  return `$${value.toFixed(0)}`;
}

export function feature(row: SqueezeRow, key: string): number | undefined {
  return row.evidence?.features?.[key];
}

/**
 * Conditional move size: the qualifying threshold, then the typical excursion.
 *
 * Rendered as "≥X% · typical Y%" rather than a single number because the two say
 * different things — X is the definition of an event on this symbol (arithmetic
 * from its own ATR), Y is the measured median given one fired. Collapsing them
 * into one figure would present the mechanical floor as a finding.
 *
 * The direction arrow is not decoration. This column reads as a price
 * expectation at a glance, and on the long tab that expectation points DOWN;
 * an unsigned percentage beside a "long flush" heading is exactly the kind of
 * thing that gets misread in a hurry.
 */
export function ExpectedMoveCell({
  move,
  direction,
}: {
  readonly move: SqueezeExpectedMove | undefined;
  readonly direction: SqueezeDirection;
}) {
  const { t } = useTranslation('squeeze');
  if (!move) return <span className="text-muted">—</span>;
  return (
    <span
      className="squeeze-stack"
      title={t('expectedMove.hint', {
        low: move.low_pct.toFixed(1),
        high: move.high_pct.toFixed(1),
        quiet: move.quiet_pct.toFixed(1),
        n: move.sample_size,
      })}
    >
      <span className="squeeze-stack__lead">
        <span className="text-muted">{direction === 'short' ? '▲' : '▼'}</span>{' '}
        <strong>{move.typical_pct.toFixed(1)}%</strong>
        {/* Only the typical/range are extrapolated — the threshold is arithmetic
            on this symbol's own ATR and stays exact. */}
        {move.extrapolated && (
          <sup className="text-muted" title={move.extrapolation_note ?? t('expectedMove.extrapolatedHint')}>
            {' '}
            {t('probability.extrapolated')}
          </sup>
        )}
      </span>
      {/* The threshold used to sit here as a bare "≥5.9%" beside a bare "8.3%",
          which gave the reader two numbers and no way to tell them apart. It is
          the DEFINITION of an event on this symbol, not a smaller forecast, so
          it now says which of the two it is. */}
      <span className="squeeze-stack__sub">{t('expectedMove.thresholdInline', { pct: move.threshold_pct.toFixed(1) })}</span>
    </span>
  );
}

/**
 * A probability is never rendered alone — it always travels with the base rate
 * and the resulting lift. On its own "4.3%" invites the reader to supply their
 * own prior; against a base rate of 8.4% it correctly reads as *less* likely
 * than usual, which is the opposite conclusion.
 */
export function ProbabilityCell({
  row,
  baseRate,
}: {
  readonly row: SqueezeRow;
  readonly baseRate: number | null;
}) {
  const { t } = useTranslation('squeeze');
  if (!row.calibrated || row.p_squeeze_24h === null) {
    return (
      <span className="text-muted" title={t('probability.uncalibratedHint')}>
        {t('probability.uncalibrated')}
      </span>
    );
  }
  const lift = baseRate && baseRate > 0 ? row.p_squeeze_24h / baseRate : null;
  return (
    <span className="squeeze-stack">
      <span className="squeeze-stack__lead">
        <strong>{pct(row.p_squeeze_24h)}</strong>
        {row.extrapolated && (
          <sup className="text-muted" title={t('probability.extrapolatedHint')}>
            {' '}
            {t('probability.extrapolated')}
          </sup>
        )}
      </span>
      {/* A bare "3.7x" beside a bare "31.2%" is two numbers and no relation.
          The lift only means anything as "N times the base rate", so it says so. */}
      {lift !== null && (
        <span
          className={`squeeze-stack__sub ${lift < 1 ? 'text-muted' : 'text-red'}`}
          title={lift < 1 ? t('probability.belowBase') : t('probability.vsBase', { base: pct(baseRate) })}
        >
          {t('probability.liftInline', { lift: lift.toFixed(1) })}
        </span>
      )}
    </span>
  );
}

/**
 * How much of the qualifying move has already happened, and on what volume.
 *
 * The status word carries the meaning and the percentage supports it, not the
 * other way round: "underway · 62%" says the setup is late, which is the thing
 * a reader scanning a probability column will otherwise miss entirely.
 */
export function TapeCell({
  tape,
  direction,
}: {
  readonly tape: SqueezeTape | undefined;
  readonly direction: SqueezeDirection;
}) {
  const { t } = useTranslation('squeeze');
  if (!tape) return <span className="text-muted">—</span>;
  const arrow = direction === 'short' ? '▲' : '▼';
  return (
    <span
      className="squeeze-stack"
      title={t('move.hint', {
        excursion: num(tape.excursion_pct, 1),
        retained: num(tape.retained_pct, 1),
        threshold: num(tape.threshold_pct, 1),
        progress: tape.progress === null ? '—' : Math.round(tape.progress * 100),
        bars: tape.anchor_bars,
        volume: num(tape.volume_ratio, 1),
      })}
    >
      {/* The status word alone said a move happened but never how big it was,
          and "154% of the threshold" is only a size to a reader willing to do
          the multiplication. The actual travel goes on the row, in the same
          units and with the same arrow as the expected-move column beside it —
          so "already fired 9.1%" can be read straight against "typical 8.3%",
          which is the comparison that says the setup is spent. */}
      <span className="squeeze-stack__lead" style={{ color: MOVE_TONE[tape.status] }}>
        {t(`move.${tape.status}`)}
        {tape.excursion_pct !== null && (
          <>
            {' '}
            <span className="text-muted">{arrow}</span>
            {tape.excursion_pct.toFixed(1)}%
          </>
        )}
      </span>
      {/* The peak is not what is still on the table. A spike that gave itself
          back has a large excursion and a small retained move, and that gap is
          exactly what separates "fired" from "faded" — so both travel together
          or neither is trustworthy. */}
      <span className="squeeze-stack__sub">
        {tape.retained_pct !== null && t('move.retainedInline', { pct: tape.retained_pct.toFixed(1) })}
        {tape.retained_pct !== null && tape.volume_ratio !== null && tape.volume_ratio >= 1.5 && ' · '}
        {tape.volume_ratio !== null &&
          tape.volume_ratio >= 1.5 &&
          t('move.volumeInline', { ratio: tape.volume_ratio.toFixed(1) })}
      </span>
    </span>
  );
}

/**
 * Entry, stop and the nearest target as prices — the measured level plan.
 *
 * Rendered as three labelled prices rather than a range because they are three
 * different kinds of statement: the entry is where the study said to be
 * positioned from, the stop is a structural level with a measured noise floor
 * under it, and the target is the conditional median. A reader who sees only a
 * band cannot tell which number is which, and the stop is the one that has to
 * be unmistakable.
 *
 * The reward-to-risk is deliberately NOT emphasised. It is arithmetic on the
 * three levels, not evidence of an edge — every exit rule tested on this signal
 * lost net of costs — so it sits in the tooltip with that finding attached.
 */
export function PlanCell({ plan }: { readonly plan: SqueezePlan | null | undefined }) {
  const { t } = useTranslation('squeeze');
  if (!plan) return <span className="text-muted">—</span>;
  const target = plan.targets[1] ?? plan.targets[0];
  return (
    <span
      className="squeeze-stack squeeze-plan"
      title={t('plan.hint', {
        entry: levelPrice(plan.entry.price),
        stop: levelPrice(plan.stop.price),
        stopPct: plan.stop.pct_from_entry.toFixed(1),
        stopAtr: num(plan.stop_atr_multiple, 1),
        targets: plan.targets.map((level) => levelPrice(level.price)).join(' / '),
        rr: num(plan.risk_reward, 1),
        stopBasis: t(`plan.basis.${plan.stop.basis}`),
      })}
    >
      {/* Entry and target on the lead line because they are the same trade read
          left to right; the stop gets its own line so it is never skimmed past
          as the third number in a list. */}
      <span className="squeeze-stack__lead">
        <span className="text-muted">{t('plan.entryShort')}</span> {levelPrice(plan.entry.price)}
        {target && (
          <>
            <span className="text-muted"> → </span>
            <span className="text-green">{t('plan.targetShort')}</span> <strong>{levelPrice(target.price)}</strong>
          </>
        )}
      </span>
      <span className="squeeze-stack__sub">
        <span className="text-red">{t('plan.stopShort')}</span> {levelPrice(plan.stop.price)}
        <span className="text-muted"> ({plan.stop.pct_from_entry.toFixed(1)}%)</span>
      </span>
    </span>
  );
}

/**
 * The same three prices, as the model judged them.
 *
 * Kept in its own column beside the measured one rather than replacing it: the
 * point of the pair is that the operator can see where the model departed from
 * the measured basis, which is invisible if only one of the two is on screen.
 */
export function AiPlanCell({ verdict }: { readonly verdict: SqueezeVerdict | undefined }) {
  const { t } = useTranslation('squeeze');
  const entry = verdict?.suggested_entry_price ?? 0;
  const stop = verdict?.suggested_stop_price ?? 0;
  const targets = verdict?.suggested_target_prices ?? [];
  if (!verdict) return <span className="text-muted">—</span>;
  // An analysed row with no levels is a real answer ("no view"), not a gap —
  // and it must not read the same as a row nobody analysed.
  if (!entry || !stop || targets.length === 0) {
    return (
      <span className="text-muted" title={t('plan.aiNoneHint')}>
        {t('plan.aiNone')}
      </span>
    );
  }
  return (
    <span
      className="squeeze-stack squeeze-plan"
      title={t('plan.aiHint', {
        entry: levelPrice(entry),
        stop: levelPrice(stop),
        targets: targets.map((price) => levelPrice(price)).join(' / '),
      })}
    >
      <span className="squeeze-stack__lead">
        <span className="text-muted">{t('plan.entryShort')}</span> {levelPrice(entry)}
        <span className="text-muted"> → </span>
        <span className="text-green">{t('plan.targetShort')}</span> <strong>{levelPrice(targets[0])}</strong>
      </span>
      <span className="squeeze-stack__sub">
        <span className="text-red">{t('plan.stopShort')}</span> {levelPrice(stop)}
      </span>
    </span>
  );
}

/**
 * The operator's own AI read, and the only place a model-produced number is
 * allowed to appear beside the measured ones.
 *
 * Prefixed "AI" in every state — including the empty one — so a populated cell
 * is never mistaken for another measurement, and an empty cell reads as "not
 * analysed" rather than "nothing found".
 */
export function AiCell({ verdict }: { readonly verdict: SqueezeVerdict | undefined }) {
  const { t } = useTranslation('squeeze');
  if (!verdict) return <span className="text-muted">—</span>;
  const ageHours = Math.floor((Date.now() - verdict.at) / 3_600_000);
  return (
    <span
      className="squeeze-stack"
      title={t('ai.hint', {
        low: verdict.assessed_move_low_pct.toFixed(1),
        high: verdict.assessed_move_high_pct.toFixed(1),
        status: t(`move.${verdict.move_status}`),
        hours: ageHours,
      })}
    >
      <span className="squeeze-stack__lead">
        <strong>{verdict.assessed_probability_pct.toFixed(0)}%</strong>
      </span>
      <span className="squeeze-stack__sub">
        {t('ai.moveInline', {
          low: verdict.assessed_move_low_pct.toFixed(0),
          high: verdict.assessed_move_high_pct.toFixed(0),
        })}
      </span>
    </span>
  );
}

/**
 * Stages this row's suggested levels into the order form below the table.
 *
 * Deliberately worded as staging ("Prepare order"), not as trading. It fills
 * fields and opens a panel; it cannot send anything, because the order form
 * refuses to submit without a size the operator types themselves.
 */
export function StageTradeButton({
  symbol,
  disabled,
  onStage,
}: {
  readonly symbol: string;
  /** True on the long-flush tab, where the manual order path cannot carry the
   *  plan — protection only attaches to a buy. */
  readonly disabled: boolean;
  readonly onStage: (symbol: string) => void;
}) {
  const { t } = useTranslation('squeeze');
  return (
    <button
      type="button"
      className="squeeze-watch-btn"
      title={disabled ? t('trade.longUnavailable') : t('trade.stageTitle', { symbol })}
      // Twenty buttons all reading "Order" is unusable to a screen reader and
      // ambiguous to a test; the symbol makes each one addressable.
      aria-label={t('trade.stageAria', { symbol })}
      disabled={disabled}
      onClick={(event) => {
        // The row itself opens the evidence drawer; staging must not do both.
        event.stopPropagation();
        onStage(symbol);
      }}
    >
      {t('trade.stage')}
    </button>
  );
}

/**
 * One-click watchlist add, same affordance the chart view offers.
 *
 * Stays in the "added" state after success rather than reverting: re-adding
 * would 409 and the operator has no reason to try twice. It does NOT read the
 * current watchlist to pre-mark rows — that would be a second request per
 * render of a 120-row table for a cosmetic gain.
 */
export function WatchButton({
  symbol,
  exchange,
}: {
  readonly symbol: string;
  // Required, not defaulted. The watchlist API defaults to `binance`, and an
  // equity ticker sent there is rejected as a malformed pair — which is
  // exactly how every equity watched from this page silently never appeared.
  readonly exchange: string;
}) {
  const { t } = useTranslation('squeeze');
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: () => watchlistApi.add(symbol, exchange),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['watchlist'] }),
  });

  const label = mutation.isPending
    ? t('watchlist.adding')
    : mutation.isSuccess
      ? t('watchlist.added')
      : mutation.isError
        ? t('watchlist.failed')
        : t('watchlist.add');

  return (
    <button
      type="button"
      className="squeeze-watch-btn"
      title={t('watchlist.title', { symbol })}
      disabled={mutation.isPending || mutation.isSuccess}
      onClick={(event) => {
        // The row itself opens the detail drawer; watching must not do both.
        event.stopPropagation();
        mutation.mutate();
      }}
    >
      {label}
    </button>
  );
}
