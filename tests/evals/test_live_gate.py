"""R18: the live-replay gate.

Live replays exist behind the `live_eval` marker and run only when
DRAFTSMITH_LIVE_EVALS=1 AND provider credentials are set; CI always deselects
the marker; a live failure can never affect the offline suite. Nothing here
ever contacts a provider — the one live-marked test below skips at the gate,
and if the gate were ever open it skips again because no adapter exists yet
(increment 5).
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

from .harness import (
    LIVE_EVALS_ENV,
    PROVIDER_CREDENTIAL_VARS,
    live_evals_enabled,
    live_skip_reason,
)

REPO = Path(__file__).parent.parent.parent
CREDENTIALS = ("ANTHROPIC_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_PROFILE")


@pytest.mark.live_eval
def test_r18_live_replay_placeholder_skips_at_the_gate() -> None:
    """The R18 live replay slot. Skips with the documented reason whenever the
    gate is closed; even when open it cannot run before increment 5's
    adapters exist, so this test never calls a provider."""
    reason = live_skip_reason()
    if reason is not None:
        pytest.skip(reason)
    pytest.importorskip(
        "draftsmith.adapters.anthropic", reason="no provider adapter until increment 5"
    )
    pytest.fail("unreachable in v1 increment 2: an adapter exists but no live replay is wired")


class TestGateLogic:
    def test_r18_gate_closed_without_the_env_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(LIVE_EVALS_ENV, raising=False)
        for var in CREDENTIALS:
            monkeypatch.setenv(var, "present")
        assert live_evals_enabled() is False
        assert live_skip_reason() == f"live evals are gated behind {LIVE_EVALS_ENV}=1"

    @pytest.mark.parametrize("value", ["0", "true", "yes", "", " 1"])
    def test_r18_only_the_literal_1_opens_the_flag(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv(LIVE_EVALS_ENV, value)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "present")
        assert live_evals_enabled() is False

    def test_r18_flag_set_but_no_credentials_skips_naming_them(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(LIVE_EVALS_ENV, "1")
        for var in CREDENTIALS:
            monkeypatch.delenv(var, raising=False)
        assert live_evals_enabled() is False
        reason = live_skip_reason()
        assert reason is not None
        assert f"{LIVE_EVALS_ENV}=1" in reason
        assert "no provider credentials" in reason
        for var in CREDENTIALS:
            assert var in reason

    @pytest.mark.parametrize("credential", CREDENTIALS)
    def test_r18_flag_plus_any_one_credential_opens_the_gate(
        self, monkeypatch: pytest.MonkeyPatch, credential: str
    ) -> None:
        monkeypatch.setenv(LIVE_EVALS_ENV, "1")
        for var in CREDENTIALS:
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv(credential, "present")
        assert live_evals_enabled() is True
        assert live_skip_reason() is None

    def test_r18_empty_credential_value_does_not_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(LIVE_EVALS_ENV, "1")
        for var in CREDENTIALS:
            monkeypatch.setenv(var, "")
        assert live_evals_enabled() is False

    def test_r18_credential_variables_are_the_documented_three(self) -> None:
        assert PROVIDER_CREDENTIAL_VARS == CREDENTIALS

    def test_r45_suite_runs_with_the_gate_closed(self) -> None:
        """The session-wide credential scrub keeps the gate closed for every
        other test in this process."""
        assert os.environ.get(LIVE_EVALS_ENV) != "1" or not live_evals_enabled()
        assert all(not os.environ.get(var) for var in CREDENTIALS)


class TestMarkerAndCiPosture:
    def test_r18_marker_registered_in_pyproject(self) -> None:
        config = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        markers = config["tool"]["pytest"]["ini_options"]["markers"]
        assert any(m.startswith("live_eval:") for m in markers)

    def test_r18_ci_deselects_the_marker(self) -> None:
        workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        assert '-m "not live_eval"' in workflow


def run_pytest(
    *args: str, env_overrides: dict[str, str | None] | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    for var in (LIVE_EVALS_ENV, *CREDENTIALS):
        env.pop(var, None)
    for key, value in (env_overrides or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts=", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )


class TestGateThroughPytest:
    LIVE_TEST = "tests/evals/test_live_gate.py::test_r18_live_replay_placeholder_skips_at_the_gate"

    def test_ac14_ci_filter_selects_zero_live_tests(self) -> None:
        proc = run_pytest("-m", "not live_eval", "--collect-only", "-q", "tests/evals/")
        assert proc.returncode in (0, 5), proc.stdout + proc.stderr
        assert "test_r18_live_replay_placeholder_skips_at_the_gate" not in proc.stdout
        assert "deselected" in proc.stdout

    def test_ac14_unset_flag_skips_with_the_gate_named(self) -> None:
        proc = run_pytest(self.LIVE_TEST, "-rs", env_overrides={LIVE_EVALS_ENV: None})
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "1 skipped" in proc.stdout
        assert f"gated behind {LIVE_EVALS_ENV}=1" in proc.stdout

    def test_r18_flag_without_credentials_skips_naming_credentials(self) -> None:
        proc = run_pytest(self.LIVE_TEST, "-rs", env_overrides={LIVE_EVALS_ENV: "1"})
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "1 skipped" in proc.stdout
        assert "no provider credentials set" in proc.stdout

    def test_r18_live_failure_cannot_reach_the_offline_suite(self, tmp_path: Path) -> None:
        """A hard-failing live-marked test is invisible under CI's filter and
        visible without it — the filter is what protects the offline suite."""
        module = tmp_path / "test_live_failure_probe.py"
        module.write_text(
            textwrap.dedent(
                """
                import pytest

                @pytest.mark.live_eval
                def test_live_probe_that_would_fail():
                    raise AssertionError("a live failure")

                def test_offline_neighbor():
                    assert True
                """
            ),
            encoding="utf-8",
        )
        filtered = run_pytest(
            "-m", "not live_eval", "--rootdir", str(REPO), "-c", str(REPO / "pyproject.toml"),
            str(module),
        )
        assert filtered.returncode == 0, filtered.stdout + filtered.stderr
        assert "1 passed" in filtered.stdout and "1 deselected" in filtered.stdout
        unfiltered = run_pytest(
            "--rootdir", str(REPO), "-c", str(REPO / "pyproject.toml"), str(module)
        )
        assert unfiltered.returncode != 0
        assert "1 failed" in unfiltered.stdout
