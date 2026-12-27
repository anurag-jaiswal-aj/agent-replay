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

const THEME_INIT = `(function(){try{var t=localStorage.getItem('ar-theme');if(t==='dark'){document.documentElement.classList.add('dark');}else{document.documentElement.classList.remove('dark');}}catch(e){}})();`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT }} />
      </head>
      <body className="antialiased selection:bg-accent-soft selection:text-accent">
        <ErrorBoundary>{children}</ErrorBoundary>
      </body>
    </html>
  );
}
