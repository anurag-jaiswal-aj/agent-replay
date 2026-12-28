"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, CornerDownLeft, Search } from "lucide-react";
import type { Trace } from "@/lib/types";
import { useDialogFocusTrap } from "@/hooks/useDialogFocusTrap";
import type { Tab } from "@/hooks/useAgentReplay";
import { formatDuration } from "@/lib/time";

interface PaletteItem {
  id: string;
  group: "Actions" | "Navigation" | "Traces";
  label: string;
  hint?: string;
  status?: string;
  onSelect: () => void;
}

export function CommandPalette({
  open,
  traces,
  onClose,
  onNavigate,
  onSelectTrace,
  onRunEval,
  onDiagnose,
  onCopyLink,
  onNewThread,
  onToggleTheme,
  hasActiveTrace,
}: {
  open: boolean;
  traces: Trace[];
  onClose: () => void;
  onNavigate: (tab: Tab) => void;
  onSelectTrace: (traceId: string) => void;
  onRunEval: () => void;
  onDiagnose: () => void;
  onCopyLink: () => void;
  onNewThread: () => void;
  onToggleTheme: () => void;
  hasActiveTrace: boolean;
}) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useDialogFocusTrap(open, dialogRef, onClose);

  useEffect(() => {
    if (open) {
      prevFocusRef.current = document.activeElement as HTMLElement | null;
      setQuery("");
      setCursor(0);
      const t = window.setTimeout(() => inputRef.current?.focus(), 0);
      return () => {
        window.clearTimeout(t);
        prevFocusRef.current?.focus?.();
      };
    }
  }, [open]);

  useEffect(() => {
    if (open) {
      itemRefs.current[cursor]?.scrollIntoView?.({ block: "nearest" });
    }
  }, [cursor, open]);

  const items = useMemo<PaletteItem[]>(() => {
    const base: PaletteItem[] = [
      { id: "act-eval", group: "Actions", label: "Run eval suite", hint: "Evals", onSelect: onRunEval },
      { id: "act-thread", group: "Actions", label: "New playground thread", hint: "Playground", onSelect: onNewThread },
      { id: "act-theme", group: "Actions", label: "Toggle light / dark theme", hint: "Appearance", onSelect: onToggleTheme },
      ...(hasActiveTrace
        ? [
            { id: "act-diag", group: "Actions" as const, label: "Diagnose active trace", hint: "AI root cause", onSelect: onDiagnose },
            { id: "act-link", group: "Actions" as const, label: "Copy trace permalink", hint: "Share", onSelect: onCopyLink },
          ]
        : []),
      { id: "nav-ov", group: "Navigation", label: "Overview", hint: "1", onSelect: () => onNavigate("overview") },
      { id: "nav-play", group: "Navigation", label: "Playground", hint: "2", onSelect: () => onNavigate("playground") },
      { id: "nav-dag", group: "Navigation", label: "Traces", hint: "3", onSelect: () => onNavigate("dag") },
      { id: "nav-arena", group: "Navigation", label: "Arena", hint: "4", onSelect: () => onNavigate("arena") },
      { id: "nav-diff", group: "Navigation", label: "Diff", hint: "5", onSelect: () => onNavigate("diff") },
      { id: "nav-evals", group: "Navigation", label: "Evals", hint: "6", onSelect: () => onNavigate("evals") },
      { id: "nav-chaos", group: "Navigation", label: "Chaos", hint: "7", onSelect: () => onNavigate("chaos") },
      ...traces.slice(0, 40).map((t) => ({
        id: `tr-${t.id}`,
        group: "Traces" as const,
        label: t.version_tag,
        hint: `${t.id} · ${formatDuration(t.total_latency_ms)}`,
        status: t.status,
        onSelect: () => onSelectTrace(t.id),
      })),
    ];

    const q = query.trim().toLowerCase();
    if (!q) return base.slice(0, 18);
    return base.filter(
      (it) =>
        it.label.toLowerCase().includes(q) ||
        (it.hint || "").toLowerCase().includes(q) ||
        it.group.toLowerCase().includes(q)
    );
  }, [query, traces, hasActiveTrace, onNavigate, onSelectTrace, onRunEval, onDiagnose, onCopyLink, onNewThread, onToggleTheme]);

  useEffect(() => {
    setCursor(0);
  }, [query]);

  if (!open) return null;

  const grouped = (["Actions", "Navigation", "Traces"] as const)
    .map((g) => ({ group: g, items: items.filter((it) => it.group === g) }))
    .filter((sec) => sec.items.length > 0);

  let flatIdx = -1;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/35 px-4 pt-[12vh] backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setCursor((c) => (items.length ? (c + 1) % items.length : 0));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setCursor((c) => (items.length ? (c - 1 + items.length) % items.length : 0));
          } else if (e.key === "Enter" && items[cursor] && document.activeElement === inputRef.current) {
            e.preventDefault();
            items[cursor].onSelect();
            onClose();
          }
        }}
        className="w-full max-w-xl overflow-hidden rounded-xl border border-line bg-surface shadow-2xl"
      >
        <div className="flex items-center gap-2.5 border-b border-line px-3.5 py-2.5">
          <Search className="h-4 w-4 shrink-0 text-ink-subtle" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-activedescendant={items[cursor] ? `palette-item-${items[cursor].id}` : undefined}
            placeholder="Jump to trace, view, or run action…"
            className="w-full bg-transparent text-[13px] text-ink placeholder:text-ink-subtle focus:outline-none"
          />
          <kbd className="rounded border border-line bg-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-subtle">
            ESC
          </kbd>
        </div>

        <div className="max-h-[55vh] overflow-y-auto p-1.5">
          {grouped.length === 0 ? (
            <div className="px-3 py-8 text-center text-xs text-ink-subtle">No matches for “{query}”.</div>
          ) : (
            grouped.map((sec) => (
              <div key={sec.group} className="mb-1.5 last:mb-0">
                <div className="px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-ink-subtle">
                  {sec.group}
                </div>
                {sec.items.map((it) => {
                  flatIdx += 1;
                  const active = flatIdx === cursor;
                  const myIdx = flatIdx;
                  return (
                    <button
                      key={it.id}
                      id={`palette-item-${it.id}`}
                      ref={(el) => {
                        itemRefs.current[myIdx] = el;
                      }}
                      onMouseEnter={() => setCursor(myIdx)}
                      onClick={() => {
                        it.onSelect();
                        onClose();
                      }}
                      className={`flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-1.5 text-left text-[12px] transition ${
                        active ? "bg-accent-soft text-accent" : "text-ink"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        {it.status ? (
                          <span
                            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                              it.status === "ok" ? "bg-ok" : it.status === "error" ? "bg-err" : "bg-warn"
                            }`}
                          />
                        ) : (
                          <ArrowRight className={`h-3 w-3 shrink-0 ${active ? "text-accent" : "text-ink-subtle"}`} />
                        )}
                        <span className={`truncate ${it.group === "Traces" ? "font-mono" : "font-medium"}`}>
                          {it.label}
                        </span>
                      </div>
                      <span className="flex shrink-0 items-center gap-2 font-mono text-[10px] text-ink-subtle tabular-nums">
                        {it.hint && <span>{it.hint}</span>}
                        {active && <CornerDownLeft className="h-3 w-3 text-accent" />}
                      </span>
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="flex items-center justify-between border-t border-line bg-subtle/60 px-3.5 py-1.5 text-[10px] text-ink-subtle">
          <div className="flex items-center gap-3">
            <span>↑↓ navigate</span>
            <span>↵ select</span>
            <span>j/k step traces</span>
          </div>
          <span>1–7 switch views</span>
        </div>
      </div>
    </div>
  );
}
