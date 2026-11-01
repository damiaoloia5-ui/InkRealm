import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, exportText, stream, type Connection } from "./api";
import StudioEvaluationBinding, {
  type BoundEvaluation,
} from "./StudioEvaluationBinding";
import { DefaultReleaseSelector } from "./StudioPublicationPanel";
import {
  command,
  defaultBudget,
  studioBase,
  uid,
  type ChapterState,
  type StudioState,
} from "./studio";

type Source = {
  document_id: string;
  version_id: string;
  source_revision: number;
  source_hash: string;
  text: string;
  document_kind: string;
  chapter_id?: string;
};
type Issue = {
  code: string;
  problem: string;
  reader_effect: string;
  exact_quote: string;
};
type Patch = {
  codepoint_span: { start: number; end: number };
  exact_quote: string;
  replacement: string;
  accepted_issue_codes: string[];
};
type Proposal = {
  output: {
    issues?: Issue[];
    revision_candidate?: { patches: Patch[] };
    meaning_review?: unknown;
  };
  preview?: string;
  deterministic_signals?: unknown;
};
type Result = {
  call: { id: string };
  proposal?: Proposal;
  workflow_current?: boolean;
  events: {
    kind: string;
    detail: {
      basis?: { job_id: string; task: { text_type: string } };
      stage?: string;
    };
  }[];
};
type Selection = {
  preview: string;
  content_hash: string;
  selected_patches: number[];
  signals: unknown;
  unresolved: string[];
};
type Saved = {
  id: string;
  content: string;
  content_hash: string;
  call_id: string;
  chapter_id: string | null;
  payload: { selection: Selection; scope: { basis: { job_id: string } } };
  acceptances: unknown[];
};
export default function StudioRefinementPanel({
  state,
  onBusy,
  onChanged,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const [title, setTitle] = useState("");
  const [pasted, setPasted] = useState("");
  const [source, setSource] = useState<Source>();
  const [articleVersions, setArticleVersions] = useState<
    { id: string; status: string }[]
  >([]);
  const [textType, setTextType] = useState("essay");
  const [mode, setMode] = useState("preserve_style");
  const [goals, setGoals] = useState(
    "保留原意与作者措辞，修正影响阅读的具体问题。",
  );
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [protectStart, setProtectStart] = useState(0);
  const [protectEnd, setProtectEnd] = useState(0);
  const [job, setJob] = useState("");
  const [model, setModel] = useState("");
  const [models, setModels] = useState<Connection["models"]>([]);
  const [profile, setProfile] = useState("");
  const [evaluationBinding, setEvaluationBinding] = useState<BoundEvaluation>();
  const [stage, setStage] = useState("refinement_review");
  const [parent, setParent] = useState("");
  const [issues, setIssues] = useState<Issue[]>([]);
  const [selectedIssues, setSelectedIssues] = useState<string[]>([]);
  const [patches, setPatches] = useState<Patch[]>([]);
  const [selectedPatches, setSelectedPatches] = useState<number[]>([]);
  const [revisionCall, setRevisionCall] = useState("");
  const [selection, setSelection] = useState<Selection>();
  const [saved, setSaved] = useState<Saved>();
  const [meaningCall, setMeaningCall] = useState("");
  const [meaning, setMeaning] = useState<unknown>();
  const [prepared, setPrepared] = useState<{
    scope_hash: string;
    body: Record<string, unknown>;
  }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [consent, setConsent] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [note, setNote] = useState("");
  const [resolutions, setResolutions] = useState<Record<string, string>>({});
  const [history, setHistory] = useState<
    { id: string; state: string; skill_id: string }[]
  >([]);
  const [savedList, setSavedList] = useState<
    { id: string; created_at: string }[]
  >([]);
  const abort = useRef<AbortController | null>(null);
  const runKey = useRef(uid());
  const ids = useRef(new Map<string, string>());
  useEffect(() => {
    onBusy(busy || pasted.length > 0);
  }, [busy, pasted, onBusy]);
  function stableId(key: string) {
    let id = ids.current.get(key);
    if (!id) {
      id = uid();
      ids.current.set(key, id);
    }
    return id;
  }
  async function refresh() {
    const result = await api<{ calls: typeof history }>(`${base}/runtime`);
    setHistory(result.calls);
    setSavedList(await api(`${base}/refinement-candidates`));
  }
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      api<Connection>("/connection"),
      api<{ calls: typeof history }>(`${base}/runtime`),
      api<typeof savedList>(`${base}/refinement-candidates`),
    ])
      .then(([c, r, s]) => {
        if (!cancelled) {
          setModels(c.models);
          setModel(c.models[0]?.id ?? "");
          setHistory(r.calls);
          setSavedList(s);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
      abort.current?.abort();
    };
  }, [base]);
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
  async function load(documentId: string, versionId?: string) {
    const value = await api<Source>(
      `${base}/documents/${documentId}/source${versionId ? `?version_id=${encodeURIComponent(versionId)}` : ""}`,
    );
    const versions =
      value.document_kind === "article"
        ? await api<{ versions: { id: string; status: string }[] }>(
            `${base}/documents/${documentId}/article-versions`,
          )
        : { versions: [] };
    setArticleVersions(versions.versions);
    setSource(value);
    setEvaluationBinding(undefined);
    setStart(0);
    setEnd(Array.from(value.text).length);
    setProtectStart(0);
    setProtectEnd(0);
    setJob("");
    setPrepared(undefined);
    setSaved(undefined);
    setTextType(value.document_kind === "chapter" ? "novel" : "essay");
    setIssues([]);
    setPatches([]);
    setSelection(undefined);
    setParent("");
    setMeaningCall("");
    setMeaning(undefined);
    setStage("refinement_review");
    setSelectedIssues([]);
    setSelectedPatches([]);
    setRevisionCall("");
    setConfirmed(false);
    setResolutions({});
    setNote("");
    setNotice("");
  }
  async function restore(callId: string) {
    const result = await api<Result>(`${base}/runs/${callId}`);
    const scope = result.events.find(
      (e) => e.kind === "workflow_scope",
    )?.detail;
    if (!scope?.basis || !scope.stage)
      throw new Error("该运行不是精修工作流。");
    const jobBasis = await api<{
      payload: { document_id: string; source_version: string };
    }>(`${base}/refinement-jobs/${scope.basis.job_id}`);
    await load(jobBasis.payload.document_id, jobBasis.payload.source_version);
    setJob(scope.basis.job_id);
    setTextType(scope.basis.task.text_type);
    setParent(callId);
    setPrepared(undefined);
    setEvaluationBinding(undefined);
    if (!result.workflow_current) {
      setNotice("原始结果已保留，当前来源或授权已变化，不能直接使用。");
      return;
    }
    const proposal = result.proposal;
    if (proposal?.output.issues) {
      setIssues(proposal.output.issues);
      setSelectedIssues([]);
      setStage("refinement_revision");
    }
    if (proposal?.output.revision_candidate) {
      setPatches(proposal.output.revision_candidate.patches);
      setSelectedPatches([]);
      setRevisionCall(callId);
      setStage("meaning_review");
    }
    if (proposal?.output.meaning_review) {
      setMeaning({
        模型复核: proposal.output.meaning_review,
        变化信号: proposal.deterministic_signals,
      });
      setMeaningCall(callId);
    }
  }
  return (
    <div className="studio-panel">
      <h2>把已有文字，修得更像你</h2>
      <p>
        保留原件。先看诊断，再选择问题与补丁组，最后回读所选版本的原意和接缝。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <details>
        <summary>粘贴并保留原稿</summary>
        <fieldset disabled={busy}>
          <label>
            文章标题
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={200}
            />
          </label>
          <label>
            文章原稿
            <textarea
              value={pasted}
              onChange={(e) => setPasted(e.target.value)}
              rows={8}
              maxLength={200000}
            />
          </label>
          <button
            disabled={!title.trim() || !pasted.trim()}
            onClick={() =>
              void act(async () => {
                const documentId = stableId("import:" + title + ":" + pasted);
                await api(`${base}/articles`, "POST", {
                  document_id: documentId,
                  title,
                  content: pasted,
                });
                await onChanged();
                await load(documentId);
                setPasted("");
                setNotice("原稿已保存为独立文章。");
              })
            }
          >
            保存原稿并打开
          </button>
        </fieldset>
      </details>
      <label>
        选择已有文章或已接受章节
        <select
          disabled={busy}
          value={source?.document_id ?? ""}
          onChange={(e) => {
            if (e.target.value) void act(() => load(e.target.value));
          }}
        >
          <option value="">选择精修来源</option>
          {state.documents.map((d) => (
            <option key={d.id} value={d.id}>
              {d.title} ·{" "}
              {d.document_kind === "chapter" ? "小说章节" : "独立文章"}
            </option>
          ))}
        </select>
      </label>
      {source && (
        <fieldset disabled={busy}>
          <legend>固定精修任务</legend>
          {source.document_kind === "article" && (
            <label>
              文章来源版本
              <select
                value={source.version_id}
                onChange={(e) =>
                  void act(() => load(source.document_id, e.target.value))
                }
              >
                {articleVersions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {
                      (
                        {
                          original: "导入原稿",
                          refined: "已接受局部精修",
                          longform: "已接受整篇精修",
                        } as Record<string, string>
                      )[v.status]
                    }{" "}
                    · {v.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button onClick={() => void act(() => load(source.document_id))}>
            读取最新已接受版本
          </button>
          <pre className="studio-source">{source.text}</pre>
          <div className="studio-form-grid">
            <label>
              体裁
              <select
                value={textType}
                disabled={source.document_kind === "chapter"}
                onChange={(e) => {
                  setTextType(e.target.value);
                  setEvaluationBinding(undefined);
                  setPrepared(undefined);
                }}
              >
                <option value="novel">小说</option>
                <option value="essay">散文</option>
                <option value="commentary">评论</option>
                <option value="exposition">说明文</option>
              </select>
            </label>
            <label>
              模式
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="preserve_style">保留风格精修</option>
                <option value="proofread">校对</option>
                <option value="diagnose">仅诊断</option>
                <option value="suggest_only">仅建议</option>
              </select>
            </label>
            <label>
              选区开始
              <input
                type="number"
                min={0}
                value={start}
                onChange={(e) => setStart(Number(e.target.value))}
              />
            </label>
            <label>
              选区结束
              <input
                type="number"
                min={1}
                value={end}
                onChange={(e) => setEnd(Number(e.target.value))}
              />
            </label>
            <label>
              保护区开始
              <input
                type="number"
                min={0}
                value={protectStart}
                onChange={(e) => setProtectStart(Number(e.target.value))}
              />
            </label>
            <label>
              保护区结束（同开始表示无保护区）
              <input
                type="number"
                min={0}
                value={protectEnd}
                onChange={(e) => setProtectEnd(Number(e.target.value))}
              />
            </label>
          </div>
          <label>
            本次目标
            <textarea
              value={goals}
              onChange={(e) => setGoals(e.target.value)}
              maxLength={4000}
            />
          </label>
          <button
            disabled={!goals.trim()}
            onClick={() =>
              void act(async () => {
                const chars = Array.from(source.text);
                const spec = {
                  schema_version: "0.1.0",
                  document_id: source.document_id,
                  source_version: source.version_id,
                  source_revision: source.source_revision,
                  source_hash: source.source_hash,
                  text_type: textType,
                  scope: [
                    {
                      start,
                      end,
                      exact_quote: chars.slice(start, end).join(""),
                    },
                  ],
                  mode,
                  goals: [goals],
                  protected_spans:
                    protectEnd > protectStart
                      ? [
                          {
                            start: protectStart,
                            end: protectEnd,
                            exact_quote: chars
                              .slice(protectStart, protectEnd)
                              .join(""),
                            reason: "作者指定保留",
                          },
                        ]
                      : [],
                  length_policy: null,
                  connection_id: null,
                  skill_versions: [],
                  budget: {
                    max_input_tokens: defaultBudget.input_tokens,
                    max_output_tokens: defaultBudget.output_tokens,
                    max_rounds: 2,
                  },
                  external_search: "not_authorized",
                  external_detection: "not_authorized",
                };
                const jobId = stableId("job:" + JSON.stringify(spec));
                await command(`${base}/refinement-jobs`, {
                  ...spec,
                  job_id: jobId,
                });
                setJob(jobId);
                setStage("refinement_review");
                setEvaluationBinding(undefined);
                setParent("");
                setPrepared(undefined);
                setNotice("精修任务已固定。改范围时请重新建立任务。");
              })
            }
          >
            固定来源与精修范围
          </button>
        </fieldset>
      )}
      <fieldset disabled={busy}>
        <legend>精修模型实验</legend>
        <label>
          模型
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setPrepared(undefined);
              setProfile("");
            }}
            disabled={!!evaluationBinding}
          >
            <option value="">先连接模型</option>
            {model && !models.some((m) => m.id === model) && (
              <option value={model}>{model}（固定配置，连接待核对）</option>
            )}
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
            onChange={(e) => setConsent(e.target.checked)}
          />
          允许本作品精修实验，最多 6 次调用、300,000 输入预算
        </label>
        <button
          disabled={!consent || !model || !!evaluationBinding}
          onClick={() =>
            void act(async () => {
              const result = await api<{ profile_id: string }>(
                `${base}/experiments`,
                "POST",
                {
                  model,
                  task_types: [
                    "review",
                    "local_revision",
                    "article_review",
                    "article_local_revision",
                    "meaning_review",
                  ],
                  max_calls: 6,
                  max_input_tokens: 300000,
                  confirmed: true,
                },
              );
              setProfile(result.profile_id);
            })
          }
        >
          建立精修实验授权
        </button>
        <p>{profile ? "本作品精修已授权" : "尚无本次授权"}</p>
      </fieldset>
      {source && (
        <DefaultReleaseSelector
          base={base}
          textType={textType}
          disabled={busy || !!evaluationBinding}
          task={
            stage === "meaning_review"
              ? "meaning_review"
              : (textType === "novel" ? "" : "article_") +
                (stage === "refinement_review" ? "review" : "local_revision")
          }
          onSelect={async (release) =>
            act(async () => {
              const result = await api<{ profile_id: string }>(
                `${base}/experiments`,
                "POST",
                {
                  model: release.scope.model,
                  task_types: [release.scope.task_type],
                  release_id: release.id,
                  max_calls: 6,
                  max_input_tokens: 300000,
                  confirmed: true,
                },
              );
              setProfile(result.profile_id);
              setModel(release.scope.model);
              setPrepared(undefined);
              setNotice("已授权限定范围的默认配置，尚未派发。");
            })
          }
        />
      )}
      {source && (
        <StudioEvaluationBinding
          key={source.version_id + stage + textType}
          base={base}
          source={source}
          disabled={busy}
          value={evaluationBinding}
          task={
            stage === "meaning_review"
              ? "meaning_review"
              : (textType === "novel" ? "" : "article_") +
                (stage === "refinement_review" ? "review" : "local_revision")
          }
          onChange={(binding, fixedProfile, fixedModel) => {
            setEvaluationBinding(binding);
            setPrepared(undefined);
            runKey.current = uid();
            if (binding && fixedProfile && fixedModel) {
              setProfile(fixedProfile);
              setModel(fixedModel);
            }
          }}
        />
      )}
      {issues.map((issue) => (
        <label className="studio-issue" key={issue.code}>
          <input
            type="checkbox"
            checked={selectedIssues.includes(issue.code)}
            onChange={(e) => {
              setSelectedIssues(
                e.target.checked
                  ? [...selectedIssues, issue.code]
                  : selectedIssues.filter((c) => c !== issue.code),
              );
              setPrepared(undefined);
            }}
          />
          <span>
            <b>{issue.problem}</b>
            <blockquote>{issue.exact_quote}</blockquote>
            {issue.reader_effect}
          </span>
        </label>
      ))}
      {patches.map((patch, i) => (
        <label className="studio-issue" key={i}>
          <input
            type="checkbox"
            checked={selectedPatches.includes(i)}
            onChange={(e) => {
              setSelectedPatches(
                e.target.checked
                  ? [...selectedPatches, i]
                  : selectedPatches.filter((n) => n !== i),
              );
              setSelection(undefined);
              setSaved(undefined);
              setPrepared(undefined);
              setMeaningCall("");
            }}
          />
          <span>
            补丁 {i + 1} · 依赖组 {patch.accepted_issue_codes.join(" / ")}
            <del>{patch.exact_quote}</del>
            <ins>{patch.replacement}</ins>
          </span>
        </label>
      ))}
      {!!patches.length && (
        <button
          disabled={busy || !selectedPatches.length}
          onClick={() =>
            void act(async () => {
              setSelection(
                await command<Selection>(
                  `${base}/refinement-selection/${revisionCall}`,
                  { selected_patches: selectedPatches },
                ),
              );
              setParent(revisionCall);
              setStage("meaning_review");
              setNotice("已生成所选补丁预览。下一步复核这一版本的原意。");
            })
          }
        >
          预览所选补丁组
        </button>
      )}
      {selection && (
        <div className="studio-paper studio-preview">
          <h3>所选精修结果</h3>
          <pre>{selection.preview}</pre>
          <details>
            <summary>原意变化信号</summary>
            <pre>{JSON.stringify(selection.signals, null, 2)}</pre>
          </details>
          <button
            disabled={busy}
            onClick={() =>
              void act(async () => {
                const candidateId = stableId(
                  "candidate:" + revisionCall + ":" + selectedPatches.join(","),
                );
                await command(`${base}/refinement-candidates/${revisionCall}`, {
                  candidate_id: candidateId,
                  selected_patches: selectedPatches,
                });
                setSaved(
                  await api<Saved>(
                    `${base}/refinement-candidates/${candidateId}`,
                  ),
                );
                await refresh();
                await onChanged();
                setNotice("精修候选已持久保存，原稿保留。");
              })
            }
          >
            保存所选精修候选
          </button>
        </div>
      )}
      <div className="studio-review">
        <p>
          当前任务：{job || "未建立"} · 下一步：
          {
            {
              refinement_review: "诊断",
              refinement_revision: "局部修订",
              meaning_review: "原意复核",
            }[stage]
          }
        </p>
        <button
          disabled={
            busy ||
            !job ||
            !model ||
            (stage === "refinement_revision" && !selectedIssues.length) ||
            (stage === "meaning_review" && !selection)
          }
          onClick={() =>
            void act(async () => {
              const rules =
                stage === "refinement_review" && textType === "novel"
                  ? await api<{ current: { id: string } | null }>(
                      `${base}/writing-rules`,
                    )
                  : null;
              const body = {
                stage,
                model,
                job_id: job,
                ...(rules?.current
                  ? { writing_rules_id: rules.current.id }
                  : {}),
                budget: defaultBudget,
                parent_call_id: stage === "refinement_review" ? null : parent,
                selected_issue_codes:
                  stage === "refinement_revision" ? selectedIssues : [],
                selected_patches:
                  stage === "meaning_review" ? selectedPatches : [],
              };
              const result = await api<{ scope_hash: string }>(
                `${base}/runs/prepare`,
                "POST",
                body,
              );
              setPrepared({ scope_hash: result.scope_hash, body });
              runKey.current = uid();
              setNotice("运行已准备，尚未派发。");
            })
          }
        >
          准备当前步骤
        </button>
        <button
          disabled={busy || !prepared || !profile}
          onClick={() =>
            void act(async () => {
              if (!prepared) return;
              abort.current = new AbortController();
              let callId = "";
              try {
                await stream(
                  `${base}/runs/execute`,
                  abort.current.signal,
                  (e) => {
                    if (e.skill_call_id) callId = e.skill_call_id;
                    if (e.message) setNotice(e.message);
                  },
                  {
                    ...prepared.body,
                    scope_hash: prepared.scope_hash,
                    profile_id: profile,
                    request_key: runKey.current,
                    confirmed: true,
                    evaluation_binding: evaluationBinding,
                  },
                );
              } finally {
                await refresh();
                if (callId) await restore(callId);
              }
            })
          }
        >
          确认开始精修调用
        </button>
        <button disabled={!busy} onClick={() => abort.current?.abort()}>
          停止精修流
        </button>
      </div>
      {meaning != null && (
        <div className="studio-review">
          <h3>原意复核</h3>
          <pre>{JSON.stringify(meaning, null, 2)}</pre>
        </div>
      )}
      {saved && (
        <div className="studio-review">
          <h3>已保存精修版本</h3>
          <p>
            {saved.acceptances.length
              ? "作者已确认此独立精修结果"
              : "尚待作者接受"}
          </p>
          <pre>{saved.content}</pre>
          <button
            onClick={() =>
              exportText("精修候选-" + saved.id.slice(0, 8), saved.content)
            }
          >
            导出这一精修版本
          </button>
          <label>
            原意复核调用
            <input
              value={meaningCall}
              onChange={(e) => setMeaningCall(e.target.value)}
            />
          </label>
          <label>
            回读记录
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={4000}
            />
          </label>
          {saved.payload.selection.unresolved.map((item) => (
            <label key={item}>
              {item}
              <input
                value={resolutions[item] ?? ""}
                onChange={(e) =>
                  setResolutions({ ...resolutions, [item]: e.target.value })
                }
              />
            </label>
          ))}
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            我已回读所选补丁的原意、事实与接缝，确认接受这一版本
          </label>
          <button
            disabled={busy || !confirmed || !meaningCall || !note.trim()}
            onClick={() =>
              void act(async () => {
                const review = {
                  meaning_call_id: meaningCall,
                  reviewed_hash: saved.content_hash,
                  note,
                  resolutions,
                };
                const requestId = stableId(
                  "accept:" + saved.id + ":" + JSON.stringify(review),
                );
                if (saved.chapter_id) {
                  const chapter = await api<ChapterState>(
                    `${base}/chapters/${saved.chapter_id}`,
                  );
                  await command(
                    `${base}/chapters/${saved.chapter_id}/versions/${saved.id}/accept`,
                    {
                      base_revision: chapter.acceptance.base_revision,
                      expected_current_version:
                        chapter.acceptance.current_version,
                      candidate_hash: saved.content_hash,
                      review: {
                        ...review,
                        decision: "approved",
                        reviewer: "author",
                        meaning_checked: true,
                        seams_checked: true,
                      },
                      request_id: requestId,
                      author_confirmed: true,
                    },
                  );
                } else
                  await command(
                    `${base}/refinement-candidates/${saved.id}/accept`,
                    {
                      ...review,
                      request_id: requestId,
                      author_confirmed: true,
                    },
                  );
                setSaved(
                  await api(`${base}/refinement-candidates/${saved.id}`),
                );
                setConfirmed(false);
                await onChanged();
                setNotice(
                  "作者接受已记录，原稿仍完整保留。点击“读取最新已接受版本”可开始下一轮精修。",
                );
              })
            }
          >
            接受所选精修版本
          </button>
        </div>
      )}
      <details>
        <summary>恢复精修记录</summary>
        {savedList.map((s) => (
          <button
            disabled={busy}
            key={s.id}
            onClick={() =>
              void act(async () => {
                const value = await api<Saved>(
                  `${base}/refinement-candidates/${s.id}`,
                );
                setSaved(value);
                setJob(value.payload.scope.basis.job_id);
                setConfirmed(false);
                setNotice("已读取持久精修候选，接受前仍需当前原意复核。");
              })
            }
          >
            精修版本 · {s.created_at}
          </button>
        ))}
        {history.map((call) => (
          <button
            disabled={busy}
            key={call.id}
            onClick={() => void act(() => restore(call.id))}
          >
            {call.skill_id} · {call.state} · {call.id.slice(0, 8)}
          </button>
        ))}
      </details>
    </div>
  );
}
