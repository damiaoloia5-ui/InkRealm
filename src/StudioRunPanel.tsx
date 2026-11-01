import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, stream, type Connection } from "./api";
import type { PlanListing } from "./planning";
import StudioAuxiliaryPanel from "./StudioAuxiliaryPanel";
import StudioEvaluationBinding, {
  type BoundEvaluation,
} from "./StudioEvaluationBinding";
import { DefaultReleaseSelector } from "./StudioPublicationPanel";
import LongformPhaseBinding, {
  type PhaseBinding,
} from "./LongformPhaseBinding";
import StudioPreferenceComparison from "./StudioPreferenceComparison";
import { StudioHotspotChoice, type HotspotChoice } from "./StudioHotspots";
import StudioResearchChoice, {
  type ResearchChoice,
} from "./StudioResearchChoice";
import {
  command,
  defaultBudget,
  studioBase,
  uid,
  type Chapter,
  type ChapterState,
  type StudioState,
} from "./studio";

type Runtime = {
  experiments: {
    id: string;
    active: number;
    configuration: { models: string[]; task_types: string[] };
  }[];
  calls: { id: string; state: string; skill_id: string }[];
};
type Proposal = {
  preview?: string;
  output: {
    draft_candidate?: { content: string };
    issues?: { code: string; description?: string; evidence?: unknown }[];
  };
};
type Result = {
  workflow_current?: boolean;
  preview?: string;
  proposal?: Proposal;
  call: { id: string; state: string };
  events: { kind: string; detail: Proposal }[];
};
type Entity = { id: string; name: string; entity_type: string };
export default function StudioRunPanel({
  state,
  chapter,
  onBusy,
  onChanged,
}: {
  state: StudioState;
  chapter?: Chapter;
  onBusy: (value: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const [plan, setPlan] = useState<PlanListing>();
  const [runtime, setRuntime] = useState<Runtime>();
  const [models, setModels] = useState<Connection["models"]>([]);
  const [model, setModel] = useState("");
  const [profile, setProfile] = useState("");
  const [stage, setStage] = useState("draft");
  const [longformBinding, setLongformBinding] = useState<PhaseBinding>();
  useEffect(() => setLongformBinding(undefined), [base, stage]);
  const [evaluationBinding, setEvaluationBinding] = useState<BoundEvaluation>();
  const [evaluationSource, setEvaluationSource] = useState<{
    document_id: string;
    version_id: string;
  }>();
  useEffect(() => {
    let closed = false;
    setEvaluationSource(undefined);
    setEvaluationBinding(undefined);
    if (chapter)
      void api<ChapterState>(`${base}/chapters/${chapter.id}`)
        .then((value) => {
          if (!closed && value.acceptance.current_version)
            setEvaluationSource({
              document_id: chapter.document_id,
              version_id: value.acceptance.current_version,
            });
        })
        .catch((e) => {
          if (!closed) setError(String(e));
        });
    return () => {
      closed = true;
    };
  }, [base, chapter, state.memory.base_revision]);
  useEffect(() => setEvaluationBinding(undefined), [stage]);
  const [intent, setIntent] = useState("");
  const [target, setTarget] = useState(2000);
  const [budget, setBudget] = useState(defaultBudget);
  const [entities, setEntities] = useState<Entity[]>([]);
  const [selectedEntities, setSelectedEntities] = useState<string[]>([]);
  const [axis, setAxis] = useState("主时间线");
  const [storyAt, setStoryAt] = useState(0);
  const [viewpoint, setViewpoint] = useState("author_audit");
  const [character, setCharacter] = useState("");
  const [voice, setVoice] = useState("");
  const [research, setResearch] = useState<ResearchChoice | null>(null);
  const [hotspots, setHotspots] = useState<HotspotChoice | null>(null);
  const [parent, setParent] = useState("");
  const [issues, setIssues] = useState<string[]>([]);
  const [prepared, setPrepared] = useState<{
    scope_hash: string;
    scope: {
      budget?: { estimated_input_tokens: number };
      estimated_input_tokens?: number;
    };
  }>();
  const [preparedBody, setPreparedBody] = useState<Record<string, unknown>>();
  const [result, setResult] = useState<Result>();
  const [output, setOutput] = useState("");
  const [busy, setBusy] = useState(false);
  const [auxiliaryBusy, setAuxiliaryBusy] = useState(false);
  const [comparisonBusy, setComparisonBusy] = useState(false);
  const [comparisonReading, setComparisonReading] = useState(false);
  const [comparisonKind, setComparisonKind] = useState("preferences");
  useEffect(
    () => onBusy(busy || auxiliaryBusy || comparisonBusy),
    [busy, auxiliaryBusy, comparisonBusy, onBusy],
  );
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [consent, setConsent] = useState(false);
  const [maxCalls, setMaxCalls] = useState(8);
  const [maxInput, setMaxInput] = useState(300000);
  const abort = useRef<AbortController | null>(null);
  const requestKey = useRef(uid());
  const candidateIds = useRef(new Map<string, string>());
  const outline = plan?.state.selected?.content.chapters.find(
    (c) => c.position === chapter?.position,
  );
  async function refresh() {
    setRuntime(await api<Runtime>(`${base}/runtime`));
  }
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      api<PlanListing>(
        `/workspace/projects/${state.project.id}/branches/${state.project.branch_id}/plans`,
      ),
      api<Runtime>(`${base}/runtime`),
      api<Connection>("/connection"),
      api<Entity[]>(`${base}/entities`),
    ])
      .then(([p, r, c, e]) => {
        if (!cancelled) {
          setPlan(p);
          setRuntime(r);
          setModels(c.models ?? []);
          setModel(c.models?.[0]?.id ?? "");
          setEntities(e);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
      abort.current?.abort();
    };
  }, [base, state.project.id, state.project.branch_id]);
  async function act(task: () => Promise<void>) {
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
  async function restore(id: string) {
    const value = await api<Result>(`${base}/runs/${id}`);
    setResult(value);
    setParent(id);
    setIssues([]);
    setPrepared(undefined);
  }
  const checked =
    result?.proposal ??
    result?.events.find((e) => e.kind === "output_checked")?.detail;
  const preview =
    result?.preview ??
    checked?.preview ??
    checked?.output.draft_candidate?.content;
  return (
    <div className="studio-panel">
      <div style={{ display: comparisonReading ? "none" : "contents" }}>
        <h2>让这一场发生</h2>
        <StudioAuxiliaryPanel
          kind="planning"
          state={state}
          chapter={chapter}
          onBusy={setAuxiliaryBusy}
          onChanged={onChanged}
        />
        <p>
          先准备固定的章纲、记忆与预算，再明确开始。中断后从记录恢复，不自动重发。
        </p>
        {error && <PlainError error={error} />}
        {notice && <p role="status">{notice}</p>}
        <fieldset disabled={busy} className="studio-form-grid">
          <legend>连接与本次实验</legend>
          <label>
            模型
            <select
              value={model}
              disabled={!!evaluationBinding}
              onChange={(e) => {
                setModel(e.target.value);
                setPrepared(undefined);
              }}
            >
              <option value="">先在书库的模型连接中登录并设置预算</option>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name || m.id}
                </option>
              ))}
            </select>
          </label>
          <label>
            实验授权
            <select
              value={profile}
              disabled={!!evaluationBinding}
              onChange={(e) => setProfile(e.target.value)}
            >
              <option value="">选择本作品授权</option>
              {runtime?.experiments
                .filter(
                  (p) => p.active && p.configuration.models.includes(model),
                )
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.id.slice(0, 8)} ·{" "}
                    {p.configuration.task_types.join(" / ")}
                  </option>
                ))}
            </select>
          </label>
          <label>
            总调用上限
            <input
              type="number"
              min={1}
              max={100}
              value={maxCalls}
              onChange={(e) => setMaxCalls(Number(e.target.value))}
            />
          </label>
          <label>
            总输入预算
            <input
              type="number"
              min={1}
              max={10000000}
              value={maxInput}
              onChange={(e) => setMaxInput(Number(e.target.value))}
            />
          </label>
          <label className="studio-wide">
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
            />
            允许本作品在上述上限内使用所选模型进行声音、初稿、诊断和局部修订实验
          </label>
          <button
            disabled={!model || !consent || !!evaluationBinding}
            onClick={() =>
              void act(async () => {
                const value = await api<{ profile_id: string }>(
                  `${base}/experiments`,
                  "POST",
                  {
                    model,
                    task_types: [
                      "scene_design",
                      "scene_draft",
                      "review",
                      "local_revision",
                    ],
                    max_calls: maxCalls,
                    max_input_tokens: maxInput,
                    confirmed: true,
                  },
                );
                await refresh();
                setProfile(value.profile_id);
                setNotice("实验已授权。准备不会派发，点击开始才调用模型。");
              })
            }
          >
            建立本作品实验授权
          </button>
          <button
            disabled={!profile}
            onClick={() =>
              void act(async () => {
                await api(`${base}/experiments/${profile}/stop`, "POST");
                setProfile("");
                setPrepared(undefined);
                await refresh();
              })
            }
          >
            停用此授权
          </button>
        </fieldset>
        <fieldset disabled={busy} className="studio-form-grid">
          <legend>固定场景与上下文</legend>
          <label>
            阶段
            <select
              value={stage}
              onChange={(e) => {
                setStage(e.target.value);
                setPrepared(undefined);
              }}
            >
              <option value="draft">初稿</option>
              <option value="voice">人物声音准备</option>
              <option value="review">诊断已生成候选</option>
              <option value="revision">修订所选问题</option>
            </select>
          </label>
          <label>
            目标字符数
            <input
              type="number"
              min={100}
              max={10000}
              value={target}
              onChange={(e) => {
                setTarget(Number(e.target.value));
                setPrepared(undefined);
              }}
            />
          </label>
          <label className="studio-wide">
            本场的动作、对话意图与心理转折
            <textarea
              value={intent}
              onChange={(e) => {
                setIntent(e.target.value);
                setPrepared(undefined);
              }}
              maxLength={4000}
            />
          </label>
          <p className="studio-wide">
            当前章纲：
            {outline
              ? `${outline.title} · ${outline.narrative}`
              : "尚无对应章纲，请先在灵感与规划中保存并选用。"}
          </p>
          {["draft", "voice"].includes(stage) && (
            <StudioResearchChoice
              base={base}
              value={research}
              onChange={(value) => {
                setResearch(value);
                setPrepared(undefined);
              }}
            />
          )}
          {["draft", "voice"].includes(stage) && (
            <StudioHotspotChoice
              base={base}
              value={hotspots}
              onChange={(value) => {
                setHotspots(value);
                setPrepared(undefined);
              }}
            />
          )}
          {state.readiness.epoch > 0 && (
            <>
              <label>
                故事时间轴
                <input
                  value={axis}
                  onChange={(e) => {
                    setAxis(e.target.value);
                    setPrepared(undefined);
                  }}
                />
              </label>
              <label>
                故事时刻
                <input
                  type="number"
                  min={0}
                  value={storyAt}
                  onChange={(e) => {
                    setStoryAt(Number(e.target.value));
                    setPrepared(undefined);
                  }}
                />
              </label>
              <label>
                材料视角
                <select
                  value={viewpoint}
                  onChange={(e) => {
                    setViewpoint(e.target.value);
                    setPrepared(undefined);
                  }}
                >
                  <option value="author_audit">作者审查</option>
                  <option value="character">人物所知</option>
                </select>
              </label>
              {viewpoint === "character" && (
                <label>
                  视角人物
                  <select
                    value={character}
                    onChange={(e) => {
                      setCharacter(e.target.value);
                      setPrepared(undefined);
                    }}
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
              <div className="studio-wide studio-choices">
                {entities.map((entity) => (
                  <label key={entity.id}>
                    <input
                      type="checkbox"
                      checked={selectedEntities.includes(entity.id)}
                      onChange={(e) => {
                        setSelectedEntities(
                          e.target.checked
                            ? [...selectedEntities, entity.id]
                            : selectedEntities.filter((id) => id !== entity.id),
                        );
                        setPrepared(undefined);
                      }}
                    />
                    {entity.name}
                  </label>
                ))}
              </div>
            </>
          )}
          <label>
            已完成的声音调用（可选）
            <input
              value={voice}
              onChange={(e) => {
                setVoice(e.target.value);
                setPrepared(undefined);
              }}
            />
          </label>
          <label>
            诊断 / 修订的父调用
            <input
              value={parent}
              onChange={(e) => {
                setParent(e.target.value);
                setPrepared(undefined);
              }}
            />
          </label>
          {Object.entries(budget).map(([key, value]) => (
            <label key={key}>
              {
                {
                  window_tokens: "模型窗口",
                  input_tokens: "本次输入预算",
                  output_tokens: "输出预留",
                  overhead_tokens: "消息开销预留",
                  safety_tokens: "估算余量",
                }[key]
              }
              <input
                type="number"
                min={1}
                value={value}
                onChange={(e) => {
                  setBudget({ ...budget, [key]: Number(e.target.value) });
                  setPrepared(undefined);
                }}
              />
            </label>
          ))}
          <button
            disabled={
              !model ||
              !chapter ||
              (["draft", "voice"].includes(stage) &&
                (!outline ||
                  !intent.trim() ||
                  (research !== null &&
                    (!research.case_ids.length ||
                      !research.selection_reason.trim())) ||
                  (hotspots !== null &&
                    (!hotspots.ids.length ||
                      !hotspots.genre.trim() ||
                      !hotspots.selection_reason.trim())))) ||
              (["review", "revision"].includes(stage) && !parent)
            }
            onClick={() =>
              void act(async () => {
                const rules = ["draft", "voice"].includes(stage)
                  ? await api<{ current: { id: string } | null }>(
                      `${base}/writing-rules`,
                    )
                  : null;
                const scene =
                  outline && plan
                    ? {
                        version_id: plan.state.version_id,
                        expected_plan_revision: plan.state.revision,
                        chapter_node_id: outline.id,
                        scene_intent: intent,
                        target_characters: target,
                        ...(rules?.current
                          ? { writing_rules_id: rules.current.id }
                          : {}),
                        research,
                        hotspots,
                        voice_call_id:
                          stage === "draft" && voice ? voice : null,
                        ...(state.readiness.epoch === 0
                          ? { bootstrap_budget: budget }
                          : {
                              context_request: {
                                query: {
                                  memory_revision: state.memory.memory_revision,
                                  base_revision: state.memory.base_revision,
                                  story_axis: axis,
                                  story_at: storyAt,
                                  narrative: {
                                    chapter: outline.position,
                                    scene: 1,
                                  },
                                  policy: viewpoint,
                                  character_id:
                                    viewpoint === "character"
                                      ? character
                                      : null,
                                  entity_ids:
                                    viewpoint === "author_audit"
                                      ? selectedEntities
                                      : [],
                                },
                                scene: {
                                  goal: intent,
                                  entity_ids: selectedEntities,
                                  actions: [],
                                },
                                author_constraints: [],
                                required_record_ids: [],
                                rules: [],
                                optional_excerpts: [],
                                budget,
                              },
                            }),
                      }
                    : null;
                const body = {
                  stage,
                  model,
                  budget,
                  scene: ["draft", "voice"].includes(stage) ? scene : null,
                  parent_call_id: ["review", "revision"].includes(stage)
                    ? parent
                    : null,
                  selected_issue_codes: issues,
                };
                const value = await api<NonNullable<typeof prepared>>(
                  `${base}/runs/prepare`,
                  "POST",
                  body,
                );
                setPrepared(value);
                setPreparedBody(body);
                requestKey.current = uid();
                setNotice(
                  `依据已固定，尚未派发。${rules?.current ? "已包含保存的作品规则；后续诊断和修订沿用此版本。" : ""}`,
                );
              })
            }
          >
            准备本次运行
          </button>
        </fieldset>
        {stage === "draft" && evaluationSource && (
          <StudioEvaluationBinding
            key={`${evaluationSource.version_id}:${stage}`}
            base={base}
            source={evaluationSource}
            task="scene_draft"
            value={evaluationBinding}
            disabled={busy || !!longformBinding}
            onChange={(binding, fixedProfile, fixedModel) => {
              setEvaluationBinding(binding);
              setPrepared(undefined);
              requestKey.current = uid();
              if (binding && fixedProfile && fixedModel) {
                setProfile(fixedProfile);
                setModel(fixedModel);
              }
            }}
          />
        )}
        {stage === "draft" && (
          <DefaultReleaseSelector
            base={base}
            task="scene_draft"
            textType="novel"
            planVersion={plan?.state.selected?.id}
            disabled={busy || !!evaluationBinding || !!longformBinding}
            onSelect={(release) =>
              act(async () => {
                const result = await api<{ profile_id: string }>(
                  `${base}/experiments`,
                  "POST",
                  {
                    model: release.scope.model,
                    task_types: ["scene_draft"],
                    release_id: release.id,
                    max_calls: 6,
                    max_input_tokens: 300000,
                    confirmed: true,
                  },
                );
                await refresh();
                setProfile(result.profile_id);
                setModel(release.scope.model);
                setPrepared(undefined);
                setNotice(
                  "已授权本作品及当前规划版本的默认初稿配置，尚未发送。",
                );
              })
            }
          />
        )}
        {stage === "draft" && (
          <LongformPhaseBinding
            key={`${base}:${stage}`}
            base={base}
            stage={stage}
            disabled={busy || !!evaluationBinding}
            onChange={(value) => {
              setLongformBinding(value);
              requestKey.current = uid();
            }}
          />
        )}
        {prepared && (
          <div className="studio-review">
            <p>
              输入保守估算：
              {prepared.scope.budget?.estimated_input_tokens ??
                prepared.scope.estimated_input_tokens}
              。此值不是账单用量。
            </p>
            <button
              disabled={busy || !profile}
              onClick={() =>
                void act(async () => {
                  abort.current = new AbortController();
                  setOutput("");
                  let callId = "";
                  try {
                    await stream(
                      `${base}/runs/execute`,
                      abort.current.signal,
                      (event) => {
                        if (event.skill_call_id) callId = event.skill_call_id;
                        if (event.text) setOutput((old) => old + event.text);
                        if (event.message) setNotice(event.message);
                      },
                      {
                        ...preparedBody,
                        ...{
                          scope_hash: prepared.scope_hash,
                          profile_id: profile,
                          request_key: requestKey.current,
                          confirmed: true,
                          ...(stage === "draft" && evaluationBinding
                            ? { evaluation_binding: evaluationBinding }
                            : {}),
                          ...(stage === "draft" && longformBinding
                            ? { longform_binding: longformBinding }
                            : {}),
                        },
                      },
                    );
                  } finally {
                    await refresh();
                    if (callId) await restore(callId);
                  }
                })
              }
            >
              确认开始 · 使用所选账户额度
            </button>
            <button disabled={!busy} onClick={() => abort.current?.abort()}>
              停止当前流
            </button>
          </div>
        )}
        {output && (
          <details>
            <summary>查看生成过程（可选）</summary>
            <pre>{output}</pre>
          </details>
        )}
        {preview && (
          <div className="studio-paper studio-preview">
            <h3>候选正文</h3>
            <pre>{preview}</pre>
            <button
              disabled={busy || !chapter || !result?.workflow_current}
              onClick={() =>
                void act(async () => {
                  if (!result || !chapter) return;
                  let versionId = candidateIds.current.get(result.call.id);
                  if (!versionId) {
                    versionId = uid();
                    candidateIds.current.set(result.call.id, versionId);
                  }
                  await command(
                    `${base}/chapters/${chapter.id}/candidates/${result.call.id}`,
                    { version_id: versionId },
                  );
                  await onChanged();
                  setNotice(
                    "候选已保存。切到正文页选择该版本并完成作者回读后接受。",
                  );
                })
              }
            >
              保存到本章候选
            </button>
          </div>
        )}
        {checked?.output.issues?.map((issue) => (
          <label className="studio-issue" key={issue.code}>
            <input
              type="checkbox"
              checked={issues.includes(issue.code)}
              onChange={(e) => {
                setIssues(
                  e.target.checked
                    ? [...issues, issue.code]
                    : issues.filter((c) => c !== issue.code),
                );
                setPrepared(undefined);
              }}
            />
            <span>
              {issue.description || "这处内容需要核对，请展开查看原因"}
              <details>
                <summary>查看检查详情</summary>
                <pre>{JSON.stringify(issue, null, 2)}</pre>
              </details>
            </span>
          </label>
        ))}
        {result && !result.workflow_current && (
          <p>
            记录已保留。能否继续使用需重新核对依据；未通过当前检查的结果不能直接存为可接受候选。
          </p>
        )}
        <h3>运行与恢复</h3>
        <button disabled={busy} onClick={() => void act(refresh)}>
          刷新运行记录
        </button>
        {runtime?.calls.map((call) => (
          <div className="studio-run-row" key={call.id}>
            <button
              disabled={busy}
              onClick={() => void act(() => restore(call.id))}
            >
              {call.skill_id} · {call.state}
              <small>{call.id}</small>
            </button>
            {[
              "reserved",
              "preparing",
              "dispatched",
              "outcome_unknown",
            ].includes(call.state) && (
              <button
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await command(`${base}/runs/${call.id}/acknowledge`, {
                      confirmed: true,
                    });
                    await refresh();
                    setNotice(
                      "中断已确认，未自动重发。账户用量未知记录仍需在连接设置中处理。",
                    );
                  })
                }
              >
                确认中断与未知用量
              </button>
            )}
          </div>
        ))}
      </div>
      {!comparisonReading && (
        <label>
          对照内容
          <select
            disabled={busy || comparisonBusy}
            value={comparisonKind}
            onChange={(e) => setComparisonKind(e.target.value)}
          >
            <option value="preferences">作者偏好有无对照</option>
            <option value="research">研究案例有无对照</option>
          </select>
        </label>
      )}
      <StudioPreferenceComparison
        key={comparisonKind}
        research={comparisonKind === "research"}
        base={base}
        chapterId={chapter?.id}
        preparedBody={preparedBody && prepared ? preparedBody : undefined}
        profile={profile}
        onBusy={setComparisonBusy}
        onReading={setComparisonReading}
        onChanged={onChanged}
      />
    </div>
  );
}
