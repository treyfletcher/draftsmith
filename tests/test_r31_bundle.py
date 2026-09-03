"""R31 / R46 / AC6: the three deliverables and byte-for-byte determinism.

The contract under test is that ``build_bundle`` is a pure function of the
session plus the pricing snapshot: identical bytes on repeated calls, in a
fresh interpreter, and under any ``PYTHONHASHSEED``. The zip is pinned at the
metadata level (entry order, DOS-epoch timestamp, no extra fields) rather than
by a golden digest, so the test says *why* the bytes are stable.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from draftsmith.deliverables.archdoc import MissingDesignError
from draftsmith.deliverables.bundle import (
    ARCHITECTURE_MD,
    COST_ESTIMATE_MD,
    DELIVERABLE_NAMES,
    FIXED_EXTERNAL_ATTR,
    FIXED_ZIP_TIMESTAMP,
    TERRAFORM_ZIP,
    ZIP_ENTRY_ORDER,
    build_bundle,
    build_terraform_zip,
)
from draftsmith.deliverables.terraform import MAIN_TF, VARIABLES_TF, VERSIONS_TF, render_skeleton

from .deliverables_helpers import (
    AC9_NAME,
    SOURCE,
    all_kind_components,
    component,
    design,
    session,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def bundle_of(**kwargs):
    return build_bundle(session(**kwargs), SOURCE)


class TestBundleShapeR31:
    def test_r31_bundle_carries_all_three_deliverables(self) -> None:
        bundle = bundle_of()
        assert bundle.architecture_md.startswith("# ")
        assert bundle.cost_estimate_md.startswith("# Monthly cost estimate")
        assert bundle.terraform_zip[:2] == b"PK"

    def test_r31_download_names_are_the_three_pinned_names(self) -> None:
        assert DELIVERABLE_NAMES == (
            "architecture.md",
            "cost-estimate.md",
            "terraform.zip",
        )
        assert set(bundle_of().as_mapping()) == set(DELIVERABLE_NAMES)

    def test_r31_mapping_values_are_the_rendered_artifacts(self) -> None:
        bundle = bundle_of()
        mapping = bundle.as_mapping()
        assert mapping[ARCHITECTURE_MD] == bundle.architecture_md
        assert mapping[COST_ESTIMATE_MD] == bundle.cost_estimate_md
        assert mapping[TERRAFORM_ZIP] == bundle.terraform_zip

    def test_r31_bundle_is_frozen(self) -> None:
        bundle = bundle_of()
        with pytest.raises(ValidationError):
            bundle.architecture_md = "tampered"  # type: ignore[misc]

    def test_r31_missing_design_raises_rather_than_half_bundling(self) -> None:
        broken = session()
        broken.design = None
        with pytest.raises(MissingDesignError):
            build_bundle(broken, SOURCE)

    def test_r31_snapshot_metadata_is_shared_by_both_documents(self) -> None:
        bundle = bundle_of()
        stamp = f"{SOURCE.meta.version} ({SOURCE.meta.snapshot_date})"
        assert stamp in bundle.architecture_md
        assert stamp in bundle.cost_estimate_md


class TestZipMetadataR31:
    def zip_infos(self, **kwargs) -> list[zipfile.ZipInfo]:
        raw = bundle_of(**kwargs).terraform_zip
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            return zf.infolist()

    def test_r31_entry_order_is_fixed(self) -> None:
        assert ZIP_ENTRY_ORDER == (VERSIONS_TF, VARIABLES_TF, MAIN_TF)
        assert [info.filename for info in self.zip_infos()] == list(ZIP_ENTRY_ORDER)

    def test_r31_entry_order_is_independent_of_the_design(self) -> None:
        names = [
            info.filename
            for info in self.zip_infos(final_design=design(all_kind_components()))
        ]
        assert names == list(ZIP_ENTRY_ORDER)

    def test_r31_every_entry_carries_the_dos_epoch_timestamp(self) -> None:
        assert FIXED_ZIP_TIMESTAMP == (1980, 1, 1, 0, 0, 0)
        for info in self.zip_infos():
            assert info.date_time == FIXED_ZIP_TIMESTAMP, info.filename

    def test_r46_no_entry_carries_a_wall_clock_time(self) -> None:
        """The DOS epoch is the giveaway: a real clock would never produce it."""
        for info in self.zip_infos():
            assert info.date_time[0] == 1980

    def test_r31_no_extra_fields(self) -> None:
        for info in self.zip_infos():
            assert info.extra == b"", (info.filename, info.extra)

    def test_r31_no_comments_on_entries_or_archive(self) -> None:
        raw = bundle_of().terraform_zip
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            assert zf.comment == b""
            for info in zf.infolist():
                assert info.comment == b""

    def test_r31_fixed_permissions_and_platform(self) -> None:
        for info in self.zip_infos():
            assert info.external_attr == FIXED_EXTERNAL_ATTR
            assert info.create_system == 3  # Unix, not the running platform

    def test_r31_create_system_is_pinned_not_inherited_from_the_platform(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """S22: ``ZipInfo.create_system`` defaults to 3 on Linux, so asserting
        ``== 3`` on this platform passes whether or not the code pins it — the
        pin would silently disappear and AC6's cross-platform byte identity
        with it. Simulate a non-Unix default and require the value to survive.
        """
        real_zipinfo = zipfile.ZipInfo

        class WindowsDefaultZipInfo(real_zipinfo):  # type: ignore[misc, valid-type]
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, **kwargs)  # type: ignore[arg-type]
                self.create_system = 0  # what a Windows interpreter would set

        monkeypatch.setattr(zipfile, "ZipInfo", WindowsDefaultZipInfo)
        raw = build_terraform_zip(render_skeleton(design()))
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            systems = {info.create_system for info in zf.infolist()}
        assert systems == {3}, systems

    def test_r31_bytes_are_identical_under_a_foreign_platform_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole point of the pin: the archive bytes must not depend on the
        interpreter's platform (R46 "across runs and processes")."""
        files = render_skeleton(design())
        native = build_terraform_zip(files)

        real_zipinfo = zipfile.ZipInfo

        class WindowsDefaultZipInfo(real_zipinfo):  # type: ignore[misc, valid-type]
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, **kwargs)  # type: ignore[arg-type]
                self.create_system = 0
                self.external_attr = 0o600 << 16

        monkeypatch.setattr(zipfile, "ZipInfo", WindowsDefaultZipInfo)
        assert build_terraform_zip(files) == native

    def test_r31_fixed_compression(self) -> None:
        for info in self.zip_infos():
            assert info.compress_type == zipfile.ZIP_DEFLATED

    def test_r31_archive_is_valid_and_extracts_to_the_expected_tree(
        self, tmp_path: Path
    ) -> None:
        raw = bundle_of(final_design=design(all_kind_components())).terraform_zip
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            assert zf.testzip() is None
            zf.extractall(tmp_path)
        extracted = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
        assert extracted == sorted(["terraform", *ZIP_ENTRY_ORDER])
        for name in ZIP_ENTRY_ORDER:
            assert (tmp_path / name).read_text(encoding="utf-8").endswith("\n")

    def test_r31_entry_contents_match_the_skeleton(self) -> None:
        model = design(all_kind_components())
        files = render_skeleton(model)
        raw = build_terraform_zip(files)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for name in ZIP_ENTRY_ORDER:
                assert zf.read(name).decode("utf-8") == files[name]

    def test_r31_no_path_traversal_in_entry_names(self) -> None:
        for info in self.zip_infos(final_design=design(all_kind_components())):
            assert not info.filename.startswith("/")
            assert ".." not in info.filename.split("/")


