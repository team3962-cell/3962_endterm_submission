#!/usr/bin/env bash
set -euo pipefail

# Idempotent setup for prompt_variants_performance on Google Colab (or any CUDA Linux host).
# Usage:
#   bash tests/bench/prompt_variants_performance/setup_colab.sh [--model gemma-4-e4b] [--model qwen3.5-4b]
#   bash tests/bench/prompt_variants_performance/setup_colab.sh --model all

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"  # tests/bench/<pkg> -> repo root
MODELS_JSON="${MODELS_JSON:-$SCRIPT_DIR/models.json}"  # override: the attack suite passes its own list
MODELS_DIR="${MODELS_DIR:-$SCRIPT_DIR/models}"
RESULTS_DIR="$SCRIPT_DIR/results"
LLAMA_DIR="${LLAMA_DIR:-$SCRIPT_DIR/llama.cpp}"
LLAMA_TAG="b12360"

REQUESTED_MODELS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --model)
      shift
      if [[ $# -eq 0 ]]; then
        echo "ERROR: --model requires a model id" >&2
        exit 2
      fi
      REQUESTED_MODELS+=("$1")
      shift
      ;;
    --models-dir)
      shift
      MODELS_DIR="$1"
      shift
      ;;
    -h|--help)
      echo "Usage: bash setup_colab.sh [--model <id|all>] [--models-dir <dir>]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ ${#REQUESTED_MODELS[@]} -eq 0 ]]; then
  REQUESTED_MODELS=("gemma-4-e4b")
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

mkdir -p "$RESULTS_DIR" "$MODELS_DIR"

echo "=== Recording environment to $RESULTS_DIR/env.txt ==="
{
  echo "timestamp_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "python: $($PYTHON_BIN --version 2>&1)"
  echo "uname: $(uname -a)"
  echo "--- nvidia-smi ---"
  if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi
  else
    echo "nvidia-smi not found"
  fi
} | tee "$RESULTS_DIR/env.txt"

echo "=== Installing pinned product requirements ==="
"$PYTHON_BIN" -m pip install -q -r "$REPO_ROOT/source/requirements.txt"
"$PYTHON_BIN" -m pip install -q huggingface_hub

echo "=== Checking llama-server (tag $LLAMA_TAG) ==="
if [[ -n "${LLAMA_SERVER:-}" && -x "${LLAMA_SERVER}" ]]; then
  echo "Using existing LLAMA_SERVER=$LLAMA_SERVER"
elif [[ -x "$LLAMA_DIR/build/bin/llama-server" ]]; then
  echo "Using already-built $LLAMA_DIR/build/bin/llama-server"
else
  if [[ ! -d "$LLAMA_DIR/.git" ]]; then
    echo "Cloning llama.cpp tag $LLAMA_TAG into $LLAMA_DIR..."
    git clone --depth 1 --branch "$LLAMA_TAG" https://github.com/ggml-org/llama.cpp.git "$LLAMA_DIR"
  else
    echo "Checking out llama.cpp tag $LLAMA_TAG in $LLAMA_DIR..."
    git -C "$LLAMA_DIR" fetch --depth 1 origin tag "$LLAMA_TAG"
    git -C "$LLAMA_DIR" checkout "$LLAMA_TAG"
  fi
  echo "Building llama-server with CUDA..."
  cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build" -DGGML_CUDA=ON -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF
  if ! cmake --build "$LLAMA_DIR/build" --target llama-server -j"$(nproc)"; then
    # 4 Dec: b12360 downloads the web UI, then fails its asset check (bundle*.js, bundle*.css, workbox*.js).
    # The bench never uses the UI, so empty files after the download are enough; then build again.
    echo "Adding empty UI files for the llama.cpp asset check and building again..."
    UI_DIST="$LLAMA_DIR/build/tools/ui/dist"
    touch "$UI_DIST/bundle.js" "$UI_DIST/bundle.css" "$UI_DIST/workbox.js"
    cmake --build "$LLAMA_DIR/build" --target llama-server -j"$(nproc)"
  fi
  echo "Built: $LLAMA_DIR/build/bin/llama-server"
fi

echo "=== Downloading and verifying GGUF model(s): ${REQUESTED_MODELS[*]} ==="
"$PYTHON_BIN" - "$MODELS_JSON" "$MODELS_DIR" "${REQUESTED_MODELS[@]}" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
from huggingface_hub import hf_hub_download

models_json = Path(sys.argv[1])
models_dir = Path(sys.argv[2])
requested = sys.argv[3:]

cfg = json.loads(models_json.read_text(encoding="utf-8"))
by_id = {m["id"]: m for m in cfg["models"]}

if "all" in requested:
    targets = [m for m in cfg["models"] if m.get("provider") == "llama_cpp"]
else:
    targets = []
    for mid in requested:
        if mid not in by_id:
            sys.exit(f"ERROR: unknown model id '{mid}' (known: {sorted(by_id)})")
        m = by_id[mid]
        if m.get("provider") != "llama_cpp":
            print(f"Skipping GGUF download for cloud model '{mid}'")
            continue
        targets.append(m)

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

for m in targets:
    dest = models_dir / m["filename"]
    want = m["sha256"].lower()
    if dest.is_file():
        got = sha256_file(dest)
        if got == want:
            print(f"OK (cached): {dest.name} sha256={got}")
            continue
        print(f"Cached file {dest.name} has wrong sha256 ({got} != {want}); re-downloading...")
        dest.unlink()
    print(f"Downloading {m['hf_repo']} / {m['filename']} ...")
    downloaded = Path(hf_hub_download(
        repo_id=m["hf_repo"],
        filename=m["filename"],
        local_dir=str(models_dir),
    ))
    got = sha256_file(downloaded)
    if got != want:
        sys.exit(f"ERROR: sha256 mismatch for {downloaded}: expected {want}, got {got}")
    print(f"OK (verified): {downloaded.name} sha256={got}")
PY

echo "=== Setup complete ==="
