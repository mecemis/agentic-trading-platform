import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { FundRow } from '@/types/funds';

/**
 * Searchable fund picker.
 *
 * A native select was the first attempt and it technically worked — it also
 * held 1063 options with no search, which is not a picker but a haystack. The
 * operator could not find a fund in it, which is the same as the feature not
 * existing.
 *
 * Matches on code, name and manager, because an operator looking for a fund
 * knows one of the three and rarely the code.
 */
const MAX_MATCHES = 8;

interface Props {
  readonly funds: readonly FundRow[];
  readonly exclude: readonly string[];
  readonly disabled?: boolean;
  readonly onPick: (fonKodu: string) => void;
}

export function FundPicker({ funds, exclude, disabled = false, onPick }: Props) {
  const { t } = useTranslation('funds');
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);

  const matches = useMemo(() => {
    const needle = query.trim().toLocaleUpperCase('tr');
    const excluded = new Set(exclude);
    const pool = funds.filter((f) => !excluded.has(f.fon_kodu));
    if (!needle) return pool.slice(0, MAX_MATCHES);
    return pool
      .filter(
        (f) =>
          f.fon_kodu.includes(needle) ||
          (f.fon_unvan ?? '').toLocaleUpperCase('tr').includes(needle) ||
          (f.kurucu_unvan ?? '').toLocaleUpperCase('tr').includes(needle),
      )
      .slice(0, MAX_MATCHES);
  }, [funds, exclude, query]);

  const commit = (code: string) => {
    onPick(code);
    setQuery('');
    setOpen(false);
    setActiveIndex(0);
  };

  return (
    <div
      className="funds-picker"
      ref={rootRef}
      onBlur={(e) => {
        // Only close when focus actually leaves the widget, or clicking a
        // suggestion would dismiss the list before the click registers.
        if (!rootRef.current?.contains(e.relatedTarget as Node)) setOpen(false);
      }}
    >
      <label className="funds-picker__field">
        <span className="text-muted">{t('compare.title')}</span>
        <input
          type="search"
          value={query}
          disabled={disabled}
          placeholder={disabled ? t('compare.full') : t('compare.search')}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            setActiveIndex(0);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault();
              setOpen(true);
              setActiveIndex((i) => Math.min(i + 1, matches.length - 1));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setActiveIndex((i) => Math.max(i - 1, 0));
            } else if (e.key === 'Enter' && open && matches[activeIndex]) {
              e.preventDefault();
              commit(matches[activeIndex].fon_kodu);
            } else if (e.key === 'Escape') {
              setOpen(false);
            }
          }}
          aria-expanded={open}
          aria-controls="fund-picker-list"
          role="combobox"
        />
      </label>

      {open && !disabled && matches.length > 0 && (
        <ul className="funds-picker__list" id="fund-picker-list" role="listbox">
          {matches.map((fund, i) => (
            <li key={fund.fon_kodu}>
              <button
                type="button"
                role="option"
                aria-selected={i === activeIndex}
                className={`funds-picker__option${i === activeIndex ? ' funds-picker__option--active' : ''}`}
                onMouseEnter={() => setActiveIndex(i)}
                onClick={() => commit(fund.fon_kodu)}
              >
                <span className="funds-code">{fund.fon_kodu}</span>
                <span className="funds-picker__name">{fund.fon_unvan}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
