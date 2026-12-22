"""Simulate publication on copies of saved drafts, without Archive access."""

import re
from collections import Counter

from .tools.md import gen_header_and_alignment_rows, gen_row

# Stable placeholders make the comparison reproducible. Never write them to metadata.
_TIMESTAMP = "2021-01-01T00:00:00Z"
_RELEASE = "0.210101.0000"


def prepare(metadata: dict, *, asset: bool) -> dict:
    """Approximate DANDI's publication fields using only the saved record."""
    prepared = {
        **metadata,
        "datePublished": _TIMESTAMP,
        "publishedBy": {
            "schemaKey": "PublishActivity",
            "name": "DANDI publish",
            "startDate": _TIMESTAMP,
            "endDate": _TIMESTAMP,
            "wasAssociatedWith": [
                {
                    "schemaKey": "Software",
                    "identifier": "RRID:SCR_017571",
                    "name": "DANDI API",
                    "version": "0.1.0",
                }
            ],
        },
    }
    if asset:
        return prepared

    identifier = metadata.get("identifier")
    if not isinstance(identifier, str) or not re.fullmatch(
        r"DANDI:[0-9]{6}", identifier
    ):
        raise ValueError("Expected a DANDI identifier with six digits.")
    summary = metadata.get("assetsSummary")
    counts = {}
    for name in ("numberOfFiles", "numberOfBytes"):
        value = summary.get(name) if isinstance(summary, dict) else None
        if type(value) is not int or value < 0:
            raise ValueError(
                f"Cannot infer publication counts from assetsSummary.{name}."
            )
        counts[name] = int(value > 0)
    prepared.update(
        id=f"{identifier}/{_RELEASE}",
        url=f"https://dandiarchive.org/dandiset/{identifier[6:]}/{_RELEASE}",
        doi="10.48324/dandi.123456/0.123456.1234",
        assetsSummary={"schemaKey": "AssetsSummary", **counts},
    )
    return prepared


def count_changes(counts: dict[str, Counter], before: dict, after: dict) -> None:
    """Compare disagreement with source Pydantic on the same draft twice."""
    for name, totals in counts.items():
        old = before["source"]["status"], before[name]["status"]
        new = after["source"]["status"], after[name]["status"]
        if "error" in old + new:
            key = "error"
        elif "skip" in old + new:
            key = "skip"
        elif old[0] != old[1]:
            key = "resolved" if new[0] == new[1] else "persisted"
        else:
            key = "introduced" if new[0] != new[1] else "agreed"
        totals[key] += 1


def describe(counts: dict[str, Counter], labels: dict[str, str], *, asset: bool) -> str:
    detail = (
        "The simulation adds publication fields to raw Assets without a publication date. "
        "It skips already dated Assets and assumes the saved file metadata is current."
        if asset
        else "The simulation starts from migrated drafts only. It supplies a release ID, "
        "URL and DOI. It estimates file and byte presence from saved totals. "
        "Database checks and separately stored release notes are unavailable."
    )
    keys = ("resolved", "introduced", "persisted", "agreed", "skip", "error")
    return (
        "## Simulated publication\n\n"
        f"{detail} Each copy gets a fixed publication date and activity. "
        "These results cannot determine whether the Archive would publish it.\n\n"
        "Each row tracks disagreements with Original Pydantic before and after "
        "preparation. Resolved means the disagreement disappeared. Introduced "
        "means a new disagreement appeared. Persisted means they disagreed "
        "both times. Agreed includes matching rejections. "
        "See `publication` in the record diagnostics.\n\n"
        + gen_header_and_alignment_rows(["Validator", *(key.title() for key in keys)])
        + "".join(
            gen_row((labels[name], *(totals[key] for key in keys)))
            for name, totals in counts.items()
        )
        + "\n"
    )
