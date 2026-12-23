"""命令列介面。

pyharness new <資料夾>        建立新專案
pyharness chat                在目前專案開始聊天
pyharness run "<訊息>"        執行一次後結束
pyharness memory              查看、刪除或清空長期記憶
pyharness knowledge [查詢]    檢查知識庫的索引，或試著搜尋
pyharness ontology            檢查 ontology 的定義與綁定，列出動作紀錄
pyharness web                 開啟網頁版；資料夾是空的時，自動建立一個
                              可以直接使用的助手
pyharness user                管理網頁版的帳號（新增、列出、重設密碼、
                              停用與啟用）
pyharness sandbox             檢查沙盒（Docker）能不能正常執行程式

指令名稱是 pyharness，避免和 TypeScript 版的 harness 指令衝突；也可以
用 `python -m harness` 執行。
"""

import argparse
import asyncio
import dataclasses
import datetime
import os
import pathlib
import sqlite3
import sys
from collections.abc import Callable

from harness import agents
from harness import compaction as compaction_lib
from harness import credentials
from harness import datatypes
from harness import knowledge as knowledge_lib
from harness import llm
from harness import loop
from harness import permissions as permissions_lib
from harness import project as project_lib
from harness import providers
from harness import sandbox as sandbox_lib
from harness import scaffold
from harness import sessions
from harness import tools as tools_lib

WEB_PASSWORD_ENV = "HARNESS_WEB_PASSWORD"
_EXIT_COMMANDS = ("/exit", "/quit")
_COMPACT_COMMAND = "/compact"


