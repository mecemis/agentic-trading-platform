import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { ConfirmDialog } from './ConfirmDialog';

function dialog(onCancel: () => void, extra: { open?: boolean; confirmDisabled?: boolean } = {}) {
  return (
    <ConfirmDialog
      open={extra.open ?? true}
      title="Activate"
      message="Halts trading"
      confirmLabel="Go"
      requireTypedConfirmation="KILL"
      confirmDisabled={extra.confirmDisabled}
      onConfirm={vi.fn()}
      onCancel={onCancel}
    />
  );
}

describe('ConfirmDialog', () => {
  test('confirm stays disabled until the word is typed into the labelled field', () => {
    render(dialog(vi.fn()));
    const confirm = screen.getByRole('button', { name: 'Go' });
    expect(confirm).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Type KILL to confirm:'), { target: { value: 'KILL' } });

    expect(confirm).toBeEnabled();
  });

  test('a parent re-render with new callbacks keeps what was typed', () => {
    const { rerender } = render(dialog(() => undefined));
    fireEvent.change(screen.getByLabelText(/Type/), { target: { value: 'KILL' } });

    rerender(dialog(() => undefined));

    expect(screen.getByLabelText(/Type/)).toHaveValue('KILL');
  });

  test('reopening clears what was typed', () => {
    const onCancel = vi.fn();
    const { rerender } = render(dialog(onCancel));
    fireEvent.change(screen.getByLabelText(/Type/), { target: { value: 'KILL' } });

    rerender(dialog(onCancel, { open: false }));
    rerender(dialog(onCancel));

    expect(screen.getByLabelText(/Type/)).toHaveValue('');
  });

  test('confirmDisabled holds confirm even with the word typed', () => {
    render(dialog(vi.fn(), { confirmDisabled: true }));
    fireEvent.change(screen.getByLabelText(/Type/), { target: { value: 'KILL' } });

    expect(screen.getByRole('button', { name: 'Go' })).toBeDisabled();
  });
});
