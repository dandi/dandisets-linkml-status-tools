# dandisets-linkml-status-tools

[![Hatch project](https://img.shields.io/badge/%F0%9F%A5%9A-Hatch-4051b5.svg)](https://github.com/pypa/hatch)

-----

## Compare Dandiset validators

The `linkml-translation` command compares the original DANDI Pydantic model with direct JSON Schema, the LinkML validator and the generated Pydantic model.
It reads the three generated artifacts from a local checkout of [linkml-auto-converted](https://github.com/dandi/dandi-schema/tree/linkml-auto-converted).
It also generates OWL and SHACL from that LinkML schema.
A failed OWL or SHACL export appears in the report and leaves the validation results available.

### Run against the archive

Run from the tools checkout in a clean Python 3.12 environment with Git.
Use a trusted checkout because the comparison executes `dandischema/models_linkml.py`.

```bash
git clone --single-branch --branch linkml-auto-converted https://github.com/dandi/dandi-schema.git ../converted
source=$(git -C ../converted rev-parse HEAD^2)
python -m pip install . "dandischema @ git+file://$(realpath ../converted)@$source"
dandisets-report-tools linkml-translation --converted-dir ../converted --include-unpublished
```

The conversion commit’s second parent supplies the original Pydantic models.
The conversion process patches `models_orig.py`, so using it as the baseline could hide differences.
After updating the checkout, repeat the source and install commands.

By default the command selects published Dandisets and checks each draft and latest release.
Add `--include-unpublished` for Dandisets with only a draft.
Add `--all-versions` to include older releases.
The command replaces the instance report directory on success.
Use `-o` before the command to choose a different output root.

### Replay saved metadata locally

After the setup above, replay the saved versions without contacting GitHub or the archive.

```bash
dandisets-report-tools -o replay linkml-translation \
  --replay ../dandisets-linkml-status/reports/linkml_translation/dandi \
  --converted-dir ../converted
```

Replay includes every saved `<id>/<version>/metadata.yaml`.
Keep the input and output directories separate.

### Read the results

Open `linkml_translation/dandi/summary.md` under the output root.
The default root is `reports`.
The dashboard pairs each candidate with source Pydantic on the same inputs.

- **Raw** uses the archived fields without `@context`.
- **Migrated** applies `dandischema.metadata.migrate` with initial validation disabled.
- **Normalized** uses only migrated records accepted by source Pydantic.
  It serializes them with field aliases and omits nulls.

Direct JSON Schema uses the default JSON Schema validation behavior without optional format checks.
The LinkML validator uses its own JSON Schema plugin defaults.
A disagreement shows where to investigate.
It does not establish which validator is correct.

The report includes `summary.json` with counts, package versions and Git revisions when available.
Each version retains `metadata.json` and `metadata.yaml`.
A single `comparison.json` replaces the separate Pydantic and LinkML error files.
It records acceptance, rejection, execution errors and skipped checks for every stage.

## License


[//]: # (todo: make sure this is the correct license. Update LICENSE.TXT accordingly as well)

`dandisets-linkml-status-tools` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
