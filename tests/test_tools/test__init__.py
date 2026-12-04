
from datetime import datetime, timezone

import pytest
from dandi.dandiapi import VersionStatus
from jsonschema import ValidationError
from linkml.validator.report import Severity, ValidationResult

from dandisets_linkml_status_tools.models import JsonschemaValidationErrorType
from dandisets_linkml_status_tools.tools import (
    compile_dandiset_linkml_translation_report,
    gen_schema_rep_ref,
    get_linkml_err_counts,
    output_reports,
)


@pytest.mark.parametrize(
    ("error_types", "expected_counts"),
    [
        ([], []),
        (
            [
                JsonschemaValidationErrorType("integer", 1),
                JsonschemaValidationErrorType("integer", 2),
                JsonschemaValidationErrorType("string", "hello"),
            ],
            [
                (JsonschemaValidationErrorType("integer", 1), 1),
                (JsonschemaValidationErrorType("integer", 2), 1),
                (JsonschemaValidationErrorType("string", "hello"), 1),
            ],
        ),
        (
            [
                JsonschemaValidationErrorType("integer", 1),
                JsonschemaValidationErrorType("integer", 1),
                JsonschemaValidationErrorType("integer", 1),
            ],
            [(JsonschemaValidationErrorType("integer", 1), 3)],
        ),
        (
            [
                JsonschemaValidationErrorType("integer", 1),
                JsonschemaValidationErrorType("string", "hello"),
                JsonschemaValidationErrorType("string", "hello"),
                JsonschemaValidationErrorType("integer", 2),
                JsonschemaValidationErrorType("integer", 1),
                JsonschemaValidationErrorType("array", [1, 2, 3]),
                JsonschemaValidationErrorType("array", (1, 2, 3)),
            ],
            [
                (JsonschemaValidationErrorType("array", [1, 2, 3]), 1),
                (JsonschemaValidationErrorType("array", (1, 2, 3)), 1),
                (JsonschemaValidationErrorType("integer", 1), 2),
                (JsonschemaValidationErrorType("integer", 2), 1),
                (JsonschemaValidationErrorType("string", "hello"), 2),
            ],
        ),
    ],
)
def test_get_linkml_err_counts(
    error_types: list[JsonschemaValidationErrorType],
    expected_counts: list[tuple[JsonschemaValidationErrorType, int]],
):
    """
    Test the `get_linkml_err_counts` function

    :param error_types: A list of JSON schema validation error types
    :param expected_counts: A list of tuples of JSON schema validation error types
        and their expected counts
    """
    errs = []
    for t in error_types:
        jsonschema_validation_error = ValidationError(
            message="An artificial error",
            validator=t.validator,
            validator_value=t.validator_value,
        )
        validation_result = ValidationResult(
            type="jsonschema",
            severity=Severity.ERROR,
            message="What need to be fixed",
            source=jsonschema_validation_error,
        )
        errs.append(validation_result)

    counts = get_linkml_err_counts(errs)
    assert counts == expected_counts


@pytest.mark.ai_generated
@pytest.mark.parametrize("is_dandiset_published", [False, True])
def test_compile_dandiset_linkml_translation_report(
    mocker, *, is_dandiset_published: bool
):
    """
    Verify that a report can be compiled, for a draft as well as for a published
    version, i.e., that both the Pydantic model and the corresponding class in the
    LinkML schema translated from the installed `dandischema` can be validated against
    """
    version_id = "0.260101.0000" if is_dandiset_published else "draft"
    dandiset = mocker.Mock(identifier="000001", version_id=version_id)
    dandiset.get_raw_metadata.return_value = {
        "@context": "https://example.com/context.json",
        "id": f"DANDI:000001/{version_id}",
        "name": "A dandiset with (mostly) missing metadata",
    }
    dandiset.get_version.return_value = mocker.Mock(
        status=VersionStatus.VALID, modified=datetime.now(tz=timezone.utc)
    )

    report = compile_dandiset_linkml_translation_report(
        dandiset, is_dandiset_published=is_dandiset_published
    )

    assert report.dandiset_version == version_id
    assert "@context" not in report.dandiset_metadata
    # Required fields are missing, and both validations are to tell so
    assert report.pydantic_validation_errs
    assert report.linkml_validation_errs


@pytest.mark.ai_generated
def test_output_reports_schema_rep_failure(mocker, tmp_path):
    """
    Verify that a failure of LinkML to generate a representation of the schema is
    reported in the summary instead of costing the reports altogether
    """

    def gen_rep(fmt: str) -> str:
        if fmt == "shacl":
            msg = "`a` and\n`b` are mutually exclusive"
            raise ValueError(msg)
        return f"{fmt} representation"

    mocker.patch(
        "dandisets_linkml_status_tools.tools.gen_dandi_linkml_schema_rep", gen_rep
    )
    output_path = tmp_path / "reports"

    output_reports([], output_path)

    assert (output_path / "dandi-linkml-schema.yml").is_file()
    owl = output_path / "dandi-linkml-schema.owl.ttl"
    assert owl.read_text() == "owl representation"
    assert not (output_path / "dandi-linkml-schema.shacl.ttl").exists()

    summary = (output_path / "summary.md").read_text().splitlines()
    assert "- [DANDI LinkML schema as OWL](./dandi-linkml-schema.owl.ttl)" in summary
    assert (
        "- DANDI LinkML schema as SHACL: **failed to generate**: "
        "`ValueError: 'a' and 'b' are mutually exclusive`"
    ) in summary


@pytest.mark.ai_generated
def test_gen_schema_rep_ref_long_failure():
    """
    Verify that a long description of a failure is truncated
    """
    ref = gen_schema_rep_ref("SHACL", "schema.shacl.ttl", "x" * 1000)

    assert ref.endswith(f": `{'x' * 300}...`\n")
