FROM python:3.13-slim

WORKDIR /app

# Install uv for fast, deterministic lockfile installs
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /bin/

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY examples ./examples

RUN uv sync --frozen --no-dev --extra gemini

ENV AGENT_REPLAY_DB=/data/traces.db
VOLUME ["/data"]
EXPOSE 8000

CMD ["sh", "-c", "uv run --no-sync python examples/seed_demo.py --db \"$AGENT_REPLAY_DB\" && uv run --no-sync agentreplay serve --host 0.0.0.0 --port 8000 --db \"$AGENT_REPLAY_DB\""]
