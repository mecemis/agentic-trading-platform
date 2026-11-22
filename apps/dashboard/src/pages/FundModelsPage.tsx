import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { fmtPct } from '@/lib/format';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import {
  ANALYSIS_QUERY_ROOT,
  readAnalysisCache,
  writeAnalysisCache,
} from '@/components/narrative/analysis/analysisCache';
import { formatAiBackend } from '@/lib/aiBackend';
import { fmtDate, fmtTime } from '@/lib/format';
import type {
  AllocationProposalResponse,
  GoalKey,
  ModelPick,
  ModelPortfolio,
} from '@/types/funds';

const GOALS: readonly GoalKey[] = ['enflasyondan_koru', 'mevduati_yen', 'uzun_vadeli_buyume'];

const DASH = '–';

/** One AI-weighted mix: the proposal that set the weights, and the mix the
 *  deterministic builder produced from them. Cached together — a mix without
 *  the reasoning behind it cannot be judged. */
interface AiMix {
  readonly mix: ModelPortfolio;
  readonly read: AllocationProposalResponse;
}

/**
 * Ready-made fund mixes, built for a goal.
 *
 * The page carries one warning that is not boilerplate. Past return does not
 * select these funds — persistence was measured over five years of TEFAS data
 * and there is none — so the mix's own trailing return is shown ONLY beside
 * what the category median did at the same weights. The gap between the two is
 * the selection effect, and on the growth mix it is nearly 40 percentage
 * points. A reader shown the first number alone would take an accident of which
 * funds were picked for the allocation's merit.
 */
