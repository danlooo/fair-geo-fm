# Baseline Sentinel 2

Not a foundation model: the reference every model is compared with on the
[benchmarks](/benchmarks/). Its features are 40 per pixel on a 10 m grid: the
per-pixel median of each of ten Sentinel-2 L2A bands (B02 to B08, B8A, B11 and
B12) in each quarter of the benchmark's year.

The source is the `SENTINEL2_L2A` collection of the Copernicus Data Space
Ecosystem openEO back-end, scenes with at most 80% cloud cover. Before the
median, observations the scene classification (SCL) marks as no data,
saturated, cloud shadow, cloud (medium or high probability), thin cirrus or
snow are masked. It is a plain median of what remains, not a cloud-free
mosaic: clouds the SCL misses stay in, and a pixel without any unmasked
observation in a quarter has no value for it (filled by the classifier's
median imputation).
