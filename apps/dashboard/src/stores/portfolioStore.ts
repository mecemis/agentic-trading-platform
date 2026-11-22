/**
 * Portfolio state store using Zustand.
 *
 * Receives real-time updates via WebSocket from the api-gateway.
 * Components subscribe to specific slices to minimize re-renders.
 */
import { create } from "zustand";

interface PortfolioState {
  // Equity
  totalEquity: number;
  availableBalance: number;
  unrealizedPnl: number;
  dailyPnl: number;
  drawdownFromPeak: number;

  // Exposure
  grossExposure: number;
  netExposure: number;
  concentrationHhi: number;

  // Counts
  activePositions: number;
  activeStrategies: number;

  // Actions
  updateFromSnapshot: (snapshot: Partial<PortfolioState>) => void;
}

export const usePortfolioStore = create<PortfolioState>((set) => ({
  totalEquity: 0,
  availableBalance: 0,
  unrealizedPnl: 0,
  dailyPnl: 0,
  drawdownFromPeak: 0,
  grossExposure: 0,
  netExposure: 0,
  concentrationHhi: 0,
  activePositions: 0,
  activeStrategies: 0,

  updateFromSnapshot: (snapshot) => set((state) => ({ ...state, ...snapshot })),
}));
