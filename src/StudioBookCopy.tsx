import { useEffect, useRef, useState } from "react";
import { api, exportText, stream, type Connection } from "./api";
import { defaultBudget, studioBase, uid, type StudioState } from "./studio";
import { useCompositionGuard } from "./ime";
import PlainError from "./PlainError";

type Kind = "title" | "synopsis";
type CopyTask = {
  kind: Kind;
  story_brief: string;
  emotion: string;
  style: "auto" | "crisis" | "relationship" | "mystery";
  narrative_person: "first" | "third";
  max_characters: number;
  count: number;
  chapter_ids: string[];
  rules_version_id: string | null;
};
type Evidence = {
  source_id: string;
  start: number;
  end: number;
  quote: string;
};
type Candidate = {
  id: string;
  content: string;
  conflict: string;
  emotion: string;
  rationale: string;
  narrative_person: "first" | "third";
  evidence: Evidence[];
  questions: string[];
};
type Source = { id: string; kind: string; text: string; version: string };
type Basis = {
  basis_hash: string;
  inputs: { task: CopyTask; sources: Source[] };
};
type Version = {
  id: string;
  kind: Kind;
  origin: string;
  candidate: Candidate;
  basis: Basis;
  basis_current: boolean;
  quantity_findings: { expression: string; reason: string }[];
  request: { call_id: string | null };
};
type Listing = {
  total: number;
  offset: number;
  items: Version[];
  heads: Record<Kind, { revision: number; version_id: string | null }>;
  selected: Record<Kind, Version | null>;
};
type Run = {
  call: { id: string };
  workflow_current: boolean;
  copy_basis?: Basis;
  proposal?: {
    output: { candidates: Candidate[]; missing_information: string[] };
    deterministic_signals: Record<
      string,
      { expression: string; reason: string }[]
    >;
  };
};
const initial: CopyTask = {
  kind: "title",
  story_brief: "",
  emotion: "牵挂与期待",
  style: "auto",
  narrative_person: "third",
  max_characters: 40,
  count: 5,
  chapter_ids: [],
  rules_version_id: null,
};
const originLabels: Record<string, string> = {
  author: "作者手写",
  model: "AI 建议稿",
  author_edited_model: "作者修改的 AI 建议稿",
};

