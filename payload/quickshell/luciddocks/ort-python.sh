#!/bin/sh
# Run a Lucid Python worker with the CUDA 12 ONNX Runtime when it is available.
#
# The system python-onnxruntime is CPU-only, and CUDA 13 dropped Pascal (the
# GTX 1080 Ti is sm_61). ~/.local/share/lucid-onnx-gpu is a separate venv with
# onnxruntime-gpu 1.24 (CUDA 12.8, cuDNN 9.8) and the matching NVIDIA runtime
# wheels, which still include sm_60/sm_61 cubins. The `ready` marker is written
# only after a successful GPU inference test, so a broken venv falls back to
# the system interpreter instead of taking depth generation down with it.
set -eu

VENV="${LUCID_ONNX_VENV:-$HOME/.local/share/lucid-onnx-gpu}"

if [ -x "$VENV/bin/python" ] && [ -f "$VENV/ready" ]; then
    for dir in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
        [ -d "$dir" ] || continue
        LD_LIBRARY_PATH="$dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    done
    export LD_LIBRARY_PATH
    exec "$VENV/bin/python" "$@"
fi

exec /usr/bin/python3 "$@"
