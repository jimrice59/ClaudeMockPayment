# Testing

- Mock outbound `httpx` calls in `pytest` so unit/integration tests never make real network requests.
- In this codebase: the autouse `webhook_mock` fixture in `tests/conftest.py` wraps every test in `respx.mock(assert_all_mocked=True)` and stubs the default `/webhook-sink` URL as the route named `"sink"`. Register any other URL a test needs on that fixture, rather than letting the request go out.
