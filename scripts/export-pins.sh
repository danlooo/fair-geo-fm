# shellcheck shell=bash disable=SC2034 # sourced; the names are read by its users
# Versions of the build tools that export the model archives: read by
# scripts/export-weights.sh and by .github/workflows/_build.yml (its cache
# keys). Shell syntax, NAME=value only.
#
# These are NOT UDF runtimes. The export runs once at build time, in CI or
# locally (Python 3.11, .venv-export), and never on an openEO back-end; what
# the UDFs load there is pinned in runtimes/*/requirements.txt. Each model's
# checkpoint revision is weights_revision in its models/<model>/config.json.
#
# Shared by every model: changing one re-exports all of them. torch and
# torchvision are the CPU wheels.
TORCH_VERSION=2.7.1
TORCHVISION_VERSION=0.22.1
TERRATORCH_VERSION=1.2.1
ONNX_VERSION=1.17.0
ONNXRUNTIME_VERSION=1.20.1
EINOPS_VERSION=0.8.2
HUGGINGFACE_HUB_VERSION=0.34.4
ONNXSCRIPT_VERSION=0.7.2
