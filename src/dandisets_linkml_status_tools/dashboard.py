"""Write the Dandiset validation dashboard and its case reports."""

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

from dandisets_linkml_status_tools.tools.md import (
    escape,
    gen_header_and_alignment_rows,
    gen_row,
)

from .tools import write_data

_STAGES = {
    "migrated": "Migrated metadata",
    "raw": "Raw metadata",
    "normalized": "Normalized metadata",
}
_CANDIDATES = {
    "direct": "Direct JSON Schema",
    "linkml": "LinkML",
    "generated": "Generated Pydantic",
}
_GROUPS = {"all": "All", "published": "Published", "draft": "Draft"}
_OUTCOMES = {
    "both_accept": "Both accept",
    "both_reject": "Both reject",
    "only_source_accepts": "Only source accepts",
    "only_candidate_accepts": "Only candidate accepts",
    "unavailable": "Unavailable",
}
_DECISIONS = {
    ("accept", "accept"): "both_accept",
    ("reject", "reject"): "both_reject",
    ("accept", "reject"): "only_source_accepts",
    ("reject", "accept"): "only_candidate_accepts",
}
_UNAVAILABLE_COUNTS = {
    "source_error": "Source errors",
    "source_skip": "Source skips",
    "candidate_error": "Candidate errors",
    "candidate_skip": "Candidate skips",
}
_PAGE_SIZE = 100


def _write_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _cell(value: str) -> str:
    return escape(" ".join(value.splitlines()))


def _case_path(record: dict) -> Path:
    parts = record["identifier"], record["version"]
    if any(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", part) is None for part in parts):
        raise ValueError(f"Invalid Dandiset identifier or version {parts!r}")
    return Path(*parts)


def _statuses(record: dict, stage: str, candidate: str) -> tuple[str, str]:
    results = record["comparison"][stage]
    return results["source"]["status"], results[candidate]["status"]


def _count(records: Sequence[dict], stage: str, candidate: str) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for record in records:
        source, result = _statuses(record, stage, candidate)
        counts[_DECISIONS.get((source, result), "unavailable")] += 1
        for validator, decision in (("source", source), ("candidate", result)):
            if decision in ("error", "skip"):
                counts[f"{validator}_{decision}"] += 1
    return {
        "total": len(records),
        **{key: counts[key] for key in (*_OUTCOMES, *_UNAVAILABLE_COUNTS)},
    }


def _write_case_pages(
    output: Path,
    name: str,
    title: str,
    records: Sequence[dict],
    stage: str,
) -> str:
    links = []
    for start in range(0, len(records), _PAGE_SIZE):
        part = records[start : start + _PAGE_SIZE]
        filename = f"{name}-{start // _PAGE_SIZE + 1}.md"
        lines = [
            f"# {title}\n\n",
            "[Back to dashboard](../summary.md)\n\n",
            gen_header_and_alignment_rows(
                [
                    "Dandiset",
                    "Version",
                    "Original schema",
                    "Modified",
                    "Archive validation",
                    "Source Pydantic",
                    *_CANDIDATES.values(),
                    "Diagnostics",
                ]
            ),
        ]
        for record in part:
            case = _case_path(record).as_posix()
            outcomes = record["comparison"][stage]
            lines.append(
                gen_row(
                    (
                        f"[{_cell(record['identifier'])}](../{case}/metadata.yaml)",
                        _cell(record["version"]),
                        _cell(str(record["metadata"].get("schemaVersion", ""))),
                        _cell(record["modified"]),
                        _cell(record["status"]),
                        outcomes["source"]["status"],
                        *(outcomes[key]["status"] for key in _CANDIDATES),
                        f"[Comparison](../{case}/comparison.json)",
                    )
                )
            )
        (output / "lists" / filename).write_text("".join(lines), encoding="utf-8")
        links.append(f"[{start + 1}–{start + len(part)}](lists/{filename})")
    return ", ".join(links)


def _comparison_table(counts: dict[str, dict[str, int]]) -> str:
    keys = ("total", *_OUTCOMES, *_UNAVAILABLE_COUNTS)
    header = gen_header_and_alignment_rows(
        ["Versions", "Total", *_OUTCOMES.values(), *_UNAVAILABLE_COUNTS.values()]
    )
    return header + "".join(
        gen_row((_GROUPS[group], *(values[key] for key in keys)))
        for group, values in counts.items()
    )


def write_dashboard(
    output: Path, records: Iterable[dict], provenance: dict[str, str]
) -> None:
    """Write the dashboard, raw metadata, and diagnostics to an existing directory."""
    cases = sorted(
        records, key=lambda record: (record["identifier"], record["version"])
    )
    groups = {
        "all": cases,
        "published": [record for record in cases if record["version"] != "draft"],
        "draft": [record for record in cases if record["version"] == "draft"],
    }

    for record in cases:
        directory = output / _case_path(record)
        directory.mkdir(parents=True, exist_ok=True)
        write_data(record["metadata"], directory, "metadata")
        _write_json(
            directory / "comparison.json",
            {key: value for key, value in record.items() if key != "metadata"},
        )

    counts = {
        stage: {
            candidate: {
                group: _count(group_cases, stage, candidate)
                for group, group_cases in groups.items()
            }
            for candidate in _CANDIDATES
        }
        for stage in _STAGES
    }
    _write_json(output / "summary.json", {"provenance": provenance, "counts": counts})

    (output / "lists").mkdir(exist_ok=True)
    lines = [
        "# Dandiset validation dashboard\n\n",
        "[Download the summary counts and provenance](summary.json).\n\n",
        "Raw metadata excludes `@context`. Migration updates the schema version "
        "without validating the input first. Normalization serializes migrated records "
        "that source Pydantic accepted, using aliases and omitting nulls. "
        "Direct JSON Schema uses the default validator without optional format checks.\n\n",
        "Each comparison pairs a candidate validator with source Pydantic on the same "
        "metadata. A comparison is unavailable if either validator reports an error "
        "or skips validation. The error and skip columns count each validator "
        "separately. Source errors include failures during migration or normalization. "
        "See the [full list](#all-dandiset-versions) for unavailable cases.\n\n",
    ]
    for stage, stage_label in _STAGES.items():
        lines.append(f"## {stage_label}\n\n")
        for candidate, label in _CANDIDATES.items():
            lines.extend(
                (
                    f"### {label} vs. source Pydantic\n\n",
                    _comparison_table(counts[stage][candidate]),
                    "\n",
                )
            )
            disagreements = [
                record
                for record in cases
                if _DECISIONS.get(_statuses(record, stage, candidate))
                in ("only_source_accepts", "only_candidate_accepts")
            ]
            if disagreements:
                # Keep the smaller set of source-valid regressions together.
                disagreements.sort(key=lambda r: _statuses(r, stage, candidate)[0])
                pages = _write_case_pages(
                    output,
                    f"{stage}-{candidate}",
                    f"{stage_label} · {label} disagreements with source Pydantic",
                    disagreements,
                    stage,
                )
                lines.append(
                    f"Browse {len(disagreements)} disagreements, source-only acceptances first. {pages}\n\n"
                )

    if cases:
        pages = _write_case_pages(
            output,
            "cases",
            "All Dandiset versions · migrated metadata",
            cases,
            "migrated",
        )
        lines.extend(("## All Dandiset versions\n\n", f"Browse by row. {pages}\n\n"))
    if provenance:
        lines.append("## Provenance\n\n")
        lines.extend(
            f"- **{_cell(key)}** · {_cell(value)}\n"
            for key, value in sorted(provenance.items())
        )
    (output / "summary.md").write_text("".join(lines), encoding="utf-8")
