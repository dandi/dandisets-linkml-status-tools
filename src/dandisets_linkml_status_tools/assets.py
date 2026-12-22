"""Report validation outcomes for the Asset metadata in one manifest."""

import json
from collections import Counter
from collections.abc import Callable, Iterator
from hashlib import sha256
from pathlib import Path

import ijson

from .comparison import VALIDATORS, Comparator
from .publication import count_changes, describe
from .tools.md import gen_header_and_alignment_rows, gen_row

_CHUNK_SIZE = 64 * 1024
_LABELS = {
    "source": "Original Pydantic",
    "original_json": "Original JSON Schema",
    "direct": "Direct JSON Schema from LinkML",
    "pydantic_json": "JSON Schema from generated Pydantic",
    "generated": "Generated Pydantic",
}
_STATUSES = ("accept", "reject", "error", "skip")


def _manifest_records(
    path: Path, hash_bytes: Callable[[bytes], None]
) -> Iterator[dict]:
    """Stream a JSON array of objects and hash the same bytes used for validation."""

    def chunks():
        with path.open("rb") as stream:
            while chunk := stream.read(_CHUNK_SIZE):
                hash_bytes(chunk)
                yield chunk

    events = ijson.parse(ijson.from_iter(chunks()), use_float=True)
    try:
        if next(events, None) != ("", "start_array", None):
            raise ValueError("Expected an Asset manifest containing a JSON array.")
        for index, record in enumerate(ijson.items(events, "item")):
            if not isinstance(record, dict):
                raise ValueError(f"Expected a metadata object at Asset index {index}.")
            yield record
    except ijson.JSONError as exc:
        raise ValueError(f"Invalid Asset manifest {path}") from exc


def write_asset_report(
    output: Path, manifest: Path, comparator: Comparator, provenance: dict[str, str]
) -> None:
    digest = sha256()
    stages = ("raw", "migrated", "normalized")
    status_counts = {
        stage: {name: Counter(dict.fromkeys(_STATUSES, 0)) for name in VALIDATORS}
        for stage in stages
    }
    pairs = [
        (left, right)
        for left in ("source", "original_json")
        for right in VALIDATORS
        if right != left and (left, right) != ("original_json", "source")
    ]
    pairwise_counts = {
        stage: {f"{left}/{right}": Counter() for left, right in pairs}
        for stage in stages
    }
    changes = {name: Counter() for name in VALIDATORS if name != "source"}
    total = 0
    with (output / "diagnostics.jsonl").open("w", encoding="utf-8") as diagnostics:
        for index, metadata in enumerate(_manifest_records(manifest, digest.update)):
            comparison = comparator.compare(metadata, published=False)
            if comparator.simulate_publication:
                count_changes(changes, comparison["raw"], comparison["publication"])
            for stage in stages:
                validators = comparison[stage]
                for name, outcome in validators.items():
                    status_counts[stage][name][outcome["status"]] += 1
                for left, right in pairs:
                    key = f"{validators[left]['status']}/{validators[right]['status']}"
                    pairwise_counts[stage][f"{left}/{right}"][key] += 1
            diagnostics.write(
                json.dumps(
                    {
                        "index": index,
                        "id": metadata.get("id"),
                        "path": metadata.get("path"),
                        "schemaVersion": metadata.get("schemaVersion"),
                        "comparison": comparison,
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )
            total += 1

    identity = {"path": str(manifest), "sha256": digest.hexdigest()}
    summary = {
        "manifest": identity,
        "total": total,
        "provenance": provenance,
        "counts": status_counts,
        "pairwise_counts": pairwise_counts,
    }
    if comparator.simulate_publication:
        summary["publication"] = changes
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Asset metadata comparison\n\n",
        f"Records in this manifest · {total}\n\n",
        "The validators check Asset metadata without inspecting file contents. "
        "Start with **Raw metadata**. The tools remove `@context` and send the "
        "same record to all five validators.\n\n",
        "The last two columns compare each validator with **Original Pydantic**. "
        "For example, **Only this validator accepts** counts records that the "
        "validator in that row accepted and the original Asset model rejected.\n\n",
        "The tools cannot migrate Asset metadata, so all validators skip "
        "**Migrated metadata**. For **Normalized metadata**, they check the JSON "
        "that the original Asset model writes for each raw record it accepts.\n\n",
        "Open [results for individual Assets](diagnostics.jsonl) to read the errors. "
        "The `index` gives the record’s position in the manifest, starting at zero. "
        "[Download the counts and details of this run](summary.json).\n\n",
        f"The manifest’s SHA-256 checksum is `{identity['sha256']}`.\n\n",
    ]
    for stage, validators in status_counts.items():
        lines.append(f"## {stage.capitalize()} metadata\n\n")
        lines.append(
            gen_header_and_alignment_rows(
                [
                    "Validator",
                    *_STATUSES,
                    "Only Original Pydantic accepts",
                    "Only this validator accepts",
                ]
            )
        )
        for name, counts in validators.items():
            pair = pairwise_counts[stage].get(f"source/{name}")
            differences = (
                ("—", "—")
                if pair is None
                else (pair["accept/reject"], pair["reject/accept"])
            )
            lines.append(gen_row((_LABELS[name], *counts.values(), *differences)))
        lines.append("\n")
    if comparator.simulate_publication:
        lines.append(describe(changes, _LABELS, asset=True))
    (output / "summary.md").write_text("".join(lines), encoding="utf-8")
