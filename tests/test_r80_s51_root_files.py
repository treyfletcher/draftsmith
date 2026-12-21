"""R80 (e) as ratified on 2026-12-21 (S51; AC28): what a Terraform root may hold.

Written by the reviewer of increment 7, after merge. A root may contain only
``*.tf`` files and ``.terraform.lock.hcl`` (plus the bootstrap's
``policies/`` and the demo's ``tests/``), which excludes in particular the
two JSON variable files Terraform loads automatically. AC28 names the samples
below; the repository's own roots are the passing control. The ``types:``
filter on ``pull_request`` is AC28's other 2026-12-21 sample; it is covered
by ``pull-request-types`` in ``test_infra_package_ci_wiring.py``
(``WORKFLOW_BREAKS``), which fails all three workflow guards.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_r74_r92_absences import ROOTS, copy_root, root_file_problems

#: AC28's samples, each with content that would matter if Terraform loaded it.
AC28_SAMPLES = {
    "README.md": "# Notes\n\nreserved_concurrency = 1000\n",
    "terraform.tfvars.json": '{"reserved_concurrency": 1000}\n',
    "x.auto.tfvars.json": '{"reserved_concurrency": 1000}\n',
}


@pytest.mark.parametrize("name", list(ROOTS))
def test_ac28_s51_control_the_repositorys_roots_pass(name: str) -> None:
    assert root_file_problems(ROOTS[name]) == []


@pytest.mark.parametrize("name", list(ROOTS))
@pytest.mark.parametrize("sample", list(AC28_SAMPLES))
def test_ac28_s51_each_sample_in_a_root_is_refused_by_name(
    tmp_path: Path, name: str, sample: str
) -> None:
    copy = copy_root(tmp_path, ROOTS[name])
    assert root_file_problems(copy) == [], "the control: the copy passes"
    (copy / sample).write_text(AC28_SAMPLES[sample], encoding="utf-8")
    assert root_file_problems(copy) == [f"file {sample} is not a .tf file"]
