import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, stream } from "./api";
import { command, defaultBudget, uid } from "./studio";

type Arm = "enabled" | "disabled";
type Result = {
  id: string;
  title: string;
  chapter_id: string;
  profile_id: string;
  model: string;
  preference_revision?: number;
  research?: { release_id: string };
  conclusion: string;
  review: {
    reason: string;
    preference_misapplied?: boolean;
    research_misapplied?: boolean;
    factual_regression: boolean;
    author_edit_seconds: { A: number; B: number };
  } | null;
  arms: Record<
    Arm,
    {
      scene: Record<string, unknown>;
      scope_hash: string;
      call_id: string | null;
      call_state: string | null;
      candidate_version_id: string | null;
      actual_input_tokens: number | null;
      outcome: { status: string; note: string } | null;
    }
  >;
};
type Pair = { texts: { A: string; B: string }; pair_hash: string };
const stateNames: Record<string, string> = {
  completed: "已完成",
  failed: "失败",
  cancelled: "未派发取消",
  unknown: "结果未知",
};

export default function StudioPreferenceComparison({
  base,
  research = false,
  chapterId,
  preparedBody,
  profile,
  onBusy,
  onReading,
  onChanged,
}: {
  base: string;
  research?: boolean;
  chapterId?: string;
  preparedBody?: Record<string, unknown>;
  profile: string;
  onBusy: (v: boolean) => void;
  onReading: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const label = research ? "案例" : "偏好";
  const owner = research ? "研究案例" : "作者偏好";
  const armNames = { enabled: `启用${owner}`, disabled: `不加入${owner}` };
  const [items, setItems] = useState<{ id: string; title: string }[]>([]);
  const [selected, setSelected] = useState("");
  const [report, setReport] = useState<Result>();
  const [title, setTitle] = useState(`同场景${owner}对照`);
  const [confirmedPlan, setConfirmedPlan] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pair, setPair] = useState<Pair>();
  const [choice, setChoice] = useState("neither");
  const [reason, setReason] = useState("");
  const [reviewer, setReviewer] = useState("作者");
  const [misapplied, setMisapplied] = useState(false);
  const [regression, setRegression] = useState(false);
  const [seconds, setSeconds] = useState({ A: 0, B: 0 });
  const [confirmed, setConfirmed] = useState(false);
  const ids = useRef(new Map<string, string>());
  const abort = useRef<AbortController | null>(null);
  const url =
    base + (research ? "/research-comparisons" : "/preference-comparisons");
  const planKey = JSON.stringify([chapterId, preparedBody, profile, title]);
  function id(key: string) {
    if (!ids.current.has(key)) ids.current.set(key, uid());
    return ids.current.get(key)!;
  }
  useEffect(() => {
    let active = true;
    api<typeof items>(url)
      .then((r) => {
        if (active) setItems(r);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
      abort.current?.abort();
    };
  }, [url]);
  useEffect(() => {
    onBusy(busy || !!pair);
  }, [busy, pair, onBusy]);
  useEffect(() => {
    onReading(!!pair);
    return () => onReading(false);
  }, [pair, onReading]);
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
  async function refresh(key = selected) {
    const value = await api<Result>(`${url}/${key}`);
    setReport(value);
    return value;
  }
  async function settle(arm: Arm, cancelUnused = false) {
    const current = await refresh();
    const entry = current.arms[arm];
    if (entry.outcome) return;
    let status = "cancelled";
    let version: string | null = null;
    let note = "按作者操作保留本次固定条件结果。";
    if (entry.call_id) {
      const call = await api<{
        call: { state: string };
        workflow_current?: boolean;
      }>(`${base}/runs/${entry.call_id}`);
      if (call.call.state === "completed") {
        if (!call.workflow_current) {
          status = "failed";
          note = "生成响应已完成，但来源或授权检查未通过，保留为不可用结果。";
        } else {
          status = "completed";
          version =
            entry.candidate_version_id ?? id("candidate:" + entry.call_id);
          if (!entry.candidate_version_id)
            await command(
              `${base}/chapters/${current.chapter_id}/candidates/${entry.call_id}`,
              { version_id: version },
            );
        }
      } else if (["failed", "incomplete"].includes(call.call.state))
        status = "failed";
      else if (
        ["outcome_unknown", "unknown_acknowledged"].includes(call.call.state)
      )
        status = "unknown";
      else if (call.call.state !== "cancelled_before_dispatch")
        throw new Error(
          "调用仍在运行或中断状态未确认，请先停止并确认中断，不会自动重发。",
        );
    } else if (!cancelUnused) throw new Error("该条件尚未生成。");
    const body = { arm, status, version_id: version, note, confirmed: true };
    await api(`${url}/${selected}/outcomes`, "POST", {
      ...body,
      request_id: id("outcome:" + selected + JSON.stringify(body)),
    });
    await refresh();
    await onChanged();
  }
  return (
    <section className="studio-review" aria-label={`${owner}对照`}>
      <h3>{pair ? `匿名阅读${label}对照` : `同场景${owner}对照`}</h3>
      {error && <PlainError error={error} />}
      {notice && !pair && <p role="status">{notice}</p>}
      {pair ? (
        <fieldset disabled={busy} onChange={() => setConfirmed(false)}>
          {(["A", "B"] as const).map((side) => (
            <div className="studio-paper" key={side}>
              <h4>文本 {side}</h4>
              <pre>{pair.texts[side]}</pre>
            </div>
          ))}
          <label>
            {label}对照阅读选择
            <select value={choice} onChange={(e) => setChoice(e.target.value)}>
              <option value="A">A 更好</option>
              <option value="B">B 更好</option>
              <option value="tie">无明显差别</option>
              <option value="neither">两者都不好</option>
            </select>
          </label>
          <label>
            {label}对照评审人
            <input
              value={reviewer}
              onChange={(e) => setReviewer(e.target.value)}
              maxLength={200}
            />
          </label>
          <label>
            {label}对照具体理由
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={4000}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={misapplied}
              onChange={(e) => setMisapplied(e.target.checked)}
            />
            发现{label}误用
          </label>
          <label>
            <input
              type="checkbox"
              checked={regression}
              onChange={(e) => setRegression(e.target.checked)}
            />
            发现事实退化
          </label>
          {(["A", "B"] as const).map((side) => (
            <label key={side}>
              文本 {side} 作者修改用时（秒）
              <input
                type="number"
                min={0}
                max={864000}
                value={seconds[side]}
                onChange={(e) =>
                  setSeconds({ ...seconds, [side]: Number(e.target.value) })
                }
              />
            </label>
          ))}
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => {
                e.stopPropagation();
                setConfirmed(e.target.checked);
              }}
            />
            确认已阅读两份文本并记录实际用时
          </label>
          <button
            disabled={!confirmed || !reason.trim() || !reviewer.trim()}
            onClick={() =>
              void act(async () => {
                const body = {
                  pair_hash: pair.pair_hash,
                  choice,
                  reviewer,
                  reason,
                  [research ? "research_misapplied" : "preference_misapplied"]:
                    misapplied,
                  factual_regression: regression,
                  author_edit_seconds: seconds,
                  confirmed: true,
                };
                await api(`${url}/${selected}/review`, "POST", {
                  ...body,
                  request_id: id("review:" + selected + JSON.stringify(body)),
                });
                await refresh();
                setPair(undefined);
                setConfirmed(false);
              })
            }
          >
            保存{label}对照评价
          </button>
          <button onClick={() => setPair(undefined)}>退出本次阅读</button>
        </fieldset>
      ) : (
        <fieldset disabled={busy}>
          <p>
            固定同一个场景、模型与技能，启用和不加入{label}
            各一次；失败与未知均保留。比较结果不会自动修改{owner}。
          </p>
          <details>
            <summary>固定新的{label}对照</summary>
            <p>
              {research
                ? "先在上方选择案例、填写理由并准备初稿，再选择实验授权。"
                : "先在上方准备“初稿”并选择实验授权；场景中须存在匹配的已确认偏好。"}
            </p>
            <label>
              {label}对照名称
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={200}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmedPlan === planKey}
                onChange={(e) =>
                  setConfirmedPlan(e.target.checked ? planKey : "")
                }
              />
              确认固定两次条件及分别计入调用预算
            </label>
            <button
              disabled={
                !chapterId ||
                !profile ||
                preparedBody?.stage !== "draft" ||
                confirmedPlan !== planKey ||
                !title.trim()
              }
              onClick={() =>
                void act(async () => {
                  const result = await api<{ id: string }>(url, "POST", {
                    request_id: id("plan:" + planKey),
                    title,
                    chapter_id: chapterId,
                    profile_id: profile,
                    model: preparedBody?.model,
                    scene: preparedBody?.scene,
                    confirmed: true,
                  });
                  setItems(await api(url));
                  setSelected(result.id);
                  await refresh(result.id);
                  setConfirmedPlan("");
                })
              }
            >
              固定{label}对照计划
            </button>
          </details>
          <label>
            查看{label}对照
            <select
              value={selected}
              onChange={(e) => {
                const key = e.target.value;
                setSelected(key);
                setReport(undefined);
                setNotice("");
                if (key) void act(() => refresh(key).then(() => undefined));
              }}
            >
              <option value="">选择已有对照</option>
              {items.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.title}
                </option>
              ))}
            </select>
          </label>
          {report && (
            <>
              <p>
                固定模型：{report.model} · {label}版本：
                {research
                  ? report.research?.release_id.slice(0, 8)
                  : report.preference_revision}{" "}
                · 计划共 2 次
              </p>
              {(["enabled", "disabled"] as const).map((arm) => {
                const entry = report.arms[arm];
                return (
                  <div key={arm} className="studio-review">
                    <h4>{armNames[arm]}</h4>
                    <p>
                      {entry.outcome
                        ? stateNames[entry.outcome.status]
                        : entry.call_id
                          ? "已关联调用，结果待保存"
                          : "尚未调用"}{" "}
                      · 实际输入用量：{entry.actual_input_tokens ?? "未知"}
                    </p>
                    {!entry.outcome && (
                      <>
                        <button
                          disabled={!!entry.call_id}
                          onClick={() =>
                            void act(async () => {
                              abort.current = new AbortController();
                              setNotice("");
                              try {
                                await stream(
                                  `${base}/runs/execute`,
                                  abort.current.signal,
                                  (e) => {
                                    if (e.message) setNotice(e.message);
                                  },
                                  {
                                    stage: "draft",
                                    model: report.model,
                                    scene: entry.scene,
                                    budget: defaultBudget,
                                    profile_id: report.profile_id,
                                    scope_hash: entry.scope_hash,
                                    request_key: id("run:" + selected + arm),
                                    confirmed: true,
                                    [research
                                      ? "research_binding"
                                      : "preference_binding"]: {
                                      comparison_id: selected,
                                      arm,
                                    },
                                  },
                                );
                              } finally {
                                await refresh();
                              }
                            })
                          }
                        >
                          生成：{armNames[arm]}
                        </button>
                        {entry.call_id ? (
                          <>
                            <button onClick={() => void act(() => settle(arm))}>
                              保存实际结果：{armNames[arm]}
                            </button>
                            {[
                              "reserved",
                              "preparing",
                              "dispatched",
                              "outcome_unknown",
                            ].includes(entry.call_state ?? "") && (
                              <button
                                onClick={() =>
                                  void act(async () => {
                                    await command(
                                      `${base}/runs/${entry.call_id}/acknowledge`,
                                      { confirmed: true },
                                    );
                                    await refresh();
                                  })
                                }
                              >
                                确认调用已中断，不重发：{armNames[arm]}
                              </button>
                            )}
                          </>
                        ) : (
                          <button
                            onClick={() => void act(() => settle(arm, true))}
                          >
                            取消未生成条件：{armNames[arm]}
                          </button>
                        )}
                      </>
                    )}
                  </div>
                );
              })}
              <p>
                阅读结论：
                {
                  (
                    {
                      not_reviewed: "尚未评价",
                      enabled_preferred: `本次更喜欢启用${label}的文本`,
                      disabled_preferred: `本次更喜欢不加入${label}的文本`,
                      tie: "无明显差别",
                      neither: "两者都不好",
                    } as Record<string, string>
                  )[report.conclusion]
                }
                。单次结果不代表普遍改善。
              </p>
              {report.review && (
                <p>
                  评审说明：{report.review.reason} · {label}误用：
                  {(
                    research
                      ? report.review.research_misapplied
                      : report.review.preference_misapplied
                  )
                    ? "有"
                    : "未记录"}{" "}
                  · 事实退化：
                  {report.review.factual_regression ? "有" : "未记录"} ·
                  作者修改用时：A {report.review.author_edit_seconds.A} 秒，B{" "}
                  {report.review.author_edit_seconds.B} 秒。
                </p>
              )}
              {!report.review &&
                Object.values(report.arms).every(
                  (a) => a.outcome?.status === "completed",
                ) && (
                  <button
                    onClick={() =>
                      void act(async () => {
                        setPair(await api<Pair>(`${url}/${selected}/pair`));
                        setConfirmed(false);
                        setError("");
                      })
                    }
                  >
                    匿名阅读两种{label}条件
                  </button>
                )}
              <button
                onClick={() => void act(() => refresh().then(() => undefined))}
              >
                刷新{label}对照
              </button>
            </>
          )}
        </fieldset>
      )}
      {busy && (
        <button onClick={() => abort.current?.abort()}>停止本次对照流</button>
      )}
    </section>
  );
}
