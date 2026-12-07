// Central presentation formatters (P0 of the Turkish i18n roadmap — D3).
//
// POLICY — NUMBERS ARE ALWAYS en-US, regardless of UI locale: prices and
// quantities must read identically to the exchange UI and the chart axes,
// and a Turkish decimal comma on a tradable number ("62.394" vs "62,394")
// is an operator-misread hazard, not a localization nicety.
// Dates, times and relative ages DO follow the UI locale.
//
// Adoption: new code uses these; scattered `toLocaleString()` call sites are
// migrated per vertical slice in Phase 1.

import i18n from "@/i18n";

const NUM_LOCALE = "en-US";
const DASH = "–";

type Numeric = number | null | undefined;
type DateInput = string | number | Date | null | undefined;

function num(value: Numeric): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function date(value: DateInput): Date | null {
  if (value == null) return null;
  const d = value instanceof Date ? value : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

function dateLocale(): string {
  return i18n.language === "tr" ? "tr-TR" : "en-US";
}

/** Price in quote currency: fixed fraction digits, en-US separators. */
export function fmtPrice(value: Numeric, digits = 2): string {
  const v = num(value);
  if (v === null) return DASH;
  return v.toLocaleString(NUM_LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Dollars with the sign in front: -$25.50, $100.00. */
export function fmtUsd(value: Numeric, digits = 2): string {
  const v = num(value);
  if (v === null) return DASH;
  return `${v < 0 ? "-" : ""}$${fmtPrice(Math.abs(v), digits)}`;
}

/** Fraction digits actually used by a number, including exponential form.
 *
 * JS switches to exponential notation below 1e-6, so `String(1e-7)` is "1e-7"
 * and a naive split on "." reports zero decimals for the very prices that need
 * the most. `String()` gives the shortest round-trip form, so what it prints is
 * exactly the precision the value carries — no epsilon guessing required.
 */
function decimalsOf(value: number): number {
  const s = String(Math.abs(value));
  const e = s.indexOf('e');
  if (e === -1) return (s.split('.')[1] ?? '').length;
  const mantissa = (s.slice(0, e).split('.')[1] ?? '').length;
  const power = Number(s.slice(e + 1));
  return Number.isFinite(power) ? Math.max(0, mantissa - power) : mantissa;
}

/**
 * Fraction digits a whole price SERIES needs, read off the values themselves.
 *
 * A chart axis carries one format for every bar, so the digit count has to come
 * from the finest value present, not from the last one: with two digits a
 * 0.0028 perp renders every candle as "0.00" and the price scale goes blank —
 * which is what this exists to prevent, not merely to tidy.
 *
 * Inferred rather than configured because the exchange's tick size is not
 * ingested anywhere on this platform. Observed decimals are a sound proxy: a
 * window of candles exercises the tick many times over, and `String()` reports
 * a value's true precision exactly. Feed it RAW prices only — never a moving
 * average or other derived line, whose float noise reports 15+ digits.
 *
 * The maximum over the loaded range is deliberate. A symbol that traded far
 * lower a year ago needs its old bars legible too, and lightweight-charts
 * cannot vary precision by viewport; a trailing zero on today's bars is a much
 * smaller cost than a flatlined axis on last year's.
 */
export function priceScaleDigits(
  values: Iterable<Numeric>,
  { min = 2, max = 8 }: { min?: number; max?: number } = {},
): number {
  let digits = min;
  for (const value of values) {
    const v = num(value);
    if (v === null || v === 0) continue;
    const d = decimalsOf(v);
    if (d > digits) {
      digits = d;
      if (digits >= max) return max; // nothing finer can raise it — stop early
    }
  }
  return Math.min(digits, max);
}

/** Price with digits chosen from its own magnitude — for a SINGLE value.
 *
 * Distinct from `priceScaleDigits` on purpose. One number cannot reveal the
 * tick it was rounded to (0.0028 might be a 4- or a 7-decimal instrument), so a
 * lone price gets enough digits for its magnitude instead of a measured count.
 * Trailing zeros are trimmed above the two-digit floor, so a $63,770 pair still
 * reads "63,770.00" and a sub-cent one reads "0.0028397".
 */
export function fmtPriceAuto(value: Numeric): string {
  const v = num(value);
  if (v === null) return DASH;
  const abs = Math.abs(v);
  const digits = abs >= 1000 ? 2 : abs >= 1 ? 4 : 8;
  return v.toLocaleString(NUM_LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: digits });
}

/** Quantity/size: up to `maxDigits` fraction digits, trailing zeros trimmed. */
export function fmtQty(value: Numeric, maxDigits = 8): string {
  const v = num(value);
  if (v === null) return DASH;
  return v.toLocaleString(NUM_LOCALE, { maximumFractionDigits: maxDigits });
}

/** Percent VALUE already in percent units (2.34 → "2.34%"), optionally signed. */
export function fmtPct(value: Numeric, digits = 2, opts: { signed?: boolean } = {}): string {
  const v = num(value);
  if (v === null) return DASH;
  const body = v.toLocaleString(NUM_LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const sign = opts.signed && v > 0 ? "+" : "";
  return `${sign}${body}%`;
}

/** Locale-aware date + time (tr → "19.07.2026 14:30:05"). */
export function fmtDateTime(value: DateInput): string {
  const d = date(value);
  return d === null ? DASH : d.toLocaleString(dateLocale());
}

/** Locale-aware date only. */
export function fmtDate(value: DateInput): string {
  const d = date(value);
  return d === null ? DASH : d.toLocaleDateString(dateLocale());
}

/** Locale-aware time only. */
export function fmtTime(value: DateInput): string {
  const d = date(value);
  return d === null ? DASH : d.toLocaleTimeString(dateLocale());
}

/** Compact locale-aware date+time ("19 Jul, 14:30" / "19 Tem 14:30"). */
export function fmtDateShort(value: DateInput): string {
  const d = date(value);
  if (d === null) return DASH;
  const locale = i18n.language === "tr" ? "tr-TR" : "en-GB";
  return d.toLocaleString(locale, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Compact relative age, mirroring the server-side style ("3h ago"):
 * <1h → minutes, <48h → whole hours, else days with one decimal.
 * Future timestamps clamp to "0m ago" (same as the backend).
 * Unit labels come from the catalog (`time.*`) — Turkish text never lives in
 * component/lib code (check-i18n invariant). */
export function fmtRelative(value: DateInput, nowMs: number = Date.now()): string {
  const d = date(value);
  if (d === null) return DASH;
  const hours = Math.max(0, (nowMs - d.getTime()) / 3_600_000);
  if (hours < 1) {
    return i18n.t("time.minutesAgo", { n: Math.floor(hours * 60) });
  }
  if (hours < 48) {
    return i18n.t("time.hoursAgo", { n: Math.round(hours) });
  }
  return i18n.t("time.daysAgo", { n: (hours / 24).toFixed(1) });
}

/** Elapsed time as its two largest units ("2d 4h", "3h 5m", "42m"); for uptime.
 * Unit labels come from the catalog (`time.duration*`). */
export function fmtDuration(ms: Numeric): string {
  const v = num(ms);
  if (v === null || v < 0) return DASH;
  const totalMinutes = Math.floor(v / 60_000);
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  if (days > 0) return i18n.t("time.durationDays", { d: days, h: hours });
  if (hours > 0) return i18n.t("time.durationHours", { h: hours, m: minutes });
  return i18n.t("time.durationMinutes", { m: minutes });
}
