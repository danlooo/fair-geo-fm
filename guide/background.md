# Background

## What are geospatial foundation models?

Foundation models are large neural networks pre-trained on broad data. Geospatial
ones learn from satellite imagery, radar, elevation and climate data.
Their main output is an embedding: a short list of numbers per pixel or area
(e.g. 64 or 128 values) summarizing vegetation, water, built-up land or
seasonality — far smaller than the source imagery.
Training is already done, so embeddings can be reused for land cover, crops,
habitats, change detection or disaster response, and are most valuable where
labelled data are scarce.
Models here are either frozen embeddings to download or model weights run
on demand; weights are cheaper to produce, frozen embeddings cheaper to use.
Both are usable as openEO processes from the Web Editor, Python or R.
Please note that embeddings are learned representations, not ground truth; validate results
before decisions.

## Why use geospatial foundation models?

Turning a color photo into grayscale keeps most of its content in a third of
the space. Embeddings do the same for Earth observation, only smarter: instead
of a fixed weighted sum, the model learns non-linear relations from data. It
condenses many bands from several satellites, optical and radar, into a few
values per pixel.

There is no need to engineer formulas like NDVI for every possible target,
such as land cover, crop types, forest or sealed surfaces: one embedding
serves them all, with a simple classifier on top.

Time and space are compressed independently: clouds and seasons are
summarized over the year, while spatial detail is kept, e.g. 10 m per pixel
in TESSERA.

In Jena, artificial turf and natural grass look alike in grayscale and RGB,
but not in embeddings:

![Sports fields in Jena: artificial turf and natural grass, classified from Sentinel-2 grayscale, RGB and AlphaEarth embeddings](/jena-artificial-turf.png)

<small>Jena 2024. A linear nearest-mean classifier on standardized features was used. Contains modified Copernicus Sentinel data; AlphaEarth Foundations; © OpenStreetMap contributors.</small>

## Why not use geospatial foundation models?

Models offered as weights run inside the openEO job, so creating their
embeddings takes about three to ten times the credits of loading Sentinel-2
imagery or frozen embeddings; see
[Choosing a model](./optimization.md#choosing-a-model).

A single embedding dimension has no physical meaning, unlike NDVI, so results
are harder to explain and always need labels to be linked to a target.

Embeddings are fixed summaries: an annual embedding such as AlphaEarth's hides
changes within the year, e.g. a harvest date, and the model sets the spatial
resolution.

Models learn what their training data show; regions, seasons or sensors that
were rare there may be represented poorly.

No model is best for every task; compare them in the
[benchmarks](/benchmarks/).

## FAIR principles

**Findable:** every model is described by a [STAC](https://stacspec.org)
Item with the machine learning model, processing and scientific extensions, so
it can be discovered and processed without reading this site. A `CITATION.cff`
per model feeds the [NFDI4Earth](https://nfdi4earth.de) Knowledge Hub.

**Accessible:** each release is archived on
[Zenodo](https://doi.org/10.5281/zenodo.24275707) under a DOI, which keeps it
citable and independent of this website.

**Interoperable:** every model is a single openEO process, usable from the Web
Editor, Python or R on any back-end that supports its runtime.

**Reusable:** process graphs, runtimes and weights are pinned to fixed
versions, so a published release always runs the same model, and each model
states its license and the paper to cite.

## Learn more

- [Browse models](/models/) for the available models and their parameters.
- <StacCatalogLink label="STAC catalog" /> · <StacCatalogLink label="open in STAC Browser" browser /> for machine-readable metadata.
- <ZenodoLink label="Zenodo release" /> for the archived version and its DOI.
- [Contributing](/contributing) for model, runtime, and release conventions.
- [NFDI4Earth](https://nfdi4earth.de) for the project context.
