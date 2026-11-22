import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import clsx from 'clsx';
import { botPlansApi, chartBotsApi } from '@/api/chartBots';
import { fmtQty } from '@/lib/format';
import { BotProposalCard } from '@/components/bots/BotProposalCard';
import { StatusBadge } from '@/components/ui';
import { useBotPlanCatalog, useChartBotActions, useChartBotDetail, useChartBots } from '@/hooks/useChartBots';
import type {
  AdaptationMode,
  BotPlanProposal,
  BotPreviewResponse,
  BotRiskProfile,
  BotTemplate,
  BotTradePlan,
  BotView,
} from '@/types/chartBots';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly lastClose: number | null;
  /** Cached dashboard AI reads forwarded to the proposal as extra evidence. */
  readonly technical: object | null;
  readonly news: object | null;
  readonly fused: object | null;
  /** Push the currently focused plan's ladder to the chart (orange overlay). */
  readonly onFocusPlan: (plan: BotTradePlan | null) => void;
}

const RISK_PROFILES: readonly BotRiskProfile[] = ['conservative', 'balanced', 'aggressive'];
const PROFILE_KEYS = {
  conservative: 'bots.profileConservative',
  balanced: 'bots.profileBalanced',
  aggressive: 'bots.profileAggressive',
} as const;
type StrategyChoice = BotTemplate | 'auto';
const TEMPLATES = [
  { value: 'auto', label: 'bots.tplAiSelects', hint: 'bots.tplAiSelectsHint' },
  { value: 'freeform', label: 'bots.tplAiDesigns', hint: 'bots.tplAiDesignsHint' },
  { value: 'zone_accumulate', label: 'bots.tplZoneAccumulate', hint: 'bots.tplZoneAccumulateHint' },
  { value: 'dca_accumulate', label: 'bots.tplDcaAccumulate', hint: 'bots.tplDcaAccumulateHint' },
  { value: 'hold', label: 'bots.tplHold', hint: 'bots.tplHoldHint' },
  { value: 'breakout_follow', label: 'bots.tplBreakoutFollow', hint: 'bots.tplBreakoutFollowHint' },
] as const;
const DEFAULT_CAPITAL = 1000;

interface CardState {
  readonly proposal: BotPlanProposal;
  readonly preview?: BotPreviewResponse;
  readonly previewLoading: boolean;
  readonly previewError: string | null;
}

const ACTIVE_STATUSES = new Set(['active', 'paused']);

