import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { macroAttributionApi } from '@/api/macroAttribution';
import type { FactorBetas, MacroFactor, MacroAttributionResponse } from '@/types/macroAttribution';
import './MoveAttribution.css';

const FACTORS: readonly MacroFactor[] = ['market', 'oil', 'fx'];

/** Sessions explained. A working week is what an operator means by "the last few days". */
const SESSIONS = 5;

/** Share of the bar a segment needs before its label fits without truncating. */
const LABEL_THRESHOLD = 0.18;

function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–';
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`;
}

function beta(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '–';
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}`;
}

/**
 * Why the price moved — measured, not guessed.
 *
 * The screen's scores change when a new financial period lands, roughly four
 * times a year. The price changes every day, and the gap between those two
 * clocks is where the operator's real question lives: the fundamentals say
 * nothing new, so what moved it?
 *
 * The answer here is a subtraction. Each company's sensitivity to the index, to
 * oil and to the lira is fitted on its own history; today's factor moves times
 * those sensitivities is the part the world explains; what is left is the part
 * that is about the company. **The remainder is the finding**, which is why it
 * gets the sentence and the emphasis while the factor legs sit underneath it.
 *
 * Two honesty rules the markup enforces:
 *
 * - A beta whose `measured` flag is false is rendered greyed with its own note.
 *   The most tempting number on this panel — an oil beta on a petrochemical
 *   company — is usually the one that is NOT distinguishable from zero, and
 *   printing it plainly would manufacture exactly the story the panel exists to
 *   test.
 * - A session missing a factor says so on the row. Counting an unavailable
 *   factor as zero would quietly inflate the company-specific share.
 */
export function MoveAttribution({ symbol }: { readonly symbol: string }) {
  const { t } = useTranslation('value');
  const query = useQuery({
    queryKey: ['macro-attribution', symbol, SESSIONS],
    queryFn: () => macroAttributionApi.explain(symbol, SESSIONS),
    retry: false,
  });

  if (query.isLoading) {
    return (
      <section className="vd-card ma-card">
        <h2 className="vd-card__title">{t('move.title')}</h2>
        <p className="vd-card__hint">{t('move.loading')}</p>
      </section>
    );
  }

  const data = query.data;
  if (query.isError || !data?.available || !data.betas || !data.totals) {
    return (
      <section className="vd-card ma-card">
        <h2 className="vd-card__title">{t('move.title')}</h2>
        <p className="vd-card__hint">{t('move.unavailable')}</p>
      </section>
    );
  }

  return <Panel data={data} betas={data.betas} />;
}

function Panel({
  data,
  betas,
}: {
  readonly data: MacroAttributionResponse;
  readonly betas: FactorBetas;
}) {
  const { t } = useTranslation('value');
  const totals = data.totals!;
  const macro = Math.abs(totals.expected);
  const own = Math.abs(totals.residual);
  const span = macro + own || 1;
  // The unexplained share is the headline claim, so it is stated as a
  // percentage of the move rather than left for the reader to divide.
  const ownShare = own / span;

  return (
    <section className="vd-card ma-card">
      <h2 className="vd-card__title">{t('move.title')}</h2>
      <p className="vd-card__hint">{t('move.hint', { sessions: totals.sessions })}</p>

      <p className="ma-verdict">
        {t('move.verdict', {
          move: pct(totals.actual),
          sessions: totals.sessions,
          macro: pct(totals.expected),
          own: pct(totals.residual),
        })}
      </p>

      <div
        className="ma-split"
        role="img"
        aria-label={t('move.splitLabel', { own: `${Math.round(ownShare * 100)}%` })}
      >
        {/* A segment narrower than this cannot hold its own label, and a
            truncated "M…" reads as a rendering bug rather than as a small
            number. Below the threshold the colour and the width carry it, and
            the sentence above has already said which is which. */}
        <div className="ma-split__macro" style={{ flexGrow: macro }}>
          {1 - ownShare >= LABEL_THRESHOLD && <span>{t('move.macroLeg')}</span>}
        </div>
        <div className="ma-split__own" style={{ flexGrow: own }}>
          {ownShare >= LABEL_THRESHOLD && <span>{t('move.ownLeg')}</span>}
        </div>
      </div>

      <ul className="ma-legs">
        {FACTORS.map((factor) => {
          const loading = betas.factors[factor];
          return (
            <li key={factor} className={loading.measured ? 'ma-leg' : 'ma-leg ma-leg--noise'}>
              <span className="ma-leg__name">{t(`move.factors.${factor}`)}</span>
              <span className="ma-leg__contribution">{pct(totals[factor])}</span>
              <span className="ma-leg__beta">
                {t('move.betaValue', { beta: beta(loading.beta) })}
                {!loading.measured && <em className="ma-leg__flag"> {t('move.notMeasured')}</em>}
              </span>
            </li>
          );
        })}
      </ul>

      <p className="ma-fit">
        {t('move.fit', {
          r2: betas.r_squared === null ? '–' : `${Math.round(betas.r_squared * 100)}%`,
          window: betas.window_sessions,
          vol: pct(betas.residual_vol, 1).replace('+', ''),
        })}
      </p>

      <table className="ma-sessions">
        <thead>
          <tr>
            <th>{t('move.table.date')}</th>
            <th className="ma-sessions__num">{t('move.table.actual')}</th>
            <th className="ma-sessions__num">{t('move.table.macro')}</th>
            <th className="ma-sessions__num">{t('move.table.own')}</th>
            <th>{t('move.table.note')}</th>
          </tr>
        </thead>
        <tbody>
          {data.sessions.map((row) => (
            <tr key={row.trade_date} className={row.company_specific ? 'ma-sessions__row--flagged' : undefined}>
              <td>{row.trade_date}</td>
              <td className="ma-sessions__num">{pct(row.actual)}</td>
              <td className="ma-sessions__num">{pct(row.expected)}</td>
              <td className="ma-sessions__num">{pct(row.residual)}</td>
              <td className="ma-sessions__note">
                {row.company_specific && t('move.table.flagged')}
                {row.missing.length > 0 &&
                  ` ${t('move.table.missing', {
                    // Short names here: the full ones carry their own brackets
                    // ("Oil (XLE)") and would render as "(no data: Oil (XLE))".
                    factors: row.missing.map((f) => t(`move.factorsShort.${f}`)).join(', '),
                  })}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
