import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, stream, type Connection } from "./api";
import { defaultBudget, uid } from "./studio";

export type ResearchSelection = {
  snapshot_id: string;
  chapter_id: string;
  start: number;
  end: number;
  ranges?: { chapter_id: string; start: number; end: number }[];
  outline_reference?: {
    job_id: string;
    checkpoint_id: string;
    node_ids: string[];
  };
};
type Case = {
  id: string;
  observation: string;
  interpretation: string;
  mechanism: string;
  applicable_context: string[];
  genre_scope: string[];
  counterexample: string;
  unknowns: string[];
  evidence: {
    chapter_id: string;
    start: number;
    end: number;
    exact_quote: string;
  }[];
};
type Result = {
  call: { id: string; state: string };
  workflow_current: boolean;
  research_source?: { snapshot_id: string; question: string };
  proposal?: { output: { cases: Case[] } };
};
type Release = {
  id: string;
  active: boolean;
  inactive_reason: string | null;
  cases: Case[];
  content_hash: string;
};
type Listing = { total: number; offset: number; items: Release[] };
type Runtime = {
  calls: { id: string; skill_id: string; state: string }[];
  experiments: {
    id: string;
    active: number;
    configuration: { models: string[]; task_types: string[] };
  }[];
};

export default function StudioResearchCases({
  base,
  selection,
  disabled,
  onBusy,
  refreshKey = 0,
}: {
  base: string;
  refreshKey?: number;
  selection: ResearchSelection | null;
  disabled: boolean;
  onBusy: (v: boolean) => void;
}) {
  const [models, setModels] = useState<Connection["models"]>([]);
  const [model, setModel] = useState("");
  const [profile, setProfile] = useState("");
  const [runtime, setRuntime] = useState<Runtime>();
  const [question, setQuestion] = useState(
    "分析人物行动怎样改变冲突或关系，并保留适用条件和反例。",
  );
  const [budget, setBudget] = useState(defaultBudget);
  const [consent, setConsent] = useState("");
  const [prepared, setPrepared] = useState<{
    key: string;
    scope_hash: string;
    estimated: number;
  }>();
  const [result, setResult] = useState<Result>();
  const [restoreId, setRestoreId] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [list, setList] = useState<Listing>({ total: 0, offset: 0, items: [] });
  const [withdrawId, setWithdrawId] = useState("");
  const [reason, setReason] = useState("");
  const [withdrawConsent, setWithdrawConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const abort = useRef<AbortController | null>(null);
  const runKey = useRef(uid());
  const requests = useRef(new Map<string, string>());
  function requestId(payload: unknown) {
    const key = JSON.stringify(payload);
    let id = requests.current.get(key);
    if (!id) {
      id = uid();
      requests.current.set(key, id);
    }
    return id;
  }
  useEffect(() => {
    let stopped = false;
    void Promise.all([
      api<Connection>("/connection"),
      api<Runtime>(`${base}/runtime`),
      api<Listing>(`${base}/research-cases`),
    ])
      .then(([connection, rt, ls]) => {
        if (!stopped) {
          setModels(connection.models);
          setModel(connection.models[0]?.id ?? "");
          setRuntime(rt);
          setList(ls);
        }
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
      abort.current?.abort();
    };
  }, [base]);
  useEffect(() => {
    if (!refreshKey) return;
    let stopped = false;
    void api<Listing>(`${base}/research-cases`)
      .then((value) => {
        if (!stopped) setList(value);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [base, refreshKey]);
  async function act(fn: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  async function refresh(offset = 0) {
    setList(await api<Listing>(`${base}/research-cases?offset=${offset}`));
    setRuntime(await api<Runtime>(`${base}/runtime`));
  }
  async function restore(id: string) {
    setResult(await api<Result>(`${base}/runs/${id}`));
    setRestoreId(id);
    setSelected([]);
    setConfirmed(false);
  }
  const body = {
    stage: "research",
    model,
    budget,
    research_task: selection
      ? {
          snapshot_id: selection.snapshot_id,
          question,
          ranges: selection.ranges ?? [
            {
              chapter_id: selection.chapter_id,
              start: selection.start,
              end: selection.end,
            },
          ],
          ...(selection.outline_reference
            ? { outline_reference: selection.outline_reference }
            : {}),
        }
      : null,
  };
  const key = JSON.stringify(body);
  const authKey = JSON.stringify({ model, input: budget.input_tokens });
  const cases = result?.proposal?.output.cases ?? [];
  function card(c: Case) {
    return (
      <>
        <p>观察：{c.observation}</p>
        <p>推测：{c.interpretation}</p>
        <p>方法：{c.mechanism}</p>
        <p>适用情境：{c.applicable_context.join("；")}</p>
        <p>题材范围：{c.genre_scope.join("；")}</p>
        <p>反例：{c.counterexample}</p>
        {c.unknowns.map((u, i) => (
          <p key={i}>待核对：{u}</p>
        ))}
        {c.evidence.map((e, i) => (
          <blockquote key={i}>
            {e.exact_quote}
            <p>
              章节 {e.chapter_id} · 字符 {e.start}–{e.end}
            </p>
          </blockquote>
        ))}
      </>
    );
  }
  return (
    <details>
      <summary>研究选段与案例库</summary>
      <p>
        先在上方读取资料原文。分析只使用当前显示的原文范围；作者回读后可将所选观察保存为案例版本。案例不能替代故事事实，也不代表已证明的阅读效果。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || disabled}>
        <legend>选段分析</legend>
        <p>
          {selection
            ? `当前选段：章节 ${selection.chapter_id}，字符 ${selection.start}–${selection.end}`
            : "尚未选定资料原文。"}
        </p>
        <label>
          研究问题
          <textarea
            value={question}
            maxLength={4000}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </label>
        <label>
          研究模型
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setProfile("");
            }}
          >
            <option value="">选择已连接模型</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id}
              </option>
            ))}
          </select>
        </label>
        <label>
          单次研究输入预算
          <input
            type="number"
            min={1000}
            max={500000}
            value={budget.input_tokens}
            onChange={(e) => {
              const input = Number(e.target.value);
              setBudget({
                ...budget,
                input_tokens: input,
                window_tokens: input + 14000,
              });
            }}
          />
        </label>
        <label>
          <input
            type="checkbox"
            disabled={!model}
            checked={consent === authKey}
            onChange={(e) => setConsent(e.target.checked ? authKey : "")}
          />
          允许本作品研究实验，最多两次调用，总输入预算 {budget.input_tokens * 2}
        </label>
        <button
          disabled={!model || consent !== authKey}
          onClick={() =>
            void act(async () => {
              const v = await api<{ profile_id: string }>(
                `${base}/experiments`,
                "POST",
                {
                  model,
                  task_types: ["corpus_research"],
                  max_calls: 2,
                  max_input_tokens: budget.input_tokens * 2,
                  confirmed: true,
                },
              );
              setProfile(v.profile_id);
              await refresh();
              setNotice("研究实验授权已保存，尚未调用模型。");
            })
          }
        >
          授权选段研究实验
        </button>
        <label>
          研究实验授权
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            <option value="">选择研究授权</option>
            {runtime?.experiments
              .filter(
                (p) =>
                  p.active &&
                  p.configuration.models.includes(model) &&
                  p.configuration.task_types.includes("corpus_research"),
              )
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.id.slice(0, 8)}
                </option>
              ))}
          </select>
        </label>
        <button
          disabled={!selection || !model || !question.trim()}
          onClick={() =>
            void act(async () => {
              const v = await api<{
                scope_hash: string;
                scope: { estimated_input_tokens: number };
              }>(`${base}/runs/prepare`, "POST", body);
              setPrepared({
                key,
                scope_hash: v.scope_hash,
                estimated: v.scope.estimated_input_tokens,
              });
              setResult(undefined);
              setSelected([]);
              setConfirmed(false);
              runKey.current = uid();
              setNotice("选段与来源权限已核对，尚未派发。");
            })
          }
        >
          准备选段研究
        </button>
        {prepared?.key === key && (
          <p>
            保守估算输入 {prepared.estimated}，已固定所选原件副本与原文范围。
          </p>
        )}
        <button
          disabled={!profile || prepared?.key !== key}
          onClick={() =>
            void act(async () => {
              if (!prepared) return;
              abort.current = new AbortController();
              let call = "";
              try {
                await stream(
                  `${base}/runs/execute`,
                  abort.current.signal,
                  (e) => {
                    if (e.skill_call_id) {
                      call = e.skill_call_id;
                      setRestoreId(call);
                    }
                    if (e.message) setNotice(e.message);
                  },
                  {
                    ...body,
                    profile_id: profile,
                    scope_hash: prepared.scope_hash,
                    request_key: runKey.current,
                    confirmed: true,
                  },
                );
              } finally {
                if (call) await restore(call);
                await refresh();
              }
            })
          }
        >
          确认开始选段分析
        </button>
      </fieldset>
      <button disabled={!busy} onClick={() => abort.current?.abort()}>
        停止选段分析
      </button>
      <fieldset disabled={busy || disabled}>
        <legend>恢复与回读案例</legend>
        {result?.research_source && (
          <p>
            结果来源原件副本：{result.research_source.snapshot_id.slice(0, 8)}
            ；研究问题：{result.research_source.question}
          </p>
        )}
        <label>
          研究调用记录
          <select
            value={restoreId}
            onChange={(e) => setRestoreId(e.target.value)}
          >
            <option value="">选择研究记录</option>
            {runtime?.calls
              .filter((c) => c.skill_id === "corpus-research")
              .map((c) => (
                <option key={c.id} value={c.id}>
                  {c.id.slice(0, 8)} · {c.state}
                </option>
              ))}
          </select>
        </label>
        <button onClick={() => void act(() => refresh(list.offset))}>
          刷新研究记录与案例库
        </button>
        <button
          disabled={!restoreId}
          onClick={() => void act(() => restore(restoreId))}
        >
          恢复研究结果
        </button>
        {result && (
          <p>
            运行状态：{result.call.state}；
            {result.workflow_current
              ? "当前来源和授权仍有效"
              : "当前来源或授权不可用，不能接受新案例"}
            。
          </p>
        )}
        {cases.map((c) => (
          <div className="studio-card" key={c.id}>
            <label>
              <input
                type="checkbox"
                checked={selected.includes(c.id)}
                onChange={(e) => {
                  setSelected(
                    e.target.checked
                      ? [...selected, c.id]
                      : selected.filter((v) => v !== c.id),
                  );
                  setConfirmed(false);
                }}
              />
              接受案例 {c.id}
            </label>
            {card(c)}
          </div>
        ))}
        {!!cases.length && (
          <>
            <label>
              案例回读说明
              <textarea
                maxLength={4000}
                value={note}
                onChange={(e) => {
                  setNote(e.target.value);
                  setConfirmed(false);
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              已核对原文、题材边界和反例，接受所选案例
            </label>
            <button
              disabled={
                !result?.workflow_current ||
                !selected.length ||
                !confirmed ||
                !note.trim()
              }
              onClick={() =>
                void act(async () => {
                  const payload = {
                    call_id: result?.call.id,
                    selected_ids: selected,
                    review_note: note,
                    confirmed,
                  };
                  await api(`${base}/research-cases`, "POST", {
                    ...payload,
                    request_id: requestId(payload),
                  });
                  await refresh();
                  setConfirmed(false);
                  setNotice("案例版本已保存，原文和正式稿均未改动。");
                })
              }
            >
              保存所选案例版本
            </button>
          </>
        )}
        <h3>案例版本（{list.total}）</h3>
        {list.items.map((v) => (
          <details key={v.id}>
            <summary>
              {v.id.slice(0, 8)} · {v.active ? "可用" : "已停用"} ·{" "}
              {v.cases.length} 条案例
            </summary>
            {v.inactive_reason && <p>{v.inactive_reason}</p>}
            {v.cases.map((c) => (
              <div className="studio-card" key={c.id}>
                {card(c)}
              </div>
            ))}
            {v.active && (
              <button
                onClick={() => {
                  setWithdrawId(v.id);
                  setReason("");
                  setWithdrawConsent(false);
                }}
              >
                停用案例版本 {v.id.slice(0, 8)}
              </button>
            )}
          </details>
        ))}
        {list.total > 20 && (
          <>
            <button
              disabled={list.offset === 0}
              onClick={() =>
                void act(() => refresh(Math.max(0, list.offset - 20)))
              }
            >
              上一页案例
            </button>
            <button
              disabled={list.offset + 20 >= list.total}
              onClick={() => void act(() => refresh(list.offset + 20))}
            >
              下一页案例
            </button>
          </>
        )}
        {withdrawId && (
          <>
            <p>待停用版本：{withdrawId.slice(0, 8)}</p>
            <label>
              案例停用原因
              <textarea
                maxLength={4000}
                value={reason}
                onChange={(e) => {
                  setReason(e.target.value);
                  setWithdrawConsent(false);
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={withdrawConsent}
                onChange={(e) => setWithdrawConsent(e.target.checked)}
              />
              确认停用该案例版本，保留历史记录
            </label>
            <button
              disabled={!reason.trim() || !withdrawConsent}
              onClick={() =>
                void act(async () => {
                  const payload = { reason, confirmed: true };
                  await api(
                    `${base}/research-cases/${withdrawId}/withdraw`,
                    "POST",
                    {
                      ...payload,
                      request_id: requestId({ withdrawId, ...payload }),
                    },
                  );
                  setWithdrawId("");
                  await refresh();
                  setNotice("案例版本已停用，历史内容保留。");
                })
              }
            >
              确认停用案例
            </button>
          </>
        )}
      </fieldset>
    </details>
  );
}
