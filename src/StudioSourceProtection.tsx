import PlainError from "./PlainError";
import { useState } from "react";
import { api } from "./api";

export type ProtectedSpan = { start: number; end: number; exact_quote: string };
type Source = {
  document_id: string;
  version_id: string;
  source_hash: string;
  title: string;
};
export default function StudioSourceProtection({
  base,
  sources,
  protections,
  onChange,
  onBusy,
}: {
  base: string;
  sources: Source[];
  protections: Record<string, ProtectedSpan[]>;
  onChange: (id: string, spans: ProtectedSpan[]) => void;
  onBusy: (value: boolean) => void;
}) {
  const [selected, setSelected] = useState("");
  const source = sources.find((s) => s.version_id === selected) ?? sources[0];
  const [loaded, setLoaded] = useState<{
    version_id: string;
    source_hash: string;
    text: string;
  }>();
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const text =
    loaded?.version_id === source?.version_id &&
    loaded?.source_hash === source?.source_hash
      ? (loaded?.text ?? "")
      : "";
  const chars = Array.from(text);
  const quote = chars.slice(start, end).join("");
  const spans = protections[source?.version_id ?? ""] ?? [];
  const valid =
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    end > start &&
    end <= chars.length &&
    end - start <= 20000;
  const overlaps = spans.some((s) => start < s.end && end > s.start);
  return (
    <details>
      <summary>指定不可改动的原文</summary>
      <p>
        先选来源版本，再选中必须保留的引文、事实或措辞。保护范围会随批次固定，手改和模型修订都须遵守。
      </p>
      {error && <PlainError error={error} />}
      <fieldset disabled={busy || sources.length === 0}>
        <legend>原文保护范围</legend>
        <label>
          保护来源版本
          <select
            value={source?.version_id ?? ""}
            onChange={(e) => {
              setSelected(e.target.value);
              setStart(0);
              setEnd(0);
              setError("");
            }}
          >
            {!sources.length && <option value="">先选择批次来源</option>}
            {sources.map((s) => (
              <option key={s.version_id} value={s.version_id}>
                {s.title} · {s.version_id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <button
          onClick={() =>
            void (async () => {
              if (!source) return;
              setBusy(true);
              onBusy(true);
              setError("");
              try {
                const value = await api<{
                  version_id: string;
                  source_hash: string;
                  text: string;
                }>(
                  `${base}/documents/${source.document_id}/source?version_id=${source.version_id}`,
                );
                if (
                  value.version_id !== source.version_id ||
                  value.source_hash !== source.source_hash
                )
                  throw new Error("读取的原文与所选版本不一致，请刷新来源。");
                setLoaded(value);
                setStart(0);
                setEnd(0);
              } catch (e) {
                setError(String(e));
              } finally {
                setBusy(false);
                onBusy(false);
              }
            })()
          }
        >
          读取保护来源原文
        </button>
        {text && (
          <>
            <label>
              保护来源原文
              <textarea
                readOnly
                rows={10}
                value={text}
                onSelect={(e) => {
                  const node = e.currentTarget;
                  setStart(
                    Array.from(node.value.slice(0, node.selectionStart)).length,
                  );
                  setEnd(
                    Array.from(node.value.slice(0, node.selectionEnd)).length,
                  );
                }}
              />
            </label>
            <label>
              保护起点
              <input
                type="number"
                min={0}
                max={chars.length}
                value={start}
                onChange={(e) => setStart(Number(e.target.value))}
              />
            </label>
            <label>
              保护终点
              <input
                type="number"
                min={0}
                max={chars.length}
                value={end}
                onChange={(e) => setEnd(Number(e.target.value))}
              />
            </label>
            <p>
              按 Unicode 字符计数，当前原文共 {chars.length} 个字符。每段最多
              20000 字符，最多 100 段。
            </p>
            <label>
              选中的保护原文
              <textarea readOnly value={valid ? quote : ""} />
            </label>
            {overlaps && <p>该范围与已有保护段重叠，请调整范围。</p>}
            <button
              disabled={!valid || overlaps || spans.length >= 100}
              onClick={() => {
                if (source)
                  onChange(
                    source.version_id,
                    [...spans, { start, end, exact_quote: quote }].sort(
                      (a, b) => a.start - b.start,
                    ),
                  );
              }}
            >
              加入原文保护
            </button>
          </>
        )}
        <p>当前来源已保护 {spans.length} 段。</p>
        {spans.map((span, i) => (
          <div key={`${span.start}:${span.end}`}>
            <p>
              保护 {span.start}–{span.end}：{span.exact_quote}
            </p>
            <button
              onClick={() =>
                source &&
                onChange(
                  source.version_id,
                  spans.filter((_, n) => n !== i),
                )
              }
            >
              移除保护 {span.start}–{span.end}
            </button>
          </div>
        ))}
      </fieldset>
    </details>
  );
}
