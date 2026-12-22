"""The workflow reader the R86-R89 tests stand on (``tests/yaml_subset.py``).

The workflow tests are only as good as this reader: a construct it misread
would make every property test judge the wrong document. So it is held to
known answers, to refusing what it does not model, and to the structure of
the two real workflow files. (In the tester's scratch run it also equalled
PyYAML's ``safe_load`` on both files, with ``on`` and scalars normalised; the
suite cannot repeat that, as PyYAML is not a declared dependency.)
"""

from __future__ import annotations

from pathlib import Path

import pytest

from .yaml_subset import YamlError, load, scalar

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


class TestKnownAnswers:
    @pytest.mark.parametrize(
        ("text", "value"),
        [
            ("plain words here", "plain words here"),
            ("true", True),
            ("false", False),
            ("'single ''quoted'''", "single 'quoted'"),
            ('"double"', "double"),
            ("{}", {}),
            ("[]", []),
            ("[a, b, c]", ["a", "b", "c"]),
            ("3600", "3600"),
            ("${{ vars.DEMO_AWS_REGION }}", "${{ vars.DEMO_AWS_REGION }}"),
            ("The environment's variables", "The environment's variables"),
        ],
    )
    def test_scalars(self, text: str, value: object) -> None:
        assert scalar(text) == value

    def test_a_document(self) -> None:
        source = (
            "# a heading comment\n"
            "name: x  # trailing\n"
            "on:\n"
            "  workflow_dispatch:\n"
            "    inputs:\n"
            "      action:\n"
            "        type: choice\n"
            "        options: [deploy, disable]\n"
            "permissions: {}\n"
            "jobs:\n"
            "  one:\n"
            "    steps:\n"
            "      - name: first # comment\n"
            "        run: |\n"
            "          echo '# not a comment'\n"
            "\n"
            "          # a comment line inside the script stays\n"
            "          true\n"
            "      - uses: owner/action@0123\n"
            "        with:\n"
            "          persist-credentials: false\n"
            "      - plain item\n"
        )
        assert load(source) == {
            "name": "x",
            "on": {
                "workflow_dispatch": {
                    "inputs": {"action": {"type": "choice", "options": ["deploy", "disable"]}}
                }
            },
            "permissions": {},
            "jobs": {
                "one": {
                    "steps": [
                        {
                            "name": "first",
                            "run": "echo '# not a comment'\n\n"
                            "# a comment line inside the script stays\ntrue\n",
                        },
                        {"uses": "owner/action@0123", "with": {"persist-credentials": False}},
                        "plain item",
                    ]
                }
            },
        }

    def test_strip_block_scalar(self) -> None:
        assert load("a: |-\n  one\n  two\nb: c\n") == {"a": "one\ntwo", "b": "c"}

    def test_a_hash_inside_quotes_is_not_a_comment(self) -> None:
        assert load("a: 'x # y'\nb: \"p # q\"  # r\n") == {"a": "x # y", "b": "p # q"}


class TestRefusals:
    @pytest.mark.parametrize(
        "source",
        [
            "a: &anchor x\n",
            "a: *alias\n",
            "a: !tag x\n",
            "a: >\n  folded\n",
            "---\na: b\n",
            "a:\n\tb: c\n",
            "a: {b: c}\n",
            "a: b\na: c\n",
            "a: 'unterminated\n",
            'a: "esc\\n"\n',
            "a: b\n  c: d\n",
            "  a: b\n",
            "",
            "a: [x, {y: z}]\n",
        ],
        ids=[
            "anchor",
            "alias",
            "tag",
            "folded",
            "document-marker",
            "tab",
            "flow-mapping",
            "repeated-key",
            "unterminated-quote",
            "escape",
            "bad-indent",
            "indented-start",
            "empty",
            "flow-list-of-mappings",
        ],
    )
    def test_refused(self, source: str) -> None:
        with pytest.raises(YamlError):
            load(source)


class TestTheRealWorkflows:
    def test_deploy_yml_reads_as_the_expected_shape(self) -> None:
        document = load((WORKFLOWS / "deploy.yml").read_text(encoding="utf-8"))
        assert set(document) == {"name", "on", "permissions", "env", "jobs"}
        assert set(document["jobs"]) == {"deploy", "disable", "print-oidc-subject"}
        assert [len(job["steps"]) for job in document["jobs"].values()] == [14, 10, 2]
        assert document["permissions"] == {}
        assert set(document["env"]) == {"R89_GATE_PROGRAM", "DEMO_VARIABLES_CHECK"}
        assert document["env"]["R89_GATE_PROGRAM"].startswith(("import", '"""', "from"))

    def test_ci_yml_reads(self) -> None:
        document = load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
        assert document.get("jobs")

    def test_every_workflow_file_is_inside_the_subset(self) -> None:
        files = sorted(WORKFLOWS.glob("*.y*ml"))
        assert [f.name for f in files] == ["ci.yml", "deploy.yml"]
        for path in files:
            load(path.read_text(encoding="utf-8"))
