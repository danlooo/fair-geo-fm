#!/usr/bin/env bash
# Export the ONNX model archives into weights/: the build tool versions come
# from scripts/export-pins.sh, each model's checkpoint revision from
# weights_revision in models/<model>/config.json. The single way to export,
# for CI (_build.yml, and the release's Zenodo upload in full.yml) and local
# runs.
#
#   scripts/export-weights.sh                      # every model
#   scripts/export-weights.sh tessera_v2 ...       # only these
#
# Creates the Python 3.11 environment .venv-export (git-ignored) with uv. The
# exporters also need libgomp1, libgl1 and libglib2.0-0 from the system.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/export-pins.sh
source scripts/export-pins.sh

models=("$@")
known=(terramind_v1_tiny prithvi_eo_v2 tessera_v2)
if [ ${#models[@]} -eq 0 ]; then
  models=("${known[@]}")
fi
for model in "${models[@]}"; do
  if [[ " ${known[*]} " != *" $model "* ]]; then
    echo "no export for model '$model'; known: ${known[*]}" >&2
    exit 1
  fi
done

python=.venv-export/bin/python
uv venv --clear --python 3.11 .venv-export
# CPU wheels keep the export environment small; install them from the PyTorch
# index first so TerraTorch does not pull the CUDA build.
uv pip install --python "$python" \
  --default-index https://download.pytorch.org/whl/cpu \
  "torch==$TORCH_VERSION+cpu" "torchvision==$TORCHVISION_VERSION+cpu"
# onnxscript is required by the Dynamo exporter used for TESSERA's dynamic time
# dimensions; onnxruntime runs the parity checks.
uv pip install --python "$python" \
  "terratorch==$TERRATORCH_VERSION" "onnx==$ONNX_VERSION" \
  "onnxruntime==$ONNXRUNTIME_VERSION" "einops==$EINOPS_VERSION" \
  "huggingface_hub==$HUGGINGFACE_HUB_VERSION" "onnxscript==$ONNXSCRIPT_VERSION"

revision() {
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["weights_revision"])' \
    "models/$1/config.json"
}

for model in "${models[@]}"; do
  case "$model" in
    terramind_v1_tiny)
      "$python" scripts/export-terramind-onnx.py \
        --model terramind_v1_tiny \
        --hf-revision "$(revision terramind_v1_tiny)" \
        --torch-version "$TORCH_VERSION" \
        --terratorch-version "$TERRATORCH_VERSION" \
        --out weights
      ;;
    prithvi_eo_v2)
      "$python" scripts/export-prithvi-onnx.py \
        --hf-revision "$(revision prithvi_eo_v2)" \
        --torch-version "$TORCH_VERSION" \
        --out weights
      ;;
    tessera_v2)
      "$python" scripts/export-tessera-onnx.py \
        --hf-revision "$(revision tessera_v2)" \
        --torch-version "$TORCH_VERSION" \
        --out weights
      ;;
  esac
done