class TestRepeatedCallDeterminismAC6:
    @pytest.mark.parametrize(
        ("label", "components"),
        [
            ("single", [component("ec2_instance")]),
            ("all_kinds", all_kind_components()),
            ("hostile_name", [component("ec2_instance", name=AC9_NAME)]),
            ("only_other", [component("other")]),
        ],
    )
    def test_ac6_repeated_calls_are_byte_identical(
        self, label: str, components: list[dict]
    ) -> None:
        first = bundle_of(final_design=design(components))
        second = bundle_of(final_design=design(components))
        assert first.architecture_md == second.architecture_md, label
        assert first.cost_estimate_md == second.cost_estimate_md, label
        assert first.terraform_zip == second.terraform_zip, label

    def test_ac6_zip_bytes_are_stable_across_many_calls(self) -> None:
        digests = {
            hashlib.sha256(bundle_of().terraform_zip).hexdigest() for _ in range(10)
        }
        assert len(digests) == 1

    def test_ac6_two_equal_sessions_produce_equal_bytes(self) -> None:
        """Determinism is a function of the session value, not of object identity."""
        one = build_bundle(session(), SOURCE)
        two = build_bundle(session(), SOURCE)
        assert one == two

    def test_ac6_component_order_is_the_only_thing_that_reorders_output(self) -> None:
        forward = bundle_of(final_design=design(all_kind_components()))
        reversed_ = bundle_of(final_design=design(list(reversed(all_kind_components()))))
        assert forward.terraform_zip != reversed_.terraform_zip
        # ...and reordering back restores the original bytes exactly.
        again = bundle_of(final_design=design(all_kind_components()))
        assert again.terraform_zip == forward.terraform_zip


