import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, stream, type Connection } from "./api";
import { defaultBudget, studioBase, uid, type StudioState } from "./studio";

type Issue = { code: string; problem: string; exact_quote: string };
type Patch = {
  exact_quote: string;
  replacement: string;
  accepted_issue_codes: string[];
};
type Context = {
  query: {
    story_axis: string;
    story_at: number;
    narrative: { chapter: number; scene: number };
    policy: string;
    character_id: string | null;
    entity_ids: string[];
  };
  scene: { entity_ids: string[] };
};
type Result = {
  workflow_current?: boolean;
  call: { id: string; state: string };
  proposal?: {
    output: {
      issues?: Issue[];
      revision_candidate?: { patches: Patch[] };
      meaning_review?: {
        overall: string;
        risks: { explanation: string }[];
        limitations: string[];
      };
    };
  };
  events: {
    kind: string;
    detail: {
      kind: string;
      stage: string;
      parent_call_id: string;
      model: string;
      budget: typeof defaultBudget;
      selected_patches: number[];
      selection?: { preview: string };
      basis: {
        batch_id: string;
        job_id: string;
        context_request: Context | null;
      };
    };
  }[];
};
type Runtime = {
  experiments: {
    id: string;
    active: number;
    configuration: { models: string[]; task_types: string[] };
  }[];
  calls: { id: string; state: string; skill_id: string }[];
};

