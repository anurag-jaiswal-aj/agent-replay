"use client";

import React from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || "Unexpected UI error" };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-[#090b10] p-6 text-slate-100">
          <div className="max-w-md space-y-3 rounded-2xl border border-red-500/40 bg-[#120d11] p-6 text-center">
            <AlertTriangle className="mx-auto h-7 w-7 text-red-400" />
            <h2 className="text-base font-bold text-white">Something went wrong in the UI</h2>
            <p className="font-mono text-xs text-red-200">{this.state.message}</p>
            <button
              onClick={() => this.setState({ hasError: false, message: "" })}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Try Again
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
