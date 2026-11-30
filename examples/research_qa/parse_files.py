"""把使用者上傳的檔案讀成一段段文字（PDF、Word、PowerPoint、Excel、純文字）。

直接用 AgentHarness 知識庫的解析器：PDF 一頁一段、PowerPoint 一張投影片
一段、Excel 一個工作表一段。太長的段落再切成 CHUNK_CHARS 以內的片段，
之後依問題挑出最相關的幾段給模型。
"""

import dataclasses
import io
import pathlib
import re

from harness import knowledge

CHUNK_CHARS = 1200
MAX_FILE_BYTES = 50 * 1024 * 1024
SUPPORTED = (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt")


@dataclasses.dataclass
class Segment:
    """檔案裡的一段文字。

    Attributes:
        file: 檔名。
        location: 在檔案裡的位置，例如「第 3 頁」，沒有則為空字串。
        text: 文字內容。
    """

    file: str
    location: str
    text: str


def parse(name: str, data: bytes) -> list[Segment]:
    """讀取一個檔案。

    Args:
        name: 檔名，用副檔名判斷格式。
        data: 檔案內容。

    Returns:
        依檔案順序排列的片段；沒有文字的頁面會略過。

    Raises:
        ValueError: 格式不支援、檔案太大或讀不了。
    """
    suffix = pathlib.PurePath(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError(
            f"{name}：不支援這種格式，可以上傳 {'、'.join(SUPPORTED)}"
        )
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"{name}：檔案超過 50 MB")
    try:
        if suffix in (".md", ".txt"):
            text = data.decode("utf-8-sig", errors="replace")
            sections = [knowledge.Section(text)]
        else:
            parser = knowledge.DEFAULT_PARSERS[suffix]
            sections = parser(io.BytesIO(data))
    except ImportError:
        raise
    except Exception as error:
        raise ValueError(f"{name}：讀取失敗（{error}）") from error
    segments = []
    for section in sections:
        for chunk in _chunks(section.text):
            segments.append(Segment(name, section.location, chunk))
    return segments


def _chunks(text: str) -> list[str]:
    """依段落把文字切成 CHUNK_CHARS 以內的片段。"""
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    chunks: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n|\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        while len(paragraph) > CHUNK_CHARS:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(paragraph[:CHUNK_CHARS])
            paragraph = paragraph[CHUNK_CHARS:]
        if current and len(current) + len(paragraph) + 1 > CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    return chunks


def _bigrams(text: str) -> set[str]:
    """中文用字元 bigram、英數用整個詞，作為簡單的相關度依據。"""
    text = text.lower()
    grams = set(re.findall(r"[a-z0-9]{2,}", text))
    han = re.sub(r"[^一-鿿]", " ", text)
    for run in han.split():
        grams.update(run[i : i + 2] for i in range(len(run) - 1))
    return grams


def pick(segments: list[Segment], query: str, limit: int) -> list[Segment]:
    """挑出和問題最相關的幾段（字詞重疊越多越前面）。

    Args:
        segments: 所有檔案的片段。
        query: 主題加上問題。
        limit: 最多幾段。

    Returns:
        最多 limit 段，完全沒有重疊的片段不會選入。
    """
    wanted = _bigrams(query)
    scored = []
    for index, segment in enumerate(segments):
        overlap = len(wanted & _bigrams(segment.text))
        if overlap:
            scored.append((-overlap, index, segment))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [segment for _, _, segment in scored[:limit]]
