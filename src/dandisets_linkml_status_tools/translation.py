"""Compare live or saved Dandisets, or compare Assets from a local manifest."""

import json
import logging
import re
from collections.abc import Iterator
from hashlib import sha256
from importlib.metadata import distribution, version
from pathlib import Path
from runpy import run_path
from shutil import copyfile, rmtree
from subprocess import check_output
from tempfile import TemporaryDirectory

import yaml
from dandi.dandiapi import DandiAPIClient
from dandischema import __version__ as source_version
from dandischema.consts import DANDI_SCHEMA_VERSION

from .comparison import JSONSCHEMA_CHECK_FORMAT, Comparator, raw_metadata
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
    converted_dir: Path,
    *,
    asset_manifest: Path | None = None,
    simulate_publication: bool = False,
) -> None:
    if output.is_symlink():
        raise ValueError("Choose an output directory that is not a symbolic link.")
    destination = output.resolve()
    for source in (replay, converted_dir, asset_manifest):
        # Preserve an input symlink inside the report directory, too.
        if source and (
            source.resolve().is_relative_to(destination)
            or (source.parent.resolve() / source.name).is_relative_to(destination)
        ):
            raise ValueError("Choose an output directory separate from the input.")

    package = converted_dir / "dandischema"
    schema = package / "models.yaml"
    filename = "asset.json" if asset_manifest else "dandiset.json"
    direct = package / "models_linkml" / filename
    pydantic_json = package / "models_pydantic" / filename
    pydantic_model = package / "models_linkml.py"
    artifacts = {
        "linkml_schema_sha256": schema,
        "direct_json_schema_sha256": direct,
        "pydantic_json_schema_sha256": pydantic_json,
        "generated_pydantic_sha256": pydantic_model,
    }
    fingerprints = {
        key: sha256(path.read_bytes()).hexdigest() for key, path in artifacts.items()
    }

    def verify_artifacts() -> None:
        if any(
            sha256(path.read_bytes()).hexdigest() != fingerprints[key]
            for key, path in artifacts.items()
        ):
            raise ValueError(
                "Conversion files changed during the comparison. "
                "Run it again without updating the checkout."
            )

    for path in (schema, direct):
        if (
            yaml.safe_load(path.read_text(encoding="utf-8"))["version"]
            != DANDI_SCHEMA_VERSION
        ):
            raise ValueError(f"{path} does not match schema {DANDI_SCHEMA_VERSION}")
    exported = json.loads(pydantic_json.read_text(encoding="utf-8"))
    if exported["properties"]["schemaVersion"]["default"] != DANDI_SCHEMA_VERSION:
        raise ValueError(
            f"{pydantic_json} does not match schema {DANDI_SCHEMA_VERSION}"
        )
    generated = run_path(str(pydantic_model))
    if generated["version"] != DANDI_SCHEMA_VERSION:
        raise ValueError("Generated Pydantic model does not match the source schema")
    comparator = Comparator(
        direct,
        pydantic_json,
        generated["Asset" if asset_manifest else "Dandiset"],
        asset=asset_manifest is not None,
        simulate_publication=simulate_publication,
    )

    provenance = dict(
        schema_version=DANDI_SCHEMA_VERSION,
        dandischema=source_version,
        linkml=version("linkml"),
        pydantic=version("pydantic"),
        jsonschema=version("jsonschema"),
        metadata="asset_manifest"
        if asset_manifest
        else "saved"
        if replay
        else instance,
        jsonschema_check_format=str(JSONSCHEMA_CHECK_FORMAT).lower(),
        jsonschema_draft="declared draft or installed default",
        **fingerprints,
    )
    if simulate_publication:
        provenance["publication_simulation"] = "DANDI, fixed publication fields, v1"
    if (converted_dir / ".git").exists():
        provenance["commit"] = check_output(
            ["git", "rev-parse", "HEAD"], cwd=converted_dir, text=True
        ).strip()
    source_url = distribution("dandischema").read_text("direct_url.json")
    if source_url:
        revision = json.loads(source_url).get("vcs_info", {}).get("commit_id")
        if revision:
            provenance["source_commit"] = revision

    if asset_manifest:
        from .assets import write_asset_report

        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as temp:
            staging = Path(temp)
            write_asset_report(staging, asset_manifest, comparator, provenance)
            verify_artifacts()
            if output.exists():
                rmtree(output)
            staging.rename(output)
        return

    records = (
        saved_records(replay)
        if replay
        else live_records(instance, include_unpublished, all_versions)
    )
    cases = sorted(
        records, key=lambda record: (record["identifier"], record["version"])
    )
    if not cases:
        raise ValueError("No Dandiset versions found. Keeping the previous report.")
    snapshot = sha256()
    for record in cases:
        logger.info("Comparing %s @ %s", record["identifier"], record["version"])
        canonical = json.dumps(
            (record["identifier"], record["version"], raw_metadata(record["metadata"])),
            sort_keys=True,
            separators=(",", ":"),
        )
        snapshot.update(canonical.encode("utf-8") + b"\n")
        record["comparison"] = comparator.compare(
            record["metadata"], record["version"] != "draft"
        )
    provenance["metadata_sha256"] = snapshot.hexdigest()

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp)
        write_dashboard(
            staging, cases, provenance, simulate_publication=simulate_publication
        )
        copyfile(schema, staging / schema.name)
        copyfile(direct, staging / direct.name)
        exported_path = staging / "dandiset-pydantic.json"
        copyfile(pydantic_json, exported_path)
        schemas = {}
        for model, validator in comparator.original_json.items():
            published = model.__name__ == "PublishedDandiset"
            filename = (
                "published-dandiset-original.json"
                if published
                else "dandiset-original.json"
            )
            original = staging / filename
            original.write_text(
                json.dumps(validator.schema, indent=2) + "\n", encoding="utf-8"
            )
            schemas[
                "Original JSON Schema (published)"
                if published
                else "Original JSON Schema"
            ] = original
        schemas["Direct JSON Schema"] = direct
        schemas["JSON Schema from generated Pydantic"] = exported_path
        append_schema_links(staging, schema, schemas)
        verify_artifacts()
        if output.exists():
            rmtree(output)
        staging.rename(output)
