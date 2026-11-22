// The four blocks as a single figure.
//
// A company's case has a shape, and the shape is the thing a person recognises
// before they read anything: four bars all reaching up is a different object
// from one tall bar beside three short ones, and the eye sees that difference
// without being told. That is the job here — carry the shape, not the digits.
//
// Height is the block's standing clipped to +/-2 sigma, because past that the
// bar stops carrying information and starts carrying outliers.
//
// An unscored block is drawn as a hollow outline, never as a short bar. A short
// bar says "this company is weak here"; the truth is "nobody measured this",
// and those must not look alike.

import { useTranslation } from 'react-i18next';

interface Props {
  readonly value: number | null;
  readonly quality: number | null;
  readonly safety: number | null;
  readonly momentum: number | null;
}

const CLIP = 2;

function toneOf(score: number): string {
  if (score >= 0.5) return 'good';
  if (score <= -0.5) return 'bad';
  return 'mid';
}

export function ScoreDial({ value, quality, safety, momentum }: Props) {
  const { t } = useTranslation('value');
  const blocks: ReadonlyArray<[string, number | null]> = [
    [t('table.value'), value],
    [t('table.quality'), quality],
    [t('table.safety'), safety],
    [t('table.momentum'), momentum],
  ];

  return (
    <div className="score-dial">
      {blocks.map(([label, score]) => {
        const measured = score !== null && Number.isFinite(score);
        const clipped = measured ? Math.max(-CLIP, Math.min(CLIP, score as number)) : 0;
        const height = measured ? Math.round(((clipped + CLIP) / (CLIP * 2)) * 100) : 100;
        return (
          <div key={label} className="score-dial__col">
            <div className="score-dial__track">
              <div
                className={
                  measured ? `score-dial__fill score-dial__fill--${toneOf(clipped)}` : 'score-dial__fill--none'
                }
                style={{ height: `${measured ? Math.max(5, height) : 100}%` }}
              />
            </div>
            <span className="score-dial__value">
              {measured ? `${(score as number) >= 0 ? '+' : ''}${(score as number).toFixed(1)}` : '–'}
            </span>
            <span className="score-dial__label">{label}</span>
          </div>
        );
      })}
    </div>
  );
}
