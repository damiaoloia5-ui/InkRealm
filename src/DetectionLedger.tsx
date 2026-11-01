import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

export type DetectionPlan = {
  document_id: string;
  version_id: string;
  provider: string;
  endpoint: string;
  provider_version: string;
  scope: string;
  spans: { start: number; end: number }[];
  goals: { metric: string; field_path: string[]; unit: string; goal: string }[];
};
type Attempt = {
  id: string;
  status: string;
  goal_result: string;
  start: { span: { start: number; end: number } };
  outcome: { note: string; actual_cost_minor: number | null } | null;
};
type Ledger = {
  group: {
    id: string;
    payload: DetectionPlan & {
      max_attempts: number;
      max_cost_minor: number | null;
      currency: string;
    };
  };
  attempts: Attempt[];
  counts: { [key: string]: number };
  total_attempts: number;
  known_cost_minor: number;
  unknown_cost_attempts: number;
  can_start: boolean;
  stop_reason: string;
  note: string;
};
const names: { [key: string]: string } = {
  pending: "待记录结果",
  completed: "已完成",
  failed: "失败",
  cancelled: "取消",
  unknown: "结果未知",
  met: "目标满足",
  not_met: "目标未满足",
  indeterminate: "目标无法判断",
  not_evaluated: "目标未判定",
};

