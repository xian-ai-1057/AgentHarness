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
ctx=${MAX_MODEL_LEN:-16384}
input=${INPUT_LEN:-2048}
output=${OUTPUT_LEN:-256}
concurrency=${CONCURRENCY:-100}
requests=${REQUESTS:-500}
for n in "$ctx" "$input" "$output" "$concurrency" "$requests"; do
  [[ $n =~ ^[1-9][0-9]{0,7}$ ]] || usage
done
((input + output < ctx && concurrency <= requests)) || usage
export HF_HUB_OFFLINE=1
case "$1" in
  serve)
    : "${GEMMA_TEMPLATE:?Set GEMMA_TEMPLATE to a local vLLM Gemma 4 Jinja template}"
    cmd=(vllm serve "$MODEL_DIR" --served-model-name "$alias_name"
      --host 127.0.0.1 --port 8000 --data-parallel-size "$dp"
      --tensor-parallel-size "$tp" --max-model-len "$ctx"
      --enable-auto-tool-choice --tool-call-parser gemma4
      --reasoning-parser gemma4 --chat-template "$GEMMA_TEMPLATE")
    ;;
  bench)
    results=${RESULT_DIR:-"$HOME/agent-harness-bench"}
    cmd=(vllm bench serve --backend openai-chat
      --base-url http://127.0.0.1:8000 --endpoint /v1/chat/completions
      --model "$MODEL_DIR" --served-model-name "$alias_name" --tokenizer "$MODEL_DIR"
      --dataset-name random --random-input-len "$input" --random-output-len "$output"
      --num-prompts "$requests" --max-concurrency "$concurrency" --request-rate inf
      --num-warmups 3 --ignore-eos --percentile-metrics ttft,tpot,e2el
      --metric-percentiles 50,95,99 --save-result --result-dir "$results"
      --metadata "topology=$2" "context=$ctx")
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
  # 每一輪都寫新檔，避免同一秒重跑時覆蓋。
  cmd+=(--result-filename "$2-${input}in-${output}out-c$concurrency-$(date +%Y%m%dT%H%M%S)-$$.json")
fi
exec "${cmd[@]}"
