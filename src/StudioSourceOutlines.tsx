import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, exportText, stream, type Connection } from "./api";
import { defaultBudget, uid } from "./studio";
import { useCompositionGuard } from "./ime";
import type { ResearchSelection } from "./StudioResearchCases";

type Evidence = {
  chapter_id: string;
  chapter_hash: string;
  start: number;
  end: number;
  exact_quote: string;
};
type Node = {
  id: string;
  kind: string;
  title: string;
  summary: string;
  certainty: string;
  state: string;
  evidence: Evidence[];
  [key: string]: unknown;
};
type Output = {
  snapshot_id: string;
  unit_id: string;
  coverage: string;
  nodes: Node[];
  missing_information: string[];
};
type Unit = {
  id: string;
  stage: string;
  ready: boolean;
  current: boolean;
  checkpoint_id: string | null;
  scope: { chapter_id: string; start: number; end: number }[];
};
type Point = { id: string; output: Output; origin: string };
type ReusePlan = {
  source_job_id: string;
  target_job_id: string;
  plan_hash: string;
  reusable_units: string[];
  added_chapters: string[];
  changed_chapters: string[];
  reordered_or_renamed: string[];
  not_available_in_new_snapshot: string[];
  explanation: string;
};
type Job = {
  id: string;
  status: string;
  revision: number;
  source_coverage: string;
  processing_complete: boolean;
  changed_source_chapters: string[];
  processed_characters: number;
  selected_characters: number;
  completed_units: number;
  total_units: number;
  request: {
    model: string;
    budget: typeof defaultBudget;
    snapshot_id: string;
    chapter_ids: string[];
  };
  tasks: Unit[];
  checkpoints: Record<string, Point>;
  calls: { id: string; state: string; unit_id: string; current: boolean }[];
  history: { id: string; unit_id: string; origin: string }[];
};
type Result = {
  call: { id: string; state: string };
  workflow_current: boolean;
  proposal?: { output: Output };
  outline_basis?: { job_id: string; unit_id: string };
};
const labels: Record<string, string> = {
  viewpoint: "视角",
  story_time: "故事时间（与叙述顺序区分）",
  place: "地点",
  goal: "诉求",
  obstacle: "阻力",
  dialogue_intent: "对话意图",
  psychological_change: "心理变化",
  information_gap: "信息差",
  cost: "代价",
  result: "结果",
  mainline_role: "主线作用",
  carry_in: "前文承接",
  carry_out: "待后文收束",
  identity_key: "身份区分",
  known_information: "已知信息",
  capability_boundary: "能力边界",
};
const kinds: Record<string, string> = {
  scene: "场景细纲",
  chapter: "章纲",
  unit: "事件单元",
  outline: "范围总纲",
  character: "人物",
  relation: "关系",
  clue: "线索",
};

