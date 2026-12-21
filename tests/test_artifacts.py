import json
from hashlib import sha256
from pathlib import Path

import pytest
from dandischema.consts import DANDI_SCHEMA_VERSION

from dandisets_linkml_status_tools import artifacts


@pytest.fixture
def converted_files() -> dict[str, bytes]:
    return {
        "models.yaml": f"version: {DANDI_SCHEMA_VERSION}\n".encode(),
        "models_linkml/dandiset.json": json.dumps(
            {"type": "object", "version": DANDI_SCHEMA_VERSION}
        ).encode(),
        "models_linkml.py": (
            "from __future__ import annotations\n"
            "from pydantic import BaseModel\n"
            f'version = "{DANDI_SCHEMA_VERSION}"\n'
            "class Nested(BaseModel):\n"
            "    name: str\n"
            "class Dandiset(BaseModel):\n"
            "    nested: Nested\n"
        ).encode(),
    }


@pytest.mark.ai_generated
def test_prepare_local_artifacts(
    tmp_path: Path, converted_files: dict[str, bytes]
) -> None:
    local = tmp_path / "dandischema"
    for name, content in converted_files.items():
        path = local / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    yaml_path, json_path, model, provenance = artifacts.prepare_artifacts(
        tmp_path / "output", local
    )

    assert yaml_path.read_bytes() == converted_files["models.yaml"]
    assert json_path.read_bytes() == converted_files["models_linkml/dandiset.json"]
    data = {"nested": {"name": "Sample"}}
    assert model.model_validate(data).model_dump() == data
    assert provenance == {
        "source": str(local.resolve()),
        "schema_version": DANDI_SCHEMA_VERSION,
        "linkml_yaml_sha256": sha256(converted_files["models.yaml"]).hexdigest(),
        "linkml_jsonschema_sha256": sha256(json_path.read_bytes()).hexdigest(),
        "linkml_pydantic_sha256": sha256(
            converted_files["models_linkml.py"]
        ).hexdigest(),
    }


@pytest.mark.ai_generated
def test_remote_artifacts_share_one_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, converted_files: dict[str, bytes]
) -> None:
    commit = "a" * 40
    resolutions = 0
    downloads = []

    def resolve() -> str:
        nonlocal resolutions
        resolutions += 1
        return commit

    def download(sha: str, name: str) -> bytes:
        downloads.append((sha, name))
        return converted_files[name]

    monkeypatch.setattr(artifacts, "_resolve_commit", resolve)
    monkeypatch.setattr(artifacts, "_download", download)
    _, _, _, provenance = artifacts.prepare_artifacts(tmp_path, None)

    assert resolutions == 1
    assert downloads == [(commit, name) for name in converted_files]
    assert provenance["commit"] == commit


@pytest.mark.ai_generated
def test_incompatible_schema_version(tmp_path: Path) -> None:
    local = tmp_path / "old"
    local.mkdir()
    (local / "models.yaml").write_text("version: 0.1.0\n")
    output = tmp_path / "output"

    with pytest.raises(ValueError, match="has version '0.1.0'"):
        artifacts.prepare_artifacts(output, local)

    assert not output.exists()


@pytest.mark.ai_generated
def test_mixed_versions_fail_before_loading_python(
    tmp_path, converted_files, monkeypatch
):
    converted_files["models_linkml/dandiset.json"] = b'{"version": "0.1.0"}'
    converted_files["models_linkml.py"] = b"raise AssertionError"
    monkeypatch.setattr(artifacts, "_download", lambda sha, name: converted_files[name])
    with pytest.raises(ValueError, match="Direct JSON Schema has version"):
        artifacts.prepare_artifacts(tmp_path, None, "b" * 40)
