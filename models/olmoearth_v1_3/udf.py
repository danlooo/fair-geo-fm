"""openEO UDF: OlmoEarth v1.3 frozen annual pixel embeddings.

Ai2 publishes OlmoEarth v1.3 as a frozen product: global, annual, 10 m,
128-dimensional int8 embeddings computed by OlmoEarth-v1_3-Base from
Sentinel-1, Sentinel-2 and Landsat 8/9, in one Zarr v3 store on Source
Cooperative. There is no STAC collection for it and the CDSE back-end cannot
read Zarr, so this UDF reads the store itself over HTTPS and samples it onto
the UTM grid of the input cube.

Store layout (read-only, anonymous):

    <store>/zarr.json                          consolidated metadata
    <store>/utmNN/time/c/0                     int32 years (2017, 2018, ...)
    <store>/utmNN/embeddings/c/<t>/0/<sy>/<sx> one shard per year and 2048x2048 px

There is one group per UTM zone (``utm01`` ... ``utm60``), always in the
northern CRS ``EPSG:326NN``, so southern ``y`` values are negative. The
``embeddings`` array is ``(time, band, y, x)`` int8 with ``-128`` as nodata,
sharded with ``sharding_indexed``: each 2048x2048x128 shard holds 256x256x64
inner chunks compressed with zstd, and ends with an index of little-endian
``(offset, nbytes)`` uint64 pairs followed by a CRC32C. A group only holds
the windows of its zone plus a narrow overlap with its neighbors, so every
output pixel is read from the group of the zone its longitude falls in.

The reader below implements exactly that layout with HTTP range requests:
one request per shard index and one per inner chunk, so a request reads only
the 256x256 blocks it needs, and only the first band chunk when
``embedding_length`` is 64. The ``zarr`` package is deliberately not used: it
needs Python packages that clash with the UDF sandbox (``fsspec``,
``aiohttp``, ``packaging``). zstd decompression comes from ``zstandard`` in
the ``py311-zstd`` runtime archive; everything else (numpy, xarray, pyproj)
is provided by the sandbox.

Values are dequantized with the store's ``signed_power`` formula
``(|q| / 127.5) ** 2 * sign(q)``. The first 64 bands form a standalone
Matryoshka embedding.

The input cube is only a grid/trigger: the graph loads a static DEM and
resamples it to the requested UTM grid; its values are ignored.

Keep the openEO annotations as runtime objects: do not add
``from __future__ import annotations`` (see CONTRIBUTING.md).
"""
import functools
import json
import logging
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# zstandard comes from the model's runtime archive, extracted to feature_deps.
if Path("feature_deps").is_dir():
    sys.path.insert(0, "feature_deps")

import numpy as np
import xarray as xr
import zstandard
from openeo.metadata import CubeMetadata
from openeo.udf import XarrayDataCube
from pyproj import Transformer

_log = logging.getLogger(__name__)

DEFAULT_STORE_URL = (
    "https://data.source.coop/olmoearth/olmoearth-v1-3-embeddings/embeddings.zarr"
)
ARRAY = "embeddings"
DIMS = 128
EMBEDDING_LENGTHS = (64, 128)
NODATA = -128
QUANTIZATION_SCALE = 127.5
QUANTIZATION_POWER = 2.0
# Missing inner chunks are marked by an all-ones offset and size.
EMPTY_CHUNK = np.iinfo(np.uint64).max
CRC32C_BYTES = 4
FETCH_THREADS = 8
_UA = "fair-geo-fm-olmoearth-v1-3/1"


# =============================================================================
# HTTP
# =============================================================================
def _get(url: str, byte_range: str | None = None) -> bytes | None:
    """GET *url* (optionally a byte range), returning None for a 404."""
    headers = {"User-Agent": _UA}
    if byte_range:
        headers["Range"] = f"bytes={byte_range}"
    request = urllib.request.Request(url, headers=headers)
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            last_error = error
        except Exception as error:  # noqa: BLE001 - retry on any network error
            last_error = error
        time.sleep(2**attempt)
    raise RuntimeError(f"Failed to read {url}: {last_error}")


