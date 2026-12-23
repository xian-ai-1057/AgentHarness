"""本機替身只驗證壓測流程，不評估模型效能。"""

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks/gemma-vllm.sh"
MODEL = "gemma-4-31b-fp8"


@pytest.fixture
def cli(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "template.jinja").write_text("test")
    dist = tmp_path / "vllm-1.2.3.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Name: vllm\nVersion: 1.2.3\n")
    exe = tmp_path / "vllm"
    exe.write_text("""#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
args = sys.argv
def arg(name):
    return args[args.index("--" + name) + 1]
Path("ran").touch()
n = int(arg("num-prompts"))
failed = int(os.environ.get("FAIL", "0"))
data = dict(num_prompts=n, completed=n-failed, failed=failed,
    max_concurrency=int(arg("max-concurrency")), request_rate="inf",
    backend="openai-chat", model_id=arg("model"), tokenizer_id=arg("tokenizer"),
    total_input_tokens=n*2048, total_output_tokens=(n-failed)*256,
    request_throughput=10.0, output_throughput=2560.0)
for item in args[args.index("--metadata")+1:]:
    if item.startswith("--"):
        break
    k,v = item.split("=", 1)
    data[k]=v
for metric in ("ttft","tpot","e2el"):
    for q in (50,95,99):
        data[f"p{q}_{metric}_ms"]=q
time.sleep(float(os.environ.get("DELAY", "0")))
(Path(arg("result-dir"))/arg("result-filename")).write_text(json.dumps(data))
""")
    exe.chmod(0o700)

    async def invoke(port, *args, **env):
        proc = await asyncio.create_subprocess_exec(
            "bash",
            str(SCRIPT),
            *args,
            cwd=tmp_path,
            env=dict(
                os.environ,
                PATH=str(tmp_path) + ":" + os.environ["PATH"],
                PYTHONPATH=str(tmp_path)
                + ":"
                + os.environ.get("PYTHONPATH", ""),
                MODEL_DIR=str(tmp_path),
                GEMMA_TEMPLATE=str(tmp_path / "template.jinja"),
                VLLM_VERSION="1.2.3",
                VLLM_API_KEY="local-secret",
                MODEL_REVISION="test-revision",
                BENCH_PORT=str(port),
                RESULT_DIR=str(tmp_path / "results"),
                **env,
            ),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), 10)
        assert b"local-secret" not in stdout
        return proc.returncode, stdout.decode()

    return invoke


async def test_preview(cli, tmp_path):
    rc, out = await cli(8000, "serve", "dp2")
    assert rc == 0 and "--data-parallel-size 2" in out
    rc, out = await cli(8000, "serve", "tp2")
    assert rc == 0 and "--tensor-parallel-size 2" in out
    rc, out = await cli(8000, "bench", "tp2")
    assert rc == 0 and "--max-concurrency 100" in out
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize(
    "fault", ["engines", "auth", "context", "version", "kv", "busy"]
)
async def test_wrong_service_is_never_benchmarked(cli, tmp_path, fault):
    async with stub(tmp_path, fault) as site:
        rc, out = await cli(site.port, "bench", "dp2", "--run")
        assert rc != 0, out
        assert not (tmp_path / "ran").exists()
        assert "preflight" in out


def stub(root, fault=""):
    app = web.Application()

    async def respond(r):
        if r.path == "/version":
            return web.json_response(
                {"version": "0" if fault == "version" else "1.2.3"}
            )
        if r.path == "/v1/models":
            if (
                fault != "auth"
                and r.headers.get("Authorization") != "Bearer local-secret"
            ):
                raise web.HTTPUnauthorized()
            return web.json_response(
                {
                    "data": [
                        dict(
                            id=MODEL,
                            root=str(root),
                            max_model_len=2 if fault == "context" else 16384,
                        )
                    ]
                }
            )
        lines = [
            "# TYPE vllm:request_success_total counter",
            "# TYPE vllm:num_preemptions_total counter",
        ]
        for i in range(1 if fault in ("engines", "tp2") else 2):
            started = (root / "ran").exists()
            values = {
                "num_requests_running": int(fault == "busy"),
                "num_requests_waiting": int(started and fault == "pending"),
                "kv_cache_usage_perc": 0.75 if started else 0,
                "num_preemptions_total": (0 if fault == "reset" else 3)
                if started
                else 1,
                "request_success_total": (504 if fault == "tp2" else 252)
                if started
                else 0,
            }
            if fault == "kv":
                del values["kv_cache_usage_perc"]
            count = values.pop("request_success_total")
            if fault == "idle":
                count = 0 if i == 1 else 2 * count
            for reason in ("stop", "length"):
                labels = f'model_name="{MODEL}",engine="{i}",'
                labels += f'finished_reason="{reason}"'
                lines.append(
                    f"vllm:request_success_total{{{labels}}} {count / 2}"
                )
            for k, v in values.items():
                lines.append(
                    f'vllm:{k}{{model_name="{MODEL}",engine="{i}"}} {v}'
                )
        return web.Response(text="\n".join(lines) + "\n")

    for path in ["/version", "/v1/models", "/metrics"]:
        app.router.add_get(path, respond)
    return TestServer(app)