export function BotPanel({ symbol, exchange, interval, lastClose, technical, news, fused, onFocusPlan }: Props) {
  const { t } = useTranslation('trading');
  const [open, setOpen] = useState(false);
  const [strategy, setStrategy] = useState<StrategyChoice>('auto');
  const [capital, setCapital] = useState(DEFAULT_CAPITAL);
  const [adaptationMode, setAdaptationMode] = useState<AdaptationMode>('autonomous');
  const [cards, setCards] = useState<Partial<Record<BotRiskProfile, CardState>>>({});
  const [generating, setGenerating] = useState<BotRiskProfile | null>(null);
  const [genError, setGenError] = useState<string | null>(null);
  const [focused, setFocused] = useState<{ readonly kind: 'card'; readonly key: BotRiskProfile } | { readonly kind: 'bot'; readonly id: string } | null>(null);

  const catalog = useBotPlanCatalog();
  const bots = useChartBots(symbol);
  const actions = useChartBotActions(symbol);
  const selectedBotId = focused?.kind === 'bot' ? focused.id : null;
  const botDetail = useChartBotDetail(selectedBotId);

  // Reset transient proposal state when the pair or strategy changes.
  useEffect(() => {
    setCards({});
    setGenError(null);
    setFocused(null);
  }, [symbol, strategy]);

  // Drive the chart overlay from whatever plan is focused.
  useEffect(() => {
    if (focused === null) {
      onFocusPlan(null);
      return;
    }
    if (focused.kind === 'card') {
      onFocusPlan(cards[focused.key]?.proposal.plan ?? null);
      return;
    }
    onFocusPlan(botDetail.data?.plan ?? null);
  }, [focused, cards, botDetail.data, onFocusPlan]);

  const runPreview = useCallback(
    async (proposal: BotPlanProposal) => {
      const key = proposal.risk_profile;
      setCards((prev) => ({ ...prev, [key]: { proposal, previewLoading: true, previewError: null } }));
      try {
        const preview = await chartBotsApi.preview({
          symbol,
          exchange,
          interval,
          template: proposal.template, // the actual (possibly AI-chosen) template
          plan: proposal.plan,
          capitalQuote: capital,
        });
        setCards((prev) => ({ ...prev, [key]: { proposal, preview, previewLoading: false, previewError: null } }));
      } catch (err) {
        const message = err instanceof Error ? err.message : 'preview failed';
        setCards((prev) => ({ ...prev, [key]: { proposal, previewLoading: false, previewError: message } }));
      }
    },
    [symbol, exchange, interval, capital],
  );

  const generate = useCallback(
    async (riskProfile: BotRiskProfile) => {
      setGenerating(riskProfile);
      setGenError(null);
      try {
        const params = { symbol, exchange, interval, riskProfile, technical, news, fused };
        const proposal =
          strategy === 'auto'
            ? await botPlansApi.autoPropose(params)
            : await botPlansApi.propose({ ...params, template: strategy });
        setFocused({ kind: 'card', key: riskProfile });
        await runPreview(proposal);
      } catch (err) {
        setGenError(err instanceof Error ? err.message : 'proposal failed');
      } finally {
        setGenerating(null);
      }
    },
    [symbol, exchange, interval, strategy, technical, news, fused, runPreview],
  );

  const handleCreate = useCallback(
    (riskProfile: BotRiskProfile) => {
      const entry = cards[riskProfile];
      if (entry === undefined) return;
      actions.create.mutate(
        { proposal: entry.proposal, capitalQuote: capital, adaptationMode },
        {
          onSuccess: () => {
            setCards((prev) => {
              const next = { ...prev };
              delete next[riskProfile];
              return next;
            });
            setFocused(null);
          },
        },
      );
    },
    [cards, capital, actions.create],
  );

  const discard = useCallback((riskProfile: BotRiskProfile) => {
    setCards((prev) => {
      const next = { ...prev };
      delete next[riskProfile];
      return next;
    });
    setFocused((f) => (f?.kind === 'card' && f.key === riskProfile ? null : f));
  }, []);

  const MODES = [
    { value: 'autonomous', label: t('bots.modeAutonomous'), hint: t('bots.modeAutonomousHint') },
    { value: 'approval', label: t('bots.modeApproval'), hint: t('bots.modeApprovalHint') },
  ] as const satisfies readonly { value: AdaptationMode; label: string; hint: string }[];

  const symbolBots = (bots.data?.bots ?? []).filter((b) => b.status !== 'archived');
  const cardEntries = RISK_PROFILES.map((p) => [p, cards[p]] as const).filter(
    (pair): pair is readonly [BotRiskProfile, CardState] => pair[1] !== undefined,
  );
  const aiUnavailable = catalog.data !== undefined && !catalog.data.available;

  return (
    <section className="bot-panel" data-testid="bot-panel">
      <header className="bot-panel__bar">
        <button type="button" className="bot-panel__toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          <span className="bot-panel__chevron">{open ? '▾' : '▸'}</span>
          {t('bots.aiBots')}
          <span className="bot-panel__count">
            {symbolBots.length > 0 ? t('bots.countOn', { n: symbolBots.length, symbol }) : t('bots.paper')}
          </span>
        </button>
        {lastClose !== null && <span className="bot-panel__close">{t('bots.last', { price: fmtQty(lastClose) })}</span>}
      </header>

      {open && (
        <div className="bot-panel__body">
          <div className="bot-panel__disclaimer">{t('bots.disclaimer')}</div>

          <div className="bot-panel__strategies" role="radiogroup" aria-label={t('bots.ariaStrategy')}>
            {TEMPLATES.map((tpl) => (
              <button
                key={tpl.value}
                type="button"
                role="radio"
                aria-checked={strategy === tpl.value}
                className={clsx('bot-panel__strategy', strategy === tpl.value && 'bot-panel__strategy--on')}
                onClick={() => setStrategy(tpl.value)}
                title={t(tpl.hint)}
              >
                {t(tpl.label)}
              </button>
            ))}
          </div>

          <p className="bot-panel__strategy-desc">
            {(() => {
              const hint = TEMPLATES.find((tpl) => tpl.value === strategy)?.hint;
              return hint !== undefined ? t(hint) : null;
            })()}
          </p>

          <div className="bot-panel__controls">
            <label className="bot-panel__capital">
              {t('bots.capitalLabel')}
              <input
                type="number"
                min={1}
                step={100}
                value={capital}
                onChange={(e) => setCapital(Math.max(1, Number(e.target.value)))}
              />
            </label>
            <div className="bot-panel__mode" role="radiogroup" aria-label={t('bots.ariaAdaptationMode')}>
              <span className="bot-panel__gen-label">{t('bots.adaptationLabel')}</span>
              {MODES.map((m) => (
                <button
                  key={m.value}
                  type="button"
                  role="radio"
                  aria-checked={adaptationMode === m.value}
                  className={clsx('bot-panel__mode-btn', adaptationMode === m.value && 'bot-panel__mode-btn--on')}
                  onClick={() => setAdaptationMode(m.value)}
                  title={m.hint}
                >
                  {m.label}
                </button>
              ))}
            </div>
            <div className="bot-panel__gen">
              <span className="bot-panel__gen-label">{t('bots.generateLabel')}</span>
              {RISK_PROFILES.map((p) => (
                <button
                  key={p}
                  type="button"
                  className="bot-panel__gen-btn"
                  onClick={() => void generate(p)}
                  disabled={generating !== null || aiUnavailable}
                >
                  {generating === p ? '…' : t(PROFILE_KEYS[p])}
                </button>
              ))}
            </div>
          </div>

          {aiUnavailable && <p className="bot-panel__note">{t('bots.aiUnavailableNote')}</p>}
          {genError !== null && <p className="bot-panel__note bot-panel__note--err">{genError}</p>}

          {cardEntries.length > 0 && (
            <div className="bot-panel__cards">
              {cardEntries.map(([key, entry]) => (
                <BotProposalCard
                  key={key}
                  proposal={entry.proposal}
                  preview={entry.preview}
                  previewLoading={entry.previewLoading}
                  previewError={entry.previewError}
                  creating={actions.create.isPending}
                  onCreate={() => handleCreate(key)}
                  onDiscard={() => discard(key)}
                  onFocus={() => setFocused({ kind: 'card', key })}
                  isFocused={focused?.kind === 'card' && focused.key === key}
                />
              ))}
            </div>
          )}

          <BotList
            bots={symbolBots}
            actions={actions}
            selectedBotId={selectedBotId}
            onSelect={(id) => setFocused((f) => (f?.kind === 'bot' && f.id === id ? null : { kind: 'bot', id }))}
          />
        </div>
      )}
    </section>
  );
}

