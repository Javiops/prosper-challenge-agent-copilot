# Prosper Challenge — run everything from the repo root.
# Backend deps are managed with uv (https://docs.astral.sh/uv/), frontend with npm.

PROJECT := backend
FRONTEND := frontend

.PHONY: help install build run dev-api dev-ui bot test clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install: ## Install backend (uv) and frontend (npm) dependencies
	uv sync --directory $(PROJECT)
	cd $(FRONTEND) && npm install

build: ## Build the Studio UI into frontend/dist (served by the API)
	cd $(FRONTEND) && npm run build

run: build ## Build the UI and start the Agent Studio on http://localhost:7860
	uv run --directory $(PROJECT) python server.py

dev-api: ## Start only the API (use with dev-ui for hot reload)
	uv run --directory $(PROJECT) python server.py

dev-ui: ## Start the Vite dev server on http://localhost:5173 (proxies /api to :7860)
	cd $(FRONTEND) && npm run dev

bot: ## Original standalone bot with Pipecat's prebuilt client (http://localhost:7860/client)
	uv run --directory $(PROJECT) python bot.py

eval-judge:  ## measure the judge against hand-labelled transcripts (needs OPENAI_API_KEY)
	uv run --directory backend python -m evals.judge_eval

test: ## Run the backend test suite (no API keys or network needed)
	uv run --directory $(PROJECT) pytest -q

clean: ## Remove venv, caches, node_modules, build output and local Studio data
	rm -rf $(PROJECT)/.venv $(PROJECT)/data $(FRONTEND)/node_modules $(FRONTEND)/dist
	find $(PROJECT) -type d -name __pycache__ -prune -exec rm -rf {} +
