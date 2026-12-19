"""The AWS Lambda entry point of the hosted demo (R63-R65).

This file sits at the root of the deployment archive, beside the ``draftsmith``
package, so the function's handler string is ``lambda_handler.handler``.

It is the **impure shell** around a pure core. Everything that decides how the
hosted demo behaves lives in ``draftsmith/web/`` and takes its inputs as
arguments. The only things done here are the ones that cannot be done there:

* reading the real process environment,
* constructing a real DynamoDB client,
* adapting Lambda Function URL events to the ASGI app (Mangum),
* fixing the log level hosted mode runs at.

There are no decisions in this module beyond that wiring. In particular it
cannot select a model: :func:`~draftsmith.web.hosted.hosted_settings` refuses
an environment that names a provider, a model or an API key before anything is
built, and :func:`~draftsmith.web.hosted.create_hosted_app` has no client
parameter to pass one through.

**Imports.** The AWS SDK is imported inside :func:`build_dynamo_client` and
nowhere else, so this module imports — and, given an injected client, runs —
with no SDK installed. It never imports a web server and never opens a
listening socket: Lambda delivers events, it does not accept connections.

**Logging (R65).** The application logs at WARNING or above only, and on the
success path it logs nothing. The adapter, left alone, logs one INFO line per
request carrying the request path — which contains the session id — so its
loggers are held at WARNING here too. An exception that escapes the app is
answered and logged, sanitized, inside the app; it never reaches the adapter's
or the runtime's logger, either of which would print its message.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from typing import Any

from mangum import Mangum

from draftsmith.web.dynamo import DynamoClient, DynamoSessionStore
from draftsmith.web.hosted import create_hosted_app, hosted_settings

#: What Lambda calls: ``(event, context) -> response dict``.
LambdaHandler = Callable[[dict[str, Any], Any], dict[str, Any]]

#: The default DynamoDB client's network budget. Together they keep a store
#: outage well inside the function's ten-second timeout: at worst two attempts
#: of two seconds to connect and three to read.
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 3
MAX_ATTEMPTS = 2
RETRY_MODE = "standard"

#: Loggers held at WARNING in hosted mode: the application's, and the
#: adapter's, whose INFO line would carry the request path (R65).
QUIET_LOGGERS = ("draftsmith", "mangum")
HOSTED_LOG_LEVEL = logging.WARNING


def build_dynamo_client() -> DynamoClient:
    """The default client: the AWS SDK's, from the function's own role.

    Region and credentials come from the standard chain, which the Lambda
    runtime populates; no key passes through this function. The SDK is
    imported here, not at module scope (R63).
    """
    import boto3
    from botocore.config import Config

    config = Config(
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        read_timeout=READ_TIMEOUT_SECONDS,
        retries={"total_max_attempts": MAX_ATTEMPTS, "mode": RETRY_MODE},
    )
    client: DynamoClient = boto3.client("dynamodb", config=config)
    return client


def configure_logging() -> None:
    """Hold the application's and the adapter's loggers at WARNING (R65)."""
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(HOSTED_LOG_LEVEL)


def create_handler(
    environ: Mapping[str, str] | None = None,
    dynamo_client: DynamoClient | None = None,
) -> LambdaHandler:
    """Wire settings, store, app and adapter into one Lambda handler (R63).

    Args:
        environ: the environment to validate; defaults to the process
            environment.
        dynamo_client: the DynamoDB client to store sessions through; defaults
            to :func:`build_dynamo_client`. Injecting one means no SDK is
            imported at all.

    Raises:
        HostedConfigError: the environment is not one a hosted app may start
            in. Raised before a client, a store or an app is built.
    """
    settings = hosted_settings(os.environ if environ is None else environ)
    configure_logging()
    client = dynamo_client if dynamo_client is not None else build_dynamo_client()
    store = DynamoSessionStore(
        client, settings.table_name, ttl_seconds=settings.session_ttl_seconds
    )
    return Mangum(create_hosted_app(store), lifespan="off")


_handler: LambdaHandler | None = None


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """The function's handler: built on the first invocation, then reused.

    Built lazily rather than at import so that importing this module has no
    side effects and needs no environment. A build that fails raises on every
    invocation until the configuration is fixed — nothing is served by a
    half-built handler.
    """
    global _handler
    if _handler is None:
        _handler = create_handler()
    return _handler(event, context)
