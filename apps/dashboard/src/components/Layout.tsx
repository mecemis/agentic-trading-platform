import { Outlet, NavLink, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useWebSocket } from "@/hooks/useWebSocket";
import { LOCALES, setLocale, currentLocale } from "@/i18n";

// Labels are catalog keys; `as const` keeps them literal so `t(...)`
// type-checks each one against the EN catalog.
const NAV_GROUPS = [
  {
    label: "nav.groups.operations",
    // Wallet first, and it is also the landing route: "what do I have" is the
    // question the operator opens this dashboard to answer, so it should not be
    // three clicks and a scroll away.
    items: [
      { to: "/", label: "nav.items.wallet" },
      { to: "/overview", label: "nav.items.overview" },
    ],
  },
  {
    label: "nav.groups.markets",
    items: [
      { to: "/markets", label: "nav.items.charts" },
      { to: "/markets/pulse", label: "nav.items.marketPulse" },
      { to: "/markets/watchlist", label: "nav.items.watchlist" },
      { to: "/markets/squeeze", label: "nav.items.squeezeRadar" },
      { to: "/markets/backtest", label: "nav.items.backtestLab" },
    ],
  },
  {
    label: "nav.groups.funds",
    items: [
      { to: "/funds", label: "nav.items.fundRadar" },
      { to: "/funds/models", label: "nav.items.fundModels" },
      { to: "/funds/forecast", label: "nav.items.fundForecast" },
      { to: "/bist", label: "nav.items.bist" },
      { to: "/value", label: "nav.items.valueScreen" },
      { to: "/funds/portfolio", label: "nav.items.fundPortfolio" },
    ],
  },
  {
    label: "nav.groups.trading",
    items: [
      { to: "/bots", label: "nav.items.aiBots" },
      { to: "/trading/flow", label: "nav.items.flowTrader" },
      { to: "/trading/live", label: "nav.items.liveMonitor" },
      { to: "/trading/paper", label: "nav.items.paperSandbox" },
      { to: "/portfolio", label: "nav.items.portfolio" },
    ],
  },
  {
    label: "nav.groups.strategy",
    items: [
      { to: "/strategies", label: "nav.items.registryLab" },
      { to: "/evaluation", label: "nav.items.evaluation" },
    ],
  },
  {
    label: "nav.groups.narrativeIntel",
    items: [
      { to: "/narrative/radar", label: "nav.items.narrativeRadar" },
      { to: "/narrative/capital-flows", label: "nav.items.capitalFlows" },
      { to: "/narrative/opportunities", label: "nav.items.opportunities" },
      { to: "/narrative/portfolios", label: "nav.items.suggestedPortfolios" },
      { to: "/narrative/equity-sectors", label: "nav.items.equitySectors" },
      { to: "/narrative/equity-calendar", label: "nav.items.equityCalendar" },
    ],
  },
  {
    label: "nav.groups.riskOps",
    items: [
      { to: "/risk", label: "nav.items.riskGovernance" },
      { to: "/health", label: "nav.items.agentHealth" },
      { to: "/incidents", label: "nav.items.incidentsAlerts" },
    ],
  },
  {
    label: "nav.groups.admin",
    items: [
      { to: "/admin", label: "nav.items.adminPanel" },
      { to: "/settings", label: "nav.items.settings" },
    ],
  },
] as const;

// Label keys must stay literal for `t(...)` to type-check them against the
// EN catalog, so the breadcrumb map is derived from NAV_GROUPS rather than
// widened to `string`.
type NavLabel = (typeof NAV_GROUPS)[number]["items"][number]["label"];

//: route → nav catalog key, so the topbar names the page in the operator's
//: language instead of echoing the URL slug. Longest-prefix first so detail
//: routes (/bots/<id>) still resolve to their section.
const ROUTE_LABELS: ReadonlyArray<readonly [string, NavLabel]> = NAV_GROUPS.flatMap((group) =>
  group.items.map(({ to, label }) => [to, label] as readonly [string, NavLabel]),
)
  .filter(([to]) => to !== "/")
  .sort((a, b) => b[0].length - a[0].length);

function breadcrumbKey(pathname: string): NavLabel | null {
  const match = ROUTE_LABELS.find(([to]) => pathname === to || pathname.startsWith(`${to}/`));
  return match?.[1] ?? null;
}

export function Layout() {
  useWebSocket();
  const location = useLocation();
  const { t } = useTranslation();
  const active = currentLocale();
  // Unknown routes (e.g. /emergency) fall back to the Executive Overview label
  // rather than leaking a raw URL slug into the chrome.
  const breadcrumb = breadcrumbKey(location.pathname) ?? "topbar.executiveOverview";

  return (
    <div className="app-shell">
      <nav className="sidebar">
        <div className="sidebar__brand">
          <span className="sidebar__logo">CP</span>
          <span className="sidebar__title">CryptoPlatform</span>
        </div>

        <div className="sidebar__nav">
          {NAV_GROUPS.map((group) => (
            <div key={group.label} className="sidebar__group">
              <span className="sidebar__group-label">{t(group.label)}</span>
              {group.items.map(({ to, label }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={to === '/'}
                  className={({ isActive }) =>
                    `sidebar__link${isActive ? ' sidebar__link--active' : ''}`
                  }
                >
                  {t(label)}
                </NavLink>
              ))}
            </div>
          ))}
        </div>

        <div className="sidebar__footer">
          <NavLink to="/emergency" className="sidebar__emergency">
            {t("nav.killSwitch")}
          </NavLink>
          <span className="sidebar__env-badge">PAPER</span>
        </div>
      </nav>

      <div className="main-content">
        <header className="topbar">
          <span className="topbar__breadcrumb">{t(breadcrumb)}</span>
          <div className="topbar__right">
            <span className="topbar__clock font-mono" id="topbar-clock" />
            <span className="topbar__user">operator-1</span>
            <div className="topbar__locale" role="group" aria-label={t("topbar.language")}>
              {LOCALES.map((locale) => (
                <button
                  key={locale}
                  type="button"
                  className={`topbar__locale-btn${active === locale ? ' topbar__locale-btn--active' : ''}`}
                  aria-pressed={active === locale}
                  onClick={() => setLocale(locale)}
                >
                  {locale.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
        </header>
        <main className="page-content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
