import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { hash, uid } from "./studio";
import { useCompositionGuard } from "./ime";
import type { Unit } from "./workshop";
type Chapter = {
  id: string;
  version_id: string;
  title: string;
  position: number;
};
type Evidence = {
  chapter_id: string;
  version_id: string;
  text_hash: string;
  start: number;
  end: number;
  exact_quote: string;
};
type Entry = {
  change_id: string;
  status: string;
  note: string;
  evidence: Evidence[];
};
type History = {
  basis: {
    plan: { version_id: string; revision: number };
    binding: { unit: Unit };
    accepted_chapters: Chapter[];
    boundary: string;
  };
  items: {
    id: string;
    current: boolean;
    request: { entries: Entry[]; reviewed_chapter_ids: string[] };
  }[];
};
const labels: Record<string, string> = {
  undetermined: "未判定",
  occurred: "已发生",
  changed: "与计划不同",
  not_observed: "所选章内尚未观察到",
};
export default function StudioActualChanges({
  base,
  unitId,
  onBusy,
}: {
  base: string;
  unitId: string;
  onBusy: (v: boolean) => void;
}) {
  const [data, setData] = useState<History>(),
    [entries, setEntries] = useState<Entry[]>([]),
    [chapters, setChapters] = useState<string[]>([]),
    [chapter, setChapter] = useState<Chapter>();
  const [archive, setArchive] = useState<{
    items: History["items"];
    boundary: string;
  }>();
  const [text, setText] = useState(""),
    [quote, setQuote] = useState(""),
    [busy, setBusy] = useState(false),
    [dirty, setDirty] = useState(false),
    [error, setError] = useState(""),
    [confirmed, setConfirmed] = useState(false);
  const ime = useCompositionGuard(),
    pending = useRef<{ key: string; id: string } | undefined>(undefined),
    locked = busy || ime.composing;
  useEffect(() => {
    let live = true;
    void api<History>(`${base}/workshop/actual/${unitId}`)
      .then((v) => {
        if (live) {
          setData(v);
          setEntries(
            v.basis.binding.unit.expected_changes.map((c) => ({
              change_id: c.id,
              status: "undetermined",
              note: "",
              evidence: [],
            })),
          );
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [base, unitId]);
  useEffect(() => {
    onBusy(busy || dirty || ime.composing);
    return () => onBusy(false);
  }, [busy, dirty, ime.composing, onBusy]);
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
  function edit(i: number, patch: Partial<Entry>) {
    setEntries(entries.map((e, n) => (n === i ? { ...e, ...patch } : e)));
    setDirty(true);
    pending.current = undefined;
  }
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h3>正文实际变化对照</h3>
      {error && <PlainError error={error} />}
      <button
        disabled={locked || dirty}
        onClick={() =>
          void act(async () =>
            setArchive(await api(`${base}/workshop/actual-archive/${unitId}`)),
          )
        }
      >
        读取历史核查原件（已撤回单元也可读）
      </button>
      {archive && (
        <div>
          <p>{archive.boundary}</p>
          {archive.items.map((r) => (
            <details key={r.id}>
              <summary>
                历史核查 {r.id.slice(0, 8)} ·{" "}
                {r.request.reviewed_chapter_ids.length} 章
              </summary>
              {r.request.entries.map((e) => (
                <div key={e.change_id}>
                  <p>
                    {e.note} · {labels[e.status]}
                  </p>
                  {e.evidence.map((v, i) => (
                    <blockquote key={i}>
                      {v.exact_quote}（所引正文版本 {v.version_id.slice(0, 8)}）
                    </blockquote>
                  ))}
                </div>
              ))}
            </details>
          ))}
        </div>
      )}
      <p>{data?.basis.boundary ?? "仅已采用的剧情单元可核查。"}</p>
      {data && (
        <>
          <p>本次只判断所选章节；未观察到不代表全书从未发生。</p>
          {data.basis.accepted_chapters.map((c) => (
            <div key={c.id}>
              <label>
                <input
                  type="checkbox"
                  checked={chapters.includes(c.id)}
                  disabled={locked}
                  onChange={() => {
                    setChapters(
                      chapters.includes(c.id)
                        ? chapters.filter((id) => id !== c.id)
                        : [...chapters, c.id],
                    );
                    setDirty(true);
                  }}
                />
                第 {c.position} 章 {c.title}
              </label>
              <button
                disabled={locked}
                onClick={() =>
                  void act(async () => {
                    const v = await api<{ content: string }>(
                      `${base}/chapters/${c.id}/versions/${c.version_id}`,
                    );
                    setChapter(c);
                    setText(v.content);
                    setQuote("");
                  })
                }
              >
                读取接受正文
              </button>
            </div>
          ))}
          {chapter && (
            <>
              <h4>{chapter.title}</h4>
              <textarea
                value={text}
                readOnly
                aria-label="已接受正文"
                rows={10}
              />
              <label>
                选取原文作为依据
                <textarea
                  value={quote}
                  readOnly={busy}
                  onChange={(e) => setQuote(e.target.value)}
                />
              </label>
            </>
          )}
          {entries.map((entry, i) => (
            <fieldset key={entry.change_id}>
              <legend>
                {
                  data.basis.binding.unit.expected_changes.find(
                    (c) => c.id === entry.change_id,
                  )?.possible_result
                }
              </legend>
              <label>
                对照结果
                <select
                  value={entry.status}
                  disabled={locked}
                  onChange={(e) => edit(i, { status: e.target.value })}
                >
                  {Object.entries(labels).map(([k, l]) => (
                    <option key={k} value={k}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                依据与仍需核对的部分
                <textarea
                  value={entry.note}
                  readOnly={busy}
                  onChange={(e) => edit(i, { note: e.target.value })}
                />
              </label>
              {entry.evidence.map((e, n) => (
                <p key={n}>
                  原文：{e.exact_quote}
                  <button
                    disabled={locked}
                    onClick={() =>
                      edit(i, {
                        evidence: entry.evidence.filter((_, j) => j !== n),
                      })
                    }
                  >
                    移除引文
                  </button>
                </p>
              ))}
              <button
                disabled={
                  locked ||
                  !chapter ||
                  !quote ||
                  !chapters.includes(chapter.id) ||
                  entry.evidence.length >= 8
                }
                onClick={() =>
                  void act(async () => {
                    if (!chapter) return;
                    const offset = text.indexOf(quote);
                    if (offset < 0) throw new Error("引文与正文不一致");
                    if (text.indexOf(quote, offset + 1) >= 0)
                      throw new Error("引文出现多次，请增加前后文字以唯一定位");
                    const start = Array.from(text.slice(0, offset)).length;
                    edit(i, {
                      evidence: [
                        ...entry.evidence,
                        {
                          chapter_id: chapter.id,
                          version_id: chapter.version_id,
                          text_hash: await hash(text),
                          start,
                          end: start + Array.from(quote).length,
                          exact_quote: quote,
                        },
                      ],
                    });
                  })
                }
              >
                附上当前选取原文
              </button>
            </fieldset>
          ))}
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              disabled={locked}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            确认核查所选接受稿，不执行奖励或状态结算
          </label>
          <button
            disabled={
              locked ||
              !confirmed ||
              !chapters.length ||
              entries.some((e) => !e.note.trim())
            }
            onClick={() =>
              void act(async () => {
                const packet = {
                  plan_version_id: data.basis.plan.version_id,
                  plan_revision: data.basis.plan.revision,
                  unit_id: unitId,
                  reviewed_chapter_ids: chapters,
                  entries,
                  confirmed: true,
                };
                const key = JSON.stringify(packet);
                if (pending.current?.key !== key)
                  pending.current = { key, id: uid() };
                await api(`${base}/workshop/actual`, "POST", {
                  ...packet,
                  request_id: pending.current.id,
                });
                setData(
                  await api<History>(`${base}/workshop/actual/${unitId}`),
                );
                setDirty(false);
                setConfirmed(false);
              })
            }
          >
            保存实际核查
          </button>
          <button
            disabled={locked}
            onClick={() => {
              setDirty(false);
              setEntries(
                data.basis.binding.unit.expected_changes.map((c) => ({
                  change_id: c.id,
                  status: "undetermined",
                  note: "",
                  evidence: [],
                })),
              );
              setChapters([]);
              setConfirmed(false);
            }}
          >
            清空未保存核查
          </button>
          <h4>核查历史</h4>
          {data.items.map((r) => (
            <article key={r.id}>
              <p>
                {r.current ? "所引版本仍有效" : "规划或正文已变，需复核"} ·
                已核查 {r.request.reviewed_chapter_ids.length} 章
              </p>
              {r.request.entries.map((e) => (
                <p key={e.change_id}>
                  {e.note} · {labels[e.status]}
                </p>
              ))}
            </article>
          ))}
        </>
      )}
    </section>
  );
}
