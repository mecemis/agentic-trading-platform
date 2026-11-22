import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery } from '@tanstack/react-query';
import { accountsApi } from '@/api/accounts';
import { tradingApi, type TradeEnv, type TradeSide as Side } from '@/api/trading';
import { isEquityExchange } from '@/lib/candles';
import { fmtPriceAuto } from '@/lib/format';
import { useMarketSession } from '@/hooks/useCandles';
import { VenueBadge, networkLabel } from './VenueBadge';
import { VenuePicker } from './VenuePicker';

/**
 * Protective-exit levels handed in from elsewhere on the page.
 *
 * Staging only: it fills the two fields and opens the section, and deliberately
 * leaves SIZE empty. An order cannot be submitted without a size, so a prefill
 * physically cannot become a sent order without the operator typing a number —
 * which is the property that makes it safe to wire a one-click button to it.
 *
 * `key` identifies the suggestion, not the symbol: re-clicking the same row
 * after editing the fields should restore the suggestion, so the effect that
 * applies it watches this rather than the values.
 */
export interface TradePrefill {
  readonly stopLoss: string;
  readonly takeProfit: string;
  readonly key: string;
}

interface TradePanelProps {
  readonly symbol: string;
  readonly exchange: string;
  readonly lastPrice: number | null;
  /** Suggested stop/target to stage on the Buy side. Never submits. */
  readonly prefill?: TradePrefill;
}

const PCTS = [25, 50, 75, 100] as const;

/** Trailing distance the operator can ask for, in percent. Mirrors the
 *  server's `trail_pct` bounds (>0, <=50). */
const TRAIL_MIN_PCT = 0.01;
const TRAIL_MAX_PCT = 50;

/** Raw protective-exit form values. Kept as strings so a half-typed "0." is a
 *  legal intermediate state instead of snapping to 0. */
interface ProtectionInput {
  readonly stopLoss: string;
  readonly takeProfit: string;
  readonly trailPct: string;
}

const NO_PROTECTION: ProtectionInput = { stopLoss: '', takeProfit: '', trailPct: '' };

/** Distance of `level` from `price`, as a percent magnitude. */
function distancePct(level: number, price: number): string {
  return (Math.abs(level - price) / price * 100).toFixed(2);
}

function fmt(value: number, dp = 2): string {
  return value.toLocaleString('en-US', { maximumFractionDigits: dp });
}

function formatUtc(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const day = d.toLocaleDateString('en-US', { weekday: 'short', timeZone: 'UTC' });
  const time = d.toLocaleTimeString('en-US', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'UTC',
  });
  return `${day} ${time} UTC`;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

interface TradeSideProps {
  readonly side: Side;
  readonly base: string;
  readonly quote: string;
  readonly price: number | null;
  readonly avail: number | null;
  /** Overrides the "Avail" caption — on a perp venue the base figure is an
   *  open position size, not a spendable holding. */
  readonly availLabel?: string;
  readonly disabled: boolean;
  readonly pending: boolean;
  /** Whether this side can carry protective exits. Only Buy can: a Sell maps
   *  to close_long server-side, and a position being closed already carries
   *  whatever protection it was opened with. */
  readonly protectable: boolean;
  /** Staged stop/target for this side. Only the protectable side receives one. */
  readonly prefill?: TradePrefill;
  readonly onSubmit: (quantity: number, protection: ProtectionInput) => void;
}

