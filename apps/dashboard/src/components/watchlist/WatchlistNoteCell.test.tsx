import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { WatchlistNoteCell } from './WatchlistNoteCell';

const mutation = { mutate: vi.fn(), isPending: false, isError: false };
vi.mock('@/hooks/useWatchlist', () => ({
  useUpdateWatchlistNote: () => mutation,
}));

describe('WatchlistNoteCell', () => {
  beforeEach(() => {
    mutation.mutate.mockReset();
    mutation.isPending = false;
    mutation.isError = false;
  });

  test('offers "+ note" when empty and opens an editor', () => {
    render(<WatchlistNoteCell entryId="e1" note={null} />);
    fireEvent.click(screen.getByRole('button', { name: '+ note' }));
    expect(screen.getByLabelText('Edit note')).toBeInTheDocument();
  });

  test('shows the note and saves an edit', () => {
    render(<WatchlistNoteCell entryId="e1" note="old thesis" />);
    expect(screen.getByText('old thesis')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Edit note' }));
    fireEvent.change(screen.getByLabelText('Edit note'), { target: { value: 'new thesis' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(mutation.mutate).toHaveBeenCalledWith(
      { entryId: 'e1', note: 'new thesis' },
      expect.anything(),
    );
  });

  test('clearing the text saves a null note', () => {
    render(<WatchlistNoteCell entryId="e1" note="remove me" />);
    fireEvent.click(screen.getByRole('button', { name: 'Edit note' }));
    fireEvent.change(screen.getByLabelText('Edit note'), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(mutation.mutate).toHaveBeenCalledWith(
      { entryId: 'e1', note: null },
      expect.anything(),
    );
  });
});
