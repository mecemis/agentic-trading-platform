import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { StatusBadge } from '@/components/ui';
import i18n from '@/i18n';
import { fmtDateTime, fmtPrice, fmtRelative } from '@/lib/format';
import { useChartBotActions, useChartBotDetail } from '@/hooks/useChartBots';
import type { AdaptationMode, BotEventView, BotTradePlan, BotTrancheView, BotView } from '@/types/chartBots';

const ADAPTATION_MODES: readonly AdaptationMode[] = ['autonomous', 'approval'];

const STRATEGY_KEYS = {
  zone_accumulate: 'trading:bots.tplZoneAccumulate',
  dca_accumulate: 'trading:bots.tplDcaAccumulate',
  hold: 'trading:bots.tplHold',
  breakout_follow: 'trading:bots.tplBreakoutFollow',
  freeform: 'trading:bots.tplFreeform',
} as const;

function strategyLabel(template: string): string {
  const key = STRATEGY_KEYS[template as keyof typeof STRATEGY_KEYS];
  return key !== undefined ? i18n.t(key) : template;
}

const ACTIVE = new Set(['active', 'paused']);
const FILL_KINDS = new Set(['engine_entry_fill', 'engine_exit_fill']);

function fmt(value: number | null | undefined, digits = 2): string {
  return fmtPrice(value, digits); // en-US by policy (D3)
}

function signed(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `${value >= 0 ? '+' : ''}${fmt(value)}`;
}

function when(iso: string | null | undefined): string {
  if (!iso) return '—';
  return fmtDateTime(iso);
}

function ago(iso: string | null | undefined): string {
  if (!iso) return '—';
  return fmtRelative(iso);
}

