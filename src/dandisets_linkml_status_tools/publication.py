"""Simulate publication on copies of saved drafts, without Archive access."""

import re
from collections import Counter

from .tools.md import gen_header_and_alignment_rows, gen_row

# Use the same placeholders on every run. Leave the saved metadata unchanged.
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
                f"Simulation requires a nonnegative integer in assetsSummary.{name}."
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
    """Count which disagreements with the original model appear, persist or disappear."""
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
        "The simulation uses copies of raw Asset records from a draft manifest. "
        "It assumes the saved metadata is current and skips Assets that already "
        "have a publication date. See `publication` in `diagnostics.jsonl` for each "
        "Asset’s results."
        if asset
        else "The simulation uses copies of migrated drafts and excludes published "
        "versions. It supplies a release ID, URL and placeholder DOI. It uses the "
        "saved totals to check whether the Dandiset has any files and whether "
        "their combined size exceeds zero bytes. It cannot query the Archive "
        "database or read separately stored release notes. See `publication` in "
        "each draft’s `comparison.json` for the results."
    )
    keys = ("resolved", "introduced", "persisted", "agreed", "skip", "error")
    return (
        "## Simulated publication\n\n"
        "Do the validators still disagree after the tools add publication fields? "
        "Each row compares one validator with **Original Pydantic**.\n\n"
        "- **Resolved** means the two validators disagreed before the simulation "
        "and now agree. **Introduced** means they agreed before and now disagree.\n"
        "- **Persisted** means they disagreed both times. **Agreed** means "
        "they agreed both times. Two rejections count as agreement.\n"
        "- **Skip** and **Error** mean the comparison was incomplete. "
        "An error takes precedence over a skipped check.\n\n"
        + gen_header_and_alignment_rows(["Validator", *(key.title() for key in keys)])
        + "".join(
            gen_row((labels[name], *(totals[key] for key in keys)))
            for name, totals in counts.items()
        )
        + f"\n{detail}\n\n"
        "Each copy gets the same publication date and activity. The simulation "
        "cannot tell you whether the Archive would publish a draft.\n\n"
    )
