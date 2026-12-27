from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ..evals import load_suite_yaml, render_eval_markdown, run_eval_suite
from ..models import EvalCase, EvalSuite, JudgeFeedback
from .deps import get_store, resolve_suite_path

router = APIRouter()


class EvalRunRequest(BaseModel):
    suite: EvalSuite | None = None
    suite_path: str | None = None
    fail_below: float | None = None
    use_judge: bool | None = None


class EvalCaseUpsertRequest(BaseModel):
    case: EvalCase
    suite_path: str | None = None


class JudgeFeedbackRequest(BaseModel):
    eval_run_id: str
    case_id: str
    judge_passed: bool
    human_passed: bool
    note: str = ""


def _save_suite_yaml(path: Path, suite: EvalSuite) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(suite.model_dump(exclude_none=True), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


@router.get("/api/evals")
def list_eval_runs(limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    return [r.model_dump() for r in get_store().list_eval_runs(limit=limit)]


@router.get("/api/evals/default-suite")
def get_default_suite(suite_path: str | None = None) -> dict[str, Any]:
    path = resolve_suite_path(suite_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{path.name} not found")
    return load_suite_yaml(path).model_dump()


@router.post("/api/evals/cases")
def upsert_eval_case(body: EvalCaseUpsertRequest) -> dict[str, Any]:
    path = resolve_suite_path(body.suite_path)
    suite = load_suite_yaml(path) if path.exists() else EvalSuite(name="custom-suite", agent_name="support_triage_agent")
    existing_idx = next((i for i, c in enumerate(suite.cases) if c.id == body.case.id), None)
    if existing_idx is not None:
        suite.cases[existing_idx] = body.case
    else:
        suite.cases.append(body.case)
    _save_suite_yaml(path, suite)
    return suite.model_dump()


@router.delete("/api/evals/cases/{case_id}")
def delete_eval_case(case_id: str, suite_path: str | None = None) -> dict[str, Any]:
    path = resolve_suite_path(suite_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{path.name} not found")
    suite = load_suite_yaml(path)
    before = len(suite.cases)
    suite.cases = [c for c in suite.cases if c.id != case_id]
    if len(suite.cases) == before:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
    _save_suite_yaml(path, suite)
    return suite.model_dump()


@router.post("/api/evals/run")
def run_eval(body: EvalRunRequest) -> dict[str, Any]:
    store = get_store()
    if body.suite is not None:
        suite = body.suite
    else:
        path = resolve_suite_path(body.suite_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Eval suite file not found: {path.name}")
        suite = load_suite_yaml(path)
    run = run_eval_suite(store, suite, fail_below=body.fail_below, use_judge=body.use_judge)
    return {**run.model_dump(), "markdown": render_eval_markdown(run)}


@router.get("/api/evals/feedback")
def list_feedback() -> dict[str, Any]:
    store = get_store()
    return {
        "agreement": store.compute_judge_agreement(),
        "items": [f.model_dump() for f in store.list_judge_feedback()],
    }


@router.post("/api/evals/feedback")
def submit_feedback(body: JudgeFeedbackRequest) -> dict[str, Any]:
    store = get_store()
    fb = store.save_judge_feedback(
        JudgeFeedback(
            eval_run_id=body.eval_run_id,
            case_id=body.case_id,
            judge_passed=body.judge_passed,
            human_passed=body.human_passed,
            note=body.note,
        )
    )
    return {"feedback": fb.model_dump(), "agreement": store.compute_judge_agreement()}
