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
- Represent all money as integer cents (`amount_cents: int`), never `float`.
- Keep business logic (payments, refunds, webhook signing/dispatch) in `app/services/`, not inside route handlers.
- Mock outbound `httpx` calls in `pytest` so unit/integration tests never make real network requests.
