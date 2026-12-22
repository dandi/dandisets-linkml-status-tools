import json
import logging
from collections import defaultdict
from functools import partial
from pathlib import Path
from typing import Annotated

import typer
from dandischema.models import Asset, Dandiset, PublishedAsset, PublishedDandiset
from pydantic import ValidationError

from dandisets_linkml_status_tools.models import (
    ASSET_VALIDATION_REPORTS_ADAPTER,
    DANDI_METADATA_LIST_ADAPTER,
    DANDISET_VALIDATION_REPORTS_ADAPTER,
    AssetValidationReport,
    AssetValidationReportsType,
    Config,
    DandiMetadata,
    DandisetValidationReport,
    DandisetValidationReportsType,
    LogLevel,
)
from dandisets_linkml_status_tools.tools import (
    create_or_replace_dir,
    get_direct_subdirs,
    pydantic_validate,
    write_reports,
)
from dandisets_linkml_status_tools.tools.jsonschema import err_lst, jsonschema_validator

logger = logging.getLogger(__name__)

# Configuration settings for this app (to be initialized in the main function)
config: Config

app = typer.Typer()


@app.callback()
def main(
    output_dir_path: Annotated[
        Path,
        typer.Option("--output-dir-path", "-o", help="Path of the output directory"),
    ] = Path("reports"),
    log_level: Annotated[
        LogLevel, typer.Option("--log-level", "-l")
    ] = LogLevel.WARNING,
):
    """
    Commands for generating various reports on DANDI metadata
    """
    # Store configuration settings for this app
    global config
    config = Config(output_dir_path=output_dir_path, log_level=log_level)

    # Set log level of the CLI
    logging.basicConfig(
        format="[%(asctime)s]%(levelname)s:%(name)s:%(message)s",
        level=getattr(logging, log_level.value),
    )


@app.command()
def linkml_translation(
    *,
    include_unpublished: Annotated[
        bool, typer.Option("--include-unpublished", "-u")
    ] = False,
    dandi_instance: Annotated[
        str | None,
        typer.Option(
            "--dandi-instance",
            "-i",
            help="Download metadata from this DANDI instance. Defaults to dandi.",
        ),
    ] = None,
    converted_dir: Annotated[
        Path,
        typer.Option(
            exists=True,
            file_okay=False,
            help="Trusted linkml-auto-converted checkout. Executes dandischema/models_linkml.py.",
        ),
    ],
    replay: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            file_okay=False,
            help="Read every saved ID/version/metadata.yaml under this directory.",
        ),
    ] = None,
    simulate_publication: Annotated[
        bool,
        typer.Option(
            help="Check copies of saved drafts before and after adding publication fields."
        ),
    ] = False,
    asset_manifest: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Read metadata from a local assets.jsonld file without downloading the Assets.",
        ),
    ] = None,
    all_versions: Annotated[
        bool, typer.Option(help="Fetch every published version in addition to drafts.")
    ] = False,
):
    """Compare DANDI and LinkML validation results for Dandisets or Assets."""
    from dandisets_linkml_status_tools.translation import run_translation

    if simulate_publication and not (asset_manifest or replay):
        raise typer.BadParameter(
            "Use --simulate-publication with --replay or --asset-manifest."
        )
    if asset_manifest:
        if replay or include_unpublished or all_versions or dandi_instance is not None:
            raise typer.BadParameter(
                "Use --asset-manifest without replay or Dandiset selection options. "
                "Omit --replay, --include-unpublished, --all-versions and --dandi-instance."
            )
        run_translation(
            config["output_dir_path"] / "linkml_translation" / "assets",
            "dandi",
            False,
            False,
            None,
            converted_dir,
            asset_manifest=asset_manifest,
            simulate_publication=simulate_publication,
        )
        return

    if replay and (include_unpublished or all_versions):
        raise typer.BadParameter(
            "Replay already includes every saved version. Omit live selection flags."
        )
    from urllib.parse import quote

    if dandi_instance is None:
        dandi_instance = "dandi"
    if dandi_instance.startswith(("https://", "http://")):
        directory = quote(dandi_instance, safe="")
    elif (
        not dandi_instance.isascii()
        or not dandi_instance.replace("-", "").replace("_", "").isalnum()
    ):
        raise typer.BadParameter("Expected a DANDI instance name.")
    else:
        directory = dandi_instance
    output = config["output_dir_path"] / "linkml_translation" / directory
    run_translation(
        output,
        dandi_instance,
        include_unpublished,
        all_versions,
        replay,
        converted_dir,
        simulate_publication=simulate_publication,
    )


