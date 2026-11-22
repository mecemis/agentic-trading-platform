import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useUpdateWatchlistNote } from '@/hooks/useWatchlist';

interface Props {
  readonly entryId: string;
  readonly note: string | null;
}

const NOTE_MAX = 500;

/** View / edit / clear the free-text note on one watchlist entry (inline). */
export function WatchlistNoteCell({ entryId, note }: Props) {
  const { t } = useTranslation(['markets', 'common']);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(note ?? '');
  const update = useUpdateWatchlistNote();

  const startEdit = () => {
    setDraft(note ?? '');
    setEditing(true);
  };

  const save = () => {
    if (update.isPending) return;
    update.mutate(
      { entryId, note: draft.trim() || null },
      { onSuccess: () => setEditing(false) },
    );
  };

  if (editing) {
    return (
      <div className="watchlist-note watchlist-note--editing">
        <textarea
          className="watchlist-note__input"
          aria-label={t('watchlist.noteEdit')}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          rows={2}
          maxLength={NOTE_MAX}
          autoFocus
        />
        <div className="watchlist-note__actions">
          <button
            type="button"
            className="watchlist-note__save"
            onClick={save}
            disabled={update.isPending}
          >
            {update.isPending ? t('watchlist.noteSaving') : t('common:actions.save')}
          </button>
          <button type="button" className="watchlist-note__cancel" onClick={() => setEditing(false)}>
            {t('common:actions.cancel')}
          </button>
          {update.isError && <span className="text-red">{t('watchlist.noteFailed')}</span>}
        </div>
      </div>
    );
  }

  if (note == null || note === '') {
    return (
      <button type="button" className="watchlist-note__add" onClick={startEdit}>
        {t('watchlist.noteAdd')}
      </button>
    );
  }

  return (
    <div className="watchlist-note">
      <span className="watchlist__note" title={note}>
        {note}
      </span>
      <button
        type="button"
        className="watchlist-note__edit"
        aria-label={t('watchlist.noteEdit')}
        onClick={startEdit}
      >
        ✎
      </button>
    </div>
  );
}