export default function StudioLongformModel({
  state,
  batchId,
  blockId,
  revision,
  textType,
  documentId,
  disabled,
  onBusy,
  onApplied,
}: {
  state: StudioState;
  batchId: string;
  blockId: string;
  revision: number;
  textType: string;
  documentId: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onApplied: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const [runtime, setRuntime] = useState<Runtime>();
  const [models, setModels] = useState<Connection["models"]>([]);
  const [entities, setEntities] = useState<
    { id: string; name: string; entity_type: string }[]
  >([]);
  const [model, setModel] = useState("");
  const [profile, setProfile] = useState("");
  const [maxCalls, setMaxCalls] = useState(6);
  const [maxInput, setMaxInput] = useState(300000);
  const [budget, setBudget] = useState(defaultBudget);
  const [axis, setAxis] = useState("主时间线");
  const [storyAt, setStoryAt] = useState(0);
  const [scene, setScene] = useState(1);
  const [viewpoint, setViewpoint] = useState("author_audit");
  const [character, setCharacter] = useState("");
  const [selectedEntities, setSelectedEntities] = useState<string[]>([]);
  const [stage, setStage] = useState("batch_review");
  const [parent, setParent] = useState("");
  const [issues, setIssues] = useState<Issue[]>([]);
  const [selectedIssues, setSelectedIssues] = useState<string[]>([]);
  const [patches, setPatches] = useState<Patch[]>([]);
  const [selectedPatches, setSelectedPatches] = useState<number[]>([]);
  const [revisionCall, setRevisionCall] = useState("");
  const [meaning, setMeaning] = useState<Result>();
  const [prepared, setPrepared] = useState<{
    key: string;
    scope_hash: string;
    estimated: number;
    rulesId?: string;
  }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [note, setNote] = useState("");
  const [restoreId, setRestoreId] = useState("");
  const [authorizeConfirmed, setAuthorizeConfirmed] = useState("");
  const abort = useRef<AbortController | null>(null);
  const runKey = useRef(uid());
  const applyKeys = useRef(new Map<string, string>());
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  useEffect(() => {
    let live = true;
    void Promise.all([
      api<Connection>("/connection"),
      api<Runtime>(base + "/runtime"),
      api<typeof entities>(base + "/entities"),
    ])
      .then(([c, r, e]) => {
        if (live) {
          setModels(c.models);
          setModel(c.models[0]?.id ?? "");
          setRuntime(r);
          setEntities(e);
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
      abort.current?.abort();
    };
  }, [base]);
  async function act(task: () => Promise<void>) {
    if (busy || disabled) return;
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
  const chapter = state.chapters.find((c) => c.document_id === documentId);
  const context =
    textType === "novel"
      ? {
          query: {
            memory_revision: state.memory.memory_revision,
            base_revision: state.memory.base_revision,
            story_axis: axis,
            story_at: storyAt,
            narrative: { chapter: chapter?.position ?? 0, scene },
            policy: viewpoint,
            character_id: viewpoint === "character" ? character : null,
            entity_ids: viewpoint === "author_audit" ? selectedEntities : [],
          },
          scene: {
            goal: "核对当前文本块的原意、前后衔接和人物认知",
            entity_ids: selectedEntities,
            actions: [],
          },
          author_constraints: [],
          required_record_ids: [],
          rules: [],
          optional_excerpts: [],
          budget,
        }
      : null;
  const body = {
    stage,
    model,
    budget,
    batch_id: batchId,
    block_id: blockId,
    context_request: context,
    parent_call_id: stage === "batch_review" ? null : parent,
    selected_issue_codes: stage === "batch_revision" ? selectedIssues : [],
    selected_patches: stage === "batch_meaning_review" ? selectedPatches : [],
  };
  const bodyKey = JSON.stringify(body);
  const tasks =
    textType === "novel"
      ? ["review", "local_revision", "meaning_review"]
      : ["article_review", "article_local_revision", "meaning_review"];
  const authorizationKey = JSON.stringify([model, maxCalls, maxInput, tasks]);
  const meaningScope = meaning?.events.find(
    (e) => e.kind === "workflow_scope",
  )?.detail;
  const applicable = Boolean(
    meaning?.workflow_current &&
    meaningScope?.parent_call_id === revisionCall &&
    JSON.stringify(meaningScope.selected_patches) ===
      JSON.stringify([...selectedPatches].sort((a, b) => a - b)),
  );
  async function restore(id: string) {
    const r = await api<Result>(`${base}/runs/${id}`);
    const scope = r.events.find((e) => e.kind === "workflow_scope")?.detail;
    if (
      scope?.kind !== "longform_refinement_v1" ||
      scope.basis.batch_id !== batchId ||
      scope.basis.job_id !== blockId
    )
      throw new Error("该运行不属于当前文本块。");
    setPrepared(undefined);
    setMeaning(undefined);
    setIssues([]);
    setPatches([]);
    setSelectedIssues([]);
    setSelectedPatches([]);
    setRevisionCall("");
    if (!r.workflow_current) {
      setParent("");
      setStage("batch_review");
      setNotice(
        `该记录状态为 ${r.call.state}，来源或授权已变化时不能继续使用。`,
      );
      return;
    }
    setModel(scope.model);
    setBudget(scope.budget);
    setParent(id);
    const c = scope.basis.context_request;
    if (c) {
      setAxis(c.query.story_axis);
      setStoryAt(c.query.story_at);
      setScene(c.query.narrative.scene);
      setViewpoint(c.query.policy);
      setCharacter(c.query.character_id ?? "");
      setSelectedEntities(c.scene.entity_ids);
    }
    if (scope.stage === "review") {
      setIssues(r.proposal?.output.issues ?? []);
      setStage("batch_revision");
      setNotice("诊断已保存。没有需要修改的问题时，可保留原文并回读。");
    }
    if (scope.stage === "revision") {
      setPatches(r.proposal?.output.revision_candidate?.patches ?? []);
      setRevisionCall(id);
      setStage("batch_meaning_review");
    }
    if (scope.stage === "meaning_review") {
      const prior = await api<Result>(`${base}/runs/${scope.parent_call_id}`);
      setPatches(prior.proposal?.output.revision_candidate?.patches ?? []);
      setSelectedPatches(scope.selected_patches);
      setRevisionCall(scope.parent_call_id);
      setParent(scope.parent_call_id);
      setMeaning(r);
      setStage("batch_meaning_review");
    }
  }
  return (
    <details className="studio-review">
      <summary>模型诊断与修订当前块</summary>
      <p>
        依次诊断、选择问题、选择补丁、复核原意。候选写入工作分支后，仍需回读；调用中断可从历史恢复。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={disabled || busy}>
        <label>
          精修模型
          <select value={model} onChange={(e) => setModel(e.target.value)}>
            <option value="">选择模型</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id}
              </option>
            ))}
          </select>
        </label>
        <label>
          使用已有精修授权
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            <option value="">选择授权</option>
            {runtime?.experiments
              .filter(
                (e) =>
                  e.active &&
                  e.configuration.models.includes(model) &&
                  tasks.every((t) => e.configuration.task_types.includes(t)),
              )
              .map((e) => (
                <option key={e.id} value={e.id}>
                  {e.id.slice(0, 12)}
                </option>
              ))}
          </select>
        </label>
        <details>
          <summary>设置本批次调用上限</summary>
          <label>
            最多调用次数
            <input
              type="number"
              min={1}
              max={100}
              value={maxCalls}
              onChange={(e) => setMaxCalls(Number(e.target.value))}
            />
          </label>
          <label>
            累计输入预算
            <input
              type="number"
              min={1}
              max={10000000}
              value={maxInput}
              onChange={(e) => setMaxInput(Number(e.target.value))}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={authorizeConfirmed === authorizationKey}
              onChange={(e) =>
                setAuthorizeConfirmed(e.target.checked ? authorizationKey : "")
              }
            />
            同意在此上限内使用所选账户额度
          </label>
          <button
            disabled={!model || authorizeConfirmed !== authorizationKey}
            onClick={() =>
              void act(async () => {
                const r = await api<{ profile_id: string }>(
                  base + "/experiments",
                  "POST",
                  {
                    task_types: tasks,
                    model,
                    max_calls: maxCalls,
                    max_input_tokens: maxInput,
                    confirmed: true,
                  },
                );
                setProfile(r.profile_id);
                setRuntime(await api(base + "/runtime"));
                setNotice("额度上限已保存；准备步骤不会发送模型请求。");
              })
            }
          >
            建立分块精修授权
          </button>
        </details>
        <details>
          <summary>单次模型上下文预算</summary>
          <p>
            按所选模型实际支持的窗口设置。准备超预算时会停止，可调小分块或调整预算；不会截断原文。
          </p>
          {(
            [
              ["window_tokens", "模型窗口"],
              ["input_tokens", "输入上限"],
              ["output_tokens", "输出预留"],
              ["overhead_tokens", "消息开销预留"],
              ["safety_tokens", "估算余量"],
            ] as const
          ).map(([key, label]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                min={1}
                value={budget[key]}
                onChange={(e) =>
                  setBudget({ ...budget, [key]: Number(e.target.value) })
                }
              />
            </label>
          ))}
        </details>
        {textType === "novel" && (
          <fieldset>
            <legend>当前块的故事位置与人物认知</legend>
            <p>
              第 {chapter?.position ?? "未匹配"}{" "}
              章；小说记忆必须已完成回读发布。
            </p>
            <label>
              故事时间线
              <input value={axis} onChange={(e) => setAxis(e.target.value)} />
            </label>
            <label>
              故事时间点
              <input
                type="number"
                min={0}
                value={storyAt}
                onChange={(e) => setStoryAt(Number(e.target.value))}
              />
            </label>
            <label>
              章内场景序号
              <input
                type="number"
                min={1}
                value={scene}
                onChange={(e) => setScene(Number(e.target.value))}
              />
            </label>
            <label>
              认知范围
              <select
                value={viewpoint}
                onChange={(e) => setViewpoint(e.target.value)}
              >
                <option value="author_audit">作者核对</option>
                <option value="character">人物所知</option>
              </select>
            </label>
            {viewpoint === "character" && (
              <label>
                当前人物
                <select
                  value={character}
                  onChange={(e) => setCharacter(e.target.value)}
                >
                  <option value="">选择人物</option>
                  {entities
                    .filter((e) => e.entity_type === "character")
                    .map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                </select>
              </label>
            )}
            <label>
              本块涉及人物或事物
              <select
                multiple
                value={selectedEntities}
                onChange={(e) =>
                  setSelectedEntities(
                    Array.from(e.target.selectedOptions, (o) => o.value),
                  )
                }
              >
                {entities.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.name}
                  </option>
                ))}
              </select>
            </label>
          </fieldset>
        )}
        <label>
          当前步骤
          <select
            value={stage}
            onChange={(e) => {
              setStage(e.target.value);
              setPrepared(undefined);
            }}
          >
            <option value="batch_review">诊断</option>
            <option value="batch_revision">修订所选问题</option>
            <option value="batch_meaning_review">复核所选补丁的原意</option>
          </select>
        </label>
        {issues.map((i) => (
          <label key={i.code}>
            <input
              type="checkbox"
              checked={selectedIssues.includes(i.code)}
              onChange={(e) =>
                setSelectedIssues(
                  e.target.checked
                    ? [...selectedIssues, i.code]
                    : selectedIssues.filter((v) => v !== i.code),
                )
              }
            />
            {i.problem}：{i.exact_quote}
          </label>
        ))}
        {patches.map((p, i) => (
          <label key={i}>
            <input
              type="checkbox"
              checked={selectedPatches.includes(i)}
              onChange={(e) =>
                setSelectedPatches(
                  e.target.checked
                    ? [...selectedPatches, i]
                    : selectedPatches.filter((v) => v !== i),
                )
              }
            />
            {p.exact_quote} → {p.replacement}（关联问题：
            {p.accepted_issue_codes.join("、")}）
          </label>
        ))}
        <button
          disabled={
            !model ||
            (stage === "batch_revision" && !selectedIssues.length) ||
            (stage === "batch_meaning_review" && !selectedPatches.length)
          }
          onClick={() =>
            void act(async () => {
              const rules =
                stage === "batch_review" && textType === "novel"
                  ? await api<{ current: { id: string } | null }>(
                      `${base}/writing-rules`,
                    )
                  : null;
              const r = await api<{
                scope_hash: string;
                scope: { estimated_input_tokens: number };
              }>(base + "/runs/prepare", "POST", {
                ...body,
                writing_rules_id: rules?.current?.id,
              });
              setPrepared({
                key: bodyKey,
                scope_hash: r.scope_hash,
                estimated: r.scope.estimated_input_tokens,
                rulesId: rules?.current?.id,
              });
              runKey.current = uid();
            })
          }
        >
          准备当前块模型步骤
        </button>
        {prepared?.key === bodyKey && (
          <p>本次输入保守估算：{prepared.estimated}；尚未发送。</p>
        )}
        <button
          disabled={!profile || prepared?.key !== bodyKey}
          onClick={() =>
            void act(async () => {
              if (!prepared) return;
              abort.current = new AbortController();
              let id = "";
              try {
                await stream(
                  base + "/runs/execute",
                  abort.current.signal,
                  (e) => {
                    if (e.skill_call_id) {
                      id = e.skill_call_id;
                      setRestoreId(id);
                    }
                    if (e.message) setNotice(e.message);
                  },
                  {
                    ...body,
                    writing_rules_id: prepared.rulesId,
                    scope_hash: prepared.scope_hash,
                    profile_id: profile,
                    request_key: runKey.current,
                    confirmed: true,
                  },
                );
              } finally {
                setPrepared(undefined);
                setRuntime(await api(base + "/runtime"));
                if (id) await restore(id);
              }
            })
          }
        >
          确认调用当前块模型
        </button>
        <label>
          恢复运行记录
          <select
            value={restoreId}
            onChange={(e) => setRestoreId(e.target.value)}
          >
            <option value="">选择运行记录</option>
            {runtime?.calls.map((c) => (
              <option key={c.id} value={c.id}>
                {c.id.slice(0, 10)} · {c.skill_id} · {c.state}
              </option>
            ))}
          </select>
        </label>
        <button
          disabled={!restoreId}
          onClick={() => void act(() => restore(restoreId))}
        >
          恢复当前块结果
        </button>
        {meaning && (
          <section>
            <h4>原意复核与候选全文</h4>
            <p>模型意见仍需作者核对。</p>
            {meaning.proposal?.output.meaning_review?.risks.map((r, i) => (
              <p key={i}>{r.explanation}</p>
            ))}
            <p>
              {meaning.proposal?.output.meaning_review?.limitations.join("；")}
            </p>
            <pre>{meaningScope?.selection?.preview}</pre>
            <label>
              本次采用说明
              <input value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            <button
              disabled={!applicable || !note.trim()}
              onClick={() =>
                void act(async () => {
                  const req = {
                    expected_revision: revision,
                    confirmed: true,
                    block_id: blockId,
                    revision_call_id: revisionCall,
                    meaning_call_id: meaning.call.id,
                    selected_patches: [...selectedPatches].sort(
                      (a, b) => a - b,
                    ),
                    note,
                  };
                  const key = JSON.stringify(req);
                  if (!applyKeys.current.has(key))
                    applyKeys.current.set(key, uid());
                  await api(
                    `${base}/longform-batches/${batchId}/model-candidate`,
                    "POST",
                    { ...req, request_id: applyKeys.current.get(key) },
                  );
                  await onApplied();
                })
              }
            >
              将所选候选写入工作分支
            </button>
          </section>
        )}
      </fieldset>
      <button disabled={!busy} onClick={() => abort.current?.abort()}>
        停止当前块模型流
      </button>
    </details>
  );
}
