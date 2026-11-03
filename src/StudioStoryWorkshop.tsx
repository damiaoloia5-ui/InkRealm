import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { runWithRecovery } from "./runRecovery";
import { useEffect, useRef, useState } from "react";
import { api, exportText, stream, type Connection } from "./api";
import { studioBase, uid, defaultBudget, type StudioState } from "./studio";
import { useCompositionGuard } from "./ime";
import StudioResearchChoice from "./StudioResearchChoice";
import StudioActualChanges from "./StudioActualChanges";
import StudioWorkshopPlanning from "./StudioWorkshopPlanning";
import StudioWorkshopImport from "./StudioWorkshopImport";
import {
  unitLabels,
  listLabels,
  newTask,
  blankUnit,
  type Unit,
  type WorkshopTask,
  type WorkshopBasis,
  type WorkshopOutput,
  type WorkshopVersion,
  type WorkshopSeed,
} from "./workshop";

type Listing = {
  items: { id: string; titles: string[]; note: string }[];
  offset: number;
  has_more: boolean;
};
type Run = {
  call: { id: string; state: string };
  workflow_current: boolean;
  workshop_basis?: WorkshopBasis;
  proposal?: { output: WorkshopOutput };
};
type Preview = {
  preview_hash: string;
  blockers: string[];
  warnings: string[];
  accepted_chapters: unknown[];
  chapter_ids: string[];
  boundary: string;
};

