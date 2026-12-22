# dandisets-linkml-status-tools

[![Hatch project](https://img.shields.io/badge/%F0%9F%A5%9A-Hatch-4051b5.svg)](https://github.com/pypa/hatch)

-----

## Compare Dandiset validators

Use `linkml-translation` to find Dandiset versions that pass validation in DANDI but fail after conversion to LinkML, or vice versa.
The command checks each version against DANDI’s original Pydantic model and its JSON Schema.
It then checks the same metadata against the Python model and two JSON Schemas generated from LinkML.

The command reads the conversion from a local checkout of [linkml-auto-converted](https://github.com/dandi/dandi-schema/tree/linkml-auto-converted).
It also generates OWL and SHACL from the LinkML schema.
If either export fails, the report shows the error alongside the validation results.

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
Start with **Migrated metadata** to compare the validators on the current DANDI schema.
Use the other stages to investigate why a particular record passed or failed.

- **Migrated** shows how the validators handle records after the tools update them to the current schema.
  The tools call `dandischema.metadata.migrate` with initial validation disabled.
- **Raw** shows how the validators handle the archived fields after the command removes `@context`.
- **Normalized** shows how they handle the JSON that the original Pydantic model writes.
  The model uses field aliases and omits nulls.
  This stage skips migrated records that the original model rejects.

At each stage, the first table compares the three JSON Schemas in pairs.
DANDI exports the original model’s JSON Schema using its usual publication settings.
LinkML generates `models_linkml/dandiset.json` directly.
The alternative route generates a Pydantic model first, then exports its JSON Schema to `models_pydantic/dandiset.json`.
The validator applies the same format checks to all three files and respects the JSON Schema draft and constraints each file declares.

Follow a count in **Disagreements** to see which schema accepted each version.
Open **Comparison** to read the errors and check how the original Pydantic model handled the same record.
The counts alone cannot tell you which validator applied the intended rule.
The remaining tables compare each validator with the original Pydantic model.

Each version’s directory contains the saved metadata in `metadata.json` and `metadata.yaml`.
The `comparison.json` file replaces the separate Pydantic and LinkML error files.
It records which validators accepted or rejected the version at each stage and which checks failed to run or were skipped.

### Compare two runs

Check `provenance.metadata_sha256` in both `summary.json` files.
If the values differ, replay the same saved metadata against both conversions before attributing a change to the schema.
The summary lists counts for each validator and each pair of JSON Schemas.
Under `provenance`, you can check which package versions and conversion files the run used.
It includes SHA-256 checksums for those files, the settings for format checks and JSON Schema draft selection, and Git revisions when available.

To reproduce the metadata checksum, sort the records by Dandiset identifier and version.
For each record, write a compact JSON array containing the identifier, version and raw metadata without `@context`.
Sort object keys and append a newline after each array.
The command computes the SHA-256 checksum of the resulting bytes, so neither the input order nor YAML formatting affects it.

## Compare Asset metadata from a manifest

To check individual Assets, use the same installation and conversion as above.
Choose a revision of a [dandi-validations Dandiset repository](https://github.com/dandi-validations/dandi-validations#dandiset-repositories) and retrieve its `sourcedata/assets.jsonld` file.
This manifest lists the metadata for each Asset.
The command reads one record at a time without downloading the Asset files.

```bash
dandisets-report-tools -o reports/000006 linkml-translation \
  --converted-dir ../converted \
  --asset-manifest ../000006/sourcedata/assets.jsonld
```

Open `reports/000006/linkml_translation/assets/summary.md` for this example.
Choose a different `-o` directory for each manifest because each run replaces the previous Asset report in that directory.
The summary gives the SHA-256 checksum of the manifest itself, so you can detect metadata changes even when the Asset files stay the same.
In `diagnostics.jsonl`, `index` gives the record’s position in that manifest, starting at zero.

All five validators check the raw metadata without `@context`.
They then check the JSON that the original Asset model produces for records it accepts.
The report marks migration as skipped because the tools cannot migrate Asset metadata.
The checks cover metadata only.
They cannot verify file contents or determine whether the Archive would publish a Dandiset.

## Simulate publication on saved drafts

Run `--replay` or `--asset-manifest` with `--simulate-publication` to see whether the validators still disagree after the tools add publication fields.
Use a separate output directory to keep the previous report.

```bash
dandisets-report-tools -o simulation linkml-translation \
  --converted-dir ../converted --simulate-publication \
  --replay ../dandisets-linkml-status/reports/linkml_translation/dandi
```

Open `summary.md` and find **Simulated publication**.
Each row compares one validator with **Original Pydantic**.
**Resolved** counts records where the validators disagreed before the simulation and now agree, even if both reject the record.
**Introduced** counts new disagreements.
Read both columns because the totals can change very little even when different records fail.

For Dandisets, open `lists/publication.md` to compare decisions before and after the simulation.
For Assets, find the record by its index in `diagnostics.jsonl`.
Look under `publication` in the draft’s `comparison.json` file or the Asset’s row in `diagnostics.jsonl` to read any validation errors.

The command approximates [how the Archive prepares a release](https://github.com/dandi/dandi-archive/blob/4d702e9034d7a6125c938bfe5b134e8ff7fcfd56/dandiapi/api/services/metadata/__init__.py#L119-L158).
It adds a fixed publication activity and date (`2021-01-01T00:00:00Z`) to copies of the saved records.

- **Dandisets.** The simulation uses migrated drafts and excludes published versions.
  It uses `0.210101.0000` in the release ID and URL and supplies a placeholder DOI.
  It replaces the Asset summary with two counts, one for files and one for bytes.
  Each count is 1 if the saved total is positive and 0 if the total is zero.
  The simulation skips a draft if either total is missing or invalid.
- **Assets.** Use a manifest from a draft Dandiset.
  The simulation skips raw records that already have a publication date.
  A missing date alone cannot tell you whether the Asset belongs to a draft.

The simulation has no access to the Archive database or separately stored release notes.
It cannot determine whether the Archive would publish a draft.

## License


[//]: # (todo: make sure this is the correct license. Update LICENSE.TXT accordingly as well)

`dandisets-linkml-status-tools` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
