#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "geopandas",
#     "pyarrow",
#     "pyogrio",
#     "shapely",
# ]
# ///
"""Build a benchmark's labeled polygons from its label source.

Reads ``benchmarks/<id>/config.json`` and writes ``benchmarks/<id>/labels.geojson``.
``label_source.type`` selects how:

``brp``
    The agricultural parcels of the Dutch crop register (Basisregistratie
    Gewaspercelen, BRP) that lie completely inside the benchmark area, with
    their crop code (``gewascode``) and name. Every parcel is shrunk by
    ``interior_buffer_m`` so mixed pixels at field edges do not enter a
    parcel's mean embedding, and parcels whose interior is smaller than
    ``min_area_ha`` are dropped. The BRP is one GeoPackage of several GB per
    year; GDAL reads it over HTTP range requests (``/vsicurl/``) and its
    spatial index, so only the pages covering the area are downloaded.

``3dbag``
    A square grid of ``grid_size_m`` cells in the benchmark projection,
    labeled from the building footprints and heights of the 3D BAG. Per cell,
    ``built_fraction`` is the share covered by footprints and ``height_m`` the
    footprint-area-weighted mean building height (roof ``height_field`` of the
    building parts minus ground ``ground_field`` of their building). ``height_class`` is ``high`` at or above
    ``high_rise_min_m``, ``low`` at or below ``low_rise_max_m`` and ``mid``
    in between; cells with less than ``min_built_fraction`` built are dropped.
    The 3D BAG tiles covering the area are found in the release's tile index
    (``label_source.tile_index``) and downloaded from ``label_source.tile_url``.

``treesatai``
    The 60 m patches of the TreeSatAI Benchmark Archive (also one of the
    GEO-Bench-2 datasets) that lie completely inside the benchmark area and
    were labeled in one of ``label_years``. Every patch carries the share of
    each tree genus in it; patches whose main genus covers less than
    ``min_purity`` are dropped, the rest take the leaf type (``leaf_type``:
    ``broadleaf``, ``needleleaf`` or ``cleared``) and genus of their main
    genus. Patches overlap where inventory plots are close, and overlapping
    samples would share pixels, so of overlapping patches only the purest is
    kept. The patch footprints (``label_source.patches``) and genus shares
    (``label_source.species``) are two small zip files of the Zenodo record.

Each task's positive and negative class is a set of values of
``label_field`` in the config, so adding a task needs no new labels file. The
labels file is committed: the benchmark then runs without this download and on
exactly the same polygons. Geometries are written in WGS84 with six decimals
(about 0.1 m).

Usage:
    uv run scripts/build-benchmark-labels.py grasslands_nl
    uv run scripts/build-benchmark-labels.py rotterdam_buildings
    uv run scripts/build-benchmark-labels.py treesatai_de

    # From a local copy of the source instead of the remote file
    uv run scripts/build-benchmark-labels.py grasslands_nl \\
        --source brpgewaspercelen_definitief_2024.gpkg
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import math
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from shapely.geometry import box

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCHMARKS = REPO_ROOT / "benchmarks"
# Dutch national grid (RD New), the horizontal CRS of the BRP and the 3D BAG.
RD_NEW = 28992


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "benchmark",
        nargs="?",
        help="benchmark id, i.e. a directory of benchmarks/ (default: the only one)",
    )
    parser.add_argument(
        "--source",
        help=(
            "local copy of the label source to read instead of the remote one: "
            "the BRP GeoPackage (or GeoParquet), a 3D BAG GeoPackage covering the area, "
            "or a directory with the extracted TreeSatAI geojson.zip and labels.zip"
        ),
    )
    args = parser.parse_args()

    ids = sorted(p.name for p in BENCHMARKS.iterdir() if (p / "config.json").is_file())
    if args.benchmark is None and len(ids) != 1:
        parser.error(f"name one of the benchmarks {ids}")
    task_dir = BENCHMARKS / (args.benchmark or ids[0])
    bench = json.loads((task_dir / "config.json").read_text(encoding="utf-8"))
    extent = bench["spatial_extent"]
    area = gpd.GeoSeries(
        [box(extent["west"], extent["south"], extent["east"], extent["north"])],
        crs=4326,
    )

    builders = {"brp": build_brp, "3dbag": build_3dbag, "treesatai": build_treesatai}
    source_type = bench["label_source"].get("type")
    if source_type not in builders:
        parser.error(f"label_source.type must be one of {sorted(builders)}, not {source_type!r}")
    labels = builders[source_type](bench, area, args.source)

    output = task_dir / bench["labels"]
    output.unlink(missing_ok=True)
    pyogrio.write_dataframe(
        labels.to_crs(4326),
        output,
        driver="GeoJSON",
        layer_options={"COORDINATE_PRECISION": 6, "RFC7946": "YES"},
    )

    print(f"wrote {output}: {len(labels)} labeled polygons")
    field = bench["label_field"]
    print(labels.groupby(field).size().sort_values(ascending=False).head(10).to_string())
    for task in bench["tasks"]:
        positive = labels[field].isin(task["positive_values"])
        negative_values = task.get("negative_values")
        negative = labels[field].isin(negative_values) if negative_values else ~positive
        print(
            f"task {task['id']}: {int(positive.sum())} {task['positive_class']}, "
            f"{int(negative.sum())} {task['negative_class']}"
        )


def stable_ids(frame: gpd.GeoDataFrame, prefix: str) -> gpd.GeoDataFrame:
    """Order north to south, then west to east, and number in that order."""
    points = frame.representative_point()
    frame = frame.assign(_y=-points.y.round(), _x=points.x.round())
    frame = frame.sort_values(["_y", "_x"]).drop(columns=["_y", "_x"]).reset_index(drop=True)
    frame["parcel_id"] = [f"{prefix}{index:04d}" for index in range(len(frame))]
    return frame


def build_brp(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Agricultural parcels of the Dutch crop register inside the area."""
    area = area.to_crs(RD_NEW)
    source = source or f"/vsicurl/{bench['label_source']['url']}"
    if source.endswith(".parquet"):
        parcels = gpd.read_parquet(source).to_crs(RD_NEW)
        parcels = parcels[parcels.intersects(area.iloc[0])]
    else:
        parcels = pyogrio.read_dataframe(source, bbox=tuple(area.total_bounds))
    print(f"read {len(parcels)} parcels intersecting the area from {source}")

    parcels = parcels[parcels.within(area.iloc[0])]
    parcels = parcels[parcels["category"].isin(bench["categories"])].copy()
    # Crop names carry trailing blanks in the register.
    parcels["gewas"] = parcels["gewas"].str.strip()

    parcels["geometry"] = parcels.buffer(-float(bench["interior_buffer_m"])).simplify(1.0)
    parcels = parcels[~parcels.is_empty]
    parcels["area_ha"] = (parcels.area / 1e4).round(2)
    parcels = parcels[parcels["area_ha"] >= float(bench["min_area_ha"])]

    parcels = stable_ids(parcels, "p")
    return parcels[["parcel_id", "gewascode", "gewas", "category", "area_ha", "geometry"]]


