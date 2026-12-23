import { useEffect, useRef, useState } from "react";
import type { RunCapacity } from "../../../../src/web/protocol.ts";
import { api } from "../../api.ts";

export function Capacity() {
  const [sample, setSample] = useState<{ data: RunCapacity; time: string }>();
  const [error, setError] = useState<string>();
  const refresh = useRef<() => void>(() => {});
  useEffect(() => {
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
        setSample({
          data,
          time: new Date().toLocaleTimeString("zh-TW", { hour12: false }),
        });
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
  }, []);

  const data = sample?.data;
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
                {data.active >= data.maxRuns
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
