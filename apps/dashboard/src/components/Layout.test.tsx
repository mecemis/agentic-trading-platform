import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { api } from "@/api/client";
import i18n, { readStoredLocale } from "@/i18n";
import { Layout } from "./Layout";

vi.mock("@/api/client", () => ({
  api: { getOperator: vi.fn() },
}));

function renderLayout(path = "/") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Layout />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(api.getOperator).mockReset().mockResolvedValue({ name: "alice" });
});

afterEach(async () => {
  localStorage.clear();
  await i18n.changeLanguage("en");
});

describe("Layout operator chip", () => {
  test("shows the operator the gateway acts for instead of a placeholder", async () => {
    renderLayout();
    expect(await screen.findByText("alice", { selector: ".topbar__user" })).toBeInTheDocument();
    expect(screen.queryByText("operator-1")).not.toBeInTheDocument();
  });

  test("shows no operator chip when the gateway cannot say who it acts for", async () => {
    vi.mocked(api.getOperator).mockRejectedValue(new Error("API error: 502"));
    renderLayout();
    await vi.waitFor(() => expect(api.getOperator).toHaveBeenCalled());
    expect(document.querySelector(".topbar__user")).toBeNull();
  });
});

describe("Layout locale switching (P0 acceptance)", () => {
  // The suite pins EN in src/test/setup.ts so text assertions stay stable —
  // the app's own default is Turkish since P3 (covered below).
  test("renders the English nav under the EN-pinned test locale", () => {
    renderLayout();
    expect(screen.getByText("Markets")).toBeInTheDocument();
    expect(screen.getByText("Registry & Lab")).toBeInTheDocument();
    expect(screen.getByText("Executive Overview")).toBeInTheDocument();
  });

  test("a fresh profile with no stored choice defaults to Turkish (P3 flip)", () => {
    localStorage.clear();
    expect(readStoredLocale()).toBe("tr");
  });

  test("an explicit stored choice wins over the Turkish default", () => {
    localStorage.setItem("ui-locale", "en");
    expect(readStoredLocale()).toBe("en");
  });

  test("flips the nav to Turkish and back via the topbar switcher", async () => {
    renderLayout();

    fireEvent.click(screen.getByRole("button", { name: "TR" }));
    expect(await screen.findByText("Piyasalar")).toBeInTheDocument();
    expect(screen.getByText("Kayıt & Lab")).toBeInTheDocument();
    expect(screen.getByText("Yönetici Özeti")).toBeInTheDocument();
    // Glossary-pinned terms stay identical in both locales.
    expect(screen.getByText("Kill Switch")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "EN" }));
    expect(await screen.findByText("Markets")).toBeInTheDocument();
  });

  // The breadcrumb used to echo the URL slug, which stayed English in TR mode.
  test("the topbar breadcrumb names the page from the nav catalog", () => {
    renderLayout("/settings");
    expect(screen.getByText("Settings", { selector: ".topbar__breadcrumb" })).toBeInTheDocument();
  });

  test("a detail route resolves to its section label", () => {
    renderLayout("/strategies/abc-123");
    expect(screen.getByText("Registry & Lab", { selector: ".topbar__breadcrumb" })).toBeInTheDocument();
  });

  test("a route outside the nav falls back instead of leaking the slug", () => {
    renderLayout("/emergency");
    const crumb = screen.getByText("Executive Overview", { selector: ".topbar__breadcrumb" });
    expect(crumb).toBeInTheDocument();
  });

  test("persists the chosen locale and marks the active button", () => {
    renderLayout();

    fireEvent.click(screen.getByRole("button", { name: "TR" }));
    expect(localStorage.getItem("ui-locale")).toBe("tr");
    expect(screen.getByRole("button", { name: "TR" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "EN" })).toHaveAttribute("aria-pressed", "false");
  });
});

describe("Layout sidebar", () => {
  test("a Markets sub-page highlights only its own link, not Charts", () => {
    renderLayout("/markets/squeeze");
    const active = [...document.querySelectorAll(".sidebar__link--active")].map((el) => el.textContent);
    expect(active).toEqual(["Squeeze Radar"]);
  });

  test("the Charts page still highlights Charts", () => {
    renderLayout("/markets");
    const active = [...document.querySelectorAll(".sidebar__link--active")].map((el) => el.textContent);
    expect(active).toEqual(["Charts"]);
  });
});
