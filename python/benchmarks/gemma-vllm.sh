#!/usr/bin/env bash
# 單機雙卡 A/B。只接受本機模型、模板和回環端點，預設只列出命令。
set -euo pipefail
umask 077

usage() {
  echo "Usage: bash gemma-vllm.sh serve|bench dp2|tp2 [--run]" >&2
  exit 2
}
[[ $# -ge 2 && $# -le 3 ]] || usage
[[ ${3:-} == "" || ${3:-} == --run ]] || usage
case "$2" in
  dp2) dp=2; tp=1 ;;
  tp2) dp=1; tp=2 ;;
  *) usage ;;
esac
: "${MODEL_DIR:?Set MODEL_DIR to a local Gemma 4 31B FP8 checkpoint}"
[[ "$MODEL_DIR" == /* ]] || usage
alias_name=gemma-4-31b-fp8
port=${BENCH_PORT:-8000}
ctx=${MAX_MODEL_LEN:-16384}
input=${INPUT_LEN:-2048}
output=${OUTPUT_LEN:-256}
concurrency=${CONCURRENCY:-100}
requests=${REQUESTS:-500}
for n in "$port" "$ctx" "$input" "$output" "$concurrency" "$requests"; do
  [[ $n =~ ^[1-9][0-9]{0,7}$ ]] || usage
done
((port <= 65535 && output > 1 && input + output < ctx && concurrency <= requests)) || usage
export HF_HUB_OFFLINE=1
case "$1" in
  serve)
    : "${GEMMA_TEMPLATE:?Set GEMMA_TEMPLATE to a local vLLM Gemma 4 Jinja template}"
    cmd=(vllm serve "$MODEL_DIR" --served-model-name "$alias_name"
      --host 127.0.0.1 --port "$port" --data-parallel-size "$dp"
      --tensor-parallel-size "$tp" --max-model-len "$ctx"
      --enable-auto-tool-choice --tool-call-parser gemma4
      --reasoning-parser gemma4 --chat-template "$GEMMA_TEMPLATE")
    ;;
  bench)
    results=${RESULT_DIR:-"$HOME/agent-harness-bench"}
    cmd=(vllm bench serve --backend openai-chat
      --base-url "http://127.0.0.1:$port" --endpoint /v1/chat/completions
      --model "$MODEL_DIR" --served-model-name "$alias_name" --tokenizer "$MODEL_DIR"
      --seed 0 --dataset-name random --random-range-ratio 0 --random-input-len "$input" --random-output-len "$output"
      --num-prompts "$requests" --max-concurrency "$concurrency" --request-rate inf
      --num-warmups 3 --ignore-eos --percentile-metrics ttft,tpot,e2el
      --metric-percentiles 50,95,99 --save-result
      --metadata "topology=$2" "context=$ctx" "input_len=$input" "output_len=$output")
    ;;
  *) usage ;;
esac
if [[ ${3:-} != --run ]]; then
  printf '%q ' "${cmd[@]}"
  printf '\n'
  exit 0
fi
: "${VLLM_API_KEY:?Inject VLLM_API_KEY using your secret manager}"
: "${VLLM_VERSION:?Pin VLLM_VERSION to the tested package version}"
[[ -r "$MODEL_DIR/config.json" ]] || { echo "Missing config.json" >&2; exit 1; }
python - <<'PY'
import os
from importlib.metadata import version

actual = version("vllm")
if actual != os.environ["VLLM_VERSION"]:
    raise SystemExit(f"Unexpected vLLM version: {actual}")
PY
if [[ $1 == serve ]]; then
  [[ -r "$GEMMA_TEMPLATE" ]] || { echo "Missing Gemma template" >&2; exit 1; }
  export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0,1}"
else
  export OPENAI_API_KEY="$VLLM_API_KEY"
  mkdir -p "$results"
  : "${MODEL_REVISION:?Set MODEL_REVISION to the pinned checkpoint revision}"
  : "${GEMMA_TEMPLATE:?Set GEMMA_TEMPLATE to the same local template as serve}"
  [[ -r "$GEMMA_TEMPLATE" ]] || { echo "Missing Gemma template" >&2; exit 1; }
  # 保留每次執行，包括檢查未通過或未完成的紀錄。
  dir=$(mktemp -d "$results/$2-${input}in-${output}out-c$concurrency-XXXXXXXX")
  echo "Result: $dir"
  exec python "$(dirname "$0")/vllm_run.py" "$dir" "$port" "${cmd[@]}"
fi
exec "${cmd[@]}"
