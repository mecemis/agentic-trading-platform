import { Suspense, lazy } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Layout } from "@/components/Layout";
import { LoadingSpinner } from "@/components/ui";
import { OverviewPage } from "@/pages/OverviewPage";
import { LiveTradingPage } from "@/pages/LiveTradingPage";
import { BotsPage } from "@/pages/BotsPage";
import { PaperMonitorPage } from "@/pages/PaperMonitorPage";
import { PortfolioPage } from "@/pages/PortfolioPage";
import { VenueDetailPage } from '@/pages/VenueDetailPage';
import { AccountsPage } from "@/pages/AccountsPage";
import { StrategiesPage } from "@/pages/StrategiesPage";
import { RiskPage } from "@/pages/RiskPage";
import { AgentHealthPage } from "@/pages/AgentHealthPage";
import { IncidentsPage } from "@/pages/IncidentsPage";
import { EvaluationPage } from "@/pages/EvaluationPage";
import { AdminPage } from "@/pages/AdminPage";
import { EmergencyPage } from "@/pages/EmergencyPage";
import { EquityCalendarPage } from "@/pages/EquityCalendarPage";
import { EquitySectorsPage } from "@/pages/EquitySectorsPage";
import { FundsPage } from "@/pages/FundsPage";
import { FundDetailPage } from "@/pages/FundDetailPage";
import { FundPortfolioPage } from "@/pages/FundPortfolioPage";
import { BistDetailPage } from '@/pages/BistDetailPage';
import { BistPage } from '@/pages/BistPage';
import { ValueDetailPage } from '@/pages/ValueDetailPage';
import { ValueScreenPage } from '@/pages/ValueScreenPage';
import { FundForecastPage } from '@/pages/FundForecastPage';
import { FundModelsPage } from "@/pages/FundModelsPage";
import { NarrativeRadarPage } from "@/pages/NarrativeRadarPage";
import { CapitalFlowsPage } from "@/pages/CapitalFlowsPage";
import { OpportunitiesPage } from "@/pages/OpportunitiesPage";
import { PortfoliosPage } from "@/pages/PortfoliosPage";
import { WatchlistPage } from "@/pages/WatchlistPage";
import { SqueezePage } from '@/pages/SqueezePage';
import { MarketPulsePage } from "@/pages/MarketPulsePage";
import { SettingsPage } from "@/pages/SettingsPage";
import { FlowTraderPage } from "@/pages/FlowTraderPage";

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
            <Route path="/" element={<AccountsPage />} />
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
            <Route path="/funds" element={<FundsPage />} />
            {/* Before the code route: ":fonKodu" would otherwise catch "portfolio". */}
            <Route path="/funds/portfolio" element={<FundPortfolioPage />} />
            <Route path="/funds/models" element={<FundModelsPage />} />
            <Route path="/funds/forecast" element={<FundForecastPage />} />
            <Route path="/funds/:fonKodu" element={<FundDetailPage />} />
            <Route path="/bist" element={<BistPage />} />
            <Route path="/bist/:ticker" element={<BistDetailPage />} />
            <Route path="/value" element={<ValueScreenPage />} />
            <Route path="/value/:market/:symbol" element={<ValueDetailPage />} />
            <Route
              path="/markets/backtest"
              element={
                <Suspense fallback={<LoadingSpinner size="lg" />}>
                  <BacktestPage />
                </Suspense>
              }
            />
            <Route path="/bots" element={<BotsPage />} />
            <Route path="/bots/:botId" element={<BotsPage />} />
            <Route path="/trading/live" element={<LiveTradingPage />} />
            <Route path="/trading/paper" element={<PaperMonitorPage />} />
            <Route path="/trading/flow" element={<FlowTraderPage />} />
            <Route path="/portfolio" element={<PortfolioPage />} />
            <Route path="/accounts" element={<AccountsPage />} />
            <Route path="/accounts/:venueId" element={<VenueDetailPage />} />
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
            <Route path="/narrative/equity-sectors" element={<EquitySectorsPage />} />
            <Route path="/narrative/equity-calendar" element={<EquityCalendarPage />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
