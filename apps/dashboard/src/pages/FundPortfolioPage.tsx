import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { compactTry } from '@/components/funds/columns';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { fmtDate, fmtPct } from '@/lib/format';
import type { FundHolding, HoldingInput } from '@/types/funds';

const DASH = '–';

/**
 * The operator's own fund book, entered by hand.
 *
 * These are notes, not positions the platform manages: nothing here sizes,
 * checks risk or places an order, and it cannot — TEFAS orders go through a bank
 * or broker and no retail API exists for them.
 *
 * The page has one editorial commitment, the same one the rest of the lane has:
 * a nominal gain is not the answer. Every figure is shown beside what the same
 * money would have been worth in a deposit account over the same days, because
 * in this market a position can be up 19% and still be a loss.
 */
export function FundPortfolioPage() {
  const { t } = useTranslation('funds');
  const queryClient = useQueryClient();
  const [form, setForm] = useState<HoldingInput>({
    fon_kodu: '',
    adet: 0,
    birim_maliyet: 0,
    alim_tarihi: '',
  });
  const [error, setError] = useState<string | null>(null);

  const portfolio = useQuery({
    queryKey: ['fund-holdings'],
    queryFn: fundsApi.holdings,
    staleTime: 5 * 60_000,
    retry: false,
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['fund-holdings'] });

  const add = useMutation({
    mutationFn: fundsApi.addHolding,
    onSuccess: () => {
      setError(null);
      setForm({ fon_kodu: '', adet: 0, birim_maliyet: 0, alim_tarihi: '' });
      void invalidate();
    },
    onError: (e: Error) => setError(e.message),
  });

  const remove = useMutation({
    mutationFn: fundsApi.removeHolding,
    onSuccess: () => void invalidate(),
    onError: (e: Error) => setError(e.message),
  });

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    add.mutate({ ...form, fon_kodu: form.fon_kodu.trim().toLocaleUpperCase('tr') });
  };

  const summary = portfolio.data?.summary;

  return (
    <section className="page" aria-labelledby="fund-portfolio-heading">
      <header className="page__head">
        <Link to="/funds" className="funds-back">
          {t('detail.back')}
        </Link>
        <h1 id="fund-portfolio-heading">{t('portfolio.title')}</h1>
        <p className="text-muted">{t('portfolio.subtitle')}</p>
      </header>

      {/* Stated once: these are records, and nothing acts on them. */}
      <p className="callout callout--warn">{t('portfolio.notATradingSurface')}</p>

      {portfolio.isLoading && <LoadingSpinner />}
      {portfolio.isError && (
        <EmptyState title={t('portfolio.error')} message={(portfolio.error as Error).message} />
      )}

      {summary && (
        <div className="funds-detail__facts">
          <Fact label={t('portfolio.positions')} value={String(summary.pozisyon)} />
          <Fact label={t('portfolio.cost')} value={compactTry(summary.toplam_maliyet)} />
          <Fact label={t('portfolio.value')} value={compactTry(summary.toplam_deger)} />
          <Fact
            label={t('portfolio.pnl')}
            value={compactTry(summary.toplam_kar_zarar)}
            tone={toneOf(summary.toplam_kar_zarar)}
          />
          <Fact
            label={t('portfolio.return')}
            value={fmtPct(summary.toplam_getiri_pct, 1, { signed: true })}
            tone={toneOf(summary.toplam_getiri_pct)}
          />
          {/* The figure the page exists for: everything above can be positive
              while this one is not. */}
          <Fact
            label={t('portfolio.vsCash')}
            value={compactTry(summary.nakit_farki)}
            tone={toneOf(summary.nakit_farki)}
          />
        </div>
      )}

      {summary && summary.degerlenemeyen > 0 && (
        <p className="text-muted funds-chart__note">
          {t('portfolio.partialTotals', {
            count: summary.degerlenemeyen,
            cost: compactTry(summary.degerlenen_maliyet),
          })}
        </p>
      )}

      <h2 className="funds-section-title">{t('portfolio.addTitle')}</h2>
      <form className="funds-holding-form" onSubmit={submit}>
        <label>
          <span className="text-muted">{t('table.code')}</span>
          <input
            required
            value={form.fon_kodu}
            maxLength={16}
            onChange={(e) => setForm({ ...form, fon_kodu: e.target.value })}
            placeholder="AAV"
          />
        </label>
        <label>
          <span className="text-muted">{t('portfolio.units')}</span>
          <input
            required
            type="number"
            step="any"
            min="0"
            value={form.adet || ''}
            onChange={(e) => setForm({ ...form, adet: Number(e.target.value) })}
          />
        </label>
        <label>
          <span className="text-muted">{t('portfolio.unitCost')}</span>
          <input
            required
            type="number"
            step="any"
            min="0"
            value={form.birim_maliyet || ''}
            onChange={(e) => setForm({ ...form, birim_maliyet: Number(e.target.value) })}
          />
        </label>
        <label>
          <span className="text-muted">{t('portfolio.purchaseDate')}</span>
          <input
            required
            type="date"
            value={form.alim_tarihi}
            onChange={(e) => setForm({ ...form, alim_tarihi: e.target.value })}
          />
        </label>
        <label className="funds-holding-form__note">
          <span className="text-muted">{t('portfolio.note')}</span>
          <input
            value={form.not_metni ?? ''}
            maxLength={500}
            onChange={(e) => setForm({ ...form, not_metni: e.target.value || null })}
          />
        </label>
        <button type="submit" className="funds-lens funds-ai" disabled={add.isPending}>
          {add.isPending ? t('portfolio.saving') : t('portfolio.add')}
        </button>
      </form>
      {error && <p className="callout callout--warn">{error}</p>}

      {portfolio.data && portfolio.data.holdings.length === 0 && (
        <EmptyState title={t('portfolio.emptyTitle')} message={t('portfolio.emptyBody')} />
      )}

      {portfolio.data && portfolio.data.holdings.length > 0 && (
        <div className="funds-table-wrap">
          <table className="data-table funds-table">
            <thead>
              <tr>
                <th>{t('table.code')}</th>
                <th className="funds-col-name">{t('table.name')}</th>
                <th className="funds-cell--num">{t('portfolio.units')}</th>
                <th className="funds-cell--num">{t('portfolio.unitCost')}</th>
                <th className="funds-cell--num">{t('portfolio.lastPrice')}</th>
                <th className="funds-cell--num">{t('portfolio.cost')}</th>
                <th className="funds-cell--num">{t('portfolio.value')}</th>
                <th className="funds-cell--num">{t('portfolio.return')}</th>
                <th className="funds-cell--num">{t('portfolio.vsCash')}</th>
                <th className="funds-cell--num">{t('portfolio.weight')}</th>
                <th className="funds-cell--num">{t('portfolio.held')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {portfolio.data.holdings.map((h) => (
                <HoldingRow key={h.holding_id} holding={h} onRemove={() => remove.mutate(h.holding_id)} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function toneOf(value: number | null): string | undefined {
  if (value === null) return undefined;
  return value > 0 ? 'pos' : value < 0 ? 'neg' : undefined;
}

function Num({ value, signed = false }: { readonly value: number | null; readonly signed?: boolean }) {
  if (value === null) return <span className="text-muted">{DASH}</span>;
  const tone = toneOf(value);
  return (
    <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>
      {signed ? fmtPct(value, 1, { signed: true }) : compactTry(value)}
    </span>
  );
}

function HoldingRow({
  holding,
  onRemove,
}: {
  readonly holding: FundHolding;
  readonly onRemove: () => void;
}) {
  const { t } = useTranslation('funds');
  return (
    <tr>
      <td>
        <Link to={`/funds/${holding.fon_kodu}`} className="funds-code funds-code--link">
          {holding.fon_kodu}
        </Link>
      </td>
      <td className="funds-col-name" title={holding.not_metni ?? undefined}>
        {holding.fon_unvan ?? DASH}
      </td>
      <td className="funds-cell--num funds-num">{holding.adet.toLocaleString('en-US')}</td>
      <td className="funds-cell--num funds-num">{holding.birim_maliyet.toFixed(6)}</td>
      <td className="funds-cell--num funds-num">
        {holding.son_fiyat === null ? DASH : holding.son_fiyat.toFixed(6)}
      </td>
      <td className="funds-cell--num">
        <Num value={holding.maliyet} />
      </td>
      {/* A split makes the recorded unit count stale, so the valuation is
          withheld and labelled rather than computed from a number the fund has
          since restated. */}
      {holding.bolunme_var ? (
        <td className="funds-cell--num text-muted" colSpan={4} title={t('portfolio.splitHint')}>
          {t('portfolio.splitBlocked')}
        </td>
      ) : (
        <>
          <td className="funds-cell--num">
            <Num value={holding.deger} />
          </td>
          <td className="funds-cell--num">
            <Num value={holding.getiri_pct} signed />
          </td>
          <td className="funds-cell--num">
            <Num value={holding.nakit_farki} />
          </td>
          <td className="funds-cell--num funds-num">
            {holding.agirlik_pct === null ? DASH : `${holding.agirlik_pct.toFixed(0)}%`}
          </td>
        </>
      )}
      <td className="funds-cell--num funds-num" title={fmtDate(holding.alim_tarihi)}>
        {holding.gun_sayisi === null ? DASH : t('portfolio.days', { count: holding.gun_sayisi })}
      </td>
      <td>
        <button type="button" className="funds-remove" onClick={onRemove} aria-label={t('portfolio.remove')}>
          ×
        </button>
      </td>
    </tr>
  );
}

function Fact({
  label,
  value,
  tone,
}: {
  readonly label: string;
  readonly value: string;
  readonly tone?: string;
}) {
  return (
    <div className="funds-fact">
      <span className="funds-fact__label">{label}</span>
      <span className={tone ? `funds-fact__value funds-num--${tone}` : 'funds-fact__value'}>{value}</span>
    </div>
  );
}
