import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { EmptyState, LoadingSpinner, MetricCard, MiniChart, SectionHeader, StatusBadge } from '@/components/ui';
import { BacktestDataCheck } from '@/components/backtest/BacktestDataCheck';
import {
  useBacktestJobs,
  useBacktestResult,
  useCompareBacktests,
  useCreateBacktest,
  useStrategyCatalog,
} from '@/hooks/useOps';
import type { BacktestJob, BacktestResultData, CatalogStrategy } from '@/types/ops';
import { reasonText } from '@/lib/strategies';

const INTERVALS = ['1m', '5m', '15m', '1h', '4h', '1d'];
const STATUS_ORDER = ['LIVE', 'VALIDATED', 'PAPER', 'SHADOW', 'EXPERIMENTAL', 'RETIRED', 'KILLED', 'PAUSED'];
const DEAD_LABELS = new Set(['RETIRED', 'KILLED', 'FAILED VALIDATION']);

/** What a link from a newly created strategy pre-selects (?strategy=&symbol=&interval=). */
interface LinkedSelection {
  readonly strategy: string | null;
  readonly symbol: string | null;
  readonly interval: string | null;
}

function linkedSelection(): LinkedSelection {
  const params = new URLSearchParams(window.location.search);
  const interval = params.get('interval');
  return {
    strategy: params.get('strategy'),
    symbol: params.get('symbol'),
    interval: interval !== null && INTERVALS.includes(interval) ? interval : null,
  };
}

/** The default window: the last 30 days, which a fresh stack is most likely to hold. */
const DEFAULT_WINDOW_DAYS = 30;
const DAY_MS = 24 * 60 * 60 * 1000;

function utcDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

function defaultWindow(): { readonly start: string; readonly end: string } {
  const now = Date.now();
  return { start: utcDate(now - DEFAULT_WINDOW_DAYS * DAY_MS), end: utcDate(now) };
}

function isoOrUndef(d: string): string | undefined {
  return d ? new Date(d).toISOString() : undefined;
}

