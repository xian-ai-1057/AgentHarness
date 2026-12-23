/**
 * 設定頁與管理平台的分類。不碰 window，測試可以直接引用。
 *
 * - 設定（網址 /settings/<分類>）：每個人看到的都一樣，只能看。
 * - 管理平台（網址 /admin/<分類>）：管理者改模型連線、權限、公司的
 *   Agent 與 Skills、知識庫、資料分級、掛載的 MCP 伺服器、成員與群組，
 *   查詢稽核紀錄；
 *   知識庫的維護者只看得到知識庫。
 */

export type SettingsSection = "tools" | "agents";

export const SETTINGS_SECTIONS: SettingsSection[] = ["tools", "agents"];

export type AdminSection =
  | "model"
  | "permissions"
  | "agents"
  | "skills"
  | "mcp"
  | "knowledge"
  | "classification"
  | "members"
  | "groups"
  | "capacity"
  | "audit";

export const ADMIN_SECTIONS: AdminSection[] = [
  "model",
  "permissions",
  "agents",
  "skills",
  "mcp",
  "knowledge",
  "classification",
  "members",
  "groups",
  "capacity",
  "audit",
];
