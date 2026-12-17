"""R42: no provider text, credential, or environment value reaches a message.

The increment-4 review ruled this load-bearing (S25): the web layer's 502
handling guarantees only *shape*, so the whole error surface's content hygiene
is decided here. The method is accordingly blunt — plant the same sentinels in
**every** field a provider payload or exception can carry, drive every path that
can raise, and assert none of them survives anywhere on the raised exception.

"Anywhere" is meant literally: the message, the args tuple, `__cause__`,
`__context__`, the whole `repr`, and the formatted traceback.
"""

from __future__ import annotations

import os
import traceback
from typing import Any

import pytest

from draftsmith.adapters import (
    FALLBACK_LABEL,
    MAX_ADAPTER_MESSAGE_CHARS,
    ProviderUnavailableError,
    adapter_message,
    safe_class_name,
)
from draftsmith.adapters import anthropic as anthropic_adapter
from draftsmith.adapters import bedrock as bedrock_adapter
from draftsmith.llm.client import LLMError
from draftsmith.web.provider import ProviderConfigError, build_llm_client

from .test_r40_r41_adapters import BoomError, StubMessagesApi, StubRuntime, a_request

#: Strings that must never appear in anything draftsmith raises. Real shapes,
#: because a test that plants "SECRET" proves less than one that plants a key.
SECRETS: dict[str, str] = {
    "aws_access_key": "AKIAIOSFODNN7EXAMPLE",
    "aws_secret_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "aws_session_token": "FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKEN",
    "anthropic_key": "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "env_assignment": "ANTHROPIC_API_KEY=sk-ant-api03-BBBBBBBBBBBB",
    "auth_header": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
    "prompt_fragment": "You are a senior AWS solutions architect",
    "user_answer": "our production database password is hunter2",
    "request_id": "req-0123456789abcdef-should-not-leak",
    "model_id": "anthropic.claude-3-5-sonnet-20241022-v2:0-LEAKY",
    "account_id": "123456789012",
    "internal_path": "/srv/draftsmith/draftsmith/adapters/bedrock.py",
}

#: Every planted string, plus a few obviously-derived fragments.
NEEDLES: tuple[str, ...] = (
    *SECRETS.values(),
    "AKIA",
    "sk-ant-",
    "hunter2",
    "Bearer ",
)

#: Values planted in the *environment* — the app reads none of them, so none may
#: surface even by accident.
FAKE_ENVIRONMENT: dict[str, str] = {
    "AWS_ACCESS_KEY_ID": SECRETS["aws_access_key"],
    "AWS_SECRET_ACCESS_KEY": SECRETS["aws_secret_key"],
    "AWS_SESSION_TOKEN": SECRETS["aws_session_token"],
    "ANTHROPIC_API_KEY": SECRETS["anthropic_key"],
    "AWS_PROFILE": "leaky-profile-name",
}


def assert_clean(exc: BaseException, *, label: str = "") -> None:
    """Nothing planted survives anywhere on this exception (R42, A-k1)."""
    message = str(exc)
    surfaces = {
        "str": message,
        "repr": repr(exc),
        "args": repr(exc.args),
        "traceback": "".join(traceback.format_exception_only(type(exc), exc)),
        "chain": "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        ),
    }
    for needle in NEEDLES:
        for where, text in surfaces.items():
            assert needle not in text, f"{label}: {needle!r} leaked into {where}"
    # A-k1: no provider exception is reachable from what we raise.
    assert exc.__cause__ is None, f"{label}: __cause__ is set"
    assert exc.__context__ is None, f"{label}: __context__ is set"
    # Shape, too — R36 renders this straight into an HTTP body.
    assert "\n" not in message and "\r" not in message, label
    assert len(message) <= MAX_ADAPTER_MESSAGE_CHARS, (label, len(message))
    assert message == message.strip(), label
    assert all(char.isprintable() or char == " " for char in message), label


def hostile_bedrock_error(**overrides: Any) -> BoomError:
    """A `ClientError`-shaped exception with a secret in every field."""
    payload: dict[str, Any] = {
        "Error": {
            "Code": "ValidationException",
            "Message": (
                f"Malformed input request: {SECRETS['prompt_fragment']}\n"
                f"debug: {SECRETS['aws_secret_key']}\n"
                f"{SECRETS['auth_header']}"
            ),
        },
        "ResponseMetadata": {
            "HTTPStatusCode": 400,
            "RequestId": SECRETS["request_id"],
            "HTTPHeaders": {"authorization": SECRETS["auth_header"]},
        },
        "message": SECRETS["user_answer"],
    }
    payload.update(overrides)
    return BoomError(
        f"An error occurred: {SECRETS['anthropic_key']} at {SECRETS['internal_path']}",
        response=payload,
        operation_name=f"Converse/{SECRETS['model_id']}",
    )


