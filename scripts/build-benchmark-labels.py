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
"""Extract the benchmark's labeled parcels from the Dutch crop register.

Reads ``benchmarks/<id>/config.json`` and writes ``benchmarks/<id>/labels.geojson``: the
agricultural parcels of the Basisregistratie Gewaspercelen (BRP) that lie
completely inside the benchmark area, with their crop code (``gewascode``) and
name. The benchmark derives each task's positive and negative class from the
crop codes in the config, so adding a task needs no new labels file.

The BRP is published per year as one GeoPackage of several GB. GDAL reads it
over HTTP range requests (``/vsicurl/``) and its spatial index, so only the
pages covering the area are downloaded. The labels file is committed: the
benchmark then runs without this download and on exactly the same parcels.

Every parcel is shrunk by ``interior_buffer_m`` so mixed pixels at field edges
do not enter a parcel's mean embedding, and parcels whose interior is smaller
than ``min_area_ha`` are dropped. Geometries are simplified by 1 m and written
in WGS84 with six decimals (about 0.1 m).

Usage:
    uv run scripts/build-benchmark-labels.py            # the only benchmark
    uv run scripts/build-benchmark-labels.py nl_peel_2024

    # From a local copy of the GeoPackage instead of the remote file
    uv run scripts/build-benchmark-labels.py --source brpgewaspercelen_definitief_2024.gpkg
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import pyogrio
from shapely.geometry import box

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCHMARKS = REPO_ROOT / "benchmarks"
# Dutch national grid (RD New), the CRS of the BRP GeoPackage.
BRP_CRS = 28992


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "benchmark",
        nargs="?",
        help="benchmark id, i.e. a directory of benchmarks/ (default: the only one)",
    )
    parser.add_argument(
        "--source",
        help="local BRP GeoPackage (or GeoParquet) to read instead of label_source.url",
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
    ).to_crs(BRP_CRS)
    source = args.source or f"/vsicurl/{bench['label_source']['url']}"
    if source.endswith(".parquet"):
        parcels = gpd.read_parquet(source).to_crs(BRP_CRS)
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

    # Stable ids: ordered north to south, then west to east.
    points = parcels.representative_point()
    parcels = parcels.assign(_y=-points.y.round(), _x=points.x.round())
    parcels = parcels.sort_values(["_y", "_x"]).reset_index(drop=True)
    parcels["parcel_id"] = [f"p{index:04d}" for index in range(len(parcels))]

    labels = parcels[
        ["parcel_id", "gewascode", "gewas", "category", "area_ha", "geometry"]
    ].to_crs(4326)
    output = task_dir / bench["labels"]
    output.unlink(missing_ok=True)
    pyogrio.write_dataframe(
        labels,
        output,
        driver="GeoJSON",
        layer_options={"COORDINATE_PRECISION": 6, "RFC7946": "YES"},
    )

    print(f"wrote {output}: {len(labels)} parcels")
    counts = labels.groupby(["gewascode", "gewas"]).size().sort_values(ascending=False)
    print(counts.head(10).to_string())
    for task in bench["tasks"]:
        positive = labels["gewascode"].isin(task["positive_crop_codes"])
        negative_codes = task.get("negative_crop_codes")
        negative = labels["gewascode"].isin(negative_codes) if negative_codes else ~positive
        print(
            f"task {task['id']}: {int(positive.sum())} {task['positive_class']}, "
            f"{int(negative.sum())} {task['negative_class']}"
        )


if __name__ == "__main__":
    main()
