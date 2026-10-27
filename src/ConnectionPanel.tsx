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
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    let disposed = false;
    const refresh = () =>
      api<Connection>("/connection")
        .then((value) => {
          if (!disposed) setConnection(value);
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
  async function action(path: string) {
    setError("");
    setBusy(true);
    try {
      await api(path, "POST");
      const current = await api<Connection>("/connection");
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
          通过官方页面授权。当前为连接原型：登录不会自动发送小说，也不会自动测试推理。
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
              清除本地会话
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
        <button
          className="outline full"
          disabled={
            !running && (!usage || !model || !connection?.eligible || busy)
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
          退出后清除内存令牌；自动续期和安全持久化在 M2
          实现。本地清除不等于远端撤销授权。
        </p>
      </section>
    </div>
  );
}
