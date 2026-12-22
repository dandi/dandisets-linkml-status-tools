from collections import Counter
from copy import deepcopy

import pytest

from dandisets_linkml_status_tools.publication import count_changes, prepare

pytestmark = pytest.mark.ai_generated


def test_prepare_uses_saved_totals_and_replaces_stale_publication_fields():
    draft = {
        "identifier": "DANDI:000001",
        "id": "DANDI:000001/draft",
        "version": "draft",
        "url": "https://example.org/draft",
        "datePublished": "2000-01-01T00:00:00Z",
        "assetsSummary": {"numberOfFiles": 9, "numberOfBytes": 0},
    }
    original = deepcopy(draft)
    result = prepare(draft, asset=False)
    assert result["id"].startswith("DANDI:000001/")
    assert result["url"].endswith(result["id"].removeprefix("DANDI:"))
    assert result["version"] == "draft"
    assert result["datePublished"] != draft["datePublished"]
    assert result["assetsSummary"] == {
        "schemaKey": "AssetsSummary",
        "numberOfFiles": 1,
        "numberOfBytes": 0,
    }
    assert draft == original
    assert result == prepare(draft, asset=False)


@pytest.mark.parametrize("value", [None, -1, "1", True])
def test_missing_or_invalid_counts_are_not_guessed(value):
    draft = {
        "identifier": "DANDI:000001",
        "assetsSummary": {"numberOfFiles": 1, "numberOfBytes": value},
    }
    with pytest.raises(ValueError, match="numberOfBytes"):
        prepare(draft, asset=False)


def test_publication_changes_compare_the_same_row_twice():
    def outcomes(source, direct):
        return {"source": {"status": source}, "direct": {"status": direct}}

    agree = outcomes("accept", "accept")
    differ = outcomes("reject", "accept")
    counts = {"direct": Counter()}
    count_changes(counts, differ, agree)
    count_changes(counts, agree, differ)
    count_changes(counts, differ, differ)
    count_changes(counts, agree, outcomes("reject", "reject"))
    count_changes(counts, agree, outcomes("skip", "skip"))
    count_changes(counts, outcomes("error", "skip"), outcomes("skip", "skip"))
    assert counts["direct"] == {
        "resolved": 1,
        "introduced": 1,
        "persisted": 1,
        "agreed": 1,
        "skip": 1,
        "error": 1,
    }
