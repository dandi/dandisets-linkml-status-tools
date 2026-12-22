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

from .publication import count_changes, describe
from .tools import write_data

_STAGES = {
    "migrated": "Migrated metadata",
    "raw": "Raw metadata",
    "normalized": "Normalized metadata",
}
_CANDIDATES = {
    "original_json": "Original JSON Schema",
    "direct": "Direct JSON Schema",
    "pydantic_json": "JSON Schema from generated Pydantic",
    "generated": "Generated Pydantic",
}
_GROUPS = {"all": "All", "published": "Published", "draft": "Draft"}
_OUTCOMES = {
    "both_accept": "Both accept",
    "both_reject": "Both reject",
    "only_source_accepts": "Accepted only by Original Pydantic",
    "only_candidate_accepts": "Accepted only by {validator}",
    "unavailable": "Unavailable",
}
_DECISIONS = {
    ("accept", "accept"): "both_accept",
    ("reject", "reject"): "both_reject",
    ("accept", "reject"): "only_source_accepts",
    ("reject", "accept"): "only_candidate_accepts",
}
_UNAVAILABLE_COUNTS = {
    "source_error": "Original Pydantic errors",
    "source_skip": "Original Pydantic skips",
    "candidate_error": "{validator} errors",
    "candidate_skip": "{validator} skips",
}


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


def _write_cases(
    output: Path,
    name: str,
    title: str,
    records: Sequence[dict],
    stage: str,
) -> str:
    filename = f"{name}.md"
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
                "Original Pydantic",
                *_CANDIDATES.values(),
                "Diagnostics",
            ]
        ),
    ]
    if stage == "publication":
        lines.insert(
            2,
            "Arrows show changes from the migrated draft to the simulated release. "
            "A single result means the validator returned it both times. "
            "Archive validation refers to the saved draft.\n\n",
        )
    for record in records:
        case = _case_path(record).as_posix()
        outcomes = record["comparison"][stage]
        decisions = []
        for key in ("source", *_CANDIDATES):
            result = outcomes[key]["status"]
            if stage == "publication":
                before = record["comparison"]["migrated"][key]["status"]
                if before != result:
                    result = f"{before} → {result}"
            decisions.append(result)
        lines.append(
            gen_row(
                (
                    f"[{_cell(record['identifier'])}](../{case}/metadata.yaml)",
                    _cell(record["version"]),
                    _cell(str(record["metadata"].get("schemaVersion", ""))),
                    _cell(record["modified"]),
                    _cell(record["status"]),
                    *decisions,
                    f"[Comparison](../{case}/comparison.json)",
                )
            )
        )
    (output / "lists" / filename).write_text("".join(lines), encoding="utf-8")
    return f"lists/{filename}"


def _comparison_table(counts: dict[str, dict[str, int]], validator: str) -> str:
    keys = ("total", *_OUTCOMES, *_UNAVAILABLE_COUNTS)
    titles = (*_OUTCOMES.values(), *_UNAVAILABLE_COUNTS.values())
    labels = [title.format(validator=validator) for title in titles]
    header = gen_header_and_alignment_rows(["Versions", "Total", *labels])
    return header + "".join(
        gen_row((_GROUPS[group], *(values[key] for key in keys)))
        for group, values in counts.items()
    )


