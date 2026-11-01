import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import StudioPublicationPanel from "./StudioPublicationPanel";
import StudioEvaluationDetection from "./StudioEvaluationDetection";

type Source = { document_id: string; version_id: string; title: string };
type Profile = {
  id: string;
  active: number;
  configuration: { models: string[]; task_types: string[] };
};
type Sample = {
  id: string;
  document_id: string;
  version_id: string;
  split: string;
};
type Report = {
  id: string;
  title: string;
  evaluation_status: string;
  note: string;
  known_cost_minor: number;
  unknown_cost_attempts: number;
  configuration_usage: {
    calls: number;
    known_input_tokens: number;
    unknown_input_calls: number;
    scope: string;
  };
  plan: { samples: Sample[]; attempts_per_sample: number };
  counts: Record<
    string,
    {
      planned: number;
      pending: number;
      failed: number;
      reviewed: number;
      wins: number;
      win_rate: number;
    }
  >;
  outcomes: {
    request_id: string;
    sample_id: string;
    attempt: number;
    status: string;
    candidate_version_id?: string | null;
  }[];
  attribution: Record<string, { status: string; reason: string }>;
};
type Pair = {
  outcome_id: string;
  pair_hash: string;
  texts: { A: string; B: string };
};

export default function StudioEvaluationPanel({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
}) {
  const base = studioBase(state.project);
  const [sources, setSources] = useState<Source[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [studies, setStudies] = useState<{ id: string; title: string }[]>([]);
  const [profile, setProfile] = useState("");
  const [model, setModel] = useState("");
  const [task, setTask] = useState("");
  const [development, setDevelopment] = useState("");
  const [holdout, setHoldout] = useState("");
  const [title, setTitle] = useState("原稿与候选对照");
  const [confirmedKey, setConfirmedKey] = useState("");
  const [study, setStudy] = useState("");
  const [report, setReport] = useState<Report>();
  const [sample, setSample] = useState("");
  const [candidate, setCandidate] = useState("");
  const [outcome, setOutcome] = useState("failed");
  const [note, setNote] = useState("");
  const [cost, setCost] = useState("");
  const [pair, setPair] = useState<Pair>();
  const [choice, setChoice] = useState("neither");
  const [reason, setReason] = useState("");
  const [reviewer, setReviewer] = useState("作者");
  const [seconds, setSeconds] = useState(0);
  const [fact, setFact] = useState(false);
  const [voice, setVoice] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ids = useRef(new Map<string, string>());
  function id(key: string) {
    const old = ids.current.get(key);
    if (old) return old;
    const value = uid();
    ids.current.set(key, value);
    return value;
  }
  const selected = profiles.find((p) => p.id === profile);
  const fixedModel = selected?.configuration.models.includes(model)
    ? model
    : (selected?.configuration.models[0] ?? "");
  const fixedTask = selected?.configuration.task_types.includes(task)
    ? task
    : (selected?.configuration.task_types[0] ?? "");
  const planKey = JSON.stringify({
    profile,
    development,
    holdout,
    title,
    fixedModel,
    fixedTask,
  });
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      api<Source[]>(base + "/detection/sources"),
      api<{ experiments: Profile[] }>(base + "/runtime"),
      api<{ id: string; title: string }[]>(base + "/evaluations"),
    ])
      .then(([s, r, e]) => {
        if (!cancelled) {
          setSources(s);
          setProfiles(r.experiments);
          setStudies(e);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [base]);
  async function action(task: () => Promise<void>) {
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
  async function refresh(value = study) {
    if (value) setReport(await api<Report>(base + "/evaluations/" + value));
    setStudies(await api(base + "/evaluations"));
  }
  async function save(path: string, payload: object) {
    return api<{ id: string }>(path, "POST", {
      ...payload,
      request_id: id(path + JSON.stringify(payload)),
    });
  }
  const sourceOptions = sources.map((s) => (
    <option key={s.version_id} value={s.version_id}>
      {s.title} · {s.version_id.slice(0, 8)}
    </option>
  ));
  const sampleSource = report?.plan.samples.find((s) => s.id === sample);
  return (
    <section className="studio-panel" aria-label="比较修改效果">
      <h2>原稿与候选对照</h2>
      <p>
        固定样本后再记录尝试，失败也保留。读者可以保留原稿，或判定两者都不好。此页不自动生成正文，也不自动启用写作技能。
      </p>
      {error && <PlainError error={error} />}
      {pair ? (
        <fieldset disabled={busy} onChange={() => setConfirmed(false)}>
          <legend>匿名阅读</legend>
          {(["A", "B"] as const).map((side) => (
            <article key={side}>
              <h3>文本 {side}</h3>
              <p style={{ whiteSpace: "pre-wrap" }}>{pair.texts[side]}</p>
            </article>
          ))}
          <label>
            阅读选择
            <select value={choice} onChange={(e) => setChoice(e.target.value)}>
              <option value="A">A 更好</option>
              <option value="B">B 更好</option>
              <option value="tie">没有明显差别</option>
              <option value="neither">两者都不好</option>
            </select>
          </label>
          <label>
            评阅人
            <input
              value={reviewer}
              onChange={(e) => setReviewer(e.target.value)}
            />
          </label>
          <label>
            具体理由
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <label>
            作者修改用时（秒）
            <input
              type="number"
              min={0}
              value={seconds}
              onChange={(e) => setSeconds(Number(e.target.value))}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={fact}
              onChange={(e) => setFact(e.target.checked)}
            />
            存在事实退化
          </label>
          <label>
            <input
              type="checkbox"
              checked={voice}
              onChange={(e) => setVoice(e.target.checked)}
            />
            存在人物声音退化
          </label>
          <label onChange={(e) => e.stopPropagation()}>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            确认实际阅读并保存评价
          </label>
          <button
            disabled={!confirmed || !reason.trim() || !reviewer.trim()}
            onClick={() =>
              void action(async () => {
                await save(base + "/evaluations/" + study + "/reviews", {
                  outcome_id: pair.outcome_id,
                  pair_hash: pair.pair_hash,
                  choice,
                  reviewer,
                  reason,
                  factual_regression: fact,
                  voice_regression: voice,
                  author_edit_seconds: seconds,
                  confirmed: true,
                });
                setPair(undefined);
                setConfirmed(false);
                await refresh();
              })
            }
          >
            保存阅读评价
          </button>
          <button
            onClick={() => {
              setPair(undefined);
              setConfirmed(false);
            }}
          >
            返回评估记录
          </button>
        </fieldset>
      ) : (
        <>
          <details>
            <summary>建立对照计划</summary>
            <fieldset disabled={busy}>
              <p>
                当前入口每组固定一个开发样本、一个独立留出样本，各一次尝试。留出须有实际评价，候选胜出率至少一半且无事实/声音退化；失败仍计入分母。
              </p>
              <label>
                评估名称
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label>
                已授权的写作配置
                <select
                  value={profile}
                  onChange={(e) => setProfile(e.target.value)}
                >
                  <option value="">请先在AI 帮我写页建立实验配置</option>
                  {profiles
                    .filter((p) => p.active)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.configuration.models.join(" / ")} ·{" "}
                        {p.configuration.task_types.join(" / ")}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                本次固定模型
                <select
                  value={fixedModel}
                  onChange={(e) => setModel(e.target.value)}
                >
                  {!selected && <option value="">先选择写作配置</option>}
                  {selected?.configuration.models.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                本次固定任务
                <select
                  value={fixedTask}
                  onChange={(e) => setTask(e.target.value)}
                >
                  {!selected && <option value="">先选择写作配置</option>}
                  {selected?.configuration.task_types.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                开发样本
                <select
                  value={development}
                  onChange={(e) => setDevelopment(e.target.value)}
                >
                  <option value="">选择稿件版本</option>
                  {sourceOptions}
                </select>
              </label>
              <label>
                独立留出样本
                <select
                  value={holdout}
                  onChange={(e) => setHoldout(e.target.value)}
                >
                  <option value="">选择不同场景</option>
                  {sourceOptions}
                </select>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={confirmedKey === planKey}
                  onChange={(e) =>
                    setConfirmedKey(e.target.checked ? planKey : "")
                  }
                />
                确认固定样本与评价门槛
              </label>
              <button
                disabled={
                  !selected ||
                  !development ||
                  !holdout ||
                  development === holdout ||
                  confirmedKey !== planKey
                }
                onClick={() =>
                  void action(async () => {
                    const samples = [development, holdout].map((v, i) => {
                      const s = sources.find((x) => x.version_id === v)!;
                      return {
                        id: id("sample:" + planKey + v),
                        document_id: s.document_id,
                        version_id: v,
                        scene_key: s.document_id,
                        split: i ? "holdout" : "development",
                      };
                    });
                    const made = await save(base + "/evaluations", {
                      title,
                      experiment_id: profile,
                      model: fixedModel,
                      task_type: fixedTask,
                      samples,
                      minimum_holdout_reviews: 1,
                      minimum_win_rate: 0.5,
                      confirmed: true,
                    });
                    setStudy(made.id);
                    setSample("");
                    setConfirmedKey("");
                    await refresh(made.id);
                  })
                }
              >
                保存对照计划
              </button>
            </fieldset>
          </details>
          <label>
            查看评估
            <select
              disabled={busy}
              value={study}
              onChange={(e) => {
                const value = e.target.value;
                setStudy(value);
                setSample("");
                setReport(undefined);
                if (value) void action(() => refresh(value));
              }}
            >
              <option value="">选择评估</option>
              {studies.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.title}
                </option>
              ))}
            </select>
          </label>
          {report && (
            <fieldset disabled={busy}>
              <legend>{report.title}</legend>
              <p>
                当前结论：
                {
                  (
                    {
                      passed: "符合本次阅读门槛",
                      failed: "未达到门槛",
                      inconclusive: "证据不足",
                    } as Record<string, string>
                  )[report.evaluation_status]
                }
                。{report.note}
              </p>
              {Object.entries(report.counts).map(([split, c]) => (
                <p key={split}>
                  {split === "holdout" ? "留出" : "开发"}：计划 {c.planned}{" "}
                  次，待记录 {c.pending}，失败 {c.failed}，已评 {c.reviewed}
                  ，候选胜出 {c.wins}。
                </p>
              ))}
              <p>
                已知费用 {report.known_cost_minor} 分；费用未知{" "}
                {report.unknown_cost_attempts} 次。 实验配置共{" "}
                {report.configuration_usage.calls} 次调用，已知输入用量{" "}
                {report.configuration_usage.known_input_tokens}，用量未知{" "}
                {report.configuration_usage.unknown_input_calls} 次。
              </p>
              <p>{report.configuration_usage.scope}</p>
              <StudioPublicationPanel
                key={JSON.stringify([study, report.counts])}
                base={base}
                study={study}
                onBusy={setBusy}
              />
              <StudioEvaluationDetection
                key={JSON.stringify([study, report.outcomes])}
                base={base}
                study={study}
                samples={report.plan.samples}
                outcomes={report.outcomes}
                onBusy={setBusy}
              />
              <label>
                记录哪个样本
                <select
                  value={sample}
                  onChange={(e) => {
                    setSample(e.target.value);
                    setCandidate("");
                    setConfirmed(false);
                  }}
                >
                  <option value="">选择样本</option>
                  {report.plan.samples.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.split === "holdout" ? "留出" : "开发"} ·{" "}
                      {sources.find((x) => x.version_id === s.version_id)
                        ?.title ?? "固定样本"}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                尝试结果
                <select
                  value={outcome}
                  onChange={(e) => {
                    setOutcome(e.target.value);
                    setConfirmed(false);
                  }}
                >
                  <option value="failed">失败</option>
                  <option value="completed">完成</option>
                  <option value="cancelled">取消</option>
                  <option value="unknown">未知</option>
                </select>
              </label>
              {outcome === "completed" && (
                <label>
                  候选版本
                  <select
                    value={candidate}
                    onChange={(e) => {
                      setCandidate(e.target.value);
                      setConfirmed(false);
                    }}
                  >
                    <option value="">选择独立候选</option>
                    {sources
                      .filter(
                        (s) =>
                          s.document_id === sampleSource?.document_id &&
                          s.version_id !== sampleSource.version_id,
                      )
                      .map((s) => (
                        <option key={s.version_id} value={s.version_id}>
                          {s.title} · {s.version_id.slice(0, 8)}
                        </option>
                      ))}
                  </select>
                </label>
              )}
              <label>
                实际费用（分，未知留空）
                <input
                  type="number"
                  min={0}
                  value={cost}
                  onChange={(e) => {
                    setCost(e.target.value);
                    setConfirmed(false);
                  }}
                />
              </label>
              <label>
                结果说明
                <textarea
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
                确认保留本次结果
              </label>
              <button
                disabled={
                  !sample ||
                  !confirmed ||
                  !note.trim() ||
                  (outcome === "completed" && !candidate)
                }
                onClick={() =>
                  void action(async () => {
                    await save(base + "/evaluations/" + study + "/outcomes", {
                      sample_id: sample,
                      attempt: 0,
                      status: outcome,
                      candidate_version_id:
                        outcome === "completed" ? candidate : null,
                      actual_cost_minor: cost === "" ? null : Number(cost),
                      note,
                      confirmed: true,
                    });
                    setConfirmed(false);
                    await refresh();
                  })
                }
              >
                保存尝试记录
              </button>
              {report.outcomes.map((o, i) => (
                <p key={o.request_id}>
                  尝试 {i + 1} ·{" "}
                  {
                    (
                      {
                        completed: "完成",
                        failed: "失败",
                        cancelled: "取消",
                        unknown: "未知",
                      } as Record<string, string>
                    )[o.status]
                  }{" "}
                  {o.status === "completed" && (
                    <span>
                      {report.attribution[o.request_id]?.status ===
                      "matched_local_record"
                        ? "已匹配本地生成记录"
                        : "生成来源未验证"}{" "}
                      ·{" "}
                    </span>
                  )}
                  {o.status === "completed" && (
                    <button
                      onClick={() =>
                        void action(async () => {
                          setPair(
                            await api<Pair>(
                              base +
                                "/evaluations/" +
                                study +
                                "/pairs/" +
                                o.request_id,
                            ),
                          );
                          setConfirmed(false);
                          setReason("");
                          setFact(false);
                          setVoice(false);
                        })
                      }
                    >
                      匿名阅读
                    </button>
                  )}
                </p>
              ))}
              <button onClick={() => void action(() => refresh())}>
                刷新评估结果
              </button>
            </fieldset>
          )}
        </>
      )}
    </section>
  );
}