export function BacktestPage() {
  const { t } = useTranslation('strategy');
  const catalog = useStrategyCatalog();
  const jobs = useBacktestJobs();
  const createBacktest = useCreateBacktest();

  const [linked] = useState(linkedSelection);
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    () => new Set(linked.strategy ? [linked.strategy] : []),
  );
  const [symbol, setSymbol] = useState(linked.symbol ?? 'BTC-USDT');
  const [interval, setInterval] = useState(linked.interval ?? '1h');
  const [initialWindow] = useState(defaultWindow);
  const [start, setStart] = useState(initialWindow.start);
  const [end, setEnd] = useState(initialWindow.end);
  const [slippageBps, setSlippageBps] = useState(5);
  const [feeBps, setFeeBps] = useState(10);
  const [leverage, setLeverage] = useState(1);
  const [capital, setCapital] = useState(100_000);
  const [overridesText, setOverridesText] = useState('');
  const [overrideError, setOverrideError] = useState<string | null>(null);
  const [resultJobId, setResultJobId] = useState<string | null>(null);
  const [compareIds, setCompareIds] = useState<readonly string[]>([]);

  const toggleCompare = (id: string) =>
    setCompareIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      if (prev.length >= 3) return prev; // v1 cap: max 3
      return [...prev, id];
    });

  const strategies = useMemo(() => catalog.data?.strategies ?? [], [catalog.data]);
  const grouped = useMemo(() => groupByStatus(strategies), [strategies]);

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const handleRun = () => {
    setOverrideError(null);
    let overrides: Record<string, unknown> | null = null;
    if (overridesText.trim().length > 0) {
      try {
        overrides = JSON.parse(overridesText) as Record<string, unknown>;
      } catch {
        setOverrideError(t('backtest.overridesInvalidJson'));
        return;
      }
    }
    const startIso = isoOrUndef(start);
    const endIso = isoOrUndef(end);
    if (startIso === undefined || endIso === undefined) return;
    createBacktest.mutate({
      strategy_ids: [...selected],
      symbol,
      interval,
      start: startIso,
      end: endIso,
      overrides,
      initial_capital: capital,
      slippage_bps: slippageBps,
      fee_rate_bps: feeBps,
      leverage,
      data_policy: 'available_only',
    });
  };

  const canRun = selected.size > 0 && !createBacktest.isPending;

  return (
    <div className="page-grid">
      <SectionHeader title={t('backtest.title')} subtitle={t('backtest.subtitle')} />

      <div className="backtest-grid">
        <section className="backtest-picker" data-testid="strategy-picker">
          <h3>{t('backtest.strategies')}</h3>
          {catalog.isLoading && <LoadingSpinner />}
          {catalog.isError && (
            <EmptyState title={t('backtest.catalogUnavailableTitle')} message={t('backtest.catalogUnavailableMsg')} />
          )}
          {STATUS_ORDER.filter((s) => grouped[s]?.length).map((label) => (
            <div key={label} className="backtest-picker__group">
              <div className="backtest-picker__group-head">
                <StatusBadge status={label} /> <span>{grouped[label].length}</span>
              </div>
              {grouped[label].map((s) => (
                <StrategyRow key={s.strategy_id} strategy={s} checked={selected.has(s.strategy_id)} onToggle={toggle} />
              ))}
            </div>
          ))}
        </section>

        <section className="backtest-form">
          <h3>{t('backtest.parameters')}</h3>
          <div className="backtest-form__grid">
            <Field label={t('backtest.fieldSymbol')}>
              <input value={symbol} onChange={(e) => setSymbol(e.target.value)} />
            </Field>
            <Field label={t('backtest.fieldInterval')}>
              <select value={interval} onChange={(e) => setInterval(e.target.value)}>
                {INTERVALS.map((i) => (
                  <option key={i}>{i}</option>
                ))}
              </select>
            </Field>
            <Field label={t('backtest.fieldStart')}>
              <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            </Field>
            <Field label={t('backtest.fieldEnd')}>
              <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            </Field>
            <Field label={t('backtest.fieldSlippage')}>
              <input type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
            </Field>
            <Field label={t('backtest.fieldFee')}>
              <input type="number" value={feeBps} onChange={(e) => setFeeBps(Number(e.target.value))} />
            </Field>
            <Field label={t('backtest.fieldLeverage')}>
              <input type="number" value={leverage} onChange={(e) => setLeverage(Number(e.target.value))} />
            </Field>
            <Field label={t('backtest.fieldCapital')}>
              <input type="number" value={capital} onChange={(e) => setCapital(Number(e.target.value))} />
            </Field>
          </div>

          <Field label={t('backtest.fieldOverrides')}>
            <textarea
              rows={2}
              placeholder='e.g. {"lookback_bars": 40}'
              value={overridesText}
              onChange={(e) => setOverridesText(e.target.value)}
            />
          </Field>
          {overridesText.trim().length > 0 && (
            <div className="text-yellow" data-testid="override-warning">
              {t('backtest.overrideWarning')}
            </div>
          )}
          {overrideError != null && <div className="text-red">{overrideError}</div>}

          <BacktestDataCheck
            symbol={symbol}
            interval={interval}
            start={isoOrUndef(start)}
            end={isoOrUndef(end)}
            onUseWindow={(from, to) => {
              setStart(from);
              setEnd(to);
            }}
          />

          <div className="backtest-form__actions">
            <button type="button" className="backtest-run" disabled={!canRun} onClick={handleRun}>
              {createBacktest.isPending
                ? t('backtest.submitting')
                : selected.size > 1
                  ? t('backtest.runMulti', { n: selected.size })
                  : t('backtest.run')}
            </button>
            {createBacktest.isError && (
              <span className="text-red" data-testid="create-error">
                {createBacktest.error instanceof Error ? createBacktest.error.message : t('backtest.failed')}
              </span>
            )}
            {createBacktest.isSuccess && (
              <span className="text-green">{t('backtest.jobsQueued', { n: createBacktest.data.jobs.length })}</span>
            )}
          </div>
        </section>
      </div>

      <BacktestJobsTable
        jobs={jobs.data?.jobs ?? []}
        activeResultId={resultJobId}
        compareIds={compareIds}
        onView={setResultJobId}
        onToggleCompare={toggleCompare}
      />

      {compareIds.length >= 2 && <CompareSection jobIds={compareIds} />}

      {resultJobId != null && <ResultPanel jobId={resultJobId} />}
    </div>
  );
}

