#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "geopandas",
#     "pyarrow",
#     "py7zr",
#     "pyogrio",
#     "rasterio",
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
    building parts minus ground ``ground_field`` of their building). With
    ``high_rise_min_m`` and ``low_rise_max_m`` (binary classification),
    ``height_class`` is ``high`` at or above the first, ``low`` at or below
    the second and ``mid`` in between; a regression benchmark uses
    ``height_m`` itself. Cells with less than ``min_built_fraction`` built are
    dropped.
    The 3D BAG tiles covering the area are found in the release's tile index
    (``label_source.tile_index``) and downloaded from ``label_source.tile_url``.

``metsakeskus``
    Square blocks of ``grid_size_m`` (a multiple of the 16 m grid) from the
    open forest resource grid of the Finnish Forest Centre (Suomen
    metsäkeskus), read from its WFS (``label_source.wfs``, layer
    ``label_source.layer``) in 1 km tiles. The grid's tree data come from
    airborne laser scanning calibrated with field plots, the inventory
    BioMassters took its biomass reference from. A cell's value is its
    ``value_field`` (stem volume in m³/ha by default), 0 for a cell of forest
    land in open regeneration (development class ``A0``) without one; a block
    is kept only when every one of its cells has a value, and takes their
    mean.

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

``dynamic_earthnet``
    A grid of ``grid_size_m`` cells over one area (``label_source.area_id``)
    of the GEO-Bench-2 version of DynamicEarthNet, labeled by the land-cover
    class (``label_source.classes``) that covers most of the cell over the
    monthly 3 m label masks of ``label_years``. ``purity`` is that class's
    share; cells below ``min_purity`` are dropped. The grid is aligned to the
    label pixels, so ``grid_size_m`` must be a multiple of 3 m.

``burn_scars``
    A grid of ``grid_size_m`` cells over one sample (``label_source.sample``)
    of the GEO-Bench-2 version of the NASA/IBM HLS Burn Scars dataset, inside
    the benchmark area, labeled ``burned`` or ``unburned`` from the 30 m burn
    scar mask; cells with a burned share strictly between ``max_unburned``
    and ``min_burned`` are dropped. ``grid_size_m`` must be a multiple of 30 m.

``rpg``
    The agricultural parcels of the French crop register (Registre
    Parcellaire Graphique, RPG) that lie completely inside the benchmark area,
    with their crop code (``code_cultu``) and crop group, read from the IGN
    WFS layer ``label_source.layer``. As for ``brp``, every parcel is shrunk
    by ``interior_buffer_m`` and parcels smaller than ``min_area_ha`` are
    dropped.

``ai4smallfarms``
    A square grid of ``grid_size_m`` cells in the benchmark projection over
    one tile (``label_source.tile_id``) of AI4SmallFarms, the hand-digitized
    field polygons of Vietnam and Cambodia that Fields of The World includes.
    Gaps between fields up to twice ``close_gaps_m`` wide (bunds, paths,
    ditches) are counted as field land by a morphological closing.
    ``field_fraction`` is the share of a cell covered by fields; ``cover`` is
    ``field`` at or above ``min_field``, ``other`` at or below ``max_field``,
    and the cells in between are dropped. The tile's field GeoPackage
    (``label_source.areas``) and the tile index (``label_source.tiles``) are
    files of the versioned DANS dataset; the area must lie inside the tile,
    since land outside it has no labels.

``fr_mesh20m``
    Square blocks of ``grid_size_m`` (a multiple of 20 m) from a Japanese
    prefecture's forest resource mesh (森林資源量集計メッシュ), the 20 m grid
    of airborne laser scanning results the Forestry Agency publishes on
    G-Spatial (Geospatial Information Center) under the forest resource data
    standard (森林資源データ解析・管理標準仕様書 ver. 2.0). The mesh cells are
    split along stand boundaries, each piece with its forest area
    (``面積_ha``) and values per hectare. A block is kept when its pieces cover
    at least ``min_forest_fraction`` of it, and takes the area-weighted mean of
    ``value_field`` (stem volume ``ha材積`` by default), of the mean tree
    height and the species covering most of it. The map sheets covering the
    area are 7z archives with one GeoPackage each (``label_source.archives``,
    checked against their ``sha256``).

The two GEO-Bench-2 sources are ``.tortilla`` files on Hugging Face (pinned
to a commit in ``label_source.parts``). A tortilla starts with ``#y``, the
offset and length of its footer, a Parquet table with one row per sample;
every sample is itself a tortilla whose footer lists its files. Only these
footers and the label GeoTIFFs are read, with HTTP range requests.

