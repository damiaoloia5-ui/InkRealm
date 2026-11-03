import { useEffect, useRef, useState, type MouseEvent } from "react";
import { api } from "./api";
import { uid } from "./studio";
import { useCompositionGuard } from "./ime";
import { worksheetSnapshot } from "./worksheetSnapshot";

export function useWorksheet<T extends object>(
  base: string,
  kind: string,
  initial: T,
  onBusy: (value: boolean) => void,
) {
  const [value, setValue] = useState(initial);
  const latest = useRef(initial);
  const ime = useCompositionGuard();
  const [revision, setRevision] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const pending = useRef<{
    request_id: string;
    revision: number;
    content: T;
  } | null>(null);
  const defaults = useRef(initial);
  useEffect(() => {
    const controller = new AbortController();
    void api<{ revision: number; content: T }>(
      `${base}/author-tools/${kind}`,
      "GET",
      undefined,
      { signal: controller.signal },
    )
      .then((result) => {
        if (!controller.signal.aborted) {
          const saved = worksheetSnapshot(result, defaults.current);
          setRevision(saved.revision);
          latest.current = saved.content;
          setValue(saved.content);
          setLoaded(true);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e));
      });
    return () => controller.abort();
  }, [base, kind]);
  useEffect(() => {
    onBusy(dirty || saving || ime.composing);
    return () => onBusy(false);
  }, [dirty, saving, ime.composing, onBusy]);
  function change(next: T) {
    latest.current = next;
    setValue(next);
    setDirty(true);
    setNotice("");
  }
  async function reload() {
    if (saving || ime.isComposing()) return;
    setSaving(true);
    setError("");
    try {
      const result = await api<{ revision: number; content: T }>(
        `${base}/author-tools/${kind}`,
      );
      const saved = worksheetSnapshot(result, defaults.current);
      latest.current = saved.content;
      setValue(latest.current);
      setRevision(saved.revision);
      pending.current = null;
      setDirty(false);
      setLoaded(true);
      setNotice("已重新读取保存的资料。");
    } catch (e) {
      setLoaded(false);
      setError(String(e));
    } finally {
      setSaving(false);
    }
  }
  async function save() {
    if (!loaded || saving || ime.isComposing()) return false;
    setSaving(true);
    setError("");
    const packet = pending.current ?? {
      request_id: uid(),
      revision,
      content: latest.current,
    };
    pending.current = packet;
    try {
      const result = await api<{ revision: number; content: T }>(
        `${base}/author-tools/${kind}`,
        "PUT",
        packet,
      );
      setRevision(result.revision);
      pending.current = null;
      const unchanged =
        JSON.stringify(packet.content) === JSON.stringify(latest.current);
      setDirty(!unchanged);
      setNotice(
        unchanged ? "已加密保存。" : "上次保存已确认，请再保存当前修改。",
      );
      return unchanged;
    } catch (e) {
      setError(String(e));
      return false;
    } finally {
      setSaving(false);
    }
  }
  const handlers = {
    ...ime.handlers,
    onClickCapture: (event: MouseEvent<HTMLElement>) => {
      if (
        ime.isComposing() &&
        event.target instanceof Element &&
        event.target.closest("button")
      ) {
        event.preventDefault();
        event.stopPropagation();
      }
    },
  };
  return {
    value,
    change,
    loaded,
    dirty,
    saving,
    error,
    notice,
    save,
    reload,
    handlers,
    composing: ime.composing,
  };
}

export function safeFileName(value: string) {
  return (
    Array.from(value, (char) => (char.charCodeAt(0) < 32 ? "_" : char))
      .join("")
      .replace(/[<>:"/\\|?*]/g, "_")
      .replace(/[. ]+$/g, "")
      .slice(0, 100) || "未命名"
  );
}
export function paragraphs(text: string): string[] {
  return text
    .split(/\r?\n+/)
    .flatMap((line) => {
      const chars = Array.from(line),
        result: string[] = [];
      for (let i = 0; i < chars.length; i += 180)
        result.push(chars.slice(i, i + 180).join(""));
      return result;
    })
    .filter((line) => line.trim());
}
export function formatManuscript(text: string, indent: boolean) {
  return text
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => {
      const clean = line.trim();
      return clean && indent ? "　　" + clean : clean;
    })
    .join("\n");
}
export function publicSource(value: string): boolean {
  try {
    const url = new URL(value);
    return (
      url.protocol === "https:" &&
      !url.username &&
      !url.password &&
      url.hostname.includes(".")
    );
  } catch {
    return false;
  }
}
