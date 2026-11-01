import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { studioBase, type Chapter, type StudioState } from "./studio";

type Entity = { id: string; name: string; entity_type: string };
type Options = { items: Entity[]; total: number; offset: number };
type Entry = {
  id: string;
  label: string;
  status: string;
  story: { axis: string; start: number; end: number | null; label: string };
  narrative: { chapter: number; scene: number };
  evidence: {
    chapter_id: string;
    version_id: string;
    start: number;
    end: number;
    exact_quote: string;
  } | null;
};
type Relation = Entry & {
  subject_id: string;
  object_id: string | null;
  value: string;
  polarity: string;
};
type Report = {
  request: {
    query: { policy: string; base_revision: number; memory_revision: number };
  };
  snapshot: { status: string; dirty_from: number | null; epoch: number };
  historical: boolean;
  nodes: { id: string; label: string; focus: boolean }[];
  graph_omitted_nodes: number;
  expanded_entities: number;
  omitted_expansions: number;
  relations: Relation[];
  relation_total: number;
  relation_offset: number;
  timeline: Entry[];
  timeline_total: number;
  timeline_offset: number;
  unresolved: { id: string; reason: string }[];
  limitations: string[];
};
const labels: Record<string, string> = {
  "objective:confirmed": "已确认事实",
  "author_setting:confirmed": "作者设定",
  "belief:confirmed": "人物信念",
  "reported:confirmed": "转述",
  "inference:proposed": "待确认推断",
  "plan:proposed": "未来规划",
  known: "已知",
  believed: "相信",
  suspected: "怀疑",
  heard: "听说",
  recorded: "已登记事件",
};
function status(value: string) {
  return labels[value] ?? (value.endsWith(":proposed") ? "待确认主张" : value);
}

