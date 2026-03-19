#!/bin/sh
CONFIG=/config/llama_settings.json
N_GPU_LAYERS=${N_GPU_LAYERS:-0}
N_THREADS=${N_THREADS:-9}
N_CTX=${N_CTX:-4096}

if [ -f "$CONFIG" ]; then
  _gl=$(python3 -c "import json; d=json.load(open('$CONFIG')); print(d.get('n_gpu_layers', $N_GPU_LAYERS))" 2>/dev/null)
  _th=$(python3 -c "import json; d=json.load(open('$CONFIG')); print(d.get('n_threads', $N_THREADS))" 2>/dev/null)
  _cx=$(python3 -c "import json; d=json.load(open('$CONFIG')); print(d.get('n_ctx', $N_CTX))" 2>/dev/null)
  [ -n "$_gl" ] && N_GPU_LAYERS=$_gl
  [ -n "$_th" ] && N_THREADS=$_th
  [ -n "$_cx" ] && N_CTX=$_cx
fi

echo ">>> llama-cpp starting: gpu_layers=$N_GPU_LAYERS  threads=$N_THREADS  ctx=$N_CTX"
exec python -m llama_cpp.server \
  --model /models/mistral-7b-instruct-v0.3-q4_k_m.gguf \
  --host 0.0.0.0 \
  --port 8080 \
  --n_ctx $N_CTX \
  --n_threads $N_THREADS \
  --n_gpu_layers $N_GPU_LAYERS \
  --chat_format mistral-instruct
