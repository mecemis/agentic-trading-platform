import React from "react";
import ReactDOM from "react-dom/client";
import "@/styles/index.css";
import "@/styles/components.css";
import "@/styles/narrative.css";
import "@/styles/markets.css";
import "@/styles/market-pulse.css";
import "@/styles/bots.css";
import "@/styles/trading.css";
import "@/styles/news.css";
import "@/styles/squeeze.css";
import "@/styles/watchlist.css";
import "@/styles/settings.css";
import "@/styles/holdings.css";
import "@/styles/funds.css";
import "@/i18n"; // initialize the global i18next instance before any component renders
import { App } from "./App";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