export default function StudioStoryWorkshop({
  state,
  onBusy,
  onChanged,
  seed,
  initialGoal,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
  seed?: WorkshopSeed;
  initialGoal?: string;
}) {
  const base = studioBase(state.project),
    ime = useCompositionGuard();
  const [task, setTask] = useState<WorkshopTask>(() =>
      seed
        ? {
            ...newTask,
            mode: "goal",
            goal: seed.goal,
            story_position: seed.chapter,
          }
        : initialGoal ? { ...newTask, mode: "goal", goal: initialGoal } : newTask,
    ),
    [basis, setBasis] = useState<WorkshopBasis>();
  const [output, setOutput] = useState<WorkshopOutput>(),
    [index, setIndex] = useState(0),
    [saved, setSaved] = useState<WorkshopVersion>();
  const [listing, setListing] = useState<Listing>(),
    [compare, setCompare] = useState<WorkshopVersion>();
  const [busy, setBusy] = useState(false),
    [dirty, setDirty] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [actualBusy, setActualBusy] = useState(false),
    [showActual, setShowActual] = useState(false);
  const [planningBusy, setPlanningBusy] = useState(false),
    [mergeFields, setMergeFields] = useState<string[]>([]);
  const [importBusy, setImportBusy] = useState(false);
  const [models, setModels] = useState<Connection["models"]>([]),
    [model, setModel] = useState(""),
    [profile, setProfile] = useState("");
  const [consent, setConsent] = useState(false),
    [callId, setCallId] = useState(""),
    [run, setRun] = useState<Run>();
  const [interruptConfirmed, setInterruptConfirmed] = useState(false);
  const [prepared, setPrepared] = useState<{
    scope_hash: string;
    body: Record<string, unknown>;
  }>();
  const [note, setNote] = useState(""),
    [preview, setPreview] = useState<Preview>(),
    [confirmed, setConfirmed] = useState(false);
  const [chapterIds, setChapterIds] = useState(""),
    [replace, setReplace] = useState(false);
  const [entities, setEntities] = useState<{ id: string; name: string }[]>(
      seed ? [seed.entity] : [],
    ),
    [entitySearch, setEntitySearch] = useState(""),
    [selected, setSelected] = useState<string[]>(seed ? [seed.entity.id] : []);
  const [axis, setAxis] = useState(seed?.axis ?? "主时间线"),
    [storyAt, setStoryAt] = useState(seed?.at ?? 0),
    [rules, setRules] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null),
    runKey = useRef(uid()),
    pending = useRef<{ key: string; id: string } | undefined>(undefined);
  const locked =
      busy || actualBusy || planningBusy || importBusy || ime.composing,
    unit = output?.candidates[index];
  useEffect(() => {
    let alive = true;
    void Promise.all([
      api<Listing>(`${base}/workshop`),
      api<Connection>("/connection"),
      api<{ current: { id: string } | null }>(`${base}/writing-rules`),
    ])
      .then(([versions, connection, rule]) => {
        if (alive) {
          setListing(versions);
          setModels(connection.models);
          setModel(connection.models[0]?.id ?? "");
          setRules(rule.current?.id ?? null);
        }
      })
      .catch((e) => {
        if (alive) setError(String(e));
      });
    return () => {
      alive = false;
      abort.current?.abort();
    };
  }, [base]);
  useEffect(() => {
    onBusy(
      busy ||
        actualBusy ||
        planningBusy ||
        importBusy ||
        dirty ||
        (Boolean(output) && !basis) ||
        ime.composing,
    );
    return () => onBusy(false);
  }, [
    busy,
    actualBusy,
    planningBusy,
    importBusy,
    dirty,
    output,
    basis,
    ime.composing,
    onBusy,
  ]);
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
  function editTask(change: Partial<WorkshopTask>) {
    setTask((t) => ({ ...t, ...change }));
    setBasis(undefined);
    setPrepared(undefined);
    setPreview(undefined);
    setDirty(true);
    pending.current = undefined;
  }
  function editUnit(change: Partial<Unit>) {
    if (!output || !unit) return;
    setOutput({
      ...output,
      candidates: output.candidates.map((u, i) =>
        i === index ? { ...u, ...change } : u,
      ),
    });
    setDirty(true);
    setPreview(undefined);
    pending.current = undefined;
  }
  function requestId(key: string) {
    if (pending.current?.key !== key) pending.current = { key, id: uid() };
    return pending.current.id;
  }
  async function refresh(offset = 0) {
    setListing(await api<Listing>(`${base}/workshop?offset=${offset}`));
  }
  async function load(id: string) {
    const v = await api<WorkshopVersion>(`${base}/workshop/${id}`);
    setSaved(v);
    setTask(v.request.task);
    setBasis(v.basis);
    setOutput(v.output);
    setIndex(0);
    setNote(v.request.note);
    setRun(undefined);
    setDirty(false);
    setPrepared(undefined);
    setPreview(undefined);
  }
  async function restore() {
    const r = await api<Run>(`${base}/runs/${callId}`);
    setRun(r);
    if (!r.workshop_basis) throw new Error("该运行不是工坊任务");
    setBasis(r.workshop_basis);
    setTask(r.workshop_basis.inputs.task);
    setOutput(r.proposal?.output);
    setSaved(undefined);
    setIndex(0);
    setDirty(Boolean(r.proposal));
    setPrepared(undefined);
  }
  async function prepareLocal() {
    const cleanTask = {
      ...task,
      semantic_locks: task.semantic_locks.filter((s) => s.trim()),
    };
    const b = await api<WorkshopBasis>(
      `${base}/workshop/basis`,
      "POST",
      cleanTask,
    );
    setTask(b.inputs.task);
    setBasis(b);
    setOutput(
      output && !b.inputs.current_unit
        ? { ...output, basis_hash: b.basis_hash }
        : {
            basis_hash: b.basis_hash,
            candidates: [b.inputs.current_unit ?? unit ?? blankUnit()],
            differences: [],
            impacts: [],
            warnings: [],
            no_solution: "",
          },
    );
    if (!output || b.inputs.current_unit) setIndex(0);
    setSaved(undefined);
    setRun(undefined);
    setDirty(true);
    setNotice("已固定当前依据。填写方案后保存，尚未采用。");
  }
  async function derive(operation: string) {
    if (!saved || !unit) return;
    const t = {
      ...task,
      parent_id: saved.id,
      unit_id: unit.id,
      operation,
      candidate_count: 1,
    };
    setTask(t);
    setBasis(undefined);
    setPrepared(undefined);
    setPreview(undefined);
    setSaved(undefined);
    setRun(undefined);
    setDirty(true);
  }
  function toggle(key: "editable_fields" | "locked_fields", field: string) {
    setTask({
      ...task,
      [key]: task[key].includes(field)
        ? task[key].filter((v) => v !== field)
        : [...task[key], field],
    });
    setBasis(undefined);
    setPrepared(undefined);
    setPreview(undefined);
    setNotice(
      "保护或修改范围已调整。点击“检查资料并保存方案”即可一起完成更新与保存，已填写的内容会保留。",
    );
  }
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h2>设计一段剧情</h2>
      <p>
        先设计，再纳入规划。候选与计划不会提前改变正文、人物认知或资源。日常、关系和休整也可以成为完整单元。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <div className="studio-grid">
        <label>
          生成方式
          <select
            value={task.mode}
            disabled={locked}
            onChange={(e) => editTask({ mode: e.target.value })}
          >
            <option value="free">自由灵感</option>
            <option value="continue">承接当前故事</option>
            <option value="goal">围绕目标设计</option>
          </select>
        </label>
        <label>
          希望发生的变化
          <textarea
            value={task.goal}
            placeholder="例如：让母女在旅途中发生争执，再通过归还旧照片理解彼此。"
            readOnly={busy}
            onChange={(e) => editTask({ goal: e.target.value })}
          />
        </label>
        <label>
          读者与情绪期待
          <input
            value={task.audience}
            readOnly={busy}
            onChange={(e) => editTask({ audience: e.target.value })}
          />
        </label>
      </div>
      <details>
        <summary>更多设计要求（可以保持默认）</summary>
        <div className="studio-grid">
          <label>
            在第几章出现
            <input
              type="number"
              min={1}
              value={task.story_position}
              disabled={locked}
              onChange={(e) =>
                editTask({ story_position: Number(e.target.value) })
              }
            />
          </label>
          <label>
            方向数量
            <input
              type="number"
              min={1}
              max={5}
              value={task.candidate_count}
              disabled={locked || task.operation !== "directions"}
              onChange={(e) =>
                editTask({ candidate_count: Number(e.target.value) })
              }
            />
          </label>
          <label>
            换一组灵感（可选编号）
            <input
              type="number"
              min={0}
              value={task.seed}
              disabled={locked}
              onChange={(e) => editTask({ seed: Number(e.target.value) })}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={task.allow_assumptions}
              disabled={locked}
              onChange={(e) =>
                editTask({ allow_assumptions: e.target.checked })
              }
            />
            允许提出新的设定建议（会单独列出，等我确认）
          </label>
          <label>
            <input
              type="checkbox"
              checked={!!task.writing_rules_id}
              disabled={locked || !rules}
              onChange={(e) =>
                editTask({ writing_rules_id: e.target.checked ? rules : null })
              }
            />
            使用当前写作规则
          </label>
        </div>
      </details>
      <details>
        <summary>当前人物与时间依据</summary>
        <p>
          可以补充涉及的人物、发生时间和所在章节。这里帮助你设计故事；写正文时仍会检查角色当时知道哪些事。
        </p>
        <label>
          查找人物或事物
          <input
            value={entitySearch}
            readOnly={busy}
            onChange={(e) => setEntitySearch(e.target.value)}
          />
        </label>
        <button
          disabled={locked}
          onClick={() =>
            void act(async () => {
              const r = await api<{ items: { id: string; name: string }[] }>(
                `${base}/memory-explorer-options?search=${encodeURIComponent(entitySearch)}`,
              );
              setEntities(r.items);
            })
          }
        >
          查找
        </button>
        {entities.map((e) => (
          <label key={e.id}>
            <input
              type="checkbox"
              checked={selected.includes(e.id)}
              disabled={locked}
              onChange={() =>
                setSelected(
                  selected.includes(e.id)
                    ? selected.filter((id) => id !== e.id)
                    : [...selected, e.id],
                )
              }
            />
            {e.name}
          </label>
        ))}
        <label>
          故事时间轴
          <input
            value={axis}
            readOnly={busy}
            onChange={(e) => setAxis(e.target.value)}
          />
        </label>
        <label>
          故事时间点
          <input
            type="number"
            min={0}
            value={storyAt}
            disabled={locked}
            onChange={(e) => setStoryAt(Number(e.target.value))}
          />
        </label>
        <button
          disabled={locked || !selected.length}
          onClick={() =>
            editTask({
              context_request: {
                query: {
                  memory_revision: state.memory.memory_revision,
                  base_revision: state.memory.base_revision,
                  story_axis: axis,
                  story_at: storyAt,
                  narrative: { chapter: task.story_position, scene: 1 },
                  policy: "author_audit",
                  character_id: null,
                  entity_ids: selected,
                },
                scene: { goal: task.goal, entity_ids: selected, actions: [] },
                author_constraints: [],
                required_record_ids: [],
                rules: [],
                optional_excerpts: [],
                budget: defaultBudget,
              },
            })
          }
        >
          固定所选依据
        </button>
        <button
          disabled={locked || !task.context_request}
          onClick={() => editTask({ context_request: null })}
        >
          清除依据选择
        </button>
        <p>
          {task.context_request
            ? "已选择上下文，准备时检查当前修订。"
            : "尚未选择正式上下文。承接任务可存草案，不能直接采用。"}
        </p>
      </details>
      <StudioResearchChoice
        base={base}
        value={task.research_choice}
        onChange={(choice) => editTask({ research_choice: choice })}
      />
      <label>
        不希望改动的内容（每行一项）
        <textarea
          value={task.semantic_locks.join("\n")}
          readOnly={busy}
          onChange={(e) =>
            editTask({ semantic_locks: e.target.value.split("\n") })
          }
        />
      </label>
      <button
        disabled={locked || !task.goal.trim()}
        onClick={() => void act(prepareLocal)}
      >
        自己填写剧情方案
      </button>
      <details>
        <summary>让 AI 帮我设计</summary>
        <label>
          模型
          <select
            value={model}
            disabled={locked}
            onChange={(e) => {
              setModel(e.target.value);
              setProfile("");
              setPrepared(undefined);
            }}
          >
            <option value="">先连接模型</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name || m.id}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={consent}
            disabled={locked}
            onChange={(e) => setConsent(e.target.checked)}
          />
          授权本项实验，最多两次调用、合计十万输入预算
        </label>
        <button
          disabled={locked || !consent || !model}
          onClick={() =>
            void act(async () => {
              const p = await api<{ profile_id: string }>(
                `${base}/experiments`,
                "POST",
                {
                  task_types: ["story_workshop"],
                  model,
                  max_calls: 2,
                  max_input_tokens: 100000,
                  confirmed: true,
                },
              );
              setProfile(p.profile_id);
            })
          }
        >
          授权实验
        </button>
        <button
          disabled={locked || !model || !task.goal.trim()}
          onClick={() =>
            void act(async () => {
              const body = {
                stage: "workshop",
                workshop_task: {
                  ...task,
                  semantic_locks: task.semantic_locks.filter((s) => s.trim()),
                },
                model,
                budget: defaultBudget,
              };
              const p = await api<{
                scope_hash: string;
                scope: { basis: WorkshopBasis };
              }>(`${base}/runs/prepare`, "POST", body);
              setPrepared({ scope_hash: p.scope_hash, body });
              setBasis(p.scope.basis);
              setTask(p.scope.basis.inputs.task);
              runKey.current = uid();
            })
          }
        >
          准备生成
        </button>
        <button
          disabled={locked || !prepared || !profile}
          onClick={() =>
            void act(async () => {
              if (!prepared) return;
              const controller = new AbortController();
              abort.current = controller;
              try {
                await runWithRecovery(async receive => {
                await stream(
                  `${base}/runs/execute`,
                  controller.signal,
                  receive,
                  {
                    ...prepared.body,
                    scope_hash: prepared.scope_hash,
                    profile_id: profile,
                    request_key: runKey.current,
                    confirmed: true,
                  },
                );
                }, e => {
                  if (e.skill_call_id) setCallId(e.skill_call_id);
                  if (e.message) setNotice(e.message);
                }, async id => {
                  const r = await api<Run>(`${base}/runs/${id}`);
                  setRun(r);
                  if (r.workshop_basis) {
                    setBasis(r.workshop_basis);
                    setTask(r.workshop_basis.inputs.task);
                  }
                  setOutput(r.proposal?.output);
                  setSaved(undefined);
                  setIndex(0);
                  setDirty(Boolean(r.proposal));
                });
              } finally {
                setPrepared(undefined);
              }
            })
          }
        >
          开始生成
        </button>
        <button disabled={!busy} onClick={() => abort.current?.abort()}>
          停止等待
        </button>
        <label>
          恢复运行
          <input
            value={callId}
            readOnly={busy}
            onChange={(e) => setCallId(e.target.value)}
          />
        </label>
        <button
          disabled={locked || dirty || !callId}
          onClick={() => void act(restore)}
        >
          读取已保存结果
        </button>
        {run && (
          <p>
            运行状态：{run.call.state}；
            {run.workflow_current ? "依据有效" : "依据或授权需复核"}
            。中断不会自动重发。
          </p>
        )}
        {run &&
          ["reserved", "preparing", "dispatched", "outcome_unknown"].includes(
            run.call.state,
          ) && (
            <div>
              <label>
                <input
                  type="checkbox"
                  checked={interruptConfirmed}
                  disabled={locked}
                  onChange={(e) => setInterruptConfirmed(e.target.checked)}
                />
                确认已停止等待，结果和用量可能未知；不自动重发
              </label>
              <button
                disabled={locked || !interruptConfirmed}
                onClick={() =>
                  void act(async () => {
                    await api(
                      `${base}/runs/${run.call.id}/acknowledge`,
                      "POST",
                      { arguments: { confirmed: true } },
                    );
                    setInterruptConfirmed(false);
                    await restore();
                    runKey.current = uid();
                    setNotice(
                      "中断已确认，账户未知用量仍需在连接设置中处理。未重新调用模型。",
                    );
                  })
                }
              >
                确认中断
              </button>
            </div>
          )}
      </details>
      {basis?.inputs.context.gaps.map((g) => (
        <p key={g}>{g}</p>
      ))}
      {output && (
        <>
          <h3>候选比较</h3>
          {output.candidates.map((c, i) => (
            <button
              key={c.id}
              disabled={locked}
              aria-pressed={index === i}
              onClick={() => {
                setIndex(i);
                setPreview(undefined);
              }}
            >
              {c.title || `未命名方案 ${i + 1}`}
            </button>
          ))}
          {[...output.differences, ...output.impacts, ...output.warnings].map(
            (v, i) =>
              /^来源内容 SHA256[:：]/i.test(v) ? (
                <details key={i}>
                  <summary>查看来源文件校验记录（排查时使用）</summary>
                  <p style={{ overflowWrap: "anywhere" }}>{v}</p>
                </details>
              ) : (
                <p key={i}>{v}</p>
              ),
          )}
          {output.no_solution && <p>无可行方案：{output.no_solution}</p>}
          {unit && (
            <>
              <label>
                单元类型
                <select
                  value={unit.kind}
                  disabled={locked}
                  onChange={(e) => editUnit({ kind: e.target.value })}
                >
                  {Object.entries({
                    adventure: "冒险",
                    case: "案件",
                    contest: "竞赛",
                    travel: "旅行",
                    daily: "日常",
                    relationship: "关系",
                    other: "其他",
                  }).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              {Object.entries(unitLabels).map(([key, label]) => (
                <label key={key}>
                  {label}
                  <textarea
                    aria-label={label}
                    value={unit[key as keyof typeof unitLabels]}
                    readOnly={busy}
                    onChange={(e) => editUnit({ [key]: e.target.value })}
                  />
                  <span>
                    <input
                      type="checkbox"
                      aria-label={`保护${label}，不让 AI 改动`}
                      checked={task.locked_fields.includes(key)}
                      disabled={locked}
                      onChange={() => toggle("locked_fields", key)}
                    />
                    锁定{" "}
                    <input
                      type="checkbox"
                      aria-label={`允许 AI 修改${label}`}
                      checked={task.editable_fields.includes(key)}
                      disabled={locked}
                      onChange={() => toggle("editable_fields", key)}
                    />
                    只修改这里
                  </span>
                </label>
              ))}
              {Object.entries(listLabels).map(([key, label]) => (
                <label key={key}>
                  {label}（每行一项）
                  <textarea
                    aria-label={label}
                    value={unit[key as keyof typeof listLabels].join("\n")}
                    readOnly={busy}
                    onChange={(e) =>
                      editUnit({ [key]: e.target.value.split("\n") })
                    }
                  />
                  <input
                    type="checkbox"
                    aria-label={`保护${label}，不让 AI 改动`}
                    checked={task.locked_fields.includes(key)}
                    disabled={locked}
                    onChange={() => toggle("locked_fields", key)}
                  />
                  锁定{" "}
                  <input
                    type="checkbox"
                    aria-label={`允许 AI 修改${label}`}
                    checked={task.editable_fields.includes(key)}
                    disabled={locked}
                    onChange={() => toggle("editable_fields", key)}
                  />
                  只修改这里
                </label>
              ))}
              <label>
                故事时间原始表述
                <input
                  value={unit.story_time.label}
                  readOnly={busy}
                  onChange={(e) =>
                    editUnit({
                      story_time: { ...unit.story_time, label: e.target.value },
                    })
                  }
                />
              </label>
              <h4>预期变化（尚未发生）</h4>
              {unit.expected_changes.map((change, i) => (
                <fieldset key={change.id}>
                  <legend>预期 {i + 1}</legend>
                  <details>
                    <summary>关联本作已有人物或事物</summary>
                    {entities.map((e) => (
                      <label key={e.id}>
                        <input
                          type="checkbox"
                          disabled={locked}
                          checked={change.entity_ids.includes(e.id)}
                          onChange={(v) =>
                            editUnit({
                              expected_changes: unit.expected_changes.map(
                                (c, n) =>
                                  n === i
                                    ? {
                                        ...c,
                                        entity_ids: v.target.checked
                                          ? [...c.entity_ids, e.id]
                                          : c.entity_ids.filter(
                                              (id) => id !== e.id,
                                            ),
                                      }
                                    : c,
                              ),
                            })
                          }
                        />
                        {e.name}
                      </label>
                    ))}
                    {entities.length === 0 && (
                      <p>先在“当前人物与时间依据”查找人物或事物。</p>
                    )}
                  </details>
                  {(
                    ["condition", "possible_result", "downstream"] as const
                  ).map((key, j) => (
                    <label key={key}>
                      {["条件", "可能结果", "后续影响"][j]}
                      <textarea
                        value={change[key]}
                        readOnly={busy}
                        onChange={(e) =>
                          editUnit({
                            expected_changes: unit.expected_changes.map(
                              (c, n) =>
                                n === i ? { ...c, [key]: e.target.value } : c,
                            ),
                          })
                        }
                      />
                    </label>
                  ))}
                  <button
                    disabled={locked}
                    onClick={() =>
                      editUnit({
                        expected_changes: unit.expected_changes.filter(
                          (_, n) => n !== i,
                        ),
                      })
                    }
                  >
                    移除此项计划
                  </button>
                </fieldset>
              ))}
              <button
                disabled={locked || unit.expected_changes.length >= 32}
                onClick={() =>
                  editUnit({
                    expected_changes: [
                      ...unit.expected_changes,
                      {
                        id: "change-" + uid().slice(0, 8),
                        entity_ids: [],
                        condition: "",
                        possible_result: "",
                        downstream: "",
                      },
                    ],
                  })
                }
              >
                增加预期变化
              </button>
            </>
          )}
          {task.operation === "simulate" && (
            <label>
              可能后续步骤（每行一步，最多指定深度）
              <textarea
                readOnly={busy}
                value={output.possible_steps?.join("\n") ?? ""}
                onChange={(e) => {
                  setOutput({
                    ...output,
                    possible_steps: e.target.value.split("\n"),
                  });
                  setDirty(true);
                  pending.current = undefined;
                }}
              />
            </label>
          )}
          <label>
            保存说明（可选；采用到大纲前请补充审阅意见）
            <textarea
              value={note}
              readOnly={busy}
              onChange={(e) => {
                setNote(e.target.value);
                pending.current = undefined;
              }}
            />
          </label>
          {!basis && (
            <div role="status">
              <p>
                你调整了设计要求。点击下方保存时会一起检查最新资料，已填写的方案会保留。
              </p>
            </div>
          )}
          <button
            disabled={locked}
            onClick={() =>
              void act(async () => {
                const currentBasis =
                  basis ??
                  (await api<WorkshopBasis>(`${base}/workshop/basis`, "POST", {
                    ...task,
                    semantic_locks: task.semantic_locks.filter((s) => s.trim()),
                  }));
                const packet = {
                  task: currentBasis.inputs.task,
                  basis_hash: currentBasis.basis_hash,
                  output: {
                    ...output,
                    basis_hash: currentBasis.basis_hash,
                    candidates: output.candidates.map((u) =>
                      Object.fromEntries(
                        Object.entries(u).map(([k, v]) => [
                          k,
                          k in listLabels
                            ? (v as string[]).filter((s) => s.trim())
                            : v,
                        ]),
                      ),
                    ),
                  },
                  call_id: basis && run?.proposal ? run.call.id : null,
                  note: note.trim() || "作者保存剧情方案",
                };
                const v = await api<WorkshopVersion>(
                  `${base}/workshop`,
                  "POST",
                  { ...packet, request_id: requestId(JSON.stringify(packet)) },
                );
                setSaved(v);
                setBasis(currentBasis);
                setTask(currentBasis.inputs.task);
                setOutput(v.output);
                if (!basis) setRun(undefined);
                setDirty(false);
                await refresh();
                setNotice(
                  "方案已保存。下一步可检查对后文的影响，满意后加入大纲。",
                );
              })
            }
          >
            {basis ? "保存方案" : "检查资料并保存方案"}
          </button>
          <button
            disabled={locked || !saved || dirty}
            onClick={() =>
              void act(async () => {
                const r = await api<{ markdown: string; data: unknown }>(
                  `${base}/workshop/${saved!.id}/export`,
                );
                await exportText("剧情单元设计稿", r.markdown);
              })
            }
          >
            导出阅读稿
          </button>
          <button
            disabled={locked || !saved || dirty}
            onClick={() =>
              void act(async () => {
                const r = await api<unknown>(
                  `${base}/workshop/unit-package/${saved!.id}`,
                );
                const url = URL.createObjectURL(
                  new Blob([JSON.stringify(r, null, 2)], {
                    type: "application/json",
                  }),
                );
                const a = document.createElement("a");
                a.href = url;
                a.download = "剧情单元数据.json";
                void saveExportFromLink(a).catch(() => {});
                setTimeout(() => URL.revokeObjectURL(url), 1000);
              })
            }
          >
            导出可再次导入的文件
          </button>
          {saved && unit && (
            <>
              <button
                disabled={locked || dirty}
                onClick={() => void derive("expand")}
              >
                展开此单元
              </button>
              <button
                disabled={locked || dirty || !task.editable_fields.length}
                onClick={() => void derive("variant")}
              >
                按范围准备变体
              </button>
              <button
                disabled={locked || dirty}
                onClick={() => void derive("review")}
              >
                准备衔接复核
              </button>
              <label>
                预演最多几步（可能后果）
                <input
                  type="number"
                  min={1}
                  max={3}
                  value={task.preview_depth ?? 1}
                  disabled={locked}
                  onChange={(e) =>
                    setTask({ ...task, preview_depth: Number(e.target.value) })
                  }
                />
              </label>
              <button
                disabled={locked || dirty}
                onClick={() => void derive("simulate")}
              >
                准备有限后果预演
              </button>
              <p>
                缩放篇幅：在只修改这里中选择“篇幅与节奏”和需要调整的因果字段，在目标中写明压缩或展开要求。
              </p>
              {output.possible_steps?.map((step, i) => (
                <p key={i}>
                  可能步骤 {i + 1}：{step}
                </p>
              ))}
              <label>
                关联已有章纲编号（逗号分隔；留空追加近期章纲）
                <input
                  value={chapterIds}
                  readOnly={busy}
                  onChange={(e) => {
                    setChapterIds(e.target.value);
                    setPreview(undefined);
                  }}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={replace}
                  disabled={locked}
                  onChange={(e) => {
                    setReplace(e.target.checked);
                    setPreview(undefined);
                  }}
                />
                明确替换规划中的同一副本
              </label>
              <button
                disabled={locked || dirty}
                onClick={() =>
                  void act(async () => {
                    setPreview(
                      await api<Preview>(
                        `${base}/workshop/${saved.id}/preview`,
                        "POST",
                        {
                          unit_id: unit.id,
                          chapter_ids: chapterIds
                            .split(",")
                            .map((s) => s.trim())
                            .filter(Boolean),
                          replace_existing: replace,
                        },
                      ),
                    );
                    setConfirmed(false);
                  })
                }
              >
                预览采用影响
              </button>
              {preview && (
                <div>
                  <p>{preview.boundary}</p>
                  <p>
                    已有接受正文 {preview.accepted_chapters.length}{" "}
                    章；本次只调整规划，请核对衔接。
                  </p>
                  {[...preview.blockers, ...preview.warnings].map((s, i) => (
                    <p key={i}>{s}</p>
                  ))}
                  <label>
                    <input
                      type="checkbox"
                      checked={confirmed}
                      disabled={locked}
                      onChange={(e) => setConfirmed(e.target.checked)}
                    />
                    已核对锁定、假定与后续影响，采用为计划
                  </label>
                  <button
                    disabled={
                      locked ||
                      dirty ||
                      !confirmed ||
                      !!preview.blockers.length ||
                      !note.trim()
                    }
                    onClick={() =>
                      void act(async () => {
                        const p = {
                          unit_id: unit.id,
                          preview_hash: preview.preview_hash,
                          chapter_ids: chapterIds
                            .split(",")
                            .map((s) => s.trim())
                            .filter(Boolean),
                          replace_existing: replace,
                          review_note: note,
                          confirmed: true,
                        };
                        await api(
                          `${base}/workshop/${saved.id}/adopt`,
                          "POST",
                          { ...p, request_id: requestId(JSON.stringify(p)) },
                        );
                        setPreview(undefined);
                        setConfirmed(false);
                        setNotice("已纳入正式规划，尚未成为正文事实。");
                        await onChanged();
                      })
                    }
                  >
                    采用到规划
                  </button>
                </div>
              )}
            </>
          )}
        </>
      )}
      <h3>保存的方案与备选</h3>
      <StudioWorkshopImport
        base={base}
        disabled={busy || actualBusy || planningBusy || dirty || ime.composing}
        onBusy={setImportBusy}
        onSaved={async (id) => {
          await load(id);
          await refresh();
          setNotice("导入方案已保存，核对引用和待解决项后再预览采用。");
        }}
      />
      {saved &&
        unit &&
        compare &&
        compare.id !== saved.id &&
        compare.output.candidates.some((c) => c.id === unit.id) && (
          <section>
            <h4>合并当前单元的两个备选</h4>
            <p>
              勾选采用右侧的字段，其他字段保留当前版本。互斥后果需要在审阅说明中明确处理。
            </p>
            {Object.keys(unit)
              .filter((k) => k !== "id")
              .map((k) => (
                <label key={k}>
                  <input
                    type="checkbox"
                    disabled={locked || dirty}
                    checked={mergeFields.includes(k)}
                    onChange={(e) =>
                      setMergeFields(
                        e.target.checked
                          ? [...mergeFields, k]
                          : mergeFields.filter((f) => f !== k),
                      )
                    }
                  />
                  {(unitLabels as Record<string, string>)[k] ??
                    (listLabels as Record<string, string>)[k] ??
                    (
                      {
                        kind: "单元类型",
                        story_time: "故事时间",
                        expected_changes: "预期变化",
                      } as Record<string, string>
                    )[k] ??
                    k}
                </label>
              ))}
            <button
              disabled={locked || dirty || !mergeFields.length || !note.trim()}
              onClick={() =>
                void act(async () => {
                  const draft = await api<{
                    task: WorkshopTask;
                    basis: WorkshopBasis;
                    output: WorkshopOutput;
                  }>(`${base}/workshop/merge-preview`, "POST", {
                    left_id: saved.id,
                    right_id: compare.id,
                    unit_id: unit.id,
                    right_fields: mergeFields,
                    review_note: note,
                  });
                  setTask(draft.task);
                  setBasis(draft.basis);
                  setOutput(draft.output);
                  setIndex(0);
                  setSaved(undefined);
                  setRun(undefined);
                  setDirty(true);
                  setPreview(undefined);
                  setNotice("合并草案已载入，请逐项核对后保存和预览采用。");
                })
              }
            >
              形成待审合并草案
            </button>
          </section>
        )}
      <StudioWorkshopPlanning
        base={base}
        disabled={busy || actualBusy || importBusy || dirty || ime.composing}
        onBusy={setPlanningBusy}
        onChanged={onChanged}
      />
      {saved && unit && (
        <>
          <button
            disabled={locked || dirty}
            onClick={() => setShowActual((v) => !v)}
          >
            {showActual ? "收起正文核查" : "核对已接受正文的实际变化"}
          </button>
          {showActual && (
            <StudioActualChanges
              key={unit.id}
              base={base}
              unitId={unit.id}
              onBusy={setActualBusy}
            />
          )}
        </>
      )}
      {listing?.items.map((v) => (
        <div key={v.id}>
          <span>
            {v.titles.join(" / ") || "无解记录"} · {v.note}
          </span>
          <button
            disabled={locked || dirty}
            onClick={() => void act(() => load(v.id))}
          >
            打开
          </button>
          <button
            disabled={locked}
            onClick={() =>
              void act(async () =>
                setCompare(
                  await api<WorkshopVersion>(`${base}/workshop/${v.id}`),
                ),
              )
            }
          >
            对照
          </button>
        </div>
      ))}
      <button
        disabled={locked || dirty || !listing?.offset}
        onClick={() =>
          void act(() => refresh(Math.max(0, (listing?.offset ?? 0) - 20)))
        }
      >
        上一页
      </button>
      <button
        disabled={locked || dirty || !listing?.has_more}
        onClick={() => void act(() => refresh((listing?.offset ?? 0) + 20))}
      >
        下一页
      </button>
      {compare && (
        <details open>
          <summary>对照方案（只读）</summary>
          {compare.output.candidates.map((c) => (
            <article key={c.id}>
              <h4>{c.title}</h4>
              {Object.entries(unitLabels).map(([k, l]) => (
                <p key={k}>
                  {l}：{c[k as keyof typeof unitLabels]}
                </p>
              ))}
            </article>
          ))}
        </details>
      )}
      <button
        disabled={locked}
        onClick={() => {
          setDirty(false);
          setTask(newTask);
          setBasis(undefined);
          setOutput(undefined);
          setSaved(undefined);
          setPreview(undefined);
          setPrepared(undefined);
          setRun(undefined);
          setNote("");
        }}
      >
        清空未保存编辑，开始新方案
      </button>
    </section>
  );
}
