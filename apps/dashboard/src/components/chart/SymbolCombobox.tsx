import { useEffect, useMemo, useRef, useState } from 'react';
import clsx from 'clsx';
import { Trans, useTranslation } from 'react-i18next';
import { useSymbolValidation } from '@/hooks/useOps';
import { normalizeSymbol, symbolSearchKey } from '@/lib/symbols';
import { isEquityVenue } from '@/lib/venues';

const MAX_MATCHES = 8;
const VALIDATE_DEBOUNCE_MS = 350;

export type MarketType = 'perp' | 'spot';

interface SymbolComboboxProps {
  readonly symbols: readonly string[];
  readonly symbol: string;
  readonly marketType: MarketType;
  /** Venue the box is picking for — decides symbol shape and which validator applies. */
  readonly exchange: string;
  readonly onSymbolChange: (symbol: string) => void;
}

/**
 * Searchable symbol picker. Filters symbols that already have stored candles
 * and lets the operator add any other Binance pair by typing it (e.g. "LDO",
 * "SUN"). Unknown entries are validated against Binance exchangeInfo as an
 * advisory hint; committing switches the chart to the pair so the backfill
 * panel can fetch its history.
 */
export function SymbolCombobox({ symbols, symbol, marketType, exchange, onSymbolChange }: SymbolComboboxProps) {
  const { t } = useTranslation('markets');
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [debouncedCandidate, setDebouncedCandidate] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);

  // A committed symbol change (from anywhere) clears the in-progress query.
  useEffect(() => {
    setQuery('');
  }, [symbol]);

  const knownSet = useMemo(() => new Set(symbols), [symbols]);

  const matches = useMemo(() => {
    const key = symbolSearchKey(query);
    const pool = key === '' ? symbols : symbols.filter((s) => symbolSearchKey(s).includes(key));
    return [...pool].sort().slice(0, MAX_MATCHES);
  }, [symbols, query]);

  const isEquity = isEquityVenue(exchange);
  const candidate = useMemo(() => normalizeSymbol(query, exchange), [query, exchange]);
  const showAdd = candidate !== null && !knownSet.has(candidate);

  // Options are the filtered known symbols plus, optionally, the add row.
  const optionCount = matches.length + (showAdd ? 1 : 0);
  const addIndex = showAdd ? matches.length : -1;

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  // Debounce the Binance validation lookup so each keystroke doesn't fire one.
  useEffect(() => {
    if (!showAdd || candidate === null) {
      setDebouncedCandidate('');
      return;
    }
    const id = setTimeout(() => setDebouncedCandidate(candidate), VALIDATE_DEBOUNCE_MS);
    return () => clearTimeout(id);
  }, [showAdd, candidate]);

  // Binance exchangeInfo has never heard of a US ticker, so asking it would
  // label every valid equity "not listed". No hint beats a wrong hint.
  const validation = useSymbolValidation(debouncedCandidate, marketType, !isEquity && debouncedCandidate.length > 0);
  const settled = validation.data?.symbol === candidate ? validation.data : undefined;
  const isValidating = showAdd && debouncedCandidate === candidate && settled === undefined;

  // Close the dropdown when clicking away.
  useEffect(() => {
    if (!open) return;
    const handleDown = (e: MouseEvent) => {
      if (rootRef.current !== null && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleDown);
    return () => document.removeEventListener('mousedown', handleDown);
  }, [open]);

  const commit = (next: string) => {
    onSymbolChange(next);
    setQuery('');
    setOpen(false);
  };

  const commitActive = () => {
    if (addIndex !== -1 && activeIndex === addIndex && candidate !== null) {
      commit(candidate);
      return;
    }
    if (matches.length > 0) {
      commit(matches[Math.min(activeIndex, matches.length - 1)]);
      return;
    }
    if (candidate !== null) commit(candidate);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setActiveIndex((i) => (optionCount === 0 ? 0 : (i + 1) % optionCount));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((i) => (optionCount === 0 ? 0 : (i - 1 + optionCount) % optionCount));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      commitActive();
    } else if (e.key === 'Escape') {
      setOpen(false);
      setQuery('');
    }
  };

  return (
    <div className="chart-toolbar__field symbol-combobox" ref={rootRef}>
      <span className="chart-toolbar__label" id="symbol-combobox-label">
        {t('toolbar.symbol')}
      </span>
      <input
        className="chart-toolbar__input symbol-combobox__input"
        role="combobox"
        aria-label={t('toolbar.symbol')}
        aria-expanded={open}
        aria-controls="symbol-combobox-list"
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        value={open ? query : symbol}
        placeholder={open ? symbol : t('toolbar.searchPlaceholder')}
        onFocus={() => {
          setOpen(true);
          setQuery('');
        }}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onKeyDown={handleKeyDown}
      />
      <span className="symbol-combobox__caret" aria-hidden>
        ▾
      </span>

      {open && (
        <ul className="symbol-combobox__list" id="symbol-combobox-list" role="listbox">
          {matches.length > 0 && (
            <li className="symbol-combobox__group" aria-hidden>
              {query.trim() === '' ? t('toolbar.storedPairs') : t('toolbar.matches')}
            </li>
          )}
          {matches.map((sym, i) => (
            <li key={sym} role="option" aria-selected={i === activeIndex}>
              <button
                type="button"
                className={clsx('symbol-combobox__option', {
                  'symbol-combobox__option--active': i === activeIndex,
                })}
                onMouseEnter={() => setActiveIndex(i)}
                onClick={() => commit(sym)}
              >
                {sym}
              </button>
            </li>
          ))}

          {showAdd && candidate !== null && (
            <li role="option" aria-selected={activeIndex === addIndex}>
              <button
                type="button"
                className={clsx('symbol-combobox__option symbol-combobox__add', {
                  'symbol-combobox__option--active': activeIndex === addIndex,
                })}
                onMouseEnter={() => setActiveIndex(addIndex)}
                onClick={() => commit(candidate)}
              >
                <span className="symbol-combobox__add-label">
                  <Trans
                    i18nKey="toolbar.addAndChart"
                    ns="markets"
                    values={{ symbol: candidate }}
                    components={{ sym: <strong /> }}
                  />
                </span>
                {!isEquity && (
                  <AddStatus
                    marketType={marketType}
                    isValidating={isValidating}
                    valid={settled?.valid}
                    reason={settled?.reason ?? null}
                  />
                )}
              </button>
            </li>
          )}

          {matches.length === 0 && !showAdd && (
            <li className="symbol-combobox__empty" aria-disabled>
              {isEquity ? (
                <Trans i18nKey="toolbar.typeATicker" ns="markets" components={{ c1: <code />, c2: <code /> }} />
              ) : (
                <Trans i18nKey="toolbar.typeAPair" ns="markets" components={{ c1: <code />, c2: <code /> }} />
              )}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

function AddStatus({
  marketType,
  isValidating,
  valid,
  reason,
}: {
  readonly marketType: MarketType;
  readonly isValidating: boolean;
  readonly valid: boolean | undefined;
  readonly reason: string | null;
}) {
  const { t } = useTranslation('markets');
  if (isValidating) {
    return <span className="symbol-combobox__status">{t('toolbar.checkingBinance')}</span>;
  }
  if (valid === true) {
    return <span className="symbol-combobox__status text-green">{t('toolbar.tradableOn', { marketType })}</span>;
  }
  if (valid === false) {
    return (
      <span className="symbol-combobox__status text-yellow">
        {reason ?? t('toolbar.notListedOn', { marketType })}
      </span>
    );
  }
  return null;
}
