import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { RunCapacity } from "../../../../src/web/protocol.ts";
import { api } from "../../api.ts";
import { ConfirmDialog } from "../shell/Dialog.tsx";

function sampleNow(data: RunCapacity) {
  return {
    data,
    time: new Date().toLocaleTimeString("zh-TW", { hour12: false }),
  };
}

export function Capacity() {
  const [sample, setSample] = useState<{ data: RunCapacity; time: string }>();
  const [error, setError] = useState<string>();
  const [confirming, setConfirming] = useState(false);
  const refresh = useRef<() => void>(() => {});
  useEffect(() => {
    // 對話方塊保留開啟時的狀態及版本，避免輪詢時操作方向被改變。
    if (confirming) return;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;
    let pending = false;
    async function poll() {
      if (closed || pending) return;
      clearTimeout(timer);
      pending = true;
      try {
        const data = await api.capacity();
        if (closed) return;
        setSample(sampleNow(data));
        setError(undefined);
      } catch (e) {
        if (closed) return;
        setError((e as Error).message);
        setSample(undefined);
      }
      pending = false;
      timer = setTimeout(poll, 5000);
    }
    refresh.current = poll;
    void poll();
    return () => {
      closed = true;
      clearTimeout(timer);
    };
  }, [confirming]);

  const data = sample?.data;
  const action = data?.draining ? "恢復受理" : "暫停受理";
  return (
    <section className="settings-body" aria-labelledby="capacity-title">
      <div className="members-head">
        <div>
          <h2 id="capacity-title">對話容量</h2>
          <p className="lead">
            每 5 秒更新。數據只涵蓋這個 Web 程序，重啟後重新計算。
          </p>
        </div>
        <button
          type="button"
          className="btn btn-outline"
          onClick={() => refresh.current()}
        >
          立即更新
        </button>
      </div>
      {error && (
        <p role="alert" className="inline-error">
          無法讀取容量資料。{error}
        </p>
      )}
      {!data && !error && (
        <p aria-busy="true" className="subtle">
          讀取中…
        </p>
      )}
      {data && (
        <>
          {data.revision && (
            <div className="box box-row">
              <div>
                <strong role="status">
                  {data.draining
                    ? data.active || data.queued
                      ? "已暫停受理，等待既有回合結束"
                      : "已暫停受理，執行與排隊數均為零"
                    : "開放受理新回合"}
                </strong>
                <p className="help">
                  適用於網頁對話和應用
                  API。重啟後恢復受理，知識庫評測與其他寫入需另行管理。
                </p>
              </div>
              <button
                type="button"
                className="btn btn-outline"
                onClick={() => setConfirming(true)}
              >
                {action}
              </button>
            </div>
          )}
          {confirming &&
            createPortal(
              <ConfirmDialog
                title={`${action}新回合？`}
                confirmLabel={action}
                onClose={() => setConfirming(false)}
                onConfirm={async () => {
                  const updated = await api.setDraining(
                    !data.draining,
                    data.revision,
                  );
                  setSample(sampleNow(updated));
                }}
              >
                {data.draining
                  ? "所有成員和應用都能再次送出新回合。請先確認維護已結束。"
                  : "所有成員和應用送出的新回合將收到 503。已受理的回合照常執行或排隊，仍可核准工具、停止和查詢。"}
              </ConfirmDialog>,
              document.body,
            )}
          <div className="box capacity-usage">
            <div className="box-row">
              <span>執行中對話</span>
              <span className="subtle">更新於 {sample.time}</span>
            </div>
            <strong>
              {data.active} / {data.maxRuns}
            </strong>
            <progress
              aria-label="已使用的對話容量"
              max={data.maxRuns}
              value={data.active}
            />
            <div className="box-row">
              <span>
                {data.draining
                  ? "僅處理已受理的回合"
                  : data.active >= data.maxRuns
                    ? data.maxQueued && (data.queued ?? 0) < data.maxQueued
                      ? "執行名額已滿，新請求將排隊"
                      : "已滿載，請稍後再送出"
                    : `可再執行 ${data.maxRuns - data.active} 個對話`}
              </span>
              <span className="subtle">
                每人上限 {data.maxRunsPerUser} · 每個應用上限{" "}
                {data.maxRunsPerApp} · 同時執行尖峰 {data.peak}
              </span>
            </div>
          </div>
          {data.maxQueued !== undefined && (
            <div className="box capacity-usage">
              <div className="box-row">
                <span>排隊中</span>
                <span className="subtle">
                  最長等待 {data.queueTimeoutSeconds} 秒
                </span>
              </div>
              <strong>
                {data.queued} / {data.maxQueued}
              </strong>
              <progress
                aria-label="已使用的排隊名額"
                max={data.maxQueued}
                value={data.queued}
              />
              <span className="subtle">
                每人或每個應用最多排 {data.maxQueuedPerOwner} 個 · 排隊尖峰{" "}
                {data.peakQueued}
              </span>
            </div>
          )}
          <div>
            <h3>啟動後累計</h3>
            <p className="lead">
              等待工具核准仍占用執行名額。
              {data.maxQueued
                ? "排隊逾時或服務中斷後，系統不會自動重送。"
                : "超額的請求不會排隊。"}
            </p>
          </div>
          <ul className="member-list" aria-label="啟動後累計">
            {(
              [
                ["已受理回合", data.started],
                ["曾經排隊", data.enqueued],
                ["排隊逾時", data.queueTimeouts],
                ["個人超額拒絕（429）", data.rejectedPerUser],
                ["應用超額拒絕（429）", data.rejectedPerApp],
                ["總量超額拒絕（503）", data.rejectedGlobal],
                ["維護期間拒絕（503）", data.rejectedDraining],
                ["串流積壓斷線", data.slowStreams],
              ] as const
            ).map(
              ([label, value]) =>
                value !== undefined && (
                  <li className="member-row" key={label}>
                    <span className="grow">{label}</span>
                    <strong className="capacity-number">
                      {value.toLocaleString("zh-TW")}
                    </strong>
                  </li>
                ),
            )}
          </ul>
          <p className="help">
            若仍有名額但回覆緩慢，請另查模型端的排隊時間、首字延遲與工具執行時間。
          </p>
        </>
      )}
    </section>
  );
}
