import { useEffect, useState } from "react";
import { api } from "./api";
import { invoke, isTauri } from "@tauri-apps/api/core";

export default function WorkspaceBackupPanel({
  onBusy,
}: {
  onBusy: (busy: boolean) => void;
}) {
  const [directory, setDirectory] = useState("");
  const [available, setAvailable] = useState(false);
  const [encrypted, setEncrypted] = useState(false);
  const [target, setTarget] = useState("");
  const [source, setSource] = useState("");
  const [restoreTarget, setRestoreTarget] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [restoreConfirmed, setRestoreConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [restored, setRestored] = useState("");
  const [backups, setBackups] = useState<
    { directory: string; created_at: number }[]
  >([]);
  useEffect(() => {
    let live = true;
    void api<{
      directory: string;
      available: boolean;
      encrypted?: boolean;
      backups?: { directory: string; created_at: number }[];
      suggested_backup?: string;
      suggested_restore?: string;
    }>("/workspace/backup-status")
      .then((value) => {
        if (live) {
          setDirectory(value.directory);
          setAvailable(value.available);
          setEncrypted(Boolean(value.encrypted));
          setBackups(value.backups ?? []);
          if (value.backups?.length) setSource(value.backups[0].directory);
          if (value.suggested_backup) setTarget(value.suggested_backup);
          if (value.suggested_restore)
            setRestoreTarget(value.suggested_restore);
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, []);
  async function run(task: () => Promise<string>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await task());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  return (
    <section className="studio-panel">
      <h2>整库备份与恢复</h2>
      <p>
        备份全部已保存作品、原稿和版本、研究资料、案例、模型调用与评审记录。尚未保存的输入不在备份中。
      </p>
      <p>
        账号登录凭据不随备份复制。恢复会暂停自动任务和已有实验授权，需要重新登录并确认用量。
      </p>
      <p>
        当前工作区：
        <code style={{ overflowWrap: "anywhere" }}>
          {directory || "读取中…"}
        </code>
      </p>
      {error && (
        <p role="alert" className="studio-alert">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" style={{ overflowWrap: "anywhere" }}>
          {notice}
        </p>
      )}
      <fieldset disabled={busy}>
        <legend>创建完整备份</legend>
        <p>
          已为便携版准备好软件文件夹内的位置，确认后即可备份。内容仍然加密。备份期间短暂暂停写入，正在调用
          AI 时不能备份。
        </p>
        <label>
          新备份目录
          <input
            value={target}
            readOnly={encrypted}
            onChange={(e) => {
              setTarget(e.target.value);
              setConfirmed(false);
              setNotice("");
            }}
            placeholder="D:\\作品备份\\墨境-日期"
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(e) => setConfirmed(e.target.checked)}
          />
          确认将全部已保存内容备份到上述新目录
        </label>
        <button
          disabled={!available || !target.trim() || !confirmed}
          onClick={() =>
            void run(async () => {
              const value = await api<{ backup: string; files: number }>(
                "/workspace/backup",
                "POST",
                { target: target.trim(), confirmed: true },
              );
              setSource(value.backup);
              setRestoreConfirmed(false);
              setConfirmed(false);
              setBackups((old) => [
                { directory: value.backup, created_at: Date.now() / 1000 },
                ...old,
              ]);
              setTarget(
                value.backup.replace(
                  /[^\\/]+$/,
                  crypto.randomUUID().replaceAll("-", ""),
                ),
              );
              return `完整备份已保存：${value.backup}（${value.files} 个文件）。可继续校验或恢复。`;
            })
          }
        >
          创建整库备份
        </button>
      </fieldset>
      <fieldset disabled={busy}>
        <legend>校验与恢复</legend>
        {!!backups.length && (
          <label>
            选择已保存的备份
            <select
              value={
                backups.some((item) => item.directory === source) ? source : ""
              }
              onChange={(e) => {
                setSource(e.target.value);
                setRestoreConfirmed(false);
                setNotice("");
              }}
            >
              <option value="">也可以在下方填写其他备份位置</option>
              {backups.map((item) => (
                <option key={item.directory} value={item.directory}>
                  {new Date(item.created_at * 1000).toLocaleString()}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          已有备份目录
          <input
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              setRestoreConfirmed(false);
              setNotice("");
            }}
          />
        </label>
        <button
          disabled={!source.trim()}
          onClick={() =>
            void run(async () => {
              const value = await api<{ files: number }>(
                "/workspace/verify-backup",
                "POST",
                { source: source.trim() },
              );
              return `备份校验通过：${value.files} 个文件，内容指纹、数据库结构和关联完整。`;
            })
          }
        >
          校验完整备份
        </button>
        <label>
          新恢复目录
          <input
            value={restoreTarget}
            readOnly={encrypted}
            onChange={(e) => {
              setRestoreTarget(e.target.value);
              setRestoreConfirmed(false);
              setNotice("");
            }}
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={restoreConfirmed}
            onChange={(e) => setRestoreConfirmed(e.target.checked)}
          />
          确认恢复到新目录，并暂停自动任务和旧授权
        </label>
        <button
          disabled={
            !source.trim() || !restoreTarget.trim() || !restoreConfirmed
          }
          onClick={() =>
            void run(async () => {
              const value = await api<{ restored: string }>(
                "/workspace/restore-backup",
                "POST",
                {
                  source: source.trim(),
                  target: restoreTarget.trim(),
                  confirmed: true,
                },
              );
              setRestoreConfirmed(false);
              setRestored(value.restored);
              setRestoreTarget(
                value.restored.replace(
                  /[^\\/]+$/,
                  crypto.randomUUID().replaceAll("-", ""),
                ),
              );
              return `已恢复到 ${value.restored}。当前仍使用原工作区；恢复副本的自动任务与旧授权已暂停。`;
            })
          }
        >
          恢复到新目录
        </button>
        <p>
          恢复完成后原书房保持原样。先保存当前输入，再打开恢复副本；下次启动时也可在解锁页选择它。
        </p>
        {restored && isTauri() && (
          <button
            onClick={() =>
              void run(async () => {
                await invoke("open_workspace", { path: restored });
                window.location.reload();
                return "正在打开恢复副本，请重新输入资料库密码。";
              })
            }
          >
            已保存当前输入，打开恢复副本
          </button>
        )}
        <p>
          恢复失败的目录会保留“未完成”标记，请检查空间与权限后改用另一个新目录。
        </p>
      </fieldset>
    </section>
  );
}
