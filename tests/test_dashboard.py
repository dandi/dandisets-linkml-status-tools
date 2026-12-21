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
                    ("source", "direct", "linkml", "generated"), statuses, strict=True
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
    assert summary.index("Direct JSON Schema") < summary.index("LinkML")
    assert "abc123" in summary
    _check_report_links(output / "summary.md")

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
    assert counts["normalized"]["linkml"]["all"]["only_candidate_accepts"] == 5

    disagreements = output / "lists/migrated-direct-1.md"
    _check_report_links(disagreements)
    listing = disagreements.read_text(encoding="utf-8")
    assert (
        "Source Pydantic | Direct JSON Schema | LinkML | Generated Pydantic" in listing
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


def test_dashboard_paginates_case_lists(output: Path) -> None:
    write_dashboard(output, (_record(f"{i:06}", "draft") for i in range(105)), {})

    summary = (output / "summary.md").read_text(encoding="utf-8")
    assert "[101–105](lists/migrated-direct-2.md)" in summary
    assert "[101–105](lists/cases-2.md)" in summary
    assert (output / "lists/cases-1.md").read_text().count("(../") == 201
    assert (output / "lists/cases-2.md").read_text().count("(../") == 11
    _check_report_links(output / "lists/cases-2.md")
