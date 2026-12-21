import json
from pathlib import Path

import pytest
from dandischema import models
from pydantic import BaseModel, ConfigDict, Field

from dandisets_linkml_status_tools.comparison import Comparator

pytestmark = pytest.mark.ai_generated


class SourceDandiset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schemaVersion: str
    count_value: int = Field(alias="count")
    optional: str | None = None


class CandidateDandiset(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schemaVersion: str
    count: int


@pytest.fixture
def comparator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Comparator:
    class PublishedSourceDandiset(SourceDandiset):
        publishedBy: str

    monkeypatch.setattr(models, "Dandiset", SourceDandiset)
    monkeypatch.setattr(
        models, "PublishedDandiset", PublishedSourceDandiset, raising=False
    )
    schema = tmp_path / "models.yaml"
    schema.write_text(
        """id: https://example.org/dandi
name: dandi
imports:
  - linkml:types
classes:
  Dandiset:
    attributes:
      schemaVersion:
        range: string
        required: true
      count:
        range: integer
        required: true
""",
        encoding="utf-8",
    )
    direct = tmp_path / "dandiset.json"
    direct.write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "schemaVersion": {"type": "string", "format": "date"},
                    "count": {"type": "integer"},
                },
                "required": ["schemaVersion", "count"],
                "additionalProperties": False,
            }
        ),
        encoding="utf-8",
    )
    return Comparator(schema, direct, CandidateDandiset)


def test_normalization_uses_source_model(comparator: Comparator) -> None:
    metadata = {
        "@context": "https://example.org/dandi",
        "schemaVersion": models.DANDI_SCHEMA_VERSION,
        "count": "7",
    }
    report = comparator.compare(metadata, published=False)
    for stage in ("raw", "migrated"):
        assert report[stage]["source"] == {"status": "accept", "errors": []}
        for candidate in ("direct", "linkml", "generated"):
            result = report[stage][candidate]
            assert result["status"] == "reject"
            assert result["errors"][0].startswith("/count:")
    assert {result["status"] for result in report["normalized"].values()} == {"accept"}
    assert "@context" in metadata and metadata["count"] == "7"
    assert json.loads(json.dumps(report)) == report


def test_migration_error_keeps_raw_results(comparator: Comparator) -> None:
    report = comparator.compare(
        {"schemaVersion": "999.0.0", "count": 7}, published=False
    )
    assert {result["status"] for result in report["raw"].values()} == {"accept"}
    assert report["migrated"]["source"]["status"] == "error"
    assert report["migrated"]["direct"]["status"] == "skip"
    assert {result["status"] for result in report["normalized"].values()} == {"skip"}


def test_published_metadata_uses_published_source_model(comparator: Comparator) -> None:
    metadata = {"schemaVersion": models.DANDI_SCHEMA_VERSION, "count": 7}
    report = comparator.compare(metadata, published=True)
    assert report["migrated"]["source"]["status"] == "reject"
    assert report["migrated"]["source"]["errors"][0].startswith("/publishedBy:")
    assert report["migrated"]["generated"]["status"] == "accept"
    assert {result["status"] for result in report["normalized"].values()} == {"skip"}


def test_generated_model_cannot_be_source(monkeypatch, tmp_path):
    monkeypatch.setattr(models.Dandiset, "__module__", "dandischema.models_linkml")
    with pytest.raises(ValueError, match="original dandischema"):
        Comparator(tmp_path / "schema", tmp_path / "direct", CandidateDandiset)
