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

## FAIR principles

Models are described by [STAC](https://stacspec.org) Items so they can be
discovered and processed without reading this site.
Each release is archived on [Zenodo](https://doi.org/10.5281/zenodo.24275707)
under a DOI, which keeps it citable and independent of this website.

## Learn more

- [Browse models](/models/) for the available models and their parameters.
- <StacCatalogLink label="STAC catalog" /> · <StacCatalogLink label="open in STAC Browser" browser /> for machine-readable metadata.
- <ZenodoLink label="Zenodo release" /> for the archived version and its DOI.
- [Contributing](/contributing) for model, runtime, and release conventions.
- [NFDI4Earth](https://nfdi4earth.de) for the project context.
