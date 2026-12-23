/** 呼叫 harness web 的 JSON API。 */

import type {
  AccessGroup,
  AdminAgentInfo,
  AdminAgentInput,
  AdminAgentList,
  AdminSkillList,
  ApprovalDecision,
  AuditFilters,
  AuditPage,
  AuditVerification,
  BulkRequest,
  BulkResult,
  ChatCategory,
  ClassificationSettings,
  CompactionSettings,
  ConnectionSettings,
  CurrentUser,
  Feedback,
  FileEntry,
  GroupList,
  IssuedPassword,
  KnowledgeAdminList,
  KnowledgeDocumentStatus,
  KnowledgeDocuments,
  KnowledgeDocumentVersion,
  KnowledgeEval,
  KnowledgeEvalQuestion,
  KnowledgeEvalRun,
  KnowledgeHit,
  KnowledgeModelChoices,
  KnowledgeSettings,
  KnowledgeSourceText,
  McpServerInfo,
  McpServerInput,
  McpServerList,
  McpTestResult,
  MemberInfo,
  ModelChoice,
  ModelTestResult,
  MyKnowledge,
  MySkillList,
  PermissionMode,
  PermissionSettings,
  PersonalKnowledgeBase,
  ProjectInfo,
  ReleaseCatalog,
  ReviewAction,
  ReviewQueue,
  ReviewView,
  RunCapacity,
  SearchResult,
  ServiceApp,
  SessionDetail,
  SessionOptions,
  SessionSummary,
  SkillDetail,
  TeamAgentPage,
  UploadedFile,
  UserAgentInfo,
  UserAgentInput,
  UserAgentList,
} from "../../src/web/protocol.ts";
import { LOCAL_KEY_REQUIRED } from "../../src/web/protocol.ts";
import { auditQuery } from "./components/admin/auditFormat.ts";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/**
 * 登入過期或還沒登入（多人帳號模式回 401）時要做的事，由 store 設定。
 * 登入與改密碼本身回 401 只是帳號或密碼不對，不算登入過期。
 */
let onUnauthorized: ((localKey: boolean) => void) | undefined;
const AUTH_ATTEMPTS = new Set(["/auth/login", "/auth/password"]);

export function setUnauthorizedHandler(
  handler: (localKey: boolean) => void,
): void {
  onUnauthorized = handler;
}

function checkUnauthorized(status: number, path: string, data: unknown): void {
  if (status !== 401 || AUTH_ATTEMPTS.has(path)) return;
  const code = (data as { code?: unknown } | null)?.code;
  onUnauthorized?.(code === LOCAL_KEY_REQUIRED);
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    checkUnauthorized(response.status, path, data);
    const message = (data as { error?: string }).error ?? response.statusText;
    throw new ApiError(response.status, message);
  }
  return data as T;
}

function pageParams(before: string | undefined, q: string) {
  const params = new URLSearchParams({ limit: "25" });
  if (before) params.set("before", before);
  if (q) params.set("q", q);
  return params;
}

