import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import type {
  AgentRelease,
  ReleaseCatalog,
  ReviewAction,
  ReviewQueue,
  ReviewView,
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
  const [catalog, setCatalog] = useState<ReleaseCatalog>();
  const [error, setError] = useState("");
  const [tab, setTab] = useState<ReviewView | "apps">("pending");
  const [pages, setPages] = useState<string[]>([]);
  function navigate(next: string[], view = tab) {
    setError("");
    setData(undefined);
    setCatalog(undefined);
    setTab(view);
    setPages(next);
  }
  const load = () => navigate([]);
  useEffect(() => {
    let cancelled = false;
    async function fetchPage() {
      try {
        if (tab === "apps") {
          const labels = await api.releaseCatalog();
          if (!cancelled) setCatalog(labels);
        } else {
          const page = await api.reviewQueue(tab, pages.at(-1));
          if (!cancelled) setData(page);
        }
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    }
    void fetchPage();
    return () => {
      cancelled = true;
    };
  }, [tab, pages]);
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
            onClick={() => navigate([], t)}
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
      {!error && !data && !catalog && <p role="status">讀取中…</p>}
      {catalog && tab === "apps" && <ServiceApps queue={catalog} />}
      {data && tab !== "apps" && (
        <>
          {(pages.length > 0 || data.nextBefore) && (
            <nav aria-label="版本分頁" className="agent-card-actions">
              <button
                type="button"
                className="btn btn-outline btn-sm"
                disabled={!pages.length}
                onClick={() => navigate(pages.slice(0, -1))}
              >
                上一頁
              </button>
              <span className="member-meta">第 {pages.length + 1} 頁</span>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                disabled={!data.nextBefore}
                onClick={() => {
                  if (data.nextBefore) navigate([...pages, data.nextBefore]);
                }}
              >
                下一頁
              </button>
            </nav>
          )}
          {data.releases.length ? (
            <ul className="member-list">
              {data.releases.map((r) => (
                <ReviewRow
                  key={r.id + r.revision}
                  row={r}
                  groups={data.groups}
                  own={r.ownerId === userId}
                  reload={load}
                />
              ))}
            </ul>
          ) : (
            <p className="subtle">
              目前沒有{tab === "history" ? "歷史" : statuses[tab]}版本。
            </p>
          )}
        </>
      )}
    </section>
  );
}

function ReviewRow({
  row,
  groups,
  own,
  reload,
}: {
  row: AgentRelease;
  groups: Record<string, string>;
  own: boolean;
  reload: () => void;
}) {
  const [group, setGroup] = useState(row.groupId ?? "");
  const [action, setAction] = useState<ReviewAction>();
  const a = row.agent;
  const title = `${a.name} · v${row.version}`;
  const pending = row.status === "pending";
  const changed =
    !row.toolReview ||
    row.toolReview.some(
      (t) => t.missing || t.added.length || t.unavailable.length,
    );
  const button = (act: ReviewAction) => (
    <button
      type="button"
      className={`btn btn-sm ${act === "approve" ? "btn-accent" : "btn-outline"}`}
      disabled={
        (act === "approve" || act === "restore") && (changed || !groups[group])
      }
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
          {changed && (
            <strong> · {row.toolReview ? "工具異動" : "缺少工具清單"}</strong>
          )}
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
        {row.toolReview?.map((t) => (
          <div key={t.source}>
            <strong>
              {t.source.startsWith("skill:") ? "技能" : "工具組"}「
              {t.source.slice(t.source.indexOf(":") + 1)}」送審工具
            </strong>
            <div>{t.submitted.join("、") || "無"}</div>
            {t.missing ? (
              <div>來源已停用或移除</div>
            ) : (
              <>
                {t.added.length > 0 && (
                  <div>新增，未授權　{t.added.join("、")}</div>
                )}
                {t.unavailable.length > 0 && (
                  <div>已變更或移除，停用中　{t.unavailable.join("、")}</div>
                )}
              </>
            )}
          </div>
        ))}
        {changed && (
          <p className="inline-error">
            {row.toolReview
              ? "目前只允許與送審時一致的工具。"
              : "舊版沒有送審清單，已停用工具組和技能附帶的工具。"}
            {pending
              ? "請退回後重新送審。"
              : "如需使用目前的工具，請重新送審。"}
          </p>
        )}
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
              reload();
              await refreshProject();
            }}
          >
            {action === "reject"
              ? "此版本將結束審核，作者可重新送審。"
              : action === "retire"
                ? "執行中的對話將停止，舊對話只供查閱。相關應用金鑰將永久失效。"
                : `發布給「${groups[group]}」。${row.activeVersion ? `將取代 v${row.activeVersion} 並停止該版執行中的對話，舊版金鑰將永久失效。` : ""}`}
          </ConfirmDialog>,
          document.body,
        )}
    </li>
  );
}
