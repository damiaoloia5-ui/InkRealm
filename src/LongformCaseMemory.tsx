import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Preparation = {
  plan: {
    id: string;
    request: { case_id: string; baseline_project_id: string };
    baseline: { record_count: number };
  };
  workspace?: { id: string; title: string; copy_project_id: string };
  copied_batches?: number;
  total_batches?: number;
  complete: boolean;
  blocked_reason?: string;
  boundary?: string;
};
type Listing = {
  cases: { id: string; category: string }[];
  projects: { id: string; title: string }[];
  items: Preparation[];
};
const categories: Record<string, string> = {
  transfer: "物品转移",
  ability: "能力限制",
  identity: "身份变化",
  time: "时间调整",
  relationship: "人物关系",
};
export default function LongformCaseMemory({
  url,
  onBusy,
}: {
  url: string;
  onBusy: (value: boolean) => void;
}) {
  const [listing, setListing] = useState<Listing>();
  const [caseId, setCaseId] = useState("");
  const [baseline, setBaseline] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [request, setRequest] = useState(uid);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const stop = useRef(false);
  useEffect(() => {
    let closed = false;
    void api<Listing>(url)
      .then((value) => {
        if (!closed) setListing(value);
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
      stop.current = true;
    };
  }, [url]);
  function change() {
    setConfirmed(false);
    setRequest(uid());
  }
  async function act(fn: () => Promise<string | void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    stop.current = false;
    try {
      const message = await fn();
      setListing(await api<Listing>(url));
      if (message) setNotice(message);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
      setConfirmed(false);
    }
  }
  async function copy(id: string) {
    const workspaceUrl = url.replace(/\/case-memory$/, "/workspaces");
    let textComplete = false;
    while (!textComplete && !stop.current) {
      const result = await api<{
        complete: boolean;
        copied: number;
        total: number;
      }>(`${workspaceUrl}/${id}/step`, "POST", {
        confirmed: true,
        max_chapters: 10,
      });
      textComplete = result.complete;
      setNotice(`案例原文：${result.copied} / ${result.total} 章已保存。`);
    }
    let memoryComplete = false;
    while (textComplete && !memoryComplete && !stop.current) {
      const result = await api<Preparation>(`${url}/${id}/step`, "POST", {
        confirmed: true,
        max_batches: 5,
      });
      memoryComplete = result.complete;
      setNotice(
        `案例记忆：${result.copied_batches} / ${result.total_batches} 批已保存。`,
      );
    }
    return memoryComplete
      ? "原文和已审记忆已复制到独立案例作品。请进入该作品完成来源审查和记忆发布；尚未执行改稿实验。"
      : "已在批次边界暂停，下次继续不会重复复制。";
  }
  return (
    <details className="studio-panel">
      <summary>为每个改稿案例准备独立记忆基线</summary>
      <p>
        每个案例使用自己的测试作品，避免互相污染。基线作品须已发布记忆，完整原文须匹配固定来源，受影响及对照标注须指向该基线的有效记录。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <label>
          改稿案例
          <select
            value={caseId}
            onChange={(e) => {
              setCaseId(e.target.value);
              change();
            }}
          >
            <option value="">选择固定测试案例</option>
            {listing?.cases.map((item) => (
              <option key={item.id} value={item.id}>
                {categories[item.category] ?? item.category} ·{" "}
                {item.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <label>
          已审记忆基线作品
          <select
            value={baseline}
            onChange={(e) => {
              setBaseline(e.target.value);
              change();
            }}
          >
            <option value="">选择已完成记忆发布的作品</option>
            {listing?.projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title}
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
          确认只在该案例的新副本中复制原文和已审记忆，保留基线与其他实验
        </label>
        <button
          disabled={!confirmed || !caseId || !baseline}
          onClick={() =>
            void act(async () => {
              await api(url, "POST", {
                request_id: request,
                case_id: caseId,
                baseline_project_id: baseline,
                confirmed: true,
              });
              return "案例准备已保存，可继续分批复制。不会自动接受任何改稿。";
            })
          }
        >
          建立案例准备
        </button>
        <button onClick={() => void act(async () => {})}>刷新案例准备</button>
        {listing?.items.map((item) => (
          <article key={item.plan.id}>
            <h4>
              案例 {item.plan.request.case_id.slice(0, 8)} ·{" "}
              {item.workspace?.title ?? "副本准备待恢复"}
            </h4>
            <p>
              基线记录 {item.plan.baseline.record_count} 项 · 已复制记忆{" "}
              {item.copied_batches ?? "待检查"} /{" "}
              {item.total_batches ?? "待检查"} 批
            </p>
            {item.blocked_reason && <p role="alert">{item.blocked_reason}</p>}
            <p>{item.boundary ?? "保留已有内容，未覆盖人工修改。"}</p>
            <button
              disabled={!confirmed || !!item.blocked_reason || item.complete}
              onClick={() => void act(() => copy(item.plan.id))}
            >
              继续复制此案例
            </button>
          </article>
        ))}
      </fieldset>
      {busy && (
        <button
          onClick={() => {
            stop.current = true;
            setNotice("已请求暂停，等待当前批次保存。");
          }}
        >
          暂停案例复制
        </button>
      )}
    </details>
  );
}