In a binary classification, each task's positive and negative class is a
set of values of ``label_field`` in the config, so adding a task needs no new
labels file; in a regression, ``label_field`` is the numeric target. The
labels file is committed: the benchmark then runs without this download and on
exactly the same polygons. Geometries are written in WGS84 with six decimals
(about 0.1 m).

Usage:
    uv run scripts/build-benchmark-labels.py grasslands_nl
    uv run scripts/build-benchmark-labels.py rotterdam_buildings_binary_classification
    uv run scripts/build-benchmark-labels.py rotterdam_buildings_regression
    uv run scripts/build-benchmark-labels.py treesatai_de
    uv run scripts/build-benchmark-labels.py dynamic_earthnet_ug
    uv run scripts/build-benchmark-labels.py burn_scars_us
    uv run scripts/build-benchmark-labels.py crops_fr
    uv run scripts/build-benchmark-labels.py forest_volume_fi
    uv run scripts/build-benchmark-labels.py fields_vn
    uv run scripts/build-benchmark-labels.py forest_volume_jp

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

import struct
import urllib.parse

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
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
            "a directory with the extracted TreeSatAI geojson.zip and labels.zip, "
            "a GeoJSON/GeoPackage of Finnish Forest Centre grid cells, "
            "an AI4SmallFarms tile GeoPackage (*_areas.gpkg), "
            "or a GeoPackage of a Japanese forest resource mesh sheet"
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

    builders = {
        "brp": build_brp,
        "3dbag": build_3dbag,
        "treesatai": build_treesatai,
        "dynamic_earthnet": build_dynamic_earthnet,
        "burn_scars": build_burn_scars,
        "rpg": build_rpg,
        "metsakeskus": build_metsakeskus,
        "ai4smallfarms": build_ai4smallfarms,
        "fr_mesh20m": build_fr_mesh20m,
    }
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
    if bench.get("type") == "regression":
        print(labels[field].describe().to_string())
        return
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


def square_grid(area: gpd.GeoSeries, projection: int, size: float) -> gpd.GeoDataFrame:
    """Cells of ``size`` m aligned to multiples of it, completely inside the
    area's bounding box in ``projection``, numbered in column ``cell``."""
    west, south, east, north = area.to_crs(projection).total_bounds
    xs = np.arange(math.ceil(west / size) * size, math.floor(east / size) * size, size)
    ys = np.arange(math.ceil(south / size) * size, math.floor(north / size) * size, size)
    cells = gpd.GeoDataFrame(
        geometry=[box(x, y, x + size, y + size) for y in ys for x in xs], crs=projection
    )
    cells["cell"] = np.arange(len(cells))
    return cells


