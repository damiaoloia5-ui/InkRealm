import { useEffect, useState } from "react";
import { api } from "./api";

export default function WorkspaceBackupPanel({
  onBusy,
}: {
  onBusy: (busy: boolean) => void;
}) {
  const [directory, setDirectory] = useState("");
  const [available, setAvailable] = useState(false);
  const [target, setTarget] = useState("");
  const [source, setSource] = useState("");
  const [restoreTarget, setRestoreTarget] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [restoreConfirmed, setRestoreConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void api<{ directory: string; available: boolean }>(
      "/workspace/backup-status",
    )
      .then((value) => {
        if (live) {
          setDirectory(value.directory);
          setAvailable(value.available);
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
          填写一个尚不存在的新文件夹，其上一级文件夹需要已经存在。备份期间短暂暂停数据库写入，正在调用模型时不能备份。
        </p>
        <label>
          新备份目录
          <input
            value={target}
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
              return `完整备份已保存：${value.backup}（${value.files} 个文件）。可继续校验或恢复。`;
            })
          }
        >
          创建整库备份
        </button>
      </fieldset>
      <fieldset disabled={busy}>
        <legend>校验与恢复</legend>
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
              return `已恢复到 ${value.restored}。当前仍使用原工作区；恢复副本的自动任务与旧授权已暂停。`;
            })
          }
        >
          恢复到新目录
        </button>
        <p>
          恢复完成后原工作区保持原样，应用不会自动切换。关闭应用后，可使用
          InkRealm.exe --data-dir "新恢复目录的完整路径"
          打开恢复副本。以后打开该副本仍需指定此路径。
        </p>
        <p>
          恢复失败的目录会保留“未完成”标记，请检查空间与权限后改用另一个新目录。
        </p>
      </fieldset>
    </section>
  );
}