def _decompress(data: bytes, size: int) -> bytes:
    return zstandard.ZstdDecompressor().decompress(data, max_output_size=size)


# =============================================================================
# Store metadata
# =============================================================================
class _Zone:
    """Geometry and sharding of one UTM zone group."""

    def __init__(self, store_url: str, zone: int, group: dict, array: dict):
        self.url = f"{store_url}/utm{zone:02d}/{ARRAY}"
        self.zone = zone
        attributes = group["attributes"]
        # Affine (a, b, c, d, e, f): x = a * col + c, y = e * row + f.
        a, b, c, d, e, f = attributes["spatial:transform"]
        if b != 0 or d != 0:
            raise ValueError(f"utm{zone:02d}: rotated transforms are not supported")
        self.a, self.c, self.e, self.f = float(a), float(c), float(e), float(f)
        self.crs = attributes["proj:code"]
        self.shape = tuple(array["shape"])
        if array["data_type"] != "int8" or array["dimension_names"] != [
            "time", "band", "y", "x"
        ]:
            raise ValueError(f"utm{zone:02d}: unexpected array layout")
        self.shard = tuple(array["chunk_grid"]["configuration"]["chunk_shape"])
        (codec,) = array["codecs"]
        if codec["name"] != "sharding_indexed":
            raise ValueError(f"utm{zone:02d}: expected a sharded array")
        configuration = codec["configuration"]
        if configuration.get("index_location", "end") != "end":
            raise ValueError(f"utm{zone:02d}: expected the shard index at the end")
        names = [inner["name"] for inner in configuration["codecs"]]
        if names != ["bytes", "zstd"]:
            raise ValueError(f"utm{zone:02d}: unsupported chunk codecs {names}")
        self.chunk = tuple(configuration["chunk_shape"])
        if self.chunk[0] != 1 or any(
            s % c for s, c in zip(self.shard, self.chunk)
        ):
            raise ValueError(f"utm{zone:02d}: inner chunks must tile the shard")
        self.chunks_per_shard = tuple(
            s // c for s, c in zip(self.shard, self.chunk)
        )
        self.index_bytes = (
            int(np.prod(self.chunks_per_shard)) * 16 + CRC32C_BYTES
        )
        self.chunk_bytes = int(np.prod(self.chunk))


@functools.lru_cache(maxsize=4)
def _root(store_url: str) -> dict:
    data = _get(f"{store_url}/zarr.json")
    if data is None:
        raise FileNotFoundError(f"No Zarr store at {store_url}")
    root = json.loads(data)
    quantization = root["attributes"].get("geoemb:quantization", {})
    if (
        quantization.get("method") != "signed_power"
        or float(quantization.get("power", 0)) != QUANTIZATION_POWER
        or quantization.get("nodata") != NODATA
    ):
        raise ValueError(f"Unexpected quantization in {store_url}: {quantization}")
    return root["consolidated_metadata"]["metadata"]


@functools.lru_cache(maxsize=64)
def _zone(store_url: str, zone: int) -> _Zone | None:
    metadata = _root(store_url)
    group = metadata.get(f"utm{zone:02d}")
    array = metadata.get(f"utm{zone:02d}/{ARRAY}")
    if group is None or array is None:
        return None
    return _Zone(store_url, zone, group, array)


@functools.lru_cache(maxsize=64)
def _years(store_url: str, zone: int) -> tuple[int, ...]:
    data = _get(f"{store_url}/utm{zone:02d}/time/c/0")
    if data is None:
        raise FileNotFoundError(f"utm{zone:02d} has no time coordinate")
    return tuple(int(year) for year in np.frombuffer(_decompress(data, 1 << 16), "<i4"))


@functools.lru_cache(maxsize=4)
def _transformer(source: str, destination: str) -> Transformer:
    return Transformer.from_crs(source, destination, always_xy=True)


