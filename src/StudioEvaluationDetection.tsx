import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Outcome = {
  request_id: string;
  sample_id: string;
  status: string;
  candidate_version_id?: string | null;
};
type Group = {
  id: string;
  version_id: string;
  provider: string;
  endpoint: string;
  scope: string;
  attempts_started: number;
  max_attempts: number;
};
type Side = {
  group_id: string;
  total_attempts: number;
  counts: Record<string, number>;
  known_cost_minor: number;
  unknown_cost_attempts: number;
  attempts: {
    id: string;
    status: string;
    reports: {
      id: string;
      metric: string;
      value: unknown;
      unit: string;
      status: string;
    }[];
  }[];
};
type Result = {
  note: string;
  pairs: {
    id: string;
    note: string;
    configuration: {
      provider: string;
      endpoint: string;
      max_attempts: number;
      currency: string;
    };
    arms: { original: Side; candidate: Side };
  }[];
};
const states: Record<string, string> = {
  pending: "待完成",
  completed: "完成",
  failed: "失败",
  cancelled: "取消",
  unknown: "未知",
};

export default function StudioEvaluationDetection({
  base,
  study,
  samples,
  outcomes,
  onBusy,
}: {
  base: string;
  study: string;
  samples: { id: string; version_id: string; split: string }[];
  outcomes: Outcome[];
  onBusy: (v: boolean) => void;
}) {
  const [groups, setGroups] = useState<Group[]>([]);
  const [result, setResult] = useState<Result>();
  const [outcome, setOutcome] = useState("");
  const [original, setOriginal] = useState("");
  const [candidate, setCandidate] = useState("");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ids = useRef(new Map<string, string>());
  const url = `${base}/evaluations/${study}/detection-pairs`;
  const plan = JSON.stringify([outcome, original, candidate, note]);
  const chosen = outcomes.find((o) => o.request_id === outcome);
  const source = samples.find((s) => s.id === chosen?.sample_id);
  useEffect(() => {
    let active = true;
    Promise.all([api<Group[]>(url + "/options"), api<Result>(url)])
      .then(([g, r]) => {
        if (active) {
          setGroups(g);
          setResult(r);
        }
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [url]);
  async function act(work: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  async function refresh() {
    setGroups(await api(url + "/options"));
    setResult(await api(url));
  }
  function options(version?: string | null) {
    return groups.filter(
      (g) =>
        g.version_id === version &&
        g.scope === "full_document" &&
        g.attempts_started === 0,
    );
  }
  return (
    <details>
      <summary>关联原稿与候选的检测对照</summary>
      <fieldset disabled={busy}>
        <legend>先固定对照，再开始检测</legend>
        <p>
          先在检测报告页分别建立两份完整稿件的检测计划，再到这里配对；两侧均未登记尝试时才可关联。服务、指标目标与预算必须一致。
        </p>
        {error && <PlainError error={error} />}
        <label>
          检测对照对应候选
          <select
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value);
              setOriginal("");
              setCandidate("");
            }}
          >
            <option value="">选择已保存的阅读样本</option>
            {outcomes
              .filter((o) => o.status === "completed")
              .map((o) => (
                <option key={o.request_id} value={o.request_id}>
                  {samples.find((s) => s.id === o.sample_id)?.split ===
                  "holdout"
                    ? "留出"
                    : "开发"}
                  候选 · {o.request_id.slice(0, 8)}
                </option>
              ))}
          </select>
        </label>
        <label>
          原稿检测计划
          <select
            value={original}
            onChange={(e) => setOriginal(e.target.value)}
          >
            <option value="">选择尚未开始的全文计划</option>
            {options(source?.version_id).map((g) => (
              <option key={g.id} value={g.id}>
                {g.provider} · {g.endpoint} · 最多 {g.max_attempts} 次 ·{" "}
                {g.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <label>
          候选检测计划
          <select
            value={candidate}
            onChange={(e) => setCandidate(e.target.value)}
          >
            <option value="">选择尚未开始的全文计划</option>
            {options(chosen?.candidate_version_id).map((g) => (
              <option key={g.id} value={g.id}>
                {g.provider} · {g.endpoint} · 最多 {g.max_attempts} 次 ·{" "}
                {g.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <label>
          检测配对说明
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={4000}
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={confirmed === plan}
            onChange={(e) => setConfirmed(e.target.checked ? plan : "")}
          />
          确认在两侧检测开始前固定配对
        </label>
        <button
          disabled={
            confirmed !== plan ||
            !outcome ||
            !original ||
            !candidate ||
            !note.trim()
          }
          onClick={() =>
            void act(async () => {
              if (!ids.current.has(plan)) ids.current.set(plan, uid());
              await api(url, "POST", {
                request_id: ids.current.get(plan),
                outcome_id: outcome,
                original_group_id: original,
                candidate_group_id: candidate,
                note,
                confirmed: true,
              });
              await refresh();
              setConfirmed("");
            })
          }
        >
          固定检测对照
        </button>
        <button onClick={() => void act(refresh)}>刷新检测配对与结果</button>
        {result && (
          <>
            <p>{result.note}</p>
            {result.pairs.map((p) => (
              <div key={p.id} className="studio-review">
                <h4>
                  {p.configuration.provider} · {p.configuration.endpoint}
                </h4>
                <p>{p.note}</p>
                {(["original", "candidate"] as const).map((side) => {
                  const s = p.arms[side];
                  return (
                    <div key={side}>
                      <h5>
                        {side === "original" ? "原稿" : "候选"} · 计划{" "}
                        {s.group_id.slice(0, 8)}
                      </h5>
                      <p>
                        已记录 {s.total_attempts} / 最多{" "}
                        {p.configuration.max_attempts} 次；完成{" "}
                        {s.counts.completed}，失败 {s.counts.failed}，取消{" "}
                        {s.counts.cancelled}，未知 {s.counts.unknown}，待完成{" "}
                        {s.counts.pending}。
                      </p>
                      <p>
                        已知费用 {s.known_cost_minor} 分（
                        {p.configuration.currency}）；费用未知{" "}
                        {s.unknown_cost_attempts} 次。
                      </p>
                      {s.attempts.map((a, i) => (
                        <div key={a.id}>
                          <p>
                            尝试 {i + 1}：{states[a.status] ?? a.status}
                          </p>
                          {a.reports.map((r) => (
                            <p key={r.id}>
                              {r.metric === "ai" ? "AI 指标" : "疑似指标"}：
                              {r.value == null ? "未取得" : String(r.value)}{" "}
                              {r.unit === "percent"
                                ? typeof r.value === "number"
                                  ? "%"
                                  : "（百分比原文）"
                                : r.unit === "probability"
                                  ? "（概率原值）"
                                  : r.unit}
                              {r.status === "stale"
                                ? " · 历史或候选版本，不能套用到当前正式稿"
                                : ""}
                            </p>
                          ))}
                        </div>
                      ))}
                    </div>
                  );
                })}
              </div>
            ))}
          </>
        )}
        <p>
          本地报告记录不证明真实检测服务已经核验；阅读评价与检测目标分别保留。
        </p>
      </fieldset>
    </details>
  );
}