export const api = {
  serviceApps: (before: string | undefined, q: string) =>
    request<{ apps: ServiceApp[]; nextBefore: string | null }>(
      "GET",
      `/admin/apps?${pageParams(before, q)}`,
    ),
  issueApp: (body: {
    name: string;
    days: number;
    releaseId: string;
    revision: number;
    canCancel: boolean;
    requireSubject: boolean;
  }) =>
    request<{
      id: string;
      token: string;
      expiresAt: number;
      requireSubject?: boolean;
    }>("POST", "/admin/apps", body),
  rotateApp: (app: ServiceApp, days?: number) =>
    request<{ token: string; requireSubject?: boolean }>(
      "POST",
      `/admin/apps/${app.id}/rotate`,
      {
        keyVersion: app.keyVersion,
        days,
      },
    ),
  revokeApp: (id: string) => request("DELETE", `/admin/apps/${id}`),
  capacity: () => request<RunCapacity>("GET", "/admin/capacity"),
  setDraining: (draining: boolean, revision: string) =>
    request<RunCapacity>("PUT", "/admin/capacity", { draining, revision }),
  project: () => request<ProjectInfo>("GET", "/project?teamLimit=25"),
  teamAgents: (before: string | undefined, q: string) =>
    request<TeamAgentPage>("GET", `/team-agents?${pageParams(before, q)}`),
  teamAgent: (name: string) =>
    request<TeamAgentPage>(
      "GET",
      `/team-agents?${new URLSearchParams({ name })}`,
    ),
  sessions: () => request<SessionSummary[]>("GET", "/sessions"),
  session: (id: string) => request<SessionDetail>("GET", `/sessions/${id}`),
  createSession: (
    text: string,
    agent: string,
    attachments: string[] = [],
    options?: Partial<SessionOptions>,
    category?: string,
  ) =>
    request<SessionSummary>("POST", "/sessions", {
      text,
      agent,
      attachments,
      ...(options ? { options } : {}),
      ...(category ? { category } : {}),
    }),
  send: (id: string, text: string, attachments: string[] = []) =>
    request<SessionSummary>("POST", `/sessions/${id}/messages`, {
      text,
      attachments,
    }),
  /** folder 是要放進的工作資料夾（FolderInfo.id）；沒有時是「我的檔案」。 */
  upload: async (file: File, folder?: string | null): Promise<UploadedFile> => {
    const query = folder ? `?folder=${encodeURIComponent(folder)}` : "";
    const [uploaded] = await sendFile<UploadedFile>(`/uploads${query}`, file);
    if (!uploaded) throw new ApiError(500, "上傳失敗");
    return uploaded;
  },
  retry: (id: string) =>
    request<SessionSummary>("POST", `/sessions/${id}/retry`, {}),
  /** 壓縮對話（聊天中輸入 /compact）；instructions 是摘要時要保留的重點。 */
  compact: (id: string, instructions: string) =>
    request<SessionSummary>("POST", `/sessions/${id}/compact`, {
      instructions,
    }),
  stop: (id: string) => request("POST", `/sessions/${id}/stop`, {}),
  setMode: (id: string, mode: PermissionMode | null) =>
    request("PUT", `/sessions/${id}/mode`, { mode }),
  decide: (sessionId: string, approvalId: string, decision: ApprovalDecision) =>
    request("POST", `/sessions/${sessionId}/approvals/${approvalId}`, {
      decision,
    }),
  savePermissions: (settings: PermissionSettings) =>
    request("PUT", "/settings/permissions", settings),
  saveModel: (model: string | null, maxTurns: number | null) =>
    request("PUT", "/settings/model", { model, maxTurns }),
  saveConnection: (settings: ConnectionSettings) =>
    request("PUT", "/settings/connection", settings),
  testModel: () => request<ModelTestResult>("POST", "/settings/model/test", {}),
  compactionSettings: () =>
    request<CompactionSettings>("GET", "/settings/compaction"),
  saveCompactionSettings: (settings: {
    auto: boolean;
    thresholdRatio: number;
    contextWindows: Record<string, number | null>;
  }) => request<{ ok: true }>("PUT", "/settings/compaction", settings),
  discoverModels: (settings: Omit<ConnectionSettings, "model">) =>
    request<{ models: ModelChoice[] }>(
      "POST",
      "/settings/models/discover",
      settings,
    ),
  saveModelChoices: (models: string[]) =>
    request("PUT", "/settings/models", { models }),

  // 以下只有 Python 版的伺服器支援，先看 ProjectInfo.features 再呼叫。
  renameSession: (id: string, title: string) =>
    request<SessionSummary>("PATCH", `/sessions/${id}`, { title }),
  deleteSession: (id: string) => request("DELETE", `/sessions/${id}`),
  moveSession: (id: string, category: string | null) =>
    request<SessionSummary>("PATCH", `/sessions/${id}`, { category }),
  bulkSessions: (body: BulkRequest) =>
    request<BulkResult>("POST", "/sessions/bulk", body),
  categories: () => request<ChatCategory[]>("GET", "/categories"),
  createCategory: (name: string) =>
    request<ChatCategory>("POST", "/categories", { name }),
  renameCategory: (id: string, name: string) =>
    request<ChatCategory>("PATCH", `/categories/${id}`, { name }),
  deleteCategory: (id: string) => request("DELETE", `/categories/${id}`),
  searchSessions: (q: string) =>
    request<SearchResult[]>(
      "GET",
      `/sessions/search?q=${encodeURIComponent(q)}`,
    ),
  setOptions: (id: string, options: Partial<SessionOptions>) =>
    request<SessionOptions>("PUT", `/sessions/${id}/options`, options),
  setFeedback: (id: string, index: number, feedback: Feedback | null) =>
    request("PUT", `/sessions/${id}/feedback`, { index, feedback }),
  listFiles: (dir = "", folder?: string | null) =>
    request<FileEntry[]>(
      "GET",
      `/files/list?dir=${encodeURIComponent(dir)}${folderQuery(folder)}`,
    ),

  // 帳號（Python 版，ProjectInfo.features.accounts 為 true 時）。
  login: (username: string, password: string) =>
    request<CurrentUser>("POST", "/auth/login", { username, password }),
  logout: () => request("POST", "/auth/logout", {}),
  me: () => request<CurrentUser>("GET", "/auth/me"),
  changePassword: (current: string, next: string) =>
    request("PUT", "/auth/password", { current, next }),
  members: () => request<MemberInfo[]>("GET", "/admin/users"),
  addMember: (
    username: string,
    displayName: string,
    role: CurrentUser["role"],
    groups?: string[],
  ) =>
    request<IssuedPassword>("POST", "/admin/users", {
      username,
      displayName,
      role,
      ...(groups?.length ? { groups } : {}),
    }),
  updateMember: (
    id: string,
    changes: Partial<Pick<MemberInfo, "displayName" | "role" | "disabled">>,
  ) => request<MemberInfo>("PATCH", `/admin/users/${id}`, changes),
  resetPassword: (id: string) =>
    request<IssuedPassword>("POST", `/admin/users/${id}/password`, {}),
  deleteMember: (id: string) => request("DELETE", `/admin/users/${id}`),
  setMemberGroups: (id: string, groups: string[]) =>
    request<MemberInfo>("PUT", `/admin/users/${id}/groups`, { groups }),

  // 存取群組（features.groups）。
  groups: () => request<GroupList>("GET", "/admin/groups"),
  createGroup: (group: GroupChanges) =>
    request<AccessGroup>("POST", "/admin/groups", group),
  updateGroup: (id: string, changes: GroupChanges) =>
    request<AccessGroup>("PATCH", `/admin/groups/${id}`, changes),
  deleteGroup: (id: string) => request("DELETE", `/admin/groups/${id}`),

  // 管理者掛載的 MCP 伺服器（features.mcpServers）。
  mcpServers: () => request<McpServerList>("GET", "/admin/mcp"),
  createMcpServer: (server: McpServerInput) =>
    request<McpServerInfo>("POST", "/admin/mcp", server),
  updateMcpServer: (name: string, changes: McpServerInput) =>
    request<McpServerInfo>(
      "PATCH",
      `/admin/mcp/${encodeURIComponent(name)}`,
      changes,
    ),
  deleteMcpServer: (name: string) =>
    request("DELETE", `/admin/mcp/${encodeURIComponent(name)}`),
  reconnectMcpServer: (name: string) =>
    request<McpServerInfo>(
      "POST",
      `/admin/mcp/${encodeURIComponent(name)}/reconnect`,
      {},
    ),
  testMcpServer: (server: McpServerInput & { existing?: string }) =>
    request<McpTestResult>("POST", "/admin/mcp/test", server),

  // 自建 Agent（features.userAgents）。
  submitAgent: (id: string, updatedAt: number) =>
    request("POST", `/agents/${id}/submit`, { updatedAt }),
  reviewQueue: (view: ReviewView, before?: string) => {
    const params = new URLSearchParams({ view });
    if (before) params.set("before", before);
    return request<ReviewQueue>("GET", `/admin/releases?${params}`);
  },
  releaseCatalog: (before: string | undefined, q: string) =>
    request<ReleaseCatalog>(
      "GET",
      `/admin/releases?view=issuable&${pageParams(before, q)}`,
    ),
  reviewAgent: (
    id: string,
    revision: number,
    action: ReviewAction,
    groupId?: string,
  ) => request("POST", `/admin/releases/${id}`, { revision, action, groupId }),
  userAgents: () => request<UserAgentList>("GET", "/agents"),
  createUserAgent: (agent: UserAgentInput) =>
    request<UserAgentInfo>("POST", "/agents", agent),
  updateUserAgent: (id: string, changes: Partial<UserAgentInput>) =>
    request<UserAgentInfo>("PATCH", `/agents/${id}`, changes),
  deleteUserAgent: (id: string) => request("DELETE", `/agents/${id}`),

  // 知識庫（features.knowledgeBases）。
  knowledge: () => request<KnowledgeAdminList>("GET", "/knowledge"),
  /** 設定的下拉選單：模型連線上的 embedding 與 rerank 模型。 */
  knowledgeModels: () =>
    request<KnowledgeModelChoices>("GET", "/knowledge/models"),
  createKnowledge: (base: { id: string } & KnowledgeSettings) =>
    request<{ id: string }>("POST", "/knowledge", base),
  updateKnowledge: (
    id: string,
    changes: KnowledgeSettings & { maintainers?: string[] },
  ) => request<{ id: string }>("PATCH", `/knowledge/${id}`, changes),
  deleteKnowledge: (id: string, deleteFiles = false) =>
    request<{ ok: boolean; filesDeleted: boolean }>(
      "DELETE",
      `/knowledge/${id}${deleteFiles ? "?files=1" : ""}`,
    ),
  knowledgeDocuments: (id: string) =>
    request<KnowledgeDocuments>("GET", `/knowledge/${id}/documents`),
  /** replace 是要換掉的文件路徑；沒有時新增（同名的已經存在時失敗）。 */
  uploadKnowledge: (
    id: string,
    file: File,
    options: { dir?: string; replace?: string } = {},
  ) => {
    const query = new URLSearchParams();
    if (options.dir) query.set("dir", options.dir);
    if (options.replace) query.set("replace", options.replace);
    const suffix = query.size ? `?${query}` : "";
    return sendFile<{ path: string; size: number }>(
      `/knowledge/${id}/documents${suffix}`,
      file,
    );
  },
  deleteKnowledgeDocument: (id: string, path: string) =>
    request(
      "DELETE",
      `/knowledge/${id}/documents?path=${encodeURIComponent(path)}`,
    ),
  searchKnowledge: (
    id: string,
    query: string,
    options: { topK?: number; asOf?: string; allVersions?: boolean } = {},
  ) =>
    request<{ hits: KnowledgeHit[] }>("POST", `/knowledge/${id}/search`, {
      query,
      topK: options.topK ?? 5,
      ...(options.asOf && { asOf: options.asOf }),
      ...(options.allVersions && { allVersions: true }),
    }),
  /** 文件的版本、生效日、失效日與取代的舊版（features.knowledgeGovernance）。 */
  setDocumentVersion: (
    id: string,
    path: string,
    version: KnowledgeDocumentVersion,
  ) =>
    request<{
      path: string;
      version: KnowledgeDocumentVersion;
      status: KnowledgeDocumentStatus;
    }>(
      "PUT",
      `/knowledge/${id}/documents/info?path=${encodeURIComponent(path)}`,
      version,
    ),
  // 題庫回歸評測（features.knowledgeGovernance）。
  knowledgeEval: (id: string) =>
    request<KnowledgeEval>("GET", `/knowledge/${id}/eval`),
  addEvalQuestion: (id: string, question: Omit<KnowledgeEvalQuestion, "id">) =>
    request<KnowledgeEvalQuestion>(
      "POST",
      `/knowledge/${id}/eval/questions`,
      question,
    ),
  updateEvalQuestion: (
    id: string,
    questionId: string,
    question: Omit<KnowledgeEvalQuestion, "id">,
  ) =>
    request<KnowledgeEvalQuestion>(
      "PATCH",
      `/knowledge/${id}/eval/questions/${questionId}`,
      question,
    ),
  deleteEvalQuestion: (id: string, questionId: string) =>
    request("DELETE", `/knowledge/${id}/eval/questions/${questionId}`),
  importEvalQuestions: (id: string, file: File, replace: boolean) =>
    sendZip<{ added: number }>(
      `/knowledge/${id}/eval/import${replace ? "?replace=1" : ""}`,
      file,
    ),
  evalExportUrl: (id: string) => `/api/knowledge/${id}/eval/export`,
  runEval: (id: string, options: { answerModel?: string; topK?: number }) =>
    request<{ id: string }>("POST", `/knowledge/${id}/eval/run`, options),
  evalRun: (id: string, runId: string) =>
    request<KnowledgeEvalRun>("GET", `/knowledge/${id}/eval/runs/${runId}`),
  // 資料分級（features.classification，管理者）。
  classification: () =>
    request<ClassificationSettings>("GET", "/admin/classification"),
  saveClassification: (settings: ClassificationSettings) =>
    request<ClassificationSettings>("PUT", "/admin/classification", settings),
  /** 出處文件的文字，網頁用來標出引用的片段（features.knowledgeSources）。 */
  knowledgeSourceText: (base: string, path: string) =>
    request<KnowledgeSourceText>(
      "GET",
      `/knowledge/source/text?${new URLSearchParams({ base, path })}`,
    ),
  // 知識庫頁與個人知識庫（features.personalKnowledge）。
  myKnowledge: () => request<MyKnowledge>("GET", "/my/knowledge"),
  createMyKnowledge: (base: {
    name: string;
    description?: string;
    chunking?: PersonalKnowledgeBase["chunking"];
  }) => request<PersonalKnowledgeBase>("POST", "/my/knowledge", base),
  updateMyKnowledge: (
    id: string,
    changes: Partial<
      Pick<PersonalKnowledgeBase, "name" | "description" | "chunking">
    >,
  ) => request<PersonalKnowledgeBase>("PATCH", `/my/knowledge/${id}`, changes),
  deleteMyKnowledge: (id: string) => request("DELETE", `/my/knowledge/${id}`),
  myKnowledgeDocuments: (id: string) =>
    request<KnowledgeDocuments>("GET", `/my/knowledge/${id}/documents`),
  uploadMyKnowledge: (id: string, file: File, replace?: string) =>
    sendFile<{ path: string; size: number }>(
      `/my/knowledge/${id}/documents${
        replace ? `?replace=${encodeURIComponent(replace)}` : ""
      }`,
      file,
    ),
  deleteMyKnowledgeDocument: (id: string, path: string) =>
    request(
      "DELETE",
      `/my/knowledge/${id}/documents?path=${encodeURIComponent(path)}`,
    ),
  // 管理平台的 Skills（features.skillAdmin）。
  adminSkills: () => request<AdminSkillList>("GET", "/admin/skills"),
  adminSkill: (name: string) =>
    request<SkillDetail>("GET", `/admin/skills/${name}`),
  createAdminSkill: (skill: SkillInput) =>
    request<SkillDetail>("POST", "/admin/skills", skill),
  updateAdminSkill: (
    name: string,
    changes: Partial<SkillInput> & { enabled?: boolean; default?: boolean },
  ) => request<SkillDetail>("PATCH", `/admin/skills/${name}`, changes),
  deleteAdminSkill: (name: string) =>
    request("DELETE", `/admin/skills/${name}`),
  uploadAdminSkill: (file: File, replace = false) =>
    sendZip<SkillDetail>(
      `/admin/skills/upload${replace ? "?replace=1" : ""}`,
      file,
    ),
  // 個人 skill（features.personalSkills）。
  mySkills: () => request<MySkillList>("GET", "/my/skills"),
  mySkill: (name: string) => request<SkillDetail>("GET", `/my/skills/${name}`),
  createMySkill: (skill: SkillInput) =>
    request<SkillDetail>("POST", "/my/skills", skill),
  updateMySkill: (name: string, changes: Partial<SkillInput>) =>
    request<SkillDetail>("PATCH", `/my/skills/${name}`, changes),
  deleteMySkill: (name: string) => request("DELETE", `/my/skills/${name}`),
  uploadMySkill: (file: File, replace = false) =>
    sendZip<SkillDetail>(
      `/my/skills/upload${replace ? "?replace=1" : ""}`,
      file,
    ),
  // 管理平台的公司 Agent（features.agentAdmin）。
  adminAgents: () => request<AdminAgentList>("GET", "/admin/agents"),
  createAdminAgent: (agent: AdminAgentInput & { name: string }) =>
    request<AdminAgentInfo>("POST", "/admin/agents", agent),
  updateAdminAgent: (name: string, changes: AdminAgentInput) =>
    request<AdminAgentInfo>("PATCH", `/admin/agents/${name}`, changes),
  // 稽核紀錄（features.audit）。
  audit: (filters: AuditFilters, before?: number) =>
    request<AuditPage>(
      "GET",
      `/admin/audit?${auditQuery(filters, { before, limit: 50 })}`,
    ),
  verifyAudit: () => request<AuditVerification>("GET", "/admin/audit/verify"),
};

