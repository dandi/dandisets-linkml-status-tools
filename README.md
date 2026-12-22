# dandisets-linkml-status-tools

[![Hatch project](https://img.shields.io/badge/%F0%9F%A5%9A-Hatch-4051b5.svg)](https://github.com/pypa/hatch)

-----

## Compare Dandiset validators

The `linkml-translation` command compares the original and generated Pydantic models and three JSON Schemas.
The dashboard tests LinkML through its generated schemas and Python model.
It reads the converted files from a local checkout of [linkml-auto-converted](https://github.com/dandi/dandi-schema/tree/linkml-auto-converted).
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
The dashboard pairs each candidate with the original Pydantic model on the same inputs.

- **Raw** uses the archived fields without `@context`.
- **Migrated** applies `dandischema.metadata.migrate` with initial validation disabled.
- **Normalized** uses only migrated records accepted by the original Pydantic model.
  It serializes them with field aliases and omits nulls.

The original JSON Schema uses DANDI’s publication settings for the original Pydantic model.
The other two come from `models_linkml/dandiset.json` (directly from LinkML) and `models_pydantic/dandiset.json` (through the generated Pydantic model).
All three use the same JSON Schema validator settings with format checking enabled.
Each file retains its declared draft and constraints.
For each stage, the dashboard shows how often each pair of JSON Schemas disagrees and which schema accepts the record.
It links to the records behind those counts and reports skips and errors separately.
A disagreement shows where to investigate.
It does not establish which validator is correct.

The report includes `summary.json` with counts for each validator and JSON Schema pair, package versions and Git revisions when available.
Each version retains `metadata.json` and `metadata.yaml`.
A single `comparison.json` replaces the separate Pydantic and LinkML error files.
It records acceptance, rejection, execution errors and skipped checks for every stage.

The summary’s provenance records the JSON Schema format checks and draft selection settings and the SHA-256 digests of the conversion files.
The metadata digest hashes one compact JSON array per version, followed by a newline.
Each array contains the Dandiset identifier, version and raw metadata without `@context`.
Versions and object keys are sorted, so input order and YAML formatting do not affect the digest.

## Compare Asset metadata from a manifest

Use the same installation and converted checkout as above.
Choose a revision of a [dandi-validations Dandiset repository](https://github.com/dandi-validations/dandi-validations#dandiset-repositories) and make sure the contents of `sourcedata/assets.jsonld` are available locally.
The command streams the JSON array without downloading Asset files.

```bash
dandisets-report-tools -o reports/000006 linkml-translation \
  --converted-dir ../converted \
  --asset-manifest ../000006/sourcedata/assets.jsonld
```

Each run replaces `linkml_translation/assets/` under the selected output root.
Use a separate root per manifest.
The summary records the manifest SHA-256 so metadata edits are detectable even when file digests stay the same.
Use the zero-based index in `diagnostics.jsonl` to find each record in that snapshot.

All five validators check the raw metadata without `@context`.
Only records accepted by the original Asset model can be normalized.
Asset upgrades are unsupported, so migrated checks are marked as skipped.
These comparisons do not validate file contents or decide whether a Dandiset can be published.

## Simulate publication on saved drafts

Add `--simulate-publication` to a local Dandiset replay or a draft Asset manifest run.
Use a separate output directory so you can compare the reports.

```bash
dandisets-report-tools -o simulation linkml-translation \
  --converted-dir ../converted --simulate-publication \
  --replay ../dandisets-linkml-status/reports/linkml_translation/dandi
```

Read **Simulated publication** in `summary.md` to see whether preparation changes which validators disagree with Original Pydantic.
A resolved disagreement can mean both validators rejected the record.
Open `lists/publication.md` to see each draft’s decisions before and after preparation.
The `publication` entry in each Dandiset’s `comparison.json` or each Asset’s `diagnostics.jsonl` row contains the validation errors.

The simulation follows the [Archive’s publication checks](https://github.com/dandi/dandi-archive/blob/4d702e9034d7a6125c938bfe5b134e8ff7fcfd56/dandiapi/api/services/metadata/__init__.py#L119-L158) using copies of saved metadata.
It supplies a fixed publication activity and date (`2021-01-01T00:00:00Z`).

- For migrated Dandiset drafts, it supplies a release ID and URL using `0.210101.0000` and a placeholder DOI.
  It replaces the Asset summary with two values indicating whether the saved file and byte totals are positive.
  Missing or invalid totals cause a skip.
  Actual releases stay outside this comparison.
- For raw Assets, it skips records with a publication date.
  Use a known draft manifest because an undated record alone cannot establish draft status.

The simulation has no access to the Archive database or separately stored release notes.
It cannot determine whether the Archive would publish a draft.

## License


[//]: # (todo: make sure this is the correct license. Update LICENSE.TXT accordingly as well)

`dandisets-linkml-status-tools` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
