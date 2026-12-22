import json
import re
from pathlib import Path

import pytest
import yaml

from dandisets_linkml_status_tools.dashboard import write_dashboard

pytestmark = pytest.mark.ai_generated


def _record(
    identifier: str,
    version: str,
    source: str = "accept",
    direct: str = "reject",
) -> dict:
    results = {
        "raw": ("accept", "accept", "reject", "skip"),
        "migrated": (source, direct, "reject", "error"),
        "normalized": ("reject", "reject", "accept", "skip"),
    }
    return {
        "identifier": identifier,
        "version": version,
        "modified": "2025-04-01",
        "status": "Valid",
        "metadata": {"name": "Metadata example", "identifier": identifier},
        "comparison": {
            stage: {
                validator: {
                    "status": status,
                    "errors": [{"message": "Example diagnostic"}]
                    if status in {"reject", "error"}
                    else [],
                }
                for validator, status in zip(
                    ("source", "original_json", "direct", "pydantic_json", "generated"),
                    (statuses[0], *statuses),
                    strict=True,
                )
            }
            for stage, statuses in results.items()
        },
    }


@pytest.fixture
def output(tmp_path: Path) -> Path:
    return tmp_path


def _check_report_links(report: Path) -> None:
    for target in re.findall(r"\]\(([\w/.-]+)\)", report.read_text(encoding="utf-8")):
        assert (report.parent / target).is_file(), target


def test_dashboard_counts_and_disagreement_links(output: Path) -> None:
    records = [
        _record("000020", "draft", "accept", "reject"),
        _record("000020", "0.250401.1000", "reject", "accept"),
        _record("000021", "draft", "error", "skip"),
        _record("000022", "draft", "accept", "accept"),
        _record("000023", "draft", "reject", "reject"),
    ]
    provenance = {"DANDI instance": "dandi", "Schema commit": "abc123"}
    write_dashboard(output, iter(records), provenance)

    summary = (output / "summary.md").read_text(encoding="utf-8")
    assert summary.index("## Migrated metadata") < summary.index("## Raw metadata")
    assert summary.index("### Direct JSON Schema") < summary.index(
        "### JSON Schema from generated Pydantic"
    )
    assert "Accepted only by Original Pydantic" in summary
    for validator in (
        "Direct JSON Schema",
        "JSON Schema from generated Pydantic",
        "Generated Pydantic",
    ):
        assert f"Accepted only by {validator}" in summary
        assert f"{validator} errors | {validator} skips" in summary
    assert "abc123" in summary
    assert (
        "|Original JSON Schema|Direct JSON Schema|4|1|1|0|1|"
        "[2](lists/migrated-original_json-direct.md)|" in summary
    )
    pairs = (output / "lists/migrated-direct-pydantic_json.md").read_text(
        encoding="utf-8"
    )
    assert "000022" in pairs and "000021" not in pairs
    _check_report_links(output / "summary.md")
    _check_report_links(output / "lists/migrated-direct-pydantic_json.md")

    aggregate = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert aggregate["provenance"] == provenance
    counts = aggregate["counts"]
    direct = counts["migrated"]["direct"]
    assert direct["all"] == {
        "total": 5,
        "both_accept": 1,
        "both_reject": 1,
        "only_source_accepts": 1,
        "only_candidate_accepts": 1,
        "unavailable": 1,
        "source_error": 1,
        "source_skip": 0,
        "candidate_error": 0,
        "candidate_skip": 1,
    }
    assert direct["published"]["only_candidate_accepts"] == 1
    assert direct["draft"]["only_source_accepts"] == 1
    assert counts["raw"]["direct"]["all"]["both_accept"] == 5
    assert counts["raw"]["generated"]["all"]["candidate_skip"] == 5
    assert counts["migrated"]["generated"]["all"]["candidate_error"] == 5
    assert counts["normalized"]["pydantic_json"]["all"]["only_candidate_accepts"] == 5

    disagreements = output / "lists/migrated-direct.md"
    _check_report_links(disagreements)
    listing = disagreements.read_text(encoding="utf-8")
    assert (
        "Original Pydantic | Original JSON Schema | Direct JSON Schema | JSON Schema from generated Pydantic | Generated Pydantic"
        in listing
    )
    assert "../000020/draft/metadata.yaml" in listing
    assert "../000020/0.250401.1000/comparison.json" in listing
    assert "000021" not in listing

    case = output / "000020/draft"
    comparison = json.loads((case / "comparison.json").read_text(encoding="utf-8"))
    assert comparison["comparison"] == records[0]["comparison"]
    assert (
        yaml.safe_load((case / "metadata.yaml").read_text()) == records[0]["metadata"]
    )


def test_all_cases_include_agreements(output: Path) -> None:
    write_dashboard(output, [_record("000001", "draft", "accept", "accept")], {})
    listing = output / "lists/cases.md"
    assert "../000001/draft/comparison.json" in listing.read_text()
    _check_report_links(listing)
    assert not (output / "lists/migrated-direct.md").exists()


def test_json_pairs_count_each_version_once(output: Path) -> None:
    records = [_record(str(i), "draft") for i in range(5)]
    for record, (a, b) in zip(
        records,
        [
            ("accept", "reject"),
            ("accept", "accept"),
            ("skip", "skip"),
            ("skip", "error"),
            ("reject", "skip"),
        ],
        strict=True,
    ):
        results = record["comparison"]["migrated"]
        results["direct"]["status"] = a
        results["pydantic_json"]["status"] = b
    write_dashboard(output, records, {})
    pairs = json.loads((output / "summary.json").read_text())["json_schema_pairs"]
    assert {
        "a": "direct",
        "b": "pydantic_json",
        "compared": 2,
        "only_a": 1,
        "only_b": 0,
        "skipped": 2,
        "errors": 1,
    } in pairs["migrated"]
    assert "|Original JSON Schema|Direct JSON Schema|5|0|0|0|0|0|" in (
        output / "summary.md"
    ).read_text(encoding="utf-8")
    assert not (output / "lists/raw-original_json-direct.md").exists()


def test_simulation_shows_changed_decisions_in_context(output: Path) -> None:
    record = _record("000020", "draft", "accept", "reject")
    record["comparison"]["publication"] = _record(
        "000020", "draft", "reject", "accept"
    )["comparison"]["migrated"]
    write_dashboard(output, [record], {}, simulate_publication=True)

    report = output / "lists/publication.md"
    assert "|accept → reject|accept → reject|reject → accept|" in report.read_text(
        encoding="utf-8"
    )
    _check_report_links(report)
    _check_report_links(output / "summary.md")