def hostile_anthropic_error() -> BoomError:
    return BoomError(
        f"Error code: 400 - {{'error': {{'message': '{SECRETS['prompt_fragment']}'}}}} "
        f"{SECRETS['env_assignment']}",
        status_code=400,
        request_id=SECRETS["request_id"],
        body={"error": {"message": SECRETS["user_answer"]}},
        response=SECRETS["auth_header"],
    )


class TestAdapterMessageConstruction:
    def test_r42_a_message_is_only_ever_label_summary_status(self) -> None:
        message = adapter_message("Label", "a summary", status=503)
        assert message == "Label: a summary (HTTP 503)"

    #: Secrets whose shape the class-name pattern already rejects.
    NON_IDENTIFIER_SECRETS = sorted(
        value for value in set(SECRETS.values()) if not value.isidentifier()
    )
    #: Secrets that are bare alphanumerics, i.e. valid Python identifiers.
    IDENTIFIER_SECRETS = sorted(
        value for value in set(SECRETS.values()) if value.isidentifier()
    )

    @pytest.mark.parametrize("secret", NON_IDENTIFIER_SECRETS)
    def test_r42_a_secret_class_name_is_replaced_by_the_fallback(self, secret: str) -> None:
        """The one provider-derived token in a message is the exception class
        name; it must pass a class-name pattern that no secret can satisfy."""
        fake = type("X", (Exception,), {})()
        type(fake).__name__ = secret
        assert safe_class_name(fake) == FALLBACK_LABEL

    def test_r42_the_identifier_shaped_secrets_are_the_interesting_case(self) -> None:
        """Guard against the split above going vacuous."""
        assert self.IDENTIFIER_SECRETS, "no identifier-shaped secret is being tested"

    @pytest.mark.parametrize("secret", IDENTIFIER_SECRETS)
    def test_r42_an_identifier_shaped_secret_is_also_rejected(self, secret: str) -> None:
        """BUG-9 (fixed): credentials are identifiers too — an AWS access key id
        is 20 uppercase alphanumerics — so the guard requires an exception
        class name, not merely an identifier."""
        fake = type("X", (Exception,), {})()
        type(fake).__name__ = secret
        assert safe_class_name(fake) == FALLBACK_LABEL

    @pytest.mark.parametrize(
        "name",
        [
            "ClientError",
            "ValidationException",
            "ThrottlingException",
            "NoCredentialsError",
            "NoRegionError",
            "EndpointConnectionError",
            "AccessDeniedException",
            "ServiceQuotaExceededException",
            "APIError",
            "APITimeoutError",
            "RateLimitError",
            "AuthenticationError",
            "InternalServerError",
            "SSLError",
            "KeyError",
            "OSError",
            "UnicodeDecodeError",
        ],
    )
    def test_r42_real_sdk_exception_names_still_survive_the_guard(self, name: str) -> None:
        """The tightened guard must not blind the message to the one useful
        debugging token: every exception class botocore, the Anthropic SDK and
        the standard library actually raise still renders."""
        assert safe_class_name(type(name, (Exception,), {})()) == name

    @pytest.mark.parametrize("name", ["_Private", "A1_b2", "Timeout", "Cancelled", "AKIA1234"])
    def test_r42_an_identifier_that_is_not_an_exception_class_name_is_replaced(
        self, name: str
    ) -> None:
        """The shapes BUG-9 was about: valid identifiers that are not exception
        class names degrade to the fallback rather than being echoed."""
        assert safe_class_name(type(name, (Exception,), {})()) == FALLBACK_LABEL

    @pytest.mark.parametrize(
        "name",
        ["multi\nline", "with space", "a" * 200, "", "  ", "sk-ant-key", "1abc", "a.b"],
    )
    def test_r42_a_non_class_name_label_is_replaced(self, name: str) -> None:
        fake = type("X", (Exception,), {})()
        type(fake).__name__ = name
        assert safe_class_name(fake) == FALLBACK_LABEL

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_r42_every_summary_constant_is_static_text(self, module: Any) -> None:
        """The summaries are the only free text in a message, so they must be
        module constants — not f-strings interpolating anything at runtime."""
        summaries = [
            value
            for name, value in vars(module).items()
            if name.endswith("_SUMMARY") and isinstance(value, str)
        ]
        assert len(summaries) >= 6
        for summary in summaries:
            assert "\n" not in summary
            assert "{" not in summary and "}" not in summary
            assert len(summary) < 150

    def test_r42_the_message_cap_is_below_the_http_layer_cap(self) -> None:
        from draftsmith.web.api import MAX_ERROR_MESSAGE_CHARS

        assert MAX_ADAPTER_MESSAGE_CHARS < MAX_ERROR_MESSAGE_CHARS