/** 匯出稽核紀錄的網址（瀏覽器直接下載）。 */
export function auditExportUrl(
  filters: AuditFilters,
  format: "csv" | "jsonl",
): string {
  return `/api/admin/audit/export?${auditQuery(filters, { format })}`;
}

/** 用 multipart 上傳一個檔案（要帶 X-Harness-Upload 標頭），回傳 files。 */
async function sendFile<T>(path: string, file: File): Promise<T[]> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "X-Harness-Upload": "1" },
    body: form,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    checkUnauthorized(response.status, path, data);
    const message = (data as { error?: string }).error ?? response.statusText;
    throw new ApiError(response.status, message);
  }
  return (data as { files?: T[] }).files ?? [];
}

/** 上傳一個檔案（skill 的 zip、題庫），回傳伺服器的回應。 */
async function sendZip<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "X-Harness-Upload": "1" },
    body: form,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    checkUnauthorized(response.status, path, data);
    const message = (data as { error?: string }).error ?? response.statusText;
    throw new ApiError(response.status, message);
  }
  return data as T;
}

/** 新增或修改 skill 時送出的欄位。 */
export interface SkillInput {
  name: string;
  description: string;
  instructions: string;
}

/** 新增或修改群組時送出的欄位。 */
export type GroupChanges = Partial<Omit<AccessGroup, "id" | "builtin">>;

function folderQuery(folder?: string | null): string {
  return folder ? `&folder=${encodeURIComponent(folder)}` : "";
}

/**
 * 工作資料夾裡一個檔案的網址（Python 版），可以直接放進 <img>、<iframe>
 * 或用 fetch 讀取文字。download 為 true 時瀏覽器會下載而不是顯示。
 * folder 是 FolderInfo.id（通常是這段對話的資料夾）；沒有時伺服器用
 * 這個人自己的「我的檔案」。
 */
/** 把 Word、PowerPoint 檔轉成 PDF 的網址（features.officePdf）。 */
export function officePdfUrl(path: string, folder?: string | null): string {
  return `/api/files/pdf?path=${encodeURIComponent(path)}${folderQuery(folder)}`;
}

export function fileUrl(
  path: string,
  download = false,
  folder?: string | null,
): string {
  const query = `path=${encodeURIComponent(path)}${folderQuery(folder)}`;
  return `/api/files?${query}${download ? "&download=1" : ""}`;
}
