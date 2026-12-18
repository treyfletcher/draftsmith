"""Behaviour tests for the chat page, driven in a real browser engine.

`tests/` exercises the API through FastAPI's TestClient: it never loads the
page, never applies the stylesheet and never runs `app.js`. This tree does.
It is a separate top-level tree, not a marker, because `tests/` must pass with
only the `dev` extra installed and Playwright is not part of it.
"""
