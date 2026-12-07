import { afterEach, describe, expect, test } from "vitest";

import i18n from "@/i18n";
import {
  fmtDate,
  fmtDateTime,
  fmtPct,
  fmtPrice,
  fmtPriceAuto,
  fmtQty,
  fmtDuration,
  fmtRelative,
  priceScaleDigits,
} from "./format";

const T0 = new Date("2026-07-19T12:00:00Z").getTime();

afterEach(async () => {
  await i18n.changeLanguage("en");
});

describe("number formatters (locale-independent by policy)", () => {
  test("fmtPrice pins en-US separators", () => {
    expect(fmtPrice(62394)).toBe("62,394.00");
    expect(fmtPrice(0.5, 4)).toBe("0.5000");
  });

  test("fmtPrice stays en-US even with UI locale tr (D3 policy)", async () => {
    await i18n.changeLanguage("tr");
    expect(fmtPrice(62394)).toBe("62,394.00");
  });

  test("fmtQty trims trailing zeros up to maxDigits", () => {
    expect(fmtQty(1.23)).toBe("1.23");
    expect(fmtQty(1500)).toBe("1,500");
    expect(fmtQty(0.12345678, 4)).toBe("0.1235");
  });

  test("fmtPct renders percent-unit values with optional sign", () => {
    expect(fmtPct(2.345)).toBe("2.35%");
    expect(fmtPct(2.345, 2, { signed: true })).toBe("+2.35%");
    expect(fmtPct(-1.2, 2, { signed: true })).toBe("-1.20%");
  });

  test("null/undefined/NaN render a dash", () => {
    expect(fmtPrice(null)).toBe("–");
    expect(fmtQty(undefined)).toBe("–");
    expect(fmtPct(Number.NaN)).toBe("–");
  });
});

describe("date formatters (locale-aware)", () => {
  test("en renders M/D/YYYY-style dates", () => {
    expect(fmtDate("2026-07-19T12:00:00Z")).toMatch(/^\d{1,2}\/\d{1,2}\/\d{4}$/);
  });

  test("tr renders DD.MM.YYYY-style dates", async () => {
    await i18n.changeLanguage("tr");
    expect(fmtDate("2026-07-19T12:00:00Z")).toMatch(/^\d{2}\.\d{2}\.\d{4}$/);
    expect(fmtDateTime("2026-07-19T12:00:00Z")).toMatch(/^\d{2}\.\d{2}\.\d{4}/);
  });

  test("invalid input renders a dash", () => {
    expect(fmtDateTime("not-a-date")).toBe("–");
    expect(fmtDate(null)).toBe("–");
  });
});

describe("fmtRelative (mirrors backend age style)", () => {
  test("en compact units", () => {
    expect(fmtRelative(new Date(T0 - 5 * 60_000), T0)).toBe("5m ago");
    expect(fmtRelative(new Date(T0 - 3 * 3_600_000), T0)).toBe("3h ago");
    expect(fmtRelative(new Date(T0 - 60 * 3_600_000), T0)).toBe("2.5d ago");
  });

  test("tr compact units", async () => {
    await i18n.changeLanguage("tr");
    expect(fmtRelative(new Date(T0 - 5 * 60_000), T0)).toBe("5 dk önce");
    expect(fmtRelative(new Date(T0 - 3 * 3_600_000), T0)).toBe("3 sa önce");
    expect(fmtRelative(new Date(T0 - 60 * 3_600_000), T0)).toBe("2.5 gün önce");
  });

  test("future timestamps clamp to zero like the backend", () => {
    expect(fmtRelative(new Date(T0 + 3_600_000), T0)).toBe("0m ago");
  });
});

describe("fmtDuration (uptime)", () => {
  test("en picks the two largest units", () => {
    expect(fmtDuration(42 * 60_000)).toBe("42m");
    expect(fmtDuration((3 * 60 + 5) * 60_000)).toBe("3h 5m");
    expect(fmtDuration((2 * 24 + 4) * 3_600_000 + 30 * 60_000)).toBe("2d 4h");
  });

  test("tr units", async () => {
    await i18n.changeLanguage("tr");
    expect(fmtDuration((3 * 60 + 5) * 60_000)).toBe("3 sa 5 dk");
    expect(fmtDuration((2 * 24 + 4) * 3_600_000)).toBe("2 gün 4 sa");
  });

  test("unknown or negative durations render a dash", () => {
    expect(fmtDuration(null)).toBe("–");
    expect(fmtDuration(-1)).toBe("–");
  });
});

describe("price precision (chart axis and sub-cent pairs)", () => {
  const candles = (...prices: number[]) => prices;

  test("reads the finest precision present, not the last value", () => {
    // The axis carries one format for every bar, so a single 7-decimal print
    // has to raise the whole series — otherwise that bar renders as 0.00.
    expect(priceScaleDigits(candles(0.0028157, 0.0028, 0.00284))).toBe(7);
  });

  test("a sub-cent pair no longer collapses to two digits", () => {
    // The reported bug: every 1000PEPE candle rendered "0.00" and the price
    // scale came back with no labels at all.
    expect(priceScaleDigits(candles(0.0028157, 0.0028469, 0.0028126))).toBe(7);
  });

  test("floors at two digits so ordinary pairs keep their familiar look", () => {
    // BTC perp ticks at 0.1; showing "63,770.0" would be correct but is a
    // gratuitous change to the case nobody complained about.
    expect(priceScaleDigits(candles(63770, 63735.4, 64077))).toBe(2);
  });

  test("caps so float noise cannot pin the axis at absurd precision", () => {
    expect(priceScaleDigits(candles(0.1 + 0.2))).toBe(8);
    expect(priceScaleDigits(candles(1 / 3), { max: 4 })).toBe(4);
  });

  test("handles exponential notation, where the naive split reports zero", () => {
    // String(1e-7) is "1e-7" — splitting on "." finds no decimals at all, on
    // exactly the prices that need the most of them.
    expect(priceScaleDigits(candles(1e-7))).toBe(7);
    expect(priceScaleDigits(candles(2.5e-7))).toBe(8);
  });

  test("ignores zeros and non-finite values rather than being dragged by them", () => {
    expect(priceScaleDigits(candles(0, Number.NaN, 0.0028157))).toBe(7);
    expect(priceScaleDigits([])).toBe(2);
  });

  test("fmtPriceAuto scales a single price by magnitude, trimming to a floor of 2", () => {
    expect(fmtPriceAuto(63770)).toBe("63,770.00");
    expect(fmtPriceAuto(12.5)).toBe("12.50");
    expect(fmtPriceAuto(0.0028397)).toBe("0.0028397");
    expect(fmtPriceAuto(null)).toBe("–");
  });

  test("fmtPriceAuto stays en-US under a Turkish UI (D3 policy)", async () => {
    await i18n.changeLanguage("tr");
    expect(fmtPriceAuto(63770)).toBe("63,770.00");
    expect(fmtPriceAuto(0.0028397)).toBe("0.0028397");
  });
});
