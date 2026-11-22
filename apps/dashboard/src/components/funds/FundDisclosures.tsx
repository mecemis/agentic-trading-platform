// What has been announced about this fund, and by whom.
//
// The three match tiers are shown as distinct labels rather than blended into
// one feed, because they are three different claims: SPK approved something
// about THIS fund, something happened at the company that runs it, or the fund
// industry was in the news. A reader who cannot tell them apart will read the
// third as the first.
//
// There is no KAP here, and that is a measurement rather than an omission: its
// company feed carried 69 portfolio-company disclosures across August 2026 and
// every one was a share-trade notice about a listed stock, while its fund
// section covers only exchange-traded funds.

import { useTranslation } from 'react-i18next';
import type { FundDisclosure } from '@/types/funds';
import { fmtDate } from '@/lib/format';

interface Props {
  readonly disclosures: readonly FundDisclosure[];
}

const MATCH_TONE: Record<string, string> = {
  fon: 'funds-tag--fund',
  kurucu: 'funds-tag--manager',
  sektor: 'funds-tag--sector',
};

export function FundDisclosures({ disclosures }: Props) {
  const { t } = useTranslation('funds');

  if (disclosures.length === 0) {
    return <p className="text-muted funds-chart__note">{t('news.empty')}</p>;
  }

  return (
    <ul className="funds-news">
      {disclosures.map((item) => (
        <li key={`${item.kaynak}:${item.dis_id}`} className="funds-news__item">
          <div className="funds-news__meta">
            <span className={`funds-tag ${MATCH_TONE[item.eslesme] ?? ''}`}>
              {t(`news.match.${item.eslesme}` as 'news.match.fon')}
            </span>
            <span className="funds-news__source">
              {t(`news.source.${item.kaynak}` as 'news.source.spk')}
              {item.referans ? ` · ${item.referans}` : ''}
            </span>
            <time dateTime={item.yayin_tarihi}>{fmtDate(item.yayin_tarihi)}</time>
          </div>
          <p className="funds-news__title">
            {item.url ? (
              <a href={item.url} target="_blank" rel="noreferrer noopener">
                {item.baslik}
              </a>
            ) : (
              item.baslik
            )}
          </p>
          {item.ozet && item.ozet !== item.baslik && (
            <p className="funds-news__summary">{item.ozet.slice(0, 320)}</p>
          )}
        </li>
      ))}
    </ul>
  );
}
