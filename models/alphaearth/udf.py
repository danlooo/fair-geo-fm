"""openEO UDF: AlphaEarth frozen annual pixel embeddings from Source Cooperative.

Google and Google DeepMind publish AlphaEarth Foundations as a frozen product:
global, annual, 10 m, 64-dimensional int8 embeddings. Source Cooperative
mirrors all of it (2017 to 2025) as Cloud-Optimized GeoTIFFs, one directory per
year and UTM zone, plus an index of every file. There is no STAC collection for
the mirror, so this UDF looks the tiles up in the index and reads them over
HTTPS, sampling them onto the UTM grid of the input cube.

Layout (read-only, anonymous):

    <index>                                   GeoPackage, one feature per file
    .../v1/annual/<year>/<zone><N|S>/<name>.tiff  8192 x 8192 px, 64 bands

Each index feature carries the file's ``path`` (``s3://`` URL), ``year``,
``utm_zone`` (e.g. ``32N``), ``crs`` (``EPSG:326NN`` or ``EPSG:327NN``) and the
UTM bounds of its pixel array (``utm_west`` ... ``utm_north``); its geometry is
that rectangle in WGS 84, clipped to the zone's longitudes. The GeoPackage has
an R-tree, so a bounding-box query reads only a few pages of it over HTTP.

The files are "bottom-up": the origin is the south-west corner and the
y resolution is positive, so row 0 is the southernmost row. The mirror's
``.vrt`` files flip them on the fly, but they reference the files as
``/vsis3/`` paths, which fail where ``AWS_S3_ENDPOINT`` points elsewhere (as on
CDSE). The UDF therefore reads the ``.tiff`` files directly and computes the
row from the south: ``row = floor((y - utm_south) / 10)``.

Values are dequantized with ``(q / 127.5) ** 2 * sign(q)``; ``-128`` is
no-data. Every output pixel is read from the tiles of the UTM zone its
longitude falls in, in the hemisphere of its latitude.

The UDF uses only packages of the CDSE UDF sandbox: numpy, xarray, pyproj,
rasterio and geopandas (with its GDAL-based reader for the index).

The input cube is only a grid/trigger: the graph loads a static DEM and
resamples it to the requested UTM grid; its values are ignored.

Keep the openEO annotations as runtime objects: do not add
``from __future__ import annotations`` (see CONTRIBUTING.md).
"""
import functools
import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import xarray as xr
from openeo.metadata import CubeMetadata
from openeo.udf import XarrayDataCube
from pyproj import Transformer
from rasterio.windows import Window

_log = logging.getLogger(__name__)

DEFAULT_INDEX_URL = "https://data.source.coop/tge-labs/aef/v1/annual/aef_index.gpkg"
# The index lists files as s3:// URLs; read them over anonymous HTTPS instead.
S3_PREFIX = "s3://us-west-2.opendata.source.coop/"
HTTPS_PREFIX = "https://data.source.coop/"
DIMS = 64
NODATA = -128
QUANTIZATION_SCALE = 127.5
PIXEL = 10.0
# Internal blocks kept per executor process (about 64 MB each).
BLOCK_CACHE = 6
# Margin around the requested extent when querying the index, in degrees.
INDEX_MARGIN = 0.05
INDEX_COLUMNS = ["path", "year", "utm_zone", "crs", "utm_west", "utm_south", "utm_east", "utm_north"]
GDAL_OPTIONS = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tiff,.gpkg",
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "2",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "GDAL_HTTP_USERAGENT": "fair-geo-fm-alphaearth/1",
}


# =============================================================================
# Index
# =============================================================================
@functools.lru_cache(maxsize=16)
def _tiles(index_url: str, bbox: tuple[float, float, float, float]) -> pd.DataFrame:
    """Index entries whose WGS 84 footprint intersects ``bbox``."""
    with rasterio.Env(**GDAL_OPTIONS):
        frame = gpd.read_file(f"/vsicurl/{index_url}", bbox=bbox)
    missing = set(INDEX_COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"{index_url} lacks the columns {sorted(missing)}")
    return pd.DataFrame(frame[INDEX_COLUMNS])


