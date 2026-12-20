// Typed translation keys: `t('nav.items.overview')` type-checks against the
// EN catalog (source of truth). Adding a namespace? Register it here AND in
// src/i18n.ts `resources`.
import "i18next";

import type advisor from "@/locales/en/advisor.json";
import type common from "@/locales/en/common.json";
import type markets from "@/locales/en/markets.json";
import type narrative from "@/locales/en/narrative.json";
import type news from "@/locales/en/news.json";
import type ops from "@/locales/en/ops.json";
import type settings from "@/locales/en/settings.json";
import type squeeze from "@/locales/en/squeeze.json";
import type strategy from "@/locales/en/strategy.json";
import type trading from "@/locales/en/trading.json";

declare module "i18next" {
  interface CustomTypeOptions {
    defaultNS: "common";
    resources: {
      common: typeof common;
      markets: typeof markets;
      news: typeof news;
      trading: typeof trading;
      ops: typeof ops;
      settings: typeof settings;
      strategy: typeof strategy;
      narrative: typeof narrative;
      squeeze: typeof squeeze;
      advisor: typeof advisor;
    };
  }
}
