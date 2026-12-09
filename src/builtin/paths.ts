/**
 * 內建工具共用的路徑處理。
 *
 * 路徑先照字面檢查（去掉 . 與 ..），再跟著捷徑（symlink）解析出實際
 * 位置檢查一次：專案裡指向外面或指向金鑰資料夾的捷徑，不能拿來繞過
 * 限制。Python 版更嚴格，路徑上有捷徑就拒絕（見它的 builtin/paths.py）。
 */

import { lstatSync, realpathSync } from "node:fs";
import {
  basename,
  dirname,
  isAbsolute,
  join,
  relative,
  resolve,
  sep,
} from "node:path";
import { ToolError } from "../tool.ts";
import type { RunContext } from "../types.ts";

/**
 * 存放金鑰與登入密碼的資料夾（Python 版的網頁會把連線設定存在這裡），
 * 內建工具不能碰。
 */
const SECRETS_PARTS = [".harness", "secrets"];

/**
 * 把相對路徑轉成專案根目錄底下的絕對路徑。
 *
 * @throws 路徑（或它經過的捷徑）跑到專案根目錄之外，或指向存放金鑰的
 *   資料夾時。
 */
export function resolvePath(context: RunContext, path: string): string {
  const root = resolve(context.workdir);
  const target = resolve(root, path);
  assertAllowed(relative(root, target), path);
  // 再看實際位置：路徑上的捷徑可能指向別的地方。
  assertAllowed(
    relative(realLocation(root, path), realLocation(target, path)),
    path,
  );
  return target;
}

/** 絕對路徑是不是在存放金鑰的資料夾裡（搜尋檔案時用來略過）。 */
export function isSecretPath(context: RunContext, target: string): boolean {
  return insideSecrets(relative(resolve(context.workdir), target));
}

/** 把文字切成行；結尾的換行不算多出一行，空檔案沒有任何一行。 */
export function splitLines(text: string): string[] {
  if (text === "") return [];
  const body = text.endsWith("\n") ? text.slice(0, -1) : text;
  return body.split("\n");
}

function assertAllowed(fromRoot: string, shown: string): void {
  const outside = fromRoot === ".." || fromRoot.startsWith(`..${sep}`);
  if (outside || isAbsolute(fromRoot)) {
    throw new ToolError(`路徑超出專案資料夾：${shown}`);
  }
  if (insideSecrets(fromRoot)) {
    throw new ToolError(`不能存取存放金鑰的資料夾：${shown}`);
  }
}

function insideSecrets(fromRoot: string): boolean {
  const parts = fromRoot.split(sep).filter(Boolean).map(fold);
  return SECRETS_PARTS.every((part, index) => parts[index] === part);
}

/**
 * 比對名稱用：macOS 與 Windows 的檔案系統預設不分大小寫，也不分 Unicode
 * 的組合方式，`.Harness/Secrets` 和 `.harness/secrets` 是同一個資料夾。
 */
function fold(name: string): string {
  return name.normalize("NFC").toLowerCase();
}

/**
 * 跟著捷徑解析出實際位置。還不存在的部分（例如要新建的檔案）接在最近
 * 一層存在的資料夾後面。
 *
 * @throws 路徑上有指向不存在位置的捷徑時（寫入會寫到捷徑指的地方）。
 */
function realLocation(target: string, shown: string): string {
  const missing: string[] = [];
  let current = target;
  for (;;) {
    try {
      return join(realpathSync(current), ...missing);
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      if (code !== "ENOENT" && code !== "ENOTDIR") {
        throw new ToolError(`無法存取這個路徑：${shown}`);
      }
    }
    if (isLink(current)) {
      throw new ToolError(`不能透過指向不存在位置的捷徑存取：${shown}`);
    }
    const parent = dirname(current);
    if (parent === current) return join(current, ...missing);
    missing.unshift(basename(current));
    current = parent;
  }
}

function isLink(path: string): boolean {
  try {
    return lstatSync(path).isSymbolicLink();
  } catch {
    return false;
  }
}