def build_3dbag(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Grid cells labeled high-rise, mid-rise or low-rise from 3D BAG heights."""
    projection = bench["projection"]
    size = float(bench["grid_size_m"])
    buildings = read_3dbag(bench, area, source).to_crs(projection)
    buildings = buildings[buildings["height_m"].notna() & (buildings["height_m"] > 0)]

    cells = square_grid(area, projection, size)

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

    columns = ["parcel_id", "height_m", "built_fraction", "geometry"]
    # A regression benchmark uses height_m itself and sets no thresholds.
    if "high_rise_min_m" in bench and "low_rise_max_m" in bench:
        cells["height_class"] = "mid"
        cells.loc[cells["height_m"] >= float(bench["high_rise_min_m"]), "height_class"] = "high"
        cells.loc[cells["height_m"] <= float(bench["low_rise_max_m"]), "height_class"] = "low"
        columns.insert(1, "height_class")

    cells = stable_ids(cells, "c")
    return cells[columns]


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


# --- GEO-Bench-2 tortilla files --------------------------------------------


def read_range(url: str, start: int, length: int) -> bytes:
    request = urllib.request.Request(url, headers={"Range": f"bytes={start}-{start + length - 1}"})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def tortilla_footer(url: str, start: int = 0) -> pd.DataFrame:
    """The footer table of the tortilla that begins at byte ``start``.

    The ``tortilla:offset`` of every row is made absolute (from the start of
    the file), so a row can be read, or opened as a nested tortilla, directly.
    """
    header = read_range(url, start, 50)
    if header[:2] != b"#y":
        raise ValueError(f"{url} at {start} is not a tortilla")
    offset, length = struct.unpack("<QQ", header[2:18])
    footer = pd.read_parquet(io.BytesIO(read_range(url, start + offset, length)))
    footer["tortilla:offset"] = footer["tortilla:offset"] + start
    return footer


def tortilla_samples(parts: list[str]) -> pd.DataFrame:
    """The sample tables of every part of a (possibly split) tortilla."""
    return pd.concat(
        [tortilla_footer(url).assign(url=url) for url in parts], ignore_index=True
    )


def tortilla_file(sample: pd.Series, name: str) -> tuple[np.ndarray, rasterio.Affine, str]:
    """Band 1, transform and CRS of the GeoTIFF ``name`` inside one sample."""
    files = tortilla_footer(sample["url"], int(sample["tortilla:offset"]))
    entry = files[files["tortilla:id"] == name].iloc[0]
    data = read_range(sample["url"], int(entry["tortilla:offset"]), int(entry["tortilla:length"]))
    with rasterio.MemoryFile(data) as memory, memory.open() as raster:
        # Some GeoTIFFs carry a datum-less WKT; the footer's EPSG code is exact.
        crs = entry.get("stac:crs") or raster.crs.to_string()
        return raster.read(1), raster.transform, crs


def block_grid(
    transform: rasterio.Affine, shape: tuple, block: int, crs: str
) -> gpd.GeoDataFrame:
    """Square cells of ``block`` x ``block`` pixels of a raster grid."""
    rows, columns = shape[0] // block, shape[1] // block
    size = transform.a * block
    cells = [
        box(
            transform.c + column * size,
            transform.f - (row + 1) * size,
            transform.c + (column + 1) * size,
            transform.f - row * size,
        )
        for row in range(rows)
        for column in range(columns)
    ]
    return gpd.GeoDataFrame(geometry=cells, crs=crs)


def block_shares(labels: np.ndarray, block: int, values: int) -> np.ndarray:
    """Pixel counts of every value 0 .. values-1 per block, shape (values, rows, columns)."""
    rows, columns = labels.shape[0] // block, labels.shape[1] // block
    labels = labels[: rows * block, : columns * block]
    blocks = labels.reshape(rows, block, columns, block)
    return np.stack([(blocks == value).sum(axis=(1, 3)) for value in range(values)])


def build_dynamic_earthnet(
    bench: dict, area: gpd.GeoSeries, source: str | None
) -> gpd.GeoDataFrame:
    """Grid cells of one DynamicEarthNet area labeled by majority land cover."""
    label_source = bench["label_source"]
    classes = label_source["classes"]
    samples = tortilla_samples(label_source["parts"])
    samples = samples[samples["area_id"] == label_source["area_id"]]
    months = samples["original_id"].str[-7:]
    samples = samples[months.str[:4].isin(bench["label_years"])]
    print(f"reading {len(samples)} monthly label masks of area {label_source['area_id']}")

    size = float(bench["grid_size_m"])
    counts, grids = {}, {}
    for _, sample in samples.iterrows():
        labels, transform, crs = tortilla_file(sample, "label")
        block = round(size / transform.a)
        if not math.isclose(block * transform.a, size):
            raise ValueError(f"grid_size_m {size} is not a multiple of the {transform.a} m pixels")
        key = (transform.c, transform.f)
        shares = block_shares(labels, block, len(classes))
        counts[key] = counts.get(key, 0) + shares
        grids[key] = block_grid(transform, labels.shape, block, crs)

    cells = []
    for key, grid in grids.items():
        total = counts[key].sum(axis=0)
        main = counts[key].argmax(axis=0)
        purity = counts[key].max(axis=0) / np.maximum(total, 1)
        grid["land_cover"] = [classes[index] for index in main.ravel()]
        grid["purity"] = purity.ravel().round(3)
        grid["labeled"] = total.ravel() > 0
        cells.append(grid)
    cells = gpd.GeoDataFrame(pd.concat(cells, ignore_index=True), crs=cells[0].crs)
    cells = cells[cells["labeled"] & (cells["purity"] >= float(bench["min_purity"]))]
    cells = cells.to_crs(bench["projection"])
    cells = cells[cells.within(area.to_crs(bench["projection"]).iloc[0])]
    cells = stable_ids(cells, "c")
    return cells[["parcel_id", "land_cover", "purity", "geometry"]]


def build_burn_scars(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Grid cells of one HLS Burn Scars sample labeled burned or unburned."""
    label_source = bench["label_source"]
    samples = tortilla_samples(label_source["parts"])
    sample = samples[samples["tortilla:id"] == label_source["sample"]].iloc[0]
    labels, transform, crs = tortilla_file(sample, "label")
    size = float(bench["grid_size_m"])
    block = round(size / transform.a)
    if not math.isclose(block * transform.a, size):
        raise ValueError(f"grid_size_m {size} is not a multiple of the {transform.a} m pixels")
    print(f"read the burn scar mask of {label_source['sample']} ({crs})")

    shares = block_shares(labels, block, 2)
    cells = block_grid(transform, labels.shape, block, crs)
    total = shares.sum(axis=0).ravel()
    cells["burned_fraction"] = (shares[1].ravel() / np.maximum(total, 1)).round(3)
    cells = cells[total == block * block]
    cells["burn"] = None
    cells.loc[cells["burned_fraction"] >= float(bench["min_burned"]), "burn"] = "burned"
    cells.loc[cells["burned_fraction"] <= float(bench["max_unburned"]), "burn"] = "unburned"
    cells = cells[cells["burn"].notna()]
    cells = cells.to_crs(bench["projection"])
    cells = cells[cells.within(area.to_crs(bench["projection"]).iloc[0])]
    cells = stable_ids(cells, "c")
    return cells[["parcel_id", "burn", "burned_fraction", "geometry"]]


def build_rpg(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Agricultural parcels of the French crop register inside the area."""
    label_source = bench["label_source"]
    if source:
        parcels = gpd.read_file(source)
    else:
        west, south, east, north = area.total_bounds
        query = urllib.parse.urlencode(
            {
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "GetFeature",
                "TYPENAMES": label_source["layer"],
                "OUTPUTFORMAT": "application/json",
                "SRSNAME": "EPSG:4326",
                # WFS 2.0 with an EPSG URN takes latitude first.
                "BBOX": f"{south},{west},{north},{east},urn:ogc:def:crs:EPSG::4326",
                "COUNT": 50000,
            }
        )
        with urllib.request.urlopen(f"{label_source['wfs']}?{query}", timeout=300) as response:
            parcels = gpd.read_file(io.BytesIO(response.read()))
    print(f"read {len(parcels)} parcels intersecting the area")

    projection = bench["projection"]
    parcels = parcels.set_crs(4326, allow_override=True).to_crs(projection)
    parcels = parcels[parcels.within(area.to_crs(projection).iloc[0])].copy()
    parcels["geometry"] = parcels.buffer(-float(bench["interior_buffer_m"])).simplify(1.0)
    parcels = parcels[~parcels.is_empty]
    parcels["area_ha"] = (parcels.area / 1e4).round(2)
    parcels = parcels[parcels["area_ha"] >= float(bench["min_area_ha"])]
    parcels = stable_ids(parcels, "p")
    return parcels[["parcel_id", "code_cultu", "code_group", "area_ha", "geometry"]]


# The Finnish Forest Centre grid: 16 m cells in ETRS-TM35FIN, aligned to
# multiples of 16 m.
TM35FIN = 3067
FOREST_CELL_M = 16


def read_metsakeskus(bench: dict, bounds: tuple, source: str | None) -> gpd.GeoDataFrame:
    """Grid cells intersecting ``bounds`` (TM35FIN), from the WFS in 1 km
    tiles and pages, or from a local copy."""
    if source:
        return gpd.read_file(source).to_crs(TM35FIN)
    label_source = bench["label_source"]
    west, south, east, north = bounds
    frames = []
    page = 2000
    for x in np.arange(math.floor(west / 1000) * 1000, east, 1000):
        for y in np.arange(math.floor(south / 1000) * 1000, north, 1000):
            start = 0
            while True:
                query = urllib.parse.urlencode(
                    {
                        "SERVICE": "WFS",
                        "VERSION": "2.0.0",
                        "REQUEST": "GetFeature",
                        "TYPENAMES": label_source["layer"],
                        "OUTPUTFORMAT": "application/json",
                        "SRSNAME": f"EPSG:{TM35FIN}",
                        "BBOX": f"{x},{y},{x + 1000},{y + 1000},EPSG:{TM35FIN}",
                        "SORTBY": "GRIDCELLID",
                        "COUNT": page,
                        "STARTINDEX": start,
                    }
                )
                with urllib.request.urlopen(f"{label_source['wfs']}?{query}", timeout=300) as response:
                    chunk = gpd.read_file(io.BytesIO(response.read()))
                frames.append(chunk)
                if len(chunk) < page:
                    break
                start += page
    cells = pd.concat(frames, ignore_index=True).drop_duplicates("GRIDCELLID")
    return gpd.GeoDataFrame(cells, geometry="geometry").set_crs(TM35FIN, allow_override=True)


def build_metsakeskus(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Blocks of the Finnish Forest Centre grid labeled with their mean
    stem volume."""
    size = float(bench["grid_size_m"])
    if size % FOREST_CELL_M:
        raise SystemExit(f"grid_size_m must be a multiple of {FOREST_CELL_M} m")
    bounds = area.to_crs(TM35FIN).total_bounds
    cells = read_metsakeskus(bench, bounds, source)
    print(f"read {len(cells)} grid cells around the area")

    field = bench.get("value_field", "VOLUME")
    value = pd.to_numeric(cells[field], errors="coerce")
    clear_cut = (cells["DEVELOPMENTCLASS"] == "A0") & (cells["MAINGROUP"] == 1)
    cells["value"] = value.where(value.notna() | ~clear_cut, 0.0)
    corner = cells.geometry.bounds
    cells["column"] = np.floor((corner["minx"] + FOREST_CELL_M / 2) / size).astype(int)
    cells["row"] = np.floor((corner["miny"] + FOREST_CELL_M / 2) / size).astype(int)

    per_block = int(size // FOREST_CELL_M) ** 2
    blocks = cells.groupby(["column", "row"]).agg(
        cells=("value", "size"),
        valued=("value", "count"),
        value=("value", "mean"),
        tree_data_date=("TREEDATADATE", "max"),
    )
    blocks = blocks[(blocks["cells"] == per_block) & (blocks["valued"] == per_block)].reset_index()
    blocks = gpd.GeoDataFrame(
        blocks,
        geometry=[
            box(c * size, r * size, (c + 1) * size, (r + 1) * size)
            for c, r in zip(blocks["column"], blocks["row"])
        ],
        crs=TM35FIN,
    )
    inside = area.to_crs(TM35FIN).iloc[0]
    blocks = blocks[blocks.within(inside)].copy()
    blocks[bench["label_field"]] = blocks["value"].round(1)
    blocks["tree_data_date"] = blocks["tree_data_date"].astype(str).str[:10]
    blocks = stable_ids(blocks, "b")
    return blocks[["parcel_id", bench["label_field"], "tree_data_date", "geometry"]]


def build_ai4smallfarms(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Grid cells of one AI4SmallFarms tile labeled field or other land by
    their share covered by field polygons."""
    label_source = bench["label_source"]
    projection = bench["projection"]
    size = float(bench["grid_size_m"])
    with tempfile.TemporaryDirectory() as directory:
        paths = {}
        for key in ("tiles", "areas"):
            if key == "areas" and source:
                paths[key] = source
                continue
            paths[key] = str(Path(directory) / f"{key}.gpkg")
            with urllib.request.urlopen(label_source[key], timeout=300) as response:
                Path(paths[key]).write_bytes(response.read())
        tiles = pyogrio.read_dataframe(paths["tiles"])
        fields = pyogrio.read_dataframe(paths["areas"])
    print(f"read {len(fields)} field polygons of tile {label_source['tile_id']}")

    tile = tiles[tiles["id"] == label_source["tile_id"]].to_crs(projection).geometry.iloc[0]
    inside = area.to_crs(projection).iloc[0]
    if not inside.within(tile):
        raise SystemExit(f"the area is not inside tile {label_source['tile_id']}, which alone is labeled")

    fields = fields.to_crs(projection)
    # Merge the polygons so that touching or overlapping fields count once.
    merged = fields.geometry.make_valid().union_all()
    # Fields are digitized one by one, leaving the bunds, paths and ditches
    # between them unlabeled; a closing (grow, then shrink) by close_gaps_m
    # counts gaps up to twice that wide as field land, but not roads,
    # villages or ponds.
    gap = float(bench.get("close_gaps_m", 0))
    if gap:
        merged = merged.buffer(gap, join_style="mitre").buffer(-gap, join_style="mitre")
    fields = gpd.GeoDataFrame(geometry=[merged], crs=projection)
    cells = square_grid(area, projection, size)
    cells = cells[cells.within(inside)]
    pieces = gpd.overlay(cells, fields, how="intersection", keep_geom_type=True)
    covered = pieces.assign(area=pieces.area).groupby("cell")["area"].sum()
    cells["field_fraction"] = (cells["cell"].map(covered).fillna(0.0) / (size * size)).clip(0, 1).round(3)

    cells["cover"] = None
    cells.loc[cells["field_fraction"] >= float(bench["min_field"]), "cover"] = "field"
    cells.loc[cells["field_fraction"] <= float(bench["max_field"]), "cover"] = "other"
    cells = cells[cells["cover"].notna()]
    cells = stable_ids(cells, "c")
    return cells[["parcel_id", "cover", "field_fraction", "geometry"]]


# The Japanese forest resource mesh: 20 m cells aligned to multiples of 20 m
# in the prefecture's zone of the Japan Plane Rectangular CS.
FR_MESH_M = 20


def read_fr_mesh20m(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Mesh pieces around the area from the map sheet archives, or from a
    local GeoPackage."""
    import hashlib

    import py7zr

    columns = ["面積_ha", "平均樹高", "解析樹種", "森林計測年", bench.get("value_field", "ha材積")]
    if source:
        crs = pyogrio.read_info(source)["crs"]
        return pyogrio.read_dataframe(
            source, columns=columns, bbox=tuple(area.to_crs(crs).total_bounds)
        )
    frames = []
    with tempfile.TemporaryDirectory() as directory:
        for archive in bench["label_source"]["archives"]:
            with urllib.request.urlopen(archive["url"], timeout=600) as response:
                data = response.read()
            digest = hashlib.sha256(data).hexdigest()
            if digest != archive["sha256"]:
                raise SystemExit(f"{archive['url']} has sha256 {digest}, not {archive['sha256']}")
            with py7zr.SevenZipFile(io.BytesIO(data)) as packed:
                packed.extractall(directory)
        for path in sorted(Path(directory).rglob("*.gpkg")):
            crs = pyogrio.read_info(path)["crs"]
            frames.append(
                pyogrio.read_dataframe(
                    path, columns=columns, bbox=tuple(area.to_crs(crs).total_bounds)
                )
            )
    print(f"read {len(frames)} map sheets")
    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=frames[0].crs)


def build_fr_mesh20m(bench: dict, area: gpd.GeoSeries, source: str | None) -> gpd.GeoDataFrame:
    """Blocks of a Japanese forest resource mesh labeled with their
    area-weighted mean stem volume."""
    size = float(bench["grid_size_m"])
    if size % FR_MESH_M:
        raise SystemExit(f"grid_size_m must be a multiple of {FR_MESH_M} m")
    pieces = read_fr_mesh20m(bench, area, source)
    pieces = pieces[pieces["面積_ha"] > 0].copy()
    print(f"read {len(pieces)} mesh pieces around the area, surveyed {sorted(pieces['森林計測年'].unique())}")

    field = bench.get("value_field", "ha材積")
    points = pieces.geometry.representative_point()
    pieces["column"] = np.floor(points.x / size).astype(int)
    pieces["row"] = np.floor(points.y / size).astype(int)
    pieces["volume"] = pieces[field] * pieces["面積_ha"]
    pieces["height"] = pieces["平均樹高"] * pieces["面積_ha"]
    grouped = pieces.groupby(["column", "row"])
    blocks = grouped[["面積_ha", "volume", "height"]].sum()
    # The species covering most of the block.
    species = pieces.groupby(["column", "row", "解析樹種"])["面積_ha"].sum()
    blocks["species"] = species.groupby(level=[0, 1]).idxmax().map(lambda key: key[2])
    blocks["forest_fraction"] = blocks["面積_ha"] * 1e4 / (size * size)
    blocks = blocks[blocks["forest_fraction"] >= float(bench["min_forest_fraction"])].reset_index()

    crs = pieces.crs
    blocks = gpd.GeoDataFrame(
        blocks,
        geometry=[
            box(c * size, r * size, (c + 1) * size, (r + 1) * size)
            for c, r in zip(blocks["column"], blocks["row"])
        ],
        crs=crs,
    )
    blocks = blocks[blocks.within(area.to_crs(crs).iloc[0])].copy()
    blocks[bench["label_field"]] = (blocks["volume"] / blocks["面積_ha"]).round(1)
    blocks["height_m"] = (blocks["height"] / blocks["面積_ha"]).round(1)
    blocks["forest_fraction"] = blocks["forest_fraction"].clip(upper=1).round(3)
    blocks = stable_ids(blocks.to_crs(bench["projection"]), "b")
    return blocks[
        ["parcel_id", bench["label_field"], "height_m", "species", "forest_fraction", "geometry"]
    ]


if __name__ == "__main__":
    main()
