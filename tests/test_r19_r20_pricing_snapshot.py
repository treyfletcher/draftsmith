"""R19 (vendoring provenance) and R20 (the extended snapshot's pinned shape)."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from draftsmith.pricing.snapshot import SnapshotError, SnapshotPricingSource

REPO = Path(__file__).parent.parent
SOURCE_PY = REPO / "draftsmith" / "pricing" / "source.py"
SNAPSHOT_JSON = REPO / "draftsmith" / "pricing" / "data" / "pricing_snapshot.json"
NOTICE = REPO / "NOTICE"

#: sha256 of spend-sentinel's spend_sentinel/pricing/source.py (branch
#: feature/live-pricing, last changed in 355c846) — R19 pins "copied verbatim".
SPEND_SENTINEL_SOURCE_SHA256 = "7d4ab539a0a2391dbaad6581db10a132cfbe9b0e74ff015c47668dc852be9907"

REGIONS = ("us-east-1", "us-west-2", "eu-west-1")

#: Frozen manifest of spend-sentinel's tables and keys (R20 "kept verbatim").
ORIGINAL_TABLES: dict[str, set[str]] = {
    "aws_instance": {
        "t2.micro", "t3.micro", "t3.small", "t3.medium", "t3.large", "t3.xlarge",
        "t3.2xlarge", "m5.large", "m5.xlarge", "m6i.large", "c5.large", "r5.large",
    },
    "aws_ebs_volume": {"gp2", "gp3", "io1", "io2", "st1", "standard"},
    "aws_db_instance.instance": {
        f"{engine}:db.{klass}"
        for engine in ("postgres", "mysql")
        for klass in ("t3.micro", "t3.small", "t3.medium", "t3.large", "m5.large", "r5.large")
    },
    "aws_db_instance.storage": {"gp2", "gp3", "io1", "standard"},
    "aws_nat_gateway": {"hourly"},
    "aws_lb": {"application", "network"},
}

#: R20's ten new service_key/price_key pairs, exactly.
NEW_PAIRS: set[tuple[str, str]] = {
    ("aws_lambda", "gb_second"),
    ("aws_lambda", "requests_per_million"),
    ("aws_dynamodb", "read_per_million"),
    ("aws_dynamodb", "write_per_million"),
    ("aws_dynamodb", "storage_gb_month"),
    ("aws_s3", "standard_gb_month"),
    ("aws_sqs", "standard_per_million"),
    ("aws_sqs", "fifo_per_million"),
    ("aws_cloudwatch", "logs_ingested_gb"),
    ("aws_cloudwatch", "logs_storage_gb_month"),
}
NEW_TABLES = {service for service, _ in NEW_PAIRS}


def raw_snapshot() -> dict:
    return json.loads(SNAPSHOT_JSON.read_text(encoding="utf-8"))


class TestVendoringR19:
    def test_r19_source_py_is_byte_identical_to_spend_sentinel(self) -> None:
        digest = hashlib.sha256(SOURCE_PY.read_bytes()).hexdigest()
        assert digest == SPEND_SENTINEL_SOURCE_SHA256

    def test_r19_source_py_defines_only_the_protocol(self) -> None:
        text = SOURCE_PY.read_text(encoding="utf-8")
        assert "class PricingSource(Protocol)" in text
        assert "def get_rate(self, region: str, service_key: str, price_key: str)" in text
        assert "draftsmith" not in text  # verbatim: no package-path edits

    def test_r19_notice_present_with_provenance_fields(self) -> None:
        assert NOTICE.is_file()
        text = NOTICE.read_text(encoding="utf-8")
        for needle in (
            "spend-sentinel",
            "Source commit:",
            "Vendored on:",
            "draftsmith/pricing/source.py",
            "draftsmith/pricing/snapshot.py",
            "pricing_snapshot.json",
            "VERBATIM",
            "not a package dependency",
        ):
            assert needle in text, needle

    def test_r19_notice_records_what_was_extended(self) -> None:
        text = NOTICE.read_text(encoding="utf-8")
        for table in sorted(NEW_TABLES):
            assert table in text
        assert "price_keys" in text  # A-f2's one added method is recorded

    def test_r19_spend_sentinel_is_not_a_dependency(self) -> None:
        pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        assert "spend-sentinel" not in pyproject and "spend_sentinel" not in pyproject
        for path in (REPO / "draftsmith").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert "import spend_sentinel" not in text and "from spend_sentinel" not in text

    def test_r19_snapshot_loader_paths_point_at_draftsmith(self) -> None:
        text = (REPO / "draftsmith" / "pricing" / "snapshot.py").read_text(encoding="utf-8")
        assert '_SNAPSHOT_PACKAGE = "draftsmith.pricing"' in text
        assert '_SNAPSHOT_RESOURCE = "data/pricing_snapshot.json"' in text
        assert "spend_sentinel" not in text.replace("spend_sentinel/pricing/snapshot.py", "")


class TestSnapshotShapeR20:
    @pytest.fixture(scope="class")
    def data(self) -> dict:
        return raw_snapshot()

    def test_r20_exactly_the_three_regions(self, data: dict) -> None:
        assert set(data["regions"]) == set(REGIONS)

    @pytest.mark.parametrize("region", REGIONS)
    def test_r20_original_tables_and_keys_kept_verbatim(self, data: dict, region: str) -> None:
        tables = data["regions"][region]
        for service, keys in ORIGINAL_TABLES.items():
            assert service in tables, f"{region} lost table {service}"
            assert set(tables[service]) == keys, f"{region}/{service} keys changed"

    @pytest.mark.parametrize("region", REGIONS)
    def test_r20_exactly_the_ten_new_pairs(self, data: dict, region: str) -> None:
        tables = data["regions"][region]
        present = {
            (service, key)
            for service in NEW_TABLES
            for key in tables.get(service, {})
        }
        assert present == NEW_PAIRS

    @pytest.mark.parametrize("region", REGIONS)
    def test_r20_no_unexpected_tables(self, data: dict, region: str) -> None:
        assert set(data["regions"][region]) == set(ORIGINAL_TABLES) | NEW_TABLES

    def test_r20_every_rate_is_a_positive_finite_decimal(self, data: dict) -> None:
        for region, tables in data["regions"].items():
            for service, table in tables.items():
                for key, raw in table.items():
                    assert isinstance(raw, str), f"{region}/{service}/{key} not a string"
                    value = Decimal(raw)
                    assert value.is_finite(), f"{region}/{service}/{key} not finite"
                    assert value > 0, f"{region}/{service}/{key} not positive"

    def test_r20_meta_provenance(self, data: dict) -> None:
        meta = data["meta"]
        assert meta["version"] == "2026.09.0"
        assert meta["snapshot_date"] == "2026-09-02"
        assert isinstance(meta["sources"], list) and len(meta["sources"]) >= 11
        for token in ("lambda", "dynamodb", "s3", "sqs", "cloudwatch"):
            assert any(token in url for url in meta["sources"]), token

    def test_r20_free_tiers_documented_as_ignored(self, data: dict) -> None:
        notes = " ".join(data["meta"].get("notes", []))
        assert "Free tiers are ignored" in notes

    def test_r20_file_is_byte_stable_under_sorted_reserialization(self, data: dict) -> None:
        """A-f7: emitted with sorted keys so regeneration is a no-op."""
        expected = json.dumps(data, indent=2, sort_keys=True) + "\n"
        assert SNAPSHOT_JSON.read_text(encoding="utf-8") == expected

    def test_r20_original_rates_match_spend_sentinel_values(self, data: dict) -> None:
        """A spot check that "verbatim" holds at the value level too."""
        us = data["regions"]["us-east-1"]
        assert us["aws_instance"]["t3.micro"] == "0.0104"
        assert us["aws_ebs_volume"]["gp3"] == "0.08"
        assert us["aws_nat_gateway"]["hourly"] == "0.045"
        assert us["aws_lb"]["application"] == "0.0225"
        assert data["regions"]["eu-west-1"]["aws_instance"]["t3.micro"] == "0.0114"


class TestLoader:
    def test_r20_loader_exposes_supported_regions_sorted(self) -> None:
        source = SnapshotPricingSource()
        assert source.supported_regions == tuple(sorted(REGIONS))

    def test_r24_supported_regions_matches_the_file(self) -> None:
        assert set(SnapshotPricingSource().supported_regions) == set(raw_snapshot()["regions"])

    def test_r20_loader_meta_matches_the_file(self) -> None:
        source = SnapshotPricingSource()
        meta = raw_snapshot()["meta"]
        assert source.meta.version == meta["version"]
        assert source.meta.snapshot_date == meta["snapshot_date"]
        assert source.meta.sources == meta["sources"]

    @pytest.mark.parametrize("region", REGIONS)
    @pytest.mark.parametrize(("service", "key"), sorted(NEW_PAIRS))
    def test_r20_every_new_pair_resolves_as_decimal(
        self, region: str, service: str, key: str
    ) -> None:
        rate = SnapshotPricingSource().get_rate(region, service, key)
        assert isinstance(rate, Decimal)
        assert rate == Decimal(raw_snapshot()["regions"][region][service][key])

    def test_r20_unknown_levels_return_none(self) -> None:
        source = SnapshotPricingSource()
        assert source.get_rate("mars-north-1", "aws_instance", "t3.micro") is None
        assert source.get_rate("us-east-1", "aws_fake", "x") is None
        assert source.get_rate("us-east-1", "aws_instance", "t9.mega") is None

    def test_a_f2_price_keys_enumerates_a_table_sorted(self) -> None:
        source = SnapshotPricingSource()
        keys = source.price_keys("us-east-1", "aws_ebs_volume")
        assert keys == tuple(sorted(ORIGINAL_TABLES["aws_ebs_volume"]))
        assert source.price_keys("us-east-1", "aws_fake") == ()
        assert source.price_keys("mars-north-1", "aws_instance") == ()

    def test_r20_malformed_snapshot_data_fails_closed(self) -> None:
        with pytest.raises(SnapshotError):
            SnapshotPricingSource({"meta": {"version": "x"}, "regions": {}})
        with pytest.raises(SnapshotError):
            SnapshotPricingSource(
                {
                    "meta": {"version": "v", "snapshot_date": "d", "sources": []},
                    "regions": {"us-east-1": {"aws_instance": {"t3.micro": "not-a-number"}}},
                }
            )

    def test_r20_rates_are_converted_once_and_never_floats(self) -> None:
        source = SnapshotPricingSource()
        for region in REGIONS:
            for service, keys in ORIGINAL_TABLES.items():
                for key in keys:
                    assert type(source.get_rate(region, service, key)) is Decimal


class TestVocabularyFromSnapshot:
    def test_r8_vocabulary_is_derived_from_the_snapshot_tables(self) -> None:
        from draftsmith.stages.vocabulary import placeholder_vocabulary, vocabulary_from_source

        vocab = vocabulary_from_source(SnapshotPricingSource())
        assert vocab.regions == sorted(REGIONS)
        assert set(vocab.ec2_instance_types) == ORIGINAL_TABLES["aws_instance"]
        assert set(vocab.ebs_volume_types) == ORIGINAL_TABLES["aws_ebs_volume"]
        assert set(vocab.rds_engine_classes) == ORIGINAL_TABLES["aws_db_instance.instance"]
        assert set(vocab.lb_types) == ORIGINAL_TABLES["aws_lb"]
        # A-f3: the stand-in still mirrors the snapshot today
        assert vocab == placeholder_vocabulary()
