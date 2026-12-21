"""R81, R91 as ruled on 2026-12-21 (S52; AC36): Terraform never manages the cost tag.

Written by the reviewer of increment 7, after merge. Activation of the
``project`` cost allocation tag is an account-wide Billing setting, and the
increment-7 resource ``aws_ce_cost_allocation_tag.project`` set it Inactive
whenever it was destroyed (provider 6.75.0,
``internal/service/ce/cost_allocation_tag.go``) — on un-pinning, or on
destroying the bootstrap. Neither root may declare that resource type now, and
the bootstrap keeps a ``removed`` block with ``destroy = false`` so that
dropping the declaration forgets the resource instead of destroying it.

The provider offers no read-only data source for a tag's activation status
(at v6.75.0 the ``ce`` package's data sources are ``aws_ce_cost_category``
and ``aws_ce_tags`` only), so there is no Terraform check of the status;
R88's CLI step is the check.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.hcl_eval import read_root
from tests.test_r74_r80_demo_root import inventory_problems as demo_inventory_problems
from tests.test_r81_r92_bootstrap_root import (
    BOOTSTRAP,
    DEMO,
    removed_block_problems,
)
from tests.test_r81_r92_bootstrap_root import inventory_problems as bootstrap_inventory_problems

ROOTS = {"demo": DEMO, "bootstrap": BOOTSTRAP}
REMOVED = (
    "removed {\n  from = aws_ce_cost_allocation_tag.project\n\n"
    "  lifecycle {\n    destroy = false\n  }\n}\n"
)


def cost_tag_declarations(root: Any) -> list[str]:
    """Every resource or data source of a cost-allocation-tag type, by address."""
    found = [a for a in root.resources if a.startswith("aws_ce_cost_allocation_tag.")]
    found += [f"data.{a}" for a in root.data if a.startswith("aws_ce_cost_allocation_tag")]
    return found


def copy_root(tmp_path: Path, name: str) -> Path:
    copy = tmp_path / name
    shutil.copytree(ROOTS[name], copy, ignore=shutil.ignore_patterns(".terraform*", "tests"))
    return copy


def billing_with(tmp_path: Path, old: str, new: str) -> Any:
    copy = copy_root(tmp_path, "bootstrap")
    billing = copy / "billing.tf"
    text = billing.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    billing.write_text(text.replace(old, new), encoding="utf-8")
    return read_root(copy)


@pytest.mark.parametrize("name", list(ROOTS))
def test_ac36_s52_neither_root_declares_a_cost_tag_activation(name: str) -> None:
    assert cost_tag_declarations(read_root(ROOTS[name])) == []


def test_ac36_s52_the_bootstrap_forgets_the_retired_activation(tmp_path: Path) -> None:
    root = read_root(BOOTSTRAP)
    assert removed_block_problems(root) == []
    assert bootstrap_inventory_problems(root) == []
    (block,) = root.of_kind("removed")
    assert "removed {" in (BOOTSTRAP / "billing.tf").read_text(encoding="utf-8")
    assert block.source == "billing.tf"


REACTIVATION = (
    'resource "aws_ce_cost_allocation_tag" "{label}" {{\n'
    '  tag_key = "project"\n  status  = "Active"\n}}\n'
)


@pytest.mark.parametrize("label", ["project", "other"])
@pytest.mark.parametrize("name", list(ROOTS))
def test_ac36_s52_a_reintroduced_activation_is_refused(
    tmp_path: Path, name: str, label: str
) -> None:
    copy = copy_root(tmp_path, name)
    (copy / "cost_tag.tf").write_text(REACTIVATION.format(label=label), encoding="utf-8")
    root = read_root(copy)
    assert cost_tag_declarations(root) == [f"aws_ce_cost_allocation_tag.{label}"]
    inventory = demo_inventory_problems if name == "demo" else bootstrap_inventory_problems
    assert inventory(root) != []


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        (REMOVED, "", "0 removed blocks, not exactly one"),
        (REMOVED, REMOVED + "\n" + REMOVED, "2 removed blocks, not exactly one"),
        ("destroy = false", "destroy = true", "is not exactly destroy = false"),
        ("destroy = false", "destroy = !true", "is not exactly destroy = false"),
        (
            "  lifecycle {\n    destroy = false\n  }\n",
            "",
            "does not hold exactly one lifecycle block",
        ),
        (
            "from = aws_ce_cost_allocation_tag.project",
            "from = aws_ce_cost_allocation_tag.other",
            "is not exactly from",
        ),
        (
            "from = aws_ce_cost_allocation_tag.project",
            "from = aws_budgets_budget.demo",
            "is not exactly from",
        ),
    ],
    ids=[
        "deleted",
        "doubled",
        "destroy-true",
        "destroy-expression",
        "no-lifecycle",
        "other-address",
        "the-budget",
    ],
)
def test_ac36_s52_a_wrong_removed_block_is_refused(
    tmp_path: Path, old: str, new: str, problem: str
) -> None:
    assert REMOVED in (BOOTSTRAP / "billing.tf").read_text(encoding="utf-8"), "the premise"
    root = billing_with(tmp_path, old, new)
    problems = removed_block_problems(root)
    assert any(problem in p for p in problems), problems
    assert bootstrap_inventory_problems(root) != []