export function BotDetail({ botId }: { botId: string }) {
  const { t } = useTranslation('trading');
  const { data: bot, isLoading, isError } = useChartBotDetail(botId);
  const actions = useChartBotActions();

  if (isLoading) return <div className="bot-detail__empty">{t('bots.loading')}</div>;
  if (isError || bot === undefined) return <div className="bot-detail__empty">{t('bots.notFound')}</div>;

  const s = bot.summary;
  const pending =
    actions.pause.isPending || actions.resume.isPending || actions.stop.isPending || actions.archive.isPending;
  const modeBusy = actions.setMode.isPending;
  const decisionBusy = actions.approveAdaptation.isPending || actions.rejectAdaptation.isPending;
  const fills = (bot.events ?? []).filter((e) => FILL_KINDS.has(e.kind));
  const totalPnl = s.total_pnl ?? s.net_realized_pnl;

  return (
    <section className="bot-detail" data-testid="bot-detail">
      <header className="bot-detail__head">
        <div>
          <h3 className="bot-detail__title">
            <Link to={`/markets?symbol=${encodeURIComponent(bot.symbol)}`}>{bot.symbol}</Link>
            <StatusBadge status={bot.status} />
          </h3>
          <p className="bot-detail__sub">
            {strategyLabel(bot.template)} · {bot.risk_profile} · {fmt(bot.capital_quote, 0)} q ·{' '}
            {t('bots.planVersion', { v: bot.plan_version ?? '—' })}
          </p>
        </div>
        <div className="bot-detail__actions" onClick={(e) => e.stopPropagation()}>
          <div className="bot-detail__mode" role="radiogroup" aria-label={t('bots.ariaAdaptationMode')}>
            {ADAPTATION_MODES.map((m) => (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={bot.adaptation_mode === m}
                className={clsx('bot-detail__mode-btn', bot.adaptation_mode === m && 'bot-detail__mode-btn--on')}
                onClick={() => actions.setMode.mutate({ botId: bot.bot_id, mode: m })}
                disabled={modeBusy || bot.adaptation_mode === m}
                title={m === 'autonomous' ? t('bots.modeAutonomousHint') : t('bots.modeApprovalHint')}
              >
                {m === 'autonomous' ? t('bots.modeAutonomousLower') : t('bots.modeApprovalLower')}
              </button>
            ))}
          </div>
          {bot.status === 'active' && (
            <button type="button" onClick={() => actions.pause.mutate(bot.bot_id)} disabled={pending}>
              {t('bots.pause')}
            </button>
          )}
          {bot.status === 'paused' && (
            <button type="button" onClick={() => actions.resume.mutate(bot.bot_id)} disabled={pending}>
              {t('bots.resume')}
            </button>
          )}
          {ACTIVE.has(bot.status) && (
            <button type="button" className="bot-detail__stop" onClick={() => actions.stop.mutate(bot.bot_id)} disabled={pending}>
              {t('bots.stop')}
            </button>
          )}
        </div>
      </header>

      {bot.pending_adaptation && (
        <div className="bot-detail__approval" data-testid="bot-approval">
          <div className="bot-detail__approval-head">
            <span className="bot-detail__approval-title">{t('bots.approvalPending')}</span>
            <span className="bot-detail__approval-trigger">
              {bot.pending_adaptation.trigger.replace(/_/g, ' ')}
            </span>
          </div>
          <p className="bot-detail__approval-reason">{bot.pending_adaptation.reason}</p>
          <ProposedPlanSummary plan={bot.pending_adaptation.revised_plan} />
          <div className="bot-detail__approval-actions">
            <button
              type="button"
              className="bot-detail__approve"
              onClick={() => actions.approveAdaptation.mutate(bot.bot_id)}
              disabled={decisionBusy}
            >
              {t('bots.approveApply')}
            </button>
            <button
              type="button"
              className="bot-detail__reject"
              onClick={() => actions.rejectAdaptation.mutate(bot.bot_id)}
              disabled={decisionBusy}
            >
              {t('bots.reject')}
            </button>
          </div>
        </div>
      )}

      <div className="bot-detail__stats">
        <Stat label={t('bots.pnlSinceOpen')} value={signed(totalPnl)} big tone={totalPnl >= 0 ? 'up' : 'down'} />
        <Stat label={t('bots.realizedNet')} value={signed(s.net_realized_pnl)} tone={s.net_realized_pnl >= 0 ? 'up' : 'down'} />
        <Stat label={t('bots.unrealized')} value={signed(s.unrealized_pnl)} tone={(s.unrealized_pnl ?? 0) >= 0 ? 'up' : 'down'} />
        <Stat label={t('bots.fees')} value={fmt(s.fees_paid)} tone="down" />
        <Stat label={t('bots.tradesLabel')} value={`${s.trades} (${s.entry_fills}→${s.exit_fills})`} />
        <Stat label={t('bots.position')} value={s.in_position ? `${fmt(s.position_qty, 5)} @ ${fmt(s.avg_entry)}` : t('bots.flat')} />
        <Stat label={t('bots.started')} value={ago(bot.activated_at)} title={when(bot.activated_at)} />
        <Stat label={t('bots.engine')} value={s.engine_status ?? '—'} />
      </div>

      <div className="bot-detail__cols">
        <div>
          <h4 className="bot-detail__h4">{t('bots.plannedZones')}</h4>
          <TrancheTable kind={t('bots.buy')} tranches={(bot.tranches ?? []).filter((tr) => tr.kind === 'entry')} />
          {(bot.tranches ?? []).some((t) => t.kind === 'exit') ? (
            <TrancheTable kind={t('bots.sell')} tranches={(bot.tranches ?? []).filter((tr) => tr.kind === 'exit')} />
          ) : (
            <p className="bot-detail__note">{t('bots.noFixedTp')}</p>
          )}
          {bot.plan && (
            <p className="bot-detail__note">
              {t('bots.stopMeta', {
                price: fmt(bot.plan.stop.price),
                kind: bot.plan.stop.kind,
                trail: bot.plan.stop.trail_atr_mult ? ` ${bot.plan.stop.trail_atr_mult}×ATR` : '',
                inval: fmt(bot.plan.invalidation_price),
              })}
            </p>
          )}
        </div>
        <div>
          <h4 className="bot-detail__h4">{t('bots.fillHistory')}</h4>
          {fills.length === 0 ? (
            <p className="bot-detail__note">{t('bots.noFills')}</p>
          ) : (
            <ul className="bot-detail__fills">
              {fills.map((f, i) => (
                <FillRow key={i} event={f} />
              ))}
            </ul>
          )}
          <h4 className="bot-detail__h4">{t('bots.recentEvents')}</h4>
          <ul className="bot-detail__events">
            {(bot.events ?? []).slice(0, 12).map((e, i) => (
              <li key={i}>
                <span className="bot-detail__event-kind">{e.kind.replace(/_/g, ' ')}</span>
                <span className="bot-detail__event-at">{when(e.created_at)}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

function Stat({
  label,
  value,
  tone,
  big,
  title,
}: {
  label: string;
  value: string;
  tone?: 'up' | 'down';
  big?: boolean;
  title?: string;
}) {
  return (
    <div className={`bot-detail__stat${big ? ' bot-detail__stat--big' : ''}`} title={title}>
      <span className="bot-detail__stat-label">{label}</span>
      <span className={`bot-detail__stat-value${tone ? ` text-${tone === 'up' ? 'green' : 'red'}` : ''}`}>{value}</span>
    </div>
  );
}

function TrancheTable({ kind, tranches }: { kind: string; tranches: readonly BotTrancheView[] }) {
  if (tranches.length === 0) return null;
  return (
    <table className="bot-detail__tranches">
      <thead>
        <tr>
          <th>{kind}</th>
          <th>zone</th>
          <th>wt</th>
          <th>state</th>
        </tr>
      </thead>
      <tbody>
        {tranches.map((t) => (
          <tr key={`${t.kind}-${t.idx}`} className={t.state === 'filled' ? 'bot-detail__tranche--filled' : undefined}>
            <td>{t.idx + 1}</td>
            <td className="bot-detail__mono">
              {t.price !== null ? fmt(t.price) : `${fmt(t.price_low)}–${fmt(t.price_high)}`}
            </td>
            <td>{Math.round(t.weight * 100)}%</td>
            <td>
              <StatusBadge status={t.state === 'filled' ? 'filled' : t.state === 'cancelled' ? 'rejected' : 'pending'} label={t.state} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function FillRow({ event }: { event: BotEventView }) {
  const isEntry = event.kind === 'engine_entry_fill';
  const price = Number(event.payload.price ?? 0);
  const qty = Number(event.payload.quantity ?? 0);
  return (
    <li className="bot-detail__fill">
      <span className={`bot-detail__fill-side text-${isEntry ? 'green' : 'red'}`}>{isEntry ? i18n.t('trading:bots.fillBuy') : i18n.t('trading:bots.fillSell')}</span>
      <span className="bot-detail__mono">
        {fmt(qty, 5)} @ {fmt(price)}
      </span>
      <span className="bot-detail__fill-at">{when(event.created_at)}</span>
    </li>
  );
}

function ProposedPlanSummary({ plan }: { plan: BotTradePlan }) {
  return (
    <div className="bot-detail__approval-plan bot-detail__mono">
      <span>
        {i18n.t('trading:bots.proposedBuy', {
          list: plan.entry_ladder.map((tr) => `${fmt(tr.price_low)}–${fmt(tr.price_high)}`).join(', '),
        })}
      </span>
      {plan.exit_ladder.length > 0 && (
        <span>{i18n.t('trading:bots.proposedSell', { list: plan.exit_ladder.map((tr) => fmt(tr.price)).join(', ') })}</span>
      )}
      <span>
        {i18n.t('trading:bots.proposedStop', { price: fmt(plan.stop.price), inval: fmt(plan.invalidation_price) })}
      </span>
    </div>
  );
}

export function botStrategyLabel(bot: BotView): string {
  return strategyLabel(bot.template);
}
