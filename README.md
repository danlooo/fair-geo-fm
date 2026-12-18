# <img style="height:14rem" align="right" src="docs/assets/logo.svg"/> fair-geo-fm

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24275707.svg)](https://doi.org/10.5281/zenodo.24275707)
[![docs stable](https://img.shields.io/badge/docs-stable-brightgreen)](https://danlooo.github.io/fair-geo-fm/)
[![docs dev](https://img.shields.io/badge/docs-dev-blue)](https://danlooo.github.io/fair-geo-fm/main/)

[![fast](https://github.com/danlooo/fair-geo-fm/actions/workflows/fast.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/fast.yml)
[![full](https://github.com/danlooo/fair-geo-fm/actions/workflows/full.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/full.yml)

FAIR geospatial foundation models, ready to use in openEO.

> [!NOTE]
> Access the website at https://danlooo.github.io/fair-geo-fm

## Overview

Geospatial foundation-model embeddings as openEO processes, versioned on
Zenodo with a DOI, described in STAC and benchmarked on real mapping tasks.

## Quick start

Every model is an openEO process. You can run it on any openEO back end that
supports UDFs, for example the Copernicus Data Space Ecosystem (CDSE):

```python
import openeo

connection = openeo.connect("https://openeo.dataspace.copernicus.eu")
connection.authenticate_oidc()

embeddings = connection.datacube_from_process(
    "tessera_v1_embeddings",
    namespace="https://danlooo.github.io/fair-geo-fm/main/models/tessera_v1/process_graph.json",
    spatial_extent={"west": 11.55, "south": 50.88, "east": 11.65, "north": 50.96},
    temporal_extent=["2024-01-01", "2025-01-01"],
    projection=32632,
)
job = embeddings.create_job(out_format="NETCDF")
job.start_and_wait()
job.download_result("tessera_v1_embeddings.nc")
```

This URL points to the development version (`main`). For reproducible work,
use the URL from a release: it is a Zenodo record and never changes. Each
model page also has examples for the openEO Web Editor and for R.

## Models

| Model | Kind | Resolution | Time step | Dimensions | Inputs |
| --- | --- | --- | --- | --- | --- |
| AlphaEarth | frozen | 10 m | annual | 64 | Sentinel-1/2, Landsat, PALSAR-2, GEDI, … |
| OlmoEarth v1.3 | frozen | 10 m | annual | 64, 128 | Sentinel-1/2, Landsat |
| Prithvi-EO-2.0 | weights | 30 m | irregular | 768 | Sentinel-2 |
| TerraMind 1.0 Tiny | weights | 10 m | single composite | 192 | Sentinel-2 L1C, Sentinel-1, DEM |
| TESSERA v1 | frozen | 10 m | annual | 128 | Sentinel-1/2 |
| TESSERA v2 | weights | 10 m | annual | 16–128 | Sentinel-1/2 |

*Frozen* models read embeddings that the model's authors already computed.
*Weights* models run the encoder inside the openEO job, on the satellite data
you select.

## Benchmarks

Ten benchmarks, such as crop types, burn scars, buildings and forest volume,
compare the models on real mapping tasks:

- every embedding goes through the same linear model, trained on few labels;
- the evaluation holds out whole spatial blocks;
- a Sentinel-2 baseline shows what the raw data achieve.

The [Benchmarks page](https://danlooo.github.io/fair-geo-fm/benchmarks/) lists
each model's scores and openEO credits, and shows how to rerun a benchmark
yourself.

## What a release contains

Each release is a new version of one Zenodo record. For every model, it
contains:

- the process graph;
- the UDF runtime;
- the exported weights (if the model has weights);
- a README;
- a `CITATION.cff`;
- an entry in a STAC catalog, described with the MLM extension.

The development version of `main` is published on GitHub Pages.

## Repository layout

| Path | Contents |
| --- | --- |
| `models/<id>/` | `config.json`, the process graph template and the UDF |
| `benchmarks/<id>/` | area, tasks and labels of a benchmark |
| `runtimes/` | Python dependency archives for the UDFs |
| `guide/` | guide pages and tutorials |
| `scripts/` | build, validation and publishing tools (`uv run`) |
| `docs/` | the documentation site (VitePress) |
| `tests/` | unit tests |

## Citation and license

Cite the release you used: each release has its own DOI. The concept DOI
[10.5281/zenodo.24275707](https://doi.org/10.5281/zenodo.24275707) always
resolves to the latest release. GitHub's "Cite this repository" button reads
`CITATION.cff`. Please also cite the original model, which is listed on each
model page.

Licensed under CC0-1.0.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for model, file naming, versioning,
and runtime conventions.

## Funding

This work is part of [NFDI4Earth](https://nfdi4earth.de), developed in M3.4
Action 3 (AI Pilot – paving the way for integrating geospatial foundation
models). NFDI4Earth is funded by the German Research Foundation (DFG), project
number 460036893.