#: Rendered in a *fresh interpreter* so nothing from this process leaks in.
SUBPROCESS_SCRIPT = """
import hashlib, json, sys
sys.path.insert(0, {root!r})
from tests.deliverables_helpers import SOURCE, all_kind_components, design, session
from draftsmith.deliverables.bundle import build_bundle

bundle = build_bundle(session(final_design=design(all_kind_components())), SOURCE)
print(json.dumps({{
    "architecture": hashlib.sha256(bundle.architecture_md.encode()).hexdigest(),
    "cost": hashlib.sha256(bundle.cost_estimate_md.encode()).hexdigest(),
    "zip": hashlib.sha256(bundle.terraform_zip).hexdigest(),
    "hashseed": sys.flags.hash_randomization,
}}))
"""


def run_in_subprocess(hashseed: str) -> dict[str, object]:
    import json
    import os

    env = dict(os.environ, PYTHONHASHSEED=hashseed)
    completed = subprocess.run(
        [sys.executable, "-c", SUBPROCESS_SCRIPT.format(root=str(REPO_ROOT))],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
        check=True,
        timeout=120,
    )
    return json.loads(completed.stdout)


class TestCrossProcessDeterminismAC6:
    """AC6: identical bytes in separate processes under differing hash seeds."""

    @pytest.fixture(scope="class")
    def results(self) -> list[dict[str, object]]:
        return [run_in_subprocess(seed) for seed in ("0", "1", "12345")]

    def test_ac6_all_hash_seeds_agree(self, results: list[dict[str, object]]) -> None:
        assert len({result["architecture"] for result in results}) == 1
        assert len({result["cost"] for result in results}) == 1
        assert len({result["zip"] for result in results}) == 1

    def test_ac6_hash_randomization_was_actually_varied(
        self, results: list[dict[str, object]]
    ) -> None:
        """Guard against a vacuous pass: seed 0 disables randomization, the
        others enable it, so the run really did cross that boundary."""
        assert [result["hashseed"] for result in results] == [0, 1, 1]

    def test_ac6_subprocess_matches_this_process(
        self, results: list[dict[str, object]]
    ) -> None:
        local = bundle_of(final_design=design(all_kind_components()))
        assert results[0]["zip"] == hashlib.sha256(local.terraform_zip).hexdigest()
        assert (
            results[0]["architecture"]
            == hashlib.sha256(local.architecture_md.encode()).hexdigest()
        )
        assert (
            results[0]["cost"] == hashlib.sha256(local.cost_estimate_md.encode()).hexdigest()
        )
