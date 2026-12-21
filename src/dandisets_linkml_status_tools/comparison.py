"""Compare the source and candidate validators on Dandiset metadata."""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, TypedDict

from dandischema import models
from dandischema.metadata import migrate
from jsonschema import Draft202012Validator
from jsonschema.validators import validator_for
from linkml.validator import Validator
from linkml.validator.plugins import JsonschemaValidationPlugin
from linkml.validator.report import Severity
from pydantic import BaseModel, ValidationError

ValidatorName = Literal["source", "direct", "linkml", "generated"]
Stage = Literal["raw", "migrated", "normalized"]
VALIDATORS: tuple[ValidatorName, ...] = ("source", "direct", "linkml", "generated")


class Outcome(TypedDict):
    status: Literal["accept", "reject", "error", "skip"]
    errors: list[str]


def _validation_outcome(messages: Iterable[str]) -> Outcome:
    errors = [_concise(message) for message in messages]
    return {"status": "reject" if errors else "accept", "errors": errors}


def _concise(message: str) -> str:
    message = " ".join(message.split())
    return message if len(message) <= 300 else message[:297] + "..."


def _path_message(path: Iterable[object], message: str) -> str:
    pointer = "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in path)
    return f"/{pointer}: {message}"


def _error(exc: Exception, step: str = "Validation") -> Outcome:
    return {
        "status": "error",
        "errors": [_concise(f"{step} failed. {type(exc).__name__}: {exc}")],
    }


def _unavailable(reason: str) -> dict[ValidatorName, Outcome]:
    return {name: {"status": "skip", "errors": [reason]} for name in VALIDATORS}


def _validate_model(
    model: type[BaseModel], metadata: dict
) -> tuple[Outcome, BaseModel | None]:
    try:
        instance = model.model_validate(metadata)
    except ValidationError as exc:
        return _validation_outcome(
            _path_message(error["loc"], error["msg"])
            for error in exc.errors(include_url=False, include_input=False)
        ), None
    except Exception as exc:
        return _error(exc), None
    return _validation_outcome(()), instance


class Comparator:
    """Reuse the same validators across all records in a comparison."""

    def __init__(self, schema: Path, direct: Path, generated: type[BaseModel]) -> None:
        if models.Dandiset.__module__ == "dandischema.models_linkml":
            raise ValueError(
                "Install the original dandischema as the source. Pass generated files via --converted-dir."
            )
        direct_schema = json.loads(direct.read_text(encoding="utf-8"))
        validator_class = validator_for(direct_schema, default=Draft202012Validator)
        validator_class.check_schema(direct_schema)
        self._direct = validator_class(direct_schema)
        self._linkml = Validator(
            schema, validation_plugins=[JsonschemaValidationPlugin()]
        )
        self._generated = generated
        self._published = getattr(models, "PublishedDandiset", models.Dandiset)

    def compare(
        self, metadata: dict, published: bool
    ) -> dict[Stage, dict[ValidatorName, Outcome]]:
        raw = dict(metadata)
        raw.pop("@context", None)
        source = self._published if published else models.Dandiset
        raw_outcomes, _ = self._validate(raw, source)
        try:
            migrated = migrate(raw, skip_validation=True)
        except Exception as exc:
            migrated_outcomes = _unavailable("Migration failed.")
            migrated_outcomes["source"] = _error(exc, "Migration")
            return {
                "raw": raw_outcomes,
                "migrated": migrated_outcomes,
                "normalized": _unavailable("Migration failed."),
            }

        migrated_outcomes, instance = self._validate(migrated, source)
        if instance is None:
            normalized_outcomes = _unavailable(
                "Normalization requires a valid source model instance."
            )
        else:
            try:
                normalized = instance.model_dump(
                    mode="json", by_alias=True, exclude_none=True
                )
            except Exception as exc:
                normalized_outcomes = _unavailable("Normalization failed.")
                normalized_outcomes["source"] = _error(exc, "Normalization")
            else:
                normalized_outcomes, _ = self._validate(normalized, source)
        return {
            "raw": raw_outcomes,
            "migrated": migrated_outcomes,
            "normalized": normalized_outcomes,
        }

    def _validate(
        self, metadata: dict, source: type[BaseModel]
    ) -> tuple[dict[ValidatorName, Outcome], BaseModel | None]:
        source_outcome, instance = _validate_model(source, metadata)
        generated_outcome, _ = _validate_model(self._generated, metadata)
        try:
            direct_outcome = _validation_outcome(
                _path_message(error.absolute_path, error.message)
                for error in self._direct.iter_errors(metadata)
            )
        except Exception as exc:
            direct_outcome = _error(exc)
        try:
            linkml_outcome = _validation_outcome(
                _path_message(result.source.absolute_path, result.source.message)
                if result.source is not None
                else result.message
                for result in self._linkml.iter_results(
                    metadata, target_class="Dandiset"
                )
                if result.severity in (Severity.ERROR, Severity.FATAL)
            )
        except Exception as exc:
            linkml_outcome = _error(exc)
        return {
            "source": source_outcome,
            "direct": direct_outcome,
            "linkml": linkml_outcome,
            "generated": generated_outcome,
        }, instance
