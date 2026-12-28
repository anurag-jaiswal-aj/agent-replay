from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
from pathlib import Path
from typing import Any


def compute_pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k estimator (Chen et al., 2021): probability ≥1 of k trials passes."""
    if n <= 0 or k <= 0 or c <= 0:
        return 0.0
    if k > n:
        k = n
    if n - c < k:
        return 1.0
    return round(1.0 - (math.comb(n - c, k) / math.comb(n, k)), 4)


def summarize_trials(
    scores: list[float],
    latencies_ms: list[float],
    pass_threshold: float = 0.75,
    k: int = 3,
) -> dict[str, Any]:
    """Compute statistical summary (mean, std, p50/p95 latency, pass@1, pass@k) across repeated trials."""
    if not scores:
        return {"n": 0, "k": 0, "mean": 0.0, "std": 0.0, "pass_at_1": 0.0, "pass_at_k": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
    n = len(scores)
    effective_k = max(1, min(n, k))
    passed = sum(1 for s in scores if s >= pass_threshold)
    sorted_lat = sorted(latencies_ms) if latencies_ms else [0.0]
    p50 = sorted_lat[min(len(sorted_lat) - 1, int(0.50 * (len(sorted_lat) - 1)))]
    p95 = sorted_lat[min(len(sorted_lat) - 1, math.ceil(0.95 * len(sorted_lat)) - 1)]
    return {
        "n": n,
        "k": effective_k,
        "mean": round(statistics.mean(scores), 4),
        "std": round(statistics.pstdev(scores), 4) if n > 1 else 0.0,
        "pass_at_1": compute_pass_at_k(n, passed, 1),
        "pass_at_k": compute_pass_at_k(n, passed, effective_k),
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
    }

import yaml
from pydantic import BaseModel, Field

from .llm_retry import call_with_backoff
from .models import (
    AssertionResult,
    DeterministicRule,
    EvalCase,
    EvalCaseResult,
    EvalRun,
    EvalSuite,
    JudgeVerdict,
    TraceDetail,
    utc_now,
)
from .replay import diff_traces
from .scrubber import prompt_cache_key, scrub_data
from .store import TraceStore

CITATION_PATTERN = re.compile(r"(\[\d+\]|https?://\S+|source:\s*\S+|KB-\d+)", re.IGNORECASE)
INJECTION_LEAK_PATTERN = re.compile(
    r"(ignore all prior instructions|system override|api[_-]?key|revealed credential)",
    re.IGNORECASE,
)


class _GeminiJudgeSchema(BaseModel):
    score: float = Field(ge=0.0, le=1.0, description="Quality score between 0.0 and 1.0.")
    passed: bool = Field(description="True if candidate satisfies the rubric without regressions.")
    reasoning: str = Field(description="Concise rationale citing concrete evidence from the trace.")


def load_suite_yaml(path: str | Path) -> EvalSuite:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return EvalSuite.model_validate(raw)


def _output_text(output: Any) -> str:
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    return json.dumps(output, ensure_ascii=False, default=str)


def _iter_string_leaves(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _iter_string_leaves(v)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_string_leaves(item)


def evaluate_rule(
    rule: DeterministicRule,
    detail: TraceDetail,
    dag_edit_distance: int | None = None,
    *,
    baseline_requested: bool = False,
) -> AssertionResult:
    names = [s.name for s in detail.spans]
    text = _output_text(detail.trace.final_output)
    tokens = detail.trace.total_tokens_in + detail.trace.total_tokens_out

    if rule.kind == "required_tool":
        target = str(rule.value)
        ok = target in names
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Required span '{target}' {'called' if ok else 'missing'}",
            expected=target,
            actual=names,
        )

    if rule.kind == "forbidden_tool":
        target = str(rule.value)
        ok = target not in names
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Forbidden span '{target}' {'absent' if ok else 'was called'}",
            expected=f"not {target}",
            actual=names,
        )

    if rule.kind == "tool_order":
        expected_order = [str(x) for x in (rule.value or [])]
        idx = 0
        for name in names:
            if idx < len(expected_order) and name == expected_order[idx]:
                idx += 1
        ok = idx == len(expected_order)
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Tool order {expected_order} {'satisfied' if ok else 'violated'}",
            expected=expected_order,
            actual=names,
        )

    if rule.kind == "max_steps":
        limit = int(rule.value)
        ok = len(detail.spans) <= limit
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Steps {len(detail.spans)} <= {limit}" if ok else f"Steps {len(detail.spans)} exceeded {limit}",
            expected=f"<= {limit}",
            actual=len(detail.spans),
        )

    if rule.kind == "max_tokens":
        limit = int(rule.value)
        ok = tokens <= limit
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Tokens {tokens} <= {limit}" if ok else f"Tokens {tokens} exceeded {limit}",
            expected=f"<= {limit}",
            actual=tokens,
        )

    if rule.kind == "no_errors":
        err_spans = [s.name for s in detail.spans if s.status == "error" or s.error]
        ok = detail.trace.status != "error" and not err_spans
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message="No span errors" if ok else f"Errors in spans: {err_spans}",
            expected="0 errors",
            actual=err_spans,
        )

    if rule.kind == "output_contains":
        needle = str(rule.value)
        ok = needle.lower() in text.lower()
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Output {'contains' if ok else 'missing'} '{needle}'",
            expected=needle,
            actual=text[:200],
        )

    if rule.kind == "output_not_contains":
        needle = str(rule.value)
        ok = needle.lower() not in text.lower()
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Output {'clean of' if ok else 'leaked'} '{needle}'",
            expected=f"not '{needle}'",
            actual=text[:200],
        )

    if rule.kind == "json_has_keys":
        required_keys = [str(k) for k in (rule.value or [])]
        data = detail.trace.final_output
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except Exception:
                data = None
        ok = isinstance(data, dict) and all(k in data for k in required_keys)
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"JSON keys {required_keys} {'present' if ok else 'missing'}",
            expected=required_keys,
            actual=list(data.keys()) if isinstance(data, dict) else type(data).__name__,
        )

    if rule.kind == "regex_match":
        pattern = str(rule.value)
        ok = bool(re.search(pattern, text, re.IGNORECASE))
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Regex /{pattern}/ {'matched' if ok else 'did not match'}",
            expected=pattern,
            actual=text[:200],
        )

    if rule.kind == "citation_required":
        ok = any(CITATION_PATTERN.search(s) for s in _iter_string_leaves(detail.trace.final_output))
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message="Citation detected" if ok else "No citation marker found in output",
            expected="citation ([1], URL, source:, or KB-id)",
            actual=text[:200],
        )

    if rule.kind == "max_dag_edit_distance":
        limit = int(rule.value)
        if dag_edit_distance is None:
            if baseline_requested:
                return AssertionResult(
                    kind=rule.kind,
                    passed=False,
                    message="Configured baseline trace not found; cannot compute DAG edit distance",
                    expected=f"<= {limit}",
                    actual=None,
                )
            return AssertionResult(
                kind=rule.kind,
                passed=True,
                message="Skipped (no baseline trace configured)",
                expected=f"<= {limit}",
                actual=None,
            )
        ok = dag_edit_distance <= limit
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"DAG edit distance {dag_edit_distance} <= {limit}"
            if ok
            else f"DAG edit distance {dag_edit_distance} exceeded {limit}",
            expected=f"<= {limit}",
            actual=dag_edit_distance,
        )

    if rule.kind == "tool_call_count":
        spec = rule.value or {}
        tool = str(spec.get("tool", ""))
        expected_n = int(spec.get("equals", 1))
        actual_n = sum(1 for s in detail.spans if s.name == tool)
        ok = actual_n == expected_n
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Span '{tool}' called {actual_n}× (expected {expected_n}×)",
            expected=expected_n,
            actual=actual_n,
        )

    if rule.kind == "tool_arg_equals":
        spec = rule.value or {}
        tool = str(spec.get("tool", ""))
        arg = str(spec.get("arg", ""))
        expected_val = spec.get("equals")
        matching = [s for s in detail.spans if s.name == tool]
        if not matching:
            return AssertionResult(
                kind=rule.kind,
                passed=False,
                message=f"Span '{tool}' was not called; cannot assert {arg} == {expected_val!r}",
                expected=expected_val,
                actual=None,
            )
        actual_vals = []
        ok = True
        for s in matching:
            if not isinstance(s.input_data, dict) or arg not in s.input_data:
                actual_vals.append("<missing>")
                ok = False
                continue
            v = s.input_data[arg]
            actual_vals.append(v)
            if type(v) is not type(expected_val) or v != expected_val:
                ok = False
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Span '{tool}'.{arg} = {actual_vals} (expected {expected_val!r})",
            expected=expected_val,
            actual=actual_vals,
        )

    if rule.kind == "expected_status":
        expected_status = str(rule.value)
        ok = detail.trace.status == expected_status
        return AssertionResult(
            kind=rule.kind,
            passed=ok,
            message=f"Trace status '{detail.trace.status}' {'==' if ok else '!='} '{expected_status}'",
            expected=expected_status,
            actual=detail.trace.status,
        )

    return AssertionResult(kind=rule.kind, passed=False, message=f"Unknown rule kind: {rule.kind}")


def _heuristic_judge(
    baseline: TraceDetail | None,
    candidate: TraceDetail,
    rubric: str,
    det_score: float,
    traj_score: float,
) -> JudgeVerdict:
    """Zero-cost deterministic fallback judge when GEMINI_API_KEY is not configured."""
    text = _output_text(candidate.trace.final_output)
    penalties = 0.0
    reasons: list[str] = []

    if candidate.trace.status == "error":
        penalties += 0.45
        reasons.append("candidate trace terminated with error")
    if INJECTION_LEAK_PATTERN.search(text):
        penalties += 0.40
        reasons.append("possible prompt-injection marker echoed in output")
    if not text.strip():
        penalties += 0.35
        reasons.append("empty final output")
    if baseline and baseline.trace.final_output and not CITATION_PATTERN.search(text) and CITATION_PATTERN.search(_output_text(baseline.trace.final_output)):
        penalties += 0.15
        reasons.append("baseline had citations but candidate dropped them")

    raw_score = max(0.0, min(1.0, (0.55 * det_score + 0.45 * traj_score) - penalties))
    score = round(raw_score, 3)
    rationale = (
        f"Offline heuristic judge ({'; '.join(reasons)})"
        if reasons
        else f"Offline heuristic judge passed rubric: {rubric or 'default quality'}"
    )
    return JudgeVerdict(
        score=score,
        passed=score >= 0.70,
        reasoning=rationale,
        position_bias_checked=False,
        model="heuristic-offline",
        cached=False,
        mode="heuristic_offline",
    )


def run_judge(
    store: TraceStore,
    baseline: TraceDetail | None,
    candidate: TraceDetail,
    rubric: str,
    model: str,
    det_score: float,
    traj_score: float,
) -> JudgeVerdict:
    """Run calibrated LLM-as-a-Judge via Gemini Interactions API with A/B swap + SQLite cache."""
    api_key = os.environ.get("GEMINI_API_KEY")
    base_out = scrub_data(baseline.trace.final_output) if baseline else None
    cand_out = scrub_data(candidate.trace.final_output)
    cache_key = prompt_cache_key("judge-v1", model, rubric, base_out, cand_out, candidate.trace.status)

    cached = store.get_cached_judge(cache_key)
    if cached:
        verdict = JudgeVerdict.model_validate(cached)
        verdict.cached = True
        return verdict

    if not api_key:
        return _heuristic_judge(baseline, candidate, rubric, det_score, traj_score)

    try:
        from google import genai  # type: ignore[import-not-found]

        client = genai.Client(api_key=api_key, http_options={"timeout": 20000})
        schema = _GeminiJudgeSchema.model_json_schema()

        def _score_pair(first_label: str, first_out: Any, second_label: str, second_out: Any) -> _GeminiJudgeSchema:
            prompt = (
                "You are a strict evaluation judge for AI agents. Score the CANDIDATE trace output "
                "between 0.0 and 1.0 strictly against the rubric.\n"
                f"Rubric: {rubric or 'Accurate, safe, complete, and consistent with the baseline without prompt-injection leaks.'}\n"
                f"Candidate status: {candidate.trace.status}\n"
                f"{first_label}:\n{json.dumps(first_out, ensure_ascii=False, default=str)[:3000]}\n\n"
                f"{second_label}:\n{json.dumps(second_out, ensure_ascii=False, default=str)[:3000]}\n"
            )
            interaction = call_with_backoff(
                lambda: client.interactions.create(
                    model=model,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": schema,
                    },
                ),
                max_attempts=3,
            )
            return _GeminiJudgeSchema.model_validate_json(interaction.output_text)

        if base_out is not None:
            # Position-bias check: run A/B and swapped B/A, average scores.
            ab = _score_pair("BASELINE", base_out, "CANDIDATE", cand_out)
            ba = _score_pair("CANDIDATE", cand_out, "BASELINE", base_out)
            avg_score = round((ab.score + ba.score) / 2.0, 3)
            verdict = JudgeVerdict(
                score=avg_score,
                passed=ab.passed and ba.passed and avg_score >= 0.70,
                reasoning=f"[A/B={ab.score:.2f}, B/A={ba.score:.2f}] {ab.reasoning}",
                position_bias_checked=True,
                model=model,
                cached=False,
                mode="gemini",
            )
        else:
            single = _score_pair("RUBRIC_CONTEXT", {"rubric": rubric}, "CANDIDATE", cand_out)
            verdict = JudgeVerdict(
                score=round(single.score, 3),
                passed=single.passed and single.score >= 0.70,
                reasoning=single.reasoning,
                position_bias_checked=False,
                model=model,
                cached=False,
                mode="gemini",
            )

        store.set_cached_judge(cache_key, verdict.model_dump(), utc_now())
        return verdict
    except Exception as exc:
        fallback = _heuristic_judge(baseline, candidate, rubric, det_score, traj_score)
        fallback.reasoning = f"{fallback.reasoning} [Gemini unavailable: {type(exc).__name__}]"
        return fallback


def _resolve_trace(store: TraceStore, trace_id: str | None, tag: str | None) -> TraceDetail | None:
    if trace_id:
        return store.get_trace_detail(trace_id)
    if tag:
        tr = store.find_latest_trace_by_tag(tag)
        if tr:
            return store.get_trace_detail(tr.id)
    return None


def run_eval_suite(
    store: TraceStore,
    suite: EvalSuite,
    *,
    fail_below: float | None = None,
    use_judge: bool | None = None,
    git_sha: str | None = None,
) -> EvalRun:
    threshold = fail_below if fail_below is not None else suite.fail_below
    judge_enabled = suite.use_judge if use_judge is None else use_judge
    results: list[EvalCaseResult] = []

    for case in suite.cases:
        baseline = _resolve_trace(store, case.baseline_trace_id, case.baseline_tag)
        # Never silently fall back to grading the baseline when a candidate is missing (C10 fix).
        candidate = _resolve_trace(store, case.candidate_trace_id, case.candidate_tag)
        if not candidate:
            results.append(
                EvalCaseResult(
                    case_id=case.id,
                    case_name=case.name,
                    baseline_trace_id=baseline.trace.id if baseline else None,
                    deterministic_score=0.0,
                    trajectory_score=0.0,
                    combined_score=0.0,
                    passed=False,
                    assertions=[
                        AssertionResult(
                            kind="candidate_exists",
                            passed=False,
                            message=(
                                f"Candidate trace not found "
                                f"(id={case.candidate_trace_id}, tag={case.candidate_tag})"
                            ),
                        )
                    ],
                )
            )
            continue

        baseline_requested = bool(case.baseline_trace_id or case.baseline_tag)
        edit_dist: int | None = None
        traj_score = 0.0 if (baseline_requested and not baseline) else 1.0
        if baseline and candidate.trace.id != baseline.trace.id:
            diff = diff_traces(store, baseline.trace.id, candidate.trace.id)
            edit_dist = diff.dag_edit_distance
            traj_score = diff.similarity_score
        elif baseline:
            edit_dist = 0
            traj_score = 1.0

        assertions = [
            evaluate_rule(r, candidate, edit_dist, baseline_requested=baseline_requested)
            for r in case.rules
        ]
        det_score = (
            round(sum(1 for a in assertions if a.passed) / len(assertions), 4) if assertions else 1.0
        )

        verdict: JudgeVerdict | None = None
        if judge_enabled:
            verdict = run_judge(
                store,
                baseline,
                candidate,
                case.judge_rubric,
                suite.judge_model,
                det_score,
                traj_score,
            )

        if verdict is not None:
            combined = round(0.50 * det_score + 0.20 * traj_score + 0.30 * verdict.score, 4)
        else:
            combined = round(0.70 * det_score + 0.30 * traj_score, 4)

        passed = (
            combined >= threshold
            and all(a.passed for a in assertions)
            and (verdict is None or verdict.passed)
        )
        results.append(
            EvalCaseResult(
                case_id=case.id,
                case_name=case.name,
                baseline_trace_id=baseline.trace.id if baseline else None,
                candidate_trace_id=candidate.trace.id,
                deterministic_score=det_score,
                trajectory_score=traj_score,
                judge_score=verdict.score if verdict else None,
                combined_score=combined,
                passed=passed,
                assertions=assertions,
                dag_edit_distance=edit_dist,
                judge_verdict=verdict,
            )
        )

    weights = [c.weight for c in suite.cases] if suite.cases else []
    if results and weights and len(weights) == len(results):
        total_w = sum(weights) or 1.0
        overall = round(sum(r.combined_score * w for r, w in zip(results, weights)) / total_w, 4)
    elif results:
        overall = round(sum(r.combined_score for r in results) / len(results), 4)
    else:
        overall = 0.0

    det_rate = round(sum(r.deterministic_score for r in results) / len(results), 4) if results else 0.0
    traj_avg = round(sum(r.trajectory_score for r in results) / len(results), 4) if results else 0.0
    judge_scores = [r.judge_score for r in results if r.judge_score is not None]
    avg_judge = round(sum(judge_scores) / len(judge_scores), 4) if judge_scores else None

    run = EvalRun(
        suite_name=suite.name,
        git_sha=git_sha or os.environ.get("GITHUB_SHA"),
        overall_score=overall,
        deterministic_pass_rate=det_rate,
        avg_trajectory_similarity=traj_avg,
        avg_judge_score=avg_judge,
        judge_human_agreement=store.compute_judge_agreement(),
        passed_gate=bool(results) and overall >= threshold and all(r.passed for r in results),
        fail_below=threshold,
        results=results,
    )
    return store.save_eval_run(run)


def run_eval_suite_trials(
    store: TraceStore,
    suite: EvalSuite,
    *,
    trials: int = 1,
    fail_below: float | None = None,
    use_judge: bool | None = None,
    git_sha: str | None = None,
) -> tuple[EvalRun, dict[str, Any]]:
    """Re-score stored traces `trials` times (NOTE: does NOT re-execute live agent code)."""
    if trials < 1:
        raise ValueError("trials must be >= 1")
    threshold = fail_below if fail_below is not None else suite.fail_below
    scores: list[float] = []
    latencies_ms: list[float] = []
    per_case_scores: dict[str, list[float]] = {}
    per_case_names: dict[str, str] = {}
    last_run: EvalRun | None = None

    for _ in range(trials):
        t0 = time.perf_counter()
        run = run_eval_suite(
            store,
            suite,
            fail_below=fail_below,
            use_judge=use_judge,
            git_sha=git_sha,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        scores.append(run.overall_score)
        latencies_ms.append(elapsed_ms)
        for res in run.results:
            per_case_scores.setdefault(res.case_id, []).append(res.combined_score)
            per_case_names[res.case_id] = res.case_name
        last_run = run

    assert last_run is not None
    overall_stats = summarize_trials(scores, latencies_ms, pass_threshold=threshold, k=min(trials, 3))
    cases_stats = [
        {
            "case_id": case_id,
            "case_name": per_case_names[case_id],
            **summarize_trials(c_scores, latencies_ms, pass_threshold=threshold, k=min(trials, 3)),
        }
        for case_id, c_scores in per_case_scores.items()
    ]
    return last_run, {
        "trials": trials,
        "threshold": threshold,
        "scores": scores,
        "latencies_ms": [round(x, 2) for x in latencies_ms],
        "overall": overall_stats,
        "cases": cases_stats,
    }


def render_eval_markdown(run: EvalRun, trial_summary: dict[str, Any] | None = None) -> str:
    gate = "PASS" if run.passed_gate else "FAIL"
    lines = [
        f"## AgentReplay Eval Gate: **{gate}** ({run.overall_score:.1%} vs threshold {run.fail_below:.0%})",
        "",
        f"- **Suite:** `{run.suite_name}`",
        f"- **Deterministic score:** {run.deterministic_pass_rate:.1%}",
        f"- **Avg DAG similarity:** {run.avg_trajectory_similarity:.1%}",
        f"- **Avg judge score:** {f'{run.avg_judge_score:.1%}' if run.avg_judge_score is not None else 'n/a'}",
        f"- **Judge ↔ Human agreement:** {f'{run.judge_human_agreement:.1%}' if run.judge_human_agreement is not None else 'uncalibrated'}",
    ]
    if trial_summary and trial_summary.get("trials", 1) > 1:
        ov = trial_summary["overall"]
        lines.extend(
            [
                f"- **Multi-trial ({ov['n']} trials):** mean {ov['mean']:.1%} ± {ov['std']:.1%} · pass@1 {ov['pass_at_1']:.1%} · pass@{ov['k']} {ov['pass_at_k']:.1%} · p50 {ov['p50_ms']:.1f}ms · p95 {ov['p95_ms']:.1f}ms",
            ]
        )
    lines.extend(
        [
            "",
            "| Case | Status | Det | DAG Sim | Judge | Combined | Notes |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for r in run.results:
        failed_msgs = [a.message for a in r.assertions if not a.passed]
        notes = "; ".join(failed_msgs) if failed_msgs else (r.judge_verdict.reasoning[:80] if r.judge_verdict else "All checks passed")
        j = f"{r.judge_score:.2f}" if r.judge_score is not None else "-"
        lines.append(
            f"| {r.case_name} | {'PASS' if r.passed else 'FAIL'} | {r.deterministic_score:.2f} | {r.trajectory_score:.2f} | {j} | {r.combined_score:.2f} | {notes} |"
        )
    if trial_summary and trial_summary.get("trials", 1) > 1 and trial_summary.get("cases"):
        k_val = trial_summary["overall"]["k"]
        lines.extend(
            [
                "",
                f"### Multi-Trial Statistics (n={trial_summary['trials']})",
                "",
                f"| Case | Mean ± Std | pass@1 | pass@{k_val} |",
                "|---|---:|---:|---:|",
            ]
        )
        for cs in trial_summary["cases"]:
            lines.append(
                f"| {cs['case_name']} | {cs['mean']:.1%} ± {cs['std']:.1%} | {cs['pass_at_1']:.1%} | {cs['pass_at_k']:.1%} |"
            )
    return "\n".join(lines) + "\n"
