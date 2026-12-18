#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p .models
hash=6f85a640a97cf2bf5b8e764087b1e83da0fdb51d7c9fab7d0fece9385611df83
if [ ! -f .models/llama.gguf ]; then
  curl -fsSL --retry 3 -o .models/llama.gguf.part https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf
  echo "$hash  .models/llama.gguf.part" | shasum -a 256 -c -
  mv .models/llama.gguf.part .models/llama.gguf
else
  echo "$hash  .models/llama.gguf" | shasum -a 256 -c -
fi
