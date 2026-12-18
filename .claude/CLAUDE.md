## Stack & Structure
- **Language / Framework:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.0, SQLite (`./data/payments.db`), `httpx` (async outbound webhooks)
- **UI:** Jinja2 + HTMX + Tailwind CDN at `/dashboard` (no Node/npm build step)
- **API Docs:** Auto-generated OpenAPI at `/docs` and `/openapi.json`

## Commands
- Install: `uv sync` (or `pip install -e ".[dev]"`)
- Seed DB: `python -m app.seed`
- Run dev server: `uvicorn app.main:app --reload`
- Run tests: `pytest -v`

## Rules
Project rules live in `.claude/rules/` (Claude Code loads every `.md` file there automatically):
- `money.md`: integer cents, never `float`
- `architecture.md`: business logic belongs in `app/services/`
- `testing.md`: mock all outbound `httpx` in tests
