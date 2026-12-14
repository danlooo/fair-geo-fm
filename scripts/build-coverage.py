#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "numpy",
#     "pandas",
#     "pillow",
#     "pyarrow",
#     "pyproj",
#     "shapely",
# ]
# ///
"""Build the spatiotemporal coverage of a frozen embedding product.

Reads ``models/<model>/config.json`` and writes ``<output-dir>/<model>.png``
and ``<output-dir>/<model>.json``. Like the embedding previews, they are not
committed to the source branches: ``.github/workflows/coverage.yml`` commits
them as ``coverage/<model>.{json,png}`` to the orphan ``embedding-coverage``
branch, and ``scripts/prepare-docs.mjs`` serves them under ``/coverage/`` for
the model page's coverage map (``docs/.vitepress/theme/CoverageMap.vue``),
which shows them with a year slider.

Coverage is decided on the global 0.1° grid: a 0.1° cell is covered in a year
when the product has embeddings there. ``<model>.png`` aggregates it to
``RESOLUTION``° cells: an 8-bit grayscale image whose value is the covered
share of the cell in percent (0 to 100), ``360 / RESOLUTION`` pixels wide from
180° W and ``180 / RESOLUTION`` rows per year from 90° N, the years stacked
from top to bottom in the order of ``<model>.json``'s ``years``.

``coverage.type`` in ``config.json`` selects how the 0.1° cells are found,
``coverage.url`` where:

``tessera_manifest``
    The GeoParquet manifest of the TESSERA tile mirror on Source Cooperative:
    one row per year and 0.1° tile (``year``, ``lon``, ``lat`` of its centre).

``stac_collection``
    A STAC API collection with one Item per tile and year (as the ESA APEX
    AlphaEarth collection): a cell is covered when its centre lies inside the
    footprint of an Item of that year.

``aef_index``
    The GeoParquet index of the AlphaEarth Cloud-Optimized GeoTIFFs on Source
    Cooperative: one row per file and year, with the file's pixel array as a
    WGS 84 polygon (``geom``). A cell is covered when its centre lies inside the
    footprint of a file of that year.

``olmoearth_windows``
    The provenance ``windows/<year>.parquet`` tables of OlmoEarth: one row per
    2048 x 2048 pixel shard of the zone's Zarr group (``zone``, ``col``,
    ``row``, ``written``). A cell is covered when its centre falls in a written
    shard of the UTM zone its longitude belongs to.

Usage::

    uv run scripts/build-coverage.py --output-dir coverage-output models/tessera_v1

Without model directories, every model whose ``config.json`` names a
``coverage`` source is built.
"""

import argparse
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from PIL import Image
from pyproj import Transformer

FINE = 0.1  # degrees, the grid coverage is decided on
RESOLUTION = 0.5  # degrees, the grid coverage.png is written on
FACTOR = round(RESOLUTION / FINE)
WIDTH, HEIGHT = round(360 / FINE), round(180 / FINE)

# OlmoEarth shard grid: the zone's northern UTM CRS, 2048 px of 10 m, with the
# origin of column 0 at x = 0 and of row 0 at y = 9 502 720 (the top).
OLMO_SHARD = 20480
OLMO_TOP = 9502720


def download(url: str, destination: Path) -> Path:
    request = urllib.request.Request(url, headers={"User-Agent": "fair-geo-fm-coverage/1"})
    with urllib.request.urlopen(request, timeout=600) as response:
        destination.write_bytes(response.read())
    return destination


def fetch_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/geo+json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def centres() -> tuple[np.ndarray, np.ndarray]:
    """Longitudes and latitudes of the 0.1° cell centres, rows from the north."""
    lons = -180 + FINE * (np.arange(WIDTH) + 0.5)
    lats = 90 - FINE * (np.arange(HEIGHT) + 0.5)
    return lons, lats


