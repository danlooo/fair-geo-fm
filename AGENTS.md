# AGENTS.md

Orientation for AI coding agents working in this repository. Read this first,
then [CONTRIBUTING.md](CONTRIBUTING.md) — that file is the source of truth for
model, naming, STAC, runtime and release conventions. This file only says what
lives where, which files are generated, and how to validate a change.

## What this repository is

openEO process graphs and UDF runtimes that expose geospatial foundation-model
embeddings (AlphaEarth, TESSERA, ...) as user-defined processes, so callers can
use them on an openEO back-end. Every model ships three things together: a
process graph, an optional UDF plus its dependency archive, and a STAC Item in
the published catalog. Publishes to two targets with the same layout:

| Target | Base URL |
| --- | --- |
| Staging (GitHub Pages) | `https://danlooo.github.io/fair-geo-fm/main` |
| Release (Zenodo) | `https://zenodo.org/records/<record-id>/files` |

## Layout

| Path | What it is |
| --- | --- |
| [models/](models/) | One directory per major model version (`tessera_v2/`, `alphaearth/`, ...). See below. |
| [runtimes/](runtimes/) | One directory per interpreter/stack (`py311-onnx/`, `py311-sklearn/`, `py311-zstd/`) containing `requirements.txt` plus optional `platform.txt` / `no-deps.txt` / `sandbox.txt` markers. |
| `weights/` | Exported model archives (e.g. the TerraMind ONNX encoder), built by CI and published with the release. Git-ignored. |
| [CITATION.cff](CITATION.cff) | Project citation and Zenodo metadata (title, abstract, authors, license, keywords, `doi` = Zenodo concept DOI); the single source for the Zenodo record, the per-model CITATION files and the site's Zenodo links. |
| [scripts/](scripts/) | Build, validate and publish tooling. PEP 723 inline dependencies; run with `uv run`. |
| [tests/](tests/) | pytest unit tests of the helpers in `scripts/` (Markdown whitespace rules, model READMEs, URLs, example literals); run by `_build`. |
| [docs/](docs/) | VitePress site, one build per version (`main` on every deployment, each release once, frozen as `site.tar.gz` on its GitHub release), combined by `scripts/assemble-site.mjs`. `docs/.vitepress/` (config, theme) and `docs/assets/` (images and icons, copied to the site) are hand-maintained; `docs/src/`, `docs/public/`, `docs/.vitepress/site-root/` are generated. |
| [guide/](guide/) | Guide pages (`.md`, or `.md.j2` rendered by `prepare-docs.mjs`). Example code in a template takes its URLs from `{{ files_url }}` (process graphs and runtimes: the release's Zenodo record, or staging on main) and `{{ site_url }}` (this version's site: pages, benchmark labels), never a hardcoded `main`. `guide/tutorials/` holds the Tutorials page (`index.md`, one card per tutorial) and one directory per tutorial, `guide/tutorials/<id>/`: the page (`index.md.j2`, h1 `<title>`; `PageKicker.vue` shows the page type, e.g. Tutorial, above every h1), the files it includes with `<<< ./<file>` (e.g. a `udf.py`) and the data it reads (e.g. `fluxtowers/towers.geojson`, ICOS flux towers with annual NEE, built by `scripts/build-fluxtowers.py`). Every non-Markdown file below `guide/` is copied next to its page and served there, so code can read it from `{{ site_url }}/guide/...`. A tutorial page may show a benchmark's labels map with `<BenchmarkMap data="{{ benchmark_maps.<benchmark id>.data }}" />`, or its own data with an inline JSON `data` (points are drawn as dots), and embeds the figures its code displays with `<TutorialFigure src="figure_<n>.png" alt="..." />`: `scripts/test-tutorials.py` runs each page's code as shown and saves what `plt.show()` displays; the `_tutorials` module of `full` commits them to the orphan `tutorial-figures` branch, which `prepare-docs.mjs` copies next to the page. |
| [stac/](stac/) | Generated STAC catalog. Git-ignored, never committed. |
| [benchmarks/](benchmarks/) | One directory per benchmark, `benchmarks/<id>/`, with everything specific to it: area and tasks (`config.json`, without an `id`: the directory name is the benchmark id), its committed labels (`labels.geojson`, built by `scripts/build-benchmark-labels.py`) and the rendered classifier process (`process_graph.json`, git-ignored). A benchmark's `type` is `binary_classification` or `regression`. Shared by all benchmarks: the evaluation protocol (`protocol.json`: spatial blocks, folds, label draws, seed and the probe's inner cross-validation; a `config.json` key overrides it), the UDF that runs the linear probe (logistic or ridge regression, by type) inside each openEO job (`udf.py`, with the `py311-sklearn` runtime), the classifier process template (`process_graph.json.j2`, rendered to and published as `benchmarks/<id>/process_graph.json`, used by both the benchmark and the page's usage examples), the site templates: overview with one card per benchmark (`index.md.j2`), the benchmark's page `/benchmarks/<id>/` (`benchmark.md.j2`, results from `results.md.j2`), and one page per model `/benchmarks/<id>/<model>/` (`model.md.j2`) with the model's results and the "Run the classifier" tabs (`usage.md.j2`); only the benchmark's page includes the methods (`methods.md.j2`). Results live on the orphan `benchmark-results` branch. The Sentinel-2 baseline ("Baseline Sentinel 2" on the site) has a page like a model's, `/models/s2_baseline/`, from `baseline.md`. |
| [.github/workflows/](.github/workflows/) | Three triggered workflows: `warm-cache` (below), `fast` (every push and pull request: `_build`, and on the default branch `_site`) and `full` (published release, by hand with a form of suites, and weekly for coverage only: runs the CDSE modules below, then the Zenodo upload and the release's frozen site for a release, then `_build` and `_site` once for the default branch when anything changed the site). Modules, reusable workflows: `_build` (validation; runtime and model archives as artifacts), `_site` (builds `main`, unpacks the releases' frozen sites and deploys to GitHub Pages), `_test` (runs the model, model page, benchmark page and guide examples on CDSE; gates a release), `_tutorials` (runs the code of every tutorial page on CDSE and commits the figures it displays to the orphan `tutorial-figures` branch; gates a release), `_benchmark` (scores embeddings on CDSE; gates a release), `_previews` (renders the home page map's GeoTIFFs on CDSE with `scripts/render-previews.py` to the orphan `embedding-previews` branch, with each job's resource usage in its `<model>.json`, shown in the Optimization guide by `BenchmarkBars.vue`; fails when a model has no preview), `_coverage` (builds every frozen embedding product's coverage map with `scripts/build-coverage.py` to the orphan `embedding-coverage` branch, shown on the model page with a year slider by `CoverageMap.vue`). The four modules that write an orphan branch share the composite action [.github/actions/publish-orphan-branch](.github/actions/publish-orphan-branch/action.yml), loaded from the workflow's own commit (`.ci/`) because the checked-out ref may be an older tag. `full` skips unchanged items: [.github/actions/ci-inputs](.github/actions/ci-inputs/ci_inputs.py) fingerprints the files each model example, client example, benchmark source, preview and tutorial reads, per model (changing one model reruns only that model's items); a fingerprint counts as passed when it is recorded with the published output (`run.inputs` in benchmark results, `inputs` in `previews/<model>.json`, `tutorials/<id>/inputs`) or, for the examples, as an Actions cache entry of the default branch. A rerun benchmark reuses the cached CDSE output (`<source>.nc`) of its unchanged sources and rescores all of them. Releases and `force` run everything; only runs of the default branch record passes. `warm-cache` (Sunday and Wednesday) restores the newest cached CDSE outputs of each benchmark so they are not evicted after 7 days unused; the examples' pass markers expire on purpose, so `full` reruns the examples at most weekly. |

A model directory with a `process_graph.json.j2` contains:

- `process_graph.json.j2` — hand-written Jinja2 template, source of truth for
  graph structure and published URLs. The frozen embedding products'
  templates extend the shared `models/_frozen_embeddings.json.j2`.
- `udf.py` — optional UDF source, inlined into the graph at build time.
- `config.json` — single source of truth for name, description, runtime, type,
  architecture, input sources, extents, dimensions and parameters. Its fields
  are defined by the JSON Schema [models/config.schema.json](models/config.schema.json)
  (unknown keys are rejected); `validate_model_config` in
  `scripts/model_config.py` adds the rules that span fields or files. Both
  templates render from it. A model whose checkpoint is
  published by this repository also sets `weights_archive` (zip name under
  `weights/`), `weights_revision` (the Hugging Face commit it is exported
  from) and optionally `weights_archive_path` (extraction alias).
  A frozen embedding product sets `coverage` (source `type` and `url`).
- `stac.json` — the MLM/processing/scientific fields that cannot be derived.
- `process_graph.json` — **generated**, git-ignored. Never edit by hand.
- `CITATION.cff` — **generated** from `config.json` and `stac.json` by
  `scripts/build-citation.py`, git-ignored. Harvested by the NFDI4Earth
  Knowledge Hub from the GitHub release asset `<model>.cff`.

## Commands

Python 3.12 and [uv](https://docs.astral.sh/uv/); Node 22 and npm for the docs (the docs build also runs uv).

```sh
# Unit tests (what CI runs)
uv run --no-project --with pytest --with jinja2 python -m pytest -q tests

# Render one model's graph against the staging base URL
uv run scripts/build-process-graph.py models/<model>

# Validate without writing (what CI runs); fails on a stale or invalid graph
uv run scripts/build-process-graph.py models/<model> --check

# Generate or validate the STAC catalog (writes to stac/, git-ignored)
uv run scripts/build-stac.py
uv run scripts/build-stac.py --check

# Render or validate every model's CITATION.cff (CFF 1.2.0 schema plus the
# fields the NFDI4Earth Knowledge Hub harvester needs)
uv run scripts/build-citation.py
uv run scripts/build-citation.py --check

# Build a UDF dependency archive (git-ignored output)
uv run scripts/create-python-dependency-archive.py \
    --requirements runtimes/<runtime>/requirements.txt \
    --output-file runtimes/<runtime>/dependencies.zip

# Check that the built runtime archives can be merged in one job (no package
# in two versions, no clashing modules, nothing the UDF sandbox provides)
uv run scripts/check-runtimes.py --require-archives

# Export the model archives (git-ignored output in weights/): build tool
# versions from scripts/export-pins.sh (not UDF runtimes), checkpoints from
# each model's weights_revision; the single way to export, CI uses it too
scripts/export-weights.sh                  # every model
scripts/export-weights.sh tessera_v2       # one model

# Run a model's documented example on CDSE (needs credentials, see below)
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-models.py --model <model> --keep-jobs

# Run the Web editor, Python and R examples documented on a model page
# (needs credentials; R also needs Rscript with the openeo and jsonlite packages)
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-models.py --model alphaearth \
    --client web --client python --client r

# Benchmark every model on one benchmark's tasks (needs credentials; ~20 min
# per benchmark; the workflow runs every benchmark in benchmarks/ as its own
# job, one at a time)
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/benchmark.py --benchmark grasslands_nl \
    --output-dir benchmark-output/grasslands_nl

# Render the home page map's GeoTIFFs (first three principal components of
# every model over the example area; needs credentials), then preview them
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/render-previews.py --output-dir previews-output
npm run dev    # previews-output/ is used while there is no embedding-previews branch

# Build the frozen embedding products' coverage maps (downloads their tile
# indexes: up to a few hundred MB); npm run dev reads coverage-output/ while
# there is no embedding-coverage branch
uv run scripts/build-coverage.py --output-dir coverage-output

# Render the Background guide's artificial turf figure (public data only:
# OpenStreetMap, Earth Search Sentinel-2, AlphaEarth on source.coop; downloads
# cached in turf-figure-output/) into docs/assets/
uv run scripts/render-turf-figure.py

# Rebuild a benchmark's labels after changing benchmarks/<id>/config.json
# (label_source.type picks the builder: brp or rpg crop parcels, 3dbag grid
# cells, treesatai forest patches, dynamic_earthnet or burn_scars grid cells,
# metsakeskus or fr_mesh20m forest grid blocks, ai4smallfarms field-cover
# grid cells;
# rotterdam_buildings_regression and _binary_classification share the cells)
uv run scripts/build-benchmark-labels.py grasslands_nl

# Render or validate the benchmark's classifier process (with the labels and
# UDF inlined) and every model's usage block of its benchmark page
uv run scripts/build-benchmark-classifier.py
uv run scripts/build-benchmark-classifier.py --check

# Run a model's benchmark page usage examples on CDSE (every benchmark, or
# those named with --benchmark-id)
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-models.py --model tessera_v1 --benchmark \
    --client web --client python --client r

# Run the guide's Reduce costs examples on CDSE (two jobs per client)
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-models.py --guide \
    --client web --client python --client r

# Rebuild the flux tower tutorial's towers from ICOS (downloads ~4 GB of
# half-hourly data; --cache-dir keeps it for reruns)
uv run scripts/build-fluxtowers.py --towers 20

# Run the code shown on every tutorial page on CDSE (needs credentials;
# --dry-run prints what would run, without credentials) and save the figures
# it displays; npm run dev reads tutorials-output/ while there is no
# tutorial-figures branch
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-tutorials.py --tutorial grassland --output-dir tutorials-output

# Preview / build the documentation site
npm ci
npm run dev      # renders the working tree as main, then vitepress dev
npm run build    # into docs/.vitepress/dist/main; DOCS_VERSION=vX.Y builds a release
```

`test-models.py` needs the OIDC client credentials described in
[CONTRIBUTING.md](CONTRIBUTING.md#openeo-credentials-for-the-test-workflow);
without them, validate with the `--check` commands above.

## Generated vs. source

| Edit this | Never edit this |
| --- | --- |
| `models/*/process_graph.json.j2` | `models/*/process_graph.json`, `models/*/CITATION.cff` |
| `models/*/config.json` | anything under `stac/` |
| `models/*/stac.json` | `runtimes/*/dependencies.zip` |
| `models/model.md.j2`, `models/index.md.j2` | `models/*/index.md` (rendered) |
| `docs/.vitepress/**` | `docs/src/`, `docs/public/`, `docs/.vitepress/site-root/`, `docs/.vitepress/version.json` |
| `benchmarks/*/config.json`, `benchmarks/udf.py`, `benchmarks/*.j2` | `benchmarks/*/process_graph.json`, `benchmark-output/`, `previews-output/`, `coverage-output/`, `turf-figure-output/`, `tutorials-output/`, the `benchmark-results`, `embedding-previews`, `embedding-coverage` and `tutorial-figures` branches (written by CI) |
| `runtimes/*/requirements.txt` | `checksums.sha256` |
| `scripts/export-*-onnx.py`, `scripts/export-pins.sh`, `scripts/vendor/*.py` | `weights/*.zip`, `weights/*.json` |

All the right-hand files are git-ignored build outputs. If one is wrong, fix
its source and regenerate rather than patching the output.

## Invariants

The build rejects most of these, so a violation fails CI rather than shipping:

- No hardcoded publication URLs. Templates receive `{{ runtime_url }}`,
  `{{ process_graph_url }}`, `{{ version }}`, `{{ model }}`, `{{ runtime }}`
  and, on a release, `{{ zenodo_url }}`. Never write a version tag or DOI into
  a template.
- Zenodo metadata and the concept DOI live only in the root `CITATION.cff`;
  never put them in a script or workflow. `README.md` and
  `guide/background.md` repeat the DOI, checked by `build-citation.py --check`.
- Process ids must match `^\w+$`, are model-first and end in `_embeddings`;
  templates write `"id": "{{ model }}_embeddings"`.
- Derived fields are never written by hand: `stac.json` has no `id`, `title`
  or `bbox` (directory name, `config.json` `name` and `spatial_extent`), and
  `config.json` parameters have no `default` (derived from `default_value`).
- `config.json` has no `tags` key (badges are derived) and every declared
  parameter must be referenced from a process node via `from_parameter`.
- `spatial_extent` / `temporal_extent` examples must match `SHARED_EXAMPLES` in
  [scripts/model_config.py](scripts/model_config.py).
- `config.json` `architecture` must equal the Item's `mlm:architecture`.
- A model that names a `runtime` must reference an existing `runtimes/`
  directory; a graph built only from built-in processes names no runtime.
- UDFs are inlined from `udf.py`; do not paste UDF source into the template.
- Write American English (see CONTRIBUTING.md).
- Pin external URLs — including weights — to a commit or release tag, never a
  mutable branch.
- Values derived from `config.json` (model page variables, tags, defaults,
  benchmark usage blocks) are computed in Python only;
  [scripts/site-data.py](scripts/site-data.py) prints them as JSON for
  `prepare-docs.mjs`. Do not re-derive them in JS.
- Every `*.md.j2` (site pages, model READMEs, benchmark usage blocks) is
  rendered with Jinja2 in one environment, `markdown_env` in
  [scripts/model_page.py](scripts/model_page.py): a line holding only a block
  tag disappears, and an inline tag that ends a line needs `+%}` to keep its
  newline. `prepare-docs.mjs` collects each page's values and
  [scripts/render-pages.py](scripts/render-pages.py) renders them; pages
  include shared parts by repository path
  (`{% include "benchmarks/run.md.j2" +%}`).

## Working notes

- `uv run …` uses each script's inline dependencies; there is no repository
  `pyproject.toml`.
- Validate before committing: the `--check` commands above cover graphs, STAC
  and CITATION files without network access or credentials.
- The `repository-code` URL in `CITATION.cff` is the model's stable Knowledge
  Hub identifier and intentionally points at `main`, an exception to pinning
  external URLs; do not change it per release.
- Published URLs are immutable once released; staging URLs are overwritten on
  every deployment and are for pre-release checks only.
- Details on naming, `config.json` fields, STAC mapping, templates, versioning
  and release mechanics are all in [CONTRIBUTING.md](CONTRIBUTING.md). Prefer it
  over guessing.
