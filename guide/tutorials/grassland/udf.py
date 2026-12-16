import sys

sys.path.insert(0, "sklearn_deps")  # scikit-learn from the py311-sklearn runtime

import numpy as np
from affine import Affine
from openeo.udf import XarrayDataCube
from rasterio.features import rasterize
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def make_classifier():
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.1))


def apply_metadata(metadata, context):
    return metadata.rename_labels(dimension="bands", target=["probability"])


def apply_datacube(cube: XarrayDataCube, context: dict) -> XarrayDataCube:
    array = cube.get_array()  # dimensions: t, bands, y, x
    pixels = array.values[0]
    x, y = array.x.values, array.y.values
    dx, dy = x[1] - x[0], y[1] - y[0]
    transform = Affine(dx, 0, x[0] - dx / 2, 0, dy, y[0] - dy / 2)

    # Number the pixels of each training parcel (0: no parcel).
    parcels = context["train"]["features"]
    shapes = [(parcel["geometry"], i + 1) for i, parcel in enumerate(parcels)]
    ids = rasterize(shapes, pixels.shape[1:], transform=transform)

    probability = np.full(pixels.shape[1:], np.nan, dtype="float32")
    found = np.unique(ids[ids > 0])
    if len(found):  # windows without parcels stay empty
        features = [np.nanmean(pixels[:, ids == i], axis=1) for i in found]
        labels = [parcels[i - 1]["properties"]["permanent"] for i in found]
        classifier = make_classifier().fit(features, labels)

        flat = pixels.reshape(len(pixels), -1).T
        valid = np.isfinite(flat).all(axis=1)
        probability.reshape(-1)[valid] = classifier.predict_proba(flat[valid])[:, 1]

    result = array.isel(bands=[0]).copy(data=probability[None, None])
    return XarrayDataCube(result.assign_coords(bands=["probability"]))
