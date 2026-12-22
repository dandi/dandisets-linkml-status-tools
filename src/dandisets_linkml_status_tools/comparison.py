"""Compare the source and candidate validators on Dandiset and Asset metadata."""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, TypedDict

from dandischema import models
from dandischema.metadata import migrate
from dandischema.utils import TransitionalGenerateJsonSchema
from jsonschema.protocols import Validator
from pydantic import BaseModel, ValidationError

from .publication import prepare
from .tools.jsonschema import jsonschema_validator

ValidatorName = Literal[
    "source", "original_json", "direct", "pydantic_json", "generated"
]
Stage = Literal["raw", "migrated", "normalized", "publication"]
JSONSCHEMA_CHECK_FORMAT = True
VALIDATORS: tuple[ValidatorName, ...] = (
    "source",
    "original_json",
    "direct",
    "pydantic_json",
    "generated",
)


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


def _validate_json(validator: Validator, metadata: dict) -> Outcome:
    try:
        return _validation_outcome(
            _path_message(error.absolute_path, error.message)
            for error in validator.iter_errors(metadata)
        )
    except Exception as exc:
        return _error(exc)


def raw_metadata(metadata: dict) -> dict:
    raw = dict(metadata)
    raw.pop("@context", None)
    return raw


class Comparator:
    """Reuse the same validators across all records in a comparison."""

    def __init__(
        self,
        direct: Path,
        pydantic_json: Path,
        generated: type[BaseModel],
        *,
        asset: bool = False,
        simulate_publication: bool = False,
    ) -> None:
        self._source = models.Asset if asset else models.Dandiset
        if self._source.__module__ == "dandischema.models_linkml":
            raise ValueError(
                "Install the original dandischema as the source. Pass generated files via --converted-dir."
            )
        self.simulate_publication = simulate_publication
        self._published = getattr(
            models, "PublishedAsset" if asset else "PublishedDandiset", self._source
        )
        self._asset = asset
        # Match dandischema.metadata.publish_model_schemata, including its handling of nulls.
        self.original_json = {
            model: jsonschema_validator(
                model.model_json_schema(
                    schema_generator=TransitionalGenerateJsonSchema
                ),
                check_format=JSONSCHEMA_CHECK_FORMAT,
            )
            for model in dict.fromkeys((self._source, self._published))
        }
        self._direct, self._pydantic_json = (
            jsonschema_validator(
                json.loads(path.read_text(encoding="utf-8")),
                check_format=JSONSCHEMA_CHECK_FORMAT,
            )
            for path in (direct, pydantic_json)
        )
        self._generated = generated

    def compare(
        self, metadata: dict, published: bool
    ) -> dict[Stage, dict[ValidatorName, Outcome]]:
        raw = raw_metadata(metadata)
        source = self._published if published else self._source
        raw_outcomes, raw_instance = self._validate(raw, source)
        report: dict[Stage, dict[ValidatorName, Outcome]] = {"raw": raw_outcomes}
        if self._asset:
            report["migrated"] = _unavailable(
                "The tools cannot migrate Asset metadata."
            )
            report["normalized"] = self._normalize(raw_instance, source)
            if self.simulate_publication:
                report["publication"] = (
                    _unavailable("This Asset already has a publication date.")
                    if raw.get("datePublished") is not None
                    else self._simulate(raw)
                )
            return report
        try:
            migrated = migrate(raw, skip_validation=True)
        except Exception as exc:
            migrated_outcomes = _unavailable("Migration failed.")
            migrated_outcomes["source"] = _error(exc, "Migration")
            report["migrated"] = migrated_outcomes
            report["normalized"] = _unavailable("Migration failed.")
            if self.simulate_publication and not published:
                report["publication"] = _unavailable("Migration failed.")
            return report

        report["migrated"], instance = self._validate(migrated, source)
        report["normalized"] = self._normalize(instance, source)
        if self.simulate_publication and not published:
            report["publication"] = self._simulate(migrated)
        return report

    def _simulate(self, metadata: dict) -> dict[ValidatorName, Outcome]:
        try:
            prepared = prepare(metadata, asset=self._asset)
        except ValueError as exc:
            return _unavailable(str(exc))
        return self._validate(prepared, self._published)[0]

    def _normalize(
        self, instance: BaseModel | None, source: type[BaseModel]
    ) -> dict[ValidatorName, Outcome]:
        if instance is None:
            return _unavailable(
                "Only records that the original Pydantic model accepts can be normalized."
            )
        try:
            normalized = instance.model_dump(
                mode="json", by_alias=True, exclude_none=True
            )
        except Exception as exc:
            outcomes = _unavailable("Normalization failed.")
            outcomes["source"] = _error(exc, "Normalization")
            return outcomes
        outcomes, _ = self._validate(normalized, source)
        return outcomes

    def _validate(
        self, metadata: dict, source: type[BaseModel]
    ) -> tuple[dict[ValidatorName, Outcome], BaseModel | None]:
        source_outcome, instance = _validate_model(source, metadata)
        generated_outcome, _ = _validate_model(self._generated, metadata)
        return {
            "source": source_outcome,
            "original_json": _validate_json(self.original_json[source], metadata),
            "direct": _validate_json(self._direct, metadata),
            "pydantic_json": _validate_json(self._pydantic_json, metadata),
            "generated": generated_outcome,
        }, instance