export function FundModelsPage() {
  const { t } = useTranslation('funds');
  const queryClient = useQueryClient();
  const [goal, setGoal] = useState<GoalKey>('enflasyondan_koru');
  const [amount, setAmount] = useState<number>(100_000);
  const [applied, setApplied] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const controls = useAnalysisControls();
  //: Whether the AI mix or the deterministic one is on screen. Separate from
  //: whether a proposal EXISTS: switching back to the default must not throw
  //: away a result that cost an LLM call to produce.
  //:
  //: Defaults to showing it, because a cached proposal is one the operator
  //: asked for and has not replaced — coming back to this page should land on
  //: what they were last looking at. With nothing cached it falls through to
  //: the deterministic mix on its own.
  const [showAi, setShowAi] = useState(true);

  const model = useQuery({
    queryKey: ['fund-model', goal],
    queryFn: () => fundsApi.model(goal),
    staleTime: 30 * 60_000,
    retry: false,
  });

  const apply = useMutation({
    mutationFn: async (payload: ModelPortfolio) => {
      // One record per pick, at today's NAV. TEFAS fills at the NEXT session's
      // price, so the cost written here is an estimate the operator corrects
      // after the fill — which is why the note says so.
      const rows = await fundsApi.radar();
      const priceOf = new Map(rows.funds.map((f) => [f.fon_kodu, f.fiyat]));
      const today = new Date().toISOString().slice(0, 10);
      for (const pick of payload.picks) {
        const price = priceOf.get(pick.fon_kodu);
        if (!price) continue;
        await fundsApi.addHolding({
          fon_kodu: pick.fon_kodu,
          adet: (amount * (pick.agirlik_pct / 100)) / price,
          birim_maliyet: price,
          alim_tarihi: today,
          not_metni: t('models.appliedNote', { goal: t(`models.goal.${payload.goal}`) }),
        });
      }
      return payload.picks.length;
    },
    onSuccess: (count) => {
      setError(null);
      setApplied(t('models.applied', { count }));
      void queryClient.invalidateQueries({ queryKey: ['fund-holdings'] });
    },
    onError: (e: Error) => setError(e.message),
  });

  // Cached exactly like every other analysis on the platform: keyed by goal and
  // backend, kept until the operator re-runs it, mirrored to localStorage so it
  // survives a reload. Before this the proposal lived in component state and a
  // tab change threw away an LLM call the operator had waited on.
  const allocKey = [ANALYSIS_QUERY_ROOT, 'fund-allocation', goal, controls.backend ?? null];
  const allocate = useQuery<AiMix, Error>({
    queryKey: allocKey,
    queryFn: async () => {
      const goals = await fundsApi.modelGoals();
      // The AI is only ever offered categories the builder can weight, so it is
      // never asked for one with no defined role.
      const allowed = Object.keys(goals.roles);
      const read = await fundsApi.proposeAllocation(
        t(`models.goal.${goal}`),
        t('models.horizonForAi'),
        allowed,
        controls.backend,
      );
      const weights = Object.fromEntries(
        read.analysis.allocation.map((a) => [a.kategori, a.agirlik_pct]),
      );
      const mix = await fundsApi.buildCustom(weights, `ai-${goal}`);
      const result = { mix, read };
      writeAnalysisCache(allocKey, result);
      return result;
    },
    enabled: false, // never auto-run — an LLM call is the operator's to trigger
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    initialData: () => readAnalysisCache<AiMix>(allocKey)?.data,
    initialDataUpdatedAt: () => readAnalysisCache<AiMix>(allocKey)?.at,
  });
  const aiMix = allocate.data;
  // Cached results are keyed by goal, so switching goals shows the proposal
  // that belongs to THIS goal or nothing — never one goal's weights under
  // another goal's name.
  const active = showAi && aiMix ? aiMix.mix : model.data;
  const profile = active?.profil;
  const short = active
    ? Object.entries(active.gerceklesen_agirlik).filter(([, w]) => w === 0).map(([c]) => c)
    : [];

  return (
    <section className="page" aria-labelledby="fund-models-heading">
      <header className="page__head">
        <Link to="/funds" className="funds-back">
          {t('detail.back')}
        </Link>
        <h1 id="fund-models-heading">{t('models.title')}</h1>
        <p className="text-muted">{t('models.subtitle')}</p>
      </header>

      <p className="callout callout--warn">{t('models.howBuilt')}</p>

      <div className="funds-lenses funds-goal-picker" role="group" aria-label={t('models.goalLabel')}>
        {GOALS.map((option) => (
          <button
            key={option}
            type="button"
            className={`funds-lens${goal === option ? ' funds-lens--active' : ''}`}
            onClick={() => {
              setGoal(option);
              setApplied(null);
              // No reset here: the query is keyed by goal, so this goal's own
              // proposal appears if one is cached and the deterministic mix does
              // if not. Clearing the flag would hide a result the operator
              // already paid for.
            }}
          >
            {t(`models.goal.${option}`)}
          </button>
        ))}
      </div>
      <p className="text-muted funds-chart__note">{t(`models.goalHint.${goal}`)}</p>

      <div className="funds-holding-form">
        {/* Same picker the analysis modals carry. Without it this page silently
            used whatever backend happened to be the runtime default, and the
            operator could not tell which model wrote the weights. */}
        {/* Optional-chained: a backends response that arrives malformed should
            cost the page its dropdown, not white-screen the whole mix. */}
        {(controls.backends?.backends?.length ?? 0) > 0 && (
          <select
            className="nrv-an__source text-xs font-mono"
            value={controls.backend ?? controls.backends?.default}
            onChange={(e) => controls.setBackend(e.target.value)}
            disabled={allocate.isFetching}
            data-testid="ai-source-select"
            aria-label={t('aiShell.ariaBackend', { ns: 'common' })}
          >
            {(controls.backends?.backends ?? []).map((b) => (
              <option key={b} value={b}>
                {b === controls.backends?.default
                  ? t('aiShell.defaultSuffix', { ns: 'common', backend: formatAiBackend(b) })
                  : formatAiBackend(b)}
              </option>
            ))}
          </select>
        )}
        <button
          type="button"
          className="funds-lens funds-ai"
          disabled={allocate.isFetching || !controls.aiAvailable}
          onClick={() => {
            setError(null);
            setShowAi(true);
            void allocate.refetch();
          }}
        >
          {allocate.isFetching
            ? t('ai.allocRunning')
            : aiMix
              ? t('ai.allocRerun')
              : t('ai.allocRun')}
        </button>
        {aiMix && (
          <button
            type="button"
            className="funds-lens"
            onClick={() => setShowAi((on) => !on)}
          >
            {showAi ? t('models.backToDefault') : t('models.backToAi')}
          </button>
        )}
      </div>
      <p className="text-muted funds-chart__note">{t('ai.allocHint')}</p>
      {allocate.isError && (
        <p className="callout callout--warn">
          {t('aiShell.failed', { ns: 'common', error: String(allocate.error?.message ?? '') })}
        </p>
      )}
      {aiMix && (
        // Which model produced it and when, because a cached result can be days
        // old and the mix it names is built from that day's fund data.
        <p className="text-muted funds-chart__note">
          {formatAiBackend(aiMix.read.backend)} · {aiMix.read.model} ·{' '}
          {t('aiShell.metaData', { ns: 'common' })} {fmtDate(aiMix.read.snapshot_generated_at)} ·{' '}
          {t('aiShell.metaRan', { ns: 'common' })} {fmtTime(allocate.dataUpdatedAt)} ·{' '}
          {t('ai.allocCached')}
        </p>
      )}

      {showAi && aiMix && (
        <section className="eq-analysis__section eq-analysis__contrarian">
          <h4>{t('ai.allocMarketRead')}</h4>
          <p>{aiMix.read.analysis.market_read}</p>
          <ul>
            {aiMix.read.analysis.allocation.map((a) => (
              <li key={a.kategori}>
                <strong>
                  {a.agirlik_pct.toFixed(0)}% {a.kategori}
                </strong>{' '}
                <span className="text-muted">
                  [{t(`ai.exposureLabel.${a.exposure}` as 'ai.exposureLabel.gold')}]
                </span>
                <br />
                {a.rationale}
              </li>
            ))}
          </ul>
          {aiMix.read.analysis.what_would_change_it.length > 0 && (
            <p className="text-muted eq-analysis__sub">
              {t('ai.allocWouldChange')}: {aiMix.read.analysis.what_would_change_it.join(' · ')}
            </p>
          )}
        </section>
      )}

      {model.isLoading && <LoadingSpinner />}
      {model.isError && <EmptyState title={t('models.error')} message={(model.error as Error).message} />}

      {active && profile && (
        <>
          <div className="funds-detail__facts">
            <Fact label={t('models.volCeiling')} value={fmtPct(profile.volatilite_ust_sinir, 1)} />
            <Fact label={t('models.ddCeiling')} value={fmtPct(profile.en_derin_dusus_ust_sinir, 1)} />
            <Fact label={t('models.funds')} value={String(active.picks.length)} />
          </div>

          {/* The two return figures always appear together. Alone, the first
              would read as what this mix earns. */}
          <h2 className="funds-section-title">{t('models.pastTitle')}</h2>
          <p className="text-muted funds-chart__note">{t('models.pastNote')}</p>
          <div className="funds-detail__facts">
            <Fact
              label={t('models.selectedReal')}
              value={fmtPct(profile.reel_getiri_1y, 1, { signed: true })}
            />
            <Fact
              label={t('models.medianReal')}
              value={fmtPct(profile.medyan_reel_getiri_1y, 1, { signed: true })}
            />
            <Fact
              label={t('models.selectionEffect')}
              value={
                profile.reel_getiri_1y !== null && profile.medyan_reel_getiri_1y !== null
                  ? fmtPct(profile.reel_getiri_1y - profile.medyan_reel_getiri_1y, 1, { signed: true })
                  : DASH
              }
            />
          </div>

          {short.length > 0 && (
            <p className="callout callout--warn">{t('models.short', { categories: short.join(', ') })}</p>
          )}

          <h2 className="funds-section-title">{t('models.mixTitle')}</h2>
          <div className="funds-table-wrap">
            <table className="data-table funds-table">
              <thead>
                <tr>
                  <th>{t('table.code')}</th>
                  <th className="funds-col-name">{t('table.name')}</th>
                  <th className="funds-col-category">{t('table.category')}</th>
                  <th className="funds-cell--num">{t('models.weight')}</th>
                  <th className="funds-cell--num">{t('table.volatility')}</th>
                  <th className="funds-cell--num">{t('table.maxDrawdown')}</th>
                  <th className="funds-cell--num">{t('table.consistency')}</th>
                  <th>{t('models.why')}</th>
                </tr>
              </thead>
              <tbody>
                {active.picks.map((pick) => (
                  <PickRow key={pick.fon_kodu} pick={pick} />
                ))}
              </tbody>
            </table>
          </div>

          <h2 className="funds-section-title">{t('models.applyTitle')}</h2>
          <p className="text-muted funds-chart__note">{t('models.applyNote')}</p>
          <div className="funds-holding-form">
            <label>
              <span className="text-muted">{t('models.amount')}</span>
              <input
                type="number"
                min="0"
                step="any"
                value={amount || ''}
                onChange={(e) => setAmount(Number(e.target.value))}
              />
            </label>
            <button
              type="button"
              className="funds-lens funds-ai"
              disabled={apply.isPending || amount <= 0}
              onClick={() => apply.mutate(active)}
            >
              {apply.isPending ? t('models.applying') : t('models.apply')}
            </button>
          </div>
          {applied && (
            <p className="callout callout--warn">
              {applied} <Link to="/funds/portfolio">{t('models.goToPortfolio')}</Link>
            </p>
          )}
          {error && <p className="callout callout--warn">{error}</p>}
        </>
      )}
    </section>
  );
}

