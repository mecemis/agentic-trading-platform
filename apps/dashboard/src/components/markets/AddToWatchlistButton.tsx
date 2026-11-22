import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAddWatchlistEntry } from '@/hooks/useWatchlist';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
}

const NOTE_MAX = 500;

/**
 * Adds the currently charted pair to the watchlist, optionally with a note.
 * Parent should `key` this by symbol so switching pairs resets the form.
 */
export function AddToWatchlistButton({ symbol, exchange }: Props) {
  const { t } = useTranslation(['markets', 'common']);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const addEntry = useAddWatchlistEntry();

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (addEntry.isPending) return;
    addEntry.mutate(
      { symbol, exchange, note },
      {
        onSuccess: () => {
          setOpen(false);
          setNote('');
        },
      },
    );
  };

  return (
    <div className="add-watchlist" data-testid="add-watchlist">
      {open ? (
        <form className="add-watchlist__form" onSubmit={handleSubmit}>
          <textarea
            className="add-watchlist__note"
            aria-label={t('watchlist.ariaNote')}
            placeholder={t('watchlist.notePlaceholder', { symbol })}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
            maxLength={NOTE_MAX}
          />
          <div className="add-watchlist__actions">
            <button type="submit" className="add-watchlist__submit" disabled={addEntry.isPending}>
              {addEntry.isPending ? t('watchlist.adding') : t('watchlist.addSymbol', { symbol })}
            </button>
            <button
              type="button"
              className="add-watchlist__cancel"
              onClick={() => setOpen(false)}
            >
              {t('common:actions.cancel')}
            </button>
            <span className="add-watchlist__count">
              {note.length}/{NOTE_MAX}
            </span>
          </div>
        </form>
      ) : (
        <button
          type="button"
          className="add-watchlist__toggle"
          onClick={() => {
            addEntry.reset();
            setOpen(true);
          }}
        >
          {t('watchlist.addToWatchlist')}
        </button>
      )}

      {addEntry.isSuccess && !open && (
        <span className="add-watchlist__msg text-green" data-testid="add-watchlist-ok">
          {addEntry.data.created ? t('watchlist.addedOk') : t('watchlist.alreadyOn')}
        </span>
      )}
      {addEntry.isError && (
        <span className="add-watchlist__msg text-red" data-testid="add-watchlist-err">
          {addEntry.error instanceof Error ? addEntry.error.message : t('watchlist.failedShort')}
        </span>
      )}
    </div>
  );
}
