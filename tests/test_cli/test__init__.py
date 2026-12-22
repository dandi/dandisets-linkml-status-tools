import json
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest
from dandischema.consts import DANDI_SCHEMA_VERSION
from rich.text import Text
from typer.testing import CliRunner

from dandisets_linkml_status_tools import translation
from dandisets_linkml_status_tools.cli import app
from dandisets_linkml_status_tools.translation import live_records, saved_records

runner = CliRunner()
pytestmark = pytest.mark.ai_generated


@pytest.fixture
def converted(tmp_path):
    converted = tmp_path / "converted/dandischema"
    (converted / "models_linkml").mkdir(parents=True)
    (converted / "models.yaml").write_text(
        f"""id: https://example.org/dandi
name: dandi
version: {DANDI_SCHEMA_VERSION}
imports:
  - linkml:types
classes:
  Dandiset:
    attributes:
      schemaVersion:
        range: string
      name:
        range: string
        required: true
"""
    )
    (converted / "models_linkml/dandiset.json").write_text(
        json.dumps(
            {"version": DANDI_SCHEMA_VERSION, "type": "object", "required": ["name"]}
        )
    )
    (converted / "models_pydantic").mkdir()
    (converted / "models_pydantic/dandiset.json").write_text(
        json.dumps(
            {
                "properties": {"schemaVersion": {"default": DANDI_SCHEMA_VERSION}},
                "required": ["name"],
            }
        )
    )
    (converted / "models_linkml.py").write_text(
        "from pydantic import BaseModel\n"
        f"version = '{DANDI_SCHEMA_VERSION}'\n"
        "class Dandiset(BaseModel):\n    name: str\n"
    )
    return converted


@pytest.mark.parametrize(
    "name",
    [
        "models.yaml",
        "models_linkml/dandiset.json",
        "models_pydantic/dandiset.json",
        "models_linkml.py",
    ],
)
def test_mismatched_conversion(converted, name):
    path = converted / name
    path.write_text(path.read_text().replace(DANDI_SCHEMA_VERSION, "0.1.0"))
    if name != "models_linkml.py":
        (converted / "models_linkml.py").write_text(
            "raise AssertionError('Executed before checking schemas')"
        )
    result = runner.invoke(
        app,
        [
            "linkml-translation",
            "--converted-dir",
            str(converted.parent),
            "--replay",
            str(converted),
        ],
    )
    assert isinstance(result.exception, ValueError)
    assert "does not match" in str(result.exception)


def test_checkout_required():
    result = runner.invoke(app, ["linkml-translation"])
    assert result.exit_code == 2
    assert "required" in result.output.lower() or "missing" in result.output.lower()


