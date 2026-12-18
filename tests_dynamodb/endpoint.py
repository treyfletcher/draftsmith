"""Which endpoint this tree may talk to, and whether it is answering.

Pure standard library, and nothing here imports ``boto3``: the offline suite
imports this module to test the guard, and the guard has to work before any
SDK is touched.

**Loopback only.** The tree creates and deletes tables. Pointed at a real AWS
endpoint with real credentials in the environment it would do that in
somebody's account. So the endpoint must be given explicitly, in
``DRAFTSMITH_DYNAMODB_ENDPOINT``, and must name a loopback address — an IP
literal in ``127.0.0.0/8`` or ``::1``, or the literal host ``localhost``.
Nothing is resolved through DNS to decide this: ``127.0.0.1.example.com`` and
``localhost.example.com`` are refused by their spelling, and so is a URL with
user-info, where ``http://127.0.0.1@example.com/`` would otherwise read as
loopback to a careless eye.
"""

from __future__ import annotations

import http.client
import ipaddress
import time
from collections.abc import Mapping
from urllib.parse import urlsplit

#: The variable the CI job sets. There is no default.
ENDPOINT_ENV = "DRAFTSMITH_DYNAMODB_ENDPOINT"

#: Overrides how long to wait for the endpoint, in seconds. The service
#: container in CI has no health check, so the tree waits for it itself.
WAIT_ENV = "DRAFTSMITH_DYNAMODB_WAIT_SECONDS"
DEFAULT_WAIT_SECONDS = 60.0


class EndpointRefused(ValueError):
    """The endpoint variable is absent, malformed, or not loopback."""


class EndpointNotAnswering(RuntimeError):
    """Nothing spoke HTTP at the endpoint before the deadline."""


def loopback_endpoint(environ: Mapping[str, str]) -> str:
    """The endpoint URL from ``environ``, if it is safe to use.

    Raises:
        EndpointRefused: always with the variable's name in the message, so a
            failed CI run says what to set.
    """
    raw = environ.get(ENDPOINT_ENV)
    if raw is None or not raw.strip():
        raise EndpointRefused(
            f"{ENDPOINT_ENV} is not set: tests_dynamodb runs only against DynamoDB Local on a "
            "loopback address, e.g. http://127.0.0.1:8000"
        )
    url = raw.strip()
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise EndpointRefused(f"{ENDPOINT_ENV} is not a URL") from None
    if parts.scheme != "http":
        raise EndpointRefused(f"{ENDPOINT_ENV} must be an http:// URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise EndpointRefused(f"{ENDPOINT_ENV} must not carry user-info")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise EndpointRefused(f"{ENDPOINT_ENV} must be a bare origin: scheme, host and port")
    host = parts.hostname
    if not host or not is_loopback_host(host):
        raise EndpointRefused(
            f"{ENDPOINT_ENV} must name a loopback address (127.0.0.0/8, ::1 or localhost); "
            "this tree creates and deletes tables and must never reach a real AWS endpoint"
        )
    if port is not None and not 0 < port < 65536:
        raise EndpointRefused(f"{ENDPOINT_ENV} has an impossible port")
    return url.rstrip("/")


def is_loopback_host(host: str) -> bool:
    """Whether ``host`` is spelled as a loopback address. No DNS."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def wait_seconds(environ: Mapping[str, str]) -> float:
    """How long to wait for the endpoint. A malformed override is refused,
    not ignored: a typo must not silently become the default."""
    raw = environ.get(WAIT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_WAIT_SECONDS
    try:
        seconds = float(raw)
    except ValueError:
        raise EndpointRefused(f"{WAIT_ENV} is not a number of seconds") from None
    if not 0 < seconds <= 600:
        raise EndpointRefused(f"{WAIT_ENV} must be more than 0 and at most 600 seconds")
    return seconds


def server_banner(url: str, *, timeout: float = 2.0) -> str:
    """One HTTP exchange with the endpoint; returns its ``Server`` header.

    Any HTTP response at all — DynamoDB Local answers a bare ``GET /`` with an
    error status — means something is serving. A refused or reset connection,
    a timeout or a reply that is not HTTP raises ``OSError`` or
    ``http.client.HTTPException``.
    """
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname or "", parts.port or 80, timeout=timeout)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        response.read()
        return response.getheader("Server") or "(no Server header)"
    finally:
        connection.close()


def wait_for_endpoint(url: str, seconds: float) -> str:
    """Poll until the endpoint answers HTTP; return its ``Server`` header.

    Bounded: after ``seconds`` it raises instead of trying again. A TCP
    connection alone is not taken as an answer — a container's published port
    accepts connections before the process behind it is listening.

    Raises:
        EndpointNotAnswering: nothing answered in time.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            return server_banner(url)
        except (OSError, http.client.HTTPException) as error:
            reason = type(error).__name__
        if time.monotonic() >= deadline:
            raise EndpointNotAnswering(
                f"nothing answered HTTP at {url} within {seconds:g} s (last failure: {reason}); "
                "is DynamoDB Local running there?"
            )
        time.sleep(0.25)
