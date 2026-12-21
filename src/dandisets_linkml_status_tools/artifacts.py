from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import ModuleType
from urllib.request import urlopen

import yaml
from dandischema.consts import DANDI_SCHEMA_VERSION
from pydantic import BaseModel

_REPOSITORY = "https://github.com/dandi/dandi-schema"
_BRANCH = "linkml-auto-converted"
_SCHEMA = "models.yaml"
_JSON_SCHEMA = "models_linkml/dandiset.json"
_PYTHON = "models_linkml.py"


def _resolve_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "ls-remote", f"{_REPOSITORY}.git", f"refs/heads/{_BRANCH}"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Could not resolve {_REPOSITORY} branch {_BRANCH}") from exc
    commit, _, _ = result.stdout.partition("\t")
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise RuntimeError(f"Could not resolve {_REPOSITORY} branch {_BRANCH}")
    return commit


def _download(commit: str, name: str) -> bytes:
    url = (
        f"https://raw.githubusercontent.com/dandi/dandi-schema/{commit}/"
        f"dandischema/{name}"
    )
    try:
        with urlopen(url, timeout=30) as response:
            return response.read()
    except OSError as exc:
        raise RuntimeError(f"Could not download {url}") from exc


def _load_dandiset(code: bytes, digest: str, origin: str) -> type[BaseModel]:
    # Pydantic resolves forward annotations through the module in sys.modules.
    module_name = f"_dandi_linkml_artifacts_{digest}"
    module = sys.modules.get(module_name)
    if module is None:
        module = ModuleType(module_name)
        module.__file__ = origin
        sys.modules[module_name] = module
        try:
            exec(compile(code, origin, "exec"), vars(module))
        except BaseException:
            del sys.modules[module_name]
            raise
    model = getattr(module, "Dandiset", None)
    if not isinstance(model, type) or not issubclass(model, BaseModel):
        raise ValueError(f"{origin} does not export a Pydantic Dandiset model")
    if getattr(module, "version", None) != DANDI_SCHEMA_VERSION:
        raise ValueError(
            f"{origin} does not export schema version {DANDI_SCHEMA_VERSION}"
        )
    return model


def prepare_artifacts(
    output: Path, local: Path | None, commit: str | None = None
) -> tuple[Path, Path, type[BaseModel], dict[str, str]]:
    """Copy the generated schema files and load their companion Pydantic model.

    The generated Python executes in this process. Use the fixed DANDI upstream
    branch or supply a trusted local converted dandischema directory.
    """
    provenance: dict[str, str]
    read: Callable[[str], bytes]
    if local is None:
        if commit is None:
            commit = _resolve_commit()
        if not re.fullmatch("[0-9a-f]{40}", commit):
            raise ValueError("Expected a full Git commit SHA.")

        source = f"{_REPOSITORY}/tree/{commit}/dandischema"
        provenance = {"source": source, "commit": commit}
        read = partial(_download, commit)
    else:
        if commit is not None:
            raise ValueError("Specify either a converted directory or a commit.")
        directory = local.resolve()
        source = str(directory)
        provenance = {"source": source}

        def read_local(name: str) -> bytes:
            return (directory / name).read_bytes()

        read = read_local

    schema = read(_SCHEMA)
    schema_doc = yaml.safe_load(schema)
    version = schema_doc.get("version") if isinstance(schema_doc, dict) else None
    if version != DANDI_SCHEMA_VERSION:
        raise ValueError(
            f"Generated schema at {source} has version {version!r}. "
            f"The installed dandischema expects {DANDI_SCHEMA_VERSION!r}. "
            "Supply a trusted local converted dandischema directory for that version."
        )
    json_schema = read(_JSON_SCHEMA)
    json_version = json.loads(json_schema).get("version")
    if json_version != version:
        raise ValueError(
            f"Direct JSON Schema has version {json_version!r}, expected {version!r}."
        )
    python_model = read(_PYTHON)
    provenance.update(
        schema_version=DANDI_SCHEMA_VERSION,
        linkml_yaml_sha256=sha256(schema).hexdigest(),
        linkml_jsonschema_sha256=sha256(json_schema).hexdigest(),
        linkml_pydantic_sha256=sha256(python_model).hexdigest(),
    )
    model = _load_dandiset(
        python_model, provenance["linkml_pydantic_sha256"], f"{source}/{_PYTHON}"
    )

    output.mkdir(parents=True, exist_ok=True)
    yaml_path = output / _SCHEMA
    json_path = output / "dandiset.json"
    yaml_path.write_bytes(schema)
    json_path.write_bytes(json_schema)
    return yaml_path, json_path, model, provenance