/** One column of the split: Buy spends `quote`; Sell sells `base`. */
function TradeSide({
  side,
  base,
  quote,
  price,
  avail,
  availLabel,
  disabled,
  pending,
  protectable,
  prefill,
  onSubmit,
}: TradeSideProps) {
  const { t } = useTranslation('trading');
  const isBuy = side === 'buy';
  const [amount, setAmount] = useState('');
  const [showProtect, setShowProtect] = useState(false);
  const [protection, setProtection] = useState<ProtectionInput>(NO_PROTECTION);

  // Keyed on the suggestion, not on its values: the operator may edit a staged
  // level and then re-click the row to get the suggestion back, and comparing
  // values would treat that as "nothing changed". Size is untouched on purpose
  // — see TradePrefill.
  const prefillKey = protectable ? prefill?.key : undefined;
  useEffect(() => {
    if (prefillKey === undefined || prefill === undefined) return;
    setProtection({ stopLoss: prefill.stopLoss, takeProfit: prefill.takeProfit, trailPct: '' });
    setShowProtect(true);
    // `prefill` is read but intentionally not a dependency: only a new key
    // re-stages, so an unrelated parent re-render never overwrites an edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefillKey]);

  const amountNum = Number(amount);
  const hasPrice = price != null && price > 0;
  const hasAmount = amount.trim() !== '' && Number.isFinite(amountNum) && amountNum > 0;

  // Buy: amount is quote (USDT) to spend → quantity = amount / price.
  // Sell: amount is base units → quantity = amount.
  const quantity = useMemo(() => {
    if (!hasAmount || !hasPrice) return null;
    return isBuy ? amountNum / (price as number) : amountNum;
  }, [hasAmount, hasPrice, isBuy, amountNum, price]);

  const total = useMemo(() => {
    if (!hasAmount || !hasPrice) return null;
    return isBuy ? amountNum : amountNum * (price as number);
  }, [hasAmount, hasPrice, isBuy, amountNum, price]);

  const setPct = (pct: number) => {
    if (avail == null || avail <= 0) return;
    const next = (avail * pct) / 100;
    setAmount(isBuy ? next.toFixed(2) : next.toFixed(6));
  };

  // Protective exits are validated here as well as server-side. The server is
  // the authority, but a stop on the wrong side of the price is worth catching
  // before the order is placed rather than after it fills.
  const protect = useMemo(() => {
    const parse = (raw: string) => {
      const trimmed = raw.trim();
      if (trimmed === '') return null;
      const n = Number(trimmed);
      return Number.isFinite(n) ? n : NaN;
    };
    const sl = parse(protection.stopLoss);
    const tp = parse(protection.takeProfit);
    const trail = parse(protection.trailPct);
    const p = hasPrice ? (price as number) : null;
    return {
      sl,
      tp,
      trail,
      slError: sl != null && (Number.isNaN(sl) || sl <= 0 || (p != null && sl >= p)),
      tpError: tp != null && (Number.isNaN(tp) || tp <= 0 || (p != null && tp <= p)),
      trailError:
        trail != null && (Number.isNaN(trail) || trail < TRAIL_MIN_PCT || trail > TRAIL_MAX_PCT),
      any: sl != null || tp != null || trail != null,
    };
  }, [protection, hasPrice, price]);

  const protectArmed = protectable && showProtect;
  const protectInvalid = protectArmed && (protect.slError || protect.tpError || protect.trailError);
  const canSubmit = quantity != null && !disabled && !pending && !protectInvalid;

  const submit = () => {
    if (quantity == null) return;
    onSubmit(quantity, protectArmed ? protection : NO_PROTECTION);
  };

  return (
    <div className="trade-side">
      <div className="trade-side__avail">
        <span>{availLabel ?? t('trade.avail')}</span>
        <b>{avail != null ? `${fmt(avail, isBuy ? 2 : 6)} ${isBuy ? quote : base}` : '—'}</b>
      </div>

      <div className="trade-field trade-field--readonly">
        <span className="trade-field__key">{t('trade.price')}</span>
        {/* Magnitude-scaled: at a flat two digits a sub-cent perp shows "0"
            here, in the one field the operator checks before sending size. */}
        <span className="trade-field__input">{hasPrice ? fmtPriceAuto(price as number) : '—'}</span>
        <span className="trade-field__unit">{quote}</span>
      </div>

      <div className="trade-field">
        <span className="trade-field__key">{isBuy ? t('trade.total') : t('trade.amount')}</span>
        <input
          className="trade-field__input"
          type="number"
          min="0"
          step="any"
          inputMode="decimal"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          aria-label={isBuy ? t('trade.buyTotalAria', { quote }) : t('trade.sellAmountAria', { base })}
          placeholder="0.00"
        />
        <span className="trade-field__unit">{isBuy ? quote : base}</span>
      </div>

      <div className="trade-pct" role="group" aria-label={isBuy ? t('trade.buyQuickAria') : t('trade.sellQuickAria')}>
        {PCTS.map((pct) => (
          <button
            key={pct}
            type="button"
            className="trade-pct__btn"
            disabled={avail == null || avail <= 0}
            onClick={() => setPct(pct)}
            aria-label={isBuy ? t('trade.buyPct', { pct }) : t('trade.sellPct', { pct })}
          >
            {pct}%
          </button>
        ))}
      </div>

      <div className="trade-side__calc">
        {quantity != null && total != null
          ? isBuy
            ? `≈ ${fmt(quantity, 6)} ${base}`
            : `≈ ${fmt(total)} ${quote}`
          : ' '}
      </div>

      {protectable && (
        <div className="trade-protect">
          <label className="trade-protect__toggle">
            <input
              type="checkbox"
              checked={showProtect}
              onChange={(e) => setShowProtect(e.target.checked)}
            />
            <span>{t('protect.toggle')}</span>
          </label>

          {showProtect && (
            <div className="trade-protect__body">
              <div className={`trade-field ${protect.slError ? 'trade-field--invalid' : ''}`}>
                <span className="trade-field__key">{t('protect.stopLoss')}</span>
                <input
                  className="trade-field__input"
                  type="number"
                  min="0"
                  step="any"
                  inputMode="decimal"
                  value={protection.stopLoss}
                  onChange={(e) => setProtection((v) => ({ ...v, stopLoss: e.target.value }))}
                  aria-label={t('protect.ariaStopLoss')}
                  aria-invalid={protect.slError}
                  placeholder="—"
                />
                <span className="trade-field__unit">{quote}</span>
              </div>

              <div className={`trade-field ${protect.tpError ? 'trade-field--invalid' : ''}`}>
                <span className="trade-field__key">{t('protect.takeProfit')}</span>
                <input
                  className="trade-field__input"
                  type="number"
                  min="0"
                  step="any"
                  inputMode="decimal"
                  value={protection.takeProfit}
                  onChange={(e) => setProtection((v) => ({ ...v, takeProfit: e.target.value }))}
                  aria-label={t('protect.ariaTakeProfit')}
                  aria-invalid={protect.tpError}
                  placeholder="—"
                />
                <span className="trade-field__unit">{quote}</span>
              </div>

              <div className={`trade-field ${protect.trailError ? 'trade-field--invalid' : ''}`}>
                <span className="trade-field__key">{t('protect.trail')}</span>
                <input
                  className="trade-field__input"
                  type="number"
                  min="0"
                  step="any"
                  inputMode="decimal"
                  value={protection.trailPct}
                  onChange={(e) => setProtection((v) => ({ ...v, trailPct: e.target.value }))}
                  aria-label={t('protect.ariaTrail')}
                  aria-invalid={protect.trailError}
                  placeholder="—"
                />
                <span className="trade-field__unit">%</span>
              </div>

              <p className="trade-protect__note">
                {protect.slError
                  ? t('protect.slInvalid')
                  : protect.tpError
                    ? t('protect.tpInvalid')
                    : protect.trailError
                      ? t('protect.trailInvalid', { min: TRAIL_MIN_PCT, max: TRAIL_MAX_PCT })
                      : hasPrice && protect.any
                        ? [
                            protect.sl != null
                              ? t('protect.belowPrice', {
                                  pct: distancePct(protect.sl, price as number),
                                })
                              : null,
                            protect.tp != null
                              ? t('protect.abovePrice', {
                                  pct: distancePct(protect.tp, price as number),
                                })
                              : null,
                            protect.trail != null ? t('protect.trailHint', { pct: protect.trail }) : null,
                          ]
                            .filter(Boolean)
                            .join(' · ')
                        : t('protect.hint')}
              </p>
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        className={`trade-btn ${isBuy ? 'trade-btn--buy' : 'trade-btn--sell'}`}
        disabled={!canSubmit}
        onClick={submit}
      >
        {pending ? t('trade.submitting') : isBuy ? t('trade.buyBase', { base }) : t('trade.sellBase', { base })}
      </button>
    </div>
  );
}

export function TradePanel({ symbol, exchange, lastPrice, prefill }: TradePanelProps) {
  const { t } = useTranslation('trading');
  const isEquity = isEquityExchange(exchange);

  const [base, quote] = useMemo(() => {
    if (isEquity) return [symbol, 'USD'];
    const parts = symbol.split('-');
    return [parts[0] ?? symbol, parts[1] ?? 'USDT'];
  }, [symbol, isEquity]);

  const [env, setEnv] = useState<TradeEnv>('paper');
  const [confirmText, setConfirmText] = useState('');

  // Equities are paper-only for now (live Alpaca execution deferred — EI-4).
  const liveAllowed = !isEquity;
  const effectiveEnv: TradeEnv = liveAllowed ? env : 'paper';

  // Equity venues are session-gapped: block order entry when NYSE is closed.
  // The server enforces this too (fail-closed) — this is the fast, honest UX.
  const session = useMarketSession(exchange, isEquity);
  const marketClosed =
    isEquity && session.data !== undefined && !session.data.is_24_7 && session.data.state !== 'open';
  const nextOpen = session.data?.next_session_open ?? null;

  // Which venue a live order fills on. Declared before the balance/positions
  // queries because they read the chosen venue, not the default one.
  const [pickedVenue, setPickedVenue] = useState<string | null>(null);

  // Crypto reads the live exchange wallet; equities are paper-only, so their
  // "avail" must come from the internal paper account (portfolio-state), never
  // the exchange wallet. Each source is fetched only for its own venue.
  // Balance and positions follow the CHOSEN venue: showing Binance's balance
  // while an OKX order is staged is the same class of lie the venue badge was
  // added to remove.
  const balanceQuery = useQuery({
    queryKey: ['accounts', 'balance', pickedVenue],
    queryFn: () => accountsApi.balance(pickedVenue ?? undefined),
    enabled: !isEquity,
  });
  const positionsQuery = useQuery({
    queryKey: ['accounts', 'positions', pickedVenue],
    queryFn: () => accountsApi.positions(pickedVenue ?? undefined),
    enabled: !isEquity,
  });
  const equityAccountQuery = useQuery({
    queryKey: ['accounts', 'equity'],
    queryFn: accountsApi.equityAccount,
    enabled: isEquity,
  });
  // Which account the crypto wallet above belongs to, and where a Live order
  // would actually land. Process config — it only changes on redeploy, so a
  // long staleTime is plenty. Paper never touches it (paper-execution
  // simulates internally and reaches no exchange).
  const venueQuery = useQuery({
    queryKey: ['accounts', 'venue'],
    queryFn: accountsApi.venue,
    enabled: !isEquity,
    staleTime: 5 * 60_000,
  });
  const venue = venueQuery.data;
  // Every configured execution venue, so the operator can choose where a live
  // order fills. Separate from the chart's exchange selector by design: that
  // picks a candle series, this picks a book.
  const venuesQuery = useQuery({
    queryKey: ['accounts', 'venues'],
    queryFn: accountsApi.venues,
    enabled: !isEquity,
    staleTime: 5 * 60_000,
  });
  const venueEntries = venuesQuery.data?.venues ?? [];
  // Default to the venue that serves venue-less orders, so the panel behaves
  // exactly as before until the operator actively picks something else.
  const activeVenue = pickedVenue ?? venuesQuery.data?.default ?? null;
  const activeEntry = venueEntries.find((v) => v.venue === activeVenue);

  const availQuote = isEquity
    ? equityAccountQuery.data?.balance
      ? Number(equityAccountQuery.data.balance.available_balance)
      : null
    : balanceQuery.data
      ? Number(balanceQuery.data.available_balance)
      : null;
  const availBase = useMemo(() => {
    const positions = isEquity ? equityAccountQuery.data?.positions : positionsQuery.data;
    const pos = positions?.find((p) => p.symbol === symbol);
    return pos ? Number(pos.quantity) : null;
  }, [isEquity, equityAccountQuery.data, positionsQuery.data, symbol]);

  const liveConfirmed = effectiveEnv !== 'live' || confirmText.trim().toUpperCase() === symbol.toUpperCase();

  // The heading used to say "Spot Trade" unconditionally, while live-exec's
  // market_type defaults to futures — so a "Spot" panel could open a leveraged
  // perp. Name the market the configured venue actually trades, and only when
  // we know it: Paper reaches no venue, so it stays neutral.
  const isLiveCrypto = !isEquity && effectiveEnv === 'live';
  // The chosen venue's descriptor when there is one, else the default venue's.
  const shownVenue = activeEntry ?? venue;
  const panelTitle =
    isLiveCrypto && shownVenue
      ? shownVenue.market_type === 'spot'
        ? t('trade.spotTitle')
        : t('trade.perpTitle')
      : t('trade.title');

  // availBase comes from the venue's open positions. On a perp venue that is a
  // position size, not a holding you own — calling it "Avail" invited reading
  // an open long as spot coins sitting in the wallet.
  const baseAvailLabel =
    isLiveCrypto && shownVenue && shownVenue.market_type !== 'spot' ? t('trade.availPosition') : undefined;

  const mutation = useMutation({
    mutationFn: (vars: { side: Side; quantity: number; protection: ProtectionInput }) =>
      tradingApi.manualOrder({
        environment: effectiveEnv,
        exchange,
        // Name the venue explicitly — the server prefers it over the label.
        ...(activeVenue && !isEquity ? { venue: activeVenue } : {}),
        symbol,
        side: vars.side,
        quantity: vars.quantity.toFixed(8),
        reference_price: (lastPrice as number).toString(),
        // Omit rather than send empty strings: an absent key means "no
        // protection", while "" would fail the server's Decimal parse.
        ...(vars.protection.stopLoss.trim() ? { stop_loss: vars.protection.stopLoss.trim() } : {}),
        ...(vars.protection.takeProfit.trim() ? { take_profit: vars.protection.takeProfit.trim() } : {}),
        ...(vars.protection.trailPct.trim() ? { trail_pct: vars.protection.trailPct.trim() } : {}),
        confirm: effectiveEnv === 'live',
      }),
  });

  const pendingSide = mutation.isPending ? mutation.variables?.side : undefined;
  const submitDisabled = lastPrice == null || !liveConfirmed || marketClosed;
  const result = mutation.data;

  const submit = (side: Side, quantity: number, protection: ProtectionInput) =>
    mutation.mutate({ side, quantity, protection });

  // What protection the SERVER says it armed, not what the form contained —
  // the two differ whenever a field was left blank or silently dropped.
  const armedSummary = useMemo(() => {
    if (result == null || result.verdict !== 'approved') return null;
    const parts = [
      result.stop_loss ? t('protect.armedSl', { price: result.stop_loss }) : null,
      result.take_profit ? t('protect.armedTp', { price: result.take_profit }) : null,
      result.trail_distance_bps ? t('protect.armedTrail', { pct: result.trail_distance_bps / 100 }) : null,
    ].filter(Boolean);
    return parts.length > 0 ? t('protect.armed', { list: parts.join(', ') }) : null;
  }, [result, t]);

  return (
    <section className="trade-panel" aria-labelledby="trade-panel-heading">
      <div className="trade-panel__head">
        <div className="trade-panel__title" id="trade-panel-heading">
          {panelTitle} <span className="trade-panel__pair">{symbol}</span>
          {lastPrice != null && <span className="trade-panel__mark">{fmt(lastPrice)} {quote}</span>}
          {isLiveCrypto && <VenueBadge venue={shownVenue} loading={venueQuery.isLoading} />}
        </div>
        <div className="seg" role="group" aria-label={t('trade.ariaEnvironment')}>
          <button
            type="button"
            className="seg__btn"
            aria-pressed={effectiveEnv === 'paper'}
            onClick={() => setEnv('paper')}
          >
            {t('trade.paper')}
          </button>
          <button
            type="button"
            className="seg__btn seg__btn--live"
            aria-pressed={env === 'live'}
            onClick={() => setEnv('live')}
            disabled={!liveAllowed}
            title={liveAllowed ? undefined : t('trade.liveSoonTitle')}
          >
            {t('trade.live')}
          </button>
        </div>
      </div>

      {marketClosed && (
        <p className="trade-result trade-result--err">
          {t('trade.marketClosed', {
            opens: nextOpen ? t('trade.opensSuffix', { time: formatUtc(nextOpen) }) : '',
          })}
        </p>
      )}
      {isEquity && !marketClosed && (
        <p className="trade-panel__note">{t('trade.delayedNote')}</p>
      )}

      {!isEquity && venueEntries.length > 0 && (
        // Shown on Paper too. Paper reaches no exchange, but it *simulates* one,
        // and which one it simulates is the whole point of rehearsing a venue
        // before arming it. Hiding the picker here made the operator unable to
        // choose an exchange in the only mode they actually trade in.
        <VenuePicker
          venues={venueEntries}
          selected={activeVenue}
          onSelect={setPickedVenue}
          disabled={mutation.isPending}
          simulated={!isLiveCrypto}
        />
      )}

      <div className="trade-types" role="group" aria-label={t('trade.ariaOrderType')}>
        <button type="button" className="trade-types__tab trade-types__tab--active">
          {t('trade.market')}
        </button>
        <button type="button" className="trade-types__tab" disabled title={t('trade.limitSoon')}>
          {t('trade.limit')}
        </button>
      </div>

      <div className="trade-grid">
        <TradeSide
          side="buy"
          base={base}
          quote={quote}
          price={lastPrice}
          avail={availQuote}
          disabled={submitDisabled}
          pending={pendingSide === 'buy'}
          protectable
          prefill={prefill}
          onSubmit={(qty, protection) => submit('buy', qty, protection)}
        />
        <TradeSide
          side="sell"
          base={base}
          quote={quote}
          price={lastPrice}
          avail={availBase}
          availLabel={baseAvailLabel}
          disabled={submitDisabled}
          pending={pendingSide === 'sell'}
          protectable={false}
          onSubmit={(qty, protection) => submit('sell', qty, protection)}
        />
      </div>

      {effectiveEnv === 'live' && (
        <div className="trade-live">
          <span className="trade-live__msg">
            {/* "LIVE uses real funds" is a lie on testnet/mock, and a lie that
                cries wolf makes the real warning worth less. Say which it is.
                Unknown venue keeps the conservative real-funds wording. */}
            {shownVenue && !shownVenue.real_money
              ? t('trade.liveSandboxWarning', { symbol, network: networkLabel(shownVenue.network, t) })
              : t('trade.liveWarning', { symbol })}
          </span>
          <input
            className="trade-live__input"
            type="text"
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            placeholder={symbol}
            aria-label={t('trade.ariaConfirmLive')}
          />
        </div>
      )}

      {lastPrice == null && (
        <p className="trade-result trade-result--err">{t('trade.noPrice')}</p>
      )}

      {mutation.isError && <p className="trade-result trade-result--err">{errorMessage(mutation.error, t('trade.orderFailed'))}</p>}

      {result != null && (
        <p className={`trade-result ${result.verdict === 'approved' ? 'trade-result--ok' : 'trade-result--err'}`}>
          {result.verdict === 'approved'
            ? `${t('trade.approved', { env: result.environment, id: result.intent_id })}${armedSummary ?? ''}`
            : t('trade.rejected', { reason: result.reason ?? t('trade.noReason') })}
        </p>
      )}
    </section>
  );
}