@pytest.mark.parametrize("failed", [0, 1])
async def test_checks_real_result_even_on_zero_exit(cli, tmp_path, failed):
    async with stub(tmp_path) as site:
        rc, out = await cli(
            site.port, "bench", "dp2", "--run", FAIL=str(failed)
        )
    assert (tmp_path / "ran").exists(), out
    assert (rc == 0) == (failed == 0), out
    [report] = (tmp_path / "results").rglob("monitor.json")
    info = json.loads(report.read_text())
    assert info["passed"] is (failed == 0)
    assert info["preemptions"] == 4 and info["kvPeakFraction"] == 0.75
    assert info["finishedByEngine"] == {"0": 252, "1": 252}


async def test_counter_reset_and_sampling(cli, tmp_path):
    async with stub(tmp_path, "reset") as site:
        rc, out = await cli(site.port, "bench", "dp2", "--run", DELAY="1.5")
        assert rc != 0 and "重設" in out
    [report] = (tmp_path / "results").rglob("monitor.json")
    info = json.loads(report.read_text())
    assert not info["passed"] and info["stage"] == "bench"


async def test_matrix(cli, tmp_path):
    root = tmp_path / "results"

    async def report(*levels, error=None):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(SCRIPT.with_name("vllm_report.py")),
            str(root),
            *levels,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        if error:
            assert proc.returncode and not out and error in err.decode(), err
        else:
            assert not proc.returncode, err
            return json.loads(out)

    for topo in ("dp2", "tp2"):
        for i in range(3):
            (tmp_path / "ran").unlink(missing_ok=True)
            async with stub(tmp_path, topo) as site:
                rc, out = await cli(site.port, "bench", topo, "--run")
                assert rc == 0, out
            if topo == "tp2" and i == 1:
                await report("--levels", "100", error="三輪")
    await report(error="不完整")
    levels = ("--levels", "100")
    folders = sorted(root.iterdir())
    assert len(folders) == 6
    for f, q in zip(folders[:3], [102, 699, 122], strict=True):
        path = f / "result.json"
        row = json.loads(path.read_text())
        row["p99_ttft_ms"] = q
        path.write_text(json.dumps(row))
    data = await report(*levels)
    dp, tp = data["rows"]
    assert dp["medianOfRuns"]["p99_ttft_ms"] == 122
    assert dp["worstRunP99Ms"]["p99_ttft_ms"] == 699
    assert dp["totalPreemptions"] == 12 and tp["totalPreemptions"] == 6
    assert tp["finishedByEngine"] == {"0": 1512}
    for name, k, v, error in [
        ("monitor", "revision", "other", "revision"),
        ("monitor", "passed", False, "失敗"),
        ("result", "failed", 1, "failed"),
        ("result", "total_output_tokens", 500, "輸出長度"),
        ("result", "total_input_tokens", 500, "total_input_tokens"),
        ("result", "p95_tpot_ms", 999, "順序"),
        ("result", "output_throughput", float("nan"), "正數"),
        ("result", "max_concurrency", 50, "max_concurrency"),
        ("result", "run_id", "wrong", "run_id"),
    ]:
        path = folders[-1] / (name + ".json")
        old = path.read_text()
        path.write_text(json.dumps({**json.loads(old), k: v}))
        await report(*levels, error=error)
        path.write_text(old)
    shutil.copytree(folders[0], root / "duplicate")
    await report(*levels, error="重複")


@pytest.mark.parametrize(
    "fault,limit,success",
    [("pending", 100, False), ("idle", 100, False), ("idle", 1, True)],
)
async def test_engine_evidence(cli, tmp_path, fault, limit, success):
    async with stub(tmp_path, fault) as site:
        rc, out = await cli(
            site.port, "bench", "dp2", "--run", CONCURRENCY=str(limit)
        )
        assert (rc == 0) == success, out
