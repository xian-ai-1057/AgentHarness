"""Session：一段對話的紀錄，可以存成 JSONL 檔並在之後接續。

紀錄只會往後附加、不會改寫，每一行是一則 OpenAI 格式的訊息。system
prompt 不存進紀錄，每次執行時由 agent 重新組合。
"""

import datetime
import json
import pathlib
import uuid

from harness import datatypes


class Session:
    """一段對話。path 為 None 時只存在記憶體中。

    Attributes:
        id: session 識別碼。
        path: JSONL 檔案路徑。
        messages: 目前為止的所有訊息。
    """

    def __init__(
        self,
        session_id: str | None = None,
        path: pathlib.Path | None = None,
        messages: list[datatypes.Message] | None = None,
        unterminated: bool = False,
    ) -> None:
        """建立一段對話。

        Args:
            session_id: session 識別碼，不給時自動產生。
            path: JSONL 檔案路徑；None 表示只存在記憶體中。
            messages: 已有的訊息。
            unterminated: 檔案結尾是寫到一半的一行（見 load）；下次寫入
                前會先換行。
        """
        self.id = session_id or new_id()
        self.path = path
        self.messages = messages if messages is not None else []
        # 寫入中途失敗時，記憶體中的訊息數會比成功保存的多。
        self.saved_count = len(self.messages) if path is not None else 0
        self._unterminated = unterminated

    def append(self, message: datatypes.Message) -> None:
        """加入一則訊息，有檔案路徑時同步寫入。

        Args:
            message: OpenAI 格式的訊息。
        """
        self.messages.append(message)
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "\n" if self._unterminated else ""
        with self.path.open("a", encoding="utf-8") as file:
            file.write(prefix + json.dumps(message, ensure_ascii=False) + "\n")
        self.saved_count += 1
        self._unterminated = False


def new_id() -> str:
    """產生可依時間排序的 session 識別碼。

    Returns:
        本機日期與時間，後接完整 UUID 的 32 個十六進位字元。
    """
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex}"


def create(directory: pathlib.Path) -> Session:
    """建立一個會寫入檔案的新 session。

    Args:
        directory: 存放 session 檔案的資料夾。

    Returns:
        新的 Session。
    """
    session_id = new_id()
    return Session(session_id, pathlib.Path(directory) / f"{session_id}.jsonl")


def load(directory: pathlib.Path, session_id: str) -> Session:
    """讀取既有的 session。

    寫到一半就中斷（行程被終止、磁碟滿了）會留下不完整的一行；這種讀不
    懂的行直接略過，其餘的訊息照常載入，不讓一行壞掉的資料毀掉整段對話。
    檔案結尾沒有換行時，下一次寫入會先補上換行，新訊息才不會接在壞掉的
    那一行後面。

    Args:
        directory: 存放 session 檔案的資料夾。
        session_id: 要讀取的 session 識別碼。

    Returns:
        載入訊息後的 Session。

    Raises:
        FileNotFoundError: 找不到這個 session。
    """
    path = pathlib.Path(directory) / f"{session_id}.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"找不到 session：{session_id}")
    # errors="replace"：被截斷的多位元組字元只讓那一行讀不懂，不會讓
    # 整個檔案解碼失敗。
    text = path.read_text(encoding="utf-8", errors="replace")
    messages = []
    for line in text.split("\n"):
        message = _parse_line(line)
        if message is not None:
            messages.append(message)
    unterminated = bool(text) and not text.endswith("\n")
    return Session(session_id, path, messages, unterminated)


def _parse_line(line: str) -> datatypes.Message | None:
    """解析紀錄檔的一行；空行或讀不懂的行回傳 None。"""
    if not line.strip():
        return None
    try:
        parsed = json.loads(line)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def list_ids(directory: pathlib.Path) -> list[str]:
    """列出資料夾裡所有的 session 識別碼，由舊到新。

    Args:
        directory: 存放 session 檔案的資料夾。

    Returns:
        session 識別碼列表；資料夾不存在時為空列表。
    """
    directory = pathlib.Path(directory)
    if not directory.exists():
        return []
    return sorted(path.stem for path in directory.glob("*.jsonl"))


def latest(directory: pathlib.Path) -> Session | None:
    """讀取最新的 session。

    Args:
        directory: 存放 session 檔案的資料夾。

    Returns:
        最新的 Session；沒有任何 session 時為 None。
    """
    ids = list_ids(directory)
    if not ids:
        return None
    return load(directory, ids[-1])
