/** 管理平台 → 稽核紀錄的純函式：查詢條件與每一筆的說明。 */

import { describe, expect, it } from "vitest";
import type { AuditEntry } from "../../src/web/protocol.ts";
import {
  auditQuery,
  describeDetail,
  EMPTY_FORM,
  formatTime,
  toFilters,
} from "../../web/src/components/admin/auditFormat.ts";

function entry(action: string, detail: Record<string, unknown>): AuditEntry {
  return {
    seq: 1,
    at: 0,
    actor: { id: "u1", username: "boss" },
    action,
    label: action,
    target: "",
    detail,
    address: "",
  };
}

describe("toFilters", () => {
  it("空的表單沒有條件", () => {
    expect(toFilters(EMPTY_FORM)).toEqual({});
  });

  it("日期用當地時間，「到」包含當天整天", () => {
    const filters = toFilters({
      category: "auth",
      actor: " alice ",
      from: "2026-11-01",
      to: "2026-11-14",
    });
    expect(filters.category).toBe("auth");
    expect(filters.actor).toBe("alice");
    expect(filters.since).toBe(new Date(2026, 10, 1).getTime());
    expect(filters.until).toBe(new Date(2026, 10, 15).getTime());
  });

  it("格式不對的日期略過", () => {
    expect(toFilters({ ...EMPTY_FORM, from: "11/01" }).since).toBeUndefined();
  });
});

describe("auditQuery", () => {
  it("沒有值的參數不放", () => {
    expect(
      auditQuery({ actor: "a b" }, { before: undefined, format: "csv" }),
    ).toBe("actor=a+b&format=csv");
  });
});

describe("describeDetail", () => {
  it("區分共用與隔離金鑰，僅顯示使用者摘要尾碼", () => {
    expect(
      describeDetail(entry("service.issue", { requireSubject: true })),
    ).toContain("依使用者隔離");
    expect(describeDetail(entry("service.issue", {}))).toContain("應用共用");
    const run = entry("service.run", {});
    run.actor.id = `svc_${"a".repeat(32)}.${"b".repeat(64)}`;
    expect(describeDetail(run)).toBe("使用者摘要尾碼 bbbbbbbbbb");
  });

  it("應用換發顯示版本和有效期，舊任務仍能顯示", () => {
    expect(
      describeDetail(
        entry("service.rotate", { keyVersion: 2, expiresAt: 0, days: null }),
      ),
    ).toBe(`金鑰版本 2 · 保留原期限 · ${formatTime(0)} 到期`);
    expect(
      describeDetail(
        entry("service.rotate", { keyVersion: 3, expiresAt: 0, days: 7 }),
      ),
    ).toContain("重新計算 7 天");
    expect(describeDetail(entry("service.run", { agent: "test" }))).toBe(
      "test",
    );
    expect(describeDetail(entry("service.cancel", {}))).toBe("");
  });

  it("成員的變更列出改之前與之後", () => {
    expect(
      describeDetail(
        entry("member.update", {
          changes: { role: ["member", "admin"], disabled: [false, true] },
        }),
      ),
    ).toBe("角色：成員 → 管理者；狀態：啟用 → 停用");
  });

  it("工具核准顯示決定與參數", () => {
    expect(
      describeDetail(
        entry("approval.decide", {
          decision: "session",
          arguments: '{"path": "a.md"}',
        }),
      ),
    ).toBe('這段對話都允許 · {"path": "a.md"}');
  });

  it("知識庫的上傳與設定變更", () => {
    expect(
      describeDetail(
        entry("knowledge.upload", { files: ["a.md"], replace: "a.md" }),
      ),
    ).toBe("a.md（換掉 a.md）");
    expect(
      describeDetail(
        entry("knowledge.update", {
          changes: { chunkSize: 300, maintainers: ["u1"] },
        }),
      ),
    ).toBe("修改了：切片長度、維護者");
  });

  it("個人知識庫的紀錄和公司知識庫用同樣的說明", () => {
    expect(
      describeDetail(entry("knowledge.personal_create", { name: "筆記" })),
    ).toBe("名稱：筆記");
    expect(
      describeDetail(entry("knowledge.personal_upload", { files: ["a.md"] })),
    ).toBe("a.md");
    expect(
      describeDetail(
        entry("knowledge.personal_document_delete", { path: "a.md" }),
      ),
    ).toBe("a.md");
  });

  it("知識庫治理：文件版本、題庫評測與資料分級", () => {
    expect(
      describeDetail(
        entry("knowledge.document_info", {
          path: "leave.md",
          version: "2026 年版",
          effective: "2026-01-01",
          supersedes: ["leave-old.md"],
        }),
      ),
    ).toBe(
      "leave.md · 版本：2026 年版 · 2026-01-01 起生效 · 取代 leave-old.md",
    );
    expect(
      describeDetail(
        entry("knowledge.eval_done", {
          trigger: "上傳文件",
          status: "done",
          passed: 9,
          total: 10,
          regressions: 1,
        }),
      ),
    ).toBe("上傳文件 · 通過 9/10 · 退步 1 題");
    expect(
      describeDetail(
        entry("knowledge.eval_import", {
          file: "題庫.csv",
          added: 3,
          replace: true,
        }),
      ),
    ).toBe("題庫.csv · 加入 3 題（換掉原本的題庫）");
    expect(
      describeDetail(
        entry("settings.classification", {
          enabled: true,
          routeTo: "gemma",
          knowledgeBases: { hr: "confidential" },
        }),
      ),
    ).toBe("自動改用：gemma · 1 個知識庫有分級");
    expect(
      describeDetail(entry("settings.classification", { enabled: false })),
    ).toBe("停用資料分級");
  });

  it("登入失敗顯示原因", () => {
    expect(
      describeDetail(entry("auth.login_failed", { reason: "throttled" })),
    ).toBe("失敗太多次，暫時不能登入");
  });

  it("群組的變更列出改了哪些欄位", () => {
    expect(
      describeDetail(
        entry("group.update", { changes: { members: [], agents: null } }),
      ),
    ).toBe("修改了：成員、Agent");
  });

  it("模型連線只說換了金鑰，不顯示金鑰", () => {
    expect(
      describeDetail(
        entry("settings.connection", {
          provider: "endpoint",
          model: "gpt-x",
          apiKeyChanged: true,
        }),
      ),
    ).toBe("endpoint · gpt-x · 換了金鑰");
  });

  it("其他動作沒有說明", () => {
    expect(describeDetail(entry("auth.login", {}))).toBe("");
  });
});

describe("formatTime", () => {
  it("年月日與時分秒", () => {
    expect(formatTime(new Date(2026, 10, 14, 9, 5, 3).getTime())).toBe(
      "2026/11/14 09:05:03",
    );
  });
});
