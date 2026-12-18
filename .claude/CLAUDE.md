## Stack & Structure
- **Language / Framework:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.0, SQLite (`./data/payments.db`; Postgres via `MOCKPAY_DATABASE_URL` in Kubernetes), `httpx` (async outbound webhooks)
- **UI:** Jinja2 + HTMX + Tailwind CDN at `/dashboard` (no Node/npm build step)
- **API Docs:** Auto-generated OpenAPI at `/docs` and `/openapi.json`

## Commands
All commands assume the project venv: `source .venv/bin/activate`, or prefix each with `.venv/bin/`.
- Create venv: `python3 -m venv .venv`
- Install: `pip install -e ".[dev]"` (re-run after changing `pyproject.toml`, e.g. `[project.scripts]`). `uv` isn't installed on this machine; `uv sync --extra dev` works where it is.
- Seed DB: `python -m app.seed` (idempotent; reset with `rm data/payments.db` first)
- Run dev server: `uvicorn app.main:app --reload` → http://127.0.0.1:8000/dashboard
- Run tests: `pytest -v`
- Full verification: `/verify` skill (pytest + spec check + live smoke test via `.claude/skills/verify/smoke.py` + Docker build/run check via `.claude/skills/verify/docker_check.py`)
  - Enforced automatically: a `PreToolUse` hook (`.claude/hooks/verify-before-commit.py`, wired in `.claude/settings.json`) runs the first three checks (not Docker) before any `git commit` when `app/`, `tests/`, `pyproject.toml`, or the verify skill have changes, and blocks the commit on failure.
- Docker: `docker compose up --build -d` → http://localhost:8000/dashboard (SQLite in the `mockpay-data` volume)
- Kubernetes: `kubectl apply -k k8s/` (3 replicas + Postgres; see README). Image `mockpay:latest` must be built first
- Export OpenAPI spec: `mockpay-openapi` writes `./openapi.json`; `mockpay-openapi --check` fails if it is stale. Regenerate and commit it whenever routes, schemas, or webhook payloads change.

## Rules
Project rules live in `.claude/rules/` (Claude Code loads every `.md` file there automatically):
- `money.md`: integer cents, never `float`
- `architecture.md`: business logic belongs in `app/services/`
- `testing.md`: mock all outbound `httpx` in tests
