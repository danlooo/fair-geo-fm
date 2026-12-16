# <img style="height:14rem" align="right" src="docs/.vitepress/theme/logo.svg"/> fair-geo-fm

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24275707.svg)](https://doi.org/10.5281/zenodo.24275707)
[![docs stable](https://img.shields.io/badge/docs-stable-brightgreen)](https://danlooo.github.io/fair-geo-fm/)
[![docs dev](https://img.shields.io/badge/docs-dev-blue)](https://danlooo.github.io/fair-geo-fm/main/)

[![build](https://github.com/danlooo/fair-geo-fm/actions/workflows/build.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/build.yml)
[![publish-staging](https://github.com/danlooo/fair-geo-fm/actions/workflows/publish-staging.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/publish-staging.yml)
[![publish-release](https://github.com/danlooo/fair-geo-fm/actions/workflows/publish-release.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/publish-release.yml)
[![previews](https://github.com/danlooo/fair-geo-fm/actions/workflows/previews.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/previews.yml)
[![coverage](https://github.com/danlooo/fair-geo-fm/actions/workflows/coverage.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/coverage.yml)
[![test](https://github.com/danlooo/fair-geo-fm/actions/workflows/test.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/test.yml)
[![benchmark](https://github.com/danlooo/fair-geo-fm/actions/workflows/benchmark.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/benchmark.yml)
[![tutorials](https://github.com/danlooo/fair-geo-fm/actions/workflows/tutorials.yml/badge.svg)](https://github.com/danlooo/fair-geo-fm/actions/workflows/tutorials.yml)

FAIR geospatial foundation models, ready to use in openEO.

> [!NOTE]
> Access the website at https://danlooo.github.io/fair-geo-fm

## Overview

This repository provides openEO process graphs and UDF runtimes to enable using embeddings of various geospatial foundation models.
Each model is versioned and uploaded to zenodo, providing consistent identifieres.
Staging models were provided by GitHub Pages before release.
Each model has a documentation website, an openEO JSON process graph and a STAC
Item (MLM extension) in the published catalog, plus a runtime and UDF when it
runs a user-defined function.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for model, file naming, versioning,
and runtime conventions.

## Funding

This work is part of [NFDI4Earth](https://nfdi4earth.de), developed in M3.4
Action 3 (AI Pilot – paving the way for integrating geospatial foundation
models). NFDI4Earth is funded by the German Research Foundation (DFG), project
number 460036893.