def main(argv: list[str] | None = None) -> int:
    """CLI 進入點。

    Args:
        argv: 命令列參數，預設讀取 sys.argv。

    Returns:
        結束代碼，0 表示成功。
    """
    args = _build_parser().parse_args(argv)
    if args.command == "new":
        return _command_new(args)
    if args.command == "user":
        return _command_user(args)
    if args.command == "sandbox-runner":
        return _command_sandbox_runner(args)
    if args.command == "data":
        return _command_data(args)
    commands = {
        "memory": _command_memory,
        "knowledge": _command_knowledge,
        "ontology": _command_ontology,
        "web": _command_web,
        "sandbox": _command_sandbox,
    }
    try:
        if args.command == "web":
            _prepare_web_project(args.project)
            _prepare_web_data(args.project)
        # 在網頁上填過的金鑰存在專案裡，聊天與單次執行也用得到。
        credentials.apply(args.project)
        # with 確保專案啟動的 MCP 伺服器在結束時關閉。
        with project_lib.load_project(args.project) as loaded:
            return commands.get(args.command, _command_agent)(args, loaded)
    except (FileNotFoundError, ValueError, ImportError, RuntimeError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    """建立命令列參數解析器。"""
    parser = argparse.ArgumentParser(prog="pyharness")
    commands = parser.add_subparsers(dest="command", required=True)

    new = commands.add_parser("new", help="建立新專案")
    new.add_argument("path", help="專案資料夾")

    chat = commands.add_parser("chat", help="開始聊天")
    run = commands.add_parser("run", help="執行一次後結束")
    run.add_argument("prompt", help="要交給 agent 的訊息")
    for command in (chat, run):
        command.add_argument("-p", "--project", default=".", help="專案資料夾")
        command.add_argument("-a", "--agent", help="agent 名稱")
        command.add_argument("-m", "--model", help="覆寫模型（litellm 格式）")
        command.add_argument(
            "-c",
            "--continue",
            dest="resume_latest",
            action="store_true",
            help="接續最新的 session",
        )
        command.add_argument(
            "-r", "--resume", metavar="SESSION_ID", help="接續指定的 session"
        )
        command.add_argument(
            "--bypass", action="store_true", help="所有工具都不詢問直接執行"
        )

    memory = commands.add_parser("memory", help="管理長期記憶")
    memory.add_argument("-p", "--project", default=".", help="專案資料夾")
    actions = memory.add_subparsers(dest="action")
    actions.add_parser("list", help="列出所有記憶（預設）")
    forget = actions.add_parser("forget", help="刪除一則記憶")
    forget.add_argument("memory_id", help="記憶的識別碼")
    actions.add_parser("clear", help="刪除所有記憶")

    web = commands.add_parser("web", help="開啟網頁版")
    web.add_argument("-p", "--project", default=".", help="專案資料夾")
    web.add_argument("--port", type=int, default=4321, help="埠號（預設 4321）")
    web.add_argument(
        "--host",
        default="127.0.0.1",
        help="要聽的位址（預設 127.0.0.1，只有本機能連）",
    )
    web.add_argument(
        "--allowed-host",
        action="append",
        metavar="主機名稱",
        help="瀏覽器網址上的主機名稱，例如反向代理的網域（可以重複）",
    )
    web.add_argument(
        "--trusted-proxy",
        action="append",
        metavar="IP或網段",
        help="信任的反向代理（例如 127.0.0.1 或 10.0.0.0/8，可以重複；也可以"
        "用環境變數 HARNESS_TRUSTED_PROXIES，逗號分隔）。只有來自這些位址的"
        "請求，才採信 X-Forwarded-For 與 X-Forwarded-Proto",
    )
    web.add_argument(
        "--max-upload-mb",
        type=int,
        default=50,
        help="上傳的單一檔案大小上限（MB，預設 50）",
    )

    user = commands.add_parser("user", help="管理網頁版的帳號")
    user.add_argument("-p", "--project", default=".", help="專案資料夾")
    user_actions = user.add_subparsers(dest="action", required=True)
    add = user_actions.add_parser("add", help="新增帳號，印出產生的密碼")
    add.add_argument("username", help="使用者名稱（英文字母、數字與 . _ -）")
    add.add_argument("--name", help="顯示名稱，預設和使用者名稱相同")
    add.add_argument("--admin", action="store_true", help="設為管理者")
    actions_with_project = [
        add,
        user_actions.add_parser("list", help="列出所有帳號"),
    ]
    for action, text in (
        ("passwd", "重設密碼，印出新產生的密碼"),
        ("disable", "停用帳號（立刻登出）"),
        ("enable", "重新啟用帳號"),
    ):
        command = user_actions.add_parser(action, help=text)
        command.add_argument("username", help="使用者名稱")
        actions_with_project.append(command)
    # -p 寫在動作前後都可以（pyharness user -p x list 或 user list -p x）。
    for command in actions_with_project:
        command.add_argument(
            "-p", "--project", default=argparse.SUPPRESS, help="專案資料夾"
        )

    sandbox = commands.add_parser(
        "sandbox", help="檢查沙盒（Docker）能不能正常執行程式"
    )
    sandbox.add_argument("-p", "--project", default=".", help="專案資料夾")

    runner = commands.add_parser(
        "sandbox-runner",
        help="啟動沙盒服務：替網頁版啟動沙盒容器（平台就不必掛 Docker socket）",
    )
    runner.add_argument("--host", default="0.0.0.0", help="監聽的位址")
    runner.add_argument(
        "--port", type=int, default=4322, help="監聽的埠號（預設 4322）"
    )

    data = commands.add_parser(
        "data",
        help="網頁版資料的版本與快照：查看、手動備份、還原升級前的狀態",
    )
    data.add_argument("-p", "--project", default=".", help="專案資料夾")
    data_actions = data.add_subparsers(dest="action")
    data_commands = [
        data_actions.add_parser(
            "status", help="資料庫版本、程式版本與快照（預設）"
        ),
        data_actions.add_parser(
            "invalidate-access", help="完整備份還原後離線撤銷所有登入與應用金鑰"
        ),
        data_actions.add_parser("reconcile", help="離線列出待對帳的應用任務"),
        data_actions.add_parser("list", help="列出所有快照"),
        data_actions.add_parser(
            "backup", help="現在拍一份快照（不會被自動刪除）"
        ),
    ]
    restore = data_actions.add_parser(
        "restore", help="把資料庫與設定檔換回某一份快照（先停止網頁版）"
    )
    restore.add_argument("name", help="快照名稱（pyharness data list 看得到）")
    data_commands.append(restore)
    for command in data_commands:
        command.add_argument(
            "-p", "--project", default=argparse.SUPPRESS, help="專案資料夾"
        )

    knowledge = commands.add_parser("knowledge", help="檢查知識庫")
    knowledge.add_argument("-p", "--project", default=".", help="專案資料夾")
    knowledge.add_argument("query", nargs="?", help="要試著搜尋的內容")
    knowledge.add_argument(
        "-l", "--labels", help="只搜尋這些標籤（逗號分隔），模擬受限的 agent"
    )
    knowledge.add_argument(
        "-b",
        "--bases",
        help="只看這些知識庫（識別碼，逗號分隔）；預設是全部",
    )
    ontology = commands.add_parser(
        "ontology", help="檢查 ontology 的定義與綁定，或列出動作紀錄"
    )
    ontology.add_argument("-p", "--project", default=".", help="專案資料夾")
    ontology.add_argument(
        "action",
        nargs="?",
        choices=["check", "log", "candidates"],
        default="check",
        help="check：載入並列出每個綁定（預設）；log：最近的動作紀錄；"
        "candidates：回報的候選概念",
    )
    ontology.add_argument(
        "--reload", action="store_true", help="不管有沒有變動，全部重新載入"
    )
    return parser


def _command_new(args: argparse.Namespace) -> int:
    """建立新專案。"""
    created = scaffold.create_project(args.path)
    if not created:
        print("檔案都已存在，沒有建立任何東西。")
        return 0
    for path in created:
        print(f"建立 {path}")
    print(f"\n完成。接著執行：cd {args.path} && pyharness chat")
    return 0


def _command_memory(
    args: argparse.Namespace, loaded: project_lib.Project
) -> int:
    """查看、刪除或清空長期記憶。"""
    if loaded.memory is None:
        print(
            "這個專案沒有開啟長期記憶。要使用的話，在 harness.yaml 加上 "
            "memory: true"
        )
        return 1
    store = loaded.memory
    if args.action == "forget":
        try:
            item = store.remove(args.memory_id)
        except KeyError:
            print(f"找不到識別碼為 {args.memory_id} 的記憶", file=sys.stderr)
            return 1
        print(f"已刪除：{item.content}")
        return 0
    if args.action == "clear":
        print(f"已刪除 {store.clear()} 則記憶。")
        return 0
    items = store.items()
    if not items:
        print("目前沒有任何記憶。")
    for item in items:
        print(f"[{item.id}] {item.content}（{item.created_at}）")
    return 0


def _prepare_web_project(path: str) -> None:
    """資料夾是空的時，建立一個可以直接使用的助手專案。

    已經有檔案、卻沒有 harness.yaml 的資料夾不會動它：多半是指錯了位置，
    交給 load_project 回報錯誤。
    """
    root = pathlib.Path(path)
    if (root / project_lib.CONFIG_FILE).exists() or not scaffold.is_empty(root):
        return
    scaffold.create_assistant(root, sandbox=sandbox_lib.available())
    print(f"{root.resolve()} 是空的，已經建立一個可以直接使用的助手。")


def _prepare_web_data(path: str) -> None:
    """升級資料庫；換了版本時先自動快照（見 harness.web.datastore）。"""
    from harness.web import datastore

    root = pathlib.Path(path)
    if not (root / project_lib.CONFIG_FILE).exists():
        return
    for line in datastore.prepare(root).messages():
        print(line)


def _web_password(
    args: argparse.Namespace, loaded: project_lib.Project
) -> tuple[str | None, str]:
    """決定網頁版的密碼，回傳 (密碼, 給使用者看的說明)。

    只在本機使用、也沒有任何帳號時不需要登入。否則第一次啟動時用這組
    密碼建立管理者 admin：有設定環境變數時用它，沒有時自動產生一組並
    存在專案裡，之後每次啟動都會再顯示（admin 自己改過密碼後就不顯示）。
    """
    from harness.web import accounts
    from harness.web import server

    store = accounts.AccountStore.for_project(loaded.root)
    password = os.environ.get(WEB_PASSWORD_ENV) or None
    mode = server.auth_mode(
        store,
        host=args.host,
        password=password,
        allowed_hosts=args.allowed_host or [],
    )
    if mode == "local":
        return None, ""
    if password:
        return password, f"密碼是環境變數 {WEB_PASSWORD_ENV} 的值。"
    has_admin = any(
        user.is_admin and not user.disabled for user in store.list_users()
    )
    if has_admin:
        password = credentials.stored_web_password(loaded.root)
    else:
        password, _ = credentials.web_password(loaded.root)
    # 不把密碼印在 log：看得到 log（docker compose logs、systemd 日誌）的
    # 人不一定該是管理者。只說密碼存在哪裡，讀檔要有那台機器的權限。
    stored = (
        credentials.secrets_dir(loaded.root) / credentials.PASSWORD_FILE
    ).resolve()
    return password, (
        f"密碼是自動產生的，存在 {stored}"
        "（只有執行 pyharness 的使用者能讀）。\n"
        f"查看：cat {stored}"
        f"（Docker：docker compose exec harness cat {stored}）\n"
        f"要用自己的密碼請設定環境變數 {WEB_PASSWORD_ENV}，"
        "或登入後在網頁上修改。"
    )


def _login_note(root: pathlib.Path, password: str | None, note: str) -> str:
    """啟動後給管理者看的登入說明。"""
    from harness.web import accounts
    from harness.web import server

    store = accounts.AccountStore.for_project(root)
    admin = server.ADMIN_USERNAME
    if password and store.authenticate(admin, password) is not None:
        return f"需要登入：管理者帳號 {admin}，{note}"
    return (
        "需要登入：請用自己的帳號登入。忘記密碼時，管理者可以用 "
        "pyharness user passwd <名稱> 重設。"
    )


def _command_web(args: argparse.Namespace, loaded: project_lib.Project) -> int:
    """啟動網頁版，直到使用者按 Ctrl-C。"""
    # aiohttp 只有網頁版用得到，延後到這裡才載入。
    from harness import web
    from harness.web import accounts
    from harness.web import config
    from harness.web import folders
    from harness.web import server

    password, password_note = _web_password(args, loaded)
    store = accounts.AccountStore.for_project(loaded.root)
    mode = server.auth_mode(
        store,
        host=args.host,
        password=password,
        allowed_hosts=args.allowed_host or [],
    )

    if mode == "accounts":
        # 金鑰在這個行程的環境變數裡：別讓同一個使用者的其他程式讀到。
        credentials.protect_process()

    proxies = [
        *(args.trusted_proxy or []),
        os.environ.get(server.TRUSTED_PROXIES_ENV, ""),
    ]

    def ready(url: str) -> None:
        print(f"{loaded.name} 的網頁版已啟動：{url}")
        if mode == "accounts":
            print(_login_note(loaded.root, password, password_note))
            notice = folders.legacy_shared_notice(
                loaded.root, config.read_config(loaded.root)
            )
            if notice:
                print(notice)
        agent = loaded.agents[loaded.default_agent]
        if not providers.is_ready(agent.model or llm.default_model()):
            print(
                "還沒有設定模型的金鑰：打開網頁後到管理平台（/admin/model）選供應商、貼上金鑰。"
            )
        print("按 Ctrl-C 結束。", flush=True)

    try:
        asyncio.run(
            web.serve(
                loaded,
                host=args.host,
                port=args.port,
                on_ready=ready,
                password=password,
                allowed_hosts=args.allowed_host or [],
                max_upload_bytes=args.max_upload_mb * 1024 * 1024,
                trusted_proxies=proxies,
            )
        )
    except KeyboardInterrupt:
        print()
    except OSError as error:
        raise RuntimeError(
            f"無法在 {args.host}:{args.port} 啟動：{error}"
        ) from error
    return 0


def _command_data(args: argparse.Namespace) -> int:
    """網頁版資料的版本與快照。"""
    from harness.web import datastore

    root = pathlib.Path(args.project)
    if not (root / project_lib.CONFIG_FILE).exists():
        print(
            f"錯誤：{root.resolve()} 裡沒有 {project_lib.CONFIG_FILE}，"
            "請用 -p 指定專案資料夾",
            file=sys.stderr,
        )
        return 1
    action = args.action or "status"
    try:
        if action == "reconcile":
            import json

            from harness.web import reconciliation

            count = 0
            for row in reconciliation.findings(root):
                print(json.dumps(row))
                count += 1
            print(
                f"待對帳 {count} 筆。仍須核對呼叫端與外部操作紀錄。",
                file=sys.stderr,
            )
            return 2 if count else 0
        if action == "backup":
            snapshot = datastore.create_snapshot(root)
            print(
                f"已備份資料庫與設定：{snapshot.path}（{_size(snapshot.size)}）"
            )
            print("手動快照不會被自動刪除，不需要時請自己刪掉這個資料夾。")
            return 0
        if action == "restore":
            before = datastore.restore(root, args.name)
            print(f"已還原快照 {args.name}。")
            print(f"還原前的狀態另外存成 {before.name}，需要時可以再換回來。")
        elif action == "invalidate-access":
            datastore.invalidate_restored_access(root)
        if action in ("restore", "invalidate-access"):
            print(
                "已清除登入並撤銷應用金鑰。請先複核帳號、密碼、權限及外部"
                "操作紀錄，再開放服務與發新金鑰。勿自動重送舊任務。"
            )
            return 0
    except (datastore.DataError, sqlite3.Error, OSError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
    if action == "status":
        current = datastore.schema_version(root)
        print(
            f"資料庫版本：第 {current} 版"
            f"（這版程式：第 {datastore.SCHEMA_VERSION} 版）"
        )
        print(f"程式版本：{datastore.app_version()}")
        if current > datastore.SCHEMA_VERSION:
            print("資料比這版程式新，網頁版不會啟動；請換回新版或還原快照。")
        elif current < datastore.SCHEMA_VERSION:
            print("下次啟動網頁版時會先自動快照，再升級資料庫。")
    snapshots = datastore.list_snapshots(root)
    if not snapshots:
        print("還沒有任何快照。")
        return 0
    print("快照（新的在前）：")
    for item in snapshots:
        when = datetime.datetime.fromtimestamp(item.created_at).strftime(
            "%Y-%m-%d %H:%M"
        )
        kind = "自動" if item.automatic else "手動"
        print(
            f"  {item.name}  {when}  {kind}  資料庫第 {item.schema_version} 版"
            f"  {_size(item.size)}  {item.reason}"
        )
    return 0


def _size(size: int) -> str:
    """位元組數轉成好讀的大小。"""
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def _command_user(args: argparse.Namespace) -> int:
    """管理網頁版的帳號（存在專案的 .harness/harness.db）。"""
    from harness.web import accounts

    root = pathlib.Path(args.project)
    if not (root / project_lib.CONFIG_FILE).exists():
        print(
            f"錯誤：{root.resolve()} 裡沒有 {project_lib.CONFIG_FILE}，"
            "請用 -p 指定專案資料夾",
            file=sys.stderr,
        )
        return 1
    store = accounts.AccountStore.for_project(root)
    try:
        if args.action == "list":
            return _list_users(store)
        if args.action == "add":
            had_users = store.has_users()
            role = "admin" if args.admin else "member"
            user, password = store.create_user(args.username, args.name, role)
            label = "管理者" if user.is_admin else "成員"
            print(f"已建立{label} {user.username}（{user.display_name}）")
            print(f"密碼：{password}")
            print("密碼只會顯示這一次，請交給本人；登入後可以自己修改。")
            if not had_users:
                print(
                    "這是第一個帳號：網頁版之後要登入才能使用（重新啟動後"
                    "生效）。"
                )
            if not had_users and not user.is_admin:
                print(
                    "還沒有管理者：下次啟動網頁版時會建立管理者 admin，"
                    "密碼和目前的網頁密碼相同。"
                )
            return 0
        user = store.find_user(args.username)
        if user is None:
            print(f"錯誤：沒有 {args.username} 這個帳號", file=sys.stderr)
            return 1
        if args.action == "passwd":
            password = accounts.generate_password()
            store.set_password(user.id, password)
            print(f"{user.username} 的新密碼：{password}")
            print("原本的登入都已經失效。密碼只會顯示這一次。")
            return 0
        disabled = args.action == "disable"
        store.update_user(user.id, disabled=disabled)
        print(f"已{'停用' if disabled else '啟用'} {user.username}")
        return 0
    except accounts.AccountError as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1


def _list_users(store) -> int:
    """印出所有帳號。"""
    users = store.list_users()
    if not users:
        print("還沒有任何帳號；網頁版只在本機使用時不需要登入。")
        return 0
    for user in users:
        role = "管理者" if user.is_admin else "成員"
        state = "（停用）" if user.disabled else ""
        seen = "從未登入"
        if user.last_seen_at is not None:
            seen = "最後使用 " + datetime.datetime.fromtimestamp(
                user.last_seen_at
            ).strftime("%Y-%m-%d %H:%M")
        print(f"{user.username}\t{user.display_name}\t{role}{state}\t{seen}")
    return 0


def _command_sandbox_runner(args: argparse.Namespace) -> int:
    """啟動沙盒服務（見 sandbox_runner），直到被停止。"""
    from harness import sandbox_runner

    try:
        sandbox_runner.serve(args.host, args.port)
    except ValueError as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
    return 0


def _command_sandbox(
    args: argparse.Namespace, loaded: project_lib.Project
) -> int:
    """在沙盒裡跑一段檢查程式，確認 Docker、映像檔與限制都正常。"""
    box = loaded.sandbox
    if box is None:
        print(
            "這個專案沒有設定沙盒。要使用的話，在 harness.yaml 加上 "
            "sandbox 區塊。"
        )
        return 1
    network = "允許" if box.network else "關閉"
    if box.runner:
        print(f"沙盒服務：{box.runner}（映像檔與 runtime 由服務決定）")
    else:
        print(f"映像檔：{box.image}")
        if box.runtime:
            print(f"runtime：{box.runtime}")
    print(f"掛載：{box.workspace} → {sandbox_lib.CONTAINER_WORKDIR}")
    print(
        f"限制：{box.timeout_seconds:g} 秒、記憶體 {box.memory}、"
        f"CPU {box.cpus:g}、網路{network}"
    )
    if hasattr(os, "getuid") and os.getuid() == 0:
        print(
            "  ⚠ 目前以 root 執行，容器裡的程式也會是 root。建議用一般使用者"
            "執行 pyharness。"
        )
    print("\n執行檢查程式…")
    result = asyncio.run(box.run(_SANDBOX_CHECK))
    if result.timed_out:
        print(f"✗ 超過 {box.timeout_seconds:g} 秒沒有結束")
        return 1
    if result.exit_code != 0:
        print(f"✗ 執行失敗（結束代碼 {result.exit_code}）")
        print(sandbox_lib.format_output(result))
        return 1
    print(result.stdout.rstrip())
    print("\n✓ 沙盒可以正常使用")
    return 0


# 在沙盒裡印出 Python 版本與可用的常見套件。只看檔案在不在會漏掉「裝了
# 但跑不起來」的情況（例如 node 少了它需要的函式庫、Playwright 沒有下載
# 瀏覽器），所以 node 實際執行一次、瀏覽器檢查下載的資料夾。
_SANDBOX_CHECK_TOOLS = """
import glob, importlib.util, os, shutil, subprocess, sys
def runs(*command):
    try:
        done = subprocess.run(command, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0
def has_browser():
    folder = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.expanduser(
        "~/.cache/ms-playwright"
    )
    return bool(glob.glob(os.path.join(folder, "chromium*")))
print("Python", sys.version.split()[0])
names = ["pandas", "numpy", "openpyxl", "pdfplumber", "docx", "matplotlib"]
found = [n for n in names if importlib.util.find_spec(n)]
missing = [n for n in names if n not in found]
print("已安裝：", "、".join(found) or "（無）")
if missing:
    print("未安裝：", "、".join(missing))
# 內建的 xlsx、docx、pptx、pdf skills 需要的工具與腳本。
tools = ["soffice", "node", "pandoc", "qpdf", "pdftoppm", "tesseract"]
lacking = [n for n in tools if shutil.which(n) is None]
if "node" not in lacking and not runs("node", "--version"):
    lacking.append("node（已安裝但無法執行）")
modules = ["pypdf", "reportlab"]
lacking += [n for n in modules if not importlib.util.find_spec(n)]
if not os.path.isdir("/opt/skills"):
    lacking.append("/opt/skills（skill 腳本）")
if lacking:
    print("文件 skills 缺少：", "、".join(lacking))
else:
    print("文件 skills（xlsx、docx、pptx、pdf）：工具齊全")
# 其他需要沙盒的內建 skills。
others = {
    "webapp-testing（Playwright）": importlib.util.find_spec("playwright"),
    "webapp-testing（Chromium）": has_browser(),
    "mcp-builder（Python mcp）": importlib.util.find_spec("mcp"),
    "web-artifacts-builder（專案範本）": os.path.isdir(
        "/opt/web-artifact/node_modules"
    ),
    "algorithmic-art（p5.js）": os.path.isfile(
        "/usr/local/lib/node_modules/p5/lib/p5.min.js"
    ),
}
absent = [name for name, ok in others.items() if not ok]
if absent:
    print("其他 skills 缺少：", "、".join(absent))
else:
    print("其他 skills（網頁應用、網頁測試、MCP、演算法藝術）：工具齊全")
"""

# 確認網路與寫入的限制。
_SANDBOX_CHECK_LIMITS = """
import os, socket
try:
    socket.create_connection(("pypi.org", 443), timeout=3).close()
    print("網路：可以連線")
except OSError:
    print("網路：無法連線")
print("工作目錄可寫入：", "是" if os.access(".", os.W_OK) else "否")
"""

_SANDBOX_CHECK = _SANDBOX_CHECK_TOOLS + _SANDBOX_CHECK_LIMITS


def _command_knowledge(
    args: argparse.Namespace, loaded: project_lib.Project
) -> int:
    """顯示每個知識庫的索引概況，有查詢時再列出合併後的搜尋結果。"""
    bases = loaded.knowledge_bases
    if not bases:
        print("這個專案沒有知識庫。建立 knowledge/ 資料夾並放入文件即可。")
        return 1
    if args.bases:
        wanted = [item.strip() for item in args.bases.split(",") if item]
        unknown = [item for item in wanted if item not in bases]
        if unknown:
            print(f"沒有這些知識庫：{unknown}，可用的有：{list(bases)}")
            return 1
        bases = {key: bases[key] for key in wanted}
    labels = None
    if args.labels is not None:
        labels = [item.strip() for item in args.labels.split(",") if item]
    return asyncio.run(
        _show_knowledge(list(bases.values()), args.query, labels)
    )


def _command_ontology(
    args: argparse.Namespace, loaded: project_lib.Project
) -> int:
    """檢查 ontology：定義檔、每個綁定載入的筆數與警告、動作紀錄。"""
    ontology = loaded.ontology
    if ontology is None:
        print("這個專案沒有 ontology。建立 ontology/ 資料夾並放入定義檔即可。")
        return 1
    if args.action == "log":
        for entry in ontology.store.actions():
            when = datetime.datetime.fromtimestamp(entry.at)
            print(
                f"#{entry.seq} {when:%Y-%m-%d %H:%M} {entry.actor or '本機'} "
                f"{entry.action} {entry.target} [{entry.status}]"
                f"\n    理由：{entry.reason}\n    結果：{entry.result[:200]}"
            )
        return 0
    if args.action == "candidates":
        for item in ontology.store.candidates():
            module = item["module"] or "未指定"
            print(
                f"#{item['seq']} {item['concept']}（{module}）"
                f"：{item['description']}"
            )
        return 0
    schema = ontology.schema
    print(
        f"模組 {len(schema.modules)} 個、型別 {len(schema.types)} 個、"
        f"關係 {len(schema.relations)} 個、動作 {len(schema.actions)} 個、"
        f"指標 {len(schema.metrics)} 個"
    )
    states = asyncio.run(ontology.sync(force=args.reload))
    problems = 0
    for state in states:
        print(f"- {state.name}：物件 {state.objects} 筆、關係 {state.links} 條")
        for warning in state.warnings:
            problems += 1
            print(f"    ⚠ {warning}")
    for binding, rel, to_type, ids in ontology.store.dangling_links():
        problems += 1
        label = (
            schema.types[to_type].label if to_type in schema.types else to_type
        )
        shown = "、".join(ids[:8]) + ("…" if len(ids) > 8 else "")
        print(
            f"⚠ {binding} 的關係 {rel} 有 {len(ids)} 個{label}不存在：{shown}"
        )
    if problems:
        print(f"共 {problems} 個警告。")
    return 0


_SEARCH_LABELS = {
    "keyword": "關鍵字（精確比對）",
    "bm25": "演算法（BM25）",
    "hybrid": "BM25 + 語意（embedding）",
}


async def _show_knowledge(
    bases: list[knowledge_lib.KnowledgeBase],
    query: str | None,
    labels: list[str] | None,
) -> int:
    """印出每個知識庫的概況與搜尋結果。"""
    for base in bases:
        stats = await base.knowledge.stats()
        mode = _SEARCH_LABELS[base.knowledge.search_mode]
        if stats["reranker"]:
            mode += "，再用 reranker 重新排序"
        if len(bases) > 1:
            print(f"【{base.name}】（{base.id}）")
        print(
            f"{stats['sources']} 個檔案、{stats['chunks']} 個片段，"
            f"檢索方式：{mode}"
        )
        thresholds = []
        if stats["min_similarity"] is not None:
            thresholds.append(f"相似度 ≥ {stats['min_similarity']}")
        if stats["min_rerank_score"] is not None:
            thresholds.append(f"rerank ≥ {stats['min_rerank_score']}")
        if thresholds:
            print(f"門檻：{'、'.join(thresholds)}")
        for warning in stats["warnings"]:
            print(f"  ⚠ {warning}")
    if not query:
        return 0
    hits = await knowledge_lib.search_bases(bases, query, labels=labels)
    print()
    print(knowledge_lib.format_hits(hits, show_scores=True))
    return 0


def _command_agent(
    args: argparse.Namespace, loaded: project_lib.Project
) -> int:
    """chat 與 run 共用的流程。"""
    agent = _pick_agent(loaded, args.agent, args.model)
    session = _open_session(loaded, args.resume, args.resume_latest)
    permissions = dataclasses.replace(loaded.permissions)
    if args.bypass:
        permissions.mode = "bypass"
    if sys.stdin.isatty():
        permissions.approver = _ask_user

    # 整個聊天過程共用同一個事件迴圈，模型的連線才能重複使用。
    with asyncio.Runner() as runner:

        def turn(user_input: str) -> bool:
            """執行一輪對話，回傳是否正常跑完（沒有被 Ctrl-C 中斷）。"""
            if user_input == _COMPACT_COMMAND:
                job = _compact_now(agent, session, loaded)
            else:
                job = _run_turn(agent, user_input, session, permissions, loaded)
            try:
                runner.run(job)
            except KeyboardInterrupt:
                print("\n  ⚠ 已中斷這一輪。")
                return False
            # 模型或網路出錯時顯示原因並讓使用者可以繼續對話，而不是
            # 讓整個聊天結束；錯誤種類取決於所用的模型供應商。
            except Exception as error:  # noqa: BLE001
                print(f"\n  ✗ {type(error).__name__}: {error}")
                return False
            return True

        if args.command == "run":
            return 0 if turn(args.prompt) else 1
        print(f"{loaded.name} / {agent.name}（session {session.id}）")
        print(
            "輸入訊息開始對話，/compact 壓縮對話，/exit 離開，"
            "Ctrl-C 中斷目前這一輪。"
        )
        _chat_loop(turn)
    return 0


def _chat_loop(turn: Callable[[str], bool]) -> None:
    """反覆讀取使用者輸入並執行，直到使用者離開。"""
    while True:
        try:
            user_input = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if user_input in _EXIT_COMMANDS:
            return
        if user_input:
            turn(user_input)


def _pick_agent(
    loaded: project_lib.Project, name: str | None, model: str | None
) -> agents.Agent:
    """依命令列參數選出要執行的 agent。"""
    name = name or loaded.default_agent
    if name not in loaded.agents:
        raise ValueError(
            f"沒有 {name} 這個 agent，可用的有：{list(loaded.agents)}"
        )
    if model:
        # 對話可能轉交給別的 agent，所以整個專案的 agent 都改用這個模型。
        for item in loaded.agents.values():
            item.model = model
    return loaded.agents[name]


def _open_session(
    loaded: project_lib.Project, session_id: str | None, use_latest: bool
) -> sessions.Session:
    """建立新的 session，或依 --resume / --continue 讀取既有的。"""
    if session_id:
        return sessions.load(loaded.sessions_dir, session_id)
    if not use_latest:
        return sessions.create(loaded.sessions_dir)
    found = sessions.latest(loaded.sessions_dir)
    if found is None:
        raise ValueError("這個專案還沒有任何 session 可以接續")
    return found


async def _run_turn(
    agent: agents.Agent,
    user_input: str,
    session: sessions.Session,
    permissions: permissions_lib.Permissions,
    loaded: project_lib.Project,
) -> None:
    """執行一輪對話，並把過程印到終端機。"""
    at_line_start = True
    async for event in loop.run_stream(
        agent,
        user_input,
        session=session,
        permissions=permissions,
        workdir=loaded.root,
        hooks=loaded.hooks,
        memory=loaded.memory,
        compaction=loaded.compaction,
    ):
        if event.type == "text_delta":
            print(event.data["text"], end="", flush=True)
            at_line_start = event.data["text"].endswith("\n")
            continue
        if not at_line_start:
            print()
            at_line_start = True
        if event.type == "tool_call":
            call = event.data["call"]
            print(f"  ⚙ {call.name}({loop.format_arguments(call)})")
        elif event.type == "tool_result" and event.data["result"].is_error:
            print(f"  ✗ {event.data['result'].output}")
        elif event.type == "handoff":
            print(f"  → 對話轉交給 {event.data['to']}")
        elif event.type == "compaction":
            _print_compaction(event.data["result"])
        elif event.type == "compaction_failed":
            print(f"  ⚠ 自動壓縮失敗：{event.data['error']}")
        elif event.type == "subagent":
            _print_subagent_progress(event)
        elif event.type == "run_end":
            _print_stop_notice(event.data["result"])


def _print_subagent_progress(event: datatypes.Event) -> None:
    """印出 subagent 呼叫的工具與錯誤，縮排表示它在哪一層。

    subagent 的文字回覆不逐字印出：最後的回覆會當成工具結果交回上一層，
    由上一層的 agent 整理後回答。
    """
    inner = event.data["event"]
    indent = "  " * (len(event.data["path"]) + 1)
    agent = event.data["agent"]
    if inner.type == "tool_call":
        call = inner.data["call"]
        arguments = loop.format_arguments(call)
        print(f"{indent}↳ {agent} ⚙ {call.name}({arguments})")
    elif inner.type == "tool_result" and inner.data["result"].is_error:
        print(f"{indent}↳ {agent} ✗ {inner.data['result'].output}")


async def _compact_now(
    agent: agents.Agent, session: sessions.Session, loaded: project_lib.Project
) -> None:
    """處理聊天中的 /compact。"""
    try:
        result = await loop.compact(
            agent,
            session,
            settings=loaded.compaction,
            memory=loaded.memory,
        )
    except compaction_lib.CompactionError as error:
        print(f"  ✗ 壓縮失敗：{error}")
        return
    if result is None:
        print("  對話還很短，沒有可以壓縮的內容。")
        return
    _print_compaction(result)


def _print_compaction(result: compaction_lib.CompactionResult) -> None:
    """顯示壓縮了多少內容。"""
    parts = []
    if result.summarized:
        parts.append(f"摘要了 {result.summarized} 則較早的訊息")
    if result.pruned:
        parts.append(f"修剪了 {result.pruned} 個超大的工具結果")
    detail = "、".join(parts) or "沒有變動"
    print(
        f"  ⟳ 對話已壓縮：{detail}"
        f"（約 {result.tokens_before:,} → {result.tokens_after:,} tokens）"
    )


def _print_stop_notice(result: datatypes.RunResult) -> None:
    """不是正常結束時，告訴使用者原因。"""
    # 被防護擋下時，原因已經當成回覆印出來了。
    if result.stop_reason in ("end_turn", "blocked"):
        return
    notices = {
        "max_turns": "已達到單次對話的工具呼叫輪數上限，可以再傳訊息讓它繼續。",
        "max_tokens": "回覆達到長度上限而被截斷。",
    }
    notice = notices.get(result.stop_reason, f"模型停止：{result.stop_reason}")
    print(f"  ⚠ {notice}")


async def _ask_user(call: datatypes.ToolCall, target: tools_lib.Tool) -> bool:
    """在終端機詢問使用者是否同意執行工具。"""
    question = (
        f"  ? 允許執行 {target.name}({loop.format_arguments(call)}) 嗎？[y/N] "
    )
    # 確認時沒有其他工具在執行，直接在主執行緒讀取輸入即可。
    answer = input(question)
    return answer.strip().lower() in ("y", "yes")


if __name__ == "__main__":
    sys.exit(main())
