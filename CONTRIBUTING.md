# Contributing

Conventions for the models and runtimes in this repository.

## Language

Write in **American English** (`color`, `normalize`, `initialize`, `license`,
`behavior`, `center`) in documentation, comments, commit messages, model
descriptions, STAC fields we author and the code itself. The term names defined
by external standards keep their published spelling even when that differs
(for example `cube:dimensions` or the title of a paper quoted verbatim).

## Models

- Each model is a user-defined process (UDP) served through the
  [openEO remote process definition extension](https://api.openeo.org/extensions/remote-process-definition/0.1.0).
  Callers set `namespace` to the URL of the exported `process_graph.json`.
- One directory per major model version, so versions can be used side by side:
  `models/tessera_v2/`, `models/tessera_v1/`.
- Put the major version in the process id, not in a parameter:
  `tessera_v2_embeddings`. UDPs have no version property, and a
  `model_version` parameter cannot change the process contract.
- Process ids are model-first, end with `_embeddings`, and carry no `infer_` or
  `load_` prefix. The suffix states the output type; a verb would collide with
  the generic `load_embeddings` and `ml_predict` processes. State whether a
  model reads published embedding tiles or loads weights and computes on demand
  in the `type` of its `config.json` (`"frozen embeddings"` or `"weights"`).
- One embedding per process graph: do not pack several models into one UDP.
- Use openEO-friendly file names with underscores. Process ids must match
  `^\w+$`, so no hyphens or dots. The id is the directory name plus
  `_embeddings`: templates write `"id": "{{ model }}_embeddings"`, and the
  build rejects anything else.
- Inside a version directory, use role names rather than repeating the id:
  - `process_graph.json.j2` — the Jinja2 template, maintained by hand; source of
    truth for the graph structure and its published URLs
  - `process_graph.json` — generated from the template, `udf.py` and
    `config.json` by `scripts/build-process-graph.py`; never edit it by hand
    and do not commit it. CI renders it to validate the template, and the
    publish workflows render it for the served site and release.
  - `udf.py` — UDF source, when the UDF is specific to this model. A graph
    built only from built-in openEO processes (for example one that loads
    precomputed embeddings) has no `udf.py` and needs no `runtime` in
    `config.json`.
  - `config.json` — the model's single source of truth, described by the JSON
    Schema `models/config.schema.json` (its `"$schema"` key gives editors
    completion and checks; the build validates every field against it and
    rejects unknown keys): the display `name`,
    `description`, optional `runtime`, the model `type` (`"frozen embeddings"`
    or `"weights"`), its `architecture` (the same value as the Item's
    `mlm:architecture`), `input_sources`, the `spatial_extent`
    (`[west, south, east, north]`, WGS 84) and `temporal_extent`
    (`[start, end]`, RFC 3339 dates, `YYYY-MM-DD`) of the product it serves,
    `spatial_resolution` (a string such as `"10 m"`), `temporal_resolution`
    (such as `"annual"`), and the embedding
    `dimensions` (ascending, one entry per usable output width, e.g. `[128]` or
    the Matryoshka prefixes `[16, 32, 64, 128]`). `dimensions_label` optionally
    annotates the values, e.g. `"Matryoshka"`. `multimodal` optionally states
    whether the model combines satellite imagery with another modality such as
    text or climate variables; it is shown as a `Multimodal` row in the model
    page's properties table and, when `true`, as a `multimodal` badge on both
    the overview card and the model page.
    A model that loads Sentinel-1 sets `sar_backscatter_coefficient` to the
    radiometric correction coefficient its graph asks for (one of `beta0`,
    `sigma0-ellipsoid`, `sigma0-terrain`, `gamma0-ellipsoid`,
    `gamma0-terrain`). The process graph template renders it as
    <code v-pre>{{ config.sar_backscatter_coefficient }}</code> and the model
    page shows it as a `SAR backscatter` row, so the graph and the
    documentation cannot
    disagree. Backends implement a subset of the coefficients: CDSE currently
    accepts only `sigma0-ellipsoid`, and it reroutes `gamma0*` to a STAC
    implementation that fails when the collection has no STAC URL.
    Such a model also sets `sar_backscatter_elevation_model`, the DEM
    collection id the graph passes as `elevation_model` (rendered as
    <code v-pre>{{ config.sar_backscatter_elevation_model | tojson }}</code>,
    shown as a `SAR elevation model` row). Use `COPERNICUS_30`, which is
    global. The build rejects a `sar_backscatter` node whose
    `elevation_model` is `null` or differs from `config.json`: `null` lets the
    back-end choose, and CDSE's default, `SRTMGL1`, has no tiles north of
    60°N, so such a job fails there.
    Then the `parameters` table,
    `publication` (title, URL, citation and abstract) and `links` list of its
    page. The model page renders these as a properties table. Badge tags are
    **generated** from those fields rather than stored: `type`,
    `dimensions_label`, `<max dimension>-dim`, `spatial_resolution`,
    `temporal_resolution` and, when `multimodal` is `true`, `multimodal`. The
    overview card and the model page show the same badges.
    Do not add a `tags` key; the build rejects it. The
    build reads the runtime from it,
    both templates receive it as `config`, and
    the docs build renders the model cards and page sections from it. Each
    parameter also carries an openEO `schema`; required parameters carry an
    `example` value (plain JSON), optional ones a `default_value`. The
    Default column of the parameter table is derived from `default_value`
    (`—` without one); do not write a `default` key, the build rejects it. The usage
    examples render one argument per required parameter, formatting that
    value as a JSON, Python and R literal, and ignore optional parameters.
    The `spatial_extent` and `temporal_extent` examples must match
    `SHARED_EXAMPLES` in `scripts/model_config.py`, so every model shows the
    same region and year; the build rejects a mismatch.
    `process_graph.json` declares all parameters in a top-level openEO
    `parameters` array, with each example copied into its `schema.examples`
    and each `default_value` published as the parameter default. Every
    declared parameter must be referenced from the process nodes with
    `from_parameter`; the build rejects unused ones.
    A model whose checkpoint is exported to an archive published by this
    repository rather than downloaded from an external host sets
    `weights_archive` (the zip name under `weights/`), `weights_revision`
    (the Hugging Face commit the archive is exported from, required with
    `weights_archive`) and, optionally, `weights_archive_path` (the extract
    directory alias, default `weights`).
    The template receives the per-target URL as
    <code v-pre>{{ weights_url }}</code>; see
    [Model archives](#model-archives).
    A frozen embedding product sets `coverage` (`type` and `url` of the
    source that lists its tiles: `tessera_manifest`, `aef_index` or
    `olmoearth_windows`). The `_coverage` module of the `full` workflow builds its
    map with `scripts/build-coverage.py` and commits it to the orphan
    `embedding-coverage` branch, from which the model page shows it with a
    year slider; locally, `uv run scripts/build-coverage.py` writes it to
    `coverage-output/`, which `npm run dev` reads while that branch is absent.
  - `stac.json` — the model's STAC Item metadata, read by
    `scripts/build-stac.py`: the MLM fields that cannot be derived from
    `config.json` or the process graph. See [STAC metadata](#stac-metadata).
- All models share one documentation page template,
  `models/model.md.j2`, rendered by `scripts/prepare-docs.mjs` to each model's
  `index.md` for the version being published.
- The catalogue page `models/index.md.j2` is a Jinja2 template.
  `scripts/prepare-docs.mjs` exposes a `models` list at docs-build time, one
  entry per model directory with a `config.json`, with `slug`, `name` and
  `description` taken from that file and `tags` derived from its properties
  (by `scripts/site-data.py`, see [Documentation site](#documentation-site)).
  The same entry also carries the filterable properties `type`, `architecture`,
  `spatial_resolution`, `temporal_resolution`, `embedding_size` (the largest
  value of `dimensions`) and `multimodal`; they become `data-*` attributes on
  the card and are read by `docs/.vitepress/theme/components/content/ModelFilter.vue`, so the
  catalogue can be narrowed by e.g. 10 m resolution without a second source of
  truth. It also exposes
  <code v-pre>{{ stac_catalog_url }}</code> and
  <code v-pre>{{ stac_collection_url }}</code> for the version's generated STAC
  tree, both opened in the external STAC browser. The page renders one card per
  entry with
  <code v-pre>{% for model in models %} ... {% endfor %}</code>. Add a model by
  adding its version directory with a `config.json`, a `process_graph.json.j2`
  and a `udf.py`; do not list it by hand.
- Inline the UDF in `process_graph.json` so one URL resolves the whole process.
  The template receives it as <code v-pre>{{ udf_json }}</code>, which the build script fills
  from `udf.py`; do not paste the UDF into the template.
  If it grows too large to maintain inline, reference `udf.py` by URL from
  `run_udf` instead. `udf.py` is required when the graph runs a UDF: the build
  reads it for <code v-pre>{{ udf_json }}</code> and the STAC Item links it. A graph with
  only built-in processes omits it, receives an empty `udf_json`, and CI still
  validates it because the template identifies the model directory.
- Do not add `from __future__ import annotations` to `udf.py`. The openEO UDF
  runner picks its entry point (`apply_datacube`, `apply_metadata`, ...) by
  comparing the *evaluated* annotations with `openeo.udf.XarrayDataCube` and
  friends. Postponed annotations are plain strings such as `"XarrayDataCube"`,
  which never match, so the backend fails every task with
  `openeo.udf.OpenEoUdfException: No UDF found.` even though the function is
  defined. Annotate with names that are imported at module level instead.
- Do not hardcode publication URLs. The process graph template is rendered for
  a base URL and exposes <code v-pre>{{ runtime_url }}</code> (the dependency archive, with
  `#feature_deps`), <code v-pre>{{ process_graph_url }}</code>, <code v-pre>{{ version }}</code>
  (the release tag, or `main` for a branch render) and
  <code v-pre>{{ model }}</code> / <code v-pre>{{ runtime }}</code>. A release render
  also sets <code v-pre>{{ zenodo_url }}</code> (the Zenodo record page serving
  that release); it is empty for the staging render, which omits the field.
  It also receives the parsed `config.json` as <code v-pre>{{ config }}</code> (and as the JSON
  literal <code v-pre>{{ config_json }}</code>) and copies it into the graph's top-level `model`
  entry, so the published `process_graph.json` is self-contained.
  The documentation template receives the same <code v-pre>{{ config }}</code> mapping: the title is
  <code v-pre>{{ config.name }}</code> and the badges are rendered with
  <code v-pre>{% for tag in config.tags %}</code>. It also exposes
  <code v-pre>{{ process_graph_url }}</code> (the same published graph
  URL the process graph template uses), <code v-pre>{{ base_url }}</code>, <code v-pre>{{ model }}</code>,
  <code v-pre>{{ docs_url }}</code> (the version's documentation page, with a trailing `/`), and
  the release its header advertises: <code v-pre>{{ release_version }}</code>, <code v-pre>{{ release_url }}</code>
  (that release's documentation page, with a trailing `/`) and <code v-pre>{{ doi }}</code> (that
  release's version DOI). It also exposes
  <code v-pre>{{ stac_catalog_url }}</code> and
  <code v-pre>{{ stac_collection_url }}</code> as raw JSON and
  <code v-pre>{{ stac_item_url }}</code> as the Item opened in the external STAC
  browser. Their base is the same publication target as the process graph (the
  version's Zenodo record for a tag, the staging `/main` tree otherwise), but
  the Item URL used by the browser points at Zenodo's CORS-enabled API route
  (`/api/records/<record-id>/files/stac/.../content`) for a tag, because the
  plain file route sends no `Access-Control-Allow-Origin` header. The Item id
  comes from `stac.json`. A tag
  page advertises its own release, DOI and Item; a branch page (`main`) has no
  DOI, so the <code v-pre>{% if doi %}</code> gate omits the release header and the
  <code v-pre>{% if not doi %}</code> block shows the STAC item link instead.
  <code v-pre>{{ release }}</code> is `true` for a `v*` tag and `false` for a branch,
  for templates that gate development notices on it.
  The two templates are not rendered by the same engine. `process_graph.json.j2`
  gets full Jinja2 from `scripts/process_graphs.py`, strict about undefined
  variables, and may `extend` or `include` a template from its own directory
  or from `models/`: the frozen embedding products extend
  `models/_frozen_embeddings.json.j2` and fill in only their UDF context and
  dependency archives. Repeated node groups are written once in a
  <code v-pre>{% for %}</code> loop (e.g. tessera_v2's two Sentinel-1 orbits); the published
  graph is the rendered JSON, so loops and inheritance never show there.
  The documentation template is rendered with Jinja2, for the site
  (`scripts/render-pages.py`) and the README alike, in the environment
  `markdown_env` of `scripts/model_page.py`: a line that holds only a block
  tag leaves nothing behind, and an inline tag that ends a line keeps its
  newline only with <code v-pre>+%}</code>. An unknown variable is an error
  rather than a published page without it.
  The release README uploaded to Zenodo advertises the record it
  belongs to; never write `v0.1.2` or a DOI into the template.
  The same layout is used for the staging Pages site and for a Zenodo release:
  - staging: `https://danlooo.github.io/fair-geo-fm/main`
  - release: `https://zenodo.org/records/<record-id>/files`
  A released tag's page links to **that tag's** Zenodo version record, resolved
  from the concept record's versions (not the concept/root DOI); `main` and
  other branches link to the staging `/main` graphs.
- Reference a released model by the file URL of its Zenodo version record in
  `namespace`, not by a branch, so stored jobs stay reproducible. Do not use the
  bare DOI: `doi.org` treats any suffix as part of the DOI and returns 404, so
  it cannot locate a process graph. The staging URL is overwritten on every
  deployment and is only for checking a change before a release.
- Do not end `namespace` URLs with a trailing `/`. Documentation page URLs do
  end with `/` because VitePress serves each process page as a directory index.
- Documentation is published at <https://danlooo.github.io/fair-geo-fm>. Put the
  link in the node `description` of the copy-paste examples in the model template
  (<code v-pre>{{ docs_url }}</code>) — that is what a user reads in the Web editor's Code
  tab — and on the model page itself.

> **Note:** the openEO Web editor does not retrieve metadata from the external
> `namespace` URL when a process graph is created. `summary`, `description`,
> `links` and the parameter descriptions are not shown there; the editor only
> displays the process graph that is pasted into it. Do not rely on them to
> communicate anything users must see — put it in the node `description` of
> examples, this README, or the documentation page instead. The published graph
> in this repository carries `id`, `version`, `model`, `default_job_options`
> and `process_graph`, plus `zenodo_url` on a released graph, and nothing else.

## Job options

Size a model's `default_job_options` for creating its embeddings: they are the
product of this repository, and the benchmarks are only an orientation.

- Memory is most of a job's credits on CDSE. Each worker reserves
  `executor-memory` + `executor-memoryOverhead` + `python-memory` for as long
  as it runs, whether it uses the memory or not, and `python-memory` also
  limits the address space of every UDF Python process. Reserve what creating
  the embeddings needs, plus headroom; `usage.max_executor_memory` of a job
  shows the peak. The `_previews` module's summary lists it for every model,
  next to the credits and the reservation, from jobs that only create the
  embeddings (`usage.csv` in its `embedding-previews` artifact).
- The options apply to the whole batch job. A benchmark runs the classifier in
  the same job, so it may need, and reserve, more than the embeddings do: raise
  that in the benchmark, never in the model. Users with a heavy downstream task
  can run it as a second batch job that reads the embeddings with `load_stac`
  and has its own options.

## Publication metadata

Each `config.json` carries a `publication` object:

- `title` — the paper title exactly as published, including its capitalization.
- `url` — the paper page, for example its arXiv abstract page or DOI resolver
  URL. The model page renders `title` as a link to it.
- `citation` — the bibliographic details without the title, such as authors,
  year, venue and access date.
- `abstract` — the **exact** abstract from the paper, copied verbatim from its
  publisher or arXiv page. Do not paraphrase, shorten, reformat, or tidy the
  wording, punctuation or capitalization, and do not leave placeholder text
  such as `this https URL` in place of a URL. The model page renders the
  abstract verbatim, so any deviation misrepresents the paper.

## STAC metadata

Every model directory with a `process_graph.json.j2` also needs a `stac.json`.
`scripts/build-stac.py` renders the model into a STAC Item (MLM, processing,
scientific and version extensions) inside the `fair-geo-fm-models` Collection;
`stac.json` supplies what cannot be derived:

- `datetime`, `keywords` — the Item's id (the directory name), title
  (`config.json` `name`) and bbox (`config.json` `spatial_extent`) are
  derived; the build rejects them here
- `properties` — MLM fields: `mlm:architecture`, `mlm:tasks`, `mlm:framework`,
  `mlm:framework_version`, `mlm:input`, `mlm:output`
- `processing` — `lineage` and `software` for the processing extension
- `publications` — `sci:publications` entries (citation and DOI)
- `weights` — optional override of the model asset; otherwise the weights URL
  is read from the rendered process graph's `weights_url`. Pin external weight
  URLs to a commit or release tag rather than a mutable branch such as
  `resolve/main`, so the Item and the graph keep resolving to the same file.
  Omit it for a model that loads precomputed embeddings; the Item then has no
  `model` asset.

The display name, description, runtime and publication come from `config.json`,
and so does the coverage: `temporal_extent` becomes the Item's
`start_datetime`/`end_datetime` plus a `cube:dimensions.t` entry (with an ISO
8601 `step` from `temporal_resolution`), `spatial_resolution` becomes `gsd`,
and `architecture` must match `mlm:architecture`. The remaining model
properties have no consulted extension field, so they are published with the
project prefix: `fairgeofm:type`, `fairgeofm:input_sources`,
`fairgeofm:dimensions`, `fairgeofm:spatial_resolution`,
`fairgeofm:temporal_resolution`, the derived `fairgeofm:tags` and the
`fairgeofm:multimodal` boolean. Prefixed fields are not covered by a schema yet; move them to
the `emb:` extension if one takes them over.

The conventional asset keys are `model` (weights), `process_graph`, `udf`,
`runtime`, `documentation` and, on a release, `source_code`; a Collection
`item_assets` template documents them.

The catalog is generated, never committed:

    uv run scripts/build-stac.py --check     # validate only (CI)
    uv run scripts/build-stac.py             # write stac/ for the staging base URL
    uv run scripts/build-stac.py --base-url <record-files-url> --version v0.2 --doi <doi>

`_site.yml` serves the staging catalog at `/main/stac/`. `publish-release.py`
writes the same tree into the Zenodo record under `stac/`, with asset URLs
pointing at the record's own files. Its catalog links are absolute URLs on
Zenodo's API route (`/api/records/<record-id>/files/stac/.../content`): the
plain `/records/<record-id>/files/...` route sends no
`Access-Control-Allow-Origin` header, so STAC Browser cannot fetch it from the
documentation site. The staging catalog keeps relative links, since GitHub Pages
serves them with CORS. The documentation site's navbar STAC link opens
the catalog of the version being viewed: `prepare-docs.mjs` writes its URL to
`docs/.vitepress/version.json` (the Zenodo API route for a release, the staging
`/main/stac/catalog.json` for main), and `config.mjs` exposes it to
`StacNavLink.vue`. Because the Item is generated per release, do not edit a
generated Item to correct metadata; change `stac.json` instead.
Items describe models, not embedding products: a frozen-embedding Collection
belongs in a separate embedding catalog and links back to the model Item with
`emb:encoder_model`.

## Citation metadata

The root `CITATION.cff` ([Citation File Format](https://citation-file-format.github.io/)
1.2.0) is the single source of the project's citation and Zenodo metadata:
title, abstract, authors, license, keywords and, as `doi`, the Zenodo concept
DOI. Edit it there, never in a script or workflow. The release maps it to the
Zenodo record (`scripts/publish-release.py`), the per-model files below copy
its authors and cite its DOI, and the site reads the DOI for its Zenodo links.
Static Markdown cannot read it, so `README.md` (the DOI badge) and
`guide/background.md` repeat the concept DOI; `build-citation.py --check`
validates the root file and fails when one of those copies differs
(`DOI_COPIES` in `scripts/project_citation.py`).

Every model directory with a `process_graph.json.j2` also gets a
`CITATION.cff` ([Citation File Format](https://citation-file-format.github.io/)
1.2.0), rendered by `scripts/build-citation.py` from `config.json` and
`stac.json`, like the STAC Item. It is generated, never committed:

    uv run scripts/build-citation.py --check     # validate only (CI)
    uv run scripts/build-citation.py             # write models/*/CITATION.cff (staging)

`_site.yml` renders the staging files and `prepare-docs.mjs` serves
them at `https://danlooo.github.io/fair-geo-fm/main/models/<model>/CITATION.cff`
(no release version or version DOI, overwritten on every deployment), which is
enough to test a Knowledge Hub harvest before a release.

The file describes this repository's openEO process for the model: the title
is the display name with ` (fair-geo-fm)`, the abstract is the `description`
followed by the model properties, the license and keywords come from
`stac.json` (a non-SPDX `license` such as `other` becomes `license-url`, taken
from the `links` entry whose title names the license), and the model's paper
is a `references` entry built from `publication` and the DOI in `stac.json`
`publications`. `repository-artifact` is the model's published
`process_graph.json`, rendered with the same base URL as the graph itself: the
staging Pages URL, or the release's Zenodo record files URL. A release adds
`version`, `date-released` and the version DOI; every render cites the concept DOI.

The files exist for the [NFDI4Earth Knowledge Hub](https://knowledgehub.nfdi4earth.de/):
the project's pilot repository lists each model in its `nfdi4earth-meta.yaml`
as a `SoftwareSourceCode` outcome whose `citationFile` is
`https://github.com/danlooo/fair-geo-fm/releases/latest/download/<model>.cff`,
and the Knowledge Hub harvester turns it into one software record per model.
That record's identifier is derived from `repository-code`
(`https://github.com/danlooo/fair-geo-fm/tree/main/models/<model>`), so this
URL is deliberately not pinned to a tag: it must stay the same across releases,
or each release would create a new record. A new major model version is a new
directory and therefore a new record. Validation checks the CFF schema and what
the harvester needs on top of it (`repository-code`, and `type`, `title` and
`authors` on every reference).

## Runtimes

- Shared dependency archives live in `runtimes/`, never inside a process
  directory, and are reused across models.
- A model selects its runtime with the `runtime` field of its `config.json`,
  next to the display `name`. One file per model keeps the catalogue, the
  documentation and the process graph in sync.
- The runtime is optional: a graph built only from built-in openEO processes
  has no UDF and no dependency archive, so it omits `runtime` and
  `default_job_options.udf-dependency-archives`. The build rejects a graph that
  declares archives without naming a runtime.
- One directory per interpreter/stack combination, named after both, containing
  `requirements.txt`: `runtimes/py311-onnx/` (Python 3.11 + ONNX Runtime),
  `runtimes/py311-sklearn/` (Python 3.11 + scikit-learn, used by the benchmark's
  classifier UDF) and `runtimes/py311-zstd/` (Python 3.11 + zstandard, used by
  the OlmoEarth v1.3 UDF to decompress the Zarr v3 shards it reads over HTTPS,
  because the CDSE back-end cannot load Zarr itself). The target Python version is encoded in the name (`py311` ->
  3.11) and the file may also pin an index via `--extra-index-url`.
- Two optional markers tune the archive builder:
  `platform.txt` overrides the wheel platform (default
  `x86_64-manylinux2014`; `py311-onnx` uses `x86_64-manylinux_2_28` because
  onnxruntime has no manylinux2014 wheel), and `no-deps.txt` installs only the
  pinned packages without resolving dependencies (used so onnxruntime does not
  pull numpy into the archive, and scikit-learn neither numpy nor scipy; list
  the other transitive packages explicitly).
- `sandbox.txt` lists the packages the UDF sandbox provides that the archive's
  packages import (numpy for `py311-onnx`, numpy and scipy for
  `py311-sklearn`). The build installs them next to the unpacked archive
  before its import smoke test; without the file it installs numpy only.
- Runtimes must be mergeable: a job that runs a model and the benchmark's
  classifier passes both archives, and both UDFs can share one Python worker.
  `uv run scripts/check-runtimes.py --require-archives` (run by `_build.yml`
  after building the archives) fails when two archives ship the same package
  in different versions, provide the same top-level module from different
  packages (namespace packages such as `google` are fine), or ship a package
  that any runtime's `sandbox.txt` lists. Align the pins, or leave the shared
  package to the sandbox.
- `uv run scripts/create-python-dependency-archive.py --requirements
  runtimes/py311-onnx/requirements.txt --output-file
  runtimes/py311-onnx/dependencies.zip` writes that file. It is git-ignored;
  CI rebuilds it from the pinned `requirements.txt` for each publication.
- The template sets `runtime` in `run_udf` to the UDF language (`Python`) and
  references the archive from the process's `default_job_options` via
  `udf-dependency-archives`. The interpreter and stack version are not in the
  graph: they are the runtime directory's name and its pinned `requirements.txt`,
  which is what the archive is built from, so interpreter and archive move
  together. Entries always carry the `#feature_deps` suffix,
  which tells openEO to extract the archive into the UDF's `feature_deps/`
  directory instead of replacing the sandbox's own dependencies.
- The URL comes from the template's <code v-pre>{{ runtime_url }}</code>, not from a literal:
  - staging: <https://danlooo.github.io/fair-geo-fm/main/runtimes/py311-onnx.zip>
  - release: `https://zenodo.org/records/<record-id>/files/runtimes/py311-onnx.zip`
- The staging archive is built from the default branch and **overwritten on
  every deployment**, so the URL always yields the current `main` archive rather
  than a snapshot. The Zenodo copy is immutable and carries the release DOI.
- Prefer object storage for production. A Pages site is capped at 1 GB and
  roughly 100 GB/month of bandwidth, so repeatedly downloading large runtime
  archives exhausts the monthly budget, and Pages does not content-address the
  archive. Do not serve archives from GitHub raw or LFS either: raw is capped at
  100 MiB and LFS is bandwidth-metered.

## Model archives

- TESSERA v1 downloads its checkpoint from Hugging Face at runtime (see its
  `weights_url` parameter). TerraMind, Prithvi-EO-2.0 and TESSERA v2 ship an
  encoder exported to ONNX and published by this repository instead.
- `weights/<name>.zip` holds the exported model. It is git-ignored and built by
  the `model-weights` job in `_build.yml` with
  `scripts/export-terramind-onnx.py`, `scripts/export-prithvi-onnx.py` and
  `scripts/export-tessera-onnx.py`. Each pins torch and the Hugging Face
  revision and checks the static output shape plus ONNX Runtime parity; the
  Prithvi and TESSERA model math lives in `scripts/vendor/`, TerraMind's in
  TerraTorch. The job fails rather than publish a graph whose static output
  width is missing. The TESSERA export uses the Dynamo exporter (opset 18) so
  both time dimensions stay dynamic; Prithvi and TerraMind use the legacy
  tracer (opset 17).
- `scripts/export-weights.sh` exports every archive: the build tool versions
  (torch, TerraTorch, ONNX) come from `scripts/export-pins.sh`, which are not
  UDF runtimes, and each checkpoint from the model's `weights_revision`.
- `config.json` declares the archive with `weights_archive` (the zip base name),
  its checkpoint commit with `weights_revision`,
  and optionally `weights_archive_path` (the directory the archive extracts to
  in the UDF sandbox, default `weights`). The process graph template references
  <code v-pre>{{ weights_url }}</code> in `udf-dependency-archives`.
- Staging serves the archive at
  `https://danlooo.github.io/fair-geo-fm/main/weights/<name>.zip`; a release
  uploads it to the Zenodo record as `weights/<name>.zip`. The URL fragment
  (`#<weights_archive_path>`) is the extraction directory, exactly like
  `#feature_deps` for runtime archives.
- `scripts/publish-release.py` refuses to release a model whose declared
  archive is missing from `weights/`.

## Documentation site

The documentation is a VitePress site under `docs/`.
`scripts/prepare-docs.mjs` generates the pages, with its parts in
`scripts/docs/` (one module per concern: paths and version, page rendering,
Zenodo, models, assets, orphan branches, benchmarks). Everything derived from a
model's `config.json` — the model page's variables, tags and defaults, and the
benchmark usage blocks — comes from `scripts/site-data.py`, which prints it as
JSON using the same Python code as the README, STAC and graph builds; so the
docs build needs uv as well as npm. `docs/.vitepress/config.mjs`,
the theme in `docs/.vitepress/theme/` and the images and icons in
`docs/assets/` (copied to the site root of the version) are maintained by
hand. VitePress loads the theme from `theme/index.mjs`; below it:

- `components/content/`, `nav/`, `maps/`, `charts/`: registered globally under
  their file name, so a page (or the nav bar in `config.mjs`) uses them as
  plain tags without an import.
- `components/layout/`: placed in the layout's slots by `index.mjs`, and the
  footer that `config.mjs` swaps in.
- `lib/`: modules and data the components import (`versions.mjs`,
  `landCover.mjs`, `home-map.svg`; `colormaps.mjs`, the acton and vik ramps
  of every map; `osm.mjs`, the OpenStreetMap layer).
- `styles/`: `palette.css` (brand colors), `vitepress.css` (overrides of
  VitePress's own elements) and `content.css` (the Markdown blocks of the page
  templates).

Every version of the site is its own VitePress build, served under
`/fair-geo-fm/<version>/`, and keeps its own pages, navigation and theme:

- `main` is built from the default branch on every deployment
  (`fast`).
- A release is built **once**, by `full` after its Zenodo record is
  published, from the released tag, and attached to its GitHub release as
  `site.tar.gz`. Every deployment unpacks it unchanged, so nothing in the
  current code has to render, or stay compatible with, an older version. Never
  move a released tag: the Zenodo record archives the tagged source.
- `scripts/assemble-site.mjs` adds what belongs to no version: `versions.json`
  (the latest release and the menu order), the redirects from the site root and
  from unversioned page URLs to the latest release, the root `404.html`, the
  merged `sitemap.xml`, and the files every version reads from the site root
  (`/previews/`, `/coverage/`, written by `prepare-docs.mjs` to
  `docs/.vitepress/site-root/`).

`npm run build` renders and builds the working tree as `main`; set
`DOCS_VERSION=vX.Y` to build it as a release, and
`DOCS_ALLOW_MISSING_RECORD=1` to preview a release that has no Zenodo record.
The releases from before per-version builds (v0.1 to v0.6) were frozen once
from the former single build by the one-off `freeze-legacy-docs.yml` with
`scripts/legacy-docs/` (commit `533d5df`, removed since).

- `ProcessGraph.vue` renders an openEO process graph with the
  `<openeo-model-builder>` web component and is used by `models/model.md.j2` as
  <code v-pre>&lt;ProcessGraph id="process-graph-{{ model }}" /&gt;</code>.
  Props are `id` (required, unique in the document), `src` (graph file relative
  to the page, default `process_graph.json`) and `height` (default `600px`).
  `@openeo/vue-components` is Vue 2 and cannot be imported as an SFC into this
  Vue 3 site, so the component lazily loads the prebuilt web-component bundle
  from `docs/public/vendor/openeo/openeo.min.js`, which `prepare-docs.mjs`
  copies out of `node_modules`. `config.mjs` marks every `openeo-*` tag as a
  custom element so Vue leaves it to the browser. The graph is fetched next to
  the page. A graph is a git-ignored build output, so `prepare-docs.mjs`
  materializes `process_graph.json` next to the page: a release's own copy from
  its Zenodo record (the build fails without it), the staging graph on main. The toolbar opens the fetched
  `process_graph.json` in a new tab and enlarges the same builder instance in a
  dialog instead of mounting a second one. ModelBuilder appends a Font Awesome
  CDN stylesheet to its shadow root; the component replaces it with the
  vendored copy under `docs/public/vendor/fontawesome/`, so the page makes no
  third-party request.
- `StacNavLink.vue` is the navbar `STAC` entry. It opens the generated catalog
  of the version in the external STAC browser, reading `theme.stacCatalog`
  (from `docs/.vitepress/version.json`, written by `prepare-docs.mjs`). The
  value is a complete catalog URL, because a Zenodo release must use the API's
  CORS-enabled `/content` route. `ZenodoNavLink.vue` likewise links
  `theme.zenodoRecord`.
- `VersionSwitcher.vue` (navbar) and `VersionBanner.vue` (above the `h1` of
  every page that is not the latest release: outdated on an older release,
  preview on main) read `versions.json` from the site root at runtime through
  `theme/lib/versions.mjs`, so a frozen release still lists, and links to, the
  releases published after it. Both open the same page in the other version,
  or its home page when a `HEAD` request finds no such page there. `index.mjs`
  mounts the banner in VitePress's `doc-before` slot, which the home layout
  does not render, so it never appears on the home page.
- Another version is another build, which the router of this one does not
  know: `index.mjs` loads every link outside the build's base, e.g. from
  `/main/` to `/v0.6/`, from the server instead of routing it in the page.
- `::: tabs` / `== Tab` blocks come from `vitepress-plugin-tabs`, enabled in
  both `config.mjs` (Markdown plugin) and `index.mjs`
  (`enhanceAppWithTabs`). Use them when a page shows alternative ways to do one
  thing, as `models/model.md.j2` does for the Web editor and Python.
- `SortableTable.vue` makes the Markdown table in its slot sortable by
  clicking a column header (used by `benchmarks/index.md.j2`). Leave a blank
  line after `<SortableTable>` and before `</SortableTable>` so the table is
  parsed as Markdown. Cells sort by their leading number, `m:ss` durations by
  seconds and other text alphabetically; `—` sorts last, and rows whose first
  cell is bold (a total) stay at the bottom.
- `EmbeddingMap.vue` is the home page map: the first three principal
  components of one model's embeddings, chosen in a dropdown, as red, green
  and blue over the documented example area, with the share of the variance
  they explain. `scripts/render-previews.py` renders the embeddings on CDSE
  with the openEO Python client (the model's graph, saved as GeoTIFF with all
  dimensions), then fits the PCA locally and keeps PC1 to PC3, plus the
  Sentinel-2 baseline as a true-color yearly median (`s2_baseline`, stretched
  over all three bands together so the colors stay true); the `_previews`
  module (run by `full` after the benchmark, for a release or by hand) fails unless every model has its GeoTIFF, and commits `previews/<model>.{tif,json}` to the orphan
  `embedding-previews` branch, like the benchmark results, and
  `prepare-docs.mjs` serves them under `/fair-geo-fm/previews/`, shared by all
  versions (or from `DOCS_EMBEDDING_PREVIEWS_DIR`). The component reads them with `geotiff`,
  stretches each band to its 2nd–98th percentile and warps the raster to Web
  Mercator with `proj4`. Without previews the map's card is left out.
- `HomeMap.vue` is the fictional land-cover map behind the home page
  (`theme/lib/home-map.svg`, drawn by `scripts/build-home-map.py`). Hovering a
  class colors it and names it. `MapBanner.vue` shows a grey strip of the same
  map behind the top of every doc page. Both take the map's colors from
  `theme/lib/landCover.css`.
- A component keeps its own styles in its `<style>` block; `styles/` holds
  the rest (see above). `config.mjs` adds the `model-page`
  class to model pages, which widens the content column for the graph viewer.
- `Card.vue` is a card linking to a page, in a `CardGrid.vue`, on the
  Models, Benchmarks and Tutorials pages:
  `<Card href="./<page>/" title="...">description<template #badges><Badge ... /></template></Card>`.
  Keep `href` relative; other attributes (the `data-*` that
  `ModelFilter.vue` filters on) land on the card's link.
- `FeatureCard.vue` is a card of the home page (`index.md.j2`): an image
  beside its text, or a map or chart.
- `ChartSelect.vue` is the menu of the charts (`BenchmarkBars.vue`,
  `BenchmarkScatter.vue`).
- `PageKicker.vue` shows the page's type (Tutorial, Guide, Model,
  Benchmark, Benchmark result) above its h1, so the h1 is only the page's
  name. `config.mjs` sets it by path as the `kicker` frontmatter.
- `TutorialFigure.vue` shows a figure a tutorial's code displayed, as
  `<TutorialFigure src="figure_1.png" alt="..." />`. It binds the path
  (`figures/<src>`, relative to the page) instead of writing it into the
  template, so the build does not import it, and hides a figure that is not
  published yet.

### Tutorials

A tutorial is a minimal example to learn from: one task, one model, code a
reader runs from top to bottom. To add one:

1. Create `guide/tutorials/<id>/index.md.j2`. Start with `# <title>` (the
   site shows "Tutorial" above it), then the badges in the same `<div>` as on a model
   page, e.g. the benchmark type (`Binary classification`), the extent
   (`One area`) and the language (`Python`). Give every code block its own
   section with a heading, and keep the text short.
2. Write the code so a reader can run it as shown:
   - one `sh` block with `pip install …`: the test installs exactly these
     packages, so pin what must match a runtime (e.g.
     `scikit-learn==1.7.2` for `py311-sklearn`);
   - files the reader saves (e.g. a `udf.py`) live in the tutorial's
     directory and are shown with `<<< ./udf.py{python}`;
   - the `python` blocks run in order as one session;
   - a `python` block that only redefines functions of an included file
     (e.g. a new `make_classifier()`) is a variant: the reader swaps it in
     and runs the session again;
   - data the code reads (e.g. `towers.geojson`) lives in the tutorial's
     directory, built by a script in `scripts/`; it is served next to the
     page;
   - URLs come from <code v-pre>{{ files_url }}</code> (process graphs and
     runtimes) and <code v-pre>{{ site_url }}</code> (pages, benchmark
     labels and tutorial data), never a hardcoded `main`;
   - show results with `plt.show()`, and embed them below their block with
     `<TutorialFigure src="figure_<n>.png" alt="..." />`, numbered in the
     order they are shown: the page's code first, then each variant.
3. A tutorial built on a benchmark can show its labels with
   <code v-pre>&lt;BenchmarkMap data="{{ benchmark_maps.&lt;benchmark id&gt;.data }}" /&gt;</code>;
   one with its own data passes the map's settings inline, as
   `guide/tutorials/fluxtowers/index.md.j2` does.
4. Add a card for it to `guide/tutorials/index.md`.
5. Run it on CDSE and preview its figures:

   ```sh
   OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
       uv run scripts/test-tutorials.py --tutorial <id> --output-dir tutorials-output
   npm run dev    # reads tutorials-output/ while there is no tutorial-figures branch
   ```

   `--dry-run` prints the files and code each run would use without
   submitting anything.

The `_tutorials` module of `full` runs every tutorial this way, for a
release, where a failing tutorial blocks the Zenodo upload, or by hand. When
a CDSE job fails, it prints all of the job's logs and runs the tutorial once
more (`--attempts`), since CDSE fails jobs now and then before they start. It
commits the figures to the orphan `tutorial-figures` branch, which
`prepare-docs.mjs` copies next to each page as `figures/figure_<n>.png`.

Pitfalls when chaining a model's process in openEO:

- Every model graph ends in `save_result`, so a job also writes the
  embeddings. Download the asset you need by name, e.g.
  `job.get_results().get_asset("timeseries.csv")`.
- The frozen-embedding graphs carry their trigger collection's date, not the
  requested year: reduce `t` before `aggregate_spatial`, or the table comes
  back empty.
- openEO loads only the data around the geometries of `aggregate_spatial`.
  If a UDF before it needs other areas (e.g. training parcels), aggregate
  over those too.

## Releases

Two publication targets share one layout, selected by a base URL:

| Target | Base URL | Contents |
| --- | --- | --- |
| Staging (`fast`) | `https://danlooo.github.io/fair-geo-fm/main` | docs site, process graphs, runtime archives, STAC catalog, `CITATION.cff` files |
| Release (`full`) | `https://zenodo.org/records/<record-id>/files` | process graphs, UDFs, model READMEs and `CITATION.cff` files, runtime archives, STAC catalog, full source archive |

The staging target is redeployed by every push to the default branch, in the
same `fast` run that validates it, and only when every validation job passed,
so a broken process graph or archive is never deployed. Staging URLs are
**overwritten on every deployment** and are only for checking a change before a
release.

### Build and publish

Two workflows have triggers; the others are modules (reusable workflows,
named with a leading `_`) that they call.

- `fast` runs on every push, pull request and `workflow_dispatch`, without
  CDSE credentials. Its `_build` module pins the commit, runs the unit tests
  in `tests/` and renders each `models/*/process_graph.json.j2` with its
  `udf.py` and `config.json` and fails on an invalid template, an invalid
  `config.json` or a runtime reference that does not match `runtimes/`; it
  renders each model page from the shared `models/model.md.j2` as well, so a
  broken template fails before the docs or release pipeline sees it. It also
  builds the STAC catalog into a temporary directory, so an invalid
  `stac.json` or missing weights URL fails the build, and validates every
  model's `CITATION.cff`. It also builds each `runtimes/*/requirements.txt`
  into a deterministic `dependencies.zip`, smoke-tests the imports on the
  pinned Python version, writes `checksums.sha256`, and uploads all of it as
  the `dependency-archives` artifact (30 days). Unchanged archives are
  restored from a cache keyed on the requirements files instead of rebuilt. A
  `model-weights` job exports the archives named by `weights_archive`
  (currently the TerraMind, Prithvi-EO-2.0 and TESSERA v2 ONNX encoders),
  caches each one under a key of what its export reads (its script, vendored
  module, Hugging Face revision and the export pins), so a change to one model
  re-exports only that one, and uploads them as the `model-weights` artifact; a release
  rebuilds the same archives from the released tag before uploading.
  On the default branch, `fast` then deploys the documentation site to
  GitHub Pages with its `_site` module: it builds `main` from the commit
  `_build` pinned, with that run's runtime and model archives,
  unpacks every release's frozen `site.tar.gz` and assembles the site (see
  [Documentation site](#documentation-site)). Superseded pull request and
  branch runs are cancelled; on the default branch a running deployment
  finishes and only the newest waiting run follows it.
- `full` runs everything that needs CDSE, plus the coverage maps and the
  release, in an order that keeps the shared CDSE account from being
  overloaded: the examples (`_test`) first; then the tutorials (`_tutorials`,
  only when the examples passed) and the benchmark (`_benchmark`, also when
  they failed, so one run reports every failure); then the previews
  (`_previews`) after the benchmark. The coverage maps (`_coverage`) need no
  CDSE and run right away. For a release, the Zenodo upload and the release's
  site follow (below). Each module that commits to its orphan results branch
  reports whether the branch changed, and `full` then runs `_build` and
  `_site` for the default branch's head **once**, so the site shows the new
  results. Every deployment, from either workflow, waits for a running one
  (concurrency group `pages`).
  It has three triggers:
  - a published GitHub release runs every suite for the tag and then the
    Zenodo upload; the examples and tutorials must pass, and so must the
    benchmark, so a model that fails on any benchmark blocks the release. The
    previews and coverage maps never block it.
  - `workflow_dispatch` runs the suites ticked in its form for any `ref`, for
    `models` and `benchmarks` (empty means all), e.g. to test a branch
    before a release or to benchmark and preview one new model. `publish`
    (`auto` by default) commits the results only for the default branch and
    tags; `always` and `never` override it. `zenodo` (`none`, `dry-run` or
    `publish`) re-runs a release for a tag, see
    [Publishing a release](#publishing-a-release).
  - a weekly schedule rebuilds the coverage maps only, because the products'
    tile indexes change without a release of this repository.
- `_test` runs the documented openEO example of every model against CDSE
  (`scripts/test-models.py`). Further jobs run the usage examples that
  `models/model.md.j2` documents for the Web editor, Python and R clients,
  extracted from the rendered model page, so a broken copy-paste example is
  caught too (AlphaEarth is the representative model), and likewise the
  Benchmarks page and guide examples, one job per suite and client. With
  `--client`, the same script runs those examples locally. Every test job
  collects the CDSE job's identity and time, credits, CPU and memory
  (`--stats-file`), and a final job merges them into the `job-statistics`
  artifact (`cdse_job_id`, `github_actions_job_id`, `job_name`, `subjob_name`,
  `job_time`, `cdse_time`, `used_credits`, `used_cpu`, `used_ram` and their
  units). `job_name` is the test group (`model` or `client`) and `subjob_name`
  the model directory or client within it, so each column holds one fact. The
  workflow does not delete that artifact; retention follows the repository
  setting. See [openEO credentials](#openeo-credentials-for-the-test-workflow).
- `_benchmark` scores every model's embeddings on every labeled benchmark
  (see [Benchmarks](#benchmarks)).

`scripts/build-process-graph.py` and `scripts/publish-release.py` share
`scripts/process_graphs.py` (template rendering, graph and runtime validation),
`scripts/model_config.py` (reading and validating `config.json`),
`scripts/urls.py` (publication URLs) and `scripts/model_page.py` (model pages),
so the build and the release render graphs the same way.
After adding a model, check it locally with
`uv run scripts/build-process-graph.py models/<model>` (staging base URL) and
preview the site with `npm run dev`; both render from the working tree.

Releases are never automatic. A maintainer creates a GitHub release by hand,
which is the release decision, and the `full` workflow archives the
tag on Zenodo. It refuses to guess URLs: it opens a new version of the
project's concept record (the `doi` of the root `CITATION.cff`) through
Zenodo's InvenioRDM API, with the title, abstract, authors, license and
keywords of that file (see [Citation metadata](#citation-metadata)), reserves the version DOI first, renders every process graph
against the version's file URL, uploads the graphs, the runtime archives and a
source archive of the released commit, and publishes the version last. Every
release therefore adds a version to the same root record; the concept DOI
always resolves to the latest version. If Zenodo reports that concept record as
deleted (HTTP 410), the script starts a new root record and reports its concept
DOI; set it as `doi` in `CITATION.cff` and in the files
`build-citation.py --check` then reports. Each
model contributes its rendered `process_graph.json`, `udf.py`, `README.md` and
`CITATION.cff`; after publishing, the workflow also attaches the same
`CITATION.cff` files to the GitHub release as `<model>.cff` (see
[Citation metadata](#citation-metadata));
the UDF is also embedded in the graph, and `config.json` / `stac.json` stay in
the source archive. The README's code samples link to the
record's own graph while its documentation link points at the versioned Pages
site. The record also carries the generated STAC catalog under `stac/`, whose
asset URLs point at the record's own files. The resulting record has many files
under custom paths —

    https://zenodo.org/records/<record-id>/files/models/tessera_v2/process_graph.json
    https://zenodo.org/records/<record-id>/files/models/tessera_v2/udf.py
    https://zenodo.org/records/<record-id>/files/models/tessera_v2/README.md
    https://zenodo.org/records/<record-id>/files/runtimes/py311-onnx.zip
    https://zenodo.org/records/<record-id>/files/weights/terramind_v1_tiny.zip
    https://zenodo.org/records/<record-id>/files/weights/prithvi_eo_v2.zip
    https://zenodo.org/records/<record-id>/files/weights/tessera_v2.zip
    https://zenodo.org/records/<record-id>/files/stac/catalog.json
    https://zenodo.org/records/<record-id>/files/danlooo/fair-geo-fm-v0.2.zip

Inside the uploaded catalog, STAC document links (`self`, `root`, `child`,
`item`, `collection`) are absolute URLs on the API's `/content` route instead,

    https://zenodo.org/api/records/<record-id>/files/stac/catalog.json/content

because Zenodo's plain file route sends no `Access-Control-Allow-Origin`
header and browser-based clients such as STAC Browser cannot read it. Asset
URLs continue to use the plain record file route.

The DOI (`https://doi.org/<doi>`) is the citable identifier of the record but
does not serve individual files: `doi.org` treats any suffix as part of the DOI
and returns 404. Link files through the record URL instead.

— so Zenodo's automatic GitHub integration cannot be used; it archives one
repository snapshot under its own paths and cannot add the rendered graphs.
The source archive is exported with `git archive` from the released tag and
uploaded under the path the GitHub integration would have used, so the record
is self-contained. The workflow talks to the Zenodo REST API
(<https://developers.zenodo.org/>) through `scripts/publish-release.py`,
which stages the files; the API client is `scripts/zenodo.py`.

### Benchmarks

`scripts/benchmark.py` demonstrates the whole modelling in openEO. For every
model (and a Sentinel-2 L2A baseline of quarterly medians) it submits one CDSE
batch job, all in parallel, over the area in `benchmarks/<id>/config.json`:

1. the model's process graph, rendered as in `test-models.py`, with the
   benchmark's area and year;
2. `resample_spatial` to the area's UTM grid, keeping the model's resolution;
3. `apply_neighborhood` with the classifier UDF `benchmarks/udf.py`, in one
   window covering the whole area so a single call sees every labeled parcel.
   The UDF imports scikit-learn from the `py311-sklearn` runtime (added to the
   job's `udf-dependency-archives` as `#sklearn_deps`), averages the embedding
   over each parcel of `benchmarks/<id>/labels.geojson`, and runs the same linear
   probe for every source: median imputation, standardization and a
   class-balanced L2 logistic regression (binary classification) or an L2
   (ridge) linear regression (regression). It cross-validates the probe over
   spatial blocks, training on only `train_fraction` of each fold's training
   parcels, drawn per class or per quantile bin of the target, and repeats
   that `label_draws` times with different draws (the same for every source)
   because one draw of so few labels is noisy;
4. `save_result` of, per task, a probability (or prediction) map from a model
   fitted on all parcels and one band per draw with each parcel's out-of-fold
   prediction.

The script reads the out-of-fold bands at the parcels and reports, as the
mean and standard deviation over the draws, accuracy, sensitivity,
specificity, balanced accuracy and ROC AUC for a binary classification, or
RMSE, R², Spearman's ρ and Pearson's r for a regression, plus each job's CDSE
usage. "Parcels" in the code are any labeled polygons: crop parcels in
`grasslands_nl`, grid cells in `rotterdam_buildings_binary_classification`.
The config's `type` is `binary_classification` or `regression`; the site
shows it as a badge on the benchmark's pages and filters the overview chart
by it. The config names the column of `labels.geojson` that holds the class
or target (`label_field`, e.g. `gewascode`, `height_class` or `height_m`) and
how the methods describe the polygons (`samples`, e.g. `"agricultural
parcels"`). A binary classification's `tasks` are binary splits of the
polygons by that column: `positive_values` and optionally `negative_values`
(without them, every other polygon is negative), with `positive_class` and
`negative_class` naming them. A regression's tasks take the column's numeric
value as their target, with an optional `unit` (e.g. `"m"`) for the RMSE and
the map. A renamed benchmark lists its earlier ids in `former_ids`, so the
site keeps showing its earlier runs. Adding a task only needs values;
changing the area needs new labels and must keep it inside one
`apply_neighborhood` window (the UDF fails if it sees only part of the
polygons). Every labeled polygon is inlined into the published classifier
process, so keep their number to a few thousand.

The run is sized for about 20 minutes and well under a hundred credits, so a
weekly run fits a 10,000-credit monthly quota. Check `total_credits` in the
results and shrink `spatial_extent` if a run costs more.

- A model that cannot run on a benchmark, e.g. because its precomputed
  embeddings do not cover the area or year, is listed in the benchmark's
  `skip_models` (model id to reason). `benchmark.py`, `test-models.py
  --benchmark` and the site then leave that model out of that benchmark
  instead of failing.
- `benchmarks/<id>/labels.geojson` is committed. It is built once by
  `uv run scripts/build-benchmark-labels.py <id>`, which reads only the task
  area from the remote source over HTTP range requests. `label_source.type`
  selects the builder: `brp` extracts crop parcels from the Dutch crop
  register (`categories`, `interior_buffer_m`, `min_area_ha`); `3dbag` labels
  a `grid_size_m` grid from 3D BAG building heights (`height_field`,
  `ground_field`, `min_built_fraction`, and for a classification
  `high_rise_min_m` and `low_rise_max_m`);
  `treesatai` takes the 60 m forest patches of the TreeSatAI archive (a
  GEO-Bench-2 dataset) by leaf type of their main genus (`label_years`,
  `min_purity`), keeping the purest of overlapping patches;
  `dynamic_earthnet` labels a grid of one DynamicEarthNet area by its majority
  land cover over the months of `label_years`, and `burn_scars` a grid of one
  HLS Burn Scars sample as burned or unburned (both read only the label
  GeoTIFFs of the GEO-Bench-2 `.tortilla` files, over HTTP range requests);
  `rpg` reads French crop parcels from the IGN WFS like `brp`;
  `metsakeskus` averages the 16 m forest resource grid of the Finnish Forest
  Centre (WFS `label_source.wfs`) over `grid_size_m` blocks (`value_field`,
  stem volume by default), keeping only blocks whose cells all have a value;
  `ai4smallfarms` labels a `grid_size_m` grid inside one AI4SmallFarms tile
  (`label_source.tile_id`) as `field` or `other` by its share covered by the
  tile's hand-digitized field polygons (`min_field`, `max_field`; gaps
  between fields up to twice `close_gaps_m` wide count as field), read from
  the versioned DANS dataset; `fr_mesh20m` averages a Japanese prefecture's
  20 m forest resource mesh (airborne laser scanning, split along stand
  boundaries) by forest area over `grid_size_m` blocks (`value_field`, stem
  volume `ha材積` by default), keeping blocks at least `min_forest_fraction`
  forest, from map sheet 7z archives checked against their `sha256`.
  Rerun it after changing the area, filters or thresholds in `config.json`.
- The workflow commits `results/<run-id>.json` to the orphan
  `benchmark-results` branch, and `full` then redeploys the site.
  On the default branch, `full` skips a benchmark whose newest result was
  computed from the same inputs (`run.inputs`, one fingerprint per source);
  otherwise only its changed sources get a new CDSE job and every source is
  rescored. Start `full` with `force` to rerun everything.
  `prepare-docs.mjs` renders those runs into the benchmark pages:
  - `/benchmarks/` (`benchmarks/index.md.j2`): what the benchmarks measure,
    the run they come from, described once (`benchmarks/run.md.j2`, since all
    benchmarks run together for one ref), the comparison of all benchmarks
    and one card per benchmark linking to its page (its description without
    links).
  - `/benchmarks/<benchmark id>/` (`benchmarks/benchmark.md.j2`): the
    benchmark's tasks, its results (`benchmarks/results.md.j2`), methods (`benchmarks/methods.md.j2`), a list of its
    model pages and links to GEO-Bench-2 (when its description or
    `label_source` names it) and to the `label_source` `url`.
  - `/benchmarks/<benchmark id>/<model>/` (`benchmarks/model.md.j2`): buttons
    to the model's and the benchmark's pages, the model's results next to the baseline (again from `results.md.j2`) and how
    to run the classifier with it. Model pages under `/models/` are not
    changed by the benchmarks.

  Each benchmark has its own directory `benchmarks/<id>/` (`config.json`,
  `labels.geojson` and the rendered `process_graph.json`). The directory name
  is the benchmark id; `config.json` must not carry an `id`; the templates, `udf.py` and `process_graph.json.j2`
  in `benchmarks/` are shared, and so is the evaluation protocol,
  `benchmarks/protocol.json`: spatial blocks (`block_size_m`), `folds`,
  `train_fraction`, `label_draws`, `seed` and the probe's inner
  cross-validation (`probe`). A `config.json` key overrides it; each result
  records the values it ran with. Each run records its `benchmark.id`; runs from
  before that are assigned to the first benchmark.
  Each result records its trigger: a manual run
  (`workflow_dispatch`) appears on `main` only, a run started by a published
  release appears on that release's pages, with earlier releases' runs as
  history. Set `DOCS_BENCHMARK_RESULTS_DIR` to a directory of result files to
  preview a local run with `npm run dev`.
- Run it locally with the credentials of the test workflow, one benchmark at
  a time: `uv run scripts/benchmark.py --benchmark <id> --output-dir
  benchmark-output/<id>` (the workflow runs every benchmark the same way,
  as one job per benchmark, one at a time, then publishes all
  results in one commit). `--model`
  restricts the models, and `--reuse` re-scores the downloaded results without
  using credits. The UDF can also be called locally on an `xarray` cube with
  scikit-learn installed, as `apply_neighborhood` would call it.
- The CDSE jobs stay on the account, titled
  `ci_benchmark_<benchmark id>_<source>`: after a run, `benchmark.py` deletes
  all but the newest three per title (`--keep-runs`; `--keep-jobs` deletes
  none). Their metadata keeps what `results.json` leaves out, such as
  `usage.max_executor_memory` (peak memory of the busiest executor) and
  `usage.memory_requested`, and their logs, for later analyses of memory and
  credits.

#### The classifier process

Steps 2 and 3 are a published openEO process of their own,
`<benchmark id>_classifier` (e.g. `grasslands_nl_classifier`), or
`<benchmark id>_regressor` for a regression, rendered by
`uv run scripts/build-benchmark-classifier.py` from
`benchmarks/process_graph.json.j2` with the UDF and the labeled parcels
inlined and the `py311-sklearn` runtime in its `default_job_options`. It is
published at `<base>/benchmarks/<benchmark id>/process_graph.json` next to the
model graphs (staging and Zenodo), rendered locally to the git-ignored file at
the same path. The benchmark renders the same template with
`evaluate` set in the UDF context; the published process leaves it unset, so
it trains on every labeled parcel and returns only `<task>_probability` (or
`<task>_prediction` for a regression), with no out-of-fold bands and no
metrics.

The "Run the classifier" ("Run the regressor") section of each model's benchmark page
(`/benchmarks/<benchmark id>/<model>/`) has Web editor, Python and R tabs
rendered from `benchmarks/usage.md.j2`: the model's embedding process as one namespaced node,
the classifier process as another, and `save_result`. The R client cannot use
namespaced nodes (Open-EO/openeo-r-client#143), so its tab inlines both
definitions as the model page does. Below the tabs, the model's graph
is shown with the ModelBuilder: the embedding process as one namespaced node,
the classifier's nodes with `data` bound to it, and `save_result`.
`prepare-docs.mjs` writes it per version to
`<version>/benchmarks/<benchmark id>/<model>/process_graph.json`
(`writeBenchmarkGraphs`), and `<version>/benchmarks/<benchmark id>/classifier-udf.py`,
the UDF taken from that version's classifier
process, which the viewer offers as a download.

- CDSE merges the `default_job_options` of namespaced processes but keeps one
  value per option, so the model's `udf-dependency-archives` list and the
  classifier's are not combined. Every tab passes the combined list
  explicitly, and the classifier's `python-memory`, which wins over the
  model's (sized for creating the embeddings, see [Job options](#job-options)):
  exactly the options `benchmark.py` submits (`merge_job_options` in
  `scripts/benchmark_classifier.py`).
- Synchronous processing does not load `udf-dependency-archives`, so the R tab
  runs a batch job, like the model page's R tab. A batch job also passes CDSE's
  firewall, which rejects some synchronous requests carrying an inlined UDF
  (HTTP 403, "rejected due to a violation").
- Each tab's archive list is read from the model's rendered graph
  (`model_archives` in `scripts/benchmark_classifier.py`).
- The `_test` module runs all three tabs for TESSERA v1
  (`test-models.py --model tessera_v1 --benchmark --client ...`); the
  benchmark itself already runs every model through the same classifier.

### openEO credentials for the test workflow

The `_test` module of `full` runs each model's documented example on the
Copernicus Data Space Ecosystem (CDSE) before a release may be uploaded. It uses the
OIDC client credentials flow, the only non-interactive option on CDSE (HTTP
Basic is not offered, and a refresh token would tie releases to a person).

1. Create an OAuth client in the Sentinel Hub dashboard under
   <https://shapps.dataspace.copernicus.eu/dashboard/#/account/settings>. Its
   client id and secret also work for openEO. For a project-owned identity,
   request a service account through the
   [CDSE help center](https://helpcenter.dataspace.copernicus.eu/hc/en-gb/requests/new)
   instead; its jobs and processing credits are separate from a personal
   account.
2. Add the repository secrets **`OPENEO_AUTH_CLIENT_ID`** and
   **`OPENEO_AUTH_CLIENT_SECRET`** (Settings → Secrets and variables → Actions).
   Keep them repository-level: the `test` job does not use the protected
   `release` environment.
3. Optionally set the repository variable **`OPENEO_AUTH_PROVIDER_ID`**; CDSE
   is the only provider, so it can stay unset.

To reproduce a CI run locally:

```sh
OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \
    uv run scripts/test-models.py --model tessera_v1 --keep-jobs
```

The script submits each graph inline, because a draft Zenodo record is private
and its files cannot be fetched by the CDSE back-end. `--base-url` therefore
only selects the public runtime archive (`/main` on Pages by default); the
build workflow already checks that the released tag's archive imports.

`--client web|python|r` instead runs the usage examples the model page
documents, read from the page rendered by `models/model.md.j2`. These examples
resolve the graph through its published URL, so they need a public target:
the workflow uses the staging site (`/main`), where the released tag's files
must already be deployed. The only source-level adaptation is authentication:
the Python example's `authenticate_oidc()` picks up the client-credentials
flow from `OPENEO_AUTH_METHOD`, and the R example's interactive `login()` is
replaced with `login(config = list(grant_type = "client_credentials", ...))`.
Everything else runs as written. The R client needs `Rscript` and the
`openeo` and `jsonlite` packages; the workflow installs them with
`r-lib/actions/setup-r-dependencies`, which caches the package library.

### Zenodo credentials

Do not enable Zenodo's GitHub integration (the repository switch at
<https://zenodo.org/account/settings/github/>) or add a Zenodo GitHub Action.
This repository needs the custom release in `full.yml` and
`scripts/publish-release.py` described in [Releases](#releases); the
integration would archive every release a second time, as a bare source
snapshot under a separate record, from the same `CITATION.cff`.

Add the repository secret **`ZENODO_ACCESS_TOKEN`** (Settings → Secrets and
variables → Actions). Create it at <https://zenodo.org/account/settings/applications/>
with the `deposit:write` and `deposit:actions` scopes. The optional repository
variable **`ZENODO_API_URL`** overrides the API base; set it to
`https://sandbox.zenodo.org/api` to rehearse against the Zenodo sandbox. When
rehearsing against the sandbox, also set **`ZENODO_CONCEPT_DOI`** to the
sandbox concept record's DOI; without it the concept DOI in `CITATION.cff` is
used.

### Publishing a release

```sh
# 1. tag and create the GitHub release (the release decision)
gh release create v0.2 --generate-notes

# 2. rehearse: reserve a DOI, render and upload, then delete the draft
gh workflow run full.yml -f ref=v0.2 -f zenodo=dry-run \
  -F benchmark=false -F previews=false -F coverage=false

# 3. publish for real, or let the `release: published` event do it
gh workflow run full.yml -f ref=v0.2 -f zenodo=publish
```

- Creating the release normally triggers the workflow automatically. The
  `workflow_dispatch` form is for retries and rehearsals.
- Before the upload, `_test` runs every model's documented example and
  `_tutorials` every tutorial for the tag. If one fails, the Zenodo job is
  skipped and no draft is created. A dispatched run needs both suites ticked;
  the benchmark is optional there, for a failure unrelated to the release.
- The Zenodo job waits for approval by the protected `release` environment.
- `zenodo` defaults to `none` for `workflow_dispatch`; `dry-run` reserves a DOI,
  renders and uploads every file, writes the planned URLs to the run summary,
  and deletes the draft, and with `publish` on `auto` leaves the results
  branches alone. `ZENODO_API_URL` can point at the sandbox.
- Creating a new GitHub release adds a new version to the same Zenodo concept
  record and gives that version its own DOI. The concept DOI (`doi` in
  `CITATION.cff`) always resolves to the latest version. Re-running a
  failed upload against the same draft should use `--deposition-id` (the draft
  id is printed and written to the run summary); re-running a release that was
  already published is refused, because its version is already the latest.
- Documentation is versioned by git ref. The site root redirects to the newest
  `v*` tag, which is the current version; `main` and every older tag are
  published under `/<ref>/` and listed in the version switcher. Every page that
  is not the current release shows a notice above its heading: older tags an
  outdated-version banner and branches an unreleased-preview banner. Both link
  to the same page in the current version, or to its home page when the page
  does not exist there (`docs/.vitepress/theme/components/layout/VersionBanner.vue`).
- A released tag's model page links to that tag's Zenodo version record and shows
  that version's DOI; a branch page (`main`) has no DOI, so it carries no release
  header at all. The docs build resolves the version records and DOIs from the
  concept record through the Zenodo API and falls back to the staging base and
  the concept DOI if that lookup fails.
- Once the Zenodo record is published, `full` freezes the tag's pages against
  the new version record and DOI as `site.tar.gz`, and deploys the site (after
  its other modules have finished) so the version goes live. A rehearsal
  (`dry-run`) freezes no site, because the draft is deleted.
- The staging process graph is served at the fixed `/main/models/<model>/`
  path on Pages. `prepare-docs.mjs` copies the rendered default-branch graph
  there, because a ref worktree never contains the git-ignored build output.
- The model page header follows the release automatically. Quoting the
  runtime sha256 in the model README is a manual step: `checksums.sha256` is a
  CI artifact, not part of the site or the published record.
  `scripts/build-process-graph.py --check` enforces that a present
  `process_graph.json` matches the template and that its archive URL ends with
  `runtimes/<runtime>.zip#feature_deps`. It cannot compare against a committed
  file, because the generated graph is git-ignored: in a fresh checkout it only
  validates the render.
