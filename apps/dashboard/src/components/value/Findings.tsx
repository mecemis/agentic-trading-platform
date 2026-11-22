// The findings, rendered as sentences.
//
// The server sends a key, a direction and the figures; the sentence lives in
// the locale catalog. That split is deliberate: the thresholds that decide
// whether a margin has "fallen" are a measurement decision and belong beside
// the data, while the wording is a translation concern and must not drift from
// the number it describes.
//
// Every sentence carries its figure. A statement with no number behind it is an
// opinion, and this lane has an AI layer for those.

import { useTranslation } from 'react-i18next';
import type { Finding } from '@/types/valueScreen';

interface Props {
  readonly findings: readonly Finding[];
}

/** Figures arrive as fractions and multiples. They are formatted here rather
 *  than server-side so the locale decides the separators. */
function format(key: string, value: number | string): string {
  if (typeof value === 'string') return value;
  if (key === 'years' || key === 'multiple' || key === 'cover') return value.toFixed(1);
  if (key === 'score' || key === 'periods') return String(Math.round(value));
  return `${(value * 100).toFixed(0)}%`;
}

export function Findings({ findings }: Props) {
  const { t } = useTranslation('value');

  if (findings.length === 0) {
    return <p className="value-findings__empty">{t('detail.noFindings')}</p>;
  }

  return (
    <ul className="value-findings">
      {findings.map((finding) => {
        const values = Object.fromEntries(
          Object.entries(finding.values).map(([key, value]) => [key, format(key, value)]),
        );
        return (
          <li key={finding.key} className={`value-finding value-finding--${finding.direction}`}>
            {t(`findings.${finding.key}` as 'findings.discount', { ...values, defaultValue: finding.key })}
          </li>
        );
      })}
    </ul>
  );
}
