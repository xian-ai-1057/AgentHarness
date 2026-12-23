"""gemma-vllm.sh 的單次測試。用 vLLM 原生 CLI 計時，另記伺服器樣本。"""

import hashlib
import json
import math
import os
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path

from prometheus_client.parser import text_string_to_metric_families
from vllm_report import check

RUNNING = "vllm:num_requests_running"
WAITING = "vllm:num_requests_waiting"
KV = "vllm:kv_cache_usage_perc"
PREEMPT = "vllm:num_preemptions_total"
FINISHED = "vllm:request_success_total"


def get(port, path, *, anonymous=False):
    # 只連本機，不讀代理設定，不跟隨轉址或輸出回應內容。
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {}
    if not anonymous:
        headers["Authorization"] = "Bearer " + os.environ["VLLM_API_KEY"]
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        if anonymous:
            if response.status not in (401, 403):
                raise ValueError("請確認未授權請求會被拒絕")
            return
        if response.status != 200:
            raise ValueError(f"{path} HTTP {response.status}")
        body = response.read().decode()
        return body if path == "/metrics" else json.loads(body)
    finally:
        conn.close()


def snapshot(port, model, engines):
    data = {k: {} for k in (RUNNING, WAITING, KV, PREEMPT, FINISHED)}
    for family in text_string_to_metric_families(get(port, "/metrics")):
        for sample in family.samples:
            name = sample.name
            if name not in data or sample.labels.get("model_name") != model:
                continue
            engine = sample.labels.get("engine")
            value = sample.value
            if (
                not math.isfinite(value)
                or value < 0
                or (name == KV and value > 1)
            ):
                raise ValueError(f"{name} 數值無效")
            # 成功計數依 finish_reason 拆列。其餘每個 engine 只應有一筆。
            if name != FINISHED and engine in data[name]:
                raise ValueError(f"{name} 引擎重複")
            data[name][engine] = data[name].get(engine, 0) + value
    for name, values in data.items():
        if set(values) != engines:
            raise ValueError(f"{name} 缺少指標或引擎與預期不符")
    return data


def record(info, current, previous=None):
    info["samples"] += 1
    for k, name in [("runningPeak", RUNNING), ("waitingPeak", WAITING)]:
        info[k] = max(info[k], sum(current[name].values()))
    info["kvPeakFraction"] = max(
        info["kvPeakFraction"], max(current[KV].values())
    )
    if previous is None:
        if info["runningPeak"] or info["waitingPeak"]:
            raise ValueError("測試站仍有工作")
        return
    for engine in current[FINISHED]:
        count = current[FINISHED][engine] - previous[FINISHED][engine]
        preempt = current[PREEMPT][engine] - previous[PREEMPT][engine]
        if min(count, preempt) < 0:
            raise ValueError("伺服器計數器重設")
        info["preemptions"] += preempt
        info["finishedByEngine"][engine] += count


def run(folder, port, cmd, info):
    def option(name):
        return cmd[cmd.index("--" + name) + 1]

    meta = dict(
        item.split("=", 1) for item in cmd[cmd.index("--metadata") + 1 :]
    )
    engines = {"0", "1"} if meta["topology"] == "dp2" else {"0"}
    model = option("served-model-name")
    get(port, "/v1/models", anonymous=True)
    version = get(port, "/version")["version"]
    if version != os.environ["VLLM_VERSION"]:
        raise ValueError("服務與客戶端 vLLM 版本不同")
    models = get(port, "/v1/models")["data"]
    if not any(
        m["id"] == model
        and m.get("root") == option("model")
        and m.get("max_model_len") == int(meta["context"])
        for m in models
    ):
        raise ValueError("模型、路徑或 context 不符")
    with open(os.environ["GEMMA_TEMPLATE"], "rb") as stream:
        template = hashlib.file_digest(stream, "sha256").hexdigest()
    info.update(
        runId=folder.name,
        model=option("model"),
        version=version,
        revision=os.environ["MODEL_REVISION"],
        template=template,
        seed=option("seed"),
        warmups=option("num-warmups"),
        workload=meta,
        requests=int(option("num-prompts")),
        concurrency=int(option("max-concurrency")),
        finishedByEngine=dict.fromkeys(sorted(engines), 0),
    )
    previous = snapshot(port, model, engines)
    record(info, previous)
    info["stage"] = "bench"
    with subprocess.Popen(
        [
            *cmd,
            "run_id=" + folder.name,
            "--result-dir",
            str(folder),
            "--result-filename",
            "result.json",
        ]
    ) as proc:
        try:
            while True:
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                current = snapshot(port, model, engines)
                record(info, current, previous)
                previous = current
                if proc.returncode is not None:
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    if proc.returncode:
        raise ValueError(f"vllm bench 結束碼 {proc.returncode}")
    info["stage"] = "result"
    if any(previous[RUNNING].values()) or any(previous[WAITING].values()):
        raise ValueError("負載結束後仍有執行或等待中的請求")
    raw = json.loads((folder / "result.json").read_text())
    check(info, raw)
    info.update(passed=True, stage="done")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    info = dict(
        passed=False,
        stage="preflight",
        samples=0,
        preemptions=0,
        runningPeak=0,
        waitingPeak=0,
        kvPeakFraction=0,
    )
    try:
        run(folder, int(sys.argv[2]), sys.argv[3:], info)
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(f"{info['stage']}: {exc}") from None
    finally:
        (folder / "monitor.json").write_text(json.dumps(info, indent=2) + "\n")
