// Per-symbol evidence drawer: the decomposition behind one row.
//
// Computed on read rather than from the snapshot (market-data recomputes for
// the detail endpoint), so it is the freshest view of the same evidence the
// table ranked by.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSqueezeDetail } from '@/hooks/useSqueeze';
import type { SqueezeDirection } from '@/types/squeeze';
import type { SqueezeAssessment } from '@/types/squeezeAnalysis';
import { SqueezeAnalysisModal } from './SqueezeAnalysisModal';
import { BAND_TONE, WatchButton, compactUsd, levelPrice, num, pct } from './cells';

interface Props {
  readonly symbol: string;
  readonly direction: SqueezeDirection;
  readonly exchange: string;
  readonly onClose: () => void;
  readonly onVerdicts?: (verdicts: Record<string, SqueezeAssessment>) => void;
}

export function SqueezeDrawer({ symbol, direction, exchange, onClose, onVerdicts }: Props) {
  const { t } = useTranslation('squeeze');
  const { data, isLoading, isError } = useSqueezeDetail(symbol, direction, exchange);
  const [analysisOpen, setAnalysisOpen] = useState(false);

  return (
    <aside className="card squeeze-drawer" aria-label={t('detail.title', { symbol })}>
      <header className="squeeze-drawer__head">
        <h3>{t('detail.title', { symbol })}</h3>
        <div className="squeeze-drawer__actions">
          <WatchButton symbol={symbol} exchange={exchange} />
          <button type="button" onClick={() => setAnalysisOpen(true)} disabled={!data}>
            {t('detail.aiAnalysis')}
          </button>
          <button type="button" onClick={onClose}>
            {t('detail.close')}
          </button>
        </div>
      </header>

      {analysisOpen && (
        <SqueezeAnalysisModal
          symbol={symbol}
          direction={direction}
          exchange={exchange}
          onVerdicts={onVerdicts}
          onClose={() => setAnalysisOpen(false)}
        />
      )}

      {isLoading && <p>{t('detail.loading')}</p>}
      {isError && <p className="text-red">{t('detail.error')}</p>}

      {data && (
        <>
          <p className="squeeze-drawer__price">
            {t('detail.lastPrice')}: <strong>{data.last_close}</strong>
            {' · '}
            <span style={{ color: BAND_TONE[data.band] }}>{t(`band.${data.band}`)}</span>
          </p>

          {/* Placed above the probability: how much of the move has already
              happened changes what the probability underneath is worth, and a
              reader who sees the percentage first has already formed a view. */}
          {data.tape && (
            <p className="callout squeeze-drawer__tape">
              <strong>{t(`move.${data.tape.status}`)}</strong>{' '}
              {t('move.detail', {
                excursion: num(data.tape.excursion_pct, 1),
                threshold: num(data.tape.threshold_pct, 1),
                retained: num(data.tape.retained_pct, 1),
                bars: data.tape.anchor_bars,
                volume: num(data.tape.volume_ratio, 1),
              })}
            </p>
          )}

          {data.probability.calibrated ? (
            <ul className="squeeze-horizons">
              {Object.entries(data.probability.horizons).map(([hours, h]) => (
                <li key={hours}>
                  <strong>{pct(h.probability)}</strong> ({hours}h)
                  {h.base_rate !== null && (
                    <span className="text-muted">
                      {' '}
                      — {t('probability.vsBase', { base: pct(h.base_rate) })}
                      {h.lift !== null && `, ${h.lift.toFixed(1)}${t('probability.liftSuffix')}`}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted">{data.probability.disclaimer ?? t('probability.uncalibratedHint')}</p>
          )}

          {data.probability.extrapolated && (
            <p className="callout callout--warn">
              {data.probability.extrapolation_note ?? t('probability.extrapolatedHint')}
            </p>
          )}

          {Object.keys(data.expected_move ?? {}).length > 0 && (
            <>
              <h4>{t('detail.expectedMove')}</h4>
              <p className="text-muted squeeze-hint">{t('expectedMove.conditional')}</p>
              <ul className="squeeze-horizons">
                {Object.entries(data.expected_move)
                  .sort(([a], [b]) => Number(a) - Number(b))
                  .map(([hours, move]) => (
                    <li key={hours}>
                      <strong>{move.typical_pct.toFixed(1)}%</strong> ({hours}h)
                      <span className="text-muted">
                        {' — '}
                        {t('expectedMove.detail', {
                          threshold: move.threshold_pct.toFixed(1),
                          low: move.low_pct.toFixed(1),
                          high: move.high_pct.toFixed(1),
                          quiet: move.quiet_pct.toFixed(1),
                        })}
                        {move.floor_binds && ` ${t('expectedMove.floorBinds')}`}
                      </span>
                    </li>
                  ))}
              </ul>
              {Object.values(data.expected_move).some((m) => m.extrapolated) && (
                <p className="callout callout--warn">
                  {Object.values(data.expected_move).find((m) => m.extrapolated)?.extrapolation_note ??
                    t('expectedMove.extrapolatedHint')}
                </p>
              )}
            </>
          )}

          {data.plan && (
            <>
              <h4>{t('detail.plan')}</h4>
              {/* The finding comes BEFORE the numbers. A reader who meets four
                  prices first has already read them as a strategy, and no
                  caveat underneath undoes that. */}
              <p className="callout callout--warn">{t('plan.notTradable')}</p>
              <ul className="squeeze-plan-levels">
                <li>
                  <span className="squeeze-plan-levels__label">{t('plan.entry')}</span>{' '}
                  <strong>{levelPrice(data.plan.entry.price)}</strong>{' '}
                  <span className="text-muted">{t(`plan.basis.${data.plan.entry.basis}`)}</span>
                </li>
                <li>
                  <span className="squeeze-plan-levels__label text-red">{t('plan.stop')}</span>{' '}
                  <strong>{levelPrice(data.plan.stop.price)}</strong>{' '}
                  <span className="text-muted">
                    {data.plan.stop.pct_from_entry.toFixed(1)}%
                    {data.plan.stop_atr_multiple !== null &&
                      ` · ${t('plan.atrAway', { atr: data.plan.stop_atr_multiple.toFixed(1) })}`}
                    {' · '}
                    {t(`plan.basis.${data.plan.stop.basis}`)}
                  </span>
                </li>
                {data.plan.targets.map((level) => (
                  <li key={level.basis}>
                    <span className="squeeze-plan-levels__label text-green">{t('plan.target')}</span>{' '}
                    <strong>{levelPrice(level.price)}</strong>{' '}
                    <span className="text-muted">
                      +{level.pct_from_entry.toFixed(1)}% · {t(`plan.basis.${level.basis}`)}
                    </span>
                  </li>
                ))}
                {data.plan.trigger && (
                  <li>
                    <span className="squeeze-plan-levels__label">{t('plan.trigger')}</span>{' '}
                    <strong>{levelPrice(data.plan.trigger.price)}</strong>{' '}
                    <span className="text-muted">
                      {data.plan.trigger.pct_from_entry.toFixed(1)}% · {t(`plan.basis.${data.plan.trigger.basis}`)}
                    </span>
                  </li>
                )}
              </ul>
              <p className="text-muted squeeze-hint">
                {data.plan.risk_reward !== null && t('plan.riskReward', { rr: data.plan.risk_reward.toFixed(1) })}
                {data.plan.stop_floor_applied && ` ${t('plan.floorApplied')}`}
              </p>
            </>
          )}

          <h4>{t('detail.evidence')}</h4>
          <p className="text-muted squeeze-hint">{t('detail.evidenceHint')}</p>
          <ul className="squeeze-components">
            {data.components.map((c) => (
              <li key={c.key}>
                <span className={c.value > 0 ? 'text-red' : c.value < 0 ? 'text-green' : 'text-muted'}>
                  {c.value > 0 ? '+' : ''}
                  {c.value.toFixed(3)}
                </span>{' '}
                {c.note}
              </li>
            ))}
          </ul>

          <h4>{t('detail.fuel')}</h4>
          <p className="text-muted squeeze-hint">{t(data.fuel.unit === 'adv_days' ? 'detail.fuelHintEquity' : 'detail.fuelHint')}</p>
          <ul className="squeeze-fuel">
            {data.fuel.bands_pct.map((band, i) => (
              <li key={band}>
                {t(data.fuel.unit === 'adv_days' ? 'detail.withinDays' : 'detail.within', { pct: band })}:{' '}
                <strong>{compactUsd(data.fuel.notional_usd[i])}</strong>
              </li>
            ))}
          </ul>

          <h4>{t('detail.gaps')}</h4>
          {data.gaps.length === 0 ? (
            <p className="text-muted">{t('detail.noGaps')}</p>
          ) : (
            <>
              <p className="text-muted squeeze-hint">{t('detail.gapsHint')}</p>
              <ul>
                {data.gaps.map((g) => (
                  <li key={g}>{g}</li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </aside>
  );
}