export default function StudioSourceOutlines({
  base,
  snapshot,
  disabled,
  onBusy,
  onPattern,
}: {
  base: string;
  snapshot?: {
    id: string;
    title: string;
    chapters: { chapter_id: string; ordinal: number; title: string }[];
  };
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onPattern: (value: ResearchSelection) => void;
}) {
  const [jobs, setJobs] = useState<{ id: string; chapter_count: number }[]>([]);
  const [selected, setSelected] = useState("");
  const [job, setJob] = useState<Job>();
  const [reuseSource, setReuseSource] = useState("");
  const [reusePlan, setReusePlan] = useState<ReusePlan>();
  const [model, setModel] = useState("");
  const [models, setModels] = useState<Connection["models"]>([]);
  const [chapters, setChapters] = useState<string[]>([]);
  const [chunk, setChunk] = useState(3000);
  const [inputBudget, setInputBudget] = useState(defaultBudget.input_tokens);
  const [calls, setCalls] = useState(3);
  const [consent, setConsent] = useState(false);
  const [profile, setProfile] = useState("");
  const [unitId, setUnitId] = useState("");
  const [draft, setDraft] = useState<Output>();
  const [original, setOriginal] = useState("");
  const [note, setNote] = useState("");
  const [restoreId, setRestoreId] = useState("");
  const [unknownConfirmed, setUnknownConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [source, setSource] = useState<{
    text: string;
    start: number;
    end: number;
  }>();
  const abort = useRef<AbortController | null>(null);
  const stop = useRef(false);
  const requests = useRef(new Map<string, string>());
  const composition = useCompositionGuard();
  const dirty = !!draft && JSON.stringify(draft) !== original;
  const locked = busy || disabled || composition.composing;
  useEffect(() => {
    onBusy(busy || dirty || composition.composing);
    return () => onBusy(false);
  }, [busy, dirty, composition.composing, onBusy]);
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      api<Connection>("/connection"),
      api<typeof jobs>(base + "/source-outlines"),
    ])
      .then(([c, j]) => {
        if (!cancelled) {
          setModels(c.models);
          setModel(c.models[0]?.id ?? "");
          setJobs(j);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
      stop.current = true;
      abort.current?.abort();
    };
  }, [base]);
  useEffect(() => {
    setChapters([]);
    setConsent(false);
  }, [snapshot?.id]);
  function requestId(key: string) {
    if (!requests.current.has(key)) requests.current.set(key, uid());
    return requests.current.get(key)!;
  }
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
  async function refresh(id = selected) {
    const value = await api<Job>(base + "/source-outlines/" + id);
    setJob(value);
    return value;
  }
  function edit(value: Job, unit: string) {
    setUnitId(unit);
    const output = value.checkpoints[unit]?.output;
    setDraft(output ? structuredClone(output) : undefined);
    setOriginal(JSON.stringify(output));
    setNote("");
    setSource(undefined);
  }
  async function recover(callId: string, current: Job) {
    const result = await api<Result>(base + "/runs/" + callId);
    if (
      !result.workflow_current ||
      !result.proposal ||
      result.outline_basis?.job_id !== current.id
    )
      throw new Error(
        "该运行未完成、依据已变化或不属于此任务。保留运行 ID，不会自动重发。",
      );
    const unit = result.outline_basis.unit_id;
    await api(base + `/source-outlines/${current.id}/checkpoints`, "POST", {
      request_id: callId,
      unit_id: unit,
      expected_previous: current.checkpoints[unit]?.id ?? null,
      call_id: callId,
      output: result.proposal.output,
      note: "保存已完成模型运行的研究候选，语义待作者回读。",
      confirmed: true,
    });
    return refresh(current.id);
  }
  async function run() {
    if (!job) return;
    stop.current = false;
    let current = await refresh(job.id);
    if (current.status !== "active") throw new Error("请先恢复任务状态。");
    for (let index = 0; index < calls && !stop.current; index++) {
      const next = current.tasks.find((t) => t.ready);
      if (!next) {
        if (!current.processing_complete)
          throw new Error(
            "尚有失效或缺少依赖的单元，请核对新版来源或下层结果后继续；未将其计为完成。",
          );
        setNotice("所选范围的分层处理已完成，结论仍须回读核对。");
        break;
      }
      setUnitId(next.id);
      setNotice(
        `正在处理 ${current.completed_units + 1}/${current.total_units}：${next.stage}`,
      );
      const prior = current.calls.filter((c) => c.unit_id === next.id).at(-1);
      if (prior?.state === "completed" && prior.current) {
        current = await recover(prior.id, current);
        continue;
      }
      if (
        prior &&
        ["reserved", "preparing", "dispatched", "outcome_unknown"].includes(
          prior.state,
        )
      ) {
        setRestoreId(prior.id);
        throw new Error(
          "发现未结算调用。请先恢复记录或明确确认中断用量未知，自动续做已停止。",
        );
      }
      const body = {
        stage: "source_outline",
        outline_task: { job_id: current.id, unit_id: next.id },
        model: current.request.model,
        budget: current.request.budget,
      };
      const prepared = await api<{ scope_hash: string }>(
        base + "/runs/prepare",
        "POST",
        body,
      );
      abort.current = new AbortController();
      let callId = "";
      try {
        await stream(
          base + "/runs/execute",
          abort.current.signal,
          (event) => {
            if (event.skill_call_id) {
              callId = event.skill_call_id;
              setRestoreId(callId);
            }
            if (event.message) setNotice(event.message);
          },
          {
            ...body,
            scope_hash: prepared.scope_hash,
            profile_id: profile,
            request_key: uid(),
            confirmed: true,
          },
        );
      } finally {
        abort.current = null;
      }
      if (!callId) throw new Error("没有取得运行操作记录，未启动下一单元。");
      current = await recover(callId, current);
    }
    edit(current, unitId || current.tasks[0].id);
    if (stop.current) {
      await api(base + `/source-outlines/${current.id}/status`, "PUT", {
        request_id: uid(),
        expected_revision: current.revision,
        status: "paused",
      });
      await refresh(current.id);
      setNotice("已在当前单元完成后暂停，检查点已保存。");
    }
  }
  function update(index: number, field: string, value: unknown) {
    if (draft)
      setDraft({
        ...draft,
        nodes: draft.nodes.map((n, i) =>
          i === index ? { ...n, [field]: value } : n,
        ),
      });
  }
  return (
    <details className="studio-aux" {...composition.handlers}>
      <summary>自动提取大纲、细纲与人物档案</summary>
      <p>
        先逐段拆解，再逐层汇总。每次最多处理所授权的调用数；重开应用后可续做。研究候选不会成为自己的小说事实。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || disabled}>
        <legend>建立固定范围任务</legend>
        <p>当前来源：{snapshot?.title ?? "先在上方打开一份研究资料"}</p>
        <label>
          模型
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setConsent(false);
            }}
          >
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id}
              </option>
            ))}
          </select>
        </label>
        {snapshot && (
          <details>
            <summary>
              选择章节（已选 {chapters.length}/{snapshot.chapters.length}）
            </summary>
            <button
              onClick={() => {
                setChapters(snapshot.chapters.map((c) => c.chapter_id));
                setConsent(false);
              }}
            >
              选择文件中所有已存章节
            </button>
            <button
              onClick={() => {
                setChapters([]);
                setConsent(false);
              }}
            >
              清空选章
            </button>
            {snapshot.chapters.map((c) => (
              <label key={c.chapter_id}>
                <input
                  type="checkbox"
                  checked={chapters.includes(c.chapter_id)}
                  onChange={(e) => {
                    setChapters(
                      e.target.checked
                        ? [...chapters, c.chapter_id]
                        : chapters.filter((k) => k !== c.chapter_id),
                    );
                    setConsent(false);
                  }}
                />
                {c.ordinal} · {c.title}
              </label>
            ))}
          </details>
        )}
        <label>
          计算分块字符数
          <input
            type="number"
            min={500}
            max={6000}
            value={chunk}
            onChange={(e) => {
              setChunk(Number(e.target.value));
              setConsent(false);
            }}
          />
        </label>
        <p>计算分块不会强制决定事件单元边界；缺章保持缺口。</p>
        <label>
          单次输入预算
          <select
            value={inputBudget}
            onChange={(e) => {
              setInputBudget(Number(e.target.value));
              setConsent(false);
            }}
          >
            <option value={50000}>常规：五万输入预算</option>
            <option value={100000}>
              较大汇总：十万输入预算（需模型支持较长上下文）
            </option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
          />
          确认所选范围与模型；建立任务不会立即调用模型
        </label>
        <button
          disabled={
            locked ||
            dirty ||
            !snapshot ||
            !chapters.length ||
            !model ||
            !consent
          }
          onClick={() =>
            void act(async () => {
              const body = {
                snapshot_id: snapshot!.id,
                chapter_ids: snapshot!.chapters
                  .filter((c) => chapters.includes(c.chapter_id))
                  .map((c) => c.chapter_id),
                chunk_characters: chunk,
                model,
                budget: {
                  ...defaultBudget,
                  input_tokens: inputBudget,
                  window_tokens: inputBudget === 100000 ? 128000 : 64000,
                },
                confirmed: true,
              };
              const value = await api<{ id: string }>(
                base + "/source-outlines",
                "POST",
                { ...body, request_id: requestId(JSON.stringify(body)) },
              );
              setSelected(value.id);
              setProfile("");
              setJobs(await api(base + "/source-outlines"));
              const fresh = await refresh(value.id);
              edit(fresh, fresh.tasks[0].id);
            })
          }
        >
          建立拆书任务
        </button>
        <label>
          已有任务
          <select
            value={selected}
            disabled={dirty}
            onChange={(e) => {
              setSelected(e.target.value);
              setProfile("");
              if (e.target.value)
                void act(async () => {
                  const fresh = await refresh(e.target.value);
                  edit(fresh, fresh.tasks[0].id);
                });
              else setJob(undefined);
            }}
          >
            <option value="">选择任务</option>
            {jobs.map((j) => (
              <option key={j.id} value={j.id}>
                {j.id.slice(0, 8)} · {j.chapter_count} 章
              </option>
            ))}
          </select>
        </label>
      </fieldset>
      {job && (
        <>
          <p>
            已处理原文 {job.processed_characters}/{job.selected_characters}{" "}
            字符；检查点 {job.completed_units}/{job.total_units}。状态：
            {job.status}。结论待作者核实。
          </p>
          {job.changed_source_chapters.length > 0 && (
            <p role="alert">
              来源已有新版：{job.changed_source_chapters.join("、")}
              。旧结果仍可查看；请打开新版资料建立任务，再比较哪些分析结果可以继续使用。
            </p>
          )}
          <fieldset disabled={busy || disabled || dirty}>
            <legend>运行、暂停与恢复</legend>
            <details>
              <summary>从旧任务增量复用</summary>
              <label>
                同一来源作品的旧任务
                <select
                  value={reuseSource}
                  onChange={(e) => {
                    setReuseSource(e.target.value);
                    setReusePlan(undefined);
                  }}
                >
                  <option value="">选择旧任务</option>
                  {jobs
                    .filter((j) => j.id !== job.id)
                    .map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.id.slice(0, 8)} · {j.chapter_count} 章
                      </option>
                    ))}
                </select>
              </label>
              <button
                disabled={locked || !reuseSource}
                onClick={() =>
                  void act(async () => {
                    setReusePlan(
                      await api(
                        base +
                          `/source-outlines/${job.id}/reuse-plan/${reuseSource}`,
                      ),
                    );
                  })
                }
              >
                比较原文与复用范围
              </button>
              {reusePlan?.target_job_id === job.id &&
                reusePlan.source_job_id === reuseSource && (
                  <>
                    <p>
                      可复用 {reusePlan.reusable_units.length} 段；新增章{" "}
                      {reusePlan.added_chapters.length}；改写章{" "}
                      {reusePlan.changed_chapters.length}；重排／改名{" "}
                      {reusePlan.reordered_or_renamed.length}；新版资料缺少{" "}
                      {reusePlan.not_available_in_new_snapshot.length} 章。
                    </p>
                    <p>{reusePlan.explanation}</p>
                    <button
                      disabled={locked || !reusePlan.reusable_units.length}
                      onClick={() =>
                        void act(async () => {
                          const body = {
                            source_job_id: reuseSource,
                            plan_hash: reusePlan.plan_hash,
                            confirmed: true,
                          };
                          await api(
                            base + `/source-outlines/${job.id}/reuse`,
                            "POST",
                            {
                              ...body,
                              request_id: requestId(
                                JSON.stringify([job.id, body]),
                              ),
                            },
                          );
                          const fresh = await refresh(job.id);
                          edit(fresh, unitId);
                          setNotice("已保存复用记录；新段及上层汇总仍须处理。");
                        })
                      }
                    >
                      确认复用一致片段
                    </button>
                  </>
                )}
            </details>
            <label>
              本轮最多调用数
              <input
                type="number"
                min={1}
                max={100}
                value={calls}
                onChange={(e) => {
                  setCalls(Number(e.target.value));
                  setProfile("");
                }}
              />
            </label>
            <button
              disabled={
                locked || !Number.isInteger(calls) || calls < 1 || calls > 100
              }
              onClick={() =>
                void act(async () => {
                  const value = await api<{ profile_id: string }>(
                    base + "/experiments",
                    "POST",
                    {
                      model: job.request.model,
                      task_types: ["source_outline", "source_continuity"],
                      max_calls: calls,
                      max_input_tokens: job.request.budget.input_tokens * calls,
                      confirmed: true,
                    },
                  );
                  setProfile(value.profile_id);
                })
              }
            >
              授权本轮拆书用量
            </button>
            <button
              disabled={
                locked ||
                !profile ||
                job.status !== "active" ||
                job.processing_complete
              }
              onClick={() => void act(run)}
            >
              开始／继续自动拆解
            </button>
            <button
              disabled={locked}
              onClick={() =>
                void act(async () => {
                  await api(base + `/source-outlines/${job.id}/status`, "PUT", {
                    request_id: uid(),
                    expected_revision: job.revision,
                    status: job.status === "active" ? "paused" : "active",
                  });
                  await refresh(job.id);
                })
              }
            >
              {job.status === "active" ? "暂停任务" : "恢复任务状态"}
            </button>
            <label>
              恢复运行 ID
              <input
                value={restoreId}
                onChange={(e) => {
                  setRestoreId(e.target.value);
                  setUnknownConfirmed(false);
                }}
              />
            </label>
            <button
              disabled={locked || !restoreId}
              onClick={() =>
                void act(async () => {
                  const fresh = await recover(restoreId, await refresh(job.id));
                  edit(fresh, unitId);
                })
              }
            >
              恢复并保存已完成结果
            </button>
            <label>
              <input
                type="checkbox"
                checked={unknownConfirmed}
                onChange={(e) => setUnknownConfirmed(e.target.checked)}
              />
              已核对中断记录；结果与费用可能未知，确认不把本次中断当作免费重试
            </label>
            <button
              disabled={locked || !unknownConfirmed || !restoreId}
              onClick={() =>
                void act(async () => {
                  await api(base + `/runs/${restoreId}/acknowledge`, "POST", {
                    arguments: { confirmed: true },
                  });
                  await refresh(job.id);
                  setUnknownConfirmed(false);
                })
              }
            >
              确认中断状态
            </button>
            <details>
              <summary>本任务运行记录</summary>
              {job.calls.slice(-30).map((c) => (
                <p key={c.id}>
                  {c.id} · {c.state}
                  <button onClick={() => setRestoreId(c.id)}>用于恢复</button>
                </p>
              ))}
            </details>
          </fieldset>
          <button
            disabled={!busy}
            onClick={() => {
              stop.current = true;
              setNotice("将在当前单元完成并保存后暂停。");
            }}
          >
            当前单元完成后暂停
          </button>
          <button
            disabled={!busy || !abort.current}
            onClick={() => {
              stop.current = true;
              abort.current?.abort();
            }}
          >
            中断当前请求（可能产生未知用量）
          </button>
          <fieldset disabled={busy || disabled}>
            <legend>阅读、原文定位与纠正</legend>
            <details>
              <summary>当前单元的历史版本</summary>
              {job.history
                .filter((h) => h.unit_id === unitId)
                .map((h) => (
                  <p key={h.id}>
                    {h.id.slice(0, 12)} · {h.origin}
                    <button
                      disabled={locked || dirty}
                      onClick={() =>
                        void act(async () => {
                          const value = await api<Point>(
                            base +
                              `/source-outlines/${job.id}/checkpoints/${h.id}`,
                          );
                          setDraft(structuredClone(value.output));
                          setOriginal(
                            JSON.stringify(job.checkpoints[unitId]?.output),
                          );
                          setNote("参考历史版本另存纠正");
                        })
                      }
                    >
                      载入历史候选供回看／另存
                    </button>
                  </p>
                ))}
            </details>
            <label>
              处理单元
              <select
                disabled={dirty}
                value={unitId}
                onChange={(e) => edit(job, e.target.value)}
              >
                {job.tasks.map((t, i) => (
                  <option key={t.id} value={t.id}>
                    {i + 1} · {t.stage} ·{" "}
                    {t.current
                      ? "已有候选"
                      : t.checkpoint_id
                        ? "待复查"
                        : "未处理"}{" "}
                    ·{" "}
                    {t.scope
                      .map((s) => s.chapter_id)
                      .slice(0, 3)
                      .join(" / ")}
                  </option>
                ))}
              </select>
            </label>
            {!draft && <p>此单元尚无候选。先运行本单元所需的下层拆解。</p>}
            {draft?.nodes.map((node, index) => (
              <article key={node.id}>
                <button
                  disabled={
                    locked ||
                    dirty ||
                    !job.tasks.find((t) => t.id === unitId)?.current
                  }
                  onClick={() =>
                    void act(async () => {
                      const ranges = new Map<
                        string,
                        { chapter_id: string; start: number; end: number }
                      >();
                      for (const e of node.evidence) {
                        const old = ranges.get(e.chapter_id);
                        ranges.set(e.chapter_id, {
                          chapter_id: e.chapter_id,
                          start: Math.min(old?.start ?? e.start, e.start),
                          end: Math.max(old?.end ?? e.end, e.end),
                        });
                      }
                      const values = [...ranges.values()];
                      if (
                        !values.length ||
                        values.length > 8 ||
                        values.some((r) => r.end - r.start > 20000)
                      )
                        throw new Error(
                          "该项证据跨度超过单次案例研究上限，请选择更具体的下层场景。",
                        );
                      onPattern({
                        snapshot_id: job.request.snapshot_id,
                        ...values[0],
                        ranges: values,
                        outline_reference: {
                          job_id: job.id,
                          checkpoint_id: job.checkpoints[unitId].id,
                          node_ids: [node.id],
                        },
                      });
                      setNotice(
                        "已把本项拆解及原文依据送入下方写法案例面板；请核对问题后授权提炼。",
                      );
                    })
                  }
                >
                  从本项提炼可借鉴写法
                </button>
                <h4>
                  {kinds[node.kind] ?? node.kind} · {node.title}
                </h4>
                <label>
                  标题
                  <input
                    value={node.title}
                    maxLength={200}
                    onChange={(e) => update(index, "title", e.target.value)}
                  />
                </label>
                <label>
                  提取内容
                  <textarea
                    value={node.summary}
                    maxLength={1200}
                    onChange={(e) => update(index, "summary", e.target.value)}
                  />
                </label>
                <label>
                  依据性质
                  <select
                    value={node.certainty}
                    onChange={(e) => update(index, "certainty", e.target.value)}
                  >
                    <option value="observed">原文观察</option>
                    <option value="inferred">分析推测</option>
                    <option value="unknown">未知</option>
                  </select>
                </label>
                <label>
                  事件／线索状态
                  <select
                    value={node.state}
                    onChange={(e) => update(index, "state", e.target.value)}
                  >
                    <option value="unknown">无法判断</option>
                    <option value="open">尚未收束</option>
                    <option value="closed">已收束</option>
                    <option value="candidate">线索候选</option>
                    <option value="echo">后文呼应</option>
                    <option value="confirmed_payoff">
                      已确认回收（须两处证据）
                    </option>
                  </select>
                </label>
                <details>
                  <summary>动作、心理、关系及衔接细节</summary>
                  {Object.entries(labels).map(([field, label]) => (
                    <label key={field}>
                      {label}
                      <textarea
                        value={String(node[field] ?? "")}
                        maxLength={1000}
                        onChange={(e) => update(index, field, e.target.value)}
                      />
                    </label>
                  ))}
                  {[
                    ["action_sequence", "动作顺序"],
                    ["participants", "人物"],
                    ["aliases", "别名"],
                    ["unknowns", "未能确定的内容"],
                  ].map(([field, label]) => (
                    <label key={field}>
                      {label}（每行一项）
                      <textarea
                        value={((node[field] as string[]) ?? []).join("\n")}
                        onChange={(e) =>
                          update(
                            index,
                            field,
                            e.target.value.split("\n").filter(Boolean),
                          )
                        }
                      />
                    </label>
                  ))}
                </details>
                {node.evidence.map((e, i) => (
                  <p key={i}>
                    <button
                      disabled={locked}
                      onClick={() =>
                        void act(async () => {
                          setSource(
                            await api(
                              `${base}/research/snapshots/${job.request.snapshot_id}/chapter?chapter_id=${encodeURIComponent(e.chapter_id)}&start=${Math.max(0, e.start - 80)}&limit=${Math.min(20000, e.end - e.start + 160)}`,
                            ),
                          );
                        })
                      }
                    >
                      查看原文 {e.chapter_id} [{e.start},{e.end})
                    </button>
                    「{e.exact_quote}」
                    <label>
                      纠正引文起点
                      <input
                        type="number"
                        min={0}
                        value={e.start}
                        onChange={(event) =>
                          update(
                            index,
                            "evidence",
                            node.evidence.map((a, j) =>
                              j === i
                                ? { ...a, start: Number(event.target.value) }
                                : a,
                            ),
                          )
                        }
                      />
                    </label>
                    <label>
                      纠正引文终点
                      <input
                        type="number"
                        min={e.start + 1}
                        value={e.end}
                        onChange={(event) =>
                          update(
                            index,
                            "evidence",
                            node.evidence.map((a, j) =>
                              j === i
                                ? { ...a, end: Number(event.target.value) }
                                : a,
                            ),
                          )
                        }
                      />
                    </label>
                    <button
                      disabled={
                        locked || e.end <= e.start || e.end - e.start > 240
                      }
                      onClick={() =>
                        void act(async () => {
                          const quote = await api<{
                            text: string;
                            end: number;
                            text_sha256: string;
                          }>(
                            `${base}/research/snapshots/${job.request.snapshot_id}/chapter?chapter_id=${encodeURIComponent(e.chapter_id)}&start=${e.start}&limit=${e.end - e.start}`,
                          );
                          if (quote.end !== e.end)
                            throw new Error("所选引文超出章节。");
                          update(
                            index,
                            "evidence",
                            node.evidence.map((a, j) =>
                              j === i
                                ? {
                                    ...a,
                                    exact_quote: quote.text,
                                    chapter_hash: quote.text_sha256,
                                  }
                                : a,
                            ),
                          );
                        })
                      }
                    >
                      用该范围的原文更新引文
                    </button>
                  </p>
                ))}
              </article>
            ))}
            {source && (
              <pre className="studio-text">
                原文位置 {source.start}–{source.end}\n{source.text}
              </pre>
            )}
            {draft?.nodes.some((n) => n.kind === "relation") && (
              <details>
                <summary>当前范围关系图（不同身份不自动合并）</summary>
                {draft.nodes
                  .filter((n) => n.kind === "relation")
                  .map((n) => (
                    <figure key={n.id}>
                      <svg
                        viewBox="0 0 600 80"
                        role="img"
                        aria-label={`${n.title}：${n.summary}`}
                        style={{ width: "100%", maxWidth: 600 }}
                      >
                        <rect
                          x="10"
                          y="10"
                          width="170"
                          height="45"
                          rx="8"
                          fill="none"
                          stroke="currentColor"
                        />
                        <line
                          x1="180"
                          y1="32"
                          x2="420"
                          y2="32"
                          stroke="currentColor"
                        />
                        <rect
                          x="420"
                          y="10"
                          width="170"
                          height="45"
                          rx="8"
                          fill="none"
                          stroke="currentColor"
                        />
                        <text
                          x="95"
                          y="38"
                          textAnchor="middle"
                          fill="currentColor"
                        >
                          {(n.participants as string[])?.[0] ?? "身份待核"}
                        </text>
                        <text
                          x="505"
                          y="38"
                          textAnchor="middle"
                          fill="currentColor"
                        >
                          {(n.participants as string[])?.[1] ?? "关系对象待核"}
                        </text>
                        <text
                          x="300"
                          y="70"
                          textAnchor="middle"
                          fill="currentColor"
                        >
                          {n.title}
                        </text>
                      </svg>
                      <figcaption>
                        {String(n.identity_key)} · {n.summary}
                      </figcaption>
                    </figure>
                  ))}
              </details>
            )}
            {draft && (
              <>
                <label>
                  修改说明
                  <input
                    value={note}
                    maxLength={4000}
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
                <button
                  disabled={locked || !dirty || !note.trim()}
                  onClick={() =>
                    void act(async () => {
                      const body = {
                        unit_id: unitId,
                        expected_previous: job.checkpoints[unitId]?.id ?? null,
                        output: draft,
                        note,
                        confirmed: true,
                      };
                      await api(
                        base + `/source-outlines/${job.id}/checkpoints`,
                        "POST",
                        {
                          ...body,
                          request_id: requestId(JSON.stringify(body)),
                        },
                      );
                      const fresh = await refresh(job.id);
                      edit(fresh, unitId);
                    })
                  }
                >
                  另存纠正版（上层汇总将待复查）
                </button>
                <button
                  disabled={locked || !dirty}
                  onClick={() => edit(job, unitId)}
                >
                  放弃未保存的修改
                </button>
                <p>
                  待核信息：
                  {draft.missing_information.join("；") ||
                    "未列出；仍需作者核实。"}
                </p>
              </>
            )}
            <button
              disabled={locked || dirty}
              onClick={() =>
                void act(async () => {
                  const value = await api<{ markdown: string }>(
                    base + `/source-outlines/${job.id}/export`,
                  );
                  await exportText("已读范围大纲细纲.md", value.markdown);
                })
              }
            >
              导出阅读稿
            </button>
            <button
              disabled={locked || dirty}
              onClick={() =>
                void act(async () => {
                  const value = await api<{ data: Job }>(
                    base + `/source-outlines/${job.id}/export`,
                  );
                  await exportText(
                    "已读范围拆解.json",
                    JSON.stringify(value.data, null, 2),
                  );
                })
              }
            >
              导出可再次导入的文件
            </button>
          </fieldset>
        </>
      )}
    </details>
  );
}
