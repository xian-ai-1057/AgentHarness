/**
 * Session：一段對話的紀錄，可以存成 JSONL 檔並在之後接續。
 *
 * 紀錄只會往後附加、不會改寫，每一行是一則訊息。system prompt 不存進
 * 紀錄，每次執行時由 agent 重新組合。
 */

import { randomUUID } from "node:crypto";
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
} from "node:fs";
import { dirname, join } from "node:path";
import type { Message } from "./types.ts";

/** 一段對話。沒有 path 時只存在記憶體中。 */
export class Session {
  readonly id: string;
  readonly path?: string;
  readonly messages: Message[];
  /** 檔案結尾是寫到一半的一行：下次寫入前要先換行（見 loadSession）。 */
  private unterminated: boolean;

  constructor(
    options: {
      id?: string;
      path?: string;
      messages?: Message[];
      unterminated?: boolean;
    } = {},
  ) {
    this.id = options.id ?? newSessionId();
    this.path = options.path;
    this.messages = options.messages ?? [];
    this.unterminated = options.unterminated ?? false;
  }

  /** 加入一則訊息，有檔案路徑時同步寫入。 */
  append(message: Message): void {
    this.messages.push(message);
    if (!this.path) return;
    mkdirSync(dirname(this.path), { recursive: true });
    const prefix = this.unterminated ? "\n" : "";
    appendFileSync(this.path, `${prefix}${JSON.stringify(message)}\n`, "utf8");
    this.unterminated = false;
  }
}

/** 產生可依時間排序的識別碼，時間後接完整 UUID 的 32 個十六進位字元。 */
export function newSessionId(): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  const date = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}`;
  const time = `${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `${date}-${time}-${randomUUID().replaceAll("-", "")}`;
}

/** 建立一個會寫入檔案的新 session。 */
export function createSession(directory: string): Session {
  const id = newSessionId();
  return new Session({ id, path: join(directory, `${id}.jsonl`) });
}

/**
 * 讀取既有的 session。
 *
 * 寫到一半就中斷（行程被終止、磁碟滿了）會留下不完整的一行；這種讀不懂
 * 的行直接略過，其餘的訊息照常載入，不讓一行壞掉的資料毀掉整段對話。
 * 檔案結尾沒有換行時，下一次寫入會先補上換行，新訊息才不會接在壞掉的
 * 那一行後面。
 *
 * @throws 找不到這個 session 時。
 */
export function loadSession(directory: string, id: string): Session {
  const path = join(directory, `${id}.jsonl`);
  if (!existsSync(path)) throw new Error(`找不到 session：${id}`);
  const text = readFileSync(path, "utf8");
  const messages: Message[] = [];
  for (const line of text.split("\n")) {
    const message = parseLine(line);
    if (message) messages.push(message);
  }
  const unterminated = text !== "" && !text.endsWith("\n");
  return new Session({ id, path, messages, unterminated });
}

/** 解析紀錄檔的一行；空行或讀不懂的行回傳 undefined。 */
function parseLine(line: string): Message | undefined {
  if (!line.trim()) return undefined;
  try {
    const parsed: unknown = JSON.parse(line);
    const isRecord =
      typeof parsed === "object" && parsed !== null && !Array.isArray(parsed);
    return isRecord ? (parsed as Message) : undefined;
  } catch {
    return undefined;
  }
}

/** 列出資料夾裡所有的 session 識別碼，由舊到新。 */
export function listSessionIds(directory: string): string[] {
  if (!existsSync(directory)) return [];
  return readdirSync(directory)
    .filter((file) => file.endsWith(".jsonl"))
    .map((file) => file.slice(0, -".jsonl".length))
    .sort();
}

/** 讀取最新的 session；沒有任何 session 時回傳 undefined。 */
export function latestSession(directory: string): Session | undefined {
  const id = listSessionIds(directory).at(-1);
  return id ? loadSession(directory, id) : undefined;
}
