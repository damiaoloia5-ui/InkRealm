import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { studioBase, type ChapterState, type StudioState } from "./studio";

type Option = { id: string; kind: string; label: string };
type Options = { total: number; offset: number; items: Option[] };
type Impact = {
  preview_hash: string;
  source: { is_current: boolean } | null;
  counts: {
    active_records: number;
    direct: number;
    dependent: number;
    outside_recorded_dependencies: number;
  };
  affected: {
    record_id: string;
    kind: string;
    label: string;
    direct: boolean;
    via: { record_id: string; relation: string } | null;
    narrative: { chapter: number; scene: number } | null;
    evidence: {
      chapter_id: string;
      version_id: string;
      start: number;
      end: number;
      exact_quote: string;
    } | null;
  }[];
  chapters: {
    id: string;
    title: string;
    position: number;
    record_ids: string[];
  }[];
  limitations: string[];
};
const kinds: Record<string, string> = {
  entity: "人物/事物",
  alias: "别名",
  assertion: "事实/主张",
  event: "事件",
  knowledge: "人物认知",
};
const relations: Record<string, string> = {
  entity_id: "名称所属人物或事物",
  speaker_id: "使用此称呼的人物",
  subject_id: "主张涉及的主体",
  object_id: "主张涉及的对象",
  character_id: "相关人物",
  assertion_id: "认知所依据的主张",
  acquired_event: "获得认知的事件",
  transmission_source: "消息来源",
  affected_entities: "事件涉及的对象",
  preconditions: "事件前提",
  additions: "事件新增状态",
  closures: "事件结束状态",
  after_events: "前置事件",
  event_additions: "该事件产生的状态",
  event_closures: "该事件结束的状态",
};
function readableLabel(
  item: { kind: string; label: string } | undefined,
  fallback = "",
) {
  if (!item) return fallback;
  if (item.kind !== "knowledge") return item.label;
  const modes: Record<string, string> = {
    known: "已知",
    believed: "相信",
    suspected: "怀疑",
    heard: "听说",
  };
  return modes[item.label.split("：").at(-1) ?? ""] ?? item.label;
}

