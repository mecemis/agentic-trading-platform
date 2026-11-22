import clsx from 'clsx';
import { useTranslation } from 'react-i18next';

interface FilterOption {
  readonly value: string;
  readonly label: string;
}

interface FilterDefinition {
  readonly key: string;
  readonly label: string;
  readonly options: ReadonlyArray<FilterOption>;
}

interface FilterBarProps {
  readonly filters: ReadonlyArray<FilterDefinition>;
  readonly values: Readonly<Record<string, string>>;
  readonly onChange: (key: string, value: string) => void;
  readonly onReset?: () => void;
  readonly searchPlaceholder?: string;
  readonly searchValue?: string;
  readonly onSearchChange?: (value: string) => void;
  readonly className?: string;
}

export function FilterBar({
  filters,
  values,
  onChange,
  onReset,
  searchPlaceholder,
  searchValue,
  onSearchChange,
  className,
}: FilterBarProps) {
  const { t } = useTranslation();
  const searchText = searchPlaceholder ?? t('filters.searchPlaceholder');
  const hasActiveFilters = Object.values(values).some((v) => v !== '' && v !== 'all');

  return (
    <div className={clsx('filter-bar', className)}>
      {onSearchChange != null && (
        <input
          type="text"
          className="filter-bar__search"
          placeholder={searchText}
          value={searchValue ?? ''}
          onChange={(e) => onSearchChange(e.target.value)}
          autoComplete="off"
          spellCheck={false}
        />
      )}

      {filters.map((filter) => (
        <select
          key={filter.key}
          className="filter-bar__select"
          value={values[filter.key] ?? ''}
          onChange={(e) => onChange(filter.key, e.target.value)}
          aria-label={filter.label}
        >
          <option value="">{filter.label}</option>
          {filter.options.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      ))}

      {onReset != null && hasActiveFilters && (
        <button
          type="button"
          className="filter-bar__reset"
          onClick={onReset}
        >
          {t('actions.reset')}
        </button>
      )}
    </div>
  );
}
