#!/usr/bin/env bash
set -euo pipefail

# Reproducible setup script for llama.cpp b12360 (Ubuntu CUDA 12.8) on Google Colab L4 VM.
# Usage: bash scripts/setup_l4.sh [INSTALL_DIR]

INSTALL_DIR="${1:-/content/llama-b12360}"
RELEASE_TAG="b12360"
BASE_URL="https://github.com/ggml-org/llama.cpp/releases/download/${RELEASE_TAG}"
LLAMA_TAR="llama-${RELEASE_TAG}-bin-ubuntu-cuda-12.8-x64.tar.gz"
CUDART_TAR="cudart-llama-${RELEASE_TAG}-bin-ubuntu-cuda-12.8-x64.tar.gz"

echo "[setup_l4] Creating workspace directories..."
mkdir -p "${INSTALL_DIR}" /content/models /content/grammars /content/results /content/tmp

if [ ! -x "${INSTALL_DIR}/llama-server" ]; then
  echo "[setup_l4] Downloading ${LLAMA_TAR} and ${CUDART_TAR}..."
  curl -fL -o "/content/tmp/${LLAMA_TAR}" "${BASE_URL}/${LLAMA_TAR}"
  curl -fL -o "/content/tmp/${CUDART_TAR}" "${BASE_URL}/${CUDART_TAR}"

  echo "[setup_l4] Extracting into ${INSTALL_DIR}..."
  tar -xzf "/content/tmp/${LLAMA_TAR}" -C "${INSTALL_DIR}" --strip-components=1
  tar -xzf "/content/tmp/${CUDART_TAR}" -C "${INSTALL_DIR}" --strip-components=1
  rm -f "/content/tmp/${LLAMA_TAR}" "/content/tmp/${CUDART_TAR}"
else
  echo "[setup_l4] ${INSTALL_DIR}/llama-server already exists, skipping download."
fi

export LD_LIBRARY_PATH="${INSTALL_DIR}:${LD_LIBRARY_PATH:-}"

echo "[setup_l4] Verifying shared library dependencies (ldd)..."
if ldd "${INSTALL_DIR}/llama-server" | grep -q "not found"; then
  ldd "${INSTALL_DIR}/llama-server" | grep "not found"
  echo "[setup_l4] ERROR: Missing shared libraries!" >&2
  exit 1
fi
echo "[setup_l4] All shared libraries resolved."

echo "[setup_l4] llama-server --version:"
"${INSTALL_DIR}/llama-server" --version

echo "[setup_l4] GPU status:"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader

echo "[setup_l4] Ensuring Python packages (pyyaml, huggingface_hub)..."
python3 -c "import yaml, huggingface_hub" 2>/dev/null || pip install -q pyyaml huggingface_hub

echo "[setup_l4] Setup complete. Note: Colab reserves port 8080 for its runtime proxy; run llama-server on port 18080 (or 8081) with:"
echo "  LD_LIBRARY_PATH=${INSTALL_DIR} ${INSTALL_DIR}/llama-server -m <model.gguf> -ngl 99 --parallel 8 -c 32768 --cache-reuse 256 --reasoning off --reasoning-budget 0 --port 18080"
