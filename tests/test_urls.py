"""URLs and literals the pages and READMEs show."""

import pytest
from model_page import example_literals
from urls import stac_browser_url, stac_document_url


def test_stac_document_url_on_the_staging_site():
    assert (
        stac_document_url("https://danlooo.github.io/fair-geo-fm/main/", "catalog.json")
        == "https://danlooo.github.io/fair-geo-fm/main/stac/catalog.json"
    )


def test_stac_document_url_on_zenodo_uses_the_api_content_route():
    # The plain files route sends no CORS header, so STAC Browser could not
    # read it.
    assert (
        stac_document_url("https://zenodo.org/records/123/files", "catalog.json")
        == "https://zenodo.org/api/records/123/files/stac/catalog.json/content"
    )


def test_stac_browser_url():
    assert stac_browser_url("https://host/stac/catalog.json").endswith(
        "/external/host/stac/catalog.json"
    )


@pytest.mark.parametrize(
    ("value", "python", "r"),
    [
        ("a", '"a"', '"a"'),
        (True, "True", "TRUE"),
        (None, "None", "NULL"),
        (["2024-01-01", "2025-01-01"], '["2024-01-01", "2025-01-01"]', 'list("2024-01-01", "2025-01-01")'),
        ({"west": 1, "south": 2}, '{"west": 1, "south": 2}', "list(west = 1, south = 2)"),
    ],
)
def test_example_literals(value, python, r):
    literals = example_literals(value)
    assert literals["example_python"] == python
    assert literals["example_r"] == r