def _query_bbox(context: dict, lon: np.ndarray, lat: np.ndarray) -> tuple[float, ...]:
    """Index query box: the job's extent if it covers this chunk, else the chunk.

    Querying the job's extent lets every chunk of the job reuse one cached
    query; the index lookup costs a few seconds.
    """
    chunk = (
        float(np.nanmin(lon)), float(np.nanmin(lat)),
        float(np.nanmax(lon)), float(np.nanmax(lat)),
    )
    extent = (context or {}).get("spatial_extent")
    try:
        west, south, east, north = (
            float(extent[key]) for key in ("west", "south", "east", "north")
        )
        crs = extent.get("crs") or 4326
        if str(crs).upper() not in ("4326", "EPSG:4326", "OGC:CRS84"):
            xs, ys = _transformer(str(crs), "EPSG:4326").transform(
                [west, east, west, east], [south, south, north, north]
            )
            west, east, south, north = min(xs), max(xs), min(ys), max(ys)
        job = (west - INDEX_MARGIN, south - INDEX_MARGIN, east + INDEX_MARGIN, north + INDEX_MARGIN)
        if job[0] <= chunk[0] and job[1] <= chunk[1] and job[2] >= chunk[2] and job[3] >= chunk[3]:
            return tuple(round(value, 6) for value in job)
    except (TypeError, KeyError, ValueError, AttributeError):
        pass
    return tuple(
        round(value, 6)
        for value in (
            chunk[0] - INDEX_MARGIN, chunk[1] - INDEX_MARGIN,
            chunk[2] + INDEX_MARGIN, chunk[3] + INDEX_MARGIN,
        )
    )


@functools.lru_cache(maxsize=16)
def _transformer(source: str, destination: str) -> Transformer:
    return Transformer.from_crs(source, destination, always_xy=True)


# =============================================================================
# Tiles
# =============================================================================
def _https(path: str) -> str:
    if path.startswith(S3_PREFIX):
        return HTTPS_PREFIX + path[len(S3_PREFIX):]
    return path


@functools.lru_cache(maxsize=64)
def _layout(url: str) -> tuple[int, int, int, int]:
    """``(height, width, block_height, block_width)`` of a bottom-up tile."""
    with rasterio.Env(**GDAL_OPTIONS), rasterio.open(f"/vsicurl/{url}") as dataset:
        if dataset.count != DIMS:
            raise ValueError(f"{url} has {dataset.count} bands, expected {DIMS}")
        if dataset.transform.e <= 0:
            raise ValueError(f"{url} is not bottom-up; its row math would be wrong")
        block_height, block_width = dataset.block_shapes[0]
        return dataset.height, dataset.width, block_height, block_width


@functools.lru_cache(maxsize=BLOCK_CACHE)
def _block(url: str, block_row: int, block_col: int) -> np.ndarray:
    """One internal block, ``(bands, rows, cols)`` int8.

    A block holds all 64 bands of 1024 x 1024 pixels, so any read fetches it
    whole (about 55 MB). Neighboring chunks of a job mostly fall in the same
    block; caching it saves downloading it again for each of them.
    """
    height, width, block_height, block_width = _layout(url)
    row0, col0 = block_row * block_height, block_col * block_width
    window = Window(col0, row0, min(block_width, width - col0), min(block_height, height - row0))
    with rasterio.Env(**GDAL_OPTIONS), rasterio.open(f"/vsicurl/{url}") as dataset:
        return dataset.read(window=window)


def _read_tile(
    canvas: np.ndarray, tile, pixel_rows: np.ndarray, pixel_cols: np.ndarray,
    x: np.ndarray, y: np.ndarray,
) -> None:
    """Fill ``canvas[pixel_rows, pixel_cols, :]`` from one bottom-up tile."""
    url = _https(tile.path)
    height, width, block_height, block_width = _layout(url)
    cols = np.floor((x - tile.utm_west) / PIXEL).astype(np.int64)
    # Row 0 is the southernmost row of a bottom-up file.
    rows = np.floor((y - tile.utm_south) / PIXEL).astype(np.int64)
    inside = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
    rows, cols = rows[inside], cols[inside]
    pixel_rows, pixel_cols = pixel_rows[inside], pixel_cols[inside]
    block_rows, block_cols = rows // block_height, cols // block_width
    for block_row, block_col in {(int(r), int(c)) for r, c in zip(block_rows, block_cols)}:
        selected = (block_rows == block_row) & (block_cols == block_col)
        block = _block(url, block_row, block_col)
        values = block[
            :,
            rows[selected] - block_row * block_height,
            cols[selected] - block_col * block_width,
        ].T  # (pixels, bands)
        target_rows, target_cols = pixel_rows[selected], pixel_cols[selected]
        # Tiles of a zone may overlap: keep pixels an earlier tile already filled.
        empty = canvas[target_rows, target_cols, 0] == NODATA
        canvas[target_rows[empty], target_cols[empty]] = values[empty]


# =============================================================================
# Context
# =============================================================================
def _year(context: dict) -> int:
    temporal_extent = (context or {}).get("temporal_extent")
    if not temporal_extent:
        raise ValueError("UDF context requires 'temporal_extent'")
    return int(str(temporal_extent[0])[:4])


