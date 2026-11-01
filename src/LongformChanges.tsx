import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Case = {
  plan: { id: string; request: { case_id: string } };
  workspace?: { title: string };
  complete: boolean;
  blocked_reason?: string;
};
type Preview = {
  preview_hash: string;
  evidence: {
    case_id: string;
    source: { exact_quote: string; start: number; end: number };
    replacement: string;
    workspace: { title: string };
    impact: {
      counts: { direct: number; dependent: number };
      affected: { record_id: string; label: string; direct: boolean }[];
    };
    selected_record_ids: string[];
  };
};
type Result = {
  case_id: string;
  version_id: string;
  request: { preparation_id: string };
  dirty_gate_observed: boolean;
  semantics_verified: boolean;
  input_hash: string;
  artifact: string;
  calls: number;
  input_tokens: number;
  elapsed_seconds: number;
  actual_cost_minor: number;
  selected_record_ids: string[];
  original_snapshot_before: string;
  original_snapshot_after: string;
  isolated_branch: string;
  old_epoch_released: boolean;
};

export default function LongformChanges({
  url,
  phaseUrl,
  onBusy,
}: {
  url: string;
  phaseUrl: string;
  onBusy: (value: boolean) => void;
}) {
  const [cases, setCases] = useState<Case[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [preparation, setPreparation] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [request, setRequest] = useState(uid);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selected, setSelected] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [note, setNote] = useState("");
  const [status, setStatus] = useState("completed");
  const [issues, setIssues] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [reviewId, setReviewId] = useState(uid);
  async function refresh() {
    const [a, b] = await Promise.all([
      api<{ items: Case[] }>(url.replace(/\/changes$/, "/case-memory")),
      api<{ results: Result[] }>(url),
    ]);
    setCases(a.items);
    setResults(b.results);
  }
  useEffect(() => {
    let closed = false;
    void Promise.all([
      api<{ items: Case[] }>(url.replace(/\/changes$/, "/case-memory")),
      api<{ results: Result[] }>(url),
    ])
      .then(([a, b]) => {
        if (!closed) {
          setCases(a.items);
          setResults(b.results);
        }
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
    };
  }, [url]);
  async function act(fn: () => Promise<string | void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    try {
      const message = await fn();
      await refresh();
      if (message) setNotice(message);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
      setConfirmed(false);
    }
  }
  function resetReview() {
    setReviewed(false);
    setReviewId(uid());
  }
  function download(value: unknown, name: string) {
    const link = document.createElement("a");
    const local = URL.createObjectURL(
      new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
    );
    link.href = local;
    link.download = name;
    void saveExportFromLink(link).catch(() => {});
    setTimeout(() => URL.revokeObjectURL(local), 1000);
  }
  const result = results.find((r) => r.case_id === selected);
  return (
    <details className="studio-panel">
      <summary>应用固定改稿并记录实际影响</summary>
      <p>
        在独立案例作品完成来源审查和记忆发布后，再执行此步。只接受固定的一处修改；原作与其他案例不变。影响范围来自已登记依赖，遗漏的语义关系仍需独立回读。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <button onClick={() => void act(async () => {})}>
          刷新改稿与影响记录
        </button>
        <label>
          待改稿的独立案例
          <select
            value={preparation}
            onChange={(e) => {
              setPreparation(e.target.value);
              setPreview(undefined);
              setConfirmed(false);
              setRequest(uid());
            }}
          >
            <option value="">选择已准备案例</option>
            {cases
              .filter(
                (c) =>
                  !results.some((r) => r.request.preparation_id === c.plan.id),
              )
              .map((c) => (
                <option key={c.plan.id} value={c.plan.id}>
                  {c.workspace?.title ?? c.plan.request.case_id.slice(0, 8)}
                  {!c.complete ? " · 基线待准备" : ""}
                </option>
              ))}
          </select>
        </label>
        <button
          disabled={!preparation}
          onClick={() =>
            void act(async () => {
              setPreview(
                await api<Preview>(`${url}/${preparation}/preview`, "POST"),
              );
              setRequest(uid());
              return "已核对原稿、基线和修改范围，尚未接受修改。";
            })
          }
        >
          预览固定改稿与影响
        </button>
        {preview && (
          <section>
            <h4>{preview.evidence.workspace.title}</h4>
            <p>
              字符范围 {preview.evidence.source.start}–
              {preview.evidence.source.end}
            </p>
            <blockquote>{preview.evidence.source.exact_quote}</blockquote>
            <p>替换为：</p>
            <blockquote>{preview.evidence.replacement}</blockquote>
            <p>
              直接涉及 {preview.evidence.impact.counts.direct} 项，沿依赖涉及{" "}
              {preview.evidence.impact.counts.dependent}{" "}
              项；未命中不代表不受影响。
            </p>
            <details>
              <summary>查看实际影响清单</summary>
              <ul>
                {preview.evidence.impact.affected.slice(0, 100).map((r) => (
                  <li key={r.record_id}>
                    {r.label} · {r.direct ? "直接" : "依赖"}
                  </li>
                ))}
              </ul>
              <p>本页最多展示 100 项，完整清单见导出。</p>
            </details>
            <button
              onClick={() => download(preview, "fixed-change-preview.json")}
            >
              导出完整改稿预览
            </button>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认只在上述案例副本接受这一处固定修改，触发旧记忆失效
            </label>
            <button
              disabled={!confirmed}
              onClick={() =>
                void act(async () => {
                  const value = await api<Result>(url, "POST", {
                    request_id: request,
                    preparation_id: preparation,
                    preview_hash: preview.preview_hash,
                    confirmed: true,
                  });
                  setSelected(value.case_id);
                  setPreview(undefined);
                  setPreparation("");
                  resetReview();
                  return "固定改稿已保存，实际影响与记忆失效状态已记录；尚未提交独立评审。";
                })
              }
            >
              接受案例改稿并保存实际证据
            </button>
          </section>
        )}
        <h4>实际改稿记录与独立复核</h4>
        <label>
          查看实际改稿记录
          <select
            value={selected}
            onChange={(e) => {
              setSelected(e.target.value);
              resetReview();
            }}
          >
            <option value="">选择已保存记录</option>
            {results.map((r) => (
              <option key={r.case_id} value={r.case_id}>
                案例 {r.case_id.slice(0, 8)} · 影响{" "}
                {r.selected_record_ids.length} 项
              </option>
            ))}
          </select>
        </label>
        {result && (
          <section>
            <p>
              测试版本 {result.version_id} · 已观察旧记忆失效：
              {result.dirty_gate_observed ? "是" : "否"} · 模型调用{" "}
              {result.calls} 次 · 本地用时 {result.elapsed_seconds} 秒。
            </p>
            <p>系统记录不替代作者判断，也不会自动将案例标为通过。</p>
            <button
              onClick={() => download(result, "fixed-change-evidence.json")}
            >
              导出实际改稿原件
            </button>
            <label>
              影响阶段判断
              <select
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value);
                  resetReview();
                }}
              >
                <option value="completed">完成本阶段核对</option>
                <option value="failed">核对失败</option>
              </select>
            </label>
            <label>
              独立核对者
              <input
                value={reviewer}
                onChange={(e) => {
                  setReviewer(e.target.value);
                  resetReview();
                }}
              />
            </label>
            <label>
              影响核对说明
              <textarea
                value={note}
                onChange={(e) => {
                  setNote(e.target.value);
                  resetReview();
                }}
              />
            </label>
            <label>
              未解决问题，每行一项
              <textarea
                value={issues}
                onChange={(e) => {
                  setIssues(e.target.value);
                  resetReview();
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={reviewed}
                onChange={(e) => setReviewed(e.target.checked)}
              />
              已独立核对实际清单和未解决问题，保留系统记录及固定样本
            </label>
            <button
              disabled={!reviewed || !reviewer.trim() || !note.trim()}
              onClick={() =>
                void act(async () => {
                  const {
                    input_hash,
                    artifact,
                    calls,
                    input_tokens,
                    elapsed_seconds,
                    actual_cost_minor,
                    selected_record_ids,
                    original_snapshot_before,
                    original_snapshot_after,
                    isolated_branch,
                    dirty_gate_observed,
                    old_epoch_released,
                  } = result;
                  await api(phaseUrl, "POST", {
                    request_id: reviewId,
                    phase: "impact",
                    case_id: result.case_id,
                    status,
                    input_hash,
                    artifact,
                    calls,
                    input_tokens,
                    elapsed_seconds,
                    actual_cost_minor,
                    selected_record_ids,
                    original_snapshot_before,
                    original_snapshot_after,
                    isolated_branch,
                    dirty_gate_observed,
                    old_epoch_released,
                    reviewer,
                    note,
                    residual_issues: issues
                      .split("\n")
                      .map((x) => x.trim())
                      .filter(Boolean),
                    confirmed: true,
                  });
                  setReviewed(false);
                  return "影响阶段复核已保存，未覆盖其他阶段或原有失败结果。";
                })
              }
            >
              保存影响阶段独立复核
            </button>
          </section>
        )}
      </fieldset>
    </details>
  );
}