export default function StudioMemoryImpact({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const base = studioBase(state.project);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [options, setOptions] = useState<Options>();
  const [query, setQuery] = useState("");
  const [roots, setRoots] = useState<Option[]>([]);
  const [mode, setMode] = useState("records");
  const [chapter, setChapter] = useState("");
  const [versions, setVersions] = useState<ChapterState>();
  const [version, setVersion] = useState("");
  const [source, setSource] = useState<{ content: string }>();
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [report, setReport] = useState<{ key: string; value: Impact }>();
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  useEffect(() => {
    let live = true;
    void api<Options>(base + "/memory-impact-options")
      .then((r) => {
        if (live) setOptions(r);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [base]);
  async function act(task: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const quote = source
    ? Array.from(source.content).slice(start, end).join("")
    : "";
  const body =
    mode === "records"
      ? { roots: roots.map((r) => r.id) }
      : {
          chapter_id: chapter,
          version_id: version,
          ranges: [{ start, end, exact_quote: quote }],
        };
  const key = JSON.stringify([body, state.memory, state.readiness]);
  const current = report?.key === key;
  const visible =
    report?.value.affected.filter(
      (r) =>
        !filter ||
        r.evidence?.chapter_id === filter ||
        r.narrative?.chapter ===
          state.chapters.find((c) => c.id === filter)?.position,
    ) ?? [];
  async function search(offset = 0) {
    setOptions(
      await api(
        `${base}/memory-impact-options?offset=${offset}&query=${encodeURIComponent(query)}`,
      ),
    );
  }
  return (
    <details className="studio-review">
      <summary>查看旧章或设定的影响范围</summary>
      <p>
        从具体原文或记忆记录出发，查看后续依赖。此操作仅分析，不修改正文或记忆。
      </p>
      {error && <PlainError error={error} />}
      <fieldset disabled={busy}>
        <label>
          影响起点
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="records">已登记的事实、事件或人物</option>
            <option value="source">某章版本的原文范围</option>
          </select>
        </label>
        {mode === "records" ? (
          <>
            <label>
              搜索记忆名称或编号
              <input value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            <button onClick={() => void act(() => search())}>
              搜索影响起点
            </button>
            <p>
              当前搜索共 {options?.total ?? 0} 项；已选 {roots.length} 项。
            </p>
            {roots.map((r) => (
              <button
                key={r.id}
                onClick={() => setRoots(roots.filter((v) => v.id !== r.id))}
              >
                移除起点：{readableLabel(r)}
              </button>
            ))}
            {options?.items.map((r) => (
              <label key={r.id}>
                <input
                  type="checkbox"
                  checked={roots.some((v) => v.id === r.id)}
                  disabled={
                    !roots.some((v) => v.id === r.id) && roots.length >= 128
                  }
                  onChange={(e) =>
                    setRoots(
                      e.target.checked
                        ? [...roots, r]
                        : roots.filter((v) => v.id !== r.id),
                    )
                  }
                />
                {kinds[r.kind]} · {readableLabel(r)}
              </label>
            ))}
            <button
              disabled={!options || options.offset === 0}
              onClick={() =>
                void act(() =>
                  search(Math.max(0, (options?.offset ?? 0) - 100)),
                )
              }
            >
              上一页记忆
            </button>
            <button
              disabled={!options || options.offset + 100 >= options.total}
              onClick={() =>
                void act(() => search((options?.offset ?? 0) + 100))
              }
            >
              下一页记忆
            </button>
          </>
        ) : (
          <>
            <label>
              影响来源章节
              <select
                value={chapter}
                onChange={(e) => {
                  const id = e.target.value;
                  setChapter(id);
                  setSource(undefined);
                  setVersions(undefined);
                  setVersion("");
                  setStart(0);
                  setEnd(0);
                  if (id)
                    void act(async () => {
                      const r = await api<ChapterState>(
                        `${base}/chapters/${id}`,
                      );
                      setVersions(r);
                    });
                }}
              >
                <option value="">选择章节</option>
                {state.chapters.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.position} · {c.title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              影响来源版本
              <select
                value={version}
                onChange={(e) => {
                  const id = e.target.value;
                  setVersion(id);
                  setSource(undefined);
                  setStart(0);
                  setEnd(0);
                  if (id)
                    void act(async () =>
                      setSource(
                        await api(`${base}/chapters/${chapter}/versions/${id}`),
                      ),
                    );
                }}
              >
                <option value="">选择固定版本</option>
                {versions?.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.id.slice(0, 12)}
                    {v.id === versions.acceptance.current_version
                      ? " · 当前正式稿"
                      : " · 历史/候选稿"}
                  </option>
                ))}
              </select>
            </label>
            {source && (
              <>
                <label>
                  影响来源原文（可选择范围）
                  <textarea
                    readOnly
                    value={source.content}
                    onSelect={(e) => {
                      const t = e.currentTarget;
                      setStart(
                        Array.from(t.value.slice(0, t.selectionStart)).length,
                      );
                      setEnd(
                        Array.from(t.value.slice(0, t.selectionEnd)).length,
                      );
                    }}
                  />
                </label>
                <label>
                  影响范围起点
                  <input
                    type="number"
                    min={0}
                    value={start}
                    onChange={(e) => setStart(Number(e.target.value))}
                  />
                </label>
                <label>
                  影响范围终点
                  <input
                    type="number"
                    min={0}
                    value={end}
                    onChange={(e) => setEnd(Number(e.target.value))}
                  />
                </label>
                <pre>{quote || "（插入点）"}</pre>
              </>
            )}
          </>
        )}
        <button
          disabled={
            mode === "records"
              ? !roots.length
              : !source ||
                start > end ||
                end > Array.from(source.content).length
          }
          onClick={() =>
            void act(async () => {
              const value = await api<Impact>(
                base + "/memory-impact",
                "POST",
                body,
              );
              setReport({ key, value });
              setPage(0);
              setFilter("");
            })
          }
        >
          分析已登记依赖
        </button>
      </fieldset>
      {report && (
        <section>
          <h3>影响清单</h3>
          {!current && (
            <p role="status">
              起点或当前版本已变化，以下为旧清单，请重新分析。
            </p>
          )}
          {report.value.source && !report.value.source.is_current && (
            <p>分析的是历史或候选稿，尚不能当作当前正式稿的影响结论。</p>
          )}
          <p>
            直接关联 {report.value.counts.direct} 项，后续依赖{" "}
            {report.value.counts.dependent} 项，未进入已登记依赖链{" "}
            {report.value.counts.outside_recorded_dependencies} 项。
          </p>
          {report.value.limitations.map((t) => (
            <p key={t}>{t}</p>
          ))}
          <label>
            按影响章节查看
            <select
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setPage(0);
              }}
            >
              <option value="">全部影响章节</option>
              {report.value.chapters.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.position} · {c.title}（{c.record_ids.length} 项）
                </option>
              ))}
            </select>
          </label>
          <p>
            清单 {visible.length ? page * 50 + 1 : 0}–
            {Math.min((page + 1) * 50, visible.length)} / {visible.length}
          </p>
          {visible.slice(page * 50, (page + 1) * 50).map((r) => (
            <details key={r.record_id}>
              <summary>
                {r.direct ? "直接关联" : "后续依赖"} · {kinds[r.kind]} ·{" "}
                {readableLabel(r)}
              </summary>
              <p>
                章位：
                {r.narrative
                  ? `${r.narrative.chapter} 章 / ${r.narrative.scene} 场`
                  : "未记录"}
                ；记录：{r.record_id}
              </p>
              {r.via && (
                <p>
                  来自：
                  {readableLabel(
                    report.value.affected.find(
                      (v) => v.record_id === r.via?.record_id,
                    ),
                    r.via.record_id,
                  )}
                  （{relations[r.via.relation] ?? "相关依赖"}）
                </p>
              )}
              {r.evidence && (
                <>
                  <blockquote>{r.evidence.exact_quote}</blockquote>
                  <p>
                    来源版本 {r.evidence.version_id.slice(0, 12)}，原文位置{" "}
                    {r.evidence.start}–{r.evidence.end}
                  </p>
                </>
              )}
            </details>
          ))}
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>
            上一页影响
          </button>
          <button
            disabled={(page + 1) * 50 >= visible.length}
            onClick={() => setPage(page + 1)}
          >
            下一页影响
          </button>
        </section>
      )}
    </details>
  );
}
