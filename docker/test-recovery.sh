#!/usr/bin/env bash
# 只使用 Docker 新建的匿名資料卷。映像檔須已在本機，程式不連外。
set -euo pipefail
old=${1:?用法: bash docker/test-recovery.sh 舊映像檔 新映像檔}
new=${2:?缺少新映像檔}
docker image inspect "$old" "$new" >/dev/null
source_volume=$(docker volume create)
copy_volume=
cleanup() {
    docker volume rm "$source_volume" >/dev/null
    if [[ -n "$copy_volume" ]]; then docker volume rm "$copy_volume" >/dev/null; fi
}
trap cleanup EXIT
copy_volume=$(docker volume create)

# 在容器內用 HTTP 確認舊 cookie、應用金鑰及使用者檔案，不開放主機埠。
probe() {
    docker run --rm -i --network none --pull never -v "$1:/assistant" \
        -e LITELLM_LOCAL_MODEL_COST_MAP=True "$2" python - "$3" <<'PY'
import json, secrets, subprocess, sys, time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from harness.web import accounts, audit, datastore, server, services

root = Path("/assistant")
state = root / "probe.json"
stage = sys.argv[1]
if stage == "seed":
    assert not list(root.iterdir())
    (root / "agents").mkdir()
    (root / "agents/main.md").write_text("---\nname: main\ntools: []\n---\nTest")
    (root / "harness.yaml").write_text("name: test\ndefaultAgent: main\n")
    store = accounts.AccountStore.for_project(root)
    for user, role in [("author", "member"), ("admin", "admin")]:
        store.create_user(user, None, role, secrets.token_urlsafe())
else:
    store = accounts.AccountStore.for_project(root)

def api(path, cookie, body=None):
    request = Request("http://127.0.0.1:4321/api/" + path,
                      headers={"Cookie": server.COOKIE + "=" + cookie,
                               "Content-Type": "application/json"},
                      data=None if body is None else json.dumps(body).encode())
    with urlopen(request, timeout=5) as response:
        return json.load(response)

web = subprocess.Popen(["pyharness", "web", "-p", str(root)],
                       stdout=subprocess.DEVNULL)
try:
    for _ in range(150):
        assert web.poll() is None, "Web exited"
        try:
            with urlopen("http://127.0.0.1:4321/", timeout=2) as page:
                assert page.status == 200
            break
        except URLError:
            time.sleep(.1)
    else:
        raise RuntimeError("Web startup timeout")
    admin = store.find_user("admin")
    if stage == "seed":
        cookie = store.create_login(admin.id)
        author = store.create_login(store.find_user("author").id)
        draft = api("agents", author, {"name":"probe","instructions":"Test"})
        api("agents/"+draft["id"]+"/submit", author, {"updatedAt":draft["updatedAt"]})
        item, = api("admin/releases",cookie)["releases"]
        api("admin/releases/"+item["id"],cookie,
            {"revision":item["revision"],"action":"approve","groupId":"everyone"})
        release, = api("admin/releases",cookie)["releases"]
        key = api("admin/apps",cookie,{"name":"test","days":1,
                  "releaseId":item["id"],"revision":release["publication"]})
        state.write_text(json.dumps([cookie,key["token"]]))
        private = root / "private" / admin.id
        private.mkdir(parents=True, exist_ok=True)
        (private / "sample.txt").write_text("original")
    cookie, token = json.loads(state.read_text())
    assert (root/"private"/admin.id/"sample.txt").read_text() == "original"
    restored = stage == "restored"
    try:
        api("admin/apps",cookie)
        assert not restored, "old login survived"
    except HTTPError as exc:
        assert restored and exc.code == 401
    log = audit.AuditLog.for_project(root)
    assert log.verify()["ok"]
    app = services.ServiceStore(log).authenticate("Bearer "+token)
    assert (app is None) == restored, "wrong credential state"
    assert api("admin/apps",store.create_login(admin.id))["apps"][0]["status"] == (
        "revoked" if restored else "active")
    print(stage, datastore.app_version(), "HTTP, account, app, audit, file OK")
finally:
    web.terminate()
    web.wait(timeout=15)
PY
}
probe "$source_volume" "$old" seed
docker run --rm --network none -v "$source_volume:/assistant:ro" \
    --entrypoint tar "$old" -czpf - -C /assistant . |
    docker run --rm -i --network none -v "$copy_volume:/assistant" \
        --entrypoint tar "$new" -xzpf - -C /assistant
probe "$source_volume" "$new" upgrade
probe "$source_volume" "$old" rollback
for action in invalidate-access reconcile; do
    docker run --rm --network none -v "$copy_volume:/assistant" \
        "$new" pyharness data "$action" -p /assistant
done
probe "$copy_volume" "$new" restored
probe "$source_volume" "$new" original
