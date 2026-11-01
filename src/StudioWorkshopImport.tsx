import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";
import { useCompositionGuard } from "./ime";
import type { WorkshopVersion } from "./workshop";
type Source = {
  filename: string;
  source_namespace: string;
  content_base64: string;
  entity_mapping: Record<string, string>;
};
type Preview = {
  preview_hash: string;
  unmapped_entities: string[];
  output: { candidates: { title: string; unresolved: string[] }[] };
  boundary: string;
};
export default function StudioWorkshopImport({
  base,
  disabled,
  onBusy,
  onSaved,
}: {
  base: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onSaved: (id: string) => Promise<void>;
}) {
  const [source, setSource] = useState<Source>({
      filename: "",
      source_namespace: "",
      content_base64: "",
      entity_mapping: {},
    }),
    [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [note, setNote] = useState(""),
    [confirmed, setConfirmed] = useState(false),
    [search, setSearch] = useState("");
  const [entities, setEntities] = useState<{ id: string; name: string }[]>([]);
  const ime = useCompositionGuard(),
    pending = useRef(uid()),
    locked = busy || disabled || ime.composing;
  useEffect(() => {
    onBusy(busy || !!source.content_base64 || ime.composing);
    return () => onBusy(false);
  }, [busy, source.content_base64, ime.composing, onBusy]);
  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function change(next: Source) {
    setSource(next);
    setPreview(undefined);
    setConfirmed(false);
    pending.current = uid();
  }
  return (
    <details {...ime.handlers}>
      <summary>导入自己的副本设计包</summary>
      <p>
        仅支持墨境带校验的方案包。人物或事物引用需重新关联，未确认的关联阻止采用；不会继承旧作品的接受状态或模型授权。
      </p>
      {error && <PlainError error={error} />}
      <label>
        来源身份
        <input
          readOnly={busy}
          value={source.source_namespace}
          onChange={(e) =>
            change({ ...source, source_namespace: e.target.value })
          }
        />
      </label>
      <label>
        方案 JSON（最多两 MB）
        <input
          type="file"
          accept=".json"
          disabled={locked}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f)
              void act(async () => {
                if (f.size > 2000000) throw new Error("方案包最多两 MB");
                let raw = "";
                for (const b of new Uint8Array(await f.arrayBuffer()))
                  raw += String.fromCharCode(b);
                change({
                  ...source,
                  filename: f.name,
                  content_base64: btoa(raw),
                  entity_mapping: {},
                });
              });
          }}
        />
      </label>
      <button
        disabled={
          locked || !source.source_namespace.trim() || !source.content_base64
        }
        onClick={() =>
          void act(async () => {
            setPreview(
              await api(base + "/workshop/unit-import/preview", "POST", source),
            );
            setConfirmed(false);
          })
        }
      >
        检查副本包与当前依据
      </button>
      <button
        disabled={locked}
        onClick={() =>
          change({
            ...source,
            filename: "",
            content_base64: "",
            entity_mapping: {},
          })
        }
      >
        清除导入选择
      </button>
      {preview && (
        <>
          <p>{preview.boundary}</p>
          {preview.output.candidates.map((c, i) => (
            <div key={i}>
              <strong>{c.title}</strong>
              {c.unresolved.map((s, n) => (
                <p key={n}>{s}</p>
              ))}
            </div>
          ))}
          {preview.unmapped_entities.length > 0 && (
            <>
              <label>
                查找本作对应人物或事物
                <input
                  readOnly={busy}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </label>
              <button
                disabled={locked}
                onClick={() =>
                  void act(async () => {
                    const v = await api<{ items: typeof entities }>(
                      `${base}/memory-explorer-options?search=${encodeURIComponent(search)}`,
                    );
                    setEntities(v.items);
                  })
                }
              >
                查找人物或事物
              </button>
              {preview.unmapped_entities.map((id) => (
                <label key={id}>
                  来源人物或事物 {id.slice(0, 12)}
                  <select
                    disabled={locked}
                    value={source.entity_mapping[id] ?? ""}
                    onChange={(e) => {
                      const mapping = { ...source.entity_mapping };
                      if (e.target.value) mapping[id] = e.target.value;
                      else delete mapping[id];
                      setSource({
                        ...source,
                        entity_mapping: mapping,
                      });
                      pending.current = uid();
                      setConfirmed(false);
                    }}
                  >
                    <option value="">保持未关联</option>
                    {entities.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
              <p>更改映射后重新检查；未关联也可保存为待解决草案。</p>
            </>
          )}
          <label>
            导入核对说明
            <textarea
              readOnly={busy}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              disabled={locked}
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            确认这是可供本作使用的方案，已核对引用和缺口
          </label>
          <button
            disabled={locked || !confirmed || !note.trim()}
            onClick={() =>
              void act(async () => {
                const v = await api<WorkshopVersion>(
                  base + "/workshop/unit-import/save",
                  "POST",
                  {
                    ...source,
                    request_id: pending.current,
                    preview_hash: preview.preview_hash,
                    confirmed,
                    note,
                  },
                );
                await onSaved(v.id);
                change({
                  ...source,
                  filename: "",
                  content_base64: "",
                  entity_mapping: {},
                });
              })
            }
          >
            保存为待审候选
          </button>
        </>
      )}
    </details>
  );
}
