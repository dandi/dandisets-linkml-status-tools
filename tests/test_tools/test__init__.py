import pytest
from jsonschema import ValidationError
from linkml.validator.report import Severity, ValidationResult

from dandisets_linkml_status_tools.models import JsonschemaValidationErrorType
from dandisets_linkml_status_tools.tools import (
    append_schema_links,
    gen_schema_rep_ref,
    get_linkml_err_counts,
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
def test_output_reports_schema_rep_failure(mocker, tmp_path):
    """
    Verify that a failure of LinkML to generate a representation of the schema is
    reported in the summary instead of costing the reports altogether
    """

    def gen_rep(schema, fmt: str) -> str:
        if fmt == "shacl":
            msg = "`a` and\n`b` are mutually exclusive"
            raise ValueError(msg)
        return f"{fmt} representation"

    mocker.patch(
        "dandisets_linkml_status_tools.tools.gen_dandi_linkml_schema_rep", gen_rep
    )
    output_path = tmp_path / "reports"

    output_path.mkdir()
    append_schema_links(
        output_path,
        tmp_path / "models.yaml",
        {"Direct JSON Schema": tmp_path / "dandiset.json"},
    )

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
