import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import type { VenueEntry } from '@/api/accounts';
import { networkLabel } from './VenueBadge';

/**
 * Chooses which exchange an order executes on.
 *
 * Deliberately separate from the chart's exchange selector. That one picks a
 * *candle series*; this one picks a *book*. Conflating them is what let a panel
 * labelled "Spot" send orders to the perp adapter, so the two stay apart even
 * though today they often name the same exchange.
 *
 * Exchanges this deployment cannot reach are rendered **disabled with a reason**
 * rather than hidden. Hiding them made the picker show a single option, which
 * reads as "there is no choice here" when the truth is "the others need an API
 * key" — the operator asking "why can't I pick Bybit?" is worse served by
 * absence than by a row that answers.
 *
 * Two distinct reasons, never conflated:
 *   - not configured → no API key in this deployment
 *   - not tradeable  → the platform has no adapter for it at all
 */

interface VenuePickerProps {
  readonly venues: readonly VenueEntry[];
  readonly selected: string | null;
  readonly onSelect: (venue: string) => void;
  readonly disabled?: boolean;
  /** Paper: the order reaches no exchange, it simulates this venue. Labelled
   *  differently so "chosen" is never read as "connected". */
  readonly simulated?: boolean;
  /** Viewing, not routing an order. A venue with no execution adapter still has
   *  a balance worth looking at, so the wallet must be able to select it — while
   *  the order paths keep refusing it. The label still says why it cannot trade;
   *  only the disabling goes away.
   *
   *  A venue with no CREDENTIALS stays blocked either way: there is nothing to
   *  show, and letting it be selected would render empty KPIs that look like a
   *  zero balance instead of an unconfigured exchange. */
  readonly viewOnlyAllowed?: boolean;
  /** Two levels: exchange first, then the market inside it.
   *
   *  A flat list repeats the exchange name once per market ("OKX · Perp",
   *  "OKX · Spot"), which reads as two accounts when on OKX and Bybit it is one
   *  wallet reached two ways. Grouping states the account once and makes the
   *  market a choice inside it. Opt-in: order routing picks an exact venue and
   *  is better served by the flat list. */
  readonly grouped?: boolean;
}

function marketLabel(entry: VenueEntry, t: TFunction<'trading'>): string {
  return entry.market_type === 'spot' ? t('venue.spot') : t('venue.perp');
}

const EXCHANGE_NAMES: Record<string, string> = {
  binance: 'Binance',
  binance_tr: 'Binance TR',
  bybit: 'Bybit',
  okx: 'OKX',
  alpaca: 'Alpaca',
};

function exchangeName(exchange: string): string {
  return EXCHANGE_NAMES[exchange] ?? exchange.charAt(0).toUpperCase() + exchange.slice(1);
}

/** Why this venue cannot be TRADED on, or ``null`` when it can.
 *
 * Three distinct reasons, never conflated — they call for different actions:
 *   - read-only  → connected and reporting balances; there is no order path
 *   - no key     → this deployment has no credentials for it
 *   - no adapter → the platform cannot talk to it at all
 *
 * The first used to render as "SOON", which was simply false: a read-only venue
 * is working and showing the operator real money. "Coming soon" told them to
 * wait for something that had already arrived.
 */
function blockedReason(entry: VenueEntry, t: TFunction<'trading'>): string | null {
  if (entry.read_only === true) return t('holdings.viewOnly');
  if (entry.configured === false) return t('venue.noKey');
  if (!entry.tradeable) return t('venue.soon');
  return null;
}

