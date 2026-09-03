"""R18: the live-replay gate.

Live replays exist behind the `live_eval` marker and run only when
DRAFTSMITH_LIVE_EVALS=1 AND provider credentials are set; CI always deselects
the marker; a live failure can never affect the offline suite.

Increment 5 wired the real replay: the marked test below drives a golden
scenario's user answers through whatever provider R43 selects. It still never
contacts a provider in an ordinary run, and three separate gates say so — the
marker (deselected in CI), the flag-plus-credentials check, and the R43
provider check that refuses to treat the default offline demo client as live.
The unmarked tests around it assert those gates *in this process*, so the
protection is verified rather than assumed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

from draftsmith.llm.client import LLMClient

from .harness import (
    LIVE_EVALS_ENV,
    PROVIDER_CREDENTIAL_VARS,
    SCENARIO_NAMES,
    live_client_or_skip_reason,
    live_evals_enabled,
    live_skip_reason,
    provider_independent_failures,
    run_scenario_live,
    structural_failures,
)

REPO = Path(__file__).parent.parent.parent


def demo_client() -> LLMClient:
    """The no-credentials `DemoLLMClient`, imported lazily.

    Inside a function, matching `harness.live_client`: the eval package keeps
    no module-level dependency on `web`, so importing the harness never pulls
    in FastAPI or an adapter.
    """
    from draftsmith.web.provider import DemoLLMClient

    return DemoLLMClient()
CREDENTIALS = ("ANTHROPIC_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_PROFILE")


@pytest.mark.live_eval
@pytest.mark.parametrize("scenario", SCENARIO_NAMES)
def test_r18_live_replay_of_every_scenario(scenario: str) -> None:
    """The R18 live replay, now that increment 5's adapters exist.

    Replays a golden scenario's *user answers* against whatever provider
    `DRAFTSMITH_PROVIDER` selects and grades the result with the same
    structural checks the offline runs use — never string equality on prose,
    because a real model's words differ every time.

    It reaches a provider only when all three gates are open at once: the
    `live_eval` marker is selected (CI always deselects it), the
    `DRAFTSMITH_LIVE_EVALS` flag is `1` with credentials present, and
    `DRAFTSMITH_PROVIDER` names a real provider rather than the default offline
    demo client. Any one of those closed is a skip naming the reason, which is
    why this test never calls a provider in an ordinary run.
    """
    client, reason = live_client_or_skip_reason()
    if reason is not None:
        pytest.skip(reason)
    assert client is not None
    run = run_scenario_live(scenario, client)
    assert provider_independent_failures(run) == []


@pytest.mark.parametrize("scenario", SCENARIO_NAMES)
def test_r18_the_live_replay_path_runs_offline_against_a_stand_in(scenario: str) -> None:
    """`run_scenario_live` itself, executed in an ordinary run (S33).

    Everything above this line tests the *gate*. The replay it guards had never
    executed at all: its only caller skips unless someone has credentials, so
    the function, its grading call and its `EvalRun` wiring were unverified
    code that would first run on the day someone opened the gate — and, until
    this increment's review, would have failed unconditionally when they did,
    because the run was graded against a call log nothing wrote to.

    `DemoLLMClient` is not the scripted `FixtureLLMClient`: it is a real
    `LLMClient` the engine drives turn by turn, exactly as an adapter would be.
    So this exercises the whole live path except the socket, offline, on every
    CI run. Graded with `provider_independent_failures` — the same grade a live
    run gets — which is also what pins that the two stay in step.
    """
    run = run_scenario_live(scenario, demo_client())
    assert provider_independent_failures(run) == []
    assert run.tool_sequence, "the live path recorded no calls"
    assert [t for t in run.tool_sequence if t != "interview_turn"] == [
        "candidate_set",
        "selection",
        "final_design",
    ]


def test_r18_the_live_grade_is_not_the_scripted_grade() -> None:
    """The two grades differ exactly where a real model may legitimately differ.

    A live replay must not be failed for answering well: `expects_repair` wants
    an invalid payload once, and `expects_forced_complete` wants the R11 cap
    hit after eight turns. Both are properties of the fixture script. This pins
    that the scripted grade still enforces them and the live grade does not —
    the distinction the live assertion depends on.
    """
    from .harness import load_scenario

    scripted = [name for name in SCENARIO_NAMES if load_scenario(name).expects_repair]
    forced = [name for name in SCENARIO_NAMES if load_scenario(name).expects_forced_complete]
    assert scripted and forced, "the scenario set no longer covers both cases"
    for name in scripted + forced:
        run = run_scenario_live(name, demo_client())
        assert provider_independent_failures(run) == []
        assert structural_failures(run) != [], (
            f"{name}: the scripted grade must still demand what the script produces"
        )


def test_r18_the_live_replay_is_marked_and_parametrized_over_every_scenario() -> None:
    """The replay above is `live_eval`-marked and covers all four scenarios —
    asserted here, in an *unmarked* test, so the property is checked in an
    ordinary run rather than only when the gate is open."""
    marks = {
        mark.name for mark in getattr(test_r18_live_replay_of_every_scenario, "pytestmark", [])
    }
    assert "live_eval" in marks
    assert "parametrize" in marks
    assert len(SCENARIO_NAMES) == 4


def test_r18_a_normal_run_cannot_reach_a_provider() -> None:
    """The gate, evaluated in this very process: with the suite's credential
    scrub in force, `live_client_or_skip_reason` yields a reason and no client,
    so the replay above can only skip."""
    client, reason = live_client_or_skip_reason()
    assert client is None
    assert reason is not None
    assert LIVE_EVALS_ENV in reason


def test_r18_the_default_provider_is_not_treated_as_a_live_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the flag and a credential set but `DRAFTSMITH_PROVIDER` unset, the
    replay must skip rather than silently replay against the offline demo
    client — which would produce a green "live" run that never left the box."""
    monkeypatch.setenv(LIVE_EVALS_ENV, "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "present-but-unused")
    monkeypatch.delenv("DRAFTSMITH_PROVIDER", raising=False)
    client, reason = live_client_or_skip_reason()
    assert client is None
    assert reason is not None
    assert "DRAFTSMITH_PROVIDER" in reason
    assert "demo" in reason.lower()


def test_r18_a_misconfigured_real_provider_skips_rather_than_erroring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither SDK is installed here, so selecting `bedrock` with the gate open
    exercises the adapter-build failure: a skip reason naming the package, not
    an exception escaping into the run."""
    monkeypatch.setenv(LIVE_EVALS_ENV, "1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "present-but-unused")
    monkeypatch.setenv("DRAFTSMITH_PROVIDER", "bedrock")
    monkeypatch.setenv("DRAFTSMITH_MODEL", "model-x")
    client, reason = live_client_or_skip_reason()
    assert client is None
    assert reason is not None
    assert "boto3" in reason
    assert "\n" not in reason

    monkeypatch.setenv("DRAFTSMITH_PROVIDER", "not-a-provider")
    client, reason = live_client_or_skip_reason()
    assert client is None
    assert reason is not None
    assert "not-a-provider" not in reason, "the supplied value must not be echoed"


def test_r18_the_gate_is_checked_before_the_provider_is_built() -> None:
    """Order matters: with the flag closed, no provider resolution happens at
    all, so a misconfigured environment cannot turn a skip into an error."""
    import inspect

    source = inspect.getsource(live_client_or_skip_reason)
    gate_at = source.index("live_skip_reason()")
    build_at = source.index("resolve_provider")
    assert gate_at < build_at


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
    LIVE_TEST = (
        "tests/evals/test_live_gate.py::test_r18_live_replay_of_every_scenario"
        "[three_tier_web_app]"
    )

    def test_ac14_ci_filter_selects_zero_live_tests(self) -> None:
        proc = run_pytest("-m", "not live_eval", "--collect-only", "-q", "tests/evals/")
        assert proc.returncode in (0, 5), proc.stdout + proc.stderr
        assert "test_r18_live_replay_of_every_scenario" not in proc.stdout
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
