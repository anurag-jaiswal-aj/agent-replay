import type { Metadata } from "next";
import "./globals.css";
import { ErrorBoundary } from "@/components/ErrorBoundary";

export const metadata: Metadata = {
  title: "AgentReplay — Flight Recorder, Chaos Tester & Eval Platform",
  description: "Deterministic DAG tracing, time-travel fork replay, chaos fault injection, and 3-tier regression evals for AI agents.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="antialiased selection:bg-cyan-500/30 selection:text-cyan-200">
        <ErrorBoundary>{children}</ErrorBoundary>
      </body>
    </html>
  );
}
