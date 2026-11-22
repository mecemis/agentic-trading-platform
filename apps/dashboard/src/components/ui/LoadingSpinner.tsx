import clsx from 'clsx';
import { useTranslation } from 'react-i18next';

interface LoadingSpinnerProps {
  readonly size?: 'sm' | 'md' | 'lg';
  readonly className?: string;
}

export function LoadingSpinner({ size = 'md', className }: LoadingSpinnerProps) {
  const { t } = useTranslation();
  return (
    <span
      className={clsx('loading-spinner', `loading-spinner--${size}`, className)}
      role="status"
      aria-label={t('states.loadingAria')}
    />
  );
}
