// What the top deciles actually went on to do.
//
// Every row in the table carries an implied upside, and that number is
// arithmetic on today's multiples: what re-rating to the sector median would be
// worth. Served on its own it reads as a forecast, which it is not — a company
// can trade below its peers for years, and why it does is exactly what the AI
// read is for.
//
// So the measured record sits beside it: what companies in each decile actually
// did against the index over the following twelve months. That is the one
// forward-looking number on this page that was measured rather than derived.
//
// A market with no matured record shows a sentence saying so, never another
// market's numbers. BIST's outcome log started days ago; showing US base rates
// against a Turkish company would be the most convincing wrong thing here.

import { useTranslation } from 'react-i18next';
import type { DecileBaseRate } from '@/types/valueScreen';

interface Props {
  readonly rates: readonly DecileBaseRate[];
}

/** The deciles worth showing: the two the operator would act on, and the two
 *  at the other end for contrast. The middle is uninformative by construction. */
const SHOWN = [1, 2, 9, 10];

export function BaseRates({ rates }: Props) {
  const { t } = useTranslation('value');
  const shown = rates.filter((rate) => SHOWN.includes(rate.decile));

  return (
    <section className="value-baserates">
      <h3 className="value-baserates__title">{t('table.baseRate')}</h3>
      {shown.length === 0 ? (
        <p className="value-baserates__none">{t('baseRateNone')}</p>
      ) : (
        <>
          <ul className="value-baserates__list">
            {shown.map((rate) => (
              <li key={rate.decile} className={rate.decile <= 2 ? 'is-top' : undefined}>
                {t('baseRateRow', {
                  decile: rate.decile,
                  excess: `${(rate.mean_excess * 100).toFixed(1)}%`,
                  hit: `${(rate.hit_rate * 100).toFixed(0)}%`,
                  n: rate.n.toLocaleString('en-US'),
                })}
              </li>
            ))}
          </ul>
          <p className="value-baserates__hint">{t('baseRateHint')}</p>
        </>
      )}
    </section>
  );
}
