"""The hosted demo's live smoke check, L1-L7 (R87). Standard library only.

Usage (the deploy workflow runs it after every apply)::

    python hosting/smoke.py --evidence-dir DIR --distribution-url https://<domain> \\
        --function-url https://<id>.lambda-url.<region>.on.aws/ \\
        [--custom-domain-url https://<custom_domain> | --custom-domain-dns-pending]

``DIR`` holds the JSON documents the workflow fetched with read-only AWS CLI
calls and Terraform: ``outputs.json`` (``terraform output -json``),
``variables.json`` (the applied plan's variables), ``function-url-config.json``,
``function-policy.json``, ``function-configuration.json``,
``function-concurrency.json``, ``table.json``, ``table-ttl.json`` and
``log-groups.json``. A document that is missing or unreadable fails the check
that needs it: missing evidence is never a pass.

Prints one line per check - ``PASS`` or ``FAIL``, the check, the base URL it
ran against and, for a failure, every problem found - and exits 1 naming every
failed check, 0 when all passed, 2 on a usage error. No line carries a session
id, transcript text or a response body: problems are fixed text plus status
codes, stage names and header values.

The checks:

* **L1** walkthrough through the public URL: the hosted page, then create,
  three answers, choose, generate and the three downloads, with the pinned
  stage progression; ``terraform.zip`` unpacks to its three files;
  ``architecture.md`` carries the demo disclosure.
* **L2** never cached: every L1 response outside ``/static/`` is ``no-store``
  and not an edge hit; ``architecture.md`` is 409 before generation and 200
  after it on the same URL; the session shows each new stage at once. The
  control: a repeated static request becomes an edge hit within five tries,
  or the check fails, because "never a hit" would then prove nothing.
* **L3** origin lock: unsigned direct requests to the Function URL are 403;
  its configuration says ``AWS_IAM``; its resource policy is exactly two
  statements, each for CloudFront acting for this distribution.
* **L4** provider lock: the function's environment is the one key, its role
  the bootstrap's execution role.
* **L5** ceilings: reserved concurrency, the table's on-demand maxima, TTL on
  ``expires_at`` and the log retention equal the applied configuration.
* **L6** assets and headers: both fonts have the repository files' SHA-256;
  every response carries the CSP byte for byte, ``nosniff`` and HSTS.
* **L7** custom hostname: L1, L2 and L6 again against ``https://<custom_domain>``
  with ordinary certificate verification - unless the run says the hostname's
  DNS is still pending, which the first line of the output then states.

Every judgement is a pure function over :class:`Response` values and parsed
JSON, so ``tests/`` drives each one with compliant and non-compliant data.
The walkthrough itself takes a :data:`Transport` - any callable that answers
``(method, path, body, headers)`` with a :class:`Response` - so it runs
in-process against a hosted app as well as over HTTPS.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
FONT_DIR: Final = REPO_ROOT / "draftsmith" / "web" / "static" / "fonts"

# --- What the deployment must show (each pinned to the package's constant by a test) ---------

#: R50: the hosted page's posture element.
HOSTED_POSTURE: Final = (
    '<p class="posture">Public demo &mdash; built-in sample model, no login. '
    "Do not enter confidential information; what you type is stored temporarily.</p>"
)
#: R50: the localhost banner's sentence, which a hosted page never carries.
LOCALHOST_SENTENCE: Final = "Do not expose this port"
#: R39: the Content-Security-Policy, byte for byte.
CONTENT_SECURITY_POLICY: Final = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
#: The demo provider's disclosure, carried by every demo ``architecture.md``.
DEMO_DISCLOSURE: Final = (
    "Demo provider: answers are recorded but not interpreted; this architecture is a "
    "fixed sample for the approach you picked, not a design for your system."
)
NOSNIFF: Final = "nosniff"
#: A31/A19: one year, the app's own value; the edge's managed policy keeps it.
HSTS_MIN_MAX_AGE: Final = 31536000
NO_STORE: Final = "no-store"

#: A14: every POST carries the SHA-256 of its exact body, which CloudFront
#: needs to sign the request for the Function URL.
SIGNED_PAYLOAD_HEADER: Final = "x-amz-content-sha256"

#: The fonts L6 compares with the repository's files.
FONT_NAMES: Final = ("inter-latin-wght-normal.woff2", "jetbrains-mono-latin-wght-normal.woff2")
#: The static file the L2 control requests until the edge reports a hit.
CONTROL_PATH: Final = "/static/styles.css"
CONTROL_TRIES: Final = 5

DELIVERABLES: Final = ("architecture.md", "cost-estimate.md", "terraform.zip")
#: ``terraform.zip``'s members, exactly (the bundle's ``ZIP_ENTRY_ORDER``).
TERRAFORM_FILES: Final = frozenset(
    {"terraform/versions.tf", "terraform/variables.tf", "terraform/main.tf"}
)
ANSWERS: Final = (
    "Smoke check answer one.",
    "Smoke check answer two.",
    "Smoke check answer three.",
)
#: The pinned stage progression: after create, after each answer, after the choice.
STAGES_AFTER_CREATE: Final = "INTERVIEW"
STAGES_AFTER_ANSWERS: Final = ("INTERVIEW", "INTERVIEW", "SELECTION")
STAGE_AFTER_SELECT: Final = "COMPLETE"

#: R76: the function's environment holds exactly this key.
ENVIRONMENT_KEYS: Final = frozenset({"DRAFTSMITH_SESSIONS_TABLE"})
#: R57, R75: the table's TTL attribute.
TTL_ATTRIBUTE: Final = "expires_at"
#: R77: the two statements of the function's resource policy.
POLICY_ACTIONS: Final = frozenset({"lambda:InvokeFunctionUrl", "lambda:InvokeFunction"})
CLOUDFRONT_PRINCIPAL: Final = "cloudfront.amazonaws.com"

#: The documents the workflow writes into ``--evidence-dir``.
EVIDENCE_FILES: Final = (
    "outputs.json",
    "variables.json",
    "function-url-config.json",
    "function-policy.json",
    "function-configuration.json",
    "function-concurrency.json",
    "table.json",
    "table-ttl.json",
    "log-groups.json",
)

MAX_BODY: Final = 8 << 20
TIMEOUT_SECONDS: Final = 30


# --- Responses and transports -----------------------------------------------------------------


@dataclass(frozen=True)
class Response:
    """One HTTP answer: status, headers (lower-case names, every value kept) and body."""

    status: int
    headers: Mapping[str, Sequence[str]]
    body: bytes = b""

    def values(self, name: str) -> list[str]:
        return list(self.headers.get(name.lower(), ()))

    def header(self, name: str) -> str | None:
        """The header's single value; ``None`` when it is absent or repeated."""
        found = self.values(name)
        return found[0] if len(found) == 1 else None