def cell_index(lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Row and column of the 0.1° cells containing the given points."""
    col = np.floor((np.asarray(lon) + 180) / FINE).astype(np.int64) % WIDTH
    row = np.clip(np.floor((90 - np.asarray(lat)) / FINE).astype(np.int64), 0, HEIGHT - 1)
    return row, col


def tessera_manifest(source: dict, years: list[int], work: Path) -> dict[int, np.ndarray]:
    path = download(source["url"], work / "manifest.parquet")
    tiles = pd.read_parquet(path, columns=["year", "lon", "lat"])
    masks = {}
    for year in years:
        mask = np.zeros((HEIGHT, WIDTH), dtype=bool)
        selected = tiles[tiles.year == year]
        rows, cols = cell_index(selected.lon.to_numpy(), selected.lat.to_numpy())
        mask[rows, cols] = True
        masks[year] = mask
    return masks


def mark_footprint(mask: np.ndarray, geometry, lons: np.ndarray, lats: np.ndarray) -> None:
    """Mark the cells whose centre lies inside ``geometry`` (WGS 84)."""
    west, south, east, north = geometry.bounds
    cols = np.nonzero((lons >= west) & (lons <= east))[0]
    rows = np.nonzero((lats >= south) & (lats <= north))[0]
    if cols.size == 0 or rows.size == 0:
        return
    grid_rows, grid_cols = np.meshgrid(rows, cols, indexing="ij")
    inside = shapely.contains_xy(geometry, lons[grid_cols], lats[grid_rows])
    mask[grid_rows[inside], grid_cols[inside]] = True


def stac_collection(source: dict, years: list[int], work: Path) -> dict[int, np.ndarray]:
    masks = {year: np.zeros((HEIGHT, WIDTH), dtype=bool) for year in years}
    lons, lats = centres()
    url = f"{source['url'].rstrip('/')}/items?limit=1000"
    while url:
        page = fetch_json(url)
        for feature in page.get("features", []):
            properties = feature.get("properties", {})
            stamp = properties.get("start_datetime") or properties.get("datetime")
            year = int(str(stamp)[:4])
            if year not in masks:
                continue
            mark_footprint(masks[year], shapely.geometry.shape(feature["geometry"]), lons, lats)
        url = next((link["href"] for link in page.get("links", []) if link.get("rel") == "next"), None)
    return masks


def aef_index(source: dict, years: list[int], work: Path) -> dict[int, np.ndarray]:
    path = download(source["url"], work / "aef_index.parquet")
    files = pd.read_parquet(path, columns=["year", "geom"])
    path.unlink()
    masks = {year: np.zeros((HEIGHT, WIDTH), dtype=bool) for year in years}
    lons, lats = centres()
    for year, geometries in files.groupby("year").geom:
        if year not in masks:
            continue
        for geometry in shapely.from_wkb(geometries.to_numpy()):
            mark_footprint(masks[year], geometry, lons, lats)
    return masks


def olmoearth_windows(source: dict, years: list[int], work: Path) -> dict[int, np.ndarray]:
    lons, lats = centres()
    # Shard of every 0.1° cell centre in the group of its longitude's UTM zone,
    # as one integer key per cell (-1 outside the UTM latitudes).
    keys = np.full((HEIGHT, WIDTH), -1, dtype=np.int64)
    usable = np.nonzero((lats > -80) & (lats < 84))[0]
    zones = np.floor((lons + 180) / 6).astype(int) % 60 + 1
    for zone in range(1, 61):
        cols = np.nonzero(zones == zone)[0]
        grid_rows, grid_cols = np.meshgrid(usable, cols, indexing="ij")
        transformer = Transformer.from_crs(4326, 32600 + zone, always_xy=True)
        x, y = transformer.transform(lons[grid_cols], lats[grid_rows])
        shard_col = np.floor(x / OLMO_SHARD).astype(np.int64)
        shard_row = np.floor((OLMO_TOP - y) / OLMO_SHARD).astype(np.int64)
        keys[grid_rows, grid_cols] = (zone * 100_000 + shard_col) * 100_000 + shard_row
    masks = {}
    for year in years:
        path = download(f"{source['url'].rstrip('/')}/{year}.parquet", work / f"{year}.parquet")
        windows = pd.read_parquet(path, columns=["zone", "col", "row", "written"])
        windows = windows[windows.written]
        written = (
            windows.zone.to_numpy(np.int64) * 100_000 + windows.col.to_numpy(np.int64)
        ) * 100_000 + windows.row.to_numpy(np.int64)
        masks[year] = np.isin(keys, written) & (keys >= 0)
        path.unlink()
    return masks


SOURCES = {
    "tessera_manifest": tessera_manifest,
    "stac_collection": stac_collection,
    "aef_index": aef_index,
    "olmoearth_windows": olmoearth_windows,
}


def aggregate(mask: np.ndarray) -> np.ndarray:
    """Covered share of every RESOLUTION° cell in percent."""
    blocks = mask.reshape(HEIGHT // FACTOR, FACTOR, WIDTH // FACTOR, FACTOR).sum(axis=(1, 3))
    return np.round(blocks * 100 / FACTOR**2).astype(np.uint8)


def build(model_dir: Path, output_dir: Path) -> None:
    config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    source = config.get("coverage")
    if not isinstance(source, dict) or source.get("type") not in SOURCES:
        sys.exit(f"{model_dir}/config.json: 'coverage.type' must be one of {sorted(SOURCES)}")
    start, end = (int(str(value)[:4]) for value in config["temporal_extent"])
    years = list(range(start, end + 1))

    with tempfile.TemporaryDirectory() as work:
        masks = SOURCES[source["type"]](source, years, Path(work))

    model = model_dir.resolve().name
    image = np.concatenate([aggregate(masks[year]) for year in years], axis=0)
    output_dir.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image, mode="L").save(output_dir / f"{model}.png", optimize=True)
    (output_dir / f"{model}.json").write_text(
        json.dumps(
            {
                "model": model,
                "file": f"{model}.png",
                "resolution": RESOLUTION,
                "years": years,
                "source": source,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{model}:")
    for year in years:
        print(f"  {year}: {masks[year].sum():>9,} covered 0.1° cells")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "model_dirs", type=Path, nargs="*", help="e.g. models/tessera_v1 (default: all with coverage)"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("coverage-output"))
    args = parser.parse_args()

    model_dirs = args.model_dirs or [
        path.parent
        for path in sorted(Path("models").glob("*/config.json"))
        if json.loads(path.read_text(encoding="utf-8")).get("coverage")
    ]
    if not model_dirs:
        sys.exit("no model names a coverage source in its config.json")
    for model_dir in model_dirs:
        build(model_dir, args.output_dir)


if __name__ == "__main__":
    main()
