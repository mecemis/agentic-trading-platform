import { useEffect, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { narrativeApi } from '@/api/narrative';
import { fmtDateTime } from '@/lib/format';
import type { IngestStatus } from '@/types/narrative';

const STATUS_REFETCH_MS = 30_000;
const NARRATIVE_QUERY_PREFIX = 'narrative-';

function emptyMessage(status: IngestStatus, t: TFunction<'narrative'>): string {
  if (!status.enabled) return t('ingest.off');
  if (status.running) return t('ingest.running');
  if (status.last_error) return t('ingest.failed', { error: status.last_error });
  return t('ingest.empty', { hours: status.interval_hours });
}

/**
 * Whether narrative-svc has collected anything, and when. The narrative pages
 * read only what its collection cycle stored, so without this an empty page
 * looks like a fault. A finished collection refreshes the narrative pages.
 */
export function IngestStatusNote() {
  const { t } = useTranslation('narrative');
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ['narrative-ingest-status'],
    queryFn: narrativeApi.getIngestStatus,
    refetchInterval: STATUS_REFETCH_MS,
  });
  const collectedAt = query.data?.last_collected_at ?? null;
  const seen = useRef(collectedAt);

  useEffect(() => {
    if (collectedAt === seen.current) return;
    seen.current = collectedAt;
    void queryClient.invalidateQueries({
      predicate: (q) => {
        const key = q.queryKey[0];
        return typeof key === 'string' && key.startsWith(NARRATIVE_QUERY_PREFIX) && key !== 'narrative-ingest-status';
      },
    });
  }, [collectedAt, queryClient]);

  const status = query.data;
  if (status === undefined) return null;
  if (status.last_collected_at === null) {
    return (
      <p className="card text-sm" role="status">
        {emptyMessage(status, t)}
      </p>
    );
  }
  const time = fmtDateTime(status.last_collected_at);
  const line = status.enabled
    ? t('ingest.last', { time, hours: status.interval_hours })
    : t('ingest.lastOff', { time });
  return (
    <p className="text-xs text-secondary">
      {line}
      {status.last_error ? t('ingest.lastFailed', { error: status.last_error }) : ''}
    </p>
  );
}
