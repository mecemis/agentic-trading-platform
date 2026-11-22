// The AI read of one upcoming report.
//
// Uses the shared analysis shell (manual trigger, permanent client cache,
// backend dropdown) so it behaves exactly like every other analysis here.
//
// The body leads with the two verdicts rather than the prose, because they are
// the answerable part: whether the bar looks already priced, and how much this
// stock has historically cared about its own print. A name whose typical
// reaction is under two percent is telling the reader the print is not the
// event, however confident the paragraph underneath sounds.

import { useTranslation } from 'react-i18next';
import { equityCalendarApi } from '@/api/equityCalendar';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import type { AnalysisBackends } from '@/types/narrative';
import type { EarningsPreviewResponse, ExpectationStatus } from '@/types/equityCalendar';

/** Already-priced is the caution case, not the bullish one. */
const STATUS_TONE: Record<ExpectationStatus, string> = {
  already_priced: 'text-yellow',
  room_to_beat: 'text-green',
  low_bar: 'text-green',
  unclear: 'text-muted',
};

function Section({ title, body }: { readonly title: string; readonly body: string }) {
  if (!body) return null;
  return (
    <section className="eq-analysis__section">
      <h4>{title}</h4>
      <p>{body}</p>
    </section>
  );
}

function List({ title, items }: { readonly title: string; readonly items: readonly string[] }) {
  if (items.length === 0) return null;
  return (
    <section className="eq-analysis__section">
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}

function PreviewBody({ data }: { readonly data: EarningsPreviewResponse }) {
  const { t } = useTranslation('equity');
  const a = data.analysis;
  return (
    <div className="eq-analysis">
      <div className="eq-analysis__verdicts">
        <div>
          <h4>{t('preview.expectation')}</h4>
          <p className={STATUS_TONE[a.expectation_status]}>{t(`preview.status.${a.expectation_status}`)}</p>
        </div>
        <div>
          <h4>{t('preview.sensitivity')}</h4>
          <p>{t(`preview.sensitivityValue.${a.surprise_sensitivity}`)}</p>
        </div>
        <div>
          <h4>{t('preview.conviction')}</h4>
          <p>{t(`analysis.conviction.${a.conviction}`)}</p>
        </div>
      </div>

      <p className="eq-analysis__lead">{a.expectation_read}</p>

      <Section title={t('preview.barToClear')} body={a.bar_to_clear} />
      <Section title={t('preview.reaction')} body={a.reaction_read} />
      <Section title={t('preview.positioning')} body={a.positioning_read} />
      <Section title={t('preview.news')} body={a.news_read} />
      <List title={t('preview.watchFor')} items={a.watch_for} />
      <List title={t('analysis.caveats')} items={a.caveats} />

      <p className="eq-analysis__disclaimer">{a.disclaimer}</p>
    </div>
  );
}

export function EarningsPreviewModal({
  symbol,
  backends,
  backend,
  onBackendChange,
  onClose,
}: {
  readonly symbol: string;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
}) {
  const { t } = useTranslation('equity');
  return (
    <AnalysisModalShell<EarningsPreviewResponse>
      title={t('preview.title', { symbol })}
      queryKey={['earnings-preview', symbol]}
      queryFn={() => equityCalendarApi.analyze(symbol, backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <PreviewBody data={data} />}
    />
  );
}
