import { useParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { BotDetail, botStrategyLabel } from '@/components/bots/BotDetail';
import { EmptyState, LoadingSpinner, SectionHeader, StatusBadge } from '@/components/ui';
import { useAllChartBots } from '@/hooks/useChartBots';
import { fmtPrice } from '@/lib/format';
import type { BotView } from '@/types/chartBots';

const STATUS_RANK: Record<string, number> = {
  active: 0,
  paused: 1,
  draft: 2,
  completed: 3,
  stopped: 4,
  invalidated: 5,
  archived: 6,
};

function fmt(value: number | null | undefined): string {
  return fmtPrice(value, 2); // en-US by policy (D3)
}

function ago(iso: string | null): string {
  if (!iso) return '—';
  const secs = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 3600) return `${Math.round(secs / 60)}m`;
  if (secs < 86400) return `${Math.round(secs / 3600)}h`;
  return `${Math.round(secs / 86400)}d`;
}

export function BotsPage() {
  const { t } = useTranslation('trading');
  const { botId } = useParams<{ botId?: string }>();
  const { data, isLoading, isError } = useAllChartBots();

  const bots = [...(data?.bots ?? [])].sort(
    (a, b) => (STATUS_RANK[a.status] ?? 9) - (STATUS_RANK[b.status] ?? 9),
  );
  const selectedId = botId ?? bots.find((b) => b.status === 'active')?.bot_id ?? bots[0]?.bot_id;

  return (
    <div className="bots-page">
      <SectionHeader title={t('bots.aiBots')} subtitle={t('bots.pageSubtitle')} />

      {isLoading && <LoadingSpinner />}
      {isError && <EmptyState title={t('bots.unavailableTitle')} message={t('bots.unavailableMsg')} />}
      {!isLoading && !isError && bots.length === 0 && (
        <EmptyState title={t('bots.noBotsTitle')} message={t('bots.noBotsMsg')} />
      )}

      {bots.length > 0 && (
        <div className="bots-page__grid">
          <div className="bots-page__list" role="list">
            {bots.map((bot) => (
              <BotRow key={bot.bot_id} bot={bot} selected={bot.bot_id === selectedId} />
            ))}
          </div>
          <div className="bots-page__detail">
            {selectedId !== undefined ? (
              <BotDetail botId={selectedId} />
            ) : (
              <EmptyState title={t('bots.selectBot')} message={t('bots.selectBotMsg')} />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function BotRow({ bot, selected }: { bot: BotView; selected: boolean }) {
  const { t } = useTranslation('trading');
  const pnl = bot.summary.net_realized_pnl;
  return (
    <Link
      to={`/bots/${bot.bot_id}`}
      className={`bot-row-card${selected ? ' bot-row-card--selected' : ''}`}
      role="listitem"
    >
      <div className="bot-row-card__top">
        <span className="bot-row-card__symbol">{bot.symbol}</span>
        <StatusBadge status={bot.status} />
      </div>
      <div className="bot-row-card__meta">
        {botStrategyLabel(bot)} · {bot.risk_profile}
      </div>
      <div className="bot-row-card__stats">
        <span className={pnl >= 0 ? 'text-green' : 'text-red'}>
          {pnl >= 0 ? '+' : ''}
          {fmt(pnl)}
        </span>
        <span className="bot-row-card__muted">{t('bots.trades', { n: bot.summary.trades })}</span>
        <span className="bot-row-card__muted">{ago(bot.activated_at ?? bot.created_at)}</span>
      </div>
    </Link>
  );
}
