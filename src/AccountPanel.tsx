import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import "./account.css";

type AccountStatus = {
  configured: boolean;
  secure: boolean;
  signed_in: boolean;
  email: string;
};
type LoginSession = {
  id: string;
  expires: number;
  revoked: number;
  current: boolean;
};
const names: Record<string, string> = {
  login: "登录",
  register: "注册",
  "resend-verification": "重发验证邮件",
  "reset-request": "找回密码",
  "change-password": "修改密码",
  delete: "注销账号",
};

export default function AccountPanel() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<AccountStatus>();
  const [mode, setMode] = useState("login");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [sessions, setSessions] = useState<LoginSession[]>([]);
  const dialog = useRef<HTMLDialogElement>(null);
  const entry = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    dialog.current?.showModal();
    let active = true;
    void api<AccountStatus>("/cloud/status")
      .then((value) => {
        if (active) setStatus(value);
      })
      .catch((error) => {
        if (active) setMessage(String(error));
      });
    return () => {
      active = false;
    };
  }, [open]);
  function close() {
    if (busy) return;
    dialog.current?.close();
    setOpen(false);
    setMessage("");
    setSessions([]);
    setMode("login");
    entry.current?.focus();
  }
  async function run(action: string, payload: Record<string, string> = {}) {
    setBusy(true);
    setMessage("");
    try {
      const result = await api<{
        server_revoked?: boolean;
        items?: LoginSession[];
      }>(`/cloud/account/${action}`, "POST", payload);
      if (result.items) setSessions(result.items);
      else setSessions([]);
      setStatus(await api<AccountStatus>("/cloud/status"));
      setMessage(
        action === "logout" && result.server_revoked === false
          ? "已退出本机。服务器暂时无法连接，原登录将在到期后失效，也可从其他设备撤销。"
          : ["register", "reset-request", "resend-verification"].includes(
                action,
              )
            ? "申请已提交。若账号符合条件，将收到邮件；请检查收件箱和垃圾邮件。"
            : action === "delete"
              ? "账号已注销，电脑里的作品和资料库密码保持不变。"
              : action === "sessions"
                ? "已刷新登录记录。"
                : "操作已完成。",
      );
      if (action !== "sessions") setMode("login");
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        className="account-entry"
        ref={entry}
        onClick={() => setOpen(true)}
      >
        我的账号
      </button>
      {open && (
        <dialog
          className="account-dialog"
          ref={dialog}
          onCancel={(event) => {
            event.preventDefault();
            close();
          }}
        >
          <header>
            <h2>我的墨境账号</h2>
            <button aria-label="关闭账号窗口" disabled={busy} onClick={close}>
              关闭
            </button>
          </header>
          <p>
            账号用于查看服务消息和管理自愿提交的反馈。不登录也能写作，作品不会自动上传。
          </p>
          <p className="account-note">
            这里的账号密码与资料库解锁密码分别管理。写作助手的连接请到“连接
            AI”设置。
          </p>
          {!status ? (
            <p>正在读取账号状态…</p>
          ) : !status.configured ? (
            <p>
              账号服务尚未开放。你现在可以继续在本地创作，服务开放后将在这里提供登录。
            </p>
          ) : !status.secure ? (
            <p>请先启用加密资料库，保护本机保存的登录信息。</p>
          ) : (
            <>
              {status.signed_in ? (
                <>
                  <p>
                    本机保存的账号：<strong>{status.email}</strong>
                  </p>
                  <p>联网操作时会重新检查登录状态。</p>
                  <div className="account-actions">
                    <button
                      disabled={busy}
                      onClick={() => void run("sessions")}
                    >
                      查看登录记录
                    </button>
                    <button
                      disabled={busy}
                      onClick={() => setMode("change-password")}
                    >
                      修改密码
                    </button>
                    <button disabled={busy} onClick={() => void run("logout")}>
                      退出登录
                    </button>
                    <button disabled={busy} onClick={() => setMode("delete")}>
                      注销账号
                    </button>
                  </div>
                </>
              ) : (
                <nav aria-label="账号操作" className="account-actions">
                  {[
                    "login",
                    "register",
                    "reset-request",
                    "resend-verification",
                  ].map((value) => (
                    <button
                      key={value}
                      disabled={busy}
                      aria-pressed={mode === value}
                      onClick={() => {
                        setMode(value);
                        setMessage("");
                      }}
                    >
                      {names[value]}
                    </button>
                  ))}
                </nav>
              )}
              {(!status.signed_in ||
                ["delete", "change-password"].includes(mode)) && (
                <form
                  key={mode}
                  onSubmit={(event) => {
                    event.preventDefault();
                    const form = event.currentTarget;
                    const data = new FormData(form);
                    const payload = Object.fromEntries(
                      ["email", "password", "new_password"].map((key) => [
                        key,
                        String(data.get(key) || ""),
                      ]),
                    );
                    form.reset();
                    void run(mode, payload);
                  }}
                >
                  <h3>{names[mode]}</h3>
                  {!status.signed_in && (
                    <label>
                      邮箱
                      <input
                        type="email"
                        name="email"
                        required
                        autoComplete="username"
                        maxLength={254}
                      />
                    </label>
                  )}
                  {!["reset-request", "resend-verification"].includes(mode) && (
                    <label>
                      {mode === "delete" || mode === "change-password"
                        ? "当前账号密码"
                        : "账号密码（至少 12 个字符）"}
                      <input
                        type="password"
                        name="password"
                        required
                        minLength={12}
                        maxLength={200}
                        autoComplete={
                          mode === "register"
                            ? "new-password"
                            : "current-password"
                        }
                      />
                    </label>
                  )}
                  {mode === "change-password" && (
                    <label>
                      新密码
                      <input
                        type="password"
                        name="new_password"
                        required
                        minLength={12}
                        maxLength={200}
                        autoComplete="new-password"
                      />
                    </label>
                  )}
                  {mode === "delete" && (
                    <label className="account-warning">
                      <input type="checkbox" required />
                      我确认注销云端账号，删除提交的反馈和云端个人资料。此操作不可撤销，本地小说不受影响。
                    </label>
                  )}
                  <button disabled={busy}>
                    {busy ? "正在处理…" : names[mode]}
                  </button>
                </form>
              )}
              {sessions.length > 0 && (
                <section>
                  <h3>登录记录</h3>
                  <p>
                    发现不认识的登录，可立即让它退出。到期时间按本机时区显示。
                  </p>
                  {sessions.map((item) => (
                    <div className="account-session" key={item.id}>
                      <span>
                        {item.current ? "当前设备" : "其他登录"} ·{" "}
                        {item.revoked
                          ? "已退出"
                          : `到期 ${new Date(item.expires * 1000).toLocaleString()}`}
                      </span>
                      <button
                        disabled={busy || Boolean(item.revoked)}
                        onClick={async () => {
                          setBusy(true);
                          try {
                            await api(`/cloud/sessions/${item.id}`, "DELETE");
                            if (item.current) await run("logout");
                            else await run("sessions");
                          } catch (error) {
                            setMessage(String(error));
                          } finally {
                            setBusy(false);
                          }
                        }}
                      >
                        让它退出
                      </button>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
          <p role="status" aria-live="polite">
            {message}
          </p>
        </dialog>
      )}
    </>
  );
}
