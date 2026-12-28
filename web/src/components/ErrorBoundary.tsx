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
        <div className="flex min-h-screen items-center justify-center bg-canvas p-6 text-ink">
          <div className="max-w-md space-y-3 rounded-xl border border-err-line bg-surface p-6 text-center shadow-lg">
            <AlertTriangle className="mx-auto h-7 w-7 text-err" />
            <h2 className="text-base font-semibold text-ink">Something went wrong in the UI</h2>
            <p className="font-mono text-xs text-err">{this.state.message}</p>
            <button
              onClick={() => {
                if (typeof window !== "undefined") window.location.assign("/");
                else this.setState({ hasError: false, message: "" });
              }}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:bg-accent-hover"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset view
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
