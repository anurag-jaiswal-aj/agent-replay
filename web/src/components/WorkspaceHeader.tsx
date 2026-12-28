"use client";

import React from "react";
import { Moon, RefreshCw, Search, Sun } from "lucide-react";
import type { Tab } from "@/hooks/useAgentReplay";
import type { ThemeMode } from "@/hooks/useTheme";

const NAV_TABS: Array<{ id: Tab; label: string; key: string }> = [
  { id: "overview", label: "Overview", key: "1" },
  { id: "playground", label: "Playground", key: "2" },
  { id: "dag", label: "Traces", key: "3" },
  { id: "arena", label: "Arena", key: "4" },
  { id: "diff", label: "Diff", key: "5" },
  { id: "evals", label: "Evals", key: "6" },
  { id: "chaos", label: "Chaos", key: "7" },
];

export function WorkspaceHeader({
  tab,
  theme,
  geminiReady,
  apiVersion = "4.7.1",
  onSelectTab,
  onToggleTheme,
  onRefresh,
  onOpenCommand,
}: {
  tab: Tab;
  theme: ThemeMode;
  geminiReady: boolean;
  apiVersion?: string;
  onSelectTab: (t: Tab) => void;
  onToggleTheme: () => void;
  onRefresh: () => void;
  onOpenCommand: () => void;
}) {
  return (
    <header className="shrink-0 border-b border-line bg-surface">
      <div className="flex h-12 items-center justify-between gap-4 px-5">
        <div className="flex h-full min-w-0 items-center gap-6">
          {/* Brand mark */}
          <button
            onClick={() => onSelectTab("overview")}
            className="flex shrink-0 items-center gap-2 rounded text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-accent text-white shadow-xs">
              <svg
                viewBox="0 0 16 16"
                className="h-3.5 w-3.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="4" cy="4" r="1.6" />
                <circle cx="12" cy="4" r="1.6" />
                <circle cx="8" cy="12" r="1.6" />
                <path d="M4 5.6v1.4A2.6 2.6 0 0 0 6.6 9.6h2.8A2.6 2.6 0 0 0 12 7V5.6" />
              </svg>
            </span>
            <span className="text-[13.5px] font-semibold tracking-[-0.02em] text-ink">AgentReplay</span>
            <span className="rounded bg-subtle px-1.5 py-px font-mono text-[10px] font-medium text-ink-subtle">
              {apiVersion}
            </span>
          </button>

          {/* Primary navigation */}
          <nav className="hidden h-full items-center gap-0.5 md:flex" aria-label="Workspace navigation">
            {NAV_TABS.map((t) => {
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  onClick={() => onSelectTab(t.id)}
                  className={`relative flex h-full items-center gap-1 px-2.5 text-[12.5px] font-medium transition focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent ${
                    active ? "text-ink" : "text-ink-muted hover:text-ink"
                  }`}
                >
                  {t.label}
                  {active && <span className="absolute inset-x-1.5 bottom-0 h-[2px] rounded-full bg-accent" />}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Right utilities */}
        <div className="flex shrink-0 items-center gap-2">
          <span
            title={geminiReady ? "Connected to Gemini API" : "Running in offline heuristic mode"}
            className={`hidden items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10.5px] font-medium lg:inline-flex ${
              geminiReady
                ? "border-ok-line bg-ok-soft text-ok"
                : "border-warn-line bg-warn-soft text-warn"
            }`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${geminiReady ? "bg-ok" : "bg-warn"}`} />
            {geminiReady ? "gemini live" : "offline"}
          </span>

          <button
            onClick={onOpenCommand}
            className="hidden h-7 w-44 items-center justify-between gap-2 rounded-md border border-line bg-canvas px-2.5 text-[11px] text-ink-subtle transition hover:border-line-strong hover:text-ink-muted sm:flex"
          >
            <span className="inline-flex items-center gap-1.5">
              <Search className="h-3 w-3" /> Search…
            </span>
            <kbd className="rounded border border-line bg-surface px-1 py-px font-mono text-[9px] text-ink-subtle">⌘K</kbd>
          </button>

          <button
            onClick={onToggleTheme}
            title={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
            aria-label="Toggle color theme"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-line bg-surface text-ink-muted transition hover:border-line-strong hover:bg-subtle hover:text-ink"
          >
            {theme === "light" ? <Moon className="h-3.5 w-3.5" /> : <Sun className="h-3.5 w-3.5" />}
          </button>

          <button
            onClick={onRefresh}
            title="Refresh data"
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-[11px] font-medium text-ink-muted transition hover:border-line-strong hover:bg-subtle hover:text-ink"
          >
            <RefreshCw className="h-3 w-3" />
            <span className="hidden xl:inline">Refresh</span>
          </button>
        </div>
      </div>

      {/* Mobile horizontal nav */}
      <nav className="flex items-center gap-1 overflow-x-auto border-t border-line px-4 py-1 md:hidden">
        {NAV_TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => onSelectTab(t.id)}
            className={`shrink-0 rounded px-2.5 py-1 text-[11.5px] font-medium ${
              tab === t.id ? "bg-accent-soft text-accent" : "text-ink-muted"
            }`}
          >
            {t.label}
          </button>
        ))}
      </nav>
    </header>
  );
}
