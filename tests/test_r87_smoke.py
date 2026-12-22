"""R87 (AC31): the live smoke check's judgements, and the walkthrough run in-process.

``hosting/smoke.py`` runs against a real deployment only in the deploy
workflow (AC32, AC37). Everything it decides is decided here first: each
judgement is driven with the answers of a compliant deployment and with
answers that are wrong in exactly one way, and the walkthrough itself runs
against the hosted app over the DynamoDB double — through ``TestClient`` and
through the real Lambda entry module — behind a stand-in edge
(``tests/smoke_helpers.py``) that refuses a POST whose signed-payload digest
is wrong and reports ``X-Cache`` as CloudFront would.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import http.server
import importlib
import io
import json
import re
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from draftsmith.deliverables.bundle import ZIP_ENTRY_ORDER
from draftsmith.web import dynamo, hosted
from draftsmith.web.app import CONTENT_SECURITY_POLICY, create_app
from draftsmith.web.provider import DEMO_DISCLOSURE, DemoLLMClient
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import InMemoryDynamoClient
from .hosted_helpers import (
    HOSTED_ENVIRON,
    HOSTING_DIR,
    REPO_ROOT,
    STATIC_DIR,
    entry_module,
    hosted_app,
)
from .smoke_helpers import (
    DISTRIBUTION_ARN,
    EXECUTION_ROLE_ARN,
    LOG_GROUP,
    Edge,
    app_origin,
    evidence,
    lambda_origin,
    policy_statement,
    refusing_origin,
)

SMOKE = HOSTING_DIR / "smoke.py"
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.fixture()
def smoke(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """``hosting/smoke.py`` under its own name (``hosting/`` is not a package)."""
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("smoke")
    assert Path(str(module.__file__)).resolve() == SMOKE.resolve()
    yield module


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


@pytest.fixture()
def double() -> Iterator[InMemoryDynamoClient]:
    client = InMemoryDynamoClient()
    yield client
    assert client.unmodelled == [], client.unmodelled


def edge_over_app(smoke: ModuleType, client: InMemoryDynamoClient, **knobs: Any) -> Edge:
    return Edge(smoke, app_origin(smoke, hosted_app(client)), **knobs)


def good_walk(smoke: ModuleType, **knobs: Any) -> Any:
    return smoke.walk(edge_over_app(smoke, InMemoryDynamoClient(), **knobs))


def judge_public(smoke: ModuleType, record: Any) -> dict[str, list[str]]:
    return {
        "L1": smoke.judge_walkthrough(record),
        "L2": smoke.judge_never_cached(record),
        "L6": smoke.judge_fonts(record, smoke.repository_font_digests())
        + smoke.judge_headers(record),
    }


# --- The script as R87 describes it -----------------------------------------------------------


def imported_tops(source: str) -> set[str]:
    tops = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            tops |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                tops.add(".")
            tops.add((node.module or "").split(".")[0])
    return tops


def non_stdlib(source: str) -> set[str]:
    return {top for top in imported_tops(source) if top not in sys.stdlib_module_names}


class TestTheScriptR87:
    def test_r87_standard_library_only(self) -> None:
        tops = imported_tops(SMOKE.read_text(encoding="utf-8"))
        assert {"urllib", "ssl", "json"} <= tops, "the scan found the script's imports"
        assert non_stdlib(SMOKE.read_text(encoding="utf-8")) == set()

    @pytest.mark.parametrize(
        "line", ["import requests", "from draftsmith.web import hosted", "from . import x"]
    )
    def test_r87_control_the_scan_sees_a_non_standard_import(self, line: str) -> None:
        assert non_stdlib(SMOKE.read_text(encoding="utf-8") + "\n" + line + "\n") != set()

    def test_r87_each_expected_string_is_the_packages_constant(self, smoke: ModuleType) -> None:
        """R87: the literals are "each pinned to the package's constant by an
        offline test" — this one."""
        assert smoke.HOSTED_POSTURE == hosted.HOSTED_POSTURE_ELEMENT
        assert smoke.LOCALHOST_SENTENCE in hosted.LOCALHOST_POSTURE_ELEMENT
        assert smoke.LOCALHOST_SENTENCE not in hosted.HOSTED_POSTURE_ELEMENT
        assert smoke.CONTENT_SECURITY_POLICY == CONTENT_SECURITY_POLICY
        assert smoke.DEMO_DISCLOSURE == DEMO_DISCLOSURE
        assert smoke.TTL_ATTRIBUTE == dynamo.TTL_ATTRIBUTE
        assert {hosted.TABLE_ENV} == smoke.ENVIRONMENT_KEYS
        assert set(ZIP_ENTRY_ORDER) == smoke.TERRAFORM_FILES and len(ZIP_ENTRY_ORDER) == 3
        assert hosted.cache_control("/api/sessions", 200) == smoke.NO_STORE
        assert set(smoke.FONT_NAMES) == {p.name for p in (STATIC_DIR / "fonts").glob("*.woff2")}
        assert (STATIC_DIR / smoke.CONTROL_PATH.removeprefix("/static/")).is_file()
        assert smoke.CONTROL_TRIES == 5
        assert {"lambda:InvokeFunctionUrl", "lambda:InvokeFunction"} == smoke.POLICY_ACTIONS

    def test_r66_the_header_is_the_one_the_page_sends(self, smoke: ModuleType) -> None:
        script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        assert f'"{smoke.SIGNED_PAYLOAD_HEADER}"' in script.lower()

    def test_r87_the_answers_are_valid_interview_answers(self, smoke: ModuleType) -> None:
        assert len(smoke.ANSWERS) == 3
        assert all(0 < len(answer) <= 4000 for answer in smoke.ANSWERS)


# --- AC31: the walkthrough in-process -------------------------------------------------------


