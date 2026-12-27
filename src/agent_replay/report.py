"""Self-contained, zero-dependency, XSS-safe HTML trace report generator.

Exports any recorded AgentReplay trace as a single dark-mode HTML file you can attach
to a GitHub PR, share in Slack/email, or archive — opens cleanly in any browser with no server.
"""
from __future__ import annotations

import html
import json

from ._version import __version__
from .models import TraceDetail
from .pricing import estimate_trace_cost


def render_trace_html_report(detail: TraceDetail) -> str:
    tr = detail.trace
    cost = estimate_trace_cost(detail)
    status_color = "#34d399" if tr.status == "ok" else "#f87171"
    final_json = html.escape(json.dumps(tr.final_output, indent=2, ensure_ascii=False, default=str))

    rows_html: list[str] = []
    for sp in detail.spans:
        badge_bg = {
            "agent": "#312e81",
            "llm": "#064e3b",
            "tool": "#0c4a6e",
            "mcp": "#78350f",
            "retrieval": "#4c1d95",
            "state": "#881337",
        }.get(sp.span_type, "#1e293b")
        tags = []
        if sp.replayed_from_span_id:
            tags.append('<span class="pill cyan">replayed</span>')
        for ch in sp.chaos_applied:
            tags.append(f'<span class="pill orange">chaos: {html.escape(ch)}</span>')
        if sp.error:
            tags.append('<span class="pill red">error</span>')

        in_esc = html.escape(json.dumps(sp.input_data, indent=2, ensure_ascii=False, default=str)[:2000])
        out_esc = html.escape(sp.error or json.dumps(sp.output_data, indent=2, ensure_ascii=False, default=str)[:2500])
        rows_html.append(
            f"""
            <div class="span-card">
              <div class="span-head">
                <div class="span-title">
                  <span class="seq">#{sp.seq}</span>
                  <span class="type" style="background:{badge_bg}">{html.escape(sp.span_type.upper())}</span>
                  <strong>{html.escape(sp.name)}</strong>
                  {''.join(tags)}
                </div>
                <div class="span-meta">{sp.latency_ms:.1f} ms · {sp.tokens_in + sp.tokens_out} tok</div>
              </div>
              <div class="grid">
                <div>
                  <div class="lbl">Input (scrubbed)</div>
                  <pre>{in_esc}</pre>
                </div>
                <div>
                  <div class="lbl">{'Error' if sp.error else 'Output'}</div>
                  <pre class="{'err' if sp.error else ''}">{out_esc}</pre>
                </div>
              </div>
            </div>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AgentReplay Report — {html.escape(tr.version_tag)} ({html.escape(tr.id)})</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 28px; background: #090b10; color: #e6edf3; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  .header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; border-bottom: 1px solid #1f2636; padding-bottom: 16px; margin-bottom: 20px; }}
  h1 {{ margin: 0; font-size: 20px; color: #fff; }}
  .sub {{ margin-top: 4px; color: #94a3b8; font-size: 13px; font-family: ui-monospace, monospace; }}
  .status {{ padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; text-transform: uppercase; color: {status_color}; border: 1px solid {status_color}55; background: {status_color}18; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: #0d1119; border: 1px solid #1f2636; border-radius: 10px; padding: 12px; }}
  .kpi-lbl {{ font-size: 10px; text-transform: uppercase; color: #94a3b8; letter-spacing: .05em; }}
  .kpi-val {{ margin-top: 4px; font-family: ui-monospace, monospace; font-size: 18px; font-weight: 700; color: #fff; }}
  .card {{ background: #0d1119; border: 1px solid #1f2636; border-radius: 12px; padding: 16px; margin-bottom: 16px; }}
  .span-card {{ background: #0d1119; border: 1px solid #1f2636; border-radius: 12px; padding: 14px; margin-bottom: 12px; }}
  .span-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }}
  .span-title {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-family: ui-monospace, monospace; font-size: 13px; }}
  .seq {{ color: #64748b; }}
  .type {{ font-size: 10px; padding: 2px 6px; border-radius: 5px; color: #e2e8f0; }}
  .pill {{ font-size: 10px; padding: 2px 6px; border-radius: 5px; }}
  .pill.cyan {{ background: #083344; color: #67e8f9; }}
  .pill.orange {{ background: #431407; color: #fdba74; }}
  .pill.red {{ background: #450a0a; color: #fca5a5; }}
  .span-meta {{ font-family: ui-monospace, monospace; font-size: 11px; color: #94a3b8; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 10px; }}
  .lbl {{ font-size: 10px; text-transform: uppercase; color: #64748b; margin-bottom: 4px; }}
  pre {{ margin: 0; background: #07090e; border: 1px solid #1a2030; border-radius: 8px; padding: 10px; font-size: 11px; color: #cbd5e1; white-space: pre-wrap; word-break: break-word; max-height: 220px; overflow: auto; }}
  pre.err {{ color: #fca5a5; border-color: #7f1d1d; }}
  .foot {{ margin-top: 24px; color: #475569; font-size: 11px; text-align: center; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div>
      <h1>AgentReplay Trace Report — {html.escape(tr.version_tag)}</h1>
      <div class="sub">{html.escape(tr.id)} · {html.escape(tr.agent_name)} · {html.escape(tr.created_at)}</div>
    </div>
    <span class="status">{html.escape(tr.status)}</span>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="kpi-lbl">Spans</div><div class="kpi-val">{tr.span_count}</div></div>
    <div class="kpi"><div class="kpi-lbl">Latency</div><div class="kpi-val">{tr.total_latency_ms:.1f} ms</div></div>
    <div class="kpi"><div class="kpi-lbl">Tokens</div><div class="kpi-val">{tr.total_tokens_in + tr.total_tokens_out}</div></div>
    <div class="kpi"><div class="kpi-lbl">Est. Paid Value</div><div class="kpi-val">${cost['estimated_usd']:.5f}</div></div>
    <div class="kpi"><div class="kpi-lbl">Replayed Free</div><div class="kpi-val">{cost['replayed_spans']} spans</div></div>
  </div>
  <div class="card">
    <div class="lbl">Query / Input</div>
    <div style="font-size:14px; color:#f8fafc; margin-bottom:12px;">{html.escape(tr.input_summary or '—')}</div>
    <div class="lbl">Final Output</div>
    <pre>{final_json}</pre>
  </div>
  <h2 style="font-size:14px; color:#cbd5e1; margin: 18px 0 10px;">Execution Timeline ({len(detail.spans)} steps)</h2>
  {''.join(rows_html)}
  <div class="foot">Generated by AgentReplay v{html.escape(__version__)} · Secrets scrubbed before export · Cost figures are paid-tier estimates (actual cost depends on your provider plan)</div>
</div>
</body>
</html>
"""
