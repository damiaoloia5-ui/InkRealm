import { saveExportFromLink } from "./localFiles";
import { invoke, isTauri } from "@tauri-apps/api/core";

export type Session = { url: string; token: string };
export type Book = {
  id: string;
  title: string;
  premise: string;
  color: string;
  characters: number;
  saved_at: string;
};
export type Draft = {
  book_id: string;
  revision: number;
  content: string;
  content_hash: string;
  saved_at: string;
};
export type Connection = {
  state: string;
  message: string;
  eligible: boolean;
  models: { id: string; name: string }[];
  allocation: string;
  active_id?: string;
  billing_route?: string;
  adapter_profile?: string;
  auth_mode?: string;
  provider_name?: string;
  billing_note?: string;
  profiles?: { id: string; label: string; state: string }[];
  usage_policy?: {
    configured: boolean;
    mode?: string;
    paused?: boolean;
    max_calls?: number;
    calls_used_or_reserved?: number;
    input_tokens_used_or_reserved?: number;
    pending: { id: string; state: string; model: string; created_at: number }[];
  };
};
export type StreamEvent = {
  type: string;
  text?: string;
  message?: string;
  request_id?: string;
  skill_call_id?: string;
  usage?: unknown;
};
let session: Session | undefined;

export async function connect(pair?: Session) {
  const candidate =
    pair ?? (isTauri() ? await invoke<Session>("engine_session") : session);
  if (!candidate)
    throw new Error("浏览器预览尚未配对本地引擎。桌面版会自动连接。");
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(candidate.url))
    throw new Error("仅允许本机回环地址。");
  session = candidate;
  let failure: unknown;
  for (let n = 0; n < 20; n++) {
    try {
      return await api<import("./StorageGate").StorageStatus>("/health", "GET", undefined, { timeoutMs: 3000 });
    } catch (error) {
      failure = error;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }
  throw failure;
}

async function request(path: string, init: RequestInit = {}) {
  if (!session) throw new Error("本地引擎未连接。");
  const response = await fetch(session.url + path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${session.token}`,
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : `请求失败 (${response.status})`,
    );
  }
  return response;
}

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  options: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<T> {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  options.signal?.addEventListener("abort", cancel, { once: true });
  if (options.signal?.aborted) cancel();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, options.timeoutMs ?? (method === "GET" ? 30000 : 120000));
  try {
    const response = await request(path, { method, signal: controller.signal,
      body: body === undefined ? undefined : JSON.stringify(body) });
    return await response.json();
  } catch (error) {
    if (timedOut) throw new Error(method === "GET" ? "读取超时，请稍后刷新。" : "等待超时，操作结果尚未确认。请先刷新查看结果，不要重复提交。", { cause: error });
    throw error;
  } finally { clearTimeout(timer); options.signal?.removeEventListener("abort", cancel); }
}

export async function stream(
  path: string,
  signal: AbortSignal,
  onEvent: (e: StreamEvent) => void,
  body?: unknown,
) {
  const response = await request(path, {
    method: "POST",
    signal,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.body) throw new Error("流不可用。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let terminal = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const entry = JSON.parse(line) as StreamEvent;
        terminal ||= ["completed", "failed", "incomplete"].includes(entry.type);
        onEvent(entry);
      }
      if (done) break;
    }
    if (!terminal) throw new Error("流提前结束，候选未完成。");
  } finally {
    reader.releaseLock();
  }
}

export function exportText(name: string, text: string) {
  const url = URL.createObjectURL(
    new Blob([text], { type: "text/plain;charset=utf-8" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = name.replace(/[<>:"/\\|?*]/g, "_") + ".txt";
  void saveExportFromLink(link).catch(() => {});
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