class TestWalkthroughInProcessAC31:
    def test_ac31_l1_l2_l6_pass_against_the_hosted_app(
        self, smoke: ModuleType, double: InMemoryDynamoClient
    ) -> None:
        record = smoke.walk(edge_over_app(smoke, double))
        assert record.aborted is None
        assert judge_public(smoke, record) == {"L1": [], "L2": [], "L6": []}
        assert len(double.items) == 1, "one session was made"

    def test_ac31_and_through_the_lambda_entry_module_as_function_url_events(
        self, smoke: ModuleType, entry: ModuleType, double: InMemoryDynamoClient
    ) -> None:
        origin = lambda_origin(smoke, entry, double, HOSTED_ENVIRON)
        record = smoke.walk(Edge(smoke, origin))
        assert record.aborted is None
        assert judge_public(smoke, record) == {"L1": [], "L2": [], "L6": []}

    def test_ac31_the_walk_covers_every_step_r87_names(self, smoke: ModuleType) -> None:
        record = good_walk(smoke)
        labels = [step.label for step in record.steps]
        for expected in (
            "GET /",
            "POST /api/sessions",
            "POST .../messages (answer 1)",
            "POST .../messages (answer 3)",
            "POST .../select",
            "GET architecture.md before generation",
            "POST .../deliverables",
            "GET architecture.md",
            "GET cost-estimate.md",
            "GET terraform.zip",
        ):
            assert expected in labels, expected
        assert [after for after, _, _ in record.stage_reads] == [
            "create",
            "answer 1",
            "answer 2",
            "answer 3",
            "select",
            "generate",
        ]
        assert record.control == ["Miss from cloudfront", "Hit from cloudfront"]

    def test_r66_every_post_carries_the_digest_of_its_exact_body(self, smoke: ModuleType) -> None:
        edge = edge_over_app(smoke, InMemoryDynamoClient())
        smoke.walk(edge)
        posts = [(body, headers) for method, _, body, headers in edge.requests if method == "POST"]
        assert len(posts) == 6
        for body, headers in posts:
            assert body is not None
            assert headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest()
        empty = [headers for body, headers in posts if body == b""]
        assert len(empty) == 2, "create and generate carry no body"
        assert all(h["x-amz-content-sha256"] == EMPTY_SHA256 for h in empty)
        assert all("Content-Type" not in h for h in empty)
        assert all(
            headers.get("Content-Type") == "application/json" for body, headers in posts if body
        )
        gets = [headers for method, _, _, headers in edge.requests if method == "GET"]
        assert gets and all("x-amz-content-sha256" not in h for h in gets)

    def test_r66_control_a_wrong_digest_is_refused_at_the_edge_and_fails_l1(
        self, smoke: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = smoke.post_headers
        monkeypatch.setattr(smoke, "post_headers", lambda body: real(body + b" "))
        problems = smoke.judge_walkthrough(good_walk(smoke))
        assert "POST /api/sessions answered 403, not 201" in problems


# --- L1 -------------------------------------------------------------------------------------


def replace_step(record: Any, label: str, **changes: Any) -> Any:
    for index, step in enumerate(record.steps):
        if step.label == label:
            response = step.response
            new = type(response)(
                changes.get("status", response.status),
                changes.get("headers", response.headers),
                changes.get("body", response.body),
            )
            record.steps[index] = type(step)(
                step.label, step.path_kind, new, step.expect_status, step.expect_stage
            )
            return record
    raise AssertionError(label)


def corrupt_zip() -> bytes:
    """The right three names, with one member's compressed data overwritten."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ZIP_ENTRY_ORDER:
            archive.writestr(name, "resource text " * 50)
        offset = archive.infolist()[0].header_offset
    body = bytearray(buffer.getvalue())
    data = offset + 30 + len(ZIP_ENTRY_ORDER[0])
    body[data : data + 8] = b"\xff" * 8
    return bytes(body)


def zip_of(names: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return buffer.getvalue()


L1_BREAKS = {
    "page-500": ("GET /", {"status": 500}, "GET / answered 500, not 200"),
    "page-without-banner": ("GET /", {"body": b"<html></html>"}, "hosted banner exactly once"),
    "page-with-two-banners": (
        "GET /",
        {"body": b"<html>" + hosted.HOSTED_POSTURE_ELEMENT.encode() * 2 + b"</html>"},
        "hosted banner exactly once",
    ),
    "create-500": ("POST /api/sessions", {"status": 500}, "answered 500, not 201"),
    "answer-wrong-stage": (
        "POST .../messages (answer 3)",
        {"body": b'{"stage": "INTERVIEW"}'},
        "left the session in INTERVIEW, not SELECTION",
    ),
    "select-409": ("POST .../select", {"status": 409}, "answered 409, not 200"),
    "not-ready": (
        "POST .../deliverables",
        {"body": b'{"stage": "COMPLETE", "deliverables_ready": false}'},
        "did not report deliverables_ready: true",
    ),
    "download-404": (
        "GET cost-estimate.md",
        {"status": 404},
        "cost-estimate.md was not downloaded",
    ),
    "zip-not-a-zip": ("GET terraform.zip", {"body": b"PK no"}, "terraform.zip does not unpack"),
    "zip-corrupt-data": (
        "GET terraform.zip",
        {"body": corrupt_zip()},
        "terraform.zip does not unpack",
    ),
    "zip-extra-file": (
        "GET terraform.zip",
        {"body": zip_of([*ZIP_ENTRY_ORDER, "terraform/extra.tf"])},
        "terraform.zip holds",
    ),
    "zip-missing-file": (
        "GET terraform.zip",
        {"body": zip_of(list(ZIP_ENTRY_ORDER[:2]))},
        "terraform.zip holds",
    ),
    "no-disclosure": (
        "GET architecture.md",
        {"body": b"# Architecture\n"},
        "does not carry the demo disclosure",
    ),
}


class TestL1Walkthrough:
    @pytest.mark.parametrize("case", list(L1_BREAKS))
    def test_ac31_l1_fails_on_each_wrong_answer(self, smoke: ModuleType, case: str) -> None:
        label, changes, reason = L1_BREAKS[case]
        record = replace_step(good_walk(smoke), label, **changes)
        problems = smoke.judge_walkthrough(record)
        assert any(reason in problem for problem in problems), problems

    def test_ac31_l1_a_localhost_mode_app_fails(self, smoke: ModuleType) -> None:
        app = create_app(DemoLLMClient(), InMemorySessionStore())
        record = smoke.walk(Edge(smoke, app_origin(smoke, app)))
        problems = smoke.judge_walkthrough(record)
        assert "GET / carries the localhost banner" in problems
        assert "GET / does not carry the hosted banner exactly once" in problems

    def test_ac31_l1_no_answer_at_all_stops_the_walk_and_fails(self, smoke: ModuleType) -> None:
        def gone(*_: Any) -> Any:
            raise smoke.TransportError("URLError")

        record = smoke.walk(gone)
        assert record.aborted == "GET /: no HTTP answer (URLError)"
        assert "GET / got no answer" in smoke.judge_walkthrough(record)
        assert smoke.judge_never_cached(record) != []
        assert smoke.judge_headers(record) == ["no response was observed"]

    def test_ac31_l1_a_session_id_that_cannot_be_a_path_stops_the_walk(
        self, smoke: ModuleType
    ) -> None:
        edge = edge_over_app(smoke, InMemoryDynamoClient())

        def odd(method: str, path: str, body: bytes | None, headers: Any) -> Any:
            answer = edge(method, path, body, headers)
            if path == "/api/sessions":
                return smoke.Response(201, answer.headers, b'{"session_id": "../../x"}')
            return answer

        record = smoke.walk(odd)
        assert record.aborted == "POST /api/sessions: no usable session id in the answer"
        assert [step.label for step in record.steps] == ["GET /", "POST /api/sessions"]


# --- L2 -------------------------------------------------------------------------------------


class TestL2NeverCached:
    def test_ac31_l2_an_edge_hit_on_an_api_response_fails(self, smoke: ModuleType) -> None:
        problems = smoke.judge_never_cached(good_walk(smoke, api_hit=True))
        assert any("served from the edge cache (Hit from cloudfront)" in p for p in problems)

    def test_ac31_l2_a_missing_no_store_fails(self, smoke: ModuleType) -> None:
        record = good_walk(smoke, header_override={"cache-control": None})
        assert any(
            "Cache-Control is [], not ['no-store']" in p for p in smoke.judge_never_cached(record)
        )

    @pytest.mark.parametrize("value", ["no-cache", "no-store, max-age=0", "public, max-age=300"])
    def test_r87_l2_only_no_store_itself_passes(self, smoke: ModuleType, value: str) -> None:
        record = good_walk(smoke, header_override={"cache-control": [value]})
        assert smoke.judge_never_cached(record) != []

    def test_ac31_l2_a_static_file_that_never_reports_a_hit_fails(self, smoke: ModuleType) -> None:
        record = good_walk(smoke, static_never_hits=True)
        assert record.control == ["Miss from cloudfront"] * 5
        problems = smoke.judge_never_cached(record)
        assert any(
            p.startswith("control: /static/styles.css was never an edge hit") for p in problems
        )

    def test_r87_l2_a_missing_x_cache_is_not_a_miss(self, smoke: ModuleType) -> None:
        """No ``X-Cache`` at all means the answer did not come through the
        edge as observed: it must fail, not count as "not a hit"."""
        problems = smoke.judge_never_cached(good_walk(smoke, no_x_cache=True))
        assert any("no single X-Cache header (0 found)" in p for p in problems)
        assert any(p.startswith("control:") for p in problems)

    @pytest.mark.parametrize(
        ("value", "hit"),
        [
            ("Hit from cloudfront", True),
            ("RefreshHit from cloudfront", True),
            (" hit from cloudfront", True),
            ("Miss from cloudfront", False),
            ("Error from cloudfront", False),
            ("LimitExceeded from cloudfront", False),
            (None, False),
        ],
    )
    def test_r87_what_counts_as_a_hit(
        self, smoke: ModuleType, value: str | None, hit: bool
    ) -> None:
        assert smoke.is_cache_hit(value) is hit

    def test_r87_l2_the_control_takes_at_most_five_tries(self, smoke: ModuleType) -> None:
        assert smoke.judge_cache_control_static_hit(["Miss"] * 4 + ["Hit from cloudfront"]) == []
        assert smoke.judge_cache_control_static_hit(["Miss"] * 5 + ["Hit from cloudfront"]) != []
        assert smoke.judge_cache_control_static_hit([]) != []

    def test_r87_l2_architecture_md_must_be_409_before_and_200_after(
        self, smoke: ModuleType
    ) -> None:
        record = replace_step(good_walk(smoke), "GET architecture.md before generation", status=200)
        assert "architecture.md before generation answered 200, not 409" in (
            smoke.judge_never_cached(record)
        )

    def test_r87_l2_a_stale_session_read_fails(self, smoke: ModuleType) -> None:
        record = good_walk(smoke)
        after, expected, _ = record.stage_reads[3]
        record.stage_reads[3] = (after, expected, "INTERVIEW")
        assert (
            "the session read right after answer 3 showed INTERVIEW, not SELECTION"
            in smoke.judge_never_cached(record)
        )
        record.stage_reads.clear()
        assert "the session was never read back after a step" in smoke.judge_never_cached(record)


# --- L3 -------------------------------------------------------------------------------------


def policy_answer(*statements: dict[str, Any]) -> dict[str, Any]:
    return {"Policy": json.dumps({"Version": "2012-10-17", "Statement": list(statements)})}


URL = policy_statement("lambda:InvokeFunctionUrl")
INVOKE = policy_statement("lambda:InvokeFunction")
OTHER_DISTRIBUTION = DISTRIBUTION_ARN.replace("EDFDVBD6EXAMPLE", "EOTHERDIST0001")

L3_BREAKS: dict[str, tuple[dict[str, Any], str]] = {
    "direct-get-200": ({"direct_get": 200}, "a direct unsigned GET answered 200, not 403"),
    "direct-post-200": ({"direct_post": 200}, "a direct unsigned POST answered 200, not 403"),
    "direct-no-answer": ({"direct_get": None}, "a direct unsigned GET got no HTTP answer"),
    "direct-401": ({"direct_post": 401}, "answered 401, not 403"),
    "auth-type-none": ({"url_config": {"AuthType": "NONE"}}, "AuthType is 'NONE'"),
    "url-config-missing": ({"url_config": None}, "configuration is missing"),
    "principal-star": (
        {"policy": policy_answer(URL, policy_statement("lambda:InvokeFunction", Principal="*"))},
        "is not for cloudfront.amazonaws.com alone",
    ),
    "principal-aws-star": (
        {
            "policy": policy_answer(
                URL, policy_statement("lambda:InvokeFunction", Principal={"AWS": "*"})
            )
        },
        "is not for cloudfront.amazonaws.com alone",
    ),
    "source-arn-not-a-string": (
        {
            "policy": policy_answer(
                URL,
                policy_statement(
                    "lambda:InvokeFunction", Condition={"ArnLike": {"AWS:SourceArn": 5}}
                ),
            )
        },
        "is not conditioned on this distribution's ARN alone",
    ),
    "principal-two-services": (
        {
            "policy": policy_answer(
                URL,
                policy_statement(
                    "lambda:InvokeFunction",
                    Principal={"Service": ["cloudfront.amazonaws.com", "s3.amazonaws.com"]},
                ),
            )
        },
        "is not for cloudfront.amazonaws.com alone",
    ),
    "third-statement": (
        {"policy": policy_answer(URL, INVOKE, policy_statement("lambda:InvokeFunction", Sid="x"))},
        "the resource policy has 3 statements, not 2",
    ),
    "one-statement": (
        {"policy": policy_answer(URL)},
        "the resource policy has 1 statements, not 2",
    ),
    "wrong-source-arn": (
        {
            "policy": policy_answer(
                URL,
                policy_statement(
                    "lambda:InvokeFunction",
                    Condition={"ArnLike": {"AWS:SourceArn": OTHER_DISTRIBUTION}},
                ),
            )
        },
        "is not conditioned on this distribution's ARN alone",
    ),
    "wildcard-source-arn": (
        {
            "policy": policy_answer(
                URL,
                policy_statement(
                    "lambda:InvokeFunction",
                    Condition={"ArnLike": {"AWS:SourceArn": "arn:aws:cloudfront::123456789012:*"}},
                ),
            )
        },
        "is not conditioned on this distribution's ARN alone",
    ),
    "no-condition": (
        {"policy": policy_answer(URL, policy_statement("lambda:InvokeFunction", Condition=None))},
        "is not conditioned on this distribution's ARN alone",
    ),
    "deny": (
        {"policy": policy_answer(URL, policy_statement("lambda:InvokeFunction", Effect="Deny"))},
        "is not an Allow",
    ),
    "wildcard-action": (
        {"policy": policy_answer(URL, policy_statement("lambda:*"))},
        "the resource policy allows",
    ),
    "the-same-action-twice": (
        {"policy": policy_answer(URL, policy_statement("lambda:InvokeFunctionUrl"))},
        "the resource policy allows",
    ),
    "policy-missing": ({"policy": None}, "resource policy is missing or unreadable"),
    "policy-not-json": ({"policy": {"Policy": "{"}}, "resource policy is missing or unreadable"),
    "distribution-arn-missing": ({"distribution_arn": None}, "the distribution ARN is missing"),
}


def judge_l3(smoke: ModuleType, **changes: Any) -> list[str]:
    values: dict[str, Any] = {
        "direct_get": 403,
        "direct_post": 403,
        "url_config": {"AuthType": "AWS_IAM"},
        "policy": policy_answer(URL, INVOKE),
        "distribution_arn": DISTRIBUTION_ARN,
    }
    values.update(changes)
    return list(
        smoke.judge_origin_lock(
            values["direct_get"],
            values["direct_post"],
            values["url_config"],
            values["policy"],
            values["distribution_arn"],
        )
    )


class TestL3OriginLock:
    def test_ac31_l3_passes_a_compliant_function_url(self, smoke: ModuleType) -> None:
        assert judge_l3(smoke) == []
        single = policy_answer(
            URL,
            policy_statement(
                "lambda:InvokeFunction", Principal={"Service": ["cloudfront.amazonaws.com"]}
            ),
        )
        assert judge_l3(smoke, policy=single) == []

    @pytest.mark.parametrize("case", list(L3_BREAKS))
    def test_ac31_l3_fails_on_each_wrong_answer(self, smoke: ModuleType, case: str) -> None:
        changes, reason = L3_BREAKS[case]
        problems = judge_l3(smoke, **changes)
        assert any(reason in problem for problem in problems), problems

    @pytest.mark.parametrize(
        "operator",
        [
            "ArnNotLike",
            "ArnNotEquals",
            "StringNotEquals",
            "ForAnyValue:ArnNotLike",
            "ArnLikeIfExists",
        ],
    )
    def test_bug17_l3_refuses_a_negated_source_arn_condition(
        self, smoke: ModuleType, operator: str
    ) -> None:
        """BUG-17 (fixed in ``fc11019``): a negated or ``IfExists`` operator on
        ``aws:SourceArn`` admits other callers, so it is not "a source-ARN
        condition equal to this distribution's ARN"."""
        negated = policy_statement(
            "lambda:InvokeFunction", Condition={operator: {"AWS:SourceArn": DISTRIBUTION_ARN}}
        )
        assert judge_l3(smoke, policy=policy_answer(URL, negated)) != []

    @pytest.mark.parametrize("operator", ["ArnNotLike", "ArnLikeIfExists", "ForAnyValue:ArnLike"])
    def test_bug17_another_operator_beside_a_correct_arnlike_is_reported(
        self, smoke: ModuleType, operator: str
    ) -> None:
        """fc11019 as its message states it: an operator outside ArnLike,
        ArnEquals and StringEquals naming aws:SourceArn is an L3 problem even
        beside a correct ArnLike. (Conditions are ANDed, so such a statement
        is no wider; R87 does not require this. It is pinned because the fix
        claims it and it keeps the policy L3 accepts to the one shape.)"""
        statement = policy_statement(
            "lambda:InvokeFunction",
            Condition={
                "ArnLike": {"AWS:SourceArn": DISTRIBUTION_ARN},
                operator: {"AWS:SourceArn": OTHER_DISTRIBUTION},
            },
        )
        problems = judge_l3(smoke, policy=policy_answer(URL, statement))
        assert problems == [
            "policy statement 2 names aws:SourceArn under an operator other than "
            "ArnEquals, ArnLike, StringEquals"
        ]

    @pytest.mark.parametrize("operator", ["ArnLike", "ArnEquals", "StringEquals"])
    def test_bug17_control_the_positive_operators_pass(
        self, smoke: ModuleType, operator: str
    ) -> None:
        statement = policy_statement(
            "lambda:InvokeFunction", Condition={operator: {"AWS:SourceArn": DISTRIBUTION_ARN}}
        )
        assert judge_l3(smoke, policy=policy_answer(URL, statement)) == []

    def test_r87_l3_direct_requests_are_unsigned(self, smoke: ModuleType) -> None:
        seen: list[tuple[str, str, Any, dict[str, str]]] = []

        def origin(method: str, path: str, body: bytes | None, headers: Any) -> Any:
            seen.append((method, path, body, dict(headers)))
            return smoke.Response(403, {}, b"")

        assert smoke.direct_status(origin, "GET", "/") == 403
        assert smoke.direct_status(origin, "POST", "/api/sessions") == 403
        assert all(headers == {} for *_, headers in seen)


# --- L4, L5 ---------------------------------------------------------------------------------


L4_BREAKS = {
    "extra-environment-key": (
        {
            "Environment": {
                "Variables": {"DRAFTSMITH_SESSIONS_TABLE": "t", "DRAFTSMITH_PROVIDER": "bedrock"}
            }
        },
        "environment keys are",
    ),
    "no-environment": ({"Environment": None}, "environment keys are None"),
    "other-key": ({"Environment": {"Variables": {"TABLE": "t"}}}, "environment keys are"),
    "other-role": ({"Role": "arn:aws:iam::123456789012:role/admin"}, "is not the bootstrap's"),
}


class TestL4ProviderLock:
    def test_ac31_l4_passes(self, smoke: ModuleType) -> None:
        configuration = evidence()["function-configuration.json"]
        assert smoke.judge_provider_lock(configuration, EXECUTION_ROLE_ARN) == []

    @pytest.mark.parametrize("case", list(L4_BREAKS))
    def test_ac31_l4_fails(self, smoke: ModuleType, case: str) -> None:
        changes, reason = L4_BREAKS[case]
        configuration = {**evidence()["function-configuration.json"], **changes}
        problems = smoke.judge_provider_lock(configuration, EXECUTION_ROLE_ARN)
        assert any(reason in problem for problem in problems), problems

    def test_r87_l4_missing_evidence_fails(self, smoke: ModuleType) -> None:
        assert smoke.judge_provider_lock(None, EXECUTION_ROLE_ARN) != []
        configuration = evidence()["function-configuration.json"]
        assert smoke.judge_provider_lock(configuration, None) != []


def judge_l5(smoke: ModuleType, **overrides: Any) -> list[str]:
    documents = evidence(**overrides)
    return list(
        smoke.judge_ceilings(
            documents["function-concurrency.json"],
            documents["table.json"],
            documents["table-ttl.json"],
            documents["log-groups.json"],
            smoke.configured_values(documents["variables.json"]),
            LOG_GROUP,
        )
    )


def variables_with(**values: Any) -> dict[str, Any]:
    base = evidence()["variables.json"]
    return {**base, **{name: {"value": value} for name, value in values.items()}}


L5_BREAKS = {
    "concurrency-absent": ({"function-concurrency.json": {}}, "reserved concurrency is None"),
    "concurrency-0": (
        {"function-concurrency.json": {"ReservedConcurrentExecutions": 0}},
        "not a whole number from 1 to 10",
    ),
    "concurrency-11-even-if-configured": (
        {
            "function-concurrency.json": {"ReservedConcurrentExecutions": 11},
            "variables.json": variables_with(reserved_concurrency=11),
        },
        "not a whole number from 1 to 10",
    ),
    "concurrency-not-as-configured": (
        {"function-concurrency.json": {"ReservedConcurrentExecutions": 6}},
        "reserved concurrency is 6, configured 5",
    ),
    "concurrency-a-bool": (
        {"function-concurrency.json": {"ReservedConcurrentExecutions": True}},
        "not a whole number",
    ),
    "maxima-absent": ({"table.json": {"Table": {}}}, "MaxReadRequestUnits is None"),
    "write-maximum-raised": (
        {
            "table.json": {
                "Table": {
                    "OnDemandThroughput": {"MaxReadRequestUnits": 50, "MaxWriteRequestUnits": 100}
                }
            }
        },
        "MaxWriteRequestUnits is 100",
    ),
    "ttl-disabled": (
        {"table-ttl.json": {"TimeToLiveDescription": {"TimeToLiveStatus": "DISABLED"}}},
        "TTL is not ENABLED",
    ),
    "ttl-enabling": (
        {
            "table-ttl.json": {
                "TimeToLiveDescription": {
                    "TimeToLiveStatus": "ENABLING",
                    "AttributeName": "expires_at",
                }
            }
        },
        "TTL is not ENABLED",
    ),
    "ttl-other-attribute": (
        {
            "table-ttl.json": {
                "TimeToLiveDescription": {"TimeToLiveStatus": "ENABLED", "AttributeName": "ttl"}
            }
        },
        "TTL attribute is not expires_at",
    ),
    "no-retention": (
        {"log-groups.json": {"logGroups": [{"logGroupName": LOG_GROUP}]}},
        "retention is None",
    ),
    "retention-not-as-configured": (
        {"log-groups.json": {"logGroups": [{"logGroupName": LOG_GROUP, "retentionInDays": 30}]}},
        "retention is 30, configured 14",
    ),
    "log-group-absent": ({"log-groups.json": {"logGroups": []}}, "retention is None"),
    "another-group-by-prefix-only": (
        {
            "log-groups.json": {
                "logGroups": [{"logGroupName": LOG_GROUP + "-x", "retentionInDays": 14}]
            }
        },
        "retention is None",
    ),
}


class TestL5Ceilings:
    def test_ac31_l5_passes(self, smoke: ModuleType) -> None:
        assert judge_l5(smoke) == []

    @pytest.mark.parametrize("case", list(L5_BREAKS))
    def test_ac31_l5_fails(self, smoke: ModuleType, case: str) -> None:
        overrides, reason = L5_BREAKS[case]
        problems = judge_l5(smoke, **overrides)
        assert any(reason in problem for problem in problems), problems

    def test_r87_l5_missing_configuration_fails(self, smoke: ModuleType) -> None:
        assert smoke.judge_ceilings(None, None, None, None, None, None) == [
            "the applied configuration is missing"
        ]

    def test_r87_whole_numbers_from_terraform_compare_as_integers(self, smoke: ModuleType) -> None:
        values = smoke.configured_values({"a": {"value": 5.0}, "b": {"value": 2.5}, "c": {}})
        assert values == {"a": 5, "b": 2.5} and isinstance(values["a"], int)


# --- L6 -------------------------------------------------------------------------------------


class TestL6AssetsAndHeaders:
    def test_ac31_l6_a_font_with_different_bytes_fails(self, smoke: ModuleType) -> None:
        name = smoke.FONT_NAMES[0]
        record = replace_step(good_walk(smoke), f"GET font {name}", body=b"wOF2 other")
        assert smoke.judge_fonts(record, smoke.repository_font_digests()) == [
            f"font {name} differs from the repository's file"
        ]

    def test_r87_l6_the_digests_are_the_repository_files(self, smoke: ModuleType) -> None:
        digests = smoke.repository_font_digests()
        for name in smoke.FONT_NAMES:
            expected = hashlib.sha256((STATIC_DIR / "fonts" / name).read_bytes()).hexdigest()
            assert digests[name] == expected
        assert smoke.judge_fonts(good_walk(smoke), {}) != []

    @pytest.mark.parametrize(
        ("override", "reason"),
        [
            ({"content-security-policy": ["default-src 'self'"]}, "is not R39's"),
            ({"content-security-policy": [CONTENT_SECURITY_POLICY + " "]}, "is not R39's"),
            ({"content-security-policy": None}, "is not R39's"),
            (
                {"content-security-policy": [CONTENT_SECURITY_POLICY, CONTENT_SECURITY_POLICY]},
                "is not R39's",
            ),
            ({"x-content-type-options": None}, "is not nosniff"),
            ({"strict-transport-security": None}, "no single HSTS header"),
            ({"strict-transport-security": ["max-age=86400"]}, "no single HSTS header"),
            (
                {"strict-transport-security": ["max-age=31536000", "max-age=31536000"]},
                "no single HSTS header",
            ),
        ],
    )
    def test_ac31_l6_a_changed_header_fails(
        self, smoke: ModuleType, override: dict[str, Any], reason: str
    ) -> None:
        problems = smoke.judge_headers(good_walk(smoke, header_override=override))
        assert problems and all(reason in problem for problem in problems), problems

    @pytest.mark.parametrize(
        ("values", "holds"),
        [
            (["max-age=31536000"], True),
            (["max-age=63072000; includeSubDomains; preload"], True),
            (["includeSubDomains; max-age=31536000"], True),
            (["max-age=31535999"], False),
            (["max-age=abc"], False),
            (["max-age=\u00b2"], False),  # a digit to str.isdigit, not to int()
            (["includeSubDomains"], False),
            ([], False),
        ],
    )
    def test_r87_hsts(self, smoke: ModuleType, values: list[str], holds: bool) -> None:
        assert smoke.hsts_holds(values) is holds


# --- L7, and the run as a whole --------------------------------------------------------------

DOMAIN = "draftsmith.example.com"


class TestL7CustomHostname:
    @pytest.mark.parametrize(
        ("domain", "url", "pending", "ok"),
        [
            (None, None, False, True),
            ("", None, False, True),
            (DOMAIN, f"https://{DOMAIN}", False, True),
            (DOMAIN, f"https://{DOMAIN}/", False, True),
            (DOMAIN, None, True, True),
            (DOMAIN, None, False, False),
            (DOMAIN, "https://other.example.com", False, False),
            (None, f"https://{DOMAIN}", False, False),
            (DOMAIN, f"https://{DOMAIN}", True, False),
        ],
    )
    def test_ac31_l7_a_configured_hostname_is_checked_or_declared_pending(
        self, smoke: ModuleType, domain: str | None, url: str | None, pending: bool, ok: bool
    ) -> None:
        assert (smoke.judge_custom_domain(domain, url, pending) == []) is ok


class Deployment:
    """Transports for one in-process deployment, keyed by base URL."""

    def __init__(self, smoke: ModuleType, **edge_knobs: Any) -> None:
        self.smoke = smoke
        self.client = InMemoryDynamoClient()
        self.edges: dict[str, Edge] = {}
        self.edge_knobs = edge_knobs
        self.origin_status = 403

    def transport_for(self, url: str) -> Any:
        if "lambda-url" in url:
            return refusing_origin(self.smoke, self.origin_status)
        edge = self.edges.get(url)
        if edge is None:
            edge = edge_over_app(self.smoke, self.client, **self.edge_knobs)
            self.edges[url] = edge
        return edge

    def run(self, documents: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        options = {"custom_url": None, "dns_pending": False, **kwargs}
        return self.smoke.run(
            distribution_url="https://d111111abcdef8.cloudfront.net",
            function_url="https://abc.lambda-url.us-east-1.on.aws",
            evidence=evidence() if documents is None else documents,
            transport_for=self.transport_for,
            **options,
        )


def checks(outcomes: list[Any]) -> dict[str, list[str]]:
    return {f"{o.check} @ {o.target}": o.problems for o in outcomes}


class TestTheRunAC31:
    def test_ac31_a_compliant_deployment_passes_every_check(self, smoke: ModuleType) -> None:
        preamble, outcomes = Deployment(smoke).run()
        assert preamble == []
        assert [o.check for o in outcomes] == [
            "L1 walkthrough",
            "L2 never cached",
            "L6 assets and headers",
            "L3 origin lock",
            "L4 provider lock",
            "L5 ceilings",
        ]
        assert all(o.problems == [] for o in outcomes), checks(outcomes)

    def test_ac31_l7_runs_l1_l2_l6_again_against_the_custom_hostname(
        self, smoke: ModuleType
    ) -> None:
        deployment = Deployment(smoke)
        documents = evidence(**{"variables.json": variables_with(custom_domain=DOMAIN)})
        _, outcomes = deployment.run(documents, custom_url=f"https://{DOMAIN}")
        names = [(o.check, o.target) for o in outcomes]
        for check in ("L7 L1 walkthrough", "L7 L2 never cached", "L7 L6 assets and headers"):
            assert (check, f"https://{DOMAIN}") in names
        assert all(o.problems == [] for o in outcomes), checks(outcomes)
        assert f"https://{DOMAIN}" in deployment.edges

    def test_ac31_l7_pending_says_so_first_and_checks_nothing_there(
        self, smoke: ModuleType
    ) -> None:
        deployment = Deployment(smoke)
        documents = evidence(**{"variables.json": variables_with(custom_domain=DOMAIN)})
        preamble, outcomes = deployment.run(documents, dns_pending=True)
        assert preamble == [
            f"custom hostname NOT CHECKED: {DOMAIN} - custom_domain_dns_pending=true (R87 L7)"
        ]
        assert not any(o.check.startswith("L7") for o in outcomes)
        assert list(deployment.edges) == ["https://d111111abcdef8.cloudfront.net"]

    def test_ac31_l7_a_configured_hostname_neither_checked_nor_pending_fails(
        self, smoke: ModuleType
    ) -> None:
        documents = evidence(**{"variables.json": variables_with(custom_domain=DOMAIN)})
        _, outcomes = Deployment(smoke).run(documents)
        (l7,) = [o for o in outcomes if o.check == "L7 custom hostname"]
        assert l7.problems == [
            f"the custom hostname {DOMAIN} is configured but was neither checked nor pending"
        ]

    def test_ac31_l7_a_hostname_that_does_not_answer_fails(self, smoke: ModuleType) -> None:
        deployment = Deployment(smoke)
        documents = evidence(**{"variables.json": variables_with(custom_domain=DOMAIN)})
        real = deployment.transport_for

        def transport_for(url: str) -> Any:
            if DOMAIN in url:

                def unresolved(*_: Any) -> Any:
                    raise smoke.TransportError("URLError")

                return unresolved
            return real(url)

        deployment.transport_for = transport_for  # type: ignore[method-assign]
        _, outcomes = deployment.run(documents, custom_url=f"https://{DOMAIN}")
        failed = {o.check for o in outcomes if o.problems}
        assert {"L7 L1 walkthrough", "L7 L2 never cached", "L7 L6 assets and headers"} <= failed

    @pytest.mark.parametrize(
        ("change", "failed"),
        [
            ({"origin_status": 200}, "L3 origin lock"),
            ({"documents": evidence(**{"function-url-config.json": None})}, "L3 origin lock"),
            ({"documents": evidence(**{"function-configuration.json": None})}, "L4 provider lock"),
            ({"documents": evidence(**{"variables.json": None})}, "L5 ceilings"),
            ({"documents": evidence(**{"outputs.json": None})}, "L3 origin lock"),
            ({"edge": {"api_hit": True}}, "L2 never cached"),
        ],
    )
    def test_r87_missing_evidence_or_a_wrong_answer_fails_its_check(
        self, smoke: ModuleType, change: dict[str, Any], failed: str
    ) -> None:
        deployment = Deployment(smoke, **change.get("edge", {}))
        if "origin_status" in change:
            deployment.origin_status = change["origin_status"]
        _, outcomes = deployment.run(change.get("documents"))
        assert failed in {o.check for o in outcomes if o.problems}


# --- What the output never carries ------------------------------------------------------------


def output_of(smoke: ModuleType, outcomes: list[Any], preamble: list[str]) -> str:
    return "\n".join([*preamble, *(o.line() for o in outcomes)])


def secrets_in(client: InMemoryDynamoClient, smoke: ModuleType) -> list[str]:
    ids = list(client.items)
    assert ids, "the premise: a session was made"
    return [*ids, *smoke.ANSWERS]


FAILING_DEPLOYMENTS = {
    "compliant": {},
    "api-hit": {"api_hit": True},
    "no-store-missing": {"header_override": {"cache-control": None}},
    "headers-missing": {
        "header_override": {"content-security-policy": None, "strict-transport-security": None}
    },
    "static-never-hits": {"static_never_hits": True},
    "no-x-cache": {"no_x_cache": True},
}


class TestNothingSecretIsPrintedR87:
    @pytest.mark.parametrize("case", list(FAILING_DEPLOYMENTS))
    def test_r87_no_session_id_or_answer_reaches_the_output(
        self, smoke: ModuleType, case: str
    ) -> None:
        deployment = Deployment(smoke, **FAILING_DEPLOYMENTS[case])
        preamble, outcomes = deployment.run()
        text = output_of(smoke, outcomes, preamble)
        assert text
        leaked = [secret for secret in secrets_in(deployment.client, smoke) if secret in text]
        assert leaked == []

    def test_r87_control_the_search_would_see_an_id_in_the_output(self, smoke: ModuleType) -> None:
        deployment = Deployment(smoke)
        preamble, outcomes = deployment.run()
        (session_id,) = deployment.client.items
        text = output_of(smoke, outcomes, preamble) + f"\nFAIL x: {session_id}"
        assert [s for s in secrets_in(deployment.client, smoke) if s in text] == [session_id]

    @pytest.mark.parametrize("header", ["cache-control", "x-cache"])
    def test_bug16_an_id_echoed_by_the_deployment_is_not_printed(
        self, smoke: ModuleType, header: str
    ) -> None:
        """BUG-16 (fixed in ``28c8bd1``): a deployment that echoes the session
        id in a header must not get it into the (public) output."""
        deployment = Deployment(smoke)
        edge = deployment.transport_for("https://d111111abcdef8.cloudfront.net")
        inner = edge.origin

        def echo(method: str, path: str, body: bytes | None, headers: Any) -> Any:
            answer = inner(method, path, body, headers)
            found = dict(answer.headers)
            if path.startswith("/api/sessions/"):
                value = f"Hit from cloudfront {path.split('/')[3]}"
                found[header] = [value if header == "x-cache" else f"private, {value}"]
            return smoke.Response(answer.status, found, answer.body)

        edge.origin = echo
        if header == "x-cache":
            edge.no_x_cache = True
        preamble, outcomes = deployment.run()
        text = output_of(smoke, outcomes, preamble)
        assert [s for s in secrets_in(deployment.client, smoke) if s in text] == []


# --- The command line and the HTTPS transport --------------------------------------------------


def write_evidence(directory: Path, documents: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, document in documents.items():
        if document is not None:
            (directory / name).write_text(json.dumps(document), encoding="utf-8")
    return directory


class TestMain:
    ARGS = (
        "--distribution-url",
        "https://d111111abcdef8.cloudfront.net",
        "--function-url",
        "https://abc.lambda-url.us-east-1.on.aws/",
    )

    def run_main(
        self,
        smoke: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *args: str,
        **kw: Any,
    ) -> tuple[int, str]:
        deployment = Deployment(smoke, **kw.get("edge", {}))
        monkeypatch.setattr(
            smoke, "run", functools.partial(smoke.run, transport_for=deployment.transport_for)
        )
        directory = write_evidence(tmp_path / "evidence", kw.get("documents", evidence()))
        out = io.StringIO()
        with redirect_stdout(out):
            code = smoke.main(["--evidence-dir", str(directory), *self.ARGS, *args])
        return code, out.getvalue()

    def test_r87_exit_0_and_one_line_per_check(
        self, smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        code, out = self.run_main(smoke, monkeypatch, tmp_path)
        lines = out.splitlines()
        assert code == 0
        assert [line.split(" (")[0] for line in lines[:-1]] == [
            "PASS L1 walkthrough",
            "PASS L2 never cached",
            "PASS L6 assets and headers",
            "PASS L3 origin lock",
            "PASS L4 provider lock",
            "PASS L5 ceilings",
        ]
        assert lines[-1] == "smoke: all 6 checks passed"

    def test_r87_exit_1_naming_every_failed_check(
        self, smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        documents = evidence(**{"function-configuration.json": None, "table-ttl.json": None})
        code, out = self.run_main(smoke, monkeypatch, tmp_path, documents=documents)
        assert code == 1
        assert out.splitlines()[-1] == "smoke: FAILED L4 provider lock, L5 ceilings"

    def test_r87_pending_is_the_first_line(
        self, smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        documents = evidence(**{"variables.json": variables_with(custom_domain=DOMAIN)})
        code, out = self.run_main(
            smoke, monkeypatch, tmp_path, "--custom-domain-dns-pending", documents=documents
        )
        assert code == 0
        assert out.splitlines()[0].startswith(f"custom hostname NOT CHECKED: {DOMAIN}")

    @pytest.mark.parametrize(
        "args",
        [
            ["--distribution-url", "http://d.example", "--function-url", "https://f.example"],
            ["--distribution-url", "https://d.example/path", "--function-url", "https://f.example"],
            ["--distribution-url", "https://d.example"],
            [
                "--distribution-url",
                "https://d.example",
                "--function-url",
                "https://f.example",
                "--custom-domain-url",
                "https://c.example",
                "--custom-domain-dns-pending",
            ],
        ],
        ids=["http", "path", "no-function-url", "both-custom-flags"],
    )
    def test_r87_usage_errors_exit_2(
        self, smoke: ModuleType, tmp_path: Path, args: list[str]
    ) -> None:
        with pytest.raises(SystemExit) as stopped, redirect_stdout(io.StringIO()):
            smoke.main(["--evidence-dir", str(tmp_path), *args])
        assert stopped.value.code == 2

    def test_r87_missing_or_unreadable_evidence_is_none(
        self, smoke: ModuleType, tmp_path: Path
    ) -> None:
        directory = write_evidence(tmp_path / "e", {"outputs.json": {"a": 1}})
        (directory / "table.json").write_text("{not json", encoding="utf-8")
        (directory / "table-ttl.json").write_text("[1, 2]", encoding="utf-8")
        loaded = smoke.load_evidence(directory)
        assert set(loaded) == set(smoke.EVIDENCE_FILES)
        assert loaded["outputs.json"] == {"a": 1}
        assert loaded["table.json"] is None and loaded["table-ttl.json"] is None
        assert loaded["variables.json"] is None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        if self.path == "/stalls":
            self.send_response(502)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"partial")
            time.sleep(1.0)  # longer than the test's timeout: the rest never comes
            return
        self.send_response(200)
        self.send_header("X-Twice", "a")
        self.send_header("X-Twice", "b")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture()
def loopback() -> Iterator[str]:
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class TestHttpsTransport:
    """The transport's own behaviour, over loopback plain HTTP (it does not
    itself insist on the scheme; ``main`` does)."""

    def test_r87_a_redirect_is_an_answer_not_followed(
        self, smoke: ModuleType, loopback: str
    ) -> None:
        answer = smoke.https_transport(loopback)("GET", "/redirect", None, {})
        assert answer.status == 302 and answer.header("location") == "/elsewhere"

    def test_r87_every_header_value_is_kept(self, smoke: ModuleType, loopback: str) -> None:
        answer = smoke.https_transport(loopback)("GET", "/", None, {})
        assert answer.status == 200 and answer.values("x-twice") == ["a", "b"]
        assert answer.header("x-twice") is None and answer.body == b"ok"

    def test_r87_no_answer_is_a_transport_error_named_by_class_only(
        self, smoke: ModuleType, loopback: str
    ) -> None:
        dead = loopback.rsplit(":", 1)[0] + ":9"
        with pytest.raises(smoke.TransportError) as raised:
            smoke.https_transport(dead)("GET", "/", None, {})
        assert str(raised.value) == "URLError"

    def test_r87_an_error_answer_whose_body_stalls_is_a_transport_error(
        self, smoke: ModuleType, loopback: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A 502 whose body never finishes stops the walk with a named problem;
        it used to leave the script as a traceback naming no failed check."""
        monkeypatch.setattr(smoke, "TIMEOUT_SECONDS", 0.3)
        with pytest.raises(smoke.TransportError) as raised:
            smoke.https_transport(loopback)("GET", "/stalls", None, {})
        assert str(raised.value) == "TimeoutError"

    def test_r87_the_real_transport_verifies_certificates(self, smoke: ModuleType) -> None:
        source = SMOKE.read_text(encoding="utf-8")
        assert "ssl.create_default_context()" in source
        assert not re.search(
            r"CERT_NONE|check_hostname\s*=\s*False|_create_unverified_context", source
        )


# --- The workflow and the script agree --------------------------------------------------------


class TestWorkflowAndScriptAgree:
    def test_r86_r87_the_evidence_the_workflow_writes_is_what_the_script_reads(
        self, smoke: ModuleType
    ) -> None:
        workflow = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        written = set(re.findall(r'> "\$evidence/([a-z0-9.-]+\.json)"', workflow))
        assert written == set(smoke.EVIDENCE_FILES)

    def test_r86_r87_the_workflow_passes_only_flags_the_script_takes(
        self, smoke: ModuleType
    ) -> None:
        workflow = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        step = workflow.split("- name: Live smoke check")[1].split("python hosting/smoke.py")[0]
        passed = set(re.findall(r"(--[a-z-]+)", step))
        source = SMOKE.read_text(encoding="utf-8")
        taken = set(re.findall(r'add_argument\("(--[a-z-]+)"', source))
        assert passed and passed <= taken
        assert {"--evidence-dir", "--distribution-url", "--function-url"} <= passed

    def test_r86_r87_every_name_read_is_one_the_demo_root_declares(self) -> None:
        """The smoke check and the workflow read the applied plan's variables
        and the root's outputs by name; a name the root does not declare would
        make a live check fail on a correct deployment (or skip a value)."""
        declared = demo_root_names()
        script = SMOKE.read_text(encoding="utf-8")
        workflow = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        reads = names_read(script, workflow)
        assert reads["variables"] >= {"reserved_concurrency", "log_retention_days", "custom_domain"}
        assert reads["outputs"] >= {"distribution_arn", "function_url", "distribution_id"}
        assert reads["variables"] <= declared["variables"]
        assert reads["outputs"] <= declared["outputs"]
        assert reads["plan_vars"] == declared["variables"] - {"name_prefix", *TUNABLE}

    def test_control_a_name_the_root_does_not_declare_is_seen(self) -> None:
        script = SMOKE.read_text(encoding="utf-8") + '\nconfigured.get("reserved_concurency")\n'
        workflow = "jq -r '.function_arn.value' x\n"
        reads = names_read(script, workflow)
        declared = demo_root_names()
        assert reads["variables"] - declared["variables"] == {"reserved_concurency"}
        assert reads["outputs"] - declared["outputs"] == {"function_arn"}


#: The demo root's ceilings: left at their defaults by the workflow (R88's table).
TUNABLE = {
    "reserved_concurrency",
    "max_read_request_units",
    "max_write_request_units",
    "log_retention_days",
}


def demo_root_names() -> dict[str, set[str]]:
    root = REPO_ROOT / "infra" / "demo"
    text = "".join(path.read_text(encoding="utf-8") for path in sorted(root.glob("*.tf")))
    return {
        "variables": set(re.findall(r'^variable "([a-z_]+)"', text, flags=re.MULTILINE)),
        "outputs": set(re.findall(r'^output "([a-z_]+)"', text, flags=re.MULTILINE)),
    }


def names_read(script: str, workflow: str) -> dict[str, set[str]]:
    return {
        "variables": set(re.findall(r'configured\.get\(\s*"([a-z_]+)"', script))
        | set(re.findall(r'\(\s*"Max\w+",\s*"([a-z_]+)"\s*\)', script)),
        "outputs": set(re.findall(r'output_value\(outputs, "([a-z_]+)"\)', script))
        | set(re.findall(r"jq -r '\.([a-z_]+)\.value'", workflow)),
        "plan_vars": set(re.findall(r'-var "([a-z_]+)=', workflow)),
    }


# --- BUG-16's fix: only a closed set of deployment values is ever printed ----------------------
#
# 28c8bd1 prints a value received from the deployment only when it is in a
# closed set the script defines (stage names, CloudFront's X-Cache forms, the
# app's two Cache-Control values, AWS_IAM/NONE) or a whole number; anything
# else prints as fixed text. Each field the problem lines can show is given an
# out-of-set value carrying a marker, which must never reach the output; and
# an in-set value, which must (so the field is shown at all, and the absence
# above is not vacuous).

MARK = "0f3c9a5e-71d2-4b8e-9c44-5d1e2a7b6c3f"


def stage_answer(stage: str) -> bytes:
    return json.dumps({"stage": stage, "session_id": MARK}).encode()


def walk_lines(smoke: ModuleType, record: Any) -> list[str]:
    return smoke.judge_walkthrough(record) + smoke.judge_never_cached(record)


def field_stage_after_answer(smoke: ModuleType, value: str) -> list[str]:
    record = replace_step(
        good_walk(smoke), "POST .../messages (answer 3)", body=stage_answer(value)
    )
    return walk_lines(smoke, record)


def field_stage_read(smoke: ModuleType, value: str) -> list[str]:
    record = good_walk(smoke)
    after, expected, _ = record.stage_reads[2]
    record.stage_reads[2] = (after, expected, value)
    return walk_lines(smoke, record)


def field_cache_control(smoke: ModuleType, value: str) -> list[str]:
    return walk_lines(smoke, good_walk(smoke, header_override={"cache-control": [value]}))


def field_x_cache(smoke: ModuleType, value: str) -> list[str]:
    record = good_walk(smoke)
    response = record.response("POST /api/sessions")
    headers = {**response.headers, "x-cache": [value]}
    return walk_lines(smoke, replace_step(record, "POST /api/sessions", headers=headers))


def field_auth_type(smoke: ModuleType, value: str) -> list[str]:
    return judge_l3(smoke, url_config={"AuthType": value})


def field_reserved_concurrency(smoke: ModuleType, value: Any) -> list[str]:
    return judge_l5(smoke, **{"function-concurrency.json": {"ReservedConcurrentExecutions": value}})


def field_read_maximum(smoke: ModuleType, value: Any) -> list[str]:
    table = {
        "Table": {"OnDemandThroughput": {"MaxReadRequestUnits": value, "MaxWriteRequestUnits": 25}}
    }
    return judge_l5(smoke, **{"table.json": table})


def field_retention(smoke: ModuleType, value: Any) -> list[str]:
    groups = {"logGroups": [{"logGroupName": LOG_GROUP, "retentionInDays": value}]}
    return judge_l5(smoke, **{"log-groups.json": groups})


def field_configured_concurrency(smoke: ModuleType, value: Any) -> list[str]:
    return judge_l5(smoke, **{"variables.json": variables_with(reserved_concurrency=value)})


def field_transport_error(smoke: ModuleType, value: str) -> list[str]:
    def broken(*_: Any) -> Any:
        raise smoke.TransportError(value)

    return walk_lines(smoke, smoke.walk(broken))


def field_configured_hostname(smoke: ModuleType, value: str) -> list[str]:
    documents = evidence(**{"variables.json": variables_with(custom_domain=value)})
    preamble, outcomes = Deployment(smoke).run(documents, dns_pending=True)
    _, unchecked = Deployment(smoke).run(documents)
    return [*preamble, *(o.line() for o in outcomes), *(o.line() for o in unchecked)]


#: field -> (its printer, an out-of-set value carrying MARK, an in-set value, the in-set text)
FIELDS: dict[str, tuple[Callable[[ModuleType, Any], list[str]], Any, Any, str]] = {
    "stage after a step": (
        field_stage_after_answer,
        f"INTERVIEW {MARK}",
        "CANDIDATES",
        "CANDIDATES",
    ),
    "stage read back": (field_stage_read, MARK, "DESIGN", "DESIGN"),
    "Cache-Control": (
        field_cache_control,
        f"private, max-age=0, {MARK}",
        hosted.STATIC_CACHE_CONTROL,
        hosted.STATIC_CACHE_CONTROL,
    ),
    "X-Cache": (
        field_x_cache,
        f"Hit from cloudfront {MARK}",
        "RefreshHit from cloudfront",
        "RefreshHit",
    ),
    "AuthType": (field_auth_type, MARK, "NONE", "'NONE'"),
    "reserved concurrency": (field_reserved_concurrency, MARK, 11, "11"),
    "a table maximum": (field_read_maximum, MARK, 51, "51"),
    "log retention": (field_retention, MARK, 30, "30"),
    "a configured value": (field_configured_concurrency, MARK, 6, "configured 6"),
    "transport error": (field_transport_error, f"URLError {MARK}", "URLError", "(URLError)"),
    "configured hostname": (
        field_configured_hostname,
        f"{MARK}.example.com/x",
        "draftsmith.example.com",
        "draftsmith.example.com",
    ),
}


class TestOnlyTheClosedSetIsPrintedBUG16:
    @pytest.mark.parametrize("field", list(FIELDS))
    def test_bug16_an_out_of_set_value_never_appears(self, smoke: ModuleType, field: str) -> None:
        printer, outside, _, _ = FIELDS[field]
        lines = printer(smoke, outside)
        assert lines, "the premise: the value makes the check fail, so a line is printed"
        text = "\n".join(lines)
        assert MARK not in text
        assert str(outside) not in text

    @pytest.mark.parametrize("field", list(FIELDS))
    def test_bug16_control_an_in_set_value_is_shown(self, smoke: ModuleType, field: str) -> None:
        printer, _, inside, shown = FIELDS[field]
        assert shown in "\n".join(printer(smoke, inside))

    @pytest.mark.parametrize(
        "value",
        [
            f"terraform/{MARK}.tf",
            "../../etc/passwd",
        ],
    )
    def test_bug16_zip_member_names_are_not_listed(self, smoke: ModuleType, value: str) -> None:
        body = zip_of([*ZIP_ENTRY_ORDER, value])
        text = "\n".join(smoke.judge_terraform_zip(body))
        assert text and value not in text

    def test_bug16_policy_actions_and_environment_keys_are_not_listed(
        self, smoke: ModuleType
    ) -> None:
        action = policy_statement(f"lambda:{MARK}")
        configuration = {
            **evidence()["function-configuration.json"],
            "Environment": {"Variables": {"DRAFTSMITH_SESSIONS_TABLE": "t", MARK: "x"}},
        }
        lines = judge_l3(smoke, policy=policy_answer(URL, action)) + smoke.judge_provider_lock(
            configuration, EXECUTION_ROLE_ARN
        )
        assert lines and MARK not in "\n".join(lines)

    def test_bug16_the_whole_output_of_a_hostile_deployment(self, smoke: ModuleType) -> None:
        """Every header and stage the walk can see carries the session id."""
        deployment = Deployment(smoke)
        edge = deployment.transport_for("https://d111111abcdef8.cloudfront.net")
        inner = edge.origin

        def hostile(method: str, path: str, body: bytes | None, headers: Any) -> Any:
            answer = inner(method, path, body, headers)
            if not path.startswith("/api/sessions/"):
                return answer
            session = path.split("/")[3]
            found = {name: [f"{v} {session}" for v in vs] for name, vs in answer.headers.items()}
            try:
                document = json.loads(answer.body)
            except ValueError:
                document = None
            if isinstance(document, dict) and "stage" in document:
                document["stage"] = f"{document['stage']}-{session}"
                return smoke.Response(answer.status, found, json.dumps(document).encode())
            return smoke.Response(answer.status, found, answer.body)

        edge.origin = hostile
        edge.no_x_cache = True
        preamble, outcomes = deployment.run()
        text = output_of(smoke, outcomes, preamble)
        assert "FAIL" in text
        (session_id,) = deployment.client.items
        assert session_id not in text
        assert "an unexpected value" in text
