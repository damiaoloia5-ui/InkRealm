import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Plan = {
  enabled: boolean;
  model: string;
  profile_id: string;
  connection_id: string;
  connection_revision: number;
  question: string;
  mode: string;
  acknowledge_unattended_usage: boolean;
  max_calls: number;
  max_input_tokens: number;
  max_chapters: number;
  chars_per_chapter: number;
  max_runtime_seconds: number;
  budget: Record<string, number>;
};
type Status = {
  revision: number;
  plan: Plan;
  jobs: {
    id: string;
    state: string;
    reason: string;
    call_id: string | null;
    selected_chapters?: number;
    available_chapters?: number;
  }[];
};
type Connection = { id?: string; revision?: number; models: { id: string }[] };
type Runtime = {
  experiments: {
    id: string;
    active: number;
    configuration: { models: string[]; task_types: string[] };
  }[];
};
const labels: Record<string, string> = {
  paused: "等待处理",
  paused_budget: "预算暂停",
  running: "分析中",
  unknown: "结果未知，不自动重发",
  failed: "未通过检查",
  completed: "待作者回读",
  reused: "已登记，未重复调用",
};

export default function StudioResearchAnalysis({
  base,
  disabled,
  onBusy,
}: {
  base: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
}) {
  const [status, setStatus] = useState<Status>();
  const [plan, setPlan] = useState<Plan>();
  const [connection, setConnection] = useState<Connection>();
  const [runtime, setRuntime] = useState<Runtime>();
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const keys = useRef(new Map<string, string>());
  const url = base + "/research-analysis";
  useEffect(() => {
    let active = true;
    void Promise.all([
      api<Status>(url),
      api<Connection>("/connection"),
      api<Runtime>(base + "/runtime"),
    ])
      .then(([s, c, r]) => {
        if (active) {
          setStatus(s);
          setPlan(s.plan);
          setConnection(c);
          setRuntime(r);
        }
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [url, base]);
  async function act(work: () => Promise<void>) {
    onBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      onBusy(false);
    }
  }
  const fingerprint = JSON.stringify([status?.revision, plan]);
  return (
    <details className="studio-review">
      <summary>定期模型分析（默认关闭）</summary>
      <p>
        对最近一轮已收集资料选取开头片段，生成候选案例，不代表读完全文。计划更改用于下一轮；当前轮固定预算，未知调用不会自动重发。结果仍需在案例库中由作者回读接受。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      {plan && (
        <fieldset disabled={disabled} className="studio-form-grid">
          <label>
            <input
              type="checkbox"
              checked={plan.enabled}
              onChange={(e) => setPlan({ ...plan, enabled: e.target.checked })}
            />
            启用收集后的模型分析
          </label>
          <label>
            定期分析模型
            <select
              value={plan.model}
              onChange={(e) => setPlan({ ...plan, model: e.target.value })}
            >
              <option value="unselected">选择已连接模型</option>
              {connection?.models?.map((m) => (
                <option key={m.id}>{m.id}</option>
              ))}
            </select>
          </label>
          <label>
            定期分析实验授权
            <select
              value={plan.profile_id}
              onChange={(e) => setPlan({ ...plan, profile_id: e.target.value })}
            >
              <option value={"0".repeat(32)}>先在选段研究中建立授权</option>
              {runtime?.experiments
                .filter(
                  (p) =>
                    p.active &&
                    p.configuration.models.includes(plan.model) &&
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
            onClick={() =>
              void act(async () => {
                const c = await api<Connection>("/connection");
                setConnection(c);
                setRuntime(await api(base + "/runtime"));
                if (!c.id || c.revision === undefined)
                  throw new Error("请先连接模型账户。");
                setPlan({
                  ...plan,
                  connection_id: c.id,
                  connection_revision: c.revision,
                });
                setNotice("已选当前账户，保存前请重新确认。");
              })
            }
          >
            关联当前账户并刷新授权
          </button>
          <p>
            固定账户：{plan.connection_id} · 连接版本 {plan.connection_revision}
          </p>
          <label>
            定期分析问题
            <textarea
              maxLength={4000}
              value={plan.question}
              onChange={(e) => setPlan({ ...plan, question: e.target.value })}
            />
          </label>
          <label>
            自动分析用量策略
            <select
              value={plan.mode}
              onChange={(e) => setPlan({ ...plan, mode: e.target.value })}
            >
              <option value="strict_plan_only">
                严格仅套餐：无支出保障时暂停
              </option>
              <option value="subscription">订阅调用：可能使用 credits</option>
              <option value="api">API 调用：使用独立付费额度</option>
            </select>
          </label>
          {Object.entries({
            max_calls: "每轮模型调用上限",
            max_input_tokens: "每轮估算输入上限",
            max_chapters: "每本选取章节数",
            chars_per_chapter: "每章开头选取字符数",
            max_runtime_seconds: "单次运行秒数上限",
          }).map(([key, label]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                min={1}
                value={plan[key as keyof Plan] as number}
                onChange={(e) =>
                  setPlan({ ...plan, [key]: Number(e.target.value) })
                }
              />
            </label>
          ))}
          <label>
            <input
              type="checkbox"
              checked={plan.acknowledge_unattended_usage}
              onChange={(e) =>
                setPlan({
                  ...plan,
                  acknowledge_unattended_usage: e.target.checked,
                })
              }
            />
            允许按所选用量策略无人值守调用，订阅模式可能消耗 credits
          </label>
          <label>
            <input
              type="checkbox"
              checked={confirmation === fingerprint}
              onChange={(e) =>
                setConfirmation(e.target.checked ? fingerprint : "")
              }
            />
            确认固定账户、选段范围和自动分析预算
          </label>
          <button
            disabled={confirmation !== fingerprint}
            onClick={() =>
              void act(async () => {
                let key = keys.current.get(fingerprint);
                if (!key) {
                  key = uid();
                  keys.current.set(fingerprint, key);
                }
                const saved = await api<Status>(url, "PUT", {
                  request_id: key,
                  expected_revision: status?.revision,
                  plan,
                  confirmed: true,
                });
                setStatus({ ...saved, jobs: status?.jobs ?? [] });
                setPlan(saved.plan);
                setConfirmation("");
                setNotice("定期分析计划已保存。");
              })
            }
          >
            保存定期分析计划
          </button>
          <button
            onClick={() =>
              void act(async () => {
                await api(url + "/check", "POST");
                setStatus(await api(url));
                setNotice("检查完成，未满足条件的任务保持暂停。");
              })
            }
          >
            检查最近一轮分析
          </button>
          <button
            onClick={() =>
              void act(async () => {
                setStatus(await api(url));
              })
            }
          >
            刷新分析记录
          </button>
        </fieldset>
      )}
      {status?.jobs.map((j) => (
        <div className="studio-card" key={j.id}>
          <p>
            {labels[j.state] ?? j.state} · {j.reason}
          </p>
          {j.selected_chapters !== undefined && (
            <p>
              选取 {j.selected_chapters}/{j.available_chapters} 章开头片段
            </p>
          )}
          {j.call_id && (
            <p>研究调用：{j.call_id}，可在下方研究调用记录恢复。</p>
          )}
        </div>
      ))}
    </details>
  );
}
