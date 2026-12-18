# Architecture

- Keep business logic (payments, refunds, webhook signing/dispatch) in `app/services/`, not inside route handlers.
- In this codebase: handlers in `app/routers/` only parse input, call a service, and shape the response. Services raise `ServiceError` (`app/services/errors.py`), which `app/main.py` maps to a JSON error response and the dashboard shows as a flash message.
