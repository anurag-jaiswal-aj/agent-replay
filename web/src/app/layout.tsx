import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { ErrorBoundary } from "@/components/ErrorBoundary";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "AgentReplay — Flight Recorder, Chaos Tester & Eval Platform",
  description: "Deterministic DAG tracing, time-travel fork replay, chaos fault injection, and 3-tier regression evals for AI agents.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`dark ${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="antialiased selection:bg-zinc-700 selection:text-zinc-100">
        <ErrorBoundary>{children}</ErrorBoundary>
      </body>
    </html>
  );
}
