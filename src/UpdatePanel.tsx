import { useCallback, useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { api } from "./api";

type Preferences = {
  auto_check: boolean;
  auto_download: boolean;
  install_on_exit: boolean;
  channel: string;
};
type UpdateState = {
  configured: boolean;
  current_version: string;
  preferences: Preferences;
  release?: { version: string; notes: string; size: number };
  running: boolean;
  downloaded_bytes: number;
  state: string;
  error: string;
  last_checked?: number;
};

export default function UpdatePanel({ canRestart }: { canRestart: boolean }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<UpdateState>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const entry = useRef<HTMLButtonElement>(null);
  const restartBusy = useRef(false);
  const load = useCallback(async () => {
    const value = await api<UpdateState>("/cloud/updates/status");
    setStatus(value);
    return value;
  }, []);
  useEffect(() => {
    let alive = true;
    const check = async () => {
      try {
        const current = await api<UpdateState>("/cloud/updates/status");
        if (!alive) return;
        setStatus(current);
        if (
          current.configured &&
          current.preferences.auto_check &&
          !current.running
        ) {
          const next = await api<UpdateState>("/cloud/updates/check", "POST");
          if (!alive) return;
          setStatus(next);
          if (
            next.release &&
            next.preferences.auto_download &&
            !["prepared", "pending_health"].includes(next.state)
          ) {
            const download = await api<UpdateState>(
              "/cloud/updates/download",
              "POST",
            );
            if (alive) setStatus(download);
          }
        }
      } catch {
        /* Automatic service checks never interrupt writing. Manual checks show errors. */
      }
    };
    void check();
    const interval = window.setInterval(() => void check(), 60 * 60 * 1000);
    return () => {
      alive = false;
      clearInterval(interval);
    };
  }, []);
  useEffect(() => {
    if (!status?.running) return;
    const timer = window.setInterval(() => {
      void load().catch(() => {});
    }, 1500);
    return () => clearInterval(timer);
  }, [status?.running, load]);
  useEffect(() => {
    if (open) dialog.current?.showModal();
  }, [open]);
  const install = useCallback(async () => {
    if (restartBusy.current) return;
    setOpen(true);
    if (!canRestart) {
      setMessage("请先保存并返回书库，结束正在进行的生成任务，再更新。");
      return;
    }
    if (!isTauri()) {
      setMessage("浏览器预览不能替换桌面程序，请使用便携桌面版。");
      return;
    }
    restartBusy.current = true;
    setBusy(true);
    setMessage("正在确认保存状态和发布状态…");
    try {
      const permit = await api<{ ticket: string }>(
        "/cloud/updates/authorize-install",
        "POST",
      );
      await invoke("install_update", { ticket: permit.ticket });
    } catch (error) {
      await api("/cloud/updates/cancel-install", "POST").catch(() => {});
      setMessage(String(error));
    } finally {
      restartBusy.current = false;
      setBusy(false);
    }
  }, [canRestart]);
  useEffect(() => {
    if (
      !isTauri() ||
      !canRestart ||
      !status?.preferences.install_on_exit ||
      status.state !== "prepared"
    )
      return;
    let stop: (() => void) | undefined,
      disposed = false;
    void getCurrentWindow()
      .onCloseRequested((event) => {
        event.preventDefault();
        void install();
      })
      .then((unlisten) => {
        if (disposed) unlisten();
        else stop = unlisten;
      });
    return () => {
      disposed = true;
      stop?.();
    };
  }, [canRestart, status?.preferences.install_on_exit, status?.state, install]);
  async function action(name: "check" | "download") {
    setBusy(true);
    setMessage("");
    try {
      setStatus(await api<UpdateState>(`/cloud/updates/${name}`, "POST"));
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  async function change(patch: Partial<Preferences>) {
    if (!status) return;
    setBusy(true);
    try {
      setStatus(
        await api<UpdateState>("/cloud/updates/preferences", "PUT", {
          ...status.preferences,
          ...patch,
        }),
      );
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  function close() {
    if (busy) return;
    dialog.current?.close();
    setOpen(false);
    entry.current?.focus();
  }
  return (
    <>
      <button
        className="update-entry"
        ref={entry}
        onClick={() => {
          setOpen(true);
          void load().catch((error) => setMessage(String(error)));
        }}
      >
        {status?.state === "prepared" ? "新版本已准备好" : "软件更新"}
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
            <h2>软件更新</h2>
            <button disabled={busy} onClick={close}>
              关闭
            </button>
          </header>
          <p>
            当前版本：{status?.current_version || "正在读取"}
            。更新只替换程序，作品留在原来的加密资料库。
          </p>
          {!status?.configured ? (
            <p>
              自动更新尚未开放。正式发布服务和签名配置就绪后才能使用，不会下载未知来源的程序。
            </p>
          ) : (
            <>
              <div className="account-actions">
                <button
                  disabled={busy || status.running}
                  onClick={() => void action("check")}
                >
                  检查新版本
                </button>
              </div>
              {status.release ? (
                <article>
                  <h3>发现 {status.release.version}</h3>
                  <p className="notice-body">{status.release.notes}</p>
                  <p>
                    下载大小约 {(status.release.size / 1024 / 1024).toFixed(1)}{" "}
                    MB
                  </p>
                  {status.running ? (
                    <>
                      <progress
                        value={status.downloaded_bytes}
                        max={status.release.size}
                      />
                      <p>
                        正在下载{" "}
                        {(status.downloaded_bytes / 1024 / 1024).toFixed(1)}{" "}
                        MB，可以继续写作。
                      </p>
                    </>
                  ) : status.state === "prepared" ? (
                    <>
                      <p>已完成签名和完整性检查。</p>
                      <button
                        disabled={busy || !canRestart}
                        onClick={() => void install()}
                      >
                        重启并更新
                      </button>
                      {!canRestart && (
                        <p>
                          请先保存并返回书库，完成或处理正在进行的生成任务。
                        </p>
                      )}
                    </>
                  ) : (
                    <button
                      disabled={busy}
                      onClick={() => void action("download")}
                    >
                      下载更新
                    </button>
                  )}
                </article>
              ) : (
                <p>
                  {status.last_checked
                    ? "暂无可安装的新版本。"
                    : "还没有检查更新。"}
                </p>
              )}
            </>
          )}
          {status && (
            <fieldset disabled={busy || status.running}>
              <legend>更新方式</legend>
              <label>
                <input
                  type="checkbox"
                  checked={status.preferences.auto_check}
                  onChange={(event) =>
                    void change({ auto_check: event.target.checked })
                  }
                />
                自动检查正式更新（只发送版本相关请求）
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={status.preferences.auto_download}
                  onChange={(event) =>
                    void change({ auto_download: event.target.checked })
                  }
                />
                发现更新后自动下载
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={status.preferences.install_on_exit}
                  onChange={(event) =>
                    void change({ install_on_exit: event.target.checked })
                  }
                />
                回到书库后退出软件时，安装已准备好的更新
              </label>
              <label>
                更新通道
                <select
                  value={status.preferences.channel}
                  onChange={(event) =>
                    void change({ channel: event.target.value })
                  }
                >
                  <option value="stable">正式版</option>
                  <option value="preview">体验版（自愿试用）</option>
                </select>
              </label>
            </fieldset>
          )}
          <details>
            <summary>更新中断后怎么办？</summary>
            <p>
              保留整个软件文件夹并重新打开墨境，恢复助手会检查未完成的替换。主程序无法打开时，关闭墨境后运行同文件夹中的
              inkrealm-update.exe。无法恢复时使用官方完整包，并保留原
              UserData；不要删除原资料。
            </p>
            <p>
              只有新窗口和引擎启动、资料库解锁并读取成功后，才确认更新成功。首次解锁前不会自动迁移资料。
            </p>
          </details>
          <p role="status">{message || status?.error}</p>
        </dialog>
      )}
    </>
  );
}
