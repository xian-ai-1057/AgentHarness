"""主題研究問答平台的伺服器：一個 API 接口 POST /research，加上前端頁面。

    cd python && uv run --extra pdf python ../examples/research_qa/server.py

POST /research 收 multipart/form-data：
- request：JSON 字串，欄位見 research.Request
  （topic、questions、style、max_results、fetch_count）
- files：上傳的檔案，可以多個（PDF、Word、PowerPoint、Excel、純文字）

回應是 application/x-ndjson，一行一個事件（見 research.run），前端邊收邊
顯示每一題的進度與回答。輸入有誤時回 422 {"detail": ...}。
"""

import argparse
import json
import pathlib

import parse_files
import pydantic
import research
from aiohttp import web

HERE = pathlib.Path(__file__).parent
MAX_UPLOAD_BYTES = 100 * 1024 * 1024


def _error(status: int, detail: str) -> web.Response:
    return web.json_response({"detail": detail}, status=status)


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(HERE / "index.html")


async def research_endpoint(http: web.Request) -> web.StreamResponse:
    if not http.content_type.startswith("multipart/"):
        return _error(422, "請用 multipart/form-data 送出")
    raw_request = ""
    segments: list[parse_files.Segment] = []
    reader = await http.multipart()
    async for part in reader:
        if part.name == "request":
            raw_request = await part.text()
        elif part.name == "files" and part.filename:
            data = await part.read()
            try:
                segments += parse_files.parse(part.filename, bytes(data))
            except (ValueError, ImportError) as error:
                return _error(422, str(error))
    try:
        request = research.Request.model_validate_json(raw_request or "{}")
    except pydantic.ValidationError as error:
        problems = "；".join(
            str(item["msg"]).removeprefix("Value error, ")
            for item in error.errors()
        )
        return _error(422, problems)

    response = web.StreamResponse(
        headers={"Content-Type": "application/x-ndjson; charset=utf-8"}
    )
    await response.prepare(http)
    async for event in research.run(request, segments):
        line = json.dumps(event, ensure_ascii=False) + "\n"
        await response.write(line.encode("utf-8"))
    await response.write_eof()
    return response


def create_app() -> web.Application:
    app = web.Application(client_max_size=MAX_UPLOAD_BYTES)
    app.router.add_get("/", index)
    app.router.add_post("/research", research_endpoint)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="主題研究問答平台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    web.run_app(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