def _target_crs(context: dict) -> int:
    projection = (context or {}).get("target_crs")
    if projection is None:
        raise ValueError("UDF context requires 'target_crs'")
    epsg = int(projection)
    # The product is stored in UTM zones; restrict the output to UTM as well.
    if not 32601 <= epsg <= 32760:
        raise ValueError(f"target_crs must be a UTM EPSG code, got {epsg}")
    return epsg


def _index_url(context: dict) -> str:
    return str((context or {}).get("index_url") or DEFAULT_INDEX_URL)


def _band_names() -> list[str]:
    return [f"A{index:02d}" for index in range(DIMS)]


# =============================================================================
# openEO entry points
# =============================================================================
# These annotations must stay evaluated types; see the module docstring for why
# `from __future__ import annotations` would break `run_udf` with "No UDF found".
def apply_metadata(metadata: CubeMetadata, context: dict) -> CubeMetadata:
    """Replace the trigger band with the embedding bands and set the year."""
    year = _year(context)
    updated = metadata.rename_labels(dimension="bands", target=_band_names())
    try:
        from openeo.metadata import TemporalDimension

        dimensions = []
        for dimension in updated._dimensions:
            if getattr(dimension, "type", None) == "temporal":
                dimensions.append(
                    TemporalDimension(
                        name=dimension.name,
                        extent=[
                            f"{year:04d}-01-01T00:00:00Z",
                            f"{year + 1:04d}-01-01T00:00:00Z",
                        ],
                    )
                )
            else:
                dimensions.append(dimension)
        updated = updated._clone_and_update(dimensions=dimensions)
    except Exception:  # noqa: BLE001 - metadata cosmetics must not fail the job
        _log.debug("Could not update the temporal metadata", exc_info=True)
    return updated


def apply_datacube(cube: XarrayDataCube, context: dict) -> XarrayDataCube:
    """Sample the AlphaEarth COGs onto the input cube's UTM grid."""
    year = _year(context)
    target_epsg = _target_crs(context)
    index_url = _index_url(context)

    array = cube.get_array()
    xs = np.asarray(array.coords["x"].values, dtype=np.float64)
    ys = np.asarray(array.coords["y"].values, dtype=np.float64)
    if xs.size == 0 or ys.size == 0:
        raise ValueError("Input cube has no spatial extent")

    grid_x, grid_y = np.meshgrid(xs, ys)
    lon, lat = _transformer(f"EPSG:{target_epsg}", "EPSG:4326").transform(grid_x, grid_y)
    lon, lat = np.asarray(lon), np.asarray(lat)
    zones = np.clip(np.floor((lon + 180.0) / 6.0).astype(int) + 1, 1, 60)
    labels = np.char.add(zones.astype(str), np.where(lat >= 0, "N", "S"))

    tiles = _tiles(index_url, _query_bbox(context, lon, lat))
    tiles = tiles[tiles.year == year]
    canvas = np.full((ys.size, xs.size, DIMS), NODATA, dtype=np.int8)
    for label in np.unique(labels):
        zone_tiles = tiles[tiles.utm_zone == label]
        if zone_tiles.empty:
            continue
        pixel_rows, pixel_cols = np.nonzero(labels == label)
        crs = zone_tiles.crs.iloc[0]
        x, y = _transformer(f"EPSG:{target_epsg}", crs).transform(
            grid_x[pixel_rows, pixel_cols], grid_y[pixel_rows, pixel_cols]
        )
        x, y = np.asarray(x), np.asarray(y)
        for tile in zone_tiles.itertuples():
            inside = (
                (x >= tile.utm_west) & (x < tile.utm_east)
                & (y >= tile.utm_south) & (y < tile.utm_north)
            )
            if inside.any():
                _read_tile(
                    canvas, tile, pixel_rows[inside], pixel_cols[inside], x[inside], y[inside]
                )

    nodata = canvas == NODATA
    quantized = canvas.astype(np.float32) / QUANTIZATION_SCALE
    embedding = quantized * np.abs(quantized)
    embedding[nodata] = np.nan
    if nodata.all():
        _log.warning(
            "No AlphaEarth embeddings for %s on the EPSG:%s grid; returning no-data",
            year,
            target_epsg,
        )

    result = xr.DataArray(
        np.moveaxis(embedding, -1, 0)[None, ...],
        dims=("t", "bands", "y", "x"),
        coords={
            "t": np.array([np.datetime64(f"{year:04d}-01-01")], dtype="datetime64[ns]"),
            "bands": _band_names(),
            "y": ys,
            "x": xs,
        },
    )
    return XarrayDataCube(result)
