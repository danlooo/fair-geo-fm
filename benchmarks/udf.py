"""openEO UDF: train and evaluate a logistic regression on embeddings.

The benchmark's classifier process (``benchmarks/process_graph.json.j2``)
runs this UDF after any model's embedding process (or the Sentinel-2
baseline): the cube is resampled to the benchmark's UTM grid and passed to
``apply_neighborhood`` with a window larger than the benchmark area, so one
call sees every labeled parcel. scikit-learn comes from the ``py311-sklearn``
runtime archive, extracted to ``sklearn_deps``; numpy, scipy, xarray and
rasterio come from the UDF sandbox.

For every task in the context the UDF

1. rasterizes the task's parcels (given in the cube's CRS) onto the window and
   averages the embedding over each parcel's pixels;
2. only when the context sets ``evaluate``: runs the spatial-block
   cross-validation ``label_draws`` times, each time training on a random
   ``train_fraction`` of every fold's training parcels, and writes the
   out-of-fold probability of each parcel into one band per draw;
3. fits the classifier on all of the task's parcels and predicts every pixel,
   which gives a probability map of the positive class.

Output bands, per task: ``<task>_probability``, plus ``<task>_oof_<draw>``
when evaluating. The out-of-fold bands are NaN outside the task's parcels;
``scripts/benchmark.py`` sets ``evaluate`` and reads them at the parcels to
compute its metrics, so the whole modelling runs in openEO. The published
classifier process does not evaluate: users get only the classification.

The classifier is a linear probe, the same for every source: median
imputation, standardization and a class-balanced L2 logistic regression whose
regularization strength is chosen by an inner cross-validation.

Do not add ``from __future__ import annotations``: openEO finds
``apply_datacube`` by comparing its evaluated annotations with
``XarrayDataCube`` (see the Prithvi UDF).
"""
import sys
from pathlib import Path

# scikit-learn comes from the py311-sklearn runtime archive.
if Path("sklearn_deps").is_dir():
    sys.path.insert(0, "sklearn_deps")

import numpy as np
import rasterio.features
import xarray as xr
from affine import Affine
from openeo.metadata import CubeMetadata
from openeo.udf import XarrayDataCube
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegressionCV
from sklearn.model_selection import GroupKFold, StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# Pixels predicted per batch for the probability map, to bound memory.
PREDICT_BATCH = 65536


def evaluating(context: dict) -> bool:
    return bool(context.get("evaluate", False))


def band_names(context: dict) -> list:
    names = []
    for task in context["tasks"]:
        names.append(f"{task['id']}_probability")
        if evaluating(context):
            draws = int(context["label_draws"])
            names += [f"{task['id']}_oof_{draw:02d}" for draw in range(draws)]
    return names


def apply_metadata(metadata: CubeMetadata, context: dict) -> CubeMetadata:
    return metadata.rename_labels(dimension="bands", target=band_names(context))


# --- Pixels to parcel features ---------------------------------------------


def pixel_features(array: xr.DataArray) -> np.ndarray:
    """``[feature, y, x]``: every band (and time step, if any) is a feature."""
    extra = [dim for dim in array.dims if dim not in ("bands", "y", "x")]
    stacked = array.transpose(*extra, "bands", "y", "x").values
    return stacked.reshape(-1, array.sizes["y"], array.sizes["x"]).astype(np.float64)


def grid_transform(array: xr.DataArray) -> Affine:
    """Affine transform from the pixel-center coordinates of the window."""
    x = array.coords["x"].values
    y = array.coords["y"].values
    dx = float(x[1] - x[0])
    dy = float(y[1] - y[0])
    return Affine(dx, 0.0, float(x[0]) - dx / 2, 0.0, dy, float(y[0]) - dy / 2)


def parcel_pixels(parcels: list, shape: tuple, transform: Affine) -> np.ndarray:
    """Parcel index + 1 for every pixel whose center lies in a parcel, else 0.

    A parcel too small to hold a pixel center (e.g. on a 30 m grid) takes the
    pixel under its representative point instead.
    """
    ids = rasterio.features.rasterize(
        ((parcel["geometry"], index + 1) for index, parcel in enumerate(parcels)),
        out_shape=shape,
        transform=transform,
        fill=0,
        dtype="int32",
    )
    present = np.bincount(ids.ravel(), minlength=len(parcels) + 1)[1:] > 0
    inverse = ~transform
    for index in np.flatnonzero(~present):
        column, row = inverse * tuple(parcels[index]["point"])
        row, column = int(np.floor(row)), int(np.floor(column))
        if 0 <= row < shape[0] and 0 <= column < shape[1] and ids[row, column] == 0:
            ids[row, column] = index + 1
    return ids


