import { lazy, type ComponentType } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Layout } from "@/components/Layout";
// Eager: the landing page, and the emergency page, which must open without
// waiting for another chunk. Every other page is its own chunk; Layout shows a
// spinner in the content area while one loads.
import { OverviewPage } from "@/pages/OverviewPage";
import { EmergencyPage } from "@/pages/EmergencyPage";

function lazyPage<K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) {
  return lazy(() => load().then((module) => ({ default: module[name] })));
}

const AdvisorPage = lazyPage(() => import("@/pages/AdvisorPage"), "AdvisorPage");
const MarketsPage = lazyPage(() => import("@/pages/MarketsPage"), "MarketsPage");
const MarketPulsePage = lazyPage(() => import("@/pages/MarketPulsePage"), "MarketPulsePage");
const WatchlistPage = lazyPage(() => import("@/pages/WatchlistPage"), "WatchlistPage");
const SqueezePage = lazyPage(() => import("@/pages/SqueezePage"), "SqueezePage");
const BacktestPage = lazyPage(() => import("@/pages/BacktestPage"), "BacktestPage");
const PaperMonitorPage = lazyPage(() => import("@/pages/PaperMonitorPage"), "PaperMonitorPage");
const PortfolioPage = lazyPage(() => import("@/pages/PortfolioPage"), "PortfolioPage");
const StrategiesPage = lazyPage(() => import("@/pages/StrategiesPage"), "StrategiesPage");
const RiskPage = lazyPage(() => import("@/pages/RiskPage"), "RiskPage");
const AgentHealthPage = lazyPage(() => import("@/pages/AgentHealthPage"), "AgentHealthPage");
const IncidentsPage = lazyPage(() => import("@/pages/IncidentsPage"), "IncidentsPage");
const EvaluationPage = lazyPage(() => import("@/pages/EvaluationPage"), "EvaluationPage");
const AdminPage = lazyPage(() => import("@/pages/AdminPage"), "AdminPage");
const SettingsPage = lazyPage(() => import("@/pages/SettingsPage"), "SettingsPage");
const NarrativeRadarPage = lazyPage(() => import("@/pages/NarrativeRadarPage"), "NarrativeRadarPage");
const CapitalFlowsPage = lazyPage(() => import("@/pages/CapitalFlowsPage"), "CapitalFlowsPage");
const OpportunitiesPage = lazyPage(() => import("@/pages/OpportunitiesPage"), "OpportunitiesPage");
const PortfoliosPage = lazyPage(() => import("@/pages/PortfoliosPage"), "PortfoliosPage");

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchInterval: 10_000,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          {/* Emergency page is standalone: no layout, in the main bundle */}
          <Route path="/emergency" element={<EmergencyPage />} />

          <Route element={<Layout />}>
            <Route index element={<Navigate to="/overview" replace />} />
            <Route path="/overview" element={<OverviewPage />} />
            <Route path="/advisor" element={<AdvisorPage />} />
            <Route path="/markets" element={<MarketsPage />} />
            <Route path="/markets/pulse" element={<MarketPulsePage />} />
            <Route path="/markets/watchlist" element={<WatchlistPage />} />
            <Route path="/markets/squeeze" element={<SqueezePage />} />
            <Route path="/markets/backtest" element={<BacktestPage />} />
            <Route path="/trading/paper" element={<PaperMonitorPage />} />
            <Route path="/portfolio" element={<PortfolioPage />} />
            <Route path="/strategies" element={<StrategiesPage />} />
            <Route path="/risk" element={<RiskPage />} />
            <Route path="/health" element={<AgentHealthPage />} />
            <Route path="/incidents" element={<IncidentsPage />} />
            <Route path="/evaluation" element={<EvaluationPage />} />
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/narrative/radar" element={<NarrativeRadarPage />} />
            <Route path="/narrative/capital-flows" element={<CapitalFlowsPage />} />
            <Route path="/narrative/opportunities" element={<OpportunitiesPage />} />
            <Route path="/narrative/portfolios" element={<PortfoliosPage />} />
          </Route>

          <Route path="*" element={<Navigate to="/overview" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
