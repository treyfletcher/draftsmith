"""Render each scenario's Terraform skeleton to disk for the CI check (R30).

Test-support, not product code: the non-blocking CI job runs this and then
``terraform fmt -check`` and ``terraform validate`` over the output.

    python -m tests.evals.render_skeletons <output-dir>

Each scenario becomes ``<output-dir>/<scenario>/terraform/{versions,variables,
main}.tf``, rendered from the same fixture-driven session the offline evals use.
"""

from __future__ import annotations

import sys
from pathlib import Path

from draftsmith.deliverables.terraform import render_skeleton
from tests.evals.harness import SCENARIO_NAMES, default_source, run_scenario


def render_all(output_dir: Path) -> list[Path]:
    """Render every scenario's skeleton; return the directories written."""
    source = default_source()
    written: list[Path] = []
    for name in SCENARIO_NAMES:
        run = run_scenario(name, source)
        target = output_dir / name
        for entry, text in render_skeleton(run.design).items():
            path = target / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        written.append(target / "terraform")
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m tests.evals.render_skeletons <output-dir>", file=sys.stderr)
        return 2
    for directory in render_all(Path(argv[1])):
        print(directory)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