def parcel_means(features: np.ndarray, ids: np.ndarray, count: int) -> np.ndarray:
    """Mean of every feature over each parcel's pixels, ``[parcel, feature]``."""
    flat_ids = ids.ravel()
    values = features.reshape(features.shape[0], -1)
    means = np.full((count, features.shape[0]), np.nan)
    pixel_counts = np.bincount(flat_ids, minlength=count + 1)[1:]
    for feature, row in enumerate(values):
        finite = np.isfinite(row)
        sums = np.bincount(flat_ids, weights=np.where(finite, row, 0.0), minlength=count + 1)[1:]
        counts = np.bincount(flat_ids, weights=finite.astype(float), minlength=count + 1)[1:]
        with np.errstate(invalid="ignore", divide="ignore"):
            means[:, feature] = np.where(counts > 0, sums / counts, np.nan)
    means[pixel_counts == 0] = np.nan
    return means


# --- Classifier -------------------------------------------------------------


def classifier(seed: int, inner_folds: int = 5):
    return make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegressionCV(
            Cs=np.logspace(-3, 2, 6),
            cv=StratifiedKFold(inner_folds, shuffle=True, random_state=seed),
            scoring="balanced_accuracy",
            class_weight="balanced",
            max_iter=5000,
        ),
    )


def fit(features: np.ndarray, y: np.ndarray, seed: int):
    smallest = int(np.bincount(y).min())
    return classifier(seed, inner_folds=max(2, min(5, smallest))).fit(features, y)


def subsample(indices: np.ndarray, y: np.ndarray, fraction: float, rng) -> np.ndarray:
    """A random ``fraction`` of the training parcels, drawn per class."""
    kept = []
    for label in np.unique(y[indices]):
        members = indices[y[indices] == label]
        count = min(len(members), max(2, round(len(members) * fraction)))
        kept.append(rng.choice(members, size=count, replace=False))
    return np.sort(np.concatenate(kept))


def out_of_fold(features, y, groups, folds, fraction, seed) -> np.ndarray:
    """Probability of the positive class for every parcel, predicted by the
    fold that held out its spatial block and trained on ``fraction`` of the
    other parcels. The same seed draws the same parcels for every source."""
    rng = np.random.default_rng(seed)
    probability = np.full(len(y), np.nan)
    for train, test in GroupKFold(n_splits=folds).split(features, y, groups):
        if fraction < 1:
            train = subsample(train, y, fraction, rng)
        model = fit(features[train], y[train], seed)
        probability[test] = model.predict_proba(features[test])[:, 1]
    return probability


def predict_pixels(model, features: np.ndarray) -> np.ndarray:
    pixels = features.reshape(features.shape[0], -1).T
    probability = np.full(pixels.shape[0], np.nan, dtype=np.float32)
    valid = np.isfinite(pixels).any(axis=1)
    rows = np.flatnonzero(valid)
    for start in range(0, len(rows), PREDICT_BATCH):
        batch = rows[start:start + PREDICT_BATCH]
        probability[batch] = model.predict_proba(pixels[batch])[:, 1]
    return probability.reshape(features.shape[1:])


# --- UDF entry point ---------------------------------------------------------


def apply_datacube(cube: XarrayDataCube, context: dict) -> XarrayDataCube:
    array = cube.get_array()
    features = pixel_features(array)
    shape = features.shape[1:]
    transform = grid_transform(array)
    parcels = context["parcels"]
    ids = parcel_pixels(parcels, shape, transform)
    means = parcel_means(features, ids, len(parcels))

    found = int(np.isfinite(means).any(axis=1).sum())
    draws = int(context["label_draws"]) if evaluating(context) else 0
    layers = []
    if found == 0:
        # A window outside the benchmark area: nothing to learn or predict.
        layers = [np.full(shape, np.nan, dtype=np.float32)] * len(band_names(context))
    else:
        if found < len(parcels):
            raise RuntimeError(
                f"the UDF window holds {found} of {len(parcels)} parcels; the "
                "apply_neighborhood size must cover the whole benchmark area"
            )
        for task in context["tasks"]:
            labels = task["labels"]
            members = np.array(
                [index for index, parcel in enumerate(parcels) if parcel["id"] in labels]
            )
            y = np.array([labels[parcels[index]["id"]] for index in members], dtype=int)
            task_features = means[members]
            seed = int(context["seed"])

            model = fit(task_features, y, seed)
            layers.append(predict_pixels(model, features))
            if draws:
                groups = np.array([parcels[index]["block"] for index in members])
            for draw in range(draws):
                probability = out_of_fold(
                    task_features,
                    y,
                    groups,
                    int(context["folds"]),
                    float(context["train_fraction"]),
                    seed + draw,
                )
                # Paint each parcel's out-of-fold probability onto its pixels.
                lookup = np.full(len(parcels) + 1, np.nan, dtype=np.float32)
                lookup[members + 1] = probability
                layers.append(lookup[ids])

    data = np.stack(layers).astype(np.float32)
    dims = ["bands", "y", "x"]
    coords = {"bands": band_names(context), "y": array.coords["y"], "x": array.coords["x"]}
    if "t" in array.dims:
        # Keep the cube's (single) time step so the dimensions match the input.
        data = data[np.newaxis]
        dims = ["t", *dims]
        coords["t"] = array.coords["t"].values[:1]
    return XarrayDataCube(xr.DataArray(data, dims=dims, coords=coords))