# =============================================================================
# Shards and inner chunks
# =============================================================================
@functools.lru_cache(maxsize=512)
def _shard_index(zone: _Zone, key: tuple[int, int, int, int]) -> np.ndarray | None:
    """``(offset, nbytes)`` of every inner chunk of a shard, or None if absent."""
    url = f"{zone.url}/c/" + "/".join(map(str, key))
    data = _get(url, f"-{zone.index_bytes}")
    if data is None:
        return None
    if len(data) != zone.index_bytes:
        raise ValueError(f"{url}: short shard index ({len(data)} bytes)")
    return np.frombuffer(data[:-CRC32C_BYTES], "<u8").reshape(
        *zone.chunks_per_shard, 2
    )


def _read_chunk(
    zone: _Zone, time_index: int, band_chunk: int, chunk_row: int, chunk_col: int
) -> np.ndarray | None:
    """One ``(bands, 256, 256)`` int8 inner chunk, or None when it is empty."""
    position = (time_index, band_chunk, chunk_row, chunk_col)
    shard_key = tuple(p // n for p, n in zip(position, zone.chunks_per_shard))
    index = _shard_index(zone, shard_key)
    if index is None:
        return None
    offset, nbytes = index[
        tuple(p % n for p, n in zip(position, zone.chunks_per_shard))
    ]
    if offset == EMPTY_CHUNK and nbytes == EMPTY_CHUNK:
        return None
    url = f"{zone.url}/c/" + "/".join(map(str, shard_key))
    data = _get(url, f"{int(offset)}-{int(offset) + int(nbytes) - 1}")
    if data is None:
        return None
    raw = _decompress(data, zone.chunk_bytes)
    return np.frombuffer(raw, np.int8).reshape(zone.chunk[1:])


def _read_zone(
    canvas: np.ndarray,
    zone: _Zone,
    time_index: int,
    pixel_rows: np.ndarray,
    pixel_cols: np.ndarray,
    rows: np.ndarray,
    cols: np.ndarray,
) -> None:
    """Fill ``canvas[pixel_rows, pixel_cols, :]`` from store ``rows``/``cols``."""
    length = canvas.shape[-1]
    band_chunk_size = zone.chunk[1]
    band_chunks = range(-(-length // band_chunk_size))
    chunk_rows = rows // zone.chunk[2]
    chunk_cols = cols // zone.chunk[3]
    keys = np.unique(np.stack([chunk_rows, chunk_cols], axis=1), axis=0)
    tasks = [
        (int(row), int(col), band_chunk)
        for row, col in keys
        for band_chunk in band_chunks
    ]
    # Shard indexes are cached, so fetch each shard's index once before the
    # chunks; otherwise every chunk thread would request it concurrently.
    for row, col, band_chunk in tasks:
        _shard_index(
            zone,
            (
                time_index // zone.chunks_per_shard[0],
                band_chunk // zone.chunks_per_shard[1],
                row // zone.chunks_per_shard[2],
                col // zone.chunks_per_shard[3],
            ),
        )
    with ThreadPoolExecutor(max_workers=FETCH_THREADS) as pool:
        chunks = list(
            pool.map(
                lambda task: _read_chunk(zone, time_index, task[2], task[0], task[1]),
                tasks,
            )
        )
    for (row, col, band_chunk), chunk in zip(tasks, chunks):
        if chunk is None:
            continue
        selected = (chunk_rows == row) & (chunk_cols == col)
        band_start = band_chunk * band_chunk_size
        band_stop = min(band_start + band_chunk_size, length)
        values = chunk[
            : band_stop - band_start,
            rows[selected] % zone.chunk[2],
            cols[selected] % zone.chunk[3],
        ]
        canvas[pixel_rows[selected], pixel_cols[selected], band_start:band_stop] = (
            values.T
        )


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


def _embedding_length(context: dict) -> int:
    length = int((context or {}).get("embedding_length") or DIMS)
    if length not in EMBEDDING_LENGTHS:
        raise ValueError(
            f"embedding_length must be one of {EMBEDDING_LENGTHS}, got {length}"
        )
    return length


def _store_url(context: dict) -> str:
    return str((context or {}).get("store_url") or DEFAULT_STORE_URL).rstrip("/")


def _band_names(length: int) -> list[str]:
    return [f"olmoearth_v1_3_{index}" for index in range(length)]


# =============================================================================
# openEO entry points
# =============================================================================
# These annotations must stay evaluated types; see the module docstring for why
# `from __future__ import annotations` would break `run_udf` with "No UDF found".
def apply_metadata(metadata: CubeMetadata, context: dict) -> CubeMetadata:
    """Replace the trigger band with the embedding bands and set the year."""
    year = _year(context)
    updated = metadata.rename_labels(
        dimension="bands", target=_band_names(_embedding_length(context))
    )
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
    """Sample the OlmoEarth v1.3 store onto the input cube's UTM grid."""
    year = _year(context)
    target_epsg = _target_crs(context)
    length = _embedding_length(context)
    store_url = _store_url(context)

    array = cube.get_array()
    xs = np.asarray(array.coords["x"].values, dtype=np.float64)
    ys = np.asarray(array.coords["y"].values, dtype=np.float64)
    if xs.size == 0 or ys.size == 0:
        raise ValueError("Input cube has no spatial extent")

    grid_x, grid_y = np.meshgrid(xs, ys)
    lon, _ = _transformer(f"EPSG:{target_epsg}", "EPSG:4326").transform(
        grid_x, grid_y
    )
    # Each group holds its own zone (plus a narrow overlap), so read every
    # pixel from the zone its longitude falls in.
    zones = np.clip(np.floor((np.asarray(lon) + 180.0) / 6.0).astype(int) + 1, 1, 60)

    canvas = np.full((ys.size, xs.size, length), NODATA, dtype=np.int8)
    for zone_number in np.unique(zones):
        zone = _zone(store_url, int(zone_number))
        if zone is None:
            continue
        years = _years(store_url, zone.zone)
        if year not in years:
            raise ValueError(
                f"OlmoEarth v1.3 has no embeddings for {year}; "
                f"available years: {years[0]}-{years[-1]}"
            )
        pixel_rows, pixel_cols = np.nonzero(zones == zone_number)
        x, y = _transformer(f"EPSG:{target_epsg}", zone.crs).transform(
            grid_x[pixel_rows, pixel_cols], grid_y[pixel_rows, pixel_cols]
        )
        cols = np.floor((np.asarray(x) - zone.c) / zone.a).astype(np.int64)
        rows = np.floor((np.asarray(y) - zone.f) / zone.e).astype(np.int64)
        inside = (rows >= 0) & (rows < zone.shape[2]) & (cols >= 0) & (cols < zone.shape[3])
        _read_zone(
            canvas,
            zone,
            years.index(year),
            pixel_rows[inside],
            pixel_cols[inside],
            rows[inside],
            cols[inside],
        )

    nodata = canvas == NODATA
    quantized = canvas.astype(np.float32)
    embedding = np.sign(quantized) * (
        np.abs(quantized) / QUANTIZATION_SCALE
    ) ** QUANTIZATION_POWER
    embedding[nodata] = np.nan
    if nodata.all():
        _log.warning(
            "No OlmoEarth v1.3 embeddings for %s on the EPSG:%s grid; "
            "returning no-data",
            year,
            target_epsg,
        )

    result = xr.DataArray(
        np.moveaxis(embedding, -1, 0)[None, ...],
        dims=("t", "bands", "y", "x"),
        coords={
            "t": np.array([np.datetime64(f"{year:04d}-01-01")], dtype="datetime64[ns]"),
            "bands": _band_names(length),
            "y": ys,
            "x": xs,
        },
    )
    return XarrayDataCube(result)
