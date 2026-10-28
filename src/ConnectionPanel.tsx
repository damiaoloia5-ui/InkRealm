import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, Link, Play, Square, X } from "lucide-react";
import { api, stream, type Connection } from "./api";

export default function ConnectionPanel({ onClose }: { onClose: () => void }) {
  const [connection, setConnection] = useState<Connection>();
  const [error, setError] = useState("");
  const [model, setModel] = useState("");
  const [usage, setUsage] = useState(false);
  const [output, setOutput] = useState("");
  const [status, setStatus] = useState("未测试");
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [maxCalls, setMaxCalls] = useState(10);
  const [budgetMode, setBudgetMode] = useState("subscription");
  const controller = useRef<AbortController | null>(null);
  const activeAccount = useRef<string | undefined>(undefined);
  useEffect(() => {
    let disposed = false;
    const refresh = () =>
      api<Connection>("/connection")
        .then((value) => {
          if (!disposed) {
            if (activeAccount.current !== value.active_id) {
              activeAccount.current = value.active_id;
              setModel("");
              setUsage(false);
              setOutput("");
              setStatus("未测试");
            }
            setConnection(value);
          }
        })
        .catch((e) => {
          if (!disposed) setError(String(e));
        });
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => {
      disposed = true;
      clearInterval(timer);
      controller.current?.abort();
    };
  }, []);
  async function action(path: string, body?: unknown) {
    setError("");
    setBusy(true);
    try {
      await api(path, "POST", body);
      const current = await api<Connection>("/connection");
      if (activeAccount.current !== current.active_id) {
        activeAccount.current = current.active_id;
        setUsage(false);
        setOutput("");
        setStatus("未测试");
      }
      setConnection(current);
      setModel(current.models[0]?.id ?? "");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function probe() {
    controller.current = new AbortController();
    setOutput("");
    setStatus("正在连接");
    setRunning(true);
    setError("");
    try {
      await stream(
        "/connection/probe",
        controller.current.signal,
        (event) => {
          if (event.type === "delta") setOutput((v) => v + (event.text ?? ""));
          if (event.type === "completed")
            setStatus(
              `已收到完整终态 · ${event.request_id ?? "未返回请求 ID"} · 用量 ${JSON.stringify(event.usage ?? "未知")}`,
            );
          if (event.type === "failed" || event.type === "incomplete")
            setStatus(event.message ?? "未完成");
        },
        { model, acknowledge_usage: usage },
      );
    } catch (e) {
      setStatus(
        controller.current.signal.aborted
          ? "已停止读取 · 实际用量未知"
          : String(e),
      );
    } finally {
      setRunning(false);
    }
  }
  return (
    <div className="modal-scrim">
      <section
        className="dialog connection-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="connection-title"
      >
        <button
          className="dialog-close icon-button"
          aria-label="关闭连接设置"
          onClick={onClose}
        >
          <X size={20} />
        </button>
        <span className="eyebrow">模型连接</span>
        <h2 id="connection-title">
          用你已有的订阅，
          <br />
          打开创作的下一步。
        </h2>
        <p className="muted">
          通过官方页面授权，凭据由当前 Windows
          用户加密保存。登录后仍需确认预算，再运行固定短测试。
        </p>
        <div className="connection-route">
          <Link size={22} />
          <div>
            <strong>ChatGPT 套餐连接</strong>
            <span>官方 OAuth · 无 API 自动替代</span>
          </div>
          <span className="pill">
            {connection?.eligible ? "已授权" : "待验证"}
          </span>
        </div>
        <p className="connection-message" role="status">
          {connection?.message ?? "正在读取连接状态"}
        </p>
        {error && (
          <p role="alert" className="error-text">
            {error}
          </p>
        )}
        {!!connection?.profiles?.length && (
          <label className="field-label">
            已保存的账户
            <select
              aria-label="已保存的账户"
              value={connection.active_id ?? ""}
              disabled={running || busy}
              onChange={(e) => {
                setModel("");
                setOutput("");
                setStatus("未测试");
                void action("/connection/select", {
                  profile_id: e.target.value,
                });
              }}
            >
              {connection.profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.label} · {profile.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="button-row">
          <button
            className="primary"
            disabled={running || busy}
            onClick={() => void action("/connection/login")}
          >
            Continue with ChatGPT <ArrowUpRight size={17} />
          </button>
          {connection?.state !== "disconnected" && (
            <button
              className="quiet"
              disabled={running || busy}
              onClick={() => void action("/connection/disconnect")}
            >
              断开此账户
            </button>
          )}
          {!!connection?.profiles?.length && (
            <button
              className="quiet"
              disabled={running || busy}
              onClick={() =>
                void action("/connection/login", { new_account: true })
              }
            >
              添加账户
            </button>
          )}
        </div>
        <div className="small-rule" />
        <div className="button-row">
          <strong>最小请求验证</strong>
          <button
            className="quiet"
            disabled={!connection?.eligible || busy || running}
            onClick={() => void action("/connection/models")}
          >
            查询可用模型
          </button>
        </div>
        <label className="field-label" htmlFor="model">
          账户返回的模型
        </label>
        <select
          id="model"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          disabled={running}
        >
          <option value="">先授权并查询模型</option>
          {connection?.models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
        <label className="check-row">
          <input
            type="checkbox"
            checked={usage}
            onChange={(e) => setUsage(e.target.checked)}
            disabled={running}
          />
          <span>
            我理解这次短请求可能使用套餐内用量或
            credits；实际归属以官方记录为准。
          </span>
        </label>
        <div className="small-rule" />
        <label className="field-label">
          本轮调用上限
          <input
            aria-label="本轮调用上限"
            type="number"
            min="1"
            max="1000"
            value={maxCalls}
            disabled={running || busy}
            onChange={(e) => setMaxCalls(Number(e.target.value))}
          />
        </label>
        <label className="field-label">
          用量策略
          <select
            aria-label="用量策略"
            value={budgetMode}
            disabled={running || busy}
            onChange={(e) => setBudgetMode(e.target.value)}
          >
            <option value="subscription">订阅连接 · 可能使用 credits</option>
            <option value="strict_plan_only">严格仅套餐 · 暂不支持派发</option>
          </select>
        </label>
        <button
          className="outline full"
          disabled={
            !connection?.eligible ||
            busy ||
            running ||
            (budgetMode === "subscription" && !usage)
          }
          onClick={() =>
            void action("/connection/budget", {
              max_calls: maxCalls,
              max_input_tokens: 10000,
              mode: budgetMode,
              acknowledge_credits: usage,
            })
          }
        >
          {connection?.usage_policy?.configured
            ? "开始新的本地预算"
            : "设置本地预算"}
        </button>
        <p className="note">
          {connection?.usage_policy?.configured
            ? `本轮已用或预留 ${connection.usage_policy.calls_used_or_reserved} / ${connection.usage_policy.max_calls} 次。`
            : "尚未设置本地预算。"}
          输入预算为 10000 个估算
          token；套餐余量和费用归属未知。严格仅套餐模式会暂停请求。
        </p>
        {connection?.usage_policy?.paused && (
          <p className="error-text" role="status">
            此预算已暂停，请检查账户用量后再决定是否建立新预算。
          </p>
        )}
        {connection?.usage_policy?.pending.map((call) => (
          <div key={call.id} className="note">
            <p>
              未结束记录 · {call.model} · {call.state}
              。确认前不会再次派发，实际用量可能未知。
            </p>
            <button
              className="outline full"
              disabled={running || busy}
              onClick={() =>
                void action("/connection/resolve-interrupted", {
                  call_id: call.id,
                  approved: true,
                })
              }
            >
              确认中断用量未知，不重发
            </button>
          </div>
        ))}
        <button
          className="outline full"
          disabled={
            !running &&
            (!usage ||
              !model ||
              !connection?.eligible ||
              busy ||
              !connection?.usage_policy?.configured ||
              connection.usage_policy.paused ||
              connection.usage_policy.mode === "strict_plan_only" ||
              Boolean(connection.usage_policy.pending.length))
          }
          onClick={() => (running ? controller.current?.abort() : void probe())}
        >
          {running ? <Square size={16} /> : <Play size={16} />}
          {running ? "停止读取" : "发送固定短测试"}
        </button>
        <div className="probe-output">
          {output || "只发送固定句子：只回复“墨境连接测试完成。”"}
        </div>
        <p className="note" role="status">
          <Check size={13} /> {status}
        </p>
        <p className="note">
          连接预算约束本应用调用，不代表锁定官方额度。停止读取也不保证服务端立即停止计费。断开账户时会尝试远端撤销，结果未确认会明确提示。
        </p>
      </section>
    </div>
  );
}