def read_3dbag(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """3D BAG building parts around the area with their height above ground.

    The 3D BAG publishes one gzipped GeoPackage per tile. The tiles covering
    the area are looked up in the release's tile index and downloaded to a
    temporary directory (GDAL cannot seek in a remote gzip). Roof heights are
    on the building parts of ``height_layer`` (``height_field``, in m above
    NAP), the ground level on the buildings of ``ground_layer``
    (``ground_field``), joined by ``identificatie``.
    """
    label_source = bench["label_source"]
    bounds = tuple(area.to_crs(RD_NEW).total_bounds)
    with tempfile.TemporaryDirectory() as directory:
        if source:
            paths = [source]
        else:
            tiles = pyogrio.read_dataframe(
                f"/vsicurl/{label_source['tile_index']}", bbox=bounds, read_geometry=False
            )
            paths = []
            for tile_id in sorted(tiles["tile_id"]):
                url = label_source["tile_url"].format(
                    tile_id=tile_id, tile_name=tile_id.replace("/", "-")
                )
                path = Path(directory) / f"{tile_id.replace('/', '-')}.gpkg"
                with urllib.request.urlopen(url, timeout=300) as response:
                    path.write_bytes(gzip.decompress(response.read()))
                paths.append(str(path))
            print(f"downloaded {len(paths)} 3D BAG tiles covering the area")

        parts, grounds = [], []
        for path in paths:
            parts.append(
                pyogrio.read_dataframe(
                    path,
                    layer=bench["height_layer"],
                    bbox=bounds,
                    columns=["identificatie", bench["height_field"]],
                )
            )
            grounds.append(
                pyogrio.read_dataframe(
                    path,
                    layer=bench["ground_layer"],
                    bbox=bounds,
                    columns=["identificatie", bench["ground_field"]],
                    read_geometry=False,
                )
            )
    crs = parts[0].crs
    parts = pd.concat(parts, ignore_index=True)
    grounds = pd.concat(grounds, ignore_index=True).drop_duplicates("identificatie")
    # A building on a tile border is in both tiles.
    parts = parts[~parts.geometry.normalize().to_wkb().duplicated()]
    buildings = gpd.GeoDataFrame(
        parts.merge(grounds, on="identificatie", how="inner"), geometry="geometry", crs=crs
    )
    # 3D BAG declares RD New + NAP height (EPSG:7415); keep the horizontal part.
    buildings = buildings.set_crs(RD_NEW, allow_override=True)
    buildings["height_m"] = buildings[bench["height_field"]] - buildings[bench["ground_field"]]
    print(f"read {len(buildings)} building parts around the area")
    return buildings[["height_m", "geometry"]]


def build_3dbag(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Grid cells labeled high-rise, mid-rise or low-rise from 3D BAG heights."""
    projection = bench["projection"]
    size = float(bench["grid_size_m"])
    buildings = read_3dbag(bench, area, source).to_crs(projection)
    buildings = buildings[buildings["height_m"].notna() & (buildings["height_m"] > 0)]

    # Cells aligned to multiples of the grid size, completely inside the area.
    west, south, east, north = area.to_crs(projection).total_bounds
    xs = np.arange(math.ceil(west / size) * size, math.floor(east / size) * size, size)
    ys = np.arange(math.ceil(south / size) * size, math.floor(north / size) * size, size)
    cells = gpd.GeoDataFrame(
        geometry=[box(x, y, x + size, y + size) for y in ys for x in xs], crs=projection
    )
    cells["cell"] = np.arange(len(cells))

    pieces = gpd.overlay(
        cells, buildings[["height_m", "geometry"]], how="intersection", keep_geom_type=True
    )
    pieces["area"] = pieces.area
    pieces["weighted"] = pieces["area"] * pieces["height_m"]
    sums = pieces.groupby("cell")[["area", "weighted"]].sum()
    cells["built_fraction"] = (
        cells["cell"].map(sums["area"]).fillna(0.0) / (size * size)
    ).round(3)
    cells["height_m"] = (cells["cell"].map(sums["weighted"] / sums["area"])).round(1)
    cells = cells[cells["built_fraction"] >= float(bench["min_built_fraction"])].copy()

    cells["height_class"] = "mid"
    cells.loc[cells["height_m"] >= float(bench["high_rise_min_m"]), "height_class"] = "high"
    cells.loc[cells["height_m"] <= float(bench["low_rise_max_m"]), "height_class"] = "low"

    cells = stable_ids(cells, "c")
    return cells[["parcel_id", "height_class", "height_m", "built_fraction", "geometry"]]


def download_zip(url: str, directory: Path) -> None:
    """Extract the zip file at ``url`` into ``directory``."""
    with urllib.request.urlopen(url, timeout=300) as response:
        zipfile.ZipFile(io.BytesIO(response.read())).extractall(directory)


def build_treesatai(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """TreeSatAI 60 m patches inside the area, labeled by their main genus."""
    label_source = bench["label_source"]
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(source or temporary)
        if not source:
            download_zip(label_source["patches"], directory)
            download_zip(label_source["species"], directory)
            print("downloaded the TreeSatAI patch footprints and genus shares")
        patches = pyogrio.read_dataframe(directory / label_source["patch_layer"])
        shares = json.loads((directory / label_source["species_file"]).read_text())
    print(f"read {len(patches)} TreeSatAI patches")

    patches = patches[patches.within(area.to_crs(patches.crs).iloc[0])]
    patches = patches[patches["YEAR"].isin(bench["label_years"])].copy()

    # Genus shares per image file, e.g. [["Picea", 0.85], ["Fagus", 0.15]].
    main = {
        name.removesuffix(".tif"): max(genera, key=lambda genus: genus[1])
        for name, genera in shares.items()
        if genera
    }
    patches = patches[patches["IMG_ID"].isin(main.keys())].copy()
    patches["genus"] = patches["IMG_ID"].map(lambda image: main[image][0])
    patches["purity"] = patches["IMG_ID"].map(lambda image: round(main[image][1], 3))
    patches = patches[patches["purity"] >= float(bench["min_purity"])]
    # l1 of the archive is the leaf type of the patch's labeled stand.
    patches = patches.rename(columns={"l1": "leaf_type", "BT_BOT": "species", "YEAR": "year"})

    # Of overlapping patches keep the purest (then the first by image id).
    patches = patches.sort_values(["purity", "IMG_ID"], ascending=[False, True])
    kept, keep = [], []
    for geometry in patches.geometry:
        free = not any(geometry.overlaps(other) for other in kept)
        keep.append(free)
        if free:
            kept.append(geometry)
    patches = patches[keep]

    patches = stable_ids(patches.to_crs(bench["projection"]), "t")
    return patches[
        ["parcel_id", "leaf_type", "genus", "species", "purity", "year", "IMG_ID", "geometry"]
    ]


if __name__ == "__main__":
    main()
