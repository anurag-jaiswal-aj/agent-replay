from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .deps import get_store

router = APIRouter()


@router.get("/api/cassettes")
def list_cassettes() -> list[dict[str, Any]]:
    return [c.model_dump() for c in get_store().list_cassettes()]


@router.get("/api/cassettes/{cassette_id}")
def get_cassette(cassette_id: str) -> dict[str, Any]:
    c = get_store().get_cassette(cassette_id)
    if not c:
        raise HTTPException(status_code=404, detail=f"Cassette not found: {cassette_id}")
    return c.model_dump()


@router.delete("/api/cassettes/{cassette_id}")
def delete_cassette(cassette_id: str) -> dict[str, bool]:
    if not get_store().delete_cassette(cassette_id):
        raise HTTPException(status_code=404, detail=f"Cassette not found: {cassette_id}")
    return {"deleted": True}


@router.post("/api/traces/{trace_id}/cassette")
def export_cassette(trace_id: str, name: str | None = None) -> dict[str, Any]:
    try:
        return get_store().export_cassette(trace_id, name=name).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
