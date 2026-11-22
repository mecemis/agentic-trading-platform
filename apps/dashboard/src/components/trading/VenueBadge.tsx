import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import type { LiveVenue } from '@/api/accounts';

/**
 * Names the account a live balance or order belongs to.
 *
 * Balance endpoints return bare numbers, and a testnet futures wallet renders
 * identically to a mainnet spot one — same fields, same USDT label. Without
 * this badge a four-figure sandbox balance reads as real money, which is
 * exactly the confusion it exists to remove. Render it wherever live wallet
 * numbers or a live order button appear.
 */

const NETWORK_TONE: Record<string, string> = {
  mainnet: 'badge-red', // real funds — loud on purpose
  testnet: 'badge-yellow',
  mock: 'badge-purple',
};

/** Networks are switched on explicitly rather than composing a key from the
 *  string: catalog keys are typed off the EN catalog, and an unrecognized
 *  network from a future backend must degrade to something readable instead
 *  of rendering a raw key. */
export function networkLabel(network: string, t: TFunction<'trading'>): string {
  switch (network) {
    case 'mainnet':
      return t('venue.mainnet');
    case 'testnet':
      return t('venue.testnet');
    case 'mock':
      return t('venue.mock');
    default:
      return network.toUpperCase();
  }
}

function networkTitle(venue: LiveVenue, t: TFunction<'trading'>): string | undefined {
  if (venue.real_money) return t('venue.realMoneyTitle');
  switch (venue.network) {
    case 'testnet':
      return t('venue.testnetTitle');
    case 'mock':
      return t('venue.mockTitle');
    default:
      return undefined;
  }
}

function exchangeName(exchange: string): string {
  return exchange.charAt(0).toUpperCase() + exchange.slice(1);
}

interface VenueBadgeProps {
  readonly venue: LiveVenue | undefined;
  readonly loading?: boolean;
}

export function VenueBadge({ venue, loading = false }: VenueBadgeProps) {
  const { t } = useTranslation('trading');

  // Unknown venue is itself information: never imply an account we can't name.
  if (!venue) {
    return (
      <span className="badge badge-yellow" title={t('venue.unknownTitle')}>
        {loading ? t('venue.loading') : t('venue.unknown')}
      </span>
    );
  }

  const market = venue.market_type === 'spot' ? t('venue.spot') : t('venue.perp');

  return (
    <span className={`badge ${NETWORK_TONE[venue.network] ?? 'badge-yellow'}`} title={networkTitle(venue, t)}>
      {exchangeName(venue.exchange)} · {market} · {networkLabel(venue.network, t)}
    </span>
  );
}
