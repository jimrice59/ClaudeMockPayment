---
name: verify
description: Verify MockPay end to end - runs the pytest suite, checks openapi.json is current, and runs a live smoke test (seed, real uvicorn server, payments, refunds, idempotency, signed webhooks, unreachable endpoints, replay, dashboard) against a throwaway DB. Use before committing, after any change to app/, or when asked to verify, check, or confirm the app works.
---

# Verify MockPay

Run all three steps from the repo root, even if an early one fails, so the report is complete.

1. **Unit/integration tests**
   ```bash
   .venv/bin/pytest -q
   ```

2. **OpenAPI spec is current**
   ```bash
   .venv/bin/mockpay-openapi --check
   ```
   If it reports stale and the API change was intentional, run `.venv/bin/mockpay-openapi` to regenerate, and include `openapi.json` in the commit.

3. **Live end-to-end smoke test**
   ```bash
   .venv/bin/python .claude/skills/verify/smoke.py
   ```
   This seeds a temp SQLite DB, starts uvicorn on a free port, and runs real HTTP checks, including a local receiver that validates HMAC signatures. It never touches `./data/payments.db` or a dev server on :8000, and it stops the server it started. On failure it prints the path of the server log; read it before diagnosing.

## Reporting

- Give a one-line verdict first: all passed, or what failed.
- For failures, quote the failing test or check names and the relevant error lines. Don't paraphrase them.
- If the venv is missing (`.venv/bin/python` not found), set it up with `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"` and rerun, rather than reporting a failure.
- Don't change code to make a check pass unless the user asked for fixes. Report and propose instead.
- If everything passes and there are uncommitted changes, follow the project's commit-and-push rule.
