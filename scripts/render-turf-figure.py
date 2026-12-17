#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "cmcrameri",
#     "geopandas",
#     "matplotlib",
#     "numpy",
#     "pystac-client",
#     "rasterio",
#     "requests",
#     "shapely",
# ]
# ///
"""Render the artificial turf vs natural grass figure of the Background guide.

The sports fields in Jena-Oberaue (2024) are classified pixel by pixel as
artificial turf or natural grass from Sentinel-2 grayscale, from Sentinel-2
RGB and from AlphaEarth embeddings. Pitch outlines and their surface come from
OpenStreetMap (Overpass API), the Sentinel-2 L2A true-color scene with the
least cloud cover from Earth Search, the AlphaEarth 2024 annual embedding from
source.coop. All sources are public: no credentials and no openEO credits.

Each source's features are z-scored over the area, and a pixel's score is
``d_grass / (d_turf + d_grass)``, the Euclidean distances to the mean pixel of
each surface (pitches shrunk by 10 m to avoid mixed pixels). The balanced
nearest-mean accuracy of every source is printed.

Downloads are cached in ``--cache-dir``; the figure is written to ``--output``,
by default the site asset (``docs/assets/``) that ``scripts/prepare-docs.mjs`` copies to the site.

Usage:
    uv run scripts/render-turf-figure.py
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import rasterio
import requests
from affine import Affine
from cmcrameri import cm as cmc
from matplotlib.colors import ListedColormap
from matplotlib.lines import Line2D
from pystac_client import Client
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds
from shapely.geometry import Polygon

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "docs/assets/jena-artificial-turf.png"

WEST, SOUTH, EAST, NORTH = 11.574, 50.906, 11.592, 50.922
CRS = "EPSG:32632"
RES = 10.0
YEAR = 2024
AEF_URL = (
    "https://data.source.coop/tge-labs/aef/v1/annual/2024/32N/"
    "xpstv4xd0ag0u3g99-0000000000-0000000000.tiff"
)
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
EARTH_SEARCH_URL = "https://earth-search.aws.element84.com/v1"

TURF, GRASS = "#ff8c00", "#7fd17f"
# Site palette: acton without its darkest 30 %, low values bright.
CMAP = ListedColormap(cmc.acton(np.linspace(1.0, 0.3, 256)))


def target_grid() -> tuple[Affine, int, int]:
    x0, y0, x1, y1 = transform_bounds("EPSG:4326", CRS, WEST, SOUTH, EAST, NORTH)
    x0, y1 = np.floor(x0 / RES) * RES, np.ceil(y1 / RES) * RES
    width, height = int(np.ceil((x1 - x0) / RES)), int(np.ceil((y1 - y0) / RES))
    return from_origin(x0, y1, RES, RES), width, height


def warp(url: str, bands: list[int], transform: Affine, width: int, height: int) -> np.ndarray:
    dst = np.full((len(bands), height, width), np.nan, "float32")
    with rasterio.open(url) as src:
        for i, band in enumerate(bands):
            reproject(
                rasterio.band(src, band),
                dst[i],
                dst_transform=transform,
                dst_crs=CRS,
                resampling=Resampling.nearest,
                dst_nodata=np.nan,
            )
    return dst


def fetch_pitches(path: Path) -> None:
    query = (
        '[out:json][timeout:80];way["leisure"="pitch"]'
        '["surface"~"^(artificial_turf|grass)$"]'
        f"({SOUTH},{WEST},{NORTH},{EAST});out geom tags;"
    )
    for wait in [5, 10, 20, 40, 80, None]:
        response = requests.post(
            OVERPASS_URL,
            data={"data": query},
            headers={"User-Agent": "fair-geo-fm-docs"},
            timeout=120,
        )
        if response.ok and response.text.startswith("{"):
            path.write_text(response.text)
            return
        if wait is None:
            response.raise_for_status()
            raise RuntimeError("Overpass API returned no JSON")
        time.sleep(wait)


def fetch_rgb(path: Path, transform: Affine, width: int, height: int) -> str:
    items = (
        Client.open(EARTH_SEARCH_URL)
        .search(
            collections=["sentinel-2-l2a"],
            bbox=[WEST, SOUTH, EAST, NORTH],
            datetime=f"{YEAR}-05-01/{YEAR}-09-30",
            query={"eo:cloud_cover": {"lt": 5}},
        )
        .item_collection()
    )
    for item in sorted(items, key=lambda i: i.properties["eo:cloud_cover"]):
        rgb = warp(item.assets["visual"].href, [1, 2, 3], transform, width, height)
        if not np.isnan(rgb).any() and not (rgb == 0).all(axis=0).any():
            np.save(path, rgb)
            return item.id
    raise RuntimeError("no cloud-free Sentinel-2 scene covers the area")


def load_pitches(path: Path) -> gpd.GeoDataFrame:
    rows = [
        (e["tags"]["surface"], Polygon([(p["lon"], p["lat"]) for p in e["geometry"]]))
        for e in json.loads(path.read_text())["elements"]
        if len(e.get("geometry", [])) > 3
    ]
    pitches = gpd.GeoDataFrame(
        {"surface": [r[0] for r in rows]}, geometry=[r[1] for r in rows], crs="EPSG:4326"
    ).to_crs(CRS)
    return pitches[pitches.area > 1500]  # drop pitches of < ~15 pixels


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "turf-figure-output")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.cache_dir.mkdir(parents=True, exist_ok=True)

    transform, width, height = target_grid()
    pitches_path = args.cache_dir / "pitches.json"
    rgb_path = args.cache_dir / "rgb.npy"
    aef_path = args.cache_dir / "aef.npy"
    if not pitches_path.exists():
        fetch_pitches(pitches_path)
    if not rgb_path.exists():
        print("Sentinel-2 scene:", fetch_rgb(rgb_path, transform, width, height))
    if not aef_path.exists():
        with rasterio.open(AEF_URL) as src:
            count = src.count
        np.save(aef_path, warp(AEF_URL, list(range(1, count + 1)), transform, width, height))

    pitches = load_pitches(pitches_path)
    rgb = np.load(rgb_path)
    quantized = np.load(aef_path)
    # AlphaEarth stores sign(x) * sqrt(|x|) * 127.5 as int8.
    embedding = np.sign(quantized) * (quantized / 127.5) ** 2
    gray = rgb.mean(0, keepdims=True)

    shape = (height, width)
    labels = np.zeros(shape, np.uint8)
    for code, surface in [(1, "grass"), (2, "artificial_turf")]:
        inner = pitches[pitches.surface == surface].buffer(-RES)
        inner = inner[~inner.is_empty]
        if len(inner):
            burned = rasterize([(g, code) for g in inner], shape, transform=transform, dtype=np.uint8)
            labels = np.maximum(labels, burned)
    inside = rasterize([(g, 1) for g in pitches.geometry], shape, transform=transform, dtype=np.uint8) == 1

    def turf_score(features: np.ndarray, name: str) -> np.ma.MaskedArray:
        x = features.reshape(features.shape[0], -1).astype(float)
        x = (x - np.nanmean(x, 1, keepdims=True)) / np.nanstd(x, 1, keepdims=True)
        turf = x[:, labels.ravel() == 2].mean(1, keepdims=True)
        grass = x[:, labels.ravel() == 1].mean(1, keepdims=True)
        d_turf, d_grass = np.linalg.norm(x - turf, axis=0), np.linalg.norm(x - grass, axis=0)
        score = (d_grass / (d_turf + d_grass)).reshape(shape)
        accuracy = ((score[labels == 2] > 0.5).mean() + (score[labels == 1] < 0.5).mean()) / 2
        print(f"{name}: balanced accuracy {accuracy:.2f}")
        return np.ma.masked_where(~inside, np.clip((score - 0.3) / 0.4, 0, 1))

    image = np.clip(rgb.transpose(1, 2, 0) / np.nanpercentile(rgb, 99), 0, 1) ** 0.8
    extent = (transform.c, transform.c + width * transform.a, transform.f + height * transform.e, transform.f)
    west, south, east, north = pitches.total_bounds
    pad = 120

    panels = [
        (None, "Sentinel-2 RGB"),
        (turf_score(gray, "grayscale"), "Classified from\ngrayscale"),
        (turf_score(rgb, "RGB"), "Classified from\nRGB"),
        (turf_score(embedding, "embedding"), "Classified from\nembedding"),
    ]
    fig, axs = plt.subplots(1, 4, figsize=(9.2, 4.9), dpi=130, sharex=True, sharey=True)
    for ax, (score, title) in zip(axs, panels):
        if score is None:
            ax.imshow(image, extent=extent, interpolation="nearest")
            pitches[pitches.surface == "grass"].boundary.plot(ax=ax, color=GRASS, linewidth=1.3)
        else:
            ax.imshow(image.mean(2), extent=extent, interpolation="nearest", cmap="gray", vmin=-0.3, vmax=1.6)
            ax.imshow(score, extent=extent, interpolation="nearest", cmap=CMAP, vmin=0, vmax=1)
        pitches[pitches.surface == "artificial_turf"].boundary.plot(ax=ax, color=TURF, linewidth=1.6)
        ax.set_xlim(west - pad, east + pad)
        ax.set_ylim(south - pad, north + pad)
        ax.set_title(title, fontsize=10)
        ax.set_axis_off()
    fig.legend(
        [Line2D([], [], color=TURF, lw=2), Line2D([], [], color=GRASS, lw=2)],
        ["Artificial turf", "Natural grass"],
        loc="lower left",
        bbox_to_anchor=(0.0, 0.0),
        frameon=False,
    )
    fig.tight_layout(rect=(0, 0.11, 1, 1))
    fig.subplots_adjust(wspace=0.04)
    colorbar_ax = fig.add_axes([0.5, 0.055, 0.42, 0.018])
    colorbar = fig.colorbar(
        plt.cm.ScalarMappable(cmap=CMAP), cax=colorbar_ax, orientation="horizontal", ticks=[0, 1]
    )
    colorbar.ax.set_xticklabels(["like natural grass", "like artificial turf"])
    colorbar.outline.set_visible(False)
    fig.savefig(args.output, bbox_inches="tight")
    print("wrote", args.output)


if __name__ == "__main__":
    main()