def test_cli_replay_and_recovery(tmp_path, converted):
    archive = tmp_path / "archive"
    raw = archive / "000001/draft"
    raw.mkdir(parents=True)
    (raw / "metadata.yaml").write_text(f"schemaVersion: {DANDI_SCHEMA_VERSION}\n")
    (raw / "metadata.json").write_text('{"name":"stale"}')
    (archive / "summary.md").write_text(
        "| [000001](./000001/) | [draft](./000001/draft/metadata.yaml) | 0 | 1 | "
        "2026-01-02 | Valid | 0.8.0 |\n"
    )
    args = [
        "-o",
        str(tmp_path),
        "-l",
        "INFO",
        "linkml-translation",
        "--converted-dir",
        str(converted.parent),
        "--replay",
        str(archive),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.exception
    output = tmp_path / "linkml_translation/dandi"
    assert (output / "dandiset-pydantic.json").read_bytes() == (
        converted / "models_pydantic/dandiset.json"
    ).read_bytes()
    assert (output / "dandiset-original.json").is_file()
    assert "[Original JSON Schema](./dandiset-original.json)" in (
        output / "summary.md"
    ).read_text(encoding="utf-8")
    (record,) = saved_records(output)
    assert record["metadata"] == {"schemaVersion": DANDI_SCHEMA_VERSION}
    assert record["status"] == "Valid"
    assert record["modified"] == "2026-01-02"
    report = output / "000001/draft/comparison.json"
    original = report.read_bytes()
    assert {
        v["status"] for v in json.loads(original)["comparison"]["raw"].values()
    } == {"reject"}
    (raw / "metadata.yaml").unlink()
    result = runner.invoke(app, args)
    assert result.exit_code != 0
    assert "No Dandiset versions found" in str(result.exception)
    assert report.read_bytes() == original


def test_replay_provenance_identifies_inputs(tmp_path, converted, monkeypatch):
    archive = tmp_path / "archive"
    draft = archive / "000001/draft/metadata.yaml"
    published = archive / "000001/0.1.0/metadata.yaml"
    for path in (draft, published):
        path.parent.mkdir(parents=True)
        path.write_text(f"schemaVersion: {DANDI_SCHEMA_VERSION}\nname: example\n")

    def provenance():
        result = runner.invoke(
            app,
            [
                "-o",
                str(tmp_path),
                "linkml-translation",
                "--converted-dir",
                str(converted.parent),
                "--replay",
                str(archive),
            ],
        )
        assert result.exit_code == 0, result.exception
        summary = tmp_path / "linkml_translation/dandi/summary.json"
        return json.loads(summary.read_text())["provenance"]

    initial = provenance()
    direct = converted / "models_linkml/dandiset.json"
    assert (
        initial["direct_json_schema_sha256"] == sha256(direct.read_bytes()).hexdigest()
    )
    assert initial["jsonschema_check_format"] == "true"
    assert all(str(tmp_path) not in value for value in initial.values())

    draft.write_text(
        f"name: example\nschemaVersion: {DANDI_SCHEMA_VERSION}\n'@context': ignored\n"
    )
    monkeypatch.setattr(
        translation, "saved_records", lambda path: reversed(list(saved_records(path)))
    )
    assert provenance() == initial

    draft.write_text(draft.read_text().replace("example", "edited"))
    edited_metadata = provenance()
    assert edited_metadata["metadata_sha256"] != initial["metadata_sha256"]
    assert (
        edited_metadata["direct_json_schema_sha256"]
        == initial["direct_json_schema_sha256"]
    )

    direct.write_text(direct.read_text().replace('"name"', '"url"'))
    edited_schema = provenance()
    assert edited_schema["metadata_sha256"] == edited_metadata["metadata_sha256"]
    assert (
        edited_schema["direct_json_schema_sha256"]
        != initial["direct_json_schema_sha256"]
    )


@pytest.mark.parametrize("all_versions", [False, True])
def test_live_records(mocker, all_versions):
    def release(identifier):
        return SimpleNamespace(
            identifier=identifier,
            modified=datetime.now(timezone.utc),
            status=SimpleNamespace(value="Valid"),
        )

    dataset = mocker.Mock(
        identifier="000001",
        draft_version=release("draft"),
        most_recent_published_version=release("0.2"),
    )
    dataset.get_versions.return_value = [
        release("draft"),
        release("0.2"),
        release("0.1"),
    ]
    dataset.for_version.side_effect = lambda v: mocker.Mock(
        get_raw_metadata=lambda: {"@context": "url", "version": v.identifier}
    )
    client = mocker.patch(
        "dandisets_linkml_status_tools.translation.DandiAPIClient.for_dandi_instance"
    )
    client.return_value.__enter__.return_value.get_dandisets.return_value = [dataset]
    records = list(live_records("dandi", True, all_versions))
    assert [r["version"] for r in records] == (
        ["0.2", "0.1", "draft"] if all_versions else ["0.2", "draft"]
    )
    assert all(r["metadata"] == {"version": r["version"]} for r in records)


def test_publication_is_only_available_on_saved_inputs(converted):
    result = runner.invoke(
        app,
        [
            "linkml-translation",
            "--converted-dir",
            str(converted.parent),
            "--simulate-publication",
        ],
    )
    assert result.exit_code == 2
    message = Text.from_ansi(result.output).plain
    assert "Use --simulate-publication" in message
    assert "--replay" in message
    assert "--asset-manifest" in message


def test_publication_diagnostic_keeps_ordinary_comparisons(tmp_path, converted):
    archive = tmp_path / "archive"
    metadata = {
        "schemaVersion": DANDI_SCHEMA_VERSION,
        "identifier": "DANDI:000001",
        "name": "Sample",
        "assetsSummary": {"numberOfFiles": 2, "numberOfBytes": 42},
    }
    for version in ("draft", "0.210101.0001"):
        directory = archive / "000001" / version
        directory.mkdir(parents=True)
        (directory / "metadata.yaml").write_text(json.dumps(metadata))
    args = [
        "-o",
        str(tmp_path),
        "linkml-translation",
        "--converted-dir",
        str(converted.parent),
        "--replay",
        str(archive),
    ]
    output = tmp_path / "linkml_translation/dandi"
    draft = output / "000001/draft"
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.exception
    original = json.loads((draft / "comparison.json").read_text())["comparison"]
    assert "publication" not in original
    result = runner.invoke(app, [*args, "--simulate-publication"])
    assert result.exit_code == 0, result.exception
    comparison = json.loads((draft / "comparison.json").read_text())["comparison"]
    prepared = comparison.pop("publication")
    assert comparison == original
    assert prepared["direct"]["status"] == "accept"
    assert json.loads((draft / "metadata.json").read_text()) == metadata
    release = output / "000001/0.210101.0001/comparison.json"
    assert "publication" not in json.loads(release.read_text())["comparison"]
    summary = json.loads((output / "summary.json").read_text())
    assert sum(summary["publication"]["direct"].values()) == 1
    assert (
        "000001/draft/comparison.json" in (output / "lists/publication.md").read_text()
    )
