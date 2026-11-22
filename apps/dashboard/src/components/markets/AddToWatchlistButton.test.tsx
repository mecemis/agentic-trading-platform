import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AddToWatchlistButton } from './AddToWatchlistButton';

const mutation = {
  mutate: vi.fn(),
  reset: vi.fn(),
  isPending: false,
  isSuccess: false,
  isError: false,
  data: undefined as unknown,
  error: undefined as unknown,
};
vi.mock('@/hooks/useWatchlist', () => ({
  useAddWatchlistEntry: () => mutation,
}));

describe('AddToWatchlistButton', () => {
  beforeEach(() => {
    mutation.mutate.mockReset();
    mutation.reset.mockReset();
    mutation.isPending = false;
    mutation.isSuccess = false;
    mutation.isError = false;
    mutation.data = undefined;
  });

  test('reveals the note form on toggle and submits symbol + exchange + note', () => {
    render(<AddToWatchlistButton symbol="BTC-USDT" exchange="binance" />);

    fireEvent.click(screen.getByRole('button', { name: /add to watchlist/i }));
    fireEvent.change(screen.getByLabelText('Watchlist note'), {
      target: { value: 'breakout thesis' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add BTC-USDT' }));

    expect(mutation.mutate).toHaveBeenCalledWith(
      { symbol: 'BTC-USDT', exchange: 'binance', note: 'breakout thesis' },
      expect.anything(),
    );
  });

  test('shows a confirmation once the add succeeds', () => {
    mutation.isSuccess = true;
    mutation.data = { created: true };
    render(<AddToWatchlistButton symbol="ETH-USDT" exchange="binance_spot" />);
    expect(screen.getByTestId('add-watchlist-ok')).toHaveTextContent('Added to watchlist');
  });

  test('surfaces an error message on failure', () => {
    mutation.isError = true;
    mutation.error = new Error('watchlist full (50 entries max)');
    render(<AddToWatchlistButton symbol="ETH-USDT" exchange="binance" />);
    expect(screen.getByTestId('add-watchlist-err')).toHaveTextContent('watchlist full');
  });
});
