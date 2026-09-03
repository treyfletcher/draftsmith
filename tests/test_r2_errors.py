"""R2: the error taxonomy — subclass relationships, pinned retryable flags, and
the single-line-message contract.

BUG-1 (single-line enforcement) was reported here as a strict xfail in
increment 1 and fixed in that increment's review; the tests it marked are live.
See docs/test-reports/feature-ds-i1-llm-layer.md.
"""

from __future__ import annotations

import pytest

from draftsmith.llm.client import (
    LLMAuthError,
    LLMError,
    LLMResponseError,
    LLMTransportError,
)

ALL_ERRORS = (LLMError, LLMTransportError, LLMAuthError, LLMResponseError)
CONCRETE = (LLMTransportError, LLMAuthError, LLMResponseError)


class TestTaxonomyShape:
    @pytest.mark.parametrize("cls", CONCRETE)
    def test_r2_subclasses_of_llm_error(self, cls: type[LLMError]) -> None:
        assert issubclass(cls, LLMError)
        assert issubclass(cls, Exception)

    def test_r2_subclasses_are_siblings_not_a_chain(self) -> None:
        for cls in CONCRETE:
            others = [o for o in CONCRETE if o is not cls]
            assert all(not issubclass(cls, other) for other in others)

    def test_r2_taxonomy_is_exactly_these_four(self) -> None:
        assert set(LLMError.__subclasses__()) == set(CONCRETE)

    @pytest.mark.parametrize("cls", ALL_ERRORS)
    def test_r2_message_is_stored_and_str(self, cls: type[LLMError]) -> None:
        error = cls("provider refused the request")
        assert error.message == "provider refused the request"
        assert str(error) == "provider refused the request"

    def test_r2_base_error_can_be_caught_generically(self) -> None:
        for cls in CONCRETE:
            with pytest.raises(LLMError):
                raise cls("boom")


class TestRetryableFlags:
    @pytest.mark.parametrize(
        ("cls", "retryable"),
        [
            (LLMTransportError, True),
            (LLMAuthError, False),
            (LLMResponseError, True),
        ],
    )
    def test_r2_retryable_flags_pinned(self, cls: type[LLMError], retryable: bool) -> None:
        assert cls.retryable is retryable  # class attribute
        assert cls("m").retryable is retryable  # and on instances

    def test_r2_base_defaults_to_not_retryable(self) -> None:
        assert LLMError.retryable is False

    def test_r2_retryable_is_a_bool_not_truthy_value(self) -> None:
        for cls in ALL_ERRORS:
            assert isinstance(cls("m").retryable, bool)


class TestSingleLineMessages:
    """R2 pins 'all single-line-message exceptions'."""

    def test_r2_ordinary_message_is_single_line(self) -> None:
        assert "\n" not in LLMTransportError("connection reset by peer").message

    @pytest.mark.parametrize("cls", ALL_ERRORS)
    @pytest.mark.parametrize(
        "hostile",
        [
            "line one\nline two",
            "carriage\rreturn",
            "form\ffeed",
            "vertical\vtab",
            "next\u0085line",  # NEL: str.splitlines() breaks on it
            "para\u2029separator",  # paragraph separator
        ],
    )
    def test_r2_multiline_input_is_flattened(self, cls: type[LLMError], hostile: str) -> None:
        """BUG-1 (fixed): the taxonomy itself enforces R2's single-line
        contract, so no adapter can construct a multi-line LLMError."""
        message = cls(hostile).message
        assert "\n" not in message
        assert "\r" not in message
        assert len(message.splitlines()) <= 1
        # str(exc) is flattened too — it is what reaches a StageError detail.
        assert len(str(cls(hostile)).splitlines()) <= 1

    def test_r2_multiline_message_is_contained_downstream(self) -> None:
        """Mitigation check: whatever R2's raw-message gap, StructuredCaller's
        sanitizer flattens the text before it reaches a StageError detail."""
        from draftsmith.llm.structured import _sanitize

        assert "\n" not in _sanitize(str(LLMTransportError("a\nb\rc")))
