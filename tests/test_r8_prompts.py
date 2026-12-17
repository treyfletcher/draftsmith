"""R8: prompt templates as package data, rendered deterministically.

Templates ship under draftsmith/stages/prompts/, render byte-identically across
runs and across PYTHONHASHSEED values, the DESIGN prompt's enumerations are
sorted, and the increment-3 vocabulary seam is exercised through
DefaultStageProvider(vocabulary=...).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tomllib
from importlib import resources
from pathlib import Path
from string import Template

import pytest

from draftsmith.core.models import (
    CandidateSet,
    DesignVocabulary,
    RequirementsSpec,
    Selection,
    Session,
)
from draftsmith.stages.base import bullet_list, inline_list, load_template, render_prompt
from draftsmith.stages.candidates import CandidatesStage
from draftsmith.stages.design import COMPONENT_KINDS, NO_INTENDED_REGION, DesignStage
from draftsmith.stages.interview import InterviewStage
from draftsmith.stages.provider import DefaultStageProvider
from draftsmith.stages.selection import SelectionStage
from draftsmith.stages.vocabulary import placeholder_vocabulary

REPO = Path(__file__).parent.parent
PROMPT_DIR = REPO / "draftsmith" / "stages" / "prompts"
TEMPLATE_NAMES = ("interview", "candidates", "selection", "design")

STAND_IN_VOCABULARY = DesignVocabulary(
    regions=["eu-west-1", "ap-south-1"],
    ec2_instance_types=["m5.large", "c5.large"],
    ebs_volume_types=["gp3", "gp2"],
    rds_engine_classes=["postgres:db.t3.small", "mysql:db.t3.micro"],
    lb_types=["network", "application"],
)


def a_session(region: str | None = "us-east-1") -> Session:
    candidates = CandidateSet(
        options=[
            {"id": "alpha", "title": "Alpha", "summary": "A", "tradeoffs": ["cheap"]},
            {"id": "beta", "title": "Beta", "summary": "B", "tradeoffs": ["fast"]},
        ]
    )
    return Session(
        session_id="s",
        requirements=RequirementsSpec(
            notes=["note one", "note two"], assumptions=["assumed"], region=region
        ),
        candidates=candidates,
        selection=Selection(candidate_id="alpha", rationale="because"),
    )


class TestPackageData:
    @pytest.mark.parametrize("name", TEMPLATE_NAMES)
    def test_r8_template_ships_under_the_prompts_package(self, name: str) -> None:
        assert (PROMPT_DIR / f"{name}.md").is_file()

    @pytest.mark.parametrize("name", TEMPLATE_NAMES)
    def test_r8_template_is_loadable_as_package_data(self, name: str) -> None:
        """Loaded through importlib.resources — the mechanism a wheel install
        uses, not a source-tree path."""
        text = (resources.files("draftsmith.stages.prompts") / f"{name}.md").read_text(
            encoding="utf-8"
        )
        assert text.strip()
        assert text == load_template(name)

    def test_r8_wheel_build_config_ships_the_package_tree(self) -> None:
        """hatchling's wheel target includes the whole `draftsmith` package, so
        the .md files travel with it (verified against a built wheel below when
        an offline build backend is available)."""
        config = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        packages = config["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]
        assert packages == ["draftsmith"]

    def test_r8_templates_present_in_a_built_wheel(self, tmp_path: Path) -> None:
        """Builds a wheel with build isolation disabled (offline). Skips when
        the backend is not importable in this environment."""
        pytest.importorskip("hatchling", reason="hatchling not installed; offline build skipped")
        import zipfile

        result = subprocess.run(
            [
                sys.executable, "-m", "pip", "wheel", "--no-deps",
                "--no-build-isolation", "-q", "-w", str(tmp_path), str(REPO),
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert result.returncode == 0, result.stderr
        wheels = list(tmp_path.glob("*.whl"))
        assert wheels, "no wheel produced"
        names = zipfile.ZipFile(wheels[0]).namelist()
        for name in TEMPLATE_NAMES:
            assert f"draftsmith/stages/prompts/{name}.md" in names

    @pytest.mark.parametrize("name", TEMPLATE_NAMES)
    def test_r8_template_carries_no_timestamp_or_random_token(self, name: str) -> None:
        text = load_template(name)
        for token in ("datetime", "utcnow", "random", "uuid", "$timestamp", "$now"):
            assert token not in text


class TestRenderDeterminism:
    def all_prompts(self, vocabulary: DesignVocabulary | None = None) -> dict[str, str]:
        vocab = vocabulary or placeholder_vocabulary()
        session = a_session()
        return {
            "interview": InterviewStage(vocab).request_parts(session).system,
            "candidates": CandidatesStage().request_parts(session).system,
            "selection": SelectionStage("alpha").request_parts(session).system,
            "design": DesignStage(vocab).request_parts(session).system,
        }

    def test_r8_prompts_are_byte_identical_across_repeated_renders(self) -> None:
        assert self.all_prompts() == self.all_prompts()

    def test_r8_prompts_are_byte_identical_across_hash_seeds(self) -> None:
        code = (
            "import hashlib, json\n"
            "from draftsmith.core.models import (CandidateSet, RequirementsSpec,"
            " Selection, Session)\n"
            "from draftsmith.stages.candidates import CandidatesStage\n"
            "from draftsmith.stages.design import DesignStage\n"
            "from draftsmith.stages.interview import InterviewStage\n"
            "from draftsmith.stages.selection import SelectionStage\n"
            "from draftsmith.stages.vocabulary import placeholder_vocabulary\n"
            "c = CandidateSet(options=[{'id':'alpha','title':'Alpha','summary':'A',"
            "'tradeoffs':['cheap']},{'id':'beta','title':'Beta','summary':'B',"
            "'tradeoffs':['fast']}])\n"
            "s = Session(session_id='s', candidates=c,"
            " selection=Selection(candidate_id='alpha', rationale='because'),"
            " requirements=RequirementsSpec(notes=['note one','note two'],"
            " assumptions=['assumed'], region='us-east-1'))\n"
            "v = placeholder_vocabulary()\n"
            "prompts = [InterviewStage(v).request_parts(s).system,"
            " CandidatesStage().request_parts(s).system,"
            " SelectionStage('alpha').request_parts(s).system,"
            " DesignStage(v).request_parts(s).system]\n"
            "print(hashlib.sha256('\\x00'.join(prompts).encode()).hexdigest())\n"
        )
        digests = set()
        for seed in ("0", "1", "42", "12345"):
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                timeout=90,
                env=dict(os.environ, PYTHONHASHSEED=seed),
            )
            assert proc.returncode == 0, proc.stderr
            digests.add(proc.stdout.strip())
        assert len(digests) == 1, f"prompt bytes vary with PYTHONHASHSEED: {digests}"

    def test_r8_same_session_state_same_prompt_bytes(self) -> None:
        first = DesignStage(placeholder_vocabulary()).request_parts(a_session()).system
        second = DesignStage(placeholder_vocabulary()).request_parts(a_session()).system
        assert hashlib.sha256(first.encode()).digest() == hashlib.sha256(second.encode()).digest()

    def test_r8_render_prompt_rejects_missing_values(self) -> None:
        with pytest.raises(KeyError):
            render_prompt("candidates", notes="- n")

    def test_r8_substituted_values_are_not_re_substituted(self) -> None:
        """A `$placeholder` inside a model-supplied value stays literal."""
        rendered = render_prompt("candidates", notes="- $assumptions", assumptions="- real")
        assert "$assumptions" in rendered

    @pytest.mark.parametrize("name", TEMPLATE_NAMES)
    def test_r8_every_template_placeholder_is_supplied_by_its_stage(self, name: str) -> None:
        placeholders = {
            match.group("named") or match.group("braced")
            for match in Template.pattern.finditer(load_template(name))
            if match.group("named") or match.group("braced")
        }
        vocab = placeholder_vocabulary()
        session = a_session()
        rendered = {
            "interview": InterviewStage(vocab).request_parts(session).system,
            "candidates": CandidatesStage().request_parts(session).system,
            "selection": SelectionStage("alpha").request_parts(session).system,
            "design": DesignStage(vocab).request_parts(session).system,
        }[name]
        assert placeholders, f"{name}.md has no placeholders"
        assert "$" not in rendered or all(f"${p}" not in rendered for p in placeholders)


class TestDesignEnumerations:
    def prompt(
        self, vocabulary: DesignVocabulary | None = None, region: str | None = "us-east-1"
    ) -> str:
        vocab = vocabulary or placeholder_vocabulary()
        return DesignStage(vocab).request_parts(a_session(region)).system

    def test_r8_component_kinds_enumerated_and_sorted(self) -> None:
        from draftsmith.core.models import ComponentKind

        assert list(COMPONENT_KINDS) == sorted(kind.value for kind in ComponentKind)
        assert len(COMPONENT_KINDS) == 10
        assert inline_list(COMPONENT_KINDS) in self.prompt()

    @pytest.mark.parametrize(
        "field",
        ["regions", "ec2_instance_types", "ebs_volume_types", "rds_engine_classes", "lb_types"],
    )
    def test_r8_vocabulary_lists_render_sorted(self, field: str) -> None:
        vocab = placeholder_vocabulary()
        values: list[str] = getattr(vocab, field)
        assert values == sorted(values)
        assert inline_list(values) in self.prompt()

    def test_r8_vocabulary_sorts_and_dedups_on_construction(self) -> None:
        vocab = DesignVocabulary(
            regions=["us-west-2", "eu-west-1", "us-west-2"],
            ec2_instance_types=["t3.small", "m5.large", "t3.small"],
        )
        assert vocab.regions == ["eu-west-1", "us-west-2"]
        assert vocab.ec2_instance_types == ["m5.large", "t3.small"]

    def test_r8_vocabulary_requires_at_least_one_region(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            DesignVocabulary(regions=[])

    def test_r8_interview_prompt_enumerates_the_regions(self) -> None:
        vocab = placeholder_vocabulary()
        prompt = InterviewStage(vocab).request_parts(a_session()).system
        assert inline_list(vocab.regions) in prompt
        assert "region" in prompt.lower()


class TestRegionAmendmentInPrompt:
    def test_r8_intended_region_line_present_when_established(self) -> None:
        prompt = DesignStage(placeholder_vocabulary()).request_parts(a_session("eu-west-1")).system
        assert "eu-west-1" in prompt
        assert NO_INTENDED_REGION not in prompt

    def test_r8_no_intended_region_line_when_unset(self) -> None:
        prompt = DesignStage(placeholder_vocabulary()).request_parts(a_session(None)).system
        assert NO_INTENDED_REGION in prompt

    def test_r8_both_region_branches_are_fixed_strings(self) -> None:
        """Byte-stability of both branches (no interpolation beyond the value)."""
        from draftsmith.stages.design import intended_region_line

        assert intended_region_line(None) == NO_INTENDED_REGION
        assert intended_region_line("us-east-1").endswith("us-east-1")
        assert intended_region_line("us-east-1") == intended_region_line("us-east-1")


class TestVocabularySeam:
    def test_r8_provider_accepts_an_injected_vocabulary(self) -> None:
        provider = DefaultStageProvider(vocabulary=STAND_IN_VOCABULARY)
        assert provider.vocabulary is STAND_IN_VOCABULARY

    def test_r8_injected_vocabulary_reaches_the_design_prompt(self) -> None:
        provider = DefaultStageProvider(vocabulary=STAND_IN_VOCABULARY)
        prompt = provider.design_stage().request_parts(a_session()).system
        assert "ap-south-1, eu-west-1" in prompt  # sorted on construction
        assert "c5.large, m5.large" in prompt
        assert "mysql:db.t3.micro, postgres:db.t3.small" in prompt
        # values unique to the placeholder vocabulary are absent
        assert "r5.large" not in prompt
        assert "us-west-2" not in prompt

    def test_r8_injected_vocabulary_reaches_the_interview_prompt(self) -> None:
        provider = DefaultStageProvider(vocabulary=STAND_IN_VOCABULARY)
        prompt = provider.interview_stage().request_parts(a_session()).system
        assert "ap-south-1, eu-west-1" in prompt

    def test_r8_default_provider_uses_the_placeholder_vocabulary(self) -> None:
        assert DefaultStageProvider().vocabulary == placeholder_vocabulary()

    def test_r8_placeholder_vocabulary_is_marked_temporary(self) -> None:
        source = (REPO / "draftsmith" / "stages" / "vocabulary.py").read_text(encoding="utf-8")
        assert "TEMPORARY" in source or "temporary" in source
        assert "increment 3" in source

    def test_r44_stages_do_not_import_pricing(self) -> None:
        """The seam exists because R44 forbids it; pin that it stays true."""
        for path in (REPO / "draftsmith" / "stages").rglob("*.py"):
            assert "draftsmith.pricing" not in path.read_text(encoding="utf-8")


class TestListHelpers:
    def test_r8_bullet_list_preserves_given_order(self) -> None:
        assert bullet_list(["b", "a"]) == "- b\n- a"

    def test_r8_bullet_list_empty_placeholder(self) -> None:
        assert bullet_list([]) == "- (none recorded)"

    def test_r8_inline_list_preserves_order_and_handles_empty(self) -> None:
        assert inline_list(["b", "a"]) == "b, a"
        assert inline_list([]) == "(none)"