class TestHostilePayloadsThroughParse:
    """Every parse failure path, with the payload full of secrets."""

    @staticmethod
    def poisoned_blocks() -> list[dict[str, Any]]:
        return [
            {"text": SECRETS["prompt_fragment"]},
            {"unknown_kind": SECRETS["aws_secret_key"]},
        ]

    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("no output", {"stopReason": SECRETS["anthropic_key"]}),
            (
                "empty content",
                {
                    "output": {"message": {"content": [], "role": SECRETS["auth_header"]}},
                    "stopReason": SECRETS["user_answer"],
                },
            ),
            (
                "only unknown blocks",
                {
                    "output": {"message": {"content": [{"x": SECRETS["aws_secret_key"]}]}},
                    "stopReason": "tool_use",
                },
            ),
            (
                "missing tool input",
                {
                    "output": {
                        "message": {"content": [{"toolUse": {"name": SECRETS["model_id"]}}]}
                    },
                    "stopReason": "tool_use",
                },
            ),
            (
                "missing tool name",
                {
                    "output": {
                        "message": {
                            "content": [{"toolUse": {"input": {"k": SECRETS["user_answer"]}}}]
                        }
                    },
                    "stopReason": "tool_use",
                },
            ),
            (
                "unknown stop reason",
                {
                    "output": {"message": {"content": [{"text": SECRETS["prompt_fragment"]}]}},
                    "stopReason": SECRETS["env_assignment"],
                },
            ),
        ],
    )
    def test_r42_bedrock_parse_failures_leak_nothing(
        self, label: str, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(Exception) as excinfo:
            bedrock_adapter.parse_response(payload)
        assert_clean(excinfo.value, label=f"bedrock/{label}")

    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("no content", {"stop_reason": SECRETS["anthropic_key"]}),
            ("empty content", {"content": [], "stop_reason": SECRETS["auth_header"]}),
            (
                "only unknown blocks",
                {
                    "content": [{"type": "thinking", "thinking": SECRETS["user_answer"]}],
                    "stop_reason": "tool_use",
                },
            ),
            (
                "missing tool input",
                {
                    "content": [{"type": "tool_use", "name": SECRETS["model_id"]}],
                    "stop_reason": "tool_use",
                },
            ),
            (
                "missing tool name",
                {
                    "content": [{"type": "tool_use", "input": {"k": SECRETS["aws_secret_key"]}}],
                    "stop_reason": "tool_use",
                },
            ),
            (
                "unknown stop reason",
                {
                    "content": [{"type": "text", "text": SECRETS["prompt_fragment"]}],
                    "stop_reason": SECRETS["env_assignment"],
                },
            ),
        ],
    )
    def test_r42_anthropic_parse_failures_leak_nothing(
        self, label: str, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(Exception) as excinfo:
            anthropic_adapter.parse_response(payload)
        assert_clean(excinfo.value, label=f"anthropic/{label}")

    def test_r42_an_enormous_payload_does_not_produce_an_enormous_message(self) -> None:
        payload = {
            "output": {"message": {"content": [{"blob": SECRETS["aws_secret_key"] * 5000}]}},
            "stopReason": "tool_use",
        }
        with pytest.raises(Exception) as excinfo:
            bedrock_adapter.parse_response(payload)
        assert_clean(excinfo.value, label="enormous")
        assert len(str(excinfo.value)) < 120

    @pytest.mark.parametrize(
        "payload_text",
        [
            "\x00\x07\x1b[31m control chars",
            "\u202eRTL override",
            "zero\u200bwidth",
            "line\u2028separator\u2029paragraph",
            "🚀" * 500,
            "нормальный текст",
        ],
    )
    def test_r42_unicode_and_control_payloads_leak_nothing(self, payload_text: str) -> None:
        payload = {"content": [{"type": "text", "text": payload_text}], "stop_reason": payload_text}
        with pytest.raises(Exception) as excinfo:
            anthropic_adapter.parse_response(payload)
        message = str(excinfo.value)
        assert payload_text not in message
        assert "\n" not in message
        assert all(char.isprintable() or char == " " for char in message)


class TestHostileExceptionsThroughClassification:
    def test_r42_a_hostile_bedrock_client_error_leaks_nothing(self) -> None:
        error = bedrock_adapter.failure_from_exception(hostile_bedrock_error())
        assert isinstance(error, LLMError)
        assert_clean(error, label="bedrock classify")
        # The classification still worked: a 400 is a rejected request.
        assert "400" in str(error)
        assert "ValidationException" not in str(error), "the provider's code must not be echoed"

    def test_r42_a_hostile_anthropic_error_leaks_nothing(self) -> None:
        error = anthropic_adapter.failure_from_exception(hostile_anthropic_error())
        assert_clean(error, label="anthropic classify")
        assert "400" in str(error)

    @pytest.mark.parametrize("secret", sorted(set(SECRETS.values())))
    def test_r42_a_secret_in_the_error_code_is_never_echoed(self, secret: str) -> None:
        """An unrecognized code selects the generic summary; it is not quoted."""
        error = bedrock_adapter.classify_failure(
            exception_name="ClientError", error_code=secret, status_code=400
        )
        assert_clean(error, label="secret code")

    @pytest.mark.parametrize("secret", sorted(set(SECRETS.values())))
    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_r42_the_production_path_never_echoes_a_secret_class_name(
        self, module: Any, secret: str
    ) -> None:
        """Through `failure_from_exception` — the path `complete` actually uses,
        where `failure_shape` applies `safe_class_name` first."""
        if secret.isidentifier():
            pytest.skip("identifier-shaped names are BUG-9's case, marked separately")
        fake = type("X", (Exception,), {})()
        type(fake).__name__ = secret
        assert_clean(module.failure_from_exception(fake), label=f"production/{module.__name__}")

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_r42_classify_failure_sanitizes_its_own_exception_name(self, module: Any) -> None:
        """BUG-10 (fixed): classify_failure is public and builds the message, so
        the R42 guarantee is a property of the function, not of the call graph
        that happens to sanitize upstream in failure_shape."""
        error = module.classify_failure(
            exception_name=SECRETS["auth_header"], status_code=500
        )
        assert_clean(error, label=f"classify/{module.__name__}")

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    @pytest.mark.parametrize("secret_key", sorted(SECRETS))
    def test_r42_no_secret_survives_classify_failure_as_a_direct_caller(
        self, module: Any, secret_key: str
    ) -> None:
        """Every sentinel, handed straight to the public function the way a
        future third adapter or retry wrapper would."""
        secret = SECRETS[secret_key]
        for status in (None, 401, 429, 400, 500):
            error = module.classify_failure(exception_name=secret, status_code=status)
            assert_clean(error, label=f"classify/{module.__name__}/{secret_key}")
            assert secret not in str(error)

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_r42_classify_failure_still_reports_a_real_exception_name(
        self, module: Any
    ) -> None:
        """The guard is idempotent for the production path: a genuine SDK class
        name still reaches the message."""
        error = module.classify_failure(exception_name="ThrottlingException", status_code=429)
        assert "ThrottlingException" in str(error)

    def test_r42_a_secret_shaped_status_code_cannot_smuggle_text(self) -> None:
        """Only an int reaches the message, so a string status is dropped."""
        exc = BoomError(response={"ResponseMetadata": {"HTTPStatusCode": SECRETS["auth_header"]}})
        assert_clean(bedrock_adapter.failure_from_exception(exc), label="string status")


class TestHostileExceptionsThroughComplete:
    """The full client path: a poisoned SDK exception raised out of `complete`."""

    def test_r42_bedrock_complete_raises_clean(self) -> None:
        client = bedrock_adapter.BedrockClient(
            "m", runtime=StubRuntime(error=hostile_bedrock_error())
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(a_request())
        assert_clean(excinfo.value, label="bedrock complete")

    def test_r42_anthropic_complete_raises_clean(self) -> None:
        client = anthropic_adapter.AnthropicClient(
            "m", messages_api=StubMessagesApi(error=hostile_anthropic_error())
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(a_request())
        assert_clean(excinfo.value, label="anthropic complete")

    def test_r42_a_poisoned_response_body_raises_clean(self) -> None:
        client = bedrock_adapter.BedrockClient(
            "m",
            runtime=StubRuntime(
                result={
                    "output": {"message": {"content": [{"x": SECRETS["aws_secret_key"]}]}},
                    "stopReason": SECRETS["anthropic_key"],
                }
            ),
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(a_request())
        assert_clean(excinfo.value, label="poisoned body")

    def test_r42_the_request_itself_never_leaks_into_a_failure(self) -> None:
        """The prompt and the user's answers are in the request; a failure must
        not echo them back."""
        request = a_request(
            system=SECRETS["prompt_fragment"],
            tool_choice="interview_turn",
        )
        client = bedrock_adapter.BedrockClient("m", runtime=StubRuntime(error=BoomError("plain")))
        with pytest.raises(LLMError) as excinfo:
            client.complete(request)
        assert_clean(excinfo.value, label="request echo")

    @pytest.mark.parametrize(
        "error",
        [
            KeyError(SECRETS["aws_secret_key"]),
            ValueError(SECRETS["anthropic_key"]),
            RuntimeError(SECRETS["auth_header"]),
            OSError(13, SECRETS["internal_path"]),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, SECRETS["user_answer"]),
        ],
    )
    def test_r42_any_exception_type_from_the_sdk_raises_clean(
        self, error: BaseException
    ) -> None:
        for client in (
            bedrock_adapter.BedrockClient("m", runtime=StubRuntime(error=error)),
            anthropic_adapter.AnthropicClient("m", messages_api=StubMessagesApi(error=error)),
        ):
            with pytest.raises(LLMError) as excinfo:
                client.complete(a_request())
            assert_clean(excinfo.value, label=type(error).__name__)


class TestEnvironmentValuesNeverSurface:
    """R42/R43: variable *names* may appear in a message; values never may."""

    @pytest.fixture
    def poisoned_environment(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
        for name, value in FAKE_ENVIRONMENT.items():
            monkeypatch.setenv(name, value)
        return FAKE_ENVIRONMENT

    def test_r42_a_missing_sdk_error_names_the_package_not_the_credentials(
        self, poisoned_environment: dict[str, str]
    ) -> None:
        for builder in (bedrock_adapter.build_runtime, anthropic_adapter.build_messages_api):
            with pytest.raises(ProviderUnavailableError) as excinfo:
                builder()
            assert_clean(excinfo.value, label=builder.__name__)

    @pytest.mark.parametrize("provider", ["bedrock", "anthropic"])
    def test_r43_startup_failures_never_echo_an_environment_value(
        self, provider: str, poisoned_environment: dict[str, str]
    ) -> None:
        environ = dict(os.environ, DRAFTSMITH_PROVIDER=provider, DRAFTSMITH_MODEL="model-x")
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client(environ)
        assert_clean(excinfo.value, label=f"startup/{provider}")
        assert provider in str(excinfo.value)

    def test_r43_a_secret_valued_provider_variable_is_not_echoed(self) -> None:
        for secret in set(SECRETS.values()):
            with pytest.raises(ProviderConfigError) as excinfo:
                build_llm_client({"DRAFTSMITH_PROVIDER": secret})
            assert_clean(excinfo.value, label="provider value")

    def test_r43_a_secret_valued_model_id_is_not_echoed(self) -> None:
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client(
                {
                    "DRAFTSMITH_PROVIDER": "bedrock",
                    "DRAFTSMITH_MODEL": SECRETS["aws_secret_key"],
                }
            )
        assert_clean(excinfo.value, label="model id")

    def test_r43_a_secret_valued_region_is_not_echoed(self) -> None:
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client(
                {
                    "DRAFTSMITH_PROVIDER": "bedrock",
                    "DRAFTSMITH_MODEL": "m",
                    "AWS_REGION": SECRETS["auth_header"],
                }
            )
        assert_clean(excinfo.value, label="region")

    def test_r42_the_variable_name_may_appear_but_never_its_value(self) -> None:
        """The useful half of the contract: a startup error has to be
        actionable, so it names what is missing."""
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({"DRAFTSMITH_PROVIDER": "bedrock"})
        message = str(excinfo.value)
        assert "DRAFTSMITH_MODEL" in message
        assert_clean(excinfo.value, label="names the variable")


class TestNoTracebackChainAK1:
    """A-k1: `raise ... from None` is not enough — `__context__` survives it."""

    def test_a_k1_raising_inside_a_handler_would_have_leaked(self) -> None:
        """Demonstrates what the adapters avoid, so the property below is not
        mistaken for something Python gives for free."""

        def naive() -> None:
            try:
                raise BoomError(SECRETS["aws_secret_key"])
            except Exception:
                raise LLMError("classified") from None

        with pytest.raises(LLMError) as excinfo:
            naive()
        # `from None` clears __cause__ and suppresses *display* of __context__…
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__suppress_context__ is True
        # …but the provider exception is still hanging off the object, reachable
        # by anything that walks the chain (a logging handler, a repr, a
        # debugger). That is the leak A-k1 closes by raising outside the handler.
        context = excinfo.value.__context__
        assert context is not None
        assert SECRETS["aws_secret_key"] in str(context)

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_a_k1_the_adapters_raise_outside_the_handler(self, module: Any) -> None:
        error = hostile_bedrock_error() if module is bedrock_adapter else hostile_anthropic_error()
        client = (
            module.BedrockClient("m", runtime=StubRuntime(error=error))
            if module is bedrock_adapter
            else module.AnthropicClient("m", messages_api=StubMessagesApi(error=error))
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(a_request())
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__context__ is None
        formatted = "".join(
            traceback.format_exception(
                type(excinfo.value), excinfo.value, excinfo.value.__traceback__
            )
        )
        for needle in NEEDLES:
            assert needle not in formatted, needle

    @pytest.mark.parametrize("module", [bedrock_adapter, anthropic_adapter], ids=["b", "a"])
    def test_a_k1_transport_builders_also_raise_outside_their_handler(
        self, module: Any
    ) -> None:
        builder = (
            module.build_runtime if module is bedrock_adapter else module.build_messages_api
        )
        with pytest.raises(ProviderUnavailableError) as excinfo:
            builder()
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__context__ is None


class TestSecretsThroughTheRenderedResponse:
    """R42 at the surface a user actually sees: a rendered 502 body.

    Everything above asserts the property on the raised exception. This drives
    a poisoned provider failure through the real adapter, the engine and the
    HTTP layer and reads the JSON that comes out — which is what S25 said the
    web layer's own handling does *not* guarantee the content of.

    It is also where an end-to-end probe found a live leak that every
    exception-level test missed: a class name of `AKIAIOSFODNN7EXAMPLE` plus the
    `Error` suffix satisfied the post-BUG-9 guard and was rendered verbatim into
    the body. The suffix is a necessary condition, not a sufficient one.
    """

    @staticmethod
    def poisoned(class_name: str) -> Exception:
        exc = type(class_name, (Exception,), {})("\n".join(SECRETS.values()))
        exc.response = {  # type: ignore[attr-defined]
            "Error": {"Code": SECRETS["anthropic_key"]},
            "ResponseMetadata": {"HTTPStatusCode": 500},
        }
        exc.status_code = 500  # type: ignore[attr-defined]
        return exc

    @pytest.mark.parametrize(
        "class_name",
        [
            "AKIAIOSFODNN7EXAMPLEError",
            "AKIAIOSFODNN7EXAMPLEException",
            "AKIAIOSFODNN7EXAMPLE",
            "wJalrXUtnFEMIbPxRfiCYEXAMPLEKEYError",
            "FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKENError",
            "Authorization: Bearer eyJ.a.b",
            "Two\nLinesError",
        ],
    )
    @pytest.mark.parametrize("provider", ["bedrock", "anthropic"])
    def test_r42_no_secret_reaches_a_rendered_502(self, provider: str, class_name: str) -> None:
        from fastapi.testclient import TestClient

        from draftsmith.web.app import create_app
        from draftsmith.web.store import InMemorySessionStore

        exc = self.poisoned(class_name)
        client: Any
        if provider == "bedrock":
            client = bedrock_adapter.BedrockClient("m", runtime=StubRuntime(error=exc))
        else:
            client = anthropic_adapter.AnthropicClient("m", messages_api=StubMessagesApi(error=exc))

        with TestClient(create_app(client, InMemorySessionStore())) as http:
            response = http.post("/api/sessions")

        assert response.status_code == 502
        body = response.text
        assert "\n" not in response.json()["error"]["message"]
        for key, secret in SECRETS.items():
            for fragment in [secret, *secret.split("\n")]:
                assert fragment not in body, f"{key} reached the rendered body"
        assert class_name not in body or class_name == "Two\nLinesError"
