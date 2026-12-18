"""The shared evaluation protocol under every benchmark's config.json."""

import json

import pytest
from benchmark_classifier import (
    PROTOCOL_PATH,
    benchmark_ids,
    load_config,
    with_protocol,
)

PROTOCOL = json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("benchmark_id", benchmark_ids())
def test_every_benchmark_has_the_whole_protocol(benchmark_id):
    bench = load_config(benchmark_id)
    assert set(PROTOCOL) <= set(bench)
    assert set(PROTOCOL["probe"]) <= set(bench["probe"])


def test_a_config_key_overrides_the_protocol():
    bench = with_protocol({"folds": 3}, PROTOCOL)
    assert bench["folds"] == 3
    assert bench["label_draws"] == PROTOCOL["label_draws"]


def test_a_probe_key_overrides_only_itself():
    bench = with_protocol({"probe": {"inner_folds": 3}}, PROTOCOL)
    assert bench["probe"] == {**PROTOCOL["probe"], "inner_folds": 3}
