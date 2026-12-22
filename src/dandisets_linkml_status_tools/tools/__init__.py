import json
import logging
from collections import Counter
from collections.abc import Iterable
from functools import partial
from itertools import chain
from pathlib import Path
from shutil import rmtree
from typing import Any, Literal, NamedTuple

from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.validator.report import ValidationResult
from pydantic import BaseModel, TypeAdapter, ValidationError
from yaml import dump as yaml_dump

from dandisets_linkml_status_tools.models import (
    JsonschemaValidationErrorType,
    LinkmlValidationErrsType,
    PydanticValidationErrsType,
    ValidationReportsType,
)

try:
    # Import the C-based YAML dumper if available
    from yaml import CSafeDumper as SafeDumper
except ImportError:
    # Otherwise, import the Python-based YAML dumper
    from yaml import SafeDumper  # type: ignore

logger = logging.getLogger(__name__)

# A callable that sorts a given iterable of strings in a case-insensitive manner
isorted = partial(sorted, key=str.casefold)


def iter_direct_subdirs(dir_path: Path) -> Iterable[Path]:
    """
    Get an iterable of the direct subdirectories of a given directory

    :param dir_path: The path of the given directory
    :return: The iterable of the direct subdirectories of the given directory.
        Note: The subdirectories are yielded in arbitrary order.
    :raises: ValueError if the given path doesn't point to a directory
    """
    if not dir_path.is_dir():
        raise ValueError(f"The given path is not a directory: {dir_path}")
    return (p for p in dir_path.iterdir() if p.is_dir())


def get_direct_subdirs(dir_path: Path) -> list[Path]:
    """
    Get a list of the direct subdirectories of a given directory

    :param dir_path: The path of the given directory
    :return: The list of the direct subdirectories of the given directory in sorted
        order by the final component of their path
    :raises: ValueError if the given path doesn't point to a directory
    """
    return sorted(iter_direct_subdirs(dir_path), key=lambda p: p.name)


def pydantic_validate(data: Any, model: type[BaseModel]) -> list:
    """
    Validate a given data instance against a Pydantic model

    :param data: The data instance to be validated
    :param model: The Pydantic model to validate the data against
    :return: A list of errors encountered in the validation.
        In the case of validation failure, this is the deserialization of the JSON
        string returned by the Pydantic `ValidationError.json()` method.
        In the case of validation success, this is an empty list.
    """
    try:
        model.model_validate(data)
    except ValidationError as e:
        return json.loads(e.json())

    return []


def write_reports(
    file_path: Path, reports: ValidationReportsType, type_adapter: TypeAdapter
) -> None:
    """
    Write a given collection of validation reports to a specified file

    :param file_path: The path specifying the file to write the reports to
    :param reports: The collection of validation reports to write
    :param type_adapter: The type adapter to use for serializing the collection of
        reports
    """
    file_path.write_bytes(type_adapter.dump_json(reports, indent=2))


def read_reports(file: Path, type_adapter: TypeAdapter) -> ValidationReportsType:
    """
    Read a collection of validation reports from a specified file

    :param file: The path of the file to read the reports from
    :param type_adapter: The type adapter to use for deserializing the collection of
        reports
    :return: The collection of validation reports read from the file
    """
    return type_adapter.validate_json(file.read_bytes())


def gen_dandi_linkml_schema_rep(schema: Path, fmt: Literal["owl", "shacl"]) -> str:
    generator = OwlSchemaGenerator if fmt == "owl" else ShaclGenerator
    return generator(str(schema)).serialize()


def get_pydantic_err_counts(errs: PydanticValidationErrsType) -> Counter[str]:
    """
    Get a `Counter` object that counts the Pydantic validation errors by type

    :param errs: The list of Pydantic validation errors to be counted
    :return: The `Counter` object
    """
    return Counter(isorted(e["type"] for e in errs))


class _JsonschemaValidationErrorCounts(NamedTuple):
    """
    A record of the counts of individual types of JSON schema validation error
    """

    types: list[JsonschemaValidationErrorType]
    """
    The unique types of JSON schema validation errors
    """

    counts: list[int]
    """
    The corresponding counts, by index, of the types of JSON schema validation errors
    """


def get_linkml_err_counts(
    errs: LinkmlValidationErrsType,
) -> list[tuple[JsonschemaValidationErrorType, int]]:
    """
    Counts given LinkML validation errors by type

    :param errs: A list of LinkML validation errors to be counted
    :return: A list of tuples where each tuple contains a
        `JsonschemaValidationErrorType` object and the count of the errors of the type
        represented by that object
    """

    def count_err(e_: ValidationResult) -> None:
        validator = e_.source.validator
        err_type = JsonschemaValidationErrorType(validator, e_.source.validator_value)

        if validator in counter:
            for i, t in enumerate(counter[validator].types):
                if t == err_type:
                    counter[validator].counts[i] += 1
                    break
            else:
                counter[validator].types.append(err_type)
                counter[validator].counts.append(1)
        else:
            counter[validator] = _JsonschemaValidationErrorCounts(
                types=[err_type], counts=[1]
            )

    def compile_counts() -> list[tuple[JsonschemaValidationErrorType, int]]:
        def sorting_key(
            c: tuple[JsonschemaValidationErrorType, int],
        ) -> tuple[str, int]:
            return c[0].validator, -c[1]

        return sorted(
            chain.from_iterable(zip(t, c, strict=False) for t, c in counter.values()),
            key=sorting_key,
        )

    # A dictionary that keeps the counts of individual types of JSON schema validation
    # errors. The keys of the dictionary are the `validator` of
    # the `JsonschemaValidationErrorType` objects, and the values are
    # the `_JsonschemaValidationErrorCounts` that tallies the errors represented by
    # `JsonschemaValidationErrorType` objects with the same `validator` value.
    counter: dict[str, _JsonschemaValidationErrorCounts] = {}

    for e in errs:
        count_err(e)

    return compile_counts()


