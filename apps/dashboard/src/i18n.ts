// i18n runtime — single global i18next instance (P0 of the Turkish i18n
// roadmap, docs/plans/2026-07-19-turkish-i18n-roadmap.md).
//
// Design decisions this file encodes:
// - Locale is a presentation preference → localStorage, same pattern as
//   outlookPrefs.ts. No browser-language detection: single-operator machine,
//   deterministic default.
// - Default is 'tr' since Phase 3 (D2); the TR/EN switcher persists an
//   explicit choice, which always wins over the default.
// - fallbackLng 'en': an untranslated key renders its English text, never a
//   raw key.
// - Catalogs are statically imported (bundled): internal dashboard, no lazy
//   namespace loading. New namespaces register in `resources` below and are
//   automatically covered by the catalog-parity test.

import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import enCommon from "@/locales/en/common.json";
import enMarkets from "@/locales/en/markets.json";
import enNarrative from "@/locales/en/narrative.json";
import enNews from "@/locales/en/news.json";
import enOps from "@/locales/en/ops.json";
import enSettings from "@/locales/en/settings.json";
import enEquity from "@/locales/en/equity.json";
import enBist from "@/locales/en/bist.json";
import enFunds from "@/locales/en/funds.json";
import enSqueeze from "@/locales/en/squeeze.json";
import enStrategy from "@/locales/en/strategy.json";
import enTrading from "@/locales/en/trading.json";
import enValue from "@/locales/en/value.json";
import trCommon from "@/locales/tr/common.json";
import trMarkets from "@/locales/tr/markets.json";
import trNarrative from "@/locales/tr/narrative.json";
import trNews from "@/locales/tr/news.json";
import trOps from "@/locales/tr/ops.json";
import trSettings from "@/locales/tr/settings.json";
import trEquity from "@/locales/tr/equity.json";
import trBist from "@/locales/tr/bist.json";
import trFunds from "@/locales/tr/funds.json";
import trSqueeze from "@/locales/tr/squeeze.json";
import trStrategy from "@/locales/tr/strategy.json";
import trTrading from "@/locales/tr/trading.json";
import trValue from "@/locales/tr/value.json";

export type Locale = "en" | "tr";

export const LOCALES: readonly Locale[] = ["en", "tr"];

// D2: flipped to 'tr' at the end of Phase 3 (P3, 2026-07-20) — a fresh
// profile now starts Turkish; an explicit switcher choice still wins via
// localStorage. Tests pin 'en' in src/test/setup.ts, so text assertions
// stay locale-stable.
const DEFAULT_LOCALE: Locale = "tr";
const STORAGE_KEY = "ui-locale";

export const resources = {
  en: {
    common: enCommon,
    markets: enMarkets,
    news: enNews,
    trading: enTrading,
    ops: enOps,
    settings: enSettings,
    strategy: enStrategy,
    narrative: enNarrative,
    squeeze: enSqueeze,
    equity: enEquity,
    bist: enBist,
    funds: enFunds,
    value: enValue,
  },
  tr: {
    common: trCommon,
    markets: trMarkets,
    news: trNews,
    trading: trTrading,
    ops: trOps,
    settings: trSettings,
    strategy: trStrategy,
    narrative: trNarrative,
    squeeze: trSqueeze,
    equity: trEquity,
    bist: trBist,
    funds: trFunds,
    value: trValue,
  },
} as const;

export function readStoredLocale(): Locale {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw === "en" || raw === "tr" ? raw : DEFAULT_LOCALE;
  } catch {
    return DEFAULT_LOCALE;
  }
}

/** Switch the UI locale and persist it. AI analysis requests read the live
 * locale via `currentLocale()` so analyses follow the UI language (D5). */
export function setLocale(locale: Locale): void {
  try {
    localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // localStorage unavailable — the switch still applies for this session.
  }
  void i18n.changeLanguage(locale);
}

export function currentLocale(): Locale {
  return i18n.language === "tr" ? "tr" : "en";
}

void i18n.use(initReactI18next).init({
  resources,
  lng: readStoredLocale(),
  fallbackLng: "en",
  defaultNS: "common",
  interpolation: { escapeValue: false }, // React escapes rendered text itself
  returnNull: false,
});

// Keep the document language + title in sync: `lang` drives a11y/spellcheck
// semantics, and the tab title is the one string that lives outside React
// (index.html ships the EN fallback for the pre-hydration paint).
function syncDocument(): void {
  document.documentElement.lang = i18n.language;
  document.title = i18n.t("app.title");
}

i18n.on("languageChanged", syncDocument);
syncDocument();

export default i18n;