function PickRow({ pick }: { readonly pick: ModelPick }) {
  const { t } = useTranslation('funds');
  return (
    <tr>
      <td>
        <Link to={`/funds/${pick.fon_kodu}`} className="funds-code funds-code--link">
          {pick.fon_kodu}
        </Link>
      </td>
      <td className="funds-col-name">{pick.fon_unvan ?? DASH}</td>
      <td className="funds-col-category">
        <span className="funds-category">{pick.kategori}</span>
      </td>
      <td className="funds-cell--num funds-num">{pick.agirlik_pct.toFixed(1)}%</td>
      <td className="funds-cell--num funds-num">{fmtPct(pick.vol_1y_pct, 1)}</td>
      <td className="funds-cell--num funds-num funds-num--neg">{fmtPct(pick.max_dd_1y_pct, 1)}</td>
      <td className="funds-cell--num funds-num">{pick.tutarlilik ?? DASH}</td>
      {/* Stated per row: the reader can see that outside two categories the
          fund's record played no part in it being here. */}
      <td>
        <span className="funds-category">{t(`models.reason.${pick.secim_gerekcesi}`)}</span>
      </td>
    </tr>
  );
}

function Fact({ label, value }: { readonly label: string; readonly value: string }) {
  return (
    <div className="funds-fact">
      <span className="funds-fact__label">{label}</span>
      <span className="funds-fact__value">{value}</span>
    </div>
  );
}