def output_dandi_linkml_schema_rep(
    schema: Path, output_path: Path, fmt: Literal["owl", "shacl"]
) -> str | None:
    """
    Output the DANDI LinkML schema representation, in a specified format, to a file

    :param output_path: The path specifying the location of the file
    :param fmt: The format of the representation to be output.
        Must be either `"owl"` or `"shacl"`.
    :return: `None` if the representation has been output. Otherwise, i.e., if
        LinkML failed to generate the representation from the schema,
        a description of the failure. In that case, no file is written.

    Note: A failure to generate a representation is a finding about the translated
        schema, and it is for the caller to report it, as the validation reports,
        which don't depend on the representation, are.
    """
    try:
        rep = gen_dandi_linkml_schema_rep(schema, fmt)
    except Exception as e:
        logger.exception(
            "Failed to generate the DANDI LinkML schema representation in %s format",
            fmt,
        )
        return f"{type(e).__name__}: {e}"

    output_path.write_text(rep)
    logger.info(
        "Output the DANDI LinkML schema representation in %s format to %s",
        fmt,
        output_path,
    )
    return None


# The max length of the description of a failure given in the summary
MAX_FAILURE_LEN = 300


def gen_schema_rep_ref(label: str, fname: str, failure: str | None) -> str:
    """
    Generate the line of the summary referencing a representation of the DANDI
    LinkML schema

    :param label: The label of the representation, e.g., `"OWL"`
    :param fname: The name of the file of the representation
    :param failure: The description of the failure to generate the representation
        or `None` if the representation has been generated
    :return: The line, ending in a newline
    """
    if failure is None:
        return f"- [DANDI LinkML schema as {label}](./{fname})\n"

    # Keep it in one line, of a bounded length, and from ending the code span
    failure = " ".join(failure.split()).replace("`", "'")
    if len(failure) > MAX_FAILURE_LEN:
        failure = failure[:MAX_FAILURE_LEN] + "..."
    return f"- DANDI LinkML schema as {label}: **failed to generate**: `{failure}`\n"


def append_schema_links(output: Path, schema: Path, schemas: dict[str, Path]) -> None:
    with (output / "summary.md").open("a", encoding="utf-8") as summary:
        summary.write(f"\n## Schemas\n\n- [LinkML](./{schema.name})\n")
        for label, path in schemas.items():
            summary.write(f"- [{label}](./{path.name})\n")
        for fmt in ("owl", "shacl"):
            filename = f"dandi-linkml-schema.{fmt}.ttl"
            failure = output_dandi_linkml_schema_rep(schema, output / filename, fmt)
            summary.write(gen_schema_rep_ref(fmt.upper(), filename, failure))


def create_or_replace_dir(dir_path: Path):
    """
    Create or replace a directory at a given path

    :param dir_path: The path to the directory to be created or replaced. If `dir_path`
        does not point to any existing object, a new directory will be created at the
        path. If `dir_path` points to an existing object, this object must be a
        directory (not a file or a symlink), and it will be removed and replaced with a
        new directory.
    """
    # Remove the existing report output directory if it exists
    if dir_path.exists():
        logger.info("Found existing directory: %s", dir_path)
        rmtree(dir_path)
        logger.info("Deleted existing directory: %s", dir_path)

    # Create a directory at the given path
    dir_path.mkdir(parents=True)
    logger.info("Created directory: %s", dir_path)


def write_data(
    data: Any,
    output_dir: Path,
    base_file_name: str,
    data_adapter: TypeAdapter | None = None,
) -> None:
    """
    Output given data to a JSON file and a YAML file in a given output directory

    :param data: The data to be output
    :param output_dir: The output directory to write the files to
    :param base_file_name: The base file name for the output files
    :param data_adapter: The type adapter used to serialize the data.
        If `None`, the data is considered to be a JSON-serializable Python object.
    """
    if data_adapter is None:
        serializable_data = data
    else:
        serializable_data = data_adapter.dump_python(data, mode="json")

    # Output data to a JSON file
    json_file_path = output_dir / (base_file_name + ".json")
    with json_file_path.open("w") as f:
        json.dump(serializable_data, f, indent=2)

    # Output data to a YAML file
    yaml_file_path = output_dir / (base_file_name + ".yaml")
    with yaml_file_path.open("w") as f:
        yaml_dump(serializable_data, f, Dumper=SafeDumper)


def get_validation_reports_entries(
    reports: ValidationReportsType,
) -> set[tuple[str, str]]:
    """
    Obtain the entries of a collection of validation reports

    :param reports: The collection of validation reports
    :return: The entries of the collection of validation reports as a set of tuples
        where each tuple contains the dandiset identifier and the dandiset version
    """
    entries = set()
    for dandiset_id, reports_of_specific_dandiset_id in reports.items():
        for dandiset_version in reports_of_specific_dandiset_id:
            entries.add((dandiset_id, dandiset_version))
    return entries
