import json
from hashlib import sha256

import pytest
from dandischema import models
from pydantic import BaseModel, ConfigDict
from rich.text import Text
from typer.testing import CliRunner

from dandisets_linkml_status_tools import assets, translation
from dandisets_linkml_status_tools.cli import app
from dandisets_linkml_status_tools.comparison import VALIDATORS

pytestmark = pytest.mark.ai_generated


class SourceAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    path: str
    schemaVersion: str
    count: int


@pytest.fixture
def asset_run(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "Asset", SourceAsset)

    def unexpected(*args, **kwargs):
        pytest.fail("Asset mode should neither fetch Dandisets nor migrate metadata.")

    monkeypatch.setattr(translation, "live_records", unexpected)
    monkeypatch.setattr("dandisets_linkml_status_tools.comparison.migrate", unexpected)

    converted = tmp_path / "converted"
    package = converted / "dandischema"
    version = translation.DANDI_SCHEMA_VERSION
    original = SourceAsset.model_json_schema()
    original["properties"]["schemaVersion"]["default"] = version
    original["version"] = version
    for kind in ("models_linkml", "models_pydantic"):
        directory = package / kind
        directory.mkdir(parents=True)
        (directory / "asset.json").write_text(json.dumps(original))
    (package / "models.yaml").write_text(f'version: "{version}"\n')
    (package / "models_linkml.py").write_text(
        "from pydantic import BaseModel, ConfigDict\n"
        f"version = {version!r}\n"
        "class Asset(BaseModel):\n"
        "    model_config = ConfigDict(strict=True, extra='forbid')\n"
        "    id: str\n"
        "    path: str\n"
        "    schemaVersion: str\n"
        "    count: int\n"
    )
    manifest = tmp_path / "assets.jsonld"
    output = tmp_path / "reports"
    command = [
        "-o",
        str(output),
        "linkml-translation",
        "--converted-dir",
        str(converted),
        "--asset-manifest",
        str(manifest),
    ]
    return manifest, output / "linkml_translation" / "assets", command


def test_asset_manifest_report(asset_run, monkeypatch):
    manifest, output, command = asset_run
    monkeypatch.setattr(assets, "_CHUNK_SIZE", 7)
    content = (
        json.dumps(
            [
                {
                    "id": "../../asset",
                    "path": "../../é.nwb",
                    "schemaVersion": "0.4.4",
                    "count": "7",
                    "@context": "https://example.org/context.json",
                },
                {
                    "id": "two",
                    "path": "missing-count.nwb",
                    "schemaVersion": "0.4.4",
                },
            ],
            ensure_ascii=False,
        ).encode("utf-8")
        + b"\r\n"
    )
    manifest.write_bytes(content)

    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.exception
    assert {p.name for p in output.iterdir()} == {
        "summary.json",
        "summary.md",
        "diagnostics.jsonl",
    }
    summary = json.loads((output / "summary.json").read_text())
    assert summary["total"] == 2
    assert summary["manifest"] == {
        "path": str(manifest),
        "sha256": sha256(content).hexdigest(),
    }
    assert summary["counts"]["raw"]["source"] == {
        "accept": 1,
        "reject": 1,
        "error": 0,
        "skip": 0,
    }
    assert summary["pairwise_counts"]["raw"]["source/direct"] == {
        "accept/reject": 1,
        "reject/reject": 1,
    }
    entries = [
        json.loads(line)
        for line in (output / "diagnostics.jsonl").read_text().splitlines()
    ]
    first, second = entries
    assert (first["index"], first["id"], first["path"], first["schemaVersion"]) == (
        0,
        "../../asset",
        "../../é.nwb",
        "0.4.4",
    )
    assert set(first["comparison"]["raw"]) == set(VALIDATORS)
    for name in VALIDATORS:
        assert first["comparison"]["normalized"][name]["status"] == "accept"
        assert second["comparison"]["normalized"][name]["status"] == "skip"
        assert first["comparison"]["migrated"][name]["status"] == "skip"


@pytest.mark.parametrize(
    "suffix", [["-i", "dandi"], ["-u"], ["--all-versions"], ["--replay", "."]]
)
def test_asset_manifest_rejects_other_input_modes(asset_run, suffix):
    manifest, output, command = asset_run
    manifest.write_text("[]")
    result = CliRunner().invoke(app, command + suffix)
    assert result.exit_code == 2, result.exception
    assert "Use --asset-manifest without replay" in Text.from_ansi(result.output).plain
    assert not output.exists()


@pytest.mark.parametrize("invalid", [b"{}", b"[0]", b"[{},]", b"[{}] {}", b"[{}"])
def test_malformed_asset_manifest_keeps_previous_report(asset_run, invalid):
    manifest, output, command = asset_run
    output.mkdir(parents=True)
    previous = output / "summary.json"
    previous.write_text("{}")
    manifest.write_bytes(invalid)

    result = CliRunner().invoke(app, command)
    assert isinstance(result.exception, ValueError)
    assert previous.read_text() == "{}"
    assert list(output.parent.iterdir()) == [output]


def test_asset_manifest_symlink_inside_output_is_preserved(asset_run):
    manifest, output, command = asset_run
    manifest.write_text("[]")
    output.mkdir(parents=True)
    link = output / "assets.jsonld"
    link.symlink_to(manifest)

    result = CliRunner().invoke(app, [*command[:-1], str(link)])
    assert isinstance(result.exception, ValueError)
    assert "separate from the input" in str(result.exception)
    assert link.is_symlink()


def test_asset_report_keeps_previous_run_if_schema_changes(asset_run, monkeypatch):
    manifest, output, command = asset_run
    manifest.write_text("[]")
    output.mkdir(parents=True)
    previous = output / "summary.json"
    previous.write_text("previous")
    original = assets.write_asset_report

    def change_schema(*args):
        original(*args)
        direct = manifest.parent / "converted/dandischema/models_linkml/asset.json"
        direct.write_text("{}")

    monkeypatch.setattr(assets, "write_asset_report", change_schema)
    result = CliRunner().invoke(app, command)
    assert isinstance(result.exception, ValueError)
    assert "Conversion files changed" in str(result.exception)
    assert previous.read_text() == "previous"


def test_simulation_uses_raw_assets_and_skips_existing_publications(asset_run):
    manifest, output, command = asset_run
    record = {"id": "one", "path": "one.nwb", "count": 1, "schemaVersion": "0.4.4"}
    manifest.write_text(
        json.dumps([record, dict(record, datePublished="2021-01-01T00:00:00Z")])
    )
    original = manifest.read_bytes()
    result = CliRunner().invoke(app, [*command, "--simulate-publication"])
    assert result.exit_code == 0, result.exception
    assert manifest.read_bytes() == original
    first, second = [
        json.loads(line)["comparison"]
        for line in (output / "diagnostics.jsonl").read_text().splitlines()
    ]
    assert first["raw"]["source"]["status"] == "accept"
    assert first["migrated"]["source"]["status"] == "skip"
    assert first["publication"]["direct"]["status"] != "skip"
    assert all(x["status"] == "skip" for x in second["publication"].values())
    assert (
        json.loads((output / "summary.json").read_text())["publication"]["direct"][
            "skip"
        ]
        == 1
    )