export default function StudioMemoryExplorer({
  state,
  chapter,
  onBusy,
  initialFocus,
}: {
  state: StudioState;
  chapter?: Chapter;
  onBusy: (value: boolean) => void;
  initialFocus?: Entity;
}) {
  const base = studioBase(state.project);
  const [search, setSearch] = useState("");
  const [options, setOptions] = useState<Options>();
  const [focus, setFocus] = useState<Entity | undefined>(initialFocus);
  const [policy, setPolicy] = useState("author_audit");
  const [hops, setHops] = useState(1);
  const [axis, setAxis] = useState("主时间线");
  const [time, setTime] = useState(0);
  const [scene, setScene] = useState(1);
  const [baseRevision, setBaseRevision] = useState(state.memory.base_revision);
  const [memoryRevision, setMemoryRevision] = useState(
    state.memory.memory_revision,
  );
  const [report, setReport] = useState<Report>();
  const [selected, setSelected] = useState<Entry>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const graph = useRef<SVGSVGElement>(null);
  function exportGraph() {
    if (!graph.current) return;
    const copy = graph.current.cloneNode(true) as SVGSVGElement;
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("width", "720");
    copy.setAttribute("height", String(height));
    copy.setAttribute(
      "style",
      "color:#26353b;background:white;font-family:sans-serif",
    );
    const url = URL.createObjectURL(
      new Blob([new XMLSerializer().serializeToString(copy)], {
        type: "image/svg+xml",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "当前视角关系图.svg";
    void saveExportFromLink(a).catch(() => {});
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  useEffect(() => {
    setReport(undefined);
    setSelected(undefined);
  }, [
    base,
    focus,
    policy,
    hops,
    axis,
    time,
    scene,
    baseRevision,
    memoryRevision,
    chapter,
    state.memory,
  ]);
  useEffect(() => {
    let closed = false;
    void api<Options>(
      `${base}/memory-explorer-options?search=${encodeURIComponent(search)}`,
    )
      .then((value) => {
        if (!closed) setOptions(value);
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
    };
  }, [base, search, state.memory.memory_revision]);
  async function load(relationOffset = 0, timelineOffset = 0) {
    if (!focus || !chapter) return;
    setBusy(true);
    setError("");
    setSelected(undefined);
    try {
      setReport(
        await api<Report>(`${base}/memory-explorer`, "POST", {
          focus_id: focus.id,
          hops: policy === "character" ? 1 : hops,
          relation_offset: relationOffset,
          timeline_offset: timelineOffset,
          query: {
            base_revision: baseRevision,
            memory_revision: memoryRevision,
            story_axis: axis,
            story_at: time,
            narrative: { chapter: chapter.position, scene },
            policy,
            character_id: policy === "character" ? focus.id : null,
            entity_ids: policy === "author_audit" ? [focus.id] : [],
          },
        }),
      );
    } catch (e) {
      setReport(undefined);
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const names = new Map(report?.nodes.map((node) => [node.id, node.label]));
  const name = (id: string) => names.get(id) ?? `对象 ${id.slice(0, 8)}`;
  const height = Math.max(220, ((report?.nodes.length ?? 1) - 1) * 52 + 30);
  const points = new Map(
    report?.nodes.map((node, i) => [
      node.id,
      { x: i === 0 ? 120 : 530, y: i === 0 ? height / 2 : 30 + (i - 1) * 52 },
    ]),
  );
  return (
    <details className="memory-explorer" open={initialFocus ? true : undefined}>
      <summary>人物关系与时间线</summary>
      <p>
        先选本章及中心人物。作者视角查看登记的关系；人物视角仅查看他已获知的内容。未连线不等于没有关系。
      </p>
      {error && <PlainError error={error} />}
      <fieldset disabled={busy}>
        <label>
          检索人物或事物
          <input value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
        <label>
          中心人物或事物
          <select
            value={focus?.id ?? ""}
            onChange={(e) =>
              setFocus(
                options?.items.find((item) => item.id === e.target.value),
              )
            }
          >
            <option value="">选择中心</option>
            {focus && !options?.items.some((item) => item.id === focus.id) && (
              <option value={focus.id}>{focus.name}</option>
            )}
            {options?.items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {item.entity_type}
              </option>
            ))}
          </select>
        </label>
        <p>
          作者检索控件：{options?.total ?? 0} 项，每页 100
          项。此名称列表不属于人物视角输出。
        </p>
        <button
          disabled={!options || options.offset === 0}
          onClick={() => {
            setSearch(search);
            void api<Options>(
              `${base}/memory-explorer-options?search=${encodeURIComponent(search)}&offset=${Math.max(0, (options?.offset ?? 0) - 100)}`,
            )
              .then(setOptions)
              .catch((e) => setError(String(e)));
          }}
        >
          上一页人物
        </button>
        <button
          disabled={!options || options.offset + 100 >= options.total}
          onClick={() => {
            void api<Options>(
              `${base}/memory-explorer-options?search=${encodeURIComponent(search)}&offset=${(options?.offset ?? 0) + 100}`,
            )
              .then(setOptions)
              .catch((e) => setError(String(e)));
          }}
        >
          下一页人物
        </button>
        <label>
          关系查看视角
          <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option value="author_audit">作者视角</option>
            <option value="character">人物视角</option>
          </select>
        </label>
        <label>
          展开层数
          <select
            value={policy === "character" ? 1 : hops}
            disabled={policy === "character"}
            onChange={(e) => setHops(Number(e.target.value))}
          >
            <option value={1}>一层关系</option>
            <option value={2}>两层关系</option>
          </select>
        </label>
        <div className="studio-grid">
          <label>
            故事时间轴
            <input value={axis} onChange={(e) => setAxis(e.target.value)} />
          </label>
          <label>
            故事时间点
            <input
              type="number"
              min={0}
              value={time}
              onChange={(e) => setTime(Number(e.target.value))}
            />
          </label>
          <label>
            本章场景位置
            <input
              type="number"
              min={1}
              value={scene}
              onChange={(e) => setScene(Number(e.target.value))}
            />
          </label>
          <label>
            正文历史修订
            <input
              type="number"
              min={0}
              max={state.memory.base_revision}
              value={baseRevision}
              onChange={(e) => setBaseRevision(Number(e.target.value))}
            />
          </label>
          <label>
            记忆历史修订
            <input
              type="number"
              min={0}
              max={state.memory.memory_revision}
              value={memoryRevision}
              onChange={(e) => setMemoryRevision(Number(e.target.value))}
            />
          </label>
        </div>
        <button
          onClick={() => {
            setBaseRevision(state.memory.base_revision);
            setMemoryRevision(state.memory.memory_revision);
          }}
        >
          采用最新修订
        </button>
        <button
          disabled={
            !focus ||
            !chapter ||
            (policy === "character" && focus.entity_type !== "character")
          }
          onClick={() => void load()}
        >
          查看关系与时间线
        </button>
        <p>
          当前章位：{chapter?.position ?? "尚未选择章节"}
          。历史修订不会覆盖现在的正文。
        </p>
      </fieldset>
      {report && (
        <section aria-label="关系与时间线结果">
          <h3>
            {report.request.query.policy === "character"
              ? "人物可知的关系"
              : "作者登记的关系"}
          </h3>
          <p>
            {report.historical ? "历史原件副本" : "当前原件副本"} · 正文修订{" "}
            {report.request.query.base_revision} / 记忆修订{" "}
            {report.request.query.memory_revision} · 记忆状态{" "}
            {report.snapshot.status} · 更新批次 {report.snapshot.epoch}
            {report.snapshot.dirty_from !== null
              ? ` · 从第 ${report.snapshot.dirty_from} 章起待重建`
              : ""}
          </p>
          <p>
            实线表示确认事实或已知；虚线表示信念、转述或待确认内容。箭头表示主张从主体指向对象，不表示好感分数。
          </p>
          <div className="memory-graph-scroll">
            <svg
              ref={graph}
              viewBox={`0 0 720 ${height}`}
              role="img"
              aria-label="人物关系图，完整内容另有可操作的文字列表"
            >
              <defs>
                <marker
                  id="memory-arrow"
                  markerWidth="8"
                  markerHeight="8"
                  refX="7"
                  refY="3"
                  orient="auto"
                >
                  <path d="M0,0 L0,6 L7,3 z" fill="currentColor" />
                </marker>
              </defs>
              {report.relations
                .filter(
                  (r) =>
                    r.object_id &&
                    points.has(r.subject_id) &&
                    points.has(r.object_id),
                )
                .map((r) => {
                  const a = points.get(r.subject_id)!;
                  const b = points.get(r.object_id!)!;
                  return (
                    <line
                      key={r.id}
                      x1={a.x + 12}
                      y1={a.y}
                      x2={b.x - 14}
                      y2={b.y}
                      stroke="currentColor"
                      strokeWidth="1.5"
                      opacity=".55"
                      strokeDasharray={
                        [
                          "objective:confirmed",
                          "author_setting:confirmed",
                          "known",
                        ].includes(r.status)
                          ? undefined
                          : "6 5"
                      }
                      markerEnd="url(#memory-arrow)"
                    >
                      <title>
                        {r.label}：{r.value} · {status(r.status)}
                      </title>
                    </line>
                  );
                })}
              {report.nodes.map((node) => {
                const p = points.get(node.id)!;
                return (
                  <g key={node.id}>
                    <circle
                      cx={p.x}
                      cy={p.y}
                      r={node.focus ? 12 : 8}
                      fill="currentColor"
                    />
                    <text
                      x={p.x + 18}
                      y={p.y + 5}
                      fill="currentColor"
                      fontSize="14"
                    >
                      {node.label.slice(0, 13)}
                      <title>{node.label}</title>
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
          <button disabled={busy} onClick={exportGraph}>
            导出当前视角的关系图（SVG）
          </button>
          <p>
            本次展开 {report.expanded_entities} 个主体，图中{" "}
            {report.nodes.length} 个节点，另有 {report.graph_omitted_nodes}{" "}
            个节点见文字列表。大图可滚动。
          </p>
          {report.omitted_expansions > 0 && (
            <p>
              另有 {report.omitted_expansions}{" "}
              个相邻对象未展开第二层。请将其选为中心查看，当前清单不是完整关系网络。
            </p>
          )}
          <h4>关系与人物状态 · 共 {report.relation_total} 项</h4>
          {report.relations.length === 0 && (
            <p>此范围暂无有效关系，不能据此断定人物没有关系。</p>
          )}
          <ol start={report.relation_offset + 1}>
            {report.relations.map((r) => (
              <li key={r.id}>
                <button className="memory-entry" onClick={() => setSelected(r)}>
                  {name(r.subject_id)} →{" "}
                  {r.object_id ? name(r.object_id) : "自身状态"}：{r.label} ·{" "}
                  {r.value} · {r.polarity === "negative" ? "否定" : "肯定"} ·{" "}
                  {status(r.status)}
                </button>
              </li>
            ))}
          </ol>
          <button
            disabled={busy || report.relation_offset === 0}
            onClick={() =>
              void load(
                Math.max(0, report.relation_offset - 100),
                report.timeline_offset,
              )
            }
          >
            上一页关系
          </button>
          <button
            disabled={
              busy || report.relation_offset + 100 >= report.relation_total
            }
            onClick={() =>
              void load(report.relation_offset + 100, report.timeline_offset)
            }
          >
            下一页关系
          </button>
          <h3>故事时间线 · 共 {report.timeline_total} 项</h3>
          <p>
            故事时间与阅读顺序分开标注；人物视角只列获知的内容，不展示隐藏事件。
          </p>
          <ol start={report.timeline_offset + 1}>
            {report.timeline.map((item) => (
              <li key={item.id}>
                <button
                  className="memory-entry"
                  onClick={() => setSelected(item)}
                >
                  故事 {item.story.axis} / {item.story.start} · 第{" "}
                  {item.narrative.chapter} 章第 {item.narrative.scene} 场 ·{" "}
                  {item.label} · {status(item.status)}
                </button>
              </li>
            ))}
          </ol>
          <button
            disabled={busy || report.timeline_offset === 0}
            onClick={() =>
              void load(
                report.relation_offset,
                Math.max(0, report.timeline_offset - 100),
              )
            }
          >
            上一页事件
          </button>
          <button
            disabled={
              busy || report.timeline_offset + 100 >= report.timeline_total
            }
            onClick={() =>
              void load(report.relation_offset, report.timeline_offset + 100)
            }
          >
            下一页事件
          </button>
          {selected && (
            <aside aria-label="关系或事件详情">
              <h4>
                {selected.label} · {status(selected.status)}
              </h4>
              <p>
                故事时间：{selected.story.axis} / {selected.story.start} 至{" "}
                {selected.story.end ?? "尚未结束"}；叙事位置：第{" "}
                {selected.narrative.chapter} 章第 {selected.narrative.scene}{" "}
                场。
              </p>
              {selected.evidence ? (
                <>
                  <blockquote>{selected.evidence.exact_quote}</blockquote>
                  <p>
                    原文版本 {selected.evidence.version_id}，字符范围{" "}
                    {selected.evidence.start}–{selected.evidence.end}
                    。来源仅证明记录可定位，含义仍需作者判断。
                  </p>
                </>
              ) : (
                <p>
                  人物视角不提供作者原文或隐藏身份。此处只表示该人物的认知。
                </p>
              )}
            </aside>
          )}
          <details>
            <summary>未解决记录 · {report.unresolved.length} 项</summary>
            <p>
              这些内容没有作为有效关系或事件展示；请在来源审查和影响检查中处理。
            </p>
            <ul>
              {report.unresolved.map((item) => (
                <li key={item.id}>
                  {item.id} · {item.reason}
                </li>
              ))}
            </ul>
          </details>
          {report.limitations.map((text) => (
            <p key={text}>{text}</p>
          ))}
        </section>
      )}
    </details>
  );
}