export default function StudioBookCopy({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
}) {
  const base = studioBase(state.project);
  const [task, setTask] = useState<CopyTask>(initial);
  const [listing, setListing] = useState<Listing>();
  const [models, setModels] = useState<Connection["models"]>([]);
  const [model, setModel] = useState("");
  const [ruleVersion, setRuleVersion] = useState<{
    id: string;
    revision: number;
    person: "first" | "third";
  }>();
  const [profile, setProfile] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [prepared, setPrepared] = useState<{
    scope_hash: string;
    body: Record<string, unknown>;
  }>();
  const [basis, setBasis] = useState<Basis>();
  const [result, setResult] = useState<Run>();
  const [restoreId, setRestoreId] = useState("");
  const [draft, setDraft] = useState<Candidate>();
  const [draftOrigin, setDraftOrigin] = useState<{
    parent_id: string | null;
    call_id: string | null;
  }>({ parent_id: null, call_id: null });
  const [dirty, setDirty] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [note, setNote] = useState("");
  const pendingSave = useRef<
    | {
        request_id: string;
        task: CopyTask;
        basis_hash: string;
        candidate: Candidate;
        parent_id: string | null;
        call_id: string | null;
      }
    | undefined
  >(undefined);
  const pendingSelect = useRef<
    { key: string; request: Record<string, unknown> } | undefined
  >(undefined);
  const abort = useRef<AbortController | null>(null);
  const runKey = useRef(uid());
  const ime = useCompositionGuard();
  const locked = busy || ime.composing;
  useEffect(() => {
    let active = true;
    void Promise.all([
      api<Listing>(`${base}/book-copy`),
      api<Connection>("/connection"),
      api<{
        current: {
          id: string;
          revision: number;
          profile: { narrative_person: "first" | "third" };
        } | null;
      }>(`${base}/writing-rules`),
    ])
      .then(([items, connection, rules]) => {
        if (!active) return;
        setListing(items);
        setModels(connection.models);
        setModel(connection.models[0]?.id ?? "");
        if (rules.current)
          setRuleVersion({
            id: rules.current.id,
            revision: rules.current.revision,
            person: rules.current.profile.narrative_person,
          });
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
      abort.current?.abort();
    };
  }, [base]);
  useEffect(() => {
    onBusy(busy || dirty || ime.composing);
    return () => onBusy(false);
  }, [busy, dirty, ime.composing, onBusy]);
  function editTask(change: Partial<CopyTask>) {
    setTask({ ...task, ...change });
    setPrepared(undefined);
    setBasis(undefined);
    setDraft(undefined);
    setResult(undefined);
    setDirty(true);
    pendingSave.current = undefined;
  }
  function editDraft(change: Partial<Candidate>) {
    if (draft) setDraft({ ...draft, ...change });
    setDirty(true);
    pendingSave.current = undefined;
  }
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
  async function refresh(offset = listing?.offset ?? 0) {
    setListing(await api<Listing>(`${base}/book-copy?offset=${offset}`));
  }
  async function restore(id: string) {
    const value = await api<Run>(`${base}/runs/${id}`);
    if (!value.copy_basis)
      throw new Error("这次运行没有书名简介的固定故事依据。");
    setResult(value);
    setBasis(value.copy_basis);
    setTask(value.copy_basis.inputs.task);
    setRestoreId(id);
    setDraft(undefined);
    setDirty(false);
    setPrepared(undefined);
  }
  async function select(version: Version | null, kind: Kind) {
    if (!listing || !confirmed || !note.trim()) return;
    const key = JSON.stringify([
      kind,
      version?.id,
      listing.heads[kind].revision,
      note,
    ]);
    const packet =
      pendingSelect.current?.key === key
        ? pendingSelect.current.request
        : {
            request_id: uid(),
            expected_revision: listing.heads[kind].revision,
            version_id: version?.id ?? null,
            review_note: note,
            confirmed: true,
          };
    pendingSelect.current = { key, request: packet };
    await api(`${base}/book-copy/selection/${kind}`, "POST", packet);
    pendingSelect.current = undefined;
    setConfirmed(false);
    await refresh();
    setNotice(
      version
        ? "已选用这份文案，正文和正式规划保持原版本。"
        : "已撤回选用，文案历史保留。",
    );
  }
  const label = task.kind === "title" ? "书名" : "简介";
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h2>书名与简介</h2>
      <p>
        从故事本身寻找矛盾和情绪。先核对材料，再生成或手写；选用文案不会重写正文。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      {dirty && <p>有未保存输入。保存文案候选或放弃本次输入后可切换页面。</p>}
      {listing && (
        <div>
          <h3>当前选用</h3>
          {(["title", "synopsis"] as Kind[]).map((kind) => {
            const selected = listing.selected[kind];
            return (
              <article key={kind}>
                <h4>{kind === "title" ? "书名" : "简介"}</h4>
                <p style={{ whiteSpace: "pre-wrap" }}>
                  {selected?.candidate.content ?? "尚未选用"}
                </p>
                {selected && !selected.basis_current && (
                  <p role="alert">
                    故事依据已经变化，请核对这份文案的承诺；原文案保留。
                  </p>
                )}
                <button
                  disabled={
                    locked || dirty || !selected || !confirmed || !note.trim()
                  }
                  onClick={() => void act(() => select(null, kind))}
                >
                  撤回这份{kind === "title" ? "书名" : "简介"}的选用
                </button>
              </article>
            );
          })}
        </div>
      )}
      <fieldset disabled={busy}>
        <legend>故事与写法</legend>
        <label>
          文案类型
          <select
            value={task.kind}
            disabled={locked}
            onChange={(e) => {
              const kind = e.target.value as Kind;
              editTask({ kind, max_characters: kind === "title" ? 40 : 300 });
              setProfile("");
            }}
          >
            <option value="title">书名</option>
            <option value="synopsis">简介</option>
          </select>
        </label>
        <label>
          自己的故事构想或核心矛盾
          <textarea
            value={task.story_brief}
            placeholder="例如：女儿想离乡追梦，母亲希望她留下。一次共同旅行，让她们重新理解彼此。"
            maxLength={2000}
            onChange={(e) => editTask({ story_brief: e.target.value })}
          />
        </label>
        <p>
          已采用的规划会自动作为“计划承诺”加入。也可选择最多三个已有正文的章节，不要求先生成大纲。
        </p>
        {state.chapters.map((chapter) => (
          <label key={chapter.id}>
            <input
              type="checkbox"
              disabled={
                locked ||
                (!task.chapter_ids.includes(chapter.id) &&
                  task.chapter_ids.length >= 3)
              }
              checked={task.chapter_ids.includes(chapter.id)}
              onChange={(e) =>
                editTask({
                  chapter_ids: e.target.checked
                    ? [...task.chapter_ids, chapter.id]
                    : task.chapter_ids.filter((id) => id !== chapter.id),
                })
              }
            />
            {chapter.title}
          </label>
        ))}
        <label>
          希望引起的情绪
          <input
            value={task.emotion}
            maxLength={500}
            onChange={(e) => editTask({ emotion: e.target.value })}
          />
        </label>
        {task.kind === "synopsis" && (
          <label>
            简介写法
            <select
              value={task.style}
              disabled={locked}
              onChange={(e) =>
                editTask({ style: e.target.value as CopyTask["style"] })
              }
            >
              <option value="auto">按故事选择</option>
              <option value="crisis">危机与破局</option>
              <option value="relationship">人物关系冲突</option>
              <option value="mystery">悬疑问题</option>
            </select>
          </label>
        )}
        <label>
          作品人称
          <select
            value={task.narrative_person}
            disabled={locked}
            onChange={(e) =>
              editTask({
                narrative_person: e.target
                  .value as CopyTask["narrative_person"],
              })
            }
          >
            <option value="third">第三人称</option>
            <option value="first">第一人称</option>
          </select>
        </label>
        <details>
          <summary>更多生成设置（可以保持默认）</summary>
          <label>
            文案长度上限（含标点和空白）
            <input
              type="number"
              min={10}
              max={task.kind === "title" ? 100 : 2000}
              value={task.max_characters}
              onChange={(e) =>
                editTask({ max_characters: Number(e.target.value) })
              }
            />
          </label>
          <label>
            候选数量
            <input
              type="number"
              min={1}
              max={10}
              value={task.count}
              onChange={(e) => editTask({ count: Number(e.target.value) })}
            />
          </label>
          {ruleVersion && (
            <label>
              <input
                type="checkbox"
                disabled={locked}
                checked={task.rules_version_id === ruleVersion.id}
                onChange={(e) =>
                  editTask({
                    rules_version_id: e.target.checked ? ruleVersion.id : null,
                    ...(e.target.checked
                      ? { narrative_person: ruleVersion.person }
                      : {}),
                  })
                }
              />
              使用作品规则版本 {ruleVersion.revision}
            </label>
          )}
        </details>
        <details>
          <summary>查看参考的故事资料（可选）</summary>
          <button
            disabled={locked}
            onClick={() =>
              void act(async () => {
                const value = await api<Basis>(
                  `${base}/book-copy/basis`,
                  "POST",
                  task,
                );
                setBasis(value);
                setNotice("已整理参考资料，可以自己写，也可以请 AI 生成。");
              })
            }
          >
            读取参考资料
          </button>
        </details>
      </fieldset>
      {basis && (
        <details>
          <summary>本次故事依据</summary>
          {basis.inputs.sources.map((source) => (
            <article key={source.id}>
              <h4>
                {source.kind === "plan_promise"
                  ? "已采用规划（尚不代表正文发生）"
                  : source.kind === "accepted_prose"
                    ? "已接受正文"
                    : "作者构想"}
              </h4>
              <p
                style={{
                  whiteSpace: "pre-wrap",
                  maxHeight: 240,
                  overflow: "auto",
                }}
              >
                {source.text}
              </p>
            </article>
          ))}
        </details>
      )}
      <details>
        <summary>让 AI 帮我写{label}</summary>
        <label>
          使用哪个 AI
          <select
            value={model}
            disabled={locked}
            onChange={(e) => {
              setModel(e.target.value);
              setPrepared(undefined);
              setProfile("");
            }}
          >
            <option value="">请先到首页“AI 设置”连接服务</option>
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
            onChange={(e) => {
              setConsent(e.target.checked);
              if (!e.target.checked) setPrepared(undefined);
            }}
          />
          同意将本次故事资料发给所选 AI。最多生成两次，累计输入不超过 100,000 个
          AI 计费单位（不是字数），费用以服务商账单为准。
        </label>
        <button
          disabled={locked || !consent || !model}
          onClick={() =>
            void act(async () => {
              if (!profile) {
                const p = await api<{ profile_id: string }>(
                  `${base}/experiments`,
                  "POST",
                  {
                    model,
                    task_types: [task.kind + "_generate"],
                    max_calls: 2,
                    max_input_tokens: 100000,
                    confirmed: true,
                  },
                );
                setProfile(p.profile_id);
              }
              const body = {
                stage: "book_copy",
                copy_task: task,
                model,
                budget: defaultBudget,
              };
              const value = await api<{
                scope_hash: string;
                scope: { basis: Basis };
              }>(`${base}/runs/prepare`, "POST", body);
              setPrepared({ scope_hash: value.scope_hash, body });
              setBasis(value.scope.basis);
              runKey.current = uid();
              setNotice(
                "已准备好。展开参考资料检查内容，确认后点“确认开始生成”；目前尚未调用 AI。",
              );
            })
          }
        >
          准备好，查看要发送的内容
        </button>
        <button
          disabled={locked || !prepared || !profile || !consent}
          onClick={() =>
            void act(async () => {
              if (!prepared) return;
              abort.current = new AbortController();
              let callId = "";
              try {
                await stream(
                  `${base}/runs/execute`,
                  abort.current.signal,
                  (event) => {
                    if (event.skill_call_id) {
                      callId = event.skill_call_id;
                      setRestoreId(callId);
                    }
                    if (event.message) setNotice(event.message);
                  },
                  {
                    ...prepared.body,
                    profile_id: profile,
                    scope_hash: prepared.scope_hash,
                    request_key: runKey.current,
                    confirmed: true,
                  },
                );
              } finally {
                if (callId) await restore(callId);
              }
            })
          }
        >
          确认开始生成
        </button>
        <button disabled={!busy} onClick={() => abort.current?.abort()}>
          停止生成
        </button>
        <details>
          <summary>找回中断的生成（可选）</summary>
          <label>
            生成记录编号
            <input
              value={restoreId}
              disabled={locked}
              onChange={(e) => setRestoreId(e.target.value)}
            />
          </label>
          <button
            disabled={locked || dirty || !restoreId}
            onClick={() => void act(() => restore(restoreId))}
          >
            读取已保存运行
          </button>
        </details>
        {profile && (
          <details>
            <summary>本轮两次额度用完了？</summary>
            <p>要再生成一轮，请重新确认资料发送和费用，再准备本轮输入。</p>
            <button
              disabled={locked}
              onClick={() => {
                setProfile("");
                setPrepared(undefined);
                setConsent(false);
              }}
            >
              开始新一轮，重新确认
            </button>
          </details>
        )}
      </details>
      {result?.proposal && (
        <div>
          <h3>候选比较</h3>
          {!result.workflow_current && (
            <p role="alert">
              生成依据已变化或授权不可用，结果可回看；重新准备后才能保存选用。
            </p>
          )}
          {result.proposal.output.missing_information.map((s, i) => (
            <p key={i}>材料缺口：{s}</p>
          ))}
          {result.proposal.output.candidates.map((c) => (
            <article key={c.id}>
              <h4>{c.content}</h4>
              <p>矛盾：{c.conflict}</p>
              <p>情绪：{c.emotion}</p>
              <p>依据说明：{c.rationale}</p>
              {c.questions.map((q, i) => (
                <p key={i}>待判断：{q}</p>
              ))}
              {(result.proposal?.deterministic_signals?.[c.id] ?? []).map(
                (f, i) => (
                  <p role="alert" key={i}>
                    {f.expression}：{f.reason}
                  </p>
                ),
              )}
              <button
                disabled={locked || dirty || !result.workflow_current}
                onClick={() => {
                  setDraft(c);
                  setDraftOrigin({ parent_id: null, call_id: result.call.id });
                  setDirty(true);
                  pendingSave.current = undefined;
                }}
              >
                编辑这份候选
              </button>
            </article>
          ))}
        </div>
      )}
      <button
        disabled={locked || !task.story_brief.trim()}
        onClick={() =>
          void act(async () => {
            const currentBasis =
              basis ??
              (await api<Basis>(`${base}/book-copy/basis`, "POST", task));
            setBasis(currentBasis);
            const source = currentBasis.inputs.sources.find(
              (s) => s.id === "author-brief",
            );
            if (!source) return;
            setDraft({
              id: "author_" + uid(),
              content: "",
              conflict: "",
              emotion: task.emotion,
              rationale: "",
              narrative_person: task.narrative_person,
              evidence: [
                {
                  source_id: source.id,
                  start: 0,
                  end: Array.from(source.text).length,
                  quote: source.text,
                },
              ],
              questions: [],
            });
            setDraftOrigin({ parent_id: null, call_id: null });
            setDirty(true);
            pendingSave.current = undefined;
          })
        }
      >
        自己写{label}
      </button>
      {draft && basis && (
        <fieldset disabled={busy}>
          <legend>编辑{label}候选</legend>
          <label>
            文案
            <textarea
              value={draft.content}
              maxLength={2000}
              onChange={(e) => editDraft({ content: e.target.value })}
            />
          </label>
          <label>
            核心矛盾
            <input
              value={draft.conflict}
              onChange={(e) => editDraft({ conflict: e.target.value })}
              maxLength={4000}
            />
          </label>
          <label>
            期望情绪
            <input
              value={draft.emotion}
              onChange={(e) => editDraft({ emotion: e.target.value })}
              maxLength={4000}
            />
          </label>
          <label>
            与故事依据的对应说明
            <textarea
              value={draft.rationale}
              onChange={(e) => editDraft({ rationale: e.target.value })}
              maxLength={4000}
            />
          </label>
          <h4>所引故事材料</h4>
          {draft.evidence.map((e, i) => (
            <blockquote key={i}>
              {e.quote}
              <small>
                （
                {basis.inputs.sources.find((s) => s.id === e.source_id)
                  ?.kind === "plan_promise"
                  ? "规划承诺"
                  : "故事材料"}
                ）
              </small>
            </blockquote>
          ))}
          <button
            disabled={
              locked ||
              !draft.content.trim() ||
              !draft.conflict.trim() ||
              !draft.emotion.trim() ||
              !draft.rationale.trim()
            }
            onClick={() =>
              void act(async () => {
                const packet = pendingSave.current ?? {
                  request_id: uid(),
                  task: basis.inputs.task,
                  basis_hash: basis.basis_hash,
                  candidate: draft,
                  ...draftOrigin,
                };
                pendingSave.current = packet;
                const value = await api<Version>(
                  `${base}/book-copy`,
                  "POST",
                  packet,
                );
                setDraftOrigin({
                  parent_id: value.id,
                  call_id: value.request.call_id,
                });
                pendingSave.current = undefined;
                setDirty(false);
                setNotice("已保存文案候选，尚未选用。");
                await refresh(0);
              })
            }
          >
            另存文案候选
          </button>
        </fieldset>
      )}
      <button
        disabled={locked || !dirty}
        onClick={() => {
          setDraft(undefined);
          setDirty(false);
          setTask(initial);
          setBasis(undefined);
          setPrepared(undefined);
          setResult(undefined);
          pendingSave.current = undefined;
          setNotice("本次未保存输入已放弃，已保存的候选和运行仍在历史中。");
        }}
      >
        放弃本次未保存输入
      </button>
      <h3>保存历史与选用</h3>
      <label>
        选用／撤回说明
        <input
          value={note}
          disabled={locked}
          onChange={(e) => {
            setNote(e.target.value);
            setConfirmed(false);
          }}
          maxLength={4000}
        />
      </label>
      <label>
        <input
          type="checkbox"
          disabled={locked}
          checked={confirmed}
          onChange={(e) => setConfirmed(e.target.checked)}
        />
        我已核对矛盾、情绪与故事依据，确认本次选用或撤回
      </label>
      <button disabled={locked} onClick={() => void act(() => refresh())}>
        刷新文案历史
      </button>
      {listing?.items.map((v) => (
        <article key={v.id}>
          <h4>
            {v.kind === "title" ? "书名" : "简介"} ·{" "}
            {originLabels[v.origin] ?? "已保存"}
          </h4>
          <p style={{ whiteSpace: "pre-wrap" }}>{v.candidate.content}</p>
          <p>
            {v.candidate.conflict}；{v.candidate.emotion}
          </p>
          {!v.basis_current && <p role="alert">依据已变化，需重新核对。</p>}
          {v.quantity_findings.map((f, i) => (
            <p role="alert" key={i}>
              {f.expression}：{f.reason}
            </p>
          ))}
          <details>
            <summary>查看所引依据</summary>
            {v.candidate.evidence.map((e, i) => (
              <blockquote key={i}>{e.quote}</blockquote>
            ))}
          </details>
          <button
            disabled={locked || dirty || !v.basis_current}
            onClick={() => {
              setTask(v.basis.inputs.task);
              setBasis(v.basis);
              setDraft(v.candidate);
              setDraftOrigin({ parent_id: v.id, call_id: v.request.call_id });
              setDirty(true);
              pendingSave.current = undefined;
            }}
          >
            载入并修改
          </button>
          <button
            disabled={
              locked ||
              dirty ||
              !confirmed ||
              !note.trim() ||
              !v.basis_current ||
              !!v.quantity_findings.length
            }
            onClick={() => void act(() => select(v, v.kind))}
          >
            选用这份{v.kind === "title" ? "书名" : "简介"}
          </button>
          <button
            disabled={locked}
            onClick={() =>
              void act(async () => {
                await exportText(
                  `墨境-${v.kind === "title" ? "书名" : "简介"}.txt`,
                  v.candidate.content,
                );
              })
            }
          >
            导出文案
          </button>
        </article>
      ))}
      {listing && (
        <div>
          <button
            disabled={locked || dirty || listing.offset === 0}
            onClick={() =>
              void act(() => refresh(Math.max(0, listing.offset - 20)))
            }
          >
            上一页文案
          </button>
          <span>共 {listing.total} 份</span>
          <button
            disabled={locked || dirty || listing.offset + 20 >= listing.total}
            onClick={() => void act(() => refresh(listing.offset + 20))}
          >
            下一页文案
          </button>
        </div>
      )}
    </section>
  );
}
