// One-click watchlist add for a table row.
//
// The full AddToWatchlistButton opens a note form, which is right on a page
// about ONE company and wrong in a list of sixty: a form per row would bury the
// ranking the page exists to show. This is the same mutation with no note.
//
// It reports what happened rather than just succeeding — "already on your list"
// is a different fact from "added", and a control that renders the same tick for
// both trains the operator to stop reading it.

import { useTranslation } from 'react-i18next';
import { useAddWatchlistEntry } from '@/hooks/useWatchlist';
import type { ValueMarket } from '@/types/valueScreen';

interface Props {
  readonly symbol: string;
  readonly market: ValueMarket;
}

/** The venue a screened company is watched on. BIST shares are tracked on their
 *  own venue, never on the US one — the ticker shapes and the session differ. */
export const WATCHLIST_VENUE: Record<ValueMarket, string> = {
  bist: 'bist',
  us: 'alpaca',
};

export function WatchlistStar({ symbol, market }: Props) {
  const { t } = useTranslation('value');
  const addEntry = useAddWatchlistEntry();

  const label = addEntry.isSuccess
    ? addEntry.data.created
      ? t('watchlist.added')
      : t('watchlist.already')
    : addEntry.isError
      ? t('watchlist.failed')
      : t('watchlist.add');

  return (
    <button
      type="button"
      className={`value-star${addEntry.isSuccess ? ' is-done' : ''}${addEntry.isError ? ' is-error' : ''}`}
      title={label}
      aria-label={`${label}: ${symbol}`}
      disabled={addEntry.isPending || addEntry.isSuccess}
      onClick={(event) => {
        // The row is a link to the company page; adding must not navigate.
        event.preventDefault();
        event.stopPropagation();
        addEntry.mutate({ symbol, exchange: WATCHLIST_VENUE[market], note: '' });
      }}
    >
      {addEntry.isSuccess ? '★' : '☆'}
    </button>
  );
}
