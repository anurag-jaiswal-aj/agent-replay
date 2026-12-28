from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .models import (
    Cassette,
    CassetteFixture,
    EvalRun,
    JudgeFeedback,
    Span,
    Trace,
    TraceDetail,
)
from .scrubber import scrub_data, scrub_text

DEFAULT_DB_PATH = ".agentreplay/traces.db"


class TraceStore:
    """Thread-safe SQLite (WAL) store for traces, spans, cassettes, eval runs, and judge cache."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        resolved = db_path or os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH)
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS traces (
                    id TEXT PRIMARY KEY,
                    agent_name TEXT NOT NULL,
                    version_tag TEXT NOT NULL,
                    parent_trace_id TEXT,
                    fork_from_span_id TEXT,
                    status TEXT NOT NULL,
                    input_summary TEXT NOT NULL,
                    final_output_json TEXT,
                    tags_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    total_latency_ms REAL NOT NULL,
                    total_tokens_in INTEGER NOT NULL,
                    total_tokens_out INTEGER NOT NULL,
                    span_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    ended_at TEXT
                );

                CREATE TABLE IF NOT EXISTS spans (
                    id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    parent_span_id TEXT,
                    seq INTEGER NOT NULL,
                    span_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    input_json TEXT,
                    output_json TEXT,
                    error TEXT,
                    status TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    tokens_in INTEGER NOT NULL,
                    tokens_out INTEGER NOT NULL,
                    model TEXT,
                    replayed_from_span_id TEXT,
                    chaos_applied_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    FOREIGN KEY (trace_id) REFERENCES traces(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_spans_trace_seq ON spans(trace_id, seq);
                CREATE INDEX IF NOT EXISTS idx_spans_hash ON spans(name, args_hash);
                CREATE INDEX IF NOT EXISTS idx_traces_created ON traces(created_at DESC);

                CREATE TABLE IF NOT EXISTS cassettes (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source_trace_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    fixtures_json TEXT NOT NULL,
                    chaos_rules_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    suite_name TEXT NOT NULL,
                    git_sha TEXT,
                    overall_score REAL NOT NULL,
                    deterministic_pass_rate REAL NOT NULL,
                    avg_trajectory_similarity REAL NOT NULL,
                    avg_judge_score REAL,
                    judge_human_agreement REAL,
                    passed_gate INTEGER NOT NULL,
                    fail_below REAL NOT NULL,
                    results_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS judge_cache (
                    cache_key TEXT PRIMARY KEY,
                    verdict_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS judge_feedback (
                    id TEXT PRIMARY KEY,
                    eval_run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    judge_passed INTEGER NOT NULL,
                    human_passed INTEGER NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _dumps(self, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, default=str)

    def _loads(self, raw: str | None) -> Any:
        if raw is None:
            return None
        return json.loads(raw)

    # ---- Traces ----

    def save_trace(self, trace: Trace) -> Trace:
        # Single DB-write scrubbing boundary (C11 fix).
        clean_summary = scrub_text(trace.input_summary) if trace.input_summary else ""
        clean_final = scrub_data(trace.final_output) if trace.final_output is not None else None
        clean_meta = scrub_data(trace.metadata) if trace.metadata else {}
        trace.input_summary = clean_summary
        trace.final_output = clean_final
        trace.metadata = clean_meta
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO traces (
                    id, agent_name, version_tag, parent_trace_id, fork_from_span_id,
                    status, input_summary, final_output_json, tags_json, metadata_json,
                    total_latency_ms, total_tokens_in, total_tokens_out, span_count,
                    created_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,
                    input_summary=excluded.input_summary,
                    final_output_json=excluded.final_output_json,
                    tags_json=excluded.tags_json,
                    metadata_json=excluded.metadata_json,
                    total_latency_ms=excluded.total_latency_ms,
                    total_tokens_in=excluded.total_tokens_in,
                    total_tokens_out=excluded.total_tokens_out,
                    span_count=excluded.span_count,
                    ended_at=excluded.ended_at
                """,
                (
                    trace.id,
                    trace.agent_name,
                    trace.version_tag,
                    trace.parent_trace_id,
                    trace.fork_from_span_id,
                    trace.status,
                    clean_summary,
                    self._dumps(clean_final) if clean_final is not None else None,
                    self._dumps(trace.tags),
                    self._dumps(clean_meta),
                    trace.total_latency_ms,
                    trace.total_tokens_in,
                    trace.total_tokens_out,
                    trace.span_count,
                    trace.created_at,
                    trace.ended_at,
                ),
            )
        return trace

    def _row_to_trace(self, row: sqlite3.Row) -> Trace:
        return Trace(
            id=row["id"],
            agent_name=row["agent_name"],
            version_tag=row["version_tag"],
            parent_trace_id=row["parent_trace_id"],
            fork_from_span_id=row["fork_from_span_id"],
            status=row["status"],
            input_summary=row["input_summary"],
            final_output=self._loads(row["final_output_json"]),
            tags=self._loads(row["tags_json"]) or [],
            metadata=self._loads(row["metadata_json"]) or {},
            total_latency_ms=row["total_latency_ms"],
            total_tokens_in=row["total_tokens_in"],
            total_tokens_out=row["total_tokens_out"],
            span_count=row["span_count"],
            created_at=row["created_at"],
            ended_at=row["ended_at"],
        )

    def get_trace(self, trace_id: str) -> Trace | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM traces WHERE id = ?", (trace_id,)).fetchone()
        return self._row_to_trace(row) if row else None

    def get_trace_detail(self, trace_id: str) -> TraceDetail | None:
        tr = self.get_trace(trace_id)
        if not tr:
            return None
        return TraceDetail(trace=tr, spans=self.get_spans(trace_id))

    def list_traces(
        self,
        agent_name: str | None = None,
        status: str | None = None,
        tag: str | None = None,
        limit: int = 100,
    ) -> list[Trace]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_name:
            clauses.append("agent_name = ?")
            params.append(agent_name)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM traces {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        traces = [self._row_to_trace(r) for r in rows]
        if tag:
            traces = [t for t in traces if tag in t.tags]
        return traces

    def find_latest_trace_by_tag(self, tag: str) -> Trace | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT t.* FROM traces t
                WHERE EXISTS (SELECT 1 FROM json_each(t.tags_json) j WHERE j.value = ?)
                ORDER BY t.created_at DESC
                LIMIT 1
                """,
                (tag,),
            ).fetchone()
        return self._row_to_trace(row) if row else None

    def delete_trace(self, trace_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM traces WHERE id = ?", (trace_id,))
            return cur.rowcount > 0

    # ---- Spans ----

    def save_span(self, span: Span) -> Span:
        # Single DB-write scrubbing boundary covering name, input, output, error, and metadata.
        clean_name = scrub_text(span.name) if span.name else ""
        clean_in = scrub_data(span.input_data) if span.input_data is not None else None
        clean_out = scrub_data(span.output_data) if span.output_data is not None else None
        clean_err = scrub_text(span.error) if span.error is not None else None
        clean_meta = scrub_data(span.metadata) if span.metadata else {}
        span.name = clean_name
        span.input_data = clean_in
        span.output_data = clean_out
        span.error = clean_err
        span.metadata = clean_meta
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO spans (
                    id, trace_id, parent_span_id, seq, span_type, name, args_hash,
                    input_json, output_json, error, status, latency_ms,
                    tokens_in, tokens_out, model, replayed_from_span_id,
                    chaos_applied_json, metadata_json, started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    output_json=excluded.output_json,
                    error=excluded.error,
                    status=excluded.status,
                    latency_ms=excluded.latency_ms,
                    tokens_in=excluded.tokens_in,
                    tokens_out=excluded.tokens_out,
                    model=excluded.model,
                    replayed_from_span_id=excluded.replayed_from_span_id,
                    chaos_applied_json=excluded.chaos_applied_json,
                    metadata_json=excluded.metadata_json,
                    ended_at=excluded.ended_at
                """,
                (
                    span.id,
                    span.trace_id,
                    span.parent_span_id,
                    span.seq,
                    span.span_type,
                    clean_name,
                    span.args_hash,
                    self._dumps(clean_in) if clean_in is not None else None,
                    self._dumps(clean_out) if clean_out is not None else None,
                    clean_err,
                    span.status,
                    span.latency_ms,
                    span.tokens_in,
                    span.tokens_out,
                    span.model,
                    span.replayed_from_span_id,
                    self._dumps(span.chaos_applied),
                    self._dumps(clean_meta),
                    span.started_at,
                    span.ended_at,
                ),
            )
        return span

    def _prepare_trace_and_spans(self, trace: Trace, spans: list[Span]) -> None:
        trace.input_summary = scrub_text(trace.input_summary) if trace.input_summary else ""
        trace.final_output = scrub_data(trace.final_output) if trace.final_output is not None else None
        trace.metadata = scrub_data(trace.metadata) if trace.metadata else {}
        trace.span_count = len(spans)
        trace.total_tokens_in = sum(s.tokens_in for s in spans)
        trace.total_tokens_out = sum(s.tokens_out for s in spans)
        roots = [s for s in spans if s.parent_span_id is None]
        trace.total_latency_ms = round(sum(s.latency_ms for s in roots) if roots else sum(s.latency_ms for s in spans), 2)
        for sp in spans:
            sp.name = scrub_text(sp.name) if sp.name else ""
            sp.input_data = scrub_data(sp.input_data) if sp.input_data is not None else None
            sp.output_data = scrub_data(sp.output_data) if sp.output_data is not None else None
            sp.error = scrub_text(sp.error) if sp.error is not None else None
            sp.metadata = scrub_data(sp.metadata) if sp.metadata else {}

    def _insert_trace_and_spans_tx(self, trace: Trace, spans: list[Span]) -> None:
        self._conn.execute(
            """
            INSERT INTO traces (
                id, agent_name, version_tag, parent_trace_id, fork_from_span_id,
                status, input_summary, final_output_json, tags_json, metadata_json,
                total_latency_ms, total_tokens_in, total_tokens_out, span_count,
                created_at, ended_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trace.id,
                trace.agent_name,
                trace.version_tag,
                trace.parent_trace_id,
                trace.fork_from_span_id,
                trace.status,
                trace.input_summary,
                self._dumps(trace.final_output) if trace.final_output is not None else None,
                self._dumps(trace.tags),
                self._dumps(trace.metadata),
                trace.total_latency_ms,
                trace.total_tokens_in,
                trace.total_tokens_out,
                trace.span_count,
                trace.created_at,
                trace.ended_at,
            ),
        )
        for sp in spans:
            self._conn.execute(
                """
                INSERT INTO spans (
                    id, trace_id, parent_span_id, seq, span_type, name, args_hash,
                    input_json, output_json, error, status, latency_ms,
                    tokens_in, tokens_out, model, replayed_from_span_id,
                    chaos_applied_json, metadata_json, started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sp.id,
                    sp.trace_id,
                    sp.parent_span_id,
                    sp.seq,
                    sp.span_type,
                    sp.name,
                    sp.args_hash,
                    self._dumps(sp.input_data) if sp.input_data is not None else None,
                    self._dumps(sp.output_data) if sp.output_data is not None else None,
                    sp.error,
                    sp.status,
                    sp.latency_ms,
                    sp.tokens_in,
                    sp.tokens_out,
                    sp.model,
                    sp.replayed_from_span_id,
                    self._dumps(sp.chaos_applied),
                    self._dumps(sp.metadata),
                    sp.started_at,
                    sp.ended_at,
                ),
            )

    def save_trace_atomic(self, trace: Trace, spans: list[Span]) -> TraceDetail:
        """Persist a trace and all its spans inside a single SQLite transaction."""
        self._prepare_trace_and_spans(trace, spans)
        with self._lock, self._conn:
            self._insert_trace_and_spans_tx(trace, spans)
        return TraceDetail(trace=trace, spans=spans)

    def save_traces_atomic(self, batch: list[tuple[Trace, list[Span]]]) -> list[TraceDetail]:
        """Persist multiple traces and all their spans inside ONE SQLite transaction (zero partial traces)."""
        for tr, spans in batch:
            self._prepare_trace_and_spans(tr, spans)
        with self._lock, self._conn:
            for tr, spans in batch:
                self._insert_trace_and_spans_tx(tr, spans)
        return [TraceDetail(trace=tr, spans=spans) for tr, spans in batch]

    def _row_to_span(self, row: sqlite3.Row) -> Span:
        return Span(
            id=row["id"],
            trace_id=row["trace_id"],
            parent_span_id=row["parent_span_id"],
            seq=row["seq"],
            span_type=row["span_type"],
            name=row["name"],
            args_hash=row["args_hash"],
            input_data=self._loads(row["input_json"]),
            output_data=self._loads(row["output_json"]),
            error=row["error"],
            status=row["status"],
            latency_ms=row["latency_ms"],
            tokens_in=row["tokens_in"],
            tokens_out=row["tokens_out"],
            model=row["model"],
            replayed_from_span_id=row["replayed_from_span_id"],
            chaos_applied=self._loads(row["chaos_applied_json"]) or [],
            metadata=self._loads(row["metadata_json"]) or {},
            started_at=row["started_at"],
            ended_at=row["ended_at"],
        )

    def get_spans(self, trace_id: str) -> list[Span]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM spans WHERE trace_id = ? ORDER BY seq ASC, started_at ASC",
                (trace_id,),
            ).fetchall()
        return [self._row_to_span(r) for r in rows]

    def finalize_trace_rollups(self, trace_id: str, status: str, final_output: Any, ended_at: str) -> Trace | None:
        spans = self.get_spans(trace_id)
        tr = self.get_trace(trace_id)
        if not tr:
            return None
        tr.status = status  # type: ignore[assignment]
        tr.final_output = final_output
        tr.ended_at = ended_at
        tr.span_count = len(spans)
        tr.total_tokens_in = sum(s.tokens_in for s in spans)
        tr.total_tokens_out = sum(s.tokens_out for s in spans)
        # Sum leaf/root wall time conservatively from max root or sum of spans
        roots = [s for s in spans if s.parent_span_id is None]
        tr.total_latency_ms = round(sum(s.latency_ms for s in roots) if roots else sum(s.latency_ms for s in spans), 2)
        return self.save_trace(tr)

    # ---- Cassettes ----

    def export_cassette(self, trace_id: str, name: str | None = None) -> Cassette:
        detail = self.get_trace_detail(trace_id)
        if not detail:
            raise KeyError(f"Trace not found: {trace_id}")
        fixtures = [
            CassetteFixture(
                span_id=s.id,
                parent_span_id=s.parent_span_id,
                seq=s.seq,
                name=s.name,
                span_type=s.span_type,
                args_hash=s.args_hash,
                input_data=scrub_data(s.input_data) if s.input_data is not None else None,
                output_data=scrub_data(s.output_data) if s.output_data is not None else None,
                error=scrub_text(s.error) if s.error is not None else None,
                tokens_in=s.tokens_in,
                tokens_out=s.tokens_out,
                model=s.model,
                chaos_applied=list(s.chaos_applied),
                metadata=scrub_data(s.metadata) if s.metadata else {},
            )
            for s in detail.spans
        ]
        cassette = Cassette(
            name=name or f"{detail.trace.agent_name}-{detail.trace.id}",
            source_trace_id=detail.trace.id,
            agent_name=detail.trace.agent_name,
            fixtures=fixtures,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO cassettes (id, name, source_trace_id, agent_name, fixtures_json, chaos_rules_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cassette.id,
                    cassette.name,
                    cassette.source_trace_id,
                    cassette.agent_name,
                    self._dumps(scrub_data([f.model_dump() for f in cassette.fixtures])),
                    self._dumps(scrub_data([r.model_dump() for r in cassette.chaos_rules])),
                    cassette.created_at,
                ),
            )
        return cassette

    @staticmethod
    def load_cassette_spans(source: Cassette | dict[str, Any] | str | Path) -> tuple[Cassette, list[Span]]:
        """Load a JSON cassette file, dict, or `Cassette` model into replayable `Span` fixtures (S5 fix)."""
        if isinstance(source, Cassette):
            cassette = source
        elif isinstance(source, dict):
            cassette = Cassette.model_validate(source)
        else:
            raw = json.loads(Path(source).read_text(encoding="utf-8"))
            cassette = Cassette.model_validate(raw)

        spans = [
            Span(
                id=f.span_id,
                trace_id=cassette.source_trace_id,
                parent_span_id=f.parent_span_id,
                seq=f.seq,
                span_type=f.span_type,
                name=f.name,
                args_hash=f.args_hash,
                input_data=f.input_data,
                output_data=f.output_data,
                error=f.error,
                status="error" if f.error else "ok",
                tokens_in=f.tokens_in,
                tokens_out=f.tokens_out,
                model=f.model,
                chaos_applied=list(f.chaos_applied),
                metadata=dict(f.metadata or {}),
            )
            for f in sorted(cassette.fixtures, key=lambda x: x.seq)
        ]
        return cassette, spans

    def import_cassette(
        self,
        source: Cassette | dict[str, Any] | str | Path,
        *,
        version_tag: str = "cassette",
        tags: list[str] | None = None,
    ) -> TraceDetail:
        """Import a JSON cassette file into SQLite as a replayable trace + cassette record (S5 fix)."""
        cassette, spans = self.load_cassette_spans(source)
        has_err = any(s.status == "error" for s in spans)
        tr = Trace(
            agent_name=cassette.agent_name,
            version_tag=version_tag,
            input_summary=f"Imported cassette {cassette.name}",
            tags=list(dict.fromkeys([*(tags or []), "cassette"])),
            metadata={"imported_cassette_id": cassette.id, "source_trace_id": cassette.source_trace_id},
            status="error" if has_err else "ok",
            final_output=spans[-1].output_data if spans else None,
        )
        remapped_ids: dict[str, str] = {}
        new_spans: list[Span] = []
        import hashlib

        for sp in spans:
            new_id = f"sp_{hashlib.sha256(f'{tr.id}:{sp.id}'.encode('utf-8')).hexdigest()[:12]}"
            remapped_ids[sp.id] = new_id
        for sp in spans:
            new_spans.append(
                sp.model_copy(
                    update={
                        "id": remapped_ids[sp.id],
                        "trace_id": tr.id,
                        "parent_span_id": remapped_ids.get(sp.parent_span_id) if sp.parent_span_id else None,
                    }
                )
            )
        detail = self.save_trace_atomic(tr, new_spans)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO cassettes (id, name, source_trace_id, agent_name, fixtures_json, chaos_rules_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cassette.id,
                    cassette.name,
                    tr.id,
                    cassette.agent_name,
                    self._dumps(scrub_data([f.model_dump() for f in cassette.fixtures])),
                    self._dumps(scrub_data([r.model_dump() for r in cassette.chaos_rules])),
                    cassette.created_at,
                ),
            )
        return detail

    def list_cassettes(self) -> list[Cassette]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM cassettes ORDER BY created_at DESC").fetchall()
        return [
            Cassette(
                id=r["id"],
                name=r["name"],
                source_trace_id=r["source_trace_id"],
                agent_name=r["agent_name"],
                fixtures=self._loads(r["fixtures_json"]) or [],
                chaos_rules=self._loads(r["chaos_rules_json"]) or [],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def delete_cassette(self, cassette_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM cassettes WHERE id = ?", (cassette_id,))
            return cur.rowcount > 0

    def get_cassette(self, cassette_id: str) -> Cassette | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM cassettes WHERE id = ?", (cassette_id,)).fetchone()
        if not r:
            return None
        return Cassette(
            id=r["id"],
            name=r["name"],
            source_trace_id=r["source_trace_id"],
            agent_name=r["agent_name"],
            fixtures=self._loads(r["fixtures_json"]) or [],
            chaos_rules=self._loads(r["chaos_rules_json"]) or [],
            created_at=r["created_at"],
        )

    # ---- Evals & Judge Calibration ----

    def save_eval_run(self, run: EvalRun) -> EvalRun:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO eval_runs (
                    id, suite_name, git_sha, overall_score, deterministic_pass_rate,
                    avg_trajectory_similarity, avg_judge_score, judge_human_agreement,
                    passed_gate, fail_below, results_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.id,
                    run.suite_name,
                    run.git_sha,
                    run.overall_score,
                    run.deterministic_pass_rate,
                    run.avg_trajectory_similarity,
                    run.avg_judge_score,
                    run.judge_human_agreement,
                    1 if run.passed_gate else 0,
                    run.fail_below,
                    self._dumps(scrub_data([r.model_dump() for r in run.results])),
                    run.created_at,
                ),
            )
        return run

    def list_eval_runs(self, limit: int = 50) -> list[EvalRun]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        agreement = self.compute_judge_agreement()
        runs: list[EvalRun] = []
        for r in rows:
            runs.append(
                EvalRun(
                    id=r["id"],
                    suite_name=r["suite_name"],
                    git_sha=r["git_sha"],
                    overall_score=r["overall_score"],
                    deterministic_pass_rate=r["deterministic_pass_rate"],
                    avg_trajectory_similarity=r["avg_trajectory_similarity"],
                    avg_judge_score=r["avg_judge_score"],
                    judge_human_agreement=agreement if r["judge_human_agreement"] is None else r["judge_human_agreement"],
                    passed_gate=bool(r["passed_gate"]),
                    fail_below=r["fail_below"],
                    results=self._loads(r["results_json"]) or [],
                    created_at=r["created_at"],
                )
            )
        return runs

    def get_cached_judge(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT verdict_json FROM judge_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        return self._loads(row["verdict_json"]) if row else None

    def set_cached_judge(self, cache_key: str, verdict: dict[str, Any], created_at: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO judge_cache (cache_key, verdict_json, created_at) VALUES (?, ?, ?)",
                (cache_key, self._dumps(scrub_data(verdict)), created_at),
            )

    def save_judge_feedback(self, fb: JudgeFeedback) -> JudgeFeedback:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO judge_feedback (id, eval_run_id, case_id, judge_passed, human_passed, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fb.id,
                    fb.eval_run_id,
                    fb.case_id,
                    1 if fb.judge_passed else 0,
                    1 if fb.human_passed else 0,
                    scrub_text(fb.note),
                    fb.created_at,
                ),
            )
        return fb

    def list_judge_feedback(self, limit: int = 200) -> list[JudgeFeedback]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM judge_feedback ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            JudgeFeedback(
                id=r["id"],
                eval_run_id=r["eval_run_id"],
                case_id=r["case_id"],
                judge_passed=bool(r["judge_passed"]),
                human_passed=bool(r["human_passed"]),
                note=r["note"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def compute_judge_agreement(self) -> float | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN judge_passed = human_passed THEN 1 ELSE 0 END) AS agree FROM judge_feedback"
            ).fetchone()
        if not row or not row["total"]:
            return None
        return round(row["agree"] / row["total"], 4)

    # ---- DuckDB Analytics Summary ----

    def total_token_counts(self) -> tuple[int, int]:
        """Exact SQL aggregate over all stored traces without truncation."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(total_tokens_in), 0), COALESCE(SUM(total_tokens_out), 0) FROM traces"
            ).fetchone()
        return int(row[0]), int(row[1])

    def analytics_summary(self) -> dict[str, Any]:
        """Compute trace metrics via DuckDB (if installed with sqlite extension) or SQLite."""
        try:
            import duckdb  # type: ignore[import-not-found]

            conn = duckdb.connect(":memory:")
            try:
                conn.execute("LOAD sqlite;")
                safe_db_path = str(self.db_path).replace("'", "''")
                conn.execute(f"ATTACH '{safe_db_path}' AS ar (TYPE sqlite, READ_ONLY);")
                summary = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total_traces,
                        SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END) AS ok_traces,
                        SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_traces,
                        SUM(CASE WHEN parent_trace_id IS NOT NULL THEN 1 ELSE 0 END) AS forked_traces,
                        COALESCE(ROUND(AVG(total_latency_ms), 2), 0) AS avg_latency_ms,
                        COALESCE(SUM(total_tokens_in + total_tokens_out), 0) AS total_tokens
                    FROM ar.traces
                    """
                ).fetchone()
                top_tools = conn.execute(
                    """
                    SELECT name, span_type, COUNT(*) AS calls,
                           SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
                           ROUND(AVG(latency_ms), 2) AS avg_ms
                    FROM ar.spans
                    GROUP BY name, span_type
                    ORDER BY calls DESC
                    LIMIT 10
                    """
                ).fetchall()
                return {
                    "total_traces": int(summary[0]),
                    "ok_traces": int(summary[1] or 0),
                    "error_traces": int(summary[2] or 0),
                    "forked_traces": int(summary[3] or 0),
                    "avg_latency_ms": float(summary[4]),
                    "total_tokens": int(summary[5]),
                    "engine": "duckdb",
                    "top_spans": [
                        {
                            "name": r[0],
                            "span_type": r[1],
                            "calls": int(r[2]),
                            "errors": int(r[3] or 0),
                            "avg_ms": float(r[4] or 0),
                        }
                        for r in top_tools
                    ],
                }
            finally:
                conn.close()
        except Exception:
            with self._lock:
                row = self._conn.execute(
                    """
                    SELECT
                        COUNT(*),
                        SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN parent_trace_id IS NOT NULL THEN 1 ELSE 0 END),
                        COALESCE(ROUND(AVG(total_latency_ms), 2), 0),
                        COALESCE(SUM(total_tokens_in + total_tokens_out), 0)
                    FROM traces
                    """
                ).fetchone()
                tools = self._conn.execute(
                    """
                    SELECT name, span_type, COUNT(*) AS calls,
                           SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END),
                           ROUND(AVG(latency_ms), 2)
                    FROM spans
                    GROUP BY name, span_type
                    ORDER BY calls DESC
                    LIMIT 10
                    """
                ).fetchall()
            return {
                "total_traces": int(row[0]),
                "ok_traces": int(row[1] or 0),
                "error_traces": int(row[2] or 0),
                "forked_traces": int(row[3] or 0),
                "avg_latency_ms": float(row[4]),
                "total_tokens": int(row[5]),
                "engine": "sqlite",
                "top_spans": [
                    {
                        "name": r[0],
                        "span_type": r[1],
                        "calls": int(r[2]),
                        "errors": int(r[3] or 0),
                        "avg_ms": float(r[4] or 0),
                    }
                    for r in tools
                ],
            }
