import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import type {
  AgentRelease,
  ReviewAction,
  ReviewQueue,
} from "../../../../src/web/protocol.ts";
import { api } from "../../api.ts";
import { refreshProject } from "../../store.ts";
import { ConfirmDialog } from "../shell/Dialog.tsx";
import { showToast } from "../shell/toast.tsx";
import { formatTime } from "./auditFormat.ts";
import { ServiceApps } from "./ServiceApps.tsx";

const labels = {
  approve: "核准發布",
  reject: "退回",
  restore: "復原此版本",
  retire: "下架",
};
const statuses = {
  pending: "待審",
  published: "已發布",
  rejected: "已退回",
  retired: "已下架",
};

export function TeamReleases({ userId }: { userId?: string }) {
  const [data, setData] = useState<ReviewQueue>();
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"pending" | "published" | "history" | "apps">(
    "pending",
  );
  const load = useCallback(async () => {
    try {
      setData(await api.reviewQueue());
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  const rows = data?.releases.filter((r) =>
    tab === "history"
      ? ["rejected", "retired"].includes(r.status)
      : r.status === tab,
  );
  return (
    <section aria-label="團隊 Agent" className="team-releases">
      <div className="members-head">
        <div>
          <h2>團隊 Agent</h2>
          <p className="lead">
            由另一位管理者審核，發布到一個群組。使用時沿用成員自己的權限。
          </p>
        </div>
        <button type="button" className="btn btn-outline btn-sm" onClick={load}>
          重新整理
        </button>
      </div>
      <div className="agent-card-actions">
        {(["pending", "published", "history", "apps"] as const).map((t) => (
          <button
            key={t}
            type="button"
            aria-pressed={t === tab}
            className={`btn btn-sm ${tab === t ? "btn-accent" : "btn-outline"}`}
            onClick={() => setTab(t)}
          >
            {t === "apps"
              ? "應用金鑰"
              : t === "history"
                ? "歷史版本"
                : statuses[t]}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {data && tab === "apps" && <ServiceApps queue={data} />}
      {data &&
        tab !== "apps" &&
        rows &&
        (rows.length ? (
          <ul className="member-list">
            {rows.map((r) => (
              <ReviewRow
                key={r.id + r.revision}
                row={r}
                groups={data.groups}
                own={r.ownerId === userId}
                active={data.releases.find(
                  (a) => a.agentId === r.agentId && a.status === "published",
                )}
                reload={load}
              />
            ))}
          </ul>
        ) : (
          <p className="subtle">
            目前沒有{tab === "history" ? "歷史" : statuses[tab]}版本。
          </p>
        ))}
    </section>
  );
}

function ReviewRow({
  row,
  groups,
  own,
  active,
  reload,
}: {
  row: AgentRelease;
  groups: Record<string, string>;
  own: boolean;
  active?: AgentRelease;
  reload: () => Promise<void>;
}) {
  const [group, setGroup] = useState(row.groupId ?? "");
  const [action, setAction] = useState<ReviewAction>();
  const a = row.agent;
  const title = `${a.name} · v${row.version}`;
  const pending = row.status === "pending";
  const button = (act: ReviewAction) => (
    <button
      type="button"
      className={`btn btn-sm ${act === "approve" ? "btn-accent" : "btn-outline"}`}
      disabled={(act === "approve" || act === "restore") && !groups[group]}
      onClick={() => setAction(act)}
    >
      {labels[act]}
    </button>
  );
  return (
    <li className="member-row">
      <details className="member-main">
        <summary>
          <strong>{title}</strong> · {statuses[row.status]}
          {row.groupId && ` · ${groups[row.groupId] ?? "群組已刪除"}`}
          <span className="member-meta release-author">
            {row.author} 送審於 {formatTime(row.submittedAt)}
            {row.reviewer && ` · 審核者 ${row.reviewer}`}
          </span>
        </summary>
        <p>{a.description || "沒有說明"}</p>
        <strong>完整指示</strong>
        <pre>{a.instructions || "無"}</pre>
        <p>
          開場建議　{a.starters.join(" ／ ") || "無"}
          <br />
          模型　{a.model ?? "專案預設"}
          <br />
          工具組　{a.toolsets.join("、") || "無"}
          <br />
          知識庫　{a.knowledgeBases.join("、") || "無"}
          <br />
          技能　{a.skills.join("、") || "無"}
        </p>
        <div className="agent-card-actions">
          {own && (pending || row.status === "retired") ? (
            <span className="subtle">請另一位管理者處理自己的版本。</span>
          ) : pending ? (
            <>
              <select
                className="input"
                aria-label="發布群組"
                value={group}
                onChange={(e) => setGroup(e.target.value)}
              >
                <option value="">選擇發布群組</option>
                {Object.entries(groups).map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </select>
              {button("approve")}
              {button("reject")}
            </>
          ) : row.status === "published" ? (
            button("retire")
          ) : row.status === "retired" ? (
            button("restore")
          ) : null}
        </div>
      </details>
      {action &&
        createPortal(
          <ConfirmDialog
            title={`${labels[action]}「${title}」？`}
            confirmLabel={labels[action]}
            onClose={() => setAction(undefined)}
            onConfirm={async () => {
              await api.reviewAgent(row.id, row.revision, action, group);
              showToast(`已${labels[action]}「${title}」`);
              await Promise.all([reload(), refreshProject()]);
            }}
          >
            {action === "reject"
              ? "此版本將結束審核，作者可重新送審。"
              : action === "retire"
                ? "執行中的對話將停止，舊對話只供查閱。相關應用金鑰將永久失效。"
                : `發布給「${groups[group]}」。${active ? `將取代 v${active.version} 並停止該版執行中的對話，舊版金鑰將永久失效。` : ""}`}
          </ConfirmDialog>,
          document.body,
        )}
    </li>
  );
}