export function VenuePicker({
  venues,
  selected,
  onSelect,
  disabled = false,
  simulated = false,
  viewOnlyAllowed = false,
  grouped = false,
}: VenuePickerProps) {
  const { t } = useTranslation('trading');

  if (venues.length === 0) return null;

  const isBlocked = (entry: VenueEntry) => {
    const blocked = blockedReason(entry, t);
    return disabled || (blocked !== null && !(viewOnlyAllowed && entry.configured !== false));
  };

  if (grouped) {
    const byExchange = new Map<string, VenueEntry[]>();
    for (const entry of venues) {
      byExchange.set(entry.exchange, [...(byExchange.get(entry.exchange) ?? []), entry]);
    }
    const current = venues.find((v) => v.venue === selected) ?? venues[0];
    const markets = byExchange.get(current.exchange) ?? [];

    return (
      <div className="venue-picker venue-picker--grouped">
        <span className="venue-picker__label">
          {simulated ? t('venue.pickerLabelPaper') : t('venue.pickerLabel')}
        </span>

        <div className="venue-picker__options" role="group" aria-label={t('venue.pickerAria')}>
          {[...byExchange.entries()].map(([exchange, entries]) => {
            // Selecting an exchange lands on a market you can actually open;
            // falling back to the first entry keeps the click from doing
            // nothing when every market under it is blocked.
            const target = entries.find((e) => !isBlocked(e));
            const anyReal = entries.some((e) => e.real_money);
            // An exchange whose every market is blocked stays visible but not
            // clickable: selecting it would open a venue with nothing behind
            // it, and empty KPIs read as a zero balance rather than as an
            // exchange this deployment cannot reach. The reason is on the chip.
            const reason = target === undefined ? blockedReason(entries[0], t) : null;
            return (
              <button
                key={exchange}
                type="button"
                className={`venue-picker__option${anyReal ? ' venue-picker__option--real' : ''}`}
                aria-pressed={exchange === current.exchange}
                disabled={disabled || target === undefined}
                onClick={() => target && onSelect(target.venue)}
              >
                <span className="venue-picker__name">{exchangeName(exchange)}</span>
                <span className="venue-picker__net">
                  {reason ??
                    (entries.length > 1
                      ? t('venue.marketCount', { count: entries.length })
                      : marketLabel(entries[0], t))}
                </span>
              </button>
            );
          })}
        </div>

        {/* The market row appears only when there is a choice to make. A single
            chip under an exchange with one market is noise, not information. */}
        {markets.length > 1 && (
          <div className="venue-picker__markets" role="group" aria-label={t('venue.marketAria')}>
            {markets.map((entry) => {
              const blocked = blockedReason(entry, t);
              return (
                <button
                  key={entry.venue}
                  type="button"
                  className={`venue-picker__market${entry.venue === selected ? ' venue-picker__market--on' : ''}`}
                  aria-pressed={entry.venue === selected}
                  disabled={isBlocked(entry)}
                  onClick={() => onSelect(entry.venue)}
                >
                  <span>{marketLabel(entry, t)}</span>
                  {/* Network per market, not per exchange: this deployment has a
                      TESTNET Binance perp beside a MAINNET Binance spot, and
                      naming the exchange alone would hide which is play money. */}
                  <span className="venue-picker__net">{blocked ?? networkLabel(entry.network, t)}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="venue-picker">
      <span className="venue-picker__label">
        {simulated ? t('venue.pickerLabelPaper') : t('venue.pickerLabel')}
      </span>
      <div className="venue-picker__options" role="group" aria-label={t('venue.pickerAria')}>
        {venues.map((entry) => {
          const blocked = blockedReason(entry, t);
          const title = blocked
            ? entry.tradeable
              ? t('venue.noKeyTitle')
              : t('venue.notTradeable')
            : entry.real_money
              ? t('venue.realMoneyTitle')
              : undefined;
          return (
            <button
              key={entry.venue}
              type="button"
              className={`venue-picker__option${entry.real_money ? ' venue-picker__option--real' : ''}`}
              aria-pressed={entry.venue === selected}
              disabled={disabled || (blocked !== null && !(viewOnlyAllowed && entry.configured !== false))}
              title={title}
              onClick={() => onSelect(entry.venue)}
            >
              <span className="venue-picker__name">
                {exchangeName(entry.exchange)} · {marketLabel(entry, t)}
              </span>
              <span className="venue-picker__net">{blocked ?? networkLabel(entry.network, t)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
