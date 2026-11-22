import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { fmtPct, fmtTime } from '@/lib/format';
import { formatAiBackend } from '@/lib/aiBackend';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import {
  ANALYSIS_QUERY_ROOT,
  readAnalysisCache,
  writeAnalysisCache,
} from '@/components/narrative/analysis/analysisCache';
import type {
  ForecastDirection,
  ForecastScoreRow,
  ForecastSource,
  FundCandidate,
  FundForecastResponse,
  LoggedForecast,
} from '@/types/funds';

const DASH = '–';

const HORIZONS = ['kisa', 'orta', 'uzun'] as const;

/** Board forecast first: it is the method with a candidate set behind it, and
 *  the single-fund reads accumulate one at a time as the operator browses. */
const SOURCES: readonly ForecastSource[] = ['radar', 'fon'];

/** Sorted so a source's three horizons stay together and read in order. */
function orderedBoard(rows: readonly ForecastScoreRow[]): readonly ForecastScoreRow[] {
  return [...rows].sort(
    (a, b) =>
      SOURCES.indexOf(a.kaynak) - SOURCES.indexOf(b.kaynak) ||
      HORIZONS.indexOf(a.ufuk) - HORIZONS.indexOf(b.ufuk),
  );
}

/**
 * Which funds the AI expects to do better or worse from here — and, above it,
 * how often that has actually been right.
 *
 * The scoreboard is not decoration. Five years of TEFAS data show no
 * persistence in fund returns, so a forward call on an individual fund starts
 * out unproven; what the research killed was ONE predictor (ranking on trailing
 * return), and flows, exposure and regulatory events were never tested. This
 * page makes the untested version falsifiable instead of merely confident:
 * every call is logged with the fund's price frozen against it and settled
 * against what actually happened. The hit rate sits ABOVE the new forecast on
 * purpose — a reader should meet the track record before the prediction.
 */
