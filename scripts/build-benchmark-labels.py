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

Reads ``benchmarks/config.json`` and writes ``benchmarks/labels.geojson``: the
agricultural parcels of the Basisregistratie Gewaspercelen (BRP) that lie
completely inside the task's area, labeled 1 when their crop code is one of
``positive_crop_codes`` and 0 otherwise.

The BRP is published per year as one GeoPackage of several GB. GDAL reads it
over HTTP range requests (``/vsicurl/``) and its spatial index, so only the
pages covering the area are downloaded. The labels file is committed: the
benchmark then runs without this download and on exactly the same parcels.

Every parcel is shrunk by ``interior_buffer_m`` so mixed pixels at field edges
do not enter a parcel's mean embedding, and parcels whose interior is smaller
than ``min_area_ha`` are dropped. Geometries are simplified by 1 m and written
in WGS84 with six decimals (about 0.1 m).

Usage:
    uv run scripts/build-benchmark-labels.py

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
TASK_DIR = REPO_ROOT / "benchmarks"
# Dutch national grid (RD New), the CRS of the BRP GeoPackage.
BRP_CRS = 28992


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source",
        help="local BRP GeoPackage (or GeoParquet) to read instead of label_source.url",
    )
    args = parser.parse_args()

    task = json.loads((TASK_DIR / "config.json").read_text(encoding="utf-8"))
    extent = task["spatial_extent"]

    area = gpd.GeoSeries(
        [box(extent["west"], extent["south"], extent["east"], extent["north"])],
        crs=4326,
    ).to_crs(BRP_CRS)
    source = args.source or f"/vsicurl/{task['label_source']['url']}"
    if source.endswith(".parquet"):
        parcels = gpd.read_parquet(source).to_crs(BRP_CRS)
        parcels = parcels[parcels.intersects(area.iloc[0])]
    else:
        parcels = pyogrio.read_dataframe(source, bbox=tuple(area.total_bounds))
    print(f"read {len(parcels)} parcels intersecting the area from {source}")

    parcels = parcels[parcels.within(area.iloc[0])]
    parcels = parcels[parcels["category"].isin(task["categories"])].copy()
    # Crop names carry trailing blanks in the register.
    parcels["gewas"] = parcels["gewas"].str.strip()
    parcels["label"] = parcels["gewascode"].isin(task["positive_crop_codes"]).astype(int)

    parcels["geometry"] = parcels.buffer(-float(task["interior_buffer_m"])).simplify(1.0)
    parcels = parcels[~parcels.is_empty]
    parcels["area_ha"] = (parcels.area / 1e4).round(2)
    parcels = parcels[parcels["area_ha"] >= float(task["min_area_ha"])]

    # Stable ids: ordered north to south, then west to east.
    points = parcels.representative_point()
    parcels = parcels.assign(_y=-points.y.round(), _x=points.x.round())
    parcels = parcels.sort_values(["_y", "_x"]).reset_index(drop=True)
    parcels["parcel_id"] = [f"p{index:04d}" for index in range(len(parcels))]

    labels = parcels[
        ["parcel_id", "label", "gewascode", "gewas", "category", "area_ha", "geometry"]
    ].to_crs(4326)
    output = TASK_DIR / task["labels"]
    output.unlink(missing_ok=True)
    pyogrio.write_dataframe(
        labels,
        output,
        driver="GeoJSON",
        layer_options={"COORDINATE_PRECISION": 6, "RFC7946": "YES"},
    )

    positives = int(labels["label"].sum())
    print(
        f"wrote {output}: {len(labels)} parcels, {positives} "
        f"{task['positive_class']}, {len(labels) - positives} other"
    )
    print(labels.groupby("gewas")["label"].size().sort_values(ascending=False).head(10))


if __name__ == "__main__":
    main()
