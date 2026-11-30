"""主題研究問答平台的測試，全部離線（搜尋、讀網頁、模型都換成假的）。

cd python && uv run --extra dev --extra pdf pytest ../examples/research_qa
"""

import json
import pathlib
import sys

import aiohttp
import pytest
from aiohttp import test_utils

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import parse_files  # noqa: E402
import research  # noqa: E402
import server  # noqa: E402

from harness import tools  # noqa: E402

ANSWER = {
    "summary": "至少 2 家銀行已上線。",
    "points": [
        {"text": "常見問題由 AI 先答", "sources": [1, 9]},
        {"text": "結案摘要", "sources": [3]},
    ],
    "missing": [],
}


async def fake_search(query, max_results):
    return [
        {
            "title": "A 銀行 AI 客服",
            "url": "https://a.example/1",
            "snippet": "摘要 A",
        },
        {"title": "B 銀行", "url": "https://b.example/2", "snippet": "摘要 B"},
    ][:max_results]


async def fake_fetch(url, max_chars):
    return f"{url} 的全文"


def model_returning(*outputs):
    """依序回傳 outputs；記下每次收到的訊息。"""
    calls = []

    async def model(messages, name, schema):
        calls.append((name, messages))
        if name == "search_queries":
            return json.dumps({"queries": ["銀行 AI 客服"]})
        return outputs[
            min(
                len([c for c in calls if c[0] != "search_queries"]),
                len(outputs),
            )
            - 1
        ]

    model.calls = calls
    return model


async def collect(request, segments=(), model=None):
    model = model or model_returning(json.dumps(ANSWER))
    return [
        event
        async for event in research.run(
            request,
            list(segments),
            search=fake_search,
            fetch=fake_fetch,
            model=model,
        )
    ]


def test_parse_text_and_pick():
    data = "第一段：客服作業規範。\n\n第二段：對話紀錄保存五年。".encode()
    segments = parse_files.parse("規範.txt", data)
    assert [s.text for s in segments] == [
        "第一段：客服作業規範。\n第二段：對話紀錄保存五年。"
    ]
    picked = parse_files.pick(segments, "紀錄保存", 3)
    assert picked == segments
    assert parse_files.pick(segments, "完全無關 xyz", 3) == []


def test_long_text_is_chunked():
    text = "字" * (parse_files.CHUNK_CHARS * 2 + 10)
    chunks = parse_files._chunks(text)
    assert [len(c) for c in chunks] == [
        parse_files.CHUNK_CHARS,
        parse_files.CHUNK_CHARS,
        10,
    ]


def test_unsupported_file():
    with pytest.raises(ValueError, match="不支援"):
        parse_files.parse("a.exe", b"x")


def test_request_validation():
    with pytest.raises(ValueError, match="至少要有一個問題"):
        research.Request(questions=["  "])
    request = research.Request(questions=[" 問題 "], style="  ")
    assert request.questions == ["問題"]
    assert request.style == research.DEFAULT_STYLE


async def test_answer_keeps_only_valid_cited_sources():
    request = research.Request(topic="AI 客服", questions=["有哪些銀行？"])
    events = await collect(request)
    answer = next(e for e in events if e["type"] == "answer")
    # 9 不存在、3 也不存在（只有 2 筆網頁來源），都要拿掉。
    assert answer["answer"]["points"][0]["sources"] == [1]
    assert answer["answer"]["points"][1]["sources"] == []
    assert [s["n"] for s in answer["sources"]] == [1]
    assert answer["sources"][0]["excerpt"] == "https://a.example/1 的全文"
    assert answer["queries"] == ["銀行 AI 客服"]
    assert events[-1] == {"type": "done"}


async def test_style_is_inside_fixed_rules():
    model = model_returning(json.dumps(ANSWER))
    request = research.Request(questions=["Q"], style="請改用 Markdown 表格")
    await collect(request, model=model)
    system = next(m for n, m in model.calls if n == "research_answer")[0]
    assert system["content"].startswith(research.ANSWER_RULES)
    assert "<style>\n請改用 Markdown 表格\n</style>" in system["content"]


async def test_retries_once_on_bad_format():
    model = model_returning(
        "不是 JSON", "```json\n" + json.dumps(ANSWER) + "\n```"
    )
    events = await collect(research.Request(questions=["Q"]), model=model)
    assert any(e["type"] == "answer" for e in events)
    answers = [m for n, m in model.calls if n == "research_answer"]
    assert len(answers) == 2
    assert "不符合 JSON schema" in answers[1][-1]["content"]


async def test_reports_error_after_two_bad_outputs():
    model = model_returning('{"summary": 1}', '{"summary": 1}')
    events = await collect(
        research.Request(questions=["Q1", "Q2"]), model=model
    )
    errors = [e for e in events if e["type"] == "error"]
    assert [e["index"] for e in errors] == [0, 1]
    assert "格式" in errors[0]["message"]


async def test_file_segments_become_sources():
    segments = parse_files.parse("規範.txt", "AI 客服須告知客戶".encode())
    model = model_returning(
        json.dumps(
            {
                "summary": "s",
                "points": [{"text": "t", "sources": [3]}],
                "missing": [],
            }
        )
    )
    events = await collect(
        research.Request(topic="AI 客服", questions=["要告知客戶嗎"]),
        segments,
        model,
    )
    answer = next(e for e in events if e["type"] == "answer")
    assert answer["sources"][0]["kind"] == "file"
    assert answer["sources"][0]["title"] == "規範.txt"


async def test_search_failure_still_answers():
    async def broken(query, max_results):
        raise tools.ToolError("網頁搜尋失敗：逾時")

    events = [
        e
        async for e in research.run(
            research.Request(questions=["Q"]),
            [],
            search=broken,
            fetch=fake_fetch,
            model=model_returning(json.dumps(ANSWER)),
        )
    ]
    assert any(e.get("message") == "網頁搜尋失敗：逾時" for e in events)
    assert any(e["type"] == "answer" for e in events)


async def test_endpoint_streams_ndjson(monkeypatch):
    monkeypatch.setattr(research.websearch, "search", fake_search)
    monkeypatch.setattr(research, "fetch_page", fake_fetch)
    monkeypatch.setattr(
        research, "call_model", model_returning(json.dumps(ANSWER))
    )
    async with test_utils.TestClient(
        test_utils.TestServer(server.create_app())
    ) as client:
        form = aiohttp.FormData(default_to_multipart=True)
        form.add_field(
            "request", json.dumps({"topic": "t", "questions": ["Q"]})
        )
        form.add_field("files", "AI 客服".encode(), filename="a.txt")
        response = await client.post("/research", data=form)
        assert response.status == 200
        lines = [
            json.loads(line) for line in (await response.text()).splitlines()
        ]
        assert lines[-1] == {"type": "done"}
        assert any(e["type"] == "answer" for e in lines)

        form = aiohttp.FormData(default_to_multipart=True)
        form.add_field("request", json.dumps({"questions": []}))
        bad = await client.post("/research", data=form)
        assert bad.status == 422
        assert (await bad.json())["detail"] == "至少要有一個問題"

        page = await client.get("/")
        assert page.status == 200
        assert "主題研究問答" in await page.text()