interface CompareRun {
  readonly job_id: string;
  readonly job: { readonly strategy_id: string | null; readonly strategy_family: string } | null;
  readonly result: Record<string, number | null> | null;
}

function compareMetrics(t: TFunction<'strategy'>): readonly [string, string][] {
  return [
    ['net_pnl', t('backtest.metricNetPnl')],
    ['return_pct', t('backtest.metricReturnPct')],
    ['sharpe_ratio', t('backtest.metricSharpe')],
    ['sortino_ratio', t('backtest.metricSortino')],
    ['max_drawdown_pct', t('backtest.metricMaxDdPct')],
    ['win_rate', t('backtest.metricWinRate')],
    ['profit_factor', t('backtest.metricProfitFactor')],
    ['total_trades', t('backtest.metricTrades')],
  ];
}

function CompareSection({ jobIds }: { readonly jobIds: readonly string[] }) {
  const { t } = useTranslation('strategy');
  const compare = useCompareBacktests(jobIds);
  const runs = (compare.data?.runs ?? []) as readonly CompareRun[];
  return (
    <section className="backtest-result" data-testid="backtest-compare">
      <h3>{t('backtest.compareTitle', { n: jobIds.length })}</h3>
      {compare.isLoading && <LoadingSpinner />}
      {runs.length > 0 && (
        <table className="backtest-jobs">
          <thead>
            <tr>
              <th>{t('backtest.colMetric')}</th>
              {runs.map((r) => (
                <th key={r.job_id}>{r.job?.strategy_id ?? r.job?.strategy_family ?? r.job_id.slice(0, 8)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {compareMetrics(t).map(([key, label]) => (
              <tr key={key}>
                <td className="text-muted">{label}</td>
                {runs.map((r) => {
                  const v = r.result?.[key];
                  return <td key={r.job_id}>{v == null ? '—' : Number(v).toFixed(2)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function groupByStatus(strategies: readonly CatalogStrategy[]): Record<string, CatalogStrategy[]> {
  const out: Record<string, CatalogStrategy[]> = {};
  for (const s of strategies) {
    (out[s.status_label] ??= []).push(s);
  }
  return out;
}

/** Why a strategy is out of service, in the UI language (the catalog's own text is English). */
function deadWhy(t: TFunction<'strategy'>, strategy: CatalogStrategy): string {
  if (strategy.status_label === 'KILLED') return t('backtest.whyKilled');
  if (strategy.deactivation_reason == null) return t('backtest.whyRetiredBare');
  return t('backtest.whyRetired', { reason: reasonText(t, strategy.deactivation_reason) });
}

function StrategyRow({
  strategy,
  checked,
  onToggle,
}: {
  readonly strategy: CatalogStrategy;
  readonly checked: boolean;
  readonly onToggle: (id: string) => void;
}) {
  const { t } = useTranslation('strategy');
  const dead = DEAD_LABELS.has(strategy.status_label);
  return (
    <label className="backtest-picker__row" title={strategy.why ?? undefined}>
      <input
        type="checkbox"
        checked={checked}
        disabled={!strategy.backtestable}
        onChange={() => onToggle(strategy.strategy_id)}
      />
      <span className="backtest-picker__id">{strategy.strategy_id}</span>
      <span className="backtest-picker__family">{strategy.family}</span>
      {!strategy.backtestable && <span className="text-muted">{t('backtest.notBacktestable')}</span>}
      {dead && <span className="text-muted backtest-picker__why">{deadWhy(t, strategy)}</span>}
    </label>
  );
}

function BacktestJobsTable({
  jobs,
  activeResultId,
  compareIds,
  onView,
  onToggleCompare,
}: {
  readonly jobs: readonly BacktestJob[];
  readonly activeResultId: string | null;
  readonly compareIds: readonly string[];
  readonly onView: (jobId: string) => void;
  readonly onToggleCompare: (jobId: string) => void;
}) {
  const { t } = useTranslation('strategy');
  if (jobs.length === 0) return null;
  return (
    <table className="backtest-jobs" data-testid="backtest-jobs">
      <thead>
        <tr>
          <th>{t('backtest.colCmp')}</th>
          <th>{t('backtest.colStrategy')}</th>
          <th>{t('backtest.colStatus')}</th>
          <th>{t('backtest.colWindow')}</th>
          <th>{t('backtest.colOverride')}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {jobs.map((j) => {
          const inCompare = compareIds.includes(j.job_id);
          return (
            <tr key={j.job_id} className={j.job_id === activeResultId ? 'is-active' : undefined}>
              <td>
                {j.status === 'completed' && (
                  <input
                    type="checkbox"
                    aria-label={t('backtest.ariaCompare', { id: j.job_id })}
                    checked={inCompare}
                    disabled={!inCompare && compareIds.length >= 3}
                    onChange={() => onToggleCompare(j.job_id)}
                  />
                )}
              </td>
              <td>
                {j.strategy_id ?? j.strategy_family} <span className="text-muted">{j.symbol} {j.interval}</span>
              </td>
              <td>
                <StatusBadge status={j.status} />
                {j.error != null && <span className="text-red"> · {j.error.slice(0, 50)}</span>}
              </td>
              <td className="text-muted">
                {j.start.slice(0, 10)} → {j.end.slice(0, 10)}
              </td>
              <td>{j.is_research_override ? <span className="text-yellow">{t('backtest.research')}</span> : '—'}</td>
              <td>
                {j.status === 'completed' && (
                  <button type="button" className="backtest-jobs__view" onClick={() => onView(j.job_id)}>
                    {t('backtest.view')}
                  </button>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

// Metrics arrive from NUMERIC columns — historical payloads serialized them
// as strings ("337.77", "0E-8") and a bare .toFixed() white-screened the app.
// Coerce at the boundary and render '—' for anything non-numeric, ever.
function num(v: unknown): number | null {
  if (v == null) return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function fmt(v: unknown, digits = 2): string {
  const n = num(v);
  return n === null ? '—' : n.toFixed(digits);
}

function ResultPanel({ jobId }: { readonly jobId: string }) {
  const { t } = useTranslation('strategy');
  const result = useBacktestResult(jobId, true);
  if (result.isLoading) return <LoadingSpinner />;
  if (result.isError || result.data == null) {
    return <EmptyState title={t('backtest.resultUnavailableTitle')} message={t('backtest.resultUnavailableMsg')} />;
  }
  const { job, result: r } = result.data;
  const warnings = r.warnings ?? [];
  const netPnl = num(r.net_pnl);
  const winRate = num(r.win_rate);
  return (
    <section className="backtest-result" data-testid="backtest-result">
      <h3>
        {t('backtest.resultTitle', { strategy: job.strategy_id ?? job.strategy_family })}{' '}
        <StatusBadge status={String((job.overrides && 'research') || 'baseline')} label={job.config_source} />
        <span className="text-muted">
          {t('backtest.resultMeta', { sha: job.code_git_sha ?? 'nosha', engine: job.engine_version })}
        </span>
      </h3>

      {warnings.length > 0 && (
        <ul className="backtest-warnings" data-testid="backtest-warnings">
          {warnings.map((w) => (
            <li key={w} className="text-yellow">
              ⚠ {w}
            </li>
          ))}
        </ul>
      )}

      <div className="backtest-metrics">
        <MetricCard label={t('backtest.cardNetPnl')} value={fmt(netPnl)} variant={(netPnl ?? 0) >= 0 ? 'success' : 'danger'} />
        <MetricCard label={t('backtest.cardReturn')} value={fmt(r.return_pct)} suffix="%" />
        <MetricCard label={t('backtest.cardSharpe')} value={fmt(r.sharpe_ratio)} />
        <MetricCard label={t('backtest.cardSortino')} value={fmt(r.sortino_ratio)} />
        <MetricCard label={t('backtest.cardMaxDd')} value={fmt(r.max_drawdown_pct)} suffix="%" />
        <MetricCard label={t('backtest.cardWinRate')} value={winRate === null ? '—' : (winRate * 100).toFixed(1)} suffix="%" />
        <MetricCard label={t('backtest.cardProfitFactor')} value={fmt(r.profit_factor)} />
        <MetricCard label={t('backtest.cardTrades')} value={num(r.total_trades) ?? 0} />
        <MetricCard label={t('backtest.cardAvgTrade')} value={fmt(r.avg_trade)} />
        <MetricCard label={t('backtest.cardFees')} value={fmt(r.fees_paid)} />
        <MetricCard label={t('backtest.cardLong')} value={`${num(r.long_count) ?? 0} · ${fmt(r.long_pnl, 0)}`} />
        <MetricCard label={t('backtest.cardShort')} value={`${num(r.short_count) ?? 0} · ${fmt(r.short_pnl, 0)}`} />
      </div>

      <div className="backtest-curves">
        <Curve title={t('backtest.curveEquity')} points={r.equity_curve ?? []} color="var(--color-green)" />
        <Curve title={t('backtest.curveDrawdown')} points={r.drawdown_curve ?? []} color="var(--color-red, #e5484d)" />
      </div>

      <TradesTable trades={r.trades ?? []} />
    </section>
  );
}

function Curve({
  title,
  points,
  color,
}: {
  readonly title: string;
  readonly points: BacktestResultData['equity_curve'];
  readonly color: string;
}) {
  const { t } = useTranslation('strategy');
  const data = points
    .map(([timestamp, value]) => ({ timestamp, value: num(value) }))
    .filter((p): p is { timestamp: string; value: number } => p.value !== null);
  return (
    <div className="backtest-curve">
      <div className="backtest-curve__title">{title}</div>
      {data.length > 0 ? (
        <MiniChart data={data} color={color} height={80} width={480} showTooltip />
      ) : (
        <span className="text-muted">{t('backtest.noData')}</span>
      )}
    </div>
  );
}

function TradesTable({ trades }: { readonly trades: BacktestResultData['trades'] }) {
  const { t } = useTranslation('strategy');
  if (trades.length === 0) return <div className="text-muted">{t('backtest.noTrades')}</div>;
  const shown = trades.slice(0, 100);
  return (
    <details className="backtest-trades">
      <summary>
        {t('backtest.tradesSummary', { n: trades.length })}
        {trades.length > 100 ? t('backtest.tradesShowing') : ''}
      </summary>
      <table>
        <thead>
          <tr>
            <th>{t('backtest.colNum')}</th>
            <th>{t('backtest.colDir')}</th>
            <th>{t('backtest.colEntry')}</th>
            <th>{t('backtest.colExit')}</th>
            <th>{t('backtest.colPnl')}</th>
            <th>{t('backtest.colReason')}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((t) => (
            <tr key={t.seq}>
              <td>{t.seq}</td>
              <td>{t.direction}</td>
              <td className="text-muted">{t.entry_at.slice(5, 16)} @ {fmt(t.entry_price)}</td>
              <td className="text-muted">{t.exit_at?.slice(5, 16) ?? '—'} @ {fmt(t.exit_price)}</td>
              <td className={(num(t.pnl) ?? 0) >= 0 ? 'text-green' : 'text-red'}>{fmt(t.pnl)}</td>
              <td className="text-muted">{t.exit_reason ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function Field({ label, children }: { readonly label: string; readonly children: React.ReactNode }) {
  return (
    <label className="backtest-field">
      <span>{label}</span>
      {children}
    </label>
  );
}