class TransportError(Exception):
    """No HTTP answer at all: the name did not resolve, TLS failed, the connection broke."""


#: ``(method, path, body, headers) -> Response``; raises :class:`TransportError`.
Transport = Callable[[str, str, bytes | None, Mapping[str, str]], Response]


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer to judge (a hosted app issues none, R52), never to follow."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def https_transport(base_url: str) -> Transport:
    """A transport to ``base_url`` over HTTPS with ordinary certificate verification."""
    opener = urllib.request.build_opener(
        _NoRedirects(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    root = base_url.rstrip("/")

    def send(method: str, path: str, body: bytes | None, headers: Mapping[str, str]) -> Response:
        request = urllib.request.Request(
            root + path,
            data=body,
            method=method,
            headers={"User-Agent": "draftsmith-smoke", **headers},
        )
        try:
            try:
                answer = opener.open(request, timeout=TIMEOUT_SECONDS)
            except urllib.error.HTTPError as error:
                answer = error  # a 3xx, 4xx or 5xx is an answer too, read like any other
            with answer:
                return Response(
                    int(answer.status), _header_map(answer.headers), answer.read(MAX_BODY)
                )
        except Exception as error:  # reported by class name only, never its text
            raise TransportError(type(error).__name__) from None

    return send


def _header_map(message: Any) -> dict[str, list[str]]:
    headers: dict[str, list[str]] = {}
    for name, value in message.items():
        headers.setdefault(str(name).lower(), []).append(str(value))
    return headers


def post_headers(body: bytes) -> dict[str, str]:
    """A POST's headers: JSON, and the signed-payload digest of exactly ``body`` (A14)."""
    headers = {SIGNED_PAYLOAD_HEADER: hashlib.sha256(body).hexdigest()}
    if body:
        headers["Content-Type"] = "application/json"
    return headers


# --- The walkthrough (L1, and the responses L2 and L6 judge) ----------------------------------


@dataclass
class Step:
    """One request of the walk, labelled without the session id."""

    label: str
    path_kind: str  # "page", "api", "download" or "static"
    response: Response | None
    #: what the walk expected, for the judgements
    expect_status: int
    expect_stage: str | None = None


@dataclass
class Walk:
    """Everything the walkthrough saw, in order."""

    steps: list[Step] = field(default_factory=list)
    #: ``X-Cache`` values of the repeated control request, in order
    control: list[str | None] = field(default_factory=list)
    #: L2: the stage the session view showed right after each state-changing step
    stage_reads: list[tuple[str, str | None, str | None]] = field(default_factory=list)
    #: why the walk stopped early, if it did
    aborted: str | None = None

    def response(self, label: str) -> Response | None:
        for step in self.steps:
            if step.label == label:
                return step.response
        return None


def _json(response: Response | None) -> dict[str, Any] | None:
    if response is None:
        return None
    try:
        value = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _stage(response: Response | None) -> str | None:
    document = _json(response)
    stage = None if document is None else document.get("stage")
    return stage if isinstance(stage, str) else None


def walk(transport: Transport) -> Walk:
    """Drive one complete session through ``transport`` and record every answer.

    The session id is kept only in local variables and used only in paths;
    step labels name the request kind, never the id.
    """
    record = Walk()

    def request(
        label: str,
        kind: str,
        method: str,
        path: str,
        *,
        expect: int,
        stage: str | None = None,
        payload: dict[str, str] | None = None,
    ) -> Response | None:
        body: bytes | None = None
        headers: dict[str, str] = {}
        if method == "POST":
            body = b"" if payload is None else json.dumps(payload).encode("utf-8")
            headers = post_headers(body)
        try:
            response = transport(method, path, body, headers)
        except TransportError as error:
            record.steps.append(Step(label, kind, None, expect, stage))
            record.aborted = f"{label}: no HTTP answer{_error_kind(error)}"
            return None
        record.steps.append(Step(label, kind, response, expect, stage))
        return response

    def read_stage(after: str, session_path: str, expected: str) -> None:
        response = request(f"GET session after {after}", "api", "GET", session_path, expect=200)
        record.stage_reads.append((after, expected, _stage(response)))

    if request("GET /", "page", "GET", "/", expect=200) is None:
        return record
    created = request(
        "POST /api/sessions", "api", "POST", "/api/sessions", expect=201, stage=STAGES_AFTER_CREATE
    )
    document = _json(created)
    session_id = None if document is None else document.get("session_id")
    if not isinstance(session_id, str) or not _plain_id(session_id):
        record.aborted = record.aborted or "POST /api/sessions: no usable session id in the answer"
        return record
    session = f"/api/sessions/{session_id}"
    read_stage("create", session, STAGES_AFTER_CREATE)

    view = created
    for number, (answer, stage) in enumerate(zip(ANSWERS, STAGES_AFTER_ANSWERS, strict=True), 1):
        view = request(
            f"POST .../messages (answer {number})",
            "api",
            "POST",
            f"{session}/messages",
            expect=200,
            stage=stage,
            payload={"message": answer},
        )
        if view is None:
            return record
        read_stage(f"answer {number}", session, stage)

    candidates = (_json(view) or {}).get("candidates")
    choice = None
    if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
        choice = candidates[0].get("id")
    if not isinstance(choice, str):
        record.aborted = "POST .../messages (answer 3): no candidate to choose"
        return record
    if (
        request(
            "POST .../select",
            "api",
            "POST",
            f"{session}/select",
            expect=200,
            stage=STAGE_AFTER_SELECT,
            payload={"candidate_id": choice},
        )
        is None
    ):
        return record
    read_stage("select", session, STAGE_AFTER_SELECT)

    architecture = f"{session}/deliverables/architecture.md"
    request("GET architecture.md before generation", "download", "GET", architecture, expect=409)
    if (
        request(
            "POST .../deliverables",
            "api",
            "POST",
            f"{session}/deliverables",
            expect=200,
            stage=STAGE_AFTER_SELECT,
        )
        is None
    ):
        return record
    read_stage("generate", session, STAGE_AFTER_SELECT)
    for name in DELIVERABLES:
        request(f"GET {name}", "download", "GET", f"{session}/deliverables/{name}", expect=200)

    for name in FONT_NAMES:
        request(f"GET font {name}", "static", "GET", f"/static/fonts/{name}", expect=200)
    for _ in range(CONTROL_TRIES):
        response = request(f"GET {CONTROL_PATH}", "static", "GET", CONTROL_PATH, expect=200)
        if response is None:
            break
        record.control.append(response.header("x-cache"))
        if is_cache_hit(response.header("x-cache")):
            break
    return record


_ERROR_KIND = re.compile(r"[A-Z][A-Za-z]{0,60}(?:Error|Exception|Timeout)")


def _error_kind(error: TransportError) -> str:
    """`` (URLError)``-style detail, only when the message is an exception class name."""
    text = str(error)
    return f" ({text})" if _ERROR_KIND.fullmatch(text) else ""


def _plain_id(value: str) -> bool:
    """Only an id that is safe to put in a path is used (it is never printed)."""
    return 0 < len(value) <= 64 and all(c in "0123456789abcdef-" for c in value)


# --- Judgements: pure functions, each returning its problems (empty means pass) --------------


# --- What a problem line may show (BUG-16) ------------------------------------------------------
#
# A problem line never quotes a value the deployment chose. A value received
# from the deployment appears only when it is one of a closed set this script
# defines (a stage name, CloudFront's own X-Cache forms, the app's two
# Cache-Control values, an auth type) or a whole number; anything else is
# replaced by fixed text, so no echoed session id, token or body can reach the
# output, whose log is public.

STAGE_NAMES: Final = frozenset({"INTERVIEW", "CANDIDATES", "SELECTION", "DESIGN", "COMPLETE"})
CACHE_CONTROL_SHOWN: Final = frozenset({NO_STORE, "public, max-age=300, s-maxage=86400"})
AUTH_TYPES_SHOWN: Final = frozenset({"AWS_IAM", "NONE"})
_X_CACHE_SHOWN: Final = re.compile(
    r"(?:Hit|RefreshHit|Miss|Error|Redirect|LambdaGeneratedResponse|FunctionGeneratedResponse)"
    r" from cloudfront"
)
UNEXPECTED: Final = "an unexpected value"


def _shown_stage(stage: object) -> str:
    return str(stage) if stage is None or stage in STAGE_NAMES else UNEXPECTED


def _shown_cache_control(values: Sequence[str]) -> str:
    return repr(list(values)) if all(v in CACHE_CONTROL_SHOWN for v in values) else UNEXPECTED


def _shown_x_cache(value: str) -> str:
    return value if _X_CACHE_SHOWN.fullmatch(value) else UNEXPECTED


def _shown_number(value: object) -> str:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return repr(value)
    return "not a whole number"


def is_cache_hit(x_cache: str | None) -> bool:
    """CloudFront's ``Hit from cloudfront`` and ``RefreshHit from cloudfront``."""
    return x_cache is not None and x_cache.strip().lower().startswith(("hit", "refreshhit"))


def judge_page(response: Response | None) -> list[str]:
    """L1: ``GET /`` is 200 with the hosted banner and without the localhost sentence."""
    if response is None:
        return ["GET / got no answer"]
    problems = []
    if response.status != 200:
        problems.append(f"GET / answered {response.status}, not 200")
    text = response.body.decode("utf-8", errors="replace")
    if text.count(HOSTED_POSTURE) != 1:
        problems.append("GET / does not carry the hosted banner exactly once")
    if LOCALHOST_SENTENCE in text:
        problems.append("GET / carries the localhost banner")
    return problems


def judge_terraform_zip(body: bytes) -> list[str]:
    """L1: ``terraform.zip`` unpacks to exactly its three files."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names = sorted(archive.namelist())
            for name in names:
                archive.read(name)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError, RuntimeError):
        return ["terraform.zip does not unpack"]
    if set(names) != TERRAFORM_FILES or len(names) != len(TERRAFORM_FILES):
        return [f"terraform.zip holds members other than exactly {sorted(TERRAFORM_FILES)}"]
    return []


def judge_architecture(body: bytes) -> list[str]:
    """L1: ``architecture.md`` carries the demo disclosure."""
    if DEMO_DISCLOSURE not in body.decode("utf-8", errors="replace"):
        return ["architecture.md does not carry the demo disclosure"]
    return []


def judge_walkthrough(record: Walk) -> list[str]:
    """L1: the page, every step's status and stage, and the deliverables' contents."""
    problems = []
    if record.aborted is not None:
        problems.append(f"the walkthrough stopped: {record.aborted}")
    problems += judge_page(record.response("GET /"))
    for step in record.steps:
        if step.path_kind == "static" or step.label.startswith("GET session after"):
            continue
        if step.label == "GET /" or step.response is None:
            continue
        if step.response.status != step.expect_status:
            problems.append(
                f"{step.label} answered {step.response.status}, not {step.expect_status}"
            )
        if step.expect_stage is not None and _stage(step.response) != step.expect_stage:
            problems.append(
                f"{step.label} left the session in {_shown_stage(_stage(step.response))}, "
                f"not {step.expect_stage}"
            )
    generated = _json(record.response("POST .../deliverables"))
    if generated is None or generated.get("deliverables_ready") is not True:
        problems.append("POST .../deliverables did not report deliverables_ready: true")
    for name in DELIVERABLES:
        response = record.response(f"GET {name}")
        if response is None or response.status != 200:
            problems.append(f"{name} was not downloaded")
    zipped = record.response("GET terraform.zip")
    if zipped is not None and zipped.status == 200:
        problems += judge_terraform_zip(zipped.body)
    document = record.response("GET architecture.md")
    if document is not None and document.status == 200:
        problems += judge_architecture(document.body)
    return problems


def judge_never_cached(record: Walk) -> list[str]:
    """L2: nothing outside ``/static/`` is cacheable or cached; the control can see a hit."""
    problems = []
    if record.aborted is not None:
        problems.append(f"the walkthrough stopped: {record.aborted}")
    answered = [step for step in record.steps if step.response is not None]
    if not any(step.path_kind != "static" for step in answered):
        problems.append("no response outside /static/ was observed")
    for step in answered:
        if step.path_kind == "static" or step.response is None:
            continue
        cache_control = step.response.values("cache-control")
        if cache_control != [NO_STORE]:
            problems.append(
                f"{step.label}: Cache-Control is {_shown_cache_control(cache_control)}, "
                f"not [{NO_STORE!r}]"
            )
        x_cache = step.response.values("x-cache")
        if len(x_cache) != 1:
            problems.append(f"{step.label}: no single X-Cache header ({len(x_cache)} found)")
        elif is_cache_hit(x_cache[0]):
            problems.append(
                f"{step.label}: served from the edge cache ({_shown_x_cache(x_cache[0])})"
            )
    before = record.response("GET architecture.md before generation")
    after = record.response("GET architecture.md")
    if before is None or before.status != 409:
        status = None if before is None else before.status
        problems.append(f"architecture.md before generation answered {status}, not 409")
    if after is None or after.status != 200:
        status = None if after is None else after.status
        problems.append(f"architecture.md after generation answered {status}, not 200")
    if not record.stage_reads:
        problems.append("the session was never read back after a step")
    for after_step, expected, seen in record.stage_reads:
        if seen != expected:
            problems.append(
                f"the session read right after {after_step} showed {_shown_stage(seen)}, "
                f"not {expected}"
            )
    problems += judge_cache_control_static_hit(record.control)
    return problems


def judge_cache_control_static_hit(x_cache_values: Sequence[str | None]) -> list[str]:
    """L2's control: within five tries the static file is served from the edge cache."""
    if not any(is_cache_hit(value) for value in x_cache_values[:CONTROL_TRIES]):
        return [
            f"control: {CONTROL_PATH} was never an edge hit in {len(x_cache_values)} tries, "
            "so 'never a hit' elsewhere proves nothing"
        ]
    return []


def judge_headers(record: Walk) -> list[str]:
    """L6: every response carries the CSP byte for byte, ``nosniff`` and HSTS."""
    problems = []
    answered = [step for step in record.steps if step.response is not None]
    if not answered:
        return ["no response was observed"]
    for step in answered:
        response = step.response
        if response is None:
            continue
        if response.values("content-security-policy") != [CONTENT_SECURITY_POLICY]:
            problems.append(f"{step.label}: the Content-Security-Policy is not R39's")
        if response.values("x-content-type-options") != [NOSNIFF]:
            problems.append(f"{step.label}: X-Content-Type-Options is not nosniff")
        if not hsts_holds(response.values("strict-transport-security")):
            problems.append(f"{step.label}: no single HSTS header of at least one year")
    return problems


def hsts_holds(values: Sequence[str]) -> bool:
    """One ``Strict-Transport-Security`` whose ``max-age`` is at least a year."""
    if len(values) != 1:
        return False
    for directive in values[0].split(";"):
        name, _, value = directive.strip().partition("=")
        if name.lower() == "max-age":
            return re.fullmatch(r"[0-9]{1,18}", value) is not None and (
                int(value) >= HSTS_MIN_MAX_AGE
            )
    return False


def judge_fonts(record: Walk, expected: Mapping[str, str]) -> list[str]:
    """L6: each font fetched through the URL has the repository file's SHA-256."""
    problems = []
    if set(expected) != set(FONT_NAMES):
        problems.append("the repository's font digests are not both available")
    for name in FONT_NAMES:
        response = record.response(f"GET font {name}")
        if response is None or response.status != 200:
            problems.append(f"font {name} was not served")
        elif hashlib.sha256(response.body).hexdigest() != expected.get(name):
            problems.append(f"font {name} differs from the repository's file")
    return problems


def judge_origin_lock(
    direct_get: int | None,
    direct_post: int | None,
    url_config: Mapping[str, Any] | None,
    policy_answer: Mapping[str, Any] | None,
    distribution_arn: str | None,
) -> list[str]:
    """L3: the Function URL refuses unsigned requests and admits CloudFront for this
    distribution only. ``None`` for a status means no HTTP answer at all."""
    problems = []
    for method, status in (("GET", direct_get), ("POST", direct_post)):
        if status is None:
            problems.append(f"a direct unsigned {method} got no HTTP answer")
        elif status != 403:
            problems.append(f"a direct unsigned {method} answered {status}, not 403")
    if url_config is None:
        problems.append("the Function URL configuration is missing")
    elif url_config.get("AuthType") != "AWS_IAM":
        auth_type = url_config.get("AuthType")
        shown = repr(auth_type) if auth_type in AUTH_TYPES_SHOWN else "an unexpected value"
        problems.append(f"the Function URL's AuthType is {shown}")
    if not isinstance(distribution_arn, str) or not distribution_arn.startswith("arn:"):
        problems.append("the distribution ARN is missing")
        distribution_arn = None
    statements = _policy_statements(policy_answer)
    if statements is None:
        problems.append("the function's resource policy is missing or unreadable")
        return problems
    if len(statements) != 2:
        problems.append(f"the resource policy has {len(statements)} statements, not 2")
    actions: list[str] = []
    for number, statement in enumerate(statements, 1):
        if statement.get("Effect") != "Allow":
            problems.append(f"policy statement {number} is not an Allow")
        if _principal_services(statement.get("Principal")) != [CLOUDFRONT_PRINCIPAL]:
            problems.append(f"policy statement {number} is not for {CLOUDFRONT_PRINCIPAL} alone")
        if distribution_arn is None or _source_arns(statement) != [distribution_arn]:
            problems.append(
                f"policy statement {number} is not conditioned on this distribution's ARN alone"
            )
        if _other_source_arn_operators(statement):
            problems.append(
                f"policy statement {number} names aws:SourceArn under an operator other than "
                f"{', '.join(sorted(SOURCE_ARN_OPERATORS))}"
            )
        action = statement.get("Action")
        actions += [action] if isinstance(action, str) else ["<not one action>"]
    if sorted(actions) != sorted(POLICY_ACTIONS):
        problems.append(
            f"the resource policy allows actions other than exactly {sorted(POLICY_ACTIONS)}"
        )
    return problems


def _policy_statements(answer: Mapping[str, Any] | None) -> list[dict[str, Any]] | None:
    """``get-policy`` returns the policy as a JSON string inside ``Policy``."""
    if answer is None or not isinstance(answer.get("Policy"), str):
        return None
    try:
        policy = json.loads(answer["Policy"])
    except ValueError:
        return None
    statements = policy.get("Statement") if isinstance(policy, dict) else None
    if isinstance(statements, dict):
        statements = [statements]
    if not isinstance(statements, list) or not all(isinstance(s, dict) for s in statements):
        return None
    return statements


def _principal_services(principal: Any) -> list[str]:
    """The principal's services; anything else (``*``, an account) makes it not one service."""
    if not isinstance(principal, dict) or set(principal) != {"Service"}:
        return ["<not a service principal>"]
    service = principal["Service"]
    services = [service] if isinstance(service, str) else service
    if not isinstance(services, list) or not all(isinstance(s, str) for s in services):
        return ["<not a service principal>"]
    return services


#: The only condition operators under which an ``aws:SourceArn`` value pins the
#: statement to that ARN. Negated (``…Not…``), ``…IfExists`` and set
#: (``ForAnyValue:``/``ForAllValues:``) forms admit other callers (BUG-17).
SOURCE_ARN_OPERATORS: Final = frozenset({"ArnLike", "ArnEquals", "StringEquals"})


def _names_source_arn(keys: object) -> bool:
    return isinstance(keys, dict) and any(str(k).lower() == "aws:sourcearn" for k in keys)


def _other_source_arn_operators(statement: Mapping[str, Any]) -> bool:
    """Whether any operator outside :data:`SOURCE_ARN_OPERATORS` names ``aws:SourceArn``."""
    conditions = statement.get("Condition")
    if not isinstance(conditions, dict):
        return False
    return any(
        operator not in SOURCE_ARN_OPERATORS and _names_source_arn(keys)
        for operator, keys in conditions.items()
    )


def _source_arns(statement: Mapping[str, Any]) -> list[str]:
    """Every value ``ArnLike``, ``ArnEquals`` or ``StringEquals`` gives ``aws:SourceArn``."""
    conditions = statement.get("Condition")
    found: list[str] = []
    if not isinstance(conditions, dict):
        return found
    for operator, keys in conditions.items():
        if operator not in SOURCE_ARN_OPERATORS or not isinstance(keys, dict):
            continue
        for key, value in keys.items():
            if str(key).lower() == "aws:sourcearn":
                found += [str(v) for v in value] if isinstance(value, list) else [str(value)]
    return found


def judge_provider_lock(
    configuration: Mapping[str, Any] | None, execution_role_arn: str | None
) -> list[str]:
    """L4: exactly the one environment key, and the bootstrap's execution role."""
    if configuration is None:
        return ["the function's configuration is missing"]
    problems = []
    environment = configuration.get("Environment")
    variables = environment.get("Variables") if isinstance(environment, dict) else None
    keys = sorted(variables) if isinstance(variables, dict) else None
    if keys != sorted(ENVIRONMENT_KEYS):
        shown = "None" if keys is None else f"not exactly {sorted(ENVIRONMENT_KEYS)}"
        problems.append(f"the function's environment keys are {shown}")
    if not execution_role_arn or configuration.get("Role") != execution_role_arn:
        problems.append("the function's role is not the bootstrap's execution role")
    return problems


def judge_ceilings(
    concurrency: Mapping[str, Any] | None,
    table: Mapping[str, Any] | None,
    ttl: Mapping[str, Any] | None,
    log_groups: Mapping[str, Any] | None,
    configured: Mapping[str, Any] | None,
    log_group_name: str | None,
) -> list[str]:
    """L5: reserved concurrency, the table's maxima and TTL, and log retention, as applied."""
    problems = []
    if configured is None:
        return ["the applied configuration is missing"]
    wanted_concurrency = configured.get("reserved_concurrency")
    reserved = None if concurrency is None else concurrency.get("ReservedConcurrentExecutions")
    if not isinstance(reserved, int) or isinstance(reserved, bool) or not 1 <= reserved <= 10:
        problems.append(
            f"reserved concurrency is {_shown_number(reserved)}, not a whole number from 1 to 10"
        )
    elif reserved != wanted_concurrency:
        problems.append(
            f"reserved concurrency is {_shown_number(reserved)}, "
            f"configured {_shown_number(wanted_concurrency)}"
        )
    description = None if table is None else table.get("Table")
    throughput = description.get("OnDemandThroughput") if isinstance(description, dict) else None
    for field_name, variable in (
        ("MaxReadRequestUnits", "max_read_request_units"),
        ("MaxWriteRequestUnits", "max_write_request_units"),
    ):
        value = throughput.get(field_name) if isinstance(throughput, dict) else None
        if not _whole(value) or value != configured.get(variable):
            problems.append(
                f"the table's {field_name} is {_shown_number(value)}, "
                f"configured {_shown_number(configured.get(variable))}"
            )
    status = None if ttl is None else ttl.get("TimeToLiveDescription")
    if not isinstance(status, dict) or status.get("TimeToLiveStatus") != "ENABLED":
        problems.append("the table's TTL is not ENABLED")
    elif status.get("AttributeName") != TTL_ATTRIBUTE:
        problems.append(f"the table's TTL attribute is not {TTL_ATTRIBUTE}")
    groups = None if log_groups is None else log_groups.get("logGroups")
    matching = [
        group
        for group in (groups if isinstance(groups, list) else [])
        if isinstance(group, dict) and group.get("logGroupName") == log_group_name
    ]
    retention = matching[0].get("retentionInDays") if len(matching) == 1 else None
    if not _whole(retention) or retention != configured.get("log_retention_days"):
        problems.append(
            f"the log group's retention is {_shown_number(retention)}, "
            f"configured {_shown_number(configured.get('log_retention_days'))}"
        )
    return problems


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def configured_values(variables: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The applied plan's variables (``{"name": {"value": ...}}``) as plain values."""
    if variables is None:
        return None
    values: dict[str, Any] = {}
    for name, entry in variables.items():
        if isinstance(entry, dict) and "value" in entry:
            value = entry["value"]
            # Terraform numbers arrive as JSON numbers; whole ones compare as int.
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            values[str(name)] = value
    return values


def output_value(outputs: Mapping[str, Any] | None, name: str) -> str | None:
    """A string output of ``terraform output -json``, or ``None``."""
    entry = None if outputs is None else outputs.get(name)
    value = entry.get("value") if isinstance(entry, dict) else None
    return value if isinstance(value, str) else None


_HOSTNAME = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.])+[a-z0-9-]{1,63}")


def shown_hostname(domain: str | None) -> str:
    """The configured hostname as printed: only when it has a hostname's shape."""
    if not domain:
        return "none"
    return domain if len(domain) <= 253 and _HOSTNAME.fullmatch(domain) else "(malformed)"


def judge_custom_domain(
    configured_domain: str | None, custom_url: str | None, dns_pending: bool
) -> list[str]:
    """L7's premise: a configured hostname is either checked or declared pending."""
    domain = configured_domain or ""
    if dns_pending and custom_url is not None:
        return ["both a custom-domain URL and custom_domain_dns_pending were given"]
    if not domain:
        if custom_url is not None:
            return ["a custom-domain URL was given but no custom hostname is configured"]
        return []
    if custom_url is None and not dns_pending:
        return [
            f"the custom hostname {shown_hostname(domain)} is configured "
            "but was neither checked nor pending"
        ]
    if custom_url is not None and custom_url.rstrip("/") != f"https://{domain}":
        return [f"the custom-domain URL is not https://{shown_hostname(domain)}"]
    return []


# --- Running it -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    check: str
    target: str
    problems: list[str]

    def line(self) -> str:
        if not self.problems:
            return f"PASS {self.check} ({self.target})"
        return f"FAIL {self.check} ({self.target}): " + "; ".join(self.problems)


def repository_font_digests(directory: Path = FONT_DIR) -> dict[str, str]:
    digests = {}
    for name in FONT_NAMES:
        path = directory / name
        if path.is_file():
            digests[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def load_evidence(directory: Path) -> dict[str, dict[str, Any] | None]:
    """Each expected document parsed as a JSON object, or ``None`` when it is not one."""
    evidence: dict[str, dict[str, Any] | None] = {}
    for name in EVIDENCE_FILES:
        try:
            value = json.loads((directory / name).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            value = None
        evidence[name] = value if isinstance(value, dict) else None
    return evidence


def public_checks(target: str, transport: Transport, fonts: Mapping[str, str]) -> list[Outcome]:
    """L1, L2 and L6 against one public base URL."""
    record = walk(transport)
    return [
        Outcome("L1 walkthrough", target, judge_walkthrough(record)),
        Outcome("L2 never cached", target, judge_never_cached(record)),
        Outcome(
            "L6 assets and headers", target, judge_fonts(record, fonts) + judge_headers(record)
        ),
    ]


def direct_status(transport: Transport, method: str, path: str) -> int | None:
    """An unsigned request to the origin: its status, or ``None`` for no HTTP answer."""
    try:
        return transport(method, path, b"" if method == "POST" else None, {}).status
    except TransportError:
        return None


def run(
    *,
    distribution_url: str,
    function_url: str,
    evidence: Mapping[str, dict[str, Any] | None],
    custom_url: str | None,
    dns_pending: bool,
    transport_for: Callable[[str], Transport] = https_transport,
    fonts: Mapping[str, str] | None = None,
) -> tuple[list[str], list[Outcome]]:
    """Every check; returns the preamble lines and the outcomes, in output order."""
    digests = repository_font_digests() if fonts is None else fonts
    outputs = evidence.get("outputs.json")
    configured = configured_values(evidence.get("variables.json"))
    domain = None if configured is None else configured.get("custom_domain")
    domain = domain if isinstance(domain, str) else None
    preamble = []
    if dns_pending:
        preamble.append(
            f"custom hostname NOT CHECKED: {shown_hostname(domain)} - "
            "custom_domain_dns_pending=true (R87 L7)"
        )
    outcomes = public_checks(distribution_url, transport_for(distribution_url), digests)
    origin = transport_for(function_url)
    outcomes.append(
        Outcome(
            "L3 origin lock",
            "Function URL",
            judge_origin_lock(
                direct_status(origin, "GET", "/"),
                direct_status(origin, "POST", "/api/sessions"),
                evidence.get("function-url-config.json"),
                evidence.get("function-policy.json"),
                output_value(outputs, "distribution_arn"),
            ),
        )
    )
    outcomes.append(
        Outcome(
            "L4 provider lock",
            "function",
            judge_provider_lock(
                evidence.get("function-configuration.json"),
                None if configured is None else configured.get("execution_role_arn"),
            ),
        )
    )
    outcomes.append(
        Outcome(
            "L5 ceilings",
            "function, table, log group",
            judge_ceilings(
                evidence.get("function-concurrency.json"),
                evidence.get("table.json"),
                evidence.get("table-ttl.json"),
                evidence.get("log-groups.json"),
                configured,
                output_value(outputs, "log_group_name"),
            ),
        )
    )
    premise = judge_custom_domain(domain, custom_url, dns_pending)
    if premise:
        outcomes.append(Outcome("L7 custom hostname", shown_hostname(domain), premise))
    elif custom_url is not None:
        for outcome in public_checks(custom_url, transport_for(custom_url), digests):
            outcomes.append(Outcome(f"L7 {outcome.check}", outcome.target, outcome.problems))
    return preamble, outcomes


def _https_base(value: str) -> str:
    """argparse type: an ``https://host`` base URL with nothing after the host but ``/``."""
    host = value.removeprefix("https://").rstrip("/")
    if not value.startswith("https://") or not host or not all(
        c.isalnum() or c in ".-" for c in host
    ):
        raise argparse.ArgumentTypeError("must be https://<host>")
    return f"https://{host}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The hosted demo's live smoke check (R87).")
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--distribution-url", type=_https_base, required=True)
    parser.add_argument("--function-url", type=_https_base, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--custom-domain-url", type=_https_base)
    group.add_argument("--custom-domain-dns-pending", action="store_true")
    arguments = parser.parse_args(argv)
    preamble, outcomes = run(
        distribution_url=arguments.distribution_url,
        function_url=arguments.function_url,
        evidence=load_evidence(arguments.evidence_dir),
        custom_url=arguments.custom_domain_url,
        dns_pending=arguments.custom_domain_dns_pending,
    )
    for line in preamble:
        print(line)
    for outcome in outcomes:
        print(outcome.line())
    failed = [outcome.check for outcome in outcomes if outcome.problems]
    if failed:
        print(f"smoke: FAILED {', '.join(failed)}")
        return 1
    print(f"smoke: all {len(outcomes)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
