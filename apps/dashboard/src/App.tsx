import { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Layout } from "@/components/Layout";
import { LoadingSpinner } from "@/components/ui";
import { OverviewPage } from "@/pages/OverviewPage";
import { PaperMonitorPage } from "@/pages/PaperMonitorPage";
import { PortfolioPage } from "@/pages/PortfolioPage";
import { StrategiesPage } from "@/pages/StrategiesPage";
import { RiskPage } from "@/pages/RiskPage";
import { AgentHealthPage } from "@/pages/AgentHealthPage";
import { IncidentsPage } from "@/pages/IncidentsPage";
import { EvaluationPage } from "@/pages/EvaluationPage";
import { AdminPage } from "@/pages/AdminPage";
import { EmergencyPage } from "@/pages/EmergencyPage";
import { NarrativeRadarPage } from "@/pages/NarrativeRadarPage";
import { CapitalFlowsPage } from "@/pages/CapitalFlowsPage";
import { OpportunitiesPage } from "@/pages/OpportunitiesPage";
import { PortfoliosPage } from "@/pages/PortfoliosPage";
import { WatchlistPage } from "@/pages/WatchlistPage";
import { SqueezePage } from '@/pages/SqueezePage';
import { MarketPulsePage } from "@/pages/MarketPulsePage";
import { SettingsPage } from "@/pages/SettingsPage";

// Code-split: keeps lightweight-charts out of the main bundle.
const MarketsPage = lazy(() =>
  import("@/pages/MarketsPage").then((m) => ({ default: m.MarketsPage })),
);

const BacktestPage = lazy(() =>
  import("@/pages/BacktestPage").then((m) => ({ default: m.BacktestPage })),
);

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
          {/* Emergency page is standalone — no layout, minimal JS */}
          <Route path="/emergency" element={<EmergencyPage />} />

          <Route element={<Layout />}>
            <Route index element={<Navigate to="/overview" replace />} />
            <Route path="/overview" element={<OverviewPage />} />
            <Route
              path="/markets"
              element={
                <Suspense fallback={<LoadingSpinner size="lg" />}>
                  <MarketsPage />
                </Suspense>
              }
            />
            <Route path="/markets/pulse" element={<MarketPulsePage />} />
            <Route path="/markets/watchlist" element={<WatchlistPage />} />
            <Route path="/markets/squeeze" element={<SqueezePage />} />
            <Route
              path="/markets/backtest"
              element={
                <Suspense fallback={<LoadingSpinner size="lg" />}>
                  <BacktestPage />
                </Suspense>
              }
            />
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