def write_dashboard(
    output: Path,
    records: Iterable[dict],
    provenance: dict[str, str],
    *,
    simulate_publication: bool = False,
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
    pairs: dict[str, list[dict]] = {}
    (output / "lists").mkdir(exist_ok=True)
    lines = [
        "# Dandiset validation dashboard\n\n",
        "[Download the summary counts and provenance](summary.json).\n\n",
        "Start with **migrated metadata** to compare validators under the current "
        "DANDI schema. Check **raw metadata** to see how they handle the archived "
        "fields without `@context`. **Normalized metadata** is the JSON the original "
        "Pydantic model produces for migrated records it accepts. Records it rejects "
        "are skipped at this stage.\n\n",
        "- **Original Pydantic** shows what the original DANDI model accepts.\n"
        "- **Original JSON Schema** checks the JSON Schema that DANDI exports from "
        "the original Pydantic model. It shows which differences predate conversion.\n"
        "- **Direct JSON Schema** tests the schema generated directly from LinkML.\n"
        "- **JSON Schema from generated Pydantic** tests the schema exported "
        "after converting LinkML back to Pydantic. All three JSON Schema checks use "
        "the same validator settings, including format checks, and follow each "
        "file’s declared JSON Schema draft.\n"
        "- **Generated Pydantic** checks whether converting the LinkML schema "
        "back to Pydantic changes which records pass.\n\n",
        "An unavailable comparison means at least one check failed to run or was "
        "skipped. Original Pydantic errors include migration and normalization "
        "failures. See the [full list](#all-dandiset-versions) for details.\n\n",
        "The JSON Schema tables count each version once per pair. A version "
        "counts as compared when both schemas return an acceptance or rejection. "
        "An error in either check counts under Errors, including when the other "
        "check was skipped.\n\n",
    ]
    for stage, stage_label in _STAGES.items():
        lines.append(f"## {stage_label}\n\n")
        pairs[stage] = []
        lines.append(
            gen_header_and_alignment_rows(
                [
                    "JSON Schema A",
                    "JSON Schema B",
                    "Compared",
                    "Only A accepts",
                    "Only B accepts",
                    "Skipped",
                    "Errors",
                    "Disagreements",
                ]
            )
        )
        for left, right in (
            ("original_json", "direct"),
            ("original_json", "pydantic_json"),
            ("direct", "pydantic_json"),
        ):
            differences = []
            totals: Counter[str] = Counter()
            for record in cases:
                results = record["comparison"][stage]
                decisions = results[left]["status"], results[right]["status"]
                if "error" in decisions:
                    totals["errors"] += 1
                elif "skip" in decisions:
                    totals["skipped"] += 1
                else:
                    totals["compared"] += 1
                    if decisions[0] != decisions[1]:
                        differences.append(record)
                        totals["only_a" if decisions[0] == "accept" else "only_b"] += 1

            keys = ("compared", "only_a", "only_b", "skipped", "errors")
            pairs[stage].append(
                {"a": left, "b": right, **{key: totals[key] for key in keys}}
            )
            detail = "0"
            if differences:
                title = f"{_CANDIDATES[left]} vs. {_CANDIDATES[right]}"
                link = _write_cases(
                    output,
                    f"{stage}-{left}-{right}",
                    f"{stage_label} · {title}",
                    differences,
                    stage,
                )
                detail = f"[{len(differences)}]({link})"
            lines.append(
                gen_row(
                    (
                        _CANDIDATES[left],
                        _CANDIDATES[right],
                        *(totals[key] for key in keys),
                        detail,
                    )
                )
            )
        lines.append("\n")
        for candidate, label in _CANDIDATES.items():
            lines.extend(
                (
                    f"### {label} vs. Original Pydantic\n\n",
                    _comparison_table(counts[stage][candidate], label),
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
                disagreements.sort(key=lambda r: _statuses(r, stage, candidate)[0])
                link = _write_cases(
                    output,
                    f"{stage}-{candidate}",
                    f"{stage_label} · {label} disagreements with Original Pydantic",
                    disagreements,
                    stage,
                )
                lines.append(
                    f"[Browse {len(disagreements)} disagreements]({link}). "
                    "Records accepted only by the original Pydantic model appear first.\n\n"
                )

    summary = {"provenance": provenance, "counts": counts, "json_schema_pairs": pairs}
    if simulate_publication:
        changes = {name: Counter() for name in _CANDIDATES}
        for record in groups["draft"]:
            comparison = record["comparison"]
            count_changes(changes, comparison["migrated"], comparison["publication"])
        summary["publication"] = changes
        lines.append(describe(changes, _CANDIDATES, asset=False))
        if groups["draft"]:
            link = _write_cases(
                output,
                "publication",
                "Simulated publication · drafts",
                groups["draft"],
                "publication",
            )
            lines.append(f"[Browse simulated drafts]({link}).\n\n")

    if cases:
        link = _write_cases(
            output,
            "cases",
            "All Dandiset versions · migrated metadata",
            cases,
            "migrated",
        )
        lines.extend(
            (
                "## All Dandiset versions\n\n",
                f"[Compare all versions on migrated metadata]({link}).\n\n",
            )
        )
    if provenance:
        lines.append("## Provenance\n\n")
        lines.extend(
            f"- **{_cell(key)}** · {_cell(value)}\n"
            for key, value in sorted(provenance.items())
        )
    _write_json(output / "summary.json", summary)
    (output / "summary.md").write_text("".join(lines), encoding="utf-8")
