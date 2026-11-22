import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, DataTable, MiniChart, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import {
  mockPortfolioSnapshot,
  mockExposure,
  mockPnlAttribution,
  mockAllocations,
  mockEquityCurve,
} from '@/mocks/data';

interface AssetExposure {
  readonly symbol: string;
  readonly long: number;
  readonly short: number;
  readonly net: number;
  readonly pct: number;
}

interface StrategyExposure {
  readonly strategyId: string;
  readonly notional: number;
  readonly pct: number;
  readonly positionCount: number;
}

interface PnlRow {
  readonly strategyId: string;
  readonly realized: number;
  readonly unrealized: number;
  readonly total: number;
}

interface AllocRow {
  readonly strategyId: string;
  readonly allocatedWeight: number;
  readonly currentWeight: number;
  readonly maxWeight: number;
}

function buildAssetExposureCols(t: TFunction<'trading'>): ReadonlyArray<Column<AssetExposure>> {
  return [
  { key: 'symbol', header: t('portfolio.colAsset'), sortable: true },
  {
    key: 'long',
    header: t('portfolio.colLong'),
    align: 'right',
    render: (row) => <span className="text-green font-mono">${row.long.toLocaleString()}</span>,
  },
  {
    key: 'short',
    header: t('portfolio.colShort'),
    align: 'right',
    render: (row) => (
      <span className={row.short > 0 ? 'text-red font-mono' : 'font-mono'}>
        {row.short > 0 ? `$${row.short.toLocaleString()}` : '\u2014'}
      </span>
    ),
  },
  {
    key: 'net',
    header: t('portfolio.colNet'),
    align: 'right',
    sortable: true,
    render: (row) => (
      <span className={`${row.net >= 0 ? 'text-green' : 'text-red'} font-mono`}>
        ${row.net.toLocaleString()}
      </span>
    ),
  },
  {
    key: 'pct',
    header: t('portfolio.colPctPortfolio'),
    align: 'right',
    render: (row) => <span className="font-mono">{row.pct.toFixed(1)}%</span>,
  },
  ];
}

function buildStrategyExposureCols(t: TFunction<'trading'>): ReadonlyArray<Column<StrategyExposure>> {
  return [
  { key: 'strategyId', header: t('cols.strategy'), sortable: true },
  {
    key: 'notional',
    header: t('portfolio.colNotional'),
    align: 'right',
    sortable: true,
    render: (row) => <span className="font-mono">${row.notional.toLocaleString()}</span>,
  },
  {
    key: 'pct',
    header: t('portfolio.colPctExposure'),
    align: 'right',
    render: (row) => <span className="font-mono">{row.pct.toFixed(1)}%</span>,
  },
  { key: 'positionCount', header: t('portfolio.colPositions'), align: 'right' },
  ];
}

function buildPnlCols(t: TFunction<'trading'>): ReadonlyArray<Column<PnlRow>> {
  return [
  { key: 'strategyId', header: t('cols.strategy'), sortable: true },
  {
    key: 'realized',
    header: t('portfolio.colRealized'),
    align: 'right',
    render: (row) => (
      <span className={`${row.realized >= 0 ? 'text-green' : 'text-red'} font-mono`}>
        ${row.realized.toFixed(2)}
      </span>
    ),
  },
  {
    key: 'unrealized',
    header: t('portfolio.colUnrealized'),
    align: 'right',
    render: (row) => (
      <span className={`${row.unrealized >= 0 ? 'text-green' : 'text-red'} font-mono`}>
        ${row.unrealized.toFixed(2)}
      </span>
    ),
  },
  {
    key: 'total',
    header: t('portfolio.colTotal'),
    align: 'right',
    sortable: true,
    render: (row) => (
      <span className={`${row.total >= 0 ? 'text-green' : 'text-red'} font-mono font-semibold`}>
        ${row.total.toFixed(2)}
      </span>
    ),
  },
  ];
}

