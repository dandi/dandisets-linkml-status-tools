"""Run a live comparison or replay a saved Dandiset report."""

import json
import logging
import re
from collections.abc import Iterator
from importlib.metadata import distribution, version
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory

import yaml
from dandi.dandiapi import DandiAPIClient
from dandischema import __version__ as source_version

from .artifacts import prepare_artifacts
from .comparison import Comparator
from .dashboard import write_dashboard
from .tools import append_schema_links

logger = logging.getLogger(__name__)


def live_records(
    instance: str, include_unpublished: bool, all_versions: bool
) -> Iterator[dict]:
    with DandiAPIClient.for_dandi_instance(instance) as client:
        for dataset in client.get_dandisets(draft=include_unpublished, order="id"):
            versions = (
                dataset.get_versions()
                if all_versions
                else (dataset.most_recent_published_version,)
            )
            for item in versions:
                if item is not None and item.identifier != "draft":
                    yield _record(dataset, item)
            yield _record(dataset, dataset.draft_version)


def _record(dataset, item) -> dict:
    metadata = dataset.for_version(item).get_raw_metadata()
    metadata.pop("@context", None)
    return dict(
        identifier=dataset.identifier,
        version=item.identifier,
        metadata=metadata,
        status=item.status.value,
        modified=item.modified.isoformat(),
    )


def saved_records(directory: Path) -> Iterator[dict]:
    """Use the previous dashboard's version details when available."""
    details = {}
    summary = directory / "summary.md"
    if summary.exists():
        for row in summary.read_text(encoding="utf-8").splitlines():
            cells = row.strip("|").split(" | ")
            if len(cells) == 7 and (
                match := re.search(
                    r"\(\./(\d+)/([\d.]+|draft)/metadata.yaml\)", cells[1]
                )
            ):
                details[match.groups()] = cells[4:6]
    for path in sorted(directory.glob("*/*/metadata.yaml")):
        identifier, release = path.relative_to(directory).parts[:2]
        modified, status = details.get((identifier, release), ("", ""))
        comparison = path.with_name("comparison.json")
        if comparison.exists():
            case = json.loads(comparison.read_text(encoding="utf-8"))
            modified, status = case["modified"], case["status"]
        with path.open("rb") as f:
            metadata = yaml.load(
                f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)
            )
        # Preserve the archive's key order when both saved formats agree.
        companion = path.with_suffix(".json")
        if companion.exists():
            original = json.loads(companion.read_text(encoding="utf-8"))
            if json.dumps(original, sort_keys=True) == json.dumps(
                metadata, sort_keys=True
            ):
                metadata = original
        yield dict(
            identifier=identifier,
            version=release,
            metadata=metadata,
            status=status,
            modified=modified,
        )


def run_translation(
    output: Path,
    instance: str,
    include_unpublished: bool,
    all_versions: bool,
    replay: Path | None,
    converted_dir: Path | None,
    converted_commit: str | None = None,
) -> None:
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError(f"Expected a report directory at {output}")
    for source in (replay, converted_dir):
        if source and source.resolve().is_relative_to(output.resolve()):
            raise ValueError("Choose an output directory separate from the input.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp) / "report"
        staging.mkdir()
        schema, direct, generated, provenance = prepare_artifacts(
            staging, converted_dir, converted_commit
        )
        provenance.update(
            dandischema=source_version,
            linkml=version("linkml"),
            pydantic=version("pydantic"),
            jsonschema=version("jsonschema"),
            metadata="saved" if replay else instance,
        )
        source_url = distribution("dandischema").read_text("direct_url.json")
        if source_url:
            revision = json.loads(source_url).get("vcs_info", {}).get("commit_id")
            if revision:
                provenance["source_commit"] = revision
        comparator = Comparator(schema, direct, generated)
        records = (
            saved_records(replay)
            if replay
            else live_records(instance, include_unpublished, all_versions)
        )

        def comparisons() -> Iterator[dict]:
            seen = set()
            for record in records:
                key = record["identifier"], record["version"]
                if key in seen:
                    raise ValueError(f"Duplicate Dandiset version {key}")
                seen.add(key)
                logger.info("Comparing %s @ %s", *key)
                record["comparison"] = comparator.compare(
                    record["metadata"], key[1] != "draft"
                )
                yield record
            if not seen:
                raise ValueError(
                    "No Dandiset versions found. Keeping the previous report."
                )

        write_dashboard(staging, comparisons(), provenance)
        append_schema_links(staging, schema, direct)
        # A killed process must leave the last good report recoverable.
        previous = output.with_name(f".{output.name}.previous")
        if previous.exists() or previous.is_symlink():
            raise FileExistsError(
                f"Check the previous report at {previous} before retrying."
            )
        moved = output.exists()
        if moved:
            output.rename(previous)
        try:
            staging.rename(output)
        except BaseException:
            if moved and not output.exists():
                previous.rename(output)
            raise
        if moved:
            rmtree(previous)
