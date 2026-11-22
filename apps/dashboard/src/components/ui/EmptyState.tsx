import clsx from 'clsx';

interface EmptyStateProps {
  readonly title: string;
  readonly message?: string;
  readonly className?: string;
}

export function EmptyState({ title, message, className }: EmptyStateProps) {
  return (
    <div className={clsx('empty-state', className)}>
      <h3 className="empty-state__title">{title}</h3>
      {message != null && (
        <p className="empty-state__message">{message}</p>
      )}
    </div>
  );
}
