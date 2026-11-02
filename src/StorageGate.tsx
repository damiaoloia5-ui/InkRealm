import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { BookKey, ArrowRight, FolderLock } from "lucide-react";
import { api } from "./api";
import PlainError from "./PlainError";

export type StorageStatus = {
  app_version?: string;
  engine_protocol?: number;
  status: string;
  data_directory: string;
  vault_exists?: boolean;
  legacy_present?: boolean;
  encrypted?: boolean;
};

export default function StorageGate({
  status,
  onOpened,
}: {
  status: StorageStatus;
  onOpened: () => void;
}) {
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [source, setSource] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [choices, setChoices] = useState<string[]>([]);
  const [choice, setChoice] = useState("");
  useEffect(() => {
    if (!isTauri()) return;
    void invoke<string[]>("workspace_choices")
      .then(setChoices)
      .catch((e) => setError(String(e)));
  }, []);
  const create = !status.vault_exists;
  async function open() {
    setBusy(true);
    setError("");
    try {
      await api("/storage/unlock", "POST", {
        password,
        create,
        source: source.trim(),
      });
      setPassword("");
      setRepeat("");
      onOpened();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="storage-welcome">
      <div className="storage-intro">
        <span className="eyebrow">墨境 · 你的私人书房</span>
        <h1>
          故事属于你，
          <br />
          也只向你展开。
        </h1>
        <p>
          作品、资料和历史记录都留在这个软件文件夹里。解锁后即可写作，关闭软件后再次打开需要输入密码。
        </p>
        <div className="storage-promise">
          <FolderLock size={24} />
          <span>
            正文与资料加密保存
            <br />
            <small>搬家时，请复制整个软件文件夹。</small>
          </span>
        </div>
      </div>
      <form
        className="storage-unlock"
        onSubmit={(e) => {
          e.preventDefault();
          void open();
        }}
      >
        <BookKey size={30} aria-hidden="true" />
        <h2>{create ? "建立你的加密书房" : "欢迎回到书房"}</h2>
        <p>
          {create
            ? "先设置一个资料库密码，以后用它打开作品。"
            : "输入资料库密码，继续上次的创作。"}
        </p>
        {status.legacy_present ? (
          <p role="alert">
            此目录含旧版资料。请把新版软件解压到一个新文件夹，在首次设置中迁移旧资料。原文件不会被覆盖。
          </p>
        ) : (
          <>
            <label className="field-label">
              资料库密码
              <input
                type="password"
                autoComplete="off"
                minLength={10}
                maxLength={200}
                autoFocus
                value={password}
                disabled={busy}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            {create && (
              <>
                <label className="field-label">
                  再输入一次密码
                  <input
                    type="password"
                    autoComplete="off"
                    value={repeat}
                    maxLength={200}
                    disabled={busy}
                    onChange={(e) => setRepeat(e.target.value)}
                  />
                </label>
                <p className="storage-important">
                  至少 10
                  个字符。请妥善保管：忘记密码将无法恢复作品，软件没有万能解锁密码。
                </p>
                <details>
                  <summary>已有旧版墨境资料？从这里迁移</summary>
                  <label className="field-label">
                    旧资料文件夹的完整路径
                    <input
                      value={source}
                      disabled={busy}
                      onChange={(e) => setSource(e.target.value)}
                      placeholder="复制旧版首页显示的资料保存位置"
                    />
                  </label>
                  <p>
                    先关闭旧版。复制到新书房并加密，原目录保留。自动任务会暂停。
                  </p>
                </details>
              </>
            )}
            <button
              className="primary full"
              type="submit"
              disabled={
                busy || password.length < 10 || (create && password !== repeat)
              }
            >
              {busy
                ? "正在安全打开…"
                : create
                  ? "建立书房，开始写作"
                  : "解锁书房"}
              <ArrowRight size={18} />
            </button>
          </>
        )}
        {error && <PlainError error={error} />}
        {choices.length > 1 && (
          <details>
            <summary>打开另一个已恢复的书房</summary>
            <label className="field-label">
              选择书房
              <select
                value={choice}
                disabled={busy}
                onChange={(e) => setChoice(e.target.value)}
              >
                <option value="">请选择</option>
                {choices.map((path, index) => (
                  <option key={path} value={path}>
                    {index === 0 && /[\\/]workspace$/.test(path)
                      ? "原书房"
                      : `恢复副本 ${index}`}{" "}
                    · {path.split(/[\\/]/).at(-1)}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={busy || !choice}
              onClick={() => {
                setBusy(true);
                void invoke("open_workspace", { path: choice })
                  .then(() => window.location.reload())
                  .catch((e) => {
                    setError(String(e));
                    setBusy(false);
                  });
              }}
            >
              打开所选书房
            </button>
          </details>
        )}
        <details className="storage-location">
          <summary>资料保存在哪里</summary>
          <p>{status.data_directory}</p>
          <p>
            软件只能保护它保存的文件；系统交换文件、截屏及主动复制出的文字不在此范围内。
          </p>
        </details>
      </form>
    </main>
  );
}
