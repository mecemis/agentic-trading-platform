// Accounts API — the REAL exchange wallet, proxied by the api-gateway to
// live-execution-svc's adapter-backed balance/positions endpoints.
// This is the actual exchange account, NOT the internal paper-accounting
// balance served by portfolio-state.
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).

const BASE_URL = '/api/v1/accounts';

// Numeric fields arrive as JSON strings (Pydantic serializes Decimal as string).
export interface WalletBalance {
  readonly total_equity: string;
  readonly available_balance: string;
  readonly margin_used: string;
  readonly unrealized_pnl: string;
}

export interface WalletPosition {
  readonly symbol: string;
  readonly side: string;
  readonly quantity: string;
  readonly avg_entry_price: string;
  readonly unrealized_pnl: string;
}

async function request<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body: unknown = await res.json();
      if (body && typeof body === 'object' && 'detail' in body) {
        detail = String((body as { detail: unknown }).detail);
      }
    } catch {
      // non-JSON error body — keep the status line
    }
    throw new Error(`accounts API error: ${detail}`);
  }
  return res.json() as Promise<T>;
}

// The equity lane is paper-only: this reads the internal paper accounting
// (portfolio-state), NOT the live Binance wallet. Balance may be null on a
// fresh paper book; positions are netted per ticker.
export interface EquityAccount {
  readonly environment: string;
  readonly balance: WalletBalance | null;
  readonly positions: readonly WalletPosition[];
}

// Which account /balance and /positions actually describe. Those endpoints
// return bare numbers, and a testnet futures wallet looks exactly like a
// mainnet spot one — so anything that renders them next to an order button
// must render this too. `network`: 'mainnet' | 'testnet' | 'mock'.
export interface LiveVenue {
  readonly exchange: string;
  readonly market_type: string;
  readonly network: string;
  readonly real_money: boolean;
}

// Every venue this deployment can execute on, each with its own network,
// real-money flag and caps. `tradeable` is false for a venue that is named and
// reconciled but has no execution adapter yet — shown as unavailable rather
// than hidden, because "why isn't Bybit here?" is worse than a disabled row.
export interface VenueCaps {
  readonly armed: boolean;
  readonly symbol_whitelist: readonly string[];
  readonly max_order_notional_quote: number;
  readonly max_daily_notional_quote: number;
  readonly spent_today_quote: string;
  /** What the environment configured, so the operator can see whether a runtime
   *  override is in force and what it departed from. */
  readonly configured?: {
    readonly symbol_whitelist: readonly string[];
    readonly max_order_notional_quote: number;
    readonly max_daily_notional_quote: number;
  };
  readonly updated_by?: string;
  readonly updated_at?: string;
}

/** A cap change. Omitted fields are left alone, so one ceiling can be tightened
 *  without restating the others. `armed` is deliberately absent — arming is an
 *  environment decision and is not settable from the dashboard. */
export interface VenueCapUpdate {
  readonly max_order_notional_quote?: number;
  readonly max_daily_notional_quote?: number;
  readonly symbol_whitelist?: readonly string[];
}

export interface VenueEntry extends LiveVenue {
  readonly venue: string;
  readonly is_default: boolean;
  readonly tradeable: boolean;
  readonly caps: VenueCaps | null;
  /** False when the platform knows this exchange but this deployment has no
   *  credentials for it. Such a venue is listed (so its absence is explained)
   *  but must never be submitted against. */
  readonly configured?: boolean;
  /** Connected and reporting real balances, but with no order path. Distinct
   *  from `tradeable`, which is about whether an adapter exists at all — a
   *  read-only venue works, it just cannot be traded on. */
  readonly read_only?: boolean;
}

export interface VenueList {
  readonly default: string;
  readonly venues: readonly VenueEntry[];
}

function withVenue(path: string, venue?: string): string {
  return venue ? `${path}?venue=${encodeURIComponent(venue)}` : path;
}

// One currency in a venue's wallet. `quote_value` is the EXCHANGE's own
// valuation and is null when the venue does not report one (Binance spot and
// futures do not) — render that as unknown, never as zero.
export interface AssetHolding {
  readonly asset: string;
  readonly free: string;
  readonly locked: string;
  readonly total: string;
  readonly quote_value: string | null;
}

export interface HoldingsVenue extends VenueEntry {
  readonly balance: WalletBalance | null;
  readonly positions: readonly WalletPosition[];
  /** Per-currency wallet contents. `balance.total_equity` says what the account
   *  is worth; this says what is actually in it. Optional so a dashboard that
   *  loads against a not-yet-restarted gateway renders without the section
   *  rather than crashing mid-deploy. */
  readonly assets?: readonly AssetHolding[];
  /** The WALLET behind this venue. OKX and Bybit run unified accounts, so their
   *  perp and spot venues report the same funds under one scope. */
  readonly account_scope?: string;
  /** Whether THIS row's equity is the one counted in `quote_total`. On a unified
   *  account exactly one of the sibling venues carries it, so the page can show
   *  the other as a view of the same money rather than as extra money. */
  readonly counted_in_total?: boolean;
  readonly error: string | null;
  readonly configured: boolean;
}

/** One venue in full: identity + caps + balance + positions, assembled by the
 *  gateway. `error` non-null means the exchange could not be reached. */
export interface VenueDetail extends VenueEntry {
  readonly balance: WalletBalance | null;
  readonly positions: readonly WalletPosition[];
  readonly error?: string | null;
}

export interface Holdings {
  readonly default_venue: string | null;
  /** REAL money only. A testnet wallet is play money the exchange handed out;
   *  counting it here would overstate what the operator actually has. */
  readonly quote_total: string;
  /** Sandbox equity, kept separate so it can be shown without being added. */
  readonly sandbox_total?: string;
  readonly venues: readonly HoldingsVenue[];
  readonly equity: EquityAccount | null;
}

export const accountsApi = {
  balance: (venue?: string) => request<WalletBalance>(withVenue('/balance', venue)),
  positions: (venue?: string) => request<WalletPosition[]>(withVenue('/positions', venue)),
  equityAccount: () => request<EquityAccount>('/equity'),
  venue: () => request<LiveVenue>('/venue'),
  venues: () => request<VenueList>('/venues'),
  holdings: () => request<Holdings>('/holdings'),
  venueDetail: (venueId: string) => request<VenueDetail>(`/venues/${encodeURIComponent(venueId)}`),
  setVenueCaps: async (venueId: string, update: VenueCapUpdate): Promise<VenueCaps> => {
    const res = await fetch(`${BASE_URL}/venues/${encodeURIComponent(venueId)}/caps`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(update),
    });
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try {
        const body: unknown = await res.json();
        if (body && typeof body === 'object' && 'detail' in body) {
          detail = String((body as { detail: unknown }).detail);
        }
      } catch {
        // non-JSON error body — keep the status line
      }
      throw new Error(detail);
    }
    return res.json() as Promise<VenueCaps>;
  },
  /** Drop the override so the environment values take over again. Needed because
   *  every write merges forward — without it "no opinion" becomes unreachable. */
  clearVenueCaps: async (venueId: string): Promise<VenueCaps> => {
    const res = await fetch(`${BASE_URL}/venues/${encodeURIComponent(venueId)}/caps`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.json() as Promise<VenueCaps>;
  },
};
