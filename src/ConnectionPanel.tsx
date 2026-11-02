import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, Link, Play, Square, X } from "lucide-react";
import { api, stream, type Connection } from "./api";
import PlainError from "./PlainError";

type Provider = {
  id: string;
  name: string;
  docs: string;
  note: string;
  manual: boolean;
};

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
  const [maxInput, setMaxInput] = useState(10000);
  const [apiKey, setApiKey] = useState("");
  const [apiLabel, setApiLabel] = useState("DeepSeek API");
  const [apiConfirmed, setApiConfirmed] = useState(false);
  const [apiRequest, setApiRequest] = useState(() => crypto.randomUUID());
  const [providers, setProviders] = useState<Provider[]>([]);
  const [providerId, setProviderId] = useState("deepseek");
  const [manualModel, setManualModel] = useState("");
  const selectedProvider = providers.find(
    (provider) => provider.id === providerId,
  );
  const isApi = connection?.auth_mode === "api_key";
  const controller = useRef<AbortController | null>(null);
  const activeAccount = useRef<string | undefined>(undefined);
  useEffect(() => {
    let disposed = false;
    void api<Provider[]>("/connection/providers")
      .then((value) => {
        if (!disposed) setProviders(value);
      })
      .catch((e) => {
        if (!disposed) setError(String(e));
      });
    const refresh = () =>
      api<Connection>("/connection")
        .then((value) => {
          if (!disposed) {
            if (activeAccount.current !== value.active_id) {
              activeAccount.current = value.active_id;
              setModel("");
              setUsage(false);
              setBudgetMode(
                value.auth_mode === "api_key" ? "api" : "subscription",
              );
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
        setBudgetMode(current.auth_mode === "api_key" ? "api" : "subscription");
        setOutput("");
        setStatus("未测试");
      }
      setConnection(current);
      setModel(current.models[0]?.id ?? "");
      return true;
    } catch (e) {
      setError(String(e));
      return false;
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
              "连接测试成功，已收到 AI 的完整回复。实际用量请查看服务商记录。",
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
        <span className="eyebrow">AI 设置</span>
        <h2 id="connection-title">连接一个 AI 写作助手</h2>
        <p className="muted">
          连接账户 → 选择 AI → 设置上限 → 测试。也可以先跳过，自己写作。
        </p>
        <div className="connection-route">
          <Link size={22} />
          <div>
            <strong>
              {isApi
                ? `${connection?.provider_name ?? "服务商"} 连接`
                : "ChatGPT 套餐连接"}
            </strong>
            <span>
              {isApi
                ? (connection?.billing_note ??
                  "使用服务商的 API 额度，以官方账单为准")
                : "通过官方页面登录，收费方式不会自动切换"}
            </span>
          </div>
          <span className="pill">
            {connection?.eligible
              ? isApi
                ? "密钥已保存"
                : "已授权"
              : "待验证"}
          </span>
        </div>
        <p className="connection-message" role="status">
          {connection?.message ?? "正在读取连接状态"}
        </p>
        {error && <PlainError error={error} />}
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
            登录 ChatGPT 账户 <ArrowUpRight size={17} />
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
        <details>
          <summary>选择其他 AI（支持多家服务商）</summary>
          <fieldset disabled={running || busy}>
            <label className="field-label">
              第一步：选择服务商
              <select
                aria-label="AI 服务商"
                value={providerId}
                onChange={(e) => {
                  setProviderId(e.target.value);
                  setApiLabel(
                    providers.find((item) => item.id === e.target.value)
                      ?.name ?? e.target.value,
                  );
                  setApiKey("");
                  setManualModel("");
                  setApiConfirmed(false);
                  setApiRequest(crypto.randomUUID());
                }}
              >
                {providers.map((provider) => (
                  <option key={provider.id} value={provider.id}>
                    {provider.name}
                  </option>
                ))}
              </select>
            </label>
            {selectedProvider && (
              <div className="provider-explainer">
                <strong>这次使用哪种额度</strong>
                <p>{selectedProvider.note}</p>
                <a
                  href={selectedProvider.docs}
                  target="_blank"
                  rel="noreferrer"
                >
                  查看官方开通说明 ↗
                </a>
              </div>
            )}
            <label className="field-label">
              连接名称
              <input
                aria-label="API 连接名称"
                maxLength={80}
                value={apiLabel}
                onChange={(e) => {
                  setApiLabel(e.target.value);
                  setApiConfirmed(false);
                  setApiRequest(crypto.randomUUID());
                }}
              />
            </label>
            <label className="field-label">
              第二步：粘贴服务商提供的密钥
              <input
                aria-label="API 密钥"
                type="password"
                autoComplete="off"
                maxLength={512}
                value={apiKey}
                onChange={(e) => {
                  setApiKey(e.target.value);
                  setApiConfirmed(false);
                  setApiRequest(crypto.randomUUID());
                }}
              />
            </label>
            {providerId !== "deepseek" && (
              <label className="field-label">
                {selectedProvider?.manual
                  ? "第三步：填写官方控制台中的文本模型名称"
                  : "模型名称（可不填，保存后自动读取）"}
                <input
                  aria-label="官方模型名称"
                  value={manualModel}
                  maxLength={200}
                  autoComplete="off"
                  placeholder="复制服务商页面上的模型名称"
                  onChange={(e) => {
                    setManualModel(e.target.value);
                    setApiConfirmed(false);
                    setApiRequest(crypto.randomUUID());
                  }}
                />
                <span className="muted">
                  填写后仍需点击“测试能否使用”，才能确认账户支持该模型。
                </span>
              </label>
            )}
            <label className="check-row">
              <input
                type="checkbox"
                checked={apiConfirmed}
                onChange={(e) => setApiConfirmed(e.target.checked)}
              />
              <span>
                我已了解上面的额度说明，同意添加此服务商连接；保存密钥不会发送正文。
              </span>
            </label>
            <button
              className="outline full"
              disabled={
                !apiConfirmed ||
                !apiKey ||
                !apiLabel.trim() ||
                (!!selectedProvider?.manual && !manualModel.trim())
              }
              onClick={() => {
                void action("/connection/api", {
                  api_key: apiKey,
                  label: apiLabel,
                  request_id: apiRequest,
                  confirmed: apiConfirmed,
                  provider_id: providerId,
                  model: manualModel.trim(),
                }).then((saved) => {
                  if (saved) {
                    setApiKey("");
                    setApiConfirmed(false);
                    setApiRequest(crypto.randomUUID());
                  }
                });
              }}
            >
              保存连接，继续设置使用上限
            </button>
          </fieldset>
        </details>
        <div className="small-rule" />
        <div className="button-row">
          <strong>检查 AI 能否正常使用</strong>
          <button
            className="quiet"
            disabled={!connection?.eligible || busy || running}
            onClick={() => void action("/connection/models")}
          >
            读取可用 AI
          </button>
        </div>
        <label className="field-label" htmlFor="model">
          选择要使用的 AI
        </label>
        <select
          id="model"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          disabled={running}
        >
          <option value="">请先登录账户，再读取可用 AI</option>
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
            {isApi
              ? "我同意使用此服务商的 API 额度进行测试，实际费用以官方记录为准。"
              : "我理解这次短请求可能使用套餐内用量或 credits；实际归属以官方记录为准。"}
          </span>
        </label>
        <div className="small-rule" />
        <label className="field-label">
          这轮最多使用几次 AI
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
          这轮发送内容的上限（AI 计费单位，并非字数）
          <input
            aria-label="本轮输入预算"
            type="number"
            min={1}
            max={10000000}
            value={maxInput}
            disabled={running || busy}
            onChange={(e) => setMaxInput(Number(e.target.value))}
          />
        </label>
        <label className="field-label">
          允许的收费方式
          <select
            aria-label="用量策略"
            value={budgetMode}
            disabled={running || busy}
            onChange={(e) => setBudgetMode(e.target.value)}
          >
            {isApi ? (
              <option value="api">API 独立计费</option>
            ) : (
              <>
                <option value="subscription">
                  使用订阅账户，可能消耗账户积分
                </option>
                <option value="strict_plan_only">
                  只用套餐内额度（目前无法保证，选择后会暂停生成）
                </option>
              </>
            )}
          </select>
        </label>
        <button
          className="outline full"
          disabled={
            !connection?.eligible ||
            busy ||
            running ||
            (budgetMode !== "strict_plan_only" && !usage)
          }
          onClick={() =>
            void action("/connection/budget", {
              max_calls: maxCalls,
              max_input_tokens: maxInput,
              mode: budgetMode,
              acknowledge_credits: !isApi && usage,
              acknowledge_api: isApi && usage,
            })
          }
        >
          {connection?.usage_policy?.configured
            ? "重新开始一轮使用额度"
            : "保存使用上限"}
        </button>
        <p className="note">
          {connection?.usage_policy?.configured
            ? `本轮已用或预留 ${connection.usage_policy.calls_used_or_reserved} / ${connection.usage_policy.max_calls} 次。`
            : "尚未设置本地预算。"}
          {isApi
            ? " API 单次输出最多 8192 token，任务上限更小时按任务限制；账户余额和实际费用未知。"
            : " 套餐余量和费用归属未知。严格仅套餐模式会暂停请求。"}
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
          {running ? "停止测试" : "测试能否使用"}
        </button>
        <div className="probe-output">
          {output || "只发送固定句子：只回复“墨境连接测试完成。”"}
        </div>
        <p className="note" role="status">
          <Check size={13} /> {status}
        </p>
        <details>
          <summary>费用与连接说明</summary>
          <p className="note">
            登录信息加密保存在本机。使用上限只约束墨境内的调用，实际费用以服务商为准。
            停止读取不保证立即停止计费。断开账户时会尝试撤销授权，未确认时会显示提示。
          </p>
        </details>
      </section>
    </div>
  );
}
