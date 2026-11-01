import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Workspace = {
  plan: { id: string; title: string; copy_project_id: string };
  copied: number | null;
  total: number;
  complete: boolean;
  boundary: string;
  blocked_reason?: string;
};
type Workspaces = {
  sources: { snapshot_id: string; title: string }[];
  workspaces: Workspace[];
};
export default function LongformWorkspaces({
  url,
  onBusy,
}: {
  url: string;
  onBusy: (v: boolean) => void;
}) {
  const [state, setState] = useState<Workspaces>();
  const [source, setSource] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [request, setRequest] = useState(uid);
  const stop = useRef(false);
  useEffect(() => {
    let closed = false;
    void api<Workspaces>(url)
      .then((value) => {
        if (!closed) setState(value);
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
      stop.current = true;
    };
  }, [url]);
  async function act(fn: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    stop.current = false;
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
      setConfirmed(false);
    }
  }
  async function refresh() {
    setState(await api<Workspaces>(url));
  }
  async function copy(id: string) {
    let done = false;
    // Each committed batch is resumable. A stop never cancels a transaction halfway through.
    while (!done && !stop.current) {
      const result = await api<Workspace>(`${url}/${id}/step`, "POST", {
        confirmed: true,
        max_chapters: 10,
      });
      done = result.complete;
      setState((value) =>
        value
          ? {
              ...value,
              workspaces: [
                ...value.workspaces.filter((w) => w.plan.id !== id),
                result,
              ],
            }
          : value,
      );
      setNotice(`已保存 ${result.copied} / ${result.total} 章。`);
    }
    await refresh();
    setNotice(
      done
        ? "原文副本已完整建立；记忆提取、改稿测试和试写仍须分别执行。"
        : "已在批次边界暂停，下次从已保存的章节继续。",
    );
  }
  return (
    <details className="studio-panel">
      <summary>建立独立长稿测试副本</summary>
      <p>
        将固定原文复制到一个新的测试作品。复制原文不会调用模型，也不会改变原作；副本随后用于建记忆、改稿和试写。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>选择固定来源</legend>
        <label>
          测试副本来源
          <select
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              setConfirmed(false);
              setRequest(uid());
            }}
          >
            <option value="">选择原文</option>
            {state?.sources.map((v) => (
              <option key={v.snapshot_id} value={v.snapshot_id}>
                {v.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(e) => setConfirmed(e.target.checked)}
          />
          确认仅在独立测试作品中复制并接受这些原文
        </label>
        <button
          disabled={!source || !confirmed}
          onClick={() =>
            void act(async () => {
              const plan = await api<{ id: string }>(url, "POST", {
                request_id: request,
                snapshot_id: source,
                confirmed: true,
              });
              await refresh();
              await copy(plan.id);
            })
          }
        >
          建立测试副本
        </button>
        <button onClick={() => void act(refresh)}>刷新测试副本</button>
      </fieldset>
      {busy && (
        <button
          onClick={() => {
            stop.current = true;
            setNotice("本批保存后暂停。");
          }}
        >
          本批完成后暂停复制
        </button>
      )}
      {state?.workspaces.map((workspace) => (
        <article key={workspace.plan.id}>
          <h4>{workspace.plan.title}</h4>
          <p>
            {workspace.copied ?? "待核对"} / {workspace.total} 章
            {workspace.complete ? "，原文复制完成" : "，尚未复制完整"}。
          </p>
          <p>{workspace.boundary}</p>
          {workspace.blocked_reason && (
            <p role="alert">{workspace.blocked_reason}</p>
          )}
          {!workspace.complete && !workspace.blocked_reason && (
            <button
              disabled={busy}
              onClick={() => void act(() => copy(workspace.plan.id))}
            >
              继续复制已确认的测试原文
            </button>
          )}
          <p>
            完成后重新打开创作室，在作品列表选择“{workspace.plan.title}
            ”进行后续操作。
          </p>
        </article>
      ))}
    </details>
  );
}
