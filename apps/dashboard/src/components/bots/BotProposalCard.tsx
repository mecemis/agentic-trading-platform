import clsx from 'clsx';
import { Trans, useTranslation } from 'react-i18next';
import { rewardRisk, weightedEntry } from '@/lib/botPlan';
import { fmtPrice } from '@/lib/format';
import { horizonLabel } from '@/lib/newsFormat';
import type { BotPlanProposal, BotPreviewResponse } from '@/types/chartBots';

interface Props {
  readonly proposal: BotPlanProposal;
  readonly preview: BotPreviewResponse | undefined;
  readonly previewLoading: boolean;
  readonly previewError: string | null;
  readonly creating: boolean;
  readonly onCreate: () => void;
  readonly onDiscard: () => void;
  readonly onFocus: () => void;
  readonly isFocused: boolean;
}

function fmt(value: number, digits = 2): string {
  return fmtPrice(value, digits); // en-US by policy (D3)
}

function signed(value: number): string {
  return `${value >= 0 ? '+' : ''}${fmt(value)}`;
}

function pct(value: number): string {
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
}

const PROFILE_CAP_KEYS: Record<string, 'bots.profileCapConservative' | 'bots.profileCapBalanced' | 'bots.profileCapAggressive'> = {
  conservative: 'bots.profileCapConservative',
  balanced: 'bots.profileCapBalanced',
  aggressive: 'bots.profileCapAggressive',
};

const STRATEGY_KEYS: Record<
  string,
  'bots.tplZoneAccumulate' | 'bots.tplDcaAccumulate' | 'bots.tplHold' | 'bots.tplBreakoutFollow'
> = {
  zone_accumulate: 'bots.tplZoneAccumulate',
  dca_accumulate: 'bots.tplDcaAccumulate',
  hold: 'bots.tplHold',
  breakout_follow: 'bots.tplBreakoutFollow',
};

export function BotProposalCard({
  proposal,
  preview,
  previewLoading,
  previewError,
  creating,
  onCreate,
  onDiscard,
  onFocus,
  isFocused,
}: Props) {
  const { t } = useTranslation('trading');
  const { plan } = proposal;
  const rr = rewardRisk(plan);
  const avgEntry = weightedEntry(plan);
  const result = preview?.result;
  const netPositive = result !== undefined && result.net_pnl >= 0;

  return (
    <article
      className={clsx('bot-card', isFocused && 'bot-card--focused')}
      onMouseEnter={onFocus}
      data-testid="bot-proposal-card"
    >
      <header className="bot-card__head">
        <div className="bot-card__title">
          <span className="bot-card__profile">{PROFILE_CAP_KEYS[proposal.risk_profile] !== undefined ? t(PROFILE_CAP_KEYS[proposal.risk_profile]) : proposal.risk_profile}</span>
          <span className={clsx('bot-card__source', `bot-card__source--${proposal.source}`)}>
            {proposal.source === 'llm' ? proposal.backend : 'deterministic'}
          </span>
        </div>
        <div className="bot-card__conf">
          {t('bots.conf', { pct: (plan.confidence * 100).toFixed(0), horizon: horizonLabel(plan.horizon) })}
        </div>
      </header>

      {proposal.selection_rationale !== undefined && (
        <p className="bot-card__ai-pick">
          <Trans
            i18nKey="bots.aiChose"
            ns="trading"
            values={{
              strategy: (() => {
                const key = STRATEGY_KEYS[proposal.selected_template ?? proposal.template];
                return key !== undefined ? t(key) : proposal.template;
              })(),
              rationale: proposal.selection_rationale,
            }}
            components={{ s: <strong /> }}
          />
        </p>
      )}

      <p className="bot-card__thesis">{plan.thesis}</p>

      <div className="bot-card__ladder">
        <div className="bot-card__ladder-col">
          <span className="bot-card__ladder-head">{t('bots.buyLadder', { avg: fmt(avgEntry) })}</span>
          {plan.entry_ladder.map((t, i) => (
            <div key={`e${i}`} className="bot-card__rung">
              <span className="bot-card__rung-w">{Math.round(t.weight * 100)}%</span>
              <span className="bot-card__rung-p">
                {fmt(t.price_low)}–{fmt(t.price_high)}
              </span>
            </div>
          ))}
        </div>
        <div className="bot-card__ladder-col">
          <span className="bot-card__ladder-head">
            {plan.exit_ladder.length > 0
              ? t('bots.sellLadder', { rr: rr !== null ? rr.toFixed(2) : 'n/a' })
              : t('bots.exitTrailing')}
          </span>
          {plan.exit_ladder.length > 0 ? (
            plan.exit_ladder.map((t, i) => (
              <div key={`x${i}`} className="bot-card__rung">
                <span className="bot-card__rung-w">{Math.round(t.weight * 100)}%</span>
                <span className="bot-card__rung-p">{fmt(t.price)}</span>
              </div>
            ))
          ) : (
            <div className="bot-card__rung">
              <span className="bot-card__rung-w">{t('bots.trail')}</span>
              <span className="bot-card__rung-p">{plan.stop.trail_atr_mult ?? '—'}×ATR</span>
            </div>
          )}
          <div className="bot-card__rung bot-card__rung--stop">
            <span className="bot-card__rung-w">{t('bots.stopRung')}</span>
            <span className="bot-card__rung-p">{fmt(plan.stop.price)}</span>
          </div>
        </div>
      </div>

      <div className="bot-card__preview" data-testid="bot-preview">
        {previewLoading && <span className="bot-card__preview-note">{t('bots.previewSimulating')}</span>}
        {previewError !== null && !previewLoading && (
          <span className="bot-card__preview-note bot-card__preview-note--err">{t('bots.previewFailed', { error: previewError })}</span>
        )}
        {result !== undefined && !previewLoading && (
          <>
            <span className="bot-card__preview-head">
              {t('bots.previewHead', { days: preview?.lookback_days, candles: result.candles })}
            </span>
            <div className="bot-card__stats">
              <Stat label={t('bots.statNetPnl')} value={signed(result.net_pnl)} tone={netPositive ? 'up' : 'down'} />
              <Stat label={t('bots.statReturn')} value={pct(result.return_on_capital_pct)} tone={netPositive ? 'up' : 'down'} />
              <Stat label={t('bots.statFills')} value={`${result.entry_fills}→${result.exit_fills}`} />
              <Stat label={t('bots.statFees')} value={fmt(result.fees_paid)} tone="down" />
              <Stat label={t('bots.statMaxDd')} value={fmt(result.max_drawdown_quote)} tone="down" />
              <Stat label={t('bots.statOutcome')} value={result.status.replace('_', ' ')} />
            </div>
          </>
        )}
      </div>

      <footer className="bot-card__actions">
        <button type="button" className="bot-card__create" onClick={onCreate} disabled={creating}>
          {creating ? t('bots.creating') : t('bots.createBot')}
        </button>
        <button type="button" className="bot-card__discard" onClick={onDiscard} disabled={creating}>
          {t('bots.discard')}
        </button>
      </footer>
    </article>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: 'up' | 'down' }) {
  return (
    <div className="bot-stat">
      <span className="bot-stat__label">{label}</span>
      <span className={clsx('bot-stat__value', tone === 'up' && 'text-green', tone === 'down' && 'text-red')}>
        {value}
      </span>
    </div>
  );
}