function BotList({
  bots,
  actions,
  selectedBotId,
  onSelect,
}: {
  readonly bots: readonly BotView[];
  readonly actions: ReturnType<typeof useChartBotActions>;
  readonly selectedBotId: string | null;
  readonly onSelect: (id: string) => void;
}) {
  const { t } = useTranslation('trading');
  if (bots.length === 0) {
    return <p className="bot-panel__note">{t('bots.noBots')}</p>;
  }
  return (
    <div className="bot-list" data-testid="bot-list">
      {bots.map((bot) => {
        const pending =
          actions.activate.isPending ||
          actions.pause.isPending ||
          actions.resume.isPending ||
          actions.stop.isPending ||
          actions.archive.isPending;
        return (
          <div
            key={bot.bot_id}
            className={clsx('bot-row', selectedBotId === bot.bot_id && 'bot-row--selected')}
            onClick={() => onSelect(bot.bot_id)}
            data-testid="bot-row"
          >
            <div className="bot-row__id">
              <StatusBadge status={bot.status} />
              <span className="bot-row__profile">
                {bot.risk_profile} · {bot.template.replace('_', ' ')}
              </span>
              <span className={bot.summary.net_realized_pnl >= 0 ? 'text-green' : 'text-red'}>
                {bot.summary.net_realized_pnl >= 0 ? '+' : ''}
                {fmtQty(bot.summary.net_realized_pnl, 2)}
              </span>
              <span className="bot-row__cap">{t('bots.trades', { n: bot.summary.trades })}</span>
              {bot.has_pending_adaptation && (
                <Link
                  to={`/bots/${bot.bot_id}`}
                  className="bot-row__approval"
                  onClick={(e) => e.stopPropagation()}
                  title={t('bots.approveTitle')}
                >
                  {t('bots.approveFlag')}
                </Link>
              )}
              <Link
                to={`/bots/${bot.bot_id}`}
                className="bot-row__detail"
                onClick={(e) => e.stopPropagation()}
                title={t('bots.detailTitle')}
              >
                {t('bots.detailLink')}
              </Link>
            </div>
            <div className="bot-row__actions" onClick={(e) => e.stopPropagation()}>
              {bot.status === 'draft' && (
                <button type="button" onClick={() => actions.activate.mutate(bot.bot_id)} disabled={pending}>
                  {t('bots.activate')}
                </button>
              )}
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
              {ACTIVE_STATUSES.has(bot.status) && (
                <button type="button" className="bot-row__stop" onClick={() => actions.stop.mutate(bot.bot_id)} disabled={pending}>
                  {t('bots.stop')}
                </button>
              )}
              {!ACTIVE_STATUSES.has(bot.status) && bot.status !== 'archived' && (
                <button type="button" onClick={() => actions.archive.mutate(bot.bot_id)} disabled={pending}>
                  {t('bots.archive')}
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