function buildAllocCols(t: TFunction<'trading'>): ReadonlyArray<Column<AllocRow>> {
  return [
  { key: 'strategyId', header: t('cols.strategy') },
  {
    key: 'allocatedWeight',
    header: t('portfolio.colTarget'),
    align: 'right',
    render: (row) => <span className="font-mono">{(row.allocatedWeight * 100).toFixed(0)}%</span>,
  },
  {
    key: 'currentWeight',
    header: t('portfolio.colCurrent'),
    align: 'right',
    render: (row) => <span className="font-mono">{(row.currentWeight * 100).toFixed(0)}%</span>,
  },
  {
    key: 'maxWeight',
    header: t('portfolio.colMax'),
    align: 'right',
    render: (row) => <span className="font-mono">{(row.maxWeight * 100).toFixed(0)}%</span>,
  },
  {
    key: 'drift',
    header: t('portfolio.colDrift'),
    align: 'right',
    render: (row) => {
      const drift = ((row.currentWeight - row.allocatedWeight) / row.allocatedWeight) * 100;
      return (
        <span className={`font-mono ${Math.abs(drift) > 10 ? 'text-yellow' : 'text-secondary'}`}>
          {drift > 0 ? '+' : ''}{drift.toFixed(1)}%
        </span>
      );
    },
  },
  ];
}

export function PortfolioPage() {
  const { t } = useTranslation('trading');
  const assetExposureCols = useMemo(() => buildAssetExposureCols(t), [t]);
  const strategyExposureCols = useMemo(() => buildStrategyExposureCols(t), [t]);
  const pnlCols = useMemo(() => buildPnlCols(t), [t]);
  const allocCols = useMemo(() => buildAllocCols(t), [t]);
  const snap = mockPortfolioSnapshot;

  const equityData = useMemo(
    () => mockEquityCurve.map((p) => ({ value: p.equity })),
    [],
  );

  const drawdownData = useMemo(
    () => mockEquityCurve.map((p) => ({ value: p.drawdown })),
    [],
  );

  return (
    <div className="page-grid">
      <SectionHeader title={t('portfolio.title')} subtitle={t('portfolio.subtitle')} />

      <div className="kpi-row">
        <MetricCard label={t('kpi.totalEquity')} value={snap.totalEquity.toLocaleString('en-US')} prefix="$" />
        <MetricCard label={t('kpi.availableBalance')} value={snap.availableBalance.toLocaleString('en-US')} prefix="$" />
        <MetricCard label={t('kpi.marginUsed')} value={snap.marginUsed.toLocaleString('en-US')} prefix="$" />
        <MetricCard
          label={t('portfolio.concentration')}
          value={snap.concentrationHhi.toFixed(2)}
          variant={snap.concentrationHhi > 0.35 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('portfolio.drawdown')}
          value={snap.drawdownFromPeak.toFixed(2)}
          suffix="%"
          variant={snap.drawdownFromPeak > 5 ? 'danger' : 'default'}
        />
      </div>

      <div className="section-grid section-grid--2">
        <div className="card">
          <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
            {t('portfolio.equity24h')}
          </span>
          <MiniChart data={equityData} width={420} height={100} color="var(--color-primary)" />
        </div>
        <div className="card">
          <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
            {t('portfolio.drawdown24h')}
          </span>
          <MiniChart data={drawdownData} width={420} height={100} color="var(--color-red)" />
        </div>
      </div>

      <div className="section-grid section-grid--2">
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('portfolio.exposureByAsset')}</span>
          </div>
          <DataTable
            columns={assetExposureCols}
            data={mockExposure.byAsset}
            keyExtractor={(r) => r.symbol}
            compact
          />
        </div>
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('portfolio.exposureByStrategy')}</span>
          </div>
          <DataTable
            columns={strategyExposureCols}
            data={mockExposure.byStrategy}
            keyExtractor={(r) => r.strategyId}
            compact
          />
        </div>
      </div>

      <div className="section-grid section-grid--2">
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('portfolio.pnlAttribution')}</span>
          </div>
          <DataTable
            columns={pnlCols}
            data={mockPnlAttribution.byStrategy}
            keyExtractor={(r) => r.strategyId}
            compact
          />
        </div>
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('portfolio.capitalAllocation')}</span>
          </div>
          <DataTable
            columns={allocCols}
            data={mockAllocations}
            keyExtractor={(r) => r.strategyId}
            compact
          />
        </div>
      </div>
    </div>
  );
}
