import type { ReactNode } from 'react';
import clsx from 'clsx';

interface SectionHeaderProps {
  readonly title: string;
  readonly subtitle?: string;
  readonly actions?: ReactNode;
  readonly className?: string;
}

export function SectionHeader({
  title,
  subtitle,
  actions,
  className,
}: SectionHeaderProps) {
  return (
    <div className={clsx('section-header', className)}>
      <div className="section-header__text">
        <h2 className="section-header__title">{title}</h2>
        {subtitle != null && (
          <p className="section-header__subtitle">{subtitle}</p>
        )}
      </div>
      {actions != null && (
        <div className="section-header__actions">{actions}</div>
      )}
    </div>
  );
}