export function FundForecastPage() {
  const { t } = useTranslation('funds');
  const queryClient = useQueryClient();
  const controls = useAnalysisControls();
  const [error, setError] = useState<string | null>(null);

  const log = useQuery({
    queryKey: ['fund-forecasts'],
    queryFn: () => fundsApi.forecasts(),
    staleTime: 5 * 60_000,
    retry: false,
  });

  // Cached like every other analysis here — kept until the operator runs it
  // again — so leaving the page does not throw away a forecast that took an LLM
  // call and, unlike the others, also wrote rows into the scored log.
  const runKey = [ANALYSIS_QUERY_ROOT, 'fund-forecast', controls.backend ?? null];
  const run = useQuery<FundForecastResponse, Error>({
    queryKey: runKey,
    queryFn: async () => {
      const data = await fundsApi.forecast(controls.backend);
      writeAnalysisCache(runKey, data);
      void queryClient.invalidateQueries({ queryKey: ['fund-forecasts'] });
      return data;
    },
    enabled: false,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    initialData: () => readAnalysisCache<FundForecastResponse>(runKey)?.data,
    initialDataUpdatedAt: () => readAnalysisCache<FundForecastResponse>(runKey)?.at,
  });
  const result = run.data;

  const board = log.data?.scoreboard ?? [];
  const settled = board.reduce((sum, row) => sum + row.puanlanan, 0);
  const pending = board.reduce((sum, row) => sum + (row.toplam - row.puanlanan), 0);

  return (
    <section className="page" aria-labelledby="fund-forecast-heading">
      <header className="page__head">
        <Link to="/funds" className="funds-back">
          {t('detail.back')}
        </Link>
        <h1 id="fund-forecast-heading">{t('forecast.title')}</h1>
        <p className="text-muted">{t('forecast.subtitle')}</p>
      </header>

      <p className="callout callout--warn">{t('forecast.basis')}</p>
      <p className="text-muted funds-chart__note">{t('forecast.sourcesNote')}</p>

      <h2 className="funds-section-title">{t('forecast.scoreTitle')}</h2>
      {log.isLoading && <LoadingSpinner />}
      {log.isError && <EmptyState title={t('forecast.logError')} message={(log.error as Error).message} />}
      {log.data && settled === 0 && (
        // Said plainly rather than shown as "0%": no call has come due yet, and
        // an empty hit rate must not read as a failed one.
        <p className="text-muted funds-chart__note">
          {t('forecast.noneSettled', { pending, days: log.data.horizon_days.kisa })}
        </p>
      )}
      {log.data && board.length > 0 && (
        <div className="funds-table-wrap">
          <table className="data-table funds-table">
            <thead>
              <tr>
                <th>{t('forecast.source')}</th>
                <th>{t('forecast.horizon')}</th>
                <th className="funds-cell--num">{t('forecast.made')}</th>
                <th className="funds-cell--num">{t('forecast.settled')}</th>
                <th className="funds-cell--num">{t('forecast.hitRate')}</th>
                <th className="funds-cell--num">{t('forecast.avgReturn')}</th>
                <th className="funds-cell--num">{t('forecast.avgCash')}</th>
              </tr>
            </thead>
            <tbody>
              {orderedBoard(board).map((row) => (
                <ScoreRow key={`${row.kaynak}-${row.ufuk}`} row={row} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2 className="funds-section-title">{t('forecast.runTitle')}</h2>
      <div className="funds-holding-form">
        {/* The same picker the analysis modals carry; a forecast is worth
            attributing to the model that made it, and these ones are scored. */}
        {(controls.backends?.backends?.length ?? 0) > 0 && (
          <select
            className="nrv-an__source text-xs font-mono"
            value={controls.backend ?? controls.backends?.default}
            onChange={(e) => controls.setBackend(e.target.value)}
            disabled={run.isFetching}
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
          disabled={run.isFetching || !controls.aiAvailable}
          onClick={() => {
            setError(null);
            void run.refetch();
          }}
        >
          {run.isFetching ? t('forecast.running') : result ? t('forecast.rerun') : t('forecast.run')}
        </button>
      </div>
      <p className="text-muted funds-chart__note">{t('forecast.runHint')}</p>
      {(error || run.isError) && (
        <p className="callout callout--warn">{error ?? String(run.error?.message ?? '')}</p>
      )}

      {result && (
        <>
          <section className="eq-analysis__section eq-analysis__contrarian">
            <h4>{t('forecast.marketRead')}</h4>
            <p>{result.analysis.market_read}</p>
            <p className="text-muted eq-analysis__sub">
              {t('forecast.logged', {
                logged: result.logged,
                offered: result.candidates_offered,
              })}{' '}
              {/* A cached forecast can be days old; the calls it made are dated
                  in the log below, so the run time has to be visible here. */}
              {formatAiBackend(result.backend)} · {result.model} ·{' '}
              {t('aiShell.metaRan', { ns: 'common' })} {fmtTime(run.dataUpdatedAt)}
            </p>
          </section>

          {result.analysis.candidates.length === 0 ? (
            <EmptyState title={t('forecast.noCalls')} message={t('forecast.noCallsHint')} />
          ) : (
            <div className="funds-table-wrap">
              <table className="data-table funds-table">
                <thead>
                  <tr>
                    <th>{t('table.code')}</th>
                    <th className="funds-cell--num">#</th>
                    <th>{t('forecast.short')}</th>
                    <th>{t('forecast.medium')}</th>
                    <th>{t('forecast.long')}</th>
                    <th>{t('forecast.conviction')}</th>
                    <th>{t('forecast.case')}</th>
                  </tr>
                </thead>
                <tbody>
                  {result.analysis.candidates.map((c) => (
                    <CandidateRow key={c.fon_kodu} candidate={c} />
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* The model's own account of where this is weakest, given the same
              weight as its picks rather than buried under them. */}
          {result.analysis.where_this_could_be_wrong && (
            <p className="callout callout--warn">
              {t('forecast.couldBeWrong')}: {result.analysis.where_this_could_be_wrong}
            </p>
          )}
          {result.analysis.avoid.length > 0 && (
            <p className="text-muted funds-chart__note">
              {t('forecast.avoid')}: {result.analysis.avoid.join(', ')}
            </p>
          )}
        </>
      )}

      <h2 className="funds-section-title">{t('forecast.logTitle')}</h2>
      {log.data && log.data.forecasts.length === 0 && (
        <EmptyState title={t('forecast.emptyLog')} message={t('forecast.emptyLogHint')} />
      )}
      {log.data && log.data.forecasts.length > 0 && (
        <div className="funds-table-wrap">
          <table className="data-table funds-table">
            <thead>
              <tr>
                <th>{t('forecast.made')}</th>
                <th>{t('table.code')}</th>
                <th>{t('forecast.source')}</th>
                <th>{t('forecast.horizon')}</th>
                <th>{t('forecast.call')}</th>
                <th className="funds-cell--num">{t('forecast.realised')}</th>
                <th className="funds-cell--num">{t('forecast.cashDid')}</th>
                <th>{t('forecast.verdict')}</th>
              </tr>
            </thead>
            <tbody>
              {log.data.forecasts.map((row) => (
                <LogRow key={row.id} row={row} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ScoreRow({ row }: { readonly row: ForecastScoreRow }) {
  const { t } = useTranslation('funds');
  return (
    <tr>
      <td>
        <span className="funds-category">
          {t(`forecast.sourceLabel.${row.kaynak}` as 'forecast.sourceLabel.radar')}
        </span>
      </td>
      <td>{t(`forecast.horizonLabel.${row.ufuk}` as 'forecast.horizonLabel.kisa')}</td>
      <td className="funds-cell--num funds-num">{row.toplam}</td>
      <td className="funds-cell--num funds-num">{row.puanlanan}</td>
      {/* Blank, not zero, until something has actually been settled. */}
      <td className="funds-cell--num funds-num">
        {row.puanlanan > 0 ? `${((row.isabet / row.puanlanan) * 100).toFixed(0)}%` : DASH}
      </td>
      <td className="funds-cell--num funds-num">{fmtPct(row.ort_getiri, 1, { signed: true })}</td>
      <td className="funds-cell--num funds-num">{fmtPct(row.ort_nakit, 1, { signed: true })}</td>
    </tr>
  );
}

function DirectionCell({ value }: { readonly value: ForecastDirection }) {
  const { t } = useTranslation('funds');
  return (
    <span className="funds-category">
      {t(`forecast.direction.${value}` as 'forecast.direction.belirsiz')}
    </span>
  );
}

function CandidateRow({ candidate }: { readonly candidate: FundCandidate }) {
  return (
    <tr>
      <td>
        <Link to={`/funds/${candidate.fon_kodu}`} className="funds-code funds-code--link">
          {candidate.fon_kodu}
        </Link>
      </td>
      <td className="funds-cell--num funds-num">{candidate.rank}</td>
      <td>
        <DirectionCell value={candidate.kisa_vade} />
      </td>
      <td>
        <DirectionCell value={candidate.orta_vade} />
      </td>
      <td>
        <DirectionCell value={candidate.uzun_vade} />
      </td>
      <td>{candidate.conviction}</td>
      <td>{candidate.case}</td>
    </tr>
  );
}

function LogRow({ row }: { readonly row: LoggedForecast }) {
  const { t } = useTranslation('funds');
  const verdict =
    row.isabet === null
      ? t('forecast.pending')
      : row.isabet
        ? t('forecast.hit')
        : t('forecast.miss');
  return (
    <tr>
      <td>{row.yapildi.slice(0, 10)}</td>
      <td>
        <Link to={`/funds/${row.fon_kodu}`} className="funds-code funds-code--link">
          {row.fon_kodu}
        </Link>
      </td>
      <td>
        <span className="funds-category">
          {t(`forecast.sourceLabel.${row.kaynak}` as 'forecast.sourceLabel.radar')}
        </span>
      </td>
      <td>{t(`forecast.horizonLabel.${row.ufuk}` as 'forecast.horizonLabel.kisa')}</td>
      <td>
        <DirectionCell value={row.yon} />
      </td>
      <td className="funds-cell--num funds-num">
        {fmtPct(row.gerceklesen_getiri_pct, 1, { signed: true })}
      </td>
      <td className="funds-cell--num funds-num">{fmtPct(row.nakit_getiri_pct, 1, { signed: true })}</td>
      <td>
        <span className={`funds-category${row.isabet === false ? ' funds-num--neg' : ''}`}>{verdict}</span>
      </td>
    </tr>
  );
}
