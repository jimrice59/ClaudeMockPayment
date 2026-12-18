# Money

- Represent all money as integer cents (`amount_cents: int`), never `float`.
- In this codebase: amount fields end in `_cents` (`amount_cents`, `refunded_amount_cents`, `completed_volume_cents`). Convert to dollars only for display, in the dashboard's `usd` Jinja filter.
