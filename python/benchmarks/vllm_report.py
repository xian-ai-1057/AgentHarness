"""比對同一批次內的雙卡壓測。只使用標準函式庫，不需 GPU。"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

TOPOLOGIES = ("dp2", "tp2")
RATES = ("request_throughput", "output_throughput")
LATENCIES = tuple(
    f"p{p}_{name}_ms" for name in ("ttft", "tpot", "e2el") for p in (50, 95, 99)
)


def check(info, raw):
    """檢查服務端、呼叫端與工作負載三方紀錄，CLI 成功不代表所有推論完成。"""
    target = info["workload"]
    n = info["requests"]
    expected = {
        **target,
        "run_id": info["runId"],
        "num_prompts": n,
        "completed": n,
        "failed": 0,
        "max_concurrency": info["concurrency"],
        "backend": "openai-chat",
        "request_rate": "inf",
        "model_id": info["model"],
        "tokenizer_id": info["model"],
    }
    for k, v in expected.items():
        if raw[k] != v:
            raise ValueError(f"{k} 不符")
    engines = info["finishedByEngine"]
    if (
        target["topology"] not in TOPOLOGIES
        or set(engines)
        != ({"0", "1"} if target["topology"] == "dp2" else {"0"})
        or any(not math.isfinite(v) or v < 0 for v in engines.values())
        or (info["concurrency"] > 1 and min(engines.values()) == 0)
        or sum(engines.values()) < n
    ):
        raise ValueError("引擎數或各引擎完成數不足")
    for field in (
        "runningPeak",
        "waitingPeak",
        "kvPeakFraction",
        "preemptions",
        "samples",
    ):
        value = info[field]
        if (
            type(value) not in (float, int)
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{field} 無效")
    if info["samples"] < 2 or info["kvPeakFraction"] > 1:
        raise ValueError("採樣資料不完整")
    if raw["total_output_tokens"] != n * int(target["output_len"]):
        raise ValueError("固定輸出長度不足或計數不符，請檢查 token 用量")
    for k in (*RATES, *LATENCIES, "total_input_tokens"):
        if (
            type(raw[k]) not in (int, float)
            or not math.isfinite(raw[k])
            or raw[k] <= 0
        ):
            raise ValueError(f"{k} 非有效正數")
    for name in ("ttft", "tpot", "e2el"):
        a, b, c = (raw[f"p{p}_{name}_ms"] for p in (50, 95, 99))
        if not a <= b <= c:
            raise ValueError(f"{name} 百分位順序有誤")


def compare(root, levels):
    baseline = None
    seen = set()
    groups = defaultdict(list)
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        try:
            info = json.loads((folder / "monitor.json").read_text())
            if info["passed"] is not True or info["stage"] != "done":
                raise ValueError("未完成或測試失敗")
            raw = json.loads((folder / "result.json").read_text())
            check(info, raw)
            if info["runId"] in seen:
                raise ValueError("重複執行紀錄")
            seen.add(info["runId"])
            fixed = {
                k: info[k]
                for k in (
                    "version",
                    "revision",
                    "model",
                    "template",
                    "seed",
                    "warmups",
                    "requests",
                )
            }
            fixed.update(
                {
                    k: info["workload"][k]
                    for k in ("context", "input_len", "output_len")
                }
            )
            fixed["total_input_tokens"] = raw["total_input_tokens"]
            if baseline is None:
                baseline = fixed
            for k, v in fixed.items():
                if baseline[k] != v:
                    raise ValueError(f"{k} 不同，不能混合測試條件")
            groups[info["concurrency"], raw["topology"]].append((info, raw))
        except (KeyError, TypeError, OSError, ValueError) as exc:
            raise ValueError(f"{folder.name} / {exc}") from None
    if set(groups) != {(n, t) for n in levels for t in TOPOLOGIES}:
        raise ValueError("並行級距或拓樸不完整，請檢查測試目錄")
    rows = []
    for level in sorted(levels):
        dp, tp = (groups[level, t] for t in TOPOLOGIES)
        if len(dp) < 3 or len(dp) != len(tp):
            raise ValueError(f"並行 {level} 兩組須各至少三輪且輪數一致")
        for topology, runs in zip(TOPOLOGIES, (dp, tp), strict=True):
            rows.append(
                dict(
                    concurrency=level,
                    topology=topology,
                    rounds=len(runs),
                    medianOfRuns={
                        k: median(raw[k] for _, raw in runs)
                        for k in (*RATES, *LATENCIES)
                    },
                    worstRunP99Ms={
                        k: max(raw[k] for _, raw in runs)
                        for k in LATENCIES
                        if k.startswith("p99_")
                    },
                    observedMax={
                        k: max(info[k] for info, _ in runs)
                        for k in (
                            "runningPeak",
                            "waitingPeak",
                            "kvPeakFraction",
                        )
                    },
                    finishedByEngine={
                        engine: sum(
                            i["finishedByEngine"][engine] for i, _ in runs
                        )
                        for engine in runs[0][0]["finishedByEngine"]
                    },
                    totalPreemptions=sum(
                        info["preemptions"] for info, _ in runs
                    ),
                )
            )
    return {"conditions": baseline, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--levels", nargs="+", type=int, default=[1, 10, 25, 50, 100]
    )
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                compare(args.directory, set(args.levels)),
                indent=2,
                allow_nan=False,
            )
        )
    except (KeyError, TypeError, OSError, ValueError) as error:
        parser.error(str(error))
