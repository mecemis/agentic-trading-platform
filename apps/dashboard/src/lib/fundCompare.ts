// Putting several funds on one chart.
//
// The subtlety this module exists for: each fund's detail payload rebases its
// own line to 100 at ITS first session in the window. Two funds that both span
// the window share a base date and are directly comparable — but a fund that
// launched halfway through starts at 100 halfway along, and drawing that beside
// a full-window line compares two different periods while looking like one
// comparison. The younger fund's whole line sits at a level that means nothing
// next to the others.
//
// So every selected fund is rebased here, from raw prices, onto the LATEST
// first-session among them. That is the only span on which all of them have a
// price, and the page says when the window was trimmed to reach it.

import type { FundSeriesPoint } from '@/types/funds';

export interface ComparisonSeries {
  readonly fonKodu: string;
  readonly points: readonly { readonly tarih: string; readonly endeks: number | null }[];
}

/** The first session each series actually has a price for. */
export function firstPricedDate(series: readonly FundSeriesPoint[]): string | null {
  for (const point of series) {
    if (point.fiyat !== null && point.fiyat > 0) return point.tarih;
  }
  return null;
}

/**
 * The latest start among the series — the earliest date on which every one of
 * them has a price. Null when any series has none at all.
 */
export function commonStart(all: readonly (readonly FundSeriesPoint[])[]): string | null {
  let latest: string | null = null;
  for (const series of all) {
    const first = firstPricedDate(series);
    if (first === null) return null;
    if (latest === null || first > latest) latest = first;
  }
  return latest;
}

/**
 * Rebase one series to 100 at `start`.
 *
 * Points before `start` are dropped rather than extrapolated, and a session the
 * fund did not trade yields null so the line breaks instead of drawing a flat
 * segment through a day that did not happen.
 */
export function rebase(series: readonly FundSeriesPoint[], start: string): ComparisonSeries['points'] {
  const inWindow = series.filter((p) => p.tarih >= start);
  const base = inWindow.find((p) => p.fiyat !== null && p.fiyat > 0)?.fiyat ?? null;
  if (base === null) return [];
  return inWindow.map((p) => ({
    tarih: p.tarih,
    endeks: p.fiyat !== null && p.fiyat > 0 ? (p.fiyat / base) * 100 : null,
  }));
}

/** Distinct colours for comparison lines, in the order they are added. Chosen
 *  to stay apart from the primary fund, its peer median and the cash line. */
export const COMPARE_COLORS: readonly string[] = ['#e8a33d', '#7ec8e3', '#c78bd9', '#8fd694'];

/** How many funds can be compared at once. Beyond four the legend is longer
 *  than the chart is tall and no line is followable. */
export const MAX_COMPARISONS = 4;
