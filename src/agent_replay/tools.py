"""Real, free, zero-key external research tools for AgentReplay's live Gemini agent.

Every tool hits real public APIs (Wikipedia, arXiv, GitHub, Hacker News) or executes
strictly sandboxed AST arithmetic (no `eval()`). Instrumented with `@trace` so every
call is recorded, secret-scrubbed, cassette-replayable, and chaos-testable!
"""
from __future__ import annotations

import ast
import math
import operator
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

import httpx

from ._version import __version__
from .tracer import trace

USER_AGENT = f"AgentReplay-LiveAgent/{__version__} (https://github.com/anurag-jaiswal-aj/agent-replay)"

_SAFE_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_SAFE_UNARY: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_eval_math(expression: str) -> float:
    """Safely evaluate simple arithmetic expressions via AST (no arbitrary code execution)."""
    cleaned = expression.strip().replace("^", "**").replace(",", "")
    if len(cleaned) > 120:
        raise ValueError("Expression too long")
    node = ast.parse(cleaned, mode="eval").body

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_OPS:
            left = _eval(n.left)
            right = _eval(n.right)
            if isinstance(n.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponent too large")
            try:
                res = _SAFE_OPS[type(n.op)](left, right)
            except OverflowError as exc:
                raise ValueError("Arithmetic overflow") from exc
            if isinstance(res, complex):
                raise ValueError("Complex numbers are not supported")
            val = float(res)
            if not math.isfinite(val):
                raise ValueError("Non-finite arithmetic result")
            return val
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SAFE_UNARY:
            return float(_SAFE_UNARY[type(n.op)](_eval(n.operand)))
        raise ValueError(f"Unsupported syntax in expression: {type(n).__name__}")

    out = _eval(node)
    if not math.isfinite(out):
        raise ValueError("Non-finite arithmetic result")
    return round(out, 6)


@trace(name="safe_math", span_type="tool")
async def tool_safe_math(expression: str) -> dict[str, Any]:
    """Compute arithmetic safely without `eval()`."""
    val = safe_eval_math(expression)
    return {"expression": expression, "result": val}


@trace(name="wikipedia_search", span_type="retrieval")
async def tool_wikipedia_search(query: str, limit: int = 2) -> dict[str, Any]:
    """Search Wikipedia and return concise plain-text summaries + source URLs."""
    async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT}) as client:
        sr = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"},
        )
        sr.raise_for_status()
        hits = sr.json().get("query", {}).get("search", [])[:limit]
        documents: list[dict[str, Any]] = []
        for hit in hits:
            title = hit.get("title", "")
            slug = quote(title.replace(" ", "_"), safe="")
            summary_resp = await client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
            if summary_resp.status_code == 200:
                sdata = summary_resp.json()
                documents.append(
                    {
                        "source": f"wikipedia:{title}",
                        "url": sdata.get("content_urls", {}).get("desktop", {}).get("page", f"https://en.wikipedia.org/wiki/{slug}"),
                        "text": (sdata.get("extract") or "")[:900],
                    }
                )
            else:
                snippet = re.sub(r"<[^>]+>", "", hit.get("snippet", ""))
                documents.append(
                    {
                        "source": f"wikipedia:{title}",
                        "url": f"https://en.wikipedia.org/wiki/{slug}",
                        "text": snippet,
                    }
                )
    return {"query": query, "documents": documents}


@trace(name="arxiv_search", span_type="retrieval")
async def tool_arxiv_search(query: str, max_results: int = 3) -> dict[str, Any]:
    """Query the public arXiv API for recent papers and return titles, summaries, and links."""
    async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get(
            "https://export.arxiv.org/api/query",
            params={
                "search_query": f"all:{query}",
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "max_results": max_results,
            },
        )
        resp.raise_for_status()
    root = ET.fromstring(resp.text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    documents: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ns)[:max_results]:
        title = " ".join((entry.findtext("a:title", default="", namespaces=ns) or "").split())
        summary = " ".join((entry.findtext("a:summary", default="", namespaces=ns) or "").split())[:650]
        url = entry.findtext("a:id", default="", namespaces=ns) or ""
        published = (entry.findtext("a:published", default="", namespaces=ns) or "")[:10]
        documents.append({"source": f"arxiv:{published}", "title": title, "url": url, "text": summary})
    return {"query": query, "documents": documents}


@trace(name="github_repo_stats", span_type="mcp")
async def tool_github_repo_stats(repo: str) -> dict[str, Any]:
    """Fetch real GitHub repository stats (stars, forks, open issues, language, license)."""
    clean_repo = repo.strip().strip("/")
    if not re.match(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$", clean_repo):
        return {"error": f"Invalid repo format '{repo}', expected owner/name"}
    owner, name = clean_repo.split("/", 1)
    if owner in (".", "..") or name in (".", ".."):
        return {"error": f"Invalid repo format '{repo}', expected owner/name"}
    async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}) as client:
        resp = await client.get(f"https://api.github.com/repos/{clean_repo}")
        resp.raise_for_status()
        d = resp.json()
    return {
        "repo": d.get("full_name"),
        "stars": d.get("stargazers_count"),
        "forks": d.get("forks_count"),
        "open_issues": d.get("open_issues_count"),
        "language": d.get("language"),
        "license": (d.get("license") or {}).get("spdx_id"),
        "updated_at": (d.get("pushed_at") or "")[:10],
        "description": d.get("description"),
        "url": d.get("html_url"),
    }


@trace(name="hackernews_search", span_type="retrieval")
async def tool_hackernews_search(query: str, limit: int = 3) -> dict[str, Any]:
    """Search Hacker News discussions via the free Algolia API."""
    async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": query, "tags": "story", "hitsPerPage": limit},
        )
        resp.raise_for_status()
        hits = resp.json().get("hits", [])[:limit]
    documents = [
        {
            "source": f"hn:{h.get('objectID')}",
            "title": h.get("title"),
            "points": h.get("points"),
            "comments": h.get("num_comments"),
            "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
            "text": f"{h.get('title')} ({h.get('points', 0)} pts, {h.get('num_comments', 0)} comments)",
        }
        for h in hits
    ]
    return {"query": query, "documents": documents}
