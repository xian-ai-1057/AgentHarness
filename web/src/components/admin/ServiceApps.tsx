import { useCallback, useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";
import type {
  ReleaseCatalog,
  ServiceApp,
} from "../../../../src/web/protocol.ts";
import { api } from "../../api.ts";
import { ConfirmDialog, Modal } from "../shell/Dialog.tsx";
import { Field } from "../shell/Field.tsx";
import { IssuedSecret } from "../shell/IssuedSecret.tsx";
import { showToast } from "../shell/toast.tsx";
import { formatTime } from "./auditFormat.ts";

const statuses = {
  active: "有效",
  revoked: "已撤銷",
  expired: "已過期",
  inactive: "版本已失效",
};

export function ServiceApps({ queue }: { queue: ReleaseCatalog }) {
  const [apps, setApps] = useState<ServiceApp[]>([]);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [rotating, setRotating] = useState<ServiceApp>();
  const [days, setDays] = useState("");
  const [revoking, setRevoking] = useState<ServiceApp>();
  const [secret, setSecret] = useState("");
  const labels = new Map(
    queue.releases.map((r) => [
      r.id,
      `${r.agent.name} · v${r.version} · ${r.author} · ${queue.groups[r.groupId ?? ""] ?? "群組已刪除"}`,
    ]),
  );
  const load = useCallback(async () => {
    try {
      setApps((await api.serviceApps()).apps);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    if (queue) void load();
  }, [load, queue]);
  const published = queue.releases.filter(
    (r) => r.status === "published" && r.groupId && queue.groups[r.groupId],
  );
  return (
    <section aria-label="應用金鑰">
      <p className="help">
        換發保留原應用和任務紀錄。簽發會建立獨立應用，限用一個已發布版本。換版後需重新簽發。需要人工核准的工具會被拒絕。
      </p>
      <div className="agent-card-actions">
        <button
          type="button"
          className="btn btn-outline btn-sm"
          disabled={!published.length}
          onClick={() => setCreating(true)}
        >
          簽發應用金鑰
        </button>
        {!published.length && (
          <span className="subtle">請先發布團隊 Agent。</span>
        )}
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      <ul className="member-list">
        {apps.map((a) => (
          <li key={a.id} className="member-row">
            <div className="member-main">
              <div className="member-name">
                <strong>{a.name}</strong>
                <span className="badge badge-muted">{statuses[a.status]}</span>
              </div>
              <div className="member-meta">
                {labels.get(a.releaseId)} · 執行與查詢{a.canCancel && "、取消"}
              </div>
              <div className="member-meta">
                {formatTime(a.expiresAt)} 到期 · {a.id.slice(-8)} · 金鑰版本{" "}
                {a.keyVersion}
              </div>
            </div>
            {a.status === "active" && (
              <div className="agent-card-actions">
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  onClick={() => {
                    setDays("");
                    setRotating(a);
                  }}
                >
                  換發
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  onClick={() => setRevoking(a)}
                >
                  撤銷
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {creating &&
        createPortal(
          <IssueForm
            queue={{ ...queue, releases: published }}
            labels={labels}
            close={() => setCreating(false)}
            issued={(token) => {
              setCreating(false);
              setSecret(token);
              void load();
            }}
          />,
          document.body,
        )}
      {secret &&
        createPortal(
          <IssuedSecret
            title="保存應用金鑰"
            label="應用金鑰"
            secret={secret}
            note="只顯示這一次。請存入應用後端的秘密管理服務，勿放入前端程式或訊息。使用 Authorization 標頭呼叫 POST /api/v1/runs。"
            onClose={() => setSecret("")}
          />,
          document.body,
        )}
      {rotating &&
        createPortal(
          <ConfirmDialog
            title={`換發「${rotating.name}」的金鑰？`}
            confirmLabel="確認換發"
            disabled={days !== "" && !/^([1-9]|[1-8][0-9]|90)$/.test(days)}
            onClose={() => setRotating(undefined)}
            onConfirm={async () => {
              const result = await api.rotateApp(
                rotating,
                days ? Number(days) : undefined,
              );
              setSecret(result.token);
              void load();
            }}
          >
            <p>
              {labels.get(rotating.releaseId)} · 應用 {rotating.id.slice(-8)}
            </p>
            <p>
              舊金鑰立即失效。新金鑰可查詢原有結果，沿用原權限和請求識別碼。已受理與排隊中的任務會繼續執行。
            </p>
            <Field
              label="新有效天數（選填）"
              inputMode="numeric"
              value={days}
              onChange={(e) => setDays(e.target.value)}
              hint={`留白保留原期限 ${formatTime(rotating.expiresAt)}。填 1 至 90 天會從現在起重新計算，包含進行中的任務。`}
            />
          </ConfirmDialog>,
          document.body,
        )}
      {revoking &&
        createPortal(
          <ConfirmDialog
            title={`撤銷「${revoking.name}」的金鑰？`}
            confirmLabel="確認撤銷"
            onClose={() => setRevoking(undefined)}
            onConfirm={async () => {
              await api.revokeApp(revoking.id);
              showToast("已撤銷金鑰");
              await load();
            }}
          >
            會撤銷此應用目前的金鑰，包含剛換發的金鑰，並停止所有執行中與排隊中的任務及結果查詢。此動作無法復原。
          </ConfirmDialog>,
          document.body,
        )}
    </section>
  );
}

function IssueForm({
  queue,
  labels,
  close,
  issued,
}: {
  queue: ReleaseCatalog;
  labels: Map<string, string>;
  close: () => void;
  issued: (token: string) => void;
}) {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState("");
  const release = queue.releases.find((r) => r.id === selected);
  return (
    <Modal
      className="confirm-dialog"
      labelledBy={id}
      onClose={() => {
        if (!busy) close();
      }}
    >
      <h2 id={id} className="dialog-title">
        簽發應用金鑰
      </h2>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (!release || busy) return;
          const data = new FormData(e.currentTarget);
          setBusy(true);
          try {
            const response = await api.issueApp({
              name: String(data.get("name")),
              days: Number(data.get("days")),
              releaseId: release.id,
              revision: release.publication,
              canCancel: data.has("cancel"),
            });
            issued(response.token);
          } catch (e) {
            setError((e as Error).message);
            setBusy(false);
          }
        }}
      >
        <div className="dialog-body">
          <Field
            label="應用名稱"
            name="name"
            required
            maxLength={64}
            placeholder="例如 內部知識查詢"
          />
          <div className="form-row field-row">
            <label htmlFor={`${id}-agent`}>版本與授權群組</label>
            <select
              id={`${id}-agent`}
              className="field"
              required
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              <option value="">選擇已發布版本</option>
              {queue.releases.map((r) => (
                <option key={r.id} value={r.id}>
                  {labels.get(r.id)}
                </option>
              ))}
            </select>
          </div>
          <Field
            label="有效天數"
            name="days"
            type="number"
            required
            min={1}
            max={90}
            defaultValue={30}
          />
          <label>
            <input type="checkbox" name="cancel" /> 允許取消自己的任務
          </label>
          <p className="help">
            此應用可執行與查詢自己的任務。工具、技能及知識庫會依選定群組的權限限制。
          </p>
          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}
        </div>
        <div className="dialog-actions">
          <button
            type="button"
            disabled={busy}
            className="btn btn-outline"
            onClick={close}
          >
            取消
          </button>
          <button
            type="submit"
            disabled={busy || !release}
            className="btn btn-accent"
          >
            確認簽發
          </button>
        </div>
      </form>
    </Modal>
  );
}
