"""openEO UDF: train and evaluate a linear probe on embeddings.

The benchmark's classifier process (``benchmarks/process_graph.json.j2``)
runs this UDF after any model's embedding process (or the Sentinel-2
baseline): the cube is resampled to the benchmark's UTM grid and passed to
``apply_neighborhood`` with a window larger than the benchmark area, so one
call sees every labeled parcel. scikit-learn comes from the ``py311-sklearn``
runtime archive, extracted to ``sklearn_deps``; numpy, scipy, xarray and
rasterio come from the UDF sandbox.

The context's ``type`` is the benchmark's: ``binary_classification`` (the
default), where each task labels its parcels 0 or 1, or ``regression``, where
each task gives every parcel a numeric target. For every task the UDF

1. rasterizes the task's parcels (given in the cube's CRS) onto the window and
   averages the embedding over each parcel's pixels;
2. only when the context sets ``evaluate``: runs the spatial-block
   cross-validation ``label_draws`` times, each time training on a random
   ``train_fraction`` of every fold's training parcels, and writes the
   out-of-fold prediction of each parcel into one band per draw;
3. fits the probe on all of the task's parcels and predicts every pixel,
   which gives a probability map of the positive class (classification) or a
   map of the predicted target (regression).

Output bands, per task: ``<task>_probability`` (classification) or
``<task>_prediction`` (regression), plus ``<task>_oof_<draw>`` when
evaluating. The out-of-fold bands are NaN outside the task's parcels;
``scripts/benchmark.py`` sets ``evaluate`` and reads them at the parcels to
compute its metrics, so the whole modelling runs in openEO. The published
process does not evaluate: users get only the map.

The probe is linear and the same for every source: median imputation,
standardization and either a class-balanced L2 logistic regression
(classification) or an L2 (ridge) linear regression (regression), whose
regularization strength is chosen by an inner cross-validation. The
context's ``probe`` holds its settings (``benchmarks/protocol.json``):
``inner_folds``, the grids ``logistic_C`` and ``ridge_alpha``, and
``logistic_max_iter``.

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
from sklearn.linear_model import LogisticRegressionCV, RidgeCV
from sklearn.model_selection import GroupKFold, KFold, StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# Pixels predicted per batch for the map, to bound memory.
PREDICT_BATCH = 65536
# A regression's training parcels are drawn per quantile bin of the target,
# as a classification's are drawn per class.
REGRESSION_STRATA = 5


def evaluating(context: dict) -> bool:
    return bool(context.get("evaluate", False))


def is_regression(context: dict) -> bool:
    return context.get("type", "binary_classification") == "regression"


def band_names(context: dict) -> list:
    output = "prediction" if is_regression(context) else "probability"
    names = []
    for task in context["tasks"]:
        names.append(f"{task['id']}_{output}")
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


# --- Linear probe -----------------------------------------------------------


def classifier(probe: dict, seed: int, inner_folds: int):
    return make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegressionCV(
            Cs=np.asarray(probe["logistic_C"], dtype=float),
            cv=StratifiedKFold(inner_folds, shuffle=True, random_state=seed),
            scoring="balanced_accuracy",
            class_weight="balanced",
            max_iter=int(probe["logistic_max_iter"]),
        ),
    )


def regressor(probe: dict, seed: int, inner_folds: int):
    return make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        RidgeCV(
            alphas=np.asarray(probe["ridge_alpha"], dtype=float),
            cv=KFold(inner_folds, shuffle=True, random_state=seed),
        ),
    )


def fit(features: np.ndarray, y: np.ndarray, probe: dict, seed: int, regression: bool = False):
    """The probe, with at most ``inner_folds`` inner folds (fewer when there
    are fewer parcels, or parcels of the smallest class)."""
    limit = int(probe["inner_folds"])
    if regression:
        return regressor(probe, seed, max(2, min(limit, len(y)))).fit(features, y)
    smallest = int(np.bincount(y).min())
    return classifier(probe, seed, max(2, min(limit, smallest))).fit(features, y)


def predict(model, features: np.ndarray, regression: bool = False) -> np.ndarray:
    """The target (regression) or the probability of the positive class."""
    if regression:
        return model.predict(features)
    return model.predict_proba(features)[:, 1]


def strata(y: np.ndarray, regression: bool = False) -> np.ndarray:
    """The class of each parcel, or for a regression the quantile bin of its
    target among ``y``, so a draw covers the whole range of the target."""
    if not regression:
        return y
    edges = np.quantile(y, np.linspace(0, 1, REGRESSION_STRATA + 1)[1:-1])
    return np.searchsorted(edges, y, side="right")


def subsample(indices: np.ndarray, y: np.ndarray, fraction: float, rng) -> np.ndarray:
    """A random ``fraction`` of the training parcels, drawn per stratum
    (``y`` holds each parcel's class or target bin, see ``strata``)."""
    kept = []
    for label in np.unique(y[indices]):
        members = indices[y[indices] == label]
        count = min(len(members), max(2, round(len(members) * fraction)))
        kept.append(rng.choice(members, size=count, replace=False))
    return np.sort(np.concatenate(kept))


def out_of_fold(features, y, groups, folds, fraction, probe, seed, regression=False) -> np.ndarray:
    """Prediction for every parcel (probability of the positive class, or the
    target), made by the fold that held out its spatial block and trained on
    ``fraction`` of the other parcels. The same seed draws the same parcels
    for every source."""
    rng = np.random.default_rng(seed)
    prediction = np.full(len(y), np.nan)
    for train, test in GroupKFold(n_splits=folds).split(features, y, groups):
        if fraction < 1:
            bins = np.zeros(len(y), dtype=int)
            bins[train] = strata(y[train], regression)
            train = subsample(train, bins, fraction, rng)
        model = fit(features[train], y[train], probe, seed, regression)
        prediction[test] = predict(model, features[test], regression)
    return prediction


def predict_pixels(model, features: np.ndarray, regression: bool = False) -> np.ndarray:
    pixels = features.reshape(features.shape[0], -1).T
    prediction = np.full(pixels.shape[0], np.nan, dtype=np.float32)
    valid = np.isfinite(pixels).any(axis=1)
    rows = np.flatnonzero(valid)
    for start in range(0, len(rows), PREDICT_BATCH):
        batch = rows[start:start + PREDICT_BATCH]
        prediction[batch] = predict(model, pixels[batch], regression)
    return prediction.reshape(features.shape[1:])


# --- UDF entry point ---------------------------------------------------------


def apply_datacube(cube: XarrayDataCube, context: dict) -> XarrayDataCube:
    array = cube.get_array()
    features = pixel_features(array)
    shape = features.shape[1:]
    transform = grid_transform(array)
    parcels = context["parcels"]
    ids = parcel_pixels(parcels, shape, transform)
    means = parcel_means(features, ids, len(parcels))

    # A parcel with data has a finite feature; one inside the window has a
    # pixel, even if all its features are NaN (no data there for this source).
    has_data = np.isfinite(means).any(axis=1)
    inside = int((np.bincount(ids.ravel(), minlength=len(parcels) + 1)[1:] > 0).sum())
    draws = int(context["label_draws"]) if evaluating(context) else 0
    regression = is_regression(context)
    layers = []
    if not has_data.any():
        # A window outside the benchmark area, or no data in it: nothing to
        # learn or predict.
        layers = [np.full(shape, np.nan, dtype=np.float32)] * len(band_names(context))
    else:
        if inside < len(parcels):
            raise RuntimeError(
                f"the UDF window holds {inside} of {len(parcels)} parcels; the "
                "apply_neighborhood size must cover the whole benchmark area"
            )
        for task in context["tasks"]:
            labels = task["labels"]
            # Parcels without data are left out: they get no out-of-fold
            # prediction, and the benchmark scores every source only on the
            # parcels all of them predict.
            members = np.array(
                [
                    index
                    for index, parcel in enumerate(parcels)
                    if parcel["id"] in labels and has_data[index]
                ],
                dtype=int,
            )
            y = np.array(
                [labels[parcels[index]["id"]] for index in members],
                dtype=float if regression else int,
            )
            task_features = means[members]
            seed = int(context["seed"])

            model = fit(task_features, y, context["probe"], seed, regression)
            layers.append(predict_pixels(model, features, regression))
            if draws:
                groups = np.array([parcels[index]["block"] for index in members])
            for draw in range(draws):
                prediction = out_of_fold(
                    task_features,
                    y,
                    groups,
                    int(context["folds"]),
                    float(context["train_fraction"]),
                    context["probe"],
                    seed + draw,
                    regression,
                )
                # Paint each parcel's out-of-fold prediction onto its pixels.
                lookup = np.full(len(parcels) + 1, np.nan, dtype=np.float32)
                lookup[members + 1] = prediction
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
