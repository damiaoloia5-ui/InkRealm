import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";
import { useCompositionGuard } from "./ime";

type Preview = {
  manifest: {
    snapshot_id: string;
    title: string;
    publication_status: string;
    catalog_complete: boolean;
    published_chapter_count: number | null;
    analysis_allowed: boolean;
    remote_processing_allowed: boolean;
    chapters: { chapter_id: string; ordinal: number; title: string }[];
  };
  coverage: string;
  warning: string;
  missing: unknown[];
  first_excerpt: string;
};

export default function StudioResearchFiles({
  base,
  disabled,
  onBusy,
  onImported,
}: {
  base: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onImported: (id: string) => Promise<void>;
}) {
  const [file, setFile] = useState<{ name: string; content: string; hash: string }>();
  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  const [sourceKey, setSourceKey] = useState("");
  const [encoding, setEncoding] = useState("utf-8-sig");
  const [analysis, setAnalysis] = useState(false);
  const [remote, setRemote] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [preview, setPreview] = useState<{ key: string; value: Preview }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const request = useRef({ key: "", id: uid() });
  const input = useRef<HTMLInputElement>(null);
  const composition = useCompositionGuard();
  const payload = {
    filename: file?.name,
    content_base64: file?.content,
    title,
    author,
    source_key: sourceKey,
    encoding,
    analysis_allowed: analysis,
    remote_processing_allowed: remote,
  };
  const key = JSON.stringify({ ...payload, content_base64: undefined, file_hash: file?.hash });
  const current = preview?.key === key ? preview.value : undefined;
  useEffect(() => {
    onBusy(busy || !!file || composition.composing);
    return () => onBusy(false);
  }, [busy, file, composition.composing, onBusy]);
  async function act(fn: () => Promise<void>) {
    if (composition.isComposing()) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function id(value: string) {
    if (request.current.key !== value)
      request.current = { key: value, id: uid() };
    return request.current.id;
  }
  function clear() {
    setFile(undefined);
    setPreview(undefined);
    setConfirmed(false);
    if (input.current) input.current.value = "";
  }
  return (
    <details className="studio-aux" {...composition.handlers}>
      <summary>导入 TXT、EPUB 或作品交接包</summary>
      <p>
        先预览，再保存固定资料。普通文件的原作总章数保持未知；同名文件不会自动合并。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || disabled}>
        <legend>选择资料与研究范围</legend>
        <label>
          文件（最多 16 MiB）
          <input
            ref={input}
            type="file"
            accept=".txt,.epub,.zip,.json"
            onChange={(e) => {
              const chosen = e.target.files?.[0];
              if (!chosen) return;
              void act(async () => {
                if (chosen.size > 16 * 1024 * 1024)
                  throw new Error(
                    "文件超过 16 MiB，请拆分或从 OpenNovel 书库交接。",
                  );
                const content = await new Promise<string>((resolve, reject) => {
                  const reader = new FileReader();
                  reader.onerror = () => reject(new Error("读取文件失败。"));
                  reader.onload = () =>
                    resolve(String(reader.result).split(",", 2)[1]);
                  reader.readAsDataURL(chosen);
                });
                const digest = await crypto.subtle.digest("SHA-256", await chosen.arrayBuffer());
                const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
                setFile({ name: chosen.name, content, hash });
                setTitle(chosen.name.replace(/\.[^.]+$/, ""));
                setPreview(undefined);
                setConfirmed(false);
              });
            }}
          />
        </label>
        <label>
          书名
          <input
            value={title}
            maxLength={4000}
            onChange={(e) => {
              setTitle(e.target.value);
              setConfirmed(false);
            }}
          />
        </label>
        <label>
          作者（可留空）
          <input
            value={author}
            maxLength={4000}
            onChange={(e) => {
              setAuthor(e.target.value);
              setConfirmed(false);
            }}
          />
        </label>
        <label>
          连续导入编号（可留空）
          <input
            value={sourceKey}
            maxLength={256}
            onChange={(e) => {
              setSourceKey(e.target.value);
              setConfirmed(false);
            }}
          />
        </label>
        <p>
          同一本资料更新时可重复使用自己指定的唯一编号。不同作品请使用不同编号；交接包使用清单身份。
        </p>
        <label>
          TXT 编码
          <select
            value={encoding}
            onChange={(e) => {
              setEncoding(e.target.value);
              setConfirmed(false);
            }}
          >
            <option value="utf-8-sig">UTF-8</option>
            <option value="utf-16">UTF-16</option>
            <option value="gb18030">GB18030</option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={analysis}
            onChange={(e) => {
              setAnalysis(e.target.checked);
              if (!e.target.checked) setRemote(false);
              setConfirmed(false);
            }}
          />
          我有权将此资料用于研究
        </label>
        <label>
          <input
            type="checkbox"
            checked={remote}
            disabled={!analysis}
            onChange={(e) => {
              setRemote(e.target.checked);
              setConfirmed(false);
            }}
          />
          允许后续模型分析发送至远端服务
        </label>
        <button
          disabled={!file || !title.trim()}
          onClick={() =>
            void act(async () => {
              const value = await api<Preview>(
                base + "/files/preview",
                "POST",
                { ...payload, request_id: id(key) },
              );
              setPreview({ key, value });
              setConfirmed(false);
            })
          }
        >
          预览章节与覆盖范围
        </button>
        {current && (
          <section>
            <p>
              {current.manifest.title}：文件内{" "}
              {current.manifest.chapters.length} 章，原作总章数{" "}
              {current.manifest.published_chapter_count ?? "未知"}。
              {current.manifest.catalog_complete
                ? "清单声明目录完整，仍须核对来源。"
                : "不声明全书完整。"}
            </p>
            <p>{current.warning}</p>
            <p>
              保存后：
              {current.manifest.analysis_allowed ? "允许研究" : "只归档"}；
              {current.manifest.remote_processing_allowed
                ? "允许远端分析"
                : "不允许远端分析"}
              。
            </p>
            <details>
              <summary>查看识别章节（前百章）与首段</summary>
              <ol>
                {current.manifest.chapters.slice(0, 100).map((c) => (
                  <li key={c.chapter_id}>
                    {c.ordinal} · {c.title}
                  </li>
                ))}
              </ol>
              <pre className="studio-text">{current.first_excerpt}</pre>
              {current.missing.length > 0 && (
                <pre>{JSON.stringify(current.missing, null, 2)}</pre>
              )}
            </details>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              已核对分章、作品身份与处理范围，保存此原件副本
            </label>
            <button
              disabled={!confirmed}
              onClick={() =>
                void act(async () => {
                  const value = await api<{ id: string }>(
                    base + "/files",
                    "POST",
                    {
                      ...payload,
                      request_id: id(key),
                      expected_snapshot: current.manifest.snapshot_id,
                      confirmed: true,
                    },
                  );
                  clear();
                  await onImported(value.id);
                  setNotice("固定资料已保存，尚未调用模型。");
                })
              }
            >
              确认导入研究库
            </button>
          </section>
        )}
        <button disabled={!file} onClick={clear}>
          清除尚未导入的文件
        </button>
      </fieldset>
    </details>
  );
}
