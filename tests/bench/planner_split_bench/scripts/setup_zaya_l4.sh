#!/usr/bin/env bash
set -euo pipefail

# Reproducible setup script for ZAYA1-8B CUDA llama-server on Google Colab L4 VM.
#
# Note on PR selection:
# - Abiray/ZAYA1-8B-GGUF (ZAYA1-8B-Q4_K_M.gguf) uses GGUF architecture "zaya"
#   and tensor names (blk.N.zaya_router_*, res_scale_hs, etc.) from Draft PR #23112
#   (Juste-Leo2/llama.cpp branch "Zaya1", commit 3750f9ce7a).
# - Open PR #32071 (varun10221/llama.cpp branch "zyphra-zaya", commit c7ca952)
#   renames the architecture to "zaya1" and renames several tensors, so it rejects
#   Abiray/ZAYA1-8B-GGUF with: unknown model architecture: 'zaya'.
#
# Usage: bash scripts/setup_zaya_l4.sh [PREFIX_DIR]

PREFIX_DIR="${1:-/content/llama-zaya}"
SRC_DIR="${PREFIX_DIR}/src"
BUILD_DIR="${PREFIX_DIR}/build"

echo "[setup_zaya_l4] Setting up Juste-Leo2/llama.cpp (branch Zaya1, PR #23112) in ${PREFIX_DIR}..."
mkdir -p "${PREFIX_DIR}" /content/models

if [ ! -d "${SRC_DIR}/.git" ]; then
  git clone --depth 1 -b Zaya1 https://github.com/Juste-Leo2/llama.cpp.git "${SRC_DIR}"
fi

git -C "${SRC_DIR}" log -1 --oneline

if [ ! -x "${BUILD_DIR}/bin/llama-server" ]; then
  cmake -S "${SRC_DIR}" -B "${BUILD_DIR}" \
    -DGGML_CUDA=ON \
    -DCMAKE_CUDA_ARCHITECTURES=89 \
    -DLLAMA_BUILD_TESTS=OFF \
    -DLLAMA_BUILD_EXAMPLES=OFF \
    -DLLAMA_BUILD_SERVER=ON \
    -DCMAKE_BUILD_TYPE=Release

  cmake --build "${BUILD_DIR}" --target llama-server llama-cli -j "$(nproc)"
else
  echo "[setup_zaya_l4] ${BUILD_DIR}/bin/llama-server already built, skipping compile."
fi

export LD_LIBRARY_PATH="${BUILD_DIR}/bin:${LD_LIBRARY_PATH:-}"

echo "[setup_zaya_l4] Verifying shared library dependencies (ldd)..."
if ldd "${BUILD_DIR}/bin/llama-server" | grep -q "not found"; then
  ldd "${BUILD_DIR}/bin/llama-server" | grep "not found"
  echo "[setup_zaya_l4] ERROR: Missing shared libraries!" >&2
  exit 1
fi

echo "[setup_zaya_l4] llama-server --version:"
"${BUILD_DIR}/bin/llama-server" --version

echo "[setup_zaya_l4] Setup complete. Run ZAYA1-8B-Q4_K_M.gguf with --parallel 1 (Draft PR #23112 hybrid CCA/SSM state corrupts across concurrent slots when --parallel > 1):"
echo "  LD_LIBRARY_PATH=${BUILD_DIR}/bin ${BUILD_DIR}/bin/llama-server -m /content/models/ZAYA1-8B-Q4_K_M.gguf -ngl 99 --parallel 1 -c 8192 --cache-reuse 256 --reasoning off --reasoning-budget 0 --port 18080"
