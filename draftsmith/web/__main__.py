"""``python -m draftsmith.web`` — the loopback-only entry point (R32, R43).

Wires the provider the environment selects (R43) into ``create_app`` and serves
it on ``127.0.0.1``. This is the module R32 names and A-j2 deferred to this
increment, because a zero-argument factory has to *choose a provider* and that
choice is R43.

Run the no-credentials demo::

    python -m draftsmith.web                 # DRAFTSMITH_PROVIDER=fixture

Run against a real provider::

    DRAFTSMITH_PROVIDER=bedrock \\
    DRAFTSMITH_MODEL=anthropic.claude-3-5-sonnet-20241022-v2:0 \\
    AWS_REGION=us-east-1 python -m draftsmith.web

    DRAFTSMITH_PROVIDER=anthropic \\
    DRAFTSMITH_MODEL=claude-sonnet-4-5 \\
    ANTHROPIC_API_KEY=... python -m draftsmith.web

A provider whose SDK, credentials or model id is missing exits **2** before the
socket is opened, printing one sanitized line naming what is missing (R43); it
never fails mid-session. For a different port, point uvicorn at the same
factory — it binds loopback because the factory's app does::

    uvicorn --factory draftsmith.web.provider:create_app_from_env \\
            --host 127.0.0.1 --port 8080

**Localhost only.** v1 has no authentication, authorization, rate limiting or
TLS; :func:`draftsmith.web.app.serve` refuses any non-loopback host, and the
port must never be exposed beyond the machine (README; Security considerations).
"""

from __future__ import annotations

import sys

from draftsmith.web.app import DEFAULT_HOST, DEFAULT_PORT, serve
from draftsmith.web.provider import ProviderConfigError, create_app_from_env

#: Exit code for a provider that cannot be built (R43's startup failure).
CONFIG_EXIT_CODE = 2


def main() -> int:
    """Build the app from the environment and serve it on loopback.

    Returns:
        ``0`` after the server stops, or :data:`CONFIG_EXIT_CODE` when provider
        selection failed — in which case nothing was bound and nothing was
        served.
    """
    try:
        app = create_app_from_env()
    except ProviderConfigError as exc:
        print(f"draftsmith: {exc.message}", file=sys.stderr)
        return CONFIG_EXIT_CODE
    print(f"draftsmith on http://{DEFAULT_HOST}:{DEFAULT_PORT} (localhost only)", file=sys.stderr)
    serve(app, host=DEFAULT_HOST, port=DEFAULT_PORT)
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main())
