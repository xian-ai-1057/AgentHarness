/**
 * 交給 harness 啟動的程式（run_command 的指令、本機 MCP 伺服器）的環境
 * 變數。
 *
 * 名稱像金鑰的變數會拿掉，模型供應商的金鑰才不會被指令印出來，也不會
 * 每個 MCP 伺服器都拿到一份。規則和 Python 版的
 * credentials.child_environment 相同。
 */

/** 名稱含這些字的環境變數視為金鑰。 */
const SECRET_NAME = /KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|AUTH/i;
/** 要照樣交出去的變數（逗號分隔），例如 GH_TOKEN。 */
const KEEP_ENV = "HARNESS_SHELL_KEEP_ENV";

/**
 * 拿掉名稱像金鑰的環境變數；HARNESS_SHELL_KEEP_ENV 列出的照樣保留。
 *
 * @param env 原本的環境變數，預設是目前行程的。
 * @returns 新的物件，不影響 process.env。
 */
export function childEnvironment(
  env: NodeJS.ProcessEnv = process.env,
): Record<string, string> {
  const kept = new Set(
    (env[KEEP_ENV] ?? "")
      .split(",")
      .map((name) => name.trim())
      .filter(Boolean),
  );
  const entries = Object.entries(env).filter(
    (entry): entry is [string, string] =>
      entry[1] !== undefined &&
      (kept.has(entry[0]) || !SECRET_NAME.test(entry[0])),
  );
  return Object.fromEntries(entries);
}
