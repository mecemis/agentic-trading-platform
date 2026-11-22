import { useEffect, useState, useCallback, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';

interface ConfirmDialogProps {
  readonly open: boolean;
  readonly title: string;
  readonly message: string;
  readonly confirmLabel?: string;
  readonly cancelLabel?: string;
  readonly variant?: 'danger' | 'warning' | 'default';
  readonly requireTypedConfirmation?: string;
  readonly onConfirm: () => void;
  readonly onCancel: () => void;
  readonly loading?: boolean;
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  cancelLabel,
  variant = 'default',
  requireTypedConfirmation,
  onConfirm,
  onCancel,
  loading = false,
}: ConfirmDialogProps) {
  const { t } = useTranslation();
  const confirmText = confirmLabel ?? t('actions.confirm');
  const cancelText = cancelLabel ?? t('actions.cancel');
  const [typedValue, setTypedValue] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  const isConfirmEnabled =
    requireTypedConfirmation == null || typedValue === requireTypedConfirmation;

  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !loading) {
        onCancel();
      }
    },
    [onCancel, loading],
  );

  useEffect(() => {
    if (open) {
      setTypedValue('');
      document.addEventListener('keydown', handleKeyDown);
      if (requireTypedConfirmation != null) {
        requestAnimationFrame(() => inputRef.current?.focus());
      }
    }
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, handleKeyDown, requireTypedConfirmation]);

  if (!open) return null;

  return (
    <div className="confirm-dialog__overlay" onClick={loading ? undefined : onCancel}>
      <div
        className={clsx(
          'confirm-dialog',
          variant !== 'default' && `confirm-dialog--${variant}`,
        )}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
      >
        <h3 id="confirm-dialog-title" className="confirm-dialog__title">
          {title}
        </h3>
        <p className="confirm-dialog__message">{message}</p>

        {requireTypedConfirmation != null && (
          <div className="confirm-dialog__typed-confirm">
            <label className="confirm-dialog__typed-label">
              Type <code>{requireTypedConfirmation}</code> to confirm:
            </label>
            <input
              ref={inputRef}
              className="confirm-dialog__input"
              type="text"
              value={typedValue}
              onChange={(e) => setTypedValue(e.target.value)}
              disabled={loading}
              autoComplete="off"
              spellCheck={false}
            />
          </div>
        )}

        <div className="confirm-dialog__actions">
          <button
            type="button"
            className="confirm-dialog__btn confirm-dialog__btn--cancel"
            onClick={onCancel}
            disabled={loading}
          >
            {cancelText}
          </button>
          <button
            type="button"
            className={clsx(
              'confirm-dialog__btn',
              'confirm-dialog__btn--confirm',
              variant !== 'default' && `confirm-dialog__btn--${variant}`,
            )}
            onClick={onConfirm}
            disabled={!isConfirmEnabled || loading}
          >
            {loading && <span className="confirm-dialog__spinner" />}
            {confirmText}
          </button>
        </div>
      </div>
    </div>
  );
}