export default function DetectionLedger({
  base,
  plan,
  reports,
  disabled,
  onBusy,
}: {
  base: string;
  plan: DetectionPlan | null;
  reports: { id: string; created_at: string; payload: { filename: string } }[];
  disabled: boolean;
  onBusy: (value: boolean) => void;
}) {
  const [groups, setGroups] = useState<{ id: string; created_at: string }[]>(
    [],
  );
  const [groupId, setGroupId] = useState("");
  const [state, setState] = useState<Ledger>();
  const [maxAttempts, setMaxAttempts] = useState(3);
  const [maxCost, setMaxCost] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [confirmationKey, setConfirmationKey] = useState("");
  const planKey = JSON.stringify({ plan, maxAttempts, maxCost, currency });
  const [spanIndex, setSpanIndex] = useState(0);
  const [attemptId, setAttemptId] = useState("");
  const [status, setStatus] = useState("failed");
  const [reportIds, setReportIds] = useState<string[]>([]);
  const [cost, setCost] = useState("");
  const [note, setNote] = useState("");
  const [finishConfirmed, setFinishConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requests = useRef(new Map<string, string>());
  useEffect(() => {
    onBusy(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy(false), [onBusy]);
  useEffect(() => {
    let cancelled = false;
    void api<{ id: string; created_at: string }[]>(base + "/groups")
      .then((rows) => {
        if (!cancelled) setGroups(rows);
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [base]);
  function requestId(key: string) {
    const old = requests.current.get(key);
    if (old) return old;
    const id = uid();
    requests.current.set(key, id);
    return id;
  }
  async function action(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await task();
    } catch (e) {
      setError(String(e) + "；如操作记录丢失，请原样重试或刷新核对。");
    } finally {
      setBusy(false);
    }
  }
  async function refresh(id = groupId) {
    if (id) setState(await api<Ledger>(base + "/groups/" + id));
    setGroups(await api(base + "/groups"));
  }
  return (
    <details className="studio-ledger">
      <summary>检测计划与尝试记录</summary>
      <p>
        先登记计划和尝试，再导入结果。本页只记账，不上传正文，不自动调用检测服务。费用按分填写，未知请留空。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={disabled || busy}>
        <legend>固定新计划</legend>
        <p>
          使用上方当前选择的稿件、服务、目标指标及范围。计划保存后不改写；改变目标应建立新计划。
        </p>
        <p>
          {plan
            ? `稿件 ${plan.version_id.slice(0, 8)} · 服务 ${plan.provider || "未填写"} · ${plan.goals.map((g) => `${g.metric === "ai" ? "AI" : "疑似"}：${g.goal === "exact_numeric_zero" ? "数值精确为零" : "报告显示零"}`).join("；")} · 范围 ${plan.spans.map((s) => `${s.start}—${s.end}`).join("，")}`
            : "请先在上方选择稿件并展开指标设置。"}
        </p>
        <label>
          最多尝试次数
          <input
            type="number"
            min={1}
            max={100}
            value={maxAttempts}
            onChange={(e) => {
              setMaxAttempts(Number(e.target.value));
              setConfirmationKey("");
            }}
          />
        </label>
        <label>
          总费用上限（分，留空不设费用门槛）
          <input
            type="number"
            min={0}
            value={maxCost}
            onChange={(e) => {
              setMaxCost(e.target.value);
              setConfirmationKey("");
            }}
          />
        </label>
        <label>
          记账币种
          <select
            value={currency}
            onChange={(e) => {
              setCurrency(e.target.value);
              setConfirmationKey("");
            }}
          >
            <option value="CNY">人民币</option>
            <option value="USD">美元</option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={confirmationKey === planKey}
            onChange={(e) =>
              setConfirmationKey(e.target.checked ? planKey : "")
            }
          />
          确认当前计划与上限
        </label>
        <button
          disabled={!plan || confirmationKey !== planKey}
          onClick={() =>
            void action(async () => {
              if (!plan?.provider.trim() || !plan.endpoint.trim())
                throw new Error("请填写上方服务名称和端点。");
              const payload = {
                ...plan,
                max_attempts: maxAttempts,
                max_cost_minor: maxCost === "" ? null : Number(maxCost),
                currency,
                author_confirmed: true,
              };
              const receipt = await api<{ id: string }>(
                base + "/groups",
                "POST",
                {
                  ...payload,
                  request_id: requestId("create:" + JSON.stringify(payload)),
                },
              );
              setGroupId(receipt.id);
              setConfirmationKey("");
              await refresh(receipt.id);
              setNotice("计划已固定；开始前请登记一次尝试。");
            })
          }
        >
          保存检测计划
        </button>
      </fieldset>
      <fieldset disabled={disabled || busy}>
        <legend>计划台账</legend>
        <label>
          选择检测计划
          <select
            value={groupId}
            onChange={(e) => {
              const id = e.target.value;
              setGroupId(id);
              setState(undefined);
              setAttemptId("");
              setSpanIndex(0);
              if (id) void action(() => refresh(id));
            }}
          >
            <option value="">请选择</option>
            {groups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.created_at} · {g.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <button onClick={() => void action(() => refresh())}>
          刷新检测台账
        </button>
        {state && (
          <>
            <p>{state.note}</p>
            <p>
              全部尝试 {state.total_attempts} 次：完成 {state.counts.completed}
              ，失败 {state.counts.failed}，取消 {state.counts.cancelled}，未知{" "}
              {state.counts.unknown}，待完成 {state.counts.pending}。
            </p>
            <p>
              满足目标 {state.counts.met} 次；未满足 {state.counts.not_met}{" "}
              次；无法判断 {state.counts.indeterminate} 次。
            </p>
            <p>
              已知费用 {state.known_cost_minor} 分（
              {state.group.payload.currency}），费用未知{" "}
              {state.unknown_cost_attempts} 次。
            </p>
            {state.stop_reason && <p>{state.stop_reason}</p>}
            <label>
              本次检测片段
              <select
                value={spanIndex}
                onChange={(e) => setSpanIndex(Number(e.target.value))}
              >
                {state.group.payload.spans.map((s, i) => (
                  <option key={i} value={i}>
                    {s.start}—{s.end}
                  </option>
                ))}
              </select>
            </label>
            <button
              disabled={!state.can_start}
              onClick={() =>
                void action(async () => {
                  await api(base + "/groups/" + groupId + "/attempts", "POST", {
                    request_id: requestId(
                      `start:${groupId}:${spanIndex}:${state.total_attempts}`,
                    ),
                    span_index: spanIndex,
                    author_confirmed: true,
                  });
                  await refresh();
                  setNotice("尝试已登记，尚未向外部服务提交内容。");
                })
              }
            >
              登记一次检测尝试
            </button>
            {state.attempts.map((a, index) => (
              <p key={a.id}>
                第 {index + 1} 次 · {names[a.status]} · {names[a.goal_result]}
                {a.outcome ? ` · ${a.outcome.note}` : ""}
              </p>
            ))}
            <label>
              待记录结果的尝试
              <select
                value={attemptId}
                onChange={(e) => {
                  setAttemptId(e.target.value);
                  setFinishConfirmed(false);
                }}
              >
                <option value="">请选择</option>
                {state.attempts
                  .filter((a) => a.status === "pending")
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      第{" "}
                      {state.attempts.findIndex((item) => item.id === a.id) + 1}{" "}
                      次
                    </option>
                  ))}
              </select>
            </label>
            <label>
              本次结果
              <select
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value);
                  setFinishConfirmed(false);
                }}
              >
                <option value="failed">失败</option>
                <option value="completed">完成并关联报告</option>
                <option value="cancelled">取消</option>
                <option value="unknown">结果未知</option>
              </select>
            </label>
            {status === "completed" && (
              <label>
                关联本次报告（可多选）
                <select
                  multiple
                  value={reportIds}
                  onChange={(e) => {
                    setReportIds(
                      Array.from(e.target.selectedOptions, (o) => o.value),
                    );
                    setFinishConfirmed(false);
                  }}
                >
                  {reports.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.payload.filename} · {r.created_at}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              本次实际费用（分，未知留空）
              <input
                type="number"
                min={0}
                value={cost}
                onChange={(e) => {
                  setCost(e.target.value);
                  setFinishConfirmed(false);
                }}
              />
            </label>
            <label>
              结果说明
              <textarea
                value={note}
                onChange={(e) => {
                  setNote(e.target.value);
                  setFinishConfirmed(false);
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={finishConfirmed}
                onChange={(e) => setFinishConfirmed(e.target.checked)}
              />
              确认保存本次结果，保留失败和费用记录
            </label>
            <button
              disabled={!attemptId || !finishConfirmed || !note.trim()}
              onClick={() =>
                void action(async () => {
                  const payload = {
                    status,
                    report_ids: status === "completed" ? reportIds : [],
                    actual_cost_minor: cost === "" ? null : Number(cost),
                    note,
                    author_confirmed: true,
                  };
                  await api(
                    `${base}/groups/${groupId}/attempts/${attemptId}/outcome`,
                    "POST",
                    {
                      ...payload,
                      request_id: requestId(
                        `finish:${groupId}:${attemptId}:` +
                          JSON.stringify(payload),
                      ),
                    },
                  );
                  setAttemptId("");
                  setFinishConfirmed(false);
                  await refresh();
                  setNotice("本次结果已保存，统计保留全部尝试。");
                })
              }
            >
              保存本次检测结果
            </button>
          </>
        )}
      </fieldset>
    </details>
  );
}