# Subdirectory for reports on manifests
MANIFESTS_REPORTS_SUBDIR = Path("manifests")

# metadata file names
DANDISET_FILE_NAME = "dandiset.jsonld"  # File with dandiset metadata
ASSETS_FILE_NAME = "assets.jsonld"  # File with assets metadata

DANDISET_VALIDATION_REPORTS_FILE_NAME = "dandiset_validation_reports.json"
ASSET_VALIDATION_REPORTS_FILE_NAME = "asset_validation_reports.json"

# Relative path to the dandiset validation reports file
DANDISET_VALIDATION_REPORTS_FILE: Path = (
    MANIFESTS_REPORTS_SUBDIR / DANDISET_VALIDATION_REPORTS_FILE_NAME
)
# Relative path to the asset validation reports file
ASSET_VALIDATION_REPORTS_FILE: Path = (
    MANIFESTS_REPORTS_SUBDIR / ASSET_VALIDATION_REPORTS_FILE_NAME
)


@app.command()
def manifests(
    *,
    manifest_path: Annotated[
        Path, typer.Argument(help="Path of the directory containing dandiset manifests")
    ],
):
    """
    Generate reports of validations of metadata in dandiset manifests
    """

    # Directory and file paths for reports
    output_dir: Path = config["output_dir_path"]
    reports_dir_path = output_dir / MANIFESTS_REPORTS_SUBDIR
    dandiset_validation_reports_file_path = (
        output_dir / DANDISET_VALIDATION_REPORTS_FILE
    )
    asset_validation_reports_file_path = output_dir / ASSET_VALIDATION_REPORTS_FILE

    jsonschema_validator_with_format = partial(jsonschema_validator, check_format=True)
    dandiset_jsonschema_validator = jsonschema_validator_with_format(
        Dandiset.model_json_schema()
    )
    published_dandiset_jsonschema_validator = jsonschema_validator_with_format(
        PublishedDandiset.model_json_schema()
    )
    asset_jsonschema_validator = jsonschema_validator_with_format(
        Asset.model_json_schema()
    )
    published_asset_jsonschema_validator = jsonschema_validator_with_format(
        PublishedAsset.model_json_schema()
    )

    def add_dandiset_validation_report_if_err() -> None:
        """
        Add a `DandisetValidationReport` object to `dandiset_validation_reports`
        if the current dandiset version directory contains a dandiset metadata file
        and a validation of the dandiset metadata produces an error.

        Note: A validation report is only added if the dandiset metadata fails
            validation
        """
        dandiset_metadata_file_path = version_dir / DANDISET_FILE_NAME

        # Return immediately if the dandiset metadata file does not exist in the current
        # dandiset version directory
        if not dandiset_metadata_file_path.is_file():
            return

        # Get the Pydantic model to validate against
        if dandiset_version == "draft":
            model = Dandiset
            j_validator = dandiset_jsonschema_validator
        else:
            model = PublishedDandiset
            j_validator = published_dandiset_jsonschema_validator

        dandiset_metadata = json.loads(dandiset_metadata_file_path.read_text())
        pydantic_validation_errs = pydantic_validate(dandiset_metadata, model)
        jsonschema_validation_errs = err_lst(j_validator, dandiset_metadata)

        if any((pydantic_validation_errs, jsonschema_validation_errs)):
            dandiset_validation_reports[dandiset_identifier][dandiset_version] = (
                DandisetValidationReport(
                    dandiset_identifier=dandiset_identifier,
                    dandiset_version=dandiset_version,
                    pydantic_validation_errs=pydantic_validation_errs,
                    jsonschema_validation_errs=jsonschema_validation_errs,
                )
            )

            logger.info(
                "Dandiset %s:%s: Generated and added a dandiset validation report",
                dandiset_identifier,
                dandiset_version,
            )
        else:
            logger.info(
                "Dandiset %s:%s: dandiset metadata is valid",
                dandiset_identifier,
                dandiset_version,
            )

    def add_asset_validation_reports_if_err() -> None:
        """
        Add `AssetValidationReport` objects to `asset_validation_reports` if the
        current dandiset version directory contains an assets metadata file and
        a validation of some instance of asset metadata produces an error.

        Note: Validation reports are only added for instances of asset metadata that
            fail a validation
        """
        assets_metadata_file_path = version_dir / ASSETS_FILE_NAME

        # Return immediately if the assets metadata file does not exist in the current
        # dandiset version directory
        if not assets_metadata_file_path.is_file():
            return

        # Get the Pydantic model to validate against
        if dandiset_version == "draft":
            model = Asset
            j_validator = asset_jsonschema_validator
        else:
            model = PublishedAsset
            j_validator = published_asset_jsonschema_validator

        # JSON string read from the assets metadata file
        assets_metadata_json = assets_metadata_file_path.read_text()

        try:
            # Assets metadata as a list of dictionaries
            assets_metadata_python: list[DandiMetadata] = (
                DANDI_METADATA_LIST_ADAPTER.validate_json(assets_metadata_json)
            )
        except ValidationError as e:
            msg = (
                f"The assets metadata file for "
                f"{dandiset_identifier}:{dandiset_version} is of unexpected format."
            )
            raise RuntimeError(msg) from e

        for idx, asset_metadata in enumerate(assets_metadata_python):
            asset_id = asset_metadata.get("id")
            asset_path = asset_metadata.get("path")
            pydantic_validation_errs = pydantic_validate(asset_metadata, model)
            jsonschema_validation_errs = err_lst(j_validator, asset_metadata)

            if any((pydantic_validation_errs, jsonschema_validation_errs)):
                r = AssetValidationReport(
                    dandiset_identifier=dandiset_identifier,
                    dandiset_version=dandiset_version,
                    asset_id=asset_id,
                    asset_path=asset_path,
                    asset_idx=idx,
                    pydantic_validation_errs=pydantic_validation_errs,
                    jsonschema_validation_errs=jsonschema_validation_errs,
                )
                asset_validation_reports.append(r)

                logger.info(
                    "Dandiset %s:%s: Added validation report for asset %sat index %d",
                    r.dandiset_identifier,
                    r.dandiset_version,
                    f"{r.asset_id} " if r.asset_id else "",
                    r.asset_idx,
                )

    dandiset_validation_reports: DandisetValidationReportsType = defaultdict(dict)
    asset_validation_reports = AssetValidationReportsType()
    for dandiset_dir in get_direct_subdirs(manifest_path):
        # === In a dandiset directory ===
        dandiset_identifier = dandiset_dir.name

        for version_dir in get_direct_subdirs(dandiset_dir):
            # === In a dandiset version directory ===
            dandiset_version = version_dir.name

            add_dandiset_validation_report_if_err()
            add_asset_validation_reports_if_err()

    # Ensure directory for reports exists
    logger.info("Creating report directory: %s", reports_dir_path)
    create_or_replace_dir(reports_dir_path)

    # Write the dandiset validation reports to a file
    write_reports(
        dandiset_validation_reports_file_path,
        dandiset_validation_reports,
        DANDISET_VALIDATION_REPORTS_ADAPTER,
    )
    logger.info(
        "Wrote dandiset validation reports to %s",
        dandiset_validation_reports_file_path,
    )

    # Write the asset validation reports to a file
    write_reports(
        asset_validation_reports_file_path,
        asset_validation_reports,
        ASSET_VALIDATION_REPORTS_ADAPTER,
    )
    logger.info(
        "Wrote asset validation reports to %s",
        asset_validation_reports_file_path,
    )


@app.command("diff-manifests-reports")
def diff_manifests_reports_(
    reports_dir1_path: Annotated[
        Path,
        typer.Argument(
            help="Path of the directory containing the first set of reports for "
            "contrast"
        ),
    ],
    reports_dir2_path: Annotated[
        Path,
        typer.Argument(
            help="Path of the directory containing the second set of reports for "
            "contrast"
        ),
    ],
):
    """
    Generate a report of differences between two sets of reports on the same manifests
    """
    from dandisets_linkml_status_tools.cmd_funcs.diff_manifests_reports import (
        diff_manifests_reports,
    )

    diff_manifests_reports(
        reports_dir1_path, reports_dir2_path, config["output_dir_path"]
    )


@app.command("migrate-manifests-dandisets")
def migrate_manifests_dandisets_(
    *,
    manifest_path: Annotated[
        Path, typer.Argument(help="Path of the directory containing dandiset manifests")
    ],
):
    """
    Migrate `Dandiset` metadata in manifests to the latest version of the `Dandiset`
    model
    """
    from dandisets_linkml_status_tools.cmd_funcs.migrate_manifests_dandisets import (
        migrate_manifests_dandisets,
    )

    migrate_manifests_dandisets(manifest_path, config["output_dir_path"])
