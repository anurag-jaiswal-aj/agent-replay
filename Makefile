.PHONY: setup test seed eval dev-api dev-web build clean

setup:
	uv sync --python 3.13 --extra dev
	cd web && npm install

test:
	uv run pytest -v

seed:
	uv run python examples/seed_demo.py

eval:
	uv run agentreplay eval examples/eval_suite.yaml --fail-below 0.78 --report eval-report.md

dev-api:
	uv run agentreplay serve --host 127.0.0.1 --port 8000

dev-web:
	cd web && npm run dev

build:
	cd web && npm run build

clean:
	rm -rf .agentreplay web/.next eval-report.md
